"""
L4 dashboard build: reads canonical/*.csv + manifest/metrics.yaml, writes
docs/index.html (the published site at muslimdata.in), docs/js/analytics.js
(GA4 + Clarity loader, IDs substituted from constants below), docs/about/
index.html (the About page), and docs/m/{mid}/index.html (one OG stub page
per live metric).

Output is a fully pre-rendered static site: every chart's data is inlined
into the page script blocks at build time; the browser never fetches data.

Usage:
  python dashboard/build.py
  open docs/index.html

Re-runs idempotently. Cloudflare Workers (Static Assets) auto-deploys
on every push to main, so a `git push` ships the new build in ~1-2 min.
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import json
import pathlib
import re
import sys

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # Pillow is in requirements.txt; this guard keeps non-OG builds working.
    Image = None
    ImageDraw = None
    ImageFont = None

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
CANONICAL_DIR = REPO_ROOT / "canonical"
OUT_PATH = REPO_ROOT / "docs" / "index.html"

# ----- Site identity (used in <title>, canonical URL, JSON-LD, sitemap) -----
SITE_DOMAIN = "muslimdata.in"
SITE_URL = f"https://{SITE_DOMAIN}"
# Query-shaped homepage title (SEO retarget): leads with what people search,
# not the brand; the brand tagline lives on in the OG image and the page hero.
SITE_TITLE = "Indian Muslim statistics: population, literacy, income, health"
SITE_DESCRIPTION = (
    "Population, literacy, income, health and representation data for India's "
    "Muslims, with Hindu and all-India baselines. Free CSVs, every figure "
    "source-linked."
)

# ----- Analytics IDs (substituted into docs/js/analytics.js at build time) -----
# Replace these with the real IDs from analytics.google.com and clarity.microsoft.com.
# When left as the "__..." placeholders, the analytics.js loader skips loading
# anything — the site ships clean without telemetry until you swap them in.
GA4_ID = "G-SNNEXDK6LK"
CLARITY_ID = "x0qdfk6233"


def load_metric(name: str, *, sex: str | None = "all", residence: str | None = "all") -> list[dict]:
    """Canonical rows for a metric. By DEFAULT returns only the both-sexes,
    all-residence aggregate (sex='all', residence='all'); rows with a missing/
    empty sex or residence column are treated as 'all' (back-compat). Pass
    sex=None / residence=None for every row on that axis, or a specific value to
    select one. This single choke point keeps every existing consumer aggregate-
    only when gender or urban/rural rows are added to a metric."""
    rows: list[dict] = []
    p = CANONICAL_DIR / f"{name}.csv"
    if not p.exists():
        return rows
    with p.open() as f:
        for row in csv.DictReader(f):
            if not row.get("sex"):
                row["sex"] = "all"
            if not row.get("residence"):
                row["residence"] = "all"
            rows.append(row)
    if sex is not None:
        rows = [r for r in rows if r["sex"] == sex]
    if residence is not None:
        rows = [r for r in rows if r["residence"] == residence]
    return rows


def state_label(code: str) -> str:
    # Reverse-lookup canonical code -> display name. Inline mini-mapping
    # for the preview; full mapping lives in transform/geography_codes.py.
    mapping = {
        "IN": "All India",
        "IN-S01": "Jammu & Kashmir", "IN-S02": "Himachal Pradesh",
        "IN-S03": "Punjab", "IN-S04": "Chandigarh",
        "IN-S05": "Uttarakhand", "IN-S06": "Haryana",
        "IN-S07": "NCT of Delhi", "IN-S08": "Rajasthan",
        "IN-S09": "Uttar Pradesh", "IN-S10": "Bihar",
        "IN-S11": "Sikkim", "IN-S12": "Arunachal Pradesh",
        "IN-S13": "Nagaland", "IN-S14": "Manipur",
        "IN-S15": "Mizoram", "IN-S16": "Tripura",
        "IN-S17": "Meghalaya", "IN-S18": "Assam",
        "IN-S19": "West Bengal", "IN-S20": "Jharkhand",
        "IN-S21": "Odisha", "IN-S22": "Chhattisgarh",
        "IN-S23": "Madhya Pradesh", "IN-S24": "Gujarat",
        "IN-S25": "Daman & Diu", "IN-S26": "Dadra & Nagar Haveli",
        "IN-S25_26": "DNH and Daman & Diu (merged)",
        "IN-S27": "Maharashtra", "IN-S28": "Andhra Pradesh",
        "IN-S29": "Karnataka", "IN-S30": "Goa",
        "IN-S31": "Lakshadweep", "IN-S32": "Kerala",
        "IN-S33": "Tamil Nadu", "IN-S34": "Puducherry",
        "IN-S35": "Andaman & Nicobar Islands",
        "IN-S36": "Telangana", "IN-S37": "Ladakh",
    }
    return mapping.get(code, code)


# Compact 2-letter state abbreviations (for dense tables like the top-100
# districts list where the full state name doesn't fit).
STATE_ABBREV = {
    "IN-S01": "JK", "IN-S02": "HP", "IN-S03": "PB", "IN-S04": "CH",
    "IN-S05": "UK", "IN-S06": "HR", "IN-S07": "DL", "IN-S08": "RJ",
    "IN-S09": "UP", "IN-S10": "BR", "IN-S11": "SK", "IN-S12": "AR",
    "IN-S13": "NL", "IN-S14": "MN", "IN-S15": "MZ", "IN-S16": "TR",
    "IN-S17": "ML", "IN-S18": "AS", "IN-S19": "WB", "IN-S20": "JH",
    "IN-S21": "OD", "IN-S22": "CG", "IN-S23": "MP", "IN-S24": "GJ",
    "IN-S25": "DD", "IN-S26": "DN", "IN-S27": "MH", "IN-S28": "AP",
    "IN-S29": "KA", "IN-S30": "GA", "IN-S31": "LD", "IN-S32": "KL",
    "IN-S33": "TN", "IN-S34": "PY", "IN-S35": "AN", "IN-S36": "TG",
    "IN-S37": "LA",
}


def state_abbrev(code: str) -> str:
    """Return 2-letter state abbreviation from a district code IN-S{XX}-D{YYY}."""
    # district codes have the form IN-S{XX}-D{YYY} — take the state prefix
    prefix = "-".join(code.split("-")[:2]) if code.startswith("IN-S") else code
    return STATE_ABBREV.get(prefix, prefix)


# Display precision per unit. ONE decimal place for the decimal-bearing units
# (percent, rates, years); whole numbers for counts/currency/sex-ratio. Values
# are ROUNDED to nearest (half up) to this precision, so the display matches the
# published source figures (e.g. NFHS institutional delivery 88.6%). Full
# precision is preserved in the canonical CSVs and the data-sort attributes; only
# the visible number is rounded.
_DISP_DP = {
    "percent": 1, "per_1000_live_births": 1, "rate_per_100k": 1,
    "per_100k_population": 1, "years": 1, "females_per_1000_males": 0,
    "count": 0, "inr_per_month": 0, "inr_per_year": 0, "inr": 0,
}


def _disp_dp(unit: str) -> int:
    return _DISP_DP.get(unit, 1)


def _round_dp(v: float, dp: int = 1) -> float:
    """Round half-up to `dp` decimals. Pre-snaps to 9dp first so IEEE noise from
    subtraction (55.0 - 60.9 = -5.89999...) can't flip a half-boundary; genuine
    data is <=4dp so the 9dp snap is lossless."""
    from decimal import Decimal, ROUND_HALF_UP
    d = Decimal(str(round(float(v), 9)))
    return float(d.quantize(Decimal(1).scaleb(-dp), rounding=ROUND_HALF_UP))


def _round_str(v: float, dp: int = 1) -> str:
    """Fixed-width rounded string: _round_str(55.0)->'55.0', _round_str(88.58)->'88.6'."""
    from decimal import Decimal, ROUND_HALF_UP
    d = Decimal(str(round(float(v), 9)))
    return str(d.quantize(Decimal(1).scaleb(-dp), rounding=ROUND_HALF_UP))


def _in_group(n: int) -> str:
    """Indian digit grouping: 3,26,819 (last three digits, then pairs)."""
    s = str(abs(int(n)))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return ("-" if n < 0 else "") + s


def _inr_str(v: float) -> str:
    """Indian-money display: INR 9.2 lakh / INR 1.4 crore above one lakh,
    Indian-grouped rupees below it. Lakh/crore round HALF-UP via integer
    tenths (26.65 lakh -> 26.7, not 26.6): the rupee value is an integer, so
    (a + half-a-tenth) // a-tenth is exact, free of the binary-float bias that
    `f"{26.65:.1f}"` shows (26.65 stored as 26.6499...). The JS _inNum mirror
    MUST stay byte-identical to this (FR: a value reads the same on the hero,
    the pills, and the chart tooltip)."""
    a = abs(int(round(v)))
    sign = "-" if v < 0 else ""
    if a >= 1e7:
        t = (a + 500_000) // 1_000_000          # tenths of a crore, half-up
        return f"{sign}INR {t // 10}.{t % 10} crore"
    if a >= 1e5:
        t = (a + 5_000) // 10_000               # tenths of a lakh, half-up
        return f"{sign}INR {t // 10}.{t % 10} lakh"
    return f"{sign}INR {_in_group(a)}"


def fmt_num(v: float, unit: str) -> str:
    if unit == "percent":
        return f"{_round_str(v, 1)}%"
    if unit == "females_per_1000_males":
        return _round_str(v, 0)
    if unit in ("per_1000_live_births", "rate_per_100k", "per_100k_population", "years"):
        return _round_str(v, 1)
    if unit == "count":
        return _in_group(int(v))
    if unit in ("inr_per_month", "inr_per_year", "inr"):
        return _inr_str(v)
    return str(v)


# ---------- Metric prep ----------

MUSLIM_POP_SHARE = 14.23

# Total districts enumerated in Census 2011. Sourced from this project's own
# canonical provenance: the district-concentration-top100 row records "640
# districts considered" (computed across all state MDDS C-1 files). Used to
# frame how concentrated the top-100 figure is (100 of 640 ≈ 16% of districts).
TOTAL_DISTRICTS_2011 = 640

# Map metric cluster (from metrics.yaml cluster field) to scorecard cluster display name.
# (Most just title-case the cluster id; civic/justice get explicit overrides for the dashboard.)
# Display sections group one or more metrics.yaml clusters under a single
# header. The fine-grained `cluster` stays on each metric (semantic); this is
# purely the dashboard's section layout. Order here = render order; empty
# sections (no live metric in any member cluster) are skipped.
#
# Sequence rationale (deliberate -- keep it): context -> foundational wellbeing
# -> life chances -> civic standing, building to the most acute content.
#   - Demographics (who & where) opens as neutral scene-setting.
#   - Health & Housing (survival & living conditions) leads the outcomes as the
#     most foundational human needs.
#   - Education, work & income (income now carries the live MPCE metric; the
#     Finance cluster is still stub) follows as life chances.
#   - The civic block closes: Representation (voice) then Justice & Civic, which
#     ends on the sharpest material (over-incarceration, communal violence).
#   Don't lead with a gap section or with Justice (that editorialises the order);
#   keep Justice & Civic last. The per-metric `order` in metrics.yaml is numbered
#   to match this render order so the two never drift apart.
SECTION_GROUPS = [
    ("Demographics", ["demographics"]),
    ("Health & Housing", ["health", "housing"]),
    ("Education, work & income", ["education", "employment", "income"]),
    ("Finance", ["finance"]),
    ("Representation", ["representation"]),
    ("Justice & Civic", ["justice", "civic"]),
]
SECTION_OF = {cid: name for name, cids in SECTION_GROUPS for cid in cids}
# Short labels for the jump chips (the h2s carry the full names).
SECTION_CHIP_LABEL = {
    "Demographics": "Demographics",
    "Health & Housing": "Health",
    "Education, work & income": "Education & work",
    "Representation": "Representation",
    "Justice & Civic": "Justice",
}

# One-line intro shown under each section header, telling a new visitor what
# story to expect in the cards below. Written by hand against current data;
# update when the data changes the direction. Indian-English spelling.
SECTION_INTROS = {
    "Demographics": "India's largest religious minority, more urban than the national average and concentrated in a handful of districts in the north and east.",
    "Education, work & income": "Behind on literacy, higher education, salaried jobs, pay and household wealth; workforce participation near par, with the gap widest in cities.",
    "Health & Housing": "Lower infant mortality and the lowest anaemia of any community, but the highest under-5 stunting; basic amenities (toilets, water, electricity, pucca homes) at or above par.",
    "Representation": "Far fewer elected seats than their share of the population, both in the Lok Sabha and across the state assemblies.",
    "Justice & Civic": "Over-represented in the prison and undertrial populations per head of community, alongside police-recorded communal incidents.",
}


def load_scorecard_spec() -> list[tuple]:
    """Read display.scorecard blocks from manifest/metrics.yaml and build the
    SCORECARD_SPEC tuple list. SSOT discipline: scorecard config lives in the
    manifest, not hardcoded in dashboard code.

    Returns list of (cluster, metric_id, label, unit_format, reference, higher_is_better, special_render).
    """
    import yaml as _yaml
    with (REPO_ROOT / "manifest" / "metrics.yaml").open() as f:
        data = _yaml.safe_load(f)
    specs = []
    for m in data["metrics"]:
        disp = m.get("display", {}).get("scorecard")
        if not disp:
            continue
        if disp.get("include", True) is False:
            continue
        specs.append((
            SECTION_OF.get(m["cluster"], m["cluster"].capitalize()),
            m["id"],
            disp["label"],
            disp["unit_format"],
            disp.get("reference"),
            disp.get("higher_is_better"),
        ))
    specs.sort(key=lambda s: next(
        (d["display"]["scorecard"]["order"] for d in data["metrics"]
         if d["id"] == s[1] and d.get("display", {}).get("scorecard")),
        9999,
    ))
    return specs


SCORECARD_SPEC = load_scorecard_spec()


def _load_metric_meta() -> dict:
    """Return {mid: full metric dict from manifest/metrics.yaml}. Loaded once;
    consumed by card / modal rendering for fields like definition and
    methodology_notes that don't live in SCORECARD_SPEC."""
    import yaml as _yaml
    with (REPO_ROOT / "manifest" / "metrics.yaml").open() as f:
        data = _yaml.safe_load(f)
    return {m["id"]: m for m in data["metrics"]}


METRIC_META = _load_metric_meta()


# --- Per-metric narrative (Bottom line / How to read / Why it matters / Status /
# Deeper analysis [Potential drivers + Key levers] / Key stakeholders). Authored
# in manifest/narratives.yaml (one body per CARDED metric, written to speak to all
# of that metric's modal tabs). Rendered identically into the modal (.card-narrative,
# modal-only) and the /m/{id}/ landing (.landing-narrative). Mirrors the sibling
# hawaiidashboard.org's consolidated narrative, plus a net-new "Key stakeholders".
def _load_narratives() -> dict:
    """{"citations": {key: {label,url}}, "narratives": {mid: {...}}} from
    manifest/narratives.yaml. Absent file -> empty (Phase-2 metrics simply render
    no narrative block; nothing breaks)."""
    import yaml as _yaml
    p = REPO_ROOT / "manifest" / "narratives.yaml"
    if not p.exists():
        return {"citations": {}, "narratives": {}}
    with p.open() as f:
        data = _yaml.safe_load(f) or {}
    return {"citations": data.get("citations") or {},
            "narratives": data.get("narratives") or {}}


_NARR = _load_narratives()
NARRATIVES = _NARR["narratives"]
CITATIONS = _NARR["citations"]


def _expand_citations(text: str) -> str:
    """Replace {{cite:key}} tokens with a source link from the shared CITATIONS
    registry. Narrative prose is author-controlled trusted markup (raw inline <a>,
    <em>, <ul> pass through unescaped); only the maintainer writes narratives.yaml."""
    if not text:
        return ""

    def repl(m):
        key = m.group(1).strip()
        c = CITATIONS.get(key)
        if not c:
            print(f"  WARNING: unknown narrative citation key {{{{cite:{key}}}}}")
            return ""
        return (f'<a class="cn-cite" href="{html.escape(c["url"])}" target="_blank" '
                f'rel="noopener">&#8599; {html.escape(c["label"])}</a>')

    return re.sub(r"\{\{cite:([^}]+)\}\}", repl, text)


def _metric_unit_hib(mid: str):
    """(unit_format, higher_is_better) for a metric id, from its scorecard block."""
    m = METRIC_META.get(mid, {})
    disp = (m.get("display") or {}).get("scorecard") or {}
    unit = disp.get("unit_format") or m.get("unit", "")
    hib = disp.get("higher_is_better", m.get("higher_is_better"))
    return unit, hib


def _metric_status(mid: str, unit: str, hib):
    """Computed Status from the SAME national Muslim-vs-Hindu gap the comparison
    pills use (the majority-community gap is the dashboard's core read). Returns
    {label, class, trend, figures} or None. Self-updating on every rebuild.

    - class is the polarity verdict (good=green AHEAD, bad=red BEHIND, neutral=slate);
      |gap| within a small threshold reads AT PARITY; neutral-polarity metrics
      (hib is None) get a slate CONTEXT badge with no behind/ahead claim.
    - trend (2+ rounds) compares the gap magnitude at the first vs last round."""
    nat = _nat_by_religion(mid)
    muslim, hindu = nat.get("muslim"), nat.get("hindu")
    if muslim is None or hindu is None:
        return None
    gap = muslim - hindu
    cls = _verdict(gap, hib)
    thr = 0.5 if unit == "percent" else abs(hindu) * 0.01
    if hib is None:
        label, cls = "Context", "neutral"
    elif cls == "neutral" or abs(gap) <= thr:
        label, cls = "At parity", "neutral"
    else:
        label = _verdict_word(cls, gap).capitalize()  # Ahead / Behind
    # Trend: did the gap magnitude shrink or grow across the available rounds?
    trend = ""
    years, series, _ = _nat_trend(mid)
    if len(years) >= 2:
        m_ser, h_ser = series.get("muslim", {}), series.get("hindu", {})
        y0, y1 = years[0], years[-1]
        if y0 in m_ser and y0 in h_ser and y1 in m_ser and y1 in h_ser:
            g0 = abs(m_ser[y0] - h_ser[y0])
            g1 = abs(m_ser[y1] - h_ser[y1])
            tol = 0.5 if unit == "percent" else max(abs(g0) * 0.1, 1e-9)
            trend = ("gap narrowing" if g1 - g0 < -tol
                     else "gap widening" if g1 - g0 > tol else "gap roughly flat")
    # Figures line: a plain "Muslim X vs Hindu Y in YEAR, Z behind/ahead/level".
    abs_gap = _gap_str(abs(gap), unit).lstrip("+")
    if label in ("At parity", "Context") and label == "At parity":
        gap_phrase = "about level"
    elif hib is None:
        gap_phrase = f"{abs_gap} {_verdict_word('neutral', gap)}"
    else:
        gap_phrase = f"{abs_gap} {_verdict_word(cls, gap)}" if cls != "neutral" else "about level"
    figures = (f"Muslim {fmt_num(muslim, unit)} vs Hindu {fmt_num(hindu, unit)} "
               f"in {_year_of(mid)}, {gap_phrase}.")
    return {"label": label, "class": cls, "trend": trend, "figures": figures}


def _metric_narrative_html(mid: str, *, collapsed: bool = True,
                           wrapper_class: str = "card-narrative") -> str:
    """The narrative block for one metric. collapsed=True (modal) renders the
    "How to read the chart" disclosure closed; collapsed=False (landing) renders
    everything open (landings are the provenance pages). "Deeper analysis" and
    "Key stakeholders" pass force_open=True, so they render open on both surfaces
    (still collapsible, just not hidden by default). Returns "" when the metric
    has no narrative entry."""
    n = NARRATIVES.get(mid)
    if not n:
        return ""
    unit, hib = _metric_unit_hib(mid)

    def section(title, body):
        return (f'<div class="cn-section"><h3 class="cn-heading">{html.escape(title)}</h3>'
                f'{body}</div>')

    def disclosure(title, body, force_open=False):
        op = "" if (collapsed and not force_open) else " open"
        return (f'<details class="cn-toggle"{op}><summary>{html.escape(title)}</summary>'
                f'<div class="cn-disc-body">{body}</div></details>')

    def focus_block(val):
        # A list of {title, text} renders as short-titled MECE bullets (one driver
        # or lever per bullet, "<title> . <explanation>"); a plain string falls
        # back to a prose paragraph for any metric still authored that way.
        if isinstance(val, list):
            lis = "".join(
                f'<li><strong>{html.escape(it.get("title", ""))}</strong> &middot; '
                f'{_expand_citations(it.get("text", ""))}</li>'
                for it in val)
            return f'<ul class="cn-focus-list">{lis}</ul>'
        return f'<div class="cn-text">{_expand_citations(val)}</div>'

    parts = []
    if n.get("bottom_line"):
        parts.append('<div class="cn-bottomline"><span class="cn-bl-label">Bottom line</span>'
                     f'<p class="cn-text">{_expand_citations(n["bottom_line"])}</p></div>')
    if n.get("how_to_read"):
        parts.append(disclosure("How to read the chart",
                                f'<p class="cn-text">{_expand_citations(n["how_to_read"])}</p>'))
    if n.get("why_it_matters"):
        parts.append(section("Why it matters",
                             f'<p class="cn-text">{_expand_citations(n["why_it_matters"])}</p>'))
    # A metric can suppress the auto Status badge with `no_status: true` (e.g.
    # pop-share, where Muslim-vs-Hindu shares of one total are not a gap).
    st = None if n.get("no_status") else _metric_status(mid, unit, hib)
    if st:
        trend = f'<span class="cn-trend">{html.escape(st["trend"])}</span>' if st["trend"] else ""
        note = n.get("status_note", "")
        note_html = f' {_expand_citations(note)}' if note else ""
        parts.append(
            '<div class="cn-section"><h3 class="cn-heading">Status</h3>'
            f'<p class="cn-status"><span class="cn-badge cn-badge--{st["class"]}">'
            f'{html.escape(st["label"])}</span>{trend}</p>'
            f'<p class="cn-text">{html.escape(st["figures"])}{note_html}</p></div>')
    if n.get("drivers") or n.get("levers"):
        body = ""
        for key, head in (("drivers", "Potential drivers"), ("levers", "Key levers")):
            val = n.get(key)
            if val:
                body += (f'<div class="cn-block"><h4 class="cn-subhead">{head}</h4>'
                         f'{focus_block(val)}</div>')
        parts.append(disclosure("Deeper analysis", body, force_open=True))
    # A metric may reuse another metric's verified stakeholder list (e.g. the
    # education or health cluster shares one roster) via `stakeholders_from: <id>`,
    # so the programme/donate/credibility links are maintained in one place.
    stakeholders = n.get("stakeholders") or []
    if not stakeholders and n.get("stakeholders_from"):
        stakeholders = (NARRATIVES.get(n["stakeholders_from"], {}) or {}).get("stakeholders") or []
    if stakeholders:
        lis = ""
        for s in stakeholders:
            nm = html.escape(s.get("name", ""))
            url = s.get("url", "")
            name_html = (f'<a href="{html.escape(url)}" target="_blank" rel="noopener">{nm}</a>'
                         if url else nm)
            # Optional Donate chip (slate chrome, never maroon): only when the org
            # solicits donations and we have a verified donate page (govt bodies
            # never carry one). The name link points at the metric-specific
            # programme page; this chip points at that org's donate page.
            donate = s.get("donate_url", "")
            donate_html = (
                f' <a class="cn-sh-donate" href="{html.escape(donate)}" target="_blank" '
                f'rel="noopener">Donate<span aria-hidden="true"> &#8599;</span></a>'
            ) if donate else ""
            # Optional credibility tag (slate, never maroon): an independent
            # transparency/accreditation credential (GuideStar India, Credibility
            # Alliance, GiveIndia, 80G/FCRA) linking to the certifying body's page
            # for this org. Shown only where a verified credential exists - it is
            # a sourced badge, not a score. Same provenance spirit as REPRO_TIER.
            cred = s.get("credibility") or {}
            cred_html = ""
            if cred.get("label"):
                cl = html.escape(cred["label"])
                curl = cred.get("url", "")
                cred_html = (
                    f' <a class="cn-sh-cred" href="{html.escape(curl)}" target="_blank" '
                    f'rel="noopener">{cl}<span aria-hidden="true"> &#8599;</span></a>'
                    if curl else f' <span class="cn-sh-cred">{cl}</span>')
            lis += (f'<li><span class="cn-sh-name">{name_html}</span>{cred_html}: '
                    f'{_expand_citations(s.get("mission", ""))}{donate_html}</li>')
        has_cred = any((s.get("credibility") or {}).get("label") for s in stakeholders)
        sh_note = (
            '<p class="cn-sh-note">Badges link to an independent or registered '
            'credential where the organisation publishes one (Credibility Alliance, '
            'GiveIndia, 80G, FCRA). Many smaller NGOs do not take part in these '
            'registries, so a missing badge is not a mark against an organisation.</p>'
        ) if has_cred else ""
        parts.append(disclosure("Key stakeholders",
                                f'<ul class="cn-stakeholders">{lis}</ul>{sh_note}',
                                force_open=True))
    if not parts:
        return ""
    return f'<div class="{wrapper_class}">{"".join(parts)}</div>'


# Shared narrative CSS, injected once (via the /*NARRATIVE_CSS*/ marker) into both
# the main page <style> and the /m/ landing <style>. Slate chrome throughout; the
# Status badge is the only coloured element and uses the polarity green/red,
# NEVER maroon (the Muslim series identity).
NARRATIVE_CSS = """
  .card-narrative { display: none; }
  .modal-body .card-narrative { display: block; margin-top: 18px; padding-top: 16px; border-top: 1px solid var(--rule); }
  .landing-narrative { display: block; margin: 30px 0 0; }
  .cn-section { margin: 0 0 16px; }
  .cn-block { margin: 0 0 14px; }
  .cn-block:last-child { margin-bottom: 0; }
  .cn-heading { margin: 0 0 6px; font-size: 14px; color: var(--muted); font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; }
  .cn-subhead { margin: 0 0 5px; font-size: 14.5px; color: var(--fg); font-weight: 700; }
  .cn-text { margin: 0 0 10px; font-size: 15px; color: var(--fg); line-height: 1.6; max-width: 60em; }
  .cn-text:last-child { margin-bottom: 0; }
  .cn-text a, .cn-stakeholders a { color: var(--accent); text-decoration: none; font-weight: 500; }
  .cn-text a:hover, .cn-stakeholders a:hover { text-decoration: underline; }
  .cn-cite { white-space: nowrap; font-size: 12.5px; }
  .cn-bottomline { margin: 0 0 18px; padding: 12px 14px; background: #f4f7fa; border-left: 3px solid var(--accent); border-radius: 6px; }
  .cn-bl-label { display: block; font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; color: var(--accent); margin-bottom: 4px; }
  .cn-bottomline .cn-text { font-size: 15.5px; }
  .cn-status { margin: 0 0 6px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .cn-badge { display: inline-block; font-size: 12px; font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase; padding: 3px 10px; border-radius: 999px; color: #fff; }
  .cn-badge--good { background: var(--positive); }
  .cn-badge--bad { background: var(--negative); }
  .cn-badge--neutral { background: var(--accent); }
  .cn-trend { font-size: 12.5px; color: var(--muted); font-weight: 600; }
  .card-narrative .cn-toggle, .landing-narrative .cn-toggle { margin: 0 0 16px; border: 0; border-top: 0; padding: 0; background: none; }
  .card-narrative .cn-toggle > summary, .landing-narrative .cn-toggle > summary { cursor: pointer; color: var(--accent); font-size: 15px; font-weight: 600; list-style: none; display: inline-flex; align-items: center; gap: 6px; text-transform: none; letter-spacing: 0; padding: 0; background: none; border: 0; min-height: 44px; }
  .card-narrative .cn-toggle > summary::-webkit-details-marker, .landing-narrative .cn-toggle > summary::-webkit-details-marker { display: none; }
  .card-narrative .cn-toggle > summary::before, .landing-narrative .cn-toggle > summary::before { content: "▸"; font-size: 13px; line-height: 1; transition: transform .15s; }
  .card-narrative .cn-toggle[open] > summary::before, .landing-narrative .cn-toggle[open] > summary::before { transform: rotate(90deg); }
  .card-narrative .cn-toggle > summary::after, .landing-narrative .cn-toggle > summary::after { content: none; }
  .card-narrative .cn-toggle > summary:hover, .landing-narrative .cn-toggle > summary:hover { background: none; }
  .cn-disc-body { margin-top: 10px; }
  /* Potential drivers / Key levers: short-titled MECE bullets. */
  .cn-focus-list { margin: 4px 0 0; padding-left: 20px; }
  .cn-focus-list li { font-size: 15px; color: var(--fg); line-height: 1.55; margin-bottom: 9px; }
  .cn-focus-list li:last-child { margin-bottom: 0; }
  .cn-focus-list strong { font-weight: 700; color: var(--fg); }
  .cn-stakeholders { margin: 4px 0 0; padding-left: 18px; }
  .cn-stakeholders li { font-size: 15px; color: var(--fg); line-height: 1.6; margin-bottom: 12px; }
  .cn-sh-name { font-weight: 600; }
  /* Donate chip: slate chrome (never maroon), roomy tap target for older
     readers and small screens; opens the org's verified donate page. */
  .cn-stakeholders a.cn-sh-donate { color: var(--accent); }
  .cn-sh-donate { display: inline-flex; align-items: center; gap: 3px; margin-left: 6px; padding: 6px 13px; min-height: 32px; box-sizing: border-box; font-size: 12.5px; font-weight: 600; line-height: 1.1; border: 1px solid var(--rule); border-radius: 999px; white-space: nowrap; text-decoration: none; vertical-align: middle; }
  .cn-sh-donate:hover { border-color: var(--accent); background: #f4f7fa; text-decoration: none; }
  /* Credibility badge: independent transparency/accreditation credential, slate
     chrome (never maroon), sourced link. A badge, not a score. */
  .cn-sh-cred { display: inline-flex; align-items: center; gap: 2px; padding: 1px 7px; font-size: 11.5px; font-weight: 600; color: var(--accent); background: #eef2f7; border: 1px solid #d6e0ea; border-radius: 4px; white-space: nowrap; text-decoration: none; vertical-align: 1px; }
  .cn-sh-cred:hover { border-color: var(--accent); text-decoration: none; }
  .cn-sh-note { margin: 10px 0 0; font-size: 12.5px; color: var(--muted); line-height: 1.5; }
"""


def render_scorecard_rows() -> str:
    """Compute one HTML <tr> per metric showing Muslim/Hindu/All and gap vs
    reference, sorted by relative gap size (largest first). Cross-unit
    comparability comes from |muslim − comparator| / comparator — a 9.8pp
    gap on a 14.23% population baseline beats a 4.4pp gap on a 73% literacy
    baseline. Metrics with no usable comparator (muslim-only cards and the
    pure-count incident counters) land at the bottom."""
    rows: list[tuple[tuple[int, float], str]] = []
    for cluster, mid, name, unit, ref, higher_better in SCORECARD_SPEC:

        # Special case: time-series count metrics (communal-incidents-govt + -civic)
        if mid in ("communal-incidents-govt", "communal-incidents-civic"):
            data = load_metric(mid)
            if not data:
                continue
            latest = max(data, key=lambda r: int(r["year"]))
            val = int(float(latest["value"]))
            year = latest["year"]
            row_html = (
                f'<tr>'
                f'<td>{html.escape(name)}</td>'
                f'<td>{year}</td>'
                f'<td colspan="3" style="text-align:left">{val:,} (national aggregate)</td>'
                f'<td class="gap-neutral">{"NCRB tally; civic counts higher" if mid == "communal-incidents-govt" else "IHL: hate speech events, not riots"}</td>'
                f'</tr>'
            )
            rows.append(((1, 0.0), row_html))
            continue

        # Special case: ls-share / mla-share — national row, gap vs 14.23% pop share.
        # ls-share reads in absolute seats (Commit FW); mla-share stays a share
        # (its aggregate spans assemblies of different sizes).
        if mid in ("ls-share", "mla-share"):
            data = load_metric(mid)
            # Filter to national row for the latest year
            nat = [r for r in data if r["geography_level"] == "national"]
            latest = max(nat, key=lambda r: int(r["year"])) if nat else None
            if latest is None:
                continue
            m_val = float(latest["value"])
            year = latest["year"]
            gap = m_val - MUSLIM_POP_SHARE
            seats = _ls_seats() if mid == "ls-share" else []
            if seats:
                mps, total = seats[-1][1], seats[-1][2]
                parity = round(MUSLIM_POP_SHARE / 100 * total)
                val_cell = f"{mps} of {total} seats"
                gap_cell = f"{mps - parity:+d} seats vs {parity}-seat parity (14.2% pop)"
            else:
                sign = "+" if gap > 0 else ""
                val_cell = f"{_round_str(m_val, 1)}%"
                gap_cell = f"{sign}{_round_str(gap, 1)}pp vs {_round_str(MUSLIM_POP_SHARE, 1)}% pop"
            row_html = (
                f'<tr>'
                f'<td>{html.escape(name)}</td>'
                f'<td>{year}</td>'
                f'<td>{val_cell}</td>'
                f'<td>n/a</td>'
                f'<td>n/a</td>'
                f'<td class="{"gap-bad" if gap < 0 else "gap-good"}">{gap_cell}</td>'
                f'</tr>'
            )
            rows.append(((0, -abs(gap) / MUSLIM_POP_SHARE), row_html))
            continue

        # National rows for the LATEST year only — without this filter,
        # canonical files sorted year-DESC (e.g. imr.csv) would leak older
        # values into the dict and the row would compare across years.
        nat = [r for r in load_metric(mid) if r["geography_level"] == "national"]
        if not nat:
            continue
        latest_year = max(int(r["year"]) for r in nat)
        year = str(latest_year)
        by_rel = {r["religion"]: float(r["value"])
                  for r in nat if int(r["year"]) == latest_year}
        m_val = by_rel.get("muslim")
        h_val = by_rel.get("hindu")
        a_val = by_rel.get("all")
        muslim_str = fmt_num(m_val, unit) if m_val is not None else "n/a"
        hindu_str = fmt_num(h_val, unit) if h_val is not None else "n/a"
        all_str = fmt_num(a_val, unit) if a_val is not None else "n/a"

        # Gap computation (display) and sort key (cross-unit relative gap).
        gap_str = "n/a"
        gap_class = "gap-neutral"
        sort_key: tuple[int, float] = (1, 0.0)
        if ref in ("hindu", "all"):
            comp_val = h_val if ref == "hindu" else a_val
            if m_val is not None and comp_val is not None:
                diff = m_val - comp_val
                sign = "+" if diff > 0 else ""
                gap_str = f"{sign}{_round_str(diff, _disp_dp(unit))}"
                if unit == "percent":
                    gap_str += "pp vs " + ("Hindu" if ref == "hindu" else "all communities")
                # Class based on direction
                if higher_better is True:
                    gap_class = "gap-bad" if diff < 0 else ("gap-good" if diff > 0 else "gap-neutral")
                elif higher_better is False:
                    gap_class = "gap-bad" if diff > 0 else ("gap-good" if diff < 0 else "gap-neutral")
                else:
                    gap_class = "gap-neutral"
                # Sort key uses relative gap so different units compare fairly.
                # comp_val can be 0 for edge-case metrics; guard with max().
                sort_key = (0, -abs(diff) / max(abs(comp_val), 1e-9))
        elif mid == "pop-share":
            gap_str = "baseline"
            gap_class = "gap-neutral"

        row_html = (
            f'<tr>'
            f'<td>{html.escape(name)}</td>'
            f'<td>{year}</td>'
            f'<td>{html.escape(muslim_str)}</td>'
            f'<td>{html.escape(hindu_str)}</td>'
            f'<td>{html.escape(all_str)}</td>'
            f'<td class="{gap_class}">{html.escape(gap_str)}</td>'
            f'</tr>'
        )
        rows.append((sort_key, row_html))
    rows.sort(key=lambda kv: kv[0])
    return "\n    ".join(html_row for _, html_row in rows)


def _and_join(items: list[str]) -> str:
    """English-join a short list with an Oxford comma. ['A','B','C'] -> 'A, B, and C'."""
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def _compute_headline_stats() -> dict:
    """Walk carded metrics and return (n_behind, n_ahead, n_total_comparable,
    top_behind_names, top_ahead_names) for the headline-finding paragraph.

    'Behind' counts a metric whose Muslim value is on the bad side of polarity
    (higher_is_better True/False), OR where Muslim falls below MUSLIM_POP_SHARE
    on the representation metrics (ls-share / mla-share — the framing is "vs
    population share"). Muslim-only cards and the pure-count incident counters
    are excluded from the count because they have no directional comparator."""
    behind: list[tuple[float, str]] = []   # (abs_relative_gap, short_label)
    ahead: list[tuple[float, str]] = []
    for _cluster, mid, label, _unit, _ref, higher_better in SCORECARD_SPEC:
        # No comparator → skip from the count entirely.
        if mid in ("communal-incidents-govt", "communal-incidents-civic"):
            continue
        if mid in ("pop-share", "district-concentration-top100"):
            continue
        # Representation metrics compare vs population share, not vs all-India.
        if mid in ("ls-share", "mla-share"):
            rows = [r for r in load_metric(mid) if r["geography_level"] == "national"]
            if not rows:
                continue
            latest = max(rows, key=lambda r: int(r["year"]))
            val = float(latest["value"])
            gap = val - MUSLIM_POP_SHARE
            sev = abs(gap) / MUSLIM_POP_SHARE
            (behind if gap < 0 else ahead).append((sev, label))
            continue
        # Default: compare Muslim to all-India (preferred) or Hindu. Use
        # _nat_by_religion so the comparison is within a single year (avoids
        # the multi-year-collision bug that bit the old scorecard helper).
        by_rel = _nat_by_religion(mid)
        m_val = by_rel.get("muslim")
        comp_val = by_rel.get("all") if by_rel.get("all") is not None else by_rel.get("hindu")
        if m_val is None or comp_val is None or higher_better is None:
            continue
        diff = m_val - comp_val
        is_behind = (diff < 0 and higher_better) or (diff > 0 and not higher_better)
        is_ahead = (diff > 0 and higher_better) or (diff < 0 and not higher_better)
        sev = abs(diff) / max(abs(comp_val), 1e-9)
        if is_behind:
            behind.append((sev, label))
        elif is_ahead:
            ahead.append((sev, label))
    behind.sort(reverse=True)
    ahead.sort(reverse=True)
    return {
        "n_behind": len(behind),
        "n_ahead": len(ahead),
        "n_total_comparable": len(behind) + len(ahead),
        "top_behind_names": [n for _, n in behind[:3]],
        "top_ahead_names": [n for _, n in ahead[:3]],
    }


TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{site_title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="{site_description}">
<link rel="canonical" href="{site_url}/">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="icon" href="/favicon.ico" sizes="32x32">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="theme-color" content="#fafaf7">
<meta property="og:title" content="{site_title}">
<meta property="og:description" content="{site_description}">
<meta property="og:url" content="{site_url}/">
<meta property="og:type" content="website">
<meta property="og:image" content="{site_url}/og/default.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="muslimdata.in: the state of Muslim India, in data. {n_metrics} indicators with Hindu and all-India comparison baselines.">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{site_title}">
<meta name="twitter:description" content="{site_description}">
<meta name="twitter:image" content="{site_url}/og/default.png">
{home_jsonld}
<script src="/js/chart.umd.min.js" integrity="sha384-e6nUZLBkQ86NJ6TVVKAeSaK8jWa3NhkYWZFomE39AvDbQWeie9PlQqM3pmYW5d1g"></script>
<script src="js/analytics.js" defer></script>
<style>
  :root {
    --fg: #1a1a1a;
    --muted: #555;
    --bg: #fafaf7;
    --card: #ffffff;
    --rule: #e6e3da;
    --muslim: #7b1d22;  /* Muslim data series + the headline Muslim figure */
    --hindu:  #b76a2b;
    --all:    #5a6a5d;
    --accent: #2c5f8a;  /* UI accent: links, emphasis, hover, active, focus */
  }
  * { box-sizing: border-box; }
  body {
    font: 15px/1.55 -apple-system, BlinkMacSystemFont, "SF Pro Text",
          "Helvetica Neue", Arial, sans-serif;
    color: var(--fg); background: var(--bg);
    margin: 0; padding: 0;
  }
  .page { max-width: 1280px; margin: 0 auto; padding: 32px 24px 80px; }
  h1 { font-size: 32px; margin: 0 0 12px; letter-spacing: -0.015em; line-height: 1.2; }
  .masthead { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px 16px; margin-bottom: 14px; padding-bottom: 10px; border-bottom: 1px solid var(--rule); }
  .masthead-brand { font-size: 14px; font-weight: 600; color: var(--fg); text-decoration: none; letter-spacing: -0.01em; }
  .masthead-brand:hover { color: var(--accent); }
  .masthead-brand:hover { text-decoration: underline; }
  .masthead-nav { display: flex; gap: 14px; margin-right: auto; margin-left: 24px; }
  .masthead-nav a { font-size: 14px; color: var(--fg); text-decoration: none; font-weight: 500; }
  .masthead-nav a:hover { color: var(--accent); }
  .masthead-meta { margin: 0; font-size: 12px; color: var(--muted); }
  .masthead-meta a { color: var(--muted); }
  .headline-finding { font-size: 16px; line-height: 1.55; color: var(--fg); margin: 0 0 24px; max-width: 70em; }
  .headline-finding em { font-style: normal; color: var(--accent); font-weight: 600; }
  .preamble-note { font-size: 14px; line-height: 1.5; color: var(--muted); margin: 0 0 22px; max-width: 64em; }
  .preamble-note b { color: var(--fg); font-weight: 600; }
  .preamble-note a { color: var(--accent); text-decoration: none; font-weight: 500; white-space: nowrap; }
  .preamble-note a:hover { text-decoration: underline; }
  /* "Watch a tour" hero CTA: slate-blue chrome (NOT maroon), jumps to the
     About-page video and auto-plays it (see /about/?autoplay=1#tour). */
  .hero-cta-row { margin: 0 0 26px; }
  .tour-cta { display: inline-flex; align-items: center; gap: 8px; background: var(--accent); color: #fff; font-size: 14px; font-weight: 600; text-decoration: none; padding: 9px 16px; border-radius: 7px; border: 1px solid var(--accent); transition: background .12s ease, transform .12s ease; }
  .tour-cta:hover { background: #234c70; border-color: #234c70; transform: translateY(-1px); }
  .tour-cta:focus-visible { outline: none; box-shadow: 0 0 0 3px rgba(44,95,138,.35); }
  .tour-cta svg { width: 14px; height: 14px; fill: currentColor; }
  .compare-toggle {
    display: inline-flex; align-items: center; gap: 8px; margin: 6px 0 20px;
    padding: 6px 10px 6px 14px; border: 1px solid var(--rule); border-radius: 999px;
    background: var(--card); font-size: 12px;
  }
  .compare-toggle-label { color: var(--muted); }
  .compare-toggle-btn {
    border: 1px solid var(--rule); background: var(--bg); color: var(--fg);
    font-size: 12px; font-weight: 500; padding: 4px 12px; border-radius: 999px;
    cursor: pointer; transition: background .15s, border-color .15s, color .15s;
  }
  .compare-toggle-btn:hover { border-color: var(--accent); color: var(--accent); }
  .compare-toggle-btn.active {
    background: var(--accent); border-color: var(--accent); color: #fff;
  }
  /* Jump chips (FS): one slim row naming the five sections - the page is a
     ~15-screen scroll on mobile and previously had no wayfinding at all.
     Sticky only on small screens; a static row is enough at desktop. */
  .section-nav {
    display: flex; flex-wrap: wrap; gap: 8px; margin: 0 0 18px;
  }
  .section-chip {
    display: inline-flex; align-items: center; padding: 5px 14px;
    border: 1px solid var(--rule); border-radius: 999px; background: var(--card);
    color: var(--accent); font-size: 12.5px; font-weight: 500;
    text-decoration: none; white-space: nowrap;
  }
  .section-chip:hover { border-color: var(--accent); }
  .cluster-header { scroll-margin-top: 14px; }
  @media (max-width: 720px) {
    .section-nav {
      position: sticky; top: 0; z-index: 40; flex-wrap: nowrap;
      overflow-x: auto; -webkit-overflow-scrolling: touch;
      margin: 0 -16px 18px; padding: 10px 16px;
      background: var(--bg); border-bottom: 1px solid var(--rule);
      scrollbar-width: none;
    }
    .section-nav::-webkit-scrollbar { display: none; }
    .section-chip { min-height: 44px; }
    /* Anchored section headers land below the sticky chip row. */
    .cluster-header { scroll-margin-top: 64px; }
    /* Reclaim side margin on small Android screens for wider charts + text. */
    .page { padding-left: 16px; padding-right: 16px; }
  }
  /* Back-to-top (FS): appears after two screens, quiet slate circle. */
  #back-top {
    position: fixed; right: 18px; bottom: 18px; z-index: 60;
    width: 44px; height: 44px; border-radius: 50%;
    border: 1px solid var(--rule); background: var(--card); color: var(--accent);
    font-size: 18px; line-height: 1; cursor: pointer;
    opacity: 0; visibility: hidden; transform: translateY(6px);
    transition: opacity .2s, visibility .2s, transform .2s;
    box-shadow: 0 1px 4px rgba(0,0,0,.08);
  }
  #back-top.show { opacity: 1; visibility: visible; transform: none; }
  #back-top:hover { border-color: var(--accent); }
  /* Smooth in-page jumps, except for visitors who minimise motion (the
     reduced-motion block below also forces scroll-behavior back to auto). */
  html { scroll-behavior: smooth; }
  /* Collapsed "About this measurement" in the modal: the whole block (technical
     definition + methodology + provenance) sits one quiet disclosure away,
     closed by default. Landing pages render the same content fully expanded. */
  .method-more { margin: 10px 0 0; }
  .method-more > summary {
    cursor: pointer; color: var(--accent); font-size: 14px; font-weight: 600;
    list-style: none; display: inline-flex; align-items: center; gap: 6px;
    min-height: 44px;
  }
  .method-more > summary::-webkit-details-marker { display: none; }
  .method-more > summary::before { content: "▸"; font-size: 13px; line-height: 1; transition: transform .15s; }
  .method-more[open] > summary::before { transform: rotate(90deg); }
  .method-more[open] > summary { margin-bottom: 6px; }
  .method-para { margin-top: 8px; }
  /* Compare-toggle feedback (FS): tint the freshly swapped pills so the
     toggle visibly does something. Killed by the reduced-motion block. */
  @keyframes compFlash {
    0% { background-color: rgba(44, 95, 138, .14); }
    100% { background-color: transparent; }
  }
  .card-comp.comp-flash { animation: compFlash .8s ease-out; }
  /* "Open" vs "Tap" in the intro CTA, by pointer capability. */
  .if-touch { display: none; }
  @media (hover: none) and (pointer: coarse) {
    .if-hover { display: none; }
    .if-touch { display: inline; }
    /* 65+/touch: give interactive chrome a comfortable tap target (~44px). */
    .section-chip { min-height: 44px; }
    .masthead-nav a { padding: 8px 0; }
    .compare-toggle-btn { padding: 10px 16px; }
    .cn-sh-donate { min-height: 44px; padding: 6px 16px; }
    .scorecard-table th.sortable, .sortable-table th.sortable { padding-top: 12px; padding-bottom: 12px; }
  }
  /* Default: hide vs-Hindu pills. The compare toggle adds .compare-hindu to
     <body>, which swaps which alternate is shown. */
  .card-comp[data-comp-type="vs-hindu"] { display: none; }
  body.compare-hindu .card-comp[data-comp-type="vs-all"] { display: none; }
  body.compare-hindu .card-comp[data-comp-type="vs-hindu"] { display: block; }
  /* A metric with no Hindu figure (e.g. AISHE higher-ed GER) would otherwise go
     blank in "Hindu only" mode; keep its all-India gap visible as a fallback. */
  body.compare-hindu .card-comp[data-comp-type="vs-all"][data-comp-fallback] { display: block; }
  h2 { font-size: 20px; margin: 0 0 4px; letter-spacing: -0.01em; font-weight: 600; }
  .methodology {
    font-size: 12.5px; color: var(--muted); margin: 14px 0 0;
    border-left: 3px solid var(--rule); padding-left: 12px;
  }
  details {
    margin-top: 14px; border-top: 1px dashed var(--rule); padding-top: 12px;
  }
  details summary {
    cursor: pointer; font-size: 13px; color: var(--muted);
    list-style: none; user-select: none;
  }
  details summary::before {
    content: "▸ ";
    display: inline-block; transition: transform 0.15s;
  }
  details[open] summary::before { content: "▾ "; }
  table {
    width: 100%; border-collapse: collapse; margin-top: 12px;
    font-size: 13px; font-feature-settings: "tnum";
  }
  th, td {
    text-align: right; padding: 6px 10px;
    border-bottom: 1px solid var(--rule);
  }
  th:first-child, td:first-child { text-align: left; }
  th { font-weight: 600; color: var(--muted); font-size: 12px;
       text-transform: uppercase; letter-spacing: 0.04em; }
  .cluster-header {
    font-size: 15px; font-weight: 600; color: var(--fg);
    letter-spacing: -0.005em;
    margin: 32px 0 6px; padding: 6px 0 0;
    border-top: 1px solid var(--rule);
  }
  .cluster-intro {
    margin: 0 0 14px; max-width: 70em;
    font-size: 14px; color: var(--muted); line-height: 1.5;
  }
  /* Scorecard moved below the cards (Commit BP); collapsed-by-default
     <details> wrapper so a new visitor sees the card story first and the
     dense table view is one click away for power users. */
  .scorecard-details {
    margin: 40px 0 24px;
    border: 1px solid var(--rule); border-radius: 8px;
    background: var(--card);
  }
  .scorecard-details summary {
    list-style: none; cursor: pointer;
    padding: 14px 18px;
    display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap;
    border-radius: 8px;
  }
  .scorecard-details summary::-webkit-details-marker { display: none; }
  .scorecard-details summary::before {
    content: "▸"; color: var(--accent); font-size: 14px;
    margin-right: 4px; transition: transform 0.15s;
    display: inline-block;
  }
  .scorecard-details[open] summary::before { content: "▾"; }
  .scorecard-details summary:hover { background: #faf7f0; }
  .scorecard-summary-title { font-size: 16px; font-weight: 600; color: var(--fg); }
  .scorecard-summary-detail { font-size: 13px; color: var(--muted); }
  .scorecard-content { padding: 4px 18px 18px; }
  .scorecard table { font-size: 13px; }
  .scorecard-table tbody tr:hover { background: #faf7f0; }
  .scorecard-search-wrap { margin-top: 10px; }
  .scorecard-search {
    width: 100%; max-width: 320px;
    padding: 7px 12px; font-size: 13px; font-family: inherit;
    border: 1px solid var(--rule); border-radius: 6px; background: var(--card);
    color: var(--fg);
  }
  .scorecard-search:focus { outline: 2px solid var(--accent); outline-offset: 1px; border-color: var(--accent); }
  .scorecard-search::placeholder { color: var(--muted); }
  .scorecard-table tbody tr.search-hidden { display: none; }
  .scorecard-table th.sortable {
    cursor: pointer; user-select: none;
  }
  .scorecard-table th.sortable:hover { color: var(--accent); }
  .scorecard-table th.sortable::after {
    content: " ⇅"; font-size: 10px; color: var(--rule);
  }
  .scorecard-table th.sorted-asc::after { content: " ↑"; color: var(--accent); }
  .scorecard-table th.sorted-desc::after { content: " ↓"; color: var(--accent); }
  /* Generic sortable tables (e.g. the top-100 districts drill-down). Click a
     header to sort; numeric columns carry data-sort raw values so "4.71M" /
     "502k" sort by magnitude, not string. */
  .sortable-table th.sortable { cursor: pointer; user-select: none; white-space: nowrap; }
  .sortable-table th.sortable:hover { color: var(--accent); }
  .sortable-table th.sortable::after { content: " ⇅"; font-size: 9px; color: var(--muted); }
  .sortable-table th.sorted-asc::after { content: " ↑"; color: var(--accent); }
  .sortable-table th.sorted-desc::after { content: " ↓"; color: var(--accent); }
  /* By-state magnitude bars (FH): the label column hugs the state names and
     the featured column is a left-anchored bar with its value at the bar end
     (the card hbar grammar), so the bar starts right after the name instead
     of leaving a dead band between names and right-aligned values. */
  .state-bar-table th:first-child, .state-bar-table td:first-child { width: 1%; white-space: nowrap; }
  th.tbar-head { text-align: left; }
  td.tbar-cell { text-align: left; white-space: nowrap; }
  .tbar { display: inline-block; height: 13px; background: rgba(123,29,34,.16); border-radius: 2px; vertical-align: -2px; }
  .tbar-val { margin-left: 6px; }
  /* Paired row bars on one scale: maroon subject over grey context. Fixed
     width: a %-width here makes the table's auto layout overflow its
     container (phantom horizontal scroll in the modal). */
  .tbar-duo { display: inline-block; width: 200px; max-width: 100%; vertical-align: middle; }
  .tbar-duo .tbar-rep { display: block; height: 7px; background: rgba(123,29,34,.55); border-radius: 2px; }
  .tbar-duo .tbar-pop { display: block; height: 7px; background: rgba(85,85,85,.38); border-radius: 2px; margin-top: 2px; }
  @media (max-width: 640px) { .tbar-duo { width: 120px; } }
  .scorecard-table .gap-bad { color: var(--negative); font-weight: 600; }
  .scorecard-table .gap-good { color: var(--positive); font-weight: 600; }
  .scorecard-table .gap-neutral { color: var(--muted); }
  /* --- Gap dumbbell strip above by-sex / urban-vs-rural tables --- */
  .gap-chart { margin: 2px 0 18px; }
  .gap-legend { display: flex; gap: 14px; align-items: center; font-size: 11.5px; color: var(--muted); margin-bottom: 16px; flex-wrap: wrap; }
  .gap-legend .k { display: inline-flex; align-items: center; gap: 5px; }
  .gap-legend .gd-o { width: 10px; height: 10px; border-radius: 50%; border: 2px solid var(--muted); box-sizing: border-box; }
  .gap-legend .gd-f { width: 10px; height: 10px; border-radius: 50%; background: var(--muted); }
  .gap-legend .gd-m { width: 11px; height: 11px; border-radius: 50%; background: var(--muslim); }
  .gap-row { display: flex; align-items: center; margin-bottom: 15px; }
  .gap-row .lbl { width: 104px; flex: none; font-size: 12.5px; padding-right: 10px; text-align: right; color: #333; }
  .gap-track { position: relative; flex: 1; height: 16px; }
  .gap-conn { position: absolute; top: 7px; height: 2px; border-radius: 1px; }
  .gap-dot { position: absolute; top: 2px; width: 12px; height: 12px; margin-left: -6px; border-radius: 50%; box-sizing: border-box; }
  .gap-dot.open { background: var(--card); border: 2px solid; }
  .gap-val { position: absolute; top: -14px; transform: translateX(-50%); font-size: 11px; font-weight: 500; white-space: nowrap; }
  /* Near-parity pairs: labels flip to the outer sides of their dots, centred
     on the dot row, so the two values never collide. */
  .gap-val.side-l { transform: translateX(-100%); margin-left: -9px; top: 1px; }
  .gap-val.side-r { transform: none; margin-left: 9px; top: 1px; }
  .gap-axis { display: flex; justify-content: space-between; font-size: 11px; color: var(--muted); border-top: 1px solid var(--rule); padding-top: 4px; margin: 2px 0 0 104px; }
  /* --- Working-vs-looking composition strip (lfpr-15plus "Working vs looking" tab) --- */
  .ws-chart { margin: 2px 0 18px; }
  .ws-legend { display: flex; gap: 14px; align-items: center; font-size: 11.5px; color: var(--muted); margin-bottom: 16px; flex-wrap: wrap; }
  .ws-legend .k { display: inline-flex; align-items: center; gap: 5px; }
  .ws-sw { width: 11px; height: 11px; border-radius: 2px; box-sizing: border-box; flex: none; }
  .ws-sw.work { background: var(--muslim); }
  .ws-sw.look { background: #cd9a9c; }
  .ws-sw.out { background: #ece7e7; border: 1px solid #d9d2d2; }
  .ws-row { display: flex; align-items: center; margin-bottom: 11px; }
  .ws-row .lbl { width: 104px; flex: none; font-size: 12.5px; padding-right: 10px; text-align: right; color: #333; }
  .ws-track { position: relative; flex: 1; height: 17px; border-radius: 3px; overflow: hidden; }
  .ws-work, .ws-look { position: absolute; top: 0; height: 100%; }
  .ws-work { left: 0; }
  .ws-val { width: 48px; flex: none; padding-left: 10px; font-size: 12px; font-weight: 500; white-space: nowrap; text-align: right; }
  footer {
    margin-top: 40px; padding-top: 16px; border-top: 1px solid var(--rule);
    color: var(--muted); font-size: 12px;
  }
  footer code {
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    background: #efece4; padding: 1px 5px; border-radius: 3px;
  }
  /* --- Card grid (Hawaii-Dashboard-style rollout) --- */
  :root {
    --positive: #065F46; --negative: #991B1B; --neutral: #555555;
    --radius: 8px; --radius-pill: 999px;
    --shadow-card: 0 4px 14px rgba(0,0,0,.09);
    --t-2xs: .75rem; --t-xs: .75rem; --t-sm: .82rem; --t-base: .88rem;
  }
  .cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); align-items: stretch; gap: 16px; margin-bottom: 8px; }
  .card {
    background: var(--card); border: 1px solid var(--rule); border-radius: var(--radius);
    padding: 18px 18px 14px; display: flex; flex-direction: column;
    transition: border-color .15s, box-shadow .15s, transform .15s;
  }
  .card:hover { border-color: var(--accent); box-shadow: var(--shadow-card); transform: translateY(-2px); }
  .card:focus-within { outline: 2px solid var(--accent); outline-offset: 2px; }
  .card-metric { font-size: 15px; font-weight: 600; color: var(--fg); margin-bottom: 4px; line-height: 1.3; }
  /* The title link (crawlable path to /m/{id}/) must render exactly like the
     plain heading it replaced: inherit colour, never underline. In the modal
     the same node is reused as the dialog title, where a link to the page you
     are already reading would be noise, so it is inert there. */
  .card-metric a { color: inherit; text-decoration: none; }
  .modal-body .card-metric a { pointer-events: none; }
  /* The plain-English definition stays OFF the card face (minimalism: label +
     number + chart tell the story; the paragraph waits in the modal lead). */
  .cards .card-plain { display: none; }
  .modal-body .card-plain { display: block; font-size: 14px; color: var(--fg); margin: 0 0 16px; line-height: 1.55; max-width: 56em; }
  .card-hero { display: flex; align-items: baseline; gap: 6px; margin-bottom: 6px; flex-wrap: wrap; }
  .card-value { font-size: 1.7rem; font-weight: 700; letter-spacing: -.02em; color: var(--muslim); font-feature-settings: "tnum"; }
  .card-unit, .card-year { font-size: var(--t-sm); color: var(--muted); font-weight: 500; }
  .card-polarity {
    font-size: 11px; color: var(--muted); margin: -2px 0 8px;
    font-weight: 500; letter-spacing: 0.01em; text-transform: uppercase;
  }
  .card-polarity span { color: var(--positive); margin-right: 2px; font-weight: 600; }
  .card-polarity.polarity-down span { color: var(--positive); }
  .card-expand {
    position: absolute; top: 12px; right: 14px;
    font-size: 15px; color: var(--muted); pointer-events: none;
    transition: color .15s;
  }
  .card { position: relative; }
  .card:hover .card-expand { color: var(--accent); }
  .modal-body .card-expand { display: none; }
  .card-method { display: none; }
  .modal-body .card-method { display: block; margin-top: 16px; }
  /* The "About this measurement" chip is a self-bounded bordered box, so it
     needs no rule hugging it: strip the generic .card-details top border/pad
     that would otherwise stack an extra line above it. */
  .modal-body .card-method .method-more { margin-top: 0; border-top: 0; padding-top: 0; }
  .modal-body .card-method p {
    margin: 0 0 10px; font-size: 14px; color: var(--fg); line-height: 1.55;
    max-width: 56em; white-space: normal;
  }
  .modal-body .card-method b { color: var(--accent); font-weight: 600; }
  .view-provenance, .card-reproduce { font-size: 12px; color: var(--muted); line-height: 1.5; margin: 10px 0 0; }
  .view-provenance b, .card-reproduce b { color: var(--fg); font-weight: 600; }
  .view-provenance a, .card-reproduce a { color: var(--accent); text-decoration: none; }
  .view-provenance a:hover, .card-reproduce a:hover { text-decoration: underline; }
  /* "How to reproduce" tier tag (read / computed / microdata / hand-compiled):
     slate chrome only - never maroon (Muslim series) or green/red (polarity). */
  .repro-tier { display: inline-block; font-size: 11px; font-weight: 700; letter-spacing: .04em; text-transform: uppercase; padding: 1px 6px; border-radius: 4px; margin-right: 6px; vertical-align: 1.5px; background: #eef2f7; color: var(--accent); border: 1px solid #d6e0ea; white-space: nowrap; }
  .card-chartwrap { width: 100%; margin: 2px 0 4px; position: relative; }
  .card-chartscroll { width: 100%; margin: 2px 0 4px; overflow-y: auto; overflow-x: hidden; border: 1px solid var(--rule); border-radius: 4px; }
  .card-chartscroll .card-chartwrap { margin: 0; }
  .card-comparisons { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-top: auto; padding-top: 10px; border-top: 1px solid var(--rule); }
  .card-comp { text-align: center; padding: 5px 4px; border-radius: 6px; }
  .comp-label { font-size: var(--t-xs); color: var(--muted); font-weight: 500; margin-bottom: 2px; }
  .comp-verdict { font-size: var(--t-base); font-weight: 700; font-feature-settings: "tnum"; }
  .comp-detail { font-size: var(--t-2xs); color: var(--muted); margin-top: 1px; }
  .card-comp.good .comp-verdict { color: var(--positive); }
  .card-comp.bad .comp-verdict { color: var(--negative); }
  .card-comp.neutral .comp-verdict, .card-comp.mid .comp-verdict { color: var(--neutral); }
  .comp-note { grid-column: 1 / -1; text-align: left; font-size: var(--t-xs); color: var(--muted); line-height: 1.45; }
  /* Kicker line above the note (e.g. "the top 10 districts alone hold 14%"):
     full width, accent-coloured, the card's punchiest single takeaway. */
  .comp-kicker { grid-column: 1 / -1; text-align: left; font-size: var(--t-sm); color: var(--accent); font-weight: 600; line-height: 1.4; margin-bottom: 4px; }
  .card-foot { margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--rule); display: flex; justify-content: space-between; align-items: center; gap: 8px; font-size: var(--t-2xs); color: var(--muted); }
  .card-foot a { color: var(--accent); text-decoration: none; font-weight: 500; }
  .card-foot a:hover { text-decoration: underline; }
  .card details { margin-top: 10px; border-top: 1px dashed var(--rule); padding-top: 8px; }
  .card details summary { font-size: var(--t-xs); }
  .card details table { font-size: 12px; }
  /* Within a card, lift the disclosure summary so visitors don't pass by the
     "Top 100 districts" / "Full state data" drill-downs. Accent color + a
     subtle background; same chevron rotates when [open]. */
  .card details {
    margin-top: 12px; border-top: 1px solid var(--rule); padding-top: 10px;
  }
  .card details summary {
    cursor: pointer; user-select: none; list-style: none;
    color: var(--accent); font-weight: 600; font-size: var(--t-xs);
    padding: 6px 10px; background: var(--bg);
    border: 1px solid var(--rule); border-radius: var(--radius);
    display: inline-flex; align-items: center; gap: 4px;
    transition: background 0.15s, border-color 0.15s;
  }
  .card details summary::-webkit-details-marker { display: none; }
  .card details summary::before { content: ""; }  /* override the global "▸ "; we use ::after instead */
  .card details summary:hover { background: #fff7f0; border-color: var(--accent); }
  .card details summary::after {
    content: "↓"; font-size: 11px; display: inline-block; transition: transform 0.15s;
  }
  .card details[open] summary::after { transform: rotate(180deg); }
  .scroll-table { max-height: 320px; overflow-y: auto; border: 1px solid var(--rule); border-radius: 4px; margin-top: 8px; }
  .scroll-table table { margin-top: 0; }
  .scroll-table thead th {
    position: sticky; top: 0; background: var(--card);
    border-bottom: 1px solid var(--rule); font-size: 11px;
  }
  .scroll-table td { padding: 4px 8px; font-size: 12px; }
  /* Horizontal scroll wrapper for the scorecard table so the table can stay
     wide enough to show every column without forcing horizontal scroll on the
     whole page (which broke the mobile layout). */
  .scorecard-scroll { overflow-x: auto; -webkit-overflow-scrolling: touch; }
  /* Phablet / small-tablet band: between the single-column mobile layout and
     the width where the auto-fill grid naturally fits two 330px columns, the
     grid would otherwise show one over-wide stretched column. Force two. */
  @media (min-width: 561px) and (max-width: 767px) {
    .cards { grid-template-columns: 1fr 1fr; }
  }
  @media (max-width: 560px) {
    .cards { grid-template-columns: 1fr; }
    h1 { font-size: 24px; }
    .headline-finding { font-size: 16px; }
    .masthead { gap: 6px 12px; }
    .masthead-nav { margin-left: 0; gap: 10px; }
    .masthead-nav a { padding: 12px 4px; min-height: 44px; display: inline-flex; align-items: center; }
    .compare-toggle { flex-wrap: wrap; padding: 8px 12px; }
    .compare-toggle-label { width: 100%; margin-bottom: 4px; }
    .compare-toggle-btn { padding: 0 16px; font-size: 13px; min-height: 44px; }
    .scorecard-search { padding: 0 14px; font-size: 14px; min-height: 44px; }
    .scorecard-table { font-size: 13px; }
    .scorecard-table th, .scorecard-table td { padding: 6px 4px; }
    /* Section intros: keep at the desktop size on mobile for 60+ legibility. */
    .cluster-intro { font-size: 14px; }
    /* On narrow cards the pill row gets tight, so tighten typography and
       pad. (The comparator value lives on the small verdict line since FS;
       labels are short again.) */
    .comp-label { font-size: 12px; line-height: 1.2; }
    .comp-verdict { font-size: 12.5px; }
    .comp-detail { font-size: 12px; }
    .card-comp { padding: 4px 3px; }
    /* Modal actions: 4 buttons (prev, next, share, close) need to fit at
       375px. Hide text labels on the prev/next/share buttons, leaving
       chevrons + share-icon as compact controls. */
    .modal-share-label { display: none; }
    .modal-share { padding: 0; gap: 0; min-width: 44px; }
  }

  /* Modal: click any card to open a larger view of the same chart. */
  .cards .card { cursor: pointer; }
  .modal-overlay {
    position: fixed; inset: 0; z-index: 1000;
    background: rgba(20, 20, 20, 0.5);
    overflow-y: auto;
    padding: 40px 20px;
  }
  .modal-overlay[hidden] { display: none; }
  .modal {
    background: var(--card); border-radius: var(--radius);
    max-width: 920px; width: 100%; margin: 0 auto;
    position: relative; padding: 32px 36px 28px;
    box-shadow: 0 24px 60px rgba(0, 0, 0, 0.28);
  }
  .modal-actions {
    position: absolute; top: 12px; right: 12px; z-index: 2;
    display: flex; gap: 6px; align-items: center;
  }
  .modal-close, .modal-share {
    border-radius: 6px; cursor: pointer; padding: 0;
    -webkit-appearance: none; appearance: none;
    line-height: 1; white-space: nowrap;
    transition: background .15s, border-color .15s, color .15s;
    display: inline-flex; align-items: center; justify-content: center;
  }
  .modal-close {
    width: 44px; height: 44px; font-size: 22px;
    background: var(--card); border: 1px solid var(--rule); color: var(--muted);
  }
  .modal-close:hover { background: var(--bg); border-color: var(--accent); color: var(--accent); }
  /* Share = a solid slate-blue primary button (Hawaii-dashboard style), white
     icon + label. It is UI chrome, so accent, never maroon. */
  .modal-share {
    height: 44px; padding: 0 16px; gap: 7px; font-size: 13px; font-weight: 600;
    background: var(--accent); border: 1px solid var(--accent); color: #fff;
  }
  .modal-share svg { stroke: #fff; }
  .modal-share:hover { background: #234c70; border-color: #234c70; }
  /* Inside the modal body, the cloned card sheds its card styling and the
     chart wrapper expands to use the larger real estate. */
  .modal-body .card {
    padding: 0; border: none; box-shadow: none; cursor: default; position: static;
  }
  .modal-body .card:hover {
    border: none; box-shadow: none; transform: none;
  }
  /* Charts grow in the modal - EXCEPT scroll-contained tall charts
     (.chartwrap-scrolled, e.g. the 31-assembly paired bars), which keep
     their natural per-row height and scroll inside .card-chartscroll;
     squashing them to a fixed height crams the rows and collides the
     value labels. */
  .modal-body .card-chartwrap:not(.chartwrap-scrolled) { height: 440px !important; }
  .modal-body .card-chartscroll { max-height: 560px !important; }
  .modal-body .card-metric { font-size: 20px; margin-bottom: 12px; }
  .modal-body .card-value { font-size: 2.4rem; }
  .modal-body .comp-note { font-size: 14px; line-height: 1.55; }
  body.modal-open { overflow: hidden; }
  @media (max-width: 640px) {
    .modal { padding: 24px 18px; }
    .modal-body .card-chartwrap:not(.chartwrap-scrolled) { height: 320px !important; }
    .modal-body .card-chartscroll { max-height: 400px !important; }
    /* Tabs scroll horizontally instead of wrapping, and shed their sub-labels,
       so a 3-tab bar stays one tidy row on a phone (Hawaii-dashboard pattern). */
    .modal-tabs { flex-wrap: nowrap; overflow-x: auto; -webkit-overflow-scrolling: touch; scrollbar-width: none; }
    .modal-tabs::-webkit-scrollbar { display: none; }
    .modal-tab { padding: 8px 12px; white-space: nowrap; flex-shrink: 0; min-height: 44px; }
    .modal-tab .tab-sub { display: none; }
  }
  @media (max-width: 767px) {
    /* Reserve room at the top of the modal for the absolutely-positioned
       action bar (prev/next/share/close), so a long metric title never runs
       underneath the buttons on a narrow screen. */
    .modal { padding-top: 60px; }
  }

  /* --- Metric "views" as modal tabs (Hawaii-dashboard pattern) ---
     A metric's drill-downs (by state, by sex, by district) live in the card
     DOM but are HIDDEN on the card face; the modal lifts each into its own
     tab so the homepage stays uncluttered. Tabs are UI chrome, so the active
     tab uses the slate-blue accent, never maroon. */
  .card-views { display: none; }                 /* card face: drill-downs hidden; modal JS lifts them into tabs */
  .card-download { display: none; }               /* district-CSV CTA: modal-only (mirror of .card-method) */
  .modal-body .card-download { display: block; margin: 12px 0 0; font-size: 13px; color: var(--muted); }
  .modal-body .card-download a { color: var(--accent); font-weight: 500; }
  /* Minimal card-face cue that more views wait in the detail modal. */
  .card-views-hint {
    margin: 12px 0 0; padding-top: 9px; border-top: 1px dashed var(--rule);
    font-size: var(--t-xs); color: var(--muted); line-height: 1.5;
  }
  .card-views-hint:empty { display: none; }
  .modal-body .card-views-hint { display: none; }
  .card-view-link {
    font: inherit; background: none; border: none; padding: 0;
    color: var(--accent); font-weight: 600; cursor: pointer;
  }
  .card-view-link:hover { text-decoration: underline; }
  /* Persistent context header: metric name + definition stay above the tab bar
     on every tab, so a drill-down chart keeps its "what is this" context. */
  .modal-context { margin: 0 0 6px; }
  .modal-context .card-metric { margin-bottom: 6px; }
  .modal-context .card-plain { margin-bottom: 0; }
  .modal-tabs {
    display: flex; flex-wrap: wrap; gap: 0; margin: 6px 0 0; padding: 0;
    border-bottom: 2px solid var(--rule);
  }
  .modal-tab {
    font: inherit; font-size: var(--t-sm); font-weight: 600; color: var(--muted);
    background: none; border: none; border-bottom: 3px solid transparent;
    border-radius: 0; padding: 8px 15px 9px; margin-bottom: -2px; cursor: pointer;
    display: flex; flex-direction: column; align-items: flex-start; gap: 2px;
    transition: color .15s, border-color .15s;
  }
  .modal-tab .tab-sub { font-size: var(--t-2xs); font-weight: 400; color: var(--muted); letter-spacing: .01em; line-height: 1; }
  .modal-tab:hover { color: var(--fg); border-bottom-color: var(--rule); }
  .modal-tab:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
  .modal-tab.active { color: var(--accent); border-bottom-color: var(--accent); }
  .modal-tab.active .tab-sub { color: var(--accent); opacity: .75; }
  .modal-panel { display: none; }
  .modal-panel.active { display: block; }
  .modal-panel-view { padding-top: 6px; }
  .modal-panel-view table { margin-top: 0; }

  /* Share popover (Hawaii-dashboard pattern): a small menu under the Share
     button with Copy / Email / X / LinkedIn / Bluesky. Chrome only, so hover /
     focus use the slate-blue accent, never maroon. */
  .share-menu {
    position: fixed; z-index: 1100; min-width: 212px;
    background: var(--card); border: 1px solid var(--rule); border-radius: 10px;
    box-shadow: 0 12px 32px rgba(0,0,0,.18); padding: 6px;
    display: flex; flex-direction: column;
  }
  .share-menu-item {
    display: flex; align-items: center; gap: 11px; width: 100%;
    padding: 9px 12px; border: none; background: none; border-radius: 7px;
    font: inherit; font-size: 14px; color: var(--fg); text-decoration: none;
    cursor: pointer; text-align: left;
  }
  .share-menu-item svg { width: 17px; height: 17px; flex-shrink: 0; color: var(--muted); }
  .share-menu-item:hover, .share-menu-item:focus-visible {
    background: var(--bg); color: var(--accent); outline: none;
  }
  .share-menu-item:hover svg, .share-menu-item:focus-visible svg { color: var(--accent); }
  .share-menu-item.copied, .share-menu-item.copied svg { color: var(--positive); }

  /* Respect a reduced-motion preference: kill the card hover lift, chart/modal
     transitions and any animation for visitors who ask the OS to minimise motion. */
  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after {
      animation-duration: 0.01ms !important;
      animation-iteration-count: 1 !important;
      transition-duration: 0.01ms !important;
      scroll-behavior: auto !important;
    }
    .card:hover { transform: none !important; }
  }
  /*NARRATIVE_CSS*/
</style>
</head>
<body>
<div class="page">

<div class="masthead">
  <a class="masthead-brand" href="/">muslimdata.in</a>
  <nav class="masthead-nav">
    <a href="/about/">About</a>
  </nav>
  <p class="masthead-meta">Last updated {timestamp}</p>
</div>
<h1>The state of Muslim India, in data</h1>

<p class="headline-finding">
  India's roughly 17 crore (170 million) Muslims, or 14.2% of the population
  (Census 2011), trail the all-India average on <em>{n_behind} of the
  {n_total_comparable}</em> indicators that allow a direct comparison, widest on
  {top_behind_joined}.{ahead_clause}
</p>

<p class="preamble-note">
  Each card sets the latest Muslim figure beside Hindu and all-India baselines, drawn from <b>{n_sources}</b> primary government sources. <span class="if-hover">Open</span><span class="if-touch">Tap</span> any card for its chart, method and source. <a href="/about/">How these are measured →</a>
</p>

<p class="hero-cta-row">
  <a class="tour-cta" href="/about/?autoplay=1#tour">
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5v14l11-7z"/></svg>
    Watch a short tour
  </a>
</p>
<div class="compare-toggle" role="radiogroup" aria-label="Choose comparison baseline for every card">
  <span class="compare-toggle-label">Compare Muslim outcomes to:</span>
  <button id="compare-all" class="compare-toggle-btn active" role="radio" aria-checked="true" type="button">all communities</button>
  <button id="compare-hindu" class="compare-toggle-btn" role="radio" aria-checked="false" type="button">Hindu only</button>
</div>

{section_nav}

{cluster_grids}

<button id="back-top" type="button" aria-label="Back to top" title="Back to top">↑</button>

<!-- SCORECARD: moved below the cards (Commit BP) so a new visitor sees the
     visual story before the dense table view. Collapsed by default; the
     summary doubles as both the title and the click-to-expand affordance. -->
<details class="scorecard-details">
  <summary class="scorecard-summary">
    <span class="scorecard-summary-title">All {n_metrics} indicators in one table</span>
    <span class="scorecard-summary-detail">sorted by gap size · click to expand</span>
  </summary>
  <div class="scorecard-content">
    <div class="scorecard-search-wrap">
      <input type="search" id="scorecard-search" class="scorecard-search"
        placeholder="Search metrics…" aria-label="Search metrics in the scorecard">
    </div>
    <div class="scorecard-scroll">
    <table class="scorecard-table" id="scorecard"><thead><tr>
      <th class="sortable" data-col="0">Metric</th>
      <th class="sortable" data-col="1">Year</th>
      <th class="sortable" data-col="2">Muslim</th>
      <th data-col="3">Hindu</th>
      <th class="sortable" data-col="4">All</th>
      <th class="sortable" data-col="5">Gap vs reference</th>
    </tr></thead><tbody>
      {scorecard_rows}
    </tbody></table>
    </div>
    <p class="methodology">"Gap" is the Muslim value minus the reference baseline (Hindu where
    available, otherwise all communities). Red means the Muslim outcome is worse than the reference;
    green means it is better. For justice metrics, cells show the absolute count alongside the
    incarceration rate per 100,000 people of that religion, and the gap is the Muslim-to-Hindu
    rate ratio (1.0× means parity; above 1.0× means Muslims are overrepresented).</p>
  </div>
</details>

<div class="modal-overlay" id="modal-overlay" hidden role="dialog" aria-modal="true" aria-labelledby="modal-title">
  <div class="modal" role="document">
    <div class="modal-actions">
      <button class="modal-share" id="modal-share" aria-label="Copy share link" title="Copy share link">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <circle cx="18" cy="5" r="3"></circle>
          <circle cx="6" cy="12" r="3"></circle>
          <circle cx="18" cy="19" r="3"></circle>
          <line x1="8.59" y1="13.51" x2="15.42" y2="17.49"></line>
          <line x1="15.41" y1="6.51" x2="8.59" y2="10.49"></line>
        </svg>
        <span class="modal-share-label">Share</span>
      </button>
      <button class="modal-close" id="modal-close" aria-label="Close detail view">&times;</button>
    </div>
    <div class="modal-body" id="modal-body"></div>
  </div>
</div>

<footer>
  <p>Last updated {timestamp}. Every number on this page is traced back to a primary
  source (Census of India, NCRB, NFHS, AISHE, PLFS, PRS, ECI candidate affidavits,
  and others), with the original file archived alongside its checksum so any value
  can be independently verified.</p>
</footer>

</div>

<script>
// Sortable scorecard table. Click a column header to sort.
(function setupSortableScorecard() {
  const table = document.getElementById('scorecard');
  if (!table) return;
  const headers = table.querySelectorAll('th.sortable');
  let lastSorted = { col: -1, dir: 1 };

  const sortKey = (cellText, col) => {
    const t = cellText.trim();
    // Numeric extraction: pull first numeric token (handles "33.0 per 1000", "1.59× Hindu rate", etc.)
    const m = t.match(/-?[0-9,]+[.]?[0-9]*/);
    // After dropping the Cluster column, col 0 = Metric (string), col 1+ = numeric / mixed.
    if (m && col >= 1) return parseFloat(m[0].replace(/,/g, ''));
    return t.toLowerCase();
  };

  headers.forEach(h => {
    h.addEventListener('click', () => {
      const col = parseInt(h.dataset.col);
      const tbody = table.querySelector('tbody');
      const rows = Array.from(tbody.querySelectorAll('tr'));
      const dir = (lastSorted.col === col) ? -lastSorted.dir : 1;
      rows.sort((a, b) => {
        // Aggregate rows (hate-speech, communal incidents) use a colspan for
        // the community columns, so they have no cell at col 2-5; treat the
        // missing value as lowest so the sort never throws on them.
        const ca = a.cells[col], cb = b.cells[col];
        const ka = ca ? sortKey(ca.textContent, col) : (col >= 1 ? -Infinity : '');
        const kb = cb ? sortKey(cb.textContent, col) : (col >= 1 ? -Infinity : '');
        if (ka < kb) return -1 * dir;
        if (ka > kb) return 1 * dir;
        return 0;
      });
      rows.forEach(r => tbody.appendChild(r));
      headers.forEach(x => x.classList.remove('sorted-asc', 'sorted-desc'));
      h.classList.add(dir === 1 ? 'sorted-asc' : 'sorted-desc');
      lastSorted = { col, dir };
    });
  });
})();

// Scorecard search: filters table rows by case-insensitive substring match
// against the metric name column. Empty input restores all rows.
(function setupScorecardSearch() {
  const input = document.getElementById('scorecard-search');
  const table = document.getElementById('scorecard');
  if (!input || !table) return;
  const rows = Array.from(table.querySelectorAll('tbody tr'));
  input.addEventListener('input', () => {
    const q = input.value.trim().toLowerCase();
    rows.forEach(r => {
      const name = r.querySelector('td')?.textContent.toLowerCase() || '';
      r.classList.toggle('search-hidden', q.length > 0 && !name.includes(q));
    });
  });
})();

// Generic sortable tables (the top-100 districts drill-down). Uses event
// delegation off document so it works for tables cloned into the modal too
// (cloneNode does not copy listeners). Per-table sort state is stashed on the
// table's dataset. Numeric columns (data-type="num") sort descending on first
// click, for a "top districts" table you want the biggest first; text
// columns sort ascending first. Cells carry data-sort raw values so formatted
// strings like "4.71M" / "502k" sort by magnitude rather than by string.
(function setupSortableTables() {
  document.addEventListener('click', (e) => {
    const h = e.target.closest('table.sortable-table th.sortable');
    if (!h) return;
    const table = h.closest('table');
    const col = parseInt(h.dataset.col);
    const numeric = h.dataset.type === 'num';
    const tbody = table.querySelector('tbody');
    if (!tbody) return;
    const prevCol = parseInt(table.dataset.sortCol ?? '-1');
    const prevDir = parseInt(table.dataset.sortDir ?? '1');
    const dir = (prevCol === col) ? -prevDir : (numeric ? -1 : 1);
    const key = (cell) => {
      const ds = cell.getAttribute('data-sort');
      if (ds !== null && ds !== '') return parseFloat(ds);
      return cell.textContent.trim().toLowerCase();
    };
    const rows = Array.from(tbody.querySelectorAll('tr'));
    rows.sort((a, b) => {
      const ka = key(a.cells[col]), kb = key(b.cells[col]);
      if (ka < kb) return -dir;
      if (ka > kb) return dir;
      return 0;
    });
    rows.forEach((r) => tbody.appendChild(r));
    table.querySelectorAll('th.sortable').forEach((x) =>
      x.classList.remove('sorted-asc', 'sorted-desc'));
    h.classList.add(dir === 1 ? 'sorted-asc' : 'sorted-desc');
    table.dataset.sortCol = col;
    table.dataset.sortDir = dir;
  });
})();

// --- Card-grid chart helpers (generated card initialisers call these) ---
// Indian number display: en-IN grouping (3,26,819), money-scale values
// compacted to lakh / crore so chart labels stay scannable.
function _inNum(v) {
  const s = v < 0 ? '-' : '';
  const a = Math.abs(Math.round(v));
  // lakh/crore round HALF-UP via integer tenths, byte-identical to the Python
  // _inr_str (FR: a value reads the same on the hero and in the tooltip; plain
  // .toFixed(1) would render 26.65 lakh as 26.6, diverging from the hero).
  if (a >= 1e7) { const t = Math.floor((a + 500000) / 1e6); return s + (t / 10 | 0) + '.' + (t % 10) + ' crore'; }
  if (a >= 1e5) { const t = Math.floor((a + 5000) / 1e4); return s + (t / 10 | 0) + '.' + (t % 10) + ' lakh'; }
  return s + a.toLocaleString('en-IN');
}
// One value formatter for every chart surface (tooltips, bar labels) so a
// number reads identically wherever it appears: money (suffix token 'INR')
// renders hero-style via _inNum; whole numbers from 1,000 up get Indian
// grouping / lakh-crore; decimal rates keep their precision + suffix.
// Chart micro-type: 11px on small screens (10px is squint territory on a
// 375px display), 10px on desktop where the cards are physically larger.
const TICK_FONT = (window.matchMedia && matchMedia('(max-width: 480px)').matches) ? 11 : 10;
function _fmtVal(v, suffix, decimals) {
  if (suffix === 'INR') return 'INR ' + _inNum(v);
  if (decimals === 0 && Math.abs(v) >= 1000) return _inNum(v) + suffix;
  return v.toFixed(decimals) + suffix;
}
function _valueLabels(decimals, suffix) {
  return { id: 'vl', afterDatasetsDraw(chart) {
    const { ctx } = chart; const meta = chart.getDatasetMeta(0);
    ctx.save(); ctx.font = '600 11px -apple-system, system-ui, sans-serif';
    ctx.textBaseline = 'middle'; ctx.fillStyle = '#555';
    meta.data.forEach((bar, i) => { const v = chart.data.datasets[0].data[i];
      const label = _fmtVal(v, suffix, decimals);
      ctx.fillText(label, bar.x + 6, bar.y); });
    ctx.restore();
  } };
}
// The comparison baseline (labelled "All communities") is a weighted aggregate
// that CONTAINS every community, so it is never a peer bar. It is drawn as a
// dashed reference line (like the Hawaiʻi dashboard's US reference), via refValue.
function _refLine(refValue, refLabel) {
  return { id: 'refline', afterDatasetsDraw(chart) {
    if (refValue == null) return;
    const { ctx, chartArea: { top, bottom, left, right }, scales: { x } } = chart;
    const px = x.getPixelForValue(refValue);
    ctx.save();
    ctx.strokeStyle = '#9aa3a8'; ctx.lineWidth = 1; ctx.setLineDash([4, 3]);
    ctx.beginPath(); ctx.moveTo(px, top); ctx.lineTo(px, bottom); ctx.stroke();
    ctx.setLineDash([]);
    // Label the reference line. Darker + slightly larger than the line so
    // the reference label reads at a glance on every chart (it was easy to
    // miss at 9px light-grey). Flip alignment near the edges so it never clips.
    ctx.font = '600 10px -apple-system, system-ui, sans-serif';
    ctx.fillStyle = '#5f6b73';
    const half = ctx.measureText(refLabel).width / 2;
    if (px + half > right) { ctx.textAlign = 'right'; ctx.fillText(refLabel, right, top - 3); }
    else if (px - half < left) { ctx.textAlign = 'left'; ctx.fillText(refLabel, left, top - 3); }
    else { ctx.textAlign = 'center'; ctx.fillText(refLabel, px, top - 3); }
    ctx.restore();
  } };
}
// Chart-spec registry: every factory records its (fnName, args) by canvas id
// so the modal can re-render any card chart on a larger canvas.
const CHART_SPECS = {};
function _spec(id, fnName, args) { CHART_SPECS[id] = { fnName, args }; }

function hbar(id, labels, values, colors, suffix, decimals, refValue, refLabel, beginAtZero) {
  _spec(id, 'hbar', Array.from(arguments).slice(1));
  // beginAtZero defaults to false (house style: bars hug the data so
  // community differences stay visible). Pass true when the bars are a
  // magnitude comparison where a non-zero baseline would exaggerate the
  // ratio (e.g. a 2-year count: 668 vs 1,165 must read as "nearly double").
  // Right padding is measured from the longest value label so wide labels
  // ("50.8 lakh", "3,26,819") never clip at the canvas edge.
  const hEl = document.getElementById(id);
  const hctx = hEl.getContext('2d');
  hctx.save();
  hctx.font = '600 11px -apple-system, system-ui, sans-serif';
  let hPad = 46;
  for (const v of values) {
    const lbl = _fmtVal(v, suffix, decimals);
    hPad = Math.max(hPad, Math.ceil(hctx.measureText(lbl).width) + 10);
  }
  hctx.restore();
  new Chart(hEl, {
    type: 'bar',
    data: { labels: labels, datasets: [{ data: values, backgroundColor: colors, borderRadius: 3, barPercentage: 0.82, categoryPercentage: 0.86 }] },
    options: {
      indexAxis: 'y', responsive: true, maintainAspectRatio: false, animation: false,
      layout: { padding: { right: hPad, top: 14 } },
      plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => _fmtVal(c.parsed.x, suffix, decimals) } } },
      scales: { x: { display: false, grace: '8%', beginAtZero: beginAtZero === true,
        // Keep the dashed All-communities reference line inside the axis even when
        // it sits beyond every bar (lone-bar cards like mpce / GER, where the
        // baseline is higher than the single Muslim bar).
        suggestedMin: refValue == null ? undefined : Math.min(refValue, ...values),
        suggestedMax: refValue == null ? undefined : Math.max(refValue, ...values) },
        y: { grid: { display: false }, border: { display: false }, ticks: { font: { size: 11 } } } },
    },
    plugins: [_valueLabels(decimals, suffix), _refLine(refValue == null ? null : refValue, refLabel)],
  });
}
// Paired horizontal bars: one maroon subject bar and one grey context bar
// per category (mla-share: assembly-seat share vs Census-2011 population
// share), value-labelled at both bar ends, legend on. A null context value
// draws no bar and no label.
function hbarPair(id, labels, subj, ctxv, subjLabel, ctxLabel, suffix, decimals) {
  _spec(id, 'hbarPair', Array.from(arguments).slice(1));
  const pEl = document.getElementById(id);
  const pctx = pEl.getContext('2d');
  pctx.save();
  pctx.font = '600 11px -apple-system, system-ui, sans-serif';
  let pPad = 46;
  for (const v of subj.concat(ctxv)) {
    if (v == null) continue;
    pPad = Math.max(pPad, Math.ceil(pctx.measureText(_fmtVal(v, suffix, decimals)).width) + 10);
  }
  pctx.restore();
  new Chart(pEl, {
    type: 'bar',
    data: { labels: labels, datasets: [
      { label: subjLabel, data: subj, backgroundColor: '#7b1d22', borderRadius: 3 },
      { label: ctxLabel, data: ctxv, backgroundColor: 'rgba(85,85,85,.42)', borderRadius: 3 },
    ] },
    options: {
      indexAxis: 'y', responsive: true, maintainAspectRatio: false, animation: false,
      datasets: { bar: { barPercentage: 0.92, categoryPercentage: 0.74 } },
      layout: { padding: { right: pPad, top: 4 } },
      plugins: {
        legend: { display: true, position: 'top', align: 'start',
                  labels: { boxWidth: 10, boxHeight: 10, font: { size: 11 }, color: '#555' } },
        tooltip: { callbacks: { label: (c) => c.dataset.label + ': ' + _fmtVal(c.parsed.x, suffix, decimals) } },
      },
      scales: { x: { display: false, grace: '8%' },
        y: { grid: { display: false }, border: { display: false },
             ticks: { font: { size: 11 }, autoSkip: false } } },
    },
    plugins: [_valueLabelsAll(decimals, suffix)],
  });
}
// _valueLabels for every dataset of a grouped bar chart (skips null points).
function _valueLabelsAll(decimals, suffix) {
  return { id: 'vla', afterDatasetsDraw(chart) {
    const { ctx } = chart;
    ctx.save(); ctx.font = '600 11px -apple-system, system-ui, sans-serif';
    ctx.textBaseline = 'middle'; ctx.fillStyle = '#555';
    chart.data.datasets.forEach((ds, di) => {
      chart.getDatasetMeta(di).data.forEach((bar, i) => {
        const v = ds.data[i];
        if (v == null) return;
        ctx.fillText(_fmtVal(v, suffix, decimals), bar.x + 6, bar.y);
      });
    });
    ctx.restore();
  } };
}
// Axis tick label: Indian lakh/crore for big rupee values with trailing
// zeros trimmed ("10 lakh", "12.5 lakh"; the FC money rule - also pins
// formatting that Chart.js's default tick callback would otherwise delegate
// to the BROWSER locale), Indian-grouped integers in the thousands, plain
// trimmed numbers below that. Tick values are step multiples (see
// _axisBounds), so labels stay short.
function _fmtTick(v) {
  const a = Math.abs(v);
  if (a >= 1e7) return +(v / 1e7).toFixed(2) + ' crore';
  if (a >= 1e5) return +(v / 1e5).toFixed(2) + ' lakh';
  if (a >= 1000) return Math.round(v).toLocaleString('en-IN');
  return String(+v.toFixed(2));
}
// Loose nice-tick axis bounds (the FP grammar): gridlines must be WHOLE
// round numbers, EVENLY spaced, and the floor must be labelled (an
// unlabelled floor reads as zero - the FO lesson; FO's literal data-extreme
// edge ticks fixed that but produced ragged uneven labels like
// 12.8|20|23.8). So: pick the smallest 1/2/5-pattern step that needs at
// most 7 ticks, and round the bounds OUTWARD to the nearest step multiple.
// Expansion is at most one step per side - the axis still hugs the data
// (sex-ratio stays in the 800-1050 band, never zero-anchored); a 0 floor
// appears only when the data genuinely sits within a step of it on its own
// scale (mpce's 635-of-4958 floor IS an honest 0).
function _axisBounds(values) {
  let dmin = Infinity, dmax = -Infinity;
  for (const v of values) {
    if (typeof v === 'number' && isFinite(v)) { dmin = Math.min(dmin, v); dmax = Math.max(dmax, v); }
  }
  if (!isFinite(dmin)) return null;
  if (dmax === dmin) { dmin -= 1; dmax += 1; }
  const span = dmax - dmin;
  for (let p = Math.pow(10, Math.floor(Math.log10(span)) - 1); ; p *= 10) {
    for (const m of [1, 2, 5]) {
      const step = m * p;
      const lo = Math.floor(dmin / step) * step;
      const hi = Math.ceil(dmax / step) * step;
      if (Math.round((hi - lo) / step) + 1 <= 7) {
        return { min: +lo.toFixed(10), max: +hi.toFixed(10), step: step };
      }
    }
  }
}
function lineChart(id, labels, values, color, suffix, decimals) {
  _spec(id, 'lineChart', Array.from(arguments).slice(1));
  const yb = _axisBounds(values);
  new Chart(document.getElementById(id), {
    type: 'line',
    // Fill tint derives from the line's own colour (the maroon data series);
    // the old hardcoded blue fill predated the colour contract.
    data: { labels: labels, datasets: [{ data: values, borderColor: color, backgroundColor: 'rgba(123,29,34,.08)', fill: true, tension: 0.3, pointRadius: 3, pointBackgroundColor: color, clip: false }] },
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      layout: { padding: { top: 6 } },
      plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => _fmtVal(c.parsed.y, suffix, decimals) } } },
      scales: { x: { grid: { display: false }, ticks: { font: { size: TICK_FONT } } }, y: { min: yb && yb.min, max: yb && yb.max, grid: { color: '#f0ede4', drawTicks: false }, border: { display: false }, ticks: { stepSize: yb ? yb.step : undefined, font: { size: TICK_FONT }, color: '#767676', autoSkip: false, callback: (v) => _fmtTick(v) } } },
    },
  });
}

// Cumulative concentration curve: cumulative share of a population (y) against
// rank-ordered units (x), e.g. "% of all Indian Muslims" vs "top-N districts".
// points = [[rank, cumPct], …]; x is a true linear axis so the concave shape
// reads honestly (steep early = front-loaded concentration). markN highlights
// one rank (the kicker anchor) with a solid dot. Y is pinned at 0 here (unlike
// the house no-forced-zero rule, which targets comparison charts): a CUMULATIVE
// share genuinely builds from zero, and letting grace pad below 0 would draw a
// meaningless negative-share region.
function concentrationCurve(id, points, markN, suffix) {
  _spec(id, 'concentrationCurve', Array.from(arguments).slice(1));
  const curve = points.map((p) => ({ x: p[0], y: p[1] }));
  const datasets = [{
    data: curve, borderColor: '#7b1d22', backgroundColor: 'rgba(123,29,34,.10)',
    fill: true, tension: 0.25, pointRadius: 0, borderWidth: 2, order: 2,
  }];
  const mark = markN ? points.find((p) => p[0] === markN) : null;
  if (mark) datasets.push({
    data: [{ x: mark[0], y: mark[1] }], borderColor: '#7b1d22',
    backgroundColor: '#7b1d22', pointRadius: 4, pointHoverRadius: 6,
    showLine: false, order: 1,
  });
  const maxX = points.length ? points[points.length - 1][0] : 100;
  new Chart(document.getElementById(id), {
    type: 'line',
    data: { datasets: datasets },
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      interaction: { mode: 'index', intersect: false },
      plugins: { legend: { display: false }, tooltip: { callbacks: {
        title: (items) => 'Top ' + items[0].parsed.x + ' districts',
        label: (c) => c.parsed.y.toFixed(1) + suffix + ' of all Muslims',
      } } },
      scales: {
        x: { type: 'linear', min: 1, max: maxX, grid: { display: false },
             ticks: { font: { size: TICK_FONT }, maxTicksLimit: 6 },
             title: { display: true, text: 'top-N districts (ranked by Muslim population)',
                      font: { size: TICK_FONT }, color: '#666' } },
        y: { min: 0, grace: '6%',
             ticks: { font: { size: TICK_FONT }, callback: (v) => v + suffix } },
      },
    },
  });
}

// Multi-round trend: every named community over survey rounds, Muslim
// highlighted (bold solid accent), the others thinner in distinct colours.
// All-India is the dashed grey baseline, an aggregate that contains every
// community, so never a peer line. hasBreak dashes the Muslim line (cross-round
// comparability caveat, e.g. anaemia). Value axis hugs the data (no zero base).
// Minimalist palette: Muslim accent + non-Muslim communities in a muted gray family.
// Each line is identified by an end-of-line label (see _endLabels plugin); no legend.
const TREND_STYLE = {
  muslim:    { c: '#7b1d22', w: 2.6, r: 3, label: 'Muslim' },
  hindu:     { c: '#8d959c', w: 1.2, r: 0, label: 'Hindu' },
  christian: { c: '#a6adb3', w: 1.2, r: 0, label: 'Christian' },
  sikh:      { c: '#a6adb3', w: 1.2, r: 0, label: 'Sikh' },
  other_minority: { c: '#a6adb3', w: 1.2, r: 0, label: 'Other minorities' },
  buddhist:  { c: '#bcc1c6', w: 1.2, r: 0, label: 'Buddhist' },
  jain:      { c: '#bcc1c6', w: 1.2, r: 0, label: 'Jain', minor: true },
  other:     { c: '#c9cdd1', w: 1.2, r: 0, label: 'Other', minor: true },
};
const TREND_ORDER = ['muslim', 'hindu', 'christian', 'sikh', 'other_minority', 'buddhist', 'jain', 'other'];
// Direct end-of-line labels in each dataset's own color. Replaces the legend:
// each line self-identifies right where it terminates. Skips datasets whose last
// point is null (those lines never reach the right edge).
function _endLabels() {
  return { id: 'endLabels', afterDatasetsDraw(chart) {
    const { ctx } = chart;
    ctx.save();
    // Modal view crowds 5+ labels into the same right edge, so dial the
    // weight back to medium so the stack reads less aggressive. Cards
    // typically only label the Muslim line (mode='card'), so keep the
    // bolder weight there for emphasis.
    const weight = chart._mode === 'modal' ? '500' : '600';
    ctx.font = weight + ' 10px -apple-system, system-ui, sans-serif';
    ctx.textBaseline = 'middle';

    // Collect each dataset's natural label position at its terminal point.
    const items = [];
    chart.data.datasets.forEach((d, i) => {
      if (d._noEndLabel) return;
      const data = d.data;
      let lastIdx = data.length - 1;
      while (lastIdx >= 0 && (data[lastIdx] == null)) lastIdx--;
      if (lastIdx < 0) return;
      const meta = chart.getDatasetMeta(i);
      const pt = meta.data[lastIdx];
      if (!pt) return;
      items.push({
        label: d.label, color: d.borderColor, isRefline: !!d._isRefline,
        isMuslim: d.label === 'Muslim',
        weight: d.borderWidth || 1,
        x: pt.x, y: pt.y, naturalY: pt.y,
      });
    });

    // Sort top-to-bottom (small canvas-y is visually higher) and resolve overlaps
    // by cascading each label downward only as far as the previous one forces.
    const minGap = 12;
    items.sort((a, b) => a.naturalY - b.naturalY);
    for (let i = 1; i < items.length; i++) {
      if (items[i].y - items[i - 1].y < minGap) {
        items[i].y = items[i - 1].y + minGap;
      }
    }

    // Anchor the bottom-most label to its line if cascading pushed the stack
    // below the plot area; sweep upward to re-tighten with the same minGap.
    const yMax = chart.chartArea.bottom;
    if (items.length && items[items.length - 1].y > yMax) {
      items[items.length - 1].y = Math.min(items[items.length - 1].naturalY, yMax);
      for (let i = items.length - 2; i >= 0; i--) {
        if (items[i + 1].y - items[i].y < minGap) {
          items[i].y = items[i + 1].y - minGap;
        }
      }
    }

    for (const it of items) {
      // Labels are always legible even where the LINE is a light grey: Muslim
      // keeps its maroon, reference lines the hbar slate, every other
      // community a uniform readable grey (the line-label association comes
      // from position, not hue). Clamp inside the plot's vertical range.
      ctx.fillStyle = it.isRefline ? '#5f6b73' : (it.isMuslim ? it.color : '#6b7178');
      ctx.textAlign = 'left';
      const y = Math.max(chart.chartArea.top + 4, Math.min(it.y, chart.chartArea.bottom));
      ctx.fillText(it.label, it.x + 5, y);
    }
    ctx.restore();
  }};
}
function trendChart(id, years, seriesMap, allSeries, suffix, decimals, hasBreak, mode) {
  mode = mode || 'card';
  _spec(id, 'trendChart', Array.from(arguments).slice(1));
  const ds = [];
  for (const rel of TREND_ORDER) {
    if (!seriesMap[rel]) continue;
    // Card view shows only the Muslim line; the smaller real-estate can't
    // carry five non-overlapping community labels. Modal re-render passes
    // mode='modal' to surface the full community comparison.
    if (mode === 'card' && rel !== 'muslim') continue;
    const s = TREND_STYLE[rel];
    const next = {
      label: s.label, data: seriesMap[rel], borderColor: s.c, backgroundColor: 'transparent',
      fill: false, tension: 0.25,
      // Modal real estate marks every line's survey rounds with small dots
      // (peers r=2, Muslim keeps its larger marker); cards stay Muslim-only.
      pointRadius: mode === 'modal' ? Math.max(s.r, 2) : s.r,
      borderWidth: s.w, pointBackgroundColor: s.c,
      borderDash: (rel === 'muslim' && hasBreak) ? [5, 4] : [], spanGaps: false,
      order: rel === 'muslim' ? 0 : 1,
    };
    if (s.minor) next._noEndLabel = true;  // skip end-label for minor communities (Jain, Other)
    ds.push(next);
  }
  if (allSeries) {
    // allSeries may be a raw array (legacy) or {values, label} when the
    // build wants to flag a non-default label (e.g. "Community median"
    // when source all-India was sparse).
    const values = Array.isArray(allSeries) ? allSeries : allSeries.values;
    const labelText = Array.isArray(allSeries) ? 'All communities' : (allSeries.label || 'All communities');
    const allDs = {
      label: labelText, data: values, borderColor: '#9e9e9e', backgroundColor: 'transparent',
      fill: false, tension: 0.25, pointRadius: 0, borderWidth: 1, borderDash: [2, 3],
      spanGaps: false, order: 3,
    };
    allDs._isRefline = true;  // baseline aggregate (not a peer); slate end-label.
    ds.push(allDs);
  }
  // Reserve exactly the right edge the longest end-of-line label needs, so
  // "All communities" never truncates to "All commun" (the old fixed 64px).
  const cEl = document.getElementById(id);
  const mctx = cEl.getContext('2d');
  mctx.save();
  mctx.font = '600 10px -apple-system, system-ui, sans-serif';
  let padRight = 46;
  for (const d of ds) {
    if (d._noEndLabel) continue;
    padRight = Math.max(padRight, Math.ceil(mctx.measureText(d.label).width) + 12);
  }
  mctx.restore();
  // Even whole-number gridlines over everything this chart actually plots
  // (visible community lines + the dashed reference).
  const yb = _axisBounds(ds.flatMap((d) => d.data || []));
  for (const d of ds) d.clip = false;  // edge dots may sit ON a bound gridline
  const chart = new Chart(cEl, {
    type: 'line',
    data: { labels: years, datasets: ds },
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      layout: { padding: { right: padRight, top: 6 } },
      // Hovering anywhere along the x-axis selects every line at that year,
      // so the tooltip surfaces the full point-in-time community comparison
      // (Muslim 40, Hindu 28, Christian 25, ...) instead of just one line.
      interaction: { mode: 'index', intersect: false, axis: 'x' },
      plugins: {
        legend: { display: false },
        tooltip: {
          mode: 'index', intersect: false,
          itemSort: (a, b) => b.parsed.y - a.parsed.y,
          // Drop null years (lines that don't have data at this x). Keep
          // refline datasets (All-India / median) so a card-view tooltip
          // shows both the Muslim line AND the comparison reference.
          filter: (item) => item.parsed.y != null,
          callbacks: { label: (c) => c.dataset.label + ': ' + _fmtVal(c.parsed.y, suffix, decimals) },
        },
      },
      scales: {
        x: { grid: { display: false }, ticks: { font: { size: TICK_FONT } } },
        // _axisBounds rounds the bounds outward to the nearest step multiple
        // (at most one step per side, never a forced zero), so every
        // gridline is a whole, evenly spaced number and the floor is always
        // labelled. GER's 9-31 data draws a 5-35 axis - not the old 0-40
        // tick-bound blowout, and not FO's ragged data-extreme edge labels.
        y: { min: yb && yb.min, max: yb && yb.max,
             grid: { color: '#f0ede4', drawTicks: false },
             border: { display: false }, ticks: { stepSize: yb ? yb.step : undefined, font: { size: TICK_FONT }, color: '#767676', autoSkip: false, callback: (v) => _fmtTick(v) } },
      },
    },
    plugins: [_endLabels()],
  });
  chart._mode = mode;  // endLabels plugin reads this to dial back font-weight in modal
  return chart;
}

{card_charts}

// Chart.js sizes its canvas to the parent at construction. Viewport changes
// (mobile rotation, desktop->mobile resize) leave the canvas at its original
// width and stretch the card with it. On every resize, clear each canvas's
// inline dimensions so the card collapses to its true grid track width, then
// call Chart.resize() to re-measure. Debounced so a slow drag doesn't fire
// hundreds of times.
(function resizeChartsOnViewportChange() {
  let pending = null;
  window.addEventListener('resize', () => {
    if (pending) clearTimeout(pending);
    pending = setTimeout(() => {
      pending = null;
      const charts = Object.keys(CHART_SPECS).map(Chart.getChart).filter(Boolean);
      // Phase 1: clear every canvas's inline size so each card collapses to
      // its true grid track width. Done in a single pass so the layout reflow
      // (forced by reading offsetWidth below) settles for all cards at once.
      for (const c of charts) {
        c.canvas.style.width = '';
        c.canvas.style.height = '';
        c.canvas.removeAttribute('width');
        c.canvas.removeAttribute('height');
      }
      void document.body.offsetWidth;  // force layout reflow
      // Phase 2: now that the grid tracks have re-sized, Chart.js measures the
      // (correctly-sized) parent and resizes the canvas to fit.
      for (const c of charts) c.resize();
    }, 120);
  });
})();

// Compare toggle: flips every comparison pill on the page between vs all communities
// (default) and vs Hindu. Setting persists across sessions via localStorage so
// the visitor's last choice is honoured on the next visit.
(function compareToggle() {
  const allBtn = document.getElementById('compare-all');
  const hinduBtn = document.getElementById('compare-hindu');
  if (!allBtn || !hinduBtn) return;
  function set(mode, fromUser) {
    const hindu = mode === 'hindu';
    document.body.classList.toggle('compare-hindu', hindu);
    allBtn.classList.toggle('active', !hindu);
    hinduBtn.classList.toggle('active', hindu);
    allBtn.setAttribute('aria-checked', String(!hindu));
    hinduBtn.setAttribute('aria-checked', String(hindu));
    try { localStorage.setItem('md_compare', mode); } catch (e) { /* private mode */ }
    if (typeof gtag === 'function' && fromUser) gtag('event', 'compare_toggle', { mode });
    // Visible feedback: briefly tint the pills the toggle just swapped in,
    // so the action has an on-page effect beyond the button state. The
    // animation is CSS-gated behind prefers-reduced-motion.
    if (fromUser) {
      document.querySelectorAll('.card-comp[data-comp-type]').forEach((el) => {
        el.classList.remove('comp-flash');
        void el.offsetWidth;  // restart the animation on rapid re-toggles
        el.classList.add('comp-flash');
      });
    }
  }
  allBtn.addEventListener('click', () => set('all', true));
  hinduBtn.addEventListener('click', () => set('hindu', true));
  let stored = 'all';
  try { stored = localStorage.getItem('md_compare') || 'all'; } catch (e) { /* private */ }
  set(stored, false);
})();

// Back-to-top: appears after two screens of scroll; hidden otherwise. The
// scroll itself is smooth only outside prefers-reduced-motion.
(function backToTop() {
  const btn = document.getElementById('back-top');
  if (!btn) return;
  let ticking = false;
  function update() {
    ticking = false;
    btn.classList.toggle('show', window.scrollY > innerHeight * 2);
  }
  window.addEventListener('scroll', () => {
    if (!ticking) { ticking = true; requestAnimationFrame(update); }
  }, { passive: true });
  btn.addEventListener('click', () => {
    const smooth = !matchMedia('(prefers-reduced-motion: reduce)').matches;
    window.scrollTo({ top: 0, behavior: smooth ? 'smooth' : 'auto' });
  });
  update();
})();

// Modal: clicking a card opens a larger view of the same chart by cloning
// the card into the modal body and re-rendering the chart on a fresh canvas
// using the spec captured by _spec() in the factory functions. Shareable via
// per-metric stub pages at /m/{slug}/ that redirect into /#{slug}.
(function modalSetup() {
  const overlay = document.getElementById('modal-overlay');
  const body = document.getElementById('modal-body');
  const closeBtn = document.getElementById('modal-close');
  const shareBtn = document.getElementById('modal-share');
  const factories = { hbar, hbarPair, lineChart, trendChart, concentrationCurve };
  let modalCharts = [];
  let activeMid = null;

  // Clean per-tab URL (Hawaii pattern): the address bar always shows the
  // shareable /m/{mid}/ (overview) or /m/{mid}/{view}/ path. A reload of that
  // path hits the matching static stub, which redirects back through the
  // #{mid}/{view} hash into the SPA, which then rewrites to this clean path.
  function setMetricUrl(mid, view) {
    if (!mid) return;
    const path = '/m/' + encodeURIComponent(mid) + '/' +
      (view && view !== 'overview' ? encodeURIComponent(view) + '/' : '');
    if (location.pathname !== path) history.replaceState(null, '', path);
  }

  function switchView(view) {
    body.querySelectorAll('.modal-tab').forEach((t) =>
      t.classList.toggle('active', t.dataset.view === view));
    body.querySelectorAll('.modal-panel').forEach((p) =>
      p.classList.toggle('active', p.dataset.view === view));
    setMetricUrl(activeMid, view);
    // A chart created while its tab was hidden was sized 0; now that the panel
    // is visible, nudge any chart in it to remeasure (the by-district curve).
    const panel = body.querySelector('.modal-panel.active');
    if (panel) panel.querySelectorAll('canvas').forEach((cv) => {
      const c = Chart.getChart(cv); if (c) c.resize();
    });
    if (typeof gtag === 'function' && view !== 'overview' && activeMid) {
      gtag('event', 'metric_view_opened', { metric_id: activeMid, view });
    }
  }

  function openModal(card, targetView) {
    closeChart();
    const clone = card.cloneNode(true);
    body.innerHTML = '';

    // --- Persistent context header -------------------------------------
    // Lift the metric name + one-line definition OUT of the cloned card into a
    // header that sits above the tab bar, so they stay visible on every tab.
    // Without this, a drill-down tab (e.g. By state) is a bare table with no
    // statement of which metric it belongs to. The name also carries
    // id="modal-title", the dialog's aria-labelledby target.
    const ctx = document.createElement('div');
    ctx.className = 'modal-context';
    const nameEl = clone.querySelector('.card-metric');
    const defEl = clone.querySelector('.card-plain');
    if (nameEl) { nameEl.id = 'modal-title'; ctx.appendChild(nameEl); }
    if (defEl) ctx.appendChild(defEl);
    body.appendChild(ctx);

    // --- Tabbed layout (Hawaii-dashboard pattern) ----------------------
    // The card carries its drill-down "views" (By state / By sex / By
    // district) in a hidden .card-views block. Lift each into its own modal
    // tab so the card face stays uncluttered while the detail view keeps the
    // full data one click away. An "Overview" tab holds the cloned card
    // (chart, comparisons, About). Metrics without extra views get no tab bar.
    const panels = document.createElement('div');
    panels.className = 'modal-panels';
    const overview = document.createElement('div');
    overview.className = 'modal-panel active';
    overview.dataset.view = 'overview';
    overview.appendChild(clone);
    panels.appendChild(overview);

    const views = Array.from(clone.querySelectorAll('.card-views > details[data-view-id]'));
    if (views.length) {
      const tabBar = document.createElement('div');
      tabBar.className = 'modal-tabs';
      tabBar.setAttribute('role', 'tablist');
      const mkTab = (label, sub, view, active) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'modal-tab' + (active ? ' active' : '');
        b.setAttribute('role', 'tab');
        b.dataset.view = view;
        b.innerHTML = '<span>' + label + '</span>' +
          (sub ? '<span class="tab-sub">' + sub + '</span>' : '');
        b.addEventListener('click', () => switchView(view));
        return b;
      };
      tabBar.appendChild(mkTab('Overview', 'Chart and summary', 'overview', true));
      views.forEach((d) => {
        const vid = d.getAttribute('data-view-id') || 'view';
        const label = d.getAttribute('data-view-label') || 'View';
        const sub = d.getAttribute('data-view-sub') || '';
        const panel = document.createElement('div');
        panel.className = 'modal-panel modal-panel-view';
        panel.dataset.view = vid;
        // Move the disclosure's content (minus its <summary>) into the panel;
        // the tab itself is now the label, so the summary is redundant.
        Array.from(d.childNodes).forEach((n) => {
          if (n.nodeType === 1 && n.tagName === 'SUMMARY') return;
          panel.appendChild(n);
        });
        d.remove();
        panels.appendChild(panel);
        tabBar.appendChild(mkTab(label, sub, vid, false));
      });
      body.appendChild(tabBar);
    }
    body.appendChild(panels);

    activeMid = card.getAttribute('data-metric-id') || null;

    // Reveal the modal first so the layout pass settles and the wrapper
    // picks up its 440px CSS height. Chart.js measures its container at
    // construction, so we defer instantiation to the next frame.
    overlay.hidden = false;
    document.body.classList.add('modal-open');
    closeBtn.focus();

    // Re-render every chart in the clone on a fresh canvas: the overview chart
    // plus any per-tab chart (e.g. pop-share's by-district concentration curve).
    // The clone's canvas ids still match the originals, which are the CHART_SPECS
    // keys. A chart whose tab is hidden is created 0-size and auto-resizes
    // (responsive) when shown; switchView also nudges it.
    // Query `body` not `clone`: per-tab canvases were just moved out of the
    // clone into their own panels, so they are no longer clone descendants.
    body.querySelectorAll('canvas').forEach((cv) => {
      const origId = cv.id;
      const spec = CHART_SPECS[origId];
      if (!spec || !factories[spec.fnName]) return;
      cv.removeAttribute('width');
      cv.removeAttribute('height');
      cv.style.width = '';
      cv.style.height = '';
      cv.id = origId + '-modal';
      // trendChart's signature is (id, years, seriesMap, allSeries, suffix,
      // decimals, hasBreak, mode). Preserve args 0-5 and force mode='modal'
      // at position 6 so it lands in the correct slot.
      let args = spec.args;
      if (spec.fnName === 'trendChart') {
        args = spec.args.slice(0, 6);
        while (args.length < 6) args.push(undefined);
        args.push('modal');
      }
      factories[spec.fnName](cv.id, ...args);
      const ch = Chart.getChart(cv.id);
      if (ch) modalCharts.push(ch);
    });
    // Force a resize after layout settles so labels reflow into the modal's
    // larger real estate (Chart.js measures at construction).
    requestAnimationFrame(() => modalCharts.forEach((c) => c && c.resize()));

    // Honour a requested initial tab (e.g. a card-face "By state" hint). The
    // chart was built above while Overview was visible so Chart.js could
    // measure it; only now do we reveal the requested view.
    if (targetView && targetView !== 'overview') switchView(targetView);

    // Reflect the open metric + tab in the address bar as a shareable clean
    // path (switchView already did this for a non-overview target).
    setMetricUrl(activeMid, targetView || 'overview');
    if (typeof gtag === 'function' && activeMid) {
      gtag('event', 'metric_opened', { metric_id: activeMid });
    }
  }

  function closeChart() {
    modalCharts.forEach((c) => { try { c.destroy(); } catch (e) { /* already gone */ } });
    modalCharts = [];
  }

  function closeModal() {
    ShareMenu.close();
    closeChart();
    overlay.hidden = true;
    document.body.classList.remove('modal-open');
    body.innerHTML = '';
    activeMid = null;
    // Reset the address bar to the site root so closing leaves a shareable URL.
    if (location.pathname !== '/' || location.hash) {
      history.replaceState(null, '', '/' + location.search);
    }
  }

  function openByMid(mid, view) {
    if (!mid) return false;
    const card = document.querySelector('.cards .card[data-metric-id="' + CSS.escape(mid) + '"]');
    if (!card) return false;
    openModal(card, view);
    return true;
  }

  closeBtn.addEventListener('click', closeModal);
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay) closeModal();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !overlay.hidden) {
      closeModal();
      return;
    }
    // Focus trap: cycle Tab focus only among interactive elements inside the
    // open modal so screen-reader / keyboard users can't tab into the page
    // behind the overlay.
    if (e.key === 'Tab' && !overlay.hidden) {
      const focusables = overlay.querySelectorAll(
        'a[href], button:not([disabled]), input, select, textarea, summary, [tabindex]:not([tabindex="-1"])'
      );
      if (!focusables.length) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    }
  });

  // --- Share menu (Hawaii-dashboard pattern) ---------------------------
  // A small popover: Copy link / Email / X / LinkedIn / Bluesky. On a touch
  // device with a native share sheet we use that instead. The shared URL is the
  // ACTIVE tab's clean permalink, so the preview unfurls from the matching
  // per-view stub's OG meta. Chrome only (slate-blue accent), never maroon.
  const ShareMenu = (function () {
    const ICON = {
      copy: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1"/><path d="M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1"/></svg>',
      email: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="m2 7 10 6 10-6"/></svg>',
      x: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M18.9 1.6h3.3l-7.2 8.2L23.7 22h-6.6l-5.2-6.8L5.9 22H2.6l7.7-8.8L1 1.6h6.8l4.7 6.2zM17.7 20h1.8L7.1 3.5H5.1z"/></svg>',
      linkedin: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M20.4 3H3.6a.6.6 0 0 0-.6.6v16.8a.6.6 0 0 0 .6.6h16.8a.6.6 0 0 0 .6-.6V3.6a.6.6 0 0 0-.6-.6zM8.3 18.3H5.6V9.7h2.7v8.6zM6.9 8.5a1.6 1.6 0 1 1 0-3.1 1.6 1.6 0 0 1 0 3.1zm11.4 9.8h-2.7v-4.2c0-1 0-2.3-1.4-2.3s-1.6 1.1-1.6 2.2v4.3H9.9V9.7h2.6v1.2h.1c.4-.7 1.2-1.4 2.5-1.4 2.7 0 3.2 1.8 3.2 4.1v4.7z"/></svg>',
      bluesky: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M6.3 4.2C8.6 5.9 11 9.4 12 11.3c1-1.9 3.4-5.4 5.7-7.1 1.7-1.2 4.3-2.2 4.3 1.7 0 .8-.5 5.2-.7 5.9-.8 2.4-3.2 3-5.4 2.7 3.8.6 4.8 2.8 2.7 4.9-4 4-5.7-1-6.1-2.3-.1-.2-.1-.3-.2-.3s-.1.1-.2.3c-.4 1.3-2.1 6.3-6.1 2.3-2.1-2.1-1.1-4.3 2.7-4.9-2.2.3-4.6-.3-5.4-2.7-.2-.7-.7-5.1-.7-5.9 0-3.9 2.6-2.9 4.3-1.7z"/></svg>',
    };
    let menu = null, anchor = null;
    function close() {
      if (menu) { menu.remove(); menu = null; }
      if (anchor) { anchor.setAttribute('aria-expanded', 'false'); anchor = null; }
      document.removeEventListener('click', onDoc, true);
      document.removeEventListener('keydown', onKey, true);
      window.removeEventListener('resize', close);
      window.removeEventListener('scroll', close, true);
    }
    function onDoc(e) {
      if (!menu) return;
      if (menu.contains(e.target) || (anchor && anchor.contains(e.target))) return;
      close();
    }
    function onKey(e) {
      if (!menu) return;
      if (e.key === 'Escape') { const a = anchor; close(); if (a) a.focus(); e.stopPropagation(); e.preventDefault(); return; }
      if (e.key === 'Tab') {
        e.stopPropagation();
        const items = Array.from(menu.querySelectorAll('.share-menu-item'));
        if (!items.length) return;
        const first = items[0], last = items[items.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    }
    function place() {
      const r = anchor.getBoundingClientRect();
      let top = r.bottom + 6;
      if (top + menu.offsetHeight + 8 > window.innerHeight && r.top - menu.offsetHeight - 6 > 0)
        top = r.top - menu.offsetHeight - 6;
      let left = Math.min(r.right - menu.offsetWidth, window.innerWidth - menu.offsetWidth - 8);
      left = Math.max(8, left);
      menu.style.top = top + 'px';
      menu.style.left = left + 'px';
    }
    function mkItem(method, label, href, onClick) {
      const el = document.createElement(href ? 'a' : 'button');
      el.className = 'share-menu-item';
      el.setAttribute('role', 'menuitem');
      if (href) { el.href = href; el.target = '_blank'; el.rel = 'noopener'; }
      else { el.type = 'button'; }
      el.innerHTML = ICON[method] + '<span>' + label + '</span>';
      el.addEventListener('click', onClick);
      return el;
    }
    function open(btn, opts) {
      if (menu && anchor === btn) { close(); return; }   // toggle
      const touch = window.matchMedia && window.matchMedia('(hover: none) and (pointer: coarse)').matches;
      if (touch && navigator.share) {
        navigator.share({ title: opts.title, text: opts.lede, url: opts.url })
          .then(() => opts.track && opts.track('native')).catch(() => {});
        return;
      }
      close();
      anchor = btn;
      const url = opts.url, title = opts.title, lede = opts.lede;
      const track = (m) => { try { if (opts.track) opts.track(m); } catch (e) {} };
      menu = document.createElement('div');
      menu.className = 'share-menu';
      menu.setAttribute('role', 'menu');
      menu.appendChild(mkItem('copy', 'Copy link', null, (e) => {
        e.preventDefault();
        const it = e.currentTarget, span = it.querySelector('span');
        const finish = () => { if (span) span.textContent = 'Copied'; it.classList.add('copied'); track('copy'); setTimeout(close, 900); };
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(url).then(finish, finish);
        else finish();
      }));
      menu.appendChild(mkItem('email', 'Email',
        'mailto:?subject=' + encodeURIComponent(title) + '&body=' + encodeURIComponent(lede + '\\n\\n' + url),
        () => { track('email'); close(); }));
      menu.appendChild(mkItem('x', 'Share on X',
        'https://x.com/intent/post?text=' + encodeURIComponent(title) + '&url=' + encodeURIComponent(url),
        () => { track('x'); close(); }));
      menu.appendChild(mkItem('linkedin', 'Share on LinkedIn',
        'https://www.linkedin.com/sharing/share-offsite/?url=' + encodeURIComponent(url),
        () => { track('linkedin'); close(); }));
      menu.appendChild(mkItem('bluesky', 'Share on Bluesky',
        'https://bsky.app/intent/compose?text=' + encodeURIComponent(title + ' ' + url),
        () => { track('bluesky'); close(); }));
      document.body.appendChild(menu);
      btn.setAttribute('aria-expanded', 'true');
      place();
      document.addEventListener('click', onDoc, true);
      document.addEventListener('keydown', onKey, true);
      window.addEventListener('resize', close);
      window.addEventListener('scroll', close, true);
      const first = menu.querySelector('.share-menu-item');
      if (first) first.focus();
    }
    return { open, close };
  })();

  // Share button -> open the menu for the ACTIVE tab's permalink.
  shareBtn.setAttribute('aria-haspopup', 'menu');
  shareBtn.setAttribute('aria-expanded', 'false');
  shareBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    if (!activeMid) return;
    const card = body.querySelector('.card');
    const name = card ? (card.getAttribute('data-metric-name') || activeMid) : activeMid;
    const activeTabEl = body.querySelector('.modal-tab.active');
    const view = activeTabEl ? activeTabEl.dataset.view : 'overview';
    const labelSpan = activeTabEl ? activeTabEl.querySelector('span') : null;
    const viewLabel = (view && view !== 'overview' && labelSpan) ? labelSpan.textContent : '';
    // Overview shares carry ?open=1: the landing page bounces those visitors
    // straight into this modal (user call, GD - recipients expect the app,
    // and the landing's tables duplicate the modal tabs), while the bare
    // /m/{id}/ URL stays the static, indexable landing. View shares already
    // hop via their redirect stubs.
    const url = location.origin + '/m/' + encodeURIComponent(activeMid) + '/' +
      (view && view !== 'overview' ? encodeURIComponent(view) + '/' : '?open=1');
    ShareMenu.open(shareBtn, {
      url: url,
      title: 'muslimdata.in: ' + name + (viewLabel ? ' (' + viewLabel + ')' : ''),
      lede: name,
      track: (method) => { if (typeof gtag === 'function') gtag('event', 'share_clicked', { metric_id: activeMid, view: view, method: method }); },
    });
  });

  document.querySelectorAll('.cards .card').forEach((card) => {
    card.addEventListener('click', (e) => {
      // A card-face "view" hint (e.g. "By state") opens the modal straight to
      // that tab; data-view-id matches the modal tab's data-view + URL segment.
      const viewLink = e.target.closest('.card-view-link');
      if (viewLink) {
        openModal(card, viewLink.getAttribute('data-view-id') || undefined);
        return;
      }
      // The card title is a real <a href="/m/{id}/"> so crawlers, keyboard
      // users and cmd-click can reach the landing page. For a plain left-click
      // keep the app behaviour: open the modal (which rewrites the address bar
      // to that same /m/{id}/ path). Modified clicks navigate normally.
      const titleLink = e.target.closest('.card-metric a');
      if (titleLink) {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
        e.preventDefault();
        openModal(card);
        return;
      }
      // Let links, summaries, and download triggers behave normally.
      if (e.target.closest('a, summary, details, button')) return;
      openModal(card);
    });
  });

  // Hash routing: open the matching modal on page load or hash change. The hash
  // form is #{mid} or #{mid}/{view} (the per-tab stub's redirect target);
  // openModal then rewrites the address bar to the clean /m/{mid}/{view}/ path.
  function handleHash() {
    const raw = location.hash.replace(/^#/, '');
    if (!raw) {
      if (!overlay.hidden) closeModal();
      return;
    }
    const slash = raw.indexOf('/');
    const mid = slash === -1 ? raw : raw.slice(0, slash);
    const view = slash === -1 ? undefined : raw.slice(slash + 1);
    openByMid(mid, view);
  }
  window.addEventListener('hashchange', handleHash);
  if (location.hash) handleHash();
})();
</script>
</body>
</html>
"""


STUB_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="{description}">
<link rel="canonical" href="{canonical_url}">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="icon" href="/favicon.ico" sizes="32x32">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="theme-color" content="#fafaf7">
<meta property="og:title" content="{og_title}">
<meta property="og:description" content="{description}">
<meta property="og:url" content="{og_url}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="muslimdata.in">
<meta property="og:image" content="{og_image_url}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{og_image_alt}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{og_title}">
<meta name="twitter:description" content="{description}">
<meta name="twitter:image" content="{og_image_url}">
<meta http-equiv="refresh" content="0; url={refresh_url}">
<script>location.replace({redirect_target});</script>
<style>body{{font:14px -apple-system,system-ui,sans-serif;color:#666;padding:40px;text-align:center}}</style>
<!--DATASET_JSONLD-->
</head>
<body>
<p>Redirecting to <a href="{refresh_url}">muslimdata.in</a>...</p>
</body>
</html>
"""


# ----- Open Graph / Twitter Card image renderer -----
# 1200x630 PNG per metric, written to docs/og/{mid}.png, referenced from the
# matching stub page's <meta og:image>. Reuses the same hero + comparison
# helpers the card grid uses so social previews match the live card values.

OG_W, OG_H = 1200, 630
_OG_FONT_REGULAR = "/System/Library/Fonts/Supplemental/Arial.ttf"
_OG_FONT_BOLD = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
_OG_BG = (250, 250, 247)      # site bg cream
_OG_FG = (26, 26, 26)         # body fg
_OG_MUTED = (102, 102, 102)   # site --muted
_OG_ACCENT = (123, 29, 34)    # site --muslim maroon (hero value + wordmark)
_OG_TIER = {                  # comp-pill TEXT polarity only: --positive/--negative/--neutral
    "good": (6, 95, 70),
    "bad": (153, 27, 27),
    "mid": (85, 85, 85),
    "neutral": (85, 85, 85),
}


def _og_font(size: int, bold: bool = False):
    path = _OG_FONT_BOLD if bold else _OG_FONT_REGULAR
    try:
        return ImageFont.truetype(path, size)
    except (OSError, AttributeError):
        return ImageFont.load_default()


def _og_wrap(draw, text: str, font, max_w: int, max_lines: int = 2) -> list[str]:
    """Greedy word-wrap by pixel width. Last line is ellipsised if it overflows."""
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = (cur + " " + w).strip()
        if draw.textlength(cand, font=font) <= max_w:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > max_w:
            last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
        lines[-1] = last + "…"
    return lines


def _og_data_for_metric(m: dict):
    """Compute the OG payload for one metric using the same data path the
    card grid uses. Returns None when the metric has no carded display."""
    disp = m.get("display", {}).get("scorecard")
    if not disp or disp.get("include", True) is False:
        return None
    mid = m["id"]
    name = m.get("name", disp.get("label", mid))
    unit = disp["unit_format"]
    hib = disp.get("higher_is_better", m.get("higher_is_better"))
    special = disp.get("special_render")
    caption = CAPTION.get(mid, "")
    polarity = "Higher is better" if hib is True else ("Lower is better" if hib is False else "")

    if special == "time_series_count":
        rows = sorted([r for r in load_metric(mid) if r["geography_level"] == "national"],
                      key=lambda r: int(r["year"]))
        if not rows:
            return None
        val = int(float(rows[-1]["value"]))
        comp_label = comp_value = ""
        if len(rows) >= 2:
            first = int(float(rows[0]["value"]))
            comp_label = f"{rows[0]['year']} → {rows[-1]['year']}"
            comp_value = f"{first:,} → {val:,}"
        return dict(name=name, hero=f"{val:,}", caption=caption or "events",
                    year=str(rows[-1]["year"]), comp_label=comp_label,
                    comp_value=comp_value, comp_class="mid",
                    polarity="Lower is better")

    if special == "time_series_latest":
        rows = sorted([r for r in load_metric(mid) if r["geography_level"] == "national"],
                      key=lambda r: int(r["year"]))
        if not rows:
            return None
        val = float(rows[-1]["value"])
        gap = val - MUSLIM_POP_SHARE
        cls = "bad" if gap < 0 else ("good" if gap > 0 else "mid")
        seats = _ls_seats() if mid == "ls-share" else []
        if seats:
            # Seats, not % (Commit FW) — keep the OG/landing hero consistent
            # with the card hero.
            mps, total = seats[-1][1], seats[-1][2]
            parity = round(MUSLIM_POP_SHARE / 100 * total)
            return dict(name=name, hero=str(mps), caption=caption,
                        year=str(rows[-1]["year"]),
                        comp_label="vs population",
                        comp_value=f"{mps - parity:+d} seats (parity {parity})",
                        comp_class=cls, polarity=polarity)
        return dict(name=name, hero=fmt_num(val, unit), caption=caption,
                    year=str(rows[-1]["year"]),
                    comp_label="vs population", comp_value=f"{gap:+.1f}pp",
                    comp_class=cls, polarity=polarity)

    # muslim-only cards (no community comparator)
    if mid in ("pop-share", "district-concentration-top100"):
        muslim = _nat_by_religion(mid).get("muslim")
        if muslim is None:
            return None
        year = _year_of(mid)
        return dict(name=name, hero=fmt_num(muslim, unit), caption=caption,
                    year=str(year) if year else "", comp_label="",
                    comp_value="", comp_class="mid", polarity=polarity)

    # default comparison card — mirror _card_comparison()
    nat = _nat_by_religion(mid)
    muslim = nat.get("muslim")
    if muslim is None:
        return None
    all_v = nat.get("all")
    years, series, _ = _nat_trend(mid)
    comp_label = "vs all communities"
    if years:
        all_series, _, pill_label = _comparison_series(series, years)
        if all_series:
            latest = next((v for v in reversed(all_series) if v is not None), None)
            if latest is not None:
                all_v = latest
                comp_label = pill_label or comp_label
    comp_value = ""
    comp_class = "mid"
    if all_v is not None:
        gap = muslim - all_v
        cls = _verdict(gap, hib)
        comp_value = f"{_gap_str(gap, unit)} {_verdict_word(cls, gap)}"
        comp_class = cls
    year = _year_of(mid)
    return dict(name=name, hero=fmt_num(muslim, unit), caption=caption,
                year=str(year) if year else "",
                comp_label=comp_label if comp_value else "",
                comp_value=comp_value, comp_class=comp_class, polarity=polarity)


def _state_extremes(mid: str):
    """(hi_name, hi_val, lo_name, lo_val) for a metric's state-level feature
    series (Muslim where the metric splits by religion, else the dominant
    series), each state at its OWN latest year. None if no state rows. Mirrors
    the feature-selection logic in _state_details so the OG nugget matches the
    'By state' tab."""
    from collections import defaultdict
    rows = [r for r in load_metric(mid) if r["geography_level"] == "state"]
    if not rows:
        return None
    latest_year: dict[str, int] = defaultdict(int)
    for r in rows:
        y = int(r["year"])
        if y > latest_year[r["geography_code"]]:
            latest_year[r["geography_code"]] = y
    by_geo: dict[str, dict] = defaultdict(dict)
    for r in rows:
        g = r["geography_code"]
        if int(r["year"]) == latest_year[g]:
            by_geo[g][r["religion"]] = float(r["value"])
    if any("muslim" in v for v in by_geo.values()):
        feature = "muslim"
    else:
        keys = [k for v in by_geo.values() for k in v]
        feature = max(set(keys), key=keys.count) if keys else "all"
    vals = [(g, v[feature]) for g, v in by_geo.items() if feature in v]
    if not vals:
        return None
    hi = max(vals, key=lambda x: x[1])
    lo = min(vals, key=lambda x: x[1])
    return state_label(hi[0]), hi[1], state_label(lo[0]), lo[1]


def _og_view_data(m: dict, view: dict):
    """OG payload for one metric VIEW (by-state / by-sex / by-district): the base
    metric card payload plus a `view_label` badge and a one-line `view_detail`
    data nugget. Falls back to the view's sub-label if the nugget can't be
    computed. Returns None when the base metric has no carded payload."""
    base = _og_data_for_metric(m)
    if not base:
        return None
    mid = m["id"]
    unit = m["display"]["scorecard"]["unit_format"]
    vid = view["id"]
    detail = ""
    if vid == "by-state":
        ex = _state_extremes(mid)
        if ex:
            hi_n, hi_v, lo_n, lo_v = ex
            detail = (f"Highest {hi_n} {fmt_num(hi_v, unit)} · "
                      f"Lowest {lo_n} {fmt_num(lo_v, unit)}")
    elif vid == "by-sex":
        rows = [r for r in load_metric(mid, sex=None)
                if r["geography_level"] == "national" and r["religion"] == "muslim"
                and r["sex"] in ("male", "female")]
        if rows:
            latest = max(int(r["year"]) for r in rows)
            bys = {r["sex"]: float(r["value"]) for r in rows if int(r["year"]) == latest}
            if "male" in bys and "female" in bys:
                detail = (f"Muslim male {fmt_num(bys['male'], unit)} · "
                          f"female {fmt_num(bys['female'], unit)}")
    elif vid == "work-status":
        lf, wp = _nat_by_religion("lfpr-15plus"), _nat_by_religion("wpr-15plus")
        if "muslim" in lf and "muslim" in wp:
            detail = (f"Muslim {fmt_num(lf['muslim'], unit)} in labour force · "
                      f"{fmt_num(wp['muslim'], unit)} working")
    elif vid == "by-district":
        # The by-district view's data always comes from the concentration
        # canonical (it hosts the top-100 ranking), regardless of the host card.
        try:
            conc = _nat_by_religion("district-concentration-top100").get("muslim")
            _, top10 = _district_cumulative("district-concentration-top100")
            detail = (f"{_round_str(conc, 1)}% in the top 100 districts · "
                      f"top 10 hold {_round_str(top10, 1)}%")
        except Exception:
            detail = ""
    elif vid == "by-age":
        rows = [r for r in load_metric("pop-share-by-age")
                if r["geography_level"] == "national" and r.get("age_band") == "0-9"]
        by = {r["religion"]: float(r["value"]) for r in rows}
        if "muslim" in by and "hindu" in by:
            detail = (f"{_round_str(by['muslim'], 1)}% of Muslims are under 10 · "
                      f"{_round_str(by['hindu'], 1)}% of Hindus")
    elif vid == "by-growth":
        rows = [r for r in load_metric("pop-growth-decadal")
                if r["geography_level"] == "national"]
        by = {r["religion"]: float(r["value"]) for r in rows}
        if "muslim" in by and "hindu" in by:
            detail = (f"Muslim +{_round_str(by['muslim'], 1)}% · "
                      f"Hindu +{_round_str(by['hindu'], 1)}% (2001-2011)")
    elif vid in FOLDED_VIEW_METRIC:
        # Folded companion metric (Commit FE): the nugget is the companion's
        # own latest national Muslim-vs-Hindu read, in the companion's unit.
        fmid = FOLDED_VIEW_METRIC[vid]
        fdisp = (METRIC_META.get(fmid, {}).get("display") or {}).get("scorecard") or {}
        funit = fdisp.get("unit_format", unit)
        by = _nat_by_religion(fmid)
        if vid == "assemblies":
            if by.get("muslim") is not None:
                detail = (f"Muslim {fmt_num(by['muslim'], funit)} of assembly seats · "
                          f"vs {_round_str(MUSLIM_POP_SHARE, 1)}% of population")
        elif by.get("muslim") is not None:
            bits = [f"Muslim {fmt_num(by['muslim'], funit)}"]
            if by.get("hindu") is not None:
                bits.append(f"Hindu {fmt_num(by['hindu'], funit)}")
            detail = " · ".join(bits)
    if not detail:
        detail = view.get("sub", "")
    return dict(base, view_label=view["label"], view_detail=detail)


def _render_og_image(out_path: pathlib.Path, payload: dict) -> None:
    """Draw a 1200x630 PNG to out_path from the OG payload."""
    img = Image.new("RGB", (OG_W, OG_H), _OG_BG)
    draw = ImageDraw.Draw(img)
    margin = 64
    # Top accent rule + brand row.
    draw.rectangle([(0, 0), (OG_W, 12)], fill=_OG_ACCENT)
    draw.text((margin, 36), "muslimdata.in", font=_og_font(28, bold=True), fill=_OG_ACCENT)
    # Top-right badge: the view name (accent) for a per-view card, else the
    # polarity hint (muted) for the base metric card.
    if payload.get("view_label"):
        badge_font = _og_font(22, bold=True)
        badge_text = payload["view_label"].upper()
        badge_w = draw.textlength(badge_text, font=badge_font)
        draw.text((OG_W - margin - badge_w, 42), badge_text, font=badge_font, fill=_OG_ACCENT)
    elif payload.get("polarity"):
        pol_font = _og_font(20, bold=True)
        pol_text = payload["polarity"].upper()
        pol_w = draw.textlength(pol_text, font=pol_font)
        draw.text((OG_W - margin - pol_w, 42), pol_text, font=pol_font, fill=_OG_MUTED)
    # Metric name, up to 2 lines.
    name_font = _og_font(56, bold=True)
    name_lines = _og_wrap(draw, payload["name"], name_font, OG_W - 2 * margin, max_lines=2)
    for i, line in enumerate(name_lines):
        draw.text((margin, 130 + i * 68), line, font=name_font, fill=_OG_FG)
    # Hero number (left half), shrunk to fit: a wide INR hero ("INR 30,104",
    # "INR 15.0 lakh") must stop short of whichever right-hand block this
    # card carries (BREAKDOWN nugget at x=620, or the right-aligned
    # comparison whose width depends on its text).
    hero_y = 310
    if payload.get("view_label") and payload.get("view_detail"):
        hero_max_w = 620 - margin - 24
    elif payload.get("comp_label") and payload.get("comp_value"):
        comp_w = max(
            draw.textlength(payload["comp_label"], font=_og_font(28)),
            draw.textlength(payload["comp_value"], font=_og_font(54, bold=True)))
        hero_max_w = (OG_W - margin - comp_w) - margin - 24
    else:
        hero_max_w = OG_W - 2 * margin
    hero_size = 180
    hero_font = _og_font(hero_size, bold=True)
    while (hero_size > 80
           and draw.textlength(payload["hero"], font=hero_font) > hero_max_w):
        hero_size -= 8
        hero_font = _og_font(hero_size, bold=True)
    # Keep the number's optical baseline where the 180px one sat.
    draw.text((margin, hero_y + (180 - hero_size) // 2), payload["hero"],
              font=hero_font, fill=_OG_ACCENT)
    cap_y = hero_y + 200
    if payload.get("caption"):
        draw.text((margin, cap_y), payload["caption"], font=_og_font(28), fill=_OG_FG)
        cap_y += 40
    if payload.get("year"):
        draw.text((margin, cap_y), payload["year"], font=_og_font(24), fill=_OG_MUTED)
    # Right column: for a per-view card, a "BREAKDOWN" data nugget (e.g. highest/
    # lowest state, male vs female, top-10 district share); otherwise the
    # comparison block (vs all communities / vs Hindu), when present.
    if payload.get("view_label") and payload.get("view_detail"):
        col_x = 620
        head_font = _og_font(24, bold=True)
        draw.text((col_x, hero_y + 10), "BREAKDOWN", font=head_font, fill=_OG_MUTED)
        nug_font = _og_font(34, bold=True)
        nug_lines = _og_wrap(draw, payload["view_detail"], nug_font,
                             OG_W - margin - col_x, max_lines=4)
        for i, line in enumerate(nug_lines):
            draw.text((col_x, hero_y + 56 + i * 46), line, font=nug_font, fill=_OG_FG)
    elif payload.get("comp_label") and payload.get("comp_value"):
        right_x = OG_W - margin
        label_font = _og_font(28)
        val_font = _og_font(54, bold=True)
        label_w = draw.textlength(payload["comp_label"], font=label_font)
        val_w = draw.textlength(payload["comp_value"], font=val_font)
        draw.text((right_x - label_w, hero_y + 40),
                  payload["comp_label"], font=label_font, fill=_OG_MUTED)
        draw.text((right_x - val_w, hero_y + 90),
                  payload["comp_value"], font=val_font,
                  fill=_OG_TIER.get(payload.get("comp_class", "mid"), _OG_MUTED))
    # Footer.
    foot = "The state of Muslim India, in data · Hindu and all-India comparison baselines"
    draw.text((margin, OG_H - 60), foot, font=_og_font(22), fill=_OG_MUTED)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG", optimize=True)


def _render_og_default(out_path: pathlib.Path) -> None:
    """Generic site OG card — used by the homepage and About page."""
    img = Image.new("RGB", (OG_W, OG_H), _OG_BG)
    draw = ImageDraw.Draw(img)
    margin = 64
    draw.rectangle([(0, 0), (OG_W, 12)], fill=_OG_ACCENT)
    draw.text((margin, 36), "muslimdata.in", font=_og_font(28, bold=True), fill=_OG_ACCENT)
    title_font = _og_font(86, bold=True)
    title_lines = _og_wrap(draw, "The state of Muslim India, in data.",
                           title_font, OG_W - 2 * margin, max_lines=2)
    y = 180
    for line in title_lines:
        draw.text((margin, y), line, font=title_font, fill=_OG_FG)
        y += 104
    draw.text((margin, y + 20), f"{len(_carded_metrics())} indicators across 6 themes.",
              font=_og_font(32), fill=_OG_FG)
    draw.text((margin, y + 70), "Hindu and all-India comparison baselines on every metric.",
              font=_og_font(32), fill=_OG_MUTED)
    draw.text((margin, OG_H - 60),
              "Census · NFHS · PLFS · AISHE · NCRB · PRS-ECI",
              font=_og_font(22), fill=_OG_MUTED)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG", optimize=True)


def _emit_og_images(out_dir: pathlib.Path, view_map: dict | None = None) -> int:
    """Generate 1200x630 PNGs: /og/{mid}.png per metric, /og/{mid}-{view}.png per
    modal view (by-state / by-sex / by-district), plus /og/default.png for the
    homepage and About page. Returns the total count written."""
    if Image is None:
        print("WARN: Pillow not installed; skipping OG image generation")
        return 0
    import yaml as _yaml
    with (REPO_ROOT / "manifest" / "metrics.yaml").open() as f:
        data = _yaml.safe_load(f)
    view_map = view_map or {}
    og_dir = out_dir / "og"
    og_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    for m in data["metrics"]:
        payload = _og_data_for_metric(m)
        if not payload:
            continue
        _render_og_image(og_dir / f"{m['id']}.png", payload)
        written += 1
        for view in view_map.get(m["id"], []):
            vpayload = _og_view_data(m, view)
            if not vpayload:
                continue
            _render_og_image(og_dir / f"{m['id']}-{view['id']}.png", vpayload)
            written += 1
    _render_og_default(og_dir / "default.png")
    return written


def _emit_metric_stubs(out_dir: pathlib.Path, view_map: dict | None = None) -> int:
    """Write per-VIEW redirect stub pages at /m/{mid}/{view}/index.html (the
    overview /m/{mid}/ is a full landing page, see _emit_metric_landings). Each
    view stub carries its own OG meta (title, description, per-view OG image) and
    client-redirects into the main page's #{mid}/{view} hash so the modal
    auto-opens on the right tab; it canonicalises to the overview landing page to
    consolidate SEO. Returns the count of stubs written."""
    import yaml as _yaml
    with (REPO_ROOT / "manifest" / "metrics.yaml").open() as f:
        data = _yaml.safe_load(f)
    view_map = view_map or {}
    stubs_root = out_dir / "m"
    stubs_root.mkdir(parents=True, exist_ok=True)
    written = 0

    def _write(sub_path, og_url_path, canonical_url, title, og_title,
               description, og_image, redirect_hash, jsonld):
        # 240-char cap so the description fits inside what social cards display.
        if len(description) > 240:
            description = description[:237].rstrip() + "..."
        page = STUB_TEMPLATE.format(
            title=html.escape(title),
            og_title=html.escape(og_title),
            description=html.escape(description),
            og_image_alt=html.escape(
                f"{og_title}: Indian Muslims vs Hindu and all-India baselines on muslimdata.in"),
            canonical_url=canonical_url,
            og_url=f"{SITE_URL}/{og_url_path}",
            og_image_url=f"{SITE_URL}/og/{og_image}",
            refresh_url=f"/#{redirect_hash}",
            redirect_target=json.dumps(f"/#{redirect_hash}"),
        )
        page = page.replace("<!--DATASET_JSONLD-->", jsonld)
        d = stubs_root / sub_path
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(page)

    for m in data["metrics"]:
        disp = m.get("display", {}).get("scorecard")
        if not disp or disp.get("include", True) is False:
            continue
        mid = m["id"]
        name = m.get("name", disp.get("label", mid))
        overview_canonical = f"{SITE_URL}/m/{mid}/"
        # Per-view stubs (canonical -> overview landing page; own OG image + title).
        for view in view_map.get(mid, []):
            vid, vlabel, vsub = view["id"], view["label"], view.get("sub", "")
            vdesc = (f"{name} {vlabel.lower()}"
                     + (f" ({vsub})" if vsub else "")
                     + ", with Hindu and all-India baselines on muslimdata.in.")
            _write(
                sub_path=f"{mid}/{vid}",
                og_url_path=f"m/{mid}/{vid}/",
                canonical_url=overview_canonical,
                title=f"{name}, {vlabel.lower()}: muslimdata.in",
                og_title=f"{name} · {vlabel}",
                description=vdesc,
                og_image=f"{mid}-{vid}.png",
                redirect_hash=f"{mid}/{vid}",
                jsonld="",
            )
            written += 1
    return written


# ----- Per-metric landing pages (full, indexable; Hawaii /c/{slug}/ analog) -----
# Replaces the old /m/{mid}/ redirect stub with a real self-canonical page:
# hero + comparison, national-by-religion table, the same state/sex/district
# breakdown tables the modal shows, methodology + sources, related-metric links,
# and Dataset + BreadcrumbList JSON-LD, with a CTA into the interactive chart at
# /#{mid}. The per-view stubs (/m/{mid}/{view}/) still redirect + canonicalise here.
# Landing-page CSS, shared by LANDING_TEMPLATE and STATE_TEMPLATE via the
# /*LANDING_CSS*/ marker (same trick as /*NARRATIVE_CSS*/) so a state page
# cannot drift visually from a metric page.
LANDING_CSS = """
  /* A breakdown table can be wider than a phone (pop-share's by-age table is
     7 community columns). Scroll it inside its own box; letting it push the
     page gives every landing a horizontal scroll. Mirrors .scorecard-scroll. */
  .breakdown-scroll { overflow-x: auto; -webkit-overflow-scrolling: touch; }  :root {
    --fg:#1a1a1a; --muted:#666; --bg:#fafaf7; --card:#fff; --rule:#e6e3da;
    --muslim:#7b1d22; --accent:#2c5f8a; --positive:#065F46; --negative:#991B1B;
  }
  * { box-sizing:border-box; }
  body { font:16px/1.6 -apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",Arial,sans-serif; color:var(--fg); background:var(--bg); margin:0; }
  .page { max-width:820px; margin:0 auto; padding:32px 24px 64px; }
  a { color:var(--accent); }
  .masthead { display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px 16px; margin-bottom:14px; padding-bottom:10px; border-bottom:1px solid var(--rule); }
  .masthead-brand { font-size:14px; font-weight:600; color:var(--fg); text-decoration:none; }
  .masthead-brand:hover { color:var(--accent); }
  .masthead-nav { display:flex; gap:14px; margin-right:auto; margin-left:24px; }
  .masthead-nav a { font-size:13px; color:var(--fg); text-decoration:none; font-weight:500; }
  .masthead-nav a:hover { color:var(--accent); }
  .masthead-meta { margin:0; font-size:12px; color:var(--muted); }
  .breadcrumb { font-size:13px; color:var(--muted); margin:14px 0 4px; }
  .breadcrumb a { color:var(--accent); text-decoration:none; }
  .breadcrumb a:hover { text-decoration:underline; }
  .breadcrumb [aria-current] { color:var(--fg); font-weight:600; }
  h1 { font-size:30px; margin:8px 0 8px; letter-spacing:-0.01em; line-height:1.2; }
  .lede { font-size:17px; color:var(--muted); margin:0 0 20px; max-width:60em; }
  .hero { display:flex; align-items:baseline; gap:8px; flex-wrap:wrap; margin:8px 0 4px; }
  .hero-value { font-size:2.6rem; font-weight:700; letter-spacing:-.02em; color:var(--muslim); font-feature-settings:"tnum"; }
  .hero-unit, .hero-year { font-size:15px; color:var(--muted); font-weight:500; }
  .data-currency { font-size:13.5px; color:var(--muted); margin:2px 0 8px; line-height:1.5; max-width:46em; }
  .polarity { font-size:12px; color:var(--muted); text-transform:uppercase; letter-spacing:.02em; margin:0 0 6px; font-weight:600; }
  .polarity span { color:var(--positive); }
  .compare { font-size:15px; color:var(--fg); margin:0 0 16px; }
  .compare b { font-feature-settings:"tnum"; }
  .compare b.good { color:var(--positive); } .compare b.bad { color:var(--negative); } .compare b.mid, .compare b.neutral { color:var(--muted); }
  .cta { display:inline-block; background:var(--accent); color:#fff; text-decoration:none; font-weight:600; font-size:15px; padding:11px 18px; border-radius:8px; margin:6px 0 8px; transition:background .15s; }
  .cta:hover { background:#234c70; }
  h2 { font-size:19px; margin:34px 0 8px; letter-spacing:-0.005em; }
  .breakdown-sub { font-size:13px; font-weight:400; color:var(--muted); margin-left:8px; }
  table { width:100%; border-collapse:collapse; margin:10px 0; font-size:14px; font-feature-settings:"tnum"; }
  th,td { text-align:right; padding:7px 10px; border-bottom:1px solid var(--rule); }
  th:first-child, td:first-child { text-align:left; }
  th { font-weight:600; color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.04em; }
  .scroll-table { max-height:380px; overflow-y:auto; border:1px solid var(--rule); border-radius:6px; margin:10px 0; }
  .scroll-table table { margin:0; }
  .scroll-table thead th { position:sticky; top:0; background:var(--card); }
  /* By-state magnitude bars (FH): same grammar as the modal tables. */
  .state-bar-table th:first-child, .state-bar-table td:first-child { width:1%; white-space:nowrap; }
  th.tbar-head { text-align:left; }
  td.tbar-cell { text-align:left; white-space:nowrap; }
  .tbar { display:inline-block; height:13px; background:rgba(123,29,34,.16); border-radius:2px; vertical-align:-2px; }
  .tbar-val { margin-left:6px; }
  .tbar-duo { display:inline-block; width:200px; max-width:100%; vertical-align:middle; }
  .tbar-duo .tbar-rep { display:block; height:7px; background:rgba(123,29,34,.55); border-radius:2px; }
  .tbar-duo .tbar-pop { display:block; height:7px; background:rgba(85,85,85,.38); border-radius:2px; margin-top:2px; }
  .src-note { font-size:13px; color:var(--muted); }
  .repro-tier { display:inline-block; font-size:11px; font-weight:700; letter-spacing:.04em; text-transform:uppercase; padding:1px 6px; border-radius:4px; margin-right:6px; vertical-align:1.5px; background:#eef2f7; color:var(--accent); border:1px solid #d6e0ea; white-space:nowrap; }
  .meta-block p { font-size:14.5px; line-height:1.6; max-width:60em; }
  .meta-block b { color:var(--accent); }
  ul.related { list-style:none; padding:0; margin:10px 0; display:flex; flex-wrap:wrap; gap:8px; }
  ul.related a { display:inline-block; padding:7px 12px; border:1px solid var(--rule); border-radius:999px; background:var(--card); text-decoration:none; font-size:13px; font-weight:500; color:var(--accent); }
  ul.related a:hover { border-color:var(--accent); }
  hr { border:none; border-top:1px solid var(--rule); margin:36px 0 0; }
  footer { font-size:13px; color:var(--muted); margin-top:24px; }
  @media (max-width:560px) { h1 { font-size:24px; } .hero-value { font-size:2rem; } .masthead-nav { margin-left:0; } }
  @media (prefers-reduced-motion: reduce) { *, *::before, *::after { transition-duration:.01ms !important; animation-duration:.01ms !important; } }"""

LANDING_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="{description}">
<link rel="canonical" href="{canonical}">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="icon" href="/favicon.ico" sizes="32x32">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="theme-color" content="#fafaf7">
<meta property="og:title" content="{og_title}">
<meta property="og:description" content="{description}">
<meta property="og:url" content="{canonical}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="muslimdata.in">
<meta property="og:image" content="{og_image}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{og_image_alt}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{og_title}">
<meta name="twitter:description" content="{description}">
<meta name="twitter:image" content="{og_image}">
<script>/* Share recipients land in the interactive modal (the share button
copies this page's URL with ?open=1) while the page itself stays the
indexable, no-JS surface for crawlers and direct visits - the same hop the
per-view stubs make. */
if(new URLSearchParams(location.search).has('open'))location.replace('/#{mid}');</script>
<script src="/js/analytics.js" defer></script>
<style>
/*LANDING_CSS*/
  /*NARRATIVE_CSS*/
</style>
{jsonld}
</head>
<body>
<div class="page">
<div class="masthead">
  <a class="masthead-brand" href="/">muslimdata.in</a>
  <nav class="masthead-nav">
    <a href="/">Dashboard</a>
    <a href="/about/">About</a>
  </nav>
  <p class="masthead-meta">Last updated {timestamp}</p>
</div>
<nav class="breadcrumb" aria-label="Breadcrumb">{breadcrumb}</nav>
<h1>{h1}</h1>
<p class="lede">{lede}</p>
<div class="hero"><span class="hero-value">{hero_value}</span><span class="hero-unit">{hero_unit}</span><span class="hero-year">{hero_year}</span></div>
{currency_html}
{polarity_html}
{compare_html}
<p><a class="cta" href="/#{mid}">{cta_label}</a></p>
{national_html}
{breakdowns_html}
{narrative_html}
<h2>About this measurement</h2>
<div class="meta-block">{about_html}</div>
{related_html}
<hr>
<footer><p>Every value traces to a primary source with the original file archived and checksummed. muslimdata.in is independent, non-commercial, and <a href="https://github.com/iqbash1/indian-muslims-dashboard">open source</a>. Last updated {timestamp}.</p></footer>
</div>
</body>
</html>
"""


def _community_label(rel: str) -> str:
    return "All communities" if rel == "all" else COMMUNITY_LABEL.get(rel, rel.capitalize())


def _landing_national_table(mid: str, unit: str) -> str:
    """Static Community | Value table for the metric's latest national year.
    Returns '' for muslim-only metrics (a single row isn't a comparison)."""
    by_rel = _nat_by_religion(mid)
    if len(by_rel) <= 1:
        return ""
    order = [r for r in ("muslim", "hindu") if r in by_rel]
    order += sorted([r for r in by_rel if r not in ("muslim", "hindu", "all")],
                    key=lambda r: -by_rel[r])
    if "all" in by_rel:
        order.append("all")
    rows = "".join(
        f'<tr><td>{html.escape(_community_label(r))}</td>'
        f'<td>{html.escape(fmt_num(by_rel[r], unit))}</td></tr>'
        for r in order)
    return ('<table><thead><tr><th scope="col">Community</th><th scope="col">Latest value</th></tr></thead>'
            f'<tbody>{rows}</tbody></table>')


def _landing_breakdowns(m: dict, views: list) -> str:
    """The metric's drill-down tables (state / sex / district), the same ones the
    modal shows as tabs, rendered inline as static sections. Driven by `views`
    (= view_map[mid]) so it never shows a breakdown the card lacks; reuses the
    exact table renderers (stripped of their <details>/<summary> wrapper)."""
    mid = m["id"]
    disp = m["display"]["scorecard"]
    unit = disp["unit_format"]
    special = disp.get("special_render")
    parts = []
    for v in views:
        vid = v["id"]
        if vid == "by-state":
            block = _state_details(
                mid, "count" if special == "time_series_count" else unit,
                value_label=(CAPTION.get(mid, "count").capitalize()
                             if special == "time_series_count" else None)) \
                or _state_residence_details(mid, unit)   # mpce's by-state is per-state urban/rural
        elif vid == "by-sex":
            block = _sex_details(mid, unit)
        elif vid == "by-residence":
            block = _residence_details(mid, unit)
        elif vid == "work-status":
            # lfpr's merged labour-force vs working table (chart-free on the landing).
            lf, wp = _nat_by_religion("lfpr-15plus"), _nat_by_religion("wpr-15plus")
            comms = _work_status_order(lf, wp)
            block = _work_status_table(lf, wp, comms) if comms else ""
        elif vid == "by-district":
            # Always the concentration canonical (the top-100 ranking), with a
            # stat note; chart-free here (the curve is interactive-only).
            cmid = "district-concentration-top100"
            conc = _nat_by_religion(cmid).get("muslim")
            parsed = _parse_district_rows(cmid)
            if conc is not None and parsed:
                _, top10 = _district_cumulative(cmid)
                note = (f"The {len(parsed)} most Muslim-populous districts (of "
                        f"{TOTAL_DISTRICTS_2011}) are home to {_round_str(conc, 1)}% of all "
                        f"Indian Muslims; the top 10 alone hold {_round_str(top10, 1)}%.")
                block = f'<p>{html.escape(note)}</p>{_top100_districts_inner(cmid)}'
            else:
                block = ""
        elif vid == "by-age":
            # Same community-by-cohort table as the modal tab; the canvas is
            # stripped below so the landing stays chart-free.
            block = _age_details(unit, "landing-age")[0]
        elif vid == "by-growth":
            # Same community growth table as the modal tab; the hbar canvas is
            # stripped below (card-chartwrap) so the landing stays chart-free.
            block = _growth_details(unit, "landing-growth")[0]
        elif vid in FOLDED_VIEW_METRIC:
            # Folded companion metric (Commit FE): the same tab content in its
            # chart-free form (canvas omitted; note + table + provenance stay).
            block = _folded_view(vid)[0]
        else:
            block = ""
        if not block:
            continue
        inner = re.sub(r'^<details\b[^>]*>\s*<summary>.*?</summary>', '', block, flags=re.S)
        inner = re.sub(r'</details>\s*$', '', inner)
        # Landings are chart-free static tables (like the by-district curve, which is
        # interactive-only): drop the decorative gap dumbbell, keep the table.
        inner = re.sub(r'<div class="gap-chart".*?(?=<table class="sortable-table">)', '', inner, flags=re.S)
        # By age renders a line chart on the modal tab; the landing is chart-free,
        # so drop the canvas wrapper and keep the full community table.
        inner = re.sub(r'<div class="card-chartwrap".*?</div>', '', inner, flags=re.S)
        sub = f'<span class="breakdown-sub">{html.escape(v["sub"])}</span>' if v.get("sub") else ""
        # Breakdown tables can be far wider than a phone (pop-share's by-age
        # table is 7 community columns, 515px). Scroll them inside their own
        # box rather than letting them force a horizontal scroll on the whole
        # page, which is what .scorecard-scroll already does for the scorecard.
        parts.append(f'<section class="breakdown"><h2>{html.escape(v["label"])}{sub}</h2>'
                     f'<div class="breakdown-scroll">{inner}</div></section>')
    return "".join(parts)


def _related_metrics(m: dict) -> list:
    """(id, name) of other carded metrics in the same display section."""
    section = SECTION_OF.get(m["cluster"], m["cluster"])
    return [(x["id"], x.get("name", x["id"])) for x in _carded_metrics()
            if SECTION_OF.get(x["cluster"], x["cluster"]) == section and x["id"] != m["id"]]


def _breadcrumb_html(m: dict) -> str:
    section = SECTION_OF.get(m["cluster"], m["cluster"].capitalize())
    name = m.get("name", m["id"])
    return (f'<a href="/">Home</a> › <span>{html.escape(section)}</span> › '
            f'<span aria-current="page">{html.escape(name)}</span>')


def _breadcrumb_jsonld(m: dict) -> str:
    name = m.get("name", m["id"])
    obj = {
        "@context": "https://schema.org", "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "muslimdata.in", "item": SITE_URL + "/"},
            {"@type": "ListItem", "position": 2, "name": name, "item": f"{SITE_URL}/m/{m['id']}/"},
        ],
    }
    return '<script type="application/ld+json">\n' + json.dumps(obj, indent=2, ensure_ascii=False) + "\n</script>"


def _seo_vintage(mid: str, src_id: str, latest_year) -> str:
    """The "(vintage)" token for a landing title: a searchable survey name where
    the source id is round-pinned, else the computed latest data year.

    Guards the one way a title CAN go stale: a pinned label is only used while
    it still matches the data year it was pinned to. Append a newer round under
    the same source id and the label stops matching, so the build fails loudly
    here instead of silently shipping a fresh figure under an old survey name."""
    pinned = SEO_VINTAGE.get(src_id)
    if not pinned:
        return str(latest_year)
    label, pinned_year = pinned
    if str(latest_year) != str(pinned_year):
        sys.exit(
            f"SEO_VINTAGE['{src_id}'] is pinned to {pinned_year} ('{label}') but "
            f"'{mid}' now has data through {latest_year}. The source id did not "
            f"change, so the label would caption fresh data with a stale survey "
            f"year: update SEO_VINTAGE (new label + year) or drop the entry to "
            f"fall back to the data year.")
    return label


def _seo_head(mid: str, m: dict, payload: dict) -> dict:
    """Compose the landing page <title>, meta description and h1 for one metric
    from SEO_PHRASE + COMPUTED canonical values (payload hero, Hindu baseline,
    data vintage). Everything numeric recomputes each build, so these strings
    can never drift from the data. Returns {"title", "description", "h1"}.

    Title ladder (first form within 65 chars wins):
      A: "{phrase}: {muslim} vs Hindu {hindu} ({vintage})"
      B: "{phrase} vs Hindu: {muslim} ({vintage})"
      C: "{phrase}: {muslim} ({vintage})"
    """
    phrase = SEO_PHRASE.get(mid)
    if not phrase:
        sys.exit(f"SEO_PHRASE missing entry for carded metric '{mid}' - add it.")
    unit, hib = _metric_unit_hib(mid)
    muslim = payload.get("hero", "")
    # Denominator suffix where the bare hero would not read honestly. ls-share's
    # house size is COMPUTED from the canonical denominator records, so a
    # delimitation that changes the seat count updates the title automatically.
    if mid == "ls-share":
        seats = _ls_seats()
        suffix = f"of {seats[-1][2]} seats" if seats else ""
    else:
        suffix = SEO_HERO_SUFFIX.get(mid, "")
    if suffix:
        muslim = f"{muslim} {suffix}"
    nat = _nat_by_religion(mid)
    hindu_v = nat.get("hindu")
    hindu = fmt_num(hindu_v, unit) if hindu_v is not None else ""
    src_id = (m.get("sources") or {}).get("primary", "")
    latest_year = payload.get("year", "") or _year_of(mid)
    vintage = _seo_vintage(mid, src_id, latest_year)

    # Only two forms, both unambiguous about WHOSE number is quoted. (A shorter
    # "{phrase} vs Hindu: {muslim}" form was cut: it reads as if the figure
    # belonged to Hindus.) The comparison form needs real polarity too, so
    # neutral metrics state their own figure and leave the comparison to the
    # description, mirroring the no_status narrative rule.
    title_full = f"{phrase}: {muslim} vs Hindu {hindu} ({vintage})"
    title_solo = f"{phrase}: {muslim} ({vintage})"
    title = title_full if (hindu and hib is not None and len(title_full) <= 65) else title_solo

    # Description: figures sentence + optional gap clause + a tail that is true
    # for every landing (conservative claims; no "state breakdowns" boast where
    # a metric has none). Target 90-160 chars; the gap clause is dropped first.
    tail = " Free CSV, every figure traced to a primary source."
    # "Series since" only when the NATIONAL series really is a time series
    # (mla-share's canonical spans assembly election years but is a
    # cross-section of current assemblies - no series claim for it).
    trend_years, _series, _brk = _nat_trend(mid)
    since = f" Series since {trend_years[0]}." if len(trend_years) >= 2 else ""
    if hindu:
        # Unit gloss for non-percent, non-INR heroes (imr, sex-ratio, prison
        # rate), reusing the payload caption the OG images already show.
        gloss = ""
        if unit not in ("percent", "inr", "inr_per_month"):
            cap = payload.get("caption", "")
            if cap:
                gloss = f" {cap}"
        gap_clause = ""
        muslim_v = nat.get("muslim")
        if hib is not None and muslim_v is not None:
            if unit == "percent":
                # Subtract the DISPLAYED (half-up rounded) figures, not the raw
                # floats: a gap derived from unrounded values can contradict the
                # two numbers printed either side of it in the same sentence.
                diff = abs(float(_round_str(muslim_v, 1)) - float(_round_str(hindu_v, 1)))
                gap_clause = f", a gap of {_round_str(diff, 1)} points"
            elif unit in ("inr", "inr_per_month"):
                gap_clause = f", a gap of {_inr_str(abs(muslim_v - hindu_v))}"
        verb = "are" if mid in SEO_PLURAL else "is"
        s1 = f"{phrase} {verb} {muslim}{gloss} vs {hindu} for Hindus ({vintage}){gap_clause}."
        if len(s1 + tail) > 160:
            s1 = f"{phrase} {verb} {muslim}{gloss} vs {hindu} for Hindus ({vintage})."
        if len(s1 + tail) > 160:
            s1 = f"{phrase} {verb} {muslim} vs {hindu} for Hindus ({vintage})."
        description = s1 + tail
    else:
        description = f"{phrase}: {muslim} ({vintage}).{since}{tail}"
    if len(description) > 160:
        description = description[:157].rstrip() + "..."

    for s in (title, description):
        if "–" in s or "—" in s:
            sys.exit(f"SEO head for '{mid}' contains an em/en dash: {s!r}")
    if len(title) > 70:
        sys.exit(f"SEO title for '{mid}' exceeds 70 chars ({len(title)}): {title!r}")
    if not 90 <= len(description) <= 160:
        sys.exit(f"SEO description for '{mid}' is {len(description)} chars "
                 f"(want 90-160): {description!r}")
    return {"title": title, "description": description, "h1": phrase}


def _emit_metric_landings(out_dir: pathlib.Path, view_map: dict | None = None) -> int:
    """Write a full, self-canonical landing page at /m/{mid}/index.html per
    carded metric. Returns the count written."""
    import yaml as _yaml
    with (REPO_ROOT / "manifest" / "metrics.yaml").open() as f:
        data = _yaml.safe_load(f)
    view_map = view_map or {}
    timestamp = dt.datetime.now().strftime("%-d %B %Y")
    stubs_root = out_dir / "m"
    stubs_root.mkdir(parents=True, exist_ok=True)
    written = 0
    for m in data["metrics"]:
        disp = m.get("display", {}).get("scorecard")
        if not disp or disp.get("include", True) is False:
            continue
        mid = m["id"]
        name = m.get("name", disp.get("label", mid))
        unit = disp["unit_format"]
        payload = _og_data_for_metric(m) or {}
        plain = PLAIN_DEFINITION.get(mid, "")
        defn = " ".join((METRIC_META.get(mid, {}).get("definition") or "").split())
        notes = " ".join((METRIC_META.get(mid, {}).get("methodology_notes") or "").split())
        yr = payload.get("year", "")

        polarity_html = ""
        if payload.get("polarity") == "Higher is better":
            polarity_html = '<p class="polarity"><span aria-hidden="true">↑</span> higher is better</p>'
        elif payload.get("polarity") == "Lower is better":
            polarity_html = '<p class="polarity"><span aria-hidden="true">↓</span> lower is better</p>'

        compare_html = ""
        if payload.get("comp_label") and payload.get("comp_value"):
            cls = payload.get("comp_class", "mid")
            compare_html = (f'<p class="compare">{html.escape(payload["comp_label"])}: '
                            f'<b class="{cls}">{html.escape(payload["comp_value"])}</b></p>')

        views = view_map.get(mid, [])
        bk_names = _and_join([v["label"].replace("By ", "").lower() for v in views]) if views else ""
        cta_label = ("Explore the interactive chart"
                     + (f", with breakdowns by {bk_names}" if bk_names else "") + " →")

        nt = _landing_national_table(mid, unit)
        national_html = (f'<h2>Latest figures by community{(" (" + str(yr) + ")") if yr else ""}</h2>{nt}'
                         if nt else "")
        breakdowns_html = _landing_breakdowns(m, views)

        about_parts = []
        if defn:
            about_parts.append(f'<p><b>Definition.</b> {html.escape(defn)}</p>')
        if notes:
            about_parts.extend(_method_paras(notes))
        docs = _source_documents(mid)
        if docs:
            links = " · ".join(
                f'<a href="{html.escape(u)}" target="_blank" rel="noopener">{html.escape(l)}</a>'
                for _, l, u in docs)
            about_parts.append(f'<p class="src-note"><b>Sources.</b> {links}. '
                               f'Download CSV: <a href="/canonical/{mid}.csv">{mid}.csv</a>.</p>')
        else:
            about_parts.append(f'<p class="src-note">Download CSV: '
                               f'<a href="/canonical/{mid}.csv">{mid}.csv</a>.</p>')
        pill, how = _repro_tier_bits(mid)
        if pill:
            about_parts.append(f'<p class="src-note">{pill}<b>How to reproduce.</b> {how}</p>')
        about_html = "".join(about_parts)
        # Landing narrative: same content as the modal, but disclosures rendered
        # OPEN (the /m/ pages are the provenance pages, kept fully expanded).
        narr_html = _metric_narrative_html(mid, collapsed=False,
                                           wrapper_class="landing-narrative")

        rel = _related_metrics(m)
        related_html = ""
        if rel:
            lis = "".join(f'<li><a href="/m/{rid}/">{html.escape(rname)}</a></li>'
                          for rid, rname in rel)
            related_html = f'<h2>Related indicators</h2><ul class="related">{lis}</ul>'

        seo = _seo_head(mid, m, payload)

        jsonld = _dataset_jsonld(m) + "\n" + _breadcrumb_jsonld(m)
        subs = {
            "{title}": html.escape(seo["title"]),
            "{description}": html.escape(seo["description"]),
            "{canonical}": f"{SITE_URL}/m/{mid}/",
            "{og_title}": html.escape(seo["title"]),
            "{og_image}": f"{SITE_URL}/og/{mid}.png",
            "{og_image_alt}": html.escape(
                f"{name}: Indian Muslims vs Hindu and all-India baselines on muslimdata.in"),
            "{breadcrumb}": _breadcrumb_html(m),
            "{h1}": html.escape(seo["h1"]),
            "{lede}": html.escape(plain or (defn[:160] if defn else "")),
            "{hero_value}": html.escape(payload.get("hero", "n/a")),
            "{hero_unit}": html.escape(payload.get("caption", "")),
            "{hero_year}": f"({html.escape(str(yr))})" if yr else "",
            "{currency_html}": (
                f'<p class="data-currency">{html.escape(DATA_CURRENCY[mid])}</p>'
                if mid in DATA_CURRENCY else ""),
            "{polarity_html}": polarity_html,
            "{compare_html}": compare_html,
            "{mid}": mid,
            "{cta_label}": html.escape(cta_label),
            "{national_html}": national_html,
            "{breakdowns_html}": breakdowns_html,
            "{narrative_html}": narr_html,
            "/*LANDING_CSS*/": LANDING_CSS,
            "/*NARRATIVE_CSS*/": NARRATIVE_CSS,
            "{about_html}": about_html,
            "{related_html}": related_html,
            "{timestamp}": timestamp,
        }
        page = LANDING_TEMPLATE
        for k, v in subs.items():
            page = page.replace(k, v)
        page = page.replace("{jsonld}", jsonld)
        d = stubs_root / mid
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(page)
        written += 1
    return written


ABOUT_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>About muslimdata.in</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="About muslimdata.in: mission, methodology, sources, and how to contribute or report errors.">
<link rel="canonical" href="{site_url}/about/">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="icon" href="/favicon.ico" sizes="32x32">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="theme-color" content="#fafaf7">
<meta property="og:title" content="About muslimdata.in">
<meta property="og:description" content="A scorecard of living-conditions indicators for India's Muslim population, with Hindu and all-India comparison baselines on every metric.">
<meta property="og:url" content="{site_url}/about/">
<meta property="og:type" content="article">
<meta property="og:image" content="{site_url}/og/default.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="muslimdata.in: the state of Muslim India, in data. {n_metrics} indicators with Hindu and all-India comparison baselines.">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="About muslimdata.in">
<meta name="twitter:description" content="A scorecard of living-conditions indicators for India's Muslim population, with Hindu and all-India comparison baselines on every metric.">
<meta name="twitter:image" content="{site_url}/og/default.png">
<script src="/js/analytics.js" defer></script>
<style>
  :root {{
    --fg: #1a1a1a; --muted: #666; --bg: #fafaf7; --card: #ffffff;
    --rule: #e6e3da; --accent: #7b1d22;
  }}
  body {{
    font: 16px/1.6 -apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", Arial, sans-serif;
    color: var(--fg); background: var(--bg); margin: 0; padding: 0;
  }}
  .page {{ max-width: 760px; margin: 0 auto; padding: 36px 24px 64px; }}
  .masthead {{
    display: flex; justify-content: space-between; align-items: center;
    flex-wrap: wrap; gap: 8px 16px; margin-bottom: 14px; padding-bottom: 10px;
    border-bottom: 1px solid var(--rule);
  }}
  .masthead-brand {{ font-size: 14px; font-weight: 600; color: var(--accent); text-decoration: none; }}
  .masthead-nav {{ display: flex; gap: 14px; margin-right: auto; margin-left: 24px; }}
  .masthead-nav a {{ font-size: 13px; color: var(--fg); text-decoration: none; font-weight: 500; }}
  .masthead-nav a:hover {{ color: var(--accent); }}
  .masthead-meta {{ margin: 0; font-size: 12px; color: var(--muted); }}
  h1 {{ font-size: 30px; margin: 16px 0 8px; letter-spacing: -0.01em; line-height: 1.2; }}
  .lede {{ font-size: 17px; color: var(--muted); margin: 0 0 28px; }}
  h2 {{ font-size: 20px; margin: 36px 0 12px; }}
  p, li {{ font-size: 15px; line-height: 1.65; }}
  a {{ color: var(--accent); }}
  ul.sources-list {{ list-style: none; padding: 0; margin: 12px 0; }}
  ul.sources-list li {{
    border-bottom: 1px solid var(--rule); padding: 12px 0;
  }}
  ul.sources-list li:last-child {{ border-bottom: none; }}
  .source-name {{ font-weight: 600; color: var(--fg); }}
  .source-meta {{ font-size: 13px; color: var(--muted); margin-top: 2px; }}
  .source-meta code {{ background: var(--card); padding: 1px 5px; border-radius: 3px; font-size: 12px; }}
  hr {{ border: none; border-top: 1px solid var(--rule); margin: 36px 0; }}
  footer {{ font-size: 13px; color: var(--muted); margin-top: 48px; }}
  .tour-video-wrap {{ position: relative; width: 100%; aspect-ratio: 16 / 9; margin: 14px 0 6px; background: #000; border: 1px solid var(--rule); border-radius: 8px; overflow: hidden; }}
  .tour-video {{ position: absolute; inset: 0; width: 100%; height: 100%; display: block; }}
  .cite {{ background: var(--card); border: 1px solid var(--rule); border-radius: 6px; padding: 10px 14px; font-size: 14px; line-height: 1.5; margin: 12px 0; }}
</style>
</head>
<body>
<div class="page">

<div class="masthead">
  <a class="masthead-brand" href="/">muslimdata.in</a>
  <nav class="masthead-nav">
    <a href="/">Dashboard</a>
    <a href="/about/">About</a>
  </nav>
  <p class="masthead-meta">Last updated {timestamp}</p>
</div>

<h1>About muslimdata.in</h1>
<p class="lede">A scorecard of living-conditions indicators for India's Muslim
population, with Hindu and all-India comparison baselines on every metric.</p>

<section id="tour">
<h2>Take a quick tour</h2>
<p>New here? This short walkthrough shows how the dashboard is organised and how
to read each card: its Muslim figure, the Hindu and all-India baselines, and the
deep-dive tabs.</p>
<div class="tour-video-wrap">
  <video class="tour-video" controls preload="none" playsinline poster="/assets/tour-poster.jpg"
         aria-label="A short guided tour of muslimdata.in">
    <source src="/assets/tour.mp4" type="video/mp4">
    <p>Your browser can't play embedded video. <a href="/assets/tour.mp4">Download the tour (MP4)</a>.</p>
  </video>
</div>
</section>

<h2>Why this exists</h2>
<p>The Sachar Committee report (2006) remains one of India's most-cited
assessments of Muslim socio-economic status. Nearly two decades later, few
public resources keep that lens current: the data exists, scattered across the
Census of India, NCRB, NFHS, AISHE, PLFS, and other primary sources, but it
is not assembled in one place, with comparison baselines, in a form that a
non-specialist can read.</p>
<p>muslimdata.in is an attempt at that single place. Every number is sourced
from a primary public dataset, traced back to its original file, and shown
alongside the Hindu and all-India comparison so the reader can judge the gap
without having to compute it.</p>

<h2>What's on the dashboard</h2>
<p>{n_metrics} indicators across six themes (population, health, education,
employment, representation, justice), drawn from {n_sources}
primary sources. Every card covers one indicator. It shows the latest
figure for India's Muslims, where that figure ranks across religious
communities, and how it has shifted over time when the source has more
than one survey round.</p>
<p>Click any card to open a larger view with the full methodology notes for
that indicator, including period covered, cut-offs, sample design, and known
caveats. Every card also links to the downloadable CSV of the underlying
data.</p>

<h2>How the data is handled</h2>
<p>Every published value follows the same four-stage pipeline:</p>
<ol>
<li><b>Source.</b> The original file (Census table, NFHS chapter PDF, NCRB
Crime in India volume, AISHE all-India report, PLFS unit-level data,
candidate-affidavit compilations, etc.) is downloaded from the publishing
agency, fingerprinted with a SHA-256 checksum, and archived in this repo's
<code>/sources</code> directory so any reader can reproduce the extract.</li>
<li><b>Extract.</b> A per-source script reads the original file and produces
a cleaned table.</li>
<li><b>Canonicalise.</b> Cleaned tables are reshaped into a long
schema-validated CSV per indicator (one row per geography × religion ×
year), stored in <code>/canonical</code>. These are the files linked from
every card footer.</li>
<li><b>Publish.</b> The dashboard you are reading is generated from those
CSVs, with no live API calls. The build re-runs whenever the canonical
files change, and the deployed site is rebuilt automatically on every push
to the main branch.</li>
</ol>
<p>The point of this discipline is that any number on the page can be
independently verified, end-to-end, by anyone with a browser and a
spreadsheet program.</p>

<h2>Primary sources</h2>
<p>The {n_sources} sources currently feeding the dashboard, with their
publishers and release cadence:</p>
<ul class="sources-list">
{sources_html}
</ul>

<h2>Using and citing this data</h2>
<p>The data is free to reuse. Every card has a <b>Download CSV</b> link for that
indicator, and the complete machine-readable dataset lives in the
<a href="https://github.com/iqbash1/indian-muslims-dashboard">open-source
repository</a> under <code>/canonical</code>. The code, the manifest and the
compiled CSVs are released under the MIT licence.</p>
<p>If you quote, chart or build on a figure, please credit two things:</p>
<ul>
<li><b>The original source.</b> Every number comes from a primary government
dataset, named in that card's methodology and in the list above (the Census of
India, the National Family Health Survey, the Periodic Labour Force Survey, NCRB,
the National Sample Survey, and so on). That underlying data belongs to the
publishing agency, so credit it.</li>
<li><b>muslimdata.in</b>, for compiling, computing and presenting it, with a link
to the specific indicator page so a reader can check the method and the
provenance for themselves.</li>
</ul>
<p>A citation might read:</p>
<p class="cite">"Muslim share of population", muslimdata.in, 2026,
<a href="https://muslimdata.in/m/pop-share/">muslimdata.in/m/pop-share/</a>.
Compiled from Census of India 2011.</p>
<p>Two small requests. Link to the specific
<code>/m/&lt;indicator&gt;/</code> page rather than the homepage, so the method,
the year and the caveats travel with the number. And read the card's methodology
note before quoting a figure: it states which way the metric reads (lower is not
always worse), the survey's limits, and how current the data is.</p>

<h3>Ask an AI assistant</h3>
<p>The dashboard also answers questions through an MCP server (Model Context
Protocol), so an AI assistant can query these numbers directly and cite the
right page. In Claude: Settings, then Connectors, then <b>Add custom
connector</b>, and paste <code>https://muslimdata.in/mcp</code> (no sign-in
needed). Assistants that support MCP by URL can use the same address. The
server is read-only and serves the same canonical figures as this site;
machine-readable summaries also live at
<a href="/api/catalog.json"><code>/api/catalog.json</code></a>.</p>

<h2>Limitations</h2>
<ul>
<li>The most recent census is 2011. The round due in 2021 was postponed
repeatedly and is now running as Census 2027: house listing ran from April to
September 2026, and population enumeration is set for February 2027. Religion
tables followed the 2011 count by about four years, so every Census-derived
indicator (population share, sex ratio, literacy, urban share, district
concentration) stays on 2011 figures for some years yet.</li>
<li>Several Muslim-disadvantage indicators commonly cited in news coverage,
including share of central civil services intake, share of judicial
appointments, and share of corporate-board seats, are not yet on the
dashboard because the data is not publicly released in religion-disaggregated
form. Where civil-society compilations exist, we are evaluating them for
inclusion.</li>
<li>NCRB's "communal incidents" series is a count of police-registered
rioting cases under IPC Sec.147-151. Several states stopped recording
'communal' as a separate sub-category after ~2017, which deflates the
official totals. Civil-society compilations report substantially higher counts.</li>
<li>For metrics like the MLA share, religion is not officially tabulated
by the Election Commission. Numbers rely on candidate-affidavit
classification by journalists.</li>
</ul>

<h2>Contributing or reporting an error</h2>
<p>The repository is open source on
<a href="https://github.com/iqbash1/indian-muslims-dashboard">GitHub</a>.
Issues and pull requests are welcome:</p>
<ul>
<li>If a number looks wrong, open an issue with the metric, the page URL,
and the number you expected. The pipeline preserves the full source chain
so a correction is traceable to its origin.</li>
<li>If you want a metric added, open an issue with the indicator definition
and the publicly accessible primary source. We prioritise metrics where
religion-disaggregated data is officially released.</li>
<li>If you spot a stale Census date or out-of-date methodology note,
flagging it as an issue is the fastest fix.</li>
</ul>

<hr>

<footer>
<p>muslimdata.in is independent and non-commercial. The project, the
manifest, the canonical CSVs, and this site are all open source under the
MIT licence. Last updated {timestamp}.</p>
</footer>

</div>
<script>
// Auto-play the tour ONLY when arrived via the homepage CTA
// (/about/?autoplay=1#tour). A direct visit or reload just shows the poster.
(function () {{
  if (!new URLSearchParams(location.search).has('autoplay')) return;
  var v = document.querySelector('.tour-video');
  if (!v) return;
  // Strip the param so a reload counts as a direct visit (no replay loop).
  history.replaceState(null, '', location.pathname + location.hash);
  var p = v.play();
  if (p && p.catch) p.catch(function () {{}});  // browsers may gate autoplay-with-audio; poster + controls remain
}})();
</script>
</body>
</html>
"""


def _emit_about_page(out_dir: pathlib.Path, timestamp: str) -> None:
    """Render the About page from manifest/sources.yaml plus the static
    template above. Sources are listed in the order they appear in the
    manifest, deduplicated by publisher to avoid listing all 36 Census
    state-MDDS targets as separate sources."""
    import yaml as _yaml
    with (REPO_ROOT / "manifest" / "sources.yaml").open() as f:
        sources_data = _yaml.safe_load(f)

    # Collect only sources that actually feed a live metric (i.e. appear in
    # canonical/*.csv) so the about page lists what's truly in use.
    used_source_ids = set()
    for cpath in sorted(CANONICAL_DIR.glob("*.csv")):
        with cpath.open() as f:
            for row in csv.DictReader(f):
                if row.get("source_id"):
                    used_source_ids.add(row["source_id"])

    sources_items = []
    seen = set()
    for s in sources_data.get("sources", []):
        sid = s.get("id", "")
        if sid not in used_source_ids:
            continue
        if sid in seen:
            continue
        seen.add(sid)
        name = s.get("name", sid)
        publisher = s.get("publisher", "")
        home_url = s.get("home_url", "")
        cadence = s.get("cadence", "")
        name_html = (f'<a href="{html.escape(home_url)}">{html.escape(name)}</a>'
                     if home_url else html.escape(name))
        meta_bits = []
        if publisher:
            meta_bits.append(html.escape(publisher))
        if cadence:
            # Cadence comes in as raw strings like "10-year", "annual",
            # "~5-year", "annual + quarterly-urban". Render each naturally.
            c = cadence.lower().strip()
            if c == "annual":
                pretty = "released annually"
            elif c == "decadal":
                pretty = "released every decade"
            elif c.endswith("-year"):
                pretty = f"released every {c[:-len('-year')]} years".replace(" ~ ", " ~")
            else:
                pretty = f"cadence: {cadence}"
            meta_bits.append(html.escape(pretty))
        sources_items.append(
            f'<li><div class="source-name">{name_html}</div>'
            f'<div class="source-meta">{" · ".join(meta_bits)}</div></li>'
        )

    page = ABOUT_TEMPLATE.format(
        site_url=SITE_URL,
        timestamp=timestamp,
        n_metrics=len(SCORECARD_SPEC),
        n_sources=len(seen),
        sources_html="\n".join(sources_items),
    )
    about_dir = out_dir / "about"
    about_dir.mkdir(exist_ok=True)
    (about_dir / "index.html").write_text(page)
    print(f"wrote {(about_dir / 'index.html').relative_to(REPO_ROOT)} ({len(page):,} bytes)")


# ----- SEO / AI-discoverability (patterns adopted from sibling hawaiidashboard.org) -----
# Machine-readable structured data (schema.org Dataset per metric -> Google
# Dataset Search + AI answer engines), an llms.txt site summary, and a sitemap
# with real <lastmod> taken from git (so the build stays byte-stable between
# rebuilds — unlike a now()-stamped date).

def _carded_metrics() -> list[dict]:
    """Metrics with a scorecard display block (the ones actually rendered)."""
    import yaml as _yaml
    with (REPO_ROOT / "manifest" / "metrics.yaml").open() as f:
        data = _yaml.safe_load(f)
    return [
        m for m in data["metrics"]
        if (d := m.get("display", {}).get("scorecard")) and d.get("include", True) is not False
    ]


def _metric_coverage(mid: str):
    """(sorted distinct years, set of geography_levels) from the canonical CSV."""
    rows = load_metric(mid, sex=None)
    years = sorted({int(r["year"]) for r in rows if str(r.get("year", "")).strip().isdigit()})
    geos = {r.get("geography_level", "").strip() for r in rows if r.get("geography_level")}
    return years, geos


def _git_last_date(rel_path: str) -> str:
    """Last git commit date (YYYY-MM-DD) for a repo-relative path, for sitemap
    <lastmod>. Git-derived (deterministic given repo state) so the generated
    sitemap stays byte-stable between rebuilds; '' if git is unavailable."""
    import subprocess
    try:
        r = subprocess.run(
            ["git", "log", "-1", "--format=%cs", "--", rel_path],
            cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=10,
        )
        return r.stdout.strip()
    except Exception:
        return ""


def _dataset_jsonld(m: dict) -> str:
    """schema.org Dataset block for a metric stub page. Brace-heavy JSON, so
    callers must inject it via str.replace(), never str.format()."""
    mid = m["id"]
    name = m.get("name", mid)
    defn = " ".join((m.get("definition") or "").split())
    desc = defn or f"{name} for India's Muslim population, with Hindu and all-India comparison baselines."
    years, _geos = _metric_coverage(mid)
    src = (m.get("sources") or {}).get("primary", "")
    obj = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": f"{name}: India, by religion",
        "description": desc[:4900],
        "url": f"{SITE_URL}/m/{mid}/",
        "license": "https://github.com/iqbash1/indian-muslims-dashboard",
        "isAccessibleForFree": True,
        "creator": {"@type": "Organization", "name": "muslimdata.in", "url": SITE_URL},
        "publisher": {"@type": "Organization", "name": "muslimdata.in", "url": SITE_URL},
        "spatialCoverage": {"@type": "Place", "name": "India"},
        "variableMeasured": name,
        "keywords": [k for k in ["India", "Indian Muslims", "religion", m.get("cluster", ""), name] if k],
        "distribution": [{
            "@type": "DataDownload",
            "encodingFormat": "text/csv",
            "contentUrl": f"{SITE_URL}/canonical/{mid}.csv",
        }],
    }
    if years:
        obj["temporalCoverage"] = f"{years[0]}/{years[-1]}" if years[0] != years[-1] else str(years[0])
    if src:
        obj["measurementTechnique"] = f"Extracted from the published {src} source; provenance at {SITE_URL}/m/{mid}/."
    return '<script type="application/ld+json">\n' + json.dumps(obj, indent=2, ensure_ascii=False) + "\n</script>"


def _home_jsonld() -> str:
    """Organization + WebSite + ItemList for the home page; the ItemList lets
    search engines discover every metric page from the root."""
    items = [
        {"@type": "ListItem", "position": i + 1, "url": f"{SITE_URL}/m/{m['id']}/", "name": m.get("name", m["id"])}
        for i, m in enumerate(_carded_metrics())
    ]
    obj = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "Organization", "@id": f"{SITE_URL}/#org", "name": "muslimdata.in",
             "url": SITE_URL, "description": SITE_DESCRIPTION},
            # name/alternateName is Google's documented control for the SERP
            # site-name display: brand as the name, the query-shaped title as
            # the alternate.
            {"@type": "WebSite", "@id": f"{SITE_URL}/#website", "name": "muslimdata.in",
             "alternateName": SITE_TITLE, "url": SITE_URL,
             "description": SITE_DESCRIPTION, "publisher": {"@id": f"{SITE_URL}/#org"}},
            {"@type": "ItemList", "name": "Living-conditions indicators for India's Muslims",
             "itemListElement": items},
        ],
    }
    return '<script type="application/ld+json">\n' + json.dumps(obj, indent=2, ensure_ascii=False) + "\n</script>"


def _emit_llms_txt(out_dir: pathlib.Path) -> None:
    """Plain-text site summary for AI/LLM crawlers (llms.txt convention) so
    answer engines describe the dashboard and cite the right per-metric CSVs."""
    L = [
        "# muslimdata.in", "",
        f"> {SITE_DESCRIPTION}", "",
        "muslimdata.in is a static, source-traceable dashboard of living-conditions "
        "indicators for India's Muslim population, with Hindu and all-India comparison "
        "baselines on every metric. It is modelled on the Hawaii state dashboard pattern. "
        "Every value traces to a primary government source (Census of India, NFHS, PLFS, "
        "NCRB, AISHE, Sachar Committee) with the original file archived and checksummed.",
        "",
        "## Reading the data",
        "- Each metric has a page at /m/{id}/ and a machine-readable CSV at /canonical/{id}.csv "
        "(CORS-enabled). CSV columns: metric_id, geography_level, geography_code, year, religion, "
        "value, denominator, source_id, source_document, methodology_note.",
        "- Comparisons are Muslim vs Hindu vs all-India; each metric shows the year its data is current to.",
        "- The census due in 2021 is now running as Census 2027 (population enumeration "
        "February 2027), so demographic metrics stay on 2011 until its religion "
        "tables are published.",
        "",
        "## Metrics",
    ]
    for m in _carded_metrics():
        mid, name = m["id"], m.get("name", m["id"])
        years, _ = _metric_coverage(mid)
        span = f"{years[0]}-{years[-1]}" if years and years[0] != years[-1] else (str(years[0]) if years else "n/a")
        src = (m.get("sources") or {}).get("primary", "")
        L.append(f"- {name} ({span}{'; source: ' + src if src else ''}): "
                 f"{SITE_URL}/m/{mid}/ | data: {SITE_URL}/canonical/{mid}.csv")
    L += ["", "## States",
          "- One page per state or UT at /s/{slug}/, listing that state's Muslim figures",
          "  across the indicators with state-level data. Only some sources publish a Hindu",
          "  comparison at state level; the page says which.",
          ]
    L += [f"- {name}: {SITE_URL}/s/{slug}/" for _c, name, slug in _eligible_states()]
    L += ["", "## MCP",
          f"- MCP server (Model Context Protocol, streamable HTTP): {SITE_URL}/mcp",
          "- Tools: list_metrics, get_metric, compare. Read-only, no auth; serves the",
          "  same canonical figures as the site. Add it in Claude via Settings ->",
          "  Connectors -> Add custom connector, or in any MCP client by URL.",
          f"- JSON summaries: {SITE_URL}/api/catalog.json and {SITE_URL}/api/{{metric-id}}.json",
          "", "## Pages",
          f"- Home: {SITE_URL}/",
          f"- About and methodology: {SITE_URL}/about/",
          f"- Per-source methodology runbooks: {SITE_URL}/runbooks/"]
    (out_dir / "llms.txt").write_text("\n".join(L) + "\n")


# ----- State pages -----
# 21% of search impressions carry a state name ("tamil sex ratio muslim",
# "marathi sex ratio 2021 muslim") at an average position of 6.7, because the
# data exists only inside a by-state tab and has no indexable page of its own.
# STATE_METRICS is the carded set with state-level Muslim rows; only 4 of the 7
# also publish a Hindu figure at that geography, so the page must say where a
# comparison does not exist rather than render a blank cell.
STATE_METRICS = ["pop-share", "sex-ratio", "lit-7plus", "urban-share",
                 "mpce", "mla-share", "prison-rate-per-100k"]

# A page needs enough on it to be worth indexing. Ladakh (1 metric) is the only
# exclusion; Telangana (3) is kept because it has real search demand and its
# gap is explainable, see STATE_NOTE.
STATE_MIN_METRICS = 3

# Explicit slugs, not derived: the only slug-ish code in the repo strips digits
# and would mangle "Jammu & Kashmir" and friends. Keyed by canonical geography
# code so a label edit cannot silently change a published URL.
STATE_SLUG = {
    "IN-S01": "jammu-and-kashmir",  "IN-S02": "himachal-pradesh",
    "IN-S03": "punjab",             "IN-S04": "chandigarh",
    "IN-S05": "uttarakhand",        "IN-S06": "haryana",
    "IN-S07": "delhi",              "IN-S08": "rajasthan",
    "IN-S09": "uttar-pradesh",      "IN-S10": "bihar",
    "IN-S11": "sikkim",             "IN-S12": "arunachal-pradesh",
    "IN-S13": "nagaland",           "IN-S14": "manipur",
    "IN-S15": "mizoram",            "IN-S16": "tripura",
    "IN-S17": "meghalaya",          "IN-S18": "assam",
    "IN-S19": "west-bengal",        "IN-S20": "jharkhand",
    "IN-S21": "odisha",             "IN-S22": "chhattisgarh",
    "IN-S23": "madhya-pradesh",     "IN-S24": "gujarat",
    "IN-S25": "daman-and-diu",      "IN-S26": "dadra-and-nagar-haveli",
    "IN-S27": "maharashtra",        "IN-S28": "andhra-pradesh",
    "IN-S29": "karnataka",          "IN-S30": "goa",
    "IN-S31": "lakshadweep",        "IN-S32": "kerala",
    "IN-S33": "tamil-nadu",         "IN-S34": "puducherry",
    "IN-S35": "andaman-and-nicobar-islands",
    "IN-S36": "telangana",          "IN-S37": "ladakh",
}

# Why a state carries fewer metrics than its neighbours. Without this the page
# reads as broken rather than as an honest consequence of how the data was
# collected.
STATE_NOTE = {
    "IN-S36": "Telangana was formed in 2014, after the 2011 Census, so its "
              "Census-derived figures (population share, sex ratio, literacy, "
              "urban share) are counted under undivided Andhra Pradesh and are "
              "not shown separately here.",
    "IN-S25": "Daman & Diu merged with Dadra & Nagar Haveli in 2020. Figures "
              "here are for the pre-merger territory as each source reported it.",
    "IN-S26": "Dadra & Nagar Haveli merged with Daman & Diu in 2020. Figures "
              "here are for the pre-merger territory as each source reported it.",
}


def _state_link(code: str) -> str:
    """State display name, linked to its page when it has one. The by-state
    tables are the only crawlable path into /s/, exactly as the card-title
    anchor is the only path into /m/ (commit 4b7bfa2); without this the state
    pages are born orphans."""
    label = html.escape(state_label(code))
    slug = STATE_SLUG.get(code)
    if not slug or not _state_page_exists(slug):
        return label
    return f'<a href="/s/{slug}/">{label}</a>'


_STATE_PAGE_SLUGS: set | None = None


def _state_page_exists(slug: str) -> bool:
    """Linked only where a page is actually emitted, so a link can never 404."""
    global _STATE_PAGE_SLUGS
    if _STATE_PAGE_SLUGS is None:
        _STATE_PAGE_SLUGS = {sl for _c, _n, sl in _eligible_states()}
    return slug in _STATE_PAGE_SLUGS


def _state_rows(mid: str) -> list[dict]:
    """State-level canonical rows for one metric, INCLUDING residence-split
    rows. load_metric defaults to residence="all", which silently drops all 96
    of mpce's state rows because its state cut is urban/rural only, with no
    all-residence figure. Reading those with the default filter and taking one
    of them would publish the rural number as if it were the state's."""
    return [r for r in load_metric(mid, residence=None)
            if r["geography_level"] == "state"]


def _state_index() -> dict:
    """Pivot the metric-first canonical into state-first:
    {geo_code: {metric_id: (year, muslim, hindu_or_None)}}, each metric at its
    OWN latest year for that state (sources differ in vintage). Only states
    with a Muslim row are included, because that is what the page is about."""
    idx: dict = {}
    for mid in STATE_METRICS:
        rows = _state_rows(mid)
        newest: dict = {}                 # geo -> that state's latest year
        for r in rows:
            g, y = r["geography_code"], int(r["year"])
            newest[g] = max(y, newest.get(g, y))
        # geo -> {religion: {residence: value}} at that state's latest year
        cell: dict = {}
        for r in rows:
            g = r["geography_code"]
            if int(r["year"]) == newest[g]:
                res = (r.get("residence") or "all").strip() or "all"
                cell.setdefault(g, {}).setdefault(r["religion"], {})[res] = float(r["value"])
        for g, rels in cell.items():
            muslim = rels.get("muslim")
            if not muslim:
                continue
            hindu = (rels.get("hindu") or {}).get("all")
            if "all" in muslim:
                rec = {"year": newest[g], "value": muslim["all"], "hindu": hindu, "split": None}
            else:
                # No all-residence figure (mpce). Carry the urban/rural pair
                # rather than inventing a single number we have no weights for.
                rec = {"year": newest[g], "value": None, "hindu": hindu,
                       "split": {k: muslim[k] for k in ("urban", "rural") if k in muslim}}
                if not rec["split"]:
                    continue
            idx.setdefault(g, {})[mid] = rec
    return idx


def _eligible_states() -> list[tuple[str, str, str]]:
    """(code, display name, slug) for every state with enough metrics to carry
    a page, name-sorted. Aborts the build on a missing slug: a silent fallback
    would publish a URL derived from a display label."""
    out = []
    for code, metrics in _state_index().items():
        if len(metrics) < STATE_MIN_METRICS:
            continue
        slug = STATE_SLUG.get(code)
        if not slug:
            sys.exit(f"STATE_SLUG missing entry for {code} ({state_label(code)}) - add it.")
        out.append((code, state_label(code), slug))
    return sorted(out, key=lambda x: x[1])


# Short topic word per metric, for state-page titles. Query-shaped: searches
# read "tamil sex ratio muslim", not "sex ratio of Muslims in India".
STATE_TOPIC = {
    "pop-share": "population", "sex-ratio": "sex ratio", "lit-7plus": "literacy",
    "urban-share": "urban share", "mpce": "spending", "mla-share": "MLAs",
    "prison-rate-per-100k": "incarceration",
}

STATE_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="{description}">
<link rel="canonical" href="{canonical}">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="icon" href="/favicon.ico" sizes="32x32">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="theme-color" content="#fafaf7">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{description}">
<meta property="og:url" content="{canonical}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="muslimdata.in">
<meta property="og:image" content="{og_image}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{og_image_alt}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{title}">
<meta name="twitter:description" content="{description}">
<meta name="twitter:image" content="{og_image}">
<script src="/js/analytics.js" defer></script>
<style>
/*LANDING_CSS*/
  .state-table td:first-child { white-space: normal; }
  .state-na { color: var(--muted); font-style: italic; }
  .state-split { white-space: nowrap; }
  /* Phone layout. The 4-column table is 475px wide and was overflowing a
     375px viewport, pushing the Hindu and Year columns off-screen and giving
     the whole page a horizontal scroll: the same failure the scorecard hit
     (see .scorecard-scroll). A side-scroll would stop the page breaking but
     would still hide the Muslim-vs-Hindu comparison, which is the reason the
     page exists, so each row becomes a stacked block instead. */
  @media (max-width: 560px) {
    .state-table, .state-table tbody, .state-table tr, .state-table td {
      display: block; width: auto;
    }
    .state-table tr:first-child { display: none; }          /* header row */
    .state-table tr {
      border-bottom: 1px solid var(--rule); padding: 10px 0;
    }
    .state-table tr:last-child { border-bottom: 0; }
    .state-table td { border: 0; padding: 1px 0; text-align: left; }
    .state-table td.st-name {
      font-weight: 600; white-space: normal; margin-bottom: 2px;
    }
    .state-table td.st-val::before {
      content: attr(data-label) " ";
      color: var(--muted); font-weight: 500;
    }
    .state-table td.st-val { display: inline-block; margin-right: 14px; }
    .state-table td.st-year { color: var(--muted); font-size: 13px; }
    .state-split { white-space: normal; }
  }
  .state-note { font-size: 14px; color: var(--fg); background: #f4f7fa;
    border-left: 3px solid var(--accent); border-radius: 6px;
    padding: 10px 14px; margin: 14px 0; line-height: 1.55; max-width: 56em; }
</style>
{jsonld}
</head>
<body>
<div class="page">
<div class="masthead">
  <a class="masthead-brand" href="/">muslimdata.in</a>
  <nav class="masthead-nav">
    <a href="/">Dashboard</a>
    <a href="/about/">About</a>
  </nav>
  <p class="masthead-meta">Last updated {timestamp}</p>
</div>
<nav class="breadcrumb" aria-label="Breadcrumb"><a href="/">Home</a> &rsaquo; <span aria-current="page">{h1}</span></nav>
<h1>{h1}</h1>
<p class="lede">{lede}</p>
{note_html}
{table_html}
{foot_note}
<hr>
<footer><p>Every value traces to a primary source with the original file archived and checksummed. muslimdata.in is independent, non-commercial, and <a href="https://github.com/iqbash1/indian-muslims-dashboard">open source</a>. Last updated {timestamp}.</p></footer>
</div>
</body>
</html>
"""


def _state_seo(name: str, metrics: dict) -> tuple[str, str]:
    """(title, description) for a state page, composed from the metrics that
    state actually has. Honours the same rules Check D enforces on landings:
    no em/en dashes, title <= 70, description 90-160, unique per page."""
    topics = [STATE_TOPIC[m] for m in STATE_METRICS if m in metrics]
    title = f"Muslims in {name}: " + ", ".join(topics[:3])
    while len(title) > 70 and len(topics) > 1:
        topics = topics[:-1]
        title = f"Muslims in {name}: " + ", ".join(topics[:3])
    if len(title) > 70:
        title = f"Muslims in {name}"

    lead = ", ".join(t for t in (STATE_TOPIC[m] for m in STATE_METRICS if m in metrics))
    n_cmp = sum(1 for r in metrics.values() if r["hindu"] is not None)
    desc = (f"Muslim {lead} in {name}, "
            + (f"set beside Hindu figures on {n_cmp} of them. " if n_cmp
               else "from primary government sources. ")
            + f"{len(metrics)} indicators, each linking to its method and free CSV.")
    if len(desc) > 160:
        desc = (f"Muslim {lead.split(',')[0]} and more in {name}, with Hindu "
                f"comparison where published. {len(metrics)} indicators, each "
                f"linking to its method and free CSV.")
    if len(desc) < 90:
        desc += " Figures are from the Census, NSS and NCRB."
    return title, desc[:160]


def _emit_state_pages(out_dir: pathlib.Path) -> int:
    """One indexable page per state, listing that state's Muslim figures across
    the metrics with state-level data. Exists because ~21% of search
    impressions carry a state name and had nowhere to land: the data was only
    inside a by-state tab. Returns the count written."""
    import yaml as _yaml
    with (REPO_ROOT / "manifest" / "metrics.yaml").open() as f:
        meta = _yaml.safe_load(f)
    names = {m["id"]: m.get("name", m["id"]) for m in meta["metrics"]}

    idx = _state_index()
    timestamp = dt.datetime.now().strftime("%-d %B %Y")
    root = out_dir / "s"
    root.mkdir(parents=True, exist_ok=True)
    written = 0

    for code, name, slug in _eligible_states():
        metrics = idx[code]
        title, desc = _state_seo(name, metrics)
        h1 = f"Muslims in {name}"

        rows, any_missing = [], False
        for mid in STATE_METRICS:
            rec = metrics.get(mid)
            if not rec:
                continue
            unit, _hib = _metric_unit_hib(mid)
            if rec["split"] is not None:
                muslim = ('<span class="state-split">'
                          + ", ".join(f"{k} {fmt_num(v, unit)}"
                                      for k, v in rec["split"].items()) + "</span>")
            else:
                muslim = html.escape(fmt_num(rec["value"], unit))
            if rec["hindu"] is not None:
                hindu = html.escape(fmt_num(rec["hindu"], unit))
            else:
                hindu = '<span class="state-na">not published</span>'
                any_missing = True
            # data-label lets the narrow-screen rule prefix each value with
            # the column it came from once the row stacks (below 560px the
            # header row is hidden, so the numbers would otherwise be unlabelled).
            rows.append(
                f'<tr><td class="st-name">'
                f'<a href="/m/{html.escape(mid)}/">{html.escape(names.get(mid, mid))}</a></td>'
                f'<td class="st-val" data-label="Muslim">{muslim}</td>'
                f'<td class="st-val" data-label="Hindu">{hindu}</td>'
                f'<td class="st-year">{rec["year"]}</td></tr>')

        table_html = (
            f'<h2>Latest figures for {html.escape(name)}</h2>'
            '<table class="state-table"><tr><th>Indicator</th><th>Muslim</th>'
            '<th>Hindu</th><th>Year</th></tr>' + "".join(rows) + "</table>")

        note = STATE_NOTE.get(code, "")
        note_html = f'<p class="state-note">{html.escape(note)}</p>' if note else ""

        foot = []
        if any_missing:
            foot.append("Where the Hindu column reads \"not published\", the source "
                        "does not report that indicator by religion at state level. "
                        "The national page for each indicator carries the full "
                        "community comparison.")
        foot.append("Each indicator links to its own page, where the method, the "
                    "primary source and a downloadable CSV are set out.")
        foot_note = "".join(f'<p class="src-note">{html.escape(t)}</p>' for t in foot)

        crumbs = {
            "@context": "https://schema.org", "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Home", "item": f"{SITE_URL}/"},
                {"@type": "ListItem", "position": 2, "name": h1,
                 "item": f"{SITE_URL}/s/{slug}/"},
            ],
        }
        jsonld = ('<script type="application/ld+json">\n'
                  + json.dumps(crumbs, indent=2, ensure_ascii=False) + "\n</script>")

        page = STATE_TEMPLATE
        for k, v in {
            "{title}": html.escape(title),
            "{description}": html.escape(desc),
            "{canonical}": f"{SITE_URL}/s/{slug}/",
            "{og_image}": f"{SITE_URL}/og/default.png",
            "{og_image_alt}": html.escape(
                f"{h1}: indicators with Hindu and all-India baselines on muslimdata.in"),
            "{h1}": html.escape(h1),
            "{lede}": html.escape(
                f"How Muslims in {name} compare on the indicators this dashboard "
                f"tracks, drawn from primary government sources."),
            "{note_html}": note_html,
            "{table_html}": table_html,
            "{foot_note}": foot_note,
            "{timestamp}": timestamp,
            "/*LANDING_CSS*/": LANDING_CSS,
        }.items():
            page = page.replace(k, v)
        page = page.replace("{jsonld}", jsonld)

        d = root / slug
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(page)
        written += 1
    return written


def _emit_sitemap(out_dir: pathlib.Path) -> None:
    """sitemap.xml of home + About + every per-metric page, with <lastmod> from
    git (a metric page is as fresh as its canonical CSV's last commit). Replaces
    the previously hand-maintained, lastmod-less file."""
    build_date = _git_last_date("dashboard/build.py")
    entries = [
        (f"{SITE_URL}/", build_date, "weekly", "1.0"),
        (f"{SITE_URL}/about/", build_date, "monthly", "0.5"),
    ]
    for m in _carded_metrics():
        mid = m["id"]
        # A landing is as fresh as its data OR its template: build.py changes
        # (titles, layout) restamp every landing, so lastmod must reflect them.
        # Dates are YYYY-MM-DD strings; lexicographic max is correct, '' loses.
        csv_date = _git_last_date(f"canonical/{mid}.csv")
        entries.append((f"{SITE_URL}/m/{mid}/", max(csv_date, build_date), "monthly", "0.8"))
    # State pages: as fresh as the newest canonical they draw on, or the
    # template, whichever moved last.
    state_src = max((_git_last_date(f"canonical/{mid}.csv") for mid in STATE_METRICS),
                    default="")
    for _code, _name, slug in _eligible_states():
        entries.append((f"{SITE_URL}/s/{slug}/", max(state_src, build_date), "monthly", "0.7"))
    P = ['<?xml version="1.0" encoding="UTF-8"?>',
         '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, lastmod, cf, pr in entries:
        P.append("  <url>")
        P.append(f"    <loc>{loc}</loc>")
        if lastmod:
            P.append(f"    <lastmod>{lastmod}</lastmod>")
        P.append(f"    <changefreq>{cf}</changefreq>")
        P.append(f"    <priority>{pr}</priority>")
        P.append("  </url>")
    P.append("</urlset>")
    (out_dir / "sitemap.xml").write_text("\n".join(P) + "\n")


def _emit_api_json(out_dir: pathlib.Path) -> int:
    """Machine endpoints for AI assistants and scripts: docs/api/catalog.json
    (one summary entry per carded metric) + docs/api/{mid}.json (national
    trend, state slice, extremes). Emitted from the SAME loaders that render
    the landings in the same build run, so these can never disagree with the
    human pages. Aggregate rows only (sex=all, residence=all, no districts);
    the canonical CSV link covers deep dives. Returns the file count."""
    api_dir = out_dir / "api"
    api_dir.mkdir(parents=True, exist_ok=True)

    def dump(path: pathlib.Path, obj) -> None:
        # Compact + key-sorted so rebuilds are byte-stable (repo discipline).
        path.write_text(json.dumps(obj, separators=(",", ":"), sort_keys=True,
                                   ensure_ascii=False) + "\n")

    catalog = []
    written = 0
    emitted: set[str] = set()
    for m in _carded_metrics():
        mid = m["id"]
        unit, hib = _metric_unit_hib(mid)
        years, series, has_break = _nat_trend(mid)
        nat_latest = _nat_by_religion(mid)
        # `no_status` suppresses the Muslim-vs-Hindu figures sentence for the
        # same reason the Status badge hides it: comparing a 14% minority share
        # with a 80% majority share is not a gap. Honour it here too.
        narr = NARRATIVES.get(mid) or {}
        st = None if narr.get("no_status") else _metric_status(mid, unit, hib)
        entry = {
            "id": mid,
            "name": m.get("name", mid),
            "unit": unit,
            "higher_is_better": hib,
            "definition": API_DEFINITION.get(mid) or PLAIN_DEFINITION.get(mid, ""),
            "years": [years[0], years[-1]] if years else [],
            "latest": {"year": years[-1] if years else None,
                       **{rel: round(v, 4) for rel, v in sorted(nat_latest.items())}},
            "figures": st["figures"] if st else "",
            "source": (m.get("sources") or {}).get("primary", ""),
            "page": f"{SITE_URL}/m/{mid}/",
            "csv": f"{SITE_URL}/canonical/{mid}.csv",
        }

        national = [[y, rel, round(series[rel][y], 4)]
                    for rel in sorted(series) for y in years if y in series[rel]]
        states = [[r["geography_code"], state_label(r["geography_code"]),
                   int(r["year"]), r["religion"], round(float(r["value"]), 4)]
                  for r in load_metric(mid) if r["geography_level"] == "state"]
        # Only 7 of the 23 metrics carry state rows, so consumers (and the MCP
        # server's "what else is on the page" line) must not promise a state
        # breakdown that does not exist.
        entry["has_states"] = bool(states)
        catalog.append(entry)
        ext = _state_extremes(mid)
        detail = dict(entry)
        detail.update({
            "national": national,
            "states": states,
            "state_extremes": ({"highest": [ext[0], round(ext[1], 4)],
                                "lowest": [ext[2], round(ext[3], 4)]} if ext else None),
            "break_in_series": has_break,
        })
        dump(api_dir / f"{mid}.json", detail)
        emitted.add(f"{mid}.json")
        written += 1

    dump(api_dir / "catalog.json", {
        "site": SITE_URL,
        "description": SITE_DESCRIPTION,
        "metrics": catalog,
    })
    emitted.add("catalog.json")
    # Prune endpoints whose metric was decarded or renamed: an orphan would keep
    # serving its last-built figures forever (the stale-stub class Check C
    # catches for /m/ and /og/). This directory is emitter-owned, nothing else
    # writes here.
    for p in api_dir.glob("*.json"):
        if p.name not in emitted:
            p.unlink()
    return written + 1


def build() -> None:
    # Status-bar counts derived from canonical (SSOT — never goes stale).
    n_metrics = len(SCORECARD_SPEC)
    n_rows, source_ids = 0, set()
    for cpath in sorted(CANONICAL_DIR.glob("*.csv")):
        with cpath.open() as f:
            for row in csv.DictReader(f):
                if row.get("source_id"):
                    source_ids.add(row["source_id"])
                # Count the both-sexes aggregate only, so the headline data-point
                # count keeps meaning "one per geo x year x religion" once
                # gender (male/female) rows exist for some metrics.
                if row.get("sex", "all") == "all":
                    n_rows += 1
    n_sources = len(source_ids)

    cluster_grids, card_charts, view_map, section_nav = render_all_clusters()

    stats = _compute_headline_stats()
    # Strip the parenthetical qualifier the scorecard labels carry (e.g.
    # "Lok Sabha Muslim share (2024)" → "Lok Sabha Muslim share") and the
    # leading "Muslim " prefix when present (the surrounding sentence is
    # already about Muslims, so "Muslim share of …" repeats it) — but keep
    # the natural casing so proper nouns stay proper.
    import re as _re

    PROPER_NOUNS = {
        "Lok", "Sabha", "MLA", "MLAs", "NCRB", "AISHE", "NFHS", "PLFS",
        "Hindu", "Muslim", "Census", "India", "All-India",
    }

    def _prose_label(n: str) -> str:
        # Strip trailing scorecard qualifier like " (2024)" or " (all states)".
        n = _re.sub(r"\s*\([^)]*\)\s*$", "", n)
        # Lowercase every word that isn't a known proper noun, so "Infant
        # Mortality Rate" → "infant mortality rate" but "Lok Sabha Muslim
        # share" keeps its capitals.
        return " ".join(w if w in PROPER_NOUNS else w.lower() for w in n.split())

    top_behind_joined = _and_join([_prose_label(n) for n in stats["top_behind_names"]])
    top_ahead_joined = _and_join([_prose_label(n) for n in stats["top_ahead_names"]])
    ahead_clause = (
        f" They run ahead on a handful ({top_ahead_joined})."
        if stats["n_ahead"] > 0 else ""
    )

    substitutions = {
        "{timestamp}": dt.datetime.now().strftime("%-d %B %Y"),
        "{n_metrics}": str(n_metrics),
        "{n_sources}": str(n_sources),
        "{n_rows}": str(n_rows),
        "{n_behind}": str(stats["n_behind"]),
        "{n_total_comparable}": str(stats["n_total_comparable"]),
        "{top_behind_joined}": top_behind_joined,
        "{ahead_clause}": ahead_clause,
        "{scorecard_rows}": render_scorecard_rows(),
        "{cluster_grids}": cluster_grids,
        "{section_nav}": section_nav,
        "{card_charts}": card_charts,
        "{site_title}": html.escape(SITE_TITLE),
        "{site_description}": html.escape(SITE_DESCRIPTION),
        "{site_url}": SITE_URL,
        "{home_jsonld}": _home_jsonld(),
        "/*NARRATIVE_CSS*/": NARRATIVE_CSS,
    }
    html_out = TEMPLATE
    for k, v in substitutions.items():
        html_out = html_out.replace(k, v)

    import shutil as _shutil

    # Copy canonical CSVs into the publish folder so the download links resolve.
    # (Card footers link the source NAME directly to its canonical/*.csv — see
    # _card_shell — so no path-text auto-linkification is needed here.)
    publish_canonical = OUT_PATH.parent / "canonical"
    publish_canonical.mkdir(exist_ok=True)
    for csv_path in CANONICAL_DIR.glob("*.csv"):
        _shutil.copy2(csv_path, publish_canonical / csv_path.name)

    # Per-metric district-level downloads (district rows only, names resolved):
    # too granular for on-screen, offered as a CSV. See _district_download_link.
    _emit_district_downloads(OUT_PATH.parent)

    # Emit docs/js/analytics.js from the template, substituting GA4 + Clarity
    # IDs. Treated as build output (regenerated each build), like index.html.
    analytics_src = REPO_ROOT / "dashboard" / "analytics.template.js"
    analytics_out = OUT_PATH.parent / "js" / "analytics.js"
    analytics_out.parent.mkdir(parents=True, exist_ok=True)
    js_text = analytics_src.read_text()
    js_text = js_text.replace("__GA4_ID__", GA4_ID).replace("__CLARITY_ID__", CLARITY_ID)
    analytics_out.write_text(js_text)

    # Emit 1200x630 OG cards: /og/{mid}.png per metric plus /og/{mid}-{view}.png
    # for each modal view (by-state / by-sex / by-district), referenced by the
    # stub pages below, and a /og/default.png used by the homepage + About.
    _emit_og_images(OUT_PATH.parent, view_map)

    # Emit the full, indexable landing page per metric at /m/{mid}/index.html
    # (hero, data tables, methodology, sources, related links, JSON-LD), then the
    # per-view redirect stubs at /m/{mid}/{view}/index.html (own OG meta, redirect
    # into the #{mid}/{view} modal tab, canonical -> the landing page).
    _emit_metric_landings(OUT_PATH.parent, view_map)
    _emit_metric_stubs(OUT_PATH.parent, view_map)
    n_states = _emit_state_pages(OUT_PATH.parent)

    # Emit the About page at /about/index.html.
    _emit_about_page(OUT_PATH.parent, substitutions["{timestamp}"])

    # SEO / AI-discoverability: llms.txt summary + sitemap with git-dated lastmod.
    _emit_llms_txt(OUT_PATH.parent)
    _emit_sitemap(OUT_PATH.parent)
    n_api = _emit_api_json(OUT_PATH.parent)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(html_out)
    print(f"wrote {OUT_PATH.relative_to(REPO_ROOT)} ({len(html_out):,} bytes)")
    print(f"wrote {analytics_out.relative_to(REPO_ROOT)} ({len(js_text):,} bytes)")
    print("wrote docs/llms.txt + docs/sitemap.xml (SEO / AI discoverability)")
    print(f"wrote docs/api/ ({n_api} JSON endpoints for assistants/scripts)")
    print(f"wrote docs/s/ ({n_states} state pages)")


# ============================================================================
# Education card-grid prototype (Hawaii-Dashboard-style, multi-community)
#
# Non-destructive: writes a standalone docs/preview-education-cards.html so the
# new layout can be diffed against the current build before any rewrite.
# Demonstrates two patterns learned from hawaiidashboard.org:
#   (1) compact card grid with polarity pill + two-up comparison block, and
#   (2) "rank among communities" — the Muslim-vs-49-other-states analog, now
#       possible because lit-7plus canonical carries all six named communities.
# ============================================================================

NAMED_COMMUNITIES = ("hindu", "muslim", "christian", "sikh", "buddhist", "jain", "other_minority")


def _comparison_series(series: dict, years: list[int]):
    """Return (values, label, pill_label) for the dashed comparison line.

    Prefers the source-published "all" aggregate when it's populated across
    every year in the trend; otherwise falls back to the per-year median of
    available community values so the Muslim line always has a benchmark.
    The fallback line is labelled "All communities" (it is the per-year median
    across the named communities); the label avoids claiming "All-India" when
    the benchmark is community-level rather than the official aggregate."""
    import statistics as _stats
    source_all = [series.get("all", {}).get(y) for y in years]
    if source_all and all(v is not None for v in source_all):
        return source_all, "All communities", "vs all communities"
    community_keys = [c for c in NAMED_COMMUNITIES if c in series]
    if not community_keys:
        return None, None, None
    values = []
    for y in years:
        vals = [series[c].get(y) for c in community_keys if series[c].get(y) is not None]
        values.append(_stats.median(vals) if vals else None)
    if not any(v is not None for v in values):
        return None, None, None
    return values, "All communities", "vs all communities"
COMMUNITY_LABEL = {
    "hindu": "Hindu", "muslim": "Muslim", "christian": "Christian",
    "sikh": "Sikh", "buddhist": "Buddhist", "jain": "Jain",
    "all": "All", "other": "Other", "other_minority": "Other minorities",
}
# `tier` (good/mid/bad from community_rank) now drives only TEXT colour, via the
# .card-comp CSS classes; chart bars no longer recolour by tier (colour contract:
# the Muslim series is always maroon). No tier->bar palette is needed.


def _ordinal(k: int) -> str:
    suffix = "th" if 10 <= k % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(k % 10, "th")
    return f"{k}{suffix}"


def community_rank(by_religion: dict[str, float], higher_is_better: bool):
    """Rank 'muslim' among the named communities present. rank 1 = best.

    Returns (rank, n, tier, ordered_pairs) where ordered_pairs is the list of
    (community, value) sorted best-first, and tier is good/mid/bad by thirds.
    """
    present = [(c, by_religion[c]) for c in NAMED_COMMUNITIES if c in by_religion]
    present.sort(key=lambda kv: kv[1], reverse=bool(higher_is_better))
    order = [c for c, _ in present]
    n = len(order)
    if n == 0 or "muslim" not in order:
        return 0, n, "mid", present
    rank = order.index("muslim") + 1
    if rank <= n / 3:
        tier = "good"
    elif rank > 2 * n / 3:
        tier = "bad"
    else:
        tier = "mid"
    return rank, n, tier, present


# ============================================================================
# Full card-grid rollout — generic, manifest-driven renderer for index.html.
# Replaces the former hand-written single-column tiles. Each live metric (those
# with a display.scorecard block) becomes one Hawaii-style card. The comparison
# block adapts: a "rank among communities" tier where >=4 named communities are
# present (e.g. literacy), else the Muslim-vs-Hindu / vs-All gap.
# ============================================================================

# Plain-language caption shown next to each headline value (Hawaii-style).
# Each caption must ADD to the card title (the denominator, age band, or a
# plain-English gloss), never restate it: the two render side by side as
# "<title> / <hero> <caption>", so a caption echoing the title reads twice.
# A metric absent here gets a bare hero (e.g. urban-share: "39.9% (2011)").
CAPTION = {
    "lit-7plus": "can read and write, age 7+",
    "ger-higher-ed": "of 18-23-year-olds",
    "sex-ratio": "females per 1,000 males",
    "lfpr-15plus": "working or seeking work, age 15+",
    "wpr-15plus": "working, 15+",
    "unemployment-rate-15plus": "of the labour force, age 15+",
    "salaried-share": "of all workers",
    "salaried-earnings": "earned per month in salaried jobs",
    "imr": "deaths per 1,000 live births",
    "inst-delivery": "of births in a facility",
    "women-anemia": "of women age 15-49",
    "hospital-oop-spend": "out of pocket per admission, excl. childbirth",
    "school-edu-spend": "per school student a year, excl. coaching",
    "improved-sanitation": "of households",
    "improved-water-premises": "of households",
    "household-electricity": "of households electrified",
    "pucca-house": "in permanent-material homes",
    "top-quintile-share": "reach India's top spending fifth",
    "household-net-worth": "owned minus owed",
    "institutional-credit-share": "of household debt from banks",
    "pop-share": "of all Indians",
    "district-concentration-top100": "of all Indian Muslims",
    "ls-share": "of 543 seats",
    "mla-share": "of state-assembly seats (agg.)",
    "prison-rate-per-100k": "prisoners per 100k of community",
    "undertrial-rate-per-100k": "undertrials per 100k of community",
    "communal-incidents-govt": "incidents",
    "communal-incidents-civic": "events",
}
# (suffix, decimals) for chart value labels, keyed by unit_format.
UNIT_JS = {
    "percent": ("%", 1), "females_per_1000_males": ("", 0),
    "per_1000_live_births": ("", 1), "rate_per_100k": ("", 1), "count": ("", 0),
    # "INR" is a format TOKEN, not a literal suffix: _fmtVal renders these
    # values hero-style ("INR 15.0 lakh" / "INR 4,455"), so tooltips match
    # the card hero and the pills instead of printing raw digits.
    "inr_per_month": ("INR", 0), "inr": ("INR", 0),
}
SOURCE_LABEL = {
    "plfs-microdata": "PLFS microdata 2017-24",
    "eus-microdata": "EUS microdata 2004-12 (NSS 61st/66th/68th)",
    "aidis-2013": "AIDIS 2013 (NSS 70th)",
    "aidis-2019": "AIDIS 2019 (NSS 77th)",
    "nss76-housing": "NSS 76th 1.2 (2018)",
    "census-india-1961": "Census 1961 · C-VII Religion",
    "census-india-1971": "Census 1971 · Paper 2 of 1972",
    "census-india-1981": "Census 1981 · HH-15 (Paper 3 of 1984)",
    "census-india-1991": "Census 1991 · C-9 Religion",
    "census-india-2001": "Census 2001 · C-series",
    "census-india-2011": "Census 2011 · C-series",
    "nfhs-2": "NFHS-2 (1998-99)", "nfhs-3": "NFHS-3 (2005-06)",
    "nfhs-4": "NFHS-4 (2015-16)", "nfhs-5": "NFHS-5 (2019-21)",
    "plfs": "PLFS 2023-24", "aishe": "AISHE 2021-22",
    "ncrb-prison": "NCRB PSI (2018-2023)", "ncrb-crime": "NCRB CII (2015-2023)",
    "prs-eci-affidavits": "PRS / ECI affidavits", "civic-incident-databases": "India Hate Lab",
    "sachar-committee-2006": "Sachar Committee (NSS 2004-05)",
    "hces-2023-24": "HCES 2023-24 (NSO unit-level data)",
    "nss75-health": "NSS 75th 25.0 Health (2017-18)",
    "health-2025": "NSS Health 2025 (NSO unit-level data)",
    "nss75-education": "NSS 75th 25.2 Education (2017-18)",
    "education-2025": "CMS:E 2025 (NSO unit-level data)",
}


def _verdict(gap: float, hib) -> str:
    """good / bad / neutral for a Muslim-minus-reference gap given polarity."""
    if hib is None or gap == 0:
        return "neutral"
    return "good" if ((gap > 0) if hib else (gap < 0)) else "bad"


def _gap_str(gap: float, unit: str) -> str:
    if unit == "count":
        return f"{'+' if gap >= 0 else '-'}{_in_group(abs(int(gap)))}"
    if unit in ("inr_per_month", "inr_per_year", "inr"):
        return f"{'+' if gap >= 0 else '-'}{_inr_str(abs(gap))}"
    sign = "+" if gap >= 0 else ""
    return f"{sign}{_round_str(gap, _disp_dp(unit))}{'pp' if unit == 'percent' else ''}"


def _verdict_word(cls: str, gap: float | None = None) -> str:
    # Good/bad metrics read as ahead/behind. For neutral-polarity metrics (no
    # inherent better/worse, e.g. urban share) a flat "even" misreads when there
    # is a real gap, so name the direction Muslim sits instead.
    if cls == "neutral":
        if gap is None or gap == 0:
            return "even"
        return "higher" if gap > 0 else "lower"
    return {"good": "ahead", "bad": "behind"}[cls]


def _tier_word(tier: str) -> str:
    return {"good": "top tier", "mid": "middle tier", "bad": "bottom tier"}[tier]


def _year_of(metric_id: str):
    yrs = [int(r["year"]) for r in load_metric(metric_id) if r["geography_level"] == "national"]
    return max(yrs) if yrs else ""


def _ls_seats() -> list[tuple[int, int, int]]:
    """ls-share's absolute seat counts, parsed from the canonical denominator
    records ("lok_sabha_seats (24/543 elected MPs, LS #18)") - the same
    N-of-M pattern the assemblies view reads. The Lok Sabha card speaks
    seats, not % (user call, Commit FW); the share stays in `value`.
    Returns [(year, muslim MPs, house size)] sorted by year."""
    out = []
    for r in load_metric("ls-share"):
        if r["geography_level"] != "national":
            continue
        m = re.search(r"\((\d+)/(\d+)", r.get("denominator") or "")
        if m:
            out.append((int(r["year"]), int(m.group(1)), int(m.group(2))))
    return sorted(out)


def _state_pop_share_2011() -> dict[str, float]:
    """Census-2011 Muslim population share by state geography_code, the
    per-state context the representation bars are read against. Telangana
    (IN-S36) rides on a canonical row aggregated from the ten undivided-AP
    districts that formed the state in 2014 (see pop_share.py)."""
    return {r["geography_code"]: float(r["value"])
            for r in load_metric("pop-share")
            if r["geography_level"] == "state" and r["year"] == "2011"}


def _method_paras(text: str) -> list:
    """Break a long methodology note into 2-3 sentence paragraphs so it reads
    as prose rather than a wall (the FS layering). Sentences split on
    period-space-capital, which the house style guarantees (no em dashes, no
    abbreviation periods; dotted dates like 30.06.2018 never precede a space
    plus capital mid-sentence). The first paragraph carries the
    "Methodology." lead-in."""
    text = " ".join(text.split())
    if not text:
        return []
    sentences = re.split(r"(?<=[.!?]) (?=[A-Z0-9(\"])", text)
    chunks = [" ".join(sentences[i:i + 3]) for i in range(0, len(sentences), 3)]
    out = [f'<p><b>Methodology.</b> {html.escape(chunks[0])}</p>']
    out.extend(f'<p class="method-para">{html.escape(c)}</p>' for c in chunks[1:])
    return out


def _comp(label: str, verdict: str, detail: str, cls: str, comp_type: str | None = None, fallback: bool = False) -> str:
    attr = f' data-comp-type="{comp_type}"' if comp_type else ""
    attr += ' data-comp-fallback' if fallback else ""
    return (f'<div class="card-comp {cls}"{attr}><div class="comp-label">{html.escape(label)}</div>'
            f'<div class="comp-verdict">{html.escape(verdict)}</div>'
            f'<div class="comp-detail">{html.escape(detail)}</div></div>')


# ----- Data currency note (landing pages) -----
# Roughly 15% of search impressions carry a year ("muslim literacy rate in
# india 2026", "how many muslim mp in india 2026"): the reader wants to know
# what the LATEST figure is, and the page answers with a year that looks old
# without saying why. This line answers that question above the fold.
#
# HONEST BY DEFAULT: an entry exists only where we have VERIFIED that no newer
# round is published. Metrics whose source HAS moved on (nfhs-5 -> NFHS-6
# released 2026-05-29, plfs -> calendar-2025 report, ncrb-prison -> Prison
# Statistics 2024) deliberately have NO entry, because claiming "most recent"
# there would be false. Add an entry only after checking the publisher.
_CENSUS_CURRENCY = (
    "The 2011 Census is the most recent one published. The next round, "
    "Census 2027, enumerates in February 2027."
)
DATA_CURRENCY = {
    "pop-share": _CENSUS_CURRENCY,
    "sex-ratio": _CENSUS_CURRENCY,
    "lit-7plus": _CENSUS_CURRENCY,
    "urban-share": _CENSUS_CURRENCY,
    "ls-share": "Counts are from the 2024 general election, the most recent "
                "Lok Sabha. The next is due in 2029.",
    # The one entry here that is not "this is current": NFHS stopped measuring
    # anaemia, so 2020 is the last figure there will ever be from this source.
    # Readers arriving on a 2026 query deserve that plainly.
    "women-anemia": "NFHS-6 (2023-24) did not measure haemoglobin, so 2019-21 "
                    "is the last NFHS reading. ICMR cited the reliability of "
                    "capillary-blood estimates, which qualifies these figures "
                    "too.",
    "mla-share": "Seat shares count the assemblies sitting in 2026, and change "
                 "as states go to the polls.",
}

# ----- SEO head composition (landing <title> / meta description / h1) -----
# SEO_PHRASE: the query-shaped noun phrase people actually search, one per
# carded metric (build aborts if one is missing). Sentence case, Indian
# English, plain hyphens only, no superlatives. These feed _seo_head, which
# combines them with COMPUTED canonical values, so the numbers in titles and
# descriptions recompute every build and can never drift.
SEO_PHRASE = {
    "pop-share": "Muslim population share in India",
    "urban-share": "Urban share of Muslims in India",
    "sex-ratio": "Sex ratio of Muslims in India",
    "lit-7plus": "Muslim literacy rate in India",
    "school-edu-spend": "School spending per Muslim student in India",
    "ger-higher-ed": "Muslim higher education attendance in India",
    "lfpr-15plus": "Muslim labour force participation in India",
    "unemployment-rate-15plus": "Muslim unemployment rate in India",
    "salaried-share": "Salaried jobs among Muslims in India",
    "mpce": "Muslim monthly spending in India",
    "household-net-worth": "Muslim household net worth in India",
    "imr": "Muslim infant mortality rate in India",
    "stunting-u5": "Child stunting among Muslims in India",
    "inst-delivery": "Institutional deliveries among Muslims in India",
    "women-anemia": "Anaemia among Muslim women in India",
    "hospital-oop-spend": "Hospital costs for Muslims in India",
    "improved-sanitation": "Toilet access among Muslims in India",
    "improved-water-premises": "Drinking water access among Muslims in India",
    "pucca-house": "Pucca housing among Muslims in India",
    "ls-share": "Muslim MPs in the Lok Sabha",
    "mla-share": "Muslim MLAs in state assemblies",
    "prison-rate-per-100k": "Muslim incarceration rate in India",
    "communal-incidents-govt": "Communal incidents in India",
}

# Compact, honest data-vintage token for titles, keyed by sources.primary id.
# Searchable survey names only; anything unlisted falls back to the latest data
# year (never the current year - the vintage states what the data IS).
#
# ONLY round-pinned source ids belong here: ids whose next round arrives under a
# NEW source id (nfhs-5 -> nfhs-6, hces-2023-24 -> hces-2028), so the label can
# never outlive its data. Round-AGNOSTIC ids (plfs, plfs-microdata, ncrb-*) must
# NOT be listed: a routine refresh appends rows under the same id, and a pinned
# label would then caption a fresh figure with a stale survey year. Those get the
# computed data year, which recomputes every build. _seo_vintage() enforces this.
SEO_VINTAGE = {
    "census-india-2011": ("Census 2011", 2011),
    "nfhs-5": ("NFHS-5", 2020),
    "hces-2023-24": ("HCES 2023-24", 2023),
    "nss75-education": ("NSS 2017-18", 2017),
    "nss76-housing": ("NSS 2018", 2018),
    "aidis-2019": ("AIDIS 2019", 2018),
}

# Short suffix appended to the hero value in titles where the bare number needs
# its denominator to read honestly. Static text only: any suffix carrying a
# NUMBER must be computed instead (ls-share's "of 543 seats" comes from
# _ls_seats, so a delimitation change cannot leave a stale house size here).
SEO_HERO_SUFFIX = {
    "mla-share": "of seats",
    "communal-incidents-govt": "recorded by police",
    "hospital-oop-spend": "per stay",
}

# SEO_PHRASEs that are grammatically plural ("Hospital costs ... ARE", not "IS").
SEO_PLURAL = {"hospital-oop-spend", "salaried-share", "inst-delivery"}

# Plain definitions that point at on-page visuals ("each state pairs two bars",
# "read it beside the ... card") read as nonsense off-site, where there is no
# page to look at. These replacements ship in docs/api/*.json and MCP answers
# ONLY; the card and modal keep their own wording in PLAIN_DEFINITION.
API_DEFINITION = {
    "mla-share": (
        "Across all 31 state and UT legislative assemblies that hold elections, "
        "what share of MLA seats is held by Muslims, set against the Muslim "
        "share of each state's population (Census 2011)."),
    "unemployment-rate-15plus": (
        "Of people in the labour force (working or looking for work), what share "
        "cannot find work. A low rate is not automatically good news: people who "
        "cannot afford to stay unemployed take any informal work, so read it "
        "beside the share of workers in salaried jobs."),
}

PLAIN_DEFINITION = {
    "pop-share": "How much of India's population is Muslim, by the latest census.",
    "urban-share": "What share of each community lives in towns and cities rather than villages.",
    "sex-ratio": "Higher means more women relative to men; a low value signals a gender imbalance favouring males.",
    "district-concentration-top100": "How geographically concentrated India's Muslims are, measured by the share living in their 100 most-populous districts.",
    "lit-7plus": "Of people aged 7 and older, what share can read and write. The Census uses 7+ as the standard cutoff to exclude very young children.",
    "ger-higher-ed": "Of every 100 young people in the college-going age band (18 to 23), how many are attending higher education, a graduate or postgraduate course. Measured from a household survey, so every community is counted the same way.",
    "lfpr-15plus": "Of people aged 15 and older, what share is in the workforce, either working or actively looking for work. The series now reaches back two decades: participation fell economy-wide from 2004 to 2017 and recovered after, with the Muslim rate trailing throughout.",
    "wpr-15plus": "Of people aged 15 and older, what share is currently working.",
    "unemployment-rate-15plus": "Of people in the labour force (working or looking for work), what share cannot find work. A low rate is not automatically good news: people who cannot afford to stay unemployed take any informal work, so read it beside the salaried-jobs card.",
    "salaried-share": "Of all workers, what share has regular salaried jobs (as opposed to self-employment or casual labour). The Muslim share has trailed the all-India share in every survey round for two decades, and the gap is wider today than in 2004.",
    "salaried-earnings": "Of workers with regular salaried jobs, the average monthly pay. Muslims hold fewer salaried jobs and are also paid less in them, 16 to 23% below the national average in every survey round.",
    "imr": "Of every 1,000 babies born, how many die before their first birthday.",
    "stunting-u5": "Of children under 5, what share is too short for their age, a long-term sign of chronic undernutrition.",
    "inst-delivery": "Of recent live births, what share took place at a hospital or health facility rather than at home.",
    "women-anemia": "Of women in childbearing age (15 to 49), what share has anaemia (low haemoglobin).",
    "improved-sanitation": "What share of households has a toilet of any type.",
    "improved-water-premises": "What share of households gets its drinking water from an improved source located within its own premises, so nobody has to fetch water from outside. Muslim households are ahead of Hindu households here, driven by a rural advantage.",
    "household-electricity": "What share of households has electricity for domestic use. Near-universal by 2018, with communities within about a point of each other.",
    "pucca-house": "What share of households lives in a pucca house, with walls and roof of permanent materials like brick, concrete or stone. The standard Indian measure of housing quality.",
    "mpce": "How much a typical person in a community spends in a month, on food, rent, fuel, clothes and everything else. In India this is the usual way to measure how well-off people are, because reliable income data does not exist.",
    "top-quintile-share": "Of all people in a community, what share lives in households among the top 20% of spending nationally. With an even spread every community would be at 20%. Muslims are at par among the poorest fifth but squeezed out of the richest fifth.",
    "hospital-oop-spend": "What a household pays from its own pocket for one hospital admission, after any insurance or employer reimbursement: doctor's fees, medicines, diagnostics, bed and package charges. Childbirth stays are excluded. Muslim hospital stays cost less on average, for two reasons: more Muslim patients use government hospitals, where a stay costs a fraction of what a private hospital charges, and Muslim households have less to spend on private care. Spending less does not mean getting the same care for less money.",
    "school-edu-spend": "What a household spends on one school student in an academic year: course fees, textbooks and stationery, uniform, transport and other items. Private coaching is counted separately and left out of this figure. For every INR 100 a Hindu household spends on a student's schooling, a Muslim household spends about INR 71. The reason is not that more Muslim children sit in free government schools: both communities use them at almost the same rate (55.4% and 56.5% of students). Muslim families spend less on fees, books and transport in whichever type of school their children attend.",
    "household-net-worth": "What an average household owns (land, buildings, livestock, vehicles, financial assets) minus what it owes. Accumulated wealth runs a far wider gap than monthly spending, though the gap narrowed between 2012 and 2018: urban Muslim households went from holding about half the net worth of urban Hindu households to about two-thirds.",
    "institutional-credit-share": "Of the money indebted households owe, what share comes from banks, co-operatives and government schemes rather than moneylenders and other informal sources. Informal credit costs more and carries no protection. India's borrowing shifted toward institutions between 2012 and 2018, but the Muslim share barely moved.",
    "ls-share": "How many of the 543 seats in India's national parliament (Lok Sabha) are held by Muslim MPs, counted at every general election since 1952. At the community's 14.2% population share, parity would be 77 seats; the count peaked at 49 in 1980 and stands at 24 today.",
    "mla-share": "Across all 31 state and UT legislative assemblies that hold elections, what share of MLA seats is held by Muslims. Each state pairs two bars: the maroon share of assembly seats against the grey share of population (Census 2011), so each state's seats can be compared at a glance with its share of the population.",
    "prison-rate-per-100k": "For every 100,000 people of a religion, how many are in prison. Allows fair comparison across communities of different size.",
    "undertrial-rate-per-100k": "For every 100,000 people of a religion, how many are in prison awaiting trial (not yet convicted).",
    "communal-incidents-govt": "Number of communal or religious rioting incidents recorded in police records each year (NCRB).",
    "communal-incidents-civic": "In-person events (rallies, religious gatherings, political speeches) where Muslims are targeted with hateful rhetoric.",
}


_SOURCES_REG = None
def _sources_registry():
    """source_id -> source dict (name, home_url, publisher) from sources.yaml."""
    global _SOURCES_REG
    if _SOURCES_REG is None:
        import yaml as _yaml
        with (REPO_ROOT / "manifest" / "sources.yaml").open() as fh:
            data = _yaml.safe_load(fh)
        _SOURCES_REG = {s["id"]: s for s in data.get("sources", [])}
    return _SOURCES_REG


def _source_documents(mid):
    """Original source documents behind a metric's chart, so a reader can open
    the primary source and recreate the numbers. Each canonical row names its
    source_document (the archived L1 file); we resolve that to the real weblink
    via the file's .meta.json sidecar (which also holds the SHA256). Where the
    provenance is a templated per-state Census path or a manual compilation
    (no single file), we fall back to the source's home page. Returns
    [(source_id, label, url)], primary source first, deduped by url."""
    f = CANONICAL_DIR / f"{mid}.csv"
    if not f.exists():
        return []
    reg = _sources_registry()
    primary = (METRIC_META.get(mid, {}).get("sources") or {}).get("primary")
    found = []  # (source_id, label, url, is_fallback)
    seen_docs = set()
    with f.open() as fh:
        for r in csv.DictReader(fh):
            doc = (r.get("source_document") or "").strip()
            sid = (r.get("source_id") or "").strip()
            if not doc or doc in seen_docs:
                continue
            seen_docs.add(doc)
            url, fallback = "", False
            # A source_document that already points AT a .meta.json sidecar
            # (e.g. the NADA 2025 CSV releases) IS its own sidecar; otherwise the
            # sidecar sits beside the file as <file>.meta.json.
            sidecar = REPO_ROOT / (doc if doc.endswith(".meta.json") else doc + ".meta.json")
            if sidecar.exists():
                try:
                    url = (json.load(sidecar.open()) or {}).get("url", "") or ""
                except Exception:
                    url = ""
            if not url:  # templated (<state>) path or manual compilation
                url = (reg.get(sid, {}) or {}).get("home_url", "") or ""
                fallback = True
            if not url:
                continue
            label = SOURCE_LABEL.get(sid) or (reg.get(sid, {}) or {}).get("name") or sid
            found.append((sid, label, url, fallback))
    # Drop a source's home-page fallback if it also has a real document.
    real_sids = {sid for sid, _, _, fb in found if not fb}
    found = [t for t in found if not (t[3] and t[0] in real_sids)]
    # Dedupe by url; primary source first, otherwise canonical order.
    out, seen_urls = [], set()
    for sid, label, url, _ in sorted(found, key=lambda t: (t[0] != primary,)):
        if url in seen_urls:
            continue
        seen_urls.add(url)
        out.append((sid, label, url))
    # Secondary sources declared in metrics.yaml (e.g. the Census denominator or
    # weight a cross-source metric combines with its primary): surfaced so a
    # reader can reach the second input too. Linked via the source's home page,
    # appended AFTER the primary-derived documents so the primary always leads.
    src_block = METRIC_META.get(mid, {}).get("sources") or {}
    for sec in (src_block.get("secondary") or []):
        url = (reg.get(sec, {}) or {}).get("home_url", "") or ""
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        label = SOURCE_LABEL.get(sec) or (reg.get(sec, {}) or {}).get("name") or sec
        out.append((sec, label, url))
    return out


def _extract_views(html_str: str) -> list[dict]:
    """Parse the drill-down `<details data-view-id=... data-view-label=...
    data-view-sub=...>` tags out of a card's HTML, in document (= tab) order.
    Single source of truth for both the card-face hint AND the per-view stub /
    OG generation, so they never drift from what the card actually renders."""
    out: list[dict] = []
    for tag in re.findall(r"<details\b[^>]*>", html_str):
        if "data-view-id" not in tag:
            continue
        def attr(name: str) -> str:
            m = re.search(name + r'="([^"]*)"', tag)
            return m.group(1) if m else ""
        out.append({"id": attr("data-view-id"),
                    "label": attr("data-view-label"),
                    "sub": attr("data-view-sub")})
    return out


def _card_shell(mid, label, value, unit_txt, year, polarity, chart_html, comps_html,
                src, csv_href, details_html="", download_html="") -> str:
    # `polarity` carries the "higher is better"/"lower is better" hint when the
    # metric direction is unambiguous (e.g. literacy higher is good, IMR lower
    # is good). Rendered as a small caption under the hero so a reader can tell
    # at a glance whether the gap colour they're looking at is good or bad news.
    polarity_html = ""
    if polarity == "higher is better":
        polarity_html = '<p class="card-polarity"><span aria-hidden="true">↑</span> higher is better</p>'
    elif polarity == "lower is better":
        polarity_html = '<p class="card-polarity polarity-down"><span aria-hidden="true">↓</span> lower is better</p>'
    yr = f'<span class="card-year">({html.escape(str(year))})</span>' if year else ""
    plain = PLAIN_DEFINITION.get(mid, "")
    plain_html = f'<p class="card-plain">{html.escape(plain)}</p>' if plain else ""
    expand_html = '<span class="card-expand" aria-hidden="true" title="Open for the full chart and method">↗</span>'

    # "About this measurement" block: visible only when the card is cloned
    # into the modal (display:none on the card grid via CSS). Pulls the
    # technical definition and methodology notes from manifest/metrics.yaml
    # so the modal has the full provenance + caveats without crowding the
    # card.
    meta = METRIC_META.get(mid, {})
    method_html = ""
    # Original source documents (the actual report/table weblinks) so a reader
    # can open the primary source and recreate the chart. Listed in the modal
    # panel; the footer links the primary one.
    docs = _source_documents(mid)
    # Collapse the YAML block-scalar hard-wraps to single spaces so the prose
    # reflows to the modal width instead of breaking at the source line ends.
    def_text = " ".join((meta.get("definition") or "").split())
    notes_text = " ".join((meta.get("methodology_notes") or "").split())
    if def_text or notes_text or docs:
        parts = []
        if def_text:
            parts.append(f'<p><b>Definition.</b> {html.escape(def_text)}</p>')
        if notes_text:
            parts.extend(_method_paras(notes_text))
        if docs:
            doc_links = " · ".join(
                f'<a href="{html.escape(u)}" target="_blank" rel="noopener">{html.escape(l)}</a>'
                for _, l, u in docs)
            parts.append(
                '<p class="card-sources"><b>Where this data comes from.</b> '
                f'{doc_links}. Download CSV: '
                f'<a href="{html.escape(csv_href)}" target="_blank" rel="noopener">{html.escape(mid)}.csv</a>. '
                'You can open any of these to check the numbers on this chart '
                'yourself.</p>')
        ts = _transform_script(mid)
        if ts:
            pill, how = _repro_tier_bits(mid)
            parts.append(
                f'<p class="card-reproduce">{pill}<b>Reproduce this.</b> '
                f'{how + " " if how else ""}Every figure on this '
                'card, in every tab, is computed from the data file above by an open '
                f'script: <a href="{GITHUB_REPO}/blob/main/{html.escape(ts)}" '
                'target="_blank" rel="noopener">transform code</a>. Each data-file row '
                'also records its own source and method.</p>')
        # The whole "About this measurement" block (technical definition +
        # methodology + provenance) sits behind ONE quiet disclosure in the modal,
        # CLOSED by default (user call: keep it hidden - the plain-English lead and
        # the narrative already carry the reader). The disclosure carries no
        # data-view-id, so audit Check C never mistakes it for a drill-down tab.
        # Landing pages render the same content fully expanded via about_html -
        # they ARE the provenance pages.
        method_html = (
            '<div class="card-method">'
            '<details class="method-more"><summary>About this measurement</summary>'
            + "".join(parts) +
            '</details>'
            '</div>'
        )
    # Footer: the source NAME links to the original source document; "Download CSV"
    # opens the CSV extract. Primary source first (docs is primary-sorted).
    primary_url = docs[0][2] if docs else ""
    src_foot = (f'<a href="{html.escape(primary_url)}" target="_blank" rel="noopener">{html.escape(src)}</a>'
                if primary_url else f'<span class="src-name">{html.escape(src)}</span>')

    # The metric's extra "views" (state / sex / district drill-downs) ride
    # along in the card DOM inside a hidden .card-views block; the modal JS
    # lifts each into its own tab (see modalSetup). On the card face we render
    # only a minimal one-line hint listing the view names so the homepage stays
    # uncluttered. Each view's tab label is carried in data-view-label= on its
    # <details>; the hint's data-view-id matches the modal tab's data-view, so a
    # hint click opens that exact tab (and its shareable /m/{mid}/{view}/ URL).
    views_html = f'<div class="card-views">{details_html}</div>' if details_html else ""
    hint_html = ""
    metric_views = _extract_views(details_html)
    if metric_views:
        links = " · ".join(
            f'<button type="button" class="card-view-link" data-view-id="{html.escape(v["id"])}">{html.escape(v["label"])}</button>'
            for v in metric_views)
        hint_html = (f'<div class="card-views-hint">More views: {links} '
                     f'<span aria-hidden="true">↗</span></div>')

    return (
        f'<section class="card" data-metric-id="{html.escape(mid)}" data-metric-name="{html.escape(label)}">'
        f'{expand_html}'
        # The title is a REAL link to the metric's landing page. Without it the
        # 23 /m/ landings are orphans: the grid is JS-driven, so a crawler sees
        # no path from the homepage to them and Google leaves them "Discovered,
        # currently not indexed". It also carries the metric name as anchor text
        # and makes cards keyboard-reachable. A plain left-click is intercepted
        # by the card handler and still opens the modal (see modalSetup).
        f'<div class="card-metric"><a href="/m/{html.escape(mid)}/">{html.escape(label)}</a></div>'
        f'{plain_html}'
        f'<div class="card-hero"><span class="card-value">{value}</span>'
        f'<span class="card-unit">{html.escape(unit_txt)}</span>{yr}</div>'
        f'{polarity_html}{chart_html}'
        f'<div class="card-comparisons">{comps_html}</div>'
        # Per-metric narrative (modal-only via .card-narrative; hidden on the grid).
        # Sits between the comparison pills and the technical "About this measurement".
        f'{_metric_narrative_html(mid)}'
        f'{method_html}'
        f'{download_html}'
        f'{views_html}'
        f'{hint_html}'
        # Footer: source NAME links to the original source document; a separate
        # "Download CSV" link opens the CSV extract. Full source list (every
        # document) is in the modal "About this measurement" panel.
        f'<div class="card-foot">'
        f'{src_foot}'
        f'<a href="{html.escape(csv_href)}" target="_blank" rel="noopener">Download CSV</a>'
        f'</div>'
        '</section>'
    )


def _parse_district_rows(metric_id: str):
    """Parse per-district rows for the concentration metric into tuples
    (rank, name, state_abbrev, muslim_count, pct_of_district), rank-sorted.
    The canonicalizer stamps `rank=N; name=...; muslim_pct_of_district=...`
    into each row's methodology_note."""
    out = []
    for r in load_metric(metric_id):
        if r["geography_level"] != "district":
            continue
        meta = {}
        for part in (r.get("methodology_note") or "").split(";"):
            if "=" in part:
                k, _, v = part.partition("=")
                meta[k.strip()] = v.strip()
        try:
            rank = int(meta.get("rank", "0") or 0)
        except ValueError:
            rank = 0
        try:
            pct = float(meta.get("muslim_pct_of_district", "0"))
        except ValueError:
            pct = 0.0
        out.append((rank, meta.get("name", ""), state_abbrev(r["geography_code"]),
                    int(float(r["value"])), pct))
    out.sort(key=lambda x: x[0])
    return out


def _national_muslim_total(metric_id: str) -> int:
    """National Muslim total for the concentration metric, from its national
    row. The denominator field carries 'national_muslim_pop_<N>'; sample_size
    holds the same number as a fallback."""
    import re as _re
    for r in load_metric(metric_id):
        if r["geography_level"] == "national":
            m = _re.search(r"national_muslim_pop_(\d+)", r.get("denominator") or "")
            if m:
                return int(m.group(1))
            if r.get("sample_size"):
                try:
                    return int(float(r["sample_size"]))
                except ValueError:
                    pass
    return 0


def _district_cumulative(metric_id: str):
    """Return (points, top10_share) where points is [[rank, cumulative_pct], …]
    for rank 1..N — the cumulative share of the *national* Muslim population
    held by the top-rank districts. Feeds the concentration curve + the kicker."""
    parsed = _parse_district_rows(metric_id)
    nat_total = _national_muslim_total(metric_id) or 1
    points, cum, top10 = [], 0, 0.0
    for rank, _name, _st, mcount, _pct in parsed:
        cum += mcount
        share = cum / nat_total * 100
        points.append([rank, _round_dp(share, 1)])
        if rank == 10:
            top10 = share
    return points, top10


def _top100_districts_inner(metric_id: str) -> str:
    """Sortable, scrollable # | District (ST) | Muslims | % of district table for
    the top-ranked districts (NO <details>/<summary> wrapper, so it can be
    composed into the pop-share by-district view + the landing page). Each
    numeric cell carries a `data-sort` raw value so the client sort is correct
    (text like "4.71M" / "501k" would sort wrong by string). '' if no rows."""
    parsed = _parse_district_rows(metric_id)
    if not parsed:
        return ""
    trs = []
    for rank, name, st, muslim, pct in parsed:
        # Compact Muslim population ("4.71M" / "502k"); data-sort keeps the raw
        # count so descending sort puts the most-populous district first.
        mil = muslim / 1_000_000
        mil_str = f"{mil:.2f}M" if mil >= 1 else f"{mil*1000:.0f}k"
        trs.append(
            f"<tr>"
            f'<td style="text-align:right" data-sort="{rank}">{rank}</td>'
            f"<td>{html.escape(name)} <span style=\"color:var(--muted);font-size:11px\">({html.escape(st)})</span></td>"
            f'<td style="text-align:right;font-feature-settings:&quot;tnum&quot;" data-sort="{muslim}">{mil_str}</td>'
            f'<td style="text-align:right;font-feature-settings:&quot;tnum&quot;" data-sort="{pct:.4f}">{_round_str(pct, 1)}%</td>'
            f"</tr>"
        )
    return (
        f'<div class="scroll-table">'
        f'<table class="sortable-table">'
        f'<thead><tr>'
        f'<th class="sortable" data-col="0" data-type="num" style="text-align:right">#</th>'
        f'<th class="sortable" data-col="1">District (ST)</th>'
        f'<th class="sortable" data-col="2" data-type="num" style="text-align:right">Muslims</th>'
        f'<th class="sortable" data-col="3" data-type="num" style="text-align:right">% of district</th>'
        f'</tr></thead>'
        f'<tbody>{"".join(trs)}</tbody>'
        f'</table>'
        f'</div>'
    )


def _concentration_view(curve_cvid: str, download_html: str = ""):
    """pop-share's "By district" tab: the geographic-concentration story folded
    in from the former district-concentration card (Commit DV). Returns
    (details_html, curve_js). Reads the district-concentration-top100 canonical
    (top-100 ranking + national concentration figure) regardless of host card."""
    cmid = "district-concentration-top100"
    conc = _nat_by_religion(cmid).get("muslim")
    parsed = _parse_district_rows(cmid)
    if conc is None or not parsed:
        return "", None
    n = len(parsed)
    points, top10 = _district_cumulative(cmid)
    note = (f"India had {TOTAL_DISTRICTS_2011} districts in 2011, yet the {n} most "
            f"Muslim-populous, just {_round_str(n / TOTAL_DISTRICTS_2011 * 100, 1)}% of them, are "
            f"home to {_round_str(conc, 1)}% of all Indian Muslims, and the top 10 alone hold "
            f"{_round_str(top10, 1)}%. This is a geographic-concentration measure, not a "
            f"community comparison.")
    curve_html = (f'<div class="card-chartwrap" style="height:200px"><canvas id="{curve_cvid}" '
                  f'role="img" aria-label="Cumulative share of India\'s Muslim population held by '
                  f'the top-ranked districts; values listed in the table below."></canvas></div>')
    curve_js = f'concentrationCurve("{curve_cvid}", {json.dumps(points)}, 10, "%");'
    view = (f'<details data-view-id="by-district" data-view-label="By district" '
            f'data-view-sub="top {n} of {TOTAL_DISTRICTS_2011}">'
            f'<summary>Geographic concentration (top {n} districts)</summary>'
            f'<p class="comp-note">{html.escape(note)}</p>'
            f'{curve_html}'
            f'{_top100_districts_inner(cmid)}'
            f'{download_html}'
            f'{_view_provenance(cmid)}'
            f'</details>')
    return view, curve_js


AGE_BAND_ORDER = ["0-9", "10-19", "20-29", "30-39", "40-49", "50-59", "60-69",
                  "70-79", "80+"]


def _age_details(unit: str, cvid: str):
    """pop-share's "By age" tab: each community's share of every 5-year age
    cohort, from the pop-share-by-age companion canonical (Census 2011 C-15).
    Returns (details_html, chart_js). Muslim (maroon) is the hero; Christian,
    Sikh, Buddhist and Jain are plotted for reference; Hindu (~80%) is kept out
    of the chart so the axis hugs the legible band (its trajectory is noted),
    matching the pop-share overview trend. The youth skew is the story."""
    from collections import defaultdict
    amid = "pop-share-by-age"
    rows = [r for r in load_metric(amid)
            if r["geography_level"] == "national" and r.get("age_band") in AGE_BAND_ORDER]
    if not rows:
        return "", None
    series: dict[str, dict[str, float]] = defaultdict(dict)
    for r in rows:
        series[r["religion"]][r["age_band"]] = float(r["value"])
    if "muslim" not in series:
        return "", None
    year = rows[0]["year"]
    dp = _disp_dp(unit)
    bands = [b for b in AGE_BAND_ORDER if b in series["muslim"]]
    # Each line is a community's OWN age distribution (normalised to its own
    # population), so all six sit on a comparable ~0-13% scale - Hindu included,
    # since it no longer dominates the axis.
    plotted = ("muslim", "hindu", "christian", "sikh", "buddhist", "jain")
    series_map = {rel: [(_round_dp(series[rel][b], dp) if b in series.get(rel, {}) else None)
                        for b in bands]
                  for rel in plotted if rel in series}
    m0 = series["muslim"][bands[0]]
    h0 = series.get("hindu", {}).get(bands[0])
    j0 = series.get("jain", {}).get(bands[0])
    cmp_bit = (f" against {_round_str(h0, 1)}% of Hindus and {_round_str(j0, 1)}% of Jains"
               if h0 is not None and j0 is not None else "")
    note = (f"Each line is a community's own age profile, the share of its members in each "
            f"10-year band, so communities of very different sizes compare directly. Muslims "
            f"have the youngest profile: {_round_str(m0, 1)}% are under 10{cmp_bit}. Jains, "
            f"Sikhs and Christians skew oldest.")
    chart_html = (f'<div class="card-chartwrap" style="height:200px"><canvas id="{cvid}" '
                  f'role="img" aria-label="Each community\'s age distribution: the share of its '
                  f'own population in each 5-year cohort; values listed in the table below."></canvas></div>')
    js = (f'trendChart("{cvid}", {json.dumps(bands)}, {json.dumps(series_map)}, '
          f'null, "%", {dp}, false, "modal");')
    # Table carries every named community (no axis here, so Hindu is included).
    table_comms = [c for c in ("muslim", "hindu", "christian", "sikh", "buddhist", "jain")
                   if c in series]
    head = ('<tr><th class="sortable" data-col="0">Age cohort</th>'
            + "".join(f'<th class="sortable" data-col="{i+1}" data-type="num">'
                      f'{html.escape(COMMUNITY_LABEL.get(c, c.capitalize()))}</th>'
                      for i, c in enumerate(table_comms)) + '</tr>')

    def cell(c, b):
        v = series.get(c, {}).get(b)
        return '<td data-sort="-1">n/a</td>' if v is None else f'<td data-sort="{v:.4f}">{fmt_num(v, unit)}</td>'
    trs = "".join(
        f'<tr><td>{html.escape(b)}</td>' + "".join(cell(c, b) for c in table_comms) + '</tr>'
        for b in bands)
    view = (f'<details data-view-id="by-age" data-view-label="By age" '
            f'data-view-sub="{year}, Census C-15">'
            f'<summary>By age ({year})</summary>'
            f'<p class="comp-note">{html.escape(note)}</p>{chart_html}'
            f'<table class="sortable-table"><thead>{head}</thead>'
            f'<tbody>{trs}</tbody></table>{_view_provenance(amid)}</details>')
    return view, js


def _growth_details(unit: str, cvid: str):
    """pop-share's "Population growth" tab: decadal head-count growth 2001->2011
    by community, from the pop-growth-decadal companion (Census C-01). Muslim
    (maroon) grew fastest; the dashed all-India line is the national 17.7%. The
    fertility-not-conversion caveat rides the note. Returns (details_html, js)."""
    gmid = "pop-growth-decadal"
    rows = [r for r in load_metric(gmid) if r["geography_level"] == "national"]
    if not rows:
        return "", None
    by_rel = {r["religion"]: r for r in rows}
    if "muslim" not in by_rel:
        return "", None
    dp = _disp_dp(unit)

    def g(c):
        return float(by_rel[c]["value"])

    def counts(c):
        m = re.search(r"\((\d+)->(\d+)", by_rel[c].get("denominator", ""))
        return (int(m.group(1)), int(m.group(2))) if m else (None, None)

    order = ["muslim", "hindu", "christian", "sikh", "buddhist", "jain"]
    present = [c for c in order if c in by_rel]
    all_v = g("all") if "all" in by_rel else None
    # Community bars, fastest-growing first; Muslim is always the maroon series,
    # every other community the muted grey (colour contract), the all-India total
    # the dashed reference. Magnitudes from a true zero (the 2-bar-magnitude rule).
    pairs = sorted(((COMMUNITY_LABEL.get(c, c.capitalize()), g(c), c == "muslim")
                    for c in present), key=lambda p: p[1], reverse=True)
    labels = [p[0] for p in pairs]
    values = [_round_dp(p[1], dp) for p in pairs]
    colors = ["#7b1d22" if p[2] else "#D8DEE2" for p in pairs]
    ref = json.dumps(_round_dp(all_v, dp)) if all_v is not None else "null"
    ref_label = f"All-India ({fmt_num(all_v, unit)})" if all_v is not None else ""
    h = len(pairs) * 28 + 28
    chart_html = (f'<div class="card-chartwrap" style="height:{h}px"><canvas id="{cvid}" '
                  f'role="img" aria-label="Decadal population growth 2001 to 2011 by community; '
                  f'values listed in the table below."></canvas></div>')
    js = (f'hbar("{cvid}", {json.dumps(labels)}, {json.dumps(values)}, {json.dumps(colors)}, '
          f'"%", {dp}, {ref}, {json.dumps(ref_label)}, true);')
    m_g = g("muslim")
    h_g = g("hindu") if "hindu" in by_rel else None
    note = (f"Between 2001 and 2011 the Muslim population grew {_round_str(m_g, 1)}%, "
            + (f"faster than Hindu ({_round_str(h_g, 1)}%) and " if h_g is not None else "")
            + (f"the all-India {_round_str(all_v, 1)}%. " if all_v is not None else ". ")
            + "The gap reflects higher, now converging, fertility, not migration or conversion.")
    head = ('<tr><th class="sortable" data-col="0">Community</th>'
            '<th class="sortable" data-col="1" data-type="num">2001</th>'
            '<th class="sortable" data-col="2" data-type="num">2011</th>'
            '<th class="sortable" data-col="3" data-type="num">Growth</th></tr>')
    trs = ""
    for c in present + (["all"] if "all" in by_rel else []):
        a, b = counts(c)
        gv = g(c)
        trs += (f'<tr><td>{html.escape(COMMUNITY_LABEL.get(c, c.capitalize()))}</td>'
                f'<td data-sort="{a if a else -1}">{_in_group(a) if a else "n/a"}</td>'
                f'<td data-sort="{b if b else -1}">{_in_group(b) if b else "n/a"}</td>'
                f'<td data-sort="{gv}">{fmt_num(gv, unit)}</td></tr>')
    view = (f'<details data-view-id="by-growth" data-view-label="Population growth" '
            f'data-view-sub="2001 to 2011, Census C-01">'
            f'<summary>Decadal growth (2001 to 2011)</summary>'
            f'<p class="comp-note">{html.escape(note)}</p>{chart_html}'
            f'<table class="sortable-table"><thead>{head}</thead><tbody>{trs}</tbody></table>'
            f'{_view_provenance(gmid)}</details>')
    return view, js


GITHUB_REPO = "https://github.com/iqbash1/indian-muslims-dashboard"

_TRANSFORM_SCRIPT_CACHE: dict[str, str | None] = {}


def _transform_script(mid: str) -> str | None:
    """Repo-relative path of the canonicalise script that produced a metric, for
    the 'reproduce this' links. Most live at transform/canonicalize/<id>.py."""
    if mid in _TRANSFORM_SCRIPT_CACHE:
        return _TRANSFORM_SCRIPT_CACHE[mid]
    stem = mid.replace("-", "_")
    cand = REPO_ROOT / "transform" / "canonicalize" / f"{stem}.py"
    out: str | None = None
    if cand.exists():
        out = cand.relative_to(REPO_ROOT).as_posix()
    else:
        for p in sorted((REPO_ROOT / "transform").rglob("*.py")):
            if stem in p.stem:
                out = p.relative_to(REPO_ROOT).as_posix()
                break
    _TRANSFORM_SCRIPT_CACHE[mid] = out
    return out


# How each view can be reproduced from the linked government resource. One tag
# per canonical metric (companions included), tagged by its DOMINANT path:
#   READ      - the figure is printed in the linked published table
#   COMPUTE   - derive it from the linked published tables (a ratio, a share)
#   MICRODATA - recompute it from the unit-level survey records
#   MANUAL    - hand-compiled (no single official source tabulates it)
REPRO_TIER = {
    # READ - printed directly in the linked source table
    "inst-delivery": "READ", "women-anemia": "READ", "improved-sanitation": "READ",
    "stunting-u5": "READ", "communal-incidents-govt": "READ", "prison-share": "READ",
    "undertrial-share": "READ",
    # COMPUTE - a ratio/share/rate derived from linked published tables
    "pop-share": "COMPUTE", "sex-ratio": "COMPUTE", "urban-share": "COMPUTE",
    "lit-7plus": "COMPUTE", "district-concentration-top100": "COMPUTE",
    "pop-share-by-age": "COMPUTE", "pop-growth-decadal": "COMPUTE",
    "imr": "COMPUTE", "prison-rate-per-100k": "COMPUTE",
    "undertrial-rate-per-100k": "COMPUTE",
    # MICRODATA - recomputed from unit-level NSS/PLFS records
    "lfpr-15plus": "MICRODATA", "wpr-15plus": "MICRODATA",
    "unemployment-rate-15plus": "MICRODATA", "salaried-share": "MICRODATA",
    "salaried-earnings": "MICRODATA", "govt-salaried-share": "MICRODATA",
    "household-net-worth": "MICRODATA",
    "institutional-credit-share": "MICRODATA", "mpce": "MICRODATA",
    "top-quintile-share": "MICRODATA", "improved-water-premises": "MICRODATA",
    "household-electricity": "MICRODATA", "pucca-house": "MICRODATA",
    "hospital-oop-spend": "MICRODATA", "school-edu-spend": "MICRODATA",
    "ger-higher-ed": "MICRODATA",
    # MANUAL - hand-compiled from ECI affidavits (no single official tabulation)
    "ls-share": "MANUAL", "mla-share": "MANUAL",
}
# (short pill label, plain-English "how" sentence) per tier. Plain words (FY).
REPRO_TIER_META = {
    "READ": ("Read",
             "This figure is published directly in the linked source table."),
    "COMPUTE": ("Computed",
                "This figure is computed from the linked published tables."),
    "MICRODATA": ("From microdata",
                  "This figure is recomputed from the unit-level survey microdata, "
                  "the raw NSS or PLFS records behind the linked source."),
    "MANUAL": ("Hand-compiled",
               "These counts are hand-compiled from election-wise ECI candidate "
               "affidavits and cross-checked across multiple journalistic sources, "
               "since no single official source tabulates members by religion."),
}


def _repro_tier_bits(mid: str) -> tuple[str, str]:
    """(pill_html, how_sentence) for a view's reproduce caption; ("","") if the
    metric isn't tiered. The pill is slate chrome (never maroon, never polarity)."""
    tier = REPRO_TIER.get(mid)
    if not tier:
        return "", ""
    label, sentence = REPRO_TIER_META[tier]
    pill = f'<span class="repro-tier tier-{tier.lower()}">{html.escape(label)}</span> '
    return pill, sentence


def _view_provenance(mid: str) -> str:
    """A compact 'reproduce this view' caption appended to every modal view tab:
    a plain-English tier tag (how to reproduce it), the primary source(s), the
    downloadable canonical rows, and the open transform code that computed them,
    so each view stands alone for an independent researcher."""
    docs = _source_documents(mid)
    src = " · ".join(
        f'<a href="{html.escape(u)}" target="_blank" rel="noopener">{html.escape(l)}</a>'
        for _, l, u in docs) or "see methodology"
    bits = [f'<a href="canonical/{html.escape(mid)}.csv" download>data file</a>']
    ts = _transform_script(mid)
    if ts:
        bits.append(
            f'<a href="{GITHUB_REPO}/blob/main/{html.escape(ts)}" target="_blank" '
            f'rel="noopener">transform code</a>')
    pill, how = _repro_tier_bits(mid)
    return (f'<p class="view-provenance">{pill}<b>Reproduce this view.</b> '
            f'{how + " " if how else ""}Source: {src}. '
            f'Each value is computed from the {" · ".join(bits)}; every row records its '
            f'own source and method.</p>')


def _state_details(metric_id: str, unit: str, value_label: str | None = None) -> str:
    from collections import defaultdict
    rows = [r for r in load_metric(metric_id) if r["geography_level"] == "state"]
    if not rows:
        return ""
    # State data can carry several years (e.g. census 2001 + 2011) or a
    # different latest year per state (per-assembly election years). Take each
    # state's OWN latest year so a single table never mixes rounds.
    latest_year: dict[str, int] = defaultdict(int)
    for r in rows:
        y = int(r["year"])
        if y > latest_year[r["geography_code"]]:
            latest_year[r["geography_code"]] = y
    by_geo: dict[str, dict] = defaultdict(dict)
    years_used: set[int] = set()
    for r in rows:
        g = r["geography_code"]
        if int(r["year"]) != latest_year[g]:
            continue
        by_geo[g][r["religion"]] = float(r["value"])
        years_used.add(latest_year[g])
    if not by_geo:
        return ""
    # Featured (sortable) column: Muslim where the metric splits by religion;
    # otherwise the single series present (e.g. 'all' for incident counts not
    # broken out by religion). Muslim metrics sort worst-first (the gap is the
    # story): lowest-first when higher is better (literacy), highest-first
    # when lower is better (incarceration). Count/all metrics sort
    # highest-first (the biggest count is the story).
    if any("muslim" in v for v in by_geo.values()):
        meta = METRIC_META.get(metric_id, {})
        hib = (meta.get("display", {}).get("scorecard", {}) or {}).get(
            "higher_is_better", meta.get("higher_is_better"))
        feature, feat_label, reverse = "muslim", (value_label or "Muslim"), hib is False
    else:
        keys = [k for v in by_geo.values() for k in v]
        feature = max(set(keys), key=keys.count) if keys else "all"
        feat_label, reverse = (value_label or feature.capitalize()), True
    # Hindu is shown as a static baseline only when Muslim is the subject, so the
    # table never reads as a Hindu-vs-Muslim ranking.
    has_hindu = feature == "muslim" and any("hindu" in v for v in by_geo.values())
    order = sorted(by_geo, key=lambda g: by_geo[g].get(feature, 0), reverse=reverse)
    # Inline data bar behind each featured value: a right-anchored magnitude bar
    # scaled to the column max, so the spread across states reads at a glance while
    # the sortable table keeps full precision. Suppressed when the values are too
    # bunched for from-zero bars to vary visibly (e.g. sex-ratio's 898-1046 would
    # all look nearly full) - there the plain table reads better.
    feat_vals = [by_geo[g][feature] for g in order if feature in by_geo[g]]
    fmax = max(feat_vals) if feat_vals else 0
    show_bar = fmax > 0 and (min(feat_vals) / fmax) < 0.6

    # Sortable cells carry the raw value in data-sort so the handler
    # (setupSortableTables) orders by magnitude, not formatted string; missing
    # values sort low via a sentinel.
    def numcell(b: dict, rel: str, sortable: bool = True, bar: bool = False) -> str:
        if rel not in b:
            return '<td data-sort="-1">n/a</td>' if sortable else "<td>n/a</td>"
        val = fmt_num(b[rel], unit)
        if bar and show_bar:
            # Left-anchored magnitude bar with the value at its end (the card
            # hbar grammar). With the label column hugging the state names
            # (.state-bar-table), the bar starts right after the name, so the
            # column reads as a bar chart instead of a tinted blob floating
            # left of a right-aligned value across a dead middle band. The
            # 78% cap leaves room for the value text beside the longest bar.
            w = round(b[rel] / fmax * 78, 1)
            return (f'<td class="tbar-cell" data-sort="{b[rel]:.4f}">'
                    f'<span class="tbar" style="width:{w}%"></span>'
                    f'<span class="tbar-val">{val}</span></td>')
        return (f'<td data-sort="{b[rel]:.4f}">{val}</td>' if sortable
                else f"<td>{val}</td>")

    feat_th = "sortable tbar-head" if show_bar else "sortable"
    head = ('<tr><th class="sortable" data-col="0">State / UT</th>'
            f'<th class="{feat_th}" data-col="1" data-type="num">{html.escape(feat_label)}</th>'
            + ("<th>Hindu</th>" if has_hindu else "")
            + '</tr>')
    trs = []
    for g in order:
        b = by_geo[g]
        cells = f'<td>{_state_link(g)}</td>' + numcell(b, feature, bar=True)
        if has_hindu:
            cells += numcell(b, "hindu", sortable=False)
        trs.append(f"<tr>{cells}</tr>")
    yr_txt = f", {next(iter(years_used))}" if len(years_used) == 1 else ""
    tbl_cls = "sortable-table state-bar-table" if show_bar else "sortable-table"
    return (f'<details data-view-id="by-state" data-view-label="By state" data-view-sub="{len(order)} states{yr_txt}">'
            f'<summary>Full state data ({len(order)} states{yr_txt})</summary>'
            f'<table class="{tbl_cls}"><thead>{head}</thead>'
            f'<tbody>{"".join(trs)}</tbody></table>{_view_provenance(metric_id)}</details>')


_DISTRICT_NAMES: dict[str, str] | None = None


def _district_names() -> dict[str, str]:
    """{district_code -> name} from the 2011 per-state Census C-01 files
    (area_name, 'District - ' prefix stripped). Codes are built exactly as
    pop_share's canonicalizer builds them (IN-S{sc}-D{dc}), so they line up with
    the canonical district rows. Cached after first call."""
    global _DISTRICT_NAMES
    if _DISTRICT_NAMES is not None:
        return _DISTRICT_NAMES
    names: dict[str, str] = {}
    cdir = REPO_ROOT / "extracted" / "census-2011"
    for fp in sorted(cdir.glob("c01-population-by-religion-*.csv")):
        with fp.open() as f:
            for row in csv.DictReader(f):
                if row.get("distt_code", "000") == "000":
                    continue  # state/national aggregate, not a district
                code = f'IN-S{row["state_code"]}-D{row["distt_code"]}'
                if code in names:
                    continue
                nm = (row.get("area_name") or "").strip()
                if nm.startswith("District - "):
                    nm = nm[len("District - "):].strip()
                names[code] = nm
    _DISTRICT_NAMES = names
    return names


def _metrics_with_district_download() -> list[str]:
    """Metrics whose canonical carries district rows, offered as a CSV download
    (too granular for on-screen). district-concentration is excluded — it already
    renders its 100 districts on the card."""
    out: list[str] = []
    for cpath in sorted(CANONICAL_DIR.glob("*.csv")):
        mid = cpath.stem
        if mid == "district-concentration-top100":
            continue
        with cpath.open() as f:
            if any(r["geography_level"] == "district" for r in csv.DictReader(f)):
                out.append(mid)
    return out


def _emit_district_downloads(out_dir: pathlib.Path) -> int:
    """Write docs/canonical/{mid}-districts.csv (district rows only, with state +
    district names resolved) for each download-eligible metric. Returns count."""
    names = _district_names()
    pub = out_dir / "canonical"
    pub.mkdir(parents=True, exist_ok=True)
    n_files = 0
    for mid in _metrics_with_district_download():
        rows = [r for r in load_metric(mid) if r["geography_level"] == "district"]
        if not rows:
            continue
        rows.sort(key=lambda r: r["geography_code"])
        with (pub / f"{mid}-districts.csv").open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["district_code", "state", "district", "year", "religion", "value", "source"])
            for r in rows:
                code = r["geography_code"]
                state = state_label("-".join(code.split("-")[:2]))
                w.writerow([code, state, names.get(code, ""), r["year"],
                            r["religion"], r["value"], r.get("source_id", "")])
        n_files += 1
    return n_files


def _district_download_link(mid: str) -> str:
    """Small download CTA for a metric's full district CSV (or '' if none)."""
    if mid == "district-concentration-top100":
        return ""
    n = sum(1 for r in load_metric(mid) if r["geography_level"] == "district")
    if not n:
        return ""
    return (f'<p class="card-download">'
            f'All {n} districts: '
            f'<a href="canonical/{html.escape(mid)}-districts.csv" download>download CSV</a></p>')


def _gap_chart(items, unit, open_label, filled_label) -> str:
    """A compact dumbbell strip rendered ABOVE a by-sex / urban-vs-rural table, so
    the gap reads at a glance instead of being subtracted in the head. items:
    (community_label, is_muslim, open_val, filled_val). Each row gets an open dot
    (open_label, e.g. Rural/Male) and a filled dot (filled_label, e.g. Urban/Female)
    positioned on a shared tight axis and joined by a connector. Muslim is maroon,
    'All communities' dark grey (the reference), other peers light grey; only Muslim
    and All carry value labels (the rest live in the table below). Returns '' when
    there is too little numeric spread to be worth a chart (the table still shows)."""
    rows = [r for r in items if r[2] is not None and r[3] is not None]
    vals = [v for _, _, o, f in rows for v in (o, f)]
    if len(rows) < 2 or len(set(vals)) < 2:
        return ""
    data_lo, data_hi = min(vals), max(vals)
    # Suppress when one community dwarfs the rest (pop-share: Hindu ~80% next to
    # minor communities under 2%) - the dumbbell compresses everyone into a sliver
    # and the table reads better. ~8x is the practical cutoff; the table still shows.
    if data_lo > 0 and data_hi / data_lo > 8:
        return ""
    span = (data_hi - data_lo) or 1.0
    lo, hi = data_lo - span * 0.10, data_hi + span * 0.10
    axis_span = hi - lo

    def x(v):
        return round((v - lo) / axis_span * 100, 2)

    out = []
    labelled_txts: set[str] = set()
    for lbl, subj, ov, fv in rows:
        is_all = lbl == "All communities"
        col = "var(--muslim)" if subj else ("#6b7178" if is_all else "#9aa1a8")
        a0, a1 = sorted((ov, fv))
        labels = ""
        if subj or is_all:
            # Close pairs flip their two labels to the OUTER sides of the dots
            # (lower value to the left, higher to the right) so near-parity
            # rows never collide (sex-ratio's 951 vs 949); spread pairs keep
            # the centred-above-the-dot label, clamped a little inside the
            # track so edge values don't overhang the row label or the card.
            close = abs(x(ov) - x(fv)) < 13
            parts = []
            for v, role in ((ov, "o"), (fv, "f")):
                if close:
                    is_lo = (v < a1) if ov != fv else (role == "o")
                    side = " side-l" if is_lo else " side-r"
                    pos = x(v)
                else:
                    side = ""
                    pos = min(max(x(v), 5.0), 95.0)
                parts.append(f'<span class="gap-val{side}" style="left:{pos}%;color:{col}">'
                             f'{fmt_num(v, unit)}</span>')
                labelled_txts.add(fmt_num(v, unit))
            labels = "".join(parts)
        out.append(
            f'<div class="gap-row"><span class="lbl">{html.escape(lbl)}</span>'
            f'<span class="gap-track">'
            f'<span class="gap-conn" style="left:{x(a0)}%;width:{x(a1) - x(a0)}%;background:{col}"></span>'
            f'<span class="gap-dot open" style="left:{x(ov)}%;border-color:{col}"></span>'
            f'<span class="gap-dot" style="left:{x(fv)}%;background:{col}"></span>'
            f'{labels}</span></div>')
    legend = (f'<div class="gap-legend">'
              f'<span class="k"><span class="gd-o"></span>{html.escape(open_label)}</span>'
              f'<span class="k"><span class="gd-f"></span>{html.escape(filled_label)}</span>'
              f'<span class="k" style="margin-left:auto"><span class="gd-m"></span>Muslim</span></div>')
    # Axis ends anchor the scale for the unlabelled peer rows; suppress an end
    # that would just repeat a value already labelled on a dot directly above
    # it (e.g. the Muslim rural figure when Muslim rural IS the minimum).
    lo_txt, hi_txt = fmt_num(data_lo, unit), fmt_num(data_hi, unit)
    axis = (f'<div class="gap-axis"><span>{lo_txt if lo_txt not in labelled_txts else ""}</span>'
            f'<span>{hi_txt if hi_txt not in labelled_txts else ""}</span></div>')
    # Decorative: every value is in the sortable table directly below, which is the
    # accessible representation, so the dumbbell is hidden from screen readers.
    return f'<div class="gap-chart" aria-hidden="true">{legend}{"".join(out)}{axis}</div>'


def _sex_details(metric_id: str, unit: str) -> str:
    """National male-vs-female drill-down for metrics that carry sex='male'/
    'female' rows; returns '' for metrics that don't (so it's safe to call on any
    card). Latest year; one row per community, Muslim first and 'All' last."""
    from collections import defaultdict
    rows = [r for r in load_metric(metric_id, sex=None)
            if r["geography_level"] == "national" and r["sex"] in ("male", "female")]
    if not rows:
        return ""
    latest = max(int(r["year"]) for r in rows)
    by_rel: dict[str, dict[str, float]] = defaultdict(dict)
    for r in rows:
        if int(r["year"]) == latest:
            by_rel[r["religion"]][r["sex"]] = float(r["value"])
    comms = [rel for rel, sx in by_rel.items() if "male" in sx and "female" in sx]
    if not comms:
        return ""
    # Muslim first (the subject), 'all' baseline last, others by female value.
    comms.sort(key=lambda rel: (rel != "muslim", rel == "all", by_rel[rel].get("female", 0.0)))

    def comm_label(rel: str) -> str:
        return "All communities" if rel == "all" else COMMUNITY_LABEL.get(rel, rel.capitalize())

    def cell(rel: str, sx: str) -> str:
        v = by_rel[rel].get(sx)
        if v is None:
            return '<td data-sort="-1">n/a</td>'
        return f'<td data-sort="{v:.4f}">{fmt_num(v, unit)}</td>'

    chart = _gap_chart(
        [(comm_label(rel), rel == "muslim", by_rel[rel].get("male"), by_rel[rel].get("female"))
         for rel in comms], unit, "Male", "Female")
    trs = "".join(
        f'<tr><td>{html.escape(comm_label(rel))}</td>{cell(rel, "male")}{cell(rel, "female")}</tr>'
        for rel in comms)
    head = ('<tr><th class="sortable" data-col="0">Community</th>'
            '<th class="sortable" data-col="1" data-type="num">Male</th>'
            '<th class="sortable" data-col="2" data-type="num">Female</th></tr>')
    return (f'<details data-view-id="by-sex" data-view-label="By sex" data-view-sub="{latest}">'
            f'<summary>By sex ({latest})</summary>{chart}'
            f'<table class="sortable-table"><thead>{head}</thead>'
            f'<tbody>{trs}</tbody></table>{_view_provenance(metric_id)}</details>')


def _residence_details(metric_id: str, unit: str) -> str:
    """National urban-vs-rural drill-down for metrics that carry residence=
    'urban'/'rural' rows; '' otherwise (safe to call on any card). Latest year;
    one row per community, Muslim first and 'All communities' last."""
    from collections import defaultdict
    rows = [r for r in load_metric(metric_id, residence=None)
            if r["geography_level"] == "national" and r["sex"] == "all"
            and r["residence"] in ("urban", "rural")]
    if not rows:
        return ""
    latest = max(int(r["year"]) for r in rows)
    by_rel: dict[str, dict[str, float]] = defaultdict(dict)
    for r in rows:
        if int(r["year"]) == latest:
            by_rel[r["religion"]][r["residence"]] = float(r["value"])
    comms = [rel for rel, rv in by_rel.items() if "urban" in rv and "rural" in rv]
    if not comms:
        return ""
    comms.sort(key=lambda rel: (rel != "muslim", rel == "all", by_rel[rel].get("rural", 0.0)))

    def comm_label(rel: str) -> str:
        return "All communities" if rel == "all" else COMMUNITY_LABEL.get(rel, rel.capitalize())

    def cell(rel: str, res: str) -> str:
        v = by_rel[rel].get(res)
        if v is None:
            return '<td data-sort="-1">n/a</td>'
        return f'<td data-sort="{v:.4f}">{fmt_num(v, unit)}</td>'

    chart = _gap_chart(
        [(comm_label(rel), rel == "muslim", by_rel[rel].get("rural"), by_rel[rel].get("urban"))
         for rel in comms], unit, "Rural", "Urban")
    trs = "".join(
        f'<tr><td>{html.escape(comm_label(rel))}</td>{cell(rel, "urban")}{cell(rel, "rural")}</tr>'
        for rel in comms)
    head = ('<tr><th class="sortable" data-col="0">Community</th>'
            '<th class="sortable" data-col="1" data-type="num">Urban</th>'
            '<th class="sortable" data-col="2" data-type="num">Rural</th></tr>')
    return (f'<details data-view-id="by-residence" data-view-label="Urban vs rural" data-view-sub="{latest}">'
            f'<summary>Urban vs rural ({latest})</summary>{chart}'
            f'<table class="sortable-table"><thead>{head}</thead>'
            f'<tbody>{trs}</tbody></table>{_view_provenance(metric_id)}</details>')


def _state_residence_details(metric_id: str, unit: str) -> str:
    """Per-state urban-vs-rural drill-down for metrics that carry per-state
    residence='urban'/'rural' Muslim rows (mpce: HCES 2023-24 microdata cells,
    the latest year wins, so the 2004 Sachar state rows stay as CSV history;
    urban and rural shown separately, matching how the source estimates them);
    '' for any other card. One row per state, urban + rural columns."""
    from collections import defaultdict
    rows = [r for r in load_metric(metric_id, residence=None)
            if r["geography_level"] == "state" and r["sex"] == "all"
            and r["religion"] == "muslim" and r["residence"] in ("urban", "rural")]
    if not rows:
        return ""
    latest = max(int(r["year"]) for r in rows)
    by_state: dict[str, dict[str, float]] = defaultdict(dict)
    for r in rows:
        if int(r["year"]) == latest:
            by_state[r["geography_code"]][r["residence"]] = float(r["value"])
    states = [c for c, rv in by_state.items() if "urban" in rv and "rural" in rv]
    if not states:
        return ""
    states.sort(key=lambda c: -by_state[c].get("urban", 0.0))

    def cell(code: str, res: str) -> str:
        v = by_state[code].get(res)
        if v is None:
            return '<td data-sort="-1">n/a</td>'
        return f'<td data-sort="{v:.4f}">{fmt_num(v, unit)}</td>'

    trs = "".join(
        f'<tr><td>{_state_link(c)}</td>{cell(c, "urban")}{cell(c, "rural")}</tr>'
        for c in states)
    head = ('<tr><th class="sortable" data-col="0">State / UT</th>'
            '<th class="sortable" data-col="1" data-type="num">Urban</th>'
            '<th class="sortable" data-col="2" data-type="num">Rural</th></tr>')
    return (f'<details data-view-id="by-state" data-view-label="By state" data-view-sub="{len(states)} states, {latest}">'
            f'<summary>Muslim by state, urban vs rural ({len(states)} states)</summary>'
            f'<table class="sortable-table"><thead>{head}</thead>'
            f'<tbody>{trs}</tbody></table>{_view_provenance(metric_id)}</details>')


def _nat_by_religion(metric_id: str) -> dict:
    """National {religion: value} for the LATEST year present (avoids multi-year collision)."""
    nat = [r for r in load_metric(metric_id) if r["geography_level"] == "national"]
    if not nat:
        return {}
    latest = max(int(r["year"]) for r in nat)
    return {r["religion"]: float(r["value"]) for r in nat if int(r["year"]) == latest}


def _nat_trend(metric_id: str):
    """Return (years_sorted, {religion:{year:value}}, has_break) for national rows."""
    nat = [r for r in load_metric(metric_id) if r["geography_level"] == "national"]
    years = sorted({int(r["year"]) for r in nat})
    series: dict = {}
    has_break = False
    for r in nat:
        series.setdefault(r["religion"], {})[int(r["year"])] = float(r["value"])
        if str(r.get("break_flag", "")).strip().lower() in ("true", "1", "yes"):
            has_break = True
    return years, series, has_break


def render_metric_card(m: dict):
    """Return (card_html, chart_js_or_None, views) for one live metric, where
    views is the list of drill-down view dicts ({id,label,sub}) in tab order."""
    mid = m["id"]
    disp = m["display"]["scorecard"]
    label = m.get("name", disp["label"])  # full metric name on the card (scorecard keeps the short label)
    unit = disp["unit_format"]
    hib = disp.get("higher_is_better", m.get("higher_is_better"))
    special = disp.get("special_render")
    src = SOURCE_LABEL.get(m.get("sources", {}).get("primary"), m.get("sources", {}).get("primary", ""))
    csv_href = f"canonical/{mid}.csv"
    cvid = "cc-" + mid
    suffix, dec = UNIT_JS.get(unit, ("", 1))

    if special == "time_series_latest":
        card_html, js = _card_timeseries(mid, label, unit, src, csv_href, cvid)
    elif special == "time_series_count":
        card_html, js = _card_ts_count(mid, label, src, csv_href, cvid)
    elif mid == "pop-share":
        card_html, js = _card_pop_share(mid, label, unit, src, csv_href, cvid)
    else:
        card_html, js = _card_comparison(mid, label, unit, hib, src, csv_href, cvid, suffix, dec)
    # Third element: this metric's drill-down views (id/label/sub), in tab order,
    # for the per-view stub + OG generators. Extracted from the rendered card so
    # it can never drift from what actually appears in the modal.
    return card_html, js, _extract_views(card_html)


def _work_status_order(lf: dict, wp: dict) -> list:
    """Communities present in BOTH the LFPR and WPR national snapshots, Muslim
    first, then peers by labour-force rate (desc), 'all' baseline last."""
    comms = [r for r in lf if r in wp and r != "all"]
    comms.sort(key=lambda r: (r != "muslim", -lf.get(r, 0.0)))
    if "all" in lf and "all" in wp:
        comms.append("all")
    return comms


def _work_status_table(lf: dict, wp: dict, comms: list) -> str:
    """Community | In labour force (LFPR) | Working (WPR), the accessible
    representation behind the composition strip (and the landing-page version)."""
    def lbl(r):
        return "All communities" if r == "all" else COMMUNITY_LABEL.get(r, r.capitalize())

    def cell(v):
        return f'<td data-sort="{v:.4f}">{fmt_num(v, "percent")}</td>'
    trs = "".join(
        f'<tr><td>{html.escape(lbl(r))}</td>{cell(lf[r])}{cell(wp[r])}</tr>' for r in comms)
    head = ('<tr><th class="sortable" data-col="0">Community</th>'
            '<th class="sortable" data-col="1" data-type="num">In labour force</th>'
            '<th class="sortable" data-col="2" data-type="num">Working</th></tr>')
    return f'<table class="sortable-table"><thead>{head}</thead><tbody>{trs}</tbody></table>'


def _work_status_bars(lf: dict, wp: dict, comms: list) -> str:
    """Decorative 0-100% composition strip per community over the 15+ population:
    solid = working (WPR), light cap = looking for work (LFPR-WPR), empty track =
    outside the labour force. Muslim maroon, 'All communities' the dark-grey
    reference (dashed), peers light grey. aria-hidden (the table is accessible)."""
    def lbl(r):
        return "All communities" if r == "all" else COMMUNITY_LABEL.get(r, r.capitalize())
    out = []
    for r in comms:
        is_all, subj = r == "all", r == "muslim"
        solid = "var(--muslim)" if subj else ("#5c6065" if is_all else "#6f7479")
        cap = "#cd9a9c" if subj else ("#b5b9bd" if is_all else "#c2c6ca")
        track = "#ece7e7" if subj else "#ededeb"
        wpr, lfpr = wp[r], lf[r]
        capw = max(round(lfpr - wpr, 1), 0.0)
        dash = "outline:1px dashed #a9adb1;outline-offset:1px;" if is_all else ""
        vcol = "var(--muslim)" if subj else "#4a4844"
        out.append(
            f'<div class="ws-row"><span class="lbl">{html.escape(lbl(r))}</span>'
            f'<span class="ws-track" style="background:{track};{dash}">'
            f'<span class="ws-work" style="width:{wpr}%;background:{solid}"></span>'
            f'<span class="ws-look" style="left:{wpr}%;width:{capw}%;background:{cap}"></span>'
            f'</span>'
            f'<span class="ws-val" style="color:{vcol}">{fmt_num(lfpr, "percent")}</span></div>')
    legend = ('<div class="ws-legend">'
              '<span class="k"><span class="ws-sw work"></span>working</span>'
              '<span class="k"><span class="ws-sw look"></span>looking for work</span>'
              '<span class="k"><span class="ws-sw out"></span>outside labour force</span></div>')
    return f'<div class="ws-chart" aria-hidden="true">{legend}{"".join(out)}</div>'


def _work_status_provenance() -> str:
    """Reproduce caption for the Working-vs-looking tab: it draws on TWO canonical
    files (LFPR + WPR from the same PLFS table), so both are linked."""
    docs = _source_documents("lfpr-15plus")
    src = " · ".join(
        f'<a href="{html.escape(u)}" target="_blank" rel="noopener">{html.escape(l)}</a>'
        for _, l, u in docs) or "see methodology"
    pill, how = _repro_tier_bits("lfpr-15plus")
    return (f'<p class="view-provenance">{pill}<b>Reproduce this view.</b> '
            f'{how + " " if how else ""}Source: {src}. '
            f'Values come from <a href="canonical/lfpr-15plus.csv" download>lfpr-15plus.csv</a> '
            f'(in labour force) and <a href="canonical/wpr-15plus.csv" download>wpr-15plus.csv</a> '
            f'(working); every row records its own source and method.</p>')


def _employment_combined_views() -> str:
    """lfpr-15plus's headline tab, MERGING labour-force participation (LFPR) with
    the worker population ratio (WPR, the decarded wpr-15plus). One "Working vs
    looking" tab: each community's share IN the labour force beside the share
    actually WORKING, the gap being unemployment. It is small and alike across
    communities, which reframes the Muslim shortfall as low labour-force entry
    (above all among women), not joblessness."""
    lf, wp = _nat_by_religion("lfpr-15plus"), _nat_by_religion("wpr-15plus")
    if not lf or not wp:
        return ""
    comms = _work_status_order(lf, wp)
    if not comms:
        return ""
    year = _year_of("lfpr-15plus")
    mg = _round_str(lf.get("muslim", 0.0) - wp.get("muslim", 0.0), 1)
    note = (f'<p class="comp-note">The labour force is everyone working or looking for '
            f'work, so the two bars sit almost on top of each other. The gap between them '
            f'is unemployment: just {mg} points for Muslims, and small for every community. '
            f'Muslims rank last on participation not because they cannot find work, but '
            f'because fewer enter the labour force at all, above all Muslim women '
            f'(the By sex tab).</p>')
    return (f'<details data-view-id="work-status" data-view-label="Working vs looking" '
            f'data-view-sub="{year}">'
            f'<summary>Working vs looking for work ({year})</summary>'
            f'{note}{_work_status_bars(lf, wp, comms)}{_work_status_table(lf, wp, comms)}'
            f'{_work_status_provenance()}</details>')


# ---------------------------------------------------------------------------
# Folded companion cards (Commit FE, homepage simplification): a companion
# metric that shares its host card's primary source and underlying story is
# decarded (include: false in metrics.yaml) and re-rendered as ONE modal tab
# of the host, the same move that earlier folded wpr-15plus into lfpr and the
# district-concentration card into pop-share. The companion keeps its
# canonical CSV, which the tab reads. view id -> companion metric id; also
# consumed by the per-view OG generator and the landing-page breakdowns.
# ---------------------------------------------------------------------------
FOLDED_VIEW_METRIC = {
    "top-fifth": "top-quintile-share",               # tab of mpce
    "earnings": "salaried-earnings",                 # tab of salaried-share
    "public-sector": "govt-salaried-share",          # tab of salaried-share
    "credit-sources": "institutional-credit-share",  # tab of household-net-worth
    "electricity": "household-electricity",          # tab of pucca-house
    "undertrials": "undertrial-rate-per-100k",       # tab of prison-rate-per-100k
    # assemblies is the one entry whose host IS the metric itself: mla-share
    # was re-carded in Commit FJ (Lok Sabha and assemblies are separate
    # stories), and its per-assembly table rides as its own tab, still driven
    # by this registry for the per-view OG nugget + landing breakdown.
    "assemblies": "mla-share",
}

# Snapshot host card -> the folded view that leads its tab bar. (mpce,
# salaried-share and household-net-worth are trend cards and ls-share is a
# special_render card, so they wire their folds in their own branches.)
_SNAPSHOT_HOST_FOLDS = {
    "pucca-house": "electricity",
    "prison-rate-per-100k": "undertrials",
}


def _folded_by_residence(fmid: str) -> dict:
    """{religion: {residence: value}} at the companion metric's latest national
    year (both-sexes rows; all/urban/rural residence where the source has them)."""
    from collections import defaultdict
    rows = [r for r in load_metric(fmid, residence=None)
            if r["geography_level"] == "national" and r["sex"] == "all"]
    if not rows:
        return {}
    latest = max(int(r["year"]) for r in rows)
    by_rel: dict[str, dict[str, float]] = defaultdict(dict)
    for r in rows:
        if int(r["year"]) == latest:
            by_rel[r["religion"]][r["residence"]] = float(r["value"])
    return by_rel


def _folded_table(fmid: str, unit: str, value_head: str) -> str:
    """Community | Overall | Urban | Rural sortable table for a folded tab
    (the Urban/Rural columns appear only when the companion carries residence
    rows). Muslim first, 'All communities' last, peers by overall value."""
    by_rel = _folded_by_residence(fmid)
    comms = [rel for rel in by_rel if "all" in by_rel[rel]]
    if not comms:
        return ""
    has_res = any("urban" in by_rel[rel] and "rural" in by_rel[rel] for rel in comms)
    comms.sort(key=lambda rel: (rel != "muslim", rel == "all", -by_rel[rel]["all"]))

    def cell(rel: str, res: str) -> str:
        v = by_rel[rel].get(res)
        if v is None:
            return '<td data-sort="-1">n/a</td>'
        return f'<td data-sort="{v:.4f}">{fmt_num(v, unit)}</td>'

    cols = [("Overall" if has_res else value_head, "all")]
    if has_res:
        cols += [("Urban", "urban"), ("Rural", "rural")]
    head = ('<tr><th class="sortable" data-col="0">Community</th>'
            + "".join(f'<th class="sortable" data-col="{i + 1}" data-type="num">{html.escape(h)}</th>'
                      for i, (h, _) in enumerate(cols)) + "</tr>")
    trs = "".join(
        f'<tr><td>{html.escape(_community_label(rel))}</td>'
        + "".join(cell(rel, res) for _, res in cols) + "</tr>"
        for rel in comms)
    return f'<table class="sortable-table"><thead>{head}</thead><tbody>{trs}</tbody></table>'


def _folded_snapshot_chart(fmid: str, unit: str, hib, canvas_id: str):
    """The companion card's old face chart, now inside its host tab: community
    hbar (colour contract: Muslim maroon, peers grey) with the all-India
    dashed reference. Returns (chart_html, js)."""
    by_rel = _folded_by_residence(fmid)
    nat = {rel: rv["all"] for rel, rv in by_rel.items() if "all" in rv}
    named = [c for c in NAMED_COMMUNITIES if c in nat]
    if not named:
        return "", None
    pairs = [(COMMUNITY_LABEL[c], nat[c], c == "muslim") for c in named]
    pairs.sort(key=lambda b: b[1], reverse=bool(hib))
    labels = [p[0] for p in pairs]
    values = [_round_dp(p[1], _disp_dp(unit)) for p in pairs]
    colors = ["#7b1d22" if p[2] else "#D8DEE2" for p in pairs]
    suffix, dec = UNIT_JS.get(unit, ("", 1))
    all_v = nat.get("all", by_rel.get("all", {}).get("all"))
    h = len(pairs) * 28 + 28
    chart_html = (f'<div class="card-chartwrap" style="height:{h}px"><canvas id="{canvas_id}" role="img" '
                  f'aria-label="Visualisation of this view; numerical values are listed in the table below."></canvas></div>')
    ref = json.dumps(_round_dp(all_v, _disp_dp(unit))) if all_v is not None else "null"
    ref_label = f"All communities ({fmt_num(all_v, unit)})" if all_v is not None else ""
    js = (f'hbar("{canvas_id}", {json.dumps(labels)}, {json.dumps(values)}, {json.dumps(colors)}, '
          f'{json.dumps(suffix)}, {dec}, {ref}, {json.dumps(ref_label)}, false);')
    return chart_html, js


def _note_top_fifth() -> str:
    by = _folded_by_residence("top-quintile-share")
    mo = by.get("muslim", {}).get("all")
    mu, hu = by.get("muslim", {}).get("urban"), by.get("hindu", {}).get("urban")
    return (f"Of each community's population, the share living in households in the top 20% of "
            f"spending nationally. An even spread would put every community at 20.0%; only "
            f"{_round_str(mo, 1)}% of Muslims reach the top fifth, and the squeeze is urban: "
            f"{_round_str(mu, 1)}% of urban Muslims make the national top fifth against "
            f"{_round_str(hu, 1)}% of urban Hindus. Muslims sit at par in the poorest fifth, so "
            f"the distribution is compressed below the top, not crowded at the bottom.")


def _note_credit_sources() -> str:
    by = _folded_by_residence("institutional-credit-share")
    mu, hu = by.get("muslim", {}).get("urban"), by.get("hindu", {}).get("urban")
    return (f"Of the money indebted households owe, the share borrowed from institutional lenders "
            f"(banks, co-operatives, government and related agencies) rather than moneylenders, "
            f"shopkeepers or relatives. Informal credit is costlier and unprotected. As Indian "
            f"borrowing formalised between 2012 and 2018 the Muslim share stood still (68.3% to "
            f"68.7%) while the Hindu share rose (72.4% to 77.1%), and the urban gap widened: "
            f"{_round_str(mu, 1)}% of urban Muslim debt is institutional against "
            f"{_round_str(hu, 1)}% for urban Hindus. Muslims also borrow the least overall: 26.8% "
            f"of Muslim households were indebted against 31.4% of Hindu households in 2018.")


def _note_electricity() -> str:
    by = _folded_by_residence("household-electricity")
    m = by.get("muslim", {}).get("all")
    h_ = by.get("hindu", {}).get("all")
    a = by.get("all", {}).get("all")
    return (f"Share of households with electricity for domestic use, from the same NSS 76th round "
            f"survey as the pucca-housing chart. Near-universal by 2018 and close to parity: "
            f"Muslim households at {_round_str(m, 1)}% against Hindu {_round_str(h_, 1)}% and "
            f"all-India {_round_str(a, 1)}%, the small Muslim edge riding on the community's "
            f"higher urban share.")


def _note_undertrials() -> str:
    ut = _nat_by_religion("undertrial-rate-per-100k")
    pr = _nat_by_religion("prison-rate-per-100k")
    return (f"Undertrial prisoners are in jail awaiting trial, not convicted of anything. For "
            f"every 100,000 Muslims, {_round_str(ut['muslim'], 1)} were undertrials in 2022, "
            f"against {_round_str(ut['hindu'], 1)} per 100,000 Hindus and {_round_str(ut['all'], 1)} "
            f"all-India. Relative to the all-India rate the Muslim over-representation is sharper "
            f"among undertrials than among prisoners overall "
            f"({_round_str(ut['muslim'] / ut['all'], 1)}x vs {_round_str(pr['muslim'] / pr['all'], 1)}x), "
            f"so the disproportion is largest before any conviction. Same Maharashtra "
            f"religion-reporting caveat as the incarceration chart.")


def _note_public_sector():
    """salaried-share's "Public vs private" tab note: the government slice of
    salaried work by community, and what it means for the host card."""
    g = _nat_by_religion("govt-salaried-share")
    sal = _nat_by_religion("salaried-share")
    m, h, a = g.get("muslim"), g.get("hindu"), g.get("all")
    ms = sal.get("muslim")
    return (
        "Of all workers, the share holding a regular GOVERNMENT salaried job "
        "(government, local bodies and public-sector undertakings), computed from "
        f"PLFS 2023-24 microdata. About {_round_str(m, 1)}% of Muslim workers hold "
        f"a public-sector job, against {_round_str(h, 1)}% of Hindus and "
        f"{_round_str(a, 1)}% nationally, the lowest of any major community. Set "
        f"against the host card: of the {_round_str(ms, 0)}% of Muslim workers who "
        "are salaried, only about a sixth are in the secure public sector, so most "
        "of the Muslim salaried shortfall sits in government jobs, a long-standing "
        "Sachar Committee finding. Private salaried work is the rest.")


# vid -> (companion metric id, tab label, unit_format, higher_is_better,
#         single-column header when the source has no urban/rural split, note builder)
_FOLDED_SNAPSHOTS = {
    "public-sector": ("govt-salaried-share", "Public vs private", "percent", True,
                      "In govt jobs", _note_public_sector),
    "top-fifth": ("top-quintile-share", "Top spending fifth", "percent", True,
                  "In top fifth", _note_top_fifth),
    "credit-sources": ("institutional-credit-share", "Borrowing sources", "percent", True,
                       "Institutional share", _note_credit_sources),
    "electricity": ("household-electricity", "Electricity", "percent", True,
                    "Electrified", _note_electricity),
    "undertrials": ("undertrial-rate-per-100k", "Undertrials", "rate_per_100k", False,
                    "Per 100,000", _note_undertrials),
}


def _assemblies_view() -> str:
    """mla-share's "By assembly" tab: every covered assembly at its most
    recent election, highest Muslim MLA share first, the seat fraction parsed
    from each row's denominator record. The card face is the per-state bar
    chart (shares only); this table adds the election year and the N-of-M
    seat count."""
    rows = [r for r in load_metric("mla-share") if r["geography_level"] == "state"]
    if not rows:
        return ""
    latest: dict[str, dict] = {}
    for r in rows:
        g = r["geography_code"]
        if g not in latest or int(r["year"]) > int(latest[g]["year"]):
            latest[g] = r
    pop = _state_pop_share_2011()
    recs = []
    for g, r in latest.items():
        m = re.search(r"\((\d+)/(\d+)", r.get("denominator") or "")
        seats = f"{int(m.group(1))} of {int(m.group(2))}" if m else ""
        recs.append((state_label(g), int(r["year"]), seats, float(r["value"]),
                     pop.get(g), g))
    recs.sort(key=lambda t: -t[3])
    n_zero = sum(1 for t in recs if t[3] == 0)
    agg = _nat_by_religion("mla-share").get("muslim")
    note = (f"Muslims hold about {_round_str(agg, 0)}% of seats across the {len(recs)} state and "
            f"UT assemblies covered, each at its most recent election, against a "
            f"{_round_str(MUSLIM_POP_SHARE, 1)}% share of the population. {recs[0][0]} leads at "
            f"{_round_str(recs[0][3], 1)}%; {n_zero} assemblies have no Muslim MLA at all. "
            f"Each row pairs the maroon seat-share bar with a grey bar for the "
            f"state's Muslim population share (Census 2011; the J&K figure includes "
            f"pre-2019 Ladakh, and Telangana's aggregates the ten undivided-AP "
            f"districts that formed the state in 2014).")
    fmax = max(max(t[3] for t in recs),
               max((t[4] for t in recs if t[4] is not None), default=0)) or 1.0
    trs = []
    for name, yr, seats, val, pshare, gcode in recs:
        # Same left-anchored bar-with-value grammar as the by-state tables,
        # doubled: seat-share bar over a grey population bar on one scale,
        # so representation reads against presence in every row. Seat share
        # sits beside the MLA count it restates as a % (user call, GB).
        w = round(val / fmax * 100, 1)
        pop_cell = f"{_round_str(pshare, 1)}%" if pshare is not None else "n/a"
        pop_bar = (f'<span class="tbar-pop" style="width:{round(pshare / fmax * 100, 1)}%"></span>'
                   if pshare is not None else "")
        trs.append(f'<tr><td>{_state_link(gcode)}</td>'
                   f'<td data-sort="{yr}">{yr}</td>'
                   f'<td>{html.escape(seats)}</td>'
                   f'<td class="tbar-cell" data-sort="{val:.4f}">'
                   f'<span class="tbar-duo"><span class="tbar-rep" style="width:{w}%"></span>{pop_bar}</span>'
                   f'<span class="tbar-val">{_round_str(val, 1)}%</span></td>'
                   f'<td data-sort="{-1 if pshare is None else pshare:.4f}">{pop_cell}</td></tr>')
    head = ('<tr><th class="sortable" data-col="0">Assembly</th>'
            '<th class="sortable" data-col="1" data-type="num">Election</th>'
            '<th>Muslim MLAs</th>'
            '<th class="sortable tbar-head" data-col="3" data-type="num">Seat share</th>'
            '<th class="sortable" data-col="4" data-type="num">Population share</th></tr>')
    return (f'<details data-view-id="assemblies" data-view-label="By assembly" '
            f'data-view-sub="{len(recs)} assemblies">'
            f'<summary>Muslim share by assembly ({len(recs)} assemblies)</summary>'
            f'<p class="comp-note">{html.escape(note)}</p>'
            f'<div class="scroll-table"><table class="sortable-table"><thead>{head}</thead>'
            f'<tbody>{"".join(trs)}</tbody></table></div>{_view_provenance("mla-share")}</details>')


def _earnings_view(canvas_id: str | None = None):
    """salaried-share's "What it pays" tab, folding in the decarded
    salaried-earnings metric: the seven-round nominal-pay trend by community
    (the companion card's old face chart) over a latest-round community table.
    Muslims are both less likely to hold a regular salaried job (the host
    card) and paid less in it (this tab). Returns (details_html, js)."""
    fmid, unit = "salaried-earnings", "inr_per_month"
    years, series, has_break = _nat_trend(fmid)
    if len(years) < 2:
        return "", None
    latest = years[-1]
    m_last = series.get("muslim", {}).get(latest)
    all_last = series.get("all", {}).get(latest)
    if m_last is None or all_last is None:
        return "", None
    pct = (1 - m_last / all_last) * 100
    note = (f"Average monthly pay in regular salaried jobs (gross, preceding month, age 15+). "
            f"Muslim salaried workers earned {fmt_num(m_last, unit)} a month in {latest} against "
            f"the all-India {fmt_num(all_last, unit)}, about {_round_str(pct, 0)}% less, and the "
            f"gap has stayed at 16-23% in every round since 2017-18. Rupees are nominal, so the "
            f"rising lines mostly track inflation; the gap between the lines is the comparable "
            f"story.")
    chart_html, js = "", None
    if canvas_id:
        named = ("muslim", "hindu", "christian", "sikh", "other_minority", "buddhist", "jain", "other")
        series_map = {rel: [(_round_dp(v, _disp_dp(unit)) if (v := series.get(rel, {}).get(y)) is not None else None)
                            for y in years]
                      for rel in named if rel in series}
        all_series, all_line_label, _pill = _comparison_series(series, years)
        all_arg = ({"values": [(_round_dp(v, _disp_dp(unit)) if v is not None else None) for v in all_series],
                    "label": all_line_label} if all_series else None)
        suffix, dec = UNIT_JS.get(unit, ("", 0))
        chart_html = (f'<div class="card-chartwrap" style="height:200px"><canvas id="{canvas_id}" role="img" '
                      f'aria-label="Monthly salaried earnings by community over PLFS rounds; latest values are listed in the table below."></canvas></div>')
        js = (f'trendChart("{canvas_id}", {json.dumps(years)}, {json.dumps(series_map)}, '
              f'{json.dumps(all_arg)}, {json.dumps(suffix)}, {dec}, {json.dumps(bool(has_break))});')
    return (f'<details data-view-id="earnings" data-view-label="What it pays" '
            f'data-view-sub="{years[0]}-{years[-1]}">'
            f'<summary>Monthly pay in salaried jobs ({years[0]}-{years[-1]})</summary>'
            f'<p class="comp-note">{html.escape(note)}</p>'
            f'{chart_html}{_folded_table(fmid, unit, "Monthly pay")}'
            f'{_view_provenance(fmid)}</details>'), js


def _folded_view(vid: str, canvas_id: str | None = None):
    """One decarded companion metric rendered as a modal-tab <details> block
    for its host card. canvas_id=None omits the chart (the landing pages'
    static, chart-free form). Returns (details_html, chart_js_or_None)."""
    if vid == "assemblies":
        return _assemblies_view(), None
    if vid == "earnings":
        return _earnings_view(canvas_id)
    fmid, label, unit, hib, value_head, note_fn = _FOLDED_SNAPSHOTS[vid]
    table = _folded_table(fmid, unit, value_head)
    if not table:
        return "", None
    chart_html, js = "", None
    if canvas_id:
        chart_html, js = _folded_snapshot_chart(fmid, unit, hib, canvas_id)
    year = _year_of(fmid)
    return (f'<details data-view-id="{vid}" data-view-label="{html.escape(label)}" '
            f'data-view-sub="{year}">'
            f'<summary>{html.escape(label)} ({year})</summary>'
            f'<p class="comp-note">{html.escape(note_fn())}</p>'
            f'{chart_html}{table}{_view_provenance(fmid)}</details>'), js


def _card_comparison(mid, label, unit, hib, src, csv_href, cvid, suffix, dec):
    nat = _nat_by_religion(mid)
    muslim, hindu, all_v = nat.get("muslim"), nat.get("hindu"), nat.get("all")
    headline = fmt_num(muslim, unit) if muslim is not None else "n/a"
    polarity = "higher is better" if hib is True else ("lower is better" if hib is False else "")

    named = [c for c in NAMED_COMMUNITIES if c in nat]
    rank = n = 0
    if len(named) >= 4 and hib is not None:
        rank, n, tier, _ = community_rank(nat, bool(hib))
    elif hindu is not None:
        tier = {"good": "good", "bad": "bad", "neutral": "mid"}[_verdict(muslim - hindu, hib)]
    else:
        tier = "mid"

    years, series, has_break = _nat_trend(mid)
    # Compute the chart's comparison line once and reuse its latest-year
    # value for the comparison pill so the pill number matches the dashed
    # line on the chart. When source "all" is sparse, both fall back to
    # the per-year median across communities (and the pill label changes
    # to "vs community median" to stay honest about what's being compared).
    if years:
        all_series, all_line_label, all_pill_label = _comparison_series(series, years)
    else:
        all_series, all_line_label, all_pill_label = None, None, "vs all communities"
    if all_series:
        latest = next((v for v in reversed(all_series) if v is not None), None)
        if latest is not None:
            all_v = latest

    # Comparison block: default to "vs all-India" (or "vs community median"
    # when source all-India is sparse). Render "vs Hindu" alongside (marked
    # data-comp-type="vs-hindu") so a page-level toggle can swap the visible
    # pill when a viewer wants the inter-community read. One headline number
    # per pill: the label names the comparator, the value line carries the
    # gap, and the comparator's own figure rides the small verdict line so
    # the reader still never has to do mental math (FS; it used to sit in
    # the label, where two numbers competed).
    comps = ""
    if all_v is not None and muslim is not None:
        gap = muslim - all_v
        cls = _verdict(gap, hib)
        base_label = all_pill_label or "vs all communities"
        comps += _comp(base_label, _gap_str(gap, unit),
                       f"{_verdict_word(cls, gap)} · {fmt_num(all_v, unit)}", cls,
                       comp_type="vs-all", fallback=(hindu is None))
    other_min = nat.get("other_minority")
    if other_min is not None and muslim is not None:
        gap = muslim - other_min
        cls = _verdict(gap, hib)
        comps += _comp("vs other minorities", _gap_str(gap, unit),
                       f"{_verdict_word(cls, gap)} · {fmt_num(other_min, unit)}", cls,
                       comp_type="vs-other-min")
    if hindu is not None:
        gap = muslim - hindu
        cls = _verdict(gap, hib)
        comps += _comp("vs Hindu", _gap_str(gap, unit),
                       f"{_verdict_word(cls, gap)} · {fmt_num(hindu, unit)}", cls,
                       comp_type="vs-hindu")
    if rank:
        comps += _comp("among communities", f"{_ordinal(rank)} of {n}", _tier_word(tier), tier)
    # 2+ rounds: multi-line time-series chart (a 2-point line still shows
    # direction and the community gap at both ends, which a snapshot hides).
    # 1 round / no time dim: latest-year community snapshot.
    fold_js: list = []
    if len(years) >= 2:
        # TIME SERIES card: every named community over rounds, Muslim highlighted,
        # All-India dashed baseline; latest-year community ranking shown via the
        # end-of-line labels on the chart itself (no redundant details table).
        # other_minority included: AISHE's grouped category is ger-higher-ed's
        # only peer series (it vanished from the chart when FD made ger a
        # trend card and this tuple lacked it).
        named = ("muslim", "hindu", "christian", "sikh", "other_minority", "buddhist", "jain", "other")
        series_map = {rel: [(_round_dp(v, _disp_dp(unit)) if (v := series.get(rel, {}).get(y)) is not None else None)
                            for y in years]
                      for rel in named if rel in series}
        # all_series was computed at the top of the function so the comp pill
        # and the chart's dashed line share the same comparator (source "all"
        # when populated; median across communities otherwise). Pass it as an
        # object so the chart's end-of-line label matches the pill label.
        chart_html = f'<div class="card-chartwrap" style="height:200px"><canvas id="{cvid}" role="img" aria-label="Visualisation of this metric; numerical values are listed in the card above."></canvas></div>'
        all_arg = ({"values": [(_round_dp(v, _disp_dp(unit)) if v is not None else None) for v in all_series],
                    "label": all_line_label} if all_series else None)
        js = (f'trendChart("{cvid}", {json.dumps(years)}, {json.dumps(series_map)}, '
              f'{json.dumps(all_arg)}, {json.dumps(suffix)}, {dec}, {json.dumps(bool(has_break))});')
        # State + sex drill-downs become modal tabs (see _card_shell / modalSetup);
        # each returns "" for metrics that lack that breakdown, so the metric
        # simply gets fewer tabs.
        details = _state_details(mid, unit) + _sex_details(mid, unit)
        # Folded companion tabs lead the tab order (the absorbed card's story),
        # then the host's own drill-downs (Commit FE).
        if mid == "mpce":
            fold, fjs = _folded_view("top-fifth", cvid + "-top-fifth")
            details, fold_js = fold + details, [fjs]
        elif mid == "salaried-share":
            f_ps, j_ps = _folded_view("public-sector", cvid + "-public-sector")
            f_pay, j_pay = _folded_view("earnings", cvid + "-earnings")
            details, fold_js = f_ps + f_pay + details, [j_ps, j_pay]
        elif mid == "household-net-worth":
            # The "Borrowing sources" fold moved here from the snapshot
            # branch when AIDIS 2019's TXT mirror gave net worth its second
            # round (the lfpr lesson: a fold left in the other branch
            # silently drops its tab while the stub + OG keep shipping).
            fold, fjs = _folded_view("credit-sources", cvid + "-credit-sources")
            details, fold_js = fold + details, [fjs]
        elif mid == "lfpr-15plus":
            # The "Working vs looking" fold (Commit ET) must ride the TREND
            # branch: when EW turned lfpr into a 7-round trend card, the
            # snapshot-era wiring stopped running and the tab silently
            # vanished while its share stub + OG image kept shipping
            # (restored in Commit FF; audit_consistency Check C now guards
            # the tab <-> share-link bijection).
            details = _employment_combined_views() + details
    else:
        # SNAPSHOT card (single round / no time dimension): latest-year
        # community bars with the All-India dashed baseline.
        pairs = [(COMMUNITY_LABEL[c], nat[c], c == "muslim") for c in named]
        if hib is not None:
            pairs.sort(key=lambda b: b[1], reverse=bool(hib))
        labels = [p[0] for p in pairs]
        values = [_round_dp(p[1], _disp_dp(unit)) for p in pairs]
        # Colour contract: the Muslim bar is ALWAYS the brand maroon (its series
        # identity); every other community is the muted grey. Whether Muslim sits
        # well or badly is carried by the verdict + tier TEXT (green/red), never by
        # recolouring the bar.
        colors = ["#7b1d22" if p[2] else "#D8DEE2" for p in pairs]
        # "All communities" is ALWAYS the dashed reference line, never a peer bar,
        # so the baseline reads identically on every card: the full community
        # ranking where the source has one, or a lone Muslim bar against the dashed
        # line where it does not (mpce / GER carry Muslim + All-India only). Skip
        # only when there is nothing to anchor against.
        if not pairs or (len(pairs) == 1 and all_v is None):
            chart_html = ""
            js = None
        else:
            h = len(pairs) * 28 + 28
            chart_html = f'<div class="card-chartwrap" style="height:{h}px"><canvas id="{cvid}" role="img" aria-label="Visualisation of this metric; numerical values are listed in the card above."></canvas></div>'
            ref = json.dumps(_round_dp(all_v, _disp_dp(unit))) if all_v is not None else "null"
            ref_label = f"All communities ({fmt_num(all_v, unit)})" if all_v is not None else ""
            # A lone Muslim bar needs a zero anchor so its length stays honest and
            # the dashed line fits (the 2-bar-magnitude exception); a full ranking
            # keeps the house no-zero baseline so community gaps stay visible.
            begin_zero = "true" if len(pairs) == 1 else "false"
            js = (f'hbar("{cvid}", {json.dumps(labels)}, {json.dumps(values)}, {json.dumps(colors)}, '
                  f'{json.dumps(suffix)}, {dec}, {ref}, {json.dumps(ref_label)}, {begin_zero});')
        if mid == "ger-higher-ed":
            # NSS household-survey snapshot: a By-sex drill-down only. No by-state
            # (per-state-per-religion samples are too thin to stand behind) and no
            # student-count fold (the AISHE count was the same administrative
            # undercount we removed).
            details = _sex_details(mid, unit)
        elif mid in _SNAPSHOT_HOST_FOLDS:
            # Snapshot hosts lead with their folded companion card's tab
            # (Commit FE), then keep their own drill-downs.
            vid = _SNAPSHOT_HOST_FOLDS[mid]
            fold, fjs = _folded_view(vid, f"{cvid}-{vid}")
            fold_js = [fjs]
            details = fold + _state_details(mid, unit) + _sex_details(mid, unit)
        else:
            details = _state_details(mid, unit) + _sex_details(mid, unit)

    details += _state_residence_details(mid, unit) + _residence_details(mid, unit)
    extra = [j for j in fold_js if j]
    if extra:
        js = "\n".join(([js] if js else []) + extra)
    return _card_shell(mid, label, headline, CAPTION.get(mid, ""), _year_of(mid), polarity,
                       chart_html, comps, src, csv_href, details), js


def _card_pop_share(mid, label, unit, src, csv_href, cvid):
    """pop-share, the one Muslim-only card (no community comparator on the
    hero). Until Commit EQ this builder also rendered muslim-higher-ed-
    enrolment; that branch went dead when the count metric folded into
    ger-higher-ed's tabs and was removed in the Commit FK rot clean."""
    nat = _nat_by_religion(mid)
    muslim = nat.get("muslim")
    headline = fmt_num(muslim, unit) if muslim is not None else "n/a"
    download = _district_download_link(mid)
    # Decadal multi-community trend (1961->2011). Hindu (~80%) dominates if
    # plotted on the same axis as Muslim + minor religions, so the chart's
    # y-axis hugs the 0-15% band where the Muslim story is legible; Hindu's
    # trajectory is summarised in the note (it moved 83.45 -> 79.80 over 50
    # years, a flat-looking 3.65pp drift at this resolution).
    years, series, _ = _nat_trend(mid)
    main_named = ("muslim", "christian", "sikh", "buddhist", "jain")
    series_map = {rel: [(_round_dp(v, _disp_dp(unit)) if (v := series.get(rel, {}).get(y)) is not None else None)
                        for y in years]
                  for rel in main_named if rel in series}
    hindu_first = series.get("hindu", {}).get(years[0]) if years else None
    hindu_last = series.get("hindu", {}).get(years[-1]) if years else None
    chart_html = f'<div class="card-chartwrap" style="height:200px"><canvas id="{cvid}" role="img" aria-label="Visualisation of this metric; numerical values are listed in the card above."></canvas></div>'
    # No All-India series (shares already sum to ~100%).
    js = (f'trendChart("{cvid}", {json.dumps(years)}, {json.dumps(series_map)}, '
          f'null, "%", {_disp_dp(unit)}, false);')
    # The provenance caveats (RGI volumes; 1981 excludes Assam, 1991 excludes
    # Jammu & Kashmir) live in the modal's "About this measurement" methodology,
    # so the card face keeps just the one-line reason Hindu is off the chart.
    note = (f"Hindu's share drifted from {_round_str(hindu_first, 1)}% in 1961 to "
            f"{_round_str(hindu_last, 1)}% in 2011, omitted from the chart so the "
            f"Muslim and minor-community trends are legible.")
    # "By district" tab: the geographic-concentration story, merged in from
    # the former district-concentration card (Commit DV). Its cumulative
    # curve is a 2nd modal chart; the all-640-districts CSV download lives in
    # this tab too. _concentration_view reads the concentration canonical.
    conc_view, curve_js = _concentration_view(cvid + "-district", download)
    if curve_js:
        js = js + "\n" + curve_js
    download = ""  # moved into the by-district tab
    comps = f'<div class="comp-note">{html.escape(note)}</div>'
    # Drill-downs become modal tabs (see _card_shell): state data, the
    # by-district concentration view, and the urban/rural split (pop-share
    # carries residence rows; _sex_details returns "" here).
    age_view, age_js = _age_details(unit, cvid + "-age")
    if age_js:
        js = js + "\n" + age_js
    growth_view, growth_js = _growth_details(unit, cvid + "-growth")
    if growth_js:
        js = js + "\n" + growth_js
    details = (_state_details(mid, unit) + _sex_details(mid, unit) + conc_view
               + _residence_details(mid, unit) + age_view + growth_view)
    return _card_shell(mid, label, headline, CAPTION.get(mid, ""), _year_of(mid), "",
                       chart_html, comps, src, csv_href, details, download_html=download), js


def _card_timeseries(mid, label, unit, src, csv_href, cvid):
    rows = sorted([r for r in load_metric(mid) if r["geography_level"] == "national"],
                  key=lambda r: int(r["year"]))
    latest = rows[-1] if rows else None
    val = float(latest["value"]) if latest else None
    headline = fmt_num(val, unit) if val is not None else "n/a"
    seats = _ls_seats() if mid == "ls-share" else []
    chart_html, js = "", None
    if len(seats) >= 2:
        # The Lok Sabha card speaks absolute MPs (user call, Commit FW):
        # hero, chart and pills all in seats; the parity pill converts the
        # 14.2% population share into the seat count it would mean in the
        # current house. The % series stays in canonical and the landing.
        mps, total = seats[-1][1], seats[-1][2]
        headline = str(mps)
        parity = round(MUSLIM_POP_SHARE / 100 * total)
        gap = mps - parity
        comps = _comp("vs population", f"{gap:+d} seats",
                      f"parity at 14.2% would be {parity}",
                      "bad" if gap < 0 else "good")
        labels = [s[0] for s in seats]
        values = [s[1] for s in seats]
        chart_html = f'<div class="card-chartwrap" style="height:150px"><canvas id="{cvid}" role="img" aria-label="Visualisation of this metric; numerical values are listed in the card above."></canvas></div>'
        js = f'lineChart("{cvid}", {json.dumps(labels)}, {json.dumps(values)}, "#7b1d22", "", 0);'
        comps += _comp("trend", f"{labels[0]}-{labels[-1]}",
                       f"{values[0]} → {values[-1]} MPs", "neutral")
        return _card_shell(mid, label, headline, CAPTION.get(mid, ""), latest["year"] if latest else "",
                           "", chart_html, comps, src, csv_href, ""), js
    gap = (val - MUSLIM_POP_SHARE) if val is not None else 0
    comps = _comp("vs population", f"{'+' if gap >= 0 else ''}{_round_str(gap, 1)}pp", "vs 14.2% pop share", "bad" if gap < 0 else "good")
    if len(rows) >= 2:
        labels = [int(r["year"]) for r in rows]
        values = [_round_dp(float(r["value"]), _disp_dp(unit)) for r in rows]
        chart_html = f'<div class="card-chartwrap" style="height:150px"><canvas id="{cvid}" role="img" aria-label="Visualisation of this metric; numerical values are listed in the card above."></canvas></div>'
        js = f'lineChart("{cvid}", {json.dumps(labels)}, {json.dumps(values)}, "#7b1d22", "%", {_disp_dp(unit)});'
        comps += _comp("trend", f"{labels[0]}-{labels[-1]}", f"{_round_str(values[0], 1)}% → {_round_str(values[-1], 1)}%", "neutral")
    else:
        st = sorted([(state_label(r["geography_code"]), float(r["value"]), r["geography_code"])
                     for r in load_metric(mid) if r["geography_level"] == "state"],
                    key=lambda x: -x[1])
        if st:
            # Paired bars per state: seat share (maroon) against the state's
            # Census-2011 Muslim population share (grey), so representation
            # reads directly against presence (user call, Commits FW/FX).
            pop = _state_pop_share_2011()
            marks = [(round(pop[code], 1) if code in pop else None)
                     for _, _, code in st]
            inner_h = len(st) * 40 + 56
            max_h = 300
            inner = (f'<div class="card-chartwrap chartwrap-scrolled" style="height:{inner_h}px">'
                     f'<canvas id="{cvid}" role="img" aria-label="Visualisation of this metric; numerical values are listed in the card above."></canvas></div>')
            chart_html = (f'<div class="card-chartscroll" style="max-height:{max_h}px">{inner}</div>'
                          if inner_h > max_h else inner)
            js = (f'hbarPair("{cvid}", {json.dumps([s[0] for s in st])}, '
                  f'{json.dumps([_round_dp(s[1], _disp_dp(unit)) for s in st])}, '
                  f'{json.dumps(marks)}, "Share of assembly seats", '
                  f'"Share of population (Census 2011)", "%", 1);')
        comps += _comp("all states", headline, "aggregate across assemblies", "neutral")
    # When the card face IS the per-state bar chart (no national trend, e.g.
    # mla-share), a "By state" table just re-lists the same bars - skip it. Add it
    # only when the face is a national trend line and the states are additive.
    details = _state_details(mid, unit) if len(rows) >= 2 else ""
    if mid == "mla-share":
        # The per-assembly TABLE (election year + seat fraction + sortable
        # share bars) rides as a tab beside the bar-chart face, which carries
        # shares only. Commit FJ reverted the FE fold into ls-share (user
        # call): the Lok Sabha and state-assembly gaps are distinct stories,
        # so each keeps its own card.
        details = _folded_view("assemblies")[0] + details
    return _card_shell(mid, label, headline, CAPTION.get(mid, ""), latest["year"] if latest else "",
                       "", chart_html, comps, src, csv_href, details), js


def _card_ts_count(mid, label, src, csv_href, cvid):
    rows = sorted([r for r in load_metric(mid) if r["geography_level"] == "national"],
                  key=lambda r: int(r["year"]))
    latest = rows[-1] if rows else None
    val = int(float(latest["value"])) if latest else 0
    comps = ""
    chart_html, js = "", None
    if len(rows) >= 3:
        # 3+ years: a real trend shape worth charting.
        labels = [int(r["year"]) for r in rows]
        values = [int(float(r["value"])) for r in rows]
        chart_html = f'<div class="card-chartwrap" style="height:150px"><canvas id="{cvid}" role="img" aria-label="Visualisation of this metric; numerical values are listed in the card above."></canvas></div>'
        js = f'lineChart("{cvid}", {json.dumps(labels)}, {json.dumps(values)}, "#7b1d22", "", 0);'
        comps += _comp("trend", f"{labels[0]}-{labels[-1]}", f"{values[0]:,} → {val:,}", "neutral")
    elif len(rows) == 2:
        # Only two rounds: a 2-point line is just a sloped segment, so show the
        # two years as side-by-side bars instead, so the year-on-year jump
        # reads at a glance. Zero-based (beginAtZero=True) so bars are honest:
        # 668 vs 1,165 must look like "nearly double", not "triple". The latest
        # bar is the brand maroon (subject series); the rise/fall is shown in the
        # comp pill, not by recolouring the bar.
        first, last = int(float(rows[0]["value"])), val
        delta = last - first
        pct = (delta / first * 100) if first else 0
        arrow = "↑" if delta > 0 else ("↓" if delta < 0 else "→")
        cls = "bad" if delta > 0 else ("good" if delta < 0 else "mid")
        y0, y1 = str(rows[0]["year"]), str(latest["year"])
        chart_html = (f'<div class="card-chartwrap" style="height:104px"><canvas id="{cvid}" '
                      f'role="img" aria-label="Bar comparison of {y0} versus {y1}; values listed in the card above."></canvas></div>')
        js = (f'hbar("{cvid}", {json.dumps([y0, y1])}, {json.dumps([first, last])}, '
              f'{json.dumps(["#D8DEE2", "#7b1d22"])}, "", 0, null, "", true);')
        noun = CAPTION.get(mid, "events")
        comps += _comp(f"vs {y0}", f"{arrow} {abs(pct):.0f}%", f"{delta:+,} {noun}", cls)
    # State-level drill-down for count metrics (e.g. communal-incidents-govt):
    # State | <noun> count, highest first. Returns "" for national-only metrics.
    details = _state_details(mid, "count", value_label=CAPTION.get(mid, "count").capitalize())
    return _card_shell(mid, label, f"{val:,}", CAPTION.get(mid, "events"), latest["year"] if latest else "",
                       "lower is better", chart_html, comps, src, csv_href, details), js


def render_all_clusters():
    """Group live metrics into the SECTION_GROUPS display sections and render each
    as a card grid. Within a section, cards order by scorecard `order`.

    Returns (clusters_html, charts_js, view_map, section_nav_html) where
    view_map is {mid: [{id,label,sub}, ...]} for the per-view stub + OG
    generators.
    """
    from collections import defaultdict
    import yaml as _yaml
    with (REPO_ROOT / "manifest" / "metrics.yaml").open() as f:
        man = _yaml.safe_load(f)
    by_cluster: dict[str, list] = defaultdict(list)
    for m in man["metrics"]:
        disp = m.get("display", {}).get("scorecard")
        if not disp or disp.get("include", True) is False:
            continue
        by_cluster[m["cluster"]].append(m)

    grids, charts = [], []
    view_map: dict[str, list] = {}
    rendered_sections = []
    for name, cluster_ids in SECTION_GROUPS:
        ms = [m for cid in cluster_ids for m in by_cluster.get(cid, [])]
        if not ms:
            continue
        ms.sort(key=lambda m: m["display"]["scorecard"].get("order", 999))
        cards = []
        for m in ms:
            card_html, js, views = render_metric_card(m)
            cards.append(card_html)
            if js:
                charts.append(js)
            if views:
                view_map[m["id"]] = views
        intro = SECTION_INTROS.get(name, "")
        intro_html = (f'<p class="cluster-intro">{html.escape(intro)}</p>\n'
                      if intro else "")
        sec_id = "sec-" + re.sub(r"[^a-z]+", "-", name.lower()).strip("-")
        rendered_sections.append((sec_id, name))
        grids.append(f'<h2 class="cluster-header" id="{sec_id}">{html.escape(name)}</h2>\n'
                     f'{intro_html}'
                     f'<div class="cards">\n{"".join(cards)}\n</div>')
    # Jump chips for the rendered sections (short labels; the h2s carry the
    # full names). One slim nav for what is a ~15-screen scroll on mobile.
    chips = "".join(
        f'<a class="section-chip" href="#{sid}">{html.escape(SECTION_CHIP_LABEL.get(nm, nm))}</a>'
        for sid, nm in rendered_sections)
    section_nav = (f'<nav class="section-nav" aria-label="Jump to section">{chips}</nav>'
                   if len(rendered_sections) > 1 else "")
    return "\n\n".join(grids), "\n".join(charts), view_map, section_nav


if __name__ == "__main__":
    build()

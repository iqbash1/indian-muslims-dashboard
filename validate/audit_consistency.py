"""
Consistency audit — automates the doc-vs-data drift class we cleaned by hand in
Commits DF/DI (definitions saying "2020-2022" when the data was 2015-2023;
README saying "30 assemblies" when there were 31). Two checks:

  A. METRIC-COUNT CONSISTENCY (hard, blocks CI). Hardcoded counts in README.md
     ("N live indicators", "N canonical metrics", "N source-ids feed L3",
     "N primary sources" — whatever numbers the prose claims) must match the
     canonical truth — the number of carded metrics, canonical CSVs, and
     L3-feeding source-ids. Catches "added/removed a metric but the docs
     still say the old number".

  B. DEFINITION SPAN vs DATA (soft, advisory punch-list). For each carded metric,
     if its definition/methodology prose names any years, the canonical data must
     not extend beyond them. Fires only when the data is WIDER than every year the
     prose names (data runs later than the latest year mentioned, or earlier than
     the earliest) — the "data advanced, docs lagged" signal. Legitimate
     sub-period mentions (e.g. "the 1980-89 era") don't trip it, because the prose
     still also names the span's endpoints.

  C. SHARE-LINK BIJECTION (hard, blocks CI). Every modal tab must have a unique
     share link with OG, in BOTH directions: each rendered tab (a <details
     data-view-id> inside a card section of docs/index.html) must ship a per-view
     stub at docs/m/{mid}/{vid}/ whose og:image points at /og/{mid}-{vid}.png,
     with that PNG present (and each carded metric its landing page + base OG);
     conversely no stub directory or OG image may outlive its tab. Catches the
     EW regression class, where lfpr's "Working vs looking" tab silently vanished
     while its share stub + OG image kept shipping.

  D. SEO HEADS (hard, blocks CI). Homepage + every landing's <title> and meta
     description must honour the SEO convention (build.py _seo_head): no em/en
     dashes, landing titles <= 70 chars ending in a "(vintage)" paren,
     descriptions 90-160 chars, no duplicates, none empty. Reads the COMMITTED
     docs/, so a build.py title change without a local rebuild fails in CI.

Exit code is non-zero on Check A, C or D failures; Check B prints a review
list and never blocks (a value-judgement call, like check_refresh.py). Run:
    python validate/audit_consistency.py
"""
from __future__ import annotations

import csv
import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
CANON = REPO / "canonical"
METRICS = REPO / "manifest" / "metrics.yaml"
README = REPO / "README.md"
DOCS = REPO / "docs"
SITE = "https://muslimdata.in"

YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


def _carded(data: dict) -> list[dict]:
    return [
        m for m in data["metrics"]
        if (d := m.get("display", {}).get("scorecard")) and d.get("include", True) is not False
    ]


def _prose_years(text: str) -> set[int]:
    """All full years named in prose, expanding abbreviated survey ranges like
    "2019-21" (NFHS), "2023-24" (PLFS), "2004-05" (Sachar) to both endpoints so
    a midpoint-labelled data year inside the round doesn't look like drift."""
    years = {int(y) for y in YEAR_RE.findall(text)}
    for m in re.finditer(r"\b(19\d{2}|20\d{2})\s*[-/–]\s*(\d{2})\b", text):
        start, suf = int(m.group(1)), int(m.group(2))
        end = (start // 100) * 100 + suf
        if end < start:
            end += 100
        years.add(start)
        years.add(end)
    return years


def _canonical_years(mid: str) -> list[int]:
    p = CANON / f"{mid}.csv"
    if not p.exists():
        return []
    with p.open() as f:
        return sorted({
            int(r["year"]) for r in csv.DictReader(f)
            if str(r.get("year", "")).strip().isdigit()
        })


def check_counts(data: dict) -> list[str]:
    """Check A — hardcoded README counts vs canonical truth. Returns errors."""
    n_carded = len(_carded(data))
    n_canon = len(list(CANON.glob("*.csv")))
    feeding: set[str] = set()
    for p in CANON.glob("*.csv"):
        with p.open() as f:
            for row in csv.DictReader(f):
                if row.get("source_id"):
                    feeding.add(row["source_id"])
    n_sources = len(feeding)
    print(f"  truth: carded={n_carded}, canonical CSVs={n_canon}, L3-feeding sources={n_sources}")

    # Negative lookbehind keeps "L3 canonical metric" (the layer notation) from
    # matching as "3 canonical metrics".
    rules = [
        ("carded metrics", n_carded, [r"(?<![A-Za-z0-9])(\d+)\s+carded", r"(?<![A-Za-z0-9])(\d+)\s+live indicators?"]),
        ("canonical CSVs", n_canon, [r"(?<![A-Za-z0-9])(\d+)\s+canonical (?:metrics|CSVs)"]),
        ("L3-feeding sources", n_sources, [r"(?<![A-Za-z0-9])(\d+)\s+source-ids feed", r"(?<![A-Za-z0-9])(\d+)\s+primary sources"]),
    ]
    text = README.read_text() if README.exists() else ""
    errors: list[str] = []
    for label, val, patterns in rules:
        for pat in patterns:
            for m in re.finditer(pat, text):
                got = int(m.group(1))
                if got != val:
                    errors.append(f"README says \"{m.group(0)}\" but actual {label} = {val}")
    return errors


def check_spans(data: dict) -> list[str]:
    """Check B — prose year coverage vs canonical span. Returns advisory warns."""
    warns: list[str] = []
    for m in _carded(data):
        mid = m["id"]
        years = _canonical_years(mid)
        if not years:
            continue
        dmin, dmax = years[0], years[-1]
        prose = (m.get("definition") or "") + " " + (m.get("methodology_notes") or "")
        pyears = _prose_years(prose)
        if not pyears:
            continue
        if dmax > max(pyears):
            warns.append(f"{mid}: data runs to {dmax} but prose's latest year is {max(pyears)} (docs may lag)")
        if dmin < min(pyears):
            warns.append(f"{mid}: data starts {dmin} but prose's earliest year is {min(pyears)} (prose understates history)")
    return warns


def check_share_links() -> list[str]:
    """Check C — every rendered modal tab has its own share stub + OG image,
    and no stub/OG outlives its tab. Built docs are the SSOT (deploy ships the
    committed docs/), so this reads docs/index.html, not build.py internals."""
    idx = DOCS / "index.html"
    if not idx.exists():
        return ["docs/index.html missing — run dashboard/build.py before auditing"]
    html_text = idx.read_text()
    live_cards: set[str] = set()
    live_views: set[tuple[str, str]] = set()
    for sec in re.findall(r'<section class="card" data-metric-id="[^"]+".*?</section>',
                          html_text, re.S):
        mid = re.search(r'data-metric-id="([^"]+)"', sec).group(1)
        live_cards.add(mid)
        for vid in re.findall(r'<details data-view-id="([^"]+)"', sec):
            live_views.add((mid, vid))
    errors: list[str] = []
    # Forward: every card -> landing + base OG; every tab -> stub + og meta + PNG.
    for mid in sorted(live_cards):
        if not (DOCS / "m" / mid / "index.html").exists():
            errors.append(f"{mid}: landing page docs/m/{mid}/index.html missing")
        if not (DOCS / "og" / f"{mid}.png").exists():
            errors.append(f"{mid}: base OG image docs/og/{mid}.png missing")
    for mid, vid in sorted(live_views):
        stub = DOCS / "m" / mid / vid / "index.html"
        png = DOCS / "og" / f"{mid}-{vid}.png"
        if not stub.exists():
            errors.append(f"{mid}/{vid}: tab renders but share stub docs/m/{mid}/{vid}/ is missing")
            continue
        if not png.exists():
            errors.append(f"{mid}/{vid}: tab renders but OG image docs/og/{mid}-{vid}.png is missing")
        if f"{SITE}/og/{mid}-{vid}.png" not in stub.read_text():
            errors.append(f"{mid}/{vid}: stub og:image does not point at /og/{mid}-{vid}.png")
    # Reverse: stub dirs and OG PNGs must map to a rendered card/tab.
    for d in sorted((DOCS / "m").glob("*/")):
        mid = d.name
        if mid not in live_cards:
            errors.append(f"docs/m/{mid}/ exists but no card renders for it (decarded? git rm it)")
            continue
        for sub in sorted(d.glob("*/")):
            if (mid, sub.name) not in live_views:
                errors.append(f"docs/m/{mid}/{sub.name}/ exists but the card has no '{sub.name}' tab (stale stub)")
    # State pages (docs/s/) are a second generated page type. Check C is the
    # guard that stops a generated directory outliving what generates it, so it
    # has to cover them too: build.py is the SSOT for which states qualify.
    import importlib.util as _ilu
    spec = _ilu.spec_from_file_location("_bld", REPO / "dashboard" / "build.py")
    _bld = _ilu.module_from_spec(spec)
    try:
        spec.loader.exec_module(_bld)
        expected_states = {slug for _c, _n, slug in _bld._eligible_states()}
    except Exception as e:  # noqa: BLE001
        errors.append(f"could not load build.py to list eligible states: {e}")
        expected_states = None
    if expected_states is not None:
        for slug in sorted(expected_states):
            if not (DOCS / "s" / slug / "index.html").exists():
                errors.append(f"state {slug}: docs/s/{slug}/index.html missing")
        for d in sorted((DOCS / "s").glob("*/")):
            if d.name not in expected_states:
                errors.append(f"docs/s/{d.name}/ exists but no state page generates for it "
                              f"(dropped below the metric threshold? git rm it)")

    expected_pngs = ({f"{mid}.png" for mid in live_cards}
                     | {f"{m}-{v}.png" for m, v in live_views}
                     | {"default.png"})
    for p in sorted((DOCS / "og").glob("*.png")):
        if p.name not in expected_pngs:
            errors.append(f"docs/og/{p.name} maps to no rendered card or tab (stale OG)")
    return errors


def check_seo_heads() -> list[str]:
    """Check D — SEO head convention on the COMMITTED docs (the artifact that
    deploys). Homepage + every landing must carry a <title> and meta
    description that honour the house rules: no em/en dashes, landing titles
    <= 70 chars with a "(vintage)" paren, descriptions 90-160 chars, no
    duplicates, none empty. Because this reads docs/, a forgotten local
    rebuild after a build.py title change fails here in CI."""
    import html as _html

    pages = [DOCS / "index.html"]
    pages += sorted(p for p in (DOCS / "m").glob("*/index.html"))
    # State pages obey the same head rules, including the cross-surface
    # duplicate-title check, except the "(vintage)" paren: a state page spans
    # several data vintages and cannot honestly name one.
    state_pages = sorted(p for p in (DOCS / "s").glob("*/index.html"))
    pages += state_pages
    state_set = set(state_pages)
    errors: list[str] = []
    seen_titles: dict[str, str] = {}
    for page in pages:
        if not page.exists():
            errors.append(f"{page.relative_to(REPO)}: missing — run dashboard/build.py")
            continue
        text = page.read_text()
        rel = str(page.relative_to(REPO))
        is_landing = page.parent.name != "docs"
        tm = re.search(r"<title>([^<]*)</title>", text)
        dm = re.search(r'<meta name="description" content="([^"]*)"', text)
        title = _html.unescape(tm.group(1)).strip() if tm else ""
        desc = _html.unescape(dm.group(1)).strip() if dm else ""
        if not title:
            errors.append(f"{rel}: empty or missing <title>")
        if not desc:
            errors.append(f"{rel}: empty or missing meta description")
        for label, s in (("title", title), ("description", desc)):
            if "–" in s or "—" in s:
                errors.append(f"{rel}: {label} contains an em/en dash: {s!r}")
        if title:
            if title in seen_titles:
                errors.append(f"{rel}: duplicate <title> (also on {seen_titles[title]}): {title!r}")
            else:
                seen_titles[title] = rel
        if is_landing and title:
            if len(title) > 70:
                errors.append(f"{rel}: title is {len(title)} chars (max 70): {title!r}")
            if page not in state_set and not re.search(r"\([^)]+\)$", title):
                errors.append(f"{rel}: title lacks the trailing \"(vintage)\" paren: {title!r}")
        if is_landing and desc and not 90 <= len(desc) <= 160:
            errors.append(f"{rel}: description is {len(desc)} chars (want 90-160)")
    return errors


def check_narrative_coverage(data: dict) -> tuple[int, int, list[str]]:
    """SOFT advisory (never blocks): which carded metrics still lack a
    manifest/narratives.yaml entry. Tracks Phase-2 narrative authoring so a new
    metric does not silently ship without a modal narrative."""
    narr_path = REPO / "manifest" / "narratives.yaml"
    have: set[str] = set()
    if narr_path.exists():
        nd = yaml.safe_load(narr_path.read_text()) or {}
        have = set((nd.get("narratives") or {}).keys())
    carded = [m["id"] for m in _carded(data)]
    missing = [mid for mid in carded if mid not in have]
    return len(carded) - len(missing), len(carded), missing


def main() -> None:
    data = yaml.safe_load(METRICS.read_text())
    print("Consistency audit (doc vs data):")
    errors = check_counts(data)
    warns = check_spans(data)
    share_errors = check_share_links()
    if not share_errors:
        print("  share links: every modal tab has its own stub + OG, no stale stubs ✓")
    seo_errors = check_seo_heads()
    if not seo_errors:
        print("  seo heads: titles/descriptions on home + landings honour the convention ✓")

    if warns:
        print("\n  Span punch-list (ADVISORY — review; some may be legitimate sub-periods):")
        for w in warns:
            print(f"    WARN  {w}")
    else:
        print("  spans: every carded metric's prose covers its data range ✓")

    n_done, n_total, n_missing = check_narrative_coverage(data)
    if n_missing:
        head = ", ".join(n_missing[:6]) + (" ..." if len(n_missing) > 6 else "")
        print(f"  narratives: {n_done}/{n_total} carded metrics have a modal narrative "
              f"(ADVISORY; {len(n_missing)} pending: {head})")
    else:
        print(f"  narratives: all {n_total} carded metrics have a modal narrative ✓")

    if errors:
        print("\n  COUNT ERRORS (blocking):")
        for e in errors:
            print(f"    ERROR  {e}")
    if share_errors:
        print("\n  SHARE-LINK ERRORS (blocking):")
        for e in share_errors:
            print(f"    ERROR  {e}")
    if seo_errors:
        print("\n  SEO-HEAD ERRORS (blocking):")
        for e in seo_errors:
            print(f"    ERROR  {e}")
    if errors or share_errors or seo_errors:
        print(f"\nFAIL: {len(errors) + len(share_errors) + len(seo_errors)} mismatch(es) — update the docs or the data.")
        sys.exit(1)

    print(f"\nOK: counts consistent; share links bijective; seo heads clean; {len(warns)} advisory span warning(s).")


if __name__ == "__main__":
    main()

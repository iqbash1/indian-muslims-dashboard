#!/usr/bin/env python3
"""Weekly "state of muslimdata.in" report: search, traffic, health.

Writes Markdown to .analytics/weekly-<date>.md (gitignored). tools/email_report.py
mails it. Mirrors the hawaiidashboard.org pattern (report script + shared mailer +
Monday cron), but Python-stdlib for mail because this repo has no npm.

ALWAYS exits 0 so the mail step still runs: status lives in the report, not the
exit code. Each section degrades to a note if its credentials are missing.

Env: GA4_PROPERTY_ID, GOOGLE_APPLICATION_CREDENTIALS (service-account JSON).
Run:  GA4_PROPERTY_ID=... GOOGLE_APPLICATION_CREDENTIALS=... .venv/bin/python tools/weekly_report.py
"""
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys

SITE = "https://muslimdata.in"
GSC_SITE = "sc-domain:muslimdata.in"
REPO = pathlib.Path(__file__).resolve().parent.parent
OUT_DIR = REPO / ".analytics"

# curl, not urllib: a TLS-inspecting proxy on the author's machine breaks
# python HTTPS, and curl behaves identically in CI.
def curl(url, *args, timeout=25):
    cmd = ["curl", "-s", "--max-time", str(timeout), *args, url]
    p = subprocess.run(cmd, capture_output=True, text=True)
    return p.stdout


def status(url, *args):
    return curl(url, "-o", "/dev/null", "-w", "%{http_code}", *args).strip()


def fmt(n, dp=0):
    return f"{n:,.{dp}f}"


def pct_delta(cur, prev):
    if not prev:
        return "new" if cur else "flat"
    d = (cur - prev) / prev * 100
    return f"{d:+.0f}%"


# ---------------------------------------------------------------- search (GSC)
def search_section(out):
    out.append("## Search (Google)\n")
    try:
        from google.oauth2 import service_account
        from googleapiclient.discovery import build
        creds = service_account.Credentials.from_service_account_file(
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"],
            scopes=["https://www.googleapis.com/auth/webmasters"])
        sc = build("searchconsole", "v1", credentials=creds, cache_discovery=False)
    except Exception as e:
        out.append(f"_Search Console unavailable: {type(e).__name__}._\n")
        return None

    today = dt.date.today()

    def q(start, end, dims=None, limit=1):
        body = {"startDate": str(start), "endDate": str(end), "rowLimit": limit}
        if dims:
            body["dimensions"] = dims
        return sc.searchanalytics().query(siteUrl=GSC_SITE, body=body).execute().get("rows", [])

    # GSC data lags ~2 days; compare the two complete 7-day windows before that.
    end1, start1 = today - dt.timedelta(days=3), today - dt.timedelta(days=9)
    end0, start0 = today - dt.timedelta(days=10), today - dt.timedelta(days=16)
    cur = q(start1, end1)
    prev = q(start0, end0)
    c = cur[0] if cur else {"clicks": 0, "impressions": 0, "position": 0, "ctr": 0}
    p = prev[0] if prev else {"clicks": 0, "impressions": 0}
    out.append(f"**Week of {start1} to {end1}** (Search Console lags about two days)\n")
    out.append("| Metric | This week | vs previous |")
    out.append("| --- | --- | --- |")
    out.append(f"| Clicks | {fmt(c['clicks'])} | {pct_delta(c['clicks'], p['clicks'])} |")
    out.append(f"| Impressions | {fmt(c['impressions'])} | {pct_delta(c['impressions'], p['impressions'])} |")
    out.append(f"| Average position | {c['position']:.1f} | |")
    out.append(f"| CTR | {c['ctr']*100:.2f}% | |\n")

    rows = q(start1, end1, ["query"], 10)
    if rows:
        out.append("### Top queries\n")
        out.append("| Query | Clicks | Impressions | Position |")
        out.append("| --- | --- | --- | --- |")
        for r in rows:
            out.append(f"| {r['keys'][0]} | {fmt(r['clicks'])} | {fmt(r['impressions'])} | {r['position']:.1f} |")
        out.append("")

    rows = q(start1, end1, ["page"], 8)
    if rows:
        out.append("### Top pages in search\n")
        out.append("| Page | Clicks | Impressions | Position |")
        out.append("| --- | --- | --- | --- |")
        for r in rows:
            page = r["keys"][0].replace(SITE, "") or "/"
            out.append(f"| `{page}` | {fmt(r['clicks'])} | {fmt(r['impressions'])} | {r['position']:.1f} |")
        out.append("")

    # Index coverage, the metric that gated everything in July.
    urls = re.findall(r"<loc>(.*?)</loc>", curl(f"{SITE}/sitemap.xml"))
    indexed, missing = 0, []
    for u in urls:
        try:
            r = sc.urlInspection().index().inspect(body={
                "inspectionUrl": u, "siteUrl": GSC_SITE, "languageCode": "en-US"}).execute()
            verdict = r["inspectionResult"]["indexStatusResult"].get("verdict")
            if verdict == "PASS":
                indexed += 1
            else:
                missing.append(u.replace(SITE, "") or "/")
        except Exception:
            missing.append((u.replace(SITE, "") or "/") + " (check failed)")
    out.append(f"**Indexed: {indexed} of {len(urls)} sitemap URLs.**"
               + (f" Not indexed: {', '.join('`'+m+'`' for m in missing)}." if missing else "")
               + "\n")
    return {"indexed": indexed, "total": len(urls), "missing": missing}


# ---------------------------------------------------------------- traffic (GA4)
def traffic_section(out):
    out.append("## Traffic (GA4)\n")
    prop = os.environ.get("GA4_PROPERTY_ID")
    if not prop:
        out.append("_GA4_PROPERTY_ID not set._\n")
        return
    try:
        from google.analytics.data_v1beta import BetaAnalyticsDataClient
        from google.analytics.data_v1beta.types import (
            DateRange, Dimension, Metric, OrderBy, RunReportRequest)
        client = BetaAnalyticsDataClient()
    except Exception as e:
        out.append(f"_GA4 unavailable: {type(e).__name__}._\n")
        return

    P = f"properties/{prop}"

    def rep(dims, mets, start, end, order=None, limit=10):
        return client.run_report(RunReportRequest(
            property=P, dimensions=[Dimension(name=d) for d in dims],
            metrics=[Metric(name=m) for m in mets],
            date_ranges=[DateRange(start_date=start, end_date=end)], limit=limit,
            order_bys=[OrderBy(metric=OrderBy.MetricOrderBy(metric_name=order), desc=True)]
            if order else []))

    def head(start, end):
        r = rep([], ["totalUsers", "sessions", "screenPageViews", "engagementRate"], start, end)
        if not r.rows:
            return dict(users=0, sessions=0, views=0, eng=0)
        v = r.rows[0].metric_values
        return dict(users=float(v[0].value), sessions=float(v[1].value),
                    views=float(v[2].value), eng=float(v[3].value))

    cur, prev = head("7daysAgo", "today"), head("14daysAgo", "8daysAgo")
    out.append("**Last 7 days**\n")
    out.append("| Metric | This week | vs previous |")
    out.append("| --- | --- | --- |")
    for label, key in (("Users", "users"), ("Sessions", "sessions"), ("Pageviews", "views")):
        out.append(f"| {label} | {fmt(cur[key])} | {pct_delta(cur[key], prev[key])} |")
    out.append(f"| Engagement rate | {cur['eng']*100:.0f}% | |\n")

    rows = rep(["sessionDefaultChannelGroup"], ["sessions"], "7daysAgo", "today", "sessions", 8).rows
    if rows:
        out.append("### How people arrive\n")
        out.append("| Channel | Sessions |")
        out.append("| --- | --- |")
        for r in rows:
            out.append(f"| {r.dimension_values[0].value} | {r.metric_values[0].value} |")
        out.append("")

    rows = rep(["pagePath"], ["screenPageViews"], "7daysAgo", "today", "screenPageViews", 8).rows
    if rows:
        out.append("### Most-read pages\n")
        out.append("| Page | Views |")
        out.append("| --- | --- |")
        for r in rows:
            out.append(f"| `{r.dimension_values[0].value}` | {r.metric_values[0].value} |")
        out.append("")


# ---------------------------------------------------------------- health
def health_section(out, search_info):
    rows = []

    def row(ok, name, detail):
        rows.append(("green" if ok is True else "red" if ok is False else "yellow", name, detail))

    # 1. Live site
    checks = {"/": None, "/about/": None, "/m/lit-7plus/": None, "/api/catalog.json": None}
    for path in checks:
        checks[path] = status(SITE + path)
    bad = [p for p, c in checks.items() if c != "200"]
    row(not bad, "Live site",
        "home, about, a landing and the API all return 200" if not bad
        else "not 200: " + ", ".join(f"{p} ({checks[p]})" for p in bad))

    # 2. AI crawler access. Cloudflare's AI-bot block and its managed robots.txt
    #    both silently reappear; this is the regression that cost us July.
    bots = {
        "ClaudeBot": "Mozilla/5.0 (compatible; ClaudeBot/1.0; +claudebot@anthropic.com)",
        "GPTBot": "Mozilla/5.0 (compatible; GPTBot/1.2; +https://openai.com/gptbot)",
        "PerplexityBot": "Mozilla/5.0 (compatible; PerplexityBot/1.0)",
        "Googlebot": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    }
    blocked = [n for n, ua in bots.items() if status(SITE + "/m/lit-7plus/", "-A", ua) != "200"]
    row(not blocked, "AI and search crawler access",
        f"all {len(bots)} crawlers get 200" if not blocked
        else "BLOCKED: " + ", ".join(blocked) + " (check Cloudflare AI Crawl Control)")

    # 3. robots.txt: Cloudflare's "managed robots.txt" injects Disallow rules
    #    that contradict ours.
    robots = curl(SITE + "/robots.txt")
    disallows = len(re.findall(r"(?mi)^Disallow:\s*/", robots))
    row(disallows == 0, "robots.txt",
        "no Disallow rules, our file served verbatim" if disallows == 0
        else f"{disallows} Disallow rule(s) present (Cloudflare managed robots.txt re-enabled?)")

    # 4. Security headers
    head = curl(SITE + "/", "-sI").lower()
    want = ["strict-transport-security", "content-security-policy",
            "x-content-type-options", "referrer-policy", "x-frame-options"]
    miss = [h for h in want if h not in head]
    row(not miss, "Security headers",
        "HSTS, CSP, nosniff, Referrer-Policy, X-Frame all present" if not miss
        else "missing: " + ", ".join(miss))

    # 5. Sitemap URLs all resolve
    urls = re.findall(r"<loc>(.*?)</loc>", curl(SITE + "/sitemap.xml"))
    bad_urls = [u for u in urls if status(u) != "200"]
    row(bool(urls) and not bad_urls, "Sitemap",
        f"{len(urls)} URLs, all return 200" if urls and not bad_urls
        else f"{len(bad_urls)} of {len(urls)} URLs not 200")

    # 6. MCP endpoint
    body = ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":'
            '{"name":"compare","arguments":{"id":"lit-7plus"}}}')
    mcp = curl(SITE + "/mcp", "-X", "POST", "-H", "Content-Type: application/json", "-d", body)
    mcp_ok = "muslimdata.in/m/lit-7plus/" in mcp and "Cite as" in mcp
    row(mcp_ok, "MCP server",
        "tools/call returns data with the landing URL and citation" if mcp_ok
        else "did not return the expected payload")

    # 7. Repo validators (committed docs vs canonical)
    py = REPO / ".venv/bin/python"
    py = str(py) if py.exists() else sys.executable
    failed = []
    for v in ("validate.py", "audit_consistency.py", "audit_accuracy.py", "audit_prose_numbers.py"):
        r = subprocess.run([py, str(REPO / "validate" / v)], capture_output=True, text=True, cwd=REPO)
        if r.returncode != 0:
            failed.append(v)
    row(not failed, "Data integrity",
        "all four validators pass" if not failed else "FAILING: " + ", ".join(failed))

    # 8. Index coverage (from the search section)
    if search_info:
        n, tot = search_info["indexed"], search_info["total"]
        row(None if n < tot else True, "Index coverage",
            f"{n} of {tot} sitemap URLs indexed by Google"
            + (f"; pending: {', '.join(search_info['missing'])}" if search_info["missing"] else ""))

    icon = {"green": "\U0001F7E2", "yellow": "\U0001F7E1", "red": "\U0001F534"}
    counts = {k: sum(1 for s, _, _ in rows if s == k) for k in ("green", "yellow", "red")}
    verdict = "Action needed" if counts["red"] else "Attention" if counts["yellow"] else "All clear"

    out.insert(0, f"**Verdict: {verdict}** "
                  f"({counts['green']} green, {counts['yellow']} yellow, {counts['red']} red)\n")
    out.append("## Health\n")
    out.append("| | Check | Detail |")
    out.append("| --- | --- | --- |")
    for s, name, detail in rows:
        out.append(f"| {icon[s]} | {name} | {detail} |")
    out.append("")
    return verdict


def main():
    today = dt.date.today()
    body, head = [], []
    head.append(f"# muslimdata.in weekly report\n")
    head.append(f"**Generated:** {today} - **Site:** [muslimdata.in]({SITE})\n")

    search_info = search_section(body)
    traffic_section(body)
    verdict_block = []
    health_section(verdict_block, search_info)

    md = "\n".join(head + verdict_block[:1] + ["---\n"] + body + verdict_block[1:]) + "\n"
    md += ("\n---\n\n_Generated by `tools/weekly_report.py`. Red is a blocker, "
           "yellow needs a look, green is fine._\n")

    OUT_DIR.mkdir(exist_ok=True)
    path = OUT_DIR / f"weekly-{today}.md"
    path.write_text(md)
    print(f"wrote {path.relative_to(REPO)} ({len(md):,} bytes)")


if __name__ == "__main__":
    main()

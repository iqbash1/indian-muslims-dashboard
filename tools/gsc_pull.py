#!/usr/bin/env python3
"""muslimdata.in Search Console pull: index status per URL + sitemap + performance."""
import json
import os
import sys

from google.oauth2 import service_account
from googleapiclient.discovery import build

KEY = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
SITE = "sc-domain:muslimdata.in"  # Domain property form
SCOPES = ["https://www.googleapis.com/auth/webmasters"]

creds = service_account.Credentials.from_service_account_file(KEY, scopes=SCOPES)
sc = build("searchconsole", "v1", credentials=creds, cache_discovery=False)

cmd = sys.argv[1] if len(sys.argv) > 1 else "all"


def sitemaps():
    print("\n=== SITEMAPS ===")
    res = sc.sitemaps().list(siteUrl=SITE).execute()
    for s in res.get("sitemap", []):
        contents = s.get("contents", [{}])[0]
        print(f"  {s.get('path')}")
        print(f"    last downloaded: {s.get('lastDownloaded', 'never')}")
        print(f"    submitted: {contents.get('submitted', '?')} urls | "
              f"indexed: {contents.get('indexed', '?')}")
        print(f"    errors: {s.get('errors', 0)}  warnings: {s.get('warnings', 0)}")
        print(f"    pending: {s.get('isPending')}  sitemaps index: {s.get('isSitemapsIndex')}")


def inspect(urls):
    print("\n=== INDEX STATUS PER URL ===")
    rows = []
    for u in urls:
        req = {"inspectionUrl": u, "siteUrl": SITE, "languageCode": "en-US"}
        try:
            r = sc.urlInspection().index().inspect(body=req).execute()
            idx = r["inspectionResult"]["indexStatusResult"]
            rows.append({
                "url": u,
                "verdict": idx.get("verdict", "?"),
                "coverage": idx.get("coverageState", "?"),
                "lastCrawl": (idx.get("lastCrawlTime") or "never")[:10],
                "robots": idx.get("robotsTxtState", "?"),
                "canonical": idx.get("googleCanonical", "-"),
                "referring": idx.get("referringUrls", []),
            })
        except Exception as e:  # noqa: BLE001
            rows.append({"url": u, "verdict": "ERROR", "coverage": str(e)[:90],
                         "lastCrawl": "-", "robots": "-", "canonical": "-", "referring": []})
    ok = sum(1 for r in rows if r["verdict"] == "PASS")
    print(f"  {ok}/{len(rows)} indexed\n")
    for r in rows:
        flag = "OK " if r["verdict"] == "PASS" else "NO "
        path = r["url"].replace("https://muslimdata.in", "") or "/"
        print(f"  {flag} {path:<34} {r['coverage'][:44]:<45} crawl:{r['lastCrawl']}")
    nref = [r for r in rows if not r["referring"] and r["verdict"] != "ERROR"]
    if nref:
        print(f"\n  no referring URLs detected for {len(nref)} page(s) "
              f"(internal-link fix deployed today, Google re-crawl pending)")
    return rows


def performance():
    print("\n=== PERFORMANCE (last 28 days) ===")
    body = {"startDate": "2026-07-01", "endDate": "2026-07-29",
            "dimensions": ["query"], "rowLimit": 15}
    r = sc.searchanalytics().query(siteUrl=SITE, body=body).execute()
    rows = r.get("rows", [])
    if not rows:
        print("  no impressions recorded yet (expected: property verified today)")
        return
    print(f"  {'query':<44} {'clicks':>7} {'impr':>7} {'pos':>6}")
    for row in rows:
        print(f"  {row['keys'][0][:43]:<44} {row['clicks']:>7.0f} "
              f"{row['impressions']:>7.0f} {row['position']:>6.1f}")


def totals():
    body = {"startDate": "2026-07-01", "endDate": "2026-07-29", "rowLimit": 1}
    r = sc.searchanalytics().query(siteUrl=SITE, body=body).execute()
    rows = r.get("rows", [])
    if rows:
        x = rows[0]
        print(f"\n  totals: {x['clicks']:.0f} clicks, {x['impressions']:.0f} impressions, "
              f"avg position {x['position']:.1f}, CTR {x['ctr']*100:.1f}%")
    else:
        print("\n  totals: no search data yet")


if cmd in ("all", "sitemaps"):
    sitemaps()
if cmd in ("all", "inspect"):
    urls = [l.strip() for l in open(sys.argv[2])] if len(sys.argv) > 2 else None
    if not urls:
        import re
        import subprocess
        xml = subprocess.run(["curl", "-s", "https://muslimdata.in/sitemap.xml"],
                             capture_output=True, text=True).stdout
        urls = re.findall(r"<loc>(.*?)</loc>", xml)
    inspect(urls)
if cmd in ("all", "perf"):
    performance()
    totals()
print()

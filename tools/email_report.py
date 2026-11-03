#!/usr/bin/env python3
"""Email a Markdown report as clean HTML over SMTP. Python stdlib only.

The Node twin of this in hawaii-dashboard uses nodemailer; this repo has no npm
(see CLAUDE.md), and smtplib does the same job with no dependency.

  tools/email_report.py [report.md]      newest .analytics/weekly-*.md if omitted

Env: MAIL_SERVER (default smtp.resend.com)  MAIL_PORT (default 465)
     MAIL_USERNAME  MAIL_PASSWORD  MAIL_TO  MAIL_FROM (default = MAIL_USERNAME)
     MAIL_SUBJECT   override the subject line
     EMAIL_PREVIEW=/path/out.html   write the HTML and exit, send nothing
"""
import os
import pathlib
import re
import smtplib
import sys
from email.message import EmailMessage

REPO = pathlib.Path(__file__).resolve().parent.parent


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def inline(s):
    s = esc(s)
    s = re.sub(r"`([^`]+)`",
               r'<code style="background:#f2f3f5;padding:1px 4px;border-radius:3px;'
               r'font-size:90%">\1</code>', s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2" style="color:#2c5f8a">\1</a>', s)
    return s


def md_to_html(md):
    lines, out, i = md.split("\n"), [], 0
    is_row = lambda s: re.match(r"^\s*\|.*\|\s*$", s)
    is_sep = lambda s: re.match(r"^\s*\|?[\s|:-]+\|?\s*$", s) and "-" in s
    while i < len(lines):
        line = lines[i]
        h = re.match(r"^(#{1,6})\s+(.*)$", line)
        if h:
            lv = len(h.group(1))
            size = {1: 21, 2: 17, 3: 14}.get(lv, 13)
            mt = 0 if lv == 1 else 24
            out.append(f'<h{lv} style="font-size:{size}px;margin:{mt}px 0 8px;'
                       f'color:#11181c">{inline(h.group(2))}</h{lv}>')
            i += 1
            continue
        if re.match(r"^---+\s*$", line):
            out.append('<hr style="border:none;border-top:1px solid #e3e6ea;margin:18px 0">')
            i += 1
            continue
        if is_row(line):
            rows = []
            while i < len(lines) and is_row(lines[i]):
                rows.append(lines[i])
                i += 1
            cut = lambda r: [c.strip() for c in r.strip().strip("|").split("|")]
            header, data = cut(rows[0]), [cut(r) for r in rows[1:] if not is_sep(r)]
            th = "".join(
                f'<th style="text-align:left;padding:6px 10px;border-bottom:2px solid #d0d7de;'
                f'background:#f6f8fa;white-space:nowrap">{inline(c)}</th>' for c in header)
            trs = "".join(
                "<tr>" + "".join(
                    f'<td style="padding:5px 10px;border-bottom:1px solid #eaeef2;'
                    f'{"text-align:right;white-space:nowrap" if n and c and c[0].isdigit() else ""}">'
                    f"{inline(c)}</td>" for n, c in enumerate(cells)) + "</tr>"
                for cells in data)
            out.append('<table style="border-collapse:collapse;margin:6px 0 14px;'
                       f'font-size:13px"><tr>{th}</tr>{trs}</table>')
            continue
        if not line.strip():
            i += 1
            continue
        it = re.match(r"^_(.+)_$", line.strip())
        if it:
            out.append(f'<p style="margin:8px 0;color:#6a737d;font-style:italic;'
                       f'font-size:12px">{inline(it.group(1))}</p>')
        else:
            out.append(f'<p style="margin:8px 0;color:#3b4148">{inline(line)}</p>')
        i += 1
    return "\n".join(out)


def main():
    if len(sys.argv) > 1:
        path = pathlib.Path(sys.argv[1])
        if not path.exists():
            sys.exit(f"Report not found: {path}")
    else:
        found = sorted((REPO / ".analytics").glob("weekly-*.md"))
        if not found:
            sys.exit("No report in .analytics/. Run tools/weekly_report.py first.")
        path = found[-1]

    md = path.read_text()
    body = ('<div style="font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,'
            'Helvetica,Arial,sans-serif;color:#1a1a1a;max-width:720px;margin:0 auto">'
            + md_to_html(md) + "</div>")

    preview = os.environ.get("EMAIL_PREVIEW")
    if preview:
        pathlib.Path(preview).write_text(body)
        print(f"Wrote HTML preview to {preview} (no email sent).")
        return

    server = os.environ.get("MAIL_SERVER", "smtp.resend.com")
    port = int(os.environ.get("MAIL_PORT", "465"))
    user, pwd, to = (os.environ.get(k) for k in ("MAIL_USERNAME", "MAIL_PASSWORD", "MAIL_TO"))
    missing = [k for k, v in (("MAIL_USERNAME", user), ("MAIL_PASSWORD", pwd), ("MAIL_TO", to)) if not v]
    if missing:
        sys.exit("Missing mail secrets: " + ", ".join(missing))

    date = path.stem.replace("weekly-", "")
    msg = EmailMessage()
    msg["Subject"] = os.environ.get("MAIL_SUBJECT", f"muslimdata.in weekly report ({date})")
    msg["From"] = os.environ.get("MAIL_FROM") or user
    msg["To"] = to
    msg.set_content(md)
    msg.add_alternative(body, subtype="html")

    with smtplib.SMTP_SSL(server, port) if port == 465 else smtplib.SMTP(server, port) as s:
        if port != 465:
            s.starttls()
        s.login(user, pwd)
        s.send_message(msg)
    print(f"Emailed {path.name} to {to} via {server}")


if __name__ == "__main__":
    main()

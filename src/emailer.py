"""Email meeting briefs through Brevo's transactional email API."""
import base64
import os
import re
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

import requests

BREVO_URL = "https://api.brevo.com/v3/smtp/email"
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


class EmailError(Exception):
    """Raised with a user-safe message when an email cannot be sent."""


def meeting_today():
    """Today's date in the team's timezone (default India), used for morning sends."""
    return datetime.now(ZoneInfo(os.getenv("EMAIL_TIMEZONE", "Asia/Kolkata"))).date()


def email_enabled():
    return bool(os.getenv("BREVO_API_KEY") and os.getenv("EMAIL_SENDER"))


def validate_recipient(address: str) -> str:
    address = (address or "").strip()
    if not EMAIL_RE.match(address):
        raise EmailError("Please enter a valid email address.")
    # Optional allow-list so a public app cannot be used to email arbitrary people.
    # Entries may be domains ("nagarro.com", "@nagarro.com") or full addresses ("me@hotmail.com").
    allowed = [d.strip().lower() for d in re.split(r"[,;\s]+", os.getenv("EMAIL_ALLOWED_DOMAINS", "")) if d.strip()]
    if allowed:
        lowered = address.lower()
        domain = lowered.rsplit("@", 1)[1]
        ok = any(lowered == entry if not entry.startswith("@") and "@" in entry else domain == entry.lstrip("@")
                 for entry in allowed)
        if not ok:
            raise EmailError("Briefs can only be emailed to: " + ", ".join(allowed))
    return address


def _citations(text):
    return re.sub(r"\s*\[S\d+\]", "", str(text or "")).strip()


def _item_text(entry):
    return _citations(entry.get("text", "") if isinstance(entry, dict) else entry)


def build_email(report: dict, share_url: str | None = None, morning: bool = False):
    """Return (subject, html). All brief text is HTML-escaped: it comes from web sources and the AI."""
    company = str(report.get("company_name", "Client"))
    subject = f"Meeting brief: {company}" + (" (today)" if morning else "")
    green, grey = "#16A34A", "#6B7280"

    def section(title, body):
        return (f'<h3 style="color:{green};font-size:13px;letter-spacing:.06em;text-transform:uppercase;margin:22px 0 8px">'
                f"{escape(title)}</h3>{body}")

    def bullets(items):
        lis = "".join(f"<li style='margin:0 0 6px'>{escape(_item_text(i))}</li>" for i in items if _item_text(i))
        return f"<ul style='padding-left:18px;margin:0'>{lis}</ul>" if lis else ""

    parts = [
        f'<div style="background:#1F2937;border-left:6px solid {green};border-radius:10px;padding:18px 22px;color:#fff">'
        f'<div style="font-size:12px;color:#D1D5DB">{"Your meeting is today" if morning else "Meeting brief"}</div>'
        f'<div style="font-size:22px;font-weight:700;margin-top:4px">{escape(company)}</div>'
        f'<div style="font-size:13px;color:#D1D5DB;margin-top:4px">{escape(str(report.get("website", "")))}'
        + (f" &middot; {escape(str(report['meeting_date']))}" if report.get("meeting_date") else "") + "</div></div>",
    ]
    if share_url:
        parts.append(f'<p style="margin:18px 0"><a href="{escape(share_url, quote=True)}" style="background:{green};color:#fff;'
                     f'padding:10px 18px;border-radius:8px;text-decoration:none;font-weight:600">Open the full brief</a></p>')
    parts.append(section("Executive summary", f"<p style='margin:0'>{escape(_citations(report.get('executive_summary')))}</p>"))
    if report.get("key_insights"):
        parts.append(section("Key insights", bullets(report["key_insights"])))
    use_cases = report.get("use_cases") or []
    if use_cases:
        rows = []
        for n, uc in enumerate(use_cases, 1):
            match = str(uc.get("offering_match", ""))
            pitch = ("" if not match or match.lower().startswith("no confirmed") else
                     f"<div style='color:{green};font-size:13px;margin-top:4px'>&#10003; Nagarro offering: {escape(match)}</div>")
            rows.append(f"<div style='border:1px solid #E5E7EB;border-radius:8px;padding:10px 14px;margin:0 0 8px'>"
                        f"<b>{n}. {escape(str(uc.get('title', '')))}</b>"
                        f"<div style='font-size:14px;margin-top:4px'>{escape(str(uc.get('proposed_solution', '')))}</div>{pitch}</div>")
        parts.append(section("AI use cases to pitch", "".join(rows)))
    if report.get("discovery_questions"):
        parts.append(section("Discovery questions", bullets(report["discovery_questions"])))
    if report.get("talking_points"):
        parts.append(section("Talking points", bullets(report["talking_points"])))
    parts.append(f"<p style='color:{grey};font-size:12px;margin-top:26px'>The one-page PDF with cited sources is attached. "
                 "Sent by the Client Research &amp; Meeting Preparation Agent.</p>")
    html = ("<div style=\"font-family:Segoe UI,Arial,sans-serif;color:#1F2937;max-width:640px;margin:auto;line-height:1.5\">"
            + "".join(parts) + "</div>")
    return subject, html


def send_brief(report: dict, recipient: str, pdf_bytes: bytes | None = None, share_url: str | None = None,
               morning: bool = False, session=requests):
    """Send one brief. Raises EmailError with a safe message on failure."""
    api_key, sender = os.getenv("BREVO_API_KEY", ""), os.getenv("EMAIL_SENDER", "")
    if not api_key or not sender:
        raise EmailError("Email is not configured (BREVO_API_KEY and EMAIL_SENDER are required).")
    recipient = validate_recipient(recipient)
    subject, html = build_email(report, share_url, morning)
    payload = {
        "sender": {"email": sender, "name": os.getenv("EMAIL_SENDER_NAME", "Client Research Agent")},
        "to": [{"email": recipient}],
        "subject": subject,
        "htmlContent": html,
    }
    if pdf_bytes:
        name = re.sub(r"[^A-Za-z0-9_-]+", "_", str(report.get("company_name", "brief"))).strip("_") or "brief"
        payload["attachment"] = [{"name": f"{name}_brief.pdf", "content": base64.b64encode(pdf_bytes).decode("ascii")}]
    try:
        response = session.post(BREVO_URL, json=payload, timeout=30,
                                headers={"api-key": api_key, "accept": "application/json", "content-type": "application/json"})
    except requests.RequestException as exc:
        raise EmailError("Could not reach the email service. Please try again.") from exc
    if response.status_code >= 300:
        try:
            detail = response.json().get("message", "")
        except Exception:
            detail = ""
        raise EmailError(f"The email service refused the message ({response.status_code}). {detail}".strip())
    return True

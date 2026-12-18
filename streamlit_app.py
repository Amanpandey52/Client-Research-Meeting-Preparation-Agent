import os
import re
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
import streamlit as st
from dotenv import load_dotenv
import yaml
import logging
from html import escape
from src.workflow import run_research
from src.storage import ReportStore
from src.pdf import build_pdf
from src.emailer import EmailError, email_enabled, meeting_today, send_brief, validate_recipient

logger = logging.getLogger(__name__)

load_dotenv()
st.set_page_config(page_title="Client Research Agent", page_icon="🔎", layout="wide", initial_sidebar_state="collapsed")

# Static styling only: no research or AI content is ever rendered as HTML.
STYLE = """
<style>
:root {--green: #16A34A; --green-dark: #15803D; --green-soft: #DCFCE7; --grey-bg: #F3F4F6;
       --grey-line: #E5E7EB; --grey-text: #6B7280; --ink: #1F2937;}
.stApp, [data-testid="stHeader"] {background: var(--grey-bg);}
.block-container {padding-top: 3.5rem; padding-bottom: 3rem; max-width: 1180px;}
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="collapsedControl"] {display: none;}

.hero {background: linear-gradient(135deg, #1F2937 0%, #374151 100%); border-radius: 16px;
       padding: 1.8rem 2rem; color: #fff; margin-bottom: 1.4rem; border-left: 6px solid var(--green);}
.hero h1 {color: #fff; font-size: 1.85rem; margin: 0 0 .35rem 0; padding: 0;}
.hero p {color: #D1D5DB; margin: 0; font-size: 1.0rem;}
.hero .tag {display: inline-block; background: var(--green); color: #fff; border-radius: 999px;
            padding: .15rem .75rem; font-size: .75rem; font-weight: 600; margin-bottom: .6rem; letter-spacing: .03em;}
.section-label {font-size: .76rem; font-weight: 700; letter-spacing: .08em; text-transform: uppercase;
                color: var(--green-dark); margin: .3rem 0 .5rem 0;}

/* Inputs: white fields with a grey border, green on focus */
div[data-baseweb="input"], div[data-baseweb="textarea"], div[data-baseweb="base-input"] {
    background: #FFFFFF !important; border-color: #D1D5DB !important; border-radius: 10px !important;}
div[data-baseweb="input"]:focus-within, div[data-baseweb="textarea"]:focus-within {border-color: var(--green) !important;}
input, textarea {background: #FFFFFF !important;}

/* Buttons */
.stButton button[kind="primary"], .stFormSubmitButton button, .stDownloadButton button[kind="primary"] {
    background: var(--green) !important; border: 1px solid var(--green) !important; color: #fff !important;
    border-radius: 10px !important; font-weight: 600 !important;}
.stButton button[kind="primary"]:hover, .stFormSubmitButton button:hover, .stDownloadButton button[kind="primary"]:hover {
    background: var(--green-dark) !important; border-color: var(--green-dark) !important;}
.stButton button[kind="secondary"] {border-radius: 10px !important; border-color: #D1D5DB !important;}
.stButton button[kind="secondary"]:hover {border-color: var(--green) !important; color: var(--green-dark) !important;}

/* Cards */
div[data-testid="stForm"] {background: #fff; border: 1px solid var(--grey-line); border-radius: 16px; padding: 1.4rem 1.6rem;
                           box-shadow: 0 1px 3px rgba(0,0,0,.04);}
div[data-testid="stVerticalBlockBorderWrapper"] {border-radius: 14px; background: #fff; border-color: var(--grey-line) !important;}
div[data-testid="stMetric"] {background: #fff; border: 1px solid var(--grey-line); border-top: 3px solid var(--green);
                             border-radius: 12px; padding: .8rem 1rem;}
div[data-testid="stMetricLabel"] p {color: var(--grey-text); font-size: .82rem;}

/* Citation chips */
p code, li code {background: var(--green-soft) !important; color: var(--green-dark) !important; border-radius: 6px;
                 padding: .05rem .4rem !important; font-size: .76rem !important; font-weight: 700;}

/* Tabs */
button[data-baseweb="tab"] p {font-size: .95rem; font-weight: 500;}
div[data-baseweb="tab-highlight"] {background-color: var(--green) !important;}
button[data-baseweb="tab"][aria-selected="true"] p {color: var(--green-dark);}
a {color: var(--green-dark) !important;}
</style>
"""


def secret(name, default=""):
    try:
        value = st.secrets.get(name, default)
        if value:
            return value
    except Exception:
        pass
    return os.getenv(name, default)


def configure_environment():
    # Libraries outside Streamlit (Groq, Supabase, search) read env vars.
    for key in ("GROQ_API_KEY", "GROQ_MODEL", "GROQ_TPM_LIMIT", "SEARXNG_BASE_URL", "TAVILY_API_KEY", "SUPABASE_URL", "SUPABASE_SECRET_KEY",
                "BREVO_API_KEY", "EMAIL_SENDER", "EMAIL_SENDER_NAME", "EMAIL_ALLOWED_DOMAINS", "EMAIL_TIMEZONE"):
        value = secret(key)
        if value:
            os.environ[key] = str(value)


def get_store():
    return ReportStore(url=secret("SUPABASE_URL"), key=secret("SUPABASE_SECRET_KEY"))


def load_offerings():
    offerings_file = Path(__file__).parent / "offerings.yaml"
    return (yaml.safe_load(offerings_file.read_text(encoding="utf-8")) or {}).get("offerings", []) or []


def chips(ids):
    """Render source IDs as small inline citation chips."""
    return " ".join(f"`{i}`" for i in ids or [])


def with_chips(text):
    """Turn inline [S1] citations in model text into separate chips."""
    return re.sub(r"\s*\[(S\d+)\]", r" `\1`", str(text or "")).strip()


def nice_date(value):
    """Show dates like '15 Dec 2026' whatever format the source used."""
    if not value:
        return ""
    text = str(value).strip()
    try:
        return parsedate_to_datetime(text).strftime("%d %b %Y")
    except Exception:
        pass
    try:
        return datetime.fromisoformat(text[:10]).strftime("%d %b %Y")
    except Exception:
        return text


def label(text):
    st.markdown(f'<div class="section-label">{escape(text)}</div>', unsafe_allow_html=True)


def new_research_button():
    _, right = st.columns([5, 1])
    if right.button("＋ New research", use_container_width=True):
        for key in ("report", "report_id"):
            st.session_state.pop(key, None)
        st.rerun()


def render_header(report, shared=False):
    tag = "Shared brief" if shared else "Meeting brief"
    parts = [escape(str(report.get("website", "")))]
    if report.get("meeting_date"):
        parts.append(f"📅 {escape(nice_date(report['meeting_date']))}")
    st.markdown(
        f'<div class="hero"><span class="tag">{escape(tag)}</span>'
        f'<h1>{escape(str(report.get("company_name", "")))}</h1>'
        f'<p>{" &nbsp;·&nbsp; ".join(parts)}</p></div>',
        unsafe_allow_html=True,
    )


def share_url(report_id):
    return f"{secret('APP_BASE_URL', 'http://localhost:8501').rstrip('/')}?report={report_id}"


def deliver_email(report, report_id, store, recipient, morning, meeting_date):
    """Send now, or schedule for the meeting morning. Returns a (kind, message) notice."""
    if report.get("status") == "incomplete":
        return ("warn", "The brief is incomplete, so it was not emailed. Retry the AI analysis, then use the Email button.")
    today = meeting_today()
    if morning and meeting_date and meeting_date > today:
        if not (store.enabled and report_id):
            return ("warn", "Scheduling needs Supabase sharing to be configured; the brief was not scheduled.")
        try:
            store.schedule_email(report_id, recipient, meeting_date.isoformat())
            return ("ok", f"Scheduled: the brief will be emailed to {recipient} on {meeting_date:%d %b %Y} at about 7:00 AM.")
        except Exception as exc:
            logger.warning("Scheduling email failed: %s", type(exc).__name__)
            return ("warn", "The email could not be scheduled. Make sure the scheduled_emails table exists (schema.sql).")
    try:
        send_brief(report, recipient, pdf_bytes=build_pdf(report), share_url=share_url(report_id) if report_id else None,
                   morning=bool(morning and meeting_date == today))
        when = " (the meeting is today, so it was sent now)" if morning else ""
        return ("ok", f"Emailed the brief to {recipient}{when}.")
    except EmailError as exc:
        return ("warn", f"The brief is ready, but the email failed: {exc}")


def pdf_button(report):
    st.download_button("⬇  Download PDF", build_pdf(report), file_name=f"{report['company_name'].replace(' ', '_')}_brief.pdf",
                       mime="application/pdf", type="primary", use_container_width=True)


def render_report(report, report_id=None, store_enabled=False):
    new_research_button()
    render_header(report)

    if report.get("status") == "incomplete":
        render_incomplete(report)
        return

    notice = st.session_state.pop("notice", None)
    if notice:
        (st.success if notice[0] == "ok" else st.warning)(notice[1], icon="📧")

    a1, a2, a3, _ = st.columns([1, 1, 1, 2])
    with a1:
        pdf_button(report)
    with a2:
        if store_enabled and report_id:
            with st.popover("🔗  Share link", use_container_width=True):
                st.caption("Read-only link to this brief. Copy it with the icon on the right.")
                st.code(share_url(report_id), language=None)
    with a3:
        if email_enabled():
            with st.popover("📧  Email", use_container_width=True):
                to = st.text_input("Send this brief to", placeholder="you@nagarro.com", key="email_now_to")
                if st.button("Send now", type="primary", key="email_now", use_container_width=True):
                    try:
                        send_brief(report, to, pdf_bytes=build_pdf(report), share_url=share_url(report_id) if report_id else None)
                        st.success(f"Sent to {to.strip()}.")
                    except EmailError as exc:
                        st.error(str(exc))

    sources = report.get("sources", [])
    overview, use_cases, market, sources_tab = st.tabs(["Overview", "Use cases", "Competitors & news", f"Sources ({len(sources)})"])
    with overview:
        section_overview(report)
    with use_cases:
        section_use_cases(report)
    with market:
        section_market(report)
    with sources_tab:
        render_sources(sources)


def section_overview(report):
    with st.container(border=True):
        label("Executive summary")
        st.markdown(with_chips(report.get("executive_summary", "")))
    left, right = st.columns(2)
    with left:
        with st.container(border=True):
            label("Key insights")
            render_bullets(report.get("key_insights", []), "No key insights were supported by sources.")
        with st.container(border=True):
            label("Current AI work")
            render_bullets(report.get("current_ai_work", []), "No public AI work was found in the sources.")
    with right:
        with st.container(border=True):
            label("Discovery questions")
            questions = report.get("discovery_questions", [])
            if questions:
                st.markdown("\n".join(f"{n}. {with_chips(q)}" for n, q in enumerate(questions, 1)))
            else:
                st.caption("None generated.")
        with st.container(border=True):
            label("Talking points")
            render_bullets(report.get("talking_points", []), "None generated.")


def section_use_cases(report):
    items = report.get("use_cases", [])
    if not items:
        st.info("No use cases were generated.")
    for n, entry in enumerate(items, 1):
        with st.container(border=True):
            st.markdown(f"#### {n}. {entry.get('title', 'Use case')}")
            st.caption(f"Complexity: {entry.get('complexity', '—')}  ·  Sources: {', '.join(entry.get('evidence_source_ids') or []) or 'none'}")
            p, s = st.columns(2)
            p.markdown(f"**Problem**  \n{entry.get('business_problem', '')}")
            s.markdown(f"**Proposed solution**  \n{entry.get('proposed_solution', '')}")
            f, v = st.columns(2)
            f.markdown(f"**Why it fits**  \n{entry.get('client_fit', '')}")
            v.markdown(f"**Expected value**  \n{entry.get('expected_value', '')}")
            match = str(entry.get("offering_match", "")).strip()
            if match and not match.lower().startswith("no confirmed"):
                st.success(f"**Nagarro offering to pitch:** {match}", icon="✅")


def section_market(report):
    with st.container(border=True):
        label("Competitors")
        competitors = report.get("competitors", [])
        if competitors:
            st.markdown("\n".join(
                f"- **{i.get('name', '')}** — {i.get('reason_comparable', '')} {chips(i.get('source_ids', i.get('evidence_source_ids', [])))}"
                for i in competitors))
        else:
            st.caption("No competitors were supported by sources.")
    with st.container(border=True):
        label("Recent news")
        news = report.get("recent_news", [])
        if not news:
            st.caption("No recent news was found.")
        for item in news:
            date = nice_date(item.get("date")) or "Date unverified"
            st.markdown(f"**{item.get('title', '')}**  \n"
                        f"<span style='color:#6B7280;font-size:.85rem'>{escape(date)}</span>", unsafe_allow_html=True)
            st.markdown(f"{item.get('summary', '')} {chips(item.get('source_ids', item.get('evidence_source_ids', [])))}")


def render_shared_report(report):
    """Read-only view for share links: the brief itself, without app controls."""
    st.markdown("<style>[data-testid=\"stToolbar\"], [data-testid=\"stDecoration\"] {display: none !important;}</style>", unsafe_allow_html=True)
    render_header(report, shared=True)
    if report.get("status") == "incomplete":
        st.warning("This brief is incomplete and cannot be shown.")
        return
    a1, _ = st.columns([1, 4])
    with a1:
        pdf_button(report)
    section_overview(report)
    st.markdown("### AI use cases to explore")
    section_use_cases(report)
    st.markdown("### Market context")
    section_market(report)
    st.markdown("### Sources")
    render_source_list(report.get("sources", []))


def render_bullets(entries, empty):
    if not entries:
        st.caption(empty)
        return
    lines = []
    for entry in entries:
        if isinstance(entry, dict):
            lines.append(f"- {with_chips(entry.get('text', ''))} {chips(entry.get('evidence_source_ids'))}")
        else:
            lines.append(f"- {with_chips(entry)}")
    st.markdown("\n".join(lines))


def render_incomplete(report):
    with st.container(border=True):
        stage = report.get("ai_failure_stage")
        detail = report.get("ai_failure_detail")
        st.error(f"**The AI analysis didn't finish**{' during ' + stage if stage else ''}. {detail or ''}", icon="⚠️")
        st.write("Research is saved. Retrying runs only the AI step and uses no extra search credits.")
        if st.button("↻  Retry AI analysis", key="retry_ai", type="primary"):
            try:
                with st.status("Retrying AI analysis…", expanded=True) as status:
                    retried = run_research(report["retry_request"], progress=progress_writer(status), offerings=load_offerings(),
                                           existing_sources=report["retry_sources"])
                    status.update(label="Done", state="complete")
                st.session_state["report"] = retried
                st.session_state["report_id"] = None
                st.rerun()
            except Exception as exc:
                logger.warning("AI retry failed: %s", type(exc).__name__)
                st.error("AI analysis is still unavailable. Please try again later.")
    with st.expander(f"Collected sources ({len(report.get('sources', []))})"):
        render_source_list(report.get("sources", []))


def render_sources(sources):
    if not sources:
        st.caption("No sources were collected.")
        return
    groups = {"company": "Company", "competitor": "Competitors", "news": "News"}
    categories = ["All"] + [groups.get(c, c.title()) for c in dict.fromkeys(s.get("category", "company") for s in sources)]
    choice = st.radio("Filter", categories, horizontal=True, label_visibility="collapsed", key=f"src_filter_{len(sources)}")
    render_source_list([s for s in sources if choice == "All" or groups.get(s.get("category", "company"), str(s.get("category", "")).title()) == choice])


def render_source_list(sources):
    """One tidy line per source: ID, linked title, publisher and date (no raw page text)."""
    if not sources:
        st.caption("No sources.")
        return
    lines = []
    for source in sources:
        url = str(source.get("url", ""))
        publisher = url.split("/")[2].removeprefix("www.") if "://" in url else ""
        title = re.sub(r"[\[\]\*_`#<>|]", "", str(source.get("title") or "Source")).strip()[:110]
        meta = " · ".join(x for x in (publisher, nice_date(source.get("date"))) if x)
        safe_url = re.sub(r"[\s<>\"'()]", lambda m: "%%%02X" % ord(m.group()), url)
        link = f"[{title}]({safe_url})" if safe_url.lower().startswith(("http://", "https://")) else title
        source_id = re.sub(r"[^A-Za-z0-9]", "", str(source.get("id", "")))
        lines.append(f"- `{source_id}` {link} <span style='color:#6B7280;font-size:.82rem'>— {escape(meta)}</span>")
    with st.container(border=True):
        st.markdown("\n".join(lines), unsafe_allow_html=True)


def progress_writer(status):
    def write(step):
        status.update(label=f"{step}…")
        status.write(f"✓ {step}")
    return write


def render_form(store):
    st.markdown(
        '<div class="hero"><span class="tag">AI meeting prep</span><h1>Client Research &amp; Meeting Preparation</h1>'
        '<p>Enter a company and its website. The agent researches the business, competitors and recent news, '
        'then writes a cited one-page brief with AI use cases.</p></div>',
        unsafe_allow_html=True,
    )
    with st.form("research_form"):
        c1, c2 = st.columns(2)
        company = c1.text_input("Company name *", placeholder="e.g. Anthropic")
        website = c2.text_input("Company website *", placeholder="https://example.com")
        c3, c4 = st.columns(2)
        industry = c3.text_input("Industry", placeholder="Optional, e.g. AI research")
        meeting_date = c4.date_input("Meeting date", value=None, format="YYYY-MM-DD", help="Optional")
        notes = st.text_area("Notes", placeholder="Optional: meeting goals, attendees, topics to focus on…", height=90)
        email_to, morning = "", False
        if email_enabled():
            e1, e2 = st.columns(2, vertical_alignment="bottom")
            email_to = e1.text_input("Email the brief to", placeholder="Optional: you@nagarro.com")
            morning = e2.checkbox("Send it on the meeting morning (7:00 AM)", disabled=not store.enabled,
                                  help="Needs a meeting date. Unticked, the brief is emailed as soon as it is ready.")
        submitted = st.form_submit_button("Research company  →", type="primary", use_container_width=True)
    return submitted, company, website, industry, meeting_date, notes, email_to.strip(), morning


def main():
    st.markdown(STYLE, unsafe_allow_html=True)
    configure_environment()
    store = get_store()
    report_id = st.query_params.get("report")
    if report_id:
        report = store.get(report_id)
        if report:
            render_shared_report(report)
        else:
            st.error("This shared report could not be loaded. Check the link or Supabase configuration.")
        return

    if "report" not in st.session_state:
        submitted, company, website, industry, meeting_date, notes, email_to, morning = render_form(store)
        if submitted:
            if not company.strip() or not website.strip():
                st.warning("Please enter both a company name and a website.")
                return
            if morning and not email_to:
                st.warning("Enter an email address to send the brief on the meeting morning.")
                return
            if morning and not meeting_date:
                st.warning("Pick a meeting date to send the brief on the meeting morning.")
                return
            if email_to:
                try:
                    email_to = validate_recipient(email_to)
                except EmailError as exc:
                    st.warning(str(exc))
                    return
            if not secret("GROQ_API_KEY"):
                st.error("GROQ_API_KEY is not configured. Add it to .env or Streamlit secrets.")
                return
            try:
                with st.status(f"Researching {company}…", expanded=True) as status:
                    report = run_research({"company_name": company.strip(), "website": website.strip(), "industry": industry or None,
                                           "meeting_date": meeting_date.isoformat() if meeting_date else None, "notes": notes or None},
                                          progress=progress_writer(status), offerings=load_offerings())
                    done = report.get("status") != "incomplete"
                    status.update(label="Brief ready" if done else "Research done, but the AI analysis is incomplete",
                                  state="complete" if done else "error", expanded=False)
                saved_id = store.save(report) if store.enabled and report.get("status") != "incomplete" else None
                st.session_state["report"] = report
                st.session_state["report_id"] = saved_id
                if email_to:
                    st.session_state["notice"] = deliver_email(report, saved_id, store, email_to, morning, meeting_date)
                st.rerun()
            except Exception as exc:
                logger.warning("Research workflow failed: %s", type(exc).__name__)
                st.error("Research could not be completed. Check the website address and try again.")
        return

    saved_id = st.session_state.get("report_id")
    if st.session_state["report"].get("status") != "incomplete" and store.enabled and not saved_id:
        saved_id = store.save(st.session_state["report"])
        st.session_state["report_id"] = saved_id
    render_report(st.session_state["report"], saved_id, store.enabled)


if __name__ == "__main__":
    main()

import os
import re
from pathlib import Path
import streamlit as st
from dotenv import load_dotenv
import yaml
import logging
from html import escape
from src.workflow import run_research
from src.storage import ReportStore
from src.pdf import build_pdf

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
    for key in ("GROQ_API_KEY", "GROQ_MODEL", "GROQ_TPM_LIMIT", "SEARXNG_BASE_URL", "TAVILY_API_KEY", "SUPABASE_URL", "SUPABASE_SECRET_KEY"):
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
    """Turn inline [S1] citations in model text into chips."""
    return re.sub(r"\[(S\d+)\]", r"`\1`", str(text or ""))


def label(text):
    st.markdown(f'<div class="section-label">{escape(text)}</div>', unsafe_allow_html=True)


def new_research_button():
    _, right = st.columns([5, 1])
    if right.button("＋ New research", use_container_width=True):
        for key in ("report", "report_id"):
            st.session_state.pop(key, None)
        st.rerun()


def render_header(report, shared=False):
    tag = "Shared read-only brief" if shared else "Meeting brief"
    date = report.get("meeting_date") or "Date not set"
    st.markdown(
        f'<div class="hero"><span class="tag">{escape(tag)}</span>'
        f'<h1>{escape(str(report.get("company_name", "")))}</h1>'
        f'<p>{escape(str(report.get("website", "")))} &nbsp;·&nbsp; 📅 {escape(str(date))}</p></div>',
        unsafe_allow_html=True,
    )


def render_report(report, report_id=None, store_enabled=False, shared=False):
    if not shared:
        new_research_button()
    render_header(report, shared)

    if report.get("status") == "incomplete":
        render_incomplete(report)
        return

    sources = report.get("sources", [])
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Sources", len(sources))
    c2.metric("Use cases", len(report.get("use_cases", [])))
    c3.metric("Competitors", len(report.get("competitors", [])))
    c4.metric("News items", len(report.get("recent_news", [])))

    a1, a2 = st.columns([1, 2], vertical_alignment="bottom")
    with a1:
        st.download_button("⬇  Download one-page PDF", build_pdf(report), file_name=f"{report['company_name'].replace(' ', '_')}_brief.pdf",
                           mime="application/pdf", type="primary", use_container_width=True)
    with a2:
        if store_enabled and report_id:
            url = f"{secret('APP_BASE_URL', 'http://localhost:8501').rstrip('/')}?report={report_id}"
            st.caption("Shareable read-only link (copy with the icon on the right)")
            st.code(url, language=None)
        elif not store_enabled:
            st.caption("Sharing is off because Supabase is not configured. This report lives in this session only.")

    st.write("")
    overview, use_cases, market, sources_tab, details = st.tabs(
        ["📋 Overview", "💡 Use cases", "🏁 Competitors & news", f"🔗 Sources ({len(sources)})", "⚙️ Details"])

    with overview:
        section_overview(report)

    with use_cases:
        section_use_cases(report)

    with market:
        section_market(report)

    with sources_tab:
        render_sources(sources)

    with details:
        render_details(report)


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
            head, badge = st.columns([4, 1])
            head.markdown(f"#### {n}. {entry.get('title', 'Use case')}")
            badge.markdown(f"**Complexity:** {entry.get('complexity', '—')}")
            p, s = st.columns(2)
            p.markdown(f"**Problem**  \n{entry.get('business_problem', '')}")
            s.markdown(f"**Proposed solution**  \n{entry.get('proposed_solution', '')}")
            f, v = st.columns(2)
            f.markdown(f"**Why it fits**  \n{entry.get('client_fit', '')}")
            v.markdown(f"**Expected value**  \n{entry.get('expected_value', '')}")
            match = str(entry.get("offering_match", "")).strip()
            if match and not match.lower().startswith("no confirmed"):
                st.success(f"**Nagarro offering to pitch:** {match}", icon="✅")
            else:
                st.caption("No confirmed Nagarro offering match for this use case.")
            st.markdown(f"**Evidence:** {chips(entry.get('evidence_source_ids')) or 'No supporting source'}")
            if entry.get("assumptions"):
                st.caption("Assumptions: " + "; ".join(entry["assumptions"]))


def section_market(report):
    competitors = report.get("competitors", [])
    with st.container(border=True):
        label("Competitor comparison")
        if competitors:
            st.dataframe([{"Competitor": i.get("name", ""), "Comparable because": i.get("reason_comparable", ""),
                           "Sources": ", ".join(i.get("source_ids", i.get("evidence_source_ids", [])))} for i in competitors],
                         use_container_width=True, hide_index=True)
        else:
            st.caption("No competitors were supported by sources.")
    with st.container(border=True):
        label("Recent news")
        news = report.get("recent_news", [])
        if not news:
            st.caption("No recent news was found.")
        for item in news:
            st.markdown(f"**{item.get('title', '')}**  \n"
                        f"<small>📅 {escape(str(item.get('date') or 'Date unverified'))}</small>", unsafe_allow_html=True)
            st.markdown(f"{item.get('summary', '')} {chips(item.get('source_ids', item.get('evidence_source_ids', [])))}")


def render_shared_report(report):
    """Read-only view for share links: the brief itself, without app controls or run diagnostics."""
    st.markdown("<style>[data-testid=\"stToolbar\"], [data-testid=\"stDecoration\"] {display: none !important;}</style>", unsafe_allow_html=True)
    render_header(report, shared=True)
    if report.get("status") == "incomplete":
        st.warning("This brief is incomplete and cannot be shown.")
        return
    st.download_button("⬇  Download one-page PDF", build_pdf(report), file_name=f"{report['company_name'].replace(' ', '_')}_brief.pdf",
                       mime="application/pdf", type="primary")
    section_overview(report)
    st.markdown("### 💡 AI use cases to explore")
    section_use_cases(report)
    st.markdown("### 🏁 Market context")
    section_market(report)
    sources = report.get("sources", [])
    st.markdown(f"### 🔗 Sources ({len(sources)})")
    with st.container(border=True):
        for source in sources:
            url = str(source.get("url", ""))
            title = escape(str(source.get("title", "Source"))).replace("[", "(").replace("]", ")")
            st.markdown(f"`{escape(str(source.get('id', '')))}` [{title}]({escape(url, quote=True)})")
    st.caption("Generated by the Client Research & Meeting Preparation Agent. Claims cite the numbered sources above.")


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
                for metric in ("tavily_credits_used", "tavily_searches", "total_searches", "pages_extracted", "pages_attempted"):
                    retried[metric] = report.get(metric, 0)
                st.session_state["report"] = retried
                st.session_state["report_id"] = None
                st.rerun()
            except Exception as exc:
                logger.warning("AI retry failed: %s", type(exc).__name__)
                st.error("AI analysis is still unavailable. Please try again later.")
    tab_sources, tab_details = st.tabs([f"🔗 Collected sources ({len(report.get('sources', []))})", "⚙️ Details"])
    with tab_sources:
        render_sources(report.get("sources", []))
    with tab_details:
        render_details(report)


def render_details(report):
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Tavily credits", report.get("tavily_credits_used", 0))
    c2.metric("Tavily searches", report.get("tavily_searches", 0))
    c3.metric("Total searches", report.get("total_searches", 0))
    c4.metric("Pages extracted", f"{report.get('pages_extracted', 0)}/{report.get('pages_attempted', 0)}")
    gaps = report.get("gaps", [])
    if gaps:
        with st.container(border=True):
            label("Research gaps")
            st.markdown("\n".join(f"- {g}" for g in gaps))
    calls = report.get("ai_token_counts", [])
    if calls:
        with st.container(border=True):
            label("AI token use")
            st.dataframe([{"Step": c.get("call", "AI call"), "Prompt": c.get("prompt_tokens"), "Completion": c.get("completion_tokens"),
                           "Total": c.get("total_tokens", 0), "Note": "Output limit reached" if c.get("finish_reason") == "length" else ""}
                          for c in calls], use_container_width=True, hide_index=True)
            st.caption(f"Total: {sum(c.get('total_tokens', 0) or 0 for c in calls):,} tokens")


def render_sources(sources):
    if not sources:
        st.caption("No sources were collected.")
        return
    groups = {"company": "Company", "competitor": "Competitors", "news": "News"}
    categories = ["All"] + [groups.get(c, c.title()) for c in dict.fromkeys(s.get("category", "company") for s in sources)]
    choice = st.radio("Filter", categories, horizontal=True, label_visibility="collapsed", key=f"src_filter_{len(sources)}")
    for source in sources:
        if choice != "All" and groups.get(source.get("category", "company"), source.get("category", "").title()) != choice:
            continue
        url = source.get("url", "")
        publisher = source.get("publisher") or (url.split("/")[2] if "://" in url else "")
        summary = " ".join(source.get("snippet", "").split())[:240]
        title = escape(str(source.get("title", "Source"))).replace("[", "(").replace("]", ")")
        href = escape(str(url), quote=True)
        with st.container(border=True):
            st.markdown(f"`{escape(str(source.get('id', '')))}` **[{title}]({href})**  \n"
                        f"<small>{escape(str(publisher))} · {escape(str(source.get('date') or 'Date unavailable'))}</small>",
                        unsafe_allow_html=True)
            if summary:
                st.caption(escape(summary) + ("…" if len(source.get("snippet", "")) > 240 else ""))


def progress_writer(status):
    def write(step):
        status.update(label=f"{step}…")
        status.write(f"✓ {step}")
    return write


def render_form():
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
        submitted = st.form_submit_button("Research company  →", type="primary", use_container_width=True)
    return submitted, company, website, industry, meeting_date, notes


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
        submitted, company, website, industry, meeting_date, notes = render_form()
        if submitted:
            if not company.strip() or not website.strip():
                st.warning("Please enter both a company name and a website.")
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

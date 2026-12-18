import json
import os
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
st.set_page_config(page_title="Client Research Agent", page_icon="🔎", layout="wide")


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


def render_report(report, report_id=None, store_enabled=False):
    st.title(f"{report['company_name']} — Meeting brief")
    st.caption(f"Website: {report.get('website', '')} · Meeting date: {report.get('meeting_date') or 'Not specified'}")
    st.caption(f"Tavily credits used: {report.get('tavily_credits_used', 0)} · Tavily searches: {report.get('tavily_searches', 0)} · Total searches: {report.get('total_searches', 0)} · Pages extracted: {report.get('pages_extracted', 0)}/{report.get('pages_attempted', 0)} attempts")
    if report.get("ai_token_counts"):
        with st.expander("AI token use"):
            for call in report["ai_token_counts"]:
                prompt_tokens = call.get("prompt_tokens")
                completion_tokens = call.get("completion_tokens")
                if prompt_tokens is not None and completion_tokens is not None:
                    detail = f"prompt {prompt_tokens} + completion {completion_tokens}"
                else:
                    detail = "estimated total"
                finish = " · output limit reached" if call.get("finish_reason") == "length" else ""
                st.write(f"{call.get('call', 'AI call')}: {detail} = {call.get('total_tokens', 0)} tokens{finish}")
    if report.get("status") == "incomplete":
        failure_stage = report.get("ai_failure_stage")
        failure_detail = report.get("ai_failure_detail")
        if failure_stage:
            reason = f" {failure_detail}" if failure_detail else ""
            st.error(f"Report incomplete during {failure_stage}.{reason} Collected sources are below; AI analysis can be retried without repeating research.")
        else:
            st.error("Report incomplete. Collected sources are below; AI analysis can be retried without repeating research.")
        if st.button("Retry AI analysis", key="retry_ai"):
            try:
                offerings_file = Path(__file__).parent / "offerings.yaml"
                offerings = yaml.safe_load(offerings_file.read_text(encoding="utf-8")).get("offerings", [])
                with st.spinner("Retrying AI analysis"):
                    retried = run_research(report["retry_request"], progress=st.info, offerings=offerings, existing_sources=report["retry_sources"])
                for metric in ("tavily_credits_used", "tavily_searches", "total_searches", "pages_extracted", "pages_attempted"):
                    retried[metric] = report.get(metric, 0)
                st.session_state["report"] = retried
                st.session_state["report_id"] = None
                st.rerun()
            except Exception as exc:
                logger.warning("AI retry failed: %s", type(exc).__name__)
                st.error("AI analysis is still unavailable. Please try again later.")
        render_sources(report.get("sources", []))
        if report.get("gaps"):
            st.warning("Some research steps could not be completed.")
        return
    st.subheader("One-page brief")
    st.markdown(report.get("executive_summary", ""))
    for heading, key in [("Key insights", "key_insights")]:
        entries = report.get(key, [])
        if entries:
            st.markdown(f"#### {heading}")
            for entry in entries:
                if isinstance(entry, dict):
                    st.markdown(f"- {entry.get('text','')} " + " ".join(f"[{x}]" for x in entry.get("evidence_source_ids", [])))
                else:
                    st.markdown(f"- {entry}")
    for heading, key in [("Use cases to explore", "use_cases"), ("Discovery questions", "discovery_questions"), ("Talking points", "talking_points")]:
        entries = report.get(key, [])
        if entries:
            st.markdown(f"#### {heading}")
            for entry in entries:
                if isinstance(entry, dict):
                    sources = " ".join(f"[{s}]" for s in entry.get("evidence_source_ids", []))
                    with st.container(border=True):
                        st.markdown(f"### {entry.get('title','Use case')}")
                        st.markdown(f"**Problem:** {entry.get('business_problem','')}  \n**Solution:** {entry.get('proposed_solution','')}  \n**Why it fits:** {entry.get('client_fit','')}  \n**Expected value:** {entry.get('expected_value','')}  \n**Complexity:** {entry.get('complexity','')}  \n**Matching offering:** {entry.get('offering_match','')}  \n**Evidence:** {sources or 'No supporting source'}")
                        if entry.get("assumptions"):
                            st.caption("Assumptions: " + "; ".join(entry["assumptions"]))
                else:
                    st.markdown(f"- {entry}")
    competitors = report.get("competitors", [])
    if competitors:
        st.markdown("#### Competitor comparison")
        st.dataframe([{"Competitor": i.get("name", ""), "Comparable because": i.get("reason_comparable", ""), "Sources": ", ".join(i.get("source_ids", i.get("evidence_source_ids", [])))} for i in competitors], use_container_width=True, hide_index=True)
    news = report.get("recent_news", [])
    if news:
        st.markdown("#### Recent news")
        for item in news:
            st.markdown(f"- **{item.get('date') or 'Date unverified'}** — {item.get('title','')}: {item.get('summary','')} " + " ".join(f"[{x}]" for x in item.get("source_ids", item.get("evidence_source_ids", []))))
    with st.expander("Current AI work"):
        for item in report.get("current_ai_work", []):
            st.write(item)
    render_sources(report.get("sources", []))
    if report.get("gaps"):
        st.warning("Research gaps: " + "; ".join(report["gaps"]))
    st.download_button("Download one-page PDF", build_pdf(report), file_name=f"{report['company_name'].replace(' ','_')}_brief.pdf", mime="application/pdf")
    if store_enabled and report_id:
        url = f"{secret('APP_BASE_URL', 'http://localhost:8501').rstrip('/')}?report={report_id}"
        st.text_input("Shareable read-only link", value=url)
    elif not store_enabled:
        st.info("Sharing is turned off because Supabase is not configured. The report is available in this session only.")


def render_sources(sources):
    with st.expander("Sources", expanded=False):
        for source in sources:
            publisher = source.get("publisher") or (source.get("url", "").split("/")[2] if "://" in source.get("url", "") else "")
            summary = " ".join(source.get("snippet", "").split())[:220]
            title = escape(str(source.get("title", "Source")))
            source_id = escape(str(source.get("id", "")))
            href = escape(str(source.get("url", "")), quote=True)
            publisher = escape(str(publisher))
            date = escape(str(source.get("date") or "Date unavailable"))
            summary = escape(summary)
            st.markdown(f"**[{source_id}] [{title}]({href})** · {publisher} · {date}  \n{summary}")


def main():
    configure_environment()
    store = get_store()
    report_id = st.query_params.get("report")
    if report_id:
        report = store.get(report_id)
        if report:
            render_report(report, report_id, store.enabled)
        else:
            st.error("This shared report could not be loaded. Check the link or Supabase configuration.")
        return

    st.title("Client Research & Meeting Preparation Agent")
    st.write("Enter a company and website to create a sourced meeting brief.")
    with st.form("research_form"):
        company = st.text_input("Company name *")
        website = st.text_input("Company website *", placeholder="https://example.com")
        industry = st.text_input("Industry (optional)")
        meeting_date = st.text_input("Meeting date (optional)", placeholder="YYYY-MM-DD")
        notes = st.text_area("Notes (optional)")
        submitted = st.form_submit_button("Research company", type="primary")
    if submitted:
        if not secret("GROQ_API_KEY"):
            st.error("GROQ_API_KEY is not configured. Add it to .env or Streamlit secrets.")
            return
        try:
            offerings_file = Path(__file__).parent / "offerings.yaml"
            offerings = yaml.safe_load(offerings_file.read_text(encoding="utf-8")).get("offerings", [])
            progress = st.empty()
            report = run_research({"company_name": company, "website": website, "industry": industry or None, "meeting_date": meeting_date or None, "notes": notes or None}, progress=progress.info, offerings=offerings)
            progress.empty()
            saved_id = store.save(report) if store.enabled and report.get("status") != "incomplete" else None
            st.session_state["report"] = report
            st.session_state["report_id"] = saved_id
        except Exception as exc:
            logger.warning("Research workflow failed: %s", type(exc).__name__)
            st.error("Research could not be completed. Please try again later.")
    if "report" in st.session_state:
        saved_id = st.session_state.get("report_id")
        if st.session_state["report"].get("status") != "incomplete" and store.enabled and not saved_id:
            saved_id = store.save(st.session_state["report"])
            st.session_state["report_id"] = saved_id
        render_report(st.session_state["report"], saved_id, store.enabled)


if __name__ == "__main__":
    main()

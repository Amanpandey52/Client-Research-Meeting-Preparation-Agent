import base64
from datetime import date

import pytest

from src import emailer
from src.emailer import EmailError, build_email, send_brief, validate_recipient

REPORT = {
    "company_name": "Acme <script>", "website": "https://acme.example", "meeting_date": "2026-12-20", "status": "complete",
    "executive_summary": "Acme makes <b>tools</b> [S1].",
    "key_insights": [{"text": "Large customer base", "evidence_source_ids": ["S1"]}],
    "use_cases": [{"title": "Support agent", "proposed_solution": "Agentic support", "offering_match": "FluidicUX - Agentic Execution: fits"},
                  {"title": "Forecasting", "proposed_solution": "Models", "offering_match": "No confirmed offering match"}],
    "discovery_questions": ["What channels matter?"], "talking_points": ["Trust-first AI"],
}


class FakeResponse:
    def __init__(self, status=201, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, response=None):
        self.calls, self.response = [], response or FakeResponse()

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


@pytest.fixture(autouse=True)
def email_env(monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    monkeypatch.setenv("EMAIL_SENDER", "agent@example.com")
    monkeypatch.delenv("EMAIL_ALLOWED_DOMAINS", raising=False)


def test_email_escapes_ai_text_and_drops_citations():
    subject, html = build_email(REPORT, share_url="https://app.example?report=abc", morning=True)
    assert subject == "Meeting brief: Acme <script> (today)"
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "<b>tools</b>" not in html and "[S1]" not in html
    assert "FluidicUX" in html and "No confirmed offering match" not in html
    assert "https://app.example?report=abc" in html


def test_send_brief_posts_to_brevo_with_pdf_attachment():
    session = FakeSession()
    send_brief(REPORT, "me@example.com", pdf_bytes=b"%PDF-1.4", session=session)
    url, kwargs = session.calls[0]
    assert url == emailer.BREVO_URL and kwargs["headers"]["api-key"] == "test-key"
    payload = kwargs["json"]
    assert payload["to"] == [{"email": "me@example.com"}] and payload["sender"]["email"] == "agent@example.com"
    assert payload["attachment"][0]["name"] == "Acme_script_brief.pdf"
    assert base64.b64decode(payload["attachment"][0]["content"]) == b"%PDF-1.4"


def test_brevo_refusal_raises_safe_error():
    with pytest.raises(EmailError, match="401"):
        send_brief(REPORT, "me@example.com", session=FakeSession(FakeResponse(401, {"message": "Key not found"})))


def test_recipient_validation_and_domain_allow_list(monkeypatch):
    with pytest.raises(EmailError):
        validate_recipient("not-an-email")
    monkeypatch.setenv("EMAIL_ALLOWED_DOMAINS", "nagarro.com")
    assert validate_recipient(" me@nagarro.com ") == "me@nagarro.com"
    with pytest.raises(EmailError, match="nagarro.com"):
        validate_recipient("someone@gmail.com")
    # Full addresses and mixed lists are accepted too.
    monkeypatch.setenv("EMAIL_ALLOWED_DOMAINS", "191200116025@asoit.edu.in, hotmail.com")
    assert validate_recipient("191200116025@asoit.edu.in")
    assert validate_recipient("pandeyaman04@hotmail.com")
    with pytest.raises(EmailError):
        validate_recipient("other@asoit.edu.in")


def test_missing_configuration_is_reported(monkeypatch):
    monkeypatch.delenv("BREVO_API_KEY")
    with pytest.raises(EmailError, match="not configured"):
        send_brief(REPORT, "me@example.com", session=FakeSession())


def test_morning_job_sends_due_emails_and_records_failures():
    from scripts.send_scheduled_emails import run

    class FakeStore:
        enabled = True

        def __init__(self):
            self.marked = []

        def due_emails(self, today):
            assert today == date(2026, 12, 20)
            return [{"id": 1, "report_id": "r1", "recipient": "a@example.com"},
                    {"id": 2, "report_id": "missing", "recipient": "b@example.com"}]

        def get(self, report_id):
            return REPORT if report_id == "r1" else None

        def mark_email(self, email_id, error=None):
            self.marked.append((email_id, error))

    sent = []
    store = FakeStore()
    code = run(store=store, send=lambda report, to, **kw: sent.append((to, kw["morning"], kw["pdf_bytes"][:4])), today=date(2026, 12, 20))
    assert sent == [("a@example.com", True, b"%PDF")]
    assert store.marked == [(1, None), (2, "Report no longer exists")]
    assert code == 1  # one failure is reported to GitHub Actions

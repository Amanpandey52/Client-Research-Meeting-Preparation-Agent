import pytest
from src.security import validate_public_url
from src.models import validate_brief
from src.storage import ReportStore
from src.pdf import build_pdf
from src.workflow import run_research
from src.llm import GroqClient, GroqCapacityLimiter
from src.research import SearchProvider, deduplicate_sources


def test_url_blocks_private():
    with pytest.raises(ValueError):
        validate_public_url("http://127.0.0.1")


def test_brief_requires_existing_source_ids():
    data = {"company_name":"Acme", "website":"https://example.com", "executive_summary":"Summary", "use_cases":[{"title":str(i),"business_problem":"x","proposed_solution":"x","client_fit":"x","expected_value":"x","complexity":"x","offering_match":"No confirmed offering match","evidence_source_ids":["S404"]} for i in range(3)]}
    with pytest.raises(ValueError):
        validate_brief(data)


def test_brief_normalizes_nullable_and_comma_separated_source_ids():
    data={"company_name":"Acme", "website":"https://example.com", "executive_summary":"Acme makes equipment [S1].",
          "sources":[{"id":"S1","title":"Source","url":"https://example.com/source"}],
          "competitors":[{"name":"Peer","reason_comparable":"Same sector","source_ids":None}],
          "key_insights":[{"text":"Equipment maker","evidence_source_ids":"S1, S1"}],
          "use_cases":[{"title":f"Idea {i}","business_problem":"Manual process","proposed_solution":"Explore automation","client_fit":"Discuss with client","expected_value":"Measure at baseline","complexity":"Medium","offering_match":"No confirmed offering match","evidence_source_ids":"S1"} for i in range(3)]}
    brief=validate_brief(data)
    assert brief.competitors == []
    assert brief.use_cases[0].evidence_source_ids == ["S1"]
    assert "invalid citations or required fields" in brief.gaps[0]


def test_brief_omits_claim_with_unknown_citation_but_keeps_supported_claims():
    data={"company_name":"Acme", "website":"https://example.com",
          "executive_summary":"Unsupported statement [S404]. Supported equipment maker [S1].",
          "sources":[{"id":"S1","title":"Source","url":"https://example.com/source"}],
          "key_insights":[{"text":"Supported equipment maker","evidence_source_ids":["S1","S404"]}],
          "use_cases":[{"title":f"Idea {i}","business_problem":"Manual process","proposed_solution":"Explore automation","client_fit":"Discuss with client","expected_value":"Measure at baseline","complexity":"Medium","offering_match":"No confirmed offering match","evidence_source_ids":["S1","S404"]} for i in range(3)]}
    brief=validate_brief(data)
    assert brief.executive_summary == "Supported equipment maker [S1]."
    assert brief.use_cases[0].evidence_source_ids == ["S1"]


class FakeQuery:
    def __init__(self, client): self.client=client
    def insert(self, value): self.client.row=value; return self
    def select(self, *_): return self
    def eq(self, *_): return self
    def maybe_single(self): return self
    def execute(self): return type("R", (), {"data": {"report": self.client.row["report"]} if self.client.row else None})()

class FakeSupabase:
    def table(self, _): return FakeQuery(self)


def test_store_mock_supabase():
    store=ReportStore(client=FakeSupabase())
    report={"company_name":"Acme"}
    key=store.save(report)
    assert len(key) > 40
    assert store.get(key)==report


def test_incomplete_cannot_be_shared_or_exported():
    incomplete={"status":"incomplete", "company_name":"Acme"}
    store=ReportStore(client=FakeSupabase())
    with pytest.raises(ValueError): store.save(incomplete)
    with pytest.raises(ValueError): build_pdf(incomplete)


class FakeSearch:
    def search(self, query, max_results=5):
        return [{"title":"Evidence result", "href":"https://example.org/about", "body":"Company makes industrial equipment."}]

class FakeLLM:
    def json_completion(self, *_args, **_kwargs):
        return {"executive_summary":"Acme makes industrial equipment [S1].", "key_insights":["The company makes equipment [S1]."], "competitors":[], "recent_news":[], "current_ai_work":[], "use_cases":[{"title":f"Idea {i}","business_problem":"Manual process hypothesis.","proposed_solution":"Explore assisted automation.","client_fit":"Discuss with client.","expected_value":"Measure during discovery.","complexity":"Medium","offering_match":"No confirmed offering match","evidence_source_ids":["S1"],"assumptions":["Hypothesis"]} for i in range(3)], "discovery_questions":["Which workflows matter most?"], "talking_points":[]}


def test_workflow_end_to_end_mocked():
    class SequencedLLM:
        def __init__(self): self.calls=0
        def json_completion(self, *_args, **_kwargs):
            self.calls += 1
            outputs=[{"facts":[{"text":"Acme makes equipment","source_ids":["S1"]}]}, {"competitors":[]}, {"news":[]}, {"use_cases":[{"title":f"Idea {i}","business_problem":"Manual process hypothesis.","proposed_solution":"Explore assisted automation.","client_fit":"Discuss with client.","expected_value":"Measure during discovery.","complexity":"Medium","offering_match":"No confirmed offering match","evidence_source_ids":["S1"],"assumptions":["Hypothesis"]} for i in range(3)]}, {"executive_summary":"Acme makes equipment [S1].","key_insights":[{"text":"Acme makes equipment","evidence_source_ids":["S1"]}],"current_ai_work":[],"discovery_questions":["Which workflows matter most?"],"talking_points":[]}]
            return outputs[self.calls-1]
    report=run_research({"company_name":"Acme","website":"https://example.com"}, search=FakeSearch(), fetcher=lambda _:"Acme makes industrial equipment and serves manufacturing customers with a broad portfolio of production systems and support services.", llm=SequencedLLM())
    assert len(report["use_cases"])==3 and report["status"] == "complete"
    assert report["sources"][0]["id"]=="S1"
    # Run diagnostics are not part of the brief.
    assert not {"ai_token_counts", "tavily_credits_used", "total_searches", "pages_extracted", "gaps"} & set(report)


def test_token_limiter_never_reserves_over_limit():
    limiter=GroqCapacityLimiter(limit=5500)
    limiter.acquire(5400)
    assert sum(n for _,n in limiter._events) <= 5500


class FakeGroq:
    def __init__(self, exceptions): self.exceptions=list(exceptions); self.prompts=[]
    @property
    def chat(self): return self
    @property
    def completions(self): return self
    def create(self, **kwargs):
        self.prompts.append(kwargs)
        if self.exceptions: raise self.exceptions.pop(0)
        return type("R", (), {"choices":[type("C", (), {"message":type("M", (), {"content":"{}"})()})()]})()


def test_413_shrinks_and_retries():
    error=RuntimeError("too large"); error.status_code=413
    client=FakeGroq([error])
    groq=GroqClient(client=client, limiter=GroqCapacityLimiter(8000))
    assert groq.json_completion("system", "x"*10000, max_tokens=500) == {}
    assert len(client.prompts)==2
    assert len(client.prompts[1]["messages"][1]["content"]) < len(client.prompts[0]["messages"][1]["content"])


def test_groq_legacy_sdk_receives_reasoning_options_via_extra_body():
    client=FakeGroq([])
    GroqClient(client=client, limiter=GroqCapacityLimiter(8000)).json_completion("system", "small", max_tokens=200)
    assert client.prompts[0]["extra_body"] == {"reasoning_effort":"low", "include_reasoning":False}


def test_truncated_json_response_retries_with_more_completion_room():
    class TruncatingGroq:
        def __init__(self): self.prompts=[]; self.calls=0
        @property
        def chat(self): return self
        @property
        def completions(self): return self
        def create(self, **kwargs):
            self.prompts.append(kwargs); self.calls += 1
            content = "{" if self.calls == 1 else "{}"
            finish_reason = "length" if self.calls == 1 else "stop"
            message=type("M", (), {"content":content})()
            choice=type("C", (), {"message":message,"finish_reason":finish_reason})()
            return type("R", (), {"choices":[choice]})()
    client=TruncatingGroq()
    groq=GroqClient(client=client, limiter=GroqCapacityLimiter(8000))
    assert groq.json_completion("system", "small", max_tokens=500) == {}
    assert len(client.prompts)==2
    assert client.prompts[1]["max_completion_tokens"] > client.prompts[0]["max_completion_tokens"]


def test_429_honors_retry_after(monkeypatch):
    import src.llm as llm_module
    error=RuntimeError("rate limited"); error.status_code=429
    error.response=type("Response", (), {"headers":{"retry-after":"0"}})()
    client=FakeGroq([error]); sleeps=[]
    monkeypatch.setattr(llm_module.time, "sleep", lambda seconds: sleeps.append(seconds))
    GroqClient(client=client, limiter=GroqCapacityLimiter(8000)).json_completion("system", "small", max_tokens=200)
    assert sleeps == [0.0]


def test_search_limit_and_cache(monkeypatch):
    import src.research as research
    class FakeResponse:
        status_code=200
        def raise_for_status(self): pass
        def json(self): return {"results":[{"title":"A","url":"https://a.example/x","content":"Some useful source text."}],"usage":{"credits":1}}
    monkeypatch.setattr(research.requests, "post", lambda *a,**k: FakeResponse())
    provider=SearchProvider(tavily_api_key="fake", max_searches=1)
    assert provider.search("query") == provider.search("query")
    assert provider.tavily_credits_used == 1
    with pytest.raises(RuntimeError): provider.search("another")


def test_incomplete_report_has_no_placeholders_and_retry_sources():
    class BrokenLLM:
        def json_completion(self, *_a, **_k): raise RuntimeError("secret org id and raw error")
    report=run_research({"company_name":"Acme","website":"https://example.com"}, search=FakeSearch(), fetcher=lambda _:"Acme makes industrial equipment and serves manufacturing customers with a broad portfolio of production systems and support services.", llm=BrokenLLM())
    assert report["status"] == "incomplete" and report["use_cases"] == []
    assert report["ai_failure_stage"] == "client facts"
    assert "Discovery-led" not in str(report) and report["retry_sources"]
    assert not {"ai_token_counts", "tavily_credits_used", "total_searches", "pages_extracted", "gaps"} & set(report)


def test_ssl_page_extract_failure_keeps_search_snippet_for_ai():
    import requests
    class SSLSearch:
        max_pages=20
        pages_attempted=0
        pages_extracted=0
        search_count=0
        tavily_calls=0
        tavily_credits_used=0
        def extract(self, _url, limit=5000):
            self.pages_attempted += 1
            raise requests.exceptions.SSLError("certificate check failed")
        def search(self, *_args, **_kwargs):
            self.search_count += 1
            return [{"title":"Acme company profile", "url":"https://example.org/acme", "snippet":"Acme manufactures industrial equipment for global production customers and provides maintenance services."}]
        def search_metrics(self):
            return {"tavily_credits_used":0,"tavily_searches":0,"total_searches":self.search_count,"pages_extracted":0,"pages_attempted":self.pages_attempted}
    llm=FakeLLM()
    report=run_research({"company_name":"Acme","website":"https://example.com"}, search=SSLSearch(), llm=llm)
    assert report["status"] == "complete"
    assert report["sources"][0]["snippet"].startswith("Acme manufactures industrial equipment")


def test_duplicate_and_regional_sources_collapse():
    sources=[{"title":"About Acme","url":"https://news.example.com/us/about"},
             {"title":"About Acme","url":"https://news.example.com/uk/about"},
             {"title":"Another story","url":"https://news.example.com/story"},
             {"title":"Third story","url":"https://news.example.com/third"}]
    assert len(deduplicate_sources(sources, "https://acme.example")) == 2

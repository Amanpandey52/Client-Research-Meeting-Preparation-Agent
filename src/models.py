from typing import List, Optional, Any
from pydantic import BaseModel, Field, HttpUrl, field_validator
import re


class ResearchInput(BaseModel):
    company_name: str = Field(min_length=2, max_length=120)
    website: str
    industry: Optional[str] = None
    meeting_date: Optional[str] = None
    notes: Optional[str] = None

    @field_validator("website")
    @classmethod
    def valid_website(cls, value):
        from .security import validate_public_url
        return validate_public_url(value)


class Source(BaseModel):
    id: str
    title: str
    url: str
    snippet: str = ""
    date: Optional[str] = None
    category: str = "company"


class UseCase(BaseModel):
    title: str
    business_problem: str
    proposed_solution: str
    client_fit: str
    expected_value: str
    complexity: str
    offering_match: str
    evidence_source_ids: List[str] = Field(default_factory=list)
    assumptions: List[str] = Field(default_factory=list)


class Brief(BaseModel):
    company_name: str
    website: str
    executive_summary: str = Field(min_length=1)
    key_insights: List[Any] = Field(default_factory=list)
    competitors: List[dict] = Field(default_factory=list)
    recent_news: List[dict] = Field(default_factory=list)
    current_ai_work: List[Any] = Field(default_factory=list)
    use_cases: List[UseCase] = Field(default_factory=list)
    discovery_questions: List[str] = Field(default_factory=list)
    talking_points: List[str] = Field(default_factory=list)
    sources: List[Source] = Field(default_factory=list)
    gaps: List[str] = Field(default_factory=list)
    meeting_date: Optional[str] = None
    tavily_credits_used: int = 0
    tavily_searches: int = 0
    total_searches: int = 0
    pages_extracted: int = 0
    pages_attempted: int = 0
    status: str = "complete"
    retry_request: Optional[dict] = None
    retry_sources: Optional[list] = None
    ai_token_counts: List[dict] = Field(default_factory=list)

    @field_validator("use_cases")
    @classmethod
    def use_case_count(cls, value):
        if not 3 <= len(value) <= 5:
            raise ValueError("Brief must contain 3 to 5 use cases")
        return value

    @field_validator("sources")
    @classmethod
    def cited_sources_exist(cls, value, info):
        # Cross-field validation is performed by validate_brief below.
        return value


def validate_brief(data: dict) -> Brief:
    # Normalize citation shapes, then remove claims whose citations do not map
    # to collected sources. This keeps a bad citation from invalidating every
    # otherwise supported section of the report.
    def source_ids(value):
        if value is None:
            return []
        if isinstance(value, str):
            return list(dict.fromkeys(re.findall(r"\bS\d+\b", value.upper())))
        if isinstance(value, (list, tuple, set)):
            return list(dict.fromkeys(
                token
                for item in value
                if isinstance(item, (str, int))
                for token in re.findall(r"\bS\d+\b", str(item).upper())
            ))
        return []

    normalized = dict(data)
    raw_sources = normalized.get("sources")
    if not isinstance(raw_sources, list):
        raw_sources = []
        normalized["sources"] = raw_sources
    valid_ids = {str(item.get("id")) for item in raw_sources if isinstance(item, dict) and item.get("id")}
    citation_issue = False

    def keep_valid_ids(value):
        nonlocal citation_issue
        found = source_ids(value)
        valid = [item for item in found if item in valid_ids]
        if len(valid) != len(found):
            citation_issue = True
        return valid

    def clean_text(value, require_citation=False):
        nonlocal citation_issue
        if not isinstance(value, str):
            return ""
        # Normalise "[ S5 ]" / "[s5]" to "[S5]" so citations are recognised everywhere.
        value = re.sub(r"\[\s*[sS](\d+)\s*\]", r"[S\1]", value)
        found = source_ids(value)
        valid = keep_valid_ids(found)
        if found and not valid:
            return ""
        if require_citation and not valid:
            citation_issue = True
            return ""
        for source_id in found:
            if source_id not in valid_ids:
                value = re.sub(rf"\[{source_id}\]", "", value, flags=re.I)
        return re.sub(r"\s+", " ", value).strip()

    def as_text(value):
        if isinstance(value, str):
            return clean_text(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(value)
        if isinstance(value, list):
            return "; ".join(part for part in (as_text(item) for item in value) if part)
        if isinstance(value, dict):
            for key in ("text", "value", "description", "name"):
                if value.get(key) is not None:
                    return as_text(value[key])
        return ""

    # Only list-shaped fields are passed to Pydantic; a scalar question or
    # talking point is safely promoted to a one-item list.
    for field in ("key_insights", "competitors", "recent_news", "current_ai_work", "use_cases", "discovery_questions", "talking_points", "gaps"):
        value = normalized.get(field)
        if value is None:
            normalized[field] = []
        elif isinstance(value, str) and field in ("discovery_questions", "talking_points"):
            normalized[field] = [value]
        elif not isinstance(value, list):
            normalized[field] = []
        elif field in ("discovery_questions", "talking_points"):
            normalized[field] = [
                item if isinstance(item, str) else item.get("text")
                for item in value
                if isinstance(item, str) or (isinstance(item, dict) and isinstance(item.get("text"), str))
            ]

    for field in ("use_cases", "competitors", "recent_news", "key_insights", "current_ai_work"):
        entries = normalized.get(field)
        if not isinstance(entries, list):
            continue
        normalized_entries = []
        for entry in entries:
            if not isinstance(entry, dict):
                if field in ("key_insights", "current_ai_work") and isinstance(entry, str):
                    text = clean_text(entry, require_citation=True)
                    if text:
                        normalized_entries.append(text)
                elif field in ("key_insights", "current_ai_work"):
                    normalized_entries.append(entry)
                continue
            entry = dict(entry)
            if field == "use_cases":
                cited = keep_valid_ids(entry.get("evidence_source_ids") or entry.get("source_ids"))
                entry["evidence_source_ids"] = cited
                if entry.get("assumptions") is None:
                    entry["assumptions"] = []
                elif isinstance(entry.get("assumptions"), str):
                    entry["assumptions"] = [entry["assumptions"]]
                elif not isinstance(entry.get("assumptions"), list):
                    entry["assumptions"] = []
                else:
                    entry["assumptions"] = [as_text(item) for item in entry["assumptions"] if as_text(item)]
                for key in ("title", "business_problem", "proposed_solution", "client_fit", "expected_value", "complexity", "offering_match"):
                    entry[key] = as_text(entry.get(key))
                if not all(entry.get(key) for key in ("title", "business_problem", "proposed_solution", "client_fit", "expected_value", "complexity", "offering_match")):
                    citation_issue = True
                    continue
                if not cited:
                    citation_issue = True
                    continue
            elif field in ("competitors", "recent_news"):
                cited = keep_valid_ids(entry.get("evidence_source_ids") or entry.get("source_ids"))
                if not cited:
                    citation_issue = True
                    continue
                if "source_ids" in entry:
                    entry["source_ids"] = cited
                if "evidence_source_ids" in entry:
                    entry["evidence_source_ids"] = cited
                elif "source_ids" not in entry:
                    entry["source_ids"] = cited
                for key, value in list(entry.items()):
                    if isinstance(value, str):
                        entry[key] = clean_text(value)
            else:
                cited = keep_valid_ids(entry.get("evidence_source_ids"))
                entry["evidence_source_ids"] = cited
                if not cited:
                    citation_issue = True
                    continue
                for key, value in list(entry.items()):
                    if isinstance(value, str):
                        entry[key] = clean_text(value)
            normalized_entries.append(entry)
        normalized[field] = normalized_entries

    def summary_text(value):
        # The model sometimes returns the summary as {text, evidence_source_ids}
        # or as a list of such bullets/strings instead of a plain string.
        if isinstance(value, str):
            return value
        if isinstance(value, list):
            return " ".join(part for part in (summary_text(item) for item in value) if part)
        if isinstance(value, dict):
            text = value.get("text") or value.get("summary") or value.get("value") or ""
            if not isinstance(text, str):
                text = summary_text(text)
            ids = [i for i in source_ids(value.get("evidence_source_ids") or value.get("source_ids")) if f"[{i}]" not in text]
            if text and ids:
                text = text.rstrip() + " " + " ".join(f"[{i}]" for i in ids)
            return text
        return ""

    summary = summary_text(normalized.get("executive_summary"))
    sentences = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", summary):
        text = clean_text(sentence)
        if text:
            sentences.append(text)
    normalized["executive_summary"] = " ".join(sentences)

    if not normalized.get("executive_summary"):
        # Fall back to cited insights, then cited AI-work items.
        insight_lines = []
        for item in list(normalized.get("key_insights", [])) + list(normalized.get("current_ai_work", [])):
            if isinstance(item, dict) and item.get("text") and item.get("evidence_source_ids"):
                cited = " ".join(f"[{source_id}]" for source_id in item["evidence_source_ids"])
                insight_lines.append(f"{item['text']} {cited}")
            elif isinstance(item, str) and item.strip():
                insight_lines.append(item.strip())
        normalized["executive_summary"] = " ".join(insight_lines[:2])
        if normalized["executive_summary"]:
            citation_issue = True

    if citation_issue:
        gaps = normalized.setdefault("gaps", [])
        note = "AI claims with invalid citations or required fields were omitted"
        if note not in gaps:
            gaps.append(note)

    brief = Brief.model_validate(normalized)
    ids = {source.id for source in brief.sources}
    inline_citations = set(re.findall(r"\[(S\d+)\]", brief.executive_summary))
    if inline_citations - ids:
        raise ValueError(f"Unknown source IDs: {sorted(inline_citations - ids)}")
    for use_case in brief.use_cases:
        missing = set(use_case.evidence_source_ids) - ids
        if missing:
            raise ValueError(f"Unknown source IDs: {sorted(missing)}")
    for section in (brief.competitors, brief.recent_news):
        for item in section:
            missing = set(source_ids(item.get("evidence_source_ids")) or source_ids(item.get("source_ids"))) - ids
            if missing:
                raise ValueError(f"Unknown source IDs: {sorted(missing)}")
    for section in (brief.key_insights, brief.current_ai_work):
        for item in section:
            if isinstance(item, dict):
                missing = set(source_ids(item.get("evidence_source_ids"))) - ids
                if missing:
                    raise ValueError(f"Unknown source IDs: {sorted(missing)}")
    return brief

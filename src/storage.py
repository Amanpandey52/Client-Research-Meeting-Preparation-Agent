import os
import re
import secrets


class ReportStore:
    def __init__(self, url=None, key=None, client=None):
        self.url = url or os.getenv("SUPABASE_URL")
        self.key = key or os.getenv("SUPABASE_SECRET_KEY")
        if self.url:
            # Accept the REST endpoint as well as the project URL; the client adds /rest/v1 itself.
            self.url = re.sub(r"/rest/v1/?$", "", self.url.strip()).rstrip("/")
        self.client = client
        if self.client is None and self.url and self.key:
            from supabase import create_client
            self.client = create_client(self.url, self.key)

    @property
    def enabled(self):
        return self.client is not None

    def save(self, report: dict):
        if report.get("status") == "incomplete":
            raise ValueError("Incomplete reports cannot be shared")
        if not self.enabled:
            return None
        report_id = secrets.token_urlsafe(32)
        self.client.table("reports").insert({"id": report_id, "report": report}).execute()
        return report_id

    def get(self, report_id: str):
        if not self.enabled:
            return None
        response = self.client.table("reports").select("report").eq("id", report_id).maybe_single().execute()
        return response.data["report"] if response.data else None

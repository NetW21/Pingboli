from typing import Any, Callable, Dict, List, Optional
import time

import httpx

from backend.config import PRIORITY_MAP, Settings
from backend.tickets.base import ProviderError, TicketProvider, request_with_retry, validate_http_url


def _adf_document(text: str) -> Dict[str, Any]:
    lines = [ln for ln in (text or "").splitlines() if ln.strip()] or [text or "PingBoli NOC incident"]
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": line}],
            }
            for line in lines
        ],
    }


class JiraProvider(TicketProvider):
    name = "jira"

    def __init__(
        self,
        settings: Settings,
        client: Optional[httpx.Client] = None,
        backoff_base_sec: float = 0.25,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.settings = settings
        self.base_url = validate_http_url(settings.jira_base_url)
        self.email = settings.jira_email
        self.api_token = settings.jira_api_token
        self.project_key = settings.jira_project_key
        self.issue_type = settings.jira_issue_type
        self.client = client
        self.backoff_base_sec = backoff_base_sec
        self.sleep_fn = sleep_fn
        self.secrets = settings.secret_values()

    def _ensure_configured(self) -> None:
        if not self.base_url or not self.email or not self.api_token:
            raise ProviderError(
                "Jira credentials (JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN) are not configured.",
                provider=self.name,
                status_code=401,
                retryable=False,
            )

    def _headers(self, idempotency_key: Optional[str] = None) -> Dict[str, str]:
        hdrs = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            hdrs["Idempotency-Key"] = idempotency_key
        return hdrs

    def _priority_name(self, priority: str) -> str:
        entry = PRIORITY_MAP.get(priority.upper(), PRIORITY_MAP["P2"])
        return str(entry["jira"])

    def create_ticket(
        self,
        device: str,
        summary: str,
        priority: str,
        details: str = "",
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._ensure_configured()
        desc_text = details or f"Device: {device}\nSummary: {summary}\nPriority: {priority}"
        payload = {
            "fields": {
                "project": {"key": self.project_key},
                "summary": f"[{device}] {summary}"[:250],
                "issuetype": {"name": self.issue_type},
                "priority": {"name": self._priority_name(priority)},
                "description": _adf_document(desc_text),
            }
        }
        res = request_with_retry(
            self.client,
            self.name,
            "POST",
            f"{self.base_url}/rest/api/3/issue",
            headers=self._headers(idempotency_key),
            auth=(self.email, self.api_token),
            json_body=payload,
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        data = res["data"]
        issue_key = str(data.get("key") or data.get("id") or "")
        return {
            "id": issue_key,
            "external_id": issue_key,
            "url": f"{self.base_url}/browse/{issue_key}" if issue_key else "",
            "provider": self.name,
            "request_id": res["request_id"],
            "latency_ms": res["latency_ms"],
            "priority": priority,
            "status": "OPEN",
        }

    def set_priority(
        self,
        ticket_id: str,
        priority: str,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._ensure_configured()
        payload = {
            "fields": {
                "priority": {"name": self._priority_name(priority)},
            }
        }
        res = request_with_retry(
            self.client,
            self.name,
            "PUT",
            f"{self.base_url}/rest/api/3/issue/{ticket_id}",
            headers=self._headers(idempotency_key),
            auth=(self.email, self.api_token),
            json_body=payload,
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        return {
            "ok": True,
            "id": ticket_id,
            "priority": priority,
            "url": f"{self.base_url}/browse/{ticket_id}",
            "provider": self.name,
            "request_id": res["request_id"],
            "latency_ms": res["latency_ms"],
        }

    def add_note(
        self,
        ticket_id: str,
        note: str,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._ensure_configured()
        payload = {"body": _adf_document(note)}
        res = request_with_retry(
            self.client,
            self.name,
            "POST",
            f"{self.base_url}/rest/api/3/issue/{ticket_id}/comment",
            headers=self._headers(idempotency_key),
            auth=(self.email, self.api_token),
            json_body=payload,
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        return {
            "ok": True,
            "id": ticket_id,
            "comment_id": str(res["data"].get("id", "")),
            "provider": self.name,
            "request_id": res["request_id"],
            "latency_ms": res["latency_ms"],
        }

    def get_ticket(self, ticket_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_configured()
        res = request_with_retry(
            self.client,
            self.name,
            "GET",
            f"{self.base_url}/rest/api/3/issue/{ticket_id}",
            headers=self._headers(),
            auth=(self.email, self.api_token),
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        d = res["data"]
        fields = d.get("fields", {})
        key = str(d.get("key") or ticket_id)
        return {
            "id": key,
            "summary": fields.get("summary", ""),
            "priority": (fields.get("priority") or {}).get("name", ""),
            "status": (fields.get("status") or {}).get("name", ""),
            "url": f"{self.base_url}/browse/{key}",
            "provider": self.name,
            "request_id": res["request_id"],
            "latency_ms": res["latency_ms"],
        }

    def list_open(self) -> List[Dict[str, Any]]:
        self._ensure_configured()
        jql = f"project = {self.project_key} AND statusCategory != Done ORDER BY created DESC"
        res = request_with_retry(
            self.client,
            self.name,
            "GET",
            f"{self.base_url}/rest/api/3/search/jql",
            headers=self._headers(),
            auth=(self.email, self.api_token),
            params={"jql": jql, "maxResults": 20, "fields": "summary,priority,status"},
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        issues = res["data"].get("issues", [])
        out: List[Dict[str, Any]] = []
        for item in issues:
            fields = item.get("fields", {})
            key = str(item.get("key", ""))
            out.append(
                {
                    "id": key,
                    "summary": fields.get("summary", ""),
                    "priority": (fields.get("priority") or {}).get("name", ""),
                    "status": (fields.get("status") or {}).get("name", ""),
                    "url": f"{self.base_url}/browse/{key}" if key else "",
                    "provider": self.name,
                }
            )
        return out

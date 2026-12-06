import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from backend.config import PRIORITY_MAP, Settings
from backend.tickets.base import ProviderError, TicketProvider, request_with_retry, validate_http_url


class ServiceNowProvider(TicketProvider):
    name = "servicenow"

    def __init__(
        self,
        settings: Settings,
        client: Optional[httpx.Client] = None,
        backoff_base_sec: float = 0.25,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.settings = settings
        self.base_url = validate_http_url(settings.servicenow_instance_url)
        self.username = settings.servicenow_username
        self.password = settings.servicenow_password
        self.oauth_token = settings.servicenow_oauth_token
        self.caller_id = settings.servicenow_caller_id
        self.assignment_group = settings.servicenow_assignment_group
        self.client = client
        self.backoff_base_sec = backoff_base_sec
        self.sleep_fn = sleep_fn
        self.secrets = settings.secret_values()

    def _ensure_configured(self) -> None:
        has_auth = bool(self.oauth_token) or (bool(self.username) and bool(self.password))
        if not self.base_url or not has_auth:
            raise ProviderError(
                "ServiceNow credentials (SERVICENOW_INSTANCE_URL and Basic/OAuth credentials) are not configured.",
                provider=self.name,
                status_code=401,
                retryable=False,
            )

    def _auth_and_headers(self, idempotency_key: Optional[str] = None) -> Tuple[Optional[Tuple[str, str]], Dict[str, str]]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            headers["X-Idempotency-Key"] = idempotency_key
        if self.oauth_token:
            headers["Authorization"] = f"Bearer {self.oauth_token}"
            return None, headers
        return (self.username, self.password), headers

    def _sn_impact_urgency(self, priority: str) -> Dict[str, str]:
        entry = PRIORITY_MAP.get(priority.upper(), PRIORITY_MAP["P2"])
        sn = entry["servicenow"]
        return {"impact": str(sn["impact"]), "urgency": str(sn["urgency"])}

    def _resolve_sys_id(self, ticket_id: str) -> str:
        # 32-char hex sys_id can be used directly; INC numbers are resolved via query
        clean = (ticket_id or "").strip()
        if len(clean) == 32 and all(c in "0123456789abcdefABCDEF" for c in clean):
            return clean
        auth, headers = self._auth_and_headers()
        res = request_with_retry(
            self.client,
            self.name,
            "GET",
            f"{self.base_url}/api/now/table/incident",
            headers=headers,
            auth=auth,
            params={"sysparm_query": f"number={clean}", "sysparm_fields": "sys_id,number", "sysparm_limit": 1},
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        items = res["data"].get("result", [])
        if not items:
            raise ProviderError(
                f"ServiceNow incident {clean} not found.",
                provider=self.name,
                status_code=404,
                request_id=res["request_id"],
                latency_ms=res["latency_ms"],
                retryable=False,
            )
        return str(items[0]["sys_id"])

    def create_ticket(
        self,
        device: str,
        summary: str,
        priority: str,
        details: str = "",
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._ensure_configured()
        auth, headers = self._auth_and_headers(idempotency_key)
        iu = self._sn_impact_urgency(priority)
        payload: Dict[str, Any] = {
            "short_description": f"[{device}] {summary}"[:160],
            "description": details or f"Device: {device}\nSummary: {summary}",
            "impact": iu["impact"],
            "urgency": iu["urgency"],
        }
        if self.caller_id:
            payload["caller_id"] = self.caller_id
        if self.assignment_group:
            payload["assignment_group"] = self.assignment_group

        res = request_with_retry(
            self.client,
            self.name,
            "POST",
            f"{self.base_url}/api/now/table/incident",
            headers=headers,
            auth=auth,
            json_body=payload,
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        record = res["data"].get("result", {})
        sys_id = str(record.get("sys_id", ""))
        number = str(record.get("number") or sys_id)
        return {
            "id": number,
            "external_id": number,
            "sys_id": sys_id,
            "url": f"{self.base_url}/nav_to.do?uri=incident.do?sys_id={sys_id}" if sys_id else "",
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
        sys_id = self._resolve_sys_id(ticket_id)
        auth, headers = self._auth_and_headers(idempotency_key)
        iu = self._sn_impact_urgency(priority)
        res = request_with_retry(
            self.client,
            self.name,
            "PATCH",
            f"{self.base_url}/api/now/table/incident/{sys_id}",
            headers=headers,
            auth=auth,
            json_body={"impact": iu["impact"], "urgency": iu["urgency"]},
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        record = res["data"].get("result", {})
        number = str(record.get("number") or ticket_id)
        return {
            "ok": True,
            "id": number,
            "sys_id": sys_id,
            "priority": priority,
            "url": f"{self.base_url}/nav_to.do?uri=incident.do?sys_id={sys_id}",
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
        sys_id = self._resolve_sys_id(ticket_id)
        auth, headers = self._auth_and_headers(idempotency_key)
        res = request_with_retry(
            self.client,
            self.name,
            "PATCH",
            f"{self.base_url}/api/now/table/incident/{sys_id}",
            headers=headers,
            auth=auth,
            json_body={"work_notes": note},
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        record = res["data"].get("result", {})
        return {
            "ok": True,
            "id": str(record.get("number") or ticket_id),
            "sys_id": sys_id,
            "provider": self.name,
            "request_id": res["request_id"],
            "latency_ms": res["latency_ms"],
        }

    def get_ticket(self, ticket_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_configured()
        sys_id = self._resolve_sys_id(ticket_id)
        auth, headers = self._auth_and_headers()
        res = request_with_retry(
            self.client,
            self.name,
            "GET",
            f"{self.base_url}/api/now/table/incident/{sys_id}",
            headers=headers,
            auth=auth,
            params={"sysparm_display_value": "true"},
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        r = res["data"].get("result", {})
        if not r:
            return None
        sid = str(r.get("sys_id") or sys_id)
        return {
            "id": str(r.get("number") or sid),
            "sys_id": sid,
            "summary": r.get("short_description", ""),
            "priority": r.get("priority", ""),
            "status": r.get("state", ""),
            "url": f"{self.base_url}/nav_to.do?uri=incident.do?sys_id={sid}",
            "provider": self.name,
            "request_id": res["request_id"],
            "latency_ms": res["latency_ms"],
        }

    def list_open(self) -> List[Dict[str, Any]]:
        self._ensure_configured()
        auth, headers = self._auth_and_headers()
        res = request_with_retry(
            self.client,
            self.name,
            "GET",
            f"{self.base_url}/api/now/table/incident",
            headers=headers,
            auth=auth,
            params={
                "sysparm_query": "active=true^ORDERBYDESCsys_created_on",
                "sysparm_limit": 20,
                "sysparm_display_value": "true",
            },
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        rows = res["data"].get("result", [])
        out: List[Dict[str, Any]] = []
        for r in rows:
            sid = str(r.get("sys_id", ""))
            out.append(
                {
                    "id": str(r.get("number") or sid),
                    "sys_id": sid,
                    "summary": r.get("short_description", ""),
                    "priority": r.get("priority", ""),
                    "status": r.get("state", ""),
                    "url": f"{self.base_url}/nav_to.do?uri=incident.do?sys_id={sid}" if sid else "",
                    "provider": self.name,
                }
            )
        return out

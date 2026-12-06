import time
from typing import Any, Callable, Dict, List, Optional

import httpx

from backend.config import PRIORITY_MAP, Settings
from backend.tickets.base import ProviderError, TicketProvider, request_with_retry, validate_http_url


class WebhookProvider(TicketProvider):
    """
    Generic JSON POST webhook stub for plugging in Freshservice, Zendesk, PagerDuty, etc.
    """

    name = "webhook"

    def __init__(
        self,
        settings: Settings,
        client: Optional[httpx.Client] = None,
        backoff_base_sec: float = 0.25,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.settings = settings
        self.webhook_url = validate_http_url(settings.webhook_ticket_url)
        self.auth_token = settings.webhook_auth_token
        self.client = client
        self.backoff_base_sec = backoff_base_sec
        self.sleep_fn = sleep_fn
        self.secrets = settings.secret_values()

    def _ensure_configured(self) -> None:
        if not self.webhook_url:
            raise ProviderError(
                "WEBHOOK_TICKET_URL is not configured.",
                provider=self.name,
                status_code=401,
                retryable=False,
            )

    def _headers(self, idempotency_key: Optional[str] = None) -> Dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    def create_ticket(
        self,
        device: str,
        summary: str,
        priority: str,
        details: str = "",
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._ensure_configured()
        mapped = PRIORITY_MAP.get(priority.upper(), PRIORITY_MAP["P2"])["webhook"]
        res = request_with_retry(
            self.client,
            self.name,
            "POST",
            self.webhook_url,
            headers=self._headers(idempotency_key),
            json_body={
                "action": "create_ticket",
                "device": device,
                "summary": summary,
                "priority": mapped,
                "details": details,
                "idempotency_key": idempotency_key,
            },
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        data = res["data"]
        ext_id = str(data.get("id") or data.get("ticket_id") or "")
        return {
            "id": ext_id,
            "external_id": ext_id,
            "url": str(data.get("url") or ""),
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
        mapped = PRIORITY_MAP.get(priority.upper(), PRIORITY_MAP["P2"])["webhook"]
        res = request_with_retry(
            self.client,
            self.name,
            "POST",
            self.webhook_url,
            headers=self._headers(idempotency_key),
            json_body={
                "action": "set_priority",
                "ticket_id": ticket_id,
                "priority": mapped,
                "idempotency_key": idempotency_key,
            },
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
        res = request_with_retry(
            self.client,
            self.name,
            "POST",
            self.webhook_url,
            headers=self._headers(idempotency_key),
            json_body={
                "action": "add_note",
                "ticket_id": ticket_id,
                "note": note,
                "idempotency_key": idempotency_key,
            },
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        return {
            "ok": True,
            "id": ticket_id,
            "provider": self.name,
            "request_id": res["request_id"],
            "latency_ms": res["latency_ms"],
        }

    def get_ticket(self, ticket_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_configured()
        res = request_with_retry(
            self.client,
            self.name,
            "POST",
            self.webhook_url,
            headers=self._headers(),
            json_body={"action": "get_ticket", "ticket_id": ticket_id},
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        return res["data"] or None

    def list_open(self) -> List[Dict[str, Any]]:
        self._ensure_configured()
        res = request_with_retry(
            self.client,
            self.name,
            "POST",
            self.webhook_url,
            headers=self._headers(),
            json_body={"action": "list_open"},
            timeout_sec=self.settings.ticket_http_timeout_sec,
            max_retries=self.settings.ticket_max_retries,
            backoff_base_sec=self.backoff_base_sec,
            sleep_fn=self.sleep_fn,
            secrets=self.secrets,
        )
        return list(res["data"].get("tickets", []))

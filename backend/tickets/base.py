import time
import uuid
from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, Iterable, List, Optional
from urllib.parse import urlparse

import httpx


def redact_secrets(text: str, secrets: Iterable[str] = ()) -> str:
    if not text:
        return ""
    masked = text
    for sec in secrets:
        if sec and len(sec) >= 4:
            masked = masked.replace(sec, "[REDACTED]")
    return masked


def validate_http_url(url: str) -> str:
    clean = (url or "").strip().rstrip("/")
    if not clean:
        return ""
    parsed = urlparse(clean)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Invalid ticketing provider URL scheme or host: {clean}")
    return clean


class ProviderError(Exception):
    def __init__(
        self,
        message: str,
        provider: str,
        status_code: Optional[int] = None,
        request_id: str = "",
        latency_ms: float = 0.0,
        retryable: bool = True,
    ):
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.status_code = status_code
        self.request_id = request_id
        self.latency_ms = latency_ms
        self.retryable = retryable


class TicketProvider(ABC):
    name: str = "abstract"

    @abstractmethod
    def create_ticket(
        self,
        device: str,
        summary: str,
        priority: str,
        details: str = "",
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create a ticket and return {id, url, provider, request_id, latency_ms, ...}."""

    @abstractmethod
    def set_priority(
        self,
        ticket_id: str,
        priority: str,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Update ticket priority and return metadata including request_id and latency_ms."""

    @abstractmethod
    def add_note(
        self,
        ticket_id: str,
        note: str,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Append a comment / work note to a ticket."""

    @abstractmethod
    def get_ticket(self, ticket_id: str) -> Optional[Dict[str, Any]]:
        """Fetch a single ticket by ID."""

    @abstractmethod
    def list_open(self) -> List[Dict[str, Any]]:
        """List open tickets."""


def request_with_retry(
    client: Optional[httpx.Client],
    provider_name: str,
    method: str,
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    auth: Optional[Any] = None,
    json_body: Optional[Dict[str, Any]] = None,
    params: Optional[Dict[str, Any]] = None,
    timeout_sec: float = 5.0,
    max_retries: int = 2,
    backoff_base_sec: float = 0.25,
    sleep_fn: Callable[[float], None] = time.sleep,
    secrets: Iterable[str] = (),
) -> Dict[str, Any]:
    """
    Executes an HTTP request with a strict timeout (default 5s) and exponential backoff
    on 429, 5xx, and transport timeouts/network errors. Redacts secrets from errors.
    """
    owns_client = client is None
    http_client = client or httpx.Client(timeout=timeout_sec)
    total_attempts = max(1, max_retries + 1)
    t_start = time.perf_counter()
    last_err: Optional[ProviderError] = None

    try:
        for attempt in range(total_attempts):
            req_id = f"req-{uuid.uuid4().hex[:10]}"
            try:
                resp = http_client.request(
                    method=method,
                    url=url,
                    headers=headers,
                    auth=auth,
                    json=json_body,
                    params=params,
                    timeout=timeout_sec,
                )
                latency_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
                header_req_id = (
                    resp.headers.get("x-arequestid")
                    or resp.headers.get("x-sn-request-id")
                    or resp.headers.get("x-request-id")
                    or req_id
                )

                if 200 <= resp.status_code < 300:
                    data: Any = {}
                    if resp.content:
                        try:
                            data = resp.json()
                        except ValueError:
                            data = {"raw": resp.text[:400]}
                    return {
                        "status_code": resp.status_code,
                        "request_id": header_req_id,
                        "latency_ms": latency_ms,
                        "data": data,
                    }

                body_preview = redact_secrets(resp.text[:300], secrets)
                retryable = resp.status_code == 429 or resp.status_code >= 500
                last_err = ProviderError(
                    message=f"{provider_name} HTTP {resp.status_code}: {body_preview}",
                    provider=provider_name,
                    status_code=resp.status_code,
                    request_id=header_req_id,
                    latency_ms=latency_ms,
                    retryable=retryable,
                )
                if not retryable or attempt == total_attempts - 1:
                    raise last_err

                retry_after = resp.headers.get("Retry-After")
                if retry_after and retry_after.isdigit():
                    delay = min(2.0, float(retry_after))
                else:
                    delay = backoff_base_sec * (2 ** attempt)
                sleep_fn(delay)

            except (httpx.TimeoutException, httpx.TransportError) as exc:
                latency_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
                safe_msg = redact_secrets(str(exc), secrets)
                last_err = ProviderError(
                    message=f"{provider_name} request error: {safe_msg}",
                    provider=provider_name,
                    status_code=None,
                    request_id=req_id,
                    latency_ms=latency_ms,
                    retryable=True,
                )
                if attempt == total_attempts - 1:
                    raise last_err
                sleep_fn(backoff_base_sec * (2 ** attempt))

        assert last_err is not None
        raise last_err
    finally:
        if owns_client:
            http_client.close()

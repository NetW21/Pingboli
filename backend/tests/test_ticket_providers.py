import base64
import json
import os
import tempfile
from typing import Any, Dict, List

import httpx
import pytest

from backend.config import PRIORITY_MAP, Settings
from backend.db import Database
from backend.fallback_agent import FallbackTextAgent
from backend.tickets import (
    JiraProvider,
    ProviderError,
    ServiceNowProvider,
    WebhookProvider,
    build_ticket_provider,
)
from backend.tickets.sync_worker import process_sync_queue_once
from backend.tools import ToolExecutor


def _settings(**overrides: Any) -> Settings:
    defaults = dict(
        gemini_api_key="test-gemini-secret-xyz",
        gemini_live_model="",
        gemini_api_version="v1beta",
        gemini_voice_name="Kore",
        db_path=":memory:",
        backend_port=8001,
        price_input_token_per_1m=0.0,
        price_output_token_per_1m=0.0,
        price_audio_input_per_min=0.0,
        price_audio_output_per_min=0.0,
        ticket_provider="mock",
        ticket_http_timeout_sec=5.0,
        ticket_max_retries=2,
        jira_base_url="https://example.atlassian.net",
        jira_email="noc@example.com",
        jira_api_token="jira-secret-token-999",
        jira_project_key="NOC",
        jira_issue_type="Task",
        servicenow_instance_url="https://dev12345.service-now.com",
        servicenow_username="pingboli_svc",
        servicenow_password="sn-password-secret-888",
        servicenow_oauth_token="",
        servicenow_caller_id="caller-sys-id-1",
        servicenow_assignment_group="noc-group-sys-id-2",
        webhook_ticket_url="https://hooks.example.com/tickets",
        webhook_auth_token="webhook-secret-token-777",
    )
    defaults.update(overrides)
    return Settings(**defaults)


def test_central_priority_map():
    assert PRIORITY_MAP["P1"]["jira"] == "Highest"
    assert PRIORITY_MAP["P2"]["jira"] == "High"
    assert PRIORITY_MAP["P3"]["jira"] == "Medium"
    assert PRIORITY_MAP["P4"]["jira"] == "Low"
    assert PRIORITY_MAP["P1"]["servicenow"] == {"impact": "1", "urgency": "1"}
    assert PRIORITY_MAP["P4"]["servicenow"] == {"impact": "3", "urgency": "3"}


# ---------------- JIRA PROVIDER TESTS ----------------


def test_jira_provider_crud_success():
    seen: List[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "POST" and request.url.path == "/rest/api/3/issue":
            body = json.loads(request.content.decode())
            assert body["fields"]["project"]["key"] == "NOC"
            assert body["fields"]["issuetype"]["name"] == "Task"
            assert body["fields"]["priority"]["name"] == "Highest"
            assert body["fields"]["description"]["type"] == "doc"
            assert body["fields"]["description"]["version"] == 1
            assert request.headers.get("Idempotency-Key") == "idem-1"
            expected_auth = base64.b64encode(b"noc@example.com:jira-secret-token-999").decode()
            assert request.headers.get("Authorization") == f"Basic {expected_auth}"
            return httpx.Response(201, json={"id": "10042", "key": "NOC-42"}, headers={"x-arequestid": "jira-req-1"})

        if request.method == "PUT" and request.url.path == "/rest/api/3/issue/NOC-42":
            body = json.loads(request.content.decode())
            assert body["fields"]["priority"]["name"] == "High"
            return httpx.Response(204, headers={"x-arequestid": "jira-req-2"})

        if request.method == "POST" and request.url.path == "/rest/api/3/issue/NOC-42/comment":
            body = json.loads(request.content.decode())
            assert body["body"]["type"] == "doc"
            return httpx.Response(201, json={"id": "c-7"}, headers={"x-arequestid": "jira-req-3"})

        if request.method == "GET" and request.url.path == "/rest/api/3/issue/NOC-42":
            return httpx.Response(
                200,
                json={"key": "NOC-42", "fields": {"summary": "[Fortigate-01] CRC", "priority": {"name": "High"}, "status": {"name": "To Do"}}},
                headers={"x-arequestid": "jira-req-4"},
            )

        if request.method == "GET" and request.url.path == "/rest/api/3/search/jql":
            return httpx.Response(
                200,
                json={"issues": [{"key": "NOC-42", "fields": {"summary": "[Fortigate-01] CRC", "priority": {"name": "High"}, "status": {"name": "To Do"}}}]},
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = JiraProvider(_settings(ticket_provider="jira"), client=client, sleep_fn=lambda _: None)

    created = provider.create_ticket("Fortigate-01", "CRC burst", "P1", idempotency_key="idem-1")
    assert created["id"] == "NOC-42"
    assert created["url"] == "https://example.atlassian.net/browse/NOC-42"
    assert created["request_id"] == "jira-req-1"

    prio = provider.set_priority("NOC-42", "P2")
    assert prio["ok"] is True

    note = provider.add_note("NOC-42", "Replaced LC patch cord")
    assert note["comment_id"] == "c-7"

    fetched = provider.get_ticket("NOC-42")
    assert fetched is not None and fetched["id"] == "NOC-42"
    assert len(provider.list_open()) == 1


@pytest.mark.parametrize("status_code,expected_calls", [(401, 1), (500, 3)])
def test_jira_provider_error_handling_and_redaction(status_code: int, expected_calls: int):
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status_code, text="Failure using jira-secret-token-999")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = JiraProvider(_settings(ticket_provider="jira"), client=client, sleep_fn=lambda _: None)

    with pytest.raises(ProviderError) as exc_info:
        provider.create_ticket("Fortigate-01", "CRC", "P1")

    assert calls == expected_calls
    assert exc_info.value.status_code == status_code
    assert "jira-secret-token-999" not in exc_info.value.message
    assert "[REDACTED]" in exc_info.value.message


def test_jira_provider_429_retries_then_succeeds():
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, text="rate limited")
        return httpx.Response(201, json={"key": "NOC-99"}, headers={"x-arequestid": "ok-after-429"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = JiraProvider(_settings(ticket_provider="jira"), client=client, sleep_fn=lambda _: None)
    res = provider.create_ticket("Fortigate-01", "CRC", "P2")
    assert calls == 2
    assert res["id"] == "NOC-99"


def test_jira_provider_timeout_retries_and_raises():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("timed out", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = JiraProvider(_settings(ticket_provider="jira"), client=client, sleep_fn=lambda _: None)
    with pytest.raises(ProviderError) as exc_info:
        provider.create_ticket("Fortigate-01", "CRC", "P1")
    assert calls == 3
    assert exc_info.value.retryable is True


# ---------------- SERVICENOW PROVIDER TESTS ----------------


def test_servicenow_provider_crud_basic_and_oauth():
    seen: List[httpx.Request] = []
    sys_id = "0123456789abcdef0123456789abcdef"

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "POST" and request.url.path == "/api/now/table/incident":
            body = json.loads(request.content.decode())
            assert body["impact"] == "1"
            assert body["urgency"] == "1"
            assert body["caller_id"] == "caller-sys-id-1"
            assert body["assignment_group"] == "noc-group-sys-id-2"
            return httpx.Response(
                201,
                json={"result": {"sys_id": sys_id, "number": "INC0010042"}},
                headers={"x-sn-request-id": "sn-req-1"},
            )
        if request.method == "GET" and request.url.path == "/api/now/table/incident":
            if "number=INC0010042" in str(request.url):
                return httpx.Response(200, json={"result": [{"sys_id": sys_id, "number": "INC0010042"}]})
            return httpx.Response(
                200,
                json={"result": [{"sys_id": sys_id, "number": "INC0010042", "short_description": "[Checkpoint-02] flap", "priority": "1 - Critical", "state": "New"}]},
            )
        if request.method == "PATCH" and request.url.path == f"/api/now/table/incident/{sys_id}":
            body = json.loads(request.content.decode())
            assert "work_notes" in body or ("impact" in body and "urgency" in body)
            return httpx.Response(
                200,
                json={"result": {"sys_id": sys_id, "number": "INC0010042"}},
                headers={"x-sn-request-id": "sn-req-patch"},
            )
        if request.method == "GET" and request.url.path == f"/api/now/table/incident/{sys_id}":
            return httpx.Response(
                200,
                json={"result": {"sys_id": sys_id, "number": "INC0010042", "short_description": "[Checkpoint-02] flap", "priority": "2 - High", "state": "In Progress"}},
            )
        return httpx.Response(404)

    # Test with OAuth Bearer token
    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = ServiceNowProvider(
        _settings(ticket_provider="servicenow", servicenow_oauth_token="sn-oauth-xyz"),
        client=client,
        sleep_fn=lambda _: None,
    )
    created = provider.create_ticket("Checkpoint-02", "eth1 link flap", "P1")
    assert created["id"] == "INC0010042"
    assert sys_id in created["url"]
    assert seen[0].headers.get("Authorization") == "Bearer sn-oauth-xyz"

    prio = provider.set_priority("INC0010042", "P2")
    assert prio["ok"] is True

    note = provider.add_note("INC0010042", "Replaced SFP transceiver")
    assert note["ok"] is True

    fetched = provider.get_ticket("INC0010042")
    assert fetched is not None and fetched["id"] == "INC0010042"
    assert len(provider.list_open()) == 1


@pytest.mark.parametrize("mode", ["401", "429", "500", "timeout"])
def test_servicenow_reliability_modes(mode: str):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if mode == "401":
            return httpx.Response(401, text="Unauthorized sn-password-secret-888")
        if mode == "429":
            if calls == 1:
                return httpx.Response(429, headers={"Retry-After": "0"})
            return httpx.Response(201, json={"result": {"sys_id": "a" * 32, "number": "INC0010055"}})
        if mode == "500":
            return httpx.Response(500, text="SN Server Error")
        raise httpx.ConnectTimeout("timeout", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = ServiceNowProvider(_settings(ticket_provider="servicenow"), client=client, sleep_fn=lambda _: None)

    if mode == "429":
        res = provider.create_ticket("F5-LB-01", "Test", "P3")
        assert res["id"] == "INC0010055"
        assert calls == 2
    else:
        with pytest.raises(ProviderError) as exc_info:
            provider.create_ticket("F5-LB-01", "Test", "P3")
        assert "sn-password-secret-888" not in exc_info.value.message
        assert calls == (1 if mode == "401" else 3)


# ---------------- WEBHOOK PROVIDER TESTS ----------------


@pytest.mark.parametrize("mode", ["success", "401", "429", "500", "timeout"])
def test_webhook_provider_modes(mode: str):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.headers.get("Authorization") == "Bearer webhook-secret-token-777"
        if mode == "401":
            return httpx.Response(401, text="Bad token webhook-secret-token-777")
        if mode == "429" and calls == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        if mode == "500":
            return httpx.Response(500, text="Upstream down")
        if mode == "timeout":
            raise httpx.ReadTimeout("timeout", request=request)

        body = json.loads(request.content.decode())
        action = body.get("action")
        if action == "create_ticket":
            return httpx.Response(201, json={"id": "WH-201", "url": "https://hooks.example.com/t/WH-201"})
        if action == "set_priority":
            return httpx.Response(200, json={"ok": True})
        if action == "add_note":
            return httpx.Response(200, json={"ok": True})
        if action == "get_ticket":
            return httpx.Response(200, json={"id": "WH-201", "priority": "P1", "status": "OPEN"})
        return httpx.Response(200, json={"tickets": [{"id": "WH-201"}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = WebhookProvider(_settings(ticket_provider="webhook"), client=client, sleep_fn=lambda _: None)

    if mode in {"success", "429"}:
        c = provider.create_ticket("Core-SW-03", "TX warning", "P2")
        assert c["id"] == "WH-201"
        assert provider.set_priority("WH-201", "P1")["ok"] is True
        assert provider.add_note("WH-201", "Checked optic")["ok"] is True
        assert provider.get_ticket("WH-201")["id"] == "WH-201"
        assert len(provider.list_open()) == 1
    else:
        with pytest.raises(ProviderError) as exc_info:
            provider.create_ticket("Core-SW-03", "TX warning", "P2")
        assert "webhook-secret-token-777" not in exc_info.value.message


# ---------------- END-TO-END GATE, IDEMPOTENCY, OUTAGE QUEUE & SYNC ----------------


def test_confirmation_gate_and_idempotency_with_jira_provider():
    http_calls: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        http_calls.append(f"{request.method} {request.url.path}")
        if request.method == "POST" and request.url.path == "/rest/api/3/issue":
            return httpx.Response(201, json={"key": "NOC-42"}, headers={"x-arequestid": "j-100"})
        if request.method == "PUT" and request.url.path == "/rest/api/3/issue/NOC-42":
            return httpx.Response(204, headers={"x-arequestid": "j-101"})
        if request.method == "POST" and request.url.path == "/rest/api/3/issue/NOC-42/comment":
            return httpx.Response(201, json={"id": "c-1"}, headers={"x-arequestid": "j-102"})
        return httpx.Response(404)

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "jira_gate.db"))
        settings = _settings(ticket_provider="jira")
        client = httpx.Client(transport=httpx.MockTransport(handler))
        provider = JiraProvider(settings, client=client, sleep_fn=lambda _: None)
        ex = ToolExecutor(db, actor="eng-1", provider=provider, secrets=settings.secret_values())
        agent = FallbackTextAgent(ex)

        # Stage P2 ticket -> MUST NOT hit external HTTP API before confirmation
        r1, _, _ = agent.process_utterance("Fortigate-01 par P2 ticket banao")
        assert "P2" in r1
        assert http_calls == []

        # Interrupt mid-flow -> amend P2 -> P1 -> still MUST NOT hit external HTTP API
        r2, _, interrupted = agent.process_utterance("Ruko, P1 kar de")
        assert interrupted is True
        assert "P1" in r2
        assert http_calls == []

        # Confirm -> creates NOC-42 in Jira and stores URL in SQLite, spoken message has ID ONLY (no URL)
        res = ex.confirm_action(yes=True, transcript_snippet="Haan confirm", idempotency_key="confirm-key-1")
        assert res["executed"] is True
        assert res["ticket_id"] == "NOC-42"
        assert res["external_url"] == "https://example.atlassian.net/browse/NOC-42"
        assert "https://" not in res["message"]
        assert "NOC-42" in res["message"]
        assert http_calls == ["POST /rest/api/3/issue"]

        # Repeated confirmation with same idempotency_key -> ZERO duplicate HTTP calls
        replay = ex.confirm_action(yes=True, transcript_snippet="Haan confirm again", idempotency_key="confirm-key-1")
        assert replay.get("idempotent_replay") is True
        assert replay["ticket_id"] == "NOC-42"
        assert http_calls == ["POST /rest/api/3/issue"]

        # Update priority and add incident note referencing NOC-42
        ex.set_priority("NOC-42", "P2", transcript_snippet="NOC-42 P2 kar de")
        p_res = ex.confirm_action(yes=True, transcript_snippet="Yes")
        assert p_res["executed"] is True
        assert "PUT /rest/api/3/issue/NOC-42" in http_calls

        ex.update_incident_log("NOC-42", "Swapped SFP module on port2", transcript_snippet="note add karo")
        n_res = ex.confirm_action(yes=True, transcript_snippet="Yes")
        assert n_res["executed"] is True
        assert "POST /rest/api/3/issue/NOC-42/comment" in http_calls

        # Verify SQLite persistence and audit fields
        state = db.get_full_state()
        jira_rows = [t for t in state["tickets"] if t["external_id"] == "NOC-42"]
        assert len(jira_rows) == 1
        assert jira_rows[0]["provider"] == "jira"
        assert jira_rows[0]["sync_status"] == "synced"
        assert jira_rows[0]["external_url"] == "https://example.atlassian.net/browse/NOC-42"
        assert state["audit_log"][0]["provider"] == "jira"
        assert state["audit_log"][0]["request_id"] == "j-102"


def test_outage_queues_locally_and_sync_worker_recovers():
    online = False

    def handler(request: httpx.Request) -> httpx.Response:
        if not online:
            return httpx.Response(503, text="Jira maintenance token=jira-secret-token-999")
        if request.method == "POST" and request.url.path == "/rest/api/3/issue":
            return httpx.Response(201, json={"key": "NOC-77"}, headers={"x-arequestid": "sync-1"})
        if request.method == "PUT" and request.url.path == "/rest/api/3/issue/NOC-77":
            return httpx.Response(204, headers={"x-arequestid": "sync-2"})
        if request.method == "POST" and request.url.path == "/rest/api/3/issue/NOC-77/comment":
            return httpx.Response(201, json={"id": "c-77"}, headers={"x-arequestid": "sync-3"})
        return httpx.Response(404)

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "outage.db"))
        settings = _settings(ticket_provider="jira")
        client = httpx.Client(transport=httpx.MockTransport(handler))
        provider = JiraProvider(settings, client=client, sleep_fn=lambda _: None)
        ex = ToolExecutor(db, actor="eng-outage", provider=provider, secrets=settings.secret_values())

        # Outage during Hinglish confirmation -> localized message + local queue
        ex.create_ticket("Fortigate-01", "CRC burst outage", "P2", transcript_snippet="Fortigate par ticket banao")
        q1 = ex.confirm_action(yes=True, transcript_snippet="Haan confirm karo")
        assert q1["queued"] is True
        assert q1["sync_status"] == "pending"
        assert "unavailable" in q1["message"].lower()
        local_id = q1["ticket_id"]

        # Subsequent priority change and note while still offline
        ex.set_priority(local_id, "P1", transcript_snippet="P1 kar de")
        q2 = ex.confirm_action(yes=True, transcript_snippet="Yes")
        assert q2["queued"] is True

        ex.update_incident_log(local_id, "Fiber cleaned", transcript_snippet="note add")
        q3 = ex.confirm_action(yes=True, transcript_snippet="Yes")
        assert q3["queued"] is True

        state_before = db.get_full_state()
        assert state_before["pending_sync_count"] == 3
        assert any(a["status"] == "QUEUED_RETRY" and "[REDACTED]" in a["details"] for a in state_before["audit_log"])
        assert all("jira-secret-token-999" not in a["details"] for a in state_before["audit_log"])

        # Provider recovers -> background worker flushes all 3 actions in order
        online = True
        summary = process_sync_queue_once(db, provider, settings.secret_values())
        assert summary["synced"] == 3
        assert summary["remaining"] == 0

        state_after = db.get_full_state()
        assert state_after["pending_sync_count"] == 0
        synced_row = next(t for t in state_after["tickets"] if t["id"] == local_id)
        assert synced_row["external_id"] == "NOC-77"
        assert synced_row["external_url"] == "https://example.atlassian.net/browse/NOC-77"
        assert synced_row["sync_status"] == "synced"
        assert synced_row["priority"] == "P1"


def test_build_ticket_provider_defaults_to_mock():
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "fac.db"))
        p = build_ticket_provider(_settings(ticket_provider="mock"), db)
        assert p.name == "mock"

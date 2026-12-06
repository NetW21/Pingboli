import os
import tempfile
import pytest
from fastapi.testclient import TestClient

from backend.db import Database
from backend.tools import ToolExecutor
from backend.fallback_agent import FallbackTextAgent, detect_language_badge
from backend.main import create_app


@pytest.fixture()
def temp_db():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "test_pingboli.db")
        yield Database(db_path)


def test_read_only_tools_return_seeded_facts(temp_db: Database):
    ex = ToolExecutor(temp_db, actor="tester")
    iface = ex.get_interface_status("Fortigate-01", "port2", transcript_snippet="port2 status check")
    assert iface["ok"] is True
    assert iface["interfaces"][0]["crc_errors"] == 1842
    assert iface["interfaces"][0]["duplex"] == "HALF_MISMATCH"

    alerts = ex.get_recent_alerts("Checkpoint-02", transcript_snippet="checkpoint alerts")
    assert alerts["ok"] is True
    assert len(alerts["alerts"]) >= 1
    assert alerts["alerts"][0]["code"] == "LINK_FLAP"

    tickets = ex.list_open_tickets(transcript_snippet="list tickets")
    assert tickets["ok"] is True
    assert len(tickets["tickets"]) == 2


def test_confirmation_gate_blocks_write_until_confirmed(temp_db: Database):
    ex = ToolExecutor(temp_db, actor="tester")
    before_count = len(temp_db.get_full_state()["tickets"])

    # Stage create_ticket -> MUST NOT write to SQLite yet
    staged = ex.create_ticket(
        device="Fortigate-01",
        summary="CRC spike on port2",
        priority="P2",
        transcript_snippet="Fortigate-01 par P2 ticket banao",
    )
    assert staged["status"] == "awaiting_confirmation"
    assert staged["requires_confirmation"] is True
    assert ex.pending_action is not None
    assert len(temp_db.get_full_state()["tickets"]) == before_count

    # Confirm -> NOW executes and writes to SQLite + audit log
    confirmed = ex.confirm_action(yes=True, transcript_snippet="Haan confirm")
    assert confirmed["status"] == "executed"
    assert confirmed["executed"] is True
    assert confirmed["priority"] == "P2"
    assert ex.pending_action is None
    assert len(temp_db.get_full_state()["tickets"]) == before_count + 1


def test_confirmation_gate_cancel_and_amend_p2_to_p1(temp_db: Database):
    ex = ToolExecutor(temp_db, actor="tester")
    before_count = len(temp_db.get_full_state()["tickets"])

    # Stage P2, then interrupt/amend to P1, then confirm
    ex.create_ticket("Fortigate-01", "High CRC errors on port2", "P2", transcript_snippet="P2 ticket banao")
    amended = ex.amend_pending_action(priority="P1", transcript_snippet="Ruko, P1 kar de")
    assert amended["status"] == "awaiting_confirmation"
    assert amended["pending_action"]["args"]["priority"] == "P1"
    assert len(temp_db.get_full_state()["tickets"]) == before_count

    res = ex.confirm_action(yes=True, transcript_snippet="Haan ab confirm")
    assert res["executed"] is True
    assert res["priority"] == "P1"
    assert len(temp_db.get_full_state()["tickets"]) == before_count + 1

    # Stage set_priority then cancel ("nahi") -> MUST NOT change priority
    tid = res["ticket_id"]
    ex.set_priority(tid, "P3", transcript_snippet="P3 kar do")
    cancelled = ex.confirm_action(yes=False, transcript_snippet="Nahi cancel karo")
    assert cancelled["status"] == "cancelled"
    assert cancelled["executed"] is False

    tickets = {t["id"]: t for t in temp_db.get_full_state()["tickets"]}
    assert tickets[tid]["priority"] == "P1"


def test_update_incident_log_and_handover_require_confirmation(temp_db: Database):
    ex = ToolExecutor(temp_db, actor="tester")
    before_logs = len(temp_db.get_full_state()["incident_log"])

    staged_log = ex.update_incident_log("INC-101", "Cleaned fiber patch cord on Rack-A05", transcript_snippet="note add karo")
    assert staged_log["status"] == "awaiting_confirmation"
    assert len(temp_db.get_full_state()["incident_log"]) == before_logs

    ex.confirm_action(yes=True, transcript_snippet="Yes")
    assert len(temp_db.get_full_state()["incident_log"]) == before_logs + 1

    staged_handover = ex.generate_handover_summary(transcript_snippet="handover summary banao")
    assert staged_handover["status"] == "awaiting_confirmation"
    assert len(temp_db.get_full_state()["incident_log"]) == before_logs + 1

    done_handover = ex.confirm_action(yes=True, transcript_snippet="Haan")
    assert done_handover["executed"] is True
    assert "Shift Handover" in done_handover["handover_summary"]
    assert len(temp_db.get_full_state()["incident_log"]) == before_logs + 2


def test_audit_log_records_who_what_when_and_snippet(temp_db: Database):
    ex = ToolExecutor(temp_db, actor="eng-ravi")
    ex.get_interface_status("Core-SW-03", "Te1/0/2", transcript_snippet="Core-SW-03 Te1/0/2 check kar")
    audits = temp_db.get_full_state()["audit_log"]
    latest = audits[0]
    assert latest["who"] == "eng-ravi"
    assert latest["what"] == "GET_INTERFACE_STATUS"
    assert latest["transcript_snippet"] == "Core-SW-03 Te1/0/2 check kar"
    assert latest["created_at"]


def test_fallback_hinglish_marathi_flow():
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "fb.db"))
        ex = ToolExecutor(db, actor="fb-test")
        agent = FallbackTextAgent(ex)

        assert detect_language_badge("Fortigate-01 port2 par CRC errors kitne hain?") == "हिंदी"
        assert detect_language_badge("Checkpoint-02 वर काय alert आहे?") == "मराठी"

        r1, ev1, _ = agent.process_utterance("Fortigate-01 port2 par CRC errors kitne hain?")
        assert "1842" in r1
        assert ev1[0]["name"] == "get_interface_status"

        r2, _, _ = agent.process_utterance("Fortigate-01 par P2 ticket banao")
        assert "P2" in r2
        assert ex.pending_action is not None

        r3, _, interrupted = agent.process_utterance("Ruko, P1 kar de")
        assert interrupted is True
        assert "P1" in r3
        assert ex.pending_action.args["priority"] == "P1"

        r4, _, _ = agent.process_utterance("Haan confirm")
        assert "P1" in r4
        assert ex.pending_action is None


def test_fastapi_inject_and_metrics_endpoints():
    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(db_path_override=os.path.join(tmp, "api.db"))
        client = TestClient(app)

        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["ok"] is True

        res = client.post("/inject", json={"device": "Fortigate-01", "interface": "port2", "crc_delta": 3000})
        assert res.status_code == 200
        data = res.json()
        assert data["injected"]["crc_errors"] == 4842

        b_res = client.post("/api/metrics/baseline", json={"manual_baseline_minutes": 6.5})
        assert b_res.status_code == 200
        assert b_res.json()["manual_baseline_minutes"] == 6.5

        m_res = client.get("/api/metrics")
        assert m_res.status_code == 200
        assert m_res.json()["manual_baseline_minutes"] == 6.5

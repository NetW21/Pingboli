import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Generator, List, Optional


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _ago_iso(minutes: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).replace(microsecond=0).isoformat()


class Database:
    def __init__(self, db_path: str):
        self.db_path = db_path
        parent = os.path.dirname(db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.init_schema()
        self.seed_if_empty()

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _ensure_column(self, conn: sqlite3.Connection, table: str, column: str, ddl_fragment: str) -> None:
        cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_fragment}")

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS devices (
                    name TEXT PRIMARY KEY,
                    role TEXT NOT NULL,
                    rack TEXT NOT NULL,
                    mgmt_ip TEXT NOT NULL,
                    status TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS interfaces (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device TEXT NOT NULL REFERENCES devices(name) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    link_state TEXT NOT NULL,
                    speed TEXT NOT NULL,
                    duplex TEXT NOT NULL,
                    crc_errors INTEGER NOT NULL DEFAULT 0,
                    packet_drops INTEGER NOT NULL DEFAULT 0,
                    sfp_flag TEXT NOT NULL DEFAULT 'OK',
                    rx_dbm REAL NOT NULL DEFAULT -3.2,
                    updated_at TEXT NOT NULL,
                    UNIQUE(device, name)
                );

                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device TEXT NOT NULL REFERENCES devices(name) ON DELETE CASCADE,
                    interface TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    code TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tickets (
                    id TEXT PRIMARY KEY,
                    device TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    status TEXT NOT NULL,
                    external_id TEXT NOT NULL DEFAULT '',
                    external_url TEXT NOT NULL DEFAULT '',
                    provider TEXT NOT NULL DEFAULT 'mock',
                    sync_status TEXT NOT NULL DEFAULT 'synced',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS incident_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_id TEXT NOT NULL,
                    note TEXT NOT NULL,
                    author TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    who TEXT NOT NULL,
                    what TEXT NOT NULL,
                    details TEXT NOT NULL,
                    transcript_snippet TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    provider TEXT NOT NULL DEFAULT 'mock',
                    request_id TEXT NOT NULL DEFAULT '',
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS pending_sync_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    action_type TEXT NOT NULL,
                    local_ticket_id TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS idempotency_keys (
                    key TEXT PRIMARY KEY,
                    action_type TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS metrics_turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    turn_index INTEGER NOT NULL,
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    interrupted INTEGER NOT NULL DEFAULT 0,
                    tool_calls INTEGER NOT NULL DEFAULT 0,
                    tool_success INTEGER NOT NULL DEFAULT 0,
                    confirmations INTEGER NOT NULL DEFAULT 0,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    audio_input_sec REAL NOT NULL DEFAULT 0.0,
                    audio_output_sec REAL NOT NULL DEFAULT 0.0,
                    task_duration_sec REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            # Safe schema migrations for existing SQLite databases
            self._ensure_column(conn, "tickets", "external_id", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "tickets", "external_url", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "tickets", "provider", "TEXT NOT NULL DEFAULT 'mock'")
            self._ensure_column(conn, "tickets", "sync_status", "TEXT NOT NULL DEFAULT 'synced'")

            self._ensure_column(conn, "audit_log", "provider", "TEXT NOT NULL DEFAULT 'mock'")
            self._ensure_column(conn, "audit_log", "request_id", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "audit_log", "latency_ms", "REAL NOT NULL DEFAULT 0.0")

    def seed_if_empty(self) -> None:
        with self.connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0]
            if count == 0:
                self._seed_data(conn)
            baseline = conn.execute(
                "SELECT value FROM app_settings WHERE key = ?", ("manual_baseline_minutes",)
            ).fetchone()
            if baseline is None:
                conn.execute(
                    "INSERT INTO app_settings (key, value) VALUES (?, ?)",
                    ("manual_baseline_minutes", "4.0"),
                )

    def reset_demo(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                DELETE FROM alerts;
                DELETE FROM interfaces;
                DELETE FROM devices;
                DELETE FROM tickets;
                DELETE FROM incident_log;
                DELETE FROM audit_log;
                DELETE FROM metrics_turns;
                DELETE FROM pending_sync_queue;
                DELETE FROM idempotency_keys;
                """
            )
            self._seed_data(conn)

    def _seed_data(self, conn: sqlite3.Connection) -> None:
        devices = [
            ("Fortigate-01", "Perimeter Firewall", "Rack-A04", "10.24.0.11", "DEGRADED"),
            ("Checkpoint-02", "Core Edge FW", "Rack-A05", "10.24.0.12", "WARNING"),
            ("F5-LB-01", "Application Load Balancer", "Rack-B02", "10.24.1.20", "HEALTHY"),
            ("Core-SW-03", "Spine Aggregation Switch", "Rack-B01", "10.24.0.3", "WARNING"),
        ]
        conn.executemany(
            "INSERT INTO devices (name, role, rack, mgmt_ip, status) VALUES (?, ?, ?, ?, ?)",
            devices,
        )

        interfaces = [
            ("Fortigate-01", "port1", "UP", "10G", "FULL", 0, 2, "OK", -2.8, _ago_iso(12)),
            ("Fortigate-01", "port2", "UP", "10G", "HALF_MISMATCH", 1842, 415, "RX_LOW", -13.9, _ago_iso(3)),
            ("Fortigate-01", "wan1", "UP", "10G", "FULL", 4, 0, "OK", -3.1, _ago_iso(20)),
            ("Checkpoint-02", "eth0", "UP", "10G", "FULL", 0, 0, "OK", -2.4, _ago_iso(18)),
            ("Checkpoint-02", "eth1", "FLAPPING", "10G", "FULL", 218, 690, "SFP_WARN", -11.4, _ago_iso(5)),
            ("Checkpoint-02", "eth2", "UP", "1G", "FULL", 0, 1, "OK", -3.8, _ago_iso(40)),
            ("F5-LB-01", "1.1", "UP", "25G", "FULL", 0, 0, "OK", -2.1, _ago_iso(15)),
            ("F5-LB-01", "1.2", "UP", "25G", "FULL", 3, 12, "OK", -2.6, _ago_iso(9)),
            ("F5-LB-01", "mgmt", "UP", "1G", "FULL", 0, 0, "OK", 0.0, _ago_iso(60)),
            ("Core-SW-03", "Te1/0/1", "UP", "10G", "FULL", 1, 0, "OK", -2.5, _ago_iso(25)),
            ("Core-SW-03", "Te1/0/2", "UP", "10G", "FULL", 940, 185, "TX_FAULT_WARN", -9.8, _ago_iso(4)),
            ("Core-SW-03", "Gi1/0/24", "UP", "1G", "FULL", 0, 0, "OK", -4.1, _ago_iso(50)),
        ]
        conn.executemany(
            """
            INSERT INTO interfaces
            (device, name, link_state, speed, duplex, crc_errors, packet_drops, sfp_flag, rx_dbm, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            interfaces,
        )

        alerts = [
            ("Fortigate-01", "port2", "CRITICAL", "CRC_BURST", "CRC error counter exceeded 1,800 frames/5m with HALF_MISMATCH duplex and RX_LOW (-13.9 dBm).", _ago_iso(3)),
            ("Checkpoint-02", "eth1", "HIGH", "LINK_FLAP", "Interface eth1 flapped 4 times in 10m; SFP DOM temperature/power warning (SFP_WARN).", _ago_iso(5)),
            ("Core-SW-03", "Te1/0/2", "MEDIUM", "SFP_TX_WARN", "Elevated CRC frames (940) and TX bias warning on optical transceiver Te1/0/2.", _ago_iso(4)),
        ]
        conn.executemany(
            "INSERT INTO alerts (device, interface, severity, code, message, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            alerts,
        )

        tickets = [
            ("INC-101", "Checkpoint-02", "eth1 intermittent link flap and SFP_WARN on Rack-A05", "P2", "OPEN", "INC-101", "", "mock", "synced", _ago_iso(22), _ago_iso(5)),
            ("INC-102", "Core-SW-03", "Te1/0/2 optical TX warning and packet drops", "P3", "IN_PROGRESS", "INC-102", "", "mock", "synced", _ago_iso(48), _ago_iso(10)),
        ]
        conn.executemany(
            """
            INSERT INTO tickets (
                id, device, summary, priority, status,
                external_id, external_url, provider, sync_status,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            tickets,
        )

        incident_logs = [
            ("INC-101", "Initial DOM telemetry captured on Checkpoint-02 eth1; Rx at -11.4 dBm.", "NOC-Shift-A", _ago_iso(15)),
            ("INC-102", "Scheduled spare 10G-SR SFP module inspection in Rack-B01.", "Field-Tech-1", _ago_iso(10)),
        ]
        conn.executemany(
            "INSERT INTO incident_log (ticket_id, note, author, created_at) VALUES (?, ?, ?, ?)",
            incident_logs,
        )

        audit_entries = [
            ("system-seed", "SEED_BASELINE", "Initialized 4 NOC devices, 12 interfaces, 3 alerts, and 2 baseline tickets.", "", "EXECUTED", "mock", "", 0.0, _ago_iso(60)),
        ]
        conn.executemany(
            """
            INSERT INTO audit_log (who, what, details, transcript_snippet, status, provider, request_id, latency_ms, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            audit_entries,
        )

    def get_full_state(self) -> Dict[str, Any]:
        with self.connect() as conn:
            devices = [dict(r) for r in conn.execute("SELECT * FROM devices ORDER BY name").fetchall()]
            interfaces = [dict(r) for r in conn.execute("SELECT * FROM interfaces ORDER BY device, id").fetchall()]
            alerts = [dict(r) for r in conn.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT 20").fetchall()]
            tickets = [dict(r) for r in conn.execute("SELECT * FROM tickets ORDER BY id DESC").fetchall()]
            incident_log = [dict(r) for r in conn.execute("SELECT * FROM incident_log ORDER BY id DESC LIMIT 30").fetchall()]
            audit_log = [dict(r) for r in conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT 40").fetchall()]
            pending_sync_count = int(
                conn.execute("SELECT COUNT(*) FROM pending_sync_queue WHERE status = 'pending'").fetchone()[0]
            )

        iface_by_dev: Dict[str, List[Dict[str, Any]]] = {}
        for iface in interfaces:
            iface_by_dev.setdefault(iface["device"], []).append(iface)
        for dev in devices:
            dev["interfaces"] = iface_by_dev.get(dev["name"], [])

        return {
            "devices": devices,
            "alerts": alerts,
            "tickets": tickets,
            "incident_log": incident_log,
            "audit_log": audit_log,
            "pending_sync_count": pending_sync_count,
        }

    def record_audit_on_conn(
        self,
        conn: sqlite3.Connection,
        *,
        who: str,
        what: str,
        details: str,
        status: str,
        transcript_snippet: str = "",
        provider: str = "mock",
        request_id: str = "",
        latency_ms: float = 0.0,
    ) -> None:
        conn.execute(
            """
            INSERT INTO audit_log (
                who, what, details, transcript_snippet, status,
                provider, request_id, latency_ms, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                who,
                what,
                details,
                transcript_snippet[:400],
                status,
                provider,
                request_id,
                round(float(latency_ms), 1),
                utc_now_iso(),
            ),
        )

    def record_audit(
        self,
        *,
        who: str,
        what: str,
        details: str,
        status: str,
        transcript_snippet: str = "",
        provider: str = "mock",
        request_id: str = "",
        latency_ms: float = 0.0,
    ) -> None:
        with self.connect() as conn:
            self.record_audit_on_conn(
                conn,
                who=who,
                what=what,
                details=details,
                status=status,
                transcript_snippet=transcript_snippet,
                provider=provider,
                request_id=request_id,
                latency_ms=latency_ms,
            )

    def get_idempotency_result(self, key: str) -> Optional[Dict[str, Any]]:
        if not key:
            return None
        with self.connect() as conn:
            row = conn.execute("SELECT result_json FROM idempotency_keys WHERE key = ?", (key,)).fetchone()
        if not row:
            return None
        try:
            return dict(json.loads(row["result_json"]))
        except ValueError:
            return None

    def save_idempotency_result(self, key: str, action_type: str, result: Dict[str, Any]) -> None:
        if not key:
            return
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO idempotency_keys (key, action_type, result_json, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO NOTHING
                """,
                (key, action_type, json.dumps(result), utc_now_iso()),
            )

    def enqueue_sync_action(
        self,
        *,
        idempotency_key: str,
        action_type: str,
        local_ticket_id: str,
        payload: Dict[str, Any],
        provider: str,
        last_error: str,
    ) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO pending_sync_queue (
                    idempotency_key, action_type, local_ticket_id,
                    payload_json, provider, status, attempts, last_error,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'pending', 1, ?, ?, ?)
                ON CONFLICT(idempotency_key) DO UPDATE SET
                    last_error = excluded.last_error,
                    updated_at = excluded.updated_at
                """,
                (
                    idempotency_key,
                    action_type,
                    local_ticket_id,
                    json.dumps(payload),
                    provider,
                    last_error[:400],
                    now,
                    now,
                ),
            )

    def get_pending_sync_items(self, limit: int = 25) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pending_sync_queue WHERE status = 'pending' ORDER BY id ASC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_sync_completed(self, queue_id: int) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE pending_sync_queue SET status = 'synced', updated_at = ? WHERE id = ?",
                (utc_now_iso(), queue_id),
            )

    def mark_sync_retry_failed(self, queue_id: int, attempts: int, last_error: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE pending_sync_queue SET attempts = ?, last_error = ?, updated_at = ? WHERE id = ?",
                (attempts, last_error[:400], utc_now_iso(), queue_id),
            )

    def update_ticket_external_info(
        self,
        local_ticket_id: str,
        *,
        external_id: Optional[str] = None,
        external_url: Optional[str] = None,
        provider: Optional[str] = None,
        sync_status: Optional[str] = None,
    ) -> None:
        sets: List[str] = ["updated_at = ?"]
        params: List[Any] = [utc_now_iso()]
        if external_id is not None:
            sets.append("external_id = ?")
            params.append(external_id)
        if external_url is not None:
            sets.append("external_url = ?")
            params.append(external_url)
        if provider is not None:
            sets.append("provider = ?")
            params.append(provider)
        if sync_status is not None:
            sets.append("sync_status = ?")
            params.append(sync_status)
        params.append(local_ticket_id)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE tickets SET {', '.join(sets)} WHERE UPPER(id) = UPPER(?) OR UPPER(external_id) = UPPER(?)",
                (*params, local_ticket_id),
            )

    def get_ticket_by_any_id(self, ticket_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE UPPER(id) = UPPER(?) OR UPPER(external_id) = UPPER(?)",
                (ticket_id, ticket_id),
            ).fetchone()
        return dict(row) if row else None

    def next_local_ticket_id(self, conn: sqlite3.Connection) -> str:
        rows = conn.execute("SELECT id FROM tickets").fetchall()
        nums = []
        for r in rows:
            try:
                nums.append(int(r["id"].split("-")[1]))
            except Exception:
                pass
        next_num = (max(nums) + 1) if nums else 101
        return f"INC-{next_num}"

    def inject_fault(
        self,
        device: str = "Fortigate-01",
        interface: str = "port2",
        crc_delta: int = 2500,
        drops_delta: int = 850,
        sfp_flag: str = "RX_LOW",
        duplex: str = "HALF_MISMATCH",
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM interfaces WHERE LOWER(device) = LOWER(?) AND LOWER(name) = LOWER(?)",
                (device, interface),
            ).fetchone()
            if not row:
                row = conn.execute(
                    "SELECT * FROM interfaces WHERE LOWER(device) = LOWER(?) ORDER BY id LIMIT 1",
                    (device,),
                ).fetchone()
            if not row:
                raise ValueError(f"Unknown device/interface: {device} {interface}")

            actual_device = row["device"]
            actual_iface = row["name"]
            new_crc = int(row["crc_errors"]) + int(crc_delta)
            new_drops = int(row["packet_drops"]) + int(drops_delta)
            new_rx = round(min(float(row["rx_dbm"]), -15.4), 1)

            conn.execute(
                """
                UPDATE interfaces
                SET crc_errors = ?, packet_drops = ?, sfp_flag = ?, duplex = ?, rx_dbm = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_crc, new_drops, sfp_flag, duplex, new_rx, now, row["id"]),
            )
            conn.execute("UPDATE devices SET status = ? WHERE name = ?", ("CRITICAL", actual_device))
            msg = (
                f"Live fault injected on {actual_device} {actual_iface}: "
                f"CRC={new_crc} (+{crc_delta}), drops={new_drops} (+{drops_delta}), "
                f"duplex={duplex}, SFP={sfp_flag} ({new_rx} dBm)."
            )
            conn.execute(
                "INSERT INTO alerts (device, interface, severity, code, message, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (actual_device, actual_iface, "CRITICAL", "LIVE_FAULT_SPIKE", msg, now),
            )
            self.record_audit_on_conn(
                conn,
                who="demo-injector",
                what="INJECT_FAULT",
                details=msg,
                transcript_snippet="POST /inject",
                status="EXECUTED",
                provider="local",
            )
            return {
                "device": actual_device,
                "interface": actual_iface,
                "crc_errors": new_crc,
                "packet_drops": new_drops,
                "sfp_flag": sfp_flag,
                "duplex": duplex,
                "rx_dbm": new_rx,
                "alert_message": msg,
            }

    def record_turn_metric(
        self,
        session_id: str,
        turn_index: int,
        latency_ms: float = 0.0,
        interrupted: bool = False,
        tool_calls: int = 0,
        tool_success: int = 0,
        confirmations: int = 0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        audio_input_sec: float = 0.0,
        audio_output_sec: float = 0.0,
        task_duration_sec: float = 0.0,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO metrics_turns (
                    session_id, turn_index, latency_ms, interrupted,
                    tool_calls, tool_success, confirmations,
                    input_tokens, output_tokens, audio_input_sec, audio_output_sec,
                    task_duration_sec, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    turn_index,
                    round(float(latency_ms), 1),
                    1 if interrupted else 0,
                    int(tool_calls),
                    int(tool_success),
                    int(confirmations),
                    int(input_tokens),
                    int(output_tokens),
                    round(float(audio_input_sec), 2),
                    round(float(audio_output_sec), 2),
                    round(float(task_duration_sec), 2),
                    utc_now_iso(),
                ),
            )

    def get_manual_baseline_minutes(self) -> float:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = ?", ("manual_baseline_minutes",)
            ).fetchone()
            if not row:
                return 4.0
            try:
                return max(0.5, float(row["value"]))
            except ValueError:
                return 4.0

    def set_manual_baseline_minutes(self, minutes: float) -> float:
        val = max(0.5, min(60.0, round(float(minutes), 2)))
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("manual_baseline_minutes", str(val)),
            )
        return val

    def get_metrics_summary(
        self,
        price_input_token_per_1m: float,
        price_output_token_per_1m: float,
        price_audio_input_per_min: float,
        price_audio_output_per_min: float,
    ) -> Dict[str, Any]:
        with self.connect() as conn:
            turns = [dict(r) for r in conn.execute("SELECT * FROM metrics_turns ORDER BY id DESC LIMIT 100").fetchall()]
            audit_counts = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN status IN ('EXECUTED', 'QUEUED_RETRY') AND what IN ('CREATE_TICKET','SET_PRIORITY','UPDATE_INCIDENT_LOG','GENERATE_HANDOVER_SUMMARY') THEN 1 ELSE 0 END) AS confirmed_writes,
                    SUM(CASE WHEN status = 'CANCELLED' THEN 1 ELSE 0 END) AS cancelled_writes
                FROM audit_log
                """
            ).fetchone()

        latencies = [t["latency_ms"] for t in turns if t["latency_ms"] > 0]
        avg_latency_ms = round(sum(latencies) / len(latencies), 1) if latencies else 0.0
        sorted_lat = sorted(latencies)
        p95_latency_ms = round(sorted_lat[int(0.95 * (len(sorted_lat) - 1))], 1) if sorted_lat else 0.0
        last_latency_ms = round(latencies[0], 1) if latencies else 0.0

        total_turns = len(turns)
        interruption_count = sum(t["interrupted"] for t in turns)
        total_tool_calls = sum(t["tool_calls"] for t in turns)
        total_tool_success = sum(t["tool_success"] for t in turns)
        total_confirmations = sum(t["confirmations"] for t in turns)
        total_input_tokens = sum(t["input_tokens"] for t in turns)
        total_output_tokens = sum(t["output_tokens"] for t in turns)
        total_audio_in_sec = round(sum(t["audio_input_sec"] for t in turns), 2)
        total_audio_out_sec = round(sum(t["audio_output_sec"] for t in turns), 2)

        durations = [t["task_duration_sec"] for t in turns if t["task_duration_sec"] > 0]
        avg_task_sec = round(sum(durations) / len(durations), 1) if durations else 18.4
        manual_baseline_min = self.get_manual_baseline_minutes()
        manual_baseline_sec = round(manual_baseline_min * 60.0, 1)
        time_saved_sec = round(max(0.0, manual_baseline_sec - avg_task_sec), 1)
        speedup_pct = round((time_saved_sec / manual_baseline_sec) * 100.0, 1) if manual_baseline_sec > 0 else 0.0

        token_cost = (
            (total_input_tokens / 1_000_000.0) * price_input_token_per_1m
            + (total_output_tokens / 1_000_000.0) * price_output_token_per_1m
        )
        audio_cost = (
            (total_audio_in_sec / 60.0) * price_audio_input_per_min
            + (total_audio_out_sec / 60.0) * price_audio_output_per_min
        )
        total_cost_usd = round(token_cost + audio_cost, 6)
        cost_per_interaction_usd = round(total_cost_usd / total_turns, 6) if total_turns > 0 else 0.0

        return {
            "total_turns": total_turns,
            "last_latency_ms": last_latency_ms,
            "avg_latency_ms": avg_latency_ms,
            "p95_latency_ms": p95_latency_ms,
            "interruption_count": interruption_count,
            "tool_calls": total_tool_calls,
            "tool_success": total_tool_success,
            "tool_success_rate_pct": round((total_tool_success / total_tool_calls) * 100.0, 1) if total_tool_calls else 100.0,
            "confirmations": total_confirmations,
            "confirmed_writes": int(audit_counts["confirmed_writes"] or 0) if audit_counts else 0,
            "cancelled_writes": int(audit_counts["cancelled_writes"] or 0) if audit_counts else 0,
            "total_input_tokens": total_input_tokens,
            "total_output_tokens": total_output_tokens,
            "total_audio_input_sec": total_audio_in_sec,
            "total_audio_output_sec": total_audio_out_sec,
            "avg_task_duration_sec": avg_task_sec,
            "manual_baseline_minutes": manual_baseline_min,
            "time_saved_sec": time_saved_sec,
            "speedup_pct": speedup_pct,
            "rates": {
                "price_input_token_per_1m": price_input_token_per_1m,
                "price_output_token_per_1m": price_output_token_per_1m,
                "price_audio_input_per_min": price_audio_input_per_min,
                "price_audio_output_per_min": price_audio_output_per_min,
            },
            "total_cost_usd": total_cost_usd,
            "cost_per_interaction_usd": cost_per_interaction_usd,
            "turns": list(reversed(turns[:25])),
        }

import time
import uuid
from typing import Any, Dict, List, Optional

from backend.db import Database, utc_now_iso
from backend.tickets.base import TicketProvider


class MockProvider(TicketProvider):
    name = "mock"

    def __init__(self, db: Database):
        self.db = db

    def create_ticket(
        self,
        device: str,
        summary: str,
        priority: str,
        details: str = "",
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        now = utc_now_iso()
        with self.db.connect() as conn:
            rows = conn.execute("SELECT id FROM tickets").fetchall()
            nums = []
            for r in rows:
                try:
                    nums.append(int(r["id"].split("-")[1]))
                except Exception:
                    pass
            next_num = (max(nums) + 1) if nums else 101
            ticket_id = f"INC-{next_num}"
            conn.execute(
                """
                INSERT INTO tickets (
                    id, device, summary, priority, status,
                    external_id, external_url, provider, sync_status,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ticket_id, device, summary, priority, "OPEN", ticket_id, "", "mock", "synced", now, now),
            )
            note_text = details or f"Ticket created via voice confirmation: {summary}"
            conn.execute(
                "INSERT INTO incident_log (ticket_id, note, author, created_at) VALUES (?, ?, ?, ?)",
                (ticket_id, note_text, "mock-provider", now),
            )

        return {
            "id": ticket_id,
            "external_id": ticket_id,
            "url": "",
            "provider": self.name,
            "request_id": f"mock-{uuid.uuid4().hex[:8]}",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "priority": priority,
            "status": "OPEN",
        }

    def set_priority(
        self,
        ticket_id: str,
        priority: str,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        now = utc_now_iso()
        with self.db.connect() as conn:
            existing = conn.execute("SELECT * FROM tickets WHERE UPPER(id) = UPPER(?)", (ticket_id,)).fetchone()
            if not existing:
                return {
                    "ok": False,
                    "id": ticket_id,
                    "provider": self.name,
                    "request_id": f"mock-{uuid.uuid4().hex[:8]}",
                    "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                    "error": f"Ticket {ticket_id} not found.",
                }
            conn.execute("UPDATE tickets SET priority = ?, updated_at = ? WHERE id = ?", (priority, now, existing["id"]))
            conn.execute(
                "INSERT INTO incident_log (ticket_id, note, author, created_at) VALUES (?, ?, ?, ?)",
                (existing["id"], f"Priority changed from {existing['priority']} to {priority}.", "mock-provider", now),
            )
        return {
            "ok": True,
            "id": existing["id"],
            "old_priority": existing["priority"],
            "priority": priority,
            "provider": self.name,
            "request_id": f"mock-{uuid.uuid4().hex[:8]}",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }

    def add_note(
        self,
        ticket_id: str,
        note: str,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        now = utc_now_iso()
        with self.db.connect() as conn:
            existing = conn.execute("SELECT id FROM tickets WHERE UPPER(id) = UPPER(?)", (ticket_id,)).fetchone()
            resolved_tid = existing["id"] if existing else ticket_id
            conn.execute(
                "INSERT INTO incident_log (ticket_id, note, author, created_at) VALUES (?, ?, ?, ?)",
                (resolved_tid, note, "mock-provider", now),
            )
            if existing:
                conn.execute("UPDATE tickets SET updated_at = ? WHERE id = ?", (now, resolved_tid))
        return {
            "ok": True,
            "id": resolved_tid,
            "note": note,
            "provider": self.name,
            "request_id": f"mock-{uuid.uuid4().hex[:8]}",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }

    def get_ticket(self, ticket_id: str) -> Optional[Dict[str, Any]]:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM tickets WHERE UPPER(id) = UPPER(?)", (ticket_id,)).fetchone()
        return dict(row) if row else None

    def list_open(self) -> List[Dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM tickets WHERE status != 'RESOLVED' ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]

import json
import re
import uuid
from dataclasses import asdict, dataclass
from typing import Any, Dict, Iterable, Optional

from backend.db import Database, utc_now_iso
from backend.tickets.base import ProviderError, TicketProvider, redact_secrets
from backend.tickets.mock_provider import MockProvider

VALID_PRIORITIES = {"P1", "P2", "P3", "P4"}


def detect_language_badge(text: str) -> str:
    if not text:
        return "EN"
    # Devanagari Unicode range
    if re.search(r"[\u0900-\u097F]", text):
        if re.search(r"(आहे|का|नाही|करा|झाले|वर|कमी|तपासा|हो)", text):
            return "मराठी"
        return "हिंदी"
    lower = text.lower()
    marathi_roman = {"aahe", "ahe", "kay", "kasa", "kara", "kela", "nako", "pudhe", "baba", "chalu", "banda", "bagh", "tapaas"}
    hinglish_roman = {"kya", "hai", "kar", "de", "banao", "batao", "haan", "han", "nahi", "ruko", "kitne", "dikhao", "chalu", "karo", "kaun"}
    words = set(re.findall(r"[a-z]+", lower))
    if words & marathi_roman:
        return "मराठी"
    if words & hinglish_roman:
        return "हिंदी"
    return "EN"


def _normalize_priority(priority: str) -> str:
    p = (priority or "P2").strip().upper()
    if p in VALID_PRIORITIES:
        return p
    if "1" in p or "CRIT" in p:
        return "P1"
    if "2" in p or "HIGH" in p:
        return "P2"
    if "3" in p or "MED" in p:
        return "P3"
    if "4" in p or "LOW" in p:
        return "P4"
    return "P2"


def _unavailable_message(provider_name: str, local_id: str, lang: str) -> str:
    label = provider_name.capitalize()
    if lang == "मराठी":
        return (
            f"{label} ticket tool सध्या उपलब्ध नाही. "
            f"कारवाई स्थानिक {local_id} मध्ये जतन करून automatic sync साठी queue केली आहे."
        )
    if lang == "हिंदी":
        return (
            f"{label} ticket tool abhi unavailable hai. "
            f"Action local {local_id} mein save karke automatic sync queue mein daal diya hai."
        )
    return (
        f"{label} ticket tool is currently unavailable. "
        f"Saved locally as {local_id} and queued for automatic background sync."
    )


@dataclass
class PendingAction:
    action_id: str
    tool_name: str
    args: Dict[str, Any]
    summary_text: str
    staged_at: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ToolExecutor:
    """
    Executes read-only NOC tools directly and enforces a strict server-side
    confirmation gate on all write tools (`create_ticket`, `set_priority`,
    `update_incident_log`, `generate_handover_summary`).
    Delegates ticketing persistence to the configured TicketProvider only AFTER
    explicit confirmation (`confirm_action(yes=True)`).
    """

    def __init__(
        self,
        db: Database,
        actor: str = "field-engineer",
        provider: Optional[TicketProvider] = None,
        secrets: Iterable[str] = (),
    ):
        self.db = db
        self.actor = actor
        self.provider: TicketProvider = provider or MockProvider(db)
        self.secrets = list(secrets)
        self.pending_action: Optional[PendingAction] = None

    def _audit(
        self,
        what: str,
        details: str,
        status: str,
        transcript_snippet: str = "",
        *,
        provider: Optional[str] = None,
        request_id: str = "",
        latency_ms: float = 0.0,
    ) -> None:
        safe_details = redact_secrets(details, self.secrets)
        self.db.record_audit(
            who=self.actor,
            what=what,
            details=safe_details,
            status=status,
            transcript_snippet=redact_secrets(transcript_snippet, self.secrets),
            provider=provider or self.provider.name,
            request_id=request_id,
            latency_ms=latency_ms,
        )

    def _resolve_device_name(self, device: str) -> str:
        query = (device or "").strip()
        if not query:
            return ""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT name FROM devices").fetchall()
        for r in rows:
            if r["name"].lower() == query.lower():
                return r["name"]
        q_norm = query.lower().replace("-", "").replace("_", "").replace(" ", "")
        for r in rows:
            n_norm = r["name"].lower().replace("-", "").replace("_", "").replace(" ", "")
            if q_norm in n_norm or n_norm in q_norm:
                return r["name"]
        return query

    # ---------------- READ-ONLY TOOLS ----------------

    def get_interface_status(self, device: str, interface: str = "", transcript_snippet: str = "") -> Dict[str, Any]:
        resolved_device = self._resolve_device_name(device)
        iface_query = (interface or "").strip()
        with self.db.connect() as conn:
            if iface_query:
                rows = conn.execute(
                    "SELECT * FROM interfaces WHERE LOWER(device) = LOWER(?) AND LOWER(name) = LOWER(?)",
                    (resolved_device, iface_query),
                ).fetchall()
                if not rows:
                    rows = conn.execute(
                        "SELECT * FROM interfaces WHERE LOWER(device) = LOWER(?) AND LOWER(name) LIKE LOWER(?)",
                        (resolved_device, f"%{iface_query}%"),
                    ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM interfaces WHERE LOWER(device) = LOWER(?) ORDER BY id",
                    (resolved_device,),
                ).fetchall()

        interfaces = [dict(r) for r in rows]
        self._audit(
            "GET_INTERFACE_STATUS",
            f"Queried device={resolved_device or device}, interface={iface_query or 'ALL'} ({len(interfaces)} rows)",
            "READ_ONLY",
            transcript_snippet,
            provider="local",
        )
        if not interfaces:
            return {
                "ok": False,
                "device": resolved_device or device,
                "interface": iface_query,
                "error": f"No matching interface found on {resolved_device or device}.",
                "interfaces": [],
            }
        return {
            "ok": True,
            "device": interfaces[0]["device"],
            "interfaces": interfaces,
        }

    def get_recent_alerts(self, device: str = "", transcript_snippet: str = "") -> Dict[str, Any]:
        resolved_device = self._resolve_device_name(device) if device else ""
        with self.db.connect() as conn:
            if resolved_device:
                rows = conn.execute(
                    "SELECT * FROM alerts WHERE LOWER(device) = LOWER(?) ORDER BY id DESC LIMIT 10",
                    (resolved_device,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT 10").fetchall()
        alerts = [dict(r) for r in rows]
        self._audit(
            "GET_RECENT_ALERTS",
            f"Queried alerts for device={resolved_device or 'ALL'} ({len(alerts)} alerts)",
            "READ_ONLY",
            transcript_snippet,
            provider="local",
        )
        return {
            "ok": True,
            "device": resolved_device or "ALL",
            "alerts": alerts,
        }

    def list_open_tickets(self, transcript_snippet: str = "") -> Dict[str, Any]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tickets WHERE status != 'RESOLVED' ORDER BY id DESC"
            ).fetchall()
        tickets = [dict(r) for r in rows]
        self._audit(
            "LIST_OPEN_TICKETS",
            f"Listed {len(tickets)} open tickets",
            "READ_ONLY",
            transcript_snippet,
        )
        return {
            "ok": True,
            "tickets": tickets,
        }

    # ---------------- WRITE TOOLS (CONFIRMATION-GATED) ----------------

    def _stage_action(
        self,
        tool_name: str,
        args: Dict[str, Any],
        summary_text: str,
        transcript_snippet: str = "",
    ) -> Dict[str, Any]:
        pending = PendingAction(
            action_id=f"ACT-{uuid.uuid4().hex[:8].upper()}",
            tool_name=tool_name,
            args=args,
            summary_text=summary_text,
            staged_at=utc_now_iso(),
        )
        self.pending_action = pending
        self._audit(
            f"STAGE_{tool_name.upper()}",
            f"Staged {pending.action_id}: {summary_text} | args={json.dumps(args)}",
            "AWAITING_CONFIRMATION",
            transcript_snippet,
        )
        return {
            "status": "awaiting_confirmation",
            "requires_confirmation": True,
            "pending_action": pending.to_dict(),
            "message": f"Staged pending action ({summary_text}). Ask user to confirm with yes/haan or cancel/amend.",
        }

    def create_ticket(
        self,
        device: str,
        summary: str,
        priority: str = "P2",
        transcript_snippet: str = "",
    ) -> Dict[str, Any]:
        resolved_device = self._resolve_device_name(device)
        norm_priority = _normalize_priority(priority)
        clean_summary = (summary or f"Fault reported on {resolved_device}").strip()
        args = {"device": resolved_device, "summary": clean_summary, "priority": norm_priority}
        return self._stage_action(
            "create_ticket",
            args,
            f"Create {norm_priority} ticket on {resolved_device}: {clean_summary}",
            transcript_snippet,
        )

    def set_priority(
        self,
        ticket_id: str,
        priority: str,
        transcript_snippet: str = "",
    ) -> Dict[str, Any]:
        norm_priority = _normalize_priority(priority)
        clean_id = (ticket_id or "").strip().upper()
        if self.pending_action and self.pending_action.tool_name == "create_ticket" and (
            not clean_id or clean_id in {"PENDING", "LATEST", "NEW"}
        ):
            return self.amend_pending_action(priority=norm_priority, transcript_snippet=transcript_snippet)

        args = {"ticket_id": clean_id, "priority": norm_priority}
        return self._stage_action(
            "set_priority",
            args,
            f"Change ticket {clean_id} priority to {norm_priority}",
            transcript_snippet,
        )

    def update_incident_log(
        self,
        ticket_id: str,
        note: str,
        transcript_snippet: str = "",
    ) -> Dict[str, Any]:
        clean_id = (ticket_id or "").strip().upper()
        clean_note = (note or "").strip()
        args = {"ticket_id": clean_id, "note": clean_note}
        return self._stage_action(
            "update_incident_log",
            args,
            f"Add incident log note to {clean_id}: {clean_note}",
            transcript_snippet,
        )

    def generate_handover_summary(self, transcript_snippet: str = "") -> Dict[str, Any]:
        return self._stage_action(
            "generate_handover_summary",
            {},
            "Generate and record shift handover summary across open tickets and critical alerts",
            transcript_snippet,
        )

    def amend_pending_action(
        self,
        priority: Optional[str] = None,
        summary: Optional[str] = None,
        note: Optional[str] = None,
        transcript_snippet: str = "",
    ) -> Dict[str, Any]:
        if not self.pending_action:
            return {
                "status": "no_pending_action",
                "message": "There is no pending action to amend.",
            }
        pa = self.pending_action
        if priority and pa.tool_name in {"create_ticket", "set_priority"}:
            pa.args["priority"] = _normalize_priority(priority)
        if summary and pa.tool_name == "create_ticket":
            pa.args["summary"] = summary.strip()
        if note and pa.tool_name == "update_incident_log":
            pa.args["note"] = note.strip()

        if pa.tool_name == "create_ticket":
            pa.summary_text = f"Create {pa.args['priority']} ticket on {pa.args['device']}: {pa.args['summary']}"
        elif pa.tool_name == "set_priority":
            pa.summary_text = f"Change ticket {pa.args['ticket_id']} priority to {pa.args['priority']}"
        elif pa.tool_name == "update_incident_log":
            pa.summary_text = f"Add incident log note to {pa.args['ticket_id']}: {pa.args['note']}"

        self._audit(
            f"AMEND_{pa.tool_name.upper()}",
            f"Amended {pa.action_id}: {pa.summary_text}",
            "AWAITING_CONFIRMATION",
            transcript_snippet,
        )
        return {
            "status": "awaiting_confirmation",
            "amended": True,
            "requires_confirmation": True,
            "pending_action": pa.to_dict(),
            "message": f"Updated pending action ({pa.summary_text}). Ask user to confirm.",
        }

    def confirm_action(
        self,
        yes: bool,
        amended_priority: Optional[str] = None,
        transcript_snippet: str = "",
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        # Idempotent replay guard: repeated confirmation with same key never executes twice
        if yes and idempotency_key:
            cached = self.db.get_idempotency_result(idempotency_key)
            if cached is not None:
                self.pending_action = None
                return {**cached, "idempotent_replay": True}

        if not self.pending_action:
            return {
                "status": "no_pending_action",
                "executed": False,
                "message": "No pending action awaiting confirmation.",
            }

        pa = self.pending_action
        if amended_priority and pa.tool_name in {"create_ticket", "set_priority"}:
            self.amend_pending_action(priority=amended_priority, transcript_snippet=transcript_snippet)

        if not yes:
            self.pending_action = None
            self._audit(
                pa.tool_name.upper(),
                f"Cancelled {pa.action_id}: {pa.summary_text}",
                "CANCELLED",
                transcript_snippet,
            )
            return {
                "status": "cancelled",
                "executed": False,
                "cancelled_action": pa.to_dict(),
                "message": f"Cancelled: {pa.summary_text}.",
            }

        idem_key = idempotency_key or pa.action_id
        cached_pa = self.db.get_idempotency_result(idem_key)
        if cached_pa is not None:
            self.pending_action = None
            return {**cached_pa, "idempotent_replay": True}

        result = self._execute_staged(pa, transcript_snippet, idempotency_key=idem_key)
        if result.get("executed") or result.get("queued"):
            self.db.save_idempotency_result(idem_key, pa.tool_name, result)
        self.pending_action = None
        return result

    def _execute_staged(
        self,
        pa: PendingAction,
        transcript_snippet: str = "",
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        idem_key = idempotency_key or pa.action_id
        now = utc_now_iso()
        lang = detect_language_badge(transcript_snippet)

        if pa.tool_name == "create_ticket":
            device = pa.args["device"]
            summary = pa.args["summary"]
            priority = pa.args["priority"]
            details = f"Device: {device}\nSummary: {summary}\nPriority: {priority}\nActor: {self.actor}"

            if self.provider.name == "mock":
                ext = self.provider.create_ticket(
                    device=device,
                    summary=summary,
                    priority=priority,
                    details=details,
                    idempotency_key=idem_key,
                )
                ticket_id = str(ext["id"])
                req_id = str(ext.get("request_id", ""))
                lat_ms = float(ext.get("latency_ms", 0.0))
                self._audit(
                    "CREATE_TICKET",
                    f"Created {ticket_id} ({priority}) on {device}: {summary}",
                    "EXECUTED",
                    transcript_snippet,
                    provider="mock",
                    request_id=req_id,
                    latency_ms=lat_ms,
                )
                return {
                    "status": "executed",
                    "executed": True,
                    "synced": True,
                    "sync_status": "synced",
                    "provider": "mock",
                    "ticket_id": ticket_id,
                    "external_id": ticket_id,
                    "external_url": "",
                    "priority": priority,
                    "device": device,
                    "summary": summary,
                    "request_id": req_id,
                    "latency_ms": lat_ms,
                    "message": f"Ticket {ticket_id} created with priority {priority}.",
                }

            # External ticketing provider (Jira / ServiceNow / Webhook)
            with self.db.connect() as conn:
                local_id = self.db.next_local_ticket_id(conn)

            try:
                ext = self.provider.create_ticket(
                    device=device,
                    summary=summary,
                    priority=priority,
                    details=details,
                    idempotency_key=idem_key,
                )
                ext_id = str(ext.get("id") or local_id)
                ext_url = str(ext.get("url") or "")
                req_id = str(ext.get("request_id") or "")
                lat_ms = float(ext.get("latency_ms") or 0.0)

                with self.db.connect() as conn:
                    conn.execute(
                        """
                        INSERT INTO tickets (
                            id, device, summary, priority, status,
                            external_id, external_url, provider, sync_status,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (local_id, device, summary, priority, "OPEN", ext_id, ext_url, self.provider.name, "synced", now, now),
                    )
                    conn.execute(
                        "INSERT INTO incident_log (ticket_id, note, author, created_at) VALUES (?, ?, ?, ?)",
                        (local_id, f"Created external ticket {ext_id} via {self.provider.name}: {summary}", self.actor, now),
                    )
                    self.db.record_audit_on_conn(
                        conn,
                        who=self.actor,
                        what="CREATE_TICKET",
                        details=f"Created {ext_id} (local {local_id}, {priority}) on {device}: {summary}",
                        status="EXECUTED",
                        transcript_snippet=redact_secrets(transcript_snippet, self.secrets),
                        provider=self.provider.name,
                        request_id=req_id,
                        latency_ms=lat_ms,
                    )

                # Spoken confirmation MUST include short ticket ID only, never the full URL.
                return {
                    "status": "executed",
                    "executed": True,
                    "synced": True,
                    "sync_status": "synced",
                    "provider": self.provider.name,
                    "ticket_id": ext_id,
                    "local_ticket_id": local_id,
                    "external_id": ext_id,
                    "external_url": ext_url,
                    "priority": priority,
                    "device": device,
                    "summary": summary,
                    "request_id": req_id,
                    "latency_ms": lat_ms,
                    "message": f"Ticket {ext_id} created with priority {priority}.",
                }

            except ProviderError as exc:
                safe_err = redact_secrets(exc.message, self.secrets)
                with self.db.connect() as conn:
                    conn.execute(
                        """
                        INSERT INTO tickets (
                            id, device, summary, priority, status,
                            external_id, external_url, provider, sync_status,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (local_id, device, summary, priority, "OPEN", "", "", self.provider.name, "pending", now, now),
                    )
                    conn.execute(
                        "INSERT INTO incident_log (ticket_id, note, author, created_at) VALUES (?, ?, ?, ?)",
                        (local_id, f"Saved locally ({self.provider.name} unavailable; queued for sync): {summary}", self.actor, now),
                    )
                    self.db.record_audit_on_conn(
                        conn,
                        who=self.actor,
                        what="CREATE_TICKET",
                        details=f"Provider {self.provider.name} unavailable ({safe_err}); queued {local_id}",
                        status="QUEUED_RETRY",
                        transcript_snippet=redact_secrets(transcript_snippet, self.secrets),
                        provider=self.provider.name,
                        request_id=exc.request_id,
                        latency_ms=exc.latency_ms,
                    )
                self.db.enqueue_sync_action(
                    idempotency_key=idem_key,
                    action_type="create_ticket",
                    local_ticket_id=local_id,
                    payload={"device": device, "summary": summary, "priority": priority, "details": details},
                    provider=self.provider.name,
                    last_error=safe_err,
                )
                return {
                    "status": "queued",
                    "executed": True,
                    "queued": True,
                    "synced": False,
                    "sync_status": "pending",
                    "provider": self.provider.name,
                    "ticket_id": local_id,
                    "local_ticket_id": local_id,
                    "priority": priority,
                    "device": device,
                    "summary": summary,
                    "request_id": exc.request_id,
                    "latency_ms": exc.latency_ms,
                    "message": _unavailable_message(self.provider.name, local_id, lang),
                }

        if pa.tool_name == "set_priority":
            tid = pa.args["ticket_id"]
            prio = pa.args["priority"]
            existing = self.db.get_ticket_by_any_id(tid)

            if self.provider.name == "mock":
                ext = self.provider.set_priority(tid, prio, idempotency_key=idem_key)
                if not ext.get("ok"):
                    self._audit(
                        "SET_PRIORITY",
                        f"Ticket {tid} not found for priority update to {prio}",
                        "FAILED",
                        transcript_snippet,
                        provider="mock",
                        request_id=str(ext.get("request_id", "")),
                        latency_ms=float(ext.get("latency_ms", 0.0)),
                    )
                    return {"status": "error", "executed": False, "message": f"Ticket {tid} not found."}
                self._audit(
                    "SET_PRIORITY",
                    f"Updated {ext['id']} priority {ext['old_priority']} -> {prio}",
                    "EXECUTED",
                    transcript_snippet,
                    provider="mock",
                    request_id=str(ext.get("request_id", "")),
                    latency_ms=float(ext.get("latency_ms", 0.0)),
                )
                return {
                    "status": "executed",
                    "executed": True,
                    "synced": True,
                    "sync_status": "synced",
                    "provider": "mock",
                    "ticket_id": ext["id"],
                    "old_priority": ext["old_priority"],
                    "new_priority": prio,
                    "request_id": str(ext.get("request_id", "")),
                    "latency_ms": float(ext.get("latency_ms", 0.0)),
                    "message": f"Ticket {ext['id']} updated to {prio}.",
                }

            local_id = existing["id"] if existing else tid
            target_id = (existing["external_id"] if existing and existing.get("external_id") else tid)
            old_prio = existing["priority"] if existing else "UNKNOWN"

            try:
                ext = self.provider.set_priority(target_id, prio, idempotency_key=idem_key)
                req_id = str(ext.get("request_id") or "")
                lat_ms = float(ext.get("latency_ms") or 0.0)
                with self.db.connect() as conn:
                    if existing:
                        conn.execute(
                            "UPDATE tickets SET priority = ?, sync_status = 'synced', updated_at = ? WHERE id = ?",
                            (prio, now, local_id),
                        )
                    conn.execute(
                        "INSERT INTO incident_log (ticket_id, note, author, created_at) VALUES (?, ?, ?, ?)",
                        (local_id, f"Priority updated to {prio} on {target_id} ({self.provider.name}).", self.actor, now),
                    )
                    self.db.record_audit_on_conn(
                        conn,
                        who=self.actor,
                        what="SET_PRIORITY",
                        details=f"Updated {target_id} priority {old_prio} -> {prio}",
                        status="EXECUTED",
                        transcript_snippet=redact_secrets(transcript_snippet, self.secrets),
                        provider=self.provider.name,
                        request_id=req_id,
                        latency_ms=lat_ms,
                    )
                return {
                    "status": "executed",
                    "executed": True,
                    "synced": True,
                    "sync_status": "synced",
                    "provider": self.provider.name,
                    "ticket_id": target_id,
                    "local_ticket_id": local_id,
                    "old_priority": old_prio,
                    "new_priority": prio,
                    "request_id": req_id,
                    "latency_ms": lat_ms,
                    "message": f"Ticket {target_id} updated to {prio}.",
                }
            except ProviderError as exc:
                safe_err = redact_secrets(exc.message, self.secrets)
                with self.db.connect() as conn:
                    if existing:
                        conn.execute(
                            "UPDATE tickets SET priority = ?, sync_status = 'pending', updated_at = ? WHERE id = ?",
                            (prio, now, local_id),
                        )
                    conn.execute(
                        "INSERT INTO incident_log (ticket_id, note, author, created_at) VALUES (?, ?, ?, ?)",
                        (local_id, f"Priority change to {prio} queued ({self.provider.name} unavailable).", self.actor, now),
                    )
                    self.db.record_audit_on_conn(
                        conn,
                        who=self.actor,
                        what="SET_PRIORITY",
                        details=f"Provider {self.provider.name} unavailable ({safe_err}); queued priority {prio} on {local_id}",
                        status="QUEUED_RETRY",
                        transcript_snippet=redact_secrets(transcript_snippet, self.secrets),
                        provider=self.provider.name,
                        request_id=exc.request_id,
                        latency_ms=exc.latency_ms,
                    )
                self.db.enqueue_sync_action(
                    idempotency_key=idem_key,
                    action_type="set_priority",
                    local_ticket_id=local_id,
                    payload={"ticket_id": target_id, "priority": prio},
                    provider=self.provider.name,
                    last_error=safe_err,
                )
                return {
                    "status": "queued",
                    "executed": True,
                    "queued": True,
                    "synced": False,
                    "sync_status": "pending",
                    "provider": self.provider.name,
                    "ticket_id": local_id,
                    "old_priority": old_prio,
                    "new_priority": prio,
                    "request_id": exc.request_id,
                    "latency_ms": exc.latency_ms,
                    "message": _unavailable_message(self.provider.name, local_id, lang),
                }

        if pa.tool_name == "update_incident_log":
            tid = pa.args["ticket_id"]
            note = pa.args["note"]
            existing = self.db.get_ticket_by_any_id(tid)

            if self.provider.name == "mock":
                ext = self.provider.add_note(tid, note, idempotency_key=idem_key)
                self._audit(
                    "UPDATE_INCIDENT_LOG",
                    f"Logged note on {ext['id']}: {note}",
                    "EXECUTED",
                    transcript_snippet,
                    provider="mock",
                    request_id=str(ext.get("request_id", "")),
                    latency_ms=float(ext.get("latency_ms", 0.0)),
                )
                return {
                    "status": "executed",
                    "executed": True,
                    "synced": True,
                    "sync_status": "synced",
                    "provider": "mock",
                    "ticket_id": ext["id"],
                    "note": note,
                    "request_id": str(ext.get("request_id", "")),
                    "latency_ms": float(ext.get("latency_ms", 0.0)),
                    "message": f"Incident log updated on {ext['id']}.",
                }

            local_id = existing["id"] if existing else tid
            target_id = (existing["external_id"] if existing and existing.get("external_id") else tid)
            try:
                ext = self.provider.add_note(target_id, note, idempotency_key=idem_key)
                req_id = str(ext.get("request_id") or "")
                lat_ms = float(ext.get("latency_ms") or 0.0)
                with self.db.connect() as conn:
                    conn.execute(
                        "INSERT INTO incident_log (ticket_id, note, author, created_at) VALUES (?, ?, ?, ?)",
                        (local_id, note, self.actor, now),
                    )
                    if existing:
                        conn.execute("UPDATE tickets SET updated_at = ? WHERE id = ?", (now, local_id))
                    self.db.record_audit_on_conn(
                        conn,
                        who=self.actor,
                        what="UPDATE_INCIDENT_LOG",
                        details=f"Logged note on {target_id}: {note}",
                        status="EXECUTED",
                        transcript_snippet=redact_secrets(transcript_snippet, self.secrets),
                        provider=self.provider.name,
                        request_id=req_id,
                        latency_ms=lat_ms,
                    )
                return {
                    "status": "executed",
                    "executed": True,
                    "synced": True,
                    "sync_status": "synced",
                    "provider": self.provider.name,
                    "ticket_id": target_id,
                    "local_ticket_id": local_id,
                    "note": note,
                    "request_id": req_id,
                    "latency_ms": lat_ms,
                    "message": f"Incident log updated on {target_id}.",
                }
            except ProviderError as exc:
                safe_err = redact_secrets(exc.message, self.secrets)
                with self.db.connect() as conn:
                    conn.execute(
                        "INSERT INTO incident_log (ticket_id, note, author, created_at) VALUES (?, ?, ?, ?)",
                        (local_id, note, self.actor, now),
                    )
                    if existing:
                        conn.execute(
                            "UPDATE tickets SET sync_status = 'pending', updated_at = ? WHERE id = ?",
                            (now, local_id),
                        )
                    self.db.record_audit_on_conn(
                        conn,
                        who=self.actor,
                        what="UPDATE_INCIDENT_LOG",
                        details=f"Provider {self.provider.name} unavailable ({safe_err}); queued note for {local_id}",
                        status="QUEUED_RETRY",
                        transcript_snippet=redact_secrets(transcript_snippet, self.secrets),
                        provider=self.provider.name,
                        request_id=exc.request_id,
                        latency_ms=exc.latency_ms,
                    )
                self.db.enqueue_sync_action(
                    idempotency_key=idem_key,
                    action_type="add_note",
                    local_ticket_id=local_id,
                    payload={"ticket_id": target_id, "note": note},
                    provider=self.provider.name,
                    last_error=safe_err,
                )
                return {
                    "status": "queued",
                    "executed": True,
                    "queued": True,
                    "synced": False,
                    "sync_status": "pending",
                    "provider": self.provider.name,
                    "ticket_id": local_id,
                    "note": note,
                    "request_id": exc.request_id,
                    "latency_ms": exc.latency_ms,
                    "message": _unavailable_message(self.provider.name, local_id, lang),
                }

        if pa.tool_name == "generate_handover_summary":
            with self.db.connect() as conn:
                open_tickets = [
                    dict(r)
                    for r in conn.execute("SELECT * FROM tickets WHERE status != 'RESOLVED' ORDER BY priority, id").fetchall()
                ]
                crit_alerts = [
                    dict(r)
                    for r in conn.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT 5").fetchall()
                ]
                p1_count = sum(1 for t in open_tickets if t["priority"] == "P1")
                ticket_lines = [
                    f"{(t.get('external_id') or t['id'])} ({t['priority']} {t['device']}): {t['summary']}"
                    for t in open_tickets
                ]
                handover_text = (
                    f"Shift Handover ({now}): {len(open_tickets)} open tickets ({p1_count} P1), "
                    f"{len(crit_alerts)} recent alerts. Top items: " + "; ".join(ticket_lines[:3])
                )
                target_tid = open_tickets[0]["id"] if open_tickets else "HANDOVER"
                conn.execute(
                    "INSERT INTO incident_log (ticket_id, note, author, created_at) VALUES (?, ?, ?, ?)",
                    (target_tid, f"[SHIFT HANDOVER] {handover_text}", self.actor, now),
                )
                self.db.record_audit_on_conn(
                    conn,
                    who=self.actor,
                    what="GENERATE_HANDOVER_SUMMARY",
                    details=handover_text,
                    status="EXECUTED",
                    transcript_snippet=redact_secrets(transcript_snippet, self.secrets),
                    provider=self.provider.name,
                )
            return {
                "status": "executed",
                "executed": True,
                "handover_summary": handover_text,
                "open_ticket_count": len(open_tickets),
                "p1_count": p1_count,
                "tickets": open_tickets,
                "message": handover_text,
            }

        return {"status": "error", "executed": False, "message": f"Unknown staged tool {pa.tool_name}"}

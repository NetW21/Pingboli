import asyncio
import json
import logging
from typing import Any, Dict, Iterable

from backend.db import Database
from backend.tickets.base import ProviderError, TicketProvider, redact_secrets

logger = logging.getLogger("pingboli.tickets.sync")


def process_sync_queue_once(
    db: Database,
    provider: TicketProvider,
    secrets: Iterable[str] = (),
) -> Dict[str, Any]:
    """
    Attempts to replay queued ticketing writes in order.
    Returns {processed, synced, failed, remaining}.
    """
    items = db.get_pending_sync_items(limit=25)
    synced = 0
    failed = 0

    for item in items:
        queue_id = int(item["id"])
        action_type = str(item["action_type"])
        local_ticket_id = str(item["local_ticket_id"] or "")
        idem_key = str(item["idempotency_key"])
        attempts = int(item["attempts"] or 0) + 1
        try:
            payload = json.loads(item["payload_json"])
        except ValueError:
            payload = {}

        try:
            if action_type == "create_ticket":
                ext = provider.create_ticket(
                    device=str(payload.get("device", "")),
                    summary=str(payload.get("summary", "")),
                    priority=str(payload.get("priority", "P2")),
                    details=str(payload.get("details", "")),
                    idempotency_key=idem_key,
                )
                ext_id = str(ext.get("id") or local_ticket_id)
                ext_url = str(ext.get("url") or "")
                db.update_ticket_external_info(
                    local_ticket_id,
                    external_id=ext_id,
                    external_url=ext_url,
                    provider=provider.name,
                    sync_status="synced",
                )
                db.mark_sync_completed(queue_id)
                db.record_audit(
                    who="sync-worker",
                    what="SYNC_CREATE_TICKET",
                    details=f"Synced {local_ticket_id} -> {ext_id} via {provider.name}",
                    status="EXECUTED",
                    provider=provider.name,
                    request_id=str(ext.get("request_id", "")),
                    latency_ms=float(ext.get("latency_ms", 0.0)),
                )
                synced += 1

            elif action_type == "set_priority":
                row = db.get_ticket_by_any_id(local_ticket_id) if local_ticket_id else None
                target_id = (
                    (row["external_id"] if row and row.get("external_id") else None)
                    or str(payload.get("ticket_id") or local_ticket_id)
                )
                ext = provider.set_priority(
                    ticket_id=target_id,
                    priority=str(payload.get("priority", "P2")),
                    idempotency_key=idem_key,
                )
                if row:
                    db.update_ticket_external_info(row["id"], sync_status="synced")
                db.mark_sync_completed(queue_id)
                db.record_audit(
                    who="sync-worker",
                    what="SYNC_SET_PRIORITY",
                    details=f"Synced priority {payload.get('priority')} on {target_id} via {provider.name}",
                    status="EXECUTED",
                    provider=provider.name,
                    request_id=str(ext.get("request_id", "")),
                    latency_ms=float(ext.get("latency_ms", 0.0)),
                )
                synced += 1

            elif action_type == "add_note":
                row = db.get_ticket_by_any_id(local_ticket_id) if local_ticket_id else None
                target_id = (
                    (row["external_id"] if row and row.get("external_id") else None)
                    or str(payload.get("ticket_id") or local_ticket_id)
                )
                ext = provider.add_note(
                    ticket_id=target_id,
                    note=str(payload.get("note", "")),
                    idempotency_key=idem_key,
                )
                if row:
                    db.update_ticket_external_info(row["id"], sync_status="synced")
                db.mark_sync_completed(queue_id)
                db.record_audit(
                    who="sync-worker",
                    what="SYNC_ADD_NOTE",
                    details=f"Synced note on {target_id} via {provider.name}",
                    status="EXECUTED",
                    provider=provider.name,
                    request_id=str(ext.get("request_id", "")),
                    latency_ms=float(ext.get("latency_ms", 0.0)),
                )
                synced += 1

            else:
                db.mark_sync_completed(queue_id)
                synced += 1

        except ProviderError as exc:
            failed += 1
            safe_err = redact_secrets(exc.message, secrets)
            db.mark_sync_retry_failed(queue_id, attempts, safe_err)
            db.record_audit(
                who="sync-worker",
                what=f"SYNC_RETRY_{action_type.upper()}",
                details=f"Retry #{attempts} failed for {local_ticket_id}: {safe_err}",
                status="PENDING_RETRY",
                provider=provider.name,
                request_id=exc.request_id,
                latency_ms=exc.latency_ms,
            )
        except Exception as exc:
            failed += 1
            safe_err = redact_secrets(str(exc), secrets)
            db.mark_sync_retry_failed(queue_id, attempts, safe_err)

    remaining = len(db.get_pending_sync_items(limit=100))
    return {
        "processed": len(items),
        "synced": synced,
        "failed": failed,
        "remaining": remaining,
    }


async def run_sync_loop(app: Any, interval_sec: float = 15.0) -> None:
    while True:
        try:
            await asyncio.sleep(interval_sec)
            db: Database = app.state.db
            provider: TicketProvider = app.state.ticket_provider
            secrets = app.state.settings.secret_values()
            if provider.name != "mock" and db.get_pending_sync_items(limit=1):
                summary = await asyncio.to_thread(process_sync_queue_once, db, provider, secrets)
                if summary["synced"] > 0:
                    await app.state.manager.broadcast_state(db)
        except asyncio.CancelledError:
            break
        except Exception:
            logger.exception("Background ticket sync worker error")

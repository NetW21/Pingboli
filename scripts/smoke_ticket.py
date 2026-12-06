#!/usr/bin/env python3
"""
Smoke test for the configured TICKET_PROVIDER (mock | jira | servicenow | webhook).
Creates a ticket, updates priority (P2 -> P1), adds a note, and reads back the ticket.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from backend.config import load_settings
from backend.db import Database
from backend.tickets import ProviderError, build_ticket_provider


def main() -> int:
    settings = load_settings()
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "smoke_ticket.db"))
        provider = build_ticket_provider(settings, db)
        print(f"Configured TICKET_PROVIDER={provider.name}")

        try:
            created = provider.create_ticket(
                device="Fortigate-01",
                summary="Smoke test: port2 CRC spike & duplex mismatch",
                priority="P2",
                details="PingBoli smoke_ticket.py verification run.",
                idempotency_key="smoke-create-001",
            )
            ticket_id = str(created["id"])
            print("1) Created:", json.dumps(created))

            prio = provider.set_priority(ticket_id, "P1", idempotency_key="smoke-prio-001")
            print("2) Updated priority P2 -> P1:", json.dumps(prio))

            note = provider.add_note(
                ticket_id,
                "Smoke note: inspected 10G SFP transceiver and cleaned LC fiber.",
                idempotency_key="smoke-note-001",
            )
            print("3) Added note:", json.dumps(note))

            fetched = provider.get_ticket(ticket_id)
            print("4) Read back:", json.dumps(fetched))
            return 0
        except ProviderError as exc:
            print(
                f"Smoke test failed ({exc.provider}, status={exc.status_code}, req={exc.request_id}): {exc.message}",
                file=sys.stderr,
            )
            return 1


if __name__ == "__main__":
    raise SystemExit(main())

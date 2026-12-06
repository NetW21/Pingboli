# PingBoli

Real-time Hinglish, Marathi, and English voice assistant for NOC/SOC and data-center field engineers working hands-free in noisy server aisles.

## Architecture

```mermaid
flowchart LR
    Mic["Browser Mic (AudioWorklet 16 kHz PCM16)"] -->|WebSocket /ws/voice| Bridge["FastAPI Live Bridge (Python 3.11)"]
    Noise["Rack Fan Noise Mixer (74 dBA Demo)"] --> Mic
    Bridge <-->|"client.aio.live.connect (v1beta)\n16kHz in / 24kHz out + VAD + Resumption"| Gemini["Gemini Live API\n(GEMINI_LIVE_MODEL)"]
    Bridge -->|24 kHz PCM + Transcripts + State| Queue["Gapless Playback Queue\n(Instant Flush on Interrupted)"]
    Bridge -->|Tool Calls| Gate["Server-Side Confirmation Gate"]
    Gate -->|Read-Only Queries| DB[("SQLite: Devices, Interfaces, Alerts, Sync Queue")]
    Gate -->|"Staged Writes -> confirm_action(yes)"| Provider["TicketProvider\n(mock | jira | servicenow | webhook)"]
    Provider -->|On Outage / 5xx| SyncQ["Pending Sync Queue + Background Retry"]
    Gate -->|Every Action| Audit[("Audit Log (provider, req_id, latency, snippet)")]
    API["REST: /inject, /api/state, /api/tickets/sync, /api/metrics"] <--> DB
```

## Key Features
- **Native Audio-to-Audio Pipeline**: Browser `AudioWorklet` captures 16 kHz PCM16 over WebSocket to FastAPI (`google-genai` `client.aio.live.connect`), streaming 24 kHz PCM back into a gapless `AudioBufferSourceNode` queue.
- **Barge-In & VAD**: Handles Gemini Live `interrupted` events to flush the audio playback queue instantaneously and supports mid-sentence spoken amendments (`"Ruko, P1 kar de"`).
- **Server-Side Confirmation Gate**: Read-only tools (`get_interface_status`, `get_recent_alerts`, `list_open_tickets`) execute immediately; write tools (`create_ticket`, `set_priority`, `update_incident_log`, `generate_handover_summary`) stage a `pending_action` and dispatch to the configured `TicketProvider` only after `confirm_action(yes=True)`.
- **Pluggable Ticketing Providers & Reliability**: Supports `mock` (SQLite), `jira` (Cloud REST v3 + ADF), `servicenow` (Table API), and `webhook` (JSON POST stub) via `TICKET_PROVIDER`. Enforces a 5s HTTP timeout, backoff retries on `429`/`5xx`, per-action idempotency keys, secret redaction in audit logs, and automatic background queue sync on outages.
- **Read-Only Devices + Noise Mode**: Devices (`Fortigate-01`, `Checkpoint-02`, `F5-LB-01`, `Core-SW-03`) are strictly read-only; toggleable procedural rack fan noise (`~74 dBA`) and text-input/scripted demo fallback are built in.
- **Operations Economics (`/metrics`)**: Tracks per-turn latency, rolling average, interruptions, tool success rate, editable manual baseline comparison (default 4.0 min), and env-configured unit costs.

## Ticketing Provider Setup

Configure `TICKET_PROVIDER` in `.env` (default `mock`):

### 1. Mock (Default SQLite)
```env
TICKET_PROVIDER="mock"
```
No external credentials needed; tickets persist in local SQLite (`backend/pingboli.db`).

### 2. Jira Cloud (REST v3)
Uses Basic Auth (`JIRA_EMAIL` + Atlassian API token), Atlassian Document Format descriptions/comments, and maps `P1–P4` via `PRIORITY_MAP` (`Highest`, `High`, `Medium`, `Low`).
```env
TICKET_PROVIDER="jira"
JIRA_BASE_URL="https://your-org.atlassian.net"
JIRA_EMAIL="noc-bot@your-org.com"
JIRA_API_TOKEN="your-atlassian-api-token"
JIRA_PROJECT_KEY="NOC"
JIRA_ISSUE_TYPE="Task"
```

### 3. ServiceNow (Table API)
Supports Basic Auth or OAuth Bearer token (`SERVICENOW_OAUTH_TOKEN`), maps `P1–P4` to `impact`/`urgency`, and posts incident-log updates to `work_notes`.
```env
TICKET_PROVIDER="servicenow"
SERVICENOW_INSTANCE_URL="https://dev12345.service-now.com"
SERVICENOW_USERNAME="admin"
SERVICENOW_PASSWORD="your-password"
# Or SERVICENOW_OAUTH_TOKEN="your-bearer-token"
SERVICENOW_CALLER_ID=""
SERVICENOW_ASSIGNMENT_GROUP=""
```

### 4. Generic Webhook (Freshservice / Zendesk / PagerDuty stub)
```env
TICKET_PROVIDER="webhook"
WEBHOOK_TICKET_URL="https://your-webhook-endpoint.example.com/tickets"
WEBHOOK_AUTH_TOKEN="optional-bearer-token"
```

Verify any configured provider end-to-end (create -> P2→P1 -> add note -> read back):
```bash
.venv/bin/python scripts/smoke_ticket.py
```

## Quick Start (One Command)

```bash
cp .env.example .env
# Add GEMINI_API_KEY and GEMINI_LIVE_MODEL in .env (optional: app works in text/demo mode without a key)
./scripts/start.sh
```

Then open `http://localhost:3000`.

## Demo Script
1. **Toggle Noise Mode** in the Voice Panel to simulate `74 dBA` data-center rack fan noise.
2. **Hinglish Query + Live Fault Injection**: Click **Inject Fault** (or run Scenario 01) to raise CRC errors on `Fortigate-01` `port2`, then ask: `"Fortigate-01 port2 par CRC errors kitne hain?"`
3. **Confirmation Gate + Mid-Sentence Interruption**: Say `"Fortigate-01 port2 ke liye P2 ticket banao"`, inspect the Confirmation Gate banner, interrupt with `"Ruko, isko P1 kar de"`, then confirm with `"Haan confirm karo"`.
4. **Marathi Incident Note**: Ask `"Checkpoint-02 वर काय alert आहे?"`, add an incident note to the ticket, and confirm with `"हो confirm करा"`.
5. **Shift Handover & Metrics**: Say `"Generate shift handover summary"`, confirm, and visit `/metrics` to inspect latency, interruption count, time saved vs manual baseline, and cost per interaction.

## Tests & Deployment
- **Unit tests**: `.venv/bin/python -m pytest -v`
- **Provider smoke test**: `.venv/bin/python scripts/smoke_ticket.py`
- **Cloud Run deploy**: See [`docs/CLOUD_RUN.md`](docs/CLOUD_RUN.md) and [`Dockerfile`](Dockerfile).

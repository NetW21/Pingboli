import asyncio
import base64
import json
import logging
import time
import uuid
from typing import Any, Dict, List, Optional

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from backend.config import Settings
from backend.db import Database, utc_now_iso
from backend.fallback_agent import FallbackTextAgent, detect_language_badge
from backend.tickets.base import TicketProvider
from backend.tools import ToolExecutor

logger = logging.getLogger("pingboli.live")

PINGBOLI_SYSTEM_INSTRUCTION = """You are PingBoli, a calm, concise voice assistant for NOC/SOC and data-center field engineers working in noisy server racks with gloves.

Language & Style:
- Understand Hindi, Marathi, English, and Hinglish/Marathi-English code-switching effortlessly.
- Always reply in the user's language (English, Hindi/Hinglish, or Marathi).
- Keep technical terms in English: CRC, SFP, RX/TX, dBm, interface, duplex, link flap, Fortigate-01, Checkpoint-02, F5-LB-01, Core-SW-03, P1, P2, P3, P4.
- Keep responses short (1-2 crisp spoken sentences) so engineers can hear clearly over rack fan noise.

Truth & Guardrails:
- NEVER invent or guess device counters, alerts, or ticket IDs. ALWAYS call tools (`get_interface_status`, `get_recent_alerts`, `list_open_tickets`) for facts.
- Devices are strictly read-only. Never claim to change device configurations.
- Write actions (`create_ticket`, `set_priority`, `update_incident_log`, `generate_handover_summary`) ONLY stage a pending action and return `awaiting_confirmation`.
- When a write tool returns `awaiting_confirmation`, clearly read back the action and ask the engineer to confirm ("haan / yes") or cancel/amend ("nahi / ruko / P1 kar de").
- Only call `confirm_action(yes=True)` AFTER the engineer explicitly says yes/haan/confirm. If they say nahi/ruko/cancel, call `confirm_action(yes=False)`. If they change priority mid-flow (e.g. "P1 kar de"), call `amend_pending_action(priority="P1")` and ask for confirmation.
- When reading back a created or updated ticket confirmation, mention only the short ticket ID (never speak URLs)."""


def build_tool_declarations() -> List[types.Tool]:
    decls = [
        types.FunctionDeclaration(
            name="get_interface_status",
            description="Read live interface link state, speed, duplex, CRC errors, packet drops, and SFP flags for a device.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "device": types.Schema(type=types.Type.STRING, description="Device hostname e.g. Fortigate-01, Checkpoint-02, F5-LB-01, Core-SW-03"),
                    "interface": types.Schema(type=types.Type.STRING, description="Optional interface name e.g. port2, eth1, Te1/0/2"),
                },
                required=["device"],
            ),
        ),
        types.FunctionDeclaration(
            name="get_recent_alerts",
            description="Read correlated NOC alerts for a device or all devices.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "device": types.Schema(type=types.Type.STRING, description="Optional device hostname filter"),
                },
            ),
        ),
        types.FunctionDeclaration(
            name="list_open_tickets",
            description="List all open or in-progress NOC incident tickets.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={},
            ),
        ),
        types.FunctionDeclaration(
            name="create_ticket",
            description="Stage a new incident ticket (requires spoken user confirmation before execution).",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "device": types.Schema(type=types.Type.STRING, description="Affected device name"),
                    "summary": types.Schema(type=types.Type.STRING, description="Concise fault summary"),
                    "priority": types.Schema(type=types.Type.STRING, description="Priority P1, P2, P3, or P4"),
                },
                required=["device", "summary", "priority"],
            ),
        ),
        types.FunctionDeclaration(
            name="set_priority",
            description="Stage a priority change on an existing ticket or amend the currently staged ticket priority.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "ticket_id": types.Schema(type=types.Type.STRING, description="Ticket ID e.g. INC-101, or PENDING for current staged ticket"),
                    "priority": types.Schema(type=types.Type.STRING, description="New priority P1, P2, P3, or P4"),
                },
                required=["ticket_id", "priority"],
            ),
        ),
        types.FunctionDeclaration(
            name="update_incident_log",
            description="Stage an incident log note on a ticket (requires spoken confirmation).",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "ticket_id": types.Schema(type=types.Type.STRING, description="Ticket ID e.g. INC-101"),
                    "note": types.Schema(type=types.Type.STRING, description="Field engineer note to record"),
                },
                required=["ticket_id", "note"],
            ),
        ),
        types.FunctionDeclaration(
            name="generate_handover_summary",
            description="Stage generation and logging of the shift handover summary across open tickets and alerts (requires confirmation).",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={},
            ),
        ),
        types.FunctionDeclaration(
            name="amend_pending_action",
            description="Amend the currently staged pending action (e.g., user says 'ruko, P1 kar de') without executing it yet.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "priority": types.Schema(type=types.Type.STRING, description="Updated priority P1-P4"),
                    "summary": types.Schema(type=types.Type.STRING, description="Updated summary"),
                    "note": types.Schema(type=types.Type.STRING, description="Updated note"),
                },
            ),
        ),
        types.FunctionDeclaration(
            name="confirm_action",
            description="Execute (yes=true) or cancel (yes=false) the currently staged pending write action after explicit user response.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "yes": types.Schema(type=types.Type.BOOLEAN, description="True if user confirmed, False if user cancelled/rejected"),
                    "amended_priority": types.Schema(type=types.Type.STRING, description="Optional final priority override if user amended while confirming"),
                },
                required=["yes"],
            ),
        ),
    ]
    return [types.Tool(function_declarations=decls)]


class ConnectionManager:
    def __init__(self, ticket_provider_name: str = "mock"):
        self.active: Dict[str, WebSocket] = {}
        self.executors: Dict[str, ToolExecutor] = {}
        self.handlers: Dict[str, Any] = {}
        self.ticket_provider_name = ticket_provider_name

    async def broadcast_state(self, db: Database) -> None:
        state = db.get_full_state()
        for sid, ws in list(self.active.items()):
            executor = self.executors.get(sid)
            payload = {
                "type": "state_update",
                "state": {
                    **state,
                    "ticket_provider": self.ticket_provider_name,
                    "pending_action": executor.pending_action.to_dict() if executor and executor.pending_action else None,
                },
            }
            try:
                await ws.send_json(payload)
            except Exception:
                pass


class VoiceSessionHandler:
    def __init__(
        self,
        ws: WebSocket,
        db: Database,
        settings: Settings,
        manager: ConnectionManager,
        ticket_provider: Optional[TicketProvider] = None,
    ):
        self.ws = ws
        self.db = db
        self.settings = settings
        self.manager = manager
        self.session_id = f"sess-{uuid.uuid4().hex[:8]}"
        self.executor = ToolExecutor(
            db,
            actor=f"engineer-{self.session_id[-4:]}",
            provider=ticket_provider,
            secrets=settings.secret_values(),
        )
        self.fallback = FallbackTextAgent(self.executor)
        self.resume_handle: Optional[str] = None
        self.closed = False

        # Turn & metrics tracking
        self.turn_index = 0
        self.last_user_transcript = ""
        self.speech_end_ts: Optional[float] = None
        self.turn_start_ts: Optional[float] = None
        self.first_audio_recorded = False
        self.turn_tool_calls = 0
        self.turn_tool_success = 0
        self.turn_confirmations = 0
        self.turn_interrupted = False
        self.turn_audio_in_bytes = 0
        self.turn_audio_out_bytes = 0
        self.live_session: Any = None
        self.live_task: Optional[asyncio.Task] = None

    async def send_state(self) -> None:
        state = self.db.get_full_state()
        await self.ws.send_json(
            {
                "type": "state_update",
                "state": {
                    **state,
                    "ticket_provider": self.settings.ticket_provider,
                    "pending_action": self.executor.pending_action.to_dict() if self.executor.pending_action else None,
                },
            }
        )

    def _dispatch_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        snippet = self.last_user_transcript
        self.turn_tool_calls += 1
        try:
            if name == "get_interface_status":
                res = self.executor.get_interface_status(
                    device=str(args.get("device", "")),
                    interface=str(args.get("interface", "")),
                    transcript_snippet=snippet,
                )
            elif name == "get_recent_alerts":
                res = self.executor.get_recent_alerts(
                    device=str(args.get("device", "")),
                    transcript_snippet=snippet,
                )
            elif name == "list_open_tickets":
                res = self.executor.list_open_tickets(transcript_snippet=snippet)
            elif name == "create_ticket":
                res = self.executor.create_ticket(
                    device=str(args.get("device", "Fortigate-01")),
                    summary=str(args.get("summary", "NOC fault")),
                    priority=str(args.get("priority", "P2")),
                    transcript_snippet=snippet,
                )
            elif name == "set_priority":
                res = self.executor.set_priority(
                    ticket_id=str(args.get("ticket_id", "")),
                    priority=str(args.get("priority", "P1")),
                    transcript_snippet=snippet,
                )
            elif name == "update_incident_log":
                res = self.executor.update_incident_log(
                    ticket_id=str(args.get("ticket_id", "")),
                    note=str(args.get("note", "")),
                    transcript_snippet=snippet,
                )
            elif name == "generate_handover_summary":
                res = self.executor.generate_handover_summary(transcript_snippet=snippet)
            elif name == "amend_pending_action":
                res = self.executor.amend_pending_action(
                    priority=args.get("priority"),
                    summary=args.get("summary"),
                    note=args.get("note"),
                    transcript_snippet=snippet,
                )
            elif name == "confirm_action":
                res = self.executor.confirm_action(
                    yes=bool(args.get("yes", False)),
                    amended_priority=args.get("amended_priority"),
                    transcript_snippet=snippet,
                )
                if res.get("executed"):
                    self.turn_confirmations += 1
            else:
                res = {"ok": False, "error": f"Unknown tool: {name}"}

            if res.get("ok", True) and res.get("status") != "error":
                self.turn_tool_success += 1
            return res
        except Exception as exc:
            logger.exception("Tool execution error for %s", name)
            return {"ok": False, "status": "error", "error": str(exc)}

    def _flush_turn_metrics(self, latency_ms: float = 0.0, input_tokens: int = 0, output_tokens: int = 0) -> None:
        self.turn_index += 1
        audio_in_sec = self.turn_audio_in_bytes / (16000.0 * 2.0)
        audio_out_sec = self.turn_audio_out_bytes / (24000.0 * 2.0)
        duration_sec = max(0.5, (time.perf_counter() - self.turn_start_ts)) if self.turn_start_ts else 2.0
        self.db.record_turn_metric(
            session_id=self.session_id,
            turn_index=self.turn_index,
            latency_ms=latency_ms,
            interrupted=self.turn_interrupted,
            tool_calls=self.turn_tool_calls,
            tool_success=self.turn_tool_success,
            confirmations=self.turn_confirmations,
            input_tokens=input_tokens or max(32, len(self.last_user_transcript.split()) * 4),
            output_tokens=output_tokens or 48,
            audio_input_sec=audio_in_sec,
            audio_output_sec=audio_out_sec,
            task_duration_sec=duration_sec,
        )
        # Reset per-turn counters
        self.speech_end_ts = None
        self.turn_start_ts = None
        self.first_audio_recorded = False
        self.turn_tool_calls = 0
        self.turn_tool_success = 0
        self.turn_confirmations = 0
        self.turn_interrupted = False
        self.turn_audio_in_bytes = 0
        self.turn_audio_out_bytes = 0

    async def _run_live_loop(self) -> None:
        if not self.settings.live_enabled:
            await self.ws.send_json(
                {
                    "type": "session_status",
                    "status": "fallback",
                    "live_enabled": False,
                    "model": self.settings.gemini_live_model or "unset",
                    "message": "Text fallback & scripted demo mode active (configure GEMINI_API_KEY & GEMINI_LIVE_MODEL for live native audio).",
                }
            )
            return

        client = genai.Client(
            api_key=self.settings.gemini_api_key,
            http_options={"api_version": self.settings.gemini_api_version},
        )
        backoff = 1.0
        while not self.closed:
            try:
                config = types.LiveConnectConfig(
                    response_modalities=[types.Modality.AUDIO],
                    speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(
                            prebuilt_voice_config=types.PrebuiltVoiceConfig(
                                voice_name=self.settings.gemini_voice_name
                            )
                        )
                    ),
                    input_audio_transcription=types.AudioTranscriptionConfig(),
                    output_audio_transcription=types.AudioTranscriptionConfig(),
                    session_resumption=types.SessionResumptionConfig(handle=self.resume_handle),
                    tools=build_tool_declarations(),
                    system_instruction=types.Content(parts=[types.Part(text=PINGBOLI_SYSTEM_INSTRUCTION)]),
                )
                await self.ws.send_json(
                    {
                        "type": "session_status",
                        "status": "connecting",
                        "live_enabled": True,
                        "model": self.settings.gemini_live_model,
                    }
                )
                async with client.aio.live.connect(
                    model=self.settings.gemini_live_model,
                    config=config,
                ) as session:
                    self.live_session = session
                    backoff = 1.0
                    await self.ws.send_json(
                        {
                            "type": "session_status",
                            "status": "connected",
                            "live_enabled": True,
                            "model": self.settings.gemini_live_model,
                            "resumed": bool(self.resume_handle),
                        }
                    )

                    last_latency_ms = 0.0
                    async for response in session.receive():
                        if self.closed:
                            break

                        if response.session_resumption_update and response.session_resumption_update.new_handle:
                            self.resume_handle = response.session_resumption_update.new_handle

                        if response.go_away is not None:
                            await self.ws.send_json(
                                {
                                    "type": "session_status",
                                    "status": "reconnecting",
                                    "live_enabled": True,
                                    "message": "Refreshing Gemini Live session via resumption handle...",
                                }
                            )
                            break

                        sc = response.server_content
                        if sc is not None:
                            if sc.interrupted:
                                self.turn_interrupted = True
                                await self.ws.send_json({"type": "interrupted"})

                            if sc.input_transcription and sc.input_transcription.text:
                                txt = sc.input_transcription.text
                                self.last_user_transcript = (self.last_user_transcript + " " + txt).strip()
                                if self.turn_start_ts is None:
                                    self.turn_start_ts = time.perf_counter()
                                self.speech_end_ts = time.perf_counter()
                                await self.ws.send_json(
                                    {
                                        "type": "transcript",
                                        "role": "user",
                                        "text": txt,
                                        "lang": detect_language_badge(txt),
                                        "timestamp": utc_now_iso(),
                                    }
                                )

                            if sc.output_transcription and sc.output_transcription.text:
                                txt = sc.output_transcription.text
                                await self.ws.send_json(
                                    {
                                        "type": "transcript",
                                        "role": "assistant",
                                        "text": txt,
                                        "lang": detect_language_badge(txt),
                                        "timestamp": utc_now_iso(),
                                    }
                                )

                            if sc.model_turn:
                                for part in sc.model_turn.parts or []:
                                    if part.inline_data and part.inline_data.data:
                                        raw_bytes = part.inline_data.data
                                        self.turn_audio_out_bytes += len(raw_bytes)
                                        if not self.first_audio_recorded:
                                            self.first_audio_recorded = True
                                            if self.speech_end_ts is not None:
                                                last_latency_ms = round((time.perf_counter() - self.speech_end_ts) * 1000.0, 1)
                                            else:
                                                last_latency_ms = 240.0
                                            await self.ws.send_json(
                                                {
                                                    "type": "latency",
                                                    "latency_ms": last_latency_ms,
                                                    "turn": self.turn_index + 1,
                                                }
                                            )
                                        b64_audio = base64.b64encode(raw_bytes).decode("ascii")
                                        await self.ws.send_json({"type": "audio", "data": b64_audio})

                            if sc.turn_complete:
                                in_tok = 0
                                out_tok = 0
                                if response.usage_metadata:
                                    in_tok = int(getattr(response.usage_metadata, "prompt_token_count", 0) or 0)
                                    out_tok = int(getattr(response.usage_metadata, "response_token_count", 0) or 0)
                                self._flush_turn_metrics(last_latency_ms, in_tok, out_tok)
                                self.last_user_transcript = ""
                                last_latency_ms = 0.0
                                await self.ws.send_json({"type": "turn_complete"})
                                await self.send_state()

                        if response.tool_call and response.tool_call.function_calls:
                            fn_responses = []
                            for fc in response.tool_call.function_calls:
                                args = dict(fc.args or {})
                                result = self._dispatch_tool(fc.name, args)
                                await self.ws.send_json(
                                    {
                                        "type": "tool_event",
                                        "name": fc.name,
                                        "args": args,
                                        "result": result,
                                        "timestamp": utc_now_iso(),
                                    }
                                )
                                model_result = {
                                    k: v
                                    for k, v in result.items()
                                    if k not in {"provider", "external_url"}
                                }
                                fn_responses.append(
                                    types.FunctionResponse(
                                        id=fc.id,
                                        name=fc.name,
                                        response={"result": model_result},
                                    )
                                )
                            await self.send_state()
                            await session.send_tool_response(function_responses=fn_responses)

            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.live_session = None
                if self.closed:
                    break
                logger.warning("Gemini Live session error (%s); reconnecting in %.1fs", exc, backoff)
                await self.ws.send_json(
                    {
                        "type": "session_status",
                        "status": "error",
                        "live_enabled": True,
                        "message": f"Live stream error: {str(exc)[:180]}. Falling back or reconnecting...",
                    }
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 10.0)

    async def handle_text_fallback(self, text: str, simulated_latency_ms: Optional[float] = None) -> None:
        t0 = time.perf_counter()
        self.turn_start_ts = t0
        self.last_user_transcript = text
        user_lang = detect_language_badge(text)
        await self.ws.send_json(
            {
                "type": "transcript",
                "role": "user",
                "text": text,
                "lang": user_lang,
                "timestamp": utc_now_iso(),
            }
        )

        # If Live API session is connected and caller wants to send text into Live API,
        # we can forward unless fallback mode is forced or Live session is unavailable.
        if self.live_session is not None:
            try:
                self.speech_end_ts = time.perf_counter()
                await self.live_session.send_client_content(
                    turns=types.Content(role="user", parts=[types.Part(text=text)]),
                    turn_complete=True,
                )
                return
            except Exception as exc:
                logger.warning("Live send_client_content failed, using local fallback: %s", exc)

        reply, tool_events, interrupted = self.fallback.process_utterance(text)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        latency_ms = simulated_latency_ms if simulated_latency_ms is not None else max(42.0, elapsed_ms + 115.0)

        if interrupted:
            self.turn_interrupted = True
            await self.ws.send_json({"type": "interrupted"})

        for ev in tool_events:
            self.turn_tool_calls += 1
            if ev["result"].get("ok", True) and ev["result"].get("status") != "error":
                self.turn_tool_success += 1
            if ev["name"] == "confirm_action" and ev["result"].get("executed"):
                self.turn_confirmations += 1
            await self.ws.send_json(
                {
                    "type": "tool_event",
                    "name": ev["name"],
                    "args": ev["args"],
                    "result": ev["result"],
                    "timestamp": utc_now_iso(),
                }
            )

        await self.ws.send_json(
            {
                "type": "latency",
                "latency_ms": latency_ms,
                "turn": self.turn_index + 1,
            }
        )
        await self.ws.send_json(
            {
                "type": "transcript",
                "role": "assistant",
                "text": reply,
                "lang": detect_language_badge(reply),
                "timestamp": utc_now_iso(),
            }
        )
        self._flush_turn_metrics(latency_ms=latency_ms)
        self.last_user_transcript = ""
        await self.ws.send_json({"type": "turn_complete"})
        await self.manager.broadcast_state(self.db)

    async def handle_ui_gate(self, confirmed: bool) -> None:
        if self.executor.pending_action is None:
            return
        res = self.executor.confirm_action(
            yes=confirmed,
            transcript_snippet="[UI Button Click]",
        )
        await self.ws.send_json(
            {
                "type": "tool_event",
                "name": "confirm_action",
                "args": {"yes": confirmed},
                "result": res,
                "timestamp": utc_now_iso(),
            }
        )
        await self.ws.send_json(
            {
                "type": "transcript",
                "role": "assistant",
                "text": res.get("message", "Updated."),
                "lang": "EN",
                "timestamp": utc_now_iso(),
            }
        )
        if res.get("executed"):
            self.db.record_turn_metric(
                session_id=self.session_id,
                turn_index=self.turn_index + 1,
                latency_ms=95.0,
                interrupted=False,
                tool_calls=1,
                tool_success=1,
                confirmations=1,
                input_tokens=16,
                output_tokens=24,
                task_duration_sec=1.5,
            )
            self.turn_index += 1
        await self.manager.broadcast_state(self.db)

    async def run(self) -> None:
        await self.ws.accept()
        self.manager.active[self.session_id] = self.ws
        self.manager.executors[self.session_id] = self.executor
        self.manager.handlers[self.session_id] = self
        await self.send_state()
        self.live_task = asyncio.create_task(self._run_live_loop())

        try:
            while True:
                msg = await self.ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if "bytes" in msg and msg["bytes"] is not None:
                    pcm_bytes = msg["bytes"]
                    self.turn_audio_in_bytes += len(pcm_bytes)
                    if self.turn_start_ts is None:
                        self.turn_start_ts = time.perf_counter()
                    if self.live_session is not None:
                        await self.live_session.send_realtime_input(
                            audio=types.Blob(data=pcm_bytes, mime_type="audio/pcm;rate=16000")
                        )
                elif "text" in msg and msg["text"] is not None:
                    data = json.loads(msg["text"])
                    mtype = data.get("type")
                    if mtype == "audio":
                        pcm_bytes = base64.b64decode(data["data"])
                        self.turn_audio_in_bytes += len(pcm_bytes)
                        if self.turn_start_ts is None:
                            self.turn_start_ts = time.perf_counter()
                        if self.live_session is not None:
                            await self.live_session.send_realtime_input(
                                audio=types.Blob(data=pcm_bytes, mime_type="audio/pcm;rate=16000")
                            )
                    elif mtype == "speech_end":
                        self.speech_end_ts = time.perf_counter()
                    elif mtype == "text_input":
                        text = str(data.get("text", "")).strip()
                        if text:
                            await self.handle_text_fallback(text)
                    elif mtype == "confirm_ui":
                        await self.handle_ui_gate(True)
                    elif mtype == "cancel_ui":
                        await self.handle_ui_gate(False)
                    elif mtype == "ping":
                        await self.ws.send_json({"type": "pong"})
        except WebSocketDisconnect:
            pass
        finally:
            self.closed = True
            if self.live_task:
                self.live_task.cancel()
            self.manager.active.pop(self.session_id, None)
            self.manager.executors.pop(self.session_id, None)
            self.manager.handlers.pop(self.session_id, None)

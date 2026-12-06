import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.config import load_settings
from backend.db import Database
from backend.live_bridge import ConnectionManager, VoiceSessionHandler
from backend.tickets import build_ticket_provider
from backend.tickets.sync_worker import process_sync_queue_once, run_sync_loop


class InjectFaultRequest(BaseModel):
    device: str = Field(default="Fortigate-01")
    interface: str = Field(default="port2")
    crc_delta: int = Field(default=2500, ge=1, le=1_000_000)
    drops_delta: int = Field(default=850, ge=0, le=1_000_000)
    sfp_flag: str = Field(default="RX_LOW")
    duplex: str = Field(default="HALF_MISMATCH")


class BaselineUpdateRequest(BaseModel):
    manual_baseline_minutes: float = Field(ge=0.5, le=60.0)


def create_app(db_path_override: Optional[str] = None) -> FastAPI:
    settings = load_settings()
    db = Database(db_path_override or settings.db_path)
    ticket_provider = build_ticket_provider(settings, db)
    manager = ConnectionManager(ticket_provider_name=ticket_provider.name)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        sync_task = asyncio.create_task(run_sync_loop(app_instance))
        try:
            yield
        finally:
            sync_task.cancel()
            try:
                await sync_task
            except asyncio.CancelledError:
                pass

    app = FastAPI(title="PingBoli NOC Voice Agent API", version="1.0.0", lifespan=lifespan)
    app.state.db = db
    app.state.settings = settings
    app.state.manager = manager
    app.state.ticket_provider = ticket_provider

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    async def health():
        state = db.get_full_state()
        return {
            "ok": True,
            "live_enabled": settings.live_enabled,
            "model": settings.gemini_live_model or None,
            "voice": settings.gemini_voice_name,
            "ticket_provider": ticket_provider.name,
            "pending_sync_count": state.get("pending_sync_count", 0),
        }

    @app.get("/api/state")
    async def get_state():
        return {
            **db.get_full_state(),
            "ticket_provider": ticket_provider.name,
        }

    @app.post("/api/tickets/sync")
    async def sync_pending_tickets():
        summary = await asyncio.to_thread(
            process_sync_queue_once,
            db,
            app.state.ticket_provider,
            settings.secret_values(),
        )
        await manager.broadcast_state(db)
        return {"ok": True, **summary}

    @app.post("/inject")
    @app.post("/api/inject")
    async def inject_fault(payload: InjectFaultRequest):
        try:
            injected = db.inject_fault(
                device=payload.device,
                interface=payload.interface,
                crc_delta=payload.crc_delta,
                drops_delta=payload.drops_delta,
                sfp_flag=payload.sfp_flag,
                duplex=payload.duplex,
            )
            await manager.broadcast_state(db)
            return {"ok": True, "injected": injected}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/reset-demo")
    async def reset_demo():
        db.reset_demo()
        for ex in manager.executors.values():
            ex.pending_action = None
        for h in manager.handlers.values():
            h.turn_index = 0
        await manager.broadcast_state(db)
        return {"ok": True, "state": {**db.get_full_state(), "ticket_provider": ticket_provider.name}}

    @app.get("/api/metrics")
    async def get_metrics():
        return db.get_metrics_summary(
            price_input_token_per_1m=settings.price_input_token_per_1m,
            price_output_token_per_1m=settings.price_output_token_per_1m,
            price_audio_input_per_min=settings.price_audio_input_per_min,
            price_audio_output_per_min=settings.price_audio_output_per_min,
        )

    @app.post("/api/metrics/baseline")
    async def update_baseline(payload: BaselineUpdateRequest):
        updated = db.set_manual_baseline_minutes(payload.manual_baseline_minutes)
        return {"ok": True, "manual_baseline_minutes": updated}

    @app.websocket("/ws/voice")
    async def ws_voice(websocket: WebSocket):
        handler = VoiceSessionHandler(
            websocket,
            db,
            settings,
            manager,
            ticket_provider=app.state.ticket_provider,
        )
        await handler.run()

    # Serve built frontend static files in production / Docker if dist/ exists
    dist_dir = Path("dist")
    if dist_dir.exists() and (dist_dir / "index.html").exists():
        from fastapi.responses import FileResponse

        @app.get("/metrics")
        async def metrics_spa_fallback():
            return FileResponse(dist_dir / "index.html")

        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="static")

    return app


app = create_app()

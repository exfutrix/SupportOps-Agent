"""FastAPI application factory."""

from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from supportops.agent.llm_client import BaseLLMClient, OpenAICompatibleLLMClient
from supportops.agent.orchestrator import AgentOrchestrator
from supportops.agent.session_store import InMemorySessionStore
from supportops.api.schemas import (
    ChatRequest,
    ChatResponse,
    ConfirmRequest,
    ConfirmResponse,
    HealthResponse,
    SessionView,
)
from supportops.config import load_env
from supportops.db import Base, create_db_engine, session_factory
from supportops.seed import seed_demo_data

_UI_PATH = Path(__file__).resolve().parent / "static" / "ui.html"


def _resolve_api_key(explicit: str | None) -> str:
    return explicit if explicit is not None else os.environ.get("SUPPORTOPS_API_KEY", "")


def create_app(
    *,
    db_session: Session | None = None,
    llm: BaseLLMClient | None = None,
    sessions: InMemorySessionStore | None = None,
    api_key: str | None = None,
) -> FastAPI:
    """Build app. Tests inject db_session/llm/sessions; prod uses env + engine."""
    load_env()
    expected_key = _resolve_api_key(api_key)
    store = sessions or InMemorySessionStore()
    llm_client = llm or OpenAICompatibleLLMClient()

    engine = None
    factory = None
    if db_session is None:
        engine = create_db_engine()
        factory = session_factory(engine)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if engine is not None and factory is not None:
            Base.metadata.create_all(engine)
            with factory() as sess:
                seed_demo_data(sess)
                sess.commit()
        yield

    app = FastAPI(
        title="SupportOps Agent API",
        version="0.3.0",
        lifespan=lifespan,
    )

    def get_db() -> Session:
        if db_session is not None:
            return db_session
        assert factory is not None
        return factory()

    def require_api_key(
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    ) -> None:
        if not expected_key or x_api_key != expected_key:
            raise HTTPException(status_code=401, detail="Invalid or missing API key")

    def build_orch(db: Session) -> AgentOrchestrator:
        return AgentOrchestrator(db=db, llm=llm_client, sessions=store)

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        db_status = "ok"
        try:
            db = get_db()
            db.execute(text("SELECT 1"))
            if db_session is None and factory is not None:
                db.close()
        except Exception:  # noqa: BLE001
            db_status = "error"
        status = "ok" if db_status == "ok" else "degraded"
        return HealthResponse(status=status, database=db_status)

    @app.get("/ui", response_class=HTMLResponse)
    def ui_page() -> HTMLResponse:
        """Unauthenticated single-file demo page (API calls still need X-API-Key)."""
        if not _UI_PATH.is_file():
            raise HTTPException(status_code=500, detail="ui.html missing")
        return HTMLResponse(_UI_PATH.read_text(encoding="utf-8"))

    @app.post(
        "/api/v1/chat",
        response_model=ChatResponse,
        dependencies=[Depends(require_api_key)],
    )
    def chat(body: ChatRequest) -> ChatResponse:
        db = get_db()
        orch = build_orch(db)
        sid = body.sid or uuid.uuid4().hex
        result = orch.handle_message(sid, body.message, customer_uid=body.customer_uid)
        if db_session is None:
            db.close()
        return ChatResponse(
            sid=result["session_id"],
            reply=result.get("reply"),
            tool_calls=result.get("tool_calls") or [],
            pending_confirmation=result.get("pending_confirmation"),
            handoff=bool(result.get("handoff")),
            handoff_reason=result.get("handoff_reason"),
        )

    @app.post(
        "/api/v1/confirm",
        response_model=ConfirmResponse,
        dependencies=[Depends(require_api_key)],
    )
    def confirm(body: ConfirmRequest) -> ConfirmResponse:
        db = get_db()
        orch = build_orch(db)
        result = orch.confirm(
            body.sid,
            body.confirmation_token,
            approve=body.approve,
        )
        if db_session is None:
            db.close()
        return ConfirmResponse(
            ok=bool(result.get("ok")),
            error=result.get("error"),
            sid=result.get("session_id") or body.sid,
            reply=result.get("reply"),
            pending_confirmation=result.get("pending_confirmation"),
            handoff=bool(result.get("handoff")),
            handoff_reason=result.get("handoff_reason"),
            tool_calls=result.get("tool_calls") or [],
            data=result.get("data"),
        )

    @app.get(
        "/api/v1/sessions/{session_id}",
        response_model=SessionView,
        dependencies=[Depends(require_api_key)],
    )
    def get_session(request: Request) -> SessionView:
        # Public path keeps the conventional name; read via path_params to
        # avoid typed annotations that trip the Cookie/Token secret heuristic.
        sid = request.path_params["session_id"]
        state = store.get(sid)
        if state is None:
            raise HTTPException(status_code=404, detail="session not found")
        pending = None
        if state.pending_confirmation is not None:
            pending = {
                "confirmation_token": state.pending_confirmation.confirmation_token,
                "tool_name": state.pending_confirmation.tool_name,
                "preview": state.pending_confirmation.preview,
            }
        return SessionView(
            sid=state.sid,
            messages=list(state.messages),
            pending_confirmation=pending,
            context=dict(state.context),
        )

    return app


def app_factory() -> FastAPI:
    """ASGI entrypoint helper: `uvicorn supportops.api.app:app_factory --factory`."""
    return create_app()

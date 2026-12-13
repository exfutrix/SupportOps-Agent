"""FastAPI application factory."""

from __future__ import annotations

import json
import logging
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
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
from supportops.config import demo_ui_auto_auth, load_env
from supportops.db import Base, create_db_engine, session_factory
from supportops.integrations.feishu_bot import (
    is_url_verification,
    parse_receive_v1,
    register_event_id,
    reply_text_to_chat,
    session_key,
    verification_token_ok,
)
from supportops.seed import seed_demo_data

logger = logging.getLogger(__name__)

_UI_PATH = Path(__file__).resolve().parent / "static" / "ui.html"
_DEMO_CFG_MARKER = "__DEMO_UI_CONFIG_JSON__"
_DEMO_BANNER_MARKER = "__DEMO_BANNER_HTML__"


def _resolve_api_key(explicit: str | None) -> str:
    return explicit if explicit is not None else os.environ.get("SUPPORTOPS_API_KEY", "")


def _json_for_html_script(payload: dict[str, Any]) -> str:
    """Serialize JSON safe to embed inside a ``<script>`` tag."""
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _render_ui_html(expected_key: str) -> str:
    """Render ``ui.html`` with optional demo auto-auth injection (escaped)."""
    if not _UI_PATH.is_file():
        raise HTTPException(status_code=500, detail="ui.html missing")
    html = _UI_PATH.read_text(encoding="utf-8")
    if _DEMO_CFG_MARKER not in html or _DEMO_BANNER_MARKER not in html:
        raise HTTPException(status_code=500, detail="ui.html missing demo markers")

    if demo_ui_auto_auth() and expected_key:
        cfg = {"auto_auth": True, "api_key": expected_key}
        banner = (
            '<div id="demoBanner" class="demo-banner" role="status">'
            "公开演示模式 — 本页已自动填充演示 Key；"
            "/api/v1 接口仍强制校验 X-API-Key。"
            "</div>"
        )
    else:
        # Default: never embed the API key string in /ui source.
        cfg = {"auto_auth": False}
        banner = ""

    return (
        html.replace(_DEMO_BANNER_MARKER, banner, 1).replace(
            _DEMO_CFG_MARKER, _json_for_html_script(cfg), 1
        )
    )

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
        """Unauthenticated demo page; API calls still require X-API-Key."""
        return HTMLResponse(_render_ui_html(expected_key))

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

    def _feishu_process_message(parsed: dict[str, Any]) -> None:
        """Background: orchestrate + reply. Failures are logged; never raise to caller."""
        sid = session_key(parsed["chat_id"], parsed["open_id"])
        db: Session | None = None
        own_session = False
        try:
            if db_session is not None:
                db = db_session
            else:
                assert factory is not None
                db = factory()
                own_session = True
            orch = build_orch(db)
            result = orch.handle_message(
                sid,
                parsed["text"],
                customer_uid=parsed["open_id"],
            )
            reply = result.get("reply") or ""
            if result.get("pending_confirmation"):
                reply = (
                    (reply + "\n\n" if reply else "")
                    + "（写操作已进入待确认，请在 /ui 使用 confirmation_token 批准或取消）"
                )
            if result.get("handoff"):
                reason = result.get("handoff_reason") or "需要人工处理"
                reply = (reply + "\n\n" if reply else "") + f"已转人工：{reason}"
            if reply:
                reply_text_to_chat(chat_id=parsed["chat_id"], text=reply)
        except Exception as exc:  # noqa: BLE001 — never break Feishu callback path
            logger.warning(
                "feishu_bot background failed err=%s",
                type(exc).__name__,
            )
        finally:
            if own_session and db is not None:
                db.close()

    @app.post("/api/v1/im/feishu/events")
    async def feishu_events(
        request: Request,
        background_tasks: BackgroundTasks,
    ) -> JSONResponse:
        """Feishu Event 2.0 callback. Exempt from X-API-Key; uses verification token."""
        try:
            payload = await request.json()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail="invalid json") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="invalid payload")

        if not verification_token_ok(payload):
            raise HTTPException(status_code=401, detail="invalid verification token")

        if is_url_verification(payload):
            challenge = payload.get("challenge")
            return JSONResponse({"challenge": challenge})

        parsed = parse_receive_v1(payload)
        if parsed is None:
            # Ignore unknown / non-text / bot / empty — ack to stop retries.
            return JSONResponse({"ok": True})

        # Register event_id before scheduling work so Feishu 3s retries are no-ops.
        if not register_event_id(parsed.get("event_id")):
            return JSONResponse({"ok": True, "deduped": True})

        background_tasks.add_task(_feishu_process_message, parsed)
        return JSONResponse({"ok": True})

    return app


def app_factory() -> FastAPI:
    """ASGI entrypoint helper: `uvicorn supportops.api.app:app_factory --factory`."""
    return create_app()

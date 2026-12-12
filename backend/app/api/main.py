"""FastAPI application entrypoint for Takt."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.agents.action_agent import poll_and_process_replies, run_autonomous_chases
from backend.app.agents.progress import refresh_next_actions
from backend.app.agents.reviews import review_due_cases
from backend.app.agents.tasks import refresh_tasks
from backend.app.api.routes import get_data_dir, router
from backend.app.comms.mail_client import MailClient, load_env
from backend.app.detect.detector import run_detectors
from backend.app.extract.doc_extractor import extract_priority_documents
from backend.app.extract.gemini_client import GeminiClient
from backend.app.store.db import DEFAULT_DB_PATH, TaktDB
from backend.app.store.events import event_bus
from backend.app.sync.portal_sync import sync_from_portal

logger = logging.getLogger(__name__)


async def _local_review_loop(app: FastAPI) -> None:
    """Keep checking ERP evidence independently of IMAP, model and SMTP availability."""
    while True:
        try:
            if app.state.autopilot_enabled:
                async with app.state.db_lock:
                    count = review_due_cases(app.state.db)
                if count:
                    event_bus.publish("evidence_reviewed", {"cases": count})
        except Exception:
            logger.exception("Local evidence review failed")
        await asyncio.sleep(15)


async def _background_autopilot_loop(app: FastAPI, interval_seconds: float) -> None:
    """Continuously poll IMAP (INBOX + Junk) and run Autopilot on open/reply_received auto_act cases."""
    await asyncio.sleep(2.0)
    smtp_cooldown_until = 0.0
    try:
        cooldown_seconds = max(30.0, float(os.getenv("SMTP_COOLDOWN_SECONDS", "300")))
    except ValueError:
        cooldown_seconds = 300.0
    try:
        portal_sync_interval = float(os.getenv("PORTAL_SYNC_INTERVAL_SECONDS", "300"))
    except ValueError:
        portal_sync_interval = 300.0
    next_portal_sync_at = time.monotonic() + portal_sync_interval if portal_sync_interval > 0 else float("inf")

    while True:
        try:
            load_env()
            now_mono = time.monotonic()
            if portal_sync_interval > 0 and now_mono >= next_portal_sync_at:
                next_portal_sync_at = now_mono + portal_sync_interval
                try:
                    db_lock: asyncio.Lock = app.state.db_lock
                    async with db_lock:
                        db: TaktDB | None = getattr(app.state, "db", None)
                        if db is not None:
                            data_dir = get_data_dir()
                            sync_summary = await sync_from_portal(
                                db,
                                data_dir=data_dir,
                                fetch_remote=True,
                            )
                            downloaded = int(sync_summary.get("downloaded") or 0)
                            cases_count: int | None = None
                            if downloaded > 0:
                                if (os.getenv("GEMINI_API_KEY") or "").strip():
                                    await extract_priority_documents(
                                        db,
                                        GeminiClient(),
                                        data_dir=data_dir,
                                    )
                                cases_count = len(run_detectors(db))
                            else:
                                cases_count = int(db.conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0])
                            event_bus.publish(
                                "sync_completed",
                                {
                                    "files_seen": sync_summary.get("files_seen", 0),
                                    "downloaded": downloaded,
                                    "cases_count": cases_count,
                                },
                            )
                except Exception:
                    logger.exception("Background portal sync iteration failed")

            mail = MailClient()
            if mail.address and mail.app_password and (os.getenv("GEMINI_API_KEY") or "").strip():
                gemini = GeminiClient()
                autopilot_lock: asyncio.Lock = app.state.autopilot_lock
                async with autopilot_lock:
                    db = getattr(app.state, "db", None)
                    if db is not None:
                        poll_res = await poll_and_process_replies(
                            db,
                            mail,
                            gemini,
                            data_dir=get_data_dir(),
                            db_lock=app.state.db_lock,
                        )
                        if poll_res.get("processed", 0) > 0:
                            logger.info(
                                "Background mail poll ingested %s reply(s) (fetched=%s skipped=%s)",
                                poll_res.get("processed"),
                                poll_res.get("fetched"),
                                poll_res.get("skipped"),
                            )
                        now_mono = time.monotonic()
                        autopilot_enabled = bool(getattr(app.state, "autopilot_enabled", True))
                        if autopilot_enabled and db.autopilot_paused():
                            app.state.autopilot_enabled = autopilot_enabled = False
                            event_bus.publish("autopilot_toggled", {"enabled": False})
                        if autopilot_enabled and now_mono >= smtp_cooldown_until:
                            auto_res = await run_autonomous_chases(
                                db,
                                mail,
                                gemini,
                                dry_run=False,
                                limit=None,
                                db_lock=app.state.db_lock,
                            )
                            sent_count = len(auto_res.get("processed") or [])
                            err_count = len(auto_res.get("errors") or [])
                            if auto_res.get("rate_limited"):
                                smtp_cooldown_until = time.monotonic() + cooldown_seconds
                                logger.warning(
                                    "SMTP rate limit detected; pausing outbound Autopilot for %.0fs (IMAP poll remains active)",
                                    cooldown_seconds,
                                )
                            if sent_count > 0 or err_count > 0:
                                logger.info(
                                    "Background autopilot processed %s case(s) (eligible=%s errors=%s)",
                                    sent_count,
                                    auto_res.get("eligible"),
                                    err_count,
                                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Background mail poll + autopilot iteration failed")
        wake_event: asyncio.Event | None = getattr(app.state, "autopilot_wake", None)
        if wake_event is not None:
            try:
                await asyncio.wait_for(wake_event.wait(), timeout=interval_seconds)
                wake_event.clear()
                smtp_cooldown_until = 0.0
            except asyncio.TimeoutError:
                pass
        else:
            await asyncio.sleep(interval_seconds)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    load_env()
    db_path = Path(os.getenv("TAKT_DB_PATH") or DEFAULT_DB_PATH)
    cfg_path = db_path.parent / "workspace_config.json"
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(cfg, dict):
                saved_url = str(cfg.get("portal_url") or "").strip()
                saved_tok = str(cfg.get("portal_token") or "").strip()
                if saved_url:
                    os.environ["PORTAL_BASE_URL"] = saved_url
                if saved_tok:
                    os.environ["PORTAL_TOKEN"] = saved_tok
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load workspace_config.json at %s: %s", cfg_path, exc)
    existing: TaktDB | None = getattr(app.state, "db", None)
    if existing is None or Path(existing.db_path) != db_path:
        if existing is not None:
            existing.close()
        app.state.db = TaktDB(db_path)
    refresh_next_actions(app.state.db)
    for row in app.state.db.conn.execute("SELECT * FROM cases WHERE status NOT IN ('resolved','dismissed')").fetchall():
        refresh_tasks(app.state.db, row)
    if getattr(app.state, "db_lock", None) is None:
        app.state.db_lock = asyncio.Lock()
    if getattr(app.state, "autopilot_lock", None) is None:
        app.state.autopilot_lock = asyncio.Lock()
    if getattr(app.state, "autopilot_wake", None) is None:
        app.state.autopilot_wake = asyncio.Event()
    if getattr(app.state, "autopilot_enabled", None) is None:
        app.state.autopilot_enabled = not app.state.db.autopilot_paused() and os.getenv("AUTOPILOT_CONTINUOUS", "1").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )

    try:
        poll_interval = float(os.getenv("MAIL_POLL_INTERVAL_SECONDS", "10"))
    except ValueError:
        poll_interval = 10.0

    poller_task: asyncio.Task[None] | None = None
    if poll_interval > 0:
        poller_task = asyncio.create_task(_background_autopilot_loop(app, poll_interval))
    reviews = asyncio.create_task(_local_review_loop(app))

    try:
        yield
    finally:
        reviews.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reviews
        if poller_task is not None:
            poller_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await poller_task
        db: TaktDB | None = getattr(app.state, "db", None)
        if db is not None:
            db.close()
            app.state.db = None


app = FastAPI(title="Takt API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=False,
)

app.include_router(router, prefix="/api")

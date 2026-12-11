"""FastAPI application entrypoint for Takt."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.api.routes import router
from backend.app.store.db import DEFAULT_DB_PATH, TaktDB


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    db_path = Path(os.getenv("TAKT_DB_PATH") or DEFAULT_DB_PATH)
    existing: TaktDB | None = getattr(app.state, "db", None)
    if existing is None or Path(existing.db_path) != db_path:
        if existing is not None:
            existing.close()
        app.state.db = TaktDB(db_path)
    try:
        yield
    finally:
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
    allow_credentials=True,
)

app.include_router(router, prefix="/api")

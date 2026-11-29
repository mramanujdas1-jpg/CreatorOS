"""Starts the CreatorOS API.  Run from the backend folder:  py -m uvicorn app.main:app --reload --port 8000"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import models  # noqa: F401  (registers the tables)
from .automation.scheduler import start_scheduler
from .config import settings
from .database import Base, engine
from .routers import account, automation


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)  # Phase 4 replaces this with proper migrations
    scheduler = start_scheduler() if settings.scheduler_enabled else None
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


app = FastAPI(title="CreatorOS API", lifespan=lifespan)

# Only our own frontend may call the API from a browser. The session token travels in the Authorization header.
app.add_middleware(CORSMiddleware, allow_origins=[settings.frontend_origin],
                   allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_headers=["Content-Type", "Authorization"])

app.include_router(account.router)
app.include_router(automation.router)


@app.get("/api/health")
def health():
    return {"status": "ok"}

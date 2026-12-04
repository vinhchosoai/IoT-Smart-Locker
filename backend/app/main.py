"""Entrypoint ung dung FastAPI cho he thong IoT Smart Locker."""

import asyncio
from contextlib import asynccontextmanager, suppress
import logging

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from .db import SessionLocal, get_db, init_db
from .mqtt_client import mqtt_manager
from .routers import auth, kiosk, lockers, logs, users
from .services import locker_service

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

HOUSEKEEPING_INTERVAL_SECONDS = 5.0


def run_housekeeping_tick() -> None:
    """Chay mot chu ky don dep nen: quet tu offline, het han nhan do, thu hoi tu ma."""
    db = SessionLocal()
    try:
        mqtt_manager.refresh_online_states(db)
        locker_service.cleanup_session_states(db)
        locker_service.refresh_support_requests(db)
    finally:
        db.close()


async def _housekeeping_loop(
    stop_event: asyncio.Event,
    interval_seconds: float = HOUSEKEEPING_INTERVAL_SECONDS,
) -> None:
    """Vong lap nen dinh ky moi 5 giay dong bo trang thai tu va phien."""
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
            break
        except asyncio.TimeoutError:
            pass
        try:
            await asyncio.to_thread(run_housekeeping_tick)
        except Exception as exc:
            logger.warning("Loi trong background housekeeping tick: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    mqtt_manager.start()
    stop_event = asyncio.Event()
    housekeeping_task = asyncio.create_task(_housekeeping_loop(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        with suppress(asyncio.CancelledError):
            await housekeeping_task
        mqtt_manager.stop()


app = FastAPI(
    title="IoT Smart Locker API",
    description="Backend FastAPI quan ly tu do thong minh tich hop nhan dien khuon mat va ESP32 MQTT",
    version="1.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(kiosk.router)
app.include_router(lockers.router)
app.include_router(users.router)
app.include_router(logs.router)


@app.get("/api/health")
def health_check(db: Session = Depends(get_db)):
    db_ok = False
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "connected" if db_ok else "disconnected",
        "mqtt_connected": mqtt_manager.is_connected,
    }

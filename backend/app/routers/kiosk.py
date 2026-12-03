"""Router danh cho Kiosk khach hang (gui do, lay do, goi ho tro)."""

from collections import defaultdict, deque
import threading
import time
from typing import Deque, Dict, Optional

from fastapi import APIRouter, Depends, File, Header, HTTPException, Request, UploadFile, status
from sqlalchemy.orm import Session

from ..config import KIOSK_API_KEY, KIOSK_RATE_LIMIT_PER_MINUTE
from ..db import get_db, utc_now
from ..models import ActionLog, Locker
from ..schemas import (
    CallStaffRequest,
    CallStaffResponse,
    KioskDepositResponse,
    KioskRetrieveResponse,
)
from ..services import locker_service



class SlidingWindowRateLimiter:
    """Gioi han so request moi IP trong cua so truot (mac dinh 60 giay)."""

    def __init__(self, limit: int, window_seconds: float = 60.0) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] >= self.window_seconds:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


rate_limiter = SlidingWindowRateLimiter(KIOSK_RATE_LIMIT_PER_MINUTE)


def verify_kiosk_key(x_kiosk_key: Optional[str] = Header(default=None)) -> None:
    """401 neu KIOSK_API_KEY duoc cau hinh ma header X-Kiosk-Key sai hoac thieu."""
    if KIOSK_API_KEY and x_kiosk_key != KIOSK_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Thieu hoac sai khoa X-Kiosk-Key.",
            headers={"WWW-Authenticate": "X-Kiosk-Key"},
        )


def enforce_rate_limit(request: Request) -> None:
    """429 Too Many Requests khi mot IP vuot KIOSK_RATE_LIMIT_PER_MINUTE."""
    client_ip = request.client.host if request.client else "unknown"
    if not rate_limiter.allow(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Qua nhieu yeu cau. Vui long thu lai sau it phut.",
            headers={"Retry-After": "60"},
        )


router = APIRouter(
    prefix="/api/kiosk",
    tags=["Kiosk"],
    dependencies=[Depends(verify_kiosk_key), Depends(enforce_rate_limit)],
)


@router.post("/deposit", response_model=KioskDepositResponse)
def kiosk_deposit(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    image_bytes = file.file.read()
    return locker_service.deposit_item(db, image_bytes)


@router.post("/retrieve", response_model=KioskRetrieveResponse)
def kiosk_retrieve(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    image_bytes = file.file.read()
    return locker_service.retrieve_item(db, image_bytes)


@router.post("/call-staff", response_model=CallStaffResponse)
def kiosk_call_staff(
    payload: CallStaffRequest,
    db: Session = Depends(get_db),
):
    if payload.locker_id is not None:
        locker = db.query(Locker).filter(Locker.id == payload.locker_id).first()
        if locker is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Khong tim thay tu so {payload.locker_id}.",
            )
        locker.support_requested_at = utc_now()
        locker.support_note = payload.note.strip()

    log = ActionLog(
        locker_id=payload.locker_id,
        action="CALL_STAFF",
        details=payload.note.strip(),
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    return CallStaffResponse(
        message="Da gui yeu cau ho tro toi nhan vien truc quay.",
        log_id=log.id,
    )


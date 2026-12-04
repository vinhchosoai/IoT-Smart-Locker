"""Nghiep vu cot loi: gui do, lay do, mo khan cap, goi nhan vien ho tro."""

from datetime import timedelta
import threading
import time
from typing import Any, Dict, Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from .. import face
from ..config import (
    DEPOSIT_ABANDON_SECONDS,
    FACE_RETENTION_ON_COMPLETE,
    PICKUP_GRACE_SECONDS,
    SUPPORT_REQUEST_TIMEOUT_SECONDS,
)
from ..db import utc_now
from ..models import ActionLog, Locker, LockerSession, User
from ..mqtt_client import mqtt_manager


# Khoa giao dich tong the: kiem tra trung mat + cap phat tu + nhan do + mo khan cap
_locker_tx_lock = threading.RLock()

LIVE_SESSION_STATUSES = ("ACTIVE", "PENDING_PICKUP")


def _purge_biometric_data(session: LockerSession) -> None:
    """Xoa ngay anh .jpg va vector khuon mat khi ket thuc phien (Privacy-by-Design)."""
    if FACE_RETENTION_ON_COMPLETE:
        return
    face.remove_face_image(session.face_image_path)
    session.face_embedding = []
    session.face_image_path = "PURGED"
    session.biometric_purged_at = utc_now()


def cleanup_session_states(db: Session) -> None:
    """Hoan tat phien nhan do het han va tu thu hoi 'tu ma' (gui do nhung khong mo cua)."""
    now = utc_now()
    changed = False
    with _locker_tx_lock:
        pending = (
            db.query(LockerSession)
            .filter(
                LockerSession.status == "PENDING_PICKUP",
                LockerSession.pickup_expires_at.isnot(None),
                LockerSession.pickup_expires_at <= now,
            )
            .all()
        )
        for sess in pending:
            locker = db.query(Locker).filter(Locker.id == sess.locker_id).first()
            if locker is None or locker.door_state != "CLOSED":
                continue
            if sess.pickup_door_opened:
                sess.status = "COMPLETED"
                sess.check_out_at = now
                _purge_biometric_data(sess)
                locker.status = "AVAILABLE"
                db.add(
                    ActionLog(
                        locker_id=locker.id,
                        session_id=sess.id,
                        action="PICKUP_COMPLETED",
                        details=f"Tu dong hoan tat nhan do tai {locker.label} sau {PICKUP_GRACE_SECONDS}s",
                    )
                )
            else:
                # Khach chua he mo cua trong cua so nhan do: hoan ve ACTIVE, giu tu va du lieu khuon mat
                sess.status = "ACTIVE"
                sess.pickup_expires_at = None
                locker.status = "OCCUPIED"
                db.add(
                    ActionLog(
                        locker_id=locker.id,
                        session_id=sess.id,
                        action="PICKUP_TIMEOUT_REVERT",
                        details=(
                            f"Het han {PICKUP_GRACE_SECONDS}s nhan do tai {locker.label} "
                            "nhung cua chua mo; hoan phien ve ACTIVE"
                        ),
                    )
                )
            changed = True

        abandon_cutoff = now - timedelta(seconds=DEPOSIT_ABANDON_SECONDS)
        ghosts = (
            db.query(LockerSession)
            .filter(
                LockerSession.status == "ACTIVE",
                LockerSession.door_opened == False,  # noqa: E712
                LockerSession.check_in_at <= abandon_cutoff,
            )
            .all()
        )
        for sess in ghosts:
            locker = db.query(Locker).filter(Locker.id == sess.locker_id).first()
            if locker is None or not locker.online:
                continue
            sess.status = "CANCELLED"
            sess.check_out_at = now
            sess.note = "ABANDONED_DEPOSIT"
            _purge_biometric_data(sess)
            locker.status = "AVAILABLE"
            db.add(
                ActionLog(
                    locker_id=locker.id,
                    session_id=sess.id,
                    action="ABANDONED_DEPOSIT",
                    details=f"Huy phien gui do {DEPOSIT_ABANDON_SECONDS}s khong mo cua tai {locker.label}",
                )
            )
            changed = True

        if changed:
            db.commit()


def refresh_support_requests(db: Session) -> None:
    """Tu dong tat yeu cau ho tro gan tren locker sau 5 phut (SUPPORT_REQUEST_TIMEOUT_SECONDS)."""
    cutoff = utc_now() - timedelta(seconds=SUPPORT_REQUEST_TIMEOUT_SECONDS)
    expired_lockers = (
        db.query(Locker)
        .filter(
            Locker.support_requested_at.isnot(None),
            Locker.support_requested_at <= cutoff,
        )
        .all()
    )
    if expired_lockers:
        for lk in expired_lockers:
            lk.support_requested_at = None
            lk.support_note = None
        db.commit()


def _extract_with_timing_compat(image_bytes: bytes) -> tuple[list[float], float]:
    """Goi extract_embedding de tuong thich ca khi unit test patch ham face.extract_embedding."""
    t0 = time.perf_counter()
    emb = face.extract_embedding(image_bytes)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return emb, elapsed_ms


def deposit_item(db: Session, image_bytes: bytes) -> Dict[str, Any]:
    """Xu ly gui do tai Kiosk (FR-01, TC-01, TC-02, TC-05, TC-09)."""
    try:
        embedding, proc_ms = _extract_with_timing_compat(image_bytes)
    except face.FaceProcessingError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    saved_image_path: Optional[str] = None
    with _locker_tx_lock:
        try:
            cleanup_session_states(db)
            live_sessions = (
                db.query(LockerSession)
                .filter(LockerSession.status.in_(LIVE_SESSION_STATUSES))
                .all()
            )
            candidates = [(s.id, s.face_embedding) for s in live_sessions if s.face_embedding]
            matched_session_id, _ = face.find_best_match(embedding, candidates)
            if matched_session_id is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Khuon mat nay dang co ngan tu gui do chua lay. Vui long lay do truoc khi gui moi.",
                )

            mqtt_manager.refresh_online_states(db)

            locker = (
                db.query(Locker)
                .filter(Locker.status == "AVAILABLE", Locker.online == True)  # noqa: E712
                .order_by(Locker.locker_number.asc(), Locker.id.asc())
                .with_for_update()
                .first()
            )
            if locker is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Hien tai da het ngan tu trong kha dung (hoac tu dang bao tri / ngoai tuyen).",
                )

            session = LockerSession(
                locker_id=locker.id,
                face_embedding=embedding,
                face_image_path="pending",
                status="ACTIVE",
                check_in_at=utc_now(),
                door_opened=False,
                pickup_door_opened=False,
            )
            db.add(session)
            db.flush()

            saved_image_path = face.save_face_image(session.id, image_bytes)
            session.face_image_path = saved_image_path

            locker.status = "OCCUPIED"
            locker.lock_state = "UNLOCKED"
            locker.alert = None
            locker.support_requested_at = None
            locker.support_note = None

            db.add(
                ActionLog(
                    locker_id=locker.id,
                    session_id=session.id,
                    action="CHECK_IN",
                    details=f"Khach gui do tai {locker.label} (Session #{session.id}, AI={proc_ms}ms)",
                )
            )

            published = mqtt_manager.publish_command(
                locker_id=locker.id,
                command="OPEN",
                reason="CHECK_IN",
                session_id=session.id,
                user_type="CUSTOMER",
            )
            if not published:
                db.rollback()
                face.remove_face_image(saved_image_path)
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Khong the gui lenh mo khoa toi thiet bi (MQTT mat ket noi hoac khong co ACK). Giao dich da duoc hoan tac.",
                )

            db.commit()
            db.refresh(session)
            db.refresh(locker)
            return {
                "message": f"Gui do thanh cong! Vui long den {locker.label} - Khoa dien tu da mo.",
                "session_id": session.id,
                "locker_id": locker.id,
                "locker_number": locker.locker_number,
                "locker_label": locker.label,
                "check_in_at": session.check_in_at,
                "face_image_path": session.face_image_path,
                "processing_time_ms": proc_ms,
            }
        except HTTPException:
            db.rollback()
            raise
        except Exception as exc:
            db.rollback()
            face.remove_face_image(saved_image_path)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Loi he thong khi gui do: {exc}",
            ) from exc


def retrieve_item(db: Session, image_bytes: bytes) -> Dict[str, Any]:
    """Nhan do 2 pha: ACTIVE -> PENDING_PICKUP (mo chot); hoan tat khi cua mo roi dong lai."""
    try:
        embedding, proc_ms = _extract_with_timing_compat(image_bytes)
    except face.FaceProcessingError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    with _locker_tx_lock:
        try:
            cleanup_session_states(db)
            live_sessions = (
                db.query(LockerSession)
                .filter(LockerSession.status.in_(LIVE_SESSION_STATUSES))
                .all()
            )
            candidates = [(s.id, s.face_embedding) for s in live_sessions if s.face_embedding]
            matched_session_id, min_dist = face.find_best_match(embedding, candidates)

            if matched_session_id is None:
                db.add(
                    ActionLog(
                        action="CHECK_OUT_FAIL",
                        details=f"Nhan dien khuon mat khi lay do that bai (min_distance={min_dist:.4f}, AI={proc_ms}ms)",
                    )
                )
                db.commit()
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Xac thuc khuon mat that bai: Khong tim thay phien gui do phu hop.",
                )

            session = (
                db.query(LockerSession)
                .filter(
                    LockerSession.id == matched_session_id,
                    LockerSession.status.in_(LIVE_SESSION_STATUSES),
                )
                .with_for_update()
                .first()
            )
            if session is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Phien gui do khong con hoat dong.",
                )

            locker = (
                db.query(Locker).filter(Locker.id == session.locker_id).with_for_update().first()
            )
            if locker is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Khong tim thay thong tin ngan tu.",
                )

            reopen = session.status == "PENDING_PICKUP"
            reason = "REOPEN_PICKUP" if reopen else "CHECK_OUT"
            published = mqtt_manager.publish_command(
                locker_id=locker.id,
                command="OPEN",
                reason=reason,
                session_id=session.id,
                user_type="CUSTOMER",
            )
            if not published:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Khong the gui lenh mo khoa toi thiet bi (MQTT mat ket noi hoac khong co ACK). Vui long thu lai.",
                )

            now = utc_now()
            session.status = "PENDING_PICKUP"
            session.pickup_expires_at = now + timedelta(seconds=PICKUP_GRACE_SECONDS)
            if not reopen:
                # Dat lai co cua cua pha nhan do de chi chot COMPLETED khi cua mo roi dong
                session.pickup_door_opened = False

            locker.status = "OCCUPIED"
            locker.lock_state = "UNLOCKED"
            locker.alert = None

            db.add(
                ActionLog(
                    locker_id=locker.id,
                    session_id=session.id,
                    action="CHECK_OUT",
                    details=(
                        f"Khach xac thuc nhan do tai {locker.label} ({reason}, "
                        f"Session #{session.id}, cosine_distance={min_dist:.4f}, AI={proc_ms}ms)"
                    ),
                )
            )

            db.commit()
            db.refresh(session)
            db.refresh(locker)
            return {
                "message": (
                    f"Xac thuc thanh cong! Chot {locker.label} mo trong 5 giay. "
                    f"Neu chot dong truoc khi keo cua, quet lai trong {PICKUP_GRACE_SECONDS} giay."
                ),
                "session_id": session.id,
                "locker_id": locker.id,
                "locker_number": locker.locker_number,
                "locker_label": locker.label,
                "distance": round(min_dist, 4),
                "check_in_at": session.check_in_at,
                "check_out_at": None,
                "processing_time_ms": proc_ms,
                "pickup_status": session.status,
                "pickup_expires_at": session.pickup_expires_at,
            }
        except HTTPException:
            raise
        except Exception as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Loi he thong khi nhan do: {exc}",
            ) from exc


def emergency_open_locker(
    db: Session,
    locker_id: int,
    current_user: User,
    reason: str,
) -> Dict[str, Any]:
    """Mo tu khan cap: ket thuc phien ACTIVE/PENDING_PICKUP, xoa sinh trac hoc, tra tu ve AVAILABLE (FR-08, TC-08)."""
    with _locker_tx_lock:
        locker = db.query(Locker).filter(Locker.id == locker_id).with_for_update().first()
        if locker is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Khong tim thay tu so {locker_id}.",
            )

        live_sessions = (
            db.query(LockerSession)
            .filter(
                LockerSession.locker_id == locker.id,
                LockerSession.status.in_(LIVE_SESSION_STATUSES),
            )
            .with_for_update()
            .all()
        )
        first_session = live_sessions[0] if live_sessions else None

        published = mqtt_manager.publish_command(
            locker_id=locker.id,
            command="OPEN",
            reason="EMERGENCY_OPEN",
            session_id=first_session.id if first_session else None,
            user_type=current_user.role,
        )
        if not published:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Khong the gui lenh mo khan cap qua MQTT.",
            )

        closed_session_id = None
        now = utc_now()
        for sess in live_sessions:
            sess.status = "COMPLETED"
            sess.check_out_at = now
            sess.ended_by_user_id = current_user.id
            sess.note = f"Mo khan cap boi {current_user.username}: {reason}"[:255]
            _purge_biometric_data(sess)
            closed_session_id = sess.id

        locker.status = "AVAILABLE"
        locker.lock_state = "UNLOCKED"
        locker.alert = None

        db.add(
            ActionLog(
                locker_id=locker.id,
                session_id=closed_session_id,
                user_id=current_user.id,
                action="EMERGENCY_OPEN",
                details=f"Mo khan cap {locker.label} boi {current_user.username}. Ly do: {reason}",
            )
        )

        db.commit()
        db.refresh(locker)
        return {
            "message": f"Da mo khan cap {locker.label} thanh cong.",
            "locker": locker,
            "closed_session_id": closed_session_id,
        }

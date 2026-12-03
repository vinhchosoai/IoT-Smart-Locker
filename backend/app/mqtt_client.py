"""Quan ly ket noi MQTT (paho-mqtt) giao tiep voi ESP32 (tuong thich Muc 3.4 va 1 ESP32 = 1 Locker)."""

from datetime import timedelta
import hashlib
import hmac
import json
import logging
import re
import threading
import time
import uuid
from typing import Any, Callable, Dict, Optional

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from sqlalchemy.orm import Session

from . import face
from .config import (
    FACE_RETENTION_ON_COMPLETE,
    MQTT_ACK_TIMEOUT_SECONDS,
    MQTT_BROKER_HOST,
    MQTT_BROKER_PORT,
    MQTT_REQUIRE_ACK,
    MQTT_SHARED_SECRET,
    MQTT_TOPIC_PREFIX,
    OFFLINE_TIMEOUT_SECONDS,
)
from .db import SessionLocal, utc_now
from .models import ActionLog, Locker, LockerSession

logger = logging.getLogger(__name__)


def sign_command(locker_id: int, command: str, command_id: str, timestamp: int) -> str:
    """Tinh chu ky HMAC-SHA256 (hex) tren chuoi locker_id:command:command_id:timestamp."""
    message = f"{locker_id}:{command}:{command_id}:{timestamp}"
    return hmac.new(
        MQTT_SHARED_SECRET.encode("utf-8"), message.encode("utf-8"), hashlib.sha256
    ).hexdigest()


class MQTTManager:
    """Client MQTT chay nen dong bo trang thai tu va gui lenh mo khoa."""

    def __init__(self) -> None:
        self._client: Optional[mqtt.Client] = None
        self._connected = threading.Event()
        self._lock = threading.Lock()
        self._started = False
        self._heartbeat_lockers: set[int] = set()
        self._ack_events: Dict[str, threading.Event] = {}
        self._ack_lock = threading.Lock()
        self._boot_monotonic = time.monotonic()

    @property
    def is_connected(self) -> bool:
        return self._connected.is_set()

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._boot_monotonic = time.monotonic()
            client_id = f"smartlocker-backend-{int(time.time())}"
            self._client = mqtt.Client(
                callback_api_version=CallbackAPIVersion.VERSION2,
                client_id=client_id,
            )
            self._client.on_connect = self._on_connect
            self._client.on_disconnect = self._on_disconnect
            self._client.on_message = self._on_message
            try:
                self._client.connect_async(
                    MQTT_BROKER_HOST, MQTT_BROKER_PORT, keepalive=60
                )
                self._client.loop_start()
                self._started = True
            except Exception as exc:
                logger.warning("Khong the khoi tao ket noi MQTT: %s", exc)

    def stop(self) -> None:
        with self._lock:
            if not self._started or self._client is None:
                return
            try:
                self._client.loop_stop()
                self._client.disconnect()
            except Exception:
                pass
            finally:
                self._connected.clear()
                self._started = False

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        if reason_code == 0:
            self._connected.set()
            wildcard_topic = f"{MQTT_TOPIC_PREFIX}/locker/+/status"
            legacy_topic = f"{MQTT_TOPIC_PREFIX}/status"
            client.subscribe(wildcard_topic, qos=1)
            client.subscribe(legacy_topic, qos=1)
            logger.info("Da ket noi MQTT Broker va subscribe %s, %s", wildcard_topic, legacy_topic)
        else:
            self._connected.clear()
            logger.warning("Ket noi MQTT that bai voi ma loi: %s", reason_code)

    def _on_disconnect(
        self, client, userdata, disconnect_flags, reason_code, properties=None
    ) -> None:
        self._connected.clear()
        logger.warning("Mat ket noi MQTT Broker (code=%s)", reason_code)

    def _on_message(self, client, userdata, msg) -> None:
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except Exception as exc:
            logger.warning("Payload MQTT khong phai JSON hop le (%s): %s", msg.topic, exc)
            return

        locker_id = self._extract_locker_id(msg.topic, payload)
        if locker_id is None:
            return
        self.handle_status_payload(locker_id, payload)

    @staticmethod
    def _extract_locker_id(topic: str, payload: Dict[str, Any]) -> Optional[int]:
        match = re.search(r"/locker/(\d+)/status$", topic)
        if match:
            return int(match.group(1))
        raw_id = payload.get("locker_id")
        if raw_id is not None:
            try:
                return int(raw_id)
            except (TypeError, ValueError):
                return None
        return None

    def handle_status_payload(
        self,
        locker_id: int,
        payload: Dict[str, Any],
        db_factory: Callable[[], Session] = SessionLocal,
    ) -> None:
        """Cap nhat trang thai cua/khoa/canh bao va nhat ky DOOR_OPEN_TIMEOUT (TC-07 & Muc 3.4)."""
        ack_id = payload.get("ack_command_id")
        if ack_id:
            with self._ack_lock:
                event = self._ack_events.get(str(ack_id))
            if event is not None and str(payload.get("ack_status", "OK")).upper() == "OK":
                event.set()

        db = db_factory()
        try:
            locker = db.query(Locker).filter(Locker.id == locker_id).first()
            if locker is None:
                logger.info("Bo qua status cho locker_id=%s (chua dang ky trong DB)", locker_id)
                return

            prev_alert = locker.alert
            now = utc_now()

            if payload.get("online") is False:
                locker.online = False
                locker.updated_at = now
                db.commit()
                return

            self._heartbeat_lockers.add(locker_id)
            locker.online = True
            locker.last_seen_at = now

            # Ho tro ca 'door_state' (MVP) va 'door' (Muc 3.4 bao cao)
            door_state = payload.get("door_state") or payload.get("door")
            if door_state in ("OPEN", "CLOSED"):
                locker.door_state = door_state
                self._sync_session_with_door(db, locker, door_state, now)

            lock_state = payload.get("lock_state")
            if lock_state in ("LOCKED", "UNLOCKED"):
                locker.lock_state = lock_state

            # Chuan hoa 'NONE' / 'NULL' / '' thanh None de khong bao canh bao gia
            raw_alert = payload.get("alert")
            alert_val = str(raw_alert).strip() if raw_alert is not None else None
            if alert_val is not None and alert_val.upper() in ("", "NONE", "NULL"):
                alert_val = None
            locker.alert = alert_val

            if alert_val == "DOOR_OPEN_TIMEOUT" and prev_alert != "DOOR_OPEN_TIMEOUT":
                db.add(
                    ActionLog(
                        locker_id=locker.id,
                        action="DOOR_OPEN_TIMEOUT",
                        details=f"Canh bao {locker.label} mo cua qua 30 giay khong dong",
                    )
                )

            locker.updated_at = now
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.error("Loi xu ly MQTT status locker_id=%s: %s", locker_id, exc)
        finally:
            db.close()

    @staticmethod
    def _sync_session_with_door(db: Session, locker: Locker, door_state: str, now) -> None:
        """Ghi nhan cua da mo vat ly va chot COMPLETED khi cua dong lai sau pha nhan do."""
        session = (
            db.query(LockerSession)
            .filter(
                LockerSession.locker_id == locker.id,
                LockerSession.status.in_(("ACTIVE", "PENDING_PICKUP")),
            )
            .order_by(LockerSession.id.desc())
            .first()
        )
        if session is None:
            return
        if door_state == "OPEN":
            session.door_opened = True
            return
        if session.status == "PENDING_PICKUP" and session.door_opened:
            session.status = "COMPLETED"
            session.check_out_at = now
            if not FACE_RETENTION_ON_COMPLETE:
                face.remove_face_image(session.face_image_path)
                session.face_embedding = []
                session.face_image_path = "PURGED"
                session.biometric_purged_at = now
            locker.status = "AVAILABLE"
            db.add(
                ActionLog(
                    locker_id=locker.id,
                    session_id=session.id,
                    action="PICKUP_COMPLETED",
                    details=f"Hoan tat nhan do tai {locker.label}, cua da dong lai",
                )
            )

    def refresh_online_states(self, db: Session, enforce_all: bool = False) -> None:
        """Danh dau offline moi tu dang online qua han OFFLINE_TIMEOUT_SECONDS (khong phu thuoc heartbeat set)."""
        in_grace = (time.monotonic() - self._boot_monotonic) < OFFLINE_TIMEOUT_SECONDS
        if in_grace and not enforce_all:
            return
        cutoff = utc_now() - timedelta(seconds=OFFLINE_TIMEOUT_SECONDS)
        expired = (
            db.query(Locker)
            .filter(
                Locker.online == True,  # noqa: E712
                Locker.last_seen_at.isnot(None),
                Locker.last_seen_at < cutoff,
            )
            .all()
        )
        if expired:
            for locker in expired:
                locker.online = False
            db.commit()

    def publish_command(
        self,
        locker_id: int,
        command: str = "OPEN",
        reason: str = "CHECK_IN",
        session_id: Optional[int] = None,
        user_type: str = "CUSTOMER",
        wait_ack: Optional[bool] = None,
    ) -> bool:
        """Gui lenh da ky HMAC-SHA256 xuong ESP32 va (tuy chon) cho ACK theo command_id."""
        if self._client is None:
            return False
        if not self._connected.is_set():
            if not self._started:
                return False
            if not self._connected.wait(timeout=2.5):
                return False

        should_wait = MQTT_REQUIRE_ACK if wait_ack is None else wait_ack
        topic = f"{MQTT_TOPIC_PREFIX}/locker/{locker_id}/command"
        command_id = uuid.uuid4().hex[:12]
        timestamp = int(time.time())
        payload = {
            "locker_id": locker_id,
            "action": command,
            "command": command,
            "command_id": command_id,
            "user_type": user_type,
            "reason": reason,
            "session_id": session_id,
            "timestamp": timestamp,
            "hmac": sign_command(locker_id, command, command_id, timestamp),
        }
        event: Optional[threading.Event] = None
        if should_wait:
            event = threading.Event()
            with self._ack_lock:
                self._ack_events[command_id] = event
        try:
            info = self._client.publish(topic, json.dumps(payload), qos=1)
            info.wait_for_publish(timeout=3.0)
            if not info.is_published():
                return False
            if event is not None:
                return event.wait(timeout=MQTT_ACK_TIMEOUT_SECONDS)
            return True
        except Exception as exc:
            logger.error("Gui lenh MQTT that bai (%s): %s", topic, exc)
            return False
        finally:
            if should_wait:
                with self._ack_lock:
                    self._ack_events.pop(command_id, None)


mqtt_manager = MQTTManager()

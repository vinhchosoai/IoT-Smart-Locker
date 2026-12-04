"""Bo kiem thu tu dong Pytest cho he thong IoT Smart Locker (TC-01 -> TC-10, ERD, Muc 3.4, Muc 7.4)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from pathlib import Path
import sys
import threading
from unittest.mock import patch

import cv2
from fastapi.testclient import TestClient
import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.config import FACE_STORAGE_DIR
from backend.app.db import SessionLocal, init_db, utc_now
from backend.app.face import (
    FaceProcessingError,
    _get_models,
    apply_clahe_lighting,
    check_image_quality,
    cosine_distance,
    extract_embedding,
    face_service,
    find_best_match,
    remove_face_image,
)
from backend.app.main import app, run_housekeeping_tick
from backend.app.models import ActionLog, Locker, LockerSession, User
from backend.app.mqtt_client import mqtt_manager, sign_command, sign_lwt, sign_status
from backend.app.routers import kiosk as kiosk_router
from backend.seed import seed_defaults


def _make_dummy_jpeg_bytes(color=(120, 140, 160)) -> bytes:
    img = np.full((240, 240, 3), color, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return buf.tobytes()


def _unit_vec(
    seed: int, noise_to: np.ndarray | None = None, noise_scale: float = 0.0
) -> list[float]:
    rng = np.random.default_rng(seed)
    if noise_to is not None:
        vec = noise_to + rng.normal(0.0, noise_scale, size=128)
    else:
        vec = rng.normal(0.0, 1.0, size=128)
    vec = vec.astype(np.float32)
    vec /= np.linalg.norm(vec)
    return [float(x) for x in vec]


EMB_USER_A = _unit_vec(101)
EMB_USER_A_SIMILAR = _unit_vec(102, noise_to=np.array(EMB_USER_A), noise_scale=0.02)
EMB_USER_B = _unit_vec(202)
if cosine_distance(EMB_USER_A, EMB_USER_B) <= 0.45:
    EMB_USER_B = [-x for x in EMB_USER_A]


@pytest.fixture(scope="module")
def client():
    init_db()
    seed_defaults()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def clean_db_state(client, monkeypatch):
    """Dam bao DB va storage sach truoc va sau moi test case, giu nguyen seed mac dinh."""
    monkeypatch.setattr("backend.app.routers.kiosk.KIOSK_API_KEY", "")
    monkeypatch.setattr("backend.app.mqtt_client.MQTT_REQUIRE_ACK", False)
    monkeypatch.setattr("backend.app.mqtt_client.MQTT_VERIFY_STATUS_HMAC", False)

    def _reset():
        db = SessionLocal()
        try:
            if FACE_STORAGE_DIR.exists():
                for jpg in FACE_STORAGE_DIR.glob("*.jpg"):
                    try:
                        jpg.unlink()
                    except OSError:
                        pass
            db.query(ActionLog).delete()
            db.query(LockerSession).delete()
            db.query(Locker).filter(Locker.id > 2).delete()
            db.query(User).filter(~User.username.in_(["admin", "staff"])).delete(
                synchronize_session=False
            )
            for number in (1, 2):
                locker = db.query(Locker).filter(Locker.id == number).first()
                if locker is not None:
                    locker.locker_number = number
                    locker.label = f"Tủ số {number}"
                    locker.status = "AVAILABLE"
                    locker.door_state = "CLOSED"
                    locker.lock_state = "LOCKED"
                    locker.alert = None
                    locker.support_requested_at = None
                    locker.support_note = None
                    locker.online = True
                    locker.last_seen_at = utc_now()
            db.commit()
        finally:
            db.close()
        kiosk_router.rate_limiter.reset()

    _reset()
    yield
    _reset()


def _login(client: TestClient, username: str, password: str) -> str:
    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _load_sample_bytes(filename: str) -> bytes:
    path = PROJECT_ROOT / "backend" / "tests" / "samples" / filename
    assert path.exists(), f"Missing sample face image: {path}"
    return path.read_bytes()


def test_ai_pipeline_models_liveness_and_cosine_distance():
    """Kiem tra FaceRecognitionService, YuNet+SFace, checkLiveness (chong anh toi/mo) va Cosine distance."""
    detector, recognizer = _get_models()
    assert detector is not None
    assert recognizer is not None

    patch_img = np.full((112, 112, 3), 180, dtype=np.uint8)
    feat = recognizer.feature(patch_img)
    assert feat.shape == (1, 128)

    assert face_service.calculateDistance(EMB_USER_A, EMB_USER_A) < 1e-5
    assert face_service.calculateDistance(EMB_USER_A, EMB_USER_A_SIMILAR) <= 0.45
    assert face_service.calculateDistance(EMB_USER_A, EMB_USER_B) > 0.45

    matched_id, dist = face_service.findMatch(
        EMB_USER_A_SIMILAR,
        [(10, EMB_USER_A), (20, EMB_USER_B)],
    )
    assert matched_id == 10
    assert dist <= 0.45

    matched_none, _ = find_best_match(EMB_USER_B, [(10, EMB_USER_A)])
    assert matched_none is None

    # Anh rong / toi / phang mo phai bi tu choi boi check_liveness
    with pytest.raises(FaceProcessingError):
        extract_embedding(b"")

    dark_img = np.zeros((200, 200, 3), dtype=np.uint8)
    ok, buf_dark = cv2.imencode(".jpg", dark_img)
    assert ok
    with pytest.raises(FaceProcessingError):
        extract_embedding(buf_dark.tobytes())

    flat_blur_img = np.full((200, 200, 3), 128, dtype=np.uint8)
    ok, buf_flat = cv2.imencode(".jpg", flat_blur_img)
    assert ok
    with pytest.raises(FaceProcessingError):
        extract_embedding(buf_flat.tobytes())


def test_tc01_tc02_tc03_deposit_duplicate_and_retrieve_flow(client: TestClient):
    """TC-01: Gui do voi YuNet+SFace that | TC-02: Chong gui trung | TC-03: Lay do khop khuon mat."""
    img_a1 = _load_sample_bytes("person_a_1.jpg")
    img_a2 = _load_sample_bytes("person_a_2.jpg")

    with patch(
        "backend.app.services.locker_service.mqtt_manager.publish_command",
        return_value=True,
    ) as mock_pub:
        resp = client.post(
            "/api/kiosk/deposit",
            files={"file": ("person_a_1.jpg", img_a1, "image/jpeg")},
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["locker_id"] == 1
    assert data["locker_number"] == 1
    assert data["processing_time_ms"] > 0
    session_id = data["session_id"]
    assert data["face_image_path"] == f"backend/storage/faces/{session_id}.jpg"
    assert (PROJECT_ROOT / data["face_image_path"]).exists()
    mock_pub.assert_called_once()
    assert mock_pub.call_args.kwargs["user_type"] == "CUSTOMER"

    lockers_resp = client.get("/api/lockers")
    assert lockers_resp.status_code == 200
    assert lockers_resp.json()[0]["status"] == "OCCUPIED"

    # TC-02: Chong gui trung 1 khuon mat khi phien dang ACTIVE -> 409 Conflict
    with patch(
        "backend.app.services.locker_service.mqtt_manager.publish_command",
        return_value=True,
    ):
        dup_resp = client.post(
            "/api/kiosk/deposit",
            files={"file": ("person_a_2.jpg", img_a2, "image/jpeg")},
        )
    assert dup_resp.status_code == 409

    # TC-03: Retrieve thanh cong voi anh khac cua cung nguoi A (Cosine distance <= 0.45)
    with patch(
        "backend.app.services.locker_service.mqtt_manager.publish_command",
        return_value=True,
    ) as mock_pub_out:
        ret_resp = client.post(
            "/api/kiosk/retrieve",
            files={"file": ("person_a_2.jpg", img_a2, "image/jpeg")},
        )
    assert ret_resp.status_code == 200, ret_resp.text
    ret_data = ret_resp.json()
    assert ret_data["locker_id"] == 1
    assert ret_data["session_id"] == session_id
    assert ret_data["distance"] <= 0.45
    assert ret_data["pickup_status"] == "PENDING_PICKUP"
    assert ret_data["check_out_at"] is None
    mock_pub_out.assert_called_once()

    # Pha 1 xong: tu van OCCUPIED cho den khi cua mo roi dong lai (pha 2)
    lockers_pending = client.get("/api/lockers").json()
    assert lockers_pending[0]["status"] == "OCCUPIED"
    mqtt_manager.handle_status_payload(1, {"locker_id": 1, "door": "OPEN", "lock_state": "LOCKED"})
    mqtt_manager.handle_status_payload(1, {"locker_id": 1, "door": "CLOSED", "lock_state": "LOCKED"})

    lockers_after = client.get("/api/lockers").json()
    assert lockers_after[0]["status"] == "AVAILABLE"


def test_tc04_retrieve_wrong_face_logs_failure(client: TestClient):
    """TC-04: Tu choi lay do voi khuon mat nguoi B (HTTP 401), khong mo khoa va ghi log CHECK_OUT_FAIL."""
    img_a1 = _load_sample_bytes("person_a_1.jpg")
    img_b1 = _load_sample_bytes("person_b_1.jpg")

    with patch(
        "backend.app.services.locker_service.mqtt_manager.publish_command",
        return_value=True,
    ):
        dep_resp = client.post(
            "/api/kiosk/deposit",
            files={"file": ("person_a_1.jpg", img_a1, "image/jpeg")},
        )
    assert dep_resp.status_code == 200

    with patch(
        "backend.app.services.locker_service.mqtt_manager.publish_command",
        return_value=True,
    ) as mock_pub_fail:
        fail_resp = client.post(
            "/api/kiosk/retrieve",
            files={"file": ("person_b_1.jpg", img_b1, "image/jpeg")},
        )
    assert fail_resp.status_code == 401
    mock_pub_fail.assert_not_called()

    admin_token = _login(client, "admin", "admin123")
    logs_resp = client.get(
        "/api/logs",
        params={"action": "CHECK_OUT_FAIL"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert logs_resp.status_code == 200
    assert len(logs_resp.json()) == 1


def _patch_locker(client: TestClient, token: str, locker_id: int, **body):
    return client.patch(
        f"/api/lockers/{locker_id}",
        json=body,
        headers={"Authorization": f"Bearer {token}"},
    )


def _deposit_dummy(client: TestClient, embedding, name: str = "face.jpg"):
    with (
        patch("backend.app.services.locker_service.face.extract_embedding", return_value=embedding),
        patch("backend.app.services.locker_service.mqtt_manager.publish_command", return_value=True),
    ):
        return client.post(
            "/api/kiosk/deposit",
            files={"file": (name, _make_dummy_jpeg_bytes(), "image/jpeg")},
        )


def test_tc05_no_available_or_maintenance_or_offline_locker(client: TestClient):
    """TC-05: Khong cap phat tu khi toan bo tu MAINTENANCE, offline hoac da het tu trong (HTTP 503)."""
    staff_token = _login(client, "staff", "staff123")

    # 1. Ca 2 ngan dang MAINTENANCE -> HTTP 503
    for lid in (1, 2):
        r_maint = _patch_locker(client, staff_token, lid, status="MAINTENANCE")
        assert r_maint.status_code == 200
        assert r_maint.json()["status"] == "MAINTENANCE"
    assert _deposit_dummy(client, EMB_USER_A).status_code == 503

    # 2. Ca 2 ngan offline -> HTTP 503
    for lid in (1, 2):
        _patch_locker(client, staff_token, lid, status="AVAILABLE", online=False)
    assert _deposit_dummy(client, EMB_USER_A).status_code == 503

    # 3. Bat lai online, hai nguoi khac nhau chiem du 2 ngan, nguoi thu 3 -> HTTP 503
    for lid in (1, 2):
        _patch_locker(client, staff_token, lid, online=True)
    assert _deposit_dummy(client, EMB_USER_A).status_code == 200
    assert _deposit_dummy(client, EMB_USER_B).status_code == 200
    emb_c = [-x for x in EMB_USER_A]
    if cosine_distance(emb_c, EMB_USER_B) <= 0.45:
        emb_c = _unit_vec(303)
    assert _deposit_dummy(client, emb_c).status_code == 503


def test_tc07_mqtt_door_open_timeout_and_section34_payload(client: TestClient):
    """TC-07 & Muc 3.4: Xu ly DOOR_OPEN_TIMEOUT va payload Muc 3.4 ('door', 'alert': 'NONE')."""
    mqtt_manager.handle_status_payload(
        1,
        {
            "locker_id": 1,
            "online": True,
            "door": "OPEN",
            "lock_state": "LOCKED",
            "alert": "DOOR_OPEN_TIMEOUT",
        },
    )

    lockers = client.get("/api/lockers").json()
    assert lockers[0]["door_state"] == "OPEN"
    assert lockers[0]["alert"] == "DOOR_OPEN_TIMEOUT"

    admin_token = _login(client, "admin", "admin123")
    logs = client.get(
        "/api/logs",
        params={"action": "DOOR_OPEN_TIMEOUT", "locker_id": 1},
        headers={"Authorization": f"Bearer {admin_token}"},
    ).json()
    assert len(logs) == 1

    # Khi cua dong lai voi payload Muc 3.4 ('door': 'CLOSED', 'alert': 'NONE') -> alert phai = None
    mqtt_manager.handle_status_payload(
        1,
        {
            "locker_id": 1,
            "door": "CLOSED",
            "lock_state": "LOCKED",
            "alert": "NONE",
        },
    )
    lockers_closed = client.get("/api/lockers").json()
    assert lockers_closed[0]["door_state"] == "CLOSED"
    assert lockers_closed[0]["alert"] is None


def test_tc08_emergency_open_completes_session_and_frees_locker(client: TestClient):
    """TC-08: Mo tu khan cap dong phien ACTIVE, giai phong tu ve AVAILABLE va ghi log."""
    img_bytes = _make_dummy_jpeg_bytes()

    with (
        patch("backend.app.services.locker_service.face.extract_embedding", return_value=EMB_USER_A),
        patch("backend.app.services.locker_service.mqtt_manager.publish_command", return_value=True),
    ):
        dep_resp = client.post(
            "/api/kiosk/deposit",
            files={"file": ("face_a.jpg", img_bytes, "image/jpeg")},
        )
    assert dep_resp.status_code == 200
    session_id = dep_resp.json()["session_id"]

    staff_token = _login(client, "staff", "staff123")
    with patch(
        "backend.app.services.locker_service.mqtt_manager.publish_command",
        return_value=True,
    ) as mock_emerg_pub:
        emerg_resp = client.post(
            "/api/lockers/1/emergency-open",
            json={"reason": "Khach hang quen mat / nho ho tro mo khan cap"},
            headers={"Authorization": f"Bearer {staff_token}"},
        )
    assert emerg_resp.status_code == 200, emerg_resp.text
    assert mock_emerg_pub.call_args.kwargs["user_type"] == "STAFF"
    emerg_data = emerg_resp.json()
    assert emerg_data["closed_session_id"] == session_id
    assert emerg_data["locker"]["status"] == "AVAILABLE"

    db = SessionLocal()
    try:
        sess = db.query(LockerSession).filter(LockerSession.id == session_id).first()
        assert sess is not None
        assert sess.status == "COMPLETED"
        assert sess.check_out_at is not None
        assert sess.face_embedding == []
        assert sess.face_image_path == "PURGED"
        assert sess.biometric_purged_at is not None
    finally:
        db.close()
    assert not (FACE_STORAGE_DIR / f"{session_id}.jpg").exists()

    admin_token = _login(client, "admin", "admin123")
    logs = client.get(
        "/api/logs",
        params={"action": "EMERGENCY_OPEN"},
        headers={"Authorization": f"Bearer {admin_token}"},
    ).json()
    assert len(logs) == 1


def test_tc09_mqtt_failure_rolls_back_deposit(client: TestClient):
    """TC-09: Mat ket noi MQTT khi gui do phai rollback DB (HTTP 503) va giu tu AVAILABLE."""
    img_bytes = _make_dummy_jpeg_bytes()

    with (
        patch("backend.app.services.locker_service.face.extract_embedding", return_value=EMB_USER_A),
        patch("backend.app.services.locker_service.mqtt_manager.publish_command", return_value=False),
    ):
        resp = client.post(
            "/api/kiosk/deposit",
            files={"file": ("face_a.jpg", img_bytes, "image/jpeg")},
        )
    assert resp.status_code == 503

    lockers = client.get("/api/lockers").json()
    assert lockers[0]["status"] == "AVAILABLE"

    db = SessionLocal()
    try:
        assert (
            db.query(LockerSession).filter(LockerSession.status == "ACTIVE").count()
            == 0
        )
    finally:
        db.close()


def test_tc10_rbac_locker_crud_user_mgmt_and_logs_locked_for_staff(client: TestClient):
    """TC-10 & Hinh 4.1: STAFF bi chan User CRUD, Create/Delete Locker va Action Logs (HTTP 403)."""
    staff_token = _login(client, "staff", "staff123")
    admin_token = _login(client, "admin", "admin123")

    # 1. STAFF bi chan User CRUD, Action Logs va Create/Delete Locker (HTTP 403)
    assert (
        client.get(
            "/api/users",
            headers={"Authorization": f"Bearer {staff_token}"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/logs",
            headers={"Authorization": f"Bearer {staff_token}"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/lockers",
            json={"id": 3, "locker_number": 3, "label": "Tủ số 3"},
            headers={"Authorization": f"Bearer {staff_token}"},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            "/api/lockers/1",
            headers={"Authorization": f"Bearer {staff_token}"},
        ).status_code
        == 403
    )

    # 2. ADMIN tao, xoa Tu #2 va xem Action Logs thanh cong
    r_add_lk = client.post(
        "/api/lockers",
        json={"id": 3, "locker_number": 3, "label": "Tủ số 3"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r_add_lk.status_code == 201
    assert r_add_lk.json()["locker_number"] == 3

    r_del_lk = client.delete(
        "/api/lockers/3",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r_del_lk.status_code == 200

    assert (
        client.get(
            "/api/logs",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )

    # 3. ADMIN User CRUD thanh cong
    r_create_admin = client.post(
        "/api/users",
        json={
            "username": "staff_test_2",
            "password": "password123",
            "full_name": "Nhan vien thu nghiem",
            "role": "STAFF",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r_create_admin.status_code == 201
    created_id = r_create_admin.json()["id"]

    assert (
        client.delete(
            f"/api/users/{created_id}",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )


def test_support_request_bar_auto_clear_on_timeout_and_new_user(client: TestClient):
    """Yeu cau ho tro gan voi locker hien thi va tu tat sau 5 phut hoac khi co nguoi dung moi."""
    # 1. Gui yeu cau ho tro gan voi Tu #1
    r_call = client.post(
        "/api/kiosk/call-staff",
        json={"locker_id": 1, "note": "Khach can ho tro mo tu 1"},
    )
    assert r_call.status_code == 200

    lk = client.get("/api/lockers").json()[0]
    assert lk["support_active"] is True
    assert lk["support_note"] == "Khach can ho tro mo tu 1"
    assert 0 < lk["support_remaining_seconds"] <= 300

    # 2. Gia lap qua 5 phut (>300s) -> tu dong tat
    db = SessionLocal()
    try:
        locker1 = db.query(Locker).filter(Locker.id == 1).first()
        assert locker1 is not None
        locker1.support_requested_at = utc_now() - timedelta(seconds=305)
        db.commit()
    finally:
        db.close()

    lk_expired = client.get("/api/lockers").json()[0]
    assert lk_expired["support_active"] is False
    assert lk_expired["support_note"] is None

    # 3. Gui lai yeu cau ho tro, sau do co nguoi dung moi gui do -> tu dong tat
    assert (
        client.post(
            "/api/kiosk/call-staff",
            json={"locker_id": 1, "note": "Can kiem tra lai tu 1"},
        ).status_code
        == 200
    )
    assert client.get("/api/lockers").json()[0]["support_active"] is True

    img_bytes = _make_dummy_jpeg_bytes()
    with (
        patch("backend.app.services.locker_service.face.extract_embedding", return_value=EMB_USER_A),
        patch("backend.app.services.locker_service.mqtt_manager.publish_command", return_value=True),
    ):
        assert (
            client.post(
                "/api/kiosk/deposit",
                files={"file": ("face_a.jpg", img_bytes, "image/jpeg")},
            ).status_code
            == 200
        )

    lk_new_user = client.get("/api/lockers").json()[0]
    assert lk_new_user["status"] == "OCCUPIED"
    assert lk_new_user["support_active"] is False
    assert lk_new_user["support_note"] is None


def test_tc10b_occupied_locker_maintenance_and_delete_return_409(client: TestClient):
    """Tu dang giu do: chuyen bao tri hoac xoa tu phai tra 409 Conflict (RFC 9110)."""
    assert _deposit_dummy(client, EMB_USER_A).status_code == 200
    staff_token = _login(client, "staff", "staff123")
    admin_token = _login(client, "admin", "admin123")

    assert _patch_locker(client, staff_token, 1, status="MAINTENANCE").status_code == 409
    assert (
        client.delete(
            "/api/lockers/1", headers={"Authorization": f"Bearer {admin_token}"}
        ).status_code
        == 409
    )


def test_concurrent_deposit_10_threads_two_lockers_no_double_allocation(client: TestClient):
    """10 luong dong thoi gui do tranh 2 ngan trong: dung 2x200, 8x503, khong cap trung tu."""
    counter = {"n": 0}
    counter_lock = threading.Lock()

    def _fake_embedding(_image_bytes: bytes):
        with counter_lock:
            counter["n"] += 1
            idx = counter["n"]
        return _unit_vec(5000 + idx)

    img_bytes = _make_dummy_jpeg_bytes()

    def _worker(i: int):
        return client.post(
            "/api/kiosk/deposit",
            files={"file": (f"face_{i}.jpg", img_bytes, "image/jpeg")},
        )

    with (
        patch("backend.app.services.locker_service.face.extract_embedding", side_effect=_fake_embedding),
        patch("backend.app.services.locker_service.mqtt_manager.publish_command", return_value=True),
    ):
        with ThreadPoolExecutor(max_workers=10) as pool:
            responses = list(pool.map(_worker, range(10)))

    codes = sorted(r.status_code for r in responses)
    assert codes == [200, 200] + [503] * 8, codes
    locker_ids = [r.json()["locker_id"] for r in responses if r.status_code == 200]
    assert sorted(locker_ids) == [1, 2]

    db = SessionLocal()
    try:
        active = db.query(LockerSession).filter(LockerSession.status == "ACTIVE").all()
        assert len(active) == 2
        assert len({s.locker_id for s in active}) == 2
    finally:
        db.close()


def test_two_phase_pickup_reopen_and_biometric_purge(client: TestClient):
    """Nhan do 2 pha: PENDING_PICKUP giu OCCUPIED, quet lai mo chot, OPEN -> CLOSED -> COMPLETED + xoa sinh trac hoc."""
    img_a1 = _load_sample_bytes("person_a_1.jpg")
    img_a2 = _load_sample_bytes("person_a_2.jpg")

    with patch("backend.app.services.locker_service.mqtt_manager.publish_command", return_value=True):
        dep = client.post("/api/kiosk/deposit", files={"file": ("a1.jpg", img_a1, "image/jpeg")})
    assert dep.status_code == 200, dep.text
    session_id = dep.json()["session_id"]
    jpg_path = FACE_STORAGE_DIR / f"{session_id}.jpg"
    assert jpg_path.exists()

    # Cua tu duoc mo roi dong lai sau khi gui do: phien van ACTIVE
    mqtt_manager.handle_status_payload(1, {"locker_id": 1, "door": "OPEN", "lock_state": "UNLOCKED"})
    mqtt_manager.handle_status_payload(1, {"locker_id": 1, "door": "CLOSED", "lock_state": "LOCKED"})
    db = SessionLocal()
    try:
        sess = db.query(LockerSession).filter(LockerSession.id == session_id).first()
        assert sess.status == "ACTIVE"
        assert sess.door_opened is True
    finally:
        db.close()

    # Pha 1: quet mat -> PENDING_PICKUP, tu van OCCUPIED, anh va vector chua bi xoa
    with patch(
        "backend.app.services.locker_service.mqtt_manager.publish_command", return_value=True
    ) as mock_pub:
        r1 = client.post("/api/kiosk/retrieve", files={"file": ("a2.jpg", img_a2, "image/jpeg")})
    assert r1.status_code == 200, r1.text
    assert r1.json()["pickup_status"] == "PENDING_PICKUP"
    assert r1.json()["pickup_expires_at"] is not None
    assert mock_pub.call_args.kwargs["reason"] == "CHECK_OUT"
    assert client.get("/api/lockers").json()[0]["status"] == "OCCUPIED"
    assert jpg_path.exists()

    # Chot tu dong khoa lai truoc khi keo cua (cua van dong): chua hoan tat
    mqtt_manager.handle_status_payload(1, {"locker_id": 1, "door": "CLOSED", "lock_state": "LOCKED"})
    lk = client.get("/api/lockers").json()[0]
    assert lk["status"] == "OCCUPIED"
    assert lk["active_session"]["status"] == "PENDING_PICKUP"

    # Quet lai trong 60s: mo lai chot (REOPEN_PICKUP)
    with patch(
        "backend.app.services.locker_service.mqtt_manager.publish_command", return_value=True
    ) as mock_pub2:
        r2 = client.post("/api/kiosk/retrieve", files={"file": ("a1.jpg", img_a1, "image/jpeg")})
    assert r2.status_code == 200, r2.text
    assert mock_pub2.call_args.kwargs["reason"] == "REOPEN_PICKUP"
    assert r2.json()["session_id"] == session_id

    # Khach keo cua (OPEN) roi dong lai (CLOSED): COMPLETED, xoa sach sinh trac hoc
    mqtt_manager.handle_status_payload(1, {"locker_id": 1, "door": "OPEN", "lock_state": "LOCKED"})
    mqtt_manager.handle_status_payload(1, {"locker_id": 1, "door": "CLOSED", "lock_state": "LOCKED"})

    db = SessionLocal()
    try:
        sess = db.query(LockerSession).filter(LockerSession.id == session_id).first()
        assert sess.status == "COMPLETED"
        assert sess.face_embedding == []
        assert sess.biometric_purged_at is not None
        assert db.query(Locker).filter(Locker.id == 1).first().status == "AVAILABLE"
        assert (
            db.query(ActionLog).filter(ActionLog.action == "PICKUP_COMPLETED").count() == 1
        )
    finally:
        db.close()
    assert not jpg_path.exists()


def test_ghost_locker_auto_cancel_after_90s_without_door_open(client: TestClient):
    """Gui do nhung khong mo cua sau 90s -> CANCELLED, xoa sinh trac hoc, tra tu AVAILABLE."""
    dep = _deposit_dummy(client, EMB_USER_A)
    assert dep.status_code == 200
    session_id = dep.json()["session_id"]
    jpg_path = FACE_STORAGE_DIR / f"{session_id}.jpg"
    assert jpg_path.exists()

    # Chua qua 90s: phien van ACTIVE
    assert client.get("/api/lockers").json()[0]["status"] == "OCCUPIED"

    db = SessionLocal()
    try:
        sess = db.query(LockerSession).filter(LockerSession.id == session_id).first()
        sess.check_in_at = utc_now() - timedelta(seconds=95)
        db.commit()
    finally:
        db.close()

    assert client.get("/api/lockers").json()[0]["status"] == "AVAILABLE"
    db = SessionLocal()
    try:
        sess = db.query(LockerSession).filter(LockerSession.id == session_id).first()
        assert sess.status == "CANCELLED"
        assert sess.face_embedding == []
        assert sess.face_image_path == "PURGED"
        assert sess.biometric_purged_at is not None
    finally:
        db.close()
    assert not jpg_path.exists()

    # Neu cua da mo vat ly thi KHONG bi huy du qua 90s
    dep2 = _deposit_dummy(client, EMB_USER_B)
    assert dep2.status_code == 200
    sid2 = dep2.json()["session_id"]
    mqtt_manager.handle_status_payload(
        dep2.json()["locker_id"], {"door": "OPEN", "lock_state": "UNLOCKED"}
    )
    db = SessionLocal()
    try:
        sess2 = db.query(LockerSession).filter(LockerSession.id == sid2).first()
        sess2.check_in_at = utc_now() - timedelta(seconds=120)
        db.commit()
    finally:
        db.close()
    client.get("/api/lockers")
    db = SessionLocal()
    try:
        assert db.query(LockerSession).filter(LockerSession.id == sid2).first().status == "ACTIVE"
    finally:
        db.close()


class _FakePublishInfo:
    def wait_for_publish(self, timeout=None):
        return None

    def is_published(self) -> bool:
        return True


class _FakeMqttClient:
    """Client MQTT gia lap: kiem tra chu ky HMAC va (tuy chon) tra ACK nhu ESP32."""

    def __init__(self, ack: bool) -> None:
        self.ack = ack
        self.payloads: list[dict] = []

    def publish(self, topic, payload, qos=0):
        data = json.loads(payload)
        self.payloads.append(data)
        if self.ack:
            threading.Timer(
                0.05,
                mqtt_manager.handle_status_payload,
                args=(
                    data["locker_id"],
                    {
                        "locker_id": data["locker_id"],
                        "door": "CLOSED",
                        "lock_state": "UNLOCKED",
                        "ack_command_id": data["command_id"],
                        "ack_status": "OK",
                    },
                ),
            ).start()
        return _FakePublishInfo()


def _with_fake_mqtt(ack: bool):
    fake = _FakeMqttClient(ack)
    saved = (mqtt_manager._client, mqtt_manager._connected.is_set(), mqtt_manager._started)
    mqtt_manager._client = fake
    mqtt_manager._connected.set()
    mqtt_manager._started = True
    return fake, saved


def _restore_mqtt(saved) -> None:
    mqtt_manager._client, was_connected, mqtt_manager._started = saved
    if not was_connected:
        mqtt_manager._connected.clear()


def test_hmac_signature_and_ack_required_timeout_rollback_or_success(client: TestClient):
    """MQTT_REQUIRE_ACK=True: khong co ACK -> 503 + rollback DB; co ack_command_id -> 200. Lenh co HMAC hop le."""
    with (
        patch("backend.app.mqtt_client.MQTT_REQUIRE_ACK", True),
        patch("backend.app.mqtt_client.MQTT_ACK_TIMEOUT_SECONDS", 0.3),
        patch("backend.app.services.locker_service.face.extract_embedding", return_value=EMB_USER_A),
    ):
        fake, saved = _with_fake_mqtt(ack=False)
        try:
            resp = client.post(
                "/api/kiosk/deposit",
                files={"file": ("f.jpg", _make_dummy_jpeg_bytes(), "image/jpeg")},
            )
        finally:
            _restore_mqtt(saved)
        assert resp.status_code == 503
        assert len(fake.payloads) == 1

        db = SessionLocal()
        try:
            assert db.query(LockerSession).count() == 0
            assert db.query(Locker).filter(Locker.id == 1).first().status == "AVAILABLE"
        finally:
            db.close()
        assert not list(FACE_STORAGE_DIR.glob("*.jpg"))

        fake2, saved2 = _with_fake_mqtt(ack=True)
        try:
            resp_ok = client.post(
                "/api/kiosk/deposit",
                files={"file": ("f.jpg", _make_dummy_jpeg_bytes(), "image/jpeg")},
            )
        finally:
            _restore_mqtt(saved2)
        assert resp_ok.status_code == 200, resp_ok.text

    data = fake2.payloads[0]
    assert len(data["command_id"]) == 12
    assert isinstance(data["timestamp"], int)
    expected = sign_command(data["locker_id"], data["command"], data["command_id"], data["timestamp"])
    assert data["hmac"] == expected
    assert sign_command(data["locker_id"], "CLOSE", data["command_id"], data["timestamp"]) != expected


def test_rate_limit_429_and_kiosk_key_401(client: TestClient):
    """Rate limit theo IP tra 429; khi KIOSK_API_KEY duoc cau hinh, header sai/thieu tra 401."""
    body = {"locker_id": 1, "note": "Kiem thu rate limit"}

    with patch.object(kiosk_router.rate_limiter, "limit", 3):
        kiosk_router.rate_limiter.reset()
        codes = [client.post("/api/kiosk/call-staff", json=body).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    kiosk_router.rate_limiter.reset()

    with patch("backend.app.routers.kiosk.KIOSK_API_KEY", "secret-key-test"):
        assert client.post("/api/kiosk/call-staff", json=body).status_code == 401
        assert (
            client.post(
                "/api/kiosk/call-staff", json=body, headers={"X-Kiosk-Key": "wrong"}
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/kiosk/call-staff", json=body, headers={"X-Kiosk-Key": "secret-key-test"}
            ).status_code
            == 200
        )


def test_clahe_recognizes_dimmed_low_contrast_face():
    """CLAHE giup nhan dien thanh cong anh khuon mat bi giam sang/tuong phan."""
    original = _load_sample_bytes("person_a_1.jpg")
    img = cv2.imdecode(np.frombuffer(original, np.uint8), cv2.IMREAD_COLOR)
    assert img is not None

    dimmed = cv2.convertScaleAbs(img, alpha=0.45, beta=8)
    lab_before = cv2.cvtColor(dimmed, cv2.COLOR_BGR2LAB)[:, :, 0]
    assert float(lab_before.mean()) < 110.0 or float(lab_before.std()) < 42.0

    enhanced = apply_clahe_lighting(dimmed)
    lab_after = cv2.cvtColor(enhanced, cv2.COLOR_BGR2LAB)[:, :, 0]
    assert float(lab_after.std()) > float(lab_before.std())
    assert not np.array_equal(enhanced, dimmed)

    ok, buf = cv2.imencode(".jpg", dimmed)
    assert ok
    emb_ref = extract_embedding(original)
    emb_dim = extract_embedding(buf.tobytes())
    assert len(emb_dim) == 128
    assert abs(float(np.linalg.norm(emb_dim)) - 1.0) < 1e-3
    assert cosine_distance(emb_ref, emb_dim) <= 0.45

    # Xoa anh an toan voi gia tri dac biet
    remove_face_image("PURGED")
    remove_face_image(None)
    remove_face_image("")

    # CODE-07: check_image_quality la ten ham chuan, checkLiveness la alias tuong thich
    assert check_image_quality(img) is True
    assert face_service.checkImageQuality(img) is True


def test_pending_pickup_timeout_without_door_open_reverts_to_active(client: TestClient):
    """CODE-01: Het 60s PENDING_PICKUP ma cua chua tung mo -> hoan ve ACTIVE, khong xoa sinh trac hoc."""
    img_a1 = _load_sample_bytes("person_a_1.jpg")
    img_a2 = _load_sample_bytes("person_a_2.jpg")

    with patch("backend.app.services.locker_service.mqtt_manager.publish_command", return_value=True):
        dep = client.post("/api/kiosk/deposit", files={"file": ("a1.jpg", img_a1, "image/jpeg")})
    assert dep.status_code == 200
    session_id = dep.json()["session_id"]
    jpg_path = FACE_STORAGE_DIR / f"{session_id}.jpg"
    assert jpg_path.exists()

    # Khach da mo va dong cua khi gui do (> 90s truoc)
    mqtt_manager.handle_status_payload(1, {"locker_id": 1, "door": "OPEN", "lock_state": "UNLOCKED"})
    mqtt_manager.handle_status_payload(1, {"locker_id": 1, "door": "CLOSED", "lock_state": "LOCKED"})

    with patch("backend.app.services.locker_service.mqtt_manager.publish_command", return_value=True):
        ret = client.post("/api/kiosk/retrieve", files={"file": ("a2.jpg", img_a2, "image/jpeg")})
    assert ret.status_code == 200
    assert ret.json()["pickup_status"] == "PENDING_PICKUP"

    # Gia lap qua 60s nhan do (va > 90s tu check_in) khi cua CHUA mo lai
    db = SessionLocal()
    try:
        sess = db.query(LockerSession).filter(LockerSession.id == session_id).first()
        sess.check_in_at = utc_now() - timedelta(seconds=120)
        sess.pickup_expires_at = utc_now() - timedelta(seconds=5)
        db.commit()
    finally:
        db.close()

    lockers = client.get("/api/lockers").json()
    assert lockers[0]["status"] == "OCCUPIED"
    assert lockers[0]["active_session"]["status"] == "ACTIVE"
    assert lockers[0]["active_session"]["pickup_expires_at"] is None
    assert jpg_path.exists()

    # Khach van co the quet lai khuon mat de lay do thanh cong
    with patch("backend.app.services.locker_service.mqtt_manager.publish_command", return_value=True):
        ret_retry = client.post("/api/kiosk/retrieve", files={"file": ("a2.jpg", img_a2, "image/jpeg")})
    assert ret_retry.status_code == 200
    assert ret_retry.json()["session_id"] == session_id


def test_background_housekeeping_tick_runs_cleanup_and_offline_sweep(client: TestClient):
    """CODE-03: Background housekeeping tick tu dong thu hoi tu ma va quet offline."""
    dep = _deposit_dummy(client, EMB_USER_A)
    assert dep.status_code == 200
    session_id = dep.json()["session_id"]

    db = SessionLocal()
    try:
        sess = db.query(LockerSession).filter(LockerSession.id == session_id).first()
        sess.check_in_at = utc_now() - timedelta(seconds=95)
        lk2 = db.query(Locker).filter(Locker.id == 2).first()
        lk2.last_seen_at = utc_now() - timedelta(seconds=45)
        db.commit()
    finally:
        db.close()

    with patch("backend.app.mqtt_client.mqtt_manager._boot_monotonic", 0.0):
        run_housekeeping_tick()

    db = SessionLocal()
    try:
        sess = db.query(LockerSession).filter(LockerSession.id == session_id).first()
        lk1 = db.query(Locker).filter(Locker.id == 1).first()
        lk2 = db.query(Locker).filter(Locker.id == 2).first()
        assert sess.status == "CANCELLED"
        assert lk1.status == "AVAILABLE"
        assert lk2.online is False
    finally:
        db.close()


def test_status_hmac_verification_and_two_locker_lwt(client: TestClient):
    """CODE-05: Kiem tra xac thuc HMAC status tu ESP32 va LWT dong bo offline ca 2 ngan tu."""
    with patch("backend.app.mqtt_client.MQTT_VERIFY_STATUS_HMAC", True):
        # 1. Thieu / sai HMAC phai bi tu choi
        mqtt_manager.handle_status_payload(
            1,
            {"locker_id": 1, "door": "OPEN", "lock_state": "LOCKED", "alert": "NONE"},
        )
        assert client.get("/api/lockers").json()[0]["door_state"] == "CLOSED"

        # 2. Dung HMAC duoc chap nhan
        ts = 1700000100
        uptime = 12345
        sig = sign_status(1, "OPEN", "LOCKED", "NONE", "", ts, uptime)
        mqtt_manager.handle_status_payload(
            1,
            {
                "locker_id": 1,
                "online": True,
                "door": "OPEN",
                "door_state": "OPEN",
                "lock_state": "LOCKED",
                "alert": "NONE",
                "timestamp": ts,
                "uptime_ms": uptime,
                "hmac": sig,
            },
        )
        assert client.get("/api/lockers").json()[0]["door_state"] == "OPEN"

        # 3. LWT 2 ngan tu voi HMAC hop le danh dau ca 2 tu offline
        lwt_sig = sign_lwt([1, 2], ts, uptime)
        mqtt_manager.handle_status_payload(
            1,
            {
                "locker_ids": [1, 2],
                "online": False,
                "timestamp": ts,
                "uptime_ms": uptime,
                "hmac": lwt_sig,
            },
        )
        lockers = client.get("/api/lockers").json()
        assert lockers[0]["online"] is False
        assert lockers[1]["online"] is False

"""Benchmark hop nhat: do tre he thong (n=100) va danh gia Open-Set Face Verification tren LFW.

Chay: python backend/tests/benchmark_openset_iot.py
Dau ra: docs/charts/benchmark_unified_results.json va cac bieu do PNG trong docs/charts/.

Mot lan chay duy nhat. Moi so lieu duoc do truc tiep trong lan chay nay (khong suy dien).
Script dung CSDL SQLite va thu muc anh tam rieng de khong cham vao du lieu that.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import random
import shutil
import statistics
import sys
import tempfile
import threading
import time
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_TMP_DIR = Path(tempfile.mkdtemp(prefix="smartlocker_bench_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(_TMP_DIR / 'bench.db').as_posix()}"
os.environ["FACE_STORAGE_DIR"] = str(_TMP_DIR / "faces")
os.environ["MQTT_REQUIRE_ACK"] = "False"

import cv2  # noqa: E402
import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import paho.mqtt.client as mqtt  # noqa: E402
from paho.mqtt.enums import CallbackAPIVersion  # noqa: E402
from sklearn.metrics import auc, roc_curve  # noqa: E402

from backend.app import face  # noqa: E402
from backend.app.config import (  # noqa: E402
    FACE_DISTANCE_THRESHOLD,
    KIOSK_API_KEY,
    MQTT_BROKER_HOST,
    MQTT_BROKER_PORT,
    MQTT_PASSWORD,
    MQTT_TLS_CA_CERTS,
    MQTT_TOPIC_PREFIX,
    MQTT_USE_TLS,
    MQTT_USERNAME,
)
from backend.app.db import SessionLocal, init_db  # noqa: E402
from backend.app.main import app  # noqa: E402
from backend.app.models import LockerSession  # noqa: E402
from backend.app.mqtt_client import (  # noqa: E402
    MQTTManager,
    mqtt_manager,
    sign_command,
    sign_status,
)
from backend.app.routers import kiosk as kiosk_router  # noqa: E402
from backend.seed import seed_defaults  # noqa: E402

CHART_DIR = PROJECT_ROOT / "docs" / "charts"
RESULT_JSON = CHART_DIR / "benchmark_unified_results.json"
SAMPLES_DIR = PROJECT_ROOT / "backend" / "tests" / "samples"
LFW_DIR = Path.home() / "scikit_learn_data" / "lfw_home" / "lfw_funneled"

N_LATENCY = 100
N_WARMUP = 3
SEED = 20260604
N_CAL_IDENTITIES = 100
N_TEST_IDENTITIES = 100
IMAGES_PER_IDENTITY = 3
MAX_IMPOSTOR_PAIRS = 4000
GALLERY_SIZE = 10
N_1N_TRIALS = 500
DIM_ALPHA = 0.45
DIM_BETA = 8


# ---------------------------------------------------------------- thong ke
def describe(values_ms: list[float]) -> dict:
    arr = np.asarray(values_ms, dtype=np.float64)
    return {
        "n": int(arr.size),
        "min_ms": round(float(arr.min()), 3),
        "mean_ms": round(float(arr.mean()), 3),
        "std_ms": round(float(arr.std(ddof=1)) if arr.size > 1 else 0.0, 3),
        "p50_ms": round(float(np.percentile(arr, 50)), 3),
        "p95_ms": round(float(np.percentile(arr, 95)), 3),
        "p99_ms": round(float(np.percentile(arr, 99)), 3),
        "max_ms": round(float(arr.max()), 3),
    }


# ---------------------------------------------------------------- do tre
class _LoopbackInfo:
    def wait_for_publish(self, timeout=None):
        return None

    def is_published(self) -> bool:
        return True


class _LoopbackClient:
    """Client MQTT trong tien trinh: ACK duoc ky HMAC va tra ve ngay (khong qua mang)."""

    def publish(self, topic, payload, qos=0):
        data = json.loads(payload)
        ts = int(time.time())
        uptime_ms = 1000
        ack = {
            "locker_id": data["locker_id"],
            "door": "CLOSED",
            "door_state": "CLOSED",
            "lock_state": "UNLOCKED",
            "alert": "NONE",
            "ack_command_id": data["command_id"],
            "ack_status": "OK",
            "timestamp": ts,
            "uptime_ms": uptime_ms,
            "hmac": sign_status(
                data["locker_id"],
                "CLOSED",
                "UNLOCKED",
                "NONE",
                data["command_id"],
                ts,
                uptime_ms,
            ),
        }
        threading.Thread(
            target=mqtt_manager.handle_status_payload,
            args=(data["locker_id"], ack),
            daemon=True,
        ).start()
        return _LoopbackInfo()


def _complete_pickup(locker_id: int) -> None:
    mqtt_manager.handle_status_payload(
        locker_id, {"locker_id": locker_id, "door": "OPEN"}, verify_hmac=False
    )
    mqtt_manager.handle_status_payload(
        locker_id, {"locker_id": locker_id, "door": "CLOSED"}, verify_hmac=False
    )


def _measure_broker_rtt_ack(n_runs: int = N_LATENCY, n_warmup: int = N_WARMUP) -> list[float] | None:
    """Do RTT thuc te qua MQTT Broker (publish command co HMAC -> gia lap ESP32 tra ACK co HMAC)."""
    bench_prefix = f"{MQTT_TOPIC_PREFIX}_bench_{os.getpid()}_{int(time.time())}"
    cmd_topic = f"{bench_prefix}/locker/1/command"
    status_topic = f"{bench_prefix}/locker/1/status"

    sim_ready = threading.Event()
    sim_client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id=f"smartlocker-bench-esp-{os.getpid()}-{int(time.time())}",
    )
    if MQTT_USERNAME:
        sim_client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD or None)
    if MQTT_USE_TLS:
        sim_client.tls_set(ca_certs=MQTT_TLS_CA_CERTS or None)

    def _sim_on_connect(client, userdata, flags, reason_code, properties=None):
        if reason_code == 0:
            client.subscribe(cmd_topic, qos=1)
            sim_ready.set()

    def _sim_on_message(client, userdata, msg):
        try:
            data = json.loads(msg.payload.decode("utf-8"))
        except Exception:
            return
        lid = int(data.get("locker_id", 1))
        cmd = str(data.get("command") or data.get("action") or "")
        cmd_id = str(data.get("command_id") or "")
        ts_cmd = int(data.get("timestamp") or 0)
        if data.get("hmac") != sign_command(lid, cmd, cmd_id, ts_cmd):
            return
        ts_now = int(time.time())
        uptime_ms = 5000
        ack = {
            "locker_id": lid,
            "online": True,
            "door": "CLOSED",
            "door_state": "CLOSED",
            "lock_state": "UNLOCKED",
            "alert": "NONE",
            "ack_command_id": cmd_id,
            "ack_status": "OK",
            "timestamp": ts_now,
            "uptime_ms": uptime_ms,
            "hmac": sign_status(lid, "CLOSED", "UNLOCKED", "NONE", cmd_id, ts_now, uptime_ms),
        }
        client.publish(status_topic, json.dumps(ack), qos=1)

    sim_client.on_connect = _sim_on_connect
    sim_client.on_message = _sim_on_message

    mgr = MQTTManager()
    rtt_ms: list[float] = []
    with patch("backend.app.mqtt_client.MQTT_TOPIC_PREFIX", bench_prefix):
        try:
            sim_client.connect_async(MQTT_BROKER_HOST, MQTT_BROKER_PORT, keepalive=60)
            sim_client.loop_start()
            mgr.start()
            if not sim_ready.wait(timeout=6.0) or not mgr._connected.wait(timeout=6.0):
                print("[WARN] Khong the ket noi MQTT Broker de do RTT thuc te; bo qua phep do nay.")
                return None
            time.sleep(0.3)
            for i in range(n_warmup + n_runs):
                t0 = time.perf_counter()
                ok = mgr.publish_command(
                    1, "OPEN", "BENCHMARK_BROKER", None, "STAFF", wait_ack=True
                )
                elapsed = (time.perf_counter() - t0) * 1000.0
                if not ok:
                    raise RuntimeError("MQTT Broker RTT khong nhan duoc ACK")
                if i >= n_warmup:
                    rtt_ms.append(elapsed)
            return rtt_ms
        except Exception as exc:
            print(f"[WARN] Loi khi do RTT qua MQTT Broker ({MQTT_BROKER_HOST}:{MQTT_BROKER_PORT}): {exc}")
            return None
        finally:
            mgr.stop()
            try:
                sim_client.loop_stop()
                sim_client.disconnect()
            except Exception:
                pass


def measure_latency() -> dict:
    from fastapi.testclient import TestClient

    img_a1 = (SAMPLES_DIR / "person_a_1.jpg").read_bytes()
    img_a2 = (SAMPLES_DIR / "person_a_2.jpg").read_bytes()
    results: dict[str, list[float]] = {}
    kiosk_headers = {"X-Kiosk-Key": KIOSK_API_KEY} if KIOSK_API_KEY else {}

    # 1. AI YuNet + SFace + CLAHE
    for _ in range(N_WARMUP):
        face.extract_embedding(img_a1)
    ai_ms = []
    for _ in range(N_LATENCY):
        t0 = time.perf_counter()
        face.extract_embedding(img_a1)
        ai_ms.append((time.perf_counter() - t0) * 1000.0)
    results["ai_yunet_sface_clahe"] = ai_ms

    init_db()
    seed_defaults()
    kiosk_router.rate_limiter.limit = 10**9

    dep_ms, ret_ms, list_ms = [], [], []
    with patch.object(mqtt_manager, "start", lambda: None):
        with TestClient(app) as client:
            with patch(
                "backend.app.services.locker_service.mqtt_manager.publish_command",
                return_value=True,
            ):
                for i in range(N_WARMUP + N_LATENCY):
                    t0 = time.perf_counter()
                    r_dep = client.post(
                        "/api/kiosk/deposit",
                        files={"file": ("a1.jpg", img_a1, "image/jpeg")},
                        headers=kiosk_headers,
                    )
                    t_dep = (time.perf_counter() - t0) * 1000.0
                    if r_dep.status_code != 200:
                        raise RuntimeError(f"deposit that bai: {r_dep.status_code} {r_dep.text}")
                    locker_id = r_dep.json()["locker_id"]

                    t0 = time.perf_counter()
                    r_ret = client.post(
                        "/api/kiosk/retrieve",
                        files={"file": ("a2.jpg", img_a2, "image/jpeg")},
                        headers=kiosk_headers,
                    )
                    t_ret = (time.perf_counter() - t0) * 1000.0
                    if r_ret.status_code != 200:
                        raise RuntimeError(f"retrieve that bai: {r_ret.status_code} {r_ret.text}")
                    _complete_pickup(locker_id)
                    if i >= N_WARMUP:
                        dep_ms.append(t_dep)
                        ret_ms.append(t_ret)

                for i in range(N_WARMUP + N_LATENCY):
                    t0 = time.perf_counter()
                    r_list = client.get("/api/lockers")
                    t_list = (time.perf_counter() - t0) * 1000.0
                    if r_list.status_code != 200:
                        raise RuntimeError(f"GET /api/lockers that bai: {r_list.status_code}")
                    if i >= N_WARMUP:
                        list_ms.append(t_list)

    results["post_kiosk_deposit"] = dep_ms
    results["post_kiosk_retrieve"] = ret_ms
    results["get_lockers"] = list_ms

    # 5. MQTT Publish + ACK loopback (ky HMAC + cho Event ACK, khong qua mang)
    ack_ms = []
    saved = (mqtt_manager._client, mqtt_manager._connected.is_set(), mqtt_manager._started)
    mqtt_manager._client = _LoopbackClient()
    mqtt_manager._connected.set()
    mqtt_manager._started = True
    try:
        for i in range(N_WARMUP + N_LATENCY):
            t0 = time.perf_counter()
            ok = mqtt_manager.publish_command(1, "OPEN", "BENCHMARK", None, "STAFF", wait_ack=True)
            elapsed = (time.perf_counter() - t0) * 1000.0
            if not ok:
                raise RuntimeError("MQTT loopback khong nhan duoc ACK")
            if i >= N_WARMUP:
                ack_ms.append(elapsed)
    finally:
        mqtt_manager._client, was_connected, mqtt_manager._started = saved
        if not was_connected:
            mqtt_manager._connected.clear()
    results["mqtt_publish_ack_loopback"] = ack_ms

    # 6. MQTT Broker RTT + ACK thuc te qua mang
    broker_rtt = _measure_broker_rtt_ack()
    if broker_rtt:
        results["mqtt_broker_rtt_ack"] = broker_rtt

    return {name: describe(vals) for name, vals in results.items()}, results


# ---------------------------------------------------------------- open-set
def list_lfw_identities() -> list[tuple[str, list[Path]]]:
    if not LFW_DIR.exists():
        raise RuntimeError(f"Khong tim thay LFW trong cache: {LFW_DIR}")
    identities = []
    for person_dir in sorted(p for p in LFW_DIR.iterdir() if p.is_dir()):
        images = sorted(person_dir.glob("*.jpg"))
        if len(images) >= IMAGES_PER_IDENTITY:
            identities.append((person_dir.name, images[:IMAGES_PER_IDENTITY]))
    return identities


def embed_bytes(data: bytes, use_clahe: bool = True):
    """Tra ve embedding 128-D hoac None neu pipeline tu choi anh."""
    original = face.apply_clahe_lighting
    try:
        if not use_clahe:
            face.apply_clahe_lighting = lambda img: img
        return face.extract_embedding(data)
    except face.FaceProcessingError:
        return None
    finally:
        face.apply_clahe_lighting = original


def dim_image_bytes(path: Path) -> bytes:
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    dimmed = cv2.convertScaleAbs(img, alpha=DIM_ALPHA, beta=DIM_BETA)
    ok, buf = cv2.imencode(".jpg", dimmed)
    assert ok
    return buf.tobytes()


def build_embeddings(group, transform=None, use_clahe=True):
    """group: list[(name, [paths])] -> dict name -> list[embedding]; kem so anh bi tu choi."""
    out: dict[str, list[list[float]]] = {}
    rejected = 0
    total = 0
    for name, paths in group:
        embs = []
        for path in paths:
            total += 1
            data = transform(path) if transform else path.read_bytes()
            emb = embed_bytes(data, use_clahe=use_clahe)
            if emb is None:
                rejected += 1
            else:
                embs.append(emb)
        if embs:
            out[name] = embs
    return out, {"images_total": total, "images_rejected": rejected}


def cosine_dist_matrix(embs: dict[str, list[list[float]]], rng: random.Random):
    genuine, impostor = [], []
    names = [n for n, e in embs.items()]
    for name in names:
        e = embs[name]
        for i in range(len(e)):
            for j in range(i + 1, len(e)):
                genuine.append(face.cosine_distance(e[i], e[j]))
    attempts = 0
    while len(impostor) < MAX_IMPOSTOR_PAIRS and attempts < MAX_IMPOSTOR_PAIRS * 20:
        attempts += 1
        n1, n2 = rng.sample(names, 2)
        a = rng.choice(embs[n1])
        b = rng.choice(embs[n2])
        impostor.append(face.cosine_distance(a, b))
    return np.asarray(genuine), np.asarray(impostor)


def far_frr_curve(genuine: np.ndarray, impostor: np.ndarray, grid: np.ndarray):
    far = np.array([(impostor <= t).mean() for t in grid])
    frr = np.array([(genuine > t).mean() for t in grid])
    return far, frr


def eer_from_curve(grid, far, frr):
    idx = int(np.argmin(np.abs(far - frr)))
    return float((far[idx] + frr[idx]) / 2.0), float(grid[idx])


def threshold_at_far(grid, far, target):
    ok = np.where(far <= target)[0]
    return float(grid[ok[-1]]) if ok.size else float(grid[0])


def metrics_at(genuine, impostor, thr):
    return {
        "threshold": round(float(thr), 4),
        "TAR": round(float((genuine <= thr).mean()), 4),
        "FAR": round(float((impostor <= thr).mean()), 4),
        "FRR": round(float((genuine > thr).mean()), 4),
    }


def verification_report(genuine, impostor, cal_thr_eer, cal_thr_far1):
    scores = np.concatenate([1.0 - genuine, 1.0 - impostor])
    labels = np.concatenate([np.ones_like(genuine), np.zeros_like(impostor)])
    fpr, tpr, _ = roc_curve(labels, scores)
    grid = np.linspace(0.0, 1.5, 1501)
    far, frr = far_frr_curve(genuine, impostor, grid)
    eer, eer_thr = eer_from_curve(grid, far, frr)
    tar_at_far1_self = float(np.interp(0.01, fpr, tpr))
    return {
        "genuine_pairs": int(genuine.size),
        "impostor_pairs": int(impostor.size),
        "auc": round(float(auc(fpr, tpr)), 4),
        "eer": round(eer, 4),
        "eer_threshold": round(eer_thr, 4),
        "tar_at_far_1pct_oracle": round(tar_at_far1_self, 4),
        "at_calibrated_eer_threshold": metrics_at(genuine, impostor, cal_thr_eer),
        "at_calibrated_far1_threshold": metrics_at(genuine, impostor, cal_thr_far1),
        "at_operational_threshold": metrics_at(genuine, impostor, FACE_DISTANCE_THRESHOLD),
    }, (fpr, tpr, grid, far, frr)


def simulate_1n(test_embs, threshold, rng: random.Random):
    """Mo phong tu do vang lai: gallery = GALLERY_SIZE nguoi dang gui do; probe la khach co mat hoac khong."""
    names = [n for n, e in test_embs.items() if len(e) >= 2]
    genuine_ok = genuine_wrong = genuine_reject = 0
    impostor_accept = 0
    for _ in range(N_1N_TRIALS):
        gallery_names = rng.sample(names, GALLERY_SIZE)
        gallery = [(i, test_embs[n][0]) for i, n in enumerate(gallery_names)]
        # Probe hop le: nguoi trong gallery, anh khac
        target_idx = rng.randrange(GALLERY_SIZE)
        probe = rng.choice(test_embs[gallery_names[target_idx]][1:])
        matched, _ = face.find_best_match(probe, gallery, threshold)
        if matched is None:
            genuine_reject += 1
        elif matched == target_idx:
            genuine_ok += 1
        else:
            genuine_wrong += 1
        # Probe la khach la: khong thuoc gallery
        outsiders = [n for n in names if n not in gallery_names]
        outsider = rng.choice(outsiders)
        probe_o = rng.choice(test_embs[outsider])
        matched_o, _ = face.find_best_match(probe_o, gallery, threshold)
        if matched_o is not None:
            impostor_accept += 1
    return {
        "gallery_size": GALLERY_SIZE,
        "trials_per_class": N_1N_TRIALS,
        "threshold": round(float(threshold), 4),
        "genuine_rank1_correct_rate": round(genuine_ok / N_1N_TRIALS, 4),
        "genuine_false_reject_rate": round(genuine_reject / N_1N_TRIALS, 4),
        "genuine_wrong_person_rate": round(genuine_wrong / N_1N_TRIALS, 4),
        "impostor_false_accept_rate": round(impostor_accept / N_1N_TRIALS, 4),
    }


def evaluate_open_set(latency_ok: bool = True) -> tuple[dict, dict]:
    rng = random.Random(SEED)
    identities = list_lfw_identities()
    rng.shuffle(identities)
    need = N_CAL_IDENTITIES + N_TEST_IDENTITIES
    if len(identities) < need:
        raise RuntimeError(f"LFW cache chi co {len(identities)} danh tinh du anh, can {need}")
    cal_group = identities[:N_CAL_IDENTITIES]
    test_group = identities[N_CAL_IDENTITIES:need]
    assert not ({n for n, _ in cal_group} & {n for n, _ in test_group})

    cal_embs, cal_stats = build_embeddings(cal_group)
    test_embs, test_stats = build_embeddings(test_group)

    cal_gen, cal_imp = cosine_dist_matrix(cal_embs, rng)
    test_gen, test_imp = cosine_dist_matrix(test_embs, rng)

    grid = np.linspace(0.0, 1.5, 1501)
    cal_far, cal_frr = far_frr_curve(cal_gen, cal_imp, grid)
    cal_eer, cal_eer_thr = eer_from_curve(grid, cal_far, cal_frr)
    cal_far1_thr = threshold_at_far(grid, cal_far, 0.01)

    test_report, curves = verification_report(test_gen, test_imp, cal_eer_thr, cal_far1_thr)
    cal_report = {
        "genuine_pairs": int(cal_gen.size),
        "impostor_pairs": int(cal_imp.size),
        "eer": round(cal_eer, 4),
        "eer_threshold": round(cal_eer_thr, 4),
        "far1_threshold": round(cal_far1_thr, 4),
    }

    one_n = {
        "at_calibrated_eer_threshold": simulate_1n(test_embs, cal_eer_thr, random.Random(SEED + 1)),
        "at_calibrated_far1_threshold": simulate_1n(test_embs, cal_far1_thr, random.Random(SEED + 1)),
        "at_operational_threshold": simulate_1n(
            test_embs, FACE_DISTANCE_THRESHOLD, random.Random(SEED + 1)
        ),
    }

    # CLAHE truoc/sau tren tap anh thieu sang (cung danh tinh kiem thu mu, cung nguong da hieu chuan)
    dim_group = test_group
    clahe_rows = {}
    dim_curves = {}
    for label, use_clahe in (("without_clahe", False), ("with_clahe", True)):
        dim_embs, dim_stats = build_embeddings(
            dim_group, transform=dim_image_bytes, use_clahe=use_clahe
        )
        g, i = cosine_dist_matrix(dim_embs, random.Random(SEED + 2))
        rep, _c = verification_report(g, i, cal_eer_thr, cal_far1_thr)
        rep["images_total"] = dim_stats["images_total"]
        rep["images_rejected"] = dim_stats["images_rejected"]
        clahe_rows[label] = rep
        dim_curves[label] = _c

    open_set = {
        "dataset": "LFW funneled (cache scikit-learn)",
        "seed": SEED,
        "identities": {
            "calibration": len(cal_embs),
            "blind_test": len(test_embs),
            "overlap": 0,
        },
        "embedding_extraction": {"calibration": cal_stats, "blind_test": test_stats},
        "calibration": cal_report,
        "blind_test_1to1": test_report,
        "blind_test_1toN_locker_simulation": one_n,
        "dim_condition": {"alpha": DIM_ALPHA, "beta": DIM_BETA},
        "clahe_comparison_dim_images": clahe_rows,
    }
    return open_set, {"test": curves, "dim": dim_curves, "cal_thr": cal_eer_thr}


# ---------------------------------------------------------------- bieu do
def plot_latency(raw: dict[str, list[float]]) -> None:
    names = list(raw.keys())
    fig, ax = plt.subplots(figsize=(10, 5))
    ax.boxplot([raw[n] for n in names], tick_labels=names, showfliers=True)
    ax.set_ylabel("Latency (ms)")
    ax.set_title(f"System latency distribution (n={N_LATENCY} per measurement)")
    ax.set_yscale("log")
    plt.setp(ax.get_xticklabels(), rotation=20, ha="right")
    fig.tight_layout()
    fig.savefig(CHART_DIR / "benchmark_latency_boxplot.png", dpi=150)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(10, 5))
    means = [float(np.mean(raw[n])) for n in names]
    p95 = [float(np.percentile(raw[n], 95)) for n in names]
    x = np.arange(len(names))
    ax.bar(x - 0.2, means, 0.4, label="Mean")
    ax.bar(x + 0.2, p95, 0.4, label="P95")
    ax.set_xticks(x)
    ax.set_xticklabels(names, rotation=20, ha="right")
    ax.set_ylabel("Latency (ms)")
    ax.set_yscale("log")
    ax.set_title("Mean and P95 latency")
    ax.legend()
    fig.tight_layout()
    fig.savefig(CHART_DIR / "benchmark_latency_mean_p95.png", dpi=150)
    plt.close(fig)


def plot_open_set(curves: dict, open_set: dict) -> None:
    fpr, tpr, grid, far, frr = curves["test"]
    rep = open_set["blind_test_1to1"]

    fig, ax = plt.subplots(figsize=(6, 6))
    ax.plot(fpr, tpr, label=f"ROC (AUC={rep['auc']:.4f})")
    ax.plot([0, 1], [0, 1], "k--", linewidth=0.8)
    ax.set_xlabel("False Accept Rate")
    ax.set_ylabel("True Accept Rate")
    ax.set_title("Open-set 1:1 verification ROC (blind test identities)")
    ax.legend(loc="lower right")
    fig.tight_layout()
    fig.savefig(CHART_DIR / "benchmark_roc_curve.png", dpi=150)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(6, 6))
    eps = 1e-4
    ax.plot(np.clip(far, eps, 1), np.clip(frr, eps, 1))
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("False Accept Rate")
    ax.set_ylabel("False Reject Rate")
    ax.set_title("DET curve (blind test identities)")
    fig.tight_layout()
    fig.savefig(CHART_DIR / "benchmark_det_curve.png", dpi=150)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(8, 5))
    ax.plot(grid, far, label="FAR")
    ax.plot(grid, frr, label="FRR")
    ax.axvline(rep["eer_threshold"], color="gray", linestyle=":", label=f"EER thr={rep['eer_threshold']:.3f}")
    ax.axvline(FACE_DISTANCE_THRESHOLD, color="red", linestyle="--", label=f"Operational thr={FACE_DISTANCE_THRESHOLD}")
    ax.set_xlim(0, 1.2)
    ax.set_xlabel("Cosine distance threshold")
    ax.set_ylabel("Rate")
    ax.set_title(f"FAR / FRR vs threshold (EER={rep['eer']:.4f})")
    ax.legend()
    fig.tight_layout()
    fig.savefig(CHART_DIR / "benchmark_far_frr_threshold.png", dpi=150)
    plt.close(fig)

    rows = open_set["clahe_comparison_dim_images"]
    labels = ["without_clahe", "with_clahe"]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.5))
    axes[0].bar(labels, [rows[k]["eer"] for k in labels], color=["#c0504d", "#4f81bd"])
    axes[0].set_title("EER on dimmed images (lower is better)")
    axes[0].set_ylabel("EER")
    axes[1].bar(
        labels,
        [rows[k]["at_calibrated_eer_threshold"]["TAR"] for k in labels],
        color=["#c0504d", "#4f81bd"],
    )
    axes[1].set_title("TAR at calibrated EER threshold")
    axes[1].set_ylabel("TAR")
    fig.tight_layout()
    fig.savefig(CHART_DIR / "benchmark_clahe_comparison.png", dpi=150)
    plt.close(fig)


# ---------------------------------------------------------------- main
def main() -> int:
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    started = time.time()

    print("[INFO] Do do tre he thong (n=100 moi phep do)...")
    latency_stats, latency_raw = measure_latency()
    for name, st in latency_stats.items():
        print(f"[LATENCY] {name}: mean={st['mean_ms']} ms p95={st['p95_ms']} ms max={st['max_ms']} ms")

    print("[INFO] Danh gia Open-Set Verification tren LFW...")
    open_set, curves = evaluate_open_set()
    rep = open_set["blind_test_1to1"]
    print(
        f"[OPENSET] AUC={rep['auc']} EER={rep['eer']} "
        f"TAR@FAR1%(oracle)={rep['tar_at_far_1pct_oracle']}"
    )

    plot_latency(latency_raw)
    plot_open_set(curves, open_set)

    result = {
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "sample_size_latency": N_LATENCY,
        "warmup_runs_excluded": N_WARMUP,
        "std_definition": "sample standard deviation (ddof=1)",
        "notes": [
            "Latency of kiosk endpoints is measured end-to-end through FastAPI TestClient with the real YuNet+SFace+CLAHE pipeline and a SQLite temp DB; MQTT publish is mocked there.",
            "MQTT Publish + ACK Loopback is an in-process loopback (HMAC signing + ACK Event wait), not a network round trip to a broker.",
            f"MQTT Broker RTT + ACK is measured over the live broker ({MQTT_BROKER_HOST}:{MQTT_BROKER_PORT}) with HMAC-signed command and HMAC-signed ESP32 simulator ACK.",
        ],
        "latency_ms": latency_stats,
        "open_set_verification": open_set,
        "operational_distance_threshold": FACE_DISTANCE_THRESHOLD,
        "runtime_seconds": round(time.time() - started, 1),
    }
    RESULT_JSON.write_text(json.dumps(result, indent=2, ensure_ascii=True), encoding="utf-8")
    print(f"[OK] Da ghi {RESULT_JSON}")
    return 0


if __name__ == "__main__":
    exit_code = 1
    try:
        exit_code = main()
    finally:
        try:
            from backend.app.db import engine

            engine.dispose()
        except Exception:
            pass
        shutil.rmtree(_TMP_DIR, ignore_errors=True)
    sys.exit(exit_code)

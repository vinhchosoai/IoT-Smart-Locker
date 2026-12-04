# IoT Smart Locker System with Face Recognition

An end-to-end Smart Locker system integrating Open-Set facial biometric verification, a FastAPI + MySQL/SQLite backend, Streamlit web interfaces (Customer Kiosk and Admin/Staff Dashboard), and 2-channel ESP32 IoT firmware with Wokwi simulation.

**Repository:** https://github.com/vinhchosoai/IoT-Smart-Locker

---

## 1. Key Features & Architecture

- **Backend Server (FastAPI + MySQL 8.0 / SQLite WAL + OpenCV + paho-mqtt):**
  - **AI Face Pipeline:** Uses **OpenCV YuNet** (or optional **YOLOv5-face ONNX**) for face detection, `check_image_quality` (brightness and Laplacian blur checks), conditional **CLAHE** lighting normalization, and **OpenCV SFace** for 128-dimensional L2-normalized embeddings matched via **Cosine Distance** (`<= 0.45`).
  - **1 ESP32 = 2 Lockers Model:** A single ESP32 controls 2 independent locker channels (`channels[2]`): Locker #1 (`Relay GPIO 26`, `Reed GPIO 32`) and Locker #2 (`Relay GPIO 27`, `Reed GPIO 33`), communicating over MQTT (`iot_smartlocker_2026/locker/{id}/command` and `.../status`) with 10-second heartbeats, bidirectional `HMAC-SHA256` signatures, `ACK` verification (`MQTT_REQUIRE_ACK`), and 2-locker `LWT`.
  - **Two-Phase Pickup & Transaction Safety:** `RLock` + row-level locking (`SELECT ... FOR UPDATE`) on `AVAILABLE` and `online = 1` lockers, duplicate active-session prevention (`HTTP 409`), `503` on out-of-locker or MQTT/ACK failure, 2-phase pickup (`ACTIVE -> PENDING_PICKUP -> COMPLETED` on physical `OPEN -> CLOSED`, or revert to `ACTIVE` on 60s timeout without opening), ghost-deposit auto-cancel (`90s`), and immediate biometric purge on completion.
  - **Security & RBAC:** JWT + bcrypt authentication with `ADMIN` and `STAFF` roles (`HTTP 403` for `STAFF` on User CRUD, Locker Create/Delete, and Action Logs), `X-Kiosk-Key` verification (`401`), per-IP sliding-window rate limiting (`429`), and optional MQTT TLS (`8883`) + credentials.
- **Customer Kiosk (Streamlit - Port 8501):**
  - Supports **Deposit (Check-in)** and **Two-Phase Retrieve (Check-out)** via `st.camera_input` or image upload, automatically sending `X-Kiosk-Key`.
  - Includes a **Call Staff** support form that attaches an active support request bar directly to the selected locker on the Dashboard (auto-clears after 5 minutes or when a new user checks into that locker).
- **Admin / Staff Dashboard (Streamlit - Port 8502):**
  - JWT login leading to a two-module Home screen (**Locker System** and **Staff Management**).
  - Real-time locker grid (`AVAILABLE`, `OCCUPIED`, `MAINTENANCE`, `ONLINE`/`OFFLINE`, `PENDING_PICKUP`, physical `door_opened` flag, door/lock state, `DOOR_OPEN_TIMEOUT` alerts, per-locker support request banner), emergency open, locker CRUD, and `ADMIN`-only Action Logs & Staff CRUD.
- **ESP32 Firmware & Wokwi Simulation (`firmware/`):**
  - Non-blocking `millis()` timer logic across 2 channels: relays on `GPIO 26`/`27` auto-lock after 5 seconds, door switches on `GPIO 32`/`33` (`INPUT_PULLUP`) trigger buzzer (`GPIO 15`) and `DOOR_OPEN_TIMEOUT` alert after 30 seconds, plus I2C LCD 1602 (`GPIO 21`/`22`), NTP timestamp freshness (`<= 60s`), and QoS 1 deduplication (`recentCommandIds[32]`).

---

## 2. Project Structure

```text
.
├── .env.example
├── .gitignore
├── docker-compose.yml
├── pyrightconfig.json
├── start_all.ps1
├── README.md
├── backend/
│   ├── requirements.txt
│   ├── download_models.py
│   ├── seed.py
│   ├── models/                # YuNet / YOLOv5-face & SFace ONNX models
│   ├── storage/faces/         # Stored check-in face images ({session_id}.jpg)
│   ├── app/
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── db.py
│   │   ├── models.py          # 4 tables: users, lockers, sessions, action_logs
│   │   ├── schemas.py
│   │   ├── auth.py            # JWT + bcrypt + RBAC (ADMIN / STAFF)
│   │   ├── face.py            # FaceRecognitionService (liveness + 128-D + cosine)
│   │   ├── mqtt_client.py     # paho-mqtt background client
│   │   ├── services/locker_service.py
│   │   └── routers/{auth,kiosk,lockers,users,logs}.py
│   └── tests/
│       ├── samples/           # Sample face images for E2E testing
│       ├── test_smart_locker.py
│       └── benchmark_openset_iot.py
├── kiosk/app.py
├── dashboard/app.py
└── firmware/
    ├── platformio.ini
    ├── wokwi.toml
    ├── diagram.json
    ├── libraries.txt
    ├── sketch.ino
    └── src/main.cpp
```

---

## 3. Setup & Running

### Step 1: Create `.env` and Python Virtual Environment
```powershell
Copy-Item .env.example .env
uv venv .venv --python python3.12
uv pip install --python .venv\Scripts\python.exe -r backend\requirements.txt
```

### Step 2: Download / Prepare AI ONNX Models
```powershell
.venv\Scripts\python.exe backend\download_models.py
```

### Step 3: Start MySQL and Launch the System
- **Option A — One-Click Windows Script** (starts local MySQL 8.0 or automatically falls back to SQLite, seeds sample data, and launches Backend `8000`, Kiosk `8501`, and Dashboard `8502`):
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\start_all.ps1
  # Or force SQLite directly:
  powershell -ExecutionPolicy Bypass -File .\start_all.ps1 -UseSqlite
  ```
- **Option B — Docker + Manual Startup:**
  ```powershell
  docker compose up -d
  .venv\Scripts\python.exe backend\seed.py
  .venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
  .venv\Scripts\python.exe -m streamlit run kiosk\app.py --server.port 8501 --server.headless true
  .venv\Scripts\python.exe -m streamlit run dashboard\app.py --server.port 8502 --server.headless true
  ```

### Default Credentials & URLs
- **Customer Kiosk:** `http://127.0.0.1:8501`
- **Admin / Staff Dashboard:** `http://127.0.0.1:8502`
  - `ADMIN`: `admin` / `admin123`
  - `STAFF`: `staff` / `staff123`
- **Backend API Docs:** `http://127.0.0.1:8000/docs`

---

## 4. Scaling Up: Adding Another Locker

1. Channels 1 (`GPIO 26`/`32`) and 2 (`GPIO 27`/`33`) are built into [firmware/src/main.cpp](firmware/src/main.cpp) and [firmware/diagram.json](firmware/diagram.json) by default.
2. To add a second ESP32 board (lockers 3 & 4), add entries to `channels[]` in `firmware/src/main.cpp` (and `sketch.ino`), update `WIFI_SSID` / `WIFI_PASSWORD` if flashing hardware, then flash (`pio run -d firmware -t upload`).
3. Register the new locker as `ADMIN` from the Dashboard (`Add new locker`) or via CLI:
   ```powershell
   .venv\Scripts\python.exe backend\seed.py --add-locker 3
   ```

---

## 5. Firmware Build, Automated Tests & Benchmark

```powershell
pio run -d firmware

$env:DATABASE_URL="sqlite:///./tmp_test_run.db"
.venv\Scripts\python.exe -m pytest backend\tests\test_smart_locker.py -v

.venv\Scripts\python.exe backend\tests\benchmark_openset_iot.py
```

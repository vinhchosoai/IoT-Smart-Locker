# Project Plan: Chuẩn hóa Kiến trúc Code-First, Firmware Wokwi Đa Ngăn, Thực nghiệm Open-Set & Hồ sơ Báo cáo IoT Smart Locker

## Constraints (Luật cứng - AI bắt buộc tuân thủ)
- **Tech stack:** Python 3.12 (`.venv`), FastAPI, SQLAlchemy 2.0, MySQL 8.0 / SQLite (WAL mode), OpenCV (`YuNet` + `SFace` ONNX + `CLAHE`), `paho-mqtt` 2.x, Streamlit (`:8501` Kiosk, `:8502` Dashboard), PlatformIO C++ Arduino ESP32 (`PubSubClient`, `ArduinoJson`, `LiquidCrystal_I2C`, `mbedtls/md.h`), `scikit-learn` / `matplotlib` / `seaborn`.
- **Architecture:** Clean Layered Architecture 4 tầng theo hướng **Code-First** (`Routers` -> `Services` -> `Infrastructure: MQTTManager & FaceEngine` -> `ORM Models`), tách biệt hoàn toàn route HTTP, logic nghiệp vụ trạng thái (FSM) và truy cập hạ tầng; mã trạng thái REST tuân thủ chuẩn **RFC 9110** (`400`, `401`, `403`, `409`, `429`, `503`); quy trình nhận đồ 2 pha (`ACTIVE` -> `PENDING_PICKUP` -> `COMPLETED` / `CANCELLED`); **Privacy-by-Design** (mặc định xóa ngay ảnh và vector khuôn mặt khi kết thúc phiên).
- **Rules:**
  - Không cài thêm thư viện ngoài chưa có sẵn trong `.venv` hoặc `platformio.ini` khi chưa hỏi ý kiến người dùng.
  - Không sửa các file ngoài danh sách `Target files` của từng Task đang thực hiện; không tự ý chạy `git commit` hoặc `git push`.
  - Tuyệt đối không sử dụng bất kỳ icon hay emoji nào trong mã nguồn, giao diện, comment, log và toàn bộ tài liệu Markdown/SVG.
  - Trung thực khoa học tuyệt đối: mọi bảng số liệu kiểm thử và độ trễ phải trích xuất trực tiếp từ lần chạy thực tế mới nhất, không suy diễn hoặc làm đẹp số liệu.

---

## Tasks

### Phase 1: Configuration, Database & ORM Models

- [x] **Task 1.1:** Chuẩn hóa biến môi trường cấu hình AI, bảo mật MQTT hai chiều, nhận đồ 2 pha và quyền riêng tư sinh trắc học
  - **Target files:** [.env](file:///d:/school/IoT/test2/.env), [.env.example](file:///d:/school/IoT/test2/.env.example), [config.py](file:///d:/school/IoT/test2/backend/app/config.py)
  - **Spec:**
    - Xóa dòng khai báo lặp `FACE_SCORE_THRESHOLD=0.75` trong `.env`, thống nhất một giá trị `FACE_SCORE_THRESHOLD=0.60`.
    - Bổ sung và export trong `config.py`: `MQTT_SHARED_SECRET="iot-smartlocker-hmac-secret-2026"`, `MQTT_REQUIRE_ACK=False`, `MQTT_ACK_TIMEOUT_SECONDS=3.0`, `PICKUP_GRACE_SECONDS=60`, `DEPOSIT_ABANDON_SECONDS=90`, `FACE_RETENTION_ON_COMPLETE=False`, `KIOSK_RATE_LIMIT_PER_MINUTE=30`, `KIOSK_API_KEY=""`.
  - **Verify:** Chạy `& "d:\school\IoT\test2\.venv\Scripts\python.exe" -c "from backend.app import config; assert config.FACE_SCORE_THRESHOLD == 0.60 and config.PICKUP_GRACE_SECONDS == 60 and config.FACE_RETENTION_ON_COMPLETE is False"` không báo lỗi.

- [x] **Task 1.2:** Nâng cấp ORM Models, Composite Indexes, SQLite WAL mode, Pydantic Schemas và dữ liệu Seed 2 ngăn tủ
  - **Target files:** [db.py](file:///d:/school/IoT/test2/backend/app/db.py), [models.py](file:///d:/school/IoT/test2/backend/app/models.py), [schemas.py](file:///d:/school/IoT/test2/backend/app/schemas.py), [seed.py](file:///d:/school/IoT/test2/backend/seed.py)
  - **Reference only:** [config.py](file:///d:/school/IoT/test2/backend/app/config.py) (chỉ đọc hằng số cấu hình, không sửa)
  - **Spec:**
    - Trong `db.py`: bật `PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000; PRAGMA foreign_keys=ON;` khi dùng SQLite; bổ sung đồng bộ cột mới và mở rộng `ENUM` của MySQL an toàn trong `init_db()`.
    - Trong `models.py`: giữ ORM thuần SQLAlchemy 2.0; cập nhật `LockerSession.status` gồm `("ACTIVE", "PENDING_PICKUP", "COMPLETED", "CANCELLED")`; thêm `door_opened` (`bool`, default `False`), `pickup_expires_at` (`datetime | None`), `biometric_purged_at` (`datetime | None`); thêm `Index("ix_sessions_locker_status", "locker_id", "status")` và `Index("ix_lockers_status_online", "status", "online")`.
    - Trong `schemas.py`: bổ sung `pickup_status`, `pickup_expires_at` vào `KioskRetrieveResponse`; bổ sung `status`, `door_opened`, `pickup_expires_at` vào `ActiveSessionSummary`.
    - Trong `seed.py`: khởi tạo mặc định 2 ngăn tủ (`Tủ số 1` với `id=1, locker_number=1` và `Tủ số 2` với `id=2, locker_number=2`) khớp Bảng 6.1 báo cáo đồ án.
  - **Verify:** Chạy `$env:DATABASE_URL="sqlite:///./tmp_verify_p1.db"; & "d:\school\IoT\test2\.venv\Scripts\python.exe" backend/seed.py; Remove-Item tmp_verify_p1.db* -Force` khởi tạo thành công 2 tài khoản (`admin`, `staff`) và 2 ngăn tủ không báo lỗi.

---

### Phase 2: AI Face Pipeline & Bidirectional MQTT / ESP32 Firmware

- [x] **Task 2.1:** Bổ sung tiền xử lý cân bằng sáng cục bộ `CLAHE` và chuẩn hóa L2 cho pipeline `YuNet + SFace`
  - **Target files:** [face.py](file:///d:/school/IoT/test2/backend/app/face.py)
  - **Reference only:** [config.py](file:///d:/school/IoT/test2/backend/app/config.py) (chỉ đọc ngưỡng cấu hình AI, không sửa)
  - **Spec:**
    - Cài đặt `apply_clahe_lighting(bgr_img)`: chuyển ảnh sang không gian màu `LAB`, nếu kênh độ chói `L` có `mean_l < 110` hoặc `std_l < 42` (sau bước kiểm tra ảnh đen/mờ của `check_liveness`) thì áp dụng `cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))` trước khi đưa vào `YuNet` và `SFace`.
    - Chuẩn hóa vector đặc trưng đầu ra theo chuẩn L2 (`128-D float32`) và đảm bảo `remove_face_image()` xử lý an toàn cả khi đường dẫn là `"PURGED"` hoặc `None`.
  - **Verify:** Chạy `& "d:\school\IoT\test2\.venv\Scripts\python.exe" -m pytest backend/tests/test_smart_locker.py -k "test_ai_pipeline" -v` pass 100%.

- [x] **Task 2.2:** Nâng cấp `MQTTManager` hỗ trợ ký `HMAC-SHA256`, đợi `ACK` hai chiều, sửa quét Offline và đồng bộ chu trình đóng cửa
  - **Target files:** [mqtt_client.py](file:///d:/school/IoT/test2/backend/app/mqtt_client.py)
  - **Reference only:** [models.py](file:///d:/school/IoT/test2/backend/app/models.py), [config.py](file:///d:/school/IoT/test2/backend/app/config.py), [face.py](file:///d:/school/IoT/test2/backend/app/face.py) (chỉ đọc model/hàm xóa ảnh, không sửa)
  - **Spec:**
    - Trong `publish_command()`: sinh `command_id` (12 ký tự hex), `timestamp` (epoch giây) và chữ ký `hmac` (`HMAC-SHA256` trên chuỗi `f"{locker_id}:{command}:{command_id}:{timestamp}"`); thêm tham số `wait_ack: Optional[bool] = None` (mặc định theo `MQTT_REQUIRE_ACK`) chờ `threading.Event` của `ack_command_id` trong `MQTT_ACK_TIMEOUT_SECONDS`.
    - Sửa `refresh_online_states(db)`: quét toàn bộ tủ `Locker.online == True` quá hạn `OFFLINE_TIMEOUT_SECONDS` (kèm ân hạn lúc vừa bật server), khắc phục lỗi bỏ sót tủ offline khi `_heartbeat_lockers` rỗng sau restart.
    - Trong `handle_status_payload()`: giải phóng `Event` khi nhận `ack_command_id`; cập nhật `session.door_opened = True` khi `door_state == "OPEN"`; khi phiên đang `PENDING_PICKUP` có `door_opened == True` và chuyển sang `door_state == "CLOSED"`, tự động chốt `COMPLETED`, xóa ngay file `.jpg` + làm rỗng `face_embedding = []`, ghi `biometric_purged_at`, trả `locker.status = "AVAILABLE"` và ghi `ActionLog("PICKUP_COMPLETED")`.
  - **Verify:** Chạy `& "d:\school\IoT\test2\.venv\Scripts\python.exe" -m pytest backend/tests/test_smart_locker.py -k "test_tc07" -v` pass 100%.

- [x] **Task 2.3:** Nâng cấp Firmware ESP32 & Sơ đồ mạch Wokwi lên 2 ngăn tủ độc lập kèm xác thực HMAC và khử lặp QoS 1
  - **Target files:** [main.cpp](file:///d:/school/IoT/test2/firmware/src/main.cpp), [sketch.ino](file:///d:/school/IoT/test2/firmware/sketch.ino), [diagram.json](file:///d:/school/IoT/test2/firmware/diagram.json)
  - **Reference only:** [platformio.ini](file:///d:/school/IoT/test2/firmware/platformio.ini), [wokwi.toml](file:///d:/school/IoT/test2/firmware/wokwi.toml) (chỉ đọc cấu hình build/simulator, không sửa)
  - **Spec:**
    - Tổ chức mảng `LockerChannel channels[2]` điều khiển Ngăn 1 (`Relay GPIO 26`, `Reed GPIO 32`) và Ngăn 2 (`Relay GPIO 27`, `Reed GPIO 33`), LCD 16x2 I2C (`GPIO 21, 22` hiển thị `L1` dòng 0, `L2` dòng 1) và Buzzer (`GPIO 15`) bằng `millis()` hoàn toàn bất đồng bộ (`5000ms` tự ngắt chốt, `30000ms` cảnh báo `DOOR_OPEN_TIMEOUT`).
    - Kiểm tra chữ ký `HMAC-SHA256` bằng `mbedtls/md.h`; khử trùng lặp bản tin QoS 1 bằng bộ đệm vòng `recentCommandIds[16]`; gửi ngay `ack_command_id` + `ack_status: "OK"` khi thực thi lệnh mở khóa.
    - Cập nhật `diagram.json` bổ sung đầy đủ Relay thứ 2 (`GPIO 27`), LED hiển thị khóa thứ 2 và Công tắc từ thứ 2 (`GPIO 33`); đồng bộ nội dung sang `sketch.ino`.
  - **Verify:** Biên dịch bằng PlatformIO (`pio run -d "d:\school\IoT\test2\firmware"`) hoàn tất với exit code `0`, cập nhật mới `.pio\build\esp32dev\firmware.bin` và `firmware.elf`.

---

### Phase 3: Domain Services, REST API Endpoints & Frontend / Startup Scripts

- [x] **Task 3.1:** Cài đặt nghiệp vụ nhận đồ 2 pha, tự thu hồi "tủ ma", xóa ngay sinh trắc học và khóa đồng thời `RLock`
  - **Target files:** [locker_service.py](file:///d:/school/IoT/test2/backend/app/services/locker_service.py)
  - **Reference only:** [models.py](file:///d:/school/IoT/test2/backend/app/models.py), [face.py](file:///d:/school/IoT/test2/backend/app/face.py), [mqtt_client.py](file:///d:/school/IoT/test2/backend/app/mqtt_client.py), [config.py](file:///d:/school/IoT/test2/backend/app/config.py) (chỉ đọc interface, không sửa)
  - **Spec:**
    - Dùng `_locker_tx_lock = threading.RLock()` bảo vệ toàn bộ giao dịch kiểm tra trùng khuôn mặt + cấp phát tủ + nhận đồ + mở khẩn cấp.
    - Viết hàm `_purge_biometric_data(session)` xóa ngay ảnh `.jpg`, đặt `face_embedding = []`, `face_image_path = "PURGED"`, `biometric_purged_at = utc_now()` khi `FACE_RETENTION_ON_COMPLETE` là `False`.
    - Viết hàm `cleanup_session_states(db)`: (1) hoàn tất `COMPLETED` + xóa sinh trắc học + trả `AVAILABLE` cho phiên `PENDING_PICKUP` quá `pickup_expires_at` (60s) khi cửa đang `CLOSED`; (2) hủy `CANCELLED` (`ABANDONED_DEPOSIT`) + xóa sinh trắc học + trả `AVAILABLE` cho phiên `ACTIVE` trên tủ có heartbeat trực tuyến nhưng quá `DEPOSIT_ABANDON_SECONDS` (90s) mà `door_opened == False`.
    - Trong `deposit_item()`: chặn trùng mặt trên `status.in_(("ACTIVE", "PENDING_PICKUP"))` (`409 Conflict`); trả `503 Service Unavailable` khi hết ngăn tủ trống trực tuyến (`TC_05`) hoặc khi gửi lệnh MQTT/`ACK` thất bại (kèm `rollback()` và xóa ảnh tạm).
    - Trong `retrieve_item()`: khớp mặt trên tập `ACTIVE` / `PENDING_PICKUP`; nếu `ACTIVE` thì mở chốt và chuyển sang `PENDING_PICKUP` (+60s, giữ nguyên `locker.status = "OCCUPIED"`); nếu đang `PENDING_PICKUP` thì cho phép mở lại chốt (`REOPEN_PICKUP`) và gia hạn 60s.
    - Trong `emergency_open_locker()`: đóng cả phiên `ACTIVE` lẫn `PENDING_PICKUP` sang `COMPLETED`, gọi `_purge_biometric_data()` ngay lập tức và trả tủ về `AVAILABLE`.
  - **Verify:** Chạy `& "d:\school\IoT\test2\.venv\Scripts\python.exe" -c "from backend.app.services import locker_service; print('Service OK')"` không báo lỗi.

- [x] **Task 3.2:** Chuẩn hóa REST Endpoints theo RFC 9110, bổ sung Rate Limiter và khóa `X-Kiosk-Key`
  - **Target files:** [lockers.py](file:///d:/school/IoT/test2/backend/app/routers/lockers.py), [kiosk.py](file:///d:/school/IoT/test2/backend/app/routers/kiosk.py)
  - **Reference only:** [locker_service.py](file:///d:/school/IoT/test2/backend/app/services/locker_service.py), [auth.py](file:///d:/school/IoT/test2/backend/app/auth.py), [schemas.py](file:///d:/school/IoT/test2/backend/app/schemas.py) (chỉ đọc interface, không sửa)
  - **Spec:**
    - Trong `lockers.py`: gọi `locker_service.cleanup_session_states(db)` trong `GET /api/lockers`; kiểm tra `LockerSession.status.in_(("ACTIVE", "PENDING_PICKUP"))` tại `_to_locker_read()`, `PATCH /{locker_id}` và `DELETE /{locker_id}`, thống nhất trả `409 Conflict` khi cố bảo trì hoặc xóa tủ đang giữ đồ.
    - Trong `kiosk.py`: cài đặt `SlidingWindowRateLimiter` theo IP (`KIOSK_RATE_LIMIT_PER_MINUTE`, vượt ngưỡng trả `429 Too Many Requests`, có hàm `reset()` phục vụ test) và dependency kiểm tra header `X-Kiosk-Key` (`401 Unauthorized` nếu `KIOSK_API_KEY` được cấu hình mà header sai/thiếu).
  - **Verify:** Chạy kiểm tra khởi tạo FastAPI app `& "d:\school\IoT\test2\.venv\Scripts\python.exe" -c "from backend.app.main import app; print(len(app.routes))"` không báo lỗi.

- [ ] **Task 3.3:** Đồng bộ giao diện Kiosk/Dashboard với trạng thái `PENDING_PICKUP` và sửa lỗi mở trùng tiến trình trong `start_all.ps1`
  - **Target files:** [app.py](file:///d:/school/IoT/test2/kiosk/app.py), [app.py](file:///d:/school/IoT/test2/dashboard/app.py), [start_all.ps1](file:///d:/school/IoT/test2/start_all.ps1)
  - **Reference only:** [.env](file:///d:/school/IoT/test2/.env) (chỉ đọc tên biến môi trường, không sửa)
  - **Spec:**
    - `kiosk/app.py`: tự động gửi kèm header `X-Kiosk-Key` (nếu có trong `.env`); hiển thị rõ trạng thái nhận đồ 2 pha (`PENDING_PICKUP`, chốt mở 5 giây, có 60 giây quét lại nếu chốt đóng trước khi kéo cửa).
    - `dashboard/app.py`: hiển thị rõ trạng thái phiên `PENDING_PICKUP` và trạng thái đã mở cửa vật lý (`door_opened`) trên bảng giám sát tủ (không dùng icon/emoji).
    - `start_all.ps1`: xóa 2 dòng `Start-Process` bị lặp gây mở đúp 4 cửa sổ Streamlit (`8501`, `8502`); bổ sung kiểm tra xác thực MySQL thực tế trước khi chạy `seed.py`.
  - **Verify:** Chạy `& "d:\school\IoT\test2\.venv\Scripts\python.exe" -m py_compile kiosk/app.py dashboard/app.py` và parse kiểm tra cú pháp PowerShell của `start_all.ps1` đạt exit code `0`.

---

### Phase 4: Automated Testing & Statistical Open-Set AI Evaluation

- [ ] **Task 4.1:** Cập nhật và mở rộng bộ kiểm thử tự động (`Concurrency`, `2-Phase Pickup`, `Ghost Locker`, `HMAC/ACK`, `RateLimit`, `CLAHE`)
  - **Target files:** [test_smart_locker.py](file:///d:/school/IoT/test2/backend/tests/test_smart_locker.py)
  - **Reference only:** Thư mục `backend/app/` (chỉ gọi kiểm thử hành vi qua `TestClient` và service)
  - **Spec:**
    - Đồng bộ `TC_01..TC_10` với quy trình nhận đồ 2 pha và mã HTTP RFC 9110 (`503` cho `TC_05` hết tủ khả dụng, `409` cho bảo trì/xóa tủ đang `OCCUPIED`).
    - Bổ sung 6 bài test chuyên sâu: (1) 10 luồng đồng thời gửi đồ tranh 2 ngăn tủ trống (`2x 200`, `8x 503`, không cấp trùng tủ); (2) Nhận đồ 2 pha (`PENDING_PICKUP` giữ `OCCUPIED` -> quét mở lại chốt trong 60s -> MQTT `OPEN -> CLOSED` -> `COMPLETED` + xóa sạch file `.jpg` và `face_embedding == []`); (3) Tự hủy "tủ ma" sau 90s không mở cửa (`CANCELLED`); (4) `MQTT_REQUIRE_ACK=True` timeout trả `503` và rollback DB, có `ack_command_id` trả `200`; (5) Rate limit `429` và `X-Kiosk-Key` `401`; (6) `CLAHE` nhận diện thành công ảnh khuôn mặt bị giảm sáng/tương phản.
  - **Verify:** Chạy `& "d:\school\IoT\test2\.venv\Scripts\python.exe" -m pytest backend/tests/test_smart_locker.py -v` pass 100%.

- [ ] **Task 4.2:** Xây dựng và chạy kịch bản benchmark thống kê (`n = 100`) kết hợp đánh giá Open-Set Face Verification
  - **Target files:** [benchmark_openset_iot.py](file:///d:/school/IoT/test2/backend/tests/benchmark_openset_iot.py)
  - **Reference only:** [face.py](file:///d:/school/IoT/test2/backend/app/face.py), [main.py](file:///d:/school/IoT/test2/backend/app/main.py) (chỉ đọc để đo đạc thực nghiệm, không sửa)
  - **Spec:**
    - Thực thi một lần chạy hợp nhất duy nhất xuất kết quả ra `docs/charts/benchmark_unified_results.json` và bộ biểu đồ PNG trong `docs/charts/`:
      1. Độ trễ hệ thống với cỡ mẫu `n = 100` cho từng phép đo (`AI YuNet+SFace+CLAHE`, `POST /api/kiosk/deposit`, `POST /api/kiosk/retrieve`, `GET /api/lockers`, `MQTT Publish + ACK Loopback`), tính đầy đủ `Min, Mean, Std, P50, P95, P99, Max`.
      2. Đánh giá **Open-Set Verification** trên tập LFW có sẵn trong cache với danh tính hiệu chuẩn ngưỡng và danh tính kiểm thử mù tách rời hoàn toàn (`1:1` Genuine/Impostor pairs và mô phỏng giao dịch tủ đồ vãng lai `1:N`), xuất đường cong `ROC (AUC)`, `DET`, `FAR/FRR theo ngưỡng Cosine`, `EER`, `TAR @ FAR=1%`, cùng bảng đối chứng hiệu quả trước/sau khi bật `CLAHE` trên tập ảnh thiếu sáng.
  - **Verify:** Chạy `& "d:\school\IoT\test2\.venv\Scripts\python.exe" backend/tests/benchmark_openset_iot.py` hoàn tất với exit code `0` và sinh đủ file JSON cùng các biểu đồ PNG trong `docs/charts/`.

---

### Phase 5: UML Diagrams Redesign & Academic Report Synchronization

- [ ] **Task 5.1:** Vẽ lại và chuẩn hóa bộ sơ đồ UML + Sơ đồ kiến trúc/trạng thái đồng bộ ngược từ code chuẩn
  - **Target files:** `UML/Smart_Locker_Standardized.drawio`, 5 tệp `.drawio.svg` trong [UML/](file:///d:/school/IoT/test2/UML), và bộ hình tách rời trong `docs/uml_fixed/` (`Architecture_3_1.svg`, `UseCase_4_1.svg`, `Activity_4_2a_Kiosk.svg`, `Activity_4_2b_Locker_Management.svg`, `Activity_4_2c_Staff_Management.svg`, `Class_4_3.svg`, `ERD_4_4.svg`, `DFD_4_5.svg`, `Sequence_5_3.svg`, `ESP32_FSM_6_2.svg`)
  - **Reference only:** [models.py](file:///d:/school/IoT/test2/backend/app/models.py), [locker_service.py](file:///d:/school/IoT/test2/backend/app/services/locker_service.py), [main.cpp](file:///d:/school/IoT/test2/firmware/src/main.cpp) (đối chiếu chính xác tên bảng/cột/hàm/GPIO, không sửa code)
  - **Spec:**
    - Sửa toàn bộ sai sót của UML cũ và đồng bộ theo kiến trúc Code-First: khôi phục nhãn `&lt;&lt;include&gt;&gt;` tại `Verify Face` trong Use Case; vẽ đường nối khóa ngoại `lockers (1) -- (0..*) sessions`, sửa chính tả `AVAILABLE`/`CLOSED`/`updated_at` và thêm cột mới + Indexes trong ERD; chuyển `"Face image"` về nhánh `Customer -> System`, đổi nhánh `ESP32 -> System` thành cảm biến/ACK/heartbeat và bỏ quyền log của `Staff` trong DFD Level 0; vẽ lại Class Diagram sạch theo 4 tầng FastAPI (bỏ `backupPin` ảo); tách Activity Diagram thành 3 hình riêng rõ nét cập nhật nhận đồ 2 pha và mã HTTP RFC 9110; vẽ mới System Architecture 4 tầng, Sequence Diagram có ACK/HMAC và ESP32 2-Channel FSM.
  - **Verify:** Chạy script Python kiểm tra `xml.etree.ElementTree.parse()` pass 100% trên mọi file `.drawio` và `.svg`, xác nhận không còn chuỗi lỗi cũ (`AVAIBLE`, `backupPin`, `Facing vector`).

- [ ] **Task 5.2:** Cập nhật báo cáo kiểm thử, kết quả đánh giá mục 7.4 và biên soạn nội dung bổ sung Chương 1 – Chương 8
  - **Target files:** [BAO_CAO_KIEM_THU.md](file:///d:/school/IoT/test2/BAO_CAO_KIEM_THU.md), [KET_QUA_DANH_GIA_7_4.md](file:///d:/school/IoT/test2/KET_QUA_DANH_GIA_7_4.md), `docs/NOI_DUNG_BO_SUNG_BAO_CAO_DO_AN.md`
  - **Reference only:** `docs/charts/benchmark_unified_results.json`, log kết quả `pytest` và các tệp sơ đồ trong `docs/uml_fixed/`
  - **Spec:**
    - Cập nhật đồng nhất 100% số liệu từ `benchmark_unified_results.json` và `pytest` vào `BAO_CAO_KIEM_THU.md` và `KET_QUA_DANH_GIA_7_4.md` (phân tích rõ Open-Set Verification là bài toán vận hành thực tế của tủ đồ vãng lai, còn Closed-Set SVM/YOLOv8n-cls chỉ là thực nghiệm phụ trợ khảo sát đặc trưng).
    - Soạn thảo `docs/NOI_DUNG_BO_SUNG_BAO_CAO_DO_AN.md` theo đúng bố cục Chương 1 -> Chương 8 của đồ án (đính chính Bảng 1.4 theo RBAC, Bảng so sánh lựa chọn công nghệ Chương 2, Kiến trúc AI tập trung Chương 3.1, Bộ sơ đồ Chương 4 kèm DDL vật lý + Indexes, Đặc tả chi tiết toàn bộ REST API + Sequence Chương 5, FSM ESP32 2 ngăn + Bảo mật MQTT HMAC & Sinh trắc học Chương 6, Thực nghiệm Open-Set `n=100` Chương 7.4, Hạn chế thực tế & Hướng phát triển Chương 8, và Tài liệu tham khảo chuẩn IEEE).
  - **Verify:** Chạy script quét toàn bộ workspace và artifacts xác nhận `0` icon/emoji, mọi đường dẫn hình ảnh tồn tại thực tế và khớp tuyệt đối với dữ liệu JSON vừa đo.

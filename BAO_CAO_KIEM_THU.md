# BÁO CÁO KIỂM THỬ HỆ THỐNG (TEST REPORT)

**Đề tài:** Hệ thống Tủ đồ thông minh tích hợp Nhận diện Khuôn mặt (AIoT Smart Locker Management System)  
**Phiên bản kiểm thử:** v1.2.0 (Backend FastAPI + AI YuNet/SFace + MQTT Simulator)  
**Ngày thực hiện:** 01/12/2026  

---

## 1. MÔI TRƯỜNG VÀ CÔNG CỤ KIỂM THỬ (TEST ENVIRONMENT)

Toàn bộ quá trình kiểm thử và đo đạc tự động được thực hiện trực tiếp trên hệ thống thực tế trong cấu hình môi trường sau:

| Thành phần | Thông số kỹ thuật / Phiên bản thực tế | Ghi chú |
| :--- | :--- | :--- |
| **Máy trạm (Kiosk & Backend)** | Microsoft Windows 11 Home Single Language, CPU 13th Gen Intel(R) Core(TM) i7-13620H, RAM 15.6 GB | Chạy đồng thời Backend FastAPI, mô hình AI OpenCV DNN và script đo đạc |
| **Nguồn ảnh kiểm thử** | Tập ảnh mẫu tĩnh `.jpg` (`backend/tests/samples`, `D:\school\IoT\source\storage_faces`, `D:\school\IoT\test\data\captured_faces`) | Tổng cộng 80 ảnh khuôn mặt thực tế (không dùng Webcam trực tiếp trong phiên CLI) |
| **Môi trường AI & Backend** | Python `3.12.16`, OpenCV DNN (`YuNet` + `SFace 128-D`), FastAPI, SQLAlchemy + SQLite (`bench_report.db`) | Ngưỡng Cosine `FACE_DISTANCE_THRESHOLD = 0.45`, `FACE_SCORE_THRESHOLD = 0.60`, `FACE_MIN_LAPLACIAN_VAR = 8.0` |
| **MQTT Broker** | `broker.hivemq.com` (Port `1883`, QoS 1) | Topic: `iot_smartlocker_2026/locker/{id}/command` và `iot_smartlocker_2026/locker/{id}/status` |
| **Phần cứng / Mô phỏng IoT** | Client `paho-mqtt` (`esp_sim_report_2026`) mô phỏng ESP32 + kiểm tra tĩnh mã nguồn firmware [main.cpp](file:///d:/school/IoT/test2/firmware/src/main.cpp) | Firmware cấu hình Relay GPIO 26 (`UNLOCK_DURATION_MS = 5000`), Door Sensor GPIO 32 (`DOOR_TIMEOUT_MS = 30000`), Buzzer GPIO 15 |
| **Công cụ đo đạc & Log** | Python `time.perf_counter()`, `requests`, `paho-mqtt`, Backend `/api/health`, `/api/lockers`, `/api/logs` | Thu thập độ trễ chính xác đến mili-giây (ms) |

---

## 2. TỔNG QUAN KẾT QUẢ KIỂM THỬ (TEST EXECUTION SUMMARY)

| Hạng mục kiểm thử | Phạm vi đo thực tế | Đạt (Pass) | Không đạt (Fail) | Chưa chạy trực tiếp (Not Run) | Ghi chú |
| :--- | :---: | :---: | :---: | :---: | :--- |
| Kiểm thử Chức năng (`TC_01` – `TC_09`) | 8 TC chạy trực tiếp API/MQTT + 1 TC kiểm tra tĩnh firmware (`TC_06`) | 8 | 0 | 1 (`TC_06` trên Wokwi Serial) | `TC_06` đã xác minh logic non-blocking `millis()` trong `firmware/src/main.cpp` |
| Kiểm thử AI Nhận diện Khuôn mặt | 80 ảnh `.jpg` thực tế + cặp đối chiếu cùng/khác người | 100% cặp đối chiếu | 0 | 0 | Phát hiện thành công 77/80 ảnh (96.25%), loại 3 ảnh kém chất lượng/không thấy mặt |
| Đo đạc Độ trễ Toàn trình (End-to-End) | 10 chu kỳ `deposit` + nhận lệnh MQTT liên tiếp | 10/10 | 0 | 0 | Độ trễ trung bình Kiosk -> MQTT ESP32 đạt `265.19 ms` |

---

## 3. KẾT QUẢ KIỂM THỬ CHỨC NĂNG (FUNCTIONAL TEST CASES)

| Mã TC | Kịch bản kiểm thử | Dữ liệu đầu vào (Input) | Kết quả mong đợi | Kết quả thực tế (Đo đạc & Log thật) | Trạng thái |
| :--- | :--- | :--- | :--- | :--- | :---: |
| **TC_01** | Khách mới cất đồ thành công | Ảnh `person_a_1.jpg`, `Tủ số 1` đang `AVAILABLE` | Cấp tủ trống, tạo `Session (ACTIVE)`, phát lệnh MQTT `OPEN`, Web/API chuyển `OCCUPIED` | `POST /api/kiosk/deposit` trả về `200 OK` sau **685.33 ms** (trong đó AI warm-up lần đầu `401.83 ms`, `session_id = 1`). MQTT nhận `{"locker_id": 1, "action": "OPEN", "command": "OPEN", "user_type": "CUSTOMER", "reason": "CHECK_IN", "session_id": 1}` sau **668.70 ms**. Trạng thái tủ cập nhật `OCCUPIED`. | **Pass** |
| **TC_02** | Chống gửi trùng (Duplicate Check) | Khách A (`person_a_2.jpg`, đang giữ `Tủ số 1`) gọi `deposit` lần 2 | Từ chối mở tủ mới, cảnh báo đang giữ tủ, không phát lệnh MQTT | `POST /api/kiosk/deposit` trả về `409 Conflict` sau **25.23 ms** với thông báo `"Khuon mat nay dang co ngan tu gui do chua lay. Vui long lay do truoc khi gui moi."`. Không phát sinh gói tin MQTT mới (`mqtt_received = false`). | **Pass** |
| **TC_03** | Báo hết tủ trống (Out of Locker) | Toàn bộ tủ đang `OCCUPIED`, Khách B (`person_b_1.jpg`) gọi `deposit` | Thông báo hết tủ trống, không tạo `Session`, không mở khóa | `POST /api/kiosk/deposit` trả về `400 Bad Request` sau **42.07 ms** với thông báo `"Hien tai da het ngan tu trong kha dung (hoac tu dang bao tri / ngoai tuyen)."`. Không phát sinh lệnh MQTT (`mqtt_received = false`). | **Pass** |
| **TC_04** | Khách lấy đồ & tự động giải phóng tủ | Khách A (`person_a_2.jpg`) gọi `POST /api/kiosk/retrieve` | Khớp mặt, mở `Tủ số 1`, hoàn tất `Session`, trả tủ về `AVAILABLE` | Khớp mặt với khoảng cách Cosine = **0.0585** (< 0.45). API trả về `200 OK` sau **275.52 ms** (AI `13.90 ms`). MQTT nhận `{"locker_id": 1, "action": "OPEN", "reason": "CHECK_OUT", "session_id": 1}` sau **262.59 ms**. Tủ trở về `AVAILABLE`. | **Pass** |
| **TC_05** | Người lạ cố tình bấm Lấy đồ | Khách B (`person_b_1.jpg`, không có phiên `ACTIVE`) gọi `retrieve` | Từ chối mở khóa, báo không tìm thấy phiên gửi đồ | Khoảng cách Cosine với Khách A = **0.739** (> 0.45). API trả về `401 Unauthorized` sau **38.91 ms** với thông báo `"Xac thuc khuon mat that bai: Khong tim thay phien gui do phu hop."`. Không gửi lệnh MQTT (`mqtt_received = false`). | **Pass** |
| **TC_06** | Tự động ngắt chốt điện sau 5s (`millis()`) | Gửi lệnh `OPEN` cho `Locker 1` trên mạch ESP32 | Sau 5s, GPIO 26 tự hạ `LOW`, vòng lặp ESP32 không bị chặn (`delay`) | Chưa chạy Wokwi Simulator trực tiếp trong phiên CLI. Kiểm tra tĩnh tại `firmware/src/main.cpp` xác nhận dùng `UNLOCK_DURATION_MS = 5000UL` và điều kiện non-blocking `now - unlockedAt >= UNLOCK_DURATION_MS` để hạ `PIN_RELAY` (GPIO 26) về `LOW`. | **Chưa đo runtime (Code verified)** |
| **TC_07** | Cảnh báo quên đóng cửa quá 30s | Publish MQTT `{"locker_id": 1, "door": "OPEN", "lock": "LOCKED", "alert": "DOOR_OPEN_TIMEOUT"}`, sau đó đóng cửa (`alert: "NONE"`) | Backend cập nhật cảnh báo `DOOR_OPEN_TIMEOUT`, ghi `ActionLog` và tự xóa khi đóng cửa | Backend cập nhật `alert = DOOR_OPEN_TIMEOUT` sau **491.30 ms**, ghi nhận log `DOOR_OPEN_TIMEOUT` qua `/api/logs`, và xóa cảnh báo về trạng thái bình thường ngay khi nhận bản tin `alert: "NONE"`. | **Pass** |
| **TC_08** | Admin/Staff Mở khóa khẩn cấp (Emergency Open) | Đăng nhập tài khoản `staff` (`STAFF`), gọi `POST /api/lockers/1/emergency-open` | Mở khóa ngay lập tức, gửi MQTT `OPEN`, lưu `ActionLog` kèm `user_id` | API trả về `200 OK` sau **270.20 ms**. Subscriber MQTT nhận lệnh `OPEN` sau **256.48 ms**. Bảng `ActionLog` (`action=EMERGENCY_OPEN`) ghi nhận `user_id = 2` (`"Mo khan cap Tủ số 1 boi staff. Ly do: TC_08 staff force open test"`). | **Pass** |
| **TC_09** | Chặn bảo trì/xóa tủ đang có đồ | Đăng nhập `admin`, gửi `PATCH /api/lockers/1` (`status: MAINTENANCE`) và `DELETE /api/lockers/1` khi `Tủ số 1` đang `OCCUPIED` | Từ chối thao tác, không thay đổi trạng thái tủ đang có đồ | `PATCH` trả về `409 Conflict` sau **35.83 ms** (`"Tu dang co phien gui do ACTIVE. Vui long su dung Mo khan cap de ket thuc phien truoc."`); `DELETE` trả về `409 Conflict` sau **10.99 ms** (`"Khong the xoa tu dang co do gui (OCCUPIED / ACTIVE session)."`). Trạng thái tủ giữ nguyên `OCCUPIED`. | **Pass** |

---

## 4. KẾT QUẢ KIỂM THỬ HIỆU NĂNG & ĐO ĐẠC THỰC TẾ (QUANTITATIVE METRICS)

### 4.1. Đánh giá Mô hình AI Nhận diện Khuôn mặt (YuNet + SFace 128-D)

Do phiên kiểm thử chạy tự động trên tập ảnh thực tế hiện có (không thu hình trực tiếp qua Webcam ở các điều kiện ánh sáng yếu, đeo kính hay giả mạo điện thoại), số liệu dưới đây phản ánh chính xác kết quả đo trên **80 ảnh `.jpg` thực tế** và các cặp đối chiếu qua API/AI (`Threshold = 0.45`):

| Hạng mục đo AI | Số mẫu kiểm thử | Kết quả đạt | Tỷ lệ / Giá trị đo | Thời gian xử lý (Min / Avg / Max) |
| :--- | :---: | :---: | :---: | :---: |
| Quét phát hiện & trích xuất vector 128-D trên tập ảnh `.jpg` | 80 ảnh | 77 ảnh đạt / 3 ảnh loại | **96.25%** trích xuất thành công (3.75% bị loại do chất lượng/không thấy mặt) | **20.64 ms / 30.02 ms / 246.10 ms** |
| Đối chiếu cùng một người (`person_a_1` vs `person_a_2`) | Kiểm chứng qua `TC_04` | Đạt (True Accept) | Khoảng cách Cosine = **0.0585** (ngưỡng <= 0.45) | 13.90 ms (trong API `TC_04`) |
| Đối chiếu khác người (`person_a_1` vs `person_b_1`) | Kiểm chứng qua `TC_05` | Đạt (True Reject) | Khoảng cách Cosine = **0.739** (ngưỡng > 0.45) | — |

### 4.2. Đo đạc Độ trễ Toàn trình (End-to-End Latency)

Thực hiện đo lặp lại **10 chu kỳ liên tiếp** cho luồng `POST /api/kiosk/deposit` (`person_a_1.jpg`) đến khi subscriber MQTT mô phỏng ESP32 (`broker.hivemq.com:1883`) nhận được lệnh `OPEN` (sau mỗi chu kỳ đều gọi `retrieve` để giải phóng tủ):

| Giai đoạn xử lý | Giá trị nhỏ nhất (Min) | Giá trị trung bình (Avg) | Giá trị lớn nhất (Max) | Yêu cầu phi chức năng | Đánh giá |
| :--- | :---: | :---: | :---: | :---: | :---: |
| 1. AI (`extract_embedding_with_timing` 128-D) | 14.11 ms | **18.40 ms** | 25.08 ms | < 1000 ms | Đạt |
| 2. HTTP `POST /api/kiosk/deposit` (AI + DB + publish MQTT) | 260.68 ms | **275.42 ms** | 350.79 ms | < 1000 ms | Đạt |
| 3. Tổng độ trễ toàn trình (Kiosk gửi HTTP -> MQTT Subscriber nhận lệnh `OPEN`) | **249.99 ms** | **265.19 ms** (~0.27s) | **339.83 ms** (~0.34s) | < 2.0 giây | Đạt |

*Ghi chú kỹ thuật:* Do Backend publish lệnh MQTT bất đồng bộ trước khi hoàn tất trả về HTTP Response, chênh lệch thời điểm giữa lúc MQTT Subscriber nhận được lệnh và lúc Client nhận xong HTTP Response (`|t_mqtt_recv - t_http_done|`) trung bình chỉ là **10.23 ms** (Min `7.37 ms`, Max `11.66 ms`).

### 4.3. Mở rộng dữ liệu (2.370 ảnh), Chia 60/20/20, Kiểm tra Overfitting và Bản đồ nhiệt (Heatmaps)

Để kiểm tra hiện tượng overfitting, tinh chỉnh siêu tham số điều chuẩn L2 và đánh giá khách quan trên tập Test dữ liệu thô không gán nhãn, hệ thống được mở rộng thử nghiệm trên bộ dữ liệu công khai **LFW (Labeled Faces in the Wild)** (`min_faces_per_person=30`, ảnh màu `250x250`):

- **Quy mô dữ liệu**: **34 nhân vật**, tổng cộng **2.370 ảnh khuôn mặt thô** (trích xuất thành công `2.368/2.370` ảnh, loại 2 ảnh không đạt ngưỡng chất lượng; thời gian AI trung bình **9.00 ms/ảnh**).
- **Phân chia tập dữ liệu chuẩn 60 / 20 / 20 (Stratified)**:
  - **Train (60%)**: `1.421` ảnh (có nhãn, dùng để huấn luyện bộ phân loại `LogisticRegression` điều chuẩn L2).
  - **Validation (20%)**: `473` ảnh (có nhãn, dùng để chọn siêu tham số `C` tốt nhất theo `Val Log Loss` và hiệu chỉnh ngưỡng Cosine).
  - **Test (20% - dữ liệu thô không gán nhãn)**: `474` ảnh thô đưa vào suy luận độc lập (`X_test_unlabeled`, không truyền nhãn vào mô hình). Kết quả dự đoán thô được lưu tại [unlabeled_test_predictions.csv](docs/charts/unlabeled_test_predictions.csv); nhãn ẩn chỉ dùng để đối chiếu hậu kiểm sau khi suy luận xong.

#### Kiểm tra Overfitting và tinh chỉnh siêu tham số điều chuẩn L2 (`C`)

| Siêu tham số `C` | Train Loss | Val Loss | Chênh lệch (`Val - Train`) | Train Acc (%) | Val Acc (%) | Val Macro F1 (%) | Nhận xét |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `0.1` | 1.4720 | 1.4891 | +0.0170 | 77.27% | 76.32% | 54.79% | Underfitting nhẹ (điều chuẩn quá mạnh) |
| `0.25` | 0.7968 | 0.8251 | +0.0283 | 99.79% | 99.79% | 99.68% | Hội tụ nhanh |
| `1.0` | 0.2426 | 0.2693 | +0.0267 | 99.86% | 99.79% | 99.68% | Ổn định, chưa overfitting |
| `5.0` | 0.0613 | 0.0788 | +0.0174 | 99.93% | 99.79% | 99.68% | Loss giảm sâu, gap thu hẹp |
| `10.0` | 0.0345 | 0.0501 | +0.0156 | 99.93% | 99.79% | 99.68% | Tổng quát hóa tốt |
| **`50.0` (Chọn)** | **0.0082** | **0.0196** | **+0.0113** | **100.00%** | **99.79%** | **99.68%** | **Val Loss thấp nhất, không overfitting** |

> **Đánh giá Overfitting:** Khi tăng `C` từ `0.1` đến `50.0`, cả `Train Loss` và `Val Loss` đều giảm đồng bộ và khoảng cách chênh lệch (`Val Loss - Train Loss`) giảm dần xuống chỉ còn **0.0113**. Trên tập **Test thô không nhãn (474 ảnh)**, `Test Log Loss` đạt **0.0112** (thấp hơn cả `Val Loss = 0.0196`) và `Test Accuracy = 100.00%`, khẳng định mô hình **không bị overfitting**.

#### Tổng hợp thông số mô hình tối ưu (`C = 50.0`) trên Train / Validation / Test thô

| Thông số đánh giá | Train (60% - 1.421 ảnh) | Validation (20% - 473 ảnh) | Test thô không nhãn (20% - 474 ảnh) |
| :--- | :---: | :---: | :---: |
| **Accuracy** | **100.00%** | **99.79%** | **100.00%** |
| **Precision (Macro)** | 100.00% | 99.90% | **100.00%** |
| **Recall (Macro)** | 100.00% | 99.51% | **100.00%** |
| **F1-Score (Macro)** | 100.00% | 99.68% | **100.00%** |
| **Log Loss (Cross-Entropy)** | **0.0082** | **0.0196** | **0.0112** |

#### Kết quả xác thực 1:1 (Verification) trên 112.101 cặp ảnh tập Test thô

Khoảng cách Cosine trung bình: cùng người = **0.2998**, khác người = **0.8930**, chỉ số **ROC-AUC = 1.0000**.

| Cấu hình ngưỡng Cosine | TA | FR | FA | TR | TAR (%) | FRR (%) | TRR (%) | FAR (%) | Accuracy (%) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Ngưỡng hệ thống hiện tại (`0.45`) | 8.260 | 301 | 0 | 103.540 | 96.48% | 3.52% | **100.00%** | **0.00%** | **99.73%** |
| Ngưỡng hiệu chỉnh trên Validation (`0.58`) | 8.548 | 13 | 11 | 103.529 | 99.85% | 0.15% | 99.99% | 0.01% | **99.98%** |

#### Các biểu đồ Loss và Bản đồ nhiệt (Heatmaps)

1. **Đường cong Train Loss vs Validation Loss & Accuracy theo siêu tham số điều chuẩn `C` (Kiểm tra Overfitting):**

![Train vs Validation Loss Curve](docs/charts/ai_loss_overfit_curve.png)

2. **Bản đồ nhiệt Ma trận nhầm lẫn trên tập Test thô (Top 12 nhân vật, độ chính xác toàn bộ 34 lớp = 100.00%):**

![Confusion Matrix Heatmap](docs/charts/ai_confusion_matrix_heatmap.png)

3. **Bản đồ nhiệt Xác thực 1:1 trên tập Test thô (ngưỡng 0.45) và Đường cong FAR/FRR theo ngưỡng Cosine:**

![Verification Heatmap and Threshold Curve](docs/charts/ai_verification_heatmap_and_threshold.png)

### 4.4. Huấn luyện và Kiểm thử trực tiếp bằng Ultralytics YOLOv8n-cls (60/20/20 - Test thô không nhãn)

Khác với việc dùng trực tiếp vector nhúng từ mô hình nhận diện mặt pre-trained (`SFace 128-D`), thí nghiệm này huấn luyện trực tiếp mô hình mạng nơ-ron tích chập **Ultralytics YOLOv8n-cls** trên ảnh pixel gốc của bộ dữ liệu **LFW (1.560 ảnh, 12 nhân vật)** nhằm thu được đường cong `Loss`, `Accuracy`, `Precision`, `Recall`, `F1-Score` và các bản đồ nhiệt chuẩn của thư viện YOLO:

- **Kiến trúc & Siêu tham số**: `YOLOv8n-cls` (`1,450,252` tham số, `3.3 GFLOPs`), `imgsz=128`, `epochs=15`, `batch=32`, `lr0=0.001`, `dropout=0.2`, `weight_decay=0.0005`, `patience=6`, tăng cường dữ liệu `RandAugment` + `RandomErasing (0.4)` + `HorizontalFlip (0.5)`.
- **Phân chia dữ liệu (60 / 20 / 20 Stratified)**:
  - **Train (60%)**: `936` ảnh (có nhãn).
  - **Validation (20%)**: `312` ảnh (có nhãn).
  - **Test thô không gán nhãn (20%)**: `312` ảnh đặt phẳng trong thư mục `test_raw_unlabeled` (không có nhãn/tên lớp khi đưa vào `best_model.predict()`). Kết quả dự đoán thô lưu tại [unlabeled_test_predictions.csv](docs/yolo_runs/lfw_cls_60_20_20/unlabeled_test_predictions.csv).
- **Thời gian huấn luyện**: `200.43 giây` (15 epochs trên CPU `Intel Core i7-13620H`); tốc độ suy luận trên tập Test thô: **18.02 ms/ảnh**.

#### Bảng tổng hợp thông số YOLOv8n-cls (Train / Validation / Test thô không nhãn)

| Thông số đánh giá | Train (Epoch 15) | Validation (`best.pt`) | Test thô không nhãn (312 ảnh) |
| :--- | :---: | :---: | :---: |
| **Accuracy (Top-1)** | — | **97.10%** (Epoch 15: 96.80%) | **97.44%** |
| **Precision** (Macro / Weighted) | — | — | **96.98% / 97.49%** |
| **Recall** (Macro / Weighted) | — | — | **96.52% / 97.44%** |
| **F1-Score** (Macro / Weighted) | — | — | **96.68% / 97.43%** |
| **Loss (Cross-Entropy / Log Loss)** | **0.14515** | **0.12229** | **0.1032** |

> **Nhận xét về Overfitting:** Nhờ áp dụng `dropout=0.2`, `weight_decay=0.0005` và tăng cường dữ liệu (`RandAugment`, `erasing=0.4`), `Val Loss (0.12229)` và `Test Loss (0.1032)` đều thấp hơn `Train Loss (0.14515)` ở Epoch 15, đồng thời độ chính xác trên Validation (`97.10%`) và Test thô không nhãn (`97.44%`) tương đồng và thực tế — khẳng định mô hình hội tụ tốt, không bị overfitting.

#### Các biểu đồ và bản đồ nhiệt xuất trực tiếp từ Ultralytics YOLO

1. **Biểu đồ Train/Val Loss và Accuracy qua 15 Epochs (`results.png` của YOLO):**

![YOLO Training Results](docs/yolo_runs/lfw_cls_60_20_20/results.png)

2. **Bản đồ nhiệt Ma trận nhầm lẫn chuẩn hóa trên Validation (`confusion_matrix_normalized.png` của YOLO):**

![YOLO Val Confusion Matrix Normalized](docs/yolo_runs/lfw_cls_60_20_20/confusion_matrix_normalized.png)

3. **Bản đồ nhiệt Ma trận nhầm lẫn trên 312 ảnh Test thô không gán nhãn:**

![YOLO Raw Unlabeled Test Confusion Matrix](docs/yolo_runs/lfw_cls_60_20_20/test_raw_confusion_matrix.png)

---

## 5. KẾT LUẬN KIỂM THỬ

- Hệ thống Backend FastAPI, mô hình AI YuNet/SFace và kênh giao tiếp MQTT qua `broker.hivemq.com` hoạt động ổn định, vượt qua toàn bộ **8/8 kịch bản kiểm thử trực tiếp** (`TC_01` – `TC_05`, `TC_07` – `TC_09`).
- Độ trễ phản hồi toàn trình qua 10 chu kỳ đo liên tiếp đạt trung bình **265.19 ms** (~0.27 giây, nhanh hơn đáng kể so với ngưỡng mục tiêu 2.0 giây).
- Quá trình trích xuất vector khuôn mặt 128-D trên CPU đạt trung bình **18.40 – 30.02 ms/ảnh** và phân tách rõ ràng giữa cùng một người (`0.0585`) với người khác (`0.739`) theo ngưỡng `0.45`.
- Đối với `TC_06` (đo thời gian nhả Relay trên Serial Monitor) và các kịch bản Webcam trực tiếp (ngược sáng, đeo kính, ảnh điện thoại), cần bổ sung phiên đo trực tiếp cùng mạch Wokwi và camera thực tế để hoàn thiện 100% số liệu phần cứng.

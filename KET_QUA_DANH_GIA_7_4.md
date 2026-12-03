# Kết quả kiểm thử và thu thập dữ liệu đánh giá (Mục 7.4)

Tài liệu này tổng hợp các số liệu đo đạc thực nghiệm từ hệ thống **IoT Smart Locker** nhằm phục vụ mục **7.4. Chỉ tiêu đánh giá cần thu thập** trong báo cáo đồ án.

---

## 1. Môi trường và cấu hình thử nghiệm

| Thành phần | Cấu hình thực tế khi đo |
| :--- | :--- |
| Backend API | FastAPI + Uvicorn chạy tại `http://127.0.0.1:8000` |
| Cơ sở dữ liệu | SQLite cục bộ (`bench_74.db`, khởi tạo qua `backend.seed` với tài khoản `admin`, `staff` và `Tủ số 1`) |
| MQTT Broker | `broker.hivemq.com:1883` (`topic prefix`: `iot_smartlocker_2026`) |
| Mô phỏng ESP32 | MQTT client (`paho-mqtt`) kết nối trực tiếp vào `broker.hivemq.com:1883` trên topic `iot_smartlocker_2026/locker/1/command` và `iot_smartlocker_2026/locker/1/status` |
| Mô hình AI | YuNet (`face_detection_yunet_2023mar.onnx`) + SFace 128-D (`face_recognition_sface_2021dec.onnx`) |
| Ngưỡng nhận diện | `FACE_SCORE_THRESHOLD = 0.60`, `FACE_DISTANCE_THRESHOLD = 0.45`, `FACE_MIN_LAPLACIAN_VAR = 8.0` |
| Trạng thái hệ thống (`/api/health`) | `status: "ok"`, `database: "connected"`, `mqtt_connected: true` |

---

## 2. Tổng hợp chỉ tiêu đánh giá mục 7.4

### 2.1. Tỷ lệ nhận diện đúng / sai và khoảng cách Cosine

Thử nghiệm được thực hiện qua 5 chu kỳ giao dịch HTTP thực tế liên tiếp (`POST /api/kiosk/deposit` bằng ảnh `person_a_1.jpg`, sau đó `POST /api/kiosk/retrieve` lần lượt bằng ảnh `person_b_1.jpg` và `person_a_2.jpg`).

| Kịch bản kiểm thử | Số lượt thử | Nhận đúng / Từ chối đúng | Sai số | Tỷ lệ chính xác | Khoảng cách Cosine đo được | Ngưỡng cấu hình |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Cùng người (`person_a_1` vs `person_a_2`) | 5 | True Accept: 5/5 | False Reject: 0/5 | TAR = 100.0% (FRR = 0.0%) | 0.0585 | <= 0.45 |
| Khác người (`person_a_1` vs `person_b_1`) | 5 | True Reject: 5/5 | False Accept: 0/5 | TRR = 100.0% (FAR = 0.0%) | 0.739 | > 0.45 |

### 2.2. Thời gian xử lý ảnh của AI (YuNet + SFace + kiểm tra chất lượng)

Quét trực tiếp hàm `extract_embedding_with_timing` trên tập 80 ảnh khuôn mặt `.jpg` thực tế (tổng hợp từ `backend/tests/samples`, `D:\school\IoT\source\storage_faces` và `D:\school\IoT\test\data\captured_faces`):

| Chỉ số | Giá trị |
| :--- | :---: |
| Tổng số ảnh kiểm thử | 80 |
| Số ảnh phát hiện và trích xuất vector 128-D thành công | 77 (96.25%) |
| Số ảnh bị từ chối (không thấy mặt hoặc không đạt chất lượng) | 3 (3.75%) |
| Thời gian xử lý nhỏ nhất (Min) | 9.56 ms |
| Thời gian xử lý trung bình (Avg) | 17.42 ms |
| Phân vị 95 (P95) | 17.59 ms |
| Thời gian xử lý lớn nhất (Max, lần nạp đầu / warm-up) | 240.54 ms |

### 2.3. Thời gian phản hồi API (Backend REST API)

| Endpoint | Số lần gọi | Min (ms) | Trung bình (ms) | P95 (ms) | Max (ms) | Ghi chú |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `POST /api/auth/login` | 5 | 253.79 | 263.94 | 272.76 | 272.76 | Bao gồm xác thực mật khẩu bcrypt và cấp JWT |
| `GET /api/lockers` | 10 | 5.99 | 22.95 | 30.65 | 30.65 | Truy vấn danh sách tủ hiện tại |
| `GET /api/logs` | 10 | 5.41 | 23.39 | 32.76 | 32.76 | Truy vấn nhật ký hệ thống (quyền ADMIN) |
| `POST /api/kiosk/deposit` | 5 | 245.60 | 298.55 | 433.44 | 433.44 | Bao gồm xử lý AI, ghi DB và gửi lệnh MQTT |
| `POST /api/kiosk/retrieve` (hợp lệ) | 5 | 241.60 | 262.04 | 278.51 | 278.51 | Bao gồm AI, so khớp vector, cập nhật DB và MQTT |
| `POST /api/kiosk/retrieve` (từ chối) | 5 | 27.38 | 38.07 | 54.54 | 54.54 | Trả về từ chối ngay khi không khớp khuôn mặt |
| `POST /api/lockers/1/emergency-open` | 5 | 229.19 | 241.26 | 251.03 | 251.03 | Mở khóa khẩn cấp từ Dashboard và gửi MQTT |

### 2.4. Thời gian truyền lệnh từ Backend tới ESP32 qua MQTT

Đo từ thời điểm Backend thực thi `POST /api/lockers/1/emergency-open` cho đến khi MQTT subscriber mô phỏng ESP32 nhận được bản tin trên topic `iot_smartlocker_2026/locker/1/command` qua `broker.hivemq.com:1883` (5 lần đo):

| Chỉ số | Giá trị (ms) |
| :--- | :---: |
| Số mẫu đo | 5 |
| Min | 218.23 |
| Trung bình (Avg) | 236.81 |
| P95 | 260.16 |
| Max | 260.16 |

### 2.5. Tỷ lệ cập nhật đúng trạng thái tủ qua MQTT

Gửi 10 bản tin cập nhật trạng thái tuần tự từ MQTT client lên topic `iot_smartlocker_2026/locker/1/status` và kiểm tra ngay kết quả phản ánh qua `GET /api/lockers`:

| Tổng số lượt cập nhật | Số lượt đồng bộ chính xác | Tỷ lệ chính xác |
| :---: | :---: | :---: |
| 10 | 10 | 100.0% |

### 2.6. Khả năng phát hiện cảnh báo mở cửa quá lâu (`DOOR_OPEN_TIMEOUT`)

Kiểm thử luồng gửi thông điệp cảnh báo `DOOR_OPEN_TIMEOUT` lên topic `iot_smartlocker_2026/locker/1/status`, sau đó gửi trạng thái đóng cửa với `alert: "NONE"`:

| Tiêu chí kiểm tra | Kết quả |
| :--- | :--- |
| Phát hiện cảnh báo `DOOR_OPEN_TIMEOUT` trên trạng thái tủ | Đạt (`true`) |
| Độ trễ đồng bộ cảnh báo qua MQTT -> Backend | 382.06 ms |
| Ghi nhận nhật ký `DOOR_OPEN_TIMEOUT` trong `ActionLog` (`/api/logs`) | Đạt (`true`) |
| Tự động xóa cảnh báo khi nhận trạng thái đóng cửa (`alert: "NONE"`) | Đạt (`true`) |

---

## 3. Nhận xét ngắn gọn

- Pipeline nhận diện khuôn mặt YuNet + SFace cho thời gian trích xuất đặc trưng trung bình **17.42 ms/ảnh** trên CPU (P95 đạt **17.59 ms**) và tách biệt rõ ràng khoảng cách Cosine giữa cùng một người (**0.0585**) với người khác (**0.739**) so với ngưỡng **0.45**.
- Các API đọc dữ liệu (`GET /api/lockers`, `GET /api/logs`) phản hồi trung bình dưới **25 ms**; các API có xử lý AI + MQTT (`deposit`, `retrieve`, `emergency-open`) dao động trong khoảng **241 - 299 ms**.
- Kênh truyền MQTT qua `broker.hivemq.com` đạt độ tin cậy đồng bộ trạng thái **10/10 (100%)**, độ trễ truyền lệnh trung bình **236.81 ms**, và xử lý đầy đủ chu trình cảnh báo `DOOR_OPEN_TIMEOUT` (cập nhật trạng thái, ghi nhật ký, xóa cảnh báo khi đóng cửa).

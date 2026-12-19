# 🌱 AGRI-AI — Tài liệu Kiến trúc & Cách hoạt động 3 Tính năng AI Cốt lõi

> 🧪 **Muốn bắt tay vào bấm test ngay từng bước?** Mở file hướng dẫn thực hành chi tiết tại [README_HUONG_DAN_TEST.md](README_HUONG_DAN_TEST.md).

Tài liệu này giải thích toàn bộ **nguyên lý hoạt động, kiến trúc dữ liệu, bản đồ mã nguồn (Người 1 · Người 2 · Người 3)** và **kịch bản chạy Demo bảo vệ đồ án** cho 3 tính năng nâng cấp của hệ thống **AGRI-AI**.

---

## 1. Kiến trúc tổng thể: Mô hình Lai 2 Tầng (2-Tier Hybrid AI Control)

Để hệ thống vừa thông minh như chuyên gia nông học, vừa phản ứng tức thời an toàn và **không bao giờ cháy quota hay đứng hệ thống khi mạng yếu**, AGRI-AI tách biệt rõ 2 tầng xử lý:

```mermaid
flowchart TD
    subgraph Tier1["Tầng 1: Bộ não Chiến lược (Gemini LLM - Chạy theo Sự kiện / Ngày ảo)"]
        Chat["Người dùng Chat yêu cầu / Hỏi bệnh cây"]
        SimDay["Kết thúc 1 Ngày ảo (POST /api/sim/step)"]
        NewSensor["Phát hiện mã cảm biến lạ lần đầu"]
        LLM["Gemini 3.5 Flash-Lite / Gemini 4 Hydrogen\n(Structured JSON Output + Python Fallback)"]
        Guard["Hard Safety Bounds\n(Chặn ngưỡng ảo/nguy hiểm: vd Nhiệt độ 10–40°C)"]
    end

    subgraph DB["PostgreSQL Database"]
        Prof[("monitoring_profiles\n(Ngưỡng Min/Max động)")]
        Reg[("sensor_registry &\ndynamic_sensor_readings")]
        SimDB[("simulation_states, simulation_runs\n& growth_checkins")]
        Alerts[("alerts_v11\n(Audit Log AI & Auto-Control)")]
    end

    subgraph Tier2["Tầng 2: Bộ điều khiển Phản xạ & Vật lý (Python - Vòng lặp 3 giây)"]
        Loop["auto_control_service.py\n(Closed-Loop Hysteresis mỗi 3s)"]
        Env["sim_env_service.py\n(Mô phỏng vật lý nhiệt/ẩm/ánh sáng/CO2)"]
        Act["Virtual Actuators\n(Quạt · Máy bơm · Đèn quang hợp · Cửa mái)"]
    end

    Chat --> LLM
    SimDay --> LLM
    NewSensor --> LLM
    LLM --> Guard --> Prof
    LLM --> Reg
    LLM --> SimDB
    Prof --> Loop
    Env --> Loop
    Loop -->|"Bật khi vượt ngưỡng\nTắt khi về vùng đệm an toàn"| Act
    Act -->|"Tác động vật lý ngược lại môi trường"| Env
    Loop --> Alerts
```

### Tại sao kiến trúc này thuyết phục hội đồng chấm đồ án?
- **Không gọi LLM từng giây:** Nếu dùng LLM bật/tắt quạt mỗi giây sẽ tốn hàng nghìn request, độ trễ 1–3 giây và nguy hiểm khi mất mạng. Ở đây **Python chạy vòng lặp phản xạ 3 giây (< 5ms)**, còn **LLM chỉ được gọi khi chuyển ngày ảo, khi người dùng chat, hoặc lần đầu tiên cắm cảm biến mới**.
- **An toàn công nghiệp (Hard Safety Bounds):** Mọi con số `min/max` do LLM sinh ra đều phải đi qua bộ kẹp giới hạn cứng trước khi chạm vào Database.

---

## 2. Chi tiết cách hoạt động của 3 Tính năng

### Tính năng A: LLM tự chỉnh Threshold & Vòng lặp Auto-Control có Hysteresis
1. **LLM đề xuất ngưỡng (`assistant_api.py` & `llm_services.py`):**
   - Schema `AssistantOutput` được mở rộng thêm `threshold_updates: list[ThresholdUpdate]` và `auto_stabilize: bool`.
   - Khi người dùng chat (ví dụ: *"Cây xà lách mới sang giai đoạn cây con, chỉnh ngưỡng nhiệt độ 20–25°C và bật tự động ổn định"*) hoặc khi cây sang giai đoạn sinh trưởng mới, AI trả về bộ ngưỡng mới.
2. **Kiểm duyệt qua Hard Safety Bounds (`apply_llm_thresholds`):**
   - Kẹp giá trị trong biên an toàn tuyệt đối (ví dụ `air_temperature` bắt buộc nằm trong `[10.0°C, 40.0°C]`, `soil_moisture` trong `[10%, 95%]`, `ph` trong `[4.0, 8.5]`, loại bỏ nếu `min >= max`).
   - Ghi trực tiếp vào bảng `monitoring_profiles`, đồng bộ `sensor_registry` và lưu vết kiểm toán vào `alerts_v11`.
   - Nếu `auto_stabilize = true`, hệ thống tự động bật công tắc `auto_pilot_enabled = true`.
3. **Vòng lặp Phản xạ Khép kín kèm Vùng đệm Hysteresis (`auto_control_service.py`):**
   - Luồng nền (`start_auto_control_background_loop`) quét mỗi **3 giây** cho các nhà kính đang bật **Auto-Pilot**:
     - **Quá ngưỡng trên (`val > max`):** Tự bật thiết bị làm giảm (ví dụ `air_temperature > 26°C` → bật **Quạt thông gió**).
     - **Dưới ngưỡng dưới (`val < min`):** Tự bật thiết bị làm tăng (ví dụ `soil_moisture < 45%` → bật **Máy bơm tưới**; thiếu sáng → bật **Đèn quang hợp**).
     - **Chống đóng cắt liên tục (Hysteresis Deadband):** Với ngưỡng `20–26°C`, quạt bật khi `> 26°C` nhưng **không tắt ngay ở `25.9°C`** — quạt giữ trạng thái `ON` kéo nhiệt độ hạ hẳn về vùng đệm an toàn **`≤ 24.5°C`** mới tự động tắt (`OFF`).

---

### Tính năng B: Hệ thống Mô phỏng Sinh trưởng Cây trồng Rời rạc qua LLM (Discrete-Step Growth Simulator)
1. **Bộ mô phỏng Vật lý Môi trường (`sim_env_service.py`):**
   - Mô phỏng sự biến thiên tự nhiên và phản ứng vật lý theo trạng thái thiết bị mỗi nhịp (tick):
     - **Quạt `ON`:** nhiệt độ giảm `-0.9°C/tick`, độ ẩm khí giảm `-1.8%/tick`, CO₂ giảm `-45 ppm/tick`.
     - **Bơm `ON`:** độ ẩm đất tăng `+4.2%/tick`, độ ẩm khí tăng `+1.4%/tick`.
     - **Đèn `ON`:** ánh sáng tăng `+2,400 lux/tick`.
     - **Tất cả `OFF`:** nhiệt độ trôi dần về nhiệt độ môi trường ban ngày (`~26.8°C`), đất khô dần (`-0.45%/tick`).
   - Hỗ trợ **Inject Fault (Giả lập sự cố tức thời)** như nắng nóng `35.5°C` hoặc khô hạn `22%` để hội đồng quan sát vòng lặp tự cứu cây ngay trong 15 giây.
2. **Đánh giá Tăng trưởng cuối mỗi Ngày ảo (`POST /api/sim/step`):**
   - Gom thống kê môi trường trong ngày (`% thời gian nằm trong ngưỡng`, `có sốc nhiệt / khô đất không`, nhiệt/ẩm trung bình) gửi cho `gemini-3.5-flash-lite`.
   - Nhận về JSON `SimStepOutput`: `growth_delta_cm`, `health_delta`, `stage` (`seedling` → `vegetative` ở ngày 12 → `harvest` ở ngày 25), `recommended_thresholds`, và `daily_narrative` (nhật ký nông học tiếng Việt).
   - Lưu vào `simulation_states`, `simulation_runs`, đồng bộ sang `growth_checkins` (Growth Tracker) và tự động áp dụng ngưỡng mới khi cây chuyển giai đoạn!
   - **Cơ chế Fallback bất tử:** Nếu mất mạng hoặc hết quota Gemini, hệ thống tự động rơi về công thức sinh học Python (`trong ngưỡng: +0.8cm, +2 health`; `ngoài ngưỡng: +0.1cm, -5 health`) để buổi demo không bao giờ bị gián đoạn.

---

### Tính năng C: AI Plug-and-Play Sensor Auto-Discovery (Tự nhận diện cảm biến mới & Dựng UI động)
1. **Phát hiện mã cảm biến lạ (`POST /api/sensors/discover` hoặc `POST /api/greenhouses/{id}/telemetry/dynamic`):**
   - Nhận gói JSON tự do `dict[str, float]`, ví dụ: `{"co2_ppm": 950, "bh1750_lx": 18000}` hoặc bất kỳ mã phần cứng nào (`uv_index`, `nh3_ppm`...).
   - Tra cứu trong RAM cache `_registry_cache` + bảng `sensor_registry` (không bao giờ dùng `ALTER TABLE`).
2. **Gọi LLM đúng 1 lần duy nhất (`discover_sensor_with_llm`):**
   - Chỉ khi `metric_key` chưa từng xuất hiện, backend mới gửi `(raw_key, sample_value, crop)` cho Gemini để suy luận `display_name` tiếng Việt, `unit`, `icon`, `default_min`, `default_max`, `mapped_actuator`.
   - Lưu cấu hình vào `sensor_registry`, đồng bộ ngưỡng sang `monitoring_profiles` (ăn khớp ngay với bộ Auto-Control!) và lưu giá trị đo vào `dynamic_sensor_readings`. Các gói tin lần sau chỉ ghi thẳng giá trị đo, tốn **0 token LLM**.
3. **Frontend tự dựng thẻ UI động (`static/js/ai_sim_ui.js`):**
   - Polling `GET /api/greenhouses/{id}/sensors/live` mỗi `2.5 giây`, dùng hàm chung `renderSensorCard(sensor)` dựng toàn bộ thẻ cảm biến.
   - Khi thấy `metric_key` mới xuất hiện: tự chèn thẻ mới ngay lập tức **không cần F5**, gắn nhãn **`🧠 AI Auto-Added`** và bật thông báo góc màn hình (**Toast**): *"🔌 Đã phát hiện cảm biến mới: Cường độ ánh sáng (lux)"*.

---

## 3. Bản đồ Mã nguồn theo Phân công 3 Thành viên

| Thành viên | Vai trò | File mã nguồn chính |
| :--- | :--- | :--- |
| **Người 1** | Backend Closed-Loop Control, Physics Simulator & Dynamic Telemetry | `auto_control_service.py`, `sim_env_service.py`, các route điều khiển `/api/sim/autopilot`, `/api/sim/tick`, `/api/sim/inject-fault`, `/telemetry/dynamic` trong `sim_api.py` |
| **Người 2** | Database Schema, Migration, Gemini Structured Output & Safety Guardrails | `sim_models.py`, `migrations/013_llm_sim_and_sensor_discovery.sql`, `llm_services.py`, `assistant_api.py`, `POST /api/sim/step` & `POST /api/sensors/discover` trong `sim_api.py` |
| **Người 3** | Giao diện Web Thời gian thực (Auto-Pilot UI, Biểu đồ SVG, Dynamic Sensor Cards, Toast) | `static/js/ai_sim_ui.js`, `static/growth-simulation.html`, `static/greenhouse.html`, `static/ai-assistant.html`, `static/js/workspace.js`, `static/styles.css`, `page_routes.py` |

---

## 4. Hướng dẫn Khởi động & Kịch bản Demo 3 Phút trên Web

### Bước 1: Build & Khởi động hệ thống
```powershell
docker compose up -d --build web
```
*(Nếu chưa bật DB lần nào thì chạy `docker compose -f docker-compose.yml -f compose.gateway.yml up -d --build`)*.

### Bước 2: Mở giao diện Trung tâm AI & Mô phỏng
1. Truy cập **http://localhost:8000** và đăng nhập.
2. Bấm vào nhà kính **Simulator Greenhouse** → bấm nút **"Mở Trung tâm AI & Mô phỏng →"** (hoặc chọn tab **Growth** trên thanh điều hướng).

### Bước 3: Kịch bản Demo 3 Phút trước Giảng viên
1. **Demo Tự động nhận diện cảm biến mới (15 giây):**
   - Chỉ cho giảng viên thấy ban đầu chỉ có 5 thẻ cảm biến cơ bản.
   - Bấm nút **`🔌 Cắm cảm biến mới (CO₂ + BH1750 Lux)`** (hoặc gõ trực tiếp mã bất kỳ như `uv_index` = `7.5` vào ô test rồi bấm **Gửi gói Telemetry lạ**).
   - Sau 2 giây không cần F5: góc phải bật Toast thông báo, 2 thẻ mới **Nồng độ CO₂ (ppm)** và **Cường độ ánh sáng (lux)** tự hiện ra kèm badge **`🧠 AI Auto-Added`** và ngưỡng an toàn cho cây xà lách!
2. **Demo Vòng lặp Phản xạ Khép kín có Hysteresis (30 giây):**
   - Bật công tắc **`Auto-Pilot`** ở góc phải trên cùng.
   - Bấm nút **`🔥 Giả lập trời nóng 35.5°C`**: thẻ Nhiệt độ chuyển sang cam cảnh báo, trạng thái **`🌀 Quạt thông gió`** lập tức bật xanh **`ON`**.
   - Chờ 10–15 giây: quan sát chỉ số nhiệt độ tụt dần `35.5°C → 30°C → 25.5°C` (ở `25.5°C` quạt vẫn giữ `ON` nhờ vùng đệm Hysteresis!) → khi chạm **`≤ 24.5°C`**, quạt tự động chuyển về **`OFF`** và ghi log vào khung *Nhật ký Auto-Control*.
3. **Demo Mô phỏng Tăng trưởng 30 ngày & AI Tự đổi ngưỡng theo Giai đoạn (45 giây):**
   - Bấm **`▶ Tự chạy ngày ảo (6s/ngày)`** (hoặc bấm **`⏭ Next Day`**): đường biểu đồ Chiều cao (cm) & Sức khỏe (/100) vẽ tăng dần theo từng ngày kèm nhật ký nông học của AI.
   - Khi chạm **Ngày 12**, cây tự chuyển giai đoạn từ `Seedling` sang `Vegetative`, AI tự cập nhật lại ngưỡng tối ưu mới và gắn badge **`✨ AI Updated Threshold`** ngay trên các thẻ cảm biến!
4. **Demo Chat AI điều chỉnh chiến lược:**
   - Sang tab **Growth → Farming assistant**, bấm nút gợi ý **`🎯 AI tự chỉnh ngưỡng & Auto-Pilot`** để thấy trợ lý vừa phân tích bằng tiếng Việt, vừa cập nhật ngưỡng qua `Hard Safety Bounds` ngay trong khung chat.

---

### Chạy Kiểm thử Tự động (Unit & Integration Tests)
```powershell
& "C:\Users\NGUYEN VIET\AppData\Local\Programs\Python\Python314\python.exe" -m unittest tests.test_person2_llm_sim_discovery tests.test_full_3person_ai_system -v
```


---

## 5. Tính năng D: Trạm Edge AI Độc lập (2 Laptop / Raspberry Pi / MiniPC) qua WebSocket Outbound Push

Để giải quyết bài toán phần cứng Camera không có chip NPU tại biên và chuẩn bị sẵn sàng cho việc triển khai thực tế lên **Raspberry Pi 4/5 hoặc MiniPC**, hệ thống tách riêng tác vụ thị giác máy tính YOLOv8 sang **Edge Node**:

- **Giao thức:** **WebSocket Outbound Push** (`ws://<IP_WEB_SERVER>:8000/api/edge-vision/ws`) xác thực bằng `EDGE_VISION_TOKEN`.
- **Định dạng gói tin nhị phân đồng bộ 100%:** `[4-byte uint32 độ dài JSON][UTF-8 JSON kết quả YOLO + FPS + Inference ms][Raw Annotated JPEG]` — tiết kiệm 33% băng thông so với Base64 và đồng bộ tuyệt đối giữa khung hình và tọa độ bounding box.
- **Tối ưu RAM & Database (Event-Driven Persistence):**
  - Luồng xem trực tiếp trên trang **Monitoring → Plant vision** (`/api/greenhouses/{id}/edge-vision/stream`) được relay trực tiếp từ RAM dưới dạng MJPEG liên tục (10–15 FPS, tuân thủ 100% chính sách bảo mật CSP `'self'`).
  - Chỉ tự động ghi xuống bảng `vision_scans` và phát cảnh báo `alerts_v11` + kích hoạt phân tích AI khi phát hiện `abnormal_leaf > 0` (có thời gian nghỉ *cooldown* 25 giây) hoặc khi người dùng bấm nút **`📸 Chụp lưu vào Hồ sơ Vision & AI`**.
- **Mã nguồn liên quan:**
  - Trên Laptop 1 (Edge AI): [edge_node/edge_cam_worker.py](edge_node/edge_cam_worker.py), [edge_node/RUN_EDGE_WINDOWS.ps1](edge_node/RUN_EDGE_WINDOWS.ps1), hướng dẫn chi tiết tại [edge_node/README_EDGE.md](edge_node/README_EDGE.md).
  - Trên Laptop 2 (Web Server): [edge_vision_api.py](edge_vision_api.py), [static/js/edge_vision_ui.js](static/js/edge_vision_ui.js), [static/monitoring.html](static/monitoring.html), kiểm thử tại [tests/test_edge_vision_ws.py](tests/test_edge_vision_ws.py).

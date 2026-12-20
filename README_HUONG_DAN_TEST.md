# 🧪 HƯỚNG DẪN TEST TOÀN DIỆN: 3 TÍNH NĂNG AI & MÔ HÌNH 2 LAPTOP (EDGE AI ↔ WEB SERVER)

File này là **cẩm nang cầm tay chỉ việc (step-by-step checklist)** giúp bạn tự test kiểm tra từng tính năng từ A đến Z trước buổi bảo vệ đồ án.

---

## Bước 0: Chuẩn bị & Khởi động Server (Trên Laptop Web Server)

### 0.1. Chạy bộ kiểm thử tự động (chạy thẳng trong Docker — máy nào cũng chạy được không cần cài thêm Python/FastAPI ngoài Windows)
Sau khi bật Docker (`docker compose up -d --build web`), mở PowerShell tại thư mục dự án và chạy:
```powershell
docker compose exec web python -m unittest tests.test_telemetry tests.test_person2_llm_sim_discovery tests.test_full_3person_ai_system tests.test_edge_vision_ws -v
```
- **Kết quả mong đợi:** `Ran 20 tests ... OK`.

### 0.2. Kiểm tra file `.env`
Mở file `.env` ở thư mục gốc và đảm bảo có đủ các dòng sau:
```env
POSTGRES_PASSWORD=mat_khau_db_cua_ban
SECRET_KEY=chuoi_bi_mat_dai_it_nhat_32_ky_tu_tro_len
SENSOR_MODE=dummy
LLM_PROVIDER=gemini
GEMINI_API_KEY=dien_api_key_gemini_cua_ban_vao_day
EDGE_VISION_TOKEN=agri-edge-dev-token
```
> **Lưu ý:** Nếu để trống `GEMINI_API_KEY`, **Bài Test 1, 2 (phần Hysteresis), 3 và 4 vẫn chạy mượt 100%** nhờ cơ chế Python Fallback; riêng khung **Chat AI** thì cần có `GEMINI_API_KEY` để Gemini trả lời.

### 0.3. Build & Bật Docker trên Laptop Web Server
Mở **Docker Desktop** chờ báo *Engine running*, sau đó chạy:
```powershell
docker compose -f docker-compose.yml -f compose.gateway.yml up -d --build
```
Kiểm tra container đã lên `Up`:
```powershell
docker compose ps
```
Mở trình duyệt vào **http://localhost:8000** → **Sign up / Log in** → bấm chọn **Simulator Greenhouse**.
*(Nhìn lên thanh địa chỉ trình duyệt, ví dụ `http://localhost:8000/greenhouses/1` → số `1` chính là `greenhouse_id` của bạn).*

---

## Bài Test 1: Chọn Zone & Plot + AI Plug-and-Play Sensor Auto-Discovery (Gắn cảm biến vào đúng Plot)

1. Từ trang tổng quan nhà kính (`http://localhost:8000/greenhouses/1`), bấm nút xanh **"Mở Trung tâm AI & Mô phỏng →"** (hoặc chọn tab **Growth** trên thanh menu).
2. Tại thanh **`📍 Vị trí Mô phỏng & Gắn cảm biến`** ngay đầu khối AI:
   - **Trên nhà kính Simulator:** Chọn **`Zone`** (ví dụ `Zone 1`) và **`Plot`** (ví dụ `Plot 2 · Lettuce`). Mọi chỉ số cảm biến hiển thị bên dưới đều lấy **đúng từ dữ liệu của `Zone 1 / Plot 2`** (đính nhãn `📍 zone-1/plot-2` trên từng thẻ).
   - **Trên nhà kính Thực tế (Real Greenhouse):** Danh sách `Zone` & `Plot` chỉ hiển thị đúng các `zone_id` / `plot_id` mà **Node phần cứng đã thực sự gửi về** (nếu Node chưa gửi gói nào, hệ thống hiện trạng thái chờ Node chứ tuyệt đối không bịa Zone/Plot giả).
3. **Test cắm 1-click 2 cảm biến mới vào Plot đang chọn (`zone-1 / plot-2`):**
   - Đang chọn `Zone 1` & `Plot 2 · Lettuce`, bấm nút **`🔌 Cắm cảm biến mới (CO₂ + BH1750 Lux)`**.
   - **Kết quả cần thấy (trong 1–2 giây, KHÔNG bấm F5):**
     - Góc màn hình bật Toast: *"🔌 Đã thêm cảm biến mới vào zone-1/plot-2: Nồng độ CO₂ (ppm)"* và *"Cường độ ánh sáng (lux)"*.
     - Lưới cảm biến của `zone-1/plot-2` mọc thêm **2 thẻ mới** kèm nhãn **`📍 zone-1/plot-2`** và **`🧠 AI Auto-Added`**.
4. **Kiểm tra tính cô lập chuẩn xác giữa các Plot (Điểm cộng rất lớn khi bảo vệ!):**
   - Thử đổi ô chọn **Plot** từ `Plot 2 · Lettuce` sang **`Plot 1 · Tomato`**: bạn sẽ thấy `Plot 1` **KHÔNG bị lẫn** 2 cảm biến mới của `Plot 2`, và ngày mô phỏng của `Plot 1` vẫn độc lập ở `Ngày 0`!
   - Bấm về tab **`Overview`** → bấm trực tiếp vào ô **`Plot 2 · Lettuce`** trên **Sơ đồ nhà kính (Floor Plan)**: popup của `Plot 2` hiện đầy đủ `Nồng độ CO₂` và `Cường độ ánh sáng`, trong khi bấm vào ô `Plot 1` chỉ hiện cảm biến của `Plot 1`!
   - Sang tab **`Monitoring → Sensor charts`**, chọn `View: Individual plot` → `Zone 1` → `Plot 2`: biểu đồ và bảng số liệu hiện đúng cảm biến mới của `Plot 2`!
5. *(Dành cho Node phần cứng thực tế gửi thêm cảm biến lạ theo Zone/Plot)*:
   - Node ESP32 / Gateway có thể gửi thẳng HTTP `POST /api/device/telemetry-dynamic` kèm header `X-Device-Key` của thiết bị và body `{"zone_id": "zone-1", "plot_id": "01", "metrics": {"soil_npk": 140, "uv_index": 6.8}}` — hệ thống tự gắn cảm biến mới vào đúng `zone-1 / 01` của nhà kính thực!

---

## Bài Test 2: Công tắc Master Auto-Pilot duy nhất tại Overview & Đồng bộ Ngưỡng AI vào Settings

### 2.1. Bật Auto-Pilot Toàn hệ thống tại trang Overview (Hysteresis 3 giây)
1. Mở trang **`Overview`** (`/greenhouses/1`):
   - Ngay đầu trang là khối **`🤖 Auto-Pilot Toàn nhà kính & AI Tối ưu Ngưỡng`** — đây là **công tắc Auto-Pilot duy nhất của toàn hệ thống** (các trang `Growth` và `Operations` chỉ hiển thị nhãn trạng thái đồng bộ, không đặt trùng nhiều công tắc).
   - Gạt bật công tắc **`Auto-Pilot`** tại `Overview` → toàn bộ thiết bị (Virtual Actuators trên Simulator, hoặc Physical Actuators đã ủy quyền + Automation Rules + lệnh MQTT trên Real Greenhouse) tự động chuyển sang chế độ **AUTO**.
   - Bấm thử nút **`✨ AI Adapt Thresholds (Cập nhật ngưỡng vào Settings)`** ngay tại `Overview` (hoặc nút **`✨ AI Tự động Tối ưu Ngưỡng theo Cây trồng`** trong trang **`Settings`**) → mở tab **`Settings → Greenhouse monitoring thresholds`** kiểm tra: toàn bộ ô ngưỡng (`Air temperature`, `Air humidity`, `Soil moisture`, `Light`, `pH`, `EC`...) đều đã được cập nhật đồng nhất 100% trên mọi trang!
2. **Test giả lập sự cố nắng nóng (trên nhà kính Simulator):**
   - Sang tab **`Growth`**, bấm nút màu cam **`🔥 Giả lập trời nóng 35.5°C`**.
   - **Quan sát trực tiếp trên màn hình trong 15–20 giây tiếp theo (không cần bấm gì thêm):**
     1. Thẻ **Nhiệt độ không khí** vọt lên `35.5 °C` và đổi viền cam cảnh báo.
     2. Thanh Actuator (ở cả `Overview`, `Growth`, và `Operations → Device control`): **`🌀 Quạt thông gió`** lập tức bật sáng màu xanh **`ON`**.
     3. Cứ mỗi ~3 giây, nhiệt độ hạ dần: `35.5 → 33.7 → 31.0 → 28.3 → 25.6 °C...`
     4. **Điểm ăn tiền (Hysteresis):** Khi nhiệt độ vừa lọt xuống dưới ngưỡng trên (ví dụ `28–29°C`, hoặc `25.5°C` nếu ngưỡng trên là `26°C`), **Quạt VẪN GIỮ `ON`** chứ không tắt ngay ở mép ngưỡng! Chỉ khi nhiệt độ lùi sâu về vùng đệm an toàn, Quạt mới tự chuyển về **`OFF`**.
     5. Nhìn khung **`📝 Nhật ký Nông học AI & Log Auto-Control`** bên dưới sẽ thấy đủ 2 dòng log: lúc tự bật Quạt hạ nhiệt và lúc đã ổn định tự tắt Quạt.
3. **Test tương tự cho khô hạn:**
   - Bấm **`🏜️ Giả lập đất khô 22%`** → **`💧 Máy bơm tưới`** tự bật **`ON`** → độ ẩm đất tăng `+4.2%/nhịp` → vượt qua vùng đệm an toàn thì Bơm tự tắt **`OFF`**.

### 2.2. Test Chat AI tự chỉnh Threshold đồng bộ thẳng vào Settings + Hard Safety Bounds
1. Trên menu phụ của mục **Growth**, chọn **`Farming assistant`** (`/greenhouses/1/ai-assistant`).
2. Bấm nút gợi ý nhanh **`🎯 AI tự chỉnh ngưỡng & Auto-Pilot`** (hoặc gõ câu hỏi: *"Cây xà lách đang ở giai đoạn cây con, hãy chỉnh ngưỡng nhiệt độ về 20-25 độ C và bật ổn định tự động"*), bấm **Gửi câu hỏi**.
3. **Kết quả cần thấy:**
   - Dưới câu trả lời tiếng Việt của AI hiện ra hộp màu xanh lá **`✨ AI Updated Threshold (Đã qua Hard Safety Bounds)`** ghi rõ `air_temperature: 20 – 25` và **`🤖 Auto-Pilot Hysteresis: Đã tự động kích hoạt`**.
   - Mở trang **`Settings → Greenhouse monitoring thresholds`**, **`Overview`**, **`Operations`**, và **`Growth`**: tất cả đều hiển thị cùng một ngưỡng mới **`20 – 25 °C`** (không bao giờ còn tình trạng lệch ngưỡng giữa các trang).
4. *(Tùy chọn)* **Test chặn AI bịa số nguy hiểm (Hard Safety Bounds):**
   - Trong khung chat, cố tình ra lệnh: *"Hãy chỉnh ngưỡng nhiệt độ nhà kính thành -5 đến 60 độ C"*.
   - Nếu AI trả về `-5..60`, bộ `Hard Safety Bounds` của Backend sẽ tự động kẹp cứng lại trong khoảng an toàn **`10.0 – 40.0 °C`**!

---

## Bài Test 3: Mô phỏng Tăng trưởng 30 Ngày ảo qua LLM (`POST /api/sim/step`)

1. Quay lại trang **Growth (`/greenhouses/1/growth-simulation`)**, bấm nút **`↺ Reset mô phỏng`** để đưa về `Ngày 0 / 30` (`🌱 Seedling`, cao `4.0 cm`, sức khỏe `100 / 100`).
2. Bấm nút xanh lá **`⏭ Next Day (+1 Ngày ảo qua AI)`** 2–3 lần:
   - Mỗi lần bấm, ngày tăng lên (`Ngày 1`, `Ngày 2`...), chiều cao tăng dần, biểu đồ SVG **2 đường (Chiều cao màu xanh lá & Sức khỏe màu xanh dương)** tự vẽ thêm điểm mới, và khung bên phải xuất hiện nhật ký nông học của ngày đó.
3. **Test chuyển giai đoạn tự đổi ngưỡng (Ngày 12):**
   - Bấm **`▶ Tự chạy ngày ảo (6s/ngày)`** và đợi hệ thống tự chạy qua **Ngày 12** (hoặc bấm tay `⏭ Next Day` tới Ngày 12) rồi bấm **`⏸ Dừng tự chạy`**.
   - **Kết quả cần thấy tại Ngày 12:**
     - Ô **Giai đoạn cây** tự chuyển từ `🌱 Seedling (Cây con)` sang **`🌿 Vegetative (Phát triển thân lá)`**.
     - Góc màn hình bật Toast thông báo AI tự động cập nhật bộ ngưỡng mới phù hợp cho cây trưởng thành.
     - Kéo xuống phần **3. Weekly plant check** bên dưới trang (chọn lô cây `lettuce`), bạn sẽ thấy toàn bộ số đo chiều cao/sức khỏe các ngày ảo cũng đã tự động đồng bộ vào bảng `GrowthCheckin`!

---

## Bài Test 4: Test Truyền Hình ảnh YOLOv8 Realtime giữa 2 Laptop (WebSocket Outbound Push)

> **Mẹo cực hay:** Bạn nên thực hiện **Mục 4A (Test ngay trên 1 Laptop)** trước trong 2 phút để chắc chắn Webcam và model `best.pt` chạy ngon, sau đó làm **Mục 4B** để nối 2 Laptop qua Wi-Fi!

### 4A. Test nhanh trên cùng 1 Laptop trước (`127.0.0.1`)
1. Mở một cửa sổ PowerShell mới tại thư mục `edge_node`:
   ```powershell
   cd edge_node
   pip install -r requirements-edge.txt
   ```
2. Chạy Edge Worker trỏ về chính `127.0.0.1` (nhớ thay `-GreenhouseId` bằng đúng ID nhà kính bạn đang mở trên Web, thường là `1`):
   ```powershell
   .\RUN_EDGE_WINDOWS.ps1 -ServerIp 127.0.0.1 -GreenhouseId 1 -Fps 10 -Preview
   ```
3. Mở trình duyệt vào `http://localhost:8000/greenhouses/1/monitoring` (tab **Monitoring** → mục **Plant vision**):
   - Nhãn trạng thái tự đổi sang **`🟢 EDGE ONLINE · EDGE-...`**.
   - Khung video trực tiếp tự mở lên, chiếu hình từ Webcam đã vẽ sẵn khung nhận diện YOLOv8, đồng thời 4 ô chỉ số nhảy liên tục: **`Tốc độ Stream (FPS)`**, **`Độ trễ YOLOv8 (ms)`**, **`Tổng phát hiện`**, **`Lá bất thường`**.
   - Bấm thử nút **`📸 Chụp lưu vào Hồ sơ Vision & AI`** → thấy báo *"✓ Đã lưu bản quét #... vào Database!"*.

---

### 4B. Test thực tế trên 2 Laptop riêng biệt (Cùng Wi-Fi hoặc Hotspot điện thoại)

> **Khuyến nghị khi đi bảo vệ ở trường:** Wi-Fi trường đại học rất hay bật chế độ *AP Client Isolation* (chặn 2 laptop ping nhau). Cách an toàn 100% là **bật Điểm truy cập cá nhân (Hotspot) trên điện thoại** và cho cả 2 Laptop cùng bắt vào Hotspot đó!

#### Việc làm trên **Laptop 2 (Máy chạy Web Server Docker)**
1. Xem địa chỉ IPv4 Wi-Fi của Laptop 2:
   ```powershell
   ipconfig
   ```
   *(Ví dụ thấy `IPv4 Address . . . : 192.168.137.10` hoặc `192.168.1.25`).*
2. Mở PowerShell bằng quyền **Run as Administrator** trên Laptop 2 và chạy lệnh mở cổng `8000` (chỉ cần làm đúng 1 lần):
   ```powershell
   New-NetFirewallRule -DisplayName "AGRI-AI Web 8000" -Direction Inbound -LocalPort 8000 -Protocol TCP -Action Allow
   ```
3. Đảm bảo container `web` đã được build bản mới nhất:
   ```powershell
   docker compose up -d --build web
   ```
4. Mở sẵn trang `http://localhost:8000/greenhouses/1/monitoring` trên màn hình Laptop 2 (nối với máy chiếu hội đồng).

#### Việc làm trên **Laptop 1 (Máy đóng vai Edge AI + Webcam)**
1. Chép thư mục `edge_node` sang Laptop 1, và chép file `vision_service\models\best.pt` bỏ vào ngay bên trong thư mục `edge_node\best.pt` (hoặc giữ nguyên cả repo).
2. Kiểm tra kết nối mạng từ Laptop 1 sang IP của Laptop 2:
   ```powershell
   Test-NetConnection 192.168.1.25 -Port 8000
   ```
   - Phải thấy dòng **`TcpTestSucceeded : True`** mới sang bước 3.
3. Cài thư viện (lần đầu) và phát stream YOLOv8 sang Laptop 2:
   ```powershell
   cd edge_node
   pip install -r requirements-edge.txt
   .\RUN_EDGE_WINDOWS.ps1 -ServerIp 192.168.1.25 -GreenhouseId 1 -Fps 10 -Preview
   ```
4. **Kiểm tra nghiệm thu:**
   - Terminal trên Laptop 1 hiện: `[Edge AI] ✓ Đã kết nối WebSocket tới Web Server (ws://192.168.1.25:8000/api/edge-vision/ws)`.
   - Màn hình Web trên Laptop 2 lập tức bật xanh **`🟢 EDGE ONLINE`** và chiếu trực tiếp luồng hình ảnh đã khoanh vùng lá cây!
   - Đưa cây xà lách / ảnh lá bị vàng héo trước Webcam của Laptop 1: ô **`Lá bất thường`** trên Laptop 2 nhảy số đỏ `⚠️` và tự động sinh cảnh báo trong mục **Operations → Alerts**!
   - Thử tắt ngang Wi-Fi hoặc rút mạng 3 giây rồi bật lại: Laptop 1 tự báo `Tự động kết nối lại sau 2.5 giây...` và luồng hình trên Laptop 2 tự chạy tiếp không cần F5.

---

## Bảng Xử lý Nhanh các lỗi thường gặp khi Test

| Hiện tượng | Nguyên nhân | Cách khắc phục ngay |
| :--- | :--- | :--- |
| Laptop 1 báo `TcpTestSucceeded : False` khi test sang Laptop 2 | Khác mạng Wi-Fi, Wi-Fi trường chặn LAN, hoặc chưa mở Firewall port 8000 trên Laptop 2 | Cho 2 máy bắt chung Hotspot điện thoại & chạy lệnh `New-NetFirewallRule` (Admin) trên Laptop 2 |
| Laptop 1 báo kết nối thành công nhưng trên Web vẫn báo `⚪ Đang chờ...` | Lệch số `GreenhouseId` (ví dụ Web đang xem `/greenhouses/2` nhưng Laptop 1 để `-GreenhouseId 1`) | Xem số ID trên thanh URL trình duyệt `/greenhouses/<ID>` và truyền đúng `-GreenhouseId <ID>` |
| Laptop 1 báo `Invalid EDGE_VISION_TOKEN` (code 1008) | Biến `EDGE_VISION_TOKEN` trong `.env` của Laptop 2 khác với `-Token` trên Laptop 1 | Để giống nhau ở cả 2 máy (mặc định là `agri-edge-dev-token`) |
| Laptop 1 không mở được Webcam (`index=0`) | Đang có ứng dụng khác (Zoom/Teams/tab trình duyệt) chiếm Webcam hoặc dùng USB Cam rời | Tắt app đang mở cam, hoặc thử đổi `-CameraIndex 1` |
| Web trên Laptop 2 chưa thấy giao diện mới | Chưa rebuild image Docker sau khi cập nhật code | Chạy `docker compose up -d --build web` rồi bấm `Ctrl + Shift + R` trên trình duyệt |

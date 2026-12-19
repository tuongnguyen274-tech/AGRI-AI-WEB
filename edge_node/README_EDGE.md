# 🖥️ AGRI-AI Edge Node — Hướng dẫn Chạy trên 2 Laptop & Chuyển sang Raspberry Pi / MiniPC

Thư mục `edge_node/` là phần mềm độc lập chạy trên **Thiết bị Biên (Edge AI Node)** — hiện tại chạy trên **Laptop 1 (có Webcam)** và tương thích 100% để chép thẳng sang **Raspberry Pi 4/5 hoặc MiniPC (Linux)** đặt trong nhà kính mà không cần sửa code.

---

## 1. Luồng hoạt động (WebSocket Outbound Push)

```mermaid
flowchart LR
    Cam["Webcam USB / Laptop\n(cv2.VideoCapture 0)"] --> YOLO["Edge AI Node (Laptop 1 / Raspberry Pi)\nYOLOv8 (best.pt) vẽ khung + tính FPS"]
    YOLO -->|"WebSocket Outbound Push\nws://IP_WEB:8000/api/edge-vision/ws\n[4B Len][JSON Metadata][JPEG]"| Web["WebApp Server (Laptop 2)\nedge_vision_api.py"]
    Web -->|"RAM MJPEG Relay (10-15 FPS)\nKhông tốn ổ cứng"| UI["Trình duyệt Web\nMonitoring -> Plant vision"]
    Web -->|"Chỉ lưu khi có abnormal_leaf\n(cooldown 25s) hoặc bấm Chụp lưu"| DB[("PostgreSQL\nvision_scans & alerts_v11")]
```

---

## 2. Hướng dẫn chạy trên 2 Laptop (Cùng mạng Wi-Fi hoặc phát Hotspot điện thoại)

### Trên Laptop 2 (Máy chạy WebApp Server + Database)

1. Mở PowerShell tại thư mục gốc dự án `AGRI-AI-WEB-main`, kiểm tra file `.env` có biến token (nếu chưa có thì thêm dòng này):
   ```env
   EDGE_VISION_TOKEN=agri-edge-dev-token
   ```
2. Build & khởi động container `web`:
   ```powershell
   docker compose up -d --build web
   ```
   *(Lưu ý: Bạn **không cần** bật container `vision` nặng trên Laptop 2 nữa vì toàn bộ YOLOv8 đã chuyển sang Laptop 1 gánh!).*
3. Xem địa chỉ IP Wi-Fi hiện tại của Laptop 2:
   ```powershell
   ipconfig
   ```
   Tìm mục **Wireless LAN adapter Wi-Fi → IPv4 Address** (ví dụ: `192.168.1.25`).
4. **Mở cổng TCP 8000 trên Windows Firewall của Laptop 2** *(chỉ cần chạy 1 lần bằng PowerShell Run as Administrator để Laptop 1 gọi sang không bị Windows chặn khi dùng Wi-Fi công cộng/trường)*:
   ```powershell
   New-NetFirewallRule -DisplayName "AGRI-AI Web 8000" -Direction Inbound -LocalPort 8000 -Protocol TCP -Action Allow
   ```

---

### Trên Laptop 1 (Máy đóng vai Edge AI + Webcam)

Bạn chỉ cần có thư mục `edge_node/` và file model `vision_service/models/best.pt` (hoặc chép `best.pt` bỏ thẳng vào trong `edge_node/best.pt`).

1. Cài 3 thư viện Python cho Edge Node (chỉ làm 1 lần):
   ```powershell
   cd edge_node
   pip install -r requirements-edge.txt
   ```
2. Kiểm tra thông mạng sang Laptop 2 trước khi chạy:
   ```powershell
   Test-NetConnection 192.168.1.25 -Port 8000
   ```
   *(Thấy `TcpTestSucceeded : True` là thông mạng 100%).*
3. Khởi động bộ Edge AI đọc Webcam & đẩy stream lên Laptop 2:
   ```powershell
   .\RUN_EDGE_WINDOWS.ps1 -ServerIp 192.168.1.25 -GreenhouseId 1 -Fps 10 -Preview
   ```
   *(Hoặc chạy trực tiếp bằng lệnh Python)*:
   ```powershell
   python edge_cam_worker.py --server ws://192.168.1.25:8000 --greenhouse-id 1 --token agri-edge-dev-token --fps 10 --preview
   ```
   > Bỏ cờ `--preview` nếu không muốn hiện cửa sổ OpenCV trên Laptop 1. Nếu cắm thêm USB Webcam rời thì đổi `--camera 1`.

---

### Xem kết quả trên Web (Laptop 2 hoặc bất kỳ máy nào trong LAN)

1. Mở trình duyệt vào `http://localhost:8000` (hoặc `http://192.168.1.25:8000`).
2. Vào nhà kính tương ứng (`GreenhouseId = 1`) → chọn tab **Monitoring** → kéo tới mục **Plant vision**.
3. Khung **🖥️ Live YOLOv8 Edge Detection Stream** sẽ tự chuyển sang **`🟢 EDGE ONLINE`**, tự động phát video đã khoanh vùng lá cây ở tốc độ ~10 FPS kèm chỉ số **FPS**, **Độ trễ YOLOv8 (ms)** và **Số lá bất thường (`abnormal_leaf`)**.
4. Đưa một chiếc lá bị vàng/héo trước Webcam của Laptop 1:
   - Khi YOLOv8 bắt được `abnormal_leaf`, hệ thống **tự động chụp lưu vào bảng `vision_scans` và phát cảnh báo vào `alerts_v11`** (có chống spam 25 giây/lần).
   - Bạn cũng có thể bấm nút **`📸 Chụp lưu vào Hồ sơ Vision & AI`** bất cứ lúc nào rồi chuyển sang tab **Farming Assistant** hỏi Gemini chẩn đoán trực tiếp trên bức ảnh vừa chụp!

---

## 3. Cách chuyển nguyên sang Raspberry Pi 4/5 hoặc MiniPC (Ubuntu/Debian) sau này

Khi có phần cứng Raspberry Pi hoặc MiniPC, cắm USB Webcam vào cổng USB (Linux tự nhận là `/dev/video0`, tức `--camera 0`):

```bash
sudo apt update && sudo apt install -y python3-venv python3-opencv
mkdir -p ~/agri-edge && cd ~/agri-edge
# Chép edge_cam_worker.py, requirements-edge.txt và best.pt vào ~/agri-edge
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-edge.txt

# Chạy đẩy dữ liệu về Server (LAN hoặc tên miền Cloud wss://...)
python edge_cam_worker.py \
  --server ws://192.168.1.25:8000 \
  --greenhouse-id 1 \
  --device-id RPI5-GREENHOUSE-01 \
  --token agri-edge-dev-token \
  --fps 8
```
*(Nếu Web Server đặt trên Cloud có HTTPS, chỉ cần đổi `ws://` thành `wss://ten-mien-cua-ban/api/edge-vision/ws` — thiết bị Edge cắm SIM 4G ngoài nhà kính vẫn tự động kết nối xuyên NAT và tự reconnect mỗi khi mất sóng).*

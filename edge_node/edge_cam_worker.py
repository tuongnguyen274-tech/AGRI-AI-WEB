"""AGRI-AI Edge AI Webcam Worker (`edge_node/edge_cam_worker.py`).

Runs on Laptop 1 (prototype) or Raspberry Pi 4/5 / MiniPC (production greenhouse):
  1. Captures live video from USB / built-in Webcam (`cv2.VideoCapture`)
  2. Runs YOLOv8 (`best.pt`) locally at the Edge
  3. Pushes synchronized `[4-byte JSON len][JSON metadata][Annotated JPEG]` packets
     outbound over WebSocket to Laptop 2 (`ws://<WEB_SERVER_IP>:8000/api/edge-vision/ws`)
  4. Automatically reconnects if Wi-Fi / 4G or Web Server restarts.
"""
import argparse
import asyncio
import json
import os
import platform
import struct
import time
from datetime import datetime, timezone
from pathlib import Path

import cv2
from ultralytics import YOLO
import websockets


def resolve_default_model_path() -> str:
    here = Path(__file__).resolve().parent
    candidates = [
        here / 'best.pt',
        here.parent / 'vision_service' / 'models' / 'best.pt',
    ]
    for p in candidates:
        if p.is_file():
            return str(p)
    return str(candidates[1])


def pack_edge_binary_packet(meta: dict, jpeg_bytes: bytes) -> bytes:
    json_bytes = json.dumps(meta, ensure_ascii=False).encode('utf-8')
    return struct.pack('>I', len(json_bytes)) + json_bytes + jpeg_bytes


def open_webcam(camera_index: int, width: int = 640, height: int = 480) -> cv2.VideoCapture:
    if platform.system() == 'Windows':
        cap = cv2.VideoCapture(camera_index, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap = cv2.VideoCapture(camera_index)
    else:
        # Linux (Raspberry Pi / Ubuntu MiniPC: /dev/video0) or macOS
        cap = cv2.VideoCapture(camera_index)

    if not cap.isOpened():
        raise RuntimeError(
            f'Không mở được Webcam index={camera_index}. Kiểm tra quyền Camera hoặc cổng USB.'
        )
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    return cap


async def stream_loop(args: argparse.Namespace) -> None:
    model_path = Path(args.model)
    if not model_path.is_file():
        raise FileNotFoundError(
            f'Không tìm thấy file model YOLOv8 tại: {model_path}\n'
            'Hãy chép file vision_service/models/best.pt vào cùng thư mục edge_node/ hoặc chỉ định --model.'
        )

    print(f'[Edge AI] Đang nạp model YOLOv8 từ: {model_path} ...', flush=True)
    model = YOLO(str(model_path))
    print(f'[Edge AI] Đang mở Webcam (index={args.camera}) ...', flush=True)
    cap = open_webcam(args.camera, args.width, args.height)

    ws_url = args.server.rstrip('/')
    if not ws_url.startswith(('ws://', 'wss://')):
        ws_url = f'ws://{ws_url}'
    if '/api/edge-vision/ws' not in ws_url:
        ws_url = f'{ws_url}/api/edge-vision/ws'

    target_interval = 1.0 / max(1.0, float(args.fps))
    encode_params = [int(cv2.IMWRITE_JPEG_QUALITY), int(args.jpeg_quality)]

    print(
        f'[Edge AI] Sẵn sàng! Đích đẩy Outbound: {ws_url} | Greenhouse ID={args.greenhouse_id} | FPS mục tiêu={args.fps}',
        flush=True,
    )

    stop_requested = False
    fps_ema = float(args.fps)
    last_frame_ts = time.perf_counter()

    try:
        while not stop_requested:
            try:
                async with websockets.connect(
                    ws_url,
                    additional_headers={'Authorization': f'Bearer {args.token}'},
                    ping_interval=15,
                    ping_timeout=20,
                    max_size=8 * 1024 * 1024,
                ) as ws:
                    print(f'[Edge AI] ✓ Đã kết nối WebSocket tới Web Server ({ws_url})', flush=True)

                    while not stop_requested:
                        loop_start = time.perf_counter()
                        ok, frame = cap.read()
                        if not ok or frame is None:
                            print('[Edge AI] Cảnh báo: Không đọc được frame từ Webcam, thử lại...', flush=True)
                            await asyncio.sleep(0.2)
                            continue

                        t0 = time.perf_counter()
                        results = model.predict(
                            source=frame,
                            conf=args.conf,
                            imgsz=args.imgsz,
                            verbose=False,
                        )
                        infer_ms = (time.perf_counter() - t0) * 1000.0

                        result = results[0]
                        names = result.names
                        findings = []
                        counts: dict[str, int] = {}

                        for box in result.boxes:
                            cls_id = int(box.cls[0].item())
                            label = str(names.get(cls_id, cls_id))
                            score = round(float(box.conf[0].item()), 3)
                            x1, y1, x2, y2 = [round(float(v), 1) for v in box.xyxy[0].tolist()]
                            findings.append({
                                'label': label,
                                'confidence': score,
                                'bbox': [x1, y1, x2, y2],
                            })
                            counts[label] = counts.get(label, 0) + 1

                        annotated = result.plot()
                        h, w = annotated.shape[:2]
                        if w > args.max_width:
                            scale = args.max_width / float(w)
                            annotated = cv2.resize(
                                annotated,
                                (args.max_width, int(h * scale)),
                                interpolation=cv2.INTER_AREA,
                            )

                        now_ts = time.perf_counter()
                        inst_fps = 1.0 / max(1e-3, now_ts - last_frame_ts)
                        last_frame_ts = now_ts
                        fps_ema = 0.85 * fps_ema + 0.15 * inst_fps

                        if args.preview:
                            cv2.imshow('AGRI-AI Edge Node (Press Q to quit)', annotated)
                            if (cv2.waitKey(1) & 0xFF) in (ord('q'), ord('Q'), 27):
                                stop_requested = True
                                break

                        encoded_ok, buf = cv2.imencode('.jpg', annotated, encode_params)
                        if not encoded_ok:
                            continue

                        meta = {
                            'greenhouse_id': args.greenhouse_id,
                            'device_id': args.device_id,
                            'zone_id': args.zone_id,
                            'plot_id': args.plot_id,
                            'fps': round(fps_ema, 1),
                            'inference_ms': round(infer_ms, 1),
                            'total_detections': len(findings),
                            'summary_counts': counts,
                            'findings': findings,
                            'timestamp': datetime.now(timezone.utc).isoformat(),
                        }
                        packet = pack_edge_binary_packet(meta, buf.tobytes())
                        await ws.send(packet)

                        elapsed = time.perf_counter() - loop_start
                        sleep_for = target_interval - elapsed
                        if sleep_for > 0:
                            await asyncio.sleep(sleep_for)
                        else:
                            await asyncio.sleep(0.005)

            except (OSError, websockets.WebSocketException) as exc:
                print(
                    f'[Edge AI] Mất kết nối tới Web Server ({type(exc).__name__}: {exc}). '
                    'Tự động kết nối lại sau 2.5 giây...',
                    flush=True,
                )
                await asyncio.sleep(2.5)
    finally:
        cap.release()
        if args.preview:
            cv2.destroyAllWindows()
        print('[Edge AI] Đã đóng Webcam và dừng Edge Worker.', flush=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='AGRI-AI Edge YOLOv8 Webcam WebSocket Pusher')
    parser.add_argument(
        '--server',
        default=os.getenv('AGRI_WEB_SERVER', 'ws://127.0.0.1:8000/api/edge-vision/ws'),
        help='Địa chỉ Web Server trên Laptop 2, ví dụ: ws://192.168.1.25:8000',
    )
    parser.add_argument(
        '--token',
        default=os.getenv('EDGE_VISION_TOKEN', 'agri-edge-dev-token'),
        help='Token xác thực khớp với biến EDGE_VISION_TOKEN trên Laptop 2',
    )
    parser.add_argument('--greenhouse-id', type=int, default=int(os.getenv('EDGE_GREENHOUSE_ID', '1')))
    parser.add_argument('--device-id', default=os.getenv('EDGE_DEVICE_ID', f'EDGE-{platform.node()[:18]}'))
    parser.add_argument('--zone-id', default='')
    parser.add_argument('--plot-id', default='')
    parser.add_argument('--camera', type=int, default=0, help='Chỉ số Webcam OpenCV (mặc định 0)')
    parser.add_argument('--model', default=resolve_default_model_path(), help='Đường dẫn file best.pt')
    parser.add_argument('--conf', type=float, default=0.35, help='Ngưỡng confidence YOLOv8')
    parser.add_argument('--imgsz', type=int, default=640, help='Kích thước ảnh đưa vào YOLO')
    parser.add_argument('--fps', type=float, default=10.0, help='Số khung hình đẩy mỗi giây (mặc định 10)')
    parser.add_argument('--width', type=int, default=640)
    parser.add_argument('--height', type=int, default=480)
    parser.add_argument('--max-width', type=int, default=720)
    parser.add_argument('--jpeg-quality', type=int, default=78)
    parser.add_argument('--preview', action='store_true', help='Mở cửa sổ xem trực tiếp trên Laptop Edge')
    return parser.parse_args()


if __name__ == '__main__':
    asyncio.run(stream_loop(parse_args()))

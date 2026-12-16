"""Private-LAN ESP32-CAM acquisition (HTTP JPEG or MJPEG only)."""
import asyncio
import ipaddress
import os
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

MAX_JPEG = 5 * 1024 * 1024
MAX_STREAM_READ = 12 * 1024 * 1024
ALLOWED_PORTS = {80, 81, 8080, 8081}


def checked_ip(raw: str) -> str:
    try:
        ip = ipaddress.IPv4Address(raw.strip())
    except (ValueError, ipaddress.AddressValueError):
        raise ValueError('Use the camera numeric IPv4 address, not a URL or hostname')
    if not ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        raise ValueError('Camera must have a private LAN IPv4 address')
    return str(ip)


def validate_port(port: int) -> int:
    if port not in ALLOWED_PORTS:
        raise ValueError('Supported camera ports: 80, 81, 8080, 8081')
    return port


def url(ip: str, port: int, path: str) -> str:
    checked_ip(ip); validate_port(port)
    return f'http://{ip}:{port}{path}'


def first_jpeg(data: bytes) -> bytes | None:
    start = data.find(b'\xff\xd8')
    if start < 0:
        return None
    end = data.find(b'\xff\xd9', start + 2)
    if end < 0:
        return None
    image = data[start:end+2]
    if len(image) > MAX_JPEG:
        raise ValueError('Camera image larger than 5 MB')
    return image


async def fetch_camera_frame(ip: str, capture_port: int, stream_port: int) -> bytes:
    """Try still capture first; fall back to first complete frame in MJPEG stream."""
    errors = []
    # Do not use environment proxy or redirects when talking to local cameras.
    timeout = httpx.Timeout(9.0, connect=3.0)
    for port, path in [(capture_port, '/capture'), (stream_port, '/stream')]:
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False) as client:
                async with client.stream('GET', url(ip, port, path)) as response:
                    response.raise_for_status()
                    buf = bytearray()
                    async with asyncio.timeout(10):
                        async for chunk in response.aiter_bytes():
                            buf.extend(chunk)
                            if len(buf) > MAX_STREAM_READ:
                                raise ValueError('Camera response too large')
                            img = first_jpeg(buf)
                            if img is not None:
                                return img
                    raise ValueError('No complete JPEG frame received')
        except (httpx.HTTPError, ValueError, TimeoutError) as exc:
            errors.append(type(exc).__name__)
    raise RuntimeError('Cannot capture from ESP32-CAM. Check its IP, port, Wi-Fi and stream endpoint (' + ', '.join(errors) + ')')

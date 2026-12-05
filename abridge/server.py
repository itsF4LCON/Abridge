"""Local HTTP + WebSocket server that receives camera frames from the Android phone."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from aiohttp import WSMsgType, web

from abridge.paths import get_phone_html

STATIC_HTML = get_phone_html()


class PhoneBridgeServer:
    """Runs an aiohttp server in a background thread to receive JPEG frames over WebSocket."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.host = host
        self.port = port

        self._lock = threading.Lock()
        self._latest_frame: np.ndarray | None = None
        self._frame_seq: int = 0
        self._last_frame_time: float = 0.0
        self._connected_clients: int = 0
        self._fps_timestamps: list[float] = []

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._started = threading.Event()
        self._start_error: BaseException | None = None
        self._runner: web.AppRunner | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def is_phone_connected(self) -> bool:
        with self._lock:
            return self._connected_clients > 0

    @property
    def rx_fps(self) -> float:
        now = time.monotonic()
        with self._lock:
            self._fps_timestamps = [t for t in self._fps_timestamps if now - t <= 1.0]
            return float(len(self._fps_timestamps))

    def get_latest_frame(self) -> tuple[np.ndarray | None, int]:
        """Return (BGR frame copy or None, monotonic sequence number)."""
        with self._lock:
            if self._latest_frame is None:
                return None, self._frame_seq
            return self._latest_frame.copy(), self._frame_seq

    def start(self) -> None:
        """Start the HTTP/WebSocket server on a background daemon thread."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._started.clear()
        self._start_error = None
        self._thread = threading.Thread(target=self._run_thread, name="abridge-server", daemon=True)
        self._thread.start()
        self._started.wait(timeout=10.0)
        if self._start_error is not None:
            raise RuntimeError(f"Failed to start Abridge server: {self._start_error}") from self._start_error

    def stop(self) -> None:
        """Gracefully stop the background server."""
        if self._loop is not None and self._loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)
            try:
                fut.result(timeout=5.0)
            except Exception:
                pass
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def _run_thread(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._startup())
        except BaseException as exc:
            self._start_error = exc
            self._started.set()
            loop.close()
            return

        self._started.set()
        try:
            loop.run_forever()
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    async def _startup(self) -> None:
        app = web.Application(client_max_size=10 * 1024 * 1024)
        app.router.add_get("/", self._handle_index)
        app.router.add_get("/health", self._handle_health)
        app.router.add_get("/ws", self._handle_ws)

        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, host=self.host, port=self.port)
        await site.start()

    async def _shutdown(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    async def _handle_index(self, _request: web.Request) -> web.Response:
        html = STATIC_HTML.read_text(encoding="utf-8")
        return web.Response(text=html, content_type="text/html")

    async def _handle_health(self, _request: web.Request) -> web.Response:
        return web.json_response(
            {
                "status": "ok",
                "phone_connected": self.is_phone_connected,
                "rx_fps": self.rx_fps,
            }
        )

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=10 * 1024 * 1024)
        await ws.prepare(request)

        with self._lock:
            self._connected_clients += 1

        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY and msg.data:
                    arr = np.frombuffer(msg.data, dtype=np.uint8)
                    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                    if frame is not None:
                        now = time.monotonic()
                        with self._lock:
                            self._latest_frame = frame
                            self._frame_seq += 1
                            self._last_frame_time = now
                            self._fps_timestamps.append(now)
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            with self._lock:
                self._connected_clients = max(0, self._connected_clients - 1)

        return ws

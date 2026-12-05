"""Automated smoke tests for Abridge core modules (including native H.264 USB pipeline)."""

from __future__ import annotations

import asyncio
import socket
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path

import aiohttp
import av
import cv2
import numpy as np

from abridge.ai_director import build_reaction_catalog, parse_director_decision
from abridge.config import AbridgeConfig
from abridge.h264_source import H264UsbSource
from abridge.hype_edit import HypeEditEngine
from abridge.nametag import NametagOverlay
from abridge.server import PhoneBridgeServer
from abridge.virtual_cam import crop_to_aspect, transform_frame


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _encode_synthetic_h264_packets(width: int = 320, height: int = 240, count: int = 4) -> list[bytes]:
    """Encode synthetic BGR frames into Annex-B H.264 NAL packets using PyAV."""
    codec = av.CodecContext.create("libx264", "w")
    codec.width = width
    codec.height = height
    codec.pix_fmt = "yuv420p"
    codec.options = {"tune": "zerolatency", "preset": "ultrafast"}
    codec.open()

    packets: list[bytes] = []
    for i in range(count):
        bgr = np.full((height, width, 3), (40, 180, 60 + i * 20), dtype=np.uint8)
        frame = av.VideoFrame.from_ndarray(bgr, format="bgr24")
        for pkt in codec.encode(frame):
            packets.append(bytes(pkt))
    for pkt in codec.encode(None):
        packets.append(bytes(pkt))
    return packets


class TestAbridge(unittest.TestCase):
    def test_config_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            original = AbridgeConfig(
                mode="native",
                port=9000,
                width=1920,
                height=1080,
                fps=30,
                rotation=90,
                mirror=True,
                virtual_cam=False,
            )
            original.save(cfg_path)
            loaded = AbridgeConfig.load(cfg_path)
            self.assertEqual(loaded, original)

    def test_transform_frame_rotation_and_letterbox(self) -> None:
        src = np.full((640, 480, 3), 180, dtype=np.uint8)
        out = transform_frame(src, target_width=1280, target_height=720, rotation=90, mirror=True)
        self.assertEqual(out.shape, (720, 1280, 3))
        self.assertGreater(int(out[360, 640, 0]), 150)
        self.assertEqual(int(out[360, 0, 0]), 0)

    def test_crop_to_aspect_ratios(self) -> None:
        src = np.full((1080, 1920, 3), 120, dtype=np.uint8)
        sq = crop_to_aspect(src, 1, 1)
        self.assertEqual(sq.shape, (1080, 1080, 3))
        four_three = crop_to_aspect(src, 4, 3)
        self.assertEqual(four_three.shape, (1080, 1440, 3))
        self.assertEqual(AbridgeConfig(aspect_ratio="16:9", width=1280, height=720).output_dimensions, (1280, 720))
        self.assertEqual(AbridgeConfig(aspect_ratio="4:3", width=1280, height=720).output_dimensions, (960, 720))
        self.assertEqual(AbridgeConfig(aspect_ratio="1:1", width=1280, height=720).output_dimensions, (720, 720))
        self.assertEqual(AbridgeConfig(aspect_ratio="9:16", width=1280, height=720).output_dimensions, (720, 1280))
        self.assertEqual(AbridgeConfig(aspect_ratio="1:1", width=1920, height=1080).output_dimensions, (1080, 1080))

    def test_builtin_mtag_overlay_runs_cleanly(self) -> None:
        overlay = NametagOverlay()
        blank = np.zeros((480, 640, 3), dtype=np.uint8)
        out = overlay.apply(blank, "itsF4LCON", offset_y=25)
        self.assertEqual(out.shape, (480, 640, 3))

    def test_hype_edit_engine_buffers_and_plays_sequence(self) -> None:
        engine = HypeEditEngine(fps=30, buffer_seconds=2.0)
        for i in range(20):
            frame = np.full((360, 640, 3), (30 + i * 5, 80, 120), dtype=np.uint8)
            out = engine.process(frame)
            self.assertEqual(out.shape, (360, 640, 3))

        self.assertTrue(engine.trigger(caption="HE FLIPPED A PEN!!!???!!"))
        self.assertTrue(engine.is_playing)

        played = 0
        dummy = np.zeros((360, 640, 3), dtype=np.uint8)
        while engine.is_playing and played < 200:
            out = engine.process(dummy)
            self.assertEqual(out.shape, (360, 640, 3))
            played += 1

        self.assertGreater(played, 30)
        self.assertFalse(engine.is_playing)

    def test_ai_director_parses_json_and_picks_reaction(self) -> None:
        files = [Path("01_123_Pinpagina_JJba_Meme.jpg"), Path("02_456_Pinpagina_Does_he_know.jpg")]
        catalog = build_reaction_catalog(files)
        self.assertIn("1: JJba Meme", catalog)
        self.assertIn("2: Does he know", catalog)

        raw = '```json\n{"trigger": true, "caption": "HE FLIPPED A PEN!!!???!!", "clip_seconds": 1.8, "reaction_id": 2}\n```'
        dec = parse_director_decision(raw, files)
        self.assertTrue(dec.trigger)
        self.assertEqual(dec.caption, "HE FLIPPED A PEN!!!???!!")
        self.assertAlmostEqual(dec.clip_seconds, 1.8)
        self.assertEqual(dec.reaction_file, files[1])

    def test_h264_usb_source_decodes_tcp_stream_and_sends_commands(self) -> None:
        port = _free_port()
        h264_packets = _encode_synthetic_h264_packets(320, 240, count=4)
        self.assertGreater(len(h264_packets), 0)

        received_cmd: list[str] = []
        server_ready = threading.Event()
        stop_srv = threading.Event()

        def mock_android_server() -> None:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as ss:
                ss.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                ss.bind(("127.0.0.1", port))
                ss.listen(1)
                server_ready.set()
                ss.settimeout(5.0)
                conn, _ = ss.accept()
                with conn:
                    for payload in h264_packets:
                        conn.sendall(struct.pack(">I", len(payload)) + payload)
                    conn.settimeout(2.0)
                    try:
                        data = conn.recv(64)
                        if data:
                            received_cmd.append(data.decode("utf-8").strip())
                    except socket.timeout:
                        pass
                    stop_srv.wait(2.0)

        t = threading.Thread(target=mock_android_server, daemon=True)
        t.start()
        server_ready.wait(timeout=3.0)

        src = H264UsbSource(host="127.0.0.1", port=port)
        src.start()
        try:
            frame = None
            for _ in range(60):
                frame, seq = src.get_latest_frame()
                if frame is not None and seq >= 1:
                    break
                time.sleep(0.05)

            self.assertIsNotNone(frame)
            assert frame is not None
            self.assertEqual(frame.shape, (240, 320, 3))
            self.assertTrue(src.send_command("CAMERA:FRONT"))
            time.sleep(0.15)
            stop_srv.set()
            t.join(timeout=3.0)
            self.assertEqual(received_cmd, ["CAMERA:FRONT"])
        finally:
            src.stop()

    def test_phone_bridge_server_http_and_ws_jpeg_roundtrip(self) -> None:
        port = _free_port()
        server = PhoneBridgeServer(host="127.0.0.1", port=port)
        server.start()
        try:
            async def run_client() -> tuple[int, dict, bool]:
                async with aiohttp.ClientSession() as session:
                    async with session.get(f"http://127.0.0.1:{port}/") as resp:
                        html_status = resp.status
                        body = await resp.text()
                        self.assertIn("ABRIDGE CAM", body)

                    async with session.get(f"http://127.0.0.1:{port}/health") as resp:
                        health = await resp.json()

                    img = np.full((240, 320, 3), (40, 200, 90), dtype=np.uint8)
                    ok, encoded = cv2.imencode(".jpg", img)
                    self.assertTrue(ok)

                    async with session.ws_connect(f"http://127.0.0.1:{port}/ws") as ws:
                        await ws.send_bytes(encoded.tobytes())
                        for _ in range(30):
                            frame, seq = server.get_latest_frame()
                            if frame is not None and seq >= 1:
                                break
                            await asyncio.sleep(0.05)

                    frame, seq = server.get_latest_frame()
                    return html_status, health, (frame is not None and frame.shape == (240, 320, 3) and seq >= 1)

            html_status, health, got_frame = asyncio.run(run_client())
            self.assertEqual(html_status, 200)
            self.assertEqual(health["status"], "ok")
            self.assertTrue(got_frame)
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()

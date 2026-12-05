"""Built-in Mtag floating Minecraft nametag feature for Abridge."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from abridge.paths import get_bundled_yunet_model


class NametagOverlay:
    """Silent YuNet face tracker + floating Minecraft nametag renderer (above-hair placement)."""

    def __init__(
        self,
        smoothing: float = 0.35,
        max_missed_frames: int = 10,
        detect_max_width: int = 640,
        model_path: Path | None = None,
    ) -> None:
        self.smoothing = min(1.0, max(0.05, float(smoothing)))
        self.max_missed_frames = max_missed_frames
        self.detect_max_width = detect_max_width
        self._model_path = model_path or get_bundled_yunet_model()

        self._detector = None
        self._input_size = (320, 240)
        self._smoothed: tuple[float, float, float, float] | None = None
        self._missed = 0

    def reset(self) -> None:
        self._smoothed = None
        self._missed = 0

    def _ensure_detector(self) -> bool:
        if self._detector is not None:
            return True
        if not self._model_path.is_file():
            return False
        self._detector = cv2.FaceDetectorYN.create(
            model=str(self._model_path),
            config="",
            input_size=self._input_size,
            score_threshold=0.75,
            nms_threshold=0.3,
            top_k=10,
        )
        return True

    def apply(self, frame: np.ndarray, nametag: str, offset_y: int = 25) -> np.ndarray:
        """Detect the primary face and draw the floating Minecraft nametag in-place."""
        text = nametag.strip()
        if not text or not self._ensure_detector():
            return frame

        frame_h, frame_w = frame.shape[:2]
        if frame_w <= 0 or frame_h <= 0:
            return frame

        scale = 1.0
        if frame_w > self.detect_max_width:
            scale = self.detect_max_width / float(frame_w)
            det_w = self.detect_max_width
            det_h = max(1, int(round(frame_h * scale)))
            det_frame = cv2.resize(frame, (det_w, det_h), interpolation=cv2.INTER_LINEAR)
        else:
            det_w, det_h = frame_w, frame_h
            det_frame = frame

        if (det_w, det_h) != self._input_size:
            self._detector.setInputSize((det_w, det_h))
            self._input_size = (det_w, det_h)

        _, faces = self._detector.detect(det_frame)

        if faces is None or len(faces) == 0:
            if self._smoothed is not None and self._missed < self.max_missed_frames:
                self._missed += 1
            else:
                self.reset()
                return frame
        else:
            best = max(faces, key=lambda r: float(r[2]) * float(r[3]))
            inv = 1.0 / scale
            x, y, w, h = float(best[0]) * inv, float(best[1]) * inv, float(best[2]) * inv, float(best[3]) * inv
            self._missed = 0
            if self._smoothed is None:
                self._smoothed = (x, y, w, h)
            else:
                a = self.smoothing
                sx, sy, sw, sh = self._smoothed
                self._smoothed = (
                    sx + a * (x - sx),
                    sy + a * (y - sy),
                    sw + a * (w - sw),
                    sh + a * (h - sh),
                )

        sx, sy, sw, sh = self._smoothed
        center_x = int(round(sx + sw * 0.5))
        top_y = int(round(sy))
        face_w = int(round(sw))
        face_h = int(round(sh))

        self._draw_nametag(frame, center_x, top_y, face_w, face_h, text, offset_y)
        return frame

    @staticmethod
    def _draw_nametag(
        frame: np.ndarray,
        center_x: int,
        top_y: int,
        face_w: int,
        face_h: int,
        text: str,
        offset_y: int,
    ) -> None:
        frame_h, frame_w = frame.shape[:2]
        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = max(0.65, min(1.5, face_w / 170.0))
        thickness = max(2, int(round(font_scale * 2)))

        (text_w, text_h), baseline = cv2.getTextSize(text, font, font_scale, thickness)
        pad_x = max(14, int(text_h * 0.5))
        pad_y = max(8, int(text_h * 0.35))
        box_w = text_w + pad_x * 2
        box_h = text_h + baseline + pad_y * 2

        head_clearance = int(round(face_h * 0.48))
        box_x1 = int(center_x - box_w // 2)
        box_y2 = int(top_y - head_clearance - offset_y)
        box_y1 = box_y2 - box_h

        box_x1 = max(6, min(box_x1, frame_w - box_w - 6))
        box_y1 = max(6, min(box_y1, frame_h - box_h - 6))
        box_x2 = min(frame_w - 1, box_x1 + box_w)
        box_y2 = min(frame_h - 1, box_y1 + box_h)

        if box_x2 <= box_x1 or box_y2 <= box_y1:
            return

        roi = frame[box_y1:box_y2, box_x1:box_x2]
        cv2.addWeighted(np.zeros_like(roi), 0.42, roi, 0.58, 0.0, dst=roi)

        text_x = box_x1 + pad_x
        text_y = box_y1 + pad_y + text_h
        shadow = max(1, int(round(font_scale * 2)))

        cv2.putText(
            frame,
            text,
            (text_x + shadow, text_y + shadow),
            font,
            font_scale,
            (30, 30, 30),
            thickness,
            cv2.LINE_AA,
        )
        cv2.putText(
            frame,
            text,
            (text_x, text_y),
            font,
            font_scale,
            (255, 255, 255),
            thickness,
            cv2.LINE_AA,
        )

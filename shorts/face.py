"""Face detection for Shorts: where the face is in a stretch of final-face.mp4."""

from __future__ import annotations

import subprocess
from shared.hwenc import run_ffmpeg_hw
from dataclasses import dataclass
from pathlib import Path

_CASCADE = None


@dataclass
class FaceBox:
    """The face in source-frame fractions (0-1).

    `cx` is the horizontal centre. `top`/`bottom` are the vertical extent of the Haar box (roughly
    eyebrows to just under the mouth), taken over all sampled frames (10th/90th percentile), so
    they cover the face as it moves. `height` is the median box height. `found` is False when no
    face was detected and the values are guesses.
    """
    cx: float
    top: float
    bottom: float
    height: float
    found: bool = True

    def to_json(self) -> dict:
        return {"face_x": round(self.cx, 3), "face_top": round(self.top, 3),
                "face_bottom": round(self.bottom, 3), "face_found": self.found}


def detect_face(video: Path, a: float, z: float, fallback_x: float = 0.5) -> FaceBox:
    """The face in video between a and z.

    Samples frames evenly (every 0.5s, 3-20 frames), finds the largest frontal face in each with
    OpenCV's Haar cascade and summarises them. Same input, same answer.
    """
    global _CASCADE
    import cv2
    import numpy as np

    if _CASCADE is None:
        _CASCADE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    dw, dh = 640, 360
    dur = max(z - a, 0.1)
    n = int(min(max(dur / 0.5, 3), 20))
    fps = n / dur
    raw = run_ffmpeg_hw(
        ["-v", "error", "-ss", f"{a:.3f}", "-t", f"{dur:.3f}", "-i", str(video),
         "-vf", f"fps={fps:.5f},scale={dw}:{dh},format=gray", "-f", "rawvideo", "-"],
        capture_output=True, check=True,
    ).stdout
    frames = np.frombuffer(raw, np.uint8)[: len(raw) // (dw * dh) * dw * dh].reshape(-1, dh, dw)
    boxes = []
    for f in frames:
        faces = _CASCADE.detectMultiScale(f, scaleFactor=1.1, minNeighbors=6, minSize=(dh // 6, dh // 6))
        if len(faces):
            x, y, w, h = max(faces, key=lambda r: r[2] * r[3])
            boxes.append(((x + w / 2) / dw, y / dh, (y + h) / dh, h / dh))
    if not boxes:
        # A typical desk recording: face in the middle third.
        return FaceBox(fallback_x, 0.35, 0.7, 0.35, found=False)
    b = np.array(boxes)
    return FaceBox(
        cx=float(np.median(b[:, 0])),
        top=float(np.percentile(b[:, 1], 10)),
        bottom=float(np.percentile(b[:, 2], 90)),
        height=float(np.median(b[:, 3])),
    )

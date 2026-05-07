"""Video loading / frame extraction wrapper around OpenCV.

Keep this module GUI-agnostic so it can be unit tested without Tk.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterator, Optional

import cv2
import numpy as np


@dataclass
class VideoInfo:
    path: str
    width: int
    height: int
    fps: float
    frame_count: int

    @property
    def duration(self) -> float:
        if self.fps <= 0:
            return 0.0
        return self.frame_count / self.fps


class VideoSource:
    """Random-access video reader.

    OpenCV's VideoCapture is not perfectly seek-accurate on some codecs
    (especially long-GOP H.264). For preview that's fine. For export we
    iterate sequentially, which is accurate.
    """

    def __init__(self, path: str):
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        self.path = path
        self._cap = cv2.VideoCapture(path)
        if not self._cap.isOpened():
            raise IOError(f"Cannot open video: {path}")

        self.info = VideoInfo(
            path=path,
            width=int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            height=int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            fps=float(self._cap.get(cv2.CAP_PROP_FPS) or 0.0),
            frame_count=int(self._cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0),
        )

    def close(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def read_at_time(self, t_sec: float) -> Optional[np.ndarray]:
        """Return BGR frame closest to t_sec, or None if past end."""
        if self._cap is None:
            return None
        t_sec = max(0.0, t_sec)
        self._cap.set(cv2.CAP_PROP_POS_MSEC, t_sec * 1000.0)
        ok, frame = self._cap.read()
        if not ok:
            return None
        return frame

    def read_at_frame(self, idx: int) -> Optional[np.ndarray]:
        if self._cap is None:
            return None
        idx = max(0, idx)
        self._cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = self._cap.read()
        if not ok:
            return None
        return frame

    def iter_frames_in_range(
        self,
        t_start: float,
        t_end: float,
        out_fps: float,
    ) -> Iterator[tuple[int, np.ndarray]]:
        """Yield (out_index, BGR frame) sampled at out_fps inside [t_start, t_end]."""
        if self._cap is None:
            return
        if out_fps <= 0:
            out_fps = self.info.fps or 15.0
        if t_end <= t_start:
            return

        duration = t_end - t_start
        n_out = max(1, int(round(duration * out_fps)))
        step = duration / n_out

        for i in range(n_out):
            t = t_start + (i + 0.5) * step
            frame = self.read_at_time(t)
            if frame is None:
                break
            yield i, frame

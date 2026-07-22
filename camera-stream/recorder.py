#!/usr/bin/env python3
"""
Clip recorder for the Coral camera (runs on its own thread).

Design constraints (1GB RAM board):
  * The pre-roll ring buffer holds JPEG-encoded frames, NOT raw BGR. A few
    seconds of JPEG is single-digit MB; raw BGR would blow the memory budget.
  * Clips are written to a real on-disk working dir (e.g. /app/clips), never a
    tmpfs/RAM path.

Flow:
  * A single loop runs at ~CLIP_FPS. Each tick it pulls the camera worker's
    latest JPEG (already upright — rotation happens in the capture path) into
    the ring buffer.
  * begin_event() / end_event() are thread-safe requests set by the event
    layer. All VideoWriter I/O happens on this one loop thread so the writer is
    never touched concurrently.
  * On start: open a VideoWriter, flush the pre-roll buffer into it (decode
    JPEG->BGR), then keep appending live frames until end.
  * On end: release the writer and hand the finished file to the uploader.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from typing import Any, Callable, Dict, Optional

import numpy as np


def _log(msg: str) -> None:
    print(f"[recorder] {msg}", flush=True)


class Recorder:
    def __init__(
        self,
        get_latest_jpeg: Callable[[], Optional[bytes]],
        uploader,
        clips_dir: str = "/app/clips",
        preroll_seconds: float = 3.0,
        clip_fps: int = 15,
    ) -> None:
        self._get_jpeg = get_latest_jpeg
        self._uploader = uploader
        self.clips_dir = clips_dir
        self.clip_fps = max(1, int(clip_fps))
        self._preroll_frames = max(1, int(preroll_seconds * self.clip_fps))

        self._buf: deque = deque(maxlen=self._preroll_frames)

        self._lock = threading.Lock()
        self._cmd_start: Optional[Dict[str, Any]] = None
        self._cmd_stop = None  # FinalizedEvent

        self._recording = False
        self._writer = None
        self._current_path: Optional[str] = None
        self._frame_size = None  # (w, h)

        self.codec: Optional[str] = None
        self.ext: Optional[str] = None
        self._fourcc = None
        self._cv2 = None

        os.makedirs(self.clips_dir, exist_ok=True)

    # ------------------------------------------------------------------
    # thread-safe requests from the event layer
    # ------------------------------------------------------------------
    def begin_event(self, meta: Optional[Dict[str, Any]]) -> None:
        with self._lock:
            self._cmd_start = meta or {}

    def end_event(self, finalized) -> None:
        with self._lock:
            self._cmd_stop = finalized

    def status(self) -> Dict[str, Any]:
        return {
            "recording": self._recording,
            "codec": self.codec,
            "buffered_preroll_frames": len(self._buf),
        }

    # ------------------------------------------------------------------
    # main loop
    # ------------------------------------------------------------------
    def run(self) -> None:
        self._lazy_cv2()
        try:
            self.codec, self.ext, self._fourcc = self._select_codec()
            _log(f"active codec: {self.codec} ({self.ext})")
        except Exception as e:  # pragma: no cover - hardware/codec dependent
            _log(f"CRITICAL: no working codec found: {e}")
            return

        period = 1.0 / self.clip_fps
        while True:
            t = time.time()

            jpeg = self._get_jpeg()
            if jpeg is not None:
                self._buf.append(jpeg)

            with self._lock:
                start = self._cmd_start
                self._cmd_start = None
                stop = self._cmd_stop
                self._cmd_stop = None

            # Order matters: on a force-end+restart pass we must close the old
            # clip before opening the new one.
            if stop is not None and self._recording:
                self._close_and_submit(stop)

            if start is not None and not self._recording:
                self._open_writer(start)

            if self._recording and jpeg is not None:
                self._write_jpeg(jpeg)

            dt = time.time() - t
            time.sleep(max(0.0, period - dt))

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    def _lazy_cv2(self):
        if self._cv2 is None:
            import cv2  # type: ignore
            self._cv2 = cv2
        return self._cv2

    def _select_codec(self):
        """
        opencv-python-headless may lack H.264. Prefer mp4v (.mp4); write a
        1-second throwaway clip and require it to be non-empty and re-openable,
        else fall back to MJPG (.avi).
        """
        cv2 = self._cv2
        candidates = [("mp4v", ".mp4"), ("MJPG", ".avi")]
        for name, ext in candidates:
            test_path = os.path.join(self.clips_dir, f"_codectest{ext}")
            try:
                fourcc = cv2.VideoWriter_fourcc(*name)
                writer = cv2.VideoWriter(test_path, fourcc, self.clip_fps, (64, 64))
                if not writer.isOpened():
                    writer.release()
                    continue
                blank = np.zeros((64, 64, 3), dtype=np.uint8)
                for _ in range(self.clip_fps):
                    writer.write(blank)
                writer.release()

                if os.path.getsize(test_path) <= 0:
                    continue
                cap = cv2.VideoCapture(test_path)
                ok = cap.isOpened() and cap.read()[0]
                cap.release()
                if ok:
                    return name, ext, fourcc
            except Exception as e:
                _log(f"codec {name} failed probe: {e}")
            finally:
                try:
                    os.remove(test_path)
                except OSError:
                    pass
        raise RuntimeError("neither mp4v nor MJPG produced a readable clip")

    def _decode(self, jpeg: bytes):
        cv2 = self._cv2
        return cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)

    def _open_writer(self, meta: Dict[str, Any]) -> None:
        cv2 = self._cv2

        # Decode the pre-roll buffer. Snapshot it first so it isn't mutated
        # underneath us by the live append at the top of the loop.
        preroll = list(self._buf)
        decoded = []
        size = None
        for jpeg in preroll:
            img = self._decode(jpeg)
            if img is None:
                continue
            if size is None:
                h, w = img.shape[:2]
                size = (w, h)
            decoded.append(img)

        if size is None:
            # No usable pre-roll — grab one live frame to establish size.
            jpeg = self._get_jpeg()
            img = self._decode(jpeg) if jpeg is not None else None
            if img is None:
                _log("cannot start clip: no frame available yet")
                return
            h, w = img.shape[:2]
            size = (w, h)
            decoded = [img]

        start_ts = meta.get("start_ts") or time.time()
        fname = f"clip_{int(start_ts * 1000)}{self.ext}"
        path = os.path.join(self.clips_dir, fname)

        writer = cv2.VideoWriter(path, self._fourcc, self.clip_fps, size)
        if not writer.isOpened():
            _log(f"failed to open VideoWriter for {path}")
            writer.release()
            return

        for img in decoded:
            writer.write(img)

        self._writer = writer
        self._current_path = path
        self._frame_size = size
        self._recording = True
        _log(f"recording started -> {path} ({size[0]}x{size[1]}), "
             f"{len(decoded)} pre-roll frames")

    def _write_jpeg(self, jpeg: bytes) -> None:
        cv2 = self._cv2
        img = self._decode(jpeg)
        if img is None:
            return
        h, w = img.shape[:2]
        if (w, h) != self._frame_size:
            img = cv2.resize(img, self._frame_size)
        self._writer.write(img)

    def _close_and_submit(self, finalized) -> None:
        try:
            if self._writer is not None:
                self._writer.release()
        finally:
            self._writer = None
            self._recording = False

        path = self._current_path
        self._current_path = None
        self._frame_size = None

        if path and os.path.exists(path) and os.path.getsize(path) > 0:
            _log(f"recording ended -> {path} (duration ~{finalized.duration:.1f}s)")
            self._uploader.submit(path, finalized)
        else:
            _log(f"recording ended but clip is empty/missing: {path}")
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass

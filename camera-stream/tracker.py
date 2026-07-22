#!/usr/bin/env python3
"""
Lightweight per-object tracker + motion classifier for the Coral camera.

Pure logic, no I/O — fed one detection pass at a time (same discipline as
events.py) so it can be unit tested without a camera or TPU. Its only job is to
turn raw per-frame detections into a *motion* signal: a trigger label that is
merely present (a parked car, a trash can) must NOT keep the event state machine
recording, only one that is actually arriving/moving should.

How it works:
  * Detections are associated to existing tracks by (same label + IoU match),
    greedy, no Kalman/Hungarian — plenty at ~2.5 fps.
  * Each track keeps a short trailing history of centers. A track is "moving"
    when the center travels more than MOTION_THRESHOLD (as a fraction of frame
    width) across a MOTION_WINDOW_SECONDS window.
  * Normalizing displacement to frame width (not box size) is deliberate: it
    stops small/distant objects — whose boxes jitter more relative to their own
    size — from being misread as moving.

The gate the state machine consumes is `motion_active` /
`active_trigger_detections()`: any track whose label is a trigger label AND is
classified as moving.
"""
from __future__ import annotations

import math
import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Tuple


def _iou(a: List[int], b: List[int]) -> float:
    """IoU of two [x1, y1, x2, y2] boxes."""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(0, ax2 - ax1) * max(0, ay2 - ay1)
    area_b = max(0, bx2 - bx1) * max(0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _center(bbox: List[int]) -> Tuple[float, float]:
    x1, y1, x2, y2 = bbox
    return (x1 + x2) / 2.0, (y1 + y2) / 2.0


@dataclass
class Track:
    id: int
    label: str
    last_bbox: List[int]
    last_score: float
    created_ts: float
    last_seen: float
    center_history: Deque[Tuple[float, float, float]] = field(default_factory=deque)
    moving: bool = False


class Tracker:
    def __init__(
        self,
        trigger_labels,
        iou_match: float = 0.3,
        ttl_seconds: float = 2.0,
        motion_window_seconds: float = 1.5,
        motion_threshold: float = 0.04,
    ) -> None:
        self.trigger_labels = set(trigger_labels)
        self.iou_match = float(iou_match)
        self.ttl_seconds = float(ttl_seconds)
        self.motion_window_seconds = float(motion_window_seconds)
        self.motion_threshold = float(motion_threshold)

        self._tracks: List[Track] = []
        self._next_id = 1
        self._last_ts = 0.0
        # Guards _tracks against the Flask thread reading status() while the
        # inference thread mutates it in update().
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def update(self, ts: float, detections: List[Dict[str, Any]], frame_width: int) -> None:
        """
        Feed one detection pass. `detections` is a list of dicts with at least
        'label', 'score', and 'bbox' ([x1, y1, x2, y2] in frame pixels).
        Associates detections to tracks, ages out stale tracks, and refreshes
        each surviving track's `moving` classification.
        """
        with self._lock:
            self._last_ts = ts

            # Greedy IoU association, same-label only. Rank all candidate pairs
            # by IoU and take them best-first, one detection per track.
            candidates: List[Tuple[float, int, int]] = []
            for ti, track in enumerate(self._tracks):
                for di, det in enumerate(detections):
                    if det.get("label") != track.label:
                        continue
                    iou = _iou(track.last_bbox, det.get("bbox", [0, 0, 0, 0]))
                    if iou >= self.iou_match:
                        candidates.append((iou, ti, di))
            candidates.sort(reverse=True)

            matched_t: set = set()
            matched_d: set = set()
            for iou, ti, di in candidates:
                if ti in matched_t or di in matched_d:
                    continue
                matched_t.add(ti)
                matched_d.add(di)
                self._observe(self._tracks[ti], ts, detections[di])

            # Unmatched detections spawn new tracks.
            for di, det in enumerate(detections):
                if di in matched_d:
                    continue
                self._tracks.append(self._new_track(ts, det))

            # Drop tracks unseen for longer than the TTL.
            self._tracks = [
                t for t in self._tracks if (ts - t.last_seen) <= self.ttl_seconds
            ]

            # Refresh motion classification for every surviving track.
            for t in self._tracks:
                t.moving = self._is_moving(t, ts, frame_width)

    def active_trigger_detections(self) -> List[Dict[str, Any]]:
        """
        The gated presence signal handed to the event state machine: one
        detection-shaped dict per track whose label is a trigger AND is moving.
        Includes tracks not matched this pass but still within TTL, so a briefly
        missed detection on a genuinely moving object doesn't drop the gate.
        """
        with self._lock:
            return [
                {"label": t.label, "score": t.last_score, "bbox": list(t.last_bbox)}
                for t in self._tracks
                if t.label in self.trigger_labels and t.moving
            ]

    def status(self) -> Dict[str, Any]:
        """Observability for /events: the current gate and per-track state."""
        with self._lock:
            motion_active = any(
                t.label in self.trigger_labels and t.moving for t in self._tracks
            )
            tracks = [
                {
                    "label": t.label,
                    "moving": t.moving,
                    "age_seconds": round(self._last_ts - t.created_ts, 2),
                }
                for t in self._tracks
            ]
            return {"motion_active": motion_active, "tracks": tracks}

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    def _new_track(self, ts: float, det: Dict[str, Any]) -> Track:
        bbox = list(det.get("bbox", [0, 0, 0, 0]))
        cx, cy = _center(bbox)
        t = Track(
            id=self._next_id,
            label=det.get("label", ""),
            last_bbox=bbox,
            last_score=float(det.get("score", 0.0)),
            created_ts=ts,
            last_seen=ts,
            center_history=deque([(ts, cx, cy)]),
        )
        self._next_id += 1
        return t

    def _observe(self, track: Track, ts: float, det: Dict[str, Any]) -> None:
        bbox = list(det.get("bbox", [0, 0, 0, 0]))
        cx, cy = _center(bbox)
        track.last_bbox = bbox
        track.last_score = float(det.get("score", 0.0))
        track.last_seen = ts
        track.center_history.append((ts, cx, cy))
        self._prune_history(track, ts)

    def _prune_history(self, track: Track, ts: float) -> None:
        """Keep only centers within the trailing motion window."""
        cutoff = ts - self.motion_window_seconds
        hist = track.center_history
        while len(hist) > 1 and hist[0][0] < cutoff:
            hist.popleft()

    def _is_moving(self, track: Track, ts: float, frame_width: int) -> bool:
        # A brand-new track is "unknown" — treat as not-moving until it has at
        # least a full motion window of history. A genuinely arriving object
        # fills the window in ~MOTION_WINDOW_SECONDS, within the start debounce.
        if ts - track.created_ts < self.motion_window_seconds:
            return False
        if frame_width <= 0 or len(track.center_history) < 2:
            return False
        _, cx0, cy0 = track.center_history[0]
        _, cx1, cy1 = track.center_history[-1]
        disp = math.hypot(cx1 - cx0, cy1 - cy0)
        return (disp / frame_width) >= self.motion_threshold

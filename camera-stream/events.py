#!/usr/bin/env python3
"""
Event state machine for the Coral camera.

Pure logic, no I/O — fed one detection pass at a time so it can be unit tested
without a camera, TPU, disk, or network. The recorder/uploader layers live in
recorder.py / uploader.py and consume the signals this module emits.

States:  IDLE -> RECORDING -> COOLDOWN -> IDLE

    IDLE       waiting for a trigger label to appear in `start_frames`
               consecutive passes.
    RECORDING  a clip is being captured. The last time any trigger label was
               seen is tracked; the event ends after `end_seconds` with no
               trigger (post-roll / linger), or is force-ended after
               `max_seconds` to bound clip length.
    COOLDOWN   a fixed quiet period after finalize before a new event can start.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


IDLE = "IDLE"
RECORDING = "RECORDING"
COOLDOWN = "COOLDOWN"


@dataclass
class FinalizedEvent:
    """Metadata for a completed event. Consumed by the recorder/uploader."""
    start_ts: float
    end_ts: float
    duration: float
    trigger_labels: List[str]
    max_score: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
            "duration": round(self.duration, 2),
            "trigger_labels": list(self.trigger_labels),
            "max_score": round(self.max_score, 4),
        }


@dataclass
class UpdateResult:
    """What happened during a single update() pass."""
    state: str
    started: bool = False
    start_meta: Optional[Dict[str, Any]] = None
    finalized: Optional[FinalizedEvent] = None


class EventManager:
    def __init__(
        self,
        trigger_labels,
        start_frames: int = 3,
        end_seconds: float = 5.0,
        cooldown_seconds: float = 10.0,
        max_seconds: float = 60.0,
    ) -> None:
        self.trigger_labels = set(trigger_labels)
        self.start_frames = int(start_frames)
        self.end_seconds = float(end_seconds)
        self.cooldown_seconds = float(cooldown_seconds)
        self.max_seconds = float(max_seconds)

        self.state = IDLE
        self.last_event: Optional[FinalizedEvent] = None

        # working state
        self._consec = 0                       # consecutive trigger passes (IDLE)
        self._pending_labels: set = set()      # labels/score seen during buildup
        self._pending_max = 0.0
        self._event_start_ts: Optional[float] = None
        self._last_trigger_ts: Optional[float] = None
        self._labels_seen: set = set()
        self._max_score = 0.0
        self._cooldown_until: Optional[float] = None

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def update(self, ts: float, detections: List[Dict[str, Any]]) -> UpdateResult:
        """
        Feed one detection pass. `detections` is a list of dicts with at least
        'label' and 'score'. Returns an UpdateResult describing any transition
        so the caller can drive the recorder.
        """
        triggers = [d for d in detections if d.get("label") in self.trigger_labels]
        has_trigger = len(triggers) > 0

        result = UpdateResult(state=self.state)

        if self.state == IDLE:
            self._tick_idle(ts, triggers, has_trigger, result)
        elif self.state == RECORDING:
            self._tick_recording(ts, triggers, has_trigger, result)
        elif self.state == COOLDOWN:
            self._tick_cooldown(ts, triggers, has_trigger, result)

        result.state = self.state
        return result

    def status(self) -> Dict[str, Any]:
        return {
            "state": self.state,
            "last_event": self.last_event.to_dict() if self.last_event else None,
        }

    # ------------------------------------------------------------------
    # per-state handlers
    # ------------------------------------------------------------------
    def _tick_idle(self, ts, triggers, has_trigger, result) -> None:
        if has_trigger:
            # Accumulate across the buildup so the initial trigger frames count
            # toward the event's labels-seen / max-score.
            self._consec += 1
            self._pending_labels.update(d["label"] for d in triggers)
            self._pending_max = max(self._pending_max, max(d["score"] for d in triggers))
        else:
            self._consec = 0
            self._pending_labels = set()
            self._pending_max = 0.0

        if self._consec >= self.start_frames:
            self._begin(ts, triggers)
            result.started = True
            result.start_meta = {
                "start_ts": self._event_start_ts,
                "labels": sorted(self._labels_seen),
                "max_score": self._max_score,
            }

    def _tick_recording(self, ts, triggers, has_trigger, result) -> None:
        if has_trigger:
            self._last_trigger_ts = ts
            self._labels_seen.update(d["label"] for d in triggers)
            self._max_score = max(self._max_score, max(d["score"] for d in triggers))

        # Force-end to bound clip length, then immediately restart if activity
        # is still present. This keeps a single clip <= max_seconds.
        if ts - self._event_start_ts >= self.max_seconds:
            result.finalized = self._finalize(ts)
            if has_trigger:
                self._begin(ts, triggers)
                result.started = True
                result.start_meta = {
                    "start_ts": self._event_start_ts,
                    "labels": sorted(self._labels_seen),
                    "max_score": self._max_score,
                }
            else:
                self._enter_cooldown(ts)
            return

        # Normal end: no trigger for end_seconds (post-roll / linger).
        if self._last_trigger_ts is not None and (ts - self._last_trigger_ts) >= self.end_seconds:
            result.finalized = self._finalize(ts)
            self._enter_cooldown(ts)

    def _tick_cooldown(self, ts, triggers, has_trigger, result) -> None:
        if self._cooldown_until is not None and ts >= self._cooldown_until:
            self.state = IDLE
            self._cooldown_until = None
            self._consec = 1 if has_trigger else 0

    # ------------------------------------------------------------------
    # transitions
    # ------------------------------------------------------------------
    def _begin(self, ts, triggers) -> None:
        self.state = RECORDING
        self._event_start_ts = ts
        self._last_trigger_ts = ts
        # Seed from the buildup (which already includes this pass), then merge
        # this pass's triggers in case _begin is called outside the IDLE path
        # (force-end restart).
        self._labels_seen = set(self._pending_labels)
        self._labels_seen.update(d["label"] for d in triggers)
        self._max_score = max(
            self._pending_max,
            max((d["score"] for d in triggers), default=0.0),
        )
        self._consec = 0
        self._pending_labels = set()
        self._pending_max = 0.0

    def _finalize(self, ts) -> FinalizedEvent:
        fin = FinalizedEvent(
            start_ts=self._event_start_ts,
            end_ts=ts,
            duration=ts - self._event_start_ts,
            trigger_labels=sorted(self._labels_seen),
            max_score=self._max_score,
        )
        self.last_event = fin
        return fin

    def _enter_cooldown(self, ts) -> None:
        self.state = COOLDOWN
        self._cooldown_until = ts + self.cooldown_seconds
        self._event_start_ts = None
        self._last_trigger_ts = None
        self._labels_seen = set()
        self._max_score = 0.0

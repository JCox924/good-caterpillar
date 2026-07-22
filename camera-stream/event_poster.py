#!/usr/bin/env python3
"""
Backend event poster for the Coral camera (runs on its own thread).

This is the device -> backend link. Clips already stream to Azure Blob via
uploader.py; this module writes the matching rows to the Static Web App's
events API so the app can list events and resolve clips.

Lifecycle, mirroring the event state machine:
  * On IDLE->RECORDING (event start): POST {BACKEND_URL}/api/events with a fresh
    UUID eventId. The POST fires right away so the app sees the event as soon as
    motion starts (and for future push), before the clip exists.
  * On clip-upload confirmed: PATCH {BACKEND_URL}/api/events/{eventId} with the
    real clipBlobName the uploader used, plus endTs/duration. The uploader hands
    the blob name back via on_clip_uploaded().

Design notes:
  * All HTTP happens on this module's OWN worker thread, never the inference or
    uploader threads — a slow/hung backend must not stall recording or block the
    next clip upload. Callers only enqueue.
  * A single serial worker also guarantees the POST for an event is sent before
    its PATCH (a PATCH to a not-yet-created row would 404).
  * eventId is correlated from start to finalize by FinalizedEvent.start_ts,
    which is stable and unique per event (it flows unchanged from begin_event
    through to the uploaded clip). Force-end+restart gives the new event a
    distinct start_ts, so there's no collision.
  * Failures are logged, never raised. A backend hiccup at POST time still lets
    recording proceed; a hiccup at PATCH time leaves the clip in Blob (just
    unlinked in the app until a later event).
  * Uses only the stdlib (urllib) — no new device dependency.
"""
from __future__ import annotations

import json
import queue
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Dict, List, Optional


def _log(msg: str) -> None:
    print(f"[event_poster] {msg}", flush=True)


class EventPoster:
    def __init__(
        self,
        backend_url: Optional[str],
        api_key: Optional[str],
        device_id: str,
        timeout: float = 5.0,
        max_pending: int = 64,
    ) -> None:
        self.backend_url = (backend_url or "").rstrip("/")
        self.api_key = api_key
        self.device_id = device_id
        self.timeout = float(timeout)
        self.max_pending = int(max_pending)

        self._enabled = bool(self.backend_url and self.api_key)

        self._q: "queue.Queue" = queue.Queue()
        # start_ts -> {"eventId": str, "posted": bool}
        self._pending: Dict[float, Dict[str, Any]] = {}
        self._lock = threading.Lock()

        # stats (observability via /events)
        self.posts_ok = 0
        self.posts_failed = 0
        self.patches_ok = 0
        self.patches_failed = 0
        self.last_error: Optional[str] = None

        if not self._enabled:
            missing = [
                name for name, val in (
                    ("BACKEND_URL", self.backend_url),
                    ("BACKEND_API_KEY", self.api_key),
                ) if not val
            ]
            _log(f"DISABLED: missing required config: {', '.join(missing)}")

    # ------------------------------------------------------------------
    # public API (called from the inference / uploader threads)
    # ------------------------------------------------------------------
    def on_event_start(self, start_ts: float, labels: Optional[List[str]], max_score: float) -> str:
        """
        Event start: mint an eventId, remember it (keyed by start_ts), and queue
        the POST. Returns the eventId immediately; the network call runs on the
        worker thread so the caller (inference loop) never blocks.
        """
        event_id = str(uuid.uuid4())
        if not self._enabled:
            return event_id
        try:
            with self._lock:
                self._pending[start_ts] = {"eventId": event_id, "posted": False}
                self._evict_locked()
            self._q.put(("post", event_id, float(start_ts), list(labels or []), float(max_score or 0.0)))
        except Exception as e:  # never let bookkeeping crash the caller
            _log(f"on_event_start error: {e}")
        return event_id

    def on_clip_uploaded(self, finalized, clip_blob_name: str) -> None:
        """
        Clip-upload confirmed (called from the uploader thread): queue the PATCH
        carrying the real blob name. Correlated back to the start POST by
        finalized.start_ts.
        """
        if not self._enabled:
            return
        try:
            self._q.put((
                "patch",
                float(finalized.start_ts),
                float(finalized.end_ts),
                round(float(finalized.duration), 2),
                clip_blob_name,
            ))
        except Exception as e:
            _log(f"on_clip_uploaded error: {e}")

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "enabled": self._enabled,
                "backend_url": self.backend_url or None,
                "posts_ok": self.posts_ok,
                "posts_failed": self.posts_failed,
                "patches_ok": self.patches_ok,
                "patches_failed": self.patches_failed,
                "pending": len(self._pending),
                "last_error": self.last_error,
            }

    # ------------------------------------------------------------------
    # worker loop
    # ------------------------------------------------------------------
    def run(self) -> None:
        if self._enabled:
            _log(f"ready: {self.backend_url} (device {self.device_id})")
        while True:
            task = self._q.get()
            try:
                kind = task[0]
                if kind == "post":
                    self._do_post(task)
                elif kind == "patch":
                    self._do_patch(task)
            except Exception as e:  # a task must never kill the worker
                _log(f"worker error: {e}")
            finally:
                self._q.task_done()

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    def _do_post(self, task) -> None:
        _, event_id, start_ts, labels, max_score = task
        body = {
            "eventId": event_id,
            "deviceId": self.device_id,
            "startTs": start_ts,
            "labels": labels,
            "maxScore": max_score,
        }
        ok = self._send("POST", f"{self.backend_url}/api/events", body)
        with self._lock:
            if ok:
                self.posts_ok += 1
            else:
                self.posts_failed += 1
            rec = self._pending.get(start_ts)
            if rec is not None:
                rec["posted"] = ok

    def _do_patch(self, task) -> None:
        _, start_ts, end_ts, duration, clip_blob_name = task
        with self._lock:
            rec = self._pending.pop(start_ts, None)
        if rec is None:
            _log(f"no pending event for start_ts={start_ts}; skipping PATCH")
            return
        if not rec["posted"]:
            # The POST never landed, so the row doesn't exist — a PATCH would
            # just 404. The clip is still safely in Blob.
            _log(f"event {rec['eventId']} was not posted; skipping PATCH (clip still in Blob)")
            return

        event_id = rec["eventId"]
        url = f"{self.backend_url}/api/events/{urllib.parse.quote(event_id, safe='')}"
        body = {"endTs": end_ts, "duration": duration, "clipBlobName": clip_blob_name}
        ok = self._send("PATCH", url, body, extra_headers={"x-device-id": self.device_id})
        with self._lock:
            if ok:
                self.patches_ok += 1
            else:
                self.patches_failed += 1

    def _send(self, method: str, url: str, body: Dict[str, Any],
              extra_headers: Optional[Dict[str, str]] = None) -> bool:
        headers = {"Content-Type": "application/json", "x-device-key": self.api_key or ""}
        if extra_headers:
            headers.update(extra_headers)
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                code = getattr(resp, "status", None) or resp.getcode()
            _log(f"{method} {url} -> {code}")
            return True
        except urllib.error.HTTPError as e:
            _log(f"{method} {url} failed: HTTP {e.code} {e.reason}")
            with self._lock:
                self.last_error = f"{method} HTTP {e.code}"
            return False
        except Exception as e:
            _log(f"{method} {url} failed: {e}")
            with self._lock:
                self.last_error = f"{method}: {e}"
            return False

    def _evict_locked(self) -> None:
        """Bound the pending map: drop oldest if a clip never uploaded (empty
        clip dropped by the recorder) so its start entry would otherwise linger."""
        while len(self._pending) > self.max_pending:
            oldest = next(iter(self._pending))
            self._pending.pop(oldest, None)

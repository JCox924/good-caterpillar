#!/usr/bin/env python3
"""
Azure Blob uploader for finished clips (runs on its own thread).

  * Authenticates with a container-scoped SAS token (create+write). No account
    key, no connection string.
  * Consumes a queue of (path, FinalizedEvent). Each clip is streamed from a
    file handle so it never loads fully into RAM.
  * SAS is create+write only, so blobs are uploaded without overwrite.
  * On success the local clip is deleted. On failure: retry 3x with exponential
    backoff, then log and drop.
  * Pending clips on disk are capped (default 5) to protect the eMMC; the oldest
    are dropped when the cap is exceeded.
"""
from __future__ import annotations

import os
import queue
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional


def _log(msg: str) -> None:
    print(f"[uploader] {msg}", flush=True)


class Uploader:
    def __init__(
        self,
        account_url: Optional[str],
        container: str,
        sas_token: Optional[str],
        device_name: str,
        clips_dir: str = "/app/clips",
        max_pending: int = 5,
        max_retries: int = 3,
        on_uploaded: Optional[Callable[[Any, str], None]] = None,
    ) -> None:
        self.account_url = account_url
        self.container = container
        self.sas_token = sas_token
        self.device_name = device_name
        self.clips_dir = clips_dir
        self.max_pending = int(max_pending)
        self.max_retries = int(max_retries)
        # Called with (finalized, blob_name) after a clip is confirmed in Blob,
        # so the event poster can PATCH the row with the real clip path. Runs on
        # the uploader thread; the callback must not raise (it's guarded below).
        self._on_uploaded = on_uploaded

        self._q: "queue.Queue" = queue.Queue()
        self._client = None
        self._enabled = bool(account_url and container and sas_token)

        self._lock = threading.Lock()
        self.uploaded_count = 0
        self.last_status: Optional[str] = None
        self.last_error: Optional[str] = None

        if not self._enabled:
            missing = [
                name for name, val in (
                    ("AZURE_STORAGE_ACCOUNT_URL", account_url),
                    ("AZURE_STORAGE_CONTAINER", container),
                    ("AZURE_SAS_TOKEN", sas_token),
                ) if not val
            ]
            _log(f"DISABLED: missing required config: {', '.join(missing)}")

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def submit(self, path: str, finalized) -> None:
        """Queue a finished clip for upload, enforcing the on-disk cap first."""
        self._enforce_disk_cap()
        self._q.put((path, finalized))
        with self._lock:
            self.last_status = "queued"

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "enabled": self._enabled,
                "clips_uploaded": self.uploaded_count,
                "last_upload_status": self.last_status,
                "last_upload_error": self.last_error,
                "pending_queue_size": self._q.qsize(),
                "pending_on_disk": self._count_clips(),
                "container": self.container,
            }

    # ------------------------------------------------------------------
    # worker loop
    # ------------------------------------------------------------------
    def run(self) -> None:
        if self._enabled:
            try:
                self._init_client()
                _log(f"ready: {self.account_url}/{self.container}")
            except Exception as e:  # pragma: no cover - network/SDK dependent
                _log(f"CRITICAL: could not init ContainerClient: {e}")
                self._enabled = False
                with self._lock:
                    self.last_error = f"init failed: {e}"

        while True:
            path, finalized = self._q.get()
            try:
                if not self._enabled:
                    self._set_status("dropped", "uploader disabled (missing config)")
                    self._drop(path)
                    continue
                self._upload_with_retry(path, finalized)
            finally:
                self._q.task_done()

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    def _init_client(self) -> None:
        from azure.storage.blob import ContainerClient  # lazy import
        self._client = ContainerClient(
            account_url=self.account_url,
            container_name=self.container,
            credential=self.sas_token,
        )

    def _blob_name(self, finalized, ext: str) -> str:
        dt = datetime.fromtimestamp(finalized.start_ts, tz=timezone.utc)
        # Colons are legal in blob names but awkward in URLs; use a safe ISO.
        iso = dt.strftime("%Y-%m-%dT%H-%M-%SZ")
        labels = "-".join(finalized.trigger_labels) if finalized.trigger_labels else "none"
        return (
            f"{self.device_name}/{dt:%Y}/{dt:%m}/{dt:%d}/"
            f"{iso}_{labels}{ext}"
        )

    def _blob_metadata(self, finalized) -> Dict[str, str]:
        start = datetime.fromtimestamp(finalized.start_ts, tz=timezone.utc)
        end = datetime.fromtimestamp(finalized.end_ts, tz=timezone.utc)
        return {
            "device": self.device_name,
            "start": start.strftime("%Y-%m-%dT%H-%M-%SZ"),
            "end": end.strftime("%Y-%m-%dT%H-%M-%SZ"),
            "duration_s": f"{finalized.duration:.2f}",
            "trigger_labels": ",".join(finalized.trigger_labels),
            "max_score": f"{finalized.max_score:.4f}",
        }

    def _upload_with_retry(self, path: str, finalized) -> None:
        if not os.path.exists(path):
            self._set_status("dropped", f"clip vanished before upload: {path}")
            return

        from azure.storage.blob import ContentSettings  # lazy import

        ext = os.path.splitext(path)[1] or ".mp4"
        blob_name = self._blob_name(finalized, ext)
        metadata = self._blob_metadata(finalized)
        # Tag the blob so browsers play it inline in a <video> element; without
        # this the blob defaults to application/octet-stream and is treated as
        # a download. Applies to new clips only.
        content_settings = ContentSettings(content_type="video/mp4")

        delay = 1.0
        for attempt in range(1, self.max_retries + 1):
            try:
                with open(path, "rb") as fh:
                    # SAS is create+write scoped -> no overwrite.
                    self._client.upload_blob(
                        name=blob_name,
                        data=fh,
                        metadata=metadata,
                        content_settings=content_settings,
                    )
                with self._lock:
                    self.uploaded_count += 1
                    self.last_status = "ok"
                    self.last_error = None
                _log(f"uploaded {blob_name} (attempt {attempt})")
                # Hand the confirmed blob path back so the event poster can link
                # it to the row. Guarded: a poster hiccup must not affect upload.
                if self._on_uploaded is not None:
                    try:
                        self._on_uploaded(finalized, blob_name)
                    except Exception as e:
                        _log(f"on_uploaded callback error: {e}")
                self._drop(path)
                return
            except Exception as e:
                _log(f"upload attempt {attempt}/{self.max_retries} failed for "
                     f"{blob_name}: {e}")
                with self._lock:
                    self.last_error = str(e)
                if attempt < self.max_retries:
                    time.sleep(delay)
                    delay *= 2

        self._set_status("failed", f"gave up after {self.max_retries} attempts")
        self._drop(path)

    def _set_status(self, status: str, error: Optional[str]) -> None:
        with self._lock:
            self.last_status = status
            if error is not None:
                self.last_error = error
        _log(f"{status}: {error}" if error else status)

    def _drop(self, path: str) -> None:
        try:
            if path and os.path.exists(path):
                os.remove(path)
        except OSError as e:
            _log(f"could not remove {path}: {e}")

    def _list_clips(self):
        try:
            entries = [
                os.path.join(self.clips_dir, f)
                for f in os.listdir(self.clips_dir)
                if f.startswith("clip_")
            ]
        except OSError:
            return []
        entries.sort(key=lambda p: os.path.getmtime(p))  # oldest first
        return entries

    def _count_clips(self) -> int:
        return len(self._list_clips())

    def _enforce_disk_cap(self) -> None:
        """Drop oldest clips so no more than max_pending sit on disk.

        Called from submit() after the recorder has already written the new
        clip, so the new (newest) clip is counted and never the one dropped.
        """
        clips = self._list_clips()
        while len(clips) > self.max_pending:
            oldest = clips.pop(0)
            _log(f"disk cap ({self.max_pending}) exceeded, dropping oldest: {oldest}")
            self._drop(oldest)
            with self._lock:
                self.last_status = "dropped_oldest"

#!/usr/bin/env python3
from __future__ import annotations

import os
import time
import threading
import subprocess
import numpy as np
from PIL import Image
from typing import Any, Dict, List, Optional
from pycoral.utils import edgetpu
from pycoral.adapters import common, detect
from flask import Flask, Response, jsonify, render_template, request

from events import EventManager
from event_poster import EventPoster
from recorder import Recorder
from tracker import Tracker
from uploader import Uploader

# -----------------------------
# Config
# -----------------------------
DEVICE_NAME = os.getenv("DEVICE_NAME", os.getenv("BALENA_DEVICE_NAME_AT_INIT", "coral"))
PORT = int(os.getenv("PORT", "8080"))

ENABLE_CAMERA = os.getenv("ENABLE_CAMERA", "1") == "1"
ENABLE_INFERENCE = os.getenv("ENABLE_INFERENCE", "0") == "1"  # start OFF until proven stable

CAMERA_DEVICE = os.getenv("CAMERA_DEVICE", "/dev/video0")
FRAME_WIDTH = int(os.getenv("FRAME_WIDTH", "640"))
FRAME_HEIGHT = int(os.getenv("FRAME_HEIGHT", "480"))
FPS_TARGET = int(os.getenv("FPS", "15"))
JPEG_QUALITY = int(os.getenv("JPEG_QUALITY", "80"))

MODEL_PATH = os.getenv("MODEL_PATH", "/app/models/test_model.tflite")
LABELS_PATH = os.getenv("LABELS_PATH", "/app/models/labels.txt")
SCORE_THRESH = float(os.getenv("SCORE_THRESH", "0.5"))
INFER_EVERY_MS = int(os.getenv("INFER_EVERY_MS", "400"))

# The Coral MIPI-CSI sensor mounts portrait, so raw frames are rotated 90deg.
# Rotate in the capture path so both the MJPEG stream and the recorder get
# upright frames. Configurable so the direction can be verified without a
# code change: cw | ccw | 180 | none.
FRAME_ROTATION = os.getenv("FRAME_ROTATION", "ccw").strip().lower()

# -----------------------------
# Event / recording / upload config
# -----------------------------
TRIGGER_LABELS = [
    s.strip() for s in os.getenv("TRIGGER_LABELS", "person,car,truck,bicycle").split(",")
    if s.strip()
]
EVENT_START_FRAMES = int(os.getenv("EVENT_START_FRAMES", "3"))
EVENT_END_SECONDS = float(os.getenv("EVENT_END_SECONDS", "5"))
EVENT_COOLDOWN_SECONDS = float(os.getenv("EVENT_COOLDOWN_SECONDS", "10"))
EVENT_MAX_SECONDS = float(os.getenv("EVENT_MAX_SECONDS", "60"))

# -----------------------------
# Motion gating config
# -----------------------------
# The event trigger is gated on motion, not mere presence: a stationary trigger
# object (parked car, trash can) must not generate repeated clips. All tunable
# as balena device variables without a rebuild.
MOTION_THRESHOLD = float(os.getenv("MOTION_THRESHOLD", "0.04"))
MOTION_WINDOW_SECONDS = float(os.getenv("MOTION_WINDOW_SECONDS", "1.5"))
TRACK_IOU_MATCH = float(os.getenv("TRACK_IOU_MATCH", "0.3"))
TRACK_TTL_SECONDS = float(os.getenv("TRACK_TTL_SECONDS", "2.0"))

PREROLL_SECONDS = float(os.getenv("PREROLL_SECONDS", "3"))
CLIP_FPS = int(os.getenv("CLIP_FPS", "15"))
CLIPS_DIR = os.getenv("CLIPS_DIR", "/app/clips")

ENABLE_RECORDING = os.getenv("ENABLE_RECORDING", "1") == "1"

# The three AZURE_* vars have NO defaults; the app logs a clear error if any is
# missing (fall back to BLOB_SAS_TOKEN, the name used in the local .env).
AZURE_STORAGE_ACCOUNT_URL = os.getenv("AZURE_STORAGE_ACCOUNT_URL")
AZURE_STORAGE_CONTAINER = os.getenv("AZURE_STORAGE_CONTAINER", "clips")
AZURE_SAS_TOKEN = os.getenv("AZURE_SAS_TOKEN") or os.getenv("BLOB_SAS_TOKEN")

for _name, _val in (
    ("AZURE_STORAGE_ACCOUNT_URL", AZURE_STORAGE_ACCOUNT_URL),
    ("AZURE_STORAGE_CONTAINER", AZURE_STORAGE_CONTAINER),
    ("AZURE_SAS_TOKEN", AZURE_SAS_TOKEN),
):
    if not _val:
        print(f"CONFIG ERROR: required env var {_name} is not set — "
              f"uploads will be disabled.")

# -----------------------------
# Backend events API (device -> Static Web App)
# -----------------------------
# BACKEND_URL: deployed SWA base URL, e.g. https://<name>.azurestaticapps.net
# BACKEND_API_KEY: must match DEVICE_INGEST_KEY in the SWA Application settings.
# Missing either disables posting (the poster logs it); recording still works.
BACKEND_URL = os.getenv("BACKEND_URL")
BACKEND_API_KEY = os.getenv("BACKEND_API_KEY")
BACKEND_TIMEOUT = float(os.getenv("BACKEND_TIMEOUT", "5"))

# -----------------------------
# Shared state
# -----------------------------
_lock = threading.Lock()
_err: str = ""

_latest_frame_bgr: Optional[Any] = None
_latest_jpeg: Optional[bytes] = None
_last_frame_ts: float = 0.0
_fps_measured: float = 0.0
_frames: int = 0

_det_state: Dict[str, Any] = {"ts": 0.0, "fps_infer": 0.0, "detections": []}

# lifecycle guards
_start_lock = threading.Lock()
_started = False
_camera_thread_started = False
_infer_thread_started = False
_recording_threads_started = False


def _get_latest_jpeg() -> Optional[bytes]:
    with _lock:
        return _latest_jpeg


# event / recording / upload components (single instances, wired in infer worker)
# Poster is constructed first so the uploader can hand confirmed blob names back
# to it via the on_uploaded callback (for the finalize PATCH).
_poster = EventPoster(
    backend_url=BACKEND_URL,
    api_key=BACKEND_API_KEY,
    device_id=DEVICE_NAME,
    timeout=BACKEND_TIMEOUT,
)
_uploader = Uploader(
    account_url=AZURE_STORAGE_ACCOUNT_URL,
    container=AZURE_STORAGE_CONTAINER,
    sas_token=AZURE_SAS_TOKEN,
    device_name=DEVICE_NAME,
    clips_dir=CLIPS_DIR,
    on_uploaded=_poster.on_clip_uploaded,
)
_recorder = Recorder(
    get_latest_jpeg=_get_latest_jpeg,
    uploader=_uploader,
    clips_dir=CLIPS_DIR,
    preroll_seconds=PREROLL_SECONDS,
    clip_fps=CLIP_FPS,
)
_event_mgr = EventManager(
    trigger_labels=TRIGGER_LABELS,
    start_frames=EVENT_START_FRAMES,
    end_seconds=EVENT_END_SECONDS,
    cooldown_seconds=EVENT_COOLDOWN_SECONDS,
    max_seconds=EVENT_MAX_SECONDS,
)
# Motion gate feeding the state machine's trigger-presence signal.
_tracker = Tracker(
    trigger_labels=TRIGGER_LABELS,
    iou_match=TRACK_IOU_MATCH,
    ttl_seconds=TRACK_TTL_SECONDS,
    motion_window_seconds=MOTION_WINDOW_SECONDS,
    motion_threshold=MOTION_THRESHOLD,
)

# native modules / inference globals (lazy)
_cv2 = None
_np = None
_pil_Image = None

_interpreter = None
_labels: Dict[int, str] = {}

app = Flask(__name__)

print("--- Initializing Coral Edge TPU ---")

try:
    # 1. Force use of the confirmed PCIe device
    # list_edge_tpus()[0] on a Dev Board is almost always {'type': 'pci', 'path': '/dev/apex_0'}
    interpreter = edgetpu.make_interpreter(MODEL_PATH, device='pci:0')
    interpreter.allocate_tensors()

    # 2. Warm-up inference
    # We feed a blank image to the TPU to initialize the memory mapping
    _, height, width, _ = interpreter.get_input_details()[0]['shape']
    print(f"TPU Model loaded. Input size: {width}x{height}")

    # Create a dummy image (zeros)
    dummy_input = np.zeros((height, width, 3), dtype=np.uint8)
    common.set_input(interpreter, dummy_input)

    print("Performing warm-up inference...")
    start_time = time.perf_counter()
    interpreter.invoke()
    stop_time = time.perf_counter()

    print(f"Warm-up successful! Inference time: {(stop_time - start_time) * 1000:.2f}ms")

except Exception as e:
    print(f"CRITICAL ERROR: Could not initialize TPU: {e}")
    # In a production environment, you might want to exit(1) here
    # to let Balena restart the container.
    interpreter = None


def _set_err(msg: str) -> None:
    global _err
    with _lock:
        _err = msg


def _get_err() -> str:
    with _lock:
        return _err


def _lazy_import_camera_deps() -> None:
    global _cv2, _np
    if _cv2 is not None and _np is not None:
        return
    import cv2  # type: ignore
    import numpy as np  # type: ignore
    _cv2, _np = cv2, np


def _lazy_import_pil() -> None:
    global _pil_Image
    if _pil_Image is not None:
        return
    from PIL import Image  # type: ignore
    _pil_Image = Image


def _load_labels(path: str) -> Dict[int, str]:
    labels: Dict[int, str] = {}
    with open(path, "r", encoding="utf-8") as f:
        for i, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            parts = line.split(maxsplit=1)
            if len(parts) == 2 and parts[0].isdigit():
                labels[int(parts[0])] = parts[1]
            else:
                labels[i] = line
    return labels


def _open_camera():
    _lazy_import_camera_deps()
    cv2 = _cv2

    cap = cv2.VideoCapture(CAMERA_DEVICE, cv2.CAP_V4L2)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open camera device {CAMERA_DEVICE}")

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, FRAME_WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, FRAME_HEIGHT)
    cap.set(cv2.CAP_PROP_FPS, FPS_TARGET)

    return cap


def _encode_jpeg(frame_bgr) -> bytes:
    _lazy_import_camera_deps()
    cv2 = _cv2
    ok, jpg = cv2.imencode(".jpg", frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
    if not ok:
        raise RuntimeError("cv2.imencode failed")
    return jpg.tobytes()


def _rotate_upright(frame):
    """
    The CSI sensor mounts portrait, so raw frames arrive rotated 90deg. Rotate
    here in the capture path so the stream, inference, and recorder all consume
    upright frames. Direction is env-configurable (verify against the real feed).
    """
    if FRAME_ROTATION in ("none", "", "0"):
        return frame
    cv2 = _cv2
    if FRAME_ROTATION in ("cw", "90", "90cw", "clockwise"):
        return cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
    if FRAME_ROTATION in ("ccw", "270", "90ccw", "counterclockwise"):
        return cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
    if FRAME_ROTATION in ("180", "flip"):
        return cv2.rotate(frame, cv2.ROTATE_180)
    return frame


def _camera_worker() -> None:
    global _latest_frame_bgr, _latest_jpeg, _last_frame_ts, _fps_measured, _frames

    try:
        cap = _open_camera()
    except Exception as e:
        _set_err(str(e))
        return

    t0 = time.time()
    n = 0

    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            _set_err("Camera read failed")
            time.sleep(0.2)
            continue

        # Rotate upright before anything else consumes the frame.
        frame = _rotate_upright(frame)

        try:
            jpeg = _encode_jpeg(frame)
        except Exception as e:
            _set_err(f"JPEG encode failed: {e}")
            time.sleep(0.1)
            continue

        n += 1
        now = time.time()
        fps = n / max(1e-6, (now - t0))

        with _lock:
            _latest_frame_bgr = frame
            _latest_jpeg = jpeg
            _last_frame_ts = now
            _fps_measured = fps
            _frames = n
            _err = ""

        time.sleep(0.001)


def _init_inference_pycoral() -> None:
    """
    Initialize EdgeTPU interpreter via PyCoral.
    This avoids constructing a raw tflite_runtime Interpreter with delegate,
    which is where you were segfaulting.
    """
    global _interpreter, _labels
    if _interpreter is not None:
        return

    _lazy_import_pil()
    _labels = _load_labels(LABELS_PATH)

    # PyCoral imports (lazy)
    from pycoral.utils.edgetpu import make_interpreter  # type: ignore

    interp = make_interpreter(MODEL_PATH)
    interp.allocate_tensors()
    _interpreter = interp


def _infer_worker() -> None:
    global _det_state

    try:
        _init_inference_pycoral()
    except Exception as e:
        _set_err(f"Inference init failed: {e}")
        return

    # PyCoral adapters
    from pycoral.adapters import common, detect  # type: ignore

    interp = _interpreter
    input_w, input_h = common.input_size(interp)

    t0 = time.time()
    n = 0

    while True:
        time.sleep(INFER_EVERY_MS / 1000.0)

        with _lock:
            frame = None if _latest_frame_bgr is None else _latest_frame_bgr.copy()

        if frame is None:
            continue

        _lazy_import_camera_deps()
        cv2 = _cv2

        # Convert BGR -> RGB PIL Image resized to model input
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        pil = _pil_Image.fromarray(rgb).resize((input_w, input_h))

        # Set input and invoke
        common.set_input(interp, pil)
        interp.invoke()

        # get_objects gives bbox in input-image coords (scaled to input size)
        objs = detect.get_objects(interp, SCORE_THRESH)

        H, W = frame.shape[:2]
        dets: List[Dict[str, Any]] = []
        for o in objs:
            # o.bbox: xmin, ymin, xmax, ymax in input-space
            # scale back to original frame space
            x1 = int(max(0, min(W - 1, o.bbox.xmin * W / input_w)))
            y1 = int(max(0, min(H - 1, o.bbox.ymin * H / input_h)))
            x2 = int(max(0, min(W - 1, o.bbox.xmax * W / input_w)))
            y2 = int(max(0, min(H - 1, o.bbox.ymax * H / input_h)))

            cls = int(o.id)
            dets.append({
                "label": _labels.get(cls, str(cls)),
                "class_id": cls,
                "score": round(float(o.score), 4),
                "bbox": [x1, y1, x2, y2],
            })

        n += 1
        now = time.time()
        fps_infer = n / max(1e-6, (now - t0))

        with _lock:
            _det_state = {"ts": now, "fps_infer": round(fps_infer, 2), "detections": dets}
            _err = ""

        # Motion gate: update per-object tracks and classify each as moving or
        # stationary. This runs regardless of ENABLE_RECORDING so /events stays
        # observable. The state machine is then driven off *moving* triggers
        # only, not mere presence.
        _tracker.update(now, dets, W)
        active_dets = _tracker.active_trigger_detections()

        # Drive the event state machine off the gated (moving-trigger) signal,
        # then translate any transition into recorder commands. Handle finalize
        # before start so a force-end+restart closes the old clip before opening
        # the new one.
        if ENABLE_RECORDING:
            try:
                result = _event_mgr.update(now, active_dets)
                if result.finalized is not None:
                    _recorder.end_event(result.finalized)
                if result.started:
                    meta = result.start_meta or {}
                    # POST the event start immediately (non-blocking: the poster
                    # only enqueues). The matching PATCH fires later, after the
                    # uploader confirms the clip, via _poster.on_clip_uploaded.
                    _poster.on_event_start(
                        start_ts=meta.get("start_ts", now),
                        labels=meta.get("labels", []),
                        max_score=meta.get("max_score", 0.0),
                    )
                    _recorder.begin_event(meta)
            except Exception as e:
                _set_err(f"Event manager error: {e}")


def _start_workers_impl() -> None:
    global _camera_thread_started, _infer_thread_started

    if ENABLE_CAMERA and not _camera_thread_started:
        threading.Thread(target=_camera_worker, daemon=True).start()
        _camera_thread_started = True

    if ENABLE_INFERENCE and not _infer_thread_started:
        threading.Thread(target=_infer_worker, daemon=True).start()
        _infer_thread_started = True

    global _recording_threads_started
    if ENABLE_RECORDING and not _recording_threads_started:
        threading.Thread(target=_uploader.run, daemon=True).start()
        threading.Thread(target=_recorder.run, daemon=True).start()
        threading.Thread(target=_poster.run, daemon=True).start()
        _recording_threads_started = True


@app.before_request
def _ensure_started():
    global _started
    if _started:
        return
    with _start_lock:
        if _started:
            return
        _start_workers_impl()
        _started = True


# -----------------------------
# Routes
# -----------------------------
@app.get("/")
def index():
    return render_template(
        "index.html",
        device=DEVICE_NAME,
        width=FRAME_WIDTH,
        height=FRAME_HEIGHT,
        fps_target=FPS_TARGET,
    )


@app.route('/detect', methods=['POST'])
def run_detection():
    if not interpreter:
        return jsonify({"error": "TPU not initialized"}), 500

    if 'image' not in request.files:
        return jsonify({"error": "No image uploaded"}), 400

    # Load and preprocess image
    file = request.files['image']
    img = Image.open(file.stream).convert('RGB')

    # Resize image while keeping aspect ratio (required by pycoral)
    _, height, width, _ = interpreter.get_input_details()[0]['shape']
    resized_img = img.resize((width, height), Image.ANTIALIAS)

    # Run Inference
    common.set_input(interpreter, resized_img)
    interpreter.invoke()

    # Process Results
    objs = detect.get_objects(interpreter, THRESHOLD)

    results = []
    for obj in objs:
        results.append({
            "id": int(obj.id),
            "score": float(obj.score),
            "bbox": [int(obj.bbox.xmin), int(obj.bbox.ymin), int(obj.bbox.xmax), int(obj.bbox.ymax)]
        })

    return jsonify({"detections": results})


@app.get("/health")
def health():
    with _lock:
        age = (time.time() - _last_frame_ts) if _last_frame_ts else None
        return jsonify({
            "ok": True if (not ENABLE_CAMERA or _latest_jpeg is not None) else False,
            "device": DEVICE_NAME,
            "enable_camera": ENABLE_CAMERA,
            "enable_inference": ENABLE_INFERENCE,
            "fps_measured": round(_fps_measured, 2) if _fps_measured else 0.0,
            "frames": _frames,
            "last_frame_age_s": round(age, 2) if age is not None else None,
            "error": _err or None,
        })


@app.get("/video_feed")
def video_feed():
    if not ENABLE_CAMERA:
        return Response("Camera disabled\n", mimetype="text/plain", status=503)

    def gen():
        while True:
            with _lock:
                jpeg = _latest_jpeg

            if jpeg is None:
                time.sleep(0.1)
                continue

            # Standard MJPEG format: boundary, headers, image data, boundary end
            yield (b'--frame\r\n'
                   b'Content-Type: image/jpeg\r\n\r\n' + jpeg + b'\r\n')

            # Slow down the loop slightly to prevent CPU pinning
            time.sleep(1 / FPS_TARGET)

    return Response(
        gen(),
        mimetype="multipart/x-mixed-replace; boundary=frame"
    )


@app.get("/snapshot.jpg")
def snapshot():
    if not ENABLE_CAMERA:
        return Response("Camera disabled\n", mimetype="text/plain", status=503)

    with _lock:
        jpeg = _latest_jpeg
    if jpeg is None:
        return Response("No frame yet\n", mimetype="text/plain", status=503)

    return Response(jpeg, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/detections")
def detections():
    with _lock:
        if not ENABLE_INFERENCE:
            return jsonify({"ts": time.time(), "fps_infer": 0.0, "detections": []})
        return jsonify(_det_state)


@app.get("/events")
def events():
    """
    Observability for the event/recording/upload layer — how we verify the
    pipeline without watching the Azure portal.
    """
    ev = _event_mgr.status()
    rec = _recorder.status()
    up = _uploader.status()
    trk = _tracker.status()
    post = _poster.status()
    return jsonify({
        "enable_recording": ENABLE_RECORDING,
        "state": ev["state"],
        "last_event": ev["last_event"],
        "motion_active": trk["motion_active"],
        "tracks": trk["tracks"],
        "recording": rec["recording"],
        "codec": rec["codec"],
        "buffered_preroll_frames": rec["buffered_preroll_frames"],
        "clips_uploaded": up["clips_uploaded"],
        "last_upload_status": up["last_upload_status"],
        "last_upload_error": up["last_upload_error"],
        "pending_queue_size": up["pending_queue_size"],
        "pending_on_disk": up["pending_on_disk"],
        "uploader_enabled": up["enabled"],
        "backend_enabled": post["enabled"],
        "backend_posts_ok": post["posts_ok"],
        "backend_posts_failed": post["posts_failed"],
        "backend_patches_ok": post["patches_ok"],
        "backend_patches_failed": post["patches_failed"],
        "backend_pending": post["pending"],
        "backend_last_error": post["last_error"],
        "trigger_labels": TRIGGER_LABELS,
    })


@app.get("/infer_status")
def infer_status():
    with _lock:
        return jsonify({
            "enable_inference": ENABLE_INFERENCE,
            "tpu_interpreter_ready": _interpreter is not None,
            "labels_loaded": bool(_labels),
            "model_path": MODEL_PATH,
            "labels_path": LABELS_PATH,
            "error": _err or None,
        })


# -----------------------------
# Diagnostic endpoints (subprocess-safe)
# -----------------------------
@app.get("/diag_cpu_tflite")
def diag_cpu_tflite():
    """
    CPU-only TFLite constructor sanity check (should never segfault).
    """
    code = (
        "import os\n"
        "print('PY', os.sys.version)\n"
        "import numpy as np\n"
        "print('NUMPY', np.__version__)\n"
        "from tflite_runtime.interpreter import Interpreter\n"
        "i = Interpreter(model_path='/app/models/detect.tflite')\n"
        "print('CPU_INTERPRETER_CREATED_OK')\n"
        "i.allocate_tensors()\n"
        "print('CPU_ALLOCATE_OK')\n"
    )
    p = subprocess.run(["python", "-c", code], capture_output=True, text=True)
    return jsonify({"returncode": p.returncode, "stdout": p.stdout, "stderr": p.stderr})


@app.get("/diag_pycoral")
def diag_pycoral():
    """
    PyCoral EdgeTPU constructor sanity check.
    If this still segfaults, the issue is at the system/libedgetpu level.
    """
    code = (
        "import os\n"
        "print('PY', os.sys.version)\n"
        "import numpy as np\n"
        "print('NUMPY', np.__version__)\n"
        "from pycoral.utils.edgetpu import make_interpreter\n"
        "i = make_interpreter('/app/models/detect.tflite')\n"
        "print('PYCORAL_INTERPRETER_CREATED_OK')\n"
        "i.allocate_tensors()\n"
        "print('PYCORAL_ALLOCATE_OK')\n"
    )
    p = subprocess.run(["python3", "-c", code], capture_output=True, text=True)
    return jsonify({"returncode": p.returncode, "stdout": p.stdout, "stderr": p.stderr})


@app.get("/routes")
def routes():
    return Response(
        "\n".join(sorted({str(r) for r in app.url_map.iter_rules()})) + "\n",
        mimetype="text/plain",
    )



if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT, debug=False)

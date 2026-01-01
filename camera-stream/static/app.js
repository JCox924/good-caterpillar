const statusDot = document.getElementById("statusDot");
const fpsMeasured = document.getElementById("fpsMeasured");
const ageEl = document.getElementById("age");
const errPill = document.getElementById("errPill");

const streamImg = document.getElementById("stream");
const overlay = document.getElementById("overlay");
const ctx = overlay.getContext("2d");

const pollRateHealthSel = document.getElementById("pollRateHealth");
const pollRateDet = document.getElementById("pollRateDet");

const toggleOverlay = document.getElementById("toggleOverlay");
const toggleLabels = document.getElementById("toggleLabels");
const btnClear = document.getElementById("btnClear");

let healthTimer = null;
let detTimer = null;
let lastDetections = [];

// -------------------- Health --------------------
function setStatus(ok) {
  if (ok) {
    statusDot.style.background = "var(--good)";
    statusDot.style.boxShadow = "0 0 0 4px rgba(46,204,113,.15)";
  } else {
    statusDot.style.background = "var(--bad)";
    statusDot.style.boxShadow = "0 0 0 4px rgba(255,90,95,.15)";
  }
}

async function pollHealth() {
  try {
    const res = await fetch("/health", { cache: "no-store" });
    const data = await res.json();

    setStatus(Boolean(data.ok));
    fpsMeasured.textContent = data.fps_measured ?? "--";
    ageEl.textContent = data.last_frame_age_s ?? "--";

    if (data.error) {
      errPill.hidden = false;
      errPill.textContent = data.error;
    } else {
      errPill.hidden = true;
      errPill.textContent = "";
    }
  } catch (e) {
    setStatus(false);
    errPill.hidden = false;
    errPill.textContent = "Health check failed";
  }
}

// -------------------- Overlay --------------------
function resizeOverlayToImage() {
  const rect = streamImg.getBoundingClientRect();
  const w = Math.max(1, Math.floor(rect.width));
  const h = Math.max(1, Math.floor(rect.height));
  if (overlay.width !== w || overlay.height !== h) {
    overlay.width = w;
    overlay.height = h;
  }
}

function clearOverlay() {
  ctx.clearRect(0, 0, overlay.width, overlay.height);
}

function drawDetections(dets) {
  if (!toggleOverlay?.checked) {
    clearOverlay();
    return;
  }

  resizeOverlayToImage();
  clearOverlay();

  if (!streamImg.naturalWidth || !streamImg.naturalHeight) return;

  const sx = overlay.width / streamImg.naturalWidth;
  const sy = overlay.height / streamImg.naturalHeight;

  ctx.lineWidth = Math.max(2, Math.round(Math.min(overlay.width, overlay.height) / 300));
  ctx.font = `${Math.max(12, Math.round(Math.min(overlay.width, overlay.height) / 35))}px ui-sans-serif, system-ui`;

  for (const d of dets) {
    if (!d?.bbox || d.bbox.length !== 4) continue;

    const [x1, y1, x2, y2] = d.bbox;
    const x = x1 * sx;
    const y = y1 * sy;
    const w = (x2 - x1) * sx;
    const h = (y2 - y1) * sy;

    ctx.strokeStyle = "rgba(46, 204, 113, 0.95)";
    ctx.strokeRect(x, y, w, h);

    if (toggleLabels?.checked) {
      const label = `${d.label ?? d.class_id ?? "obj"} ${(d.score ?? 0).toFixed(2)}`;

      const padX = 6, padY = 4;
      const textW = ctx.measureText(label).width;
      const textH = parseInt(ctx.font, 10);

      const bx = x;
      const by = Math.max(0, y - (textH + padY * 2));

      ctx.fillStyle = "rgba(10, 14, 22, 0.75)";
      ctx.fillRect(bx, by, textW + padX * 2, textH + padY * 2);

      ctx.fillStyle = "rgba(230, 237, 243, 0.95)";
      ctx.fillText(label, bx + padX, by + textH + padY - 2);
    }
  }
}

async function pollDetections() {
  try {
    const res = await fetch("/detections", { cache: "no-store" });
    if (!res.ok) throw new Error("detections fetch failed");
    const data = await res.json();
    lastDetections = Array.isArray(data.detections) ? data.detections : [];
    drawDetections(lastDetections);
  } catch (e) {
    clearOverlay();
  }
}

// -------------------- Timers --------------------
function restartTimers() {
  const ms = parseInt(pollRateDet?.value, 10) || 400;

  if (healthTimer) clearInterval(healthTimer);
  if (detTimer) clearInterval(detTimer);

  healthTimer = setInterval(pollHealth, ms);
  detTimer = setInterval(pollDetections, ms);

  pollHealth();
  pollDetections();
}

// -------------------- Buttons --------------------
document.getElementById("btnRefresh")?.addEventListener("click", () => {
  streamImg.src = "/video_feed?t=" + Date.now();
});

document.getElementById("btnSnapshot")?.addEventListener("click", () => {
  const url = "/snapshot.jpg?t=" + Date.now();
  const a = document.createElement("a");
  a.href = url;
  a.download = "snapshot.jpg";
  document.body.appendChild(a);
  a.click();
  a.remove();
});

document.getElementById("btnFullscreen")?.addEventListener("click", () => {
  const el = document.querySelector(".videoCard");
  if (!document.fullscreenElement) el?.requestFullscreen?.();
  else document.exitFullscreen?.();
});

btnClear?.addEventListener("click", () => {
  lastDetections = [];
  clearOverlay();
});

// Redraw on layout changes
window.addEventListener("resize", () => drawDetections(lastDetections));
document.addEventListener("fullscreenchange", () => drawDetections(lastDetections));
streamImg.addEventListener("load", () => drawDetections(lastDetections));

toggleOverlay?.addEventListener("change", () => drawDetections(lastDetections));
toggleLabels?.addEventListener("change", () => drawDetections(lastDetections));

pollRateDet?.addEventListener("change", restartTimers);

// Start
restartTimers();

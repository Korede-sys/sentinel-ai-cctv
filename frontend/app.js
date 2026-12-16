const API_BASE = window.CCTV_API_BASE || "http://localhost:8000";
let token = localStorage.getItem("cctv_token") || null;
let liveInterval = null;
let cameras = [];
let currentCameraId = localStorage.getItem("cctv_current_camera") || null;

const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const headers = options.headers || {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(`${API_BASE}${path}`, { ...options, headers });
  if (res.status === 401) {
    logout();
    throw new Error("Session expired, please log in again.");
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Request failed (${res.status})`);
  }
  const contentType = res.headers.get("content-type") || "";
  return contentType.includes("application/json") ? res.json() : res;
}

function logout() {
  token = null;
  localStorage.removeItem("cctv_token");
  stopLivePolling();
  $("app-shell").classList.add("hidden");
  $("auth-screen").classList.remove("hidden");
}

async function initAuthScreen() {
  const status = await fetch(`${API_BASE}/api/auth/status`).then((r) => r.json());
  if (!status.owner_configured) {
    $("auth-msg").textContent = "First time setup — choose an owner password to secure this camera system.";
  } else {
    $("auth-msg").textContent = "Enter your password to continue.";
  }
  $("auth-submit").onclick = async () => {
    const password = $("auth-password").value;
    $("auth-error").textContent = "";
    try {
      if (!status.owner_configured) {
        await api("/api/auth/setup", { method: "POST", body: JSON.stringify({ password }) });
      }
      const result = await api("/api/auth/login", { method: "POST", body: JSON.stringify({ password }) });
      token = result.access_token;
      localStorage.setItem("cctv_token", token);
      showMainScreen();
    } catch (e) {
      $("auth-error").textContent = e.message;
    }
  };
}

async function showMainScreen() {
  $("auth-screen").classList.add("hidden");
  $("app-shell").classList.remove("hidden");
  initNav();
  initClock();
  await refreshCameras();
  refreshEvents();
  refreshRules();
  refreshAlerts();
  refreshZones();
  setInterval(refreshAlerts, 8000);
  setInterval(refreshCameras, 10000);
  initPush();
}

// ---------- Push notifications (Firebase Cloud Messaging) ----------

let firebaseConfig = null;

async function initPush() {
  try {
    const res = await fetch("/firebase-config.json");
    if (!res.ok) return;
    firebaseConfig = await res.json();
  } catch (e) { return; }

  if (!firebaseConfig || !firebaseConfig.apiKey) {
    return; // not configured yet — see frontend/firebase-config.json
  }
  if (!("Notification" in window) || !("serviceWorker" in navigator)) {
    return; // unsupported browser
  }

  const btn = $("enable-push-btn");
  if (Notification.permission === "granted") {
    await registerForPush();
  } else if (Notification.permission !== "denied") {
    btn.classList.remove("hidden");
    btn.onclick = async () => {
      const perm = await Notification.requestPermission();
      if (perm === "granted") {
        await registerForPush();
        btn.classList.add("hidden");
      } else {
        alert("Notifications were blocked — you can re-enable them in your browser's site settings.");
      }
    };
  }
}

async function registerForPush() {
  try {
    const app = firebase.initializeApp(firebaseConfig);
    const messaging = firebase.messaging(app);
    const registration = await navigator.serviceWorker.register("/firebase-messaging-sw.js");
    const token = await messaging.getToken({ vapidKey: firebaseConfig.vapidKey, serviceWorkerRegistration: registration });
    if (token) {
      await api("/api/push/register", { method: "POST", body: JSON.stringify({ token }) });
    }
    messaging.onMessage((payload) => {
      const title = (payload.notification && payload.notification.title) || "Sentinel AI";
      const body = (payload.notification && payload.notification.body) || "New alert";
      new Notification(title, { body });
      refreshAlerts();
    });
  } catch (e) {
    console.warn("Push registration failed:", e);
  }
}

// ---------- Camera registry / selection ----------

function currentEngineRunning() {
  const cam = cameras.find((c) => c.id === currentCameraId);
  return !!(cam && cam.running);
}

async function refreshCameras() {
  const data = await api("/api/cameras");
  cameras = data.cameras;
  if (cameras.length === 0) {
    // first run: create a default camera automatically so there's always something to select
    const created = await api("/api/cameras", { method: "POST", body: JSON.stringify({ name: "Camera 1" }) });
    cameras = [{ id: created.id, name: "Camera 1", running: false, mode: null }];
  }
  if (!currentCameraId || !cameras.find((c) => c.id === currentCameraId)) {
    currentCameraId = cameras[0].id;
  }
  localStorage.setItem("cctv_current_camera", currentCameraId);

  renderCameraSelect();
  renderCameraList();

  const running = currentEngineRunning();
  $("status-tag").textContent = running ? "online" : "offline";
  const current = cameras.find((c) => c.id === currentCameraId);
  $("osd-camera-name").textContent = current ? current.name : "no signal";
  $("live-osd").classList.toggle("offline", !running);
  if (running && !liveInterval) startLivePolling();
  if (!running) stopLivePolling();
}

function renderCameraSelect() {
  const sel = $("camera-select");
  const prev = sel.value;
  sel.innerHTML = "";
  for (const c of cameras) {
    const opt = document.createElement("option");
    opt.value = c.id;
    opt.textContent = `${c.name}${c.running ? " (running)" : ""}`;
    sel.appendChild(opt);
  }
  sel.value = currentCameraId;
}

function renderCameraList() {
  const el = $("camera-list");
  el.innerHTML = "";
  for (const c of cameras) {
    const div = document.createElement("div");
    div.className = "rule-item";
    div.innerHTML = `<span><b>${c.name}</b> <span class="tag">${c.running ? ("live — " + c.mode) : "stopped"}</span></span>`;
    const selectBtn = document.createElement("button");
    selectBtn.className = "secondary";
    selectBtn.textContent = c.id === currentCameraId ? "Selected" : "Select";
    selectBtn.disabled = c.id === currentCameraId;
    selectBtn.onclick = () => {
      currentCameraId = c.id;
      localStorage.setItem("cctv_current_camera", currentCameraId);
      stopBrowserCamera();
      refreshCameras();
      refreshEvents();
      refreshRules();
      refreshZones();
    };
    div.appendChild(selectBtn);
    el.appendChild(div);
  }
}

$("camera-select").onchange = (e) => {
  currentCameraId = e.target.value;
  localStorage.setItem("cctv_current_camera", currentCameraId);
  stopBrowserCamera();
  refreshCameras();
  refreshEvents();
  refreshRules();
  refreshZones();
};

$("add-camera-btn").onclick = async () => {
  const name = $("new-camera-name").value.trim();
  if (!name) return;
  try {
    const created = await api("/api/cameras", { method: "POST", body: JSON.stringify({ name }) });
    $("new-camera-name").value = "";
    currentCameraId = created.id;
    await refreshCameras();
  } catch (e) { alert(e.message); }
};

$("delete-camera-btn").onclick = async () => {
  if (!currentCameraId) return;
  if (!confirm("Delete this camera? Its past events are kept, but it will be removed from the camera list.")) return;
  try {
    await api(`/api/cameras/${currentCameraId}`, { method: "DELETE" });
    currentCameraId = null;
    await refreshCameras();
    refreshEvents();
    refreshRules();
    refreshZones();
  } catch (e) { alert(e.message); }
};

// ---------- Live view ----------

function startLivePolling() {
  stopLivePolling();
  liveInterval = setInterval(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/cameras/${currentCameraId}/snapshot`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.ok) {
        const blob = await res.blob();
        $("live-view").src = URL.createObjectURL(blob);
      }
    } catch (e) { /* ignore transient errors */ }
  }, 700);
}

function stopLivePolling() {
  if (liveInterval) clearInterval(liveInterval);
  liveInterval = null;
}

$("camera-start").onclick = async () => {
  const source = $("camera-source").value.trim() || "0";
  try {
    await api(`/api/cameras/${currentCameraId}/start`, { method: "POST", body: JSON.stringify({ source }) });
    refreshCameras();
  } catch (e) { alert(e.message); }
};

$("camera-stop").onclick = async () => {
  try {
    await api(`/api/cameras/${currentCameraId}/stop`, { method: "POST" });
    stopBrowserCamera();
    refreshCameras();
  } catch (e) { alert(e.message); }
};

// ---- Browser-camera mode: capture this device's webcam and stream frames to the backend ----
let browserCamStream = null;
let browserCamSendInterval = null;
let browserCamCameraId = null; // which camera the current browser stream is feeding

async function startBrowserCamera() {
  const cameraId = currentCameraId;
  try {
    await api(`/api/cameras/${cameraId}/browser/start`, { method: "POST" });
  } catch (e) {
    alert(e.message);
    return;
  }
  try {
    browserCamStream = await navigator.mediaDevices.getUserMedia({ video: { width: 960, height: 540 } });
  } catch (e) {
    alert("Could not access your camera: " + e.message + "\nMake sure you allow camera permission for this page.");
    await api(`/api/cameras/${cameraId}/stop`, { method: "POST" }).catch(() => {});
    return;
  }
  browserCamCameraId = cameraId;
  const video = $("browser-cam-video");
  video.srcObject = browserCamStream;
  video.classList.remove("hidden");
  $("live-view").classList.add("hidden");

  const canvas = $("browser-cam-canvas");
  const ctx = canvas.getContext("2d");

  browserCamSendInterval = setInterval(async () => {
    if (!video.videoWidth) return;
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    canvas.toBlob(async (blob) => {
      if (!blob) return;
      const form = new FormData();
      form.append("file", blob, "frame.jpg");
      try {
        await fetch(`${API_BASE}/api/cameras/${browserCamCameraId}/browser/frame`, {
          method: "POST",
          headers: { Authorization: `Bearer ${token}` },
          body: form,
        });
      } catch (e) { /* ignore transient network errors */ }
    }, "image/jpeg", 0.8);
  }, 700);

  refreshCameras();
}

function stopBrowserCamera() {
  if (browserCamSendInterval) clearInterval(browserCamSendInterval);
  browserCamSendInterval = null;
  if (browserCamStream) {
    browserCamStream.getTracks().forEach((t) => t.stop());
    browserCamStream = null;
  }
  browserCamCameraId = null;
  $("browser-cam-video").classList.add("hidden");
  $("live-view").classList.remove("hidden");
}

$("browser-camera-start").onclick = startBrowserCamera;

// ---------- Zone editor (draw rectangles on the live view) ----------

let currentZones = [];
let drawingZone = false;
let dragStart = null;
let dragRect = null; // {x1,y1,x2,y2} in canvas pixel space while actively dragging

const ZONE_COLORS = ["#3ea6ff", "#5ee6a0", "#ffb84d", "#ff5d5d", "#c792ea", "#4ddbff"];
function colorForZone(name) {
  let hash = 0;
  for (let i = 0; i < name.length; i++) hash = (hash * 31 + name.charCodeAt(i)) >>> 0;
  return ZONE_COLORS[hash % ZONE_COLORS.length];
}

function overlayCanvas() {
  const canvas = $("zone-overlay");
  const wrap = $("live-view-wrap");
  // keep the canvas's pixel size in sync with how big the live view is drawn on screen
  canvas.width = wrap.clientWidth;
  canvas.height = wrap.clientHeight;
  return canvas;
}

function redrawZoneOverlay() {
  const canvas = overlayCanvas();
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  for (const z of currentZones) {
    if (z.name === "default") continue; // whole-frame placeholder, not drawn
    const color = colorForZone(z.name);
    const x = z.x1 * canvas.width, y = z.y1 * canvas.height;
    const w = (z.x2 - z.x1) * canvas.width, h = (z.y2 - z.y1) * canvas.height;
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.strokeRect(x, y, w, h);
    ctx.fillStyle = color;
    ctx.font = "13px sans-serif";
    ctx.fillText(z.name, x + 4, y + 16);
  }

  if (dragRect) {
    ctx.strokeStyle = "#ffffff";
    ctx.setLineDash([6, 4]);
    ctx.strokeRect(dragRect.x, dragRect.y, dragRect.w, dragRect.h);
    ctx.setLineDash([]);
  }
}

async function refreshZones() {
  if (!currentCameraId) { currentZones = []; redrawZoneOverlay(); return; }
  try {
    const data = await api(`/api/cameras/${currentCameraId}/zones`);
    currentZones = data.zones;
  } catch (e) {
    currentZones = [];
  }
  redrawZoneOverlay();
  renderZonesList();
}

function renderZonesList() {
  const el = $("zones-list");
  el.innerHTML = "";
  const named = currentZones.filter((z) => z.name !== "default");
  if (named.length === 0) {
    el.innerHTML = `<p class="muted">No named zones yet for this camera — click "Draw a zone" and drag a box over the live view.</p>`;
    return;
  }
  for (const z of named) {
    const div = document.createElement("div");
    div.className = "rule-item";
    const swatch = `<span style="display:inline-block; width:10px; height:10px; border-radius:3px; background:${colorForZone(z.name)}; margin-right:6px;"></span>`;
    div.innerHTML = `<span>${swatch}${z.name}</span>`;
    const btn = document.createElement("button");
    btn.className = "danger";
    btn.textContent = "Remove";
    btn.onclick = async () => {
      await api(`/api/cameras/${currentCameraId}/zones/${encodeURIComponent(z.name)}`, { method: "DELETE" });
      refreshZones();
    };
    div.appendChild(btn);
    el.appendChild(div);
  }
}

$("draw-zone-btn").onclick = () => {
  if (!currentCameraId) { alert("Select a camera first."); return; }
  drawingZone = !drawingZone;
  $("draw-zone-btn").textContent = drawingZone ? "Cancel drawing" : "Draw a zone";
  $("draw-zone-btn").classList.toggle("secondary", !drawingZone);
  $("zone-overlay").style.pointerEvents = drawingZone ? "auto" : "none";
};
$("zone-overlay").style.pointerEvents = "none"; // off by default so clicks pass through to nothing underneath

function canvasPoint(e) {
  const canvas = $("zone-overlay");
  const rect = canvas.getBoundingClientRect();
  return { x: e.clientX - rect.left, y: e.clientY - rect.top };
}

$("zone-overlay").addEventListener("mousedown", (e) => {
  if (!drawingZone) return;
  dragStart = canvasPoint(e);
});
$("zone-overlay").addEventListener("mousemove", (e) => {
  if (!drawingZone || !dragStart) return;
  const p = canvasPoint(e);
  dragRect = {
    x: Math.min(dragStart.x, p.x), y: Math.min(dragStart.y, p.y),
    w: Math.abs(p.x - dragStart.x), h: Math.abs(p.y - dragStart.y),
  };
  redrawZoneOverlay();
});
$("zone-overlay").addEventListener("mouseup", async (e) => {
  if (!drawingZone || !dragStart) return;
  const p = canvasPoint(e);
  const canvas = overlayCanvas();
  const x1 = Math.min(dragStart.x, p.x) / canvas.width;
  const y1 = Math.min(dragStart.y, p.y) / canvas.height;
  const x2 = Math.max(dragStart.x, p.x) / canvas.width;
  const y2 = Math.max(dragStart.y, p.y) / canvas.height;
  dragStart = null;
  dragRect = null;
  redrawZoneOverlay();

  if (x2 - x1 < 0.02 || y2 - y1 < 0.02) return; // too small — probably just a click, ignore

  const name = prompt('Name this zone (e.g. "driveway", "front door"):');
  if (!name || !name.trim()) return;
  try {
    await api(`/api/cameras/${currentCameraId}/zones`, {
      method: "POST",
      body: JSON.stringify({ name: name.trim(), x1, y1, x2, y2 }),
    });
    await refreshZones();
  } catch (e2) { alert(e2.message); }

  drawingZone = false;
  $("draw-zone-btn").textContent = "Draw a zone";
  $("draw-zone-btn").classList.add("secondary");
  $("zone-overlay").style.pointerEvents = "none";
});

window.addEventListener("resize", () => redrawZoneOverlay());
$("live-view").addEventListener("load", () => redrawZoneOverlay());
$("browser-cam-video").addEventListener("loadedmetadata", () => redrawZoneOverlay());

$("logout-btn").onclick = logout;

async function refreshEvents(query = "") {
  const q = query ? `&q=${encodeURIComponent(query)}` : "";
  const camParam = currentCameraId ? `camera_id=${encodeURIComponent(currentCameraId)}` : "";
  const data = await api(`/api/events?${camParam}${q}`);
  const grid = $("events-grid");
  grid.innerHTML = "";
  if (data.events.length === 0) {
    grid.innerHTML = `<p class="muted">No events yet — start the camera and detections will show up here.</p>`;
  }
  for (const ev of data.events) {
    const card = document.createElement("div");
    card.className = "event-card";
    const thumbHtml = ev.thumbnail_path
      ? `<img src="${API_BASE}/api/events/${ev.id}/thumbnail?t=${token}" />`
      : `<div class="ph"></div>`;
    card.innerHTML = `
      ${thumbHtml}
      <div class="event-meta">
        <b>${ev.object_class}</b> <span class="tag">${ev.zone}</span><br/>
        <span class="muted">${new Date(ev.timestamp).toLocaleString()}</span>
      </div>`;
    card.onclick = () => openClip(ev);
    grid.appendChild(card);
  }
  await loadAuthedImages();
}
// thumbnails need auth; since <img> can't send headers, fetch as blob instead
async function loadAuthedImages() {
  document.querySelectorAll(".event-card img").forEach(async (img) => {
    const url = img.src.split("?t=")[0];
    try {
      const res = await fetch(url, { headers: { Authorization: `Bearer ${token}` } });
      if (res.ok) img.src = URL.createObjectURL(await res.blob());
    } catch (e) {}
  });
}

async function openClip(ev) {
  $("modal-title").textContent = `${ev.object_class} — ${ev.zone}`;
  $("modal-caption").textContent = ev.caption || "";
  const res = await fetch(`${API_BASE}/api/events/${ev.id}/clip`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (res.ok) {
    const blob = await res.blob();
    $("modal-video").src = URL.createObjectURL(blob);
  }
  $("modal").classList.remove("hidden");
}
$("modal-close").onclick = () => {
  $("modal").classList.add("hidden");
  $("modal-video").pause();
};

$("search-btn").onclick = async () => {
  const text = $("prompt-input").value.trim();
  if (!text) return;
  await refreshEvents(text);
};

$("alert-btn").onclick = async () => {
  const text = $("prompt-input").value.trim();
  if (!text) return;
  const applyToAll = $("rule-all-cameras").checked;
  try {
    const body = { text };
    if (!applyToAll) body.camera_id = currentCameraId;
    await api("/api/rules", { method: "POST", body: JSON.stringify(body) });
    $("prompt-input").value = "";
    refreshRules();
  } catch (e) { alert(e.message); }
};

async function refreshRules() {
  // show rules scoped to the current camera, plus rules that apply to every camera
  const camParam = currentCameraId ? `?camera_id=${encodeURIComponent(currentCameraId)}` : "";
  const data = await api(`/api/rules${camParam}`);
  const el = $("rules-list");
  el.innerHTML = "";
  if (data.rules.length === 0) {
    el.innerHTML = `<p class="muted">No alert rules yet for this camera. Try typing one above and click "Set as alert rule".</p>`;
  }
  for (const r of data.rules) {
    const div = document.createElement("div");
    div.className = "rule-item";
    const scopeTag = r.camera_id ? "" : ` <span class="tag">all cameras</span>`;
    div.innerHTML = `<span>"${r.rule_text}"${scopeTag}</span>`;
    const btn = document.createElement("button");
    btn.className = "danger";
    btn.textContent = "Remove";
    btn.onclick = async () => {
      await api(`/api/rules/${r.id}`, { method: "DELETE" });
      refreshRules();
    };
    div.appendChild(btn);
    el.appendChild(div);
  }
}

async function refreshAlerts() {
  const data = await api("/api/alerts");
  const el = $("alerts-list");
  el.innerHTML = "";
  if (data.alerts.length === 0) {
    el.innerHTML = `<p class="muted">No alerts triggered yet.</p>`;
  }
  for (const a of data.alerts.slice(0, 10)) {
    const div = document.createElement("div");
    div.className = "alert-item";
    div.innerHTML = `<b>${a.event.object_class}</b> in <b>${a.event.zone}</b> matched rule "${a.rule_text}"<span class="ts">${new Date(a.triggered_at).toLocaleString()}</span>`;
    el.appendChild(div);
  }
  updateAlertBadge(data.alerts);
}

let lastSeenAlertTime = localStorage.getItem("cctv_last_seen_alert");

function updateAlertBadge(alerts) {
  const unseen = alerts.filter((a) => !lastSeenAlertTime || new Date(a.triggered_at) > new Date(lastSeenAlertTime)).length;
  for (const id of ["nav-alert-badge", "nav-alert-badge-mobile"]) {
    const badge = $(id);
    if (!badge) continue;
    badge.textContent = unseen > 9 ? "9+" : String(unseen);
    badge.classList.toggle("hidden", unseen === 0);
  }
}

function markAlertsSeen() {
  lastSeenAlertTime = new Date().toISOString();
  localStorage.setItem("cctv_last_seen_alert", lastSeenAlertTime);
  for (const id of ["nav-alert-badge", "nav-alert-badge-mobile"]) {
    const badge = $(id);
    if (badge) badge.classList.add("hidden");
  }
}

// ---------- Nav / view switching ----------

function initNav() {
  const buttons = document.querySelectorAll("#main-nav button[data-view], #bottom-nav button[data-view]");
  const titles = { live: "Live", events: "Events", cameras: "Cameras", rules: "Alerts" };
  function setView(view) {
    buttons.forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    document.querySelectorAll(".view").forEach((v) => v.classList.add("hidden"));
    $(`view-${view}`).classList.remove("hidden");
    $("view-title").textContent = titles[view] || view;
    localStorage.setItem("cctv_view", view);
    if (view === "rules") markAlertsSeen();
  }
  buttons.forEach((b) => (b.onclick = () => setView(b.dataset.view)));
  setView(localStorage.getItem("cctv_view") || "live");
}

function initClock() {
  function tick() {
    const now = new Date();
    const str = now.toLocaleTimeString([], { hour12: false });
    $("topbar-clock").textContent = str;
    $("osd-clock").textContent = str;
  }
  tick();
  setInterval(tick, 1000);
}

$("refresh-events").onclick = async () => {
  await refreshEvents();
};

// bootstrap
if (token) {
  showMainScreen();
} else {
  initAuthScreen();
}

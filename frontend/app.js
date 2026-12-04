const API_BASE = window.CCTV_API_BASE || "http://localhost:8000";
let token = localStorage.getItem("cctv_token") || null;
let liveInterval = null;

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
  $("main-screen").classList.add("hidden");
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

function showMainScreen() {
  $("auth-screen").classList.add("hidden");
  $("main-screen").classList.remove("hidden");
  refreshHealth();
  refreshEvents();
  refreshRules();
  refreshAlerts();
  setInterval(refreshAlerts, 8000);
  setInterval(refreshHealth, 10000);
}

async function refreshHealth() {
  try {
    const h = await api("/api/health");
    $("status-tag").textContent = h.camera_running ? "camera running" : "camera stopped";
    if (h.camera_running && !liveInterval) startLivePolling();
    if (!h.camera_running) stopLivePolling();
  } catch (e) { /* ignore transient errors */ }
}

function startLivePolling() {
  liveInterval = setInterval(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/camera/snapshot`, {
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
    await api("/api/camera/start", { method: "POST", body: JSON.stringify({ source }) });
    refreshHealth();
  } catch (e) { alert(e.message); }
};

$("camera-stop").onclick = async () => {
  try {
    await api("/api/camera/stop", { method: "POST" });
    stopBrowserCamera();
    refreshHealth();
  } catch (e) { alert(e.message); }
};

// ---- Browser-camera mode: capture this device's webcam and stream frames to the backend ----
let browserCamStream = null;
let browserCamSendInterval = null;

async function startBrowserCamera() {
  try {
    await api("/api/camera/browser/start", { method: "POST" });
  } catch (e) {
    alert(e.message);
    return;
  }
  try {
    browserCamStream = await navigator.mediaDevices.getUserMedia({ video: { width: 960, height: 540 } });
  } catch (e) {
    alert("Could not access your camera: " + e.message + "\nMake sure you allow camera permission for this page.");
    await api("/api/camera/stop", { method: "POST" }).catch(() => {});
    return;
  }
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
        await fetch(`${API_BASE}/api/camera/browser/frame`, {
          method: "POST",
          headers: { Authorization: `Bearer ${token}` },
          body: form,
        });
      } catch (e) { /* ignore transient network errors */ }
    }, "image/jpeg", 0.8);
  }, 700);

  refreshHealth();
}

function stopBrowserCamera() {
  if (browserCamSendInterval) clearInterval(browserCamSendInterval);
  browserCamSendInterval = null;
  if (browserCamStream) {
    browserCamStream.getTracks().forEach((t) => t.stop());
    browserCamStream = null;
  }
  $("browser-cam-video").classList.add("hidden");
  $("live-view").classList.remove("hidden");
}

$("browser-camera-start").onclick = startBrowserCamera;

$("logout-btn").onclick = logout;

async function refreshEvents(query = "") {
  const q = query ? `?q=${encodeURIComponent(query)}` : "";
  const data = await api(`/api/events${q}`);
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
  await loadAuthedImages();
};

$("alert-btn").onclick = async () => {
  const text = $("prompt-input").value.trim();
  if (!text) return;
  try {
    await api("/api/rules", { method: "POST", body: JSON.stringify({ text }) });
    $("prompt-input").value = "";
    refreshRules();
  } catch (e) { alert(e.message); }
};

async function refreshRules() {
  const data = await api("/api/rules");
  const el = $("rules-list");
  el.innerHTML = "";
  if (data.rules.length === 0) {
    el.innerHTML = `<p class="muted">No alert rules yet. Try typing one above and click "Set as alert rule".</p>`;
  }
  for (const r of data.rules) {
    const div = document.createElement("div");
    div.className = "rule-item";
    div.innerHTML = `<span>"${r.rule_text}"</span>`;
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
    div.innerHTML = `<b>${a.event.object_class}</b> in <b>${a.event.zone}</b> matched rule "${a.rule_text}" — ${new Date(a.triggered_at).toLocaleString()}`;
    el.appendChild(div);
  }
}

$("refresh-events").onclick = async () => {
  await refreshEvents();
  await loadAuthedImages();
};

// bootstrap
if (token) {
  showMainScreen();
} else {
  initAuthScreen();
}

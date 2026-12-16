// Firebase Cloud Messaging service worker.
// This runs in the background so alerts can arrive even when the Sentinel AI
// tab isn't open/focused. It must be served from the site root (not a
// subfolder) for FCM's default service-worker scope to work.
//
// Config is injected by fetching /firebase-config.json at runtime (service
// workers can't read the page's window.FIREBASE_CONFIG global directly).

importScripts("https://www.gstatic.com/firebasejs/10.12.2/firebase-app-compat.js");
importScripts("https://www.gstatic.com/firebasejs/10.12.2/firebase-messaging-compat.js");

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

async function init() {
  try {
    const res = await fetch("/firebase-config.json");
    if (!res.ok) return; // not configured yet — nothing to do
    const config = await res.json();
    if (!config || !config.apiKey) return;
    firebase.initializeApp(config);
    const messaging = firebase.messaging();
    messaging.onBackgroundMessage((payload) => {
      const title = (payload.notification && payload.notification.title) || "Sentinel AI";
      const body = (payload.notification && payload.notification.body) || "New alert";
      self.registration.showNotification(title, { body, icon: "/icon.png" });
    });
  } catch (e) {
    // Firebase not configured yet for this deployment — stay inert.
  }
}

init();

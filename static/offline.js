/* Offline contribution queue and synchronisation engine for WikiPin. */
(function (global) {
  "use strict";

  const config = global.TM_CONFIG || {};
  const DB_NAME = "wikipin-offline";
  const DB_VERSION = 1;
  const QUEUE_STORE = "queue";
  const META_STORE = "meta";
  const AUTOSAVE_DRAFT_KEY = "autosaveDraft";
  const AUTOSAVE_PHOTOS_KEY = "autosavePhotos";
  const BASE_RETRY_MS = 2000;
  const MAX_RETRY_MS = 5 * 60 * 1000;
  const OFFLINE_PROBE_MS = 20000;
  const COMPLETED_STATUSES = new Set(["published", "staged"]);
  const PENDING_STATUSES = new Set([
    "pending",
    "syncing",
    "retry",
    "needs_auth",
    "failed"
  ]);

  const nav = typeof navigator !== "undefined" ? navigator : null;
  let online = nav ? nav.onLine !== false : true;
  let syncing = false;
  let syncPromise = null;
  let retryTimer = null;
  let probeTimer = null;
  let dbPromise = null;
  let initialized = false;
  let previewUrls = [];
  let lastQueue = [];
  // Queue items currently open in the edit form must not be synchronised
  // behind the contributor's back. This is intentionally in-memory only: a
  // reload abandons the edit and the item becomes syncable again.
  const editingIds = new Set();

  function translate(text, variables) {
    if (typeof global.t === "function") return global.t(text, variables);
    if (!variables) return text;
    return text.replace(/\{(\w+)\}/g, (match, key) =>
      Object.prototype.hasOwnProperty.call(variables, key)
        ? String(variables[key])
        : match
    );
  }

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (character) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#039;"
    }[character]));
  }

  function notify(message, type) {
    try {
      if (typeof global.toast === "function") {
        global.toast(message, type || "info");
        return;
      }
    } catch (_) {}
    if (global.console && typeof global.console.info === "function") {
      global.console.info(message);
    }
  }

  function safeStorageGet(key) {
    try {
      return global.localStorage ? global.localStorage.getItem(key) : null;
    } catch (_) {
      return null;
    }
  }

  function safeStorageSet(key, value) {
    try {
      if (global.localStorage) global.localStorage.setItem(key, value);
    } catch (_) {}
  }

  function newClientId() {
    try {
      if (global.crypto && typeof global.crypto.randomUUID === "function") {
        return global.crypto.randomUUID();
      }
    } catch (_) {}
    return `offline-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
  }

  function nowIso() {
    return new Date().toISOString();
  }

  function computeBackoffDelay(attempt) {
    const count = Math.max(1, Number(attempt) || 1);
    return Math.min(MAX_RETRY_MS, BASE_RETRY_MS * Math.pow(2, count - 1));
  }

  function isPendingStatus(status) {
    return PENDING_STATUSES.has(status || "pending");
  }

  function isCompletedStatus(status) {
    return COMPLETED_STATUSES.has(status);
  }

  function canEditRecord(record) {
    if (!record) return false;
    if (["syncing", "published", "staged"].includes(record.status)) return false;
    if (record.commonsFile) return false;
    if (
      record.serverStatus === "PARTIAL_COMMONS" ||
      record.serverStatus === "PUBLISHED"
    ) {
      return false;
    }
    return true;
  }

  function isEditing(id) {
    return Boolean(id) && editingIds.has(id);
  }

  function photoCount(record) {
    if (!record) return 0;
    if (Array.isArray(record.photos) && record.photos.length) {
      return record.photos.length;
    }
    const count = Number(record.payload && record.payload.photo_count);
    return Number.isFinite(count) && count > 0 ? count : 0;
  }

  function pendingPhotoCount(records) {
    return (records || []).reduce(
      (sum, record) => sum + (isPendingStatus(record.status) ? photoCount(record) : 0),
      0
    );
  }

  // ---- IndexedDB storage --------------------------------------------------
  function openDb() {
    if (typeof global.indexedDB === "undefined") {
      return Promise.reject(new Error(translate("This browser cannot store offline photos.")));
    }
    if (dbPromise) return dbPromise;
    dbPromise = new Promise((resolve, reject) => {
      let request;
      try {
        request = global.indexedDB.open(DB_NAME, DB_VERSION);
      } catch (err) {
        reject(err);
        return;
      }
      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains(QUEUE_STORE)) {
          const queue = db.createObjectStore(QUEUE_STORE, { keyPath: "id" });
          queue.createIndex("status", "status", { unique: false });
        }
        if (!db.objectStoreNames.contains(META_STORE)) {
          db.createObjectStore(META_STORE, { keyPath: "key" });
        }
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error || new Error("IndexedDB open failed"));
      request.onblocked = () => reject(new Error("IndexedDB is blocked by another tab"));
    });
    return dbPromise;
  }

  function runStore(storeName, mode, operation) {
    return openDb().then((db) => new Promise((resolve, reject) => {
      let request;
      let tx;
      try {
        tx = db.transaction(storeName, mode);
        const store = tx.objectStore(storeName);
        request = operation(store);
      } catch (err) {
        reject(err);
        return;
      }
      tx.oncomplete = () => resolve(request ? request.result : undefined);
      tx.onerror = () => reject(tx.error || (request && request.error) || new Error("IndexedDB error"));
      tx.onabort = () => reject(tx.error || new Error("IndexedDB transaction aborted"));
    }));
  }

  async function getQueue() {
    const rows = await runStore(QUEUE_STORE, "readonly", (store) => store.getAll());
    return (Array.isArray(rows) ? rows : [])
      .slice()
      .sort((a, b) => String(a.createdAt).localeCompare(String(b.createdAt)));
  }

  async function getQueueItem(id) {
    if (!id) return null;
    const item = await runStore(QUEUE_STORE, "readonly", (store) => store.get(id));
    return item || null;
  }

  async function putQueueItem(record) {
    const next = { ...record, updatedAt: nowIso() };
    await runStore(QUEUE_STORE, "readwrite", (store) => store.put(next));
    return next;
  }

  async function deleteQueueItem(id) {
    await runStore(QUEUE_STORE, "readwrite", (store) => store.delete(id));
  }

  async function getMetaValue(key) {
    try {
      const row = await runStore(META_STORE, "readonly", (store) => store.get(key));
      return row ? row.value : null;
    } catch (_) {
      return null;
    }
  }

  async function setMetaValue(key, value) {
    try {
      await runStore(META_STORE, "readwrite", (store) => store.put({ key, value }));
    } catch (_) {}
  }

  async function deleteMetaValue(key) {
    try {
      await runStore(META_STORE, "readwrite", (store) => store.delete(key));
    } catch (_) {}
  }

  // ---- In-progress form autosave ------------------------------------------
  function normalizeAutosavePayload(payload) {
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) return {};
    const next = {};
    for (const [key, value] of Object.entries(payload)) {
      if (key === "photo" || key === "client_id") continue;
      if (value == null) {
        next[key] = "";
      } else if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
        next[key] = String(value);
      }
    }
    return next;
  }

  function normalizeAutosavePhotos(photosInput) {
    return (Array.isArray(photosInput) ? photosInput : [])
      .map((photo, index) => {
        if (!photo || typeof photo !== "object") return null;
        const blob = photo.blob || photo.file || photo;
        if (!blob || typeof blob !== "object") return null;
        return {
          blob,
          name: photo.name || blob.name || `photo-${index + 1}.jpg`,
          type: photo.type || blob.type || "image/jpeg",
          size: Number(photo.size || blob.size || 0),
          lastModified: Number(photo.lastModified || blob.lastModified || Date.now())
        };
      })
      .filter(Boolean);
  }

  async function getAutosaveDraft() {
    const draftRow = await getMetaValue(AUTOSAVE_DRAFT_KEY);
    const photosRow = await getMetaValue(AUTOSAVE_PHOTOS_KEY);
    const draft = draftRow && typeof draftRow === "object" && !Array.isArray(draftRow)
      ? draftRow
      : null;
    const photoRecord = photosRow && typeof photosRow === "object" && !Array.isArray(photosRow)
      ? photosRow
      : null;
    const payload = normalizeAutosavePayload(draft && draft.payload);
    const photos = normalizeAutosavePhotos(photoRecord && photoRecord.photos);
    const metadata = draft && draft.metadata &&
      typeof draft.metadata === "object" && !Array.isArray(draft.metadata)
      ? { ...draft.metadata }
      : {};
    if (!Object.keys(payload).length && !photos.length) return null;
    const savedAt = [draft && draft.savedAt, photoRecord && photoRecord.savedAt]
      .filter((value) => typeof value === "string" && value)
      .sort()
      .pop() || "";
    return { savedAt, payload, photos, metadata };
  }

  async function saveAutosaveDraft(input) {
    if (!input || typeof input !== "object") return null;
    const savedAt = nowIso();
    const payload = normalizeAutosavePayload(input.payload);
    const metadata = input.metadata &&
      typeof input.metadata === "object" && !Array.isArray(input.metadata)
      ? { ...input.metadata }
      : {};
    const record = { savedAt, payload, metadata };
    if (Array.isArray(input.photos)) {
      const photos = normalizeAutosavePhotos(input.photos);
      if (photos.length) {
        await setMetaValue(AUTOSAVE_PHOTOS_KEY, { savedAt, photos });
      } else {
        await deleteMetaValue(AUTOSAVE_PHOTOS_KEY);
      }
      record.photos = photos;
    }
    await setMetaValue(AUTOSAVE_DRAFT_KEY, record);
    return record;
  }

  async function clearAutosaveDraft() {
    await deleteMetaValue(AUTOSAVE_DRAFT_KEY);
    await deleteMetaValue(AUTOSAVE_PHOTOS_KEY);
  }

  // ---- Campaign cache / language -----------------------------------------
  function normalizeCampaign(campaign) {
    if (!campaign || typeof campaign !== "object") return null;
    return {
      id: String(campaign.id || ""),
      name: String(campaign.name || ""),
      commons_category: campaign.commons_category || "",
      project_url: campaign.project_url || ""
    };
  }

  async function cacheCampaigns(campaigns) {
    if (!Array.isArray(campaigns)) return [];
    const normalized = campaigns.map(normalizeCampaign).filter((c) => c && c.id);
    safeStorageSet("wikipin.campaigns", JSON.stringify({
      savedAt: nowIso(),
      campaigns: normalized
    }));
    await setMetaValue("campaigns", { savedAt: nowIso(), campaigns: normalized });
    return normalized;
  }

  function loadCachedCampaigns() {
    const raw = safeStorageGet("wikipin.campaigns");
    if (!raw) return [];
    try {
      const parsed = JSON.parse(raw);
      const list = Array.isArray(parsed) ? parsed : parsed.campaigns;
      return (Array.isArray(list) ? list : []).map(normalizeCampaign).filter((c) => c && c.id);
    } catch (_) {
      return [];
    }
  }

  async function loadCachedCampaignsAsync() {
    const local = loadCachedCampaigns();
    if (local.length) return local;
    const stored = await getMetaValue("campaigns");
    const list = stored && Array.isArray(stored.campaigns) ? stored.campaigns : [];
    const normalized = list.map(normalizeCampaign).filter((c) => c && c.id);
    if (normalized.length) {
      safeStorageSet("wikipin.campaigns", JSON.stringify({
        savedAt: stored.savedAt || nowIso(),
        campaigns: normalized
      }));
    }
    return normalized;
  }

  function populateCampaignSelect(campaigns) {
    const select = typeof document !== "undefined" ? document.getElementById("campaignId") : null;
    if (!select) return;
    const list = (Array.isArray(campaigns) ? campaigns : [])
      .map(normalizeCampaign)
      .filter((c) => c && c.id);
    const previous = select.value;
    select.innerHTML = "";
    const none = document.createElement("option");
    none.value = "";
    none.textContent = translate("None");
    select.appendChild(none);
    list.forEach((campaign) => {
      const option = document.createElement("option");
      option.value = campaign.id;
      option.textContent = campaign.name;
      option.dataset.commonsCategory = campaign.commons_category || "";
      option.dataset.projectUrl = campaign.project_url || "";
      select.appendChild(option);
    });
    if (previous && list.some((c) => c.id === previous)) select.value = previous;
    const help = document.getElementById("campaignHelp");
    if (help) {
      help.textContent = !isOnline() && list.length
        ? translate("Offline: showing campaigns saved on this device.")
        : translate("Choose a campaign for this contribution.");
    }
  }

  function refreshCampaignsFromConfig() {
    const fromConfig = Array.isArray(config.campaigns) ? config.campaigns : [];
    if (fromConfig.length) {
      cacheCampaigns(fromConfig);
      populateCampaignSelect(fromConfig);
      return;
    }
    if (!isOnline()) {
      loadCachedCampaignsAsync().then((cached) => {
        populateCampaignSelect(cached);
      });
    } else {
      cacheCampaigns([]);
      populateCampaignSelect([]);
    }
  }

  function selectedLanguageCode() {
    const select = typeof document !== "undefined" ? document.getElementById("uiLanguage") : null;
    return select ? select.value : "";
  }

  function localizedPageUrl(code) {
    const url = new URL(global.location.href);
    url.searchParams.set("lang", code);
    return url.pathname + url.search + url.hash;
  }

  async function precacheLanguagePages() {
    if (!isOnline() || !global.caches || typeof global.fetch !== "function") return;
    const codes = Array.isArray(config.languages) && config.languages.length
      ? config.languages
      : ["en"];
    try {
      const cache = await global.caches.open("wikipin-pages-v1");
      for (const code of codes) {
        const relative = `/?lang=${encodeURIComponent(code)}`;
        const existing = await cache.match(relative);
        if (existing) continue;
        try {
          // Warm the shell for the language without switching the session's
          // saved language while every locale is prefetched.
          const response = await global.fetch(relative, {
            credentials: "same-origin",
            headers: { "X-WikiPin-Prefetch": "1" }
          });
          if (response && response.ok) await cache.put(relative, response.clone());
        } catch (_) {}
      }
    } catch (_) {}
  }

  function handleLanguageChange(select) {
    const code = select && select.value;
    if (!code) return;
    safeStorageSet("wikipin.language", code);
    if (isOnline()) {
      const url = localizedPageUrl(code);
      global.location.assign(url);
      return;
    }
    const url = localizedPageUrl(code);
    if (global.caches && global.location) {
      // The service worker serves the cached localized app shell when offline.
      global.location.assign(url);
    }
  }

  // ---- Service worker / connectivity -------------------------------------
  function registerServiceWorker() {
    if (!nav || !("serviceWorker" in nav) || typeof global.fetch !== "function") return;
    nav.serviceWorker.register("/sw.js", { scope: "/" }).then((registration) => {
      try {
        if (registration.active) registration.active.postMessage({ type: "CACHE_PAGES" });
      } catch (_) {}
      if (registration.sync && typeof registration.sync.register === "function") {
        registration.sync.register("wikipin-pending-uploads").catch(() => {});
      }
    }).catch(() => {});
    nav.serviceWorker.addEventListener("message", (event) => {
      const data = event.data || {};
      if (data.type === "WIKIPIN_SYNC") {
        syncPendingQueue({ manual: false, auto: true });
      }
    });
  }

  async function registerBackgroundSync() {
    if (!nav || !nav.serviceWorker || typeof global.fetch !== "function") return;
    try {
      const registration = await nav.serviceWorker.ready;
      if (registration.sync && typeof registration.sync.register === "function") {
        await registration.sync.register("wikipin-pending-uploads");
      }
    } catch (_) {}
  }

  function setOnline(next, options = {}) {
    const value = Boolean(next);
    const changed = online !== value;
    online = value;
    if (typeof document !== "undefined") {
      document.documentElement.classList.toggle("is-offline", !online);
      document.body?.classList.toggle("offline-mode", !online);
    }
    const saveButton = typeof document !== "undefined" ? document.getElementById("saveBtn") : null;
    if (saveButton) {
      const editing = saveButton.dataset.editing === "1";
      if (!online) {
        if (!saveButton.dataset.onlineLabel) {
          saveButton.dataset.onlineLabel = editing
            ? translate("Save draft")
            : (saveButton.textContent || translate("Save draft"));
        }
        if (!saveButton.classList.contains("is-loading")) {
          saveButton.textContent = translate(editing ? "Update saved contribution" : "Save on this device");
        }
      } else if (!saveButton.classList.contains("is-loading")) {
        if (editing) {
          saveButton.textContent = translate("Update saved contribution");
        } else if (saveButton.dataset.onlineLabel) {
          saveButton.textContent = saveButton.dataset.onlineLabel;
        }
      }
    }
    updateIndicator();
    if (changed && options.schedule !== false) {
      if (online) {
        clearOfflineProbeTimer();
        scheduleRetryTimer();
      } else if (pendingPhotoCount(lastQueue) > 0) {
        scheduleOfflineProbe();
      }
    }
    if (changed && online && options.autoSync !== false && !options.fromSync) {
      scheduleRetryTimer();
    }
    return online;
  }

  function isOnline() {
    return online;
  }

  async function probeConnectivity() {
    if (typeof global.fetch !== "function") return online;
    if (nav && nav.onLine === false) {
      setOnline(false);
      return false;
    }
    const controller = typeof global.AbortController !== "undefined"
      ? new global.AbortController()
      : null;
    const timer = controller
      ? global.setTimeout(() => controller.abort(), 3500)
      : null;
    try {
      const response = await global.fetch("/api/health", {
        method: "GET",
        credentials: "same-origin",
        cache: "no-store",
        signal: controller ? controller.signal : undefined
      });
      const reachable = Boolean(response);
      setOnline(reachable);
      return reachable;
    } catch (_) {
      setOnline(false);
      return false;
    } finally {
      if (timer) global.clearTimeout(timer);
    }
  }

  async function handleOnlineEvent() {
    // Wait for the health probe before scheduling uploads: the browser's
    // online flag can be true while the app server is still unreachable.
    setOnline(true, { autoSync: false, schedule: false });
    const reachable = await probeConnectivity();
    if (!reachable) {
      if (pendingPhotoCount(lastQueue) > 0) scheduleOfflineProbe();
      return;
    }
    if (pendingPhotoCount(lastQueue) > 0) {
      scheduleRetryTimer();
    }
  }

  function handleOfflineEvent() {
    setOnline(false);
  }

  function clearOfflineProbeTimer() {
    if (probeTimer) {
      global.clearTimeout(probeTimer);
      probeTimer = null;
    }
  }

  function scheduleOfflineProbe() {
    clearOfflineProbeTimer();
    if (online) return;
    probeTimer = global.setTimeout(async () => {
      probeTimer = null;
      if (!isOnline()) {
        const reachable = await probeConnectivity();
        if (reachable && pendingPhotoCount(lastQueue) > 0) {
          scheduleRetryTimer();
        } else if (!reachable) {
          scheduleOfflineProbe();
        }
      }
    }, OFFLINE_PROBE_MS);
  }

  function clearRetryTimer() {
    if (retryTimer) {
      global.clearTimeout(retryTimer);
      retryTimer = null;
    }
  }

  function scheduleRetryTimer() {
    clearRetryTimer();
    if (syncing) return;
    const pending = lastQueue.filter(
      (record) => isPendingStatus(record.status) && !isEditing(record.id)
    );
    if (!pending.length) return;
    if (!online) {
      scheduleOfflineProbe();
      return;
    }
    const now = Date.now();
    // Failed and unauthenticated items wait for an explicit retry/re-login;
    // only pending and backoff-scheduled items should wake this timer.
    const dueSoon = pending.filter(
      (record) => record.status !== "failed" && record.status !== "needs_auth"
    );
    if (!dueSoon.length) return;
    let earliest = Infinity;
    let hasReady = false;
    dueSoon.forEach((record) => {
      const when = Number(record.nextRetryAt) || 0;
      if (!when || when <= now) hasReady = true;
      if (when > now && when < earliest) earliest = when;
    });
    const delay = hasReady ? 600 : Math.max(600, earliest - now);
    retryTimer = global.setTimeout(() => {
      retryTimer = null;
      if (isOnline()) syncPendingQueue({ manual: false, auto: true });
    }, delay);
  }

  // ---- UI rendering -------------------------------------------------------
  function statusLabel(record) {
    switch (record.status) {
      case "syncing":
        return translate("Syncing…");
      case "retry":
        return translate("Sync failed — retry scheduled");
      case "needs_auth":
        return translate("Sign in to synchronise");
      case "failed":
        return translate("Needs attention — not uploaded");
      case "published":
        return translate("Published to Wikimedia Commons");
      case "staged":
        return translate("Saved on server — live uploads are off");
      default:
        return translate("Saved on this device — waiting to upload");
    }
  }

  function statusClass(record) {
    if (record.status === "published") return "is-published";
    if (record.status === "staged") return "is-staged";
    if (record.status === "failed" || record.status === "needs_auth") return "is-error";
    if (record.status === "retry") return "is-warning";
    if (record.status === "syncing") return "is-syncing";
    return "is-pending";
  }

  function revokePreviewUrls() {
    previewUrls.forEach((url) => {
      try {
        if (global.URL && typeof global.URL.revokeObjectURL === "function") {
          global.URL.revokeObjectURL(url);
        }
      } catch (_) {}
    });
    previewUrls = [];
  }

  function queueCardHtml(record) {
    const payload = record.payload || {};
    const photos = Array.isArray(record.photos) ? record.photos : [];
    const thumbs = photos.slice(0, 4).map((photo) => {
      if (!photo.blob || !global.URL || typeof global.URL.createObjectURL !== "function") {
        return "";
      }
      try {
        const url = global.URL.createObjectURL(photo.blob);
        previewUrls.push(url);
        return `<img src="${escapeHtml(url)}" alt="${escapeHtml(photo.name || translate("Saved photo"))}" loading="lazy">`;
      } catch (_) {
        return "";
      }
    }).join("");
    const count = photoCount(record);
    const campaign = record.campaignName || "";
    const metaParts = [];
    if (count) {
      metaParts.push(count === 1
        ? translate("1 photo")
        : translate("{count} photos", { count }));
    }
    if (payload.latitude && payload.longitude) {
      metaParts.push(`${payload.latitude}, ${payload.longitude}`);
    }
    if (campaign) metaParts.push(campaign);
    const retryText = record.status === "retry" && record.nextRetryAt
      ? `<p class="offline-queue-retry">${escapeHtml(translate("Next retry at {time}", {
          time: new Date(record.nextRetryAt).toLocaleTimeString()
        }))}</p>`
      : "";
    const errorHtml = record.lastError
      ? `<p class="offline-queue-error">${escapeHtml(record.lastError)}</p>`
      : "";
    const links = [];
    if (record.qid) {
      links.push(`<a href="https://www.wikidata.org/wiki/${escapeHtml(record.qid)}" target="_blank" rel="noopener">${escapeHtml(record.qid)}</a>`);
    }
    if (record.commonsFile) {
      links.push(`<a href="https://commons.wikimedia.org/wiki/File:${encodeURIComponent(record.commonsFile).replace(/%2F/gi, "/")}" target="_blank" rel="noopener">${escapeHtml(record.commonsFile)}</a>`);
    }
    const statements = payload.statements ? String(payload.statements) : "";
    const details = `
      <details class="offline-queue-details">
        <summary>${escapeHtml(translate("Review saved details"))}</summary>
        <dl class="offline-facts">
          <div><dt>${escapeHtml(translate("Place or subject"))}</dt><dd>${escapeHtml(payload.site_name || "")}</dd></div>
          ${payload.description ? `<div><dt>${escapeHtml(translate("Description"))}</dt><dd>${escapeHtml(payload.description)}</dd></div>` : ""}
          ${payload.commons_category ? `<div><dt>${escapeHtml(translate("Commons category"))}</dt><dd>${escapeHtml(payload.commons_category)}</dd></div>` : ""}
          <div><dt>${escapeHtml(translate("Coordinates"))}</dt><dd>${escapeHtml(`${payload.latitude || ""}, ${payload.longitude || ""}`)}</dd></div>
          <div><dt>${escapeHtml(translate("License"))}</dt><dd>${escapeHtml(payload.license_other || payload.license || "")}</dd></div>
          <div><dt>${escapeHtml(translate("Wikidata"))}</dt><dd>${escapeHtml(payload.qid ? translate("Update existing item") + " " + payload.qid : translate("Create a new Wikidata item"))}</dd></div>
          ${statements && statements !== "[]" ? `<div><dt>${escapeHtml(translate("Wikidata statements"))}</dt><dd><code>${escapeHtml(statements)}</code></dd></div>` : ""}
        </dl>
      </details>
    `;
    const editing = isEditing(record.id);
    const editAllowed = canEditRecord(record);
    const editDisabled = syncing || editing ? " disabled" : "";
    const retryDisabled = syncing || !isOnline() || editing ? " disabled" : "";
    const removeDisabled = (syncing && record.status === "syncing") || editing ? " disabled" : "";
    const badgeLabel = editing ? translate("Editing on this device") : statusLabel(record);
    return `
      <article class="offline-queue-item ${escapeHtml(statusClass(record))}" data-queue-id="${escapeHtml(record.id)}">
        ${thumbs ? `<div class="offline-queue-thumbs">${thumbs}</div>` : ""}
        <div class="offline-queue-body">
          <div class="offline-queue-head">
            <strong>${escapeHtml(payload.site_name || translate("Untitled contribution"))}</strong>
            <span class="offline-status-badge">${escapeHtml(badgeLabel)}</span>
          </div>
          <p class="muted small-note offline-queue-meta">${escapeHtml(metaParts.join(" · "))}</p>
          ${errorHtml}
          ${retryText}
          ${links.length ? `<p class="offline-queue-links">${links.join(" · ")}</p>` : ""}
          <div class="offline-queue-actions">
            ${editAllowed ? `<button type="button" class="button small secondary" data-offline-edit="${escapeHtml(record.id)}"${editDisabled}>${escapeHtml(translate(editing ? "Editing…" : "Edit"))}</button>` : ""}
            <button type="button" class="button small secondary" data-offline-retry="${escapeHtml(record.id)}"${retryDisabled}>${escapeHtml(translate("Retry now"))}</button>
            <button type="button" class="button small ghost" data-offline-remove="${escapeHtml(record.id)}"${removeDisabled}>${escapeHtml(translate("Remove from this device"))}</button>
          </div>
          ${details}
        </div>
      </article>
    `;
  }

  function renderQueue(records) {
    if (typeof document === "undefined") return;
    const list = Array.isArray(records) ? records : lastQueue;
    lastQueue = list;
    const container = document.getElementById("offlineQueueList");
    const empty = document.getElementById("offlineQueueEmpty");
    if (!container) return;
    revokePreviewUrls();
    const sorted = list.slice().sort((a, b) => {
      const aDone = isCompletedStatus(a.status) ? 1 : 0;
      const bDone = isCompletedStatus(b.status) ? 1 : 0;
      if (aDone !== bDone) return aDone - bDone;
      if (aDone) return Number(b.updatedAt ? Date.parse(b.updatedAt) : 0) - Number(a.updatedAt ? Date.parse(a.updatedAt) : 0);
      return String(a.createdAt).localeCompare(String(b.createdAt));
    });
    if (empty) empty.hidden = sorted.length > 0;
    container.innerHTML = sorted.map(queueCardHtml).join("");
    const pending = pendingPhotoCount(sorted);
    const pendingItems = sorted.filter((record) => isPendingStatus(record.status)).length;
    const pendingText = pending > 0
      ? (pending === 1
          ? translate("1 photograph pending upload")
          : translate("{count} photographs pending upload", { count: pending }))
      : "";
    const summary = document.getElementById("pendingUploadSummary");
    if (summary) {
      if (pending > 0) {
        summary.textContent = pendingText;
        summary.dataset.pendingItems = String(pendingItems);
        summary.classList.add("has-pending");
      } else {
        summary.textContent = translate("No pending uploads");
        summary.dataset.pendingItems = "0";
        summary.classList.remove("has-pending");
      }
    }
    const mobileBadge = document.getElementById("mobilePendingBadge");
    if (mobileBadge) {
      mobileBadge.hidden = pending === 0;
      mobileBadge.textContent = pendingText;
      if (pending > 0) mobileBadge.dataset.pendingItems = String(pendingItems);
      else delete mobileBadge.dataset.pendingItems;
    }
    updateIndicator();
  }

  function updateIndicator() {
    if (typeof document === "undefined") return;
    const indicator = document.getElementById("offlineIndicator");
    const text = document.getElementById("offlineIndicatorText");
    const button = document.getElementById("syncNowBtn");
    const help = document.getElementById("offlineHelp");
    const pending = pendingPhotoCount(lastQueue);
    if (indicator) {
      indicator.classList.toggle("is-offline", !online);
      indicator.classList.toggle("is-online", online);
      indicator.dataset.state = online ? "online" : "offline";
    }
    if (text) {
      if (syncing) {
        text.textContent = translate("Syncing pending photographs…");
      } else if (!online) {
        text.textContent = translate("Offline — saved on this device only");
      } else {
        text.textContent = translate("Online");
      }
    }
    if (button) {
      button.disabled = syncing || !online || pending === 0;
      button.textContent = syncing ? translate("Syncing…") : translate("Sync now");
      button.setAttribute("aria-busy", syncing ? "true" : "false");
    }
    if (help) {
      if (!online) {
        help.textContent = translate("You are offline. Photos and metadata are saved on this device and are not uploaded to Wikimedia Commons until you reconnect and synchronise.");
      } else if (!config.signedIn) {
        help.textContent = translate("Sign in with Wikimedia before syncing queued photographs.");
      } else if (pending > 0) {
        help.textContent = translate("Connectivity is available. Use Sync now or wait for automatic synchronisation.");
      } else {
        help.textContent = translate("Offline mode keeps your photos, metadata and campaign choice on this device until connectivity returns.");
      }
    }
  }

  // ---- Queue API ----------------------------------------------------------
  function normalizeQueuePhotos(photosInput) {
    return (Array.isArray(photosInput) ? photosInput : []).map((photo, index) => {
      const blob = photo.blob || photo.file || photo;
      return {
        name: photo.name || blob.name || `photo-${index + 1}.jpg`,
        type: photo.type || blob.type || "image/jpeg",
        size: Number(photo.size || blob.size || 0),
        lastModified: Number(photo.lastModified || blob.lastModified || Date.now()),
        sha1: photo.sha1 || "",
        blob
      };
    });
  }

  async function rejectQueuedDuplicatePhotos(normalizedPhotos, excludeId) {
    const existing = await getQueue();
    const existingShas = new Set();
    existing.forEach((record) => {
      if (record.id === excludeId) return;
      (record.photos || []).forEach((photo) => {
        if (photo.sha1) existingShas.add(photo.sha1);
      });
    });
    const duplicate = normalizedPhotos.find(
      (photo) => photo.sha1 && existingShas.has(photo.sha1)
    );
    if (duplicate) {
      const error = new Error(translate("This photo is already saved in the offline queue."));
      error.code = "duplicate_local";
      error.sha1 = duplicate.sha1;
      throw error;
    }
  }

  async function enqueueContribution(input) {
    const photosInput = Array.isArray(input.photos) ? input.photos : [];
    if (!photosInput.length) throw new Error(translate("Choose at least one photo."));
    const id = input.clientId || newClientId();
    const normalizedPhotos = normalizeQueuePhotos(photosInput);
    await rejectQueuedDuplicatePhotos(normalizedPhotos, id);
    const payload = { ...(input.payload || {}), client_id: id };
    const record = {
      id,
      clientId: id,
      owner: input.owner || config.username || "",
      campaignName: input.campaignName || "",
      createdAt: input.createdAt || nowIso(),
      updatedAt: nowIso(),
      status: "pending",
      attempts: 0,
      nextRetryAt: 0,
      lastError: "",
      dirty: false,
      serverId: null,
      serverStatus: null,
      qid: null,
      commonsFile: null,
      photos: normalizedPhotos,
      payload
    };
    await putQueueItem(record);
    await registerBackgroundSync();
    lastQueue = await getQueue();
    renderQueue(lastQueue);
    scheduleRetryTimer();
    return record;
  }

  async function beginEdit(id) {
    if (!id || syncing) return null;
    const record = await getQueueItem(id);
    if (!canEditRecord(record)) return null;
    editingIds.add(id);
    return record;
  }

  function endEdit(id) {
    if (!id) return;
    if (editingIds.delete(id)) scheduleRetryTimer();
  }

  async function updateContribution(id, input = {}) {
    const existing = await getQueueItem(id);
    if (!existing) {
      throw new Error(translate("This saved contribution is no longer on this device."));
    }
    if (!canEditRecord(existing)) {
      throw new Error(
        translate("This contribution can no longer be edited because it has already been uploaded.")
      );
    }
    const photosInput = Array.isArray(input.photos) ? input.photos : [];
    if (!photosInput.length) throw new Error(translate("Choose at least one photo."));
    const normalizedPhotos = normalizeQueuePhotos(photosInput);
    await rejectQueuedDuplicatePhotos(normalizedPhotos, existing.id);
    const payload = {
      ...(input.payload || {}),
      client_id: existing.clientId || existing.id
    };
    const next = {
      ...existing,
      owner: input.owner || existing.owner || config.username || "",
      campaignName: input.campaignName || "",
      updatedAt: nowIso(),
      status: "pending",
      attempts: 0,
      nextRetryAt: 0,
      lastError: "",
      // When a server draft already exists, the sync engine replaces that
      // draft on the next attempt so the edited metadata reaches the server.
      dirty: Boolean(existing.serverId),
      qid: input.payload && Object.prototype.hasOwnProperty.call(input.payload, "qid")
        ? (input.payload.qid || null)
        : existing.qid,
      photos: normalizedPhotos,
      payload
    };
    await putQueueItem(next);
    await registerBackgroundSync();
    lastQueue = await getQueue();
    renderQueue(lastQueue);
    scheduleRetryTimer();
    return next;
  }

  // ---- Synchronisation engine --------------------------------------------
  class SyncError extends Error {
    constructor(message, options = {}) {
      super(message);
      this.name = "SyncError";
      this.status = options.status || 0;
      this.temporary = Boolean(options.temporary);
      this.network = Boolean(options.network);
      this.auth = Boolean(options.auth);
      this.data = options.data || null;
    }
  }

  function isTemporaryStatus(status) {
    return status === 408 || status === 425 || status === 429 || status >= 500;
  }

  async function parseJson(response) {
    try {
      return await response.json();
    } catch (_) {
      return {};
    }
  }

  async function requestJson(url, options = {}) {
    let response;
    try {
      response = await global.fetch(url, {
        credentials: "same-origin",
        cache: "no-store",
        ...options
      });
    } catch (err) {
      throw new SyncError(
        (err && err.message) || translate("Network unavailable. The contribution is still saved on this device."),
        { temporary: true, network: true }
      );
    }
    const data = await parseJson(response);
    if (!response.ok) {
      const message = data.error || translate("Sync failed ({status}).", { status: response.status });
      throw new SyncError(message, {
        status: response.status,
        temporary: isTemporaryStatus(response.status),
        auth: response.status === 401,
        data
      });
    }
    return data;
  }

  async function requestForm(url, formData) {
    let response;
    try {
      response = await global.fetch(url, {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        body: formData
      });
    } catch (err) {
      throw new SyncError(
        (err && err.message) || translate("Network unavailable. The contribution is still saved on this device."),
        { temporary: true, network: true }
      );
    }
    const data = await parseJson(response);
    if (!response.ok) {
      throw new SyncError(
        data.error || translate("Sync failed ({status}).", { status: response.status }),
        {
          status: response.status,
          temporary: isTemporaryStatus(response.status),
          auth: response.status === 401,
          data
        }
      );
    }
    return data;
  }

  function buildSubmissionFormData(record) {
    const formData = new global.FormData();
    const payload = record.payload || {};
    Object.keys(payload).forEach((key) => {
      if (key === "photo" || key === "photo_count") return;
      const value = payload[key];
      if (value === undefined || value === null) return;
      formData.append(key, String(value));
    });
    formData.set("client_id", record.clientId || record.id);
    (record.photos || []).forEach((photo) => {
      formData.append("photo", photo.blob, photo.name || "photo.jpg");
    });
    return formData;
  }

  function extractSubmissionPayload(data) {
    if (!data) return null;
    return data.submission || data;
  }

  async function lookupServerSubmission(record) {
    if (record.serverId) {
      try {
        const data = await requestJson(`/api/submissions/${encodeURIComponent(record.serverId)}`);
        const submission = extractSubmissionPayload(data);
        if (submission && submission.id) return submission;
      } catch (err) {
        if (err.auth) throw err;
        if (err.status !== 404) throw err;
        record.serverId = null;
        record.serverStatus = null;
        await putQueueItem(record);
      }
    }
    try {
      const data = await requestJson(
        `/api/submissions/lookup?client_id=${encodeURIComponent(record.clientId || record.id)}`
      );
      const submission = extractSubmissionPayload(data);
      return submission && submission.id ? submission : null;
    } catch (err) {
      if (err.status === 404) return null;
      throw err;
    }
  }

  function applyServerSubmission(record, submission) {
    if (!submission) return record;
    if (submission.id) record.serverId = submission.id;
    if (submission.combined_status) record.serverStatus = submission.combined_status;
    if (submission.qid) record.qid = submission.qid;
    if (submission.commons_file) record.commonsFile = submission.commons_file;
    const photos = Array.isArray(submission.photos) ? submission.photos : [];
    const uploaded = photos.filter((photo) => photo.commons_file);
    if (uploaded.length && !record.commonsFile) record.commonsFile = uploaded[0].commons_file;
    return record;
  }

  async function markPublished(record, data) {
    const submission = extractSubmissionPayload(data) || {};
    applyServerSubmission(record, submission);
    if (data && data.qid) record.qid = data.qid;
    if (data && data.commons_file) record.commonsFile = data.commons_file;
    record.status = "published";
    record.serverStatus = "PUBLISHED";
    record.attempts = 0;
    record.nextRetryAt = 0;
    record.dirty = false;
    record.lastError = (data && data.warning) || "";
    record.syncedAt = nowIso();
    await putQueueItem(record);
    return { status: "published", record, data };
  }

  async function syncQueueItem(record, options = {}) {
    const manual = Boolean(options.manual);
    let current = await putQueueItem({
      ...record,
      status: "syncing",
      lastError: manual ? "" : record.lastError,
      nextRetryAt: 0
    });
    try {
      if (current.dirty && current.serverId) {
        // The contributor edited metadata or photos after the server draft was
        // created. Replace that draft so a publish cannot upload stale fields.
        try {
          await requestJson(
            `/api/submissions/${encodeURIComponent(current.serverId)}`,
            { method: "DELETE" }
          );
        } catch (err) {
          // A draft removed elsewhere (or never created) is already gone.
          if (err.status !== 404) throw err;
        }
        current = await putQueueItem({
          ...current,
          serverId: null,
          serverStatus: null,
          qid: null,
          commonsFile: null,
          dirty: false
        });
      }
      let server = await lookupServerSubmission(current);
      if (!server) {
        const data = await requestForm("/api/submissions", buildSubmissionFormData(current));
        server = extractSubmissionPayload(data);
        if (!server || !server.id) {
          throw new SyncError(translate("The server did not return the saved contribution."), {
            temporary: true
          });
        }
        applyServerSubmission(current, server);
        current.status = "syncing";
        await putQueueItem(current);
      } else {
        applyServerSubmission(current, server);
        await putQueueItem(current);
      }

      if (server.combined_status === "PUBLISHED") {
        return await markPublished(current, { submission: server });
      }

      let publishData;
      try {
        publishData = await requestJson(
          `/api/submissions/${encodeURIComponent(current.serverId)}/publish`,
          { method: "POST" }
        );
      } catch (err) {
        if (err.status === 409) {
          // Another tab/worker is already publishing this contribution;
          // retry after backoff instead of treating it as a permanent error.
          err.temporary = true;
        }
        if (err.data && err.data.commons_file) {
          current.commonsFile = err.data.commons_file;
          current.serverStatus = "PARTIAL_COMMONS";
          await putQueueItem(current);
        }
        throw err;
      }
      const submission = extractSubmissionPayload(publishData) || {};
      applyServerSubmission(current, submission);
      if (publishData && publishData.qid) current.qid = publishData.qid;
      if (publishData && publishData.commons_file) current.commonsFile = publishData.commons_file;

      if (submission.combined_status === "PUBLISHED" || publishData.already_published) {
        return await markPublished(current, publishData);
      }
      if (submission.combined_status === "PENDING_LIVE_WRITE" || publishData.note) {
        current.status = "staged";
        current.attempts = 0;
        current.nextRetryAt = 0;
        current.lastError = publishData.note || submission.publish_error || "";
        current.syncedAt = nowIso();
        await putQueueItem(current);
        return { status: "staged", record: current, data: publishData };
      }
      throw new SyncError(
        submission.publish_error || translate("The server did not confirm publication."),
        { temporary: true, data: publishData }
      );
    } catch (err) {
      const syncError = err instanceof SyncError
        ? err
        : new SyncError(err.message || translate("Sync failed."), { temporary: true });
      if (syncError.auth) {
        const next = {
          ...current,
          status: "needs_auth",
          nextRetryAt: 0,
          lastError: syncError.message || translate("Sign in with Wikimedia before syncing queued photographs.")
        };
        await putQueueItem(next);
        return { status: "needs_auth", record: next, error: syncError };
      }
      if (syncError.temporary) {
        const attempts = (Number(current.attempts) || 0) + 1;
        const delay = computeBackoffDelay(attempts);
        const next = {
          ...current,
          status: "retry",
          attempts,
          nextRetryAt: Date.now() + delay,
          lastError: syncError.message,
          serverStatus: current.serverStatus || (syncError.data && syncError.data.commons_file ? "PARTIAL_COMMONS" : current.serverStatus)
        };
        if (syncError.data && syncError.data.commons_file) next.commonsFile = syncError.data.commons_file;
        await putQueueItem(next);
        return { status: "retry", record: next, error: syncError, delay };
      }
      const next = {
        ...current,
        status: "failed",
        nextRetryAt: 0,
        lastError: syncError.message
      };
      await putQueueItem(next);
      return { status: "failed", record: next, error: syncError };
    }
  }

  async function syncPendingQueue(options = {}) {
    const manual = Boolean(options.manual);
    if (syncing) {
      return syncPromise || { busy: true };
    }
    if (!isOnline()) {
      if (manual) {
        notify(
          translate("You are offline. Pending photographs will synchronise when connectivity returns."),
          "warning"
        );
      }
      updateIndicator();
      return { offline: true };
    }
    if (typeof global.fetch !== "function") return { error: "fetch unavailable" };

    syncing = true;
    updateIndicator();
    renderQueue(lastQueue);
    syncPromise = (async () => {
      const summary = {
        processed: 0,
        published: 0,
        staged: 0,
        failed: 0,
        retry: 0,
        needsAuth: 0,
        offline: false
      };
      try {
        let records = await getQueue();
        // Recover items left in "syncing" if the application closed unexpectedly.
        for (const record of records) {
          if (record.status === "syncing") {
            record.status = "retry";
            record.nextRetryAt = 0;
            await putQueueItem(record);
          }
        }
        records = await getQueue();
        const now = Date.now();
        const candidates = records.filter((record) => {
          if (!isPendingStatus(record.status)) return false;
          // Never upload a record while its edit form is open.
          if (isEditing(record.id)) return false;
          if (record.status === "syncing") return manual;
          if (manual) return true;
          if (record.status === "failed" || record.status === "needs_auth") return false;
          const due = Number(record.nextRetryAt) || 0;
          return !due || due <= now;
        });
        if (manual) {
          for (const candidate of candidates) {
            const fresh = await getQueueItem(candidate.id);
            if (fresh && fresh.status === "failed") {
              fresh.status = "pending";
              fresh.attempts = 0;
              fresh.nextRetryAt = 0;
              await putQueueItem(fresh);
            }
          }
        }
        for (const candidate of candidates) {
          const record = await getQueueItem(candidate.id);
          if (!record || !isPendingStatus(record.status)) continue;
          if (isEditing(record.id)) continue;
          if (!manual && record.status === "failed") continue;
          const result = await syncQueueItem(record, { manual });
          summary.processed += 1;
          if (result.status === "published") summary.published += 1;
          else if (result.status === "staged") summary.staged += 1;
          else if (result.status === "needs_auth") {
            summary.needsAuth += 1;
            break;
          } else if (result.status === "failed") summary.failed += 1;
          else if (result.status === "retry") {
            summary.retry += 1;
            if (result.error && result.error.network) {
              summary.offline = true;
              setOnline(false, { autoSync: false, fromSync: true });
              break;
            }
          }
        }
      } catch (err) {
        summary.error = err.message || String(err);
      } finally {
        lastQueue = await getQueue().catch(() => lastQueue);
        syncing = false;
        updateIndicator();
        renderQueue(lastQueue);
        scheduleRetryTimer();
        if (summary.published > 0) {
          notify(
            summary.published === 1
              ? translate("Published 1 queued contribution to Wikimedia Commons and Wikidata.")
              : translate("Published {count} queued contributions to Wikimedia Commons and Wikidata.", { count: summary.published }),
            "success"
          );
        }
        if (summary.staged > 0) {
          notify(
            translate("Saved {count} queued contribution(s) on the server, but live Wikimedia uploads are off; nothing was uploaded to Commons.", { count: summary.staged }),
            "warning"
          );
        }
        if (summary.needsAuth > 0) {
          notify(translate("Sign in with Wikimedia to synchronise pending photographs."), "warning");
        } else if (summary.retry > 0 && !summary.offline) {
          notify(
            translate("Sync failed for {count} contribution(s); it will retry automatically with backoff.", { count: summary.retry }),
            "warning"
          );
        } else if (summary.failed > 0) {
          notify(
            translate("{count} queued contribution(s) need attention and were not uploaded.", { count: summary.failed }),
            "error"
          );
        } else if (manual && summary.processed === 0 && !summary.error) {
          notify(translate("No pending photographs to synchronise."), "info");
        }
      }
      return summary;
    })();
    try {
      return await syncPromise;
    } finally {
      syncPromise = null;
    }
  }

  async function retryQueueItem(id) {
    if (!id) return;
    if (isEditing(id)) {
      notify(translate("Finish editing this contribution before retrying it."), "warning");
      return;
    }
    if (!isOnline()) {
      notify(
        translate("You are offline. Pending photographs will synchronise when connectivity returns."),
        "warning"
      );
      return;
    }
    const record = await getQueueItem(id);
    if (!record) return;
    await putQueueItem({
      ...record,
      status: "pending",
      attempts: 0,
      nextRetryAt: 0,
      lastError: ""
    });
    lastQueue = await getQueue();
    renderQueue(lastQueue);
    return syncPendingQueue({ manual: true });
  }

  async function removeQueueItem(id) {
    if (!id) return;
    if (isEditing(id)) {
      notify(translate("Finish editing this contribution before removing it."), "warning");
      return;
    }
    if (syncing) {
      const record = await getQueueItem(id);
      if (record && record.status === "syncing") {
        notify(translate("Wait for synchronisation to finish before removing this contribution."), "warning");
        return;
      }
    }
    await deleteQueueItem(id);
    lastQueue = await getQueue();
    renderQueue(lastQueue);
    scheduleRetryTimer();
    notify(translate("Removed from this device."), "success");
  }

  async function removeQueueItemWithConfirm(id) {
    const confirm = typeof global.confirmDialog === "function"
      ? await global.confirmDialog({
          title: translate("Remove saved contribution?"),
          message: translate("Remove this contribution and its photos from this device? Nothing already published on Wikimedia is deleted."),
          confirmLabel: translate("Remove from this device"),
          cancelLabel: translate("Keep"),
          danger: true
        })
      : (typeof global.confirm === "function"
          ? global.confirm(translate("Remove this contribution and its photos from this device?"))
          : true);
    if (!confirm) return;
    await removeQueueItem(id);
  }

  // ---- Wiring -------------------------------------------------------------
  function bindUi() {
    if (typeof document === "undefined") return;
    const syncBtn = document.getElementById("syncNowBtn");
    syncBtn?.addEventListener("click", () => {
      syncPendingQueue({ manual: true });
    });
    const language = document.getElementById("uiLanguage");
    language?.addEventListener("change", () => handleLanguageChange(language));
    const queue = document.getElementById("offlineQueueList");
    queue?.addEventListener("click", (event) => {
      const edit = event.target.closest("[data-offline-edit]");
      if (edit) {
        event.preventDefault();
        if (typeof global.editQueuedContribution === "function") {
          global.editQueuedContribution(edit.dataset.offlineEdit);
        }
        return;
      }
      const retry = event.target.closest("[data-offline-retry]");
      if (retry) {
        event.preventDefault();
        retryQueueItem(retry.dataset.offlineRetry);
        return;
      }
      const remove = event.target.closest("[data-offline-remove]");
      if (remove) {
        event.preventDefault();
        removeQueueItemWithConfirm(remove.dataset.offlineRemove);
      }
    });
  }

  async function init() {
    if (initialized) return;
    initialized = true;
    bindUi();
    if (typeof window !== "undefined") {
      window.addEventListener("online", () => {
        handleOnlineEvent();
      });
      window.addEventListener("offline", () => {
        handleOfflineEvent();
      });
      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible" && isOnline()) {
          if (pendingPhotoCount(lastQueue) > 0) scheduleRetryTimer();
        }
      });
    }
    registerServiceWorker();
    refreshCampaignsFromConfig();
    if (config.username) {
      safeStorageSet("wikipin.username", config.username);
    } else if (isOnline()) {
      // A fresh online page render is the source of truth for auth state.
      safeStorageSet("wikipin.username", "");
    }
    try {
      if (global.navigator && global.navigator.storage && typeof global.navigator.storage.persist === "function") {
        global.navigator.storage.persist().catch(() => {});
      }
    } catch (_) {}
    updateIndicator();
    try {
      lastQueue = await getQueue();
      // A fresh page render with an authenticated session means the previous
      // "sign in" pause can be lifted and auto-sync can try again.
      if (config.signedIn && isOnline() && lastQueue.some((r) => r.status === "needs_auth")) {
        for (const record of lastQueue.filter((r) => r.status === "needs_auth")) {
          await putQueueItem({ ...record, status: "pending", nextRetryAt: 0, attempts: 0 });
        }
        lastQueue = await getQueue();
      }
    } catch (err) {
      lastQueue = [];
      notify(
        err.message || translate("Offline storage is unavailable in this browser."),
        "error"
      );
    }
    renderQueue(lastQueue);
    await probeConnectivity().catch(() => false);
    updateIndicator();
    if (isOnline()) {
      precacheLanguagePages();
      scheduleRetryTimer();
    } else {
      loadCachedCampaignsAsync().then((cached) => populateCampaignSelect(cached));
      scheduleOfflineProbe();
    }
  }

  const api = {
    init,
    isOnline,
    setOnline,
    probeConnectivity,
    computeBackoffDelay,
    newClientId,
    cacheCampaigns,
    loadCachedCampaigns,
    loadCachedCampaignsAsync,
    populateCampaignSelect,
    getAutosaveDraft,
    saveAutosaveDraft,
    clearAutosaveDraft,
    getQueue,
    getQueueItem,
    putQueueItem,
    deleteQueueItem,
    enqueueContribution,
    updateContribution,
    beginEdit,
    endEdit,
    canEditRecord,
    isEditing,
    syncPendingQueue,
    syncQueueItem,
    retryQueueItem,
    removeQueueItem,
    renderQueue,
    updateIndicator,
    registerBackgroundSync,
    precacheLanguagePages,
    pendingPhotoCount,
    isPendingStatus,
    statusLabel,
    BASE_RETRY_MS,
    MAX_RETRY_MS
  };

  global.TMOffline = api;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }

  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", init);
    } else {
      init();
    }
  }
})(typeof window !== "undefined" ? window : globalThis);

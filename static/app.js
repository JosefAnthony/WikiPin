const $ = (selector, root = document) => root.querySelector(selector);
const config = window.TM_CONFIG || {};
const INSTALL_HINT_STORAGE_KEY = "wikipin.installHintDismissed";
let deferredInstallPrompt = null;
let installPromptBound = false;

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;"
  }[c]));
}

function setButtonLoading(button, isLoading, label) {
  if (!button) return;
  if (isLoading) {
    if (!button.dataset.originalHtml) button.dataset.originalHtml = button.innerHTML;
    button.disabled = true;
    button.classList.add("is-loading");
    button.setAttribute("aria-busy", "true");
    button.innerHTML = '<span class="spinner" aria-hidden="true"></span>' + escapeHtml(label || t("Working..."));
  } else {
    button.disabled = false;
    button.classList.remove("is-loading");
    button.setAttribute("aria-busy", "false");
    if (button.dataset.originalHtml) {
      button.innerHTML = button.dataset.originalHtml;
      delete button.dataset.originalHtml;
    }
  }
}

function toast(message, type = "info") {
  const area = $("#toastArea");
  if (!area) return;
  const el = document.createElement("div");
  el.className = "toast toast-" + type;
  el.setAttribute("role", type === "error" ? "alert" : "status");
  const text = document.createElement("span");
  text.textContent = message;
  const close = document.createElement("button");
  close.type = "button";
  close.className = "toast-close";
  close.setAttribute("aria-label", t("Dismiss notification"));
  close.textContent = "\u00d7";
  close.addEventListener("click", () => el.remove());
  el.append(text, close);
  area.appendChild(el);
  setTimeout(() => { if (el.isConnected) el.remove(); }, 7000);
}

function confirmDialog({ title, message, confirmLabel, cancelLabel, danger, confirmValue = "confirm" }) {
  const dialog = $("#confirmDialog");
  if (!dialog) return Promise.resolve(false);
  $("#confirmTitle").textContent = title || t("Please confirm");
  const msg = $("#confirmMessage");
  msg.innerHTML = typeof message === "string" ? `<p>${escapeHtml(message)}</p>` : message;
  const ok = $("#confirmOk");
  const cancel = $("#confirmCancel");
  ok.textContent = confirmLabel || t("Confirm");
  cancel.textContent = cancelLabel || t("Cancel");
  const isDanger = danger !== false;
  ok.classList.toggle("danger", isDanger);
  ok.classList.toggle("primary", !isDanger);
  ok.value = confirmValue;
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === confirmValue), { once: true });
  });
}

function setFormMessage(text, kind = "") {
  const el = $("#message");
  if (!el) return;
  el.textContent = text || "";
  el.className = "form-message" + (kind ? " " + kind : "");
}

function isSignedIn() {
  return Boolean(config.signedIn);
}

function offlineApi() {
  return window.TMOffline || null;
}

function isOfflineMode() {
  const api = offlineApi();
  if (api && typeof api.isOnline === "function") return !api.isOnline();
  return typeof navigator !== "undefined" && navigator.onLine === false;
}

// ---- PWA install prompt --------------------------------------------------
function isStandaloneMode() {
  try {
    if (window.matchMedia) {
      if (window.matchMedia("(display-mode: standalone)").matches) return true;
      if (window.matchMedia("(display-mode: fullscreen)").matches) return true;
      if (window.matchMedia("(display-mode: minimal-ui)").matches) return true;
    }
  } catch (_) {}
  return window.navigator.standalone === true;
}

function isIosDevice() {
  const nav = window.navigator || {};
  const ua = nav.userAgent || "";
  const touchMac = nav.platform === "MacIntel" && nav.maxTouchPoints > 1;
  return /iPad|iPhone|iPod/.test(ua) || touchMac;
}

function installHintDismissed() {
  try {
    return window.localStorage.getItem(INSTALL_HINT_STORAGE_KEY) === "1";
  } catch (_) {
    return false;
  }
}

function setInstallHintDismissed() {
  try {
    window.localStorage.setItem(INSTALL_HINT_STORAGE_KEY, "1");
  } catch (_) {}
}

function updateInstallUi({ revealHint = false } = {}) {
  const button = $("#installAppBtn");
  const hint = $("#installHint");
  if (!button || !hint) return;
  if (isStandaloneMode()) {
    button.hidden = true;
    hint.hidden = true;
    return;
  }
  const ios = isIosDevice();
  button.hidden = !(deferredInstallPrompt || ios);
  if (ios) {
    hint.hidden = !(revealHint || !installHintDismissed());
  } else {
    hint.hidden = true;
  }
}

async function handleInstallClick() {
  if (isStandaloneMode()) return;
  if (deferredInstallPrompt) {
    const promptEvent = deferredInstallPrompt;
    deferredInstallPrompt = null;
    try {
      promptEvent.prompt();
      await promptEvent.userChoice;
    } catch (_) {}
    updateInstallUi();
    return;
  }
  if (isIosDevice()) updateInstallUi({ revealHint: true });
}

function initInstallPrompt() {
  if (installPromptBound) return;
  installPromptBound = true;
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredInstallPrompt = event;
    updateInstallUi();
  });
  window.addEventListener("appinstalled", () => {
    deferredInstallPrompt = null;
    const hint = $("#installHint");
    if (hint) hint.hidden = true;
    updateInstallUi();
    toast(t("WikiPin installed on this device."), "success");
  });
  $("#installAppBtn")?.addEventListener("click", () => {
    handleInstallClick();
  });
  $("#dismissInstallHintBtn")?.addEventListener("click", () => {
    setInstallHintDismissed();
    const hint = $("#installHint");
    if (hint) hint.hidden = true;
  });
  updateInstallUi();
}

// ---- Steps ---------------------------------------------------------------
function parseCoord(value) {
  if (value === null || value === undefined || value === "") return null;
  const n = Number.parseFloat(value);
  return Number.isFinite(n) ? n : null;
}

function hasCoords() {
  return parseCoord($("#latitude")?.value) !== null && parseCoord($("#longitude")?.value) !== null;
}

function selectedRadioValue(name) {
  return document.querySelector(`input[name="${name}"]:checked`)?.value || "";
}

function releaseRightsState() {
  const origin = selectedRadioValue("work_origin");
  return {
    origin,
    authorship: origin === "own" ? selectedRadioValue("authorship") : "",
    license: selectedRadioValue("license"),
    customLicense: $("#licenseOther")?.value.trim() || "",
    sourceAuthor: $("#sourceAuthor")?.value.trim() || "",
    sourceUrl: $("#sourceUrl")?.value.trim() || ""
  };
}

function syncReleaseRightsUi() {
  const state = releaseRightsState();
  const authorshipFields = $("#authorshipFields");
  const otherFields = $("#otherSourceFields");
  const aiWarning = $("#aiWarning");
  const customWrap = $("#customLicenseWrap");
  if (authorshipFields) authorshipFields.hidden = state.origin !== "own";
  if (otherFields) otherFields.hidden = state.origin !== "other";
  if (aiWarning) aiWarning.hidden = !(state.origin === "own" && state.authorship === "ai");
  if (customWrap) customWrap.hidden = state.license !== "other";
  const sourceAuthor = $("#sourceAuthor");
  const sourceUrl = $("#sourceUrl");
  const licenseOther = $("#licenseOther");
  if (sourceAuthor) sourceAuthor.required = state.origin === "other";
  if (sourceUrl) sourceUrl.required = state.origin === "other";
  if (licenseOther) licenseOther.required = state.license === "other";

  const summary = $("#rightsSummary");
  if (summary) {
    let originText = t("Choose release rights");
    if (state.origin === "own") {
      if (state.authorship === "ai") originText = t("AI-generated work");
      else if (state.authorship === "contains_others") originText = t("My work (contains work of others)");
      else if (state.authorship === "self") originText = t("I created this work myself");
      else originText = t("My own work");
    } else if (state.origin === "other") {
      originText = t("Created by someone else");
    }
    const licenseText = state.license === "other"
      ? (state.customLicense || t("custom license"))
      : (state.license || t("choose license"));
    summary.textContent = `${originText} · ${licenseText}`;
  }
}

function releaseRightsComplete() {
  const state = releaseRightsState();
  if (!state.origin) return false;
  if (state.origin === "own") {
    if (!state.authorship || state.authorship === "ai") return false;
  } else if (!state.sourceAuthor || !state.sourceUrl) {
    return false;
  }
  if (!state.license) return false;
  if (state.license === "other" && !state.customLicense) return false;
  return true;
}

function markStepState() {
  const hasPhoto = selectedPhotos.length > 0;
  const rightsOk = releaseRightsComplete();
  const duplicateBlocked = selectedPhotos.some((p) => p.status === "duplicate");
  const duplicateChecking = selectedPhotos.some((p) => p.status === "checking");
  const nameOk = Boolean($("#siteName")?.value.trim());
  const coordsOk = hasCoords();

  const steps = [
    hasPhoto && rightsOk && !duplicateBlocked && !duplicateChecking,
    nameOk && coordsOk
  ];

  document.querySelectorAll(".step-card").forEach((el, index) => {
    const done = Boolean(steps[index]);
    const active = !done && steps.slice(0, index).every(Boolean);
    el.classList.toggle("done", done);
    el.classList.toggle("active", active);
    if (done) el.setAttribute("data-state", "done");
    else if (active) el.setAttribute("data-state", "active");
    else el.setAttribute("data-state", "pending");
  });
}

// ---- Auth ----------------------------------------------------------------
async function refreshAuth() {
  const area = $("#authArea");
  const banner = $("#signinBanner");
  let authChecked = false;
  try {
    const res = await fetch("/api/auth/status");
    const data = await res.json();
    authChecked = true;
    if (data.authed) {
      config.signedIn = true;
      config.username = data.username || config.username || "";
      if (area) {
        area.innerHTML =
          '<span class="auth-user">' + escapeHtml(data.username || t("Signed in")) + "</span> " +
          '<a class="navlink navlink-muted" href="/logout">' + escapeHtml(t("Sign out")) + '</a>';
      }
      if (banner) banner.hidden = true;
    } else {
      config.signedIn = false;
      if (area) {
        area.innerHTML = '<a class="navlink navlink-button" href="/login">' + escapeHtml(t("Sign in with Wikimedia")) + '</a>';
      }
      if (banner) banner.hidden = false;
    }
  } catch (_) {
    // Keep server-rendered auth state if the status check fails.
  }
  if (isSignedIn()) {
    selectedPhotos
      .filter((p) => p.status === "unchecked")
      .forEach((entry) => checkPhotoDuplicateEntry(entry));
  }
  const api = offlineApi();
  if (api) {
    api.updateIndicator();
    if (authChecked && isSignedIn() && api.isOnline() && typeof api.syncPendingQueue === "function") {
      api.syncPendingQueue({ manual: false, auto: true });
    }
  }
  markStepState();
}

// ---- Photo preview / dropzone -------------------------------------------
const MAX_PHOTOS = 10;
const MAX_PHOTO_BYTES = 20 * 1024 * 1024;
const MAX_TOTAL_BYTES = 100 * 1024 * 1024;
let selectedPhotos = [];
let nextPhotoKey = 1;
let lastPhotoCoords = null;
let photoLocationRequest = 0;
let editingQueueId = null;

// ---- In-progress form autosave -------------------------------------------
const AUTOSAVE_DELAY_MS = 600;
let autosaveReady = false;
let autosaveSuppressed = false;
let autosaveTimer = null;
let autosaveWriteChain = Promise.resolve();
let autosaveBaselineDraft = "";
let autosaveSavedSignature = "";
let autosaveSavedPhotosSignature = null;
let pendingRestoreDraft = null;

function formatFileSize(bytes) {
  if (!Number.isFinite(bytes)) return "";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function commonsFileUrl(name) {
  const cleaned = String(name || "").replace(/^File:/i, "").replace(/ /g, "_");
  return "https://commons.wikimedia.org/wiki/File:" + encodeURIComponent(cleaned).replace(/%2F/gi, "/");
}

function photoStatusHtml(photo) {
  if (photo.status === "checking") {
    return '<div class="photo-status is-checking"><span class="spinner" aria-hidden="true"></span><span>' + escapeHtml(t("Checking Wikimedia Commons for duplicates...")) + '</span></div>';
  }
  if (photo.status === "unique") {
    return '<div class="photo-status is-ok">' + escapeHtml(t("No duplicate found on Wikimedia Commons.")) + '</div>';
  }
  if (photo.status === "error") {
    return '<div class="photo-status is-error">' +
      escapeHtml(t("Duplicate check unavailable: {error}. Duplicates are still checked when you save.", { error: photo.message || t("could not reach Commons") })) +
      "</div>";
  }
  if (photo.status === "duplicate") {
    const parts = [];
    const commons = photo.commons;
    if (commons) {
      const label = commons.title || ("File:" + (commons.name || t("existing file")));
      const href = commons.page_url || commonsFileUrl(commons.name);
      parts.push(escapeHtml(t("Already on Wikimedia Commons:")) + ' <a href="' + escapeHtml(href) +
        '" target="_blank" rel="noopener">' + escapeHtml(label) + "</a>.");
    }
    const local = photo.local;
    if (local) {
      if (local.is_own) {
        const site = local.site_name ? " " + escapeHtml(t("for {name}", { name: local.site_name })) : "";
        const where = local.commons_file
          ? " " + escapeHtml(t("It was published as")) + ' <a href="' + escapeHtml(commonsFileUrl(local.commons_file)) +
            '" target="_blank" rel="noopener">File:' + escapeHtml(local.commons_file) + "</a>."
          : "";
        parts.push(escapeHtml(t("You already submitted this photo")) + site + "." + where);
      } else {
        parts.push(escapeHtml(t("This photo has already been submitted to this tool.")));
      }
    }
    return '<div class="photo-status is-duplicate">' + escapeHtml(t("Duplicate image:")) + " " + parts.join(" ") +
      " " + escapeHtml(t("Please remove it or choose a different photo.")) + "</div>";
  }
  if (photo.status === "unchecked") {
    return '<div class="photo-status is-checking">' + escapeHtml(t("Sign in to check for duplicates before saving.")) + '</div>';
  }
  if (photo.status === "saved") {
    return '<div class="photo-status is-ok">' + escapeHtml(t("Saved on this device. It will be uploaded when you sync this contribution.")) + '</div>';
  }
  if (photo.status === "offline") {
    return '<div class="photo-status is-offline">' + escapeHtml(t("Offline — saved on this device. Duplicate check and Wikimedia upload will happen when you reconnect.")) + '</div>';
  }
  return "";
}

function renderPhotoList() {
  const preview = $("#preview");
  const fileName = $("#photoFileName");
  const dropzone = $("#photoDropzone");
  if (fileName) {
    fileName.textContent = selectedPhotos.length
      ? (selectedPhotos.length === 1
        ? t("{count} photo selected · click or drop to add more", { count: selectedPhotos.length })
        : t("{count} photos selected · click or drop to add more", { count: selectedPhotos.length }))
      : t("JPG, PNG or WEBP · up to 10 photos · 20 MB each");
  }
  if (dropzone) dropzone.classList.toggle("has-file", selectedPhotos.length > 0);
  if (!preview) return;
  if (!selectedPhotos.length) {
    preview.hidden = true;
    preview.innerHTML = "";
    return;
  }
  preview.hidden = false;
  preview.innerHTML = selectedPhotos.map((photo, index) => `
    <div class="photo-preview" data-photo-key="${escapeHtml(photo.key)}">
      <div class="preview-frame"><img src="${escapeHtml(photo.objectUrl)}" alt="${escapeHtml(t("Preview of {name}", { name: photo.file.name }))}"></div>
      <div class="preview-info">
        <strong>${escapeHtml(photo.file.name)}</strong>
        <span class="muted small-note">${escapeHtml([photo.file.type || t("image"), formatFileSize(photo.file.size)].filter(Boolean).join(" · "))}${selectedPhotos.length > 1 ? " · " + escapeHtml(t("Photo {n}", { n: index + 1 })) : ""}</span>
        ${photoStatusHtml(photo)}
        <button type="button" class="button small secondary" data-remove-photo-id="${escapeHtml(photo.key)}">${escapeHtml(t("Remove"))}</button>
      </div>
    </div>
  `).join("");
}

async function sha1Hex(file) {
  if (!(window.crypto && window.crypto.subtle && typeof file.arrayBuffer === "function")) return null;
  try {
    const digest = await crypto.subtle.digest("SHA-1", await file.arrayBuffer());
    return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
  } catch (_) {
    return null;
  }
}

async function checkPhotoDuplicateEntry(entry) {
  if (isOfflineMode()) {
    entry.status = "offline";
    entry.message = "";
    renderPhotoList();
    markStepState();
    return;
  }
  if (!isSignedIn()) {
    entry.status = "unchecked";
    renderPhotoList();
    markStepState();
    return;
  }
  entry.status = "checking";
  entry.message = "";
  renderPhotoList();
  markStepState();
  const isCurrent = () => selectedPhotos.includes(entry);
  try {
    const sha1 = await sha1Hex(entry.file);
    if (!isCurrent()) return;
    let response;
    if (sha1) {
      response = await fetch("/api/photo/duplicate-check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sha1 })
      });
    } else {
      const payload = new FormData();
      payload.append("photo", entry.file);
      response = await fetch("/api/photo/duplicate-check", { method: "POST", body: payload });
    }
    if (!isCurrent()) return;
    if (response.status === 401) {
      entry.status = "unchecked";
    } else {
      const data = await response.json().catch(() => ({}));
      if (!isCurrent()) return;
      if (!response.ok) throw new Error(data.error || t("Duplicate check failed."));
      if (data.commons_error && !data.duplicate) {
        entry.status = "error";
        entry.message = data.commons_error;
      } else {
        entry.status = data.duplicate ? "duplicate" : "unique";
        entry.local = data.local || null;
        entry.commons = data.commons || null;
      }
    }
  } catch (err) {
    if (!isCurrent()) return;
    entry.status = "error";
    entry.message = err.message || t("Could not check Wikimedia Commons.");
  }
  if (!isCurrent()) return;
  renderPhotoList();
  markStepState();
}

function removePhotoById(key) {
  const index = selectedPhotos.findIndex((p) => p.key === key);
  if (index === -1) return;
  const [removed] = selectedPhotos.splice(index, 1);
  URL.revokeObjectURL(removed.objectUrl);
  if (!selectedPhotos.length) {
    lastPhotoCoords = null;
    const photoBtn = $("#photoLocationBtn");
    if (photoBtn) photoBtn.disabled = true;
    updateLocationMessage(t("Tip: a photo with GPS metadata can fill this automatically."));
  }
  renderPhotoList();
  markStepState();
  scheduleAutosave();
}

function resetPhotoUi() {
  selectedPhotos.forEach((p) => URL.revokeObjectURL(p.objectUrl));
  selectedPhotos = [];
  photoLocationRequest++;
  lastPhotoCoords = null;
  const photoBtn = $("#photoLocationBtn");
  if (photoBtn) photoBtn.disabled = true;
  const dropzone = $("#photoDropzone");
  if (dropzone) dropzone.classList.remove("has-file", "drag-over");
  const photoInputs = [$("#photoCamera"), $("#photoGallery")];
  photoInputs.forEach((input) => {
    if (input) input.value = "";
  });
  renderPhotoList();
}

function clearPhoto() {
  resetPhotoUi();
  updateLocationMessage(t("Tip: a photo with GPS metadata can fill this automatically."));
  updateLocationStatus(hasCoords() ? t("Coordinates set") : t("No coordinates yet"), hasCoords() ? "ok" : "muted");
  markStepState();
  scheduleAutosave();
}

function addPhotos(files) {
  const incoming = (files || []).filter(Boolean);
  if (!incoming.length) return;
  const allowed = ["jpg", "jpeg", "png", "webp"];
  let totalBytes = selectedPhotos.reduce((sum, p) => sum + p.file.size, 0);
  const newEntries = [];
  for (const file of incoming) {
    const ext = (file.name.split(".").pop() || "").toLowerCase();
    const mime = (file.type || "").toLowerCase();
    if (["heic", "heif"].includes(ext) || ["image/heic", "image/heif"].includes(mime)) {
      toast(t('"{name}" is a HEIC/HEIF photo. Export it as JPG before uploading.', { name: file.name }), "error");
      continue;
    }
    if (!allowed.includes(ext)) {
      toast(t('"{name}" is not JPG, JPEG, PNG or WEBP.', { name: file.name }), "error");
      continue;
    }
    if (file.size > MAX_PHOTO_BYTES) {
      toast(t('"{name}" is larger than 20 MB.', { name: file.name }), "error");
      continue;
    }
    if (selectedPhotos.length >= MAX_PHOTOS) {
      toast(t("You can add up to {count} photos at a time.", { count: MAX_PHOTOS }), "error");
      break;
    }
    if (totalBytes + file.size > MAX_TOTAL_BYTES) {
      toast(t("The selected photos exceed the 100 MB total limit."), "error");
      break;
    }
    const duplicateSelection = selectedPhotos.some((p) =>
      p.file.name === file.name && p.file.size === file.size && p.file.lastModified === file.lastModified
    );
    if (duplicateSelection) continue;
    const entry = {
      key: "p" + (nextPhotoKey++),
      file,
      objectUrl: URL.createObjectURL(file),
      status: "unchecked",
      local: null,
      commons: null,
      message: ""
    };
    selectedPhotos.push(entry);
    newEntries.push(entry);
    totalBytes += file.size;
  }
  renderPhotoList();
  markStepState();
  newEntries.forEach((entry) => checkPhotoDuplicateEntry(entry));
  if (newEntries.length && (!hasCoords() || !lastPhotoCoords)) {
    readPhotoLocationFromFiles(newEntries.map((entry) => entry.file), { fill: !hasCoords() });
  }
  scheduleAutosave();
}

// ---- Location / map picker ----------------------------------------------
let coordMap = null;
let coordMarker = null;

function updateLocationStatus(text, kind = "muted") {
  const pill = $("#locationStatus");
  if (!pill) return;
  pill.textContent = text;
  pill.className = "status-pill " + (kind === "ok" ? "ok-pill" : kind === "warn" ? "warn-pill" : "muted-pill");
}

function updateLocationMessage(text) {
  const msg = $("#locationMessage");
  if (msg) msg.textContent = text || "";
}

function setCoords(lat, lon, { pan = true, status = t("Coordinates set"), kind = "ok" } = {}) {
  const latInput = $("#latitude");
  const lonInput = $("#longitude");
  if (!latInput || !lonInput) return;
  latInput.value = Number(lat).toFixed(7);
  lonInput.value = Number(lon).toFixed(7);
  updateLocationStatus(status, kind);
  syncMapFromInputs(pan);
  markStepState();
  scheduleAutosave();
}

function initCoordMap() {
  const el = $("#coordMap");
  if (!el || coordMap) return;
  if (typeof L === "undefined") {
    el.innerHTML = '<div class="map-fallback">' + escapeHtml(t("Map preview unavailable. You can still enter coordinates manually.")) + '</div>';
    return;
  }
  const center = config.defaultCenter || [20, 0];
  coordMap = L.map(el, { scrollWheelZoom: true }).setView(center, config.defaultZoom || 3);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; OpenStreetMap contributors'
  }).addTo(coordMap);

  coordMap.on("click", (e) => {
    setCoords(e.latlng.lat, e.latlng.lng, { pan: false, status: t("Location set from map"), kind: "ok" });
    updateLocationMessage(t("Coordinates updated from the map. Drag the pin for fine tuning."));
  });
}

function syncMapFromInputs(pan) {
  if (!coordMap) return;
  const lat = parseCoord($("#latitude")?.value);
  const lon = parseCoord($("#longitude")?.value);
  if (lat === null || lon === null) return;
  const latlng = [lat, lon];
  if (!coordMarker) {
    coordMarker = L.marker(latlng, { draggable: true }).addTo(coordMap);
    coordMarker.on("dragend", () => {
      const p = coordMarker.getLatLng();
      setCoords(p.lat, p.lng, { pan: false, status: t("Location adjusted on map"), kind: "ok" });
      updateLocationMessage(t("Coordinates updated by dragging the map pin."));
    });
  } else {
    coordMarker.setLatLng(latlng);
  }
  if (pan) coordMap.setView(latlng, Math.max(coordMap.getZoom(), 15));
}

function clearLocation() {
  const latInput = $("#latitude");
  const lonInput = $("#longitude");
  if (latInput) latInput.value = "";
  if (lonInput) lonInput.value = "";
  if (coordMap && coordMarker) {
    coordMap.removeLayer(coordMarker);
    coordMarker = null;
  }
  if (coordMap) coordMap.setView(config.defaultCenter || [20, 0], config.defaultZoom || 3);
  updateLocationStatus(t("No coordinates yet"), "muted");
  updateLocationMessage(t("Location cleared. Use a button above or type coordinates."));
  markStepState();
  scheduleAutosave();
}

function geolocationErrorMessage(err) {
  if (err && err.code === 1) return t("Location permission is blocked. Allow location access for this site in your browser settings, then try again.");
  if (err && err.code === 2) return t("Your device could not determine a location. Move outdoors or enable precise location, then try again.");
  if (err && err.code === 3) return t("Location timed out. Move outdoors or try again.");
  return t("Could not get location{detail}.", { detail: err && err.message ? ": " + err.message : "" });
}

function getCurrentPosition(options) {
  return new Promise((resolve, reject) => navigator.geolocation.getCurrentPosition(resolve, reject, options));
}

async function useCurrentLocation() {
  const btn = $("#locationBtn");
  if (window.isSecureContext === false) {
    updateLocationMessage(t("Location requires a secure HTTPS connection."));
    updateLocationStatus(t("Location unavailable"), "warn");
    return;
  }
  if (!navigator.geolocation) {
    updateLocationMessage(t("Your browser does not support geolocation."));
    updateLocationStatus(t("Location unavailable"), "warn");
    return;
  }
  updateLocationMessage(t("Getting your location..."));
  setButtonLoading(btn, true, t("Locating..."));
  try {
    let position;
    try {
      position = await getCurrentPosition({ enableHighAccuracy: true, timeout: 20000, maximumAge: 0 });
    } catch (err) {
      if (err && err.code === 1) throw err;
      updateLocationMessage(t("Precise location unavailable; trying an approximate location..."));
      position = await getCurrentPosition({ enableHighAccuracy: false, timeout: 30000, maximumAge: 60000 });
    }
    setCoords(position.coords.latitude, position.coords.longitude, { pan: true, status: t("Location from device"), kind: "ok" });
    updateLocationMessage(t("Location captured (accuracy about {meters} m). You can adjust it on the map.", { meters: Math.round(position.coords.accuracy) }));
  } catch (err) {
    updateLocationMessage(geolocationErrorMessage(err));
    updateLocationStatus(t("Location not set"), "warn");
  } finally {
    setButtonLoading(btn, false);
  }
}

async function readLocalPhotoGps(file) {
  const api = window.TMPhotoExif;
  if (!api || typeof api.readGpsFromFile !== "function") return null;
  try {
    return await api.readGpsFromFile(file);
  } catch (_) {
    return null;
  }
}

function applyPhotoLocation(latitude, longitude, { fill = true, photoBtn = $("#photoLocationBtn") } = {}) {
  lastPhotoCoords = { latitude, longitude };
  if (photoBtn) photoBtn.disabled = false;
  if (fill && !hasCoords()) {
    setCoords(latitude, longitude, { pan: true, status: t("Location from photo GPS"), kind: "ok" });
    updateLocationMessage(t("Location filled from the photo's GPS metadata. You can adjust it on the map."));
  } else {
    updateLocationMessage(t("Photo GPS found. Click “Use photo GPS” to apply it to the coordinates."));
  }
  return { found: true, latitude, longitude };
}

async function readPhotoLocation(file, { fill = true, silent = false } = {}) {
  const requestId = ++photoLocationRequest;
  if (!file) return { found: false };
  if (!silent) updateLocationMessage(t("Checking the photo for GPS location..."));
  const photoBtn = $("#photoLocationBtn");
  const localGps = await readLocalPhotoGps(file);
  if (requestId !== photoLocationRequest) return { found: false, stale: true };
  if (
    localGps &&
    Number.isFinite(localGps.latitude) &&
    Number.isFinite(localGps.longitude)
  ) {
    return applyPhotoLocation(localGps.latitude, localGps.longitude, { fill, photoBtn });
  }
  if (isOfflineMode()) {
    lastPhotoCoords = null;
    if (photoBtn) photoBtn.disabled = true;
    const error = t("No GPS location found in this photo. Use your location or enter coordinates manually.");
    if (!silent) {
      updateLocationMessage(error);
      if (!hasCoords()) updateLocationStatus(t("No coordinates yet"), "muted");
    }
    return { found: false, offline: true, error };
  }
  const payload = new FormData();
  payload.append("photo", file);
  try {
    const res = await fetch("/api/photo/location", { method: "POST", body: payload });
    if (requestId !== photoLocationRequest) return { found: false, stale: true };
    if (res.status === 401) {
      const message = t("Sign in to automatically read GPS from this photo. You can still enter coordinates manually.");
      if (!silent) updateLocationMessage(message);
      return { found: false, auth: true, error: message };
    }
    const data = await res.json().catch(() => ({}));
    if (requestId !== photoLocationRequest) return { found: false, stale: true };
    if (res.ok && data.latitude != null && data.longitude != null) {
      return applyPhotoLocation(data.latitude, data.longitude, { fill, photoBtn });
    }
    lastPhotoCoords = null;
    if (photoBtn) photoBtn.disabled = true;
    const error = data.error || t("No GPS location found in this photo. Use your location or enter coordinates manually.");
    if (!silent) {
      updateLocationMessage(error);
      if (!hasCoords()) updateLocationStatus(t("No coordinates yet"), "muted");
    }
    return { found: false, error };
  } catch (_) {
    if (requestId !== photoLocationRequest) return { found: false, stale: true };
    const error = t("Could not read the photo's location. Use your location or enter coordinates manually.");
    if (!silent) {
      updateLocationMessage(error);
      if (!hasCoords()) updateLocationStatus(t("No coordinates yet"), "muted");
    }
    return { found: false, error };
  }
}

async function readPhotoLocationFromFiles(files, { fill = true } = {}) {
  const list = (files || []).filter(Boolean);
  if (!list.length) return;
  updateLocationMessage(t("Checking the photo for GPS location..."));
  let lastError = "";
  let lastAuth = "";
  for (const file of list) {
    const result = await readPhotoLocation(file, { fill, silent: true });
    if (result.found || result.stale) return;
    if (result.auth) {
      lastAuth = result.error;
      continue;
    }
    if (result.error) lastError = result.error;
  }
  const photoBtn = $("#photoLocationBtn");
  if (photoBtn) photoBtn.disabled = true;
  updateLocationMessage(lastAuth || lastError || t("No GPS location found in this photo. Use your location or enter coordinates manually."));
  if (!hasCoords()) updateLocationStatus(t("No coordinates yet"), "muted");
}

// ---- Wikidata suggestions / selection -----------------------------------
let selectedWd = null;
let wdSearchTimer = null;
let wdSearchRequestId = 0;
let wdSuggestionItems = [];
let wdActiveIndex = -1;
let wdItemRequestId = 0;
let descriptionAutofilled = null;

function syncSiteTypeUi() {
  const input = $("#siteType");
  const qidInput = $("#siteTypeQid");
  const labelInput = $("#siteTypeLabel");
  if (!input || !qidInput || !labelInput) return;
  const raw = input.value.trim();
  const list = $("#siteTypeOptions");
  const options = list ? Array.from(list.querySelectorAll("option")) : [];
  const lower = raw.toLowerCase();
  const match = raw
    ? options.find((o) =>
        (o.dataset.label || o.value || "").toLowerCase() === lower ||
        (o.dataset.key || "").toLowerCase() === lower ||
        (o.dataset.qid || "").toLowerCase() === lower
      )
    : null;
  if (match) {
    labelInput.value = match.dataset.label || match.value || raw;
    qidInput.value = match.dataset.qid || "";
  } else {
    labelInput.value = raw;
    const direct = raw.match(/^(?:wikidata:)?(Q\d+)$/i);
    qidInput.value = direct ? direct[1].toUpperCase() : "";
  }
}

function applySiteTypes(types) {
  const input = $("#siteType");
  if (!input || !Array.isArray(types) || !types.length) return;
  const list = $("#siteTypeOptions");
  if (!list) return;
  let selectedOption = null;
  types.forEach((type) => {
    if (!type || !type.id) return;
    let option = Array.from(list.querySelectorAll("option")).find(
      (o) => (o.dataset.qid || "").toUpperCase() === type.id.toUpperCase()
    );
    if (!option) {
      option = document.createElement("option");
      option.value = type.label || type.id;
      option.dataset.qid = type.id;
      option.dataset.label = type.label || type.id;
      list.appendChild(option);
    }
    if (!selectedOption) selectedOption = option;
  });
  if (selectedOption) {
    input.value = selectedOption.value;
    syncSiteTypeUi();
    const extra = $("#placeExtraDetails");
    if (extra) extra.open = true;
    markStepState();
  }
}

async function loadWikidataItem(qid) {
  const requestId = ++wdItemRequestId;
  clearPrefilledStatements();
  setStatementSourceNote(t("Loading existing statements from Wikidata…"));
  try {
    const response = await fetch(`/api/wikidata/item/${encodeURIComponent(qid)}`);
    if (requestId !== wdItemRequestId) return;
    if (!response.ok) {
      setStatementSourceNote(t("Could not load existing statements from Wikidata."));
      return;
    }
    const data = await response.json().catch(() => ({}));
    if (requestId !== wdItemRequestId) return;
    if (Array.isArray(data.instance_of) && data.instance_of.length) {
      applySiteTypes(data.instance_of);
    }
    if (
      !hasCoords() &&
      typeof data.latitude === "number" &&
      typeof data.longitude === "number"
    ) {
      setCoords(data.latitude, data.longitude, {
        pan: true,
        status: t("Location from Wikidata"),
        kind: "ok"
      });
      updateLocationMessage(t("Location filled from the selected Wikidata item. You can adjust it on the map."));
    }
    applyExistingStatements(data.statements || []);
  } catch (_) {
    if (requestId === wdItemRequestId) {
      setStatementSourceNote(t("Could not load existing statements from Wikidata."));
    }
  }
}

function updateWdSelectionUi() {
  const qidInput = $("#qid");
  const confirmed = $("#qidConfirmed");
  const title = $("#wdSelectionTitle");
  const text = $("#wdSelectionText");
  const card = $("#wdSelection");
  const clearBtn = $("#clearWdBtn");
  const newItem = $("#newItemConfirmed");
  const newItemCard = $("#newItemCard");
  if (!qidInput || !confirmed) return;

  if (newItemCard) newItemCard.hidden = Boolean(selectedWd);

  if (selectedWd) {
    qidInput.value = selectedWd.qid;
    confirmed.value = "1";
    if (newItem) newItem.checked = false;
    if (title) title.textContent = t("Linked to {qid}", { qid: selectedWd.qid });
    const parts = [selectedWd.label, selectedWd.description].filter(Boolean);
    if (text) text.textContent = parts.length ? parts.join(" — ") : t("This contribution will update the selected Wikidata item.");
    if (card) {
      card.classList.add("selected");
      card.classList.remove("muted-selection");
    }
    if (clearBtn) clearBtn.disabled = false;
  } else if (newItem && newItem.checked) {
    qidInput.value = "";
    confirmed.value = "0";
    if (title) title.textContent = t("New Wikidata item will be created");
    if (text) text.textContent = t("No existing item is selected. A new item will be created when this is published.");
    if (card) {
      card.classList.add("selected");
      card.classList.remove("muted-selection");
    }
    if (clearBtn) clearBtn.disabled = true;
  } else {
    qidInput.value = "";
    confirmed.value = "0";
    if (title) title.textContent = t("No Wikidata item selected");
    if (text) text.textContent = t("Pick a suggestion while typing the place name, or tick the box below to create a new item.");
    if (card) {
      card.classList.remove("selected");
      card.classList.add("muted-selection");
    }
    if (clearBtn) clearBtn.disabled = true;
  }
  markStepState();
  scheduleAutosave();
}

function hideWdSuggestions() {
  const menu = $("#siteNameSuggestions");
  const input = $("#siteName");
  wdSearchRequestId++;
  wdSuggestionItems = [];
  wdActiveIndex = -1;
  if (menu) {
    menu.hidden = true;
    menu.innerHTML = "";
  }
  if (input) input.setAttribute("aria-expanded", "false");
}

function setActiveWdSuggestion(index) {
  const menu = $("#siteNameSuggestions");
  if (!menu) return;
  const buttons = Array.from(menu.querySelectorAll(".typeahead-item[data-index]"));
  if (!buttons.length) return;
  wdActiveIndex = (index + buttons.length) % buttons.length;
  buttons.forEach((btn, i) => btn.classList.toggle("active", i === wdActiveIndex));
  buttons[wdActiveIndex].scrollIntoView({ block: "nearest" });
}

function normalizeWikidataLabel(value) {
  return String(value ?? "").normalize("NFKC").trim().replace(/\s+/g, " ").toLocaleLowerCase();
}

function hasExactWikidataLabelMatch(results, query) {
  const normalized = normalizeWikidataLabel(query);
  if (!normalized) return false;
  return (results || []).some(
    (item) => normalizeWikidataLabel(item && item.label) === normalized
  );
}

function renderWdSuggestions(results, query) {
  const menu = $("#siteNameSuggestions");
  const input = $("#siteName");
  if (!menu || !input) return;
  wdSuggestionItems = results;
  wdActiveIndex = -1;
  const exactMatch = hasExactWikidataLabelMatch(results, query);
  const createItem = exactMatch
    ? ""
    : `<button type="button" class="typeahead-item typeahead-create" data-create-from-name="1">${escapeHtml(t("Create a new Wikidata item for “{query}”", { query }))}</button>`;
  if (!results.length) {
    menu.innerHTML = `<div class="typeahead-empty">${escapeHtml(t("No matching Wikidata item found for “{query}”.", { query }))}</div>` + createItem;
  } else {
    menu.innerHTML = results.map((x, i) => {
      const dist = typeof x.match_distance_m === "number"
        ? `<span class="meta-pill good">${escapeHtml(t("~{meters} m away", { meters: Math.round(x.match_distance_m) }))}</span>`
        : "";
      return `
        <button type="button" class="typeahead-item" role="option" data-index="${i}">
          <span class="typeahead-item-top">
            <span class="typeahead-item-title">${escapeHtml(x.label || t("Unnamed item"))}</span>
            <span class="typeahead-item-id">${escapeHtml(x.id)}</span>
          </span>
          <span class="typeahead-item-desc">${escapeHtml(x.description || t("No description available"))}</span>
          ${dist}
        </button>
      `;
    }).join("") + createItem;
  }
  menu.hidden = false;
  input.setAttribute("aria-expanded", "true");
}

async function fetchWdSuggestions(query) {
  const requestId = ++wdSearchRequestId;
  const menu = $("#siteNameSuggestions");
  const input = $("#siteName");
  if (!menu || !input) return;
  if (query.length < 2) {
    hideWdSuggestions();
    return;
  }
  menu.hidden = false;
  menu.innerHTML = '<div class="typeahead-empty">' + escapeHtml(t("Searching Wikidata…")) + '</div>';
  input.setAttribute("aria-expanded", "true");
  try {
    const params = new URLSearchParams({ q: query });
    const lat = parseCoord($("#latitude")?.value);
    const lon = parseCoord($("#longitude")?.value);
    if (lat !== null && lon !== null) {
      params.set("latitude", lat);
      params.set("longitude", lon);
    }
    const response = await fetch("/api/wikidata/search?" + params.toString());
    const data = await response.json().catch(() => ({}));
    if (requestId !== wdSearchRequestId) return;
    if (!response.ok || data.error) throw new Error(data.error || t("Search failed"));
    renderWdSuggestions(data.results || [], query);
  } catch (err) {
    if (requestId !== wdSearchRequestId) return;
    menu.hidden = false;
    menu.innerHTML = `<div class="typeahead-empty">${escapeHtml(t("Could not fetch Wikidata suggestions: {error}", { error: err.message || t("Unknown error") }))}</div>`;
    input.setAttribute("aria-expanded", "true");
  }
}

function scheduleWdSuggestions(query) {
  clearTimeout(wdSearchTimer);
  wdSearchTimer = setTimeout(() => { fetchWdSuggestions(query); }, 300);
}

function selectWdSuggestion(item) {
  if (!item) return;
  selectedWd = {
    qid: item.id,
    label: item.label || item.id,
    description: item.description || "",
    latitude: item.latitude,
    longitude: item.longitude
  };
  const nameInput = $("#siteName");
  if (nameInput && item.label) nameInput.value = item.label;

  const descInput = $("#description");
  if (descInput) {
    const current = descInput.value.trim();
    if (!current || current === descriptionAutofilled) {
      descInput.value = item.description || "";
      descriptionAutofilled = descInput.value;
      if (descriptionAutofilled) {
        const extra = $("#placeExtraDetails");
        if (extra) extra.open = true;
      }
    }
  }

  if (
    typeof item.latitude === "number" &&
    typeof item.longitude === "number" &&
    !hasCoords()
  ) {
    setCoords(item.latitude, item.longitude, {
      pan: true,
      status: t("Location from Wikidata"),
      kind: "ok"
    });
    updateLocationMessage(t("Location filled from the selected Wikidata item. You can adjust it on the map."));
  }

  const newItem = $("#newItemConfirmed");
  if (newItem) newItem.checked = false;
  hideWdSuggestions();
  updateWdSelectionUi();
  if (Array.isArray(item.instance_of) && item.instance_of.length) {
    applySiteTypes(item.instance_of);
  }
  loadWikidataItem(item.id);
}

function chooseNewWikidataItem() {
  selectedWd = null;
  wdItemRequestId++;
  clearPrefilledStatements();
  setStatementSourceNote("");
  const newItem = $("#newItemConfirmed");
  if (newItem) newItem.checked = true;
  hideWdSuggestions();
  updateWdSelectionUi();
}

function handleSiteNameInput() {
  const input = $("#siteName");
  if (!input) return;
  const query = input.value.trim();
  if (selectedWd && query !== selectedWd.label) {
    selectedWd = null;
    wdItemRequestId++;
    clearPrefilledStatements();
    setStatementSourceNote("");
    updateWdSelectionUi();
  }
  scheduleWdSuggestions(query);
}

// ---- Wikidata statements -------------------------------------------------
const STATEMENT_DATATYPE_LABELS = {
  "wikibase-item": "Wikidata item",
  "wikibase-property": "Wikidata property",
  "string": "Text",
  "external-id": "External identifier",
  "url": "URL",
  "commonsmedia": "Commons file",
  "time": "Date",
  "quantity": "Number",
  "monolingualtext": "Text (with language)"
};
const SUPPORTED_STATEMENT_DATATYPES = new Set(Object.keys(STATEMENT_DATATYPE_LABELS));
let statementEntries = [];
let nextStatementKey = 1;

function statementChanged(entry) {
  if (!entry.claimId) return true;
  if (entry.pendingQueued) return true;
  const original = entry.original || {};
  return (
    String(entry.value ?? "") !== String(original.value ?? "") ||
    String(entry.property?.id || "") !== String(original.property || "") ||
    String(entry.property?.datatype || "") !== String(original.datatype || "") ||
    String(entry.language || "en") !== String(original.language || "en") ||
    String(entry.unit || "") !== String(original.unit || "")
  );
}

function syncStatementsInput() {
  const input = $("#statementsInput");
  if (!input) return;
  const payload = [];
  for (const entry of statementEntries) {
    if (!entry.property) continue;
    if (entry.removed) {
      if (!entry.claimId) continue;
      payload.push({
        property: entry.property.id,
        property_label: entry.property.label || "",
        datatype: entry.property.datatype || "",
        value: "",
        value_label: "",
        claim_id: entry.claimId,
        removed: true
      });
      continue;
    }
    if (entry.claimId && !statementChanged(entry)) continue;
    const item = {
      property: entry.property.id,
      property_label: entry.property.label || "",
      datatype: entry.property.datatype || "",
      value: entry.value || "",
      value_label: entry.valueLabel || ""
    };
    if (entry.claimId) item.claim_id = entry.claimId;
    if (entry.readonly) item.readonly = true;
    if (entry.property.datatype === "monolingualtext") {
      item.language = entry.language || "en";
    }
    if (entry.property.datatype === "quantity" && entry.unit && entry.unit !== "1") {
      item.unit = entry.unit;
    }
    payload.push(item);
  }
  input.value = JSON.stringify(payload);
  scheduleAutosave();
}

function setStatementSourceNote(text) {
  const note = $("#statementSourceNote");
  if (!note) return;
  note.textContent = text || "";
  note.hidden = !text;
}

function updateStatementEmptyState() {
  const empty = $("#statementEmpty");
  const list = $("#statementList");
  if (!empty || !list) return;
  const visibleRows = list.querySelectorAll(".statement-row").length;
  empty.hidden = visibleRows > 0;
}

function clearPrefilledStatements() {
  const remaining = [];
  for (const entry of statementEntries) {
    if (entry.claimId) {
      entry.row?.remove();
    } else {
      remaining.push(entry);
    }
  }
  statementEntries = remaining;
  updateStatementEmptyState();
  syncStatementsInput();
}

function statementDatatypeLabel(datatype) {
  return t(STATEMENT_DATATYPE_LABELS[datatype] || datatype || "Unknown type");
}

function hideStatementMenu(menu) {
  if (!menu) return;
  menu.hidden = true;
  menu.innerHTML = "";
  const input = menu.parentElement?.querySelector('input[role="combobox"]');
  if (input) input.setAttribute("aria-expanded", "false");
}

function hideStatementMenus(except) {
  document.querySelectorAll(".statement-row .typeahead-menu").forEach((menu) => {
    if (menu !== except) hideStatementMenu(menu);
  });
}

function statementResultHtml(item, index, showDatatype) {
  const meta = showDatatype && item.datatype
    ? `<span class="meta-pill">${escapeHtml(statementDatatypeLabel(item.datatype))}</span>`
    : "";
  return `
    <button type="button" class="typeahead-item" role="option" data-statement-result-index="${index}">
      <span class="typeahead-item-top">
        <span class="typeahead-item-title">${escapeHtml(item.label || t("Unnamed item"))}</span>
        <span class="typeahead-item-id">${escapeHtml(item.id || "")}</span>
      </span>
      <span class="typeahead-item-desc">${escapeHtml(item.description || t("No description available"))}</span>
      ${meta}
    </button>
  `;
}

function renderStatementMenu(menu, results, query, showDatatype, emptyLabel) {
  if (!menu) return;
  if (!results.length) {
    menu.innerHTML = `<div class="typeahead-empty">${escapeHtml(t("{label} for “{query}”.", { label: t(emptyLabel || "No matching Wikidata results"), query }))}</div>`;
  } else {
    menu.innerHTML = results.map((item, index) =>
      statementResultHtml(item, index, showDatatype)
    ).join("");
  }
  menu.hidden = false;
  const input = menu.parentElement?.querySelector('input[role="combobox"]');
  if (input) input.setAttribute("aria-expanded", "true");
}

function bindStatementMenuKeyboard(input, menu) {
  input.addEventListener("keydown", (e) => {
    if (!menu || menu.hidden) return;
    const buttons = Array.from(menu.querySelectorAll(".typeahead-item[data-statement-result-index]"));
    if (!buttons.length) return;
    let active = buttons.findIndex((btn) => btn.classList.contains("active"));
    if (e.key === "ArrowDown") {
      e.preventDefault();
      active = (active + 1) % buttons.length;
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      active = (active - 1 + buttons.length) % buttons.length;
    } else if (e.key === "Enter" && active >= 0) {
      e.preventDefault();
      buttons[active].click();
      return;
    } else if (e.key === "Escape") {
      e.preventDefault();
      hideStatementMenu(menu);
      return;
    } else {
      return;
    }
    buttons.forEach((btn, index) => btn.classList.toggle("active", index === active));
    buttons[active].scrollIntoView({ block: "nearest" });
  });
}

function renderStatementValueControl(entry) {
  const field = entry.row.querySelector(".statement-value-field");
  if (!field) return;
  field.innerHTML = "";
  field.hidden = !entry.property;
  if (!entry.property) return;
  const datatype = entry.property.datatype || "";
  let valueMeta = statementDatatypeLabel(datatype);
  if (datatype === "quantity" && (entry.unitLabel || entry.unit)) {
    valueMeta += ` · ${entry.unitLabel || entry.unit}`;
  }
  const labelHtml = `<label>${escapeHtml(t("Value"))} <span class="muted">· ${escapeHtml(valueMeta)}</span></label>`;

  if (entry.readonly || !SUPPORTED_STATEMENT_DATATYPES.has(datatype)) {
    if (entry.claimId || entry.readonly) {
      const reason = entry.readonly
        ? t("This existing statement can’t be edited here yet. Leave it unchanged or remove it.")
        : t("The “{datatype}” datatype is not supported yet. Remove it or choose another property.", { datatype: datatype || t("unknown") });
      field.innerHTML = `${labelHtml}<div class="statement-readonly-value">${escapeHtml(entry.valueLabel || entry.value || t("(no value)"))}<small>${escapeHtml(reason)}</small></div>`;
    } else {
      field.innerHTML = `${labelHtml}<div class="statement-unsupported">${escapeHtml(t("This property uses the “{datatype}” datatype, which is not supported yet. Choose another property or remove this statement.", { datatype: datatype || t("unknown") }))}</div>`;
    }
    return;
  }

  if (datatype === "wikibase-item" || datatype === "wikibase-property") {
    const kind = datatype === "wikibase-property" ? "property" : "item";
    field.innerHTML = `
      ${labelHtml}
      <div class="typeahead">
        <input type="text" class="statement-value-input" autocomplete="off" role="combobox" aria-autocomplete="list" aria-expanded="false" placeholder="${escapeHtml(kind === "property" ? t("Search Wikidata properties...") : t("Search Wikidata items..."))}">
        <div class="typeahead-menu statement-value-menu" role="listbox" hidden></div>
      </div>
    `;
    const input = field.querySelector(".statement-value-input");
    const menu = field.querySelector(".statement-value-menu");
    bindStatementMenuKeyboard(input, menu);
    input.addEventListener("input", () => {
      const query = input.value.trim();
      if (entry.value && query !== entry.valueDisplay) {
        entry.value = "";
        entry.valueLabel = "";
        entry.valueDisplay = "";
        syncStatementsInput();
      }
      clearTimeout(entry.valueTimer);
      if (query.length < 2) {
        hideStatementMenu(menu);
        return;
      }
      entry.valueTimer = setTimeout(() => searchStatementValues(entry, query, menu), 280);
    });
    input.addEventListener("focus", () => {
      const query = input.value.trim();
      if (query.length >= 2 && query !== entry.valueDisplay) {
        searchStatementValues(entry, query, menu);
      }
    });
    menu.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-statement-result-index]");
      if (!btn) return;
      const item = (entry.entityResults || [])[Number(btn.dataset.statementResultIndex)];
      if (!item) return;
      entry.value = item.id;
      entry.valueLabel = item.label || item.id;
      entry.valueDisplay = `${entry.valueLabel} (${item.id})`;
      input.value = entry.valueDisplay;
      hideStatementMenu(menu);
      syncStatementsInput();
    });
    if (entry.value && entry.valueDisplay) input.value = entry.valueDisplay;
    return;
  }

  const plainInput = (type, placeholder, extraClass = "") => {
    const attrs = type === "number" ? ' step="any"' : "";
    return `<input type="${type}" class="statement-input ${extraClass}" placeholder="${escapeHtml(placeholder)}"${attrs} value="${escapeHtml(entry.value || "")}">`;
  };

  if (datatype === "url") {
    field.innerHTML = `${labelHtml}${plainInput("url", "https://...")}`;
  } else if (datatype === "time") {
    field.innerHTML = `${labelHtml}${plainInput("date", "")}`;
  } else if (datatype === "quantity") {
    field.innerHTML = `${labelHtml}${plainInput("number", t("e.g. 1200"))}`;
  } else if (datatype === "monolingualtext") {
    field.innerHTML = `
      ${labelHtml}
      <div class="statement-lang-row">
        <input type="text" class="statement-input" placeholder="${escapeHtml(t("Text value"))}" value="${escapeHtml(entry.value || "")}">
        <input type="text" class="statement-language-input" aria-label="${escapeHtml(t("Language code"))}" maxlength="10" value="${escapeHtml(entry.language || "en")}">
      </div>
    `;
    const textInput = field.querySelector(".statement-lang-row input:first-child");
    const langInput = field.querySelector(".statement-language-input");
    textInput.addEventListener("input", () => {
      entry.value = textInput.value;
      syncStatementsInput();
    });
    langInput.addEventListener("input", () => {
      entry.language = langInput.value.trim().toLowerCase() || "en";
      syncStatementsInput();
    });
    return;
  } else {
    const placeholder = datatype === "commonsmedia"
      ? t("e.g. Example.jpg")
      : datatype === "external-id"
        ? t("Identifier value")
        : t("Value");
    field.innerHTML = `${labelHtml}${plainInput("text", placeholder)}`;
  }
  const input = field.querySelector(".statement-input");
  input?.addEventListener("input", () => {
    entry.value = input.value;
    syncStatementsInput();
  });
}

async function searchStatementValues(entry, query, menu) {
  const requestKey = (entry.valueRequestId = (entry.valueRequestId || 0) + 1);
  const datatype = entry.property?.datatype || "";
  const kind = datatype === "wikibase-property" ? "property" : "item";
  menu.hidden = false;
  menu.innerHTML = '<div class="typeahead-empty">' + escapeHtml(t("Searching Wikidata…")) + '</div>';
  try {
    const params = new URLSearchParams({ q: query, type: kind });
    const response = await fetch("/api/wikidata/entities/search?" + params.toString());
    const data = await response.json().catch(() => ({}));
    if (requestKey !== entry.valueRequestId) return;
    if (!response.ok || data.error) throw new Error(data.error || t("Search failed"));
    entry.entityResults = data.results || [];
    renderStatementMenu(menu, entry.entityResults, query, false);
  } catch (err) {
    if (requestKey !== entry.valueRequestId) return;
    menu.hidden = false;
    menu.innerHTML = `<div class="typeahead-empty">${escapeHtml(t("Could not search Wikidata: {error}", { error: err.message || t("Unknown error") }))}</div>`;
  }
}

function selectStatementProperty(entry, item) {
  entry.property = {
    id: item.id,
    label: item.label || item.id,
    description: item.description || "",
    datatype: item.datatype || ""
  };
  entry.value = "";
  entry.valueLabel = "";
  entry.valueDisplay = "";
  entry.unit = "";
  entry.unitLabel = "";
  entry.language = "en";
  entry.entityResults = [];
  entry.readonly = false;
  const input = entry.row.querySelector(".statement-property-input");
  const menu = entry.row.querySelector(".statement-property-menu");
  if (input) input.value = `${entry.property.label} (${entry.property.id})`;
  hideStatementMenu(menu);
  renderStatementValueControl(entry);
  syncStatementsInput();
}

async function searchStatementProperties(entry, query) {
  const requestKey = (entry.propRequestId = (entry.propRequestId || 0) + 1);
  const input = entry.row.querySelector(".statement-property-input");
  const menu = entry.row.querySelector(".statement-property-menu");
  if (!menu) return;
  menu.hidden = false;
  menu.innerHTML = '<div class="typeahead-empty">' + escapeHtml(t("Searching Wikidata properties…")) + '</div>';
  try {
    const response = await fetch("/api/wikidata/properties/search?" + new URLSearchParams({ q: query }).toString());
    const data = await response.json().catch(() => ({}));
    if (requestKey !== entry.propRequestId) return;
    if (!response.ok || data.error) throw new Error(data.error || t("Search failed"));
    entry.propResults = data.results || [];
    renderStatementMenu(menu, entry.propResults, query, true, "No matching Wikidata properties found");
  } catch (err) {
    if (requestKey !== entry.propRequestId) return;
    menu.hidden = false;
    menu.innerHTML = `<div class="typeahead-empty">${escapeHtml(t("Could not search Wikidata properties: {error}", { error: err.message || t("Unknown error") }))}</div>`;
  }
}

function appendStatementRow(entry, { existing = false, focus = false } = {}) {
  const list = $("#statementList");
  if (!list) return;
  const row = document.createElement("div");
  row.className = "statement-row" + (existing ? " is-existing" : "");
  row.dataset.statementKey = entry.key;
  row.innerHTML = `
    <div class="statement-field statement-property-field typeahead">
      <label>${escapeHtml(t("Property"))}</label>
      <input type="text" class="statement-property-input" autocomplete="off" role="combobox" aria-autocomplete="list" aria-expanded="false" placeholder="${escapeHtml(t("Search Wikidata properties..."))}">
      <div class="typeahead-menu statement-property-menu" role="listbox" hidden></div>
    </div>
    <div class="statement-field statement-value-field" hidden></div>
    <button type="button" class="button small ghost statement-remove" aria-label="${escapeHtml(t("Remove statement"))}">${escapeHtml(t("Remove"))}</button>
  `;
  entry.row = row;
  list.appendChild(row);

  const input = row.querySelector(".statement-property-input");
  const menu = row.querySelector(".statement-property-menu");
  if (entry.property) {
    input.value = `${entry.property.label} (${entry.property.id})`;
  }
  if (entry.claimId) {
    input.disabled = true;
  } else {
    bindStatementMenuKeyboard(input, menu);
    input.addEventListener("input", () => {
      const query = input.value.trim();
      if (entry.property) {
        entry.property = null;
        entry.value = "";
        entry.valueLabel = "";
        entry.valueDisplay = "";
        entry.unit = "";
        entry.unitLabel = "";
        renderStatementValueControl(entry);
        syncStatementsInput();
      }
      clearTimeout(entry.propTimer);
      if (query.length < 2) {
        hideStatementMenu(menu);
        return;
      }
      entry.propTimer = setTimeout(() => searchStatementProperties(entry, query), 280);
    });
    input.addEventListener("focus", () => {
      const query = input.value.trim();
      if (query.length >= 2 && !entry.property) searchStatementProperties(entry, query);
    });
    menu.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-statement-result-index]");
      if (!btn) return;
      const item = (entry.propResults || [])[Number(btn.dataset.statementResultIndex)];
      if (item) selectStatementProperty(entry, item);
    });
  }
  row.querySelector(".statement-remove")?.addEventListener("click", () => {
    if (entry.claimId) {
      entry.removed = true;
      entry.row = null;
      row.remove();
      toast(t("Existing statement will be removed when published."), "info");
    } else {
      statementEntries = statementEntries.filter((x) => x !== entry);
      row.remove();
    }
    updateStatementEmptyState();
    syncStatementsInput();
    markStepState();
  });
  renderStatementValueControl(entry);
  updateStatementEmptyState();
  syncStatementsInput();
  if (focus && !entry.claimId) input.focus();
}

function addStatementRow() {
  const entry = {
    key: "st" + (nextStatementKey++),
    property: null,
    value: "",
    valueLabel: "",
    valueDisplay: "",
    language: "en",
    unit: "",
    unitLabel: "",
    claimId: null,
    readonly: false,
    removed: false,
    propResults: [],
    entityResults: []
  };
  statementEntries.push(entry);
  appendStatementRow(entry, { focus: true });
}

function addExistingStatementRow(statement, { existing = true } = {}) {
  const datatype = statement.datatype || "";
  const property = {
    id: statement.property,
    label: statement.property_label || statement.property,
    description: "",
    datatype
  };
  const value = statement.value == null ? "" : String(statement.value);
  const language = statement.language || "en";
  const unit = statement.unit || "";
  const entry = {
    key: "st" + (nextStatementKey++),
    property,
    value,
    valueLabel: statement.value_label || "",
    valueDisplay: "",
    language,
    unit,
    unitLabel: statement.unit_label || "",
    claimId: statement.claim_id || null,
    readonly: Boolean(statement.readonly),
    removed: false,
    original: {
      property: statement.property,
      datatype,
      value,
      language,
      unit
    },
    propResults: [],
    entityResults: []
  };
  if (
    (datatype === "wikibase-item" || datatype === "wikibase-property") &&
    entry.value
  ) {
    entry.valueDisplay = `${entry.valueLabel || entry.value} (${entry.value})`;
  }
  statementEntries.push(entry);
  appendStatementRow(entry, { existing });
}

function applyExistingStatements(statements) {
  clearPrefilledStatements();
  const list = Array.isArray(statements) ? statements : [];
  let count = 0;
  for (const statement of list) {
    if (!statement || !statement.property) continue;
    addExistingStatementRow(statement);
    count += 1;
  }
  const qid = selectedWd?.qid;
  if (count) {
    setStatementSourceNote(
      count === 1
        ? t("Loaded {count} existing statement from {qid}. Edit values, remove statements, or add new ones.", { count, qid })
        : t("Loaded {count} existing statements from {qid}. Edit values, remove statements, or add new ones.", { count, qid })
    );
  } else {
    setStatementSourceNote(qid ? t("No existing statements were found on {qid}.", { qid }) : "");
  }
  updateStatementEmptyState();
  syncStatementsInput();
}

function appendRemovedStatementRow(entry) {
  const list = $("#statementList");
  if (!list) return;
  const row = document.createElement("div");
  row.className = "statement-row is-existing statement-row-removal";
  row.dataset.statementKey = entry.key;
  row.innerHTML = `
    <div class="statement-field statement-property-field">
      <label>${escapeHtml(t("Property"))}</label>
      <input type="text" class="statement-property-input" disabled value="${escapeHtml(`${entry.property.label || entry.property.id} (${entry.property.id})`)}">
    </div>
    <div class="statement-field statement-value-field">
      <span class="statement-removal-note">${escapeHtml(t("This existing statement will be removed when published."))}</span>
    </div>
    <button type="button" class="button small ghost statement-restore">${escapeHtml(t("Undo removal"))}</button>
  `;
  entry.row = row;
  list.appendChild(row);
  row.querySelector(".statement-restore")?.addEventListener("click", () => {
    entry.removed = false;
    statementEntries = statementEntries.filter((item) => item !== entry);
    row.remove();
    entry.row = null;
    updateStatementEmptyState();
    syncStatementsInput();
  });
}

function applyQueuedStatements(statements) {
  clearPrefilledStatements();
  const list = Array.isArray(statements) ? statements : [];
  let count = 0;
  for (const statement of list) {
    if (!statement || !statement.property) continue;
    addExistingStatementRow(statement, { existing: Boolean(statement.claim_id) });
    const entry = statementEntries[statementEntries.length - 1];
    if (statement.claim_id) {
      if (statement.removed) {
        entry.removed = true;
        entry.row?.remove();
        entry.row = null;
        appendRemovedStatementRow(entry);
      } else {
        // A queued payload only stores statements that differ from Wikidata,
        // so keep changes to existing claims pending even if re-saved as-is.
        entry.pendingQueued = true;
      }
    }
    count += 1;
  }
  updateStatementEmptyState();
  syncStatementsInput();
  return count;
}

function collectStatementErrors() {
  const errors = [];
  for (const entry of statementEntries) {
    if (entry.removed || !entry.property) continue;
    if (entry.readonly) continue;
    const datatype = entry.property.datatype || "";
    const label = `${entry.property.label || entry.property.id} (${entry.property.id})`;
    const field = entry.row?.querySelector("input, select, textarea") || null;
    if (!SUPPORTED_STATEMENT_DATATYPES.has(datatype)) {
      errors.push({
        message: t("Statement “{label}” uses an unsupported datatype ({datatype}).", { label, datatype: datatype || t("unknown") }),
        field
      });
    } else if (!String(entry.value || "").trim()) {
      errors.push({
        message: t("Add a value for statement “{label}” or remove it.", { label }),
        field: entry.row?.querySelector(".statement-value-field input") || field
      });
    }
  }
  return errors;
}

// ---- Form validation / save ---------------------------------------------
function validateSubmissionForm(form, { offline = false } = {}) {
  const errors = [];
  const name = $("#siteName")?.value.trim();
  const lat = parseCoord($("#latitude")?.value);
  const lon = parseCoord($("#longitude")?.value);
  const rights = releaseRightsState();
  const qid = $("#qid")?.value.trim();
  const newItem = Boolean($("#newItemConfirmed")?.checked);
  const photoField = $("#photoDropzone") || $("#photoGallery") || $("#photoCamera");

  if (!offline && !isSignedIn()) errors.push({ message: t("Sign in with Wikimedia before saving."), field: null });
  if (!selectedPhotos.length) {
    errors.push({ message: t("Choose at least one photo."), field: photoField });
  } else if (!offline && selectedPhotos.some((p) => p.status === "checking")) {
    errors.push({ message: t("Still checking the photos for duplicates. Please wait a moment."), field: photoField });
  } else {
    const badPhoto = selectedPhotos.find((p) => p.status === "duplicate");
    if (badPhoto) {
      errors.push({
        message: t('"{name}" is a duplicate image. Please remove it or choose a different photo.', { name: badPhoto.file.name }),
        field: photoField
      });
    }
  }
  if (!rights.origin) {
    errors.push({ message: t("Choose who created this work."), field: document.querySelector('input[name="work_origin"]') });
  } else if (rights.origin === "own") {
    if (!rights.authorship) {
      errors.push({ message: t("Say whether this work is entirely your own."), field: document.querySelector('input[name="authorship"]') });
    } else if (rights.authorship === "ai") {
      errors.push({ message: t("AI-generated works are not accepted on Wikimedia Commons."), field: document.querySelector('input[name="authorship"]') });
    }
  } else {
    if (!rights.sourceAuthor) errors.push({ message: t("Enter the author or creator of this work."), field: $("#sourceAuthor") });
    if (!rights.sourceUrl) errors.push({ message: t("Enter the source link for this work."), field: $("#sourceUrl") });
  }
  if (!rights.license) {
    errors.push({ message: t("Choose a license."), field: document.querySelector('input[name="license"]') });
  } else if (rights.license === "other" && !rights.customLicense) {
    errors.push({ message: t("Enter a license template, e.g. {{cc-by-sa-3.0}}."), field: $("#licenseOther") });
  }
  if (!name) errors.push({ message: t("Enter a name for the place or subject."), field: $("#siteName") });
  if (lat === null || lon === null) errors.push({ message: t("Add latitude and longitude."), field: lat === null ? $("#latitude") : $("#longitude") });
  else if (lat < -90 || lat > 90 || lon < -180 || lon > 180) errors.push({ message: t("Coordinates are out of range."), field: $("#latitude") });
  if (qid && $("#qidConfirmed")?.value !== "1") errors.push({ message: t("Confirm the selected Wikidata item."), field: $("#siteName") });
  if (!qid && !newItem) errors.push({ message: t("Select an existing Wikidata item or allow creating a new item."), field: $("#siteName") });
  errors.push(...collectStatementErrors());

  return errors;
}

function collectFormPayload(form) {
  const formData = new FormData(form);
  const payload = {};
  for (const [key, value] of formData.entries()) {
    if (key === "photo") continue;
    payload[key] = typeof value === "string" ? value : "";
  }
  return payload;
}

function resetContributionForm(form) {
  cancelPendingAutosave();
  withAutosavePaused(() => {
    selectedWd = null;
    wdItemRequestId++;
    for (const entry of statementEntries) {
      entry.row?.remove();
    }
    statementEntries = [];
    form.reset();
    selectedWd = null;
    descriptionAutofilled = null;
    resetPhotoUi();
    hideWdSuggestions();
    clearPrefilledStatements();
    setStatementSourceNote("");
    syncStatementsInput();
    updateStatementEmptyState();
    updateWdSelectionUi();
    syncReleaseRightsUi();
    syncSiteTypeUi();
    updateLocationStatus(t("No coordinates yet"), "muted");
    updateLocationMessage(t("Tip: a photo with GPS metadata can fill this automatically."));
    markStepState();
  });
}

function fileFromQueuePhoto(photo) {
  const blob = photo && photo.blob;
  if (!blob) return null;
  const name = photo.name || "photo.jpg";
  const type = photo.type || blob.type || "image/jpeg";
  const lastModified = Number(photo.lastModified) || Date.now();
  try {
    return new File([blob], name, { type, lastModified });
  } catch (_) {
    let file = blob;
    try {
      if (typeof blob.slice === "function") file = blob.slice(0, blob.size, type);
      Object.defineProperty(file, "name", { value: name, configurable: true });
    } catch (__) {}
    return file;
  }
}

function fillFormFromPayload(form, payload) {
  for (const [key, raw] of Object.entries(payload || {})) {
    if (["photo", "photo_count", "client_id", "statements"].includes(key)) continue;
    const value = raw == null ? "" : String(raw);
    const elements = Array.from(form.elements).filter((el) => el.name === key);
    if (!elements.length) continue;
    const radios = elements.filter((el) => el.type === "radio");
    if (radios.length) {
      radios.forEach((el) => { el.checked = el.value === value; });
      continue;
    }
    const checkbox = elements.find((el) => el.type === "checkbox");
    if (checkbox) {
      checkbox.checked = value === "1";
      continue;
    }
    if (key === "qid_confirmed") continue;
    elements[0].value = value;
  }
}

// ---- In-progress autosave / restore -------------------------------------
function withAutosavePaused(callback) {
  const previous = autosaveSuppressed;
  autosaveSuppressed = true;
  try {
    return callback();
  } finally {
    autosaveSuppressed = previous;
  }
}

function autosaveDraftSignature(payload, metadata) {
  return JSON.stringify({ payload: payload || {}, metadata: metadata || {} });
}

function autosavePhotosSignature(photos) {
  return JSON.stringify((photos || []).map((photo) => [
    photo.name || "",
    photo.type || "",
    Number(photo.size) || 0,
    Number(photo.lastModified) || 0
  ]));
}

function buildAutosaveSnapshot(form) {
  const payload = collectFormPayload(form);
  const photos = selectedPhotos.map((entry) => ({
    blob: entry.file,
    name: entry.file.name,
    type: entry.file.type || "image/jpeg",
    size: entry.file.size,
    lastModified: entry.file.lastModified
  }));
  const campaignSelect = $("#campaignId");
  const selectedOption = campaignSelect && campaignSelect.selectedIndex >= 0
    ? campaignSelect.options[campaignSelect.selectedIndex]
    : null;
  const metadata = {
    selectedWd: selectedWd ? {
      qid: selectedWd.qid,
      label: selectedWd.label || "",
      description: selectedWd.description || "",
      latitude: typeof selectedWd.latitude === "number" ? selectedWd.latitude : null,
      longitude: typeof selectedWd.longitude === "number" ? selectedWd.longitude : null
    } : null,
    descriptionAutofilled: descriptionAutofilled || null,
    campaignName: campaignSelect && campaignSelect.value && selectedOption
      ? selectedOption.textContent
      : "",
    lastPhotoCoords: lastPhotoCoords
      ? { latitude: lastPhotoCoords.latitude, longitude: lastPhotoCoords.longitude }
      : null
  };
  const draftSignature = autosaveDraftSignature(payload, metadata);
  const photosSignature = autosavePhotosSignature(photos);
  return {
    payload,
    photos,
    metadata,
    draftSignature,
    photosSignature,
    signature: draftSignature + "|" + photosSignature
  };
}

function cancelPendingAutosave() {
  if (autosaveTimer) {
    clearTimeout(autosaveTimer);
    autosaveTimer = null;
  }
  autosaveSavedSignature = "";
  autosaveSavedPhotosSignature = null;
}

async function writeAutosaveSnapshot(form) {
  if (!form || autosaveSuppressed || editingQueueId) return;
  const api = offlineApi();
  if (!api || typeof api.saveAutosaveDraft !== "function") return;
  const snapshot = buildAutosaveSnapshot(form);
  const hasContent = snapshot.photos.length > 0 || snapshot.draftSignature !== autosaveBaselineDraft;
  if (!hasContent) {
    autosaveSavedSignature = "";
    autosaveSavedPhotosSignature = null;
    if (typeof api.clearAutosaveDraft === "function") {
      try { await api.clearAutosaveDraft(); } catch (_) {}
    }
    return;
  }
  if (snapshot.signature === autosaveSavedSignature) return;
  const photosChanged = snapshot.photosSignature !== autosaveSavedPhotosSignature;
  try {
    await api.saveAutosaveDraft({
      payload: snapshot.payload,
      metadata: snapshot.metadata,
      ...(photosChanged ? { photos: snapshot.photos } : {})
    });
    autosaveSavedSignature = snapshot.signature;
    autosaveSavedPhotosSignature = snapshot.photosSignature;
  } catch (_) {
    // Autosave is best effort so storage failures never interrupt editing.
  }
}

function persistAutosaveNow(form) {
  if (!form) return autosaveWriteChain;
  autosaveWriteChain = autosaveWriteChain.then(
    () => writeAutosaveSnapshot(form),
    () => writeAutosaveSnapshot(form)
  );
  return autosaveWriteChain;
}

function scheduleAutosave({ immediate = false } = {}) {
  if (!autosaveReady || autosaveSuppressed || editingQueueId) return;
  const form = $("#submissionForm");
  if (!form) return;
  if (pendingRestoreDraft) {
    pendingRestoreDraft = null;
    hideAutosaveBanner();
  }
  if (autosaveTimer) {
    clearTimeout(autosaveTimer);
    autosaveTimer = null;
  }
  if (immediate) {
    persistAutosaveNow(form);
    return;
  }
  autosaveTimer = setTimeout(() => {
    autosaveTimer = null;
    persistAutosaveNow(form);
  }, AUTOSAVE_DELAY_MS);
}

function flushPendingAutosave() {
  if (!autosaveReady || autosaveSuppressed || editingQueueId || !autosaveTimer) return;
  clearTimeout(autosaveTimer);
  autosaveTimer = null;
  const form = $("#submissionForm");
  if (form) persistAutosaveNow(form);
}

function formatAutosaveTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  try {
    return date.toLocaleString(document.documentElement.lang || undefined, {
      dateStyle: "medium",
      timeStyle: "short"
    });
  } catch (_) {
    try { return date.toLocaleString(); } catch (__) { return ""; }
  }
}

function showAutosaveBanner(draft) {
  const banner = $("#autosaveBanner");
  const text = $("#autosaveBannerText");
  if (!banner || !text) return;
  const when = formatAutosaveTime(draft && draft.savedAt);
  text.textContent = when
    ? t("Unsaved draft autosaved at {time}. Restore it to continue where you left off, or discard it.", { time: when })
    : t("Unsaved draft found on this device. Restore it to continue where you left off, or discard it.");
  banner.hidden = false;
}

function hideAutosaveBanner() {
  const banner = $("#autosaveBanner");
  if (banner) banner.hidden = true;
}

function clearStoredAutosave() {
  pendingRestoreDraft = null;
  hideAutosaveBanner();
  cancelPendingAutosave();
  const api = offlineApi();
  const runClear = () => {
    if (!api || typeof api.clearAutosaveDraft !== "function") return Promise.resolve();
    try {
      return Promise.resolve(api.clearAutosaveDraft()).catch(() => {});
    } catch (_) {
      return Promise.resolve();
    }
  };
  autosaveWriteChain = autosaveWriteChain.then(runClear, runClear);
  return autosaveWriteChain;
}

async function loadPendingAutosave() {
  const api = offlineApi();
  if (!api || typeof api.getAutosaveDraft !== "function") return;
  let draft = null;
  try {
    draft = await api.getAutosaveDraft();
  } catch (_) {
    draft = null;
  }
  if (!draft) return;
  pendingRestoreDraft = draft;
  showAutosaveBanner(draft);
}

function restoreFormFromAutosave(form, draft) {
  const payload = (draft && draft.payload) || {};
  const metadata = (draft && draft.metadata) || {};
  resetContributionForm(form);
  fillFormFromPayload(form, payload);
  const campaignSelect = $("#campaignId");
  if (campaignSelect && payload.campaign_id) {
    const hasOption = Array.from(campaignSelect.options).some(
      (option) => option.value === payload.campaign_id
    );
    if (!hasOption) {
      const option = document.createElement("option");
      option.value = payload.campaign_id;
      option.textContent = metadata.campaignName || payload.campaign_id;
      campaignSelect.appendChild(option);
    }
    campaignSelect.value = payload.campaign_id;
  }
  selectedWd = metadata.selectedWd && metadata.selectedWd.qid
    ? { ...metadata.selectedWd }
    : (payload.qid ? {
        qid: payload.qid,
        label: payload.site_name || payload.qid,
        description: payload.description || ""
      } : null);
  const newItem = $("#newItemConfirmed");
  if (newItem) newItem.checked = !selectedWd && payload.new_item_confirmed === "1";
  let statements = [];
  try {
    if (typeof payload.statements === "string" && payload.statements.trim()) {
      statements = JSON.parse(payload.statements);
    } else if (Array.isArray(payload.statements)) {
      statements = payload.statements;
    }
  } catch (_) {
    statements = [];
  }
  if (!Array.isArray(statements)) statements = [];
  applyQueuedStatements(statements);
  descriptionAutofilled = metadata.descriptionAutofilled || null;
  lastPhotoCoords = metadata.lastPhotoCoords &&
    typeof metadata.lastPhotoCoords.latitude === "number" &&
    typeof metadata.lastPhotoCoords.longitude === "number"
    ? { latitude: metadata.lastPhotoCoords.latitude, longitude: metadata.lastPhotoCoords.longitude }
    : null;
  selectedPhotos = [];
  for (const photo of Array.isArray(draft.photos) ? draft.photos : []) {
    const file = fileFromQueuePhoto(photo);
    if (!file) continue;
    selectedPhotos.push({
      key: "p" + (nextPhotoKey++),
      file,
      objectUrl: URL.createObjectURL(file),
      status: "unchecked",
      local: null,
      commons: null,
      message: ""
    });
  }
  const photoBtn = $("#photoLocationBtn");
  if (photoBtn) photoBtn.disabled = !selectedPhotos.length || !lastPhotoCoords;
  renderPhotoList();
  syncReleaseRightsUi();
  syncSiteTypeUi();
  updateWdSelectionUi();
  if (hasCoords()) {
    updateLocationStatus(t("Coordinates set"), "ok");
    syncMapFromInputs(true);
  } else {
    updateLocationStatus(t("No coordinates yet"), "muted");
  }
  updateLocationMessage(hasCoords()
    ? t("Coordinates set")
    : t("Tip: a photo with GPS metadata can fill this automatically."));
  markStepState();
  return true;
}

function restorePendingAutosave() {
  const draft = pendingRestoreDraft;
  const form = $("#submissionForm");
  if (!draft || !form) return;
  pendingRestoreDraft = null;
  hideAutosaveBanner();
  withAutosavePaused(() => {
    restoreFormFromAutosave(form, draft);
  });
  const snapshot = buildAutosaveSnapshot(form);
  autosaveSavedSignature = snapshot.signature;
  autosaveSavedPhotosSignature = snapshot.photosSignature;
  selectedPhotos.forEach((entry) => checkPhotoDuplicateEntry(entry));
  setFormMessage(t("Autosaved draft restored. Review it before saving."), "success");
  toast(t("Autosaved draft restored."), "success");
  markStepState();
}

async function discardPendingAutosave() {
  await clearStoredAutosave();
  toast(t("Autosaved draft discarded."), "info");
}

function showEditingBanner(record) {
  const banner = $("#editingBanner");
  if (banner) banner.hidden = false;
  const text = $("#editingBannerText");
  if (text) {
    text.textContent = t(
      "Editing “{name}” saved on this device. Saving replaces the queued contribution and its pending upload.",
      { name: (record.payload && record.payload.site_name) || t("this contribution") }
    );
  }
  const saveBtn = $("#saveBtn");
  if (saveBtn) {
    saveBtn.dataset.editing = "1";
    if (!saveBtn.classList.contains("is-loading")) {
      saveBtn.textContent = t("Update saved contribution");
    }
  }
  const card = $("#submit");
  if (card) card.classList.add("is-editing");
}

function clearEditingBanner() {
  const banner = $("#editingBanner");
  if (banner) banner.hidden = true;
  const saveBtn = $("#saveBtn");
  if (saveBtn) {
    delete saveBtn.dataset.editing;
    if (!saveBtn.classList.contains("is-loading")) {
      saveBtn.textContent = isOfflineMode() ? t("Save on this device") : t("Save draft");
    }
  }
  const card = $("#submit");
  if (card) card.classList.remove("is-editing");
}

function finishQueueEdit() {
  const api = offlineApi();
  const id = editingQueueId;
  editingQueueId = null;
  if (id && api && typeof api.endEdit === "function") api.endEdit(id);
  clearEditingBanner();
  if (api && typeof api.getQueue === "function" && typeof api.renderQueue === "function") {
    api.getQueue().then((queue) => api.renderQueue(queue)).catch(() => {});
  }
}

async function cancelQueueEdit() {
  finishQueueEdit();
  const form = $("#submissionForm");
  await clearStoredAutosave();
  if (form) resetContributionForm(form);
  setFormMessage("", "");
}

async function editQueuedContribution(id) {
  if (!id) return;
  const api = offlineApi();
  if (!api || typeof api.beginEdit !== "function") return;
  if (editingQueueId === id) {
    $("#submit")?.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  const record = await api.beginEdit(id);
  if (!record) {
    toast(t("This contribution can no longer be edited."), "error");
    return;
  }
  if (editingQueueId) finishQueueEdit();
  const form = $("#submissionForm");
  if (!form) {
    if (typeof api.endEdit === "function") api.endEdit(id);
    return;
  }
  await clearStoredAutosave();
  withAutosavePaused(() => {
    resetContributionForm(form);
    const payload = record.payload || {};
    fillFormFromPayload(form, payload);
    selectedWd = payload.qid ? {
      qid: payload.qid,
      label: payload.site_name || payload.qid,
      description: payload.description || ""
    } : null;
    const newItem = $("#newItemConfirmed");
    if (newItem) newItem.checked = !payload.qid && payload.new_item_confirmed === "1";
    let statements = [];
    try {
      statements = JSON.parse(payload.statements || "[]");
    } catch (_) {
      statements = [];
    }
    if (applyQueuedStatements(statements)) {
      setStatementSourceNote(t("These statement changes were saved with this queued contribution."));
    }
    const campaignSelect = $("#campaignId");
    if (campaignSelect && payload.campaign_id) {
      const hasOption = Array.from(campaignSelect.options).some(
        (option) => option.value === payload.campaign_id
      );
      if (!hasOption) {
        const option = document.createElement("option");
        option.value = payload.campaign_id;
        option.textContent = record.campaignName || payload.campaign_id;
        campaignSelect.appendChild(option);
      }
      campaignSelect.value = payload.campaign_id;
    }
    selectedPhotos = [];
    for (const photo of record.photos || []) {
      const file = fileFromQueuePhoto(photo);
      if (!file) continue;
      selectedPhotos.push({
        key: "p" + (nextPhotoKey++),
        file,
        objectUrl: URL.createObjectURL(file),
        status: "saved",
        local: null,
        commons: null,
        message: ""
      });
    }
    renderPhotoList();
    syncReleaseRightsUi();
    updateWdSelectionUi();
    if (hasCoords()) {
      updateLocationStatus(t("Coordinates set"), "ok");
      syncMapFromInputs(true);
    } else {
      updateLocationStatus(t("No coordinates yet"), "muted");
    }
    updateLocationMessage(t("Editing a contribution saved on this device."));
    editingQueueId = id;
    showEditingBanner(record);
    markStepState();
  });
  const queue = await api.getQueue();
  if (typeof api.renderQueue === "function") api.renderQueue(queue);
  $("#submit")?.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function saveContributionLocally(form, btn, { clientId, fromNetworkFailure = false, editId = null } = {}) {
  const api = offlineApi();
  if (!api || typeof api.enqueueContribution !== "function") {
    throw new Error(t("Offline storage is unavailable in this browser."));
  }
  const editing = Boolean(editId);
  const workingText = editing ? t("Saving changes on this device...") : t("Saving on this device...");
  setFormMessage(workingText, "");
  setButtonLoading(btn, true, workingText);
  try {
    const photos = [];
    for (const entry of selectedPhotos) {
      let sha1 = "";
      try {
        sha1 = (await sha1Hex(entry.file)) || "";
      } catch (_) {
        sha1 = "";
      }
      photos.push({
        blob: entry.file,
        name: entry.file.name,
        type: entry.file.type,
        size: entry.file.size,
        lastModified: entry.file.lastModified,
        sha1
      });
    }
    const payload = collectFormPayload(form);
    const campaignSelect = $("#campaignId");
    const selectedOption = campaignSelect && campaignSelect.selectedIndex >= 0
      ? campaignSelect.options[campaignSelect.selectedIndex]
      : null;
    const campaignName = campaignSelect && campaignSelect.value && selectedOption
      ? selectedOption.textContent
      : "";
    if (editing) {
      if (typeof api.updateContribution !== "function") {
        throw new Error(t("Offline storage is unavailable in this browser."));
      }
      await api.updateContribution(editId, {
        payload,
        photos,
        owner: config.username || "",
        campaignName
      });
    } else {
      await api.enqueueContribution({
        clientId: clientId || api.newClientId(),
        payload,
        photos,
        owner: config.username || "",
        campaignName
      });
    }
    const count = photos.length;
    let savedMessage;
    if (editing) {
      savedMessage = count === 1
        ? t("Changes saved on this device. 1 photograph is queued for upload when you are online.")
        : t("Changes saved on this device. {count} photographs are queued for upload when you are online.", { count });
    } else {
      savedMessage = count === 1
        ? t("Saved on this device. 1 photograph is in the pending upload queue and will be sent to Wikimedia Commons when you are online.")
        : t("Saved on this device. {count} photographs are in the pending upload queue and will be sent to Wikimedia Commons when you are online.", { count });
    }
    // Restore the button before the editing banner resets its label.
    setButtonLoading(btn, false);
    if (editing) finishQueueEdit();
    await clearStoredAutosave();
    resetContributionForm(form);
    setFormMessage(savedMessage, "success");
    toast(
      editing
        ? t("Changes saved on this device.")
        : (fromNetworkFailure ? t("Connection unavailable. Saved on this device.") : t("Saved on this device.")),
      "success"
    );
    api.updateIndicator();
  } finally {
    setButtonLoading(btn, false);
  }
}

async function submitContribution(e) {
  e.preventDefault();
  const form = e.target;
  const btn = $("#saveBtn");
  const offline = isOfflineMode();
  const editing = Boolean(editingQueueId);
  const errors = validateSubmissionForm(form, { offline: offline || editing });
  if (errors.length) {
    setFormMessage(errors[0].message, "error");
    toast(errors[0].message, "error");
    const target = errors.find((x) => x.field)?.field;
    if (target && typeof target.focus === "function") {
      try { target.focus({ preventScroll: false }); } catch (_) { target.focus(); }
    }
    return;
  }
  const api = offlineApi();
  const clientId = api && typeof api.newClientId === "function"
    ? api.newClientId()
    : `offline-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;

  if (editing) {
    try {
      await saveContributionLocally(form, btn, { editId: editingQueueId, fromNetworkFailure: false });
    } catch (err) {
      setButtonLoading(btn, false);
      const msg = err.message || t("Could not save on this device.");
      setFormMessage(msg, "error");
      toast(msg, "error");
    }
    return;
  }

  if (offline) {
    try {
      await saveContributionLocally(form, btn, { clientId, fromNetworkFailure: false });
    } catch (err) {
      setButtonLoading(btn, false);
      const msg = err.message || t("Could not save on this device.");
      setFormMessage(msg, "error");
      toast(msg, "error");
    }
    return;
  }

  setFormMessage(t("Saving draft..."), "");
  setButtonLoading(btn, true, t("Saving..."));
  try {
    const formData = new FormData(form);
    formData.delete("photo");
    formData.append("client_id", clientId);
    selectedPhotos.forEach((p) => formData.append("photo", p.file, p.file.name));
    let response;
    try {
      response = await fetch("/api/submissions", { method: "POST", body: formData });
    } catch (_) {
      // The browser may still think it is online when the connection drops.
      // Keep the same client id so a later retry is idempotent on the server.
      setButtonLoading(btn, false);
      await saveContributionLocally(form, btn, { clientId, fromNetworkFailure: true });
      return;
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status >= 500 && api) {
        setButtonLoading(btn, false);
        await saveContributionLocally(form, btn, { clientId, fromNetworkFailure: true });
        return;
      }
      throw new Error(data.error || t("Submission failed."));
    }
    await clearStoredAutosave();
    setFormMessage(t("Draft saved. Review it below and publish when ready."), "success");
    toast(t("Draft saved."), "success");
    try { sessionStorage.setItem("wikipinScrollToSaved", "1"); } catch (_) {}
    setTimeout(() => window.location.reload(), 700);
  } catch (err) {
    setButtonLoading(btn, false);
    const msg = err.message === "Authentication required."
      ? t("Please sign in with Wikimedia before saving.")
      : (err.message || t("Submission failed."));
    setFormMessage(msg, "error");
    toast(msg, "error");
  }
}

// ---- Publish / cancel ----------------------------------------------------
function publishReviewHtml(btn) {
  const card = btn.closest(".saved-item");
  const name = btn.dataset.name || t("this contribution");
  const status = btn.dataset.status || "SAVED";
  const qid = btn.dataset.qid || "";
  const lat = btn.dataset.lat || "";
  const lon = btn.dataset.lon || "";
  const license = btn.dataset.license || t("selected license");
  const commons = card?.dataset.commons || "";
  const photoCount = Number.parseInt(btn.dataset.photos || card?.dataset.photos || "1", 10) || 1;
  const commonsAlready = status === "PARTIAL_COMMONS" || Boolean(commons);

  let action;
  if (!config.liveWrites) {
    action = t("Publishing is off on this site. This will only mark the draft as ready locally.");
  } else if (commonsAlready) {
    action = t("Commons upload already exists. This will retry only the Wikidata step.");
  } else if (photoCount > 1) {
    action = t("Upload the {count} photos to Commons and update Wikidata under your account.", { count: photoCount });
  } else {
    action = t("Upload the photo to Commons and update Wikidata under your account.");
  }

  const wikidataLine = qid
    ? t("Update Wikidata item {qid}", { qid })
    : t("Create a new Wikidata item");

  let statements = [];
  try {
    statements = JSON.parse(card?.dataset.statements || "[]");
  } catch (_) {
    statements = [];
  }
  const statementSummary = Array.isArray(statements) && statements.length
    ? `<li>${escapeHtml(t("Wikidata statement changes:"))} ${escapeHtml(statements.map((st) => {
        const prop = st.property_label ? `${st.property_label} (${st.property})` : st.property;
        if (st.removed) return t("remove {property}", { property: prop });
        return `${prop} = ${st.value_label || st.value}`;
      }).join("; "))}</li>`
    : "";

  return `
    <p><strong>${escapeHtml(name)}</strong></p>
    <ul class="review-list">
      ${photoCount > 1 ? `<li>${escapeHtml(t("Photos: {count}", { count: photoCount }))}</li>` : ""}
      <li>${escapeHtml(t("Coordinates:"))} ${escapeHtml(lat)}, ${escapeHtml(lon)}</li>
      <li>${escapeHtml(t("License:"))} ${escapeHtml(license)}</li>
      <li>${escapeHtml(wikidataLine)}</li>
      ${statementSummary}
    </ul>
    <p>${escapeHtml(action)}</p>
  `;
}

function handlePreviewClick(btn) {
  const card = btn.closest(".saved-item");
  const template = card?.querySelector("template.draft-preview-template");
  const dialog = $("#previewDialog");
  const body = $("#previewBody");
  const title = $("#previewTitle");
  if (!card || !template || !dialog || !body) return;
  body.innerHTML = "";
  body.appendChild(template.content.cloneNode(true));
  if (title) title.textContent = t("Draft preview: {name}", { name: card.dataset.name || t("contribution") });
  dialog.showModal();
}

async function handlePublishClick(btn) {
  const sid = btn.dataset.sid;
  if (!sid) return;
  if (isOfflineMode()) {
    toast(t("You are offline. Reconnect before publishing this draft."), "warning");
    return;
  }

  setButtonLoading(btn, true, t("Publishing..."));
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 120000);
  try {
    const res = await fetch(`/api/submissions/${encodeURIComponent(sid)}/publish`, {
      method: "POST",
      signal: controller.signal
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || t("Publish failed."));

    if (data.warning) {
      toast(t("Published with a warning: {warning}", { warning: data.warning }), "warning");
    } else if (data.note) {
      toast(data.note, "warning");
    } else {
      const commons = data.commons_file
        ? t("Commons: {file}", { file: data.commons_file })
        : t("Commons uploaded");
      const qid = data.qid
        ? t("Wikidata: {qid}", { qid: data.qid })
        : t("Wikidata updated");
      toast(t("Published. {commons} · {wikidata}", { commons, wikidata: qid }), "success");
    }
    setTimeout(() => window.location.reload(), 1600);
  } catch (err) {
    setButtonLoading(btn, false);
    if (err.name === "AbortError") {
      toast(t("Publishing is taking too long. Refresh to check the status."), "warning");
    } else {
      toast(err.message || t("Publish failed."), "error");
    }
  } finally {
    clearTimeout(timer);
  }
}

async function handleCancelClick(btn) {
  const sid = btn.dataset.sid;
  const name = btn.dataset.name || t("this draft");
  if (!sid) return;

  const ok = await confirmDialog({
    title: t("Remove draft?"),
    message: t('Remove "{name}"? The photo and its local draft data will be deleted.', { name }),
    confirmLabel: t("Remove"),
    cancelLabel: t("Keep"),
    danger: true
  });
  if (!ok) return;

  setButtonLoading(btn, true, t("Removing..."));
  try {
    const res = await fetch(`/api/submissions/${encodeURIComponent(sid)}`, { method: "DELETE" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || t("Could not remove draft."));
    toast(t("Draft removed."), "success");
    setTimeout(() => window.location.reload(), 600);
  } catch (err) {
    setButtonLoading(btn, false);
    toast(err.message || t("Could not remove draft."), "error");
  }
}

// ---- Wire up -------------------------------------------------------------
function bindEvents() {
  const cameraInput = $("#photoCamera");
  const galleryInput = $("#photoGallery");
  const dropzone = $("#photoDropzone");

  [cameraInput, galleryInput].forEach((input) => {
    if (!input) return;
    input.addEventListener("change", () => {
      addPhotos(Array.from(input.files || []));
      input.value = "";
    });
  });
  $("#takePhotoBtn")?.addEventListener("click", () => {
    if (cameraInput) cameraInput.click();
  });
  $("#choosePhotosBtn")?.addEventListener("click", () => {
    if (galleryInput) galleryInput.click();
  });

  if (dropzone) {
    ["dragenter", "dragover"].forEach((eventName) => {
      dropzone.addEventListener(eventName, (e) => {
        e.preventDefault();
        dropzone.classList.add("drag-over");
      });
    });
    ["dragleave", "drop"].forEach((eventName) => {
      dropzone.addEventListener(eventName, (e) => {
        e.preventDefault();
        dropzone.classList.remove("drag-over");
      });
    });
    dropzone.addEventListener("drop", (e) => {
      addPhotos(Array.from(e.dataTransfer?.files || []));
    });
    dropzone.addEventListener("click", (e) => {
      if (e.target.closest("button, input")) return;
      if (galleryInput) galleryInput.click();
    });
  }

  document.addEventListener("click", (e) => {
    const removePhoto = e.target.closest("[data-remove-photo-id]");
    if (removePhoto) {
      e.preventDefault();
      removePhotoById(removePhoto.dataset.removePhotoId);
      return;
    }
    const clearPhotos = e.target.closest("[data-remove-photo]");
    if (clearPhotos) {
      e.preventDefault();
      clearPhoto();
      return;
    }
    const previewBtn = e.target.closest(".preview-btn");
    if (previewBtn) {
      handlePreviewClick(previewBtn);
      return;
    }
    const publishBtn = e.target.closest(".publish-btn");
    if (publishBtn) {
      handlePublishClick(publishBtn);
      return;
    }
    const cancelBtn = e.target.closest(".cancel-btn");
    if (cancelBtn) handleCancelClick(cancelBtn);
    if (!e.target.closest("#siteNameTypeahead")) hideWdSuggestions();
    if (!e.target.closest(".statement-field")) hideStatementMenus();
  });

  $("#addStatementBtn")?.addEventListener("click", addStatementRow);
  $("#addStatementBtnBottom")?.addEventListener("click", addStatementRow);
  $("#locationBtn")?.addEventListener("click", useCurrentLocation);
  $("#clearLocationBtn")?.addEventListener("click", clearLocation);

  $("#photoLocationBtn")?.addEventListener("click", () => {
    if (lastPhotoCoords) {
      setCoords(lastPhotoCoords.latitude, lastPhotoCoords.longitude, { pan: true, status: t("Location from photo GPS"), kind: "ok" });
      updateLocationMessage(t("Location filled from the photo's GPS metadata. You can adjust it on the map."));
    } else {
      const files = selectedPhotos.map((photo) => photo.file);
      if (files.length) readPhotoLocationFromFiles(files, { fill: true });
    }
  });

  const mapDetails = $("#mapDetails");
  if (mapDetails) {
    mapDetails.addEventListener("toggle", () => {
      if (!mapDetails.open) return;
      initCoordMap();
      setTimeout(() => {
        if (!coordMap) return;
        coordMap.invalidateSize();
        if (hasCoords()) syncMapFromInputs(true);
      }, 60);
    });
  }

  ["latitude", "longitude"].forEach((id) => {
    const el = document.getElementById(id);
    el?.addEventListener("input", () => {
      const lat = parseCoord($("#latitude")?.value);
      const lon = parseCoord($("#longitude")?.value);
      if (lat !== null && lon !== null) {
        updateLocationStatus(t("Coordinates set manually"), "ok");
        syncMapFromInputs(false);
      } else if (lat !== null || lon !== null) {
        updateLocationStatus(t("Coordinates incomplete"), "warn");
      } else {
        updateLocationStatus(t("No coordinates yet"), "muted");
      }
      markStepState();
    });
    el?.addEventListener("change", () => {
      if (hasCoords()) syncMapFromInputs(true);
    });
  });

  const suggestions = $("#siteNameSuggestions");
  suggestions?.addEventListener("click", (e) => {
    const createBtn = e.target.closest("[data-create-from-name]");
    if (createBtn) {
      chooseNewWikidataItem();
      return;
    }
    const itemBtn = e.target.closest(".typeahead-item[data-index]");
    if (!itemBtn) return;
    const item = wdSuggestionItems[Number(itemBtn.dataset.index)];
    if (item) selectWdSuggestion(item);
  });

  $("#siteName")?.addEventListener("keydown", (e) => {
    const menu = $("#siteNameSuggestions");
    if (!menu || menu.hidden) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveWdSuggestion(wdActiveIndex + 1);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveWdSuggestion(wdActiveIndex - 1);
    } else if (e.key === "Enter" && wdActiveIndex >= 0) {
      e.preventDefault();
      const item = wdSuggestionItems[wdActiveIndex];
      if (item) selectWdSuggestion(item);
    } else if (e.key === "Escape") {
      hideWdSuggestions();
    }
  });

  $("#siteName")?.addEventListener("focus", () => {
    const query = $("#siteName").value.trim();
    if (query.length >= 2 && !selectedWd) scheduleWdSuggestions(query);
  });

  $("#clearWdBtn")?.addEventListener("click", () => {
    selectedWd = null;
    wdItemRequestId++;
    clearPrefilledStatements();
    setStatementSourceNote("");
    hideWdSuggestions();
    updateWdSelectionUi();
  });

  $("#newItemConfirmed")?.addEventListener("change", (e) => {
    if (e.target.checked) {
      selectedWd = null;
      wdItemRequestId++;
      clearPrefilledStatements();
      setStatementSourceNote("");
      hideWdSuggestions();
    }
    updateWdSelectionUi();
  });

  $("#submissionForm")?.addEventListener("submit", submitContribution);
  $("#cancelEditBtn")?.addEventListener("click", cancelQueueEdit);
  $("#restoreAutosaveBtn")?.addEventListener("click", restorePendingAutosave);
  $("#discardAutosaveBtn")?.addEventListener("click", () => { discardPendingAutosave(); });
  $("#submissionForm")?.addEventListener("input", () => scheduleAutosave());
  $("#submissionForm")?.addEventListener("change", () => scheduleAutosave());
  window.addEventListener("pagehide", flushPendingAutosave);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") flushPendingAutosave();
  });

  document.querySelectorAll('input[name="work_origin"], input[name="authorship"], input[name="license"]').forEach((el) => {
    el.addEventListener("change", () => {
      syncReleaseRightsUi();
      markStepState();
    });
  });
  ["sourceAuthor", "sourceUrl", "licenseOther"].forEach((id) => {
    const el = document.getElementById(id);
    el?.addEventListener("input", () => { syncReleaseRightsUi(); markStepState(); });
    el?.addEventListener("change", () => { syncReleaseRightsUi(); markStepState(); });
  });

  $("#siteName")?.addEventListener("input", () => {
    handleSiteNameInput();
    markStepState();
  });
  $("#siteName")?.addEventListener("change", () => {
    markStepState();
  });
  $("#siteType")?.addEventListener("input", () => {
    syncSiteTypeUi();
    markStepState();
  });
  $("#siteType")?.addEventListener("change", () => {
    syncSiteTypeUi();
    markStepState();
  });
}

function prefillFromQueryParams() {
  if (!$("#submissionForm")) return;
  const params = new URLSearchParams(window.location.search);
  const rawQid = (params.get("qid") || "").trim().toUpperCase();
  const siteName = (params.get("site_name") || "").trim();
  const description = (params.get("description") || "").trim();
  const rawLat = params.get("lat");
  const rawLon = params.get("lon");
  const parsedLat = rawLat !== null && rawLat !== "" ? Number(rawLat) : NaN;
  const parsedLon = rawLon !== null && rawLon !== "" ? Number(rawLon) : NaN;
  const validCoords = (
    Number.isFinite(parsedLat) &&
    Number.isFinite(parsedLon) &&
    parsedLat >= -90 &&
    parsedLat <= 90 &&
    parsedLon >= -180 &&
    parsedLon <= 180
  );

  if (/^Q\d+$/.test(rawQid)) {
    selectWdSuggestion({
      id: rawQid,
      label: siteName || rawQid,
      description,
      latitude: validCoords ? parsedLat : undefined,
      longitude: validCoords ? parsedLon : undefined,
      instance_of: []
    });
    const extra = $("#placeExtraDetails");
    if (extra && description) extra.open = true;
    const msg = $("#message");
    if (msg) {
      msg.textContent = t("Place details pre-filled from the map. Add your photo to publish it to Commons and {qid}.", { qid: rawQid });
      msg.className = "form-message";
    }
    return;
  }

  if (siteName && $("#siteName") && !$("#siteName").value.trim()) {
    $("#siteName").value = siteName;
  }
  if (description && $("#description") && !$("#description").value.trim()) {
    $("#description").value = description;
  }
  if (validCoords && !hasCoords()) {
    setCoords(parsedLat, parsedLon, {
      pan: true,
      status: t("Location from map"),
      kind: "ok"
    });
  }
  markStepState();
}

document.addEventListener("DOMContentLoaded", () => {
  bindEvents();
  initInstallPrompt();
  syncReleaseRightsUi();
  syncSiteTypeUi();
  refreshAuth();
  if (hasCoords()) updateLocationStatus(t("Coordinates set"), "ok");
  prefillFromQueryParams();
  markStepState();
  try {
    if (sessionStorage.getItem("wikipinScrollToSaved")) {
      sessionStorage.removeItem("wikipinScrollToSaved");
      const saved = $("#saved");
      if (saved) setTimeout(() => saved.scrollIntoView({ behavior: "smooth", block: "start" }), 80);
    }
  } catch (_) {}
  const form = $("#submissionForm");
  if (form) {
    autosaveBaselineDraft = buildAutosaveSnapshot(form).draftSignature;
  }
  loadPendingAutosave().finally(() => {
    autosaveReady = true;
    if (!pendingRestoreDraft && form) {
      const snapshot = buildAutosaveSnapshot(form);
      if (snapshot.photos.length || snapshot.draftSignature !== autosaveBaselineDraft) {
        scheduleAutosave();
      }
    }
  });
});

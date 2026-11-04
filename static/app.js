const $ = s => document.querySelector(s);

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, c => ({
    "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#039;"
  }[c]));
}

// ---- Button loading state ------------------------------------------------
function setButtonLoading(button, isLoading, label) {
  if (!button) return;
  if (isLoading) {
    if (!button.dataset.originalHtml) {
      button.dataset.originalHtml = button.innerHTML;
    }
    button.disabled = true;
    button.classList.add("is-loading");
    button.setAttribute("aria-busy", "true");
    button.innerHTML =
      '<span class="spinner" aria-hidden="true"></span>' +
      escapeHtml(label || "Working...");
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

// ---- In-page notifications -----------------------------------------------
function toast(message, type = "info") {
  const area = document.getElementById("toastArea");
  if (!area) return;
  const el = document.createElement("div");
  el.className = "toast toast-" + type;
  el.setAttribute("role", type === "error" ? "alert" : "status");
  const text = document.createElement("span");
  text.textContent = message;
  const close = document.createElement("button");
  close.type = "button";
  close.className = "toast-close";
  close.setAttribute("aria-label", "Dismiss notification");
  close.textContent = "\u00d7";
  close.addEventListener("click", () => el.remove());
  el.append(text, close);
  area.appendChild(el);
  setTimeout(() => el.remove(), 7000);
}

function confirmDialog(message, options = {}) {
  const dialog = document.getElementById("confirmDialog");
  if (!dialog) return Promise.resolve(false);
  document.getElementById("confirmTitle").textContent = options.title || "Please confirm";
  document.getElementById("confirmMessage").textContent = message;
  const ok = document.getElementById("confirmOk");
  const cancel = document.getElementById("confirmCancel");
  ok.textContent = options.confirmLabel || "Confirm";
  cancel.textContent = options.cancelLabel || "Cancel";
  ok.classList.toggle("danger", options.danger !== false);
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise(resolve => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "confirm"), {once: true});
  });
}

// ---- Auth state ----------------------------------------------------------
async function checkAuth() {
  const authArea = $("#authArea");
  try {
    const res = await fetch("/api/auth/status");
    const data = await res.json();
    if (data.authed) {
      $("#usernameField").value = data.username;
      authArea.innerHTML =
        '<span class="auth-user">' + escapeHtml(data.username) + '</span> ' +
        '<a class="navlink" href="/logout">Sign out</a>';
      $("#authNotice") && ($("#authNotice").textContent = "");
    } else {
      authArea.innerHTML =
        '<a class="navlink" href="/login">Sign in with Wikimedia</a>';
      $("#usernameField").value = "";
    }
  } catch (e) {
    authArea.innerHTML = '<span class="auth-user">Auth unavailable</span>';
  }
}
checkAuth();

// ---- Photo preview and EXIF location -------------------------------------
let photoLocationRequest = 0;

function locationIsEmpty() {
  return !$("#latitude").value && !$("#longitude").value;
}

async function fillLocationFromPhoto(file) {
  const requestId = ++photoLocationRequest;
  const msg = $("#locationMessage");
  if (!file || !locationIsEmpty()) return;

  msg.textContent = "Checking the photo for GPS location...";
  const payload = new FormData();
  payload.append("photo", file);
  try {
    const res = await fetch("/api/photo/location", {method: "POST", body: payload});
    if (requestId !== photoLocationRequest) return;
    if (res.status === 401) {
      msg.textContent = "Sign in to auto-fill the location from the photo.";
      return;
    }
    const data = await res.json();
    if (requestId !== photoLocationRequest) return;
    if (res.ok && data.latitude != null && data.longitude != null) {
      // Do not overwrite a location entered while the photo was being read.
      if (!locationIsEmpty()) return;
      $("#latitude").value = Number(data.latitude).toFixed(7);
      $("#longitude").value = Number(data.longitude).toFixed(7);
      msg.textContent = "Location filled from the photo's GPS metadata. You can adjust it.";
    } else {
      msg.textContent = data.error ||
        "No GPS location found in this photo. Use “Get current location” or enter coordinates manually.";
    }
  } catch (e) {
    if (requestId === photoLocationRequest) {
      msg.textContent = "Could not read the photo's location. Use “Get current location” or enter coordinates manually.";
    }
  }
}

$("#photo").addEventListener("change", () => {
  const file = $("#photo").files[0];
  const preview = $("#preview");
  preview.innerHTML = "";
  if (!file) {
    photoLocationRequest++;
    return;
  }
  const img = document.createElement("img");
  img.src = URL.createObjectURL(file);
  img.onload = () => URL.revokeObjectURL(img.src);
  preview.appendChild(img);
  fillLocationFromPhoto(file);
});

// ---- Geolocation ---------------------------------------------------------
function geolocationErrorMessage(err) {
  if (err && err.code === 1) {
    return "Location permission is blocked. Allow location access for this site in your browser settings, then try again.";
  }
  if (err && err.code === 2) {
    return "Your device could not determine a location. Move outdoors or enable precise location, then try again.";
  }
  if (err && err.code === 3) {
    return "Location timed out. Move outdoors or try again.";
  }
  return "Could not get location" + (err && err.message ? ": " + err.message : ".");
}

function getCurrentPosition(options) {
  return new Promise((resolve, reject) => {
    navigator.geolocation.getCurrentPosition(resolve, reject, options);
  });
}

$("#locationBtn").addEventListener("click", async () => {
  const msg = $("#locationMessage");
  const btn = $("#locationBtn");
  if (window.isSecureContext === false) {
    msg.textContent = "Location requires a secure HTTPS connection.";
    return;
  }
  if (!navigator.geolocation) {
    msg.textContent = "Your browser does not support geolocation.";
    return;
  }

  msg.textContent = "Getting your location...";
  setButtonLoading(btn, true, "Locating...");
  try {
    let position;
    try {
      position = await getCurrentPosition({
        enableHighAccuracy: true,
        timeout: 20000,
        maximumAge: 0
      });
    } catch (err) {
      // A denied permission will not improve with a retry. Timeouts and
      // unavailable fixes often succeed with the network/approximate method.
      if (err && err.code === 1) throw err;
      msg.textContent = "Precise location unavailable; trying an approximate location...";
      position = await getCurrentPosition({
        enableHighAccuracy: false,
        timeout: 30000,
        maximumAge: 60000
      });
    }
    $("#latitude").value = position.coords.latitude.toFixed(7);
    $("#longitude").value = position.coords.longitude.toFixed(7);
    msg.textContent =
      `Location captured (accuracy about ${Math.round(position.coords.accuracy)} m). You can adjust it.`;
  } catch (err) {
    msg.textContent = geolocationErrorMessage(err);
  } finally {
    setButtonLoading(btn, false);
  }
});

// ---- Wikidata search -----------------------------------------------------
$("#searchBtn").addEventListener("click", async () => {
  const q = $("#wdSearch").value.trim();
  const box = $("#wdResults");
  const btn = $("#searchBtn");
  if (!q) return;
  $("#qid").value = "";
  $("#qidConfirmed").value = "0";
  box.textContent = "Searching Wikidata...";
  setButtonLoading(btn, true, "Searching...");
  try {
    const latitude = $("#latitude").value;
    const longitude = $("#longitude").value;
    const params = new URLSearchParams({q});
    if (latitude && longitude) {
      params.set("latitude", latitude);
      params.set("longitude", longitude);
    }
    const response = await fetch("/api/wikidata/search?" + params.toString());
    const data = await response.json();
    if (!response.ok || data.error) throw new Error(data.error || "Search failed");
    if (!data.results.length) {
      box.textContent = "No likely match found. Confirm below if a new item is appropriate.";
      return;
    }
    box.innerHTML = data.results.map(x => `
      <div class="wd-result" data-qid="${escapeHtml(x.id)}">
        <b>${escapeHtml(x.label)}</b> (${escapeHtml(x.id)})
        <small>${escapeHtml(x.description || "No description")}${x.match_distance_m != null ? " · about " + escapeHtml(x.match_distance_m) + " m away" : ""}</small>
      </div>
    `).join("");
    document.querySelectorAll(".wd-result").forEach(el => {
      el.addEventListener("click", () => {
        document.querySelectorAll(".wd-result").forEach(x => x.classList.remove("selected"));
        el.classList.add("selected");
        $("#qid").value = el.dataset.qid;
        $("#qidConfirmed").value = "1";
        const newChoice = document.querySelector("#newItemChoice input");
        if (newChoice) newChoice.checked = false;
      });
    });
  } catch (e) {
    box.textContent = e.message;
  } finally {
    setButtonLoading(btn, false);
  }
});

const newItemCheckbox = document.querySelector("#newItemChoice input");
if (newItemCheckbox) {
  newItemCheckbox.addEventListener("change", () => {
    if (newItemCheckbox.checked) {
      $("#qid").value = "";
      $("#qidConfirmed").value = "0";
      document.querySelectorAll(".wd-result").forEach(x => x.classList.remove("selected"));
    }
  });
}

// ---- Submission ----------------------------------------------------------
$("#submissionForm").addEventListener("submit", async e => {
  e.preventDefault();
  const message = $("#message");
  const submitBtn = e.target.querySelector('button[type="submit"]');
  message.textContent = "Saving contribution...";
  setButtonLoading(submitBtn, true, "Saving...");
  try {
    const response = await fetch("/api/submissions", {
      method:"POST",
      body:new FormData(e.target)
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Submission failed.");
    message.textContent = "✓ Contribution saved. You can now publish it to Commons and Wikidata.";
    setTimeout(() => location.reload(), 900);
  } catch (err) {
    setButtonLoading(submitBtn, false);
    if (err.message === "Authentication required.") {
      message.textContent = "Please sign in with Wikimedia before submitting.";
    } else {
      message.textContent = "Error: " + err.message;
    }
  }
});

// ---- Publish -------------------------------------------------------------
document.addEventListener("click", async e => {
  const btn = e.target.closest(".publish-btn");
  if (!btn) return;
  const sid = btn.dataset.sid;
  setButtonLoading(btn, true, "Publishing...");
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 120000);
  try {
    const res = await fetch(`/api/submissions/${sid}/publish`, {
      method: "POST",
      signal: controller.signal
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Publish failed.");
    if (data.warning) {
      toast(`Published, but Commons metadata update failed: ${data.warning}`, "warning");
    } else {
      toast(
        data.note || `Published! Commons: ${data.commons_file} · Wikidata: ${data.qid}`,
        data.note ? "warning" : "success"
      );
    }
    setTimeout(() => location.reload(), 2200);
  } catch (err) {
    setButtonLoading(btn, false);
    if (err.name === "AbortError") {
      toast("Publishing is taking too long. Refresh the page to check the result.", "warning");
    } else {
      toast("Error: " + err.message, "error");
    }
  } finally {
    clearTimeout(timer);
  }
});

// ---- Cancel saved contribution -------------------------------------------
document.addEventListener("click", async e => {
  const btn = e.target.closest(".cancel-btn");
  if (!btn) return;
  const sid = btn.dataset.sid;
  const ok = await confirmDialog(
    "The photo and its data will be permanently removed.",
    {
      title: "Remove saved contribution?",
      confirmLabel: "Remove",
      cancelLabel: "Keep",
      danger: true
    }
  );
  if (!ok) return;
  setButtonLoading(btn, true, "Removing...");
  try {
    const res = await fetch(`/api/submissions/${sid}`, {method:"DELETE"});
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Cancel failed.");
    toast("Saved contribution removed.", "success");
    setTimeout(() => location.reload(), 900);
  } catch (err) {
    setButtonLoading(btn, false);
    toast("Error: " + err.message, "error");
  }
});

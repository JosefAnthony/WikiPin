const $ = s => document.querySelector(s);

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, c => ({
    "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#039;"
  }[c]));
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

// ---- Photo preview -------------------------------------------------------
$("#photo").addEventListener("change", () => {
  const file = $("#photo").files[0];
  const preview = $("#preview");
  preview.innerHTML = "";
  if (file) {
    const img = document.createElement("img");
    img.src = URL.createObjectURL(file);
    img.onload = () => URL.revokeObjectURL(img.src);
    preview.appendChild(img);
  }
});

// ---- Geolocation ---------------------------------------------------------
$("#locationBtn").addEventListener("click", () => {
  const msg = $("#locationMessage");
  if (!navigator.geolocation) {
    msg.textContent = "Your browser does not support geolocation.";
    return;
  }
  msg.textContent = "Getting your location...";
  navigator.geolocation.getCurrentPosition(
    pos => {
      $("#latitude").value = pos.coords.latitude.toFixed(7);
      $("#longitude").value = pos.coords.longitude.toFixed(7);
      msg.textContent = `Location captured (accuracy about ${Math.round(pos.coords.accuracy)} m).`;
    },
    err => {
      msg.textContent = "Could not get location: " + err.message;
    },
    {enableHighAccuracy:true, timeout:15000, maximumAge:0}
  );
});

// ---- Wikidata search -----------------------------------------------------
$("#searchBtn").addEventListener("click", async () => {
  const q = $("#wdSearch").value.trim();
  const box = $("#wdResults");
  if (!q) return;
  $("#qid").value = "";
  $("#qidConfirmed").value = "0";
  box.textContent = "Searching Wikidata...";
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
  message.textContent = "Saving contribution...";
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
  btn.disabled = true;
  btn.textContent = "Publishing...";
  try {
    const res = await fetch(`/api/submissions/${sid}/publish`, {method:"POST"});
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Publish failed.");
    alert(data.note || `Published! Commons: ${data.commons_file}, Wikidata: ${data.qid}`);
    location.reload();
  } catch (err) {
    btn.disabled = false;
    btn.textContent = "Publish to Commons + Wikidata";
    alert("Error: " + err.message);
  }
});

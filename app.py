from flask import (
    Flask,
    render_template,
    request,
    jsonify,
    send_from_directory,
    session,
    redirect,
    url_for,
    flash,
    abort,
)
from werkzeug.utils import secure_filename
from PIL import Image
import os
import json
import uuid

import config
import db
import wm_oauth
import wm_commons
import wm_wikidata

BASE = config.BASE
app = Flask(__name__)
app.config["SECRET_KEY"] = config.SECRET_KEY
app.config["UPLOAD_FOLDER"] = config.UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024
os.makedirs(config.UPLOAD_FOLDER, exist_ok=True)

if config.TRUSTED_HOSTS:
    app.config["TRUSTED_HOSTS"] = config.TRUSTED_HOSTS

ALLOWED = {"jpg", "jpeg", "png", "webp"}

db.init_db()


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------
def current_identity():
    return session.get("identity")


def is_authed():
    return bool(current_identity())


def requires_auth(fn):
    def wrapper(*args, **kwargs):
        if not is_authed():
            if request.path.startswith("/api"):
                return jsonify({"error": "Authentication required."}), 401
            return redirect(url_for("home") + "#login")
        return fn(*args, **kwargs)

    wrapper.__name__ = fn.__name__
    return wrapper


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
@app.route("/")
def home():
    identity = current_identity()
    return render_template(
        "index.html",
        submissions=db.list_submissions(),
        campaign=config.CAMPAIGN,
        session_username=identity.get("username") if identity else None,
    )


@app.route("/map")
def map_page():
    return render_template("map.html", submissions=db.list_submissions())


@app.route("/uploads/<filename>")
def uploaded_file(filename):
    return send_from_directory(config.UPLOAD_FOLDER, filename)


# ---------------------------------------------------------------------------
# OAuth flow
# ---------------------------------------------------------------------------
@app.route("/login")
def login():
    if not wm_oauth.is_configured():
        if config.DEV_AUTH:
            # Enable quick local testing without real Wikimedia credentials.
            session["identity"] = {
                "username": config.DEV_USERNAME,
                "sub": None,
                "access_token": None,
                "dev": True,
            }
            flash(f"Signed in (development mode) as {config.DEV_USERNAME}. "
                  "Real Wikimedia OAuth will replace this once you configure credentials.")
            return redirect(url_for("home"))
        flash("Wikimedia OAuth is not configured yet. Set OAUTH_CONSUMER_KEY / "
              "OAUTH_CONSUMER_SECRET in config.py (or env) to enable Wikimedia sign-in.")
        return redirect(url_for("home"))
    callback = f"{config.APP_BASE_URL.rstrip('/')}{url_for('login_callback')}"
    auth_url, req_key, req_secret = wm_oauth.authorization_url(callback)
    session["req_key"] = req_key
    session["req_secret"] = req_secret
    return redirect(auth_url)


@app.route("/login/dev")
def login_dev():
    if not config.DEV_AUTH:
        abort(404)
    session["identity"] = {
        "username": config.DEV_USERNAME,
        "sub": None,
        "access_token": None,
        "dev": True,
    }
    flash(f"Signed in (development mode) as {config.DEV_USERNAME}.")
    return redirect(url_for("home"))


@app.route("/login/callback")
def login_callback():
    if not wm_oauth.is_configured():
        flash("Wikimedia OAuth is not configured yet.")
        return redirect(url_for("home"))
    req_key = session.pop("req_key", None)
    req_secret = session.pop("req_secret", None)
    verifier = request.args.get("oauth_verifier")
    if not (req_key and req_secret and verifier):
        flash("OAuth callback missing required parameters.")
        return redirect(url_for("home"))
    try:
        access_token = wm_oauth.complete_login(req_key, req_secret, verifier)
        identity = wm_oauth.identify(access_token)
        session["identity"] = {
            "username": identity.get("username"),
            "sub": identity.get("sub"),
            "access_token": access_token,
        }
        flash(f"Signed in as {identity.get('username')}.")
    except Exception as exc:  # pragma: no cover
        flash(f"OAuth login failed: {exc}")
    return redirect(url_for("home"))


@app.route("/logout")
def logout():
    session.pop("identity", None)
    flash("Signed out.")
    return redirect(url_for("home"))


@app.route("/api/auth/status")
def auth_status():
    if is_authed():
        return jsonify({"authed": True, "username": current_identity().get("username")})
    return jsonify({"authed": False})


# ---------------------------------------------------------------------------
# Wikidata search (public)
# ---------------------------------------------------------------------------
@app.get("/api/wikidata/search")
def wikidata_search():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"results": []})
    try:
        return jsonify({"results": wm_wikidata.search(q)})
    except Exception as exc:
        return jsonify({"error": f"Wikidata search failed: {exc}"}), 502


# ---------------------------------------------------------------------------
# Submission
# ---------------------------------------------------------------------------
@app.post("/api/submissions")
@requires_auth
def create_submission():
    form = request.form
    name = form.get("site_name", "").strip()
    site_type = form.get("site_type", "tourist site").strip()
    description = form.get("description", "").strip()
    latitude = form.get("latitude", "").strip()
    longitude = form.get("longitude", "").strip()
    qid = form.get("qid", "").strip() or None
    username = current_identity().get("username", "")
    photo = request.files.get("photo")

    if not name:
        return jsonify({"error": "Site name is required."}), 400
    if not latitude or not longitude:
        return jsonify({"error": "Coordinates are required."}), 400

    try:
        lat, lon = float(latitude), float(longitude)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError
    except ValueError:
        return jsonify({"error": "Please provide valid latitude and longitude."}), 400

    if not photo or not photo.filename:
        return jsonify({"error": "Please upload a photo."}), 400

    original = secure_filename(photo.filename)
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    if ext not in ALLOWED:
        return jsonify({"error": "Photo must be JPG, JPEG, PNG or WEBP."}), 400

    user_id = db.upsert_user(username)

    filename = f"{uuid.uuid4().hex}.{ext}"
    local_path = os.path.join(config.UPLOAD_FOLDER, filename)
    photo.save(local_path)

    width = height = None
    try:
        with Image.open(local_path) as img:
            width, height = img.size
    except Exception:
        pass

    submission = {
        "id": db.new_id(),
        "user_id": user_id,
        "username": username,
        "campaign": config.CAMPAIGN,
        "site_name": name,
        "site_type": site_type,
        "description": description,
        "latitude": lat,
        "longitude": lon,
        "photo": filename,
        "image_width": width,
        "image_height": height,
        "qid": qid,
        "commons_file": None,
        "commons_status": "PENDING",
        "wikidata_status": "PENDING",
        "combined_status": "SAVED",
    }
    db.create_submission(submission)
    return jsonify({"ok": True, "submission": submission})


@app.post("/api/submissions/<sid>/publish")
@requires_auth
def publish_submission(sid):
    """Upload to Commons and update/create the Wikidata item."""
    submission = db.get_submission(sid)
    if not submission:
        return jsonify({"error": "Submission not found."}), 404

    # Only the contributor can publish
    if submission["username"] != current_identity().get("username"):
        return jsonify({"error": "You can only publish your own contributions."}), 403

    if not config.LIVE_WM_WRITES:
        db.update_submission(
            sid,
            commons_status="READY",
            wikidata_status="READY",
            combined_status="PENDING_LIVE_WRITE",
        )
        return jsonify({
            "ok": True,
            "note": "Live Wikimedia writes are disabled (LIVE_WM_WRITES=0). "
                    "Everything was prepared locally; nothing was published.",
            "submission": db.get_submission(sid),
        })

    access_token = current_identity().get("access_token")
    if not access_token:
        return jsonify({"error": "Not authenticated."}), 401

    session_auth = wm_oauth.authenticated_session(access_token)

    # 1) Commons upload
    filename = wm_commons.build_commons_filename(
        submission["site_name"], submission["photo"].rsplit(".", 1)[-1].lower()
    )
    description = wm_commons.build_description_text(
        submission["site_name"],
        submission["description"],
        (submission["latitude"], submission["longitude"]),
        submission["username"],
    )
    local_path = os.path.join(config.UPLOAD_FOLDER, submission["photo"])
    commons_file = wm_commons.upload(session_auth, local_path, filename, description)

    db.update_submission(sid, commons_file=commons_file, commons_status="UPLOADED")

    # 2) Wikidata create/update
    qid, created = wm_wikidata.create_item(
        access_token=access_token,
        site_name=submission["site_name"],
        description=submission["description"],
        lat=submission["latitude"],
        lon=submission["longitude"],
        commons_file=commons_file,
        qid=submission["qid"],
    )
    db.update_submission(
        sid,
        qid=qid,
        wikidata_status="UPDATED" if created else "CREATED",
        combined_status="PUBLISHED",
    )

    return jsonify({
        "ok": True,
        "commons_file": commons_file,
        "qid": qid,
        "submission": db.get_submission(sid),
    })


if __name__ == "__main__":
    app.run(debug=config.DEBUG, host="127.0.0.1", port=5000)

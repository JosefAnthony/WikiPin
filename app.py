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
import sqlite3
import uuid

import config
import db
import image_metadata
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


def missing_wikimedia_grants(grants):
    """Return the OAuth grants the publish flow needs but the user lacks."""
    grants = set(grants or [])
    missing = []
    if "editpage" not in grants:
        missing.append("Edit existing pages")
    if "createeditmovepage" not in grants:
        missing.append("Create, edit, and move pages")
    if not ({"uploadfile", "uploadeditmovefile"} & grants):
        missing.append("Upload new files")
    return missing


COMBINED_STATUS_LABELS = {
    "READY": "Ready to publish",
    "PENDING_LIVE_WRITE": "Saved as a draft",
    "PARTIAL_COMMONS": "Commons uploaded, Wikidata pending",
    "PUBLISHED": "Published",
    "FAILED": "Needs attention",
}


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
    username = identity.get("username") if identity else None
    return render_template(
        "index.html",
        drafts=db.list_open_submissions(username),
        published=db.list_published_submissions(username),
        draft_limit=10,
        status_labels=COMBINED_STATUS_LABELS,
        campaign=config.CAMPAIGN,
        config_allowed_licenses=config.ALLOWED_LICENSES,
        default_license=config.DEFAULT_LICENSE,
        session_username=username,
    )


@app.route("/map")
def map_page():
    return render_template("map.html", submissions=db.list_published_submissions())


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
    callback_key = request.args.get("oauth_token")
    if not (req_key and req_secret and verifier and callback_key):
        flash("OAuth callback missing required parameters.")
        return redirect(url_for("home"))
    if callback_key != req_key:
        flash("OAuth callback did not match the login request.")
        return redirect(url_for("home"))
    try:
        access_token = wm_oauth.complete_login(
            req_key, req_secret, request.query_string
        )
        identity = wm_oauth.identify(access_token)
        grants = identity.get("grants", [])
        app.logger.info(
            "OAuth login for %s; grants=%s", identity.get("username"), grants
        )
        session["identity"] = {
            "username": identity.get("username"),
            "sub": identity.get("sub"),
            "access_token": access_token,
            "grants": grants,
        }
        flash(f"Signed in as {identity.get('username')}.")
        missing = missing_wikimedia_grants(grants) if grants else []
        if missing:
            flash(
                "Your Wikimedia authorization is missing: "
                + ", ".join(missing)
                + ". Update the OAuth consumer grants and sign in again before publishing."
            )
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
        identity = current_identity()
        return jsonify({
            "authed": True,
            "username": identity.get("username"),
            "grants": identity.get("grants", []),
        })
    return jsonify({"authed": False})


@app.route("/api/health")
def health():
    """Public, secret-free view of the switches this process loaded.

    Useful after changing toolforge envvars: it proves whether the running
    workers picked up the new value or are still serving an old environment.
    """
    return jsonify({
        "ok": True,
        "live_writes": config.LIVE_WM_WRITES,
        "oauth_configured": wm_oauth.is_configured(),
        "dev_auth": config.DEV_AUTH,
    })


# ---------------------------------------------------------------------------
# Wikidata search (public)
# ---------------------------------------------------------------------------
@app.get("/api/wikidata/search")
def wikidata_search():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"results": []})
    try:
        latitude = request.args.get("latitude", type=float)
        longitude = request.args.get("longitude", type=float)
        return jsonify({"results": wm_wikidata.search(q, latitude=latitude, longitude=longitude)})
    except Exception as exc:
        return jsonify({"error": f"Wikidata search failed: {exc}"}), 502


# ---------------------------------------------------------------------------
# Submission
# ---------------------------------------------------------------------------
@app.post("/api/photo/location")
@requires_auth
def photo_location():
    """Read GPS coordinates from the selected photo's EXIF metadata."""
    photo = request.files.get("photo")
    if not photo or not photo.filename:
        return jsonify({"error": "Please choose a photo first."}), 400

    original = secure_filename(photo.filename)
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    if ext not in ALLOWED:
        return jsonify({"error": "Photo must be JPG, JPEG, PNG or WEBP."}), 400

    try:
        photo.stream.seek(0)
        with Image.open(photo.stream) as image:
            coordinates = image_metadata.gps_from_image(image)
    except Exception:
        return jsonify({"error": "Could not read this photo."}), 400

    if not coordinates:
        return jsonify({
            "error": "This photo does not contain GPS location data."
        }), 404

    latitude, longitude = coordinates
    return jsonify({
        "latitude": round(latitude, 7),
        "longitude": round(longitude, 7),
        "source": "exif",
    })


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
    qid_confirmed = form.get("qid_confirmed") == "1"
    new_item_confirmed = form.get("new_item_confirmed") == "1"
    license_name = form.get("license", config.DEFAULT_LICENSE).strip()
    own_work = form.get("own_work") == "1"
    username = current_identity().get("username", "")
    photo = request.files.get("photo")

    if not name:
        return jsonify({"error": "Site name is required."}), 400
    if not own_work:
        return jsonify({
            "error": "This first version accepts photos taken by the contributor."
        }), 400
    if license_name not in config.ALLOWED_LICENSES:
        return jsonify({"error": "Please choose a supported free license."}), 400
    if qid and not qid_confirmed:
        return jsonify({"error": "Please confirm the selected Wikidata item."}), 400
    if not qid and not new_item_confirmed:
        return jsonify({"error": "Please confirm whether a new Wikidata item may be created."}), 400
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
    image_sha1 = wm_commons.sha1_file(local_path)

    duplicate = db.find_submission_by_image_sha1(image_sha1)
    if duplicate:
        try:
            os.remove(local_path)
        except OSError:
            pass
        if duplicate.get("username") != username:
            message = "This photo has already been submitted."
        elif duplicate.get("commons_file") or duplicate.get("combined_status") == "PUBLISHED":
            message = "This photo has already been published, so it cannot be saved again."
        else:
            message = ("This photo has already been saved. Cancel the existing "
                       "contribution before saving it again.")
        return jsonify({"error": message, "duplicate": True}), 409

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
        "image_sha1": image_sha1,
        "license": license_name,
        "source": "Own work",
        "author": username,
        "image_width": width,
        "image_height": height,
        "qid": qid,
        "qid_confirmed": qid_confirmed,
        "new_item_confirmed": new_item_confirmed,
        "commons_file": None,
        "commons_status": "PENDING",
        "wikidata_status": "PENDING",
        "combined_status": "SAVED",
    }
    try:
        db.create_submission(submission)
    except sqlite3.IntegrityError:
        try:
            os.remove(local_path)
        except OSError:
            pass
        return jsonify({
            "error": "This photo has already been saved.",
            "duplicate": True,
        }), 409

    return jsonify({"ok": True, "submission": submission})


@app.delete("/api/submissions/<sid>")
@requires_auth
def cancel_submission(sid):
    """Remove a saved contribution that has not been published yet."""
    submission = db.get_submission(sid)
    if not submission:
        return jsonify({"error": "Submission not found."}), 404

    if submission["username"] != current_identity().get("username"):
        return jsonify({"error": "You can only cancel your own contributions."}), 403

    if submission.get("commons_file") or submission.get("combined_status") in (
        "PUBLISHED",
        "PARTIAL_COMMONS",
    ):
        return jsonify({
            "error": "This contribution has already been published and cannot be cancelled."
        }), 400

    db.delete_submission(sid)

    photo = os.path.basename(submission.get("photo") or "")
    if photo:
        try:
            os.remove(os.path.join(config.UPLOAD_FOLDER, photo))
        except OSError:
            pass

    return jsonify({"ok": True})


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

    if submission.get("license") not in config.ALLOWED_LICENSES:
        return jsonify({"error": "This submission needs a valid free-license confirmation."}), 400
    # The app stores the QID after creating a new item. Treat that QID as
    # confirmed so a retry can repair metadata instead of being blocked.
    qid_confirmed = (
        submission.get("qid_confirmed")
        or submission.get("new_item_confirmed")
        or submission.get("wikidata_status") in ("CREATED", "UPDATED")
    )
    if submission.get("qid") and not qid_confirmed:
        return jsonify({"error": "The Wikidata item must be confirmed before publishing."}), 400
    if not submission.get("qid") and not submission.get("new_item_confirmed"):
        return jsonify({"error": "Creating a new Wikidata item must be confirmed first."}), 400

    if not config.LIVE_WM_WRITES:
        db.update_submission(
            sid,
            commons_status="READY",
            wikidata_status="READY",
            combined_status="PENDING_LIVE_WRITE",
            publish_error=None,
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

    grants = (current_identity() or {}).get("grants")
    missing = missing_wikimedia_grants(grants) if grants else []
    if missing:
        return jsonify({
            "error": "Your Wikimedia authorization is missing: "
            + ", ".join(missing)
            + ". Update the OAuth consumer grants and sign in again before publishing."
        }), 403

    session_auth = wm_oauth.authenticated_session(access_token)

    local_path = os.path.join(config.UPLOAD_FOLDER, submission["photo"])
    commons_file = submission.get("commons_file")

    # 1) Reuse an existing file or upload exactly once.
    if not commons_file:
        try:
            image_sha1 = submission.get("image_sha1") or wm_commons.sha1_file(local_path)
            duplicate = wm_commons.find_duplicate(session_auth, image_sha1)
            if duplicate:
                commons_file = duplicate
                db.update_submission(
                    sid,
                    image_sha1=image_sha1,
                    commons_file=commons_file,
                    commons_status="DUPLICATE_REUSED",
                    publish_error=None,
                )
            else:
                filename = wm_commons.build_commons_filename(
                    submission["site_name"], submission["photo"].rsplit(".", 1)[-1].lower()
                )
                description = wm_commons.build_description_text(
                    submission["site_name"],
                    submission["description"],
                    (submission["latitude"], submission["longitude"]),
                    submission["username"],
                    submission["license"],
                )
                commons_file = wm_commons.upload(session_auth, local_path, filename, description)
                db.update_submission(
                    sid,
                    image_sha1=image_sha1,
                    commons_file=commons_file,
                    commons_status="UPLOADED",
                    publish_error=None,
                )
        except Exception as exc:
            db.update_submission(sid, commons_status="FAILED", combined_status="FAILED", publish_error=str(exc))
            return jsonify({"error": f"Commons publishing failed: {exc}"}), 502

    # Commons is done; record that even if the Wikidata call is slow or the
    # worker is interrupted, a retry will resume at Wikidata instead of
    # uploading the image twice.
    db.update_submission(
        sid,
        commons_file=commons_file,
        wikidata_status="PENDING",
        combined_status="PARTIAL_COMMONS",
        publish_error=None,
    )

    # 2) Wikidata create/update
    try:
        qid, created = wm_wikidata.create_item(
            access_token=access_token,
            site_name=submission["site_name"],
            description=submission["description"],
            lat=submission["latitude"],
            lon=submission["longitude"],
            commons_file=commons_file,
            qid=submission["qid"],
        )
    except Exception as exc:
        db.update_submission(
            sid,
            commons_file=commons_file,
            wikidata_status="FAILED",
            combined_status="PARTIAL_COMMONS",
            publish_error=str(exc),
        )
        return jsonify({
            "error": f"Commons succeeded, but Wikidata publishing failed: {exc}",
            "commons_file": commons_file,
        }), 502
    metadata_warning = None
    try:
        wm_commons.update_file_metadata(
            session_auth,
            commons_file,
            qid,
            (submission["latitude"], submission["longitude"]),
        )
    except Exception as exc:
        metadata_warning = str(exc)

    db.update_submission(
        sid,
        qid=qid,
        qid_confirmed=1,
        wikidata_status="CREATED" if created else "UPDATED",
        combined_status="PUBLISHED",
        publish_error=metadata_warning,
    )

    response = {
        "ok": True,
        "commons_file": commons_file,
        "qid": qid,
        "submission": db.get_submission(sid),
    }
    if metadata_warning:
        response["warning"] = metadata_warning
    return jsonify(response)


if __name__ == "__main__":
    app.run(debug=config.DEBUG, host="127.0.0.1", port=5000)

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
import csv
import io
import json
import mimetypes
import sqlite3
import threading
import uuid
from datetime import date

import config
import db
import i18n
import image_metadata
import wm_oauth
import wm_commons
import wm_wikidata

BASE = config.BASE
mimetypes.add_type("application/manifest+json", ".webmanifest")
app = Flask(__name__)
app.config["SECRET_KEY"] = config.SECRET_KEY
app.config["UPLOAD_FOLDER"] = config.UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024
# Always pick up template edits (e.g. UI text/layout changes) without requiring
# a full server restart.
app.config["TEMPLATES_AUTO_RELOAD"] = True
# Always revalidate static assets so browser updates (JS/CSS) are picked up.
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
os.makedirs(config.UPLOAD_FOLDER, exist_ok=True)

if config.TRUSTED_HOSTS:
    app.config["TRUSTED_HOSTS"] = config.TRUSTED_HOSTS

ALLOWED = {"jpg", "jpeg", "png", "webp"}

db.init_db()


# ---------------------------------------------------------------------------
# Interface language
# ---------------------------------------------------------------------------
def ui_language():
    requested = i18n.resolve_language(request.args.get("lang"))
    if requested:
        # Prefetch requests warm the offline app shell for every language
        # without changing the language saved in the visitor's session.
        if request.headers.get("X-WikiPin-Prefetch") != "1":
            session["ui_language"] = requested
        return requested
    return i18n.current_language(session)


def tr(text, **variables):
    """Translate a server-side message for the current interface language."""
    return i18n.translate(text, ui_language(), **variables)


@app.context_processor
def inject_i18n():
    language = ui_language()
    return {
        "t": lambda text, **variables: i18n.translate(text, language, **variables),
        "ui_lang": language,
        "ui_rtl": i18n.is_rtl(language),
        "ui_languages": i18n.LANGUAGES,
        "ui_language_codes": [item["code"] for item in i18n.LANGUAGES],
        "js_i18n": i18n.js_catalog(language),
        "language_url": url_for("set_language"),
        "current_is_admin": is_admin(),
    }


@app.get("/language")
def set_language():
    """Store the visitor's interface language and return to the same page."""
    code = i18n.resolve_language(request.args.get("lang"))
    if not code:
        abort(400)
    session["ui_language"] = code
    next_url = request.args.get("next") or url_for("home")
    if (
        not next_url.startswith("/")
        or next_url.startswith("//")
        or next_url.startswith("/\\")
    ):
        next_url = url_for("home")
    return redirect(next_url)


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------
def current_identity():
    return session.get("identity")


def is_authed():
    return bool(current_identity())


def is_admin(identity=None):
    """Whether the current identity may manage campaigns from the UI."""
    identity = identity or current_identity()
    if not identity:
        return False
    username = (identity.get("username") or "").strip()
    if not username:
        return False
    if identity.get("dev") and config.DEV_AUTH:
        return True
    admin_names = {name.casefold() for name in config.ADMIN_USERS}
    return username.casefold() in admin_names


def missing_wikimedia_grants(grants):
    """Return the OAuth grants the publish flow needs but the user lacks."""
    grants = set(grants or [])
    missing = []
    if "editpage" not in grants:
        missing.append(tr("Edit existing pages"))
    if "createeditmovepage" not in grants:
        missing.append(tr("Create, edit, and move pages"))
    if not ({"uploadfile", "uploadeditmovefile"} & grants):
        missing.append(tr("Upload new files"))
    return missing


COMBINED_STATUS_LABELS = {
    "SAVED": "Draft saved locally",
    "READY": "Ready to publish",
    "PENDING_LIVE_WRITE": "Draft saved (live publishing off)",
    "PARTIAL_COMMONS": "Commons uploaded, Wikidata pending",
    "PUBLISHED": "Published",
    "FAILED": "Needs attention",
}

COMMONS_STATUS_LABELS = {
    "PENDING": "Not uploaded yet",
    "READY": "Ready (live publishing off)",
    "UPLOADED": "Uploaded to Commons",
    "DUPLICATE_REUSED": "Existing Commons file reused",
    "FAILED": "Upload failed",
}

WIKIDATA_STATUS_LABELS = {
    "PENDING": "Not updated yet",
    "READY": "Ready (live publishing off)",
    "CREATED": "Wikidata item created",
    "UPDATED": "Wikidata item updated",
    "FAILED": "Update failed",
}


def _parse_stored_statements(raw):
    """Return the saved statements list from its JSON database column."""
    if isinstance(raw, list):
        return raw
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _attach_statements(submissions):
    for submission in submissions:
        submission["statements"] = _parse_stored_statements(
            submission.get("statements")
        )
    return submissions


def requires_auth(fn):
    def wrapper(*args, **kwargs):
        if not is_authed():
            if request.path.startswith("/api"):
                return jsonify({"error": tr("Authentication required.")}), 401
            return redirect(url_for("home") + "#login")
        return fn(*args, **kwargs)

    wrapper.__name__ = fn.__name__
    return wrapper


def requires_admin(fn):
    def wrapper(*args, **kwargs):
        if not is_authed():
            if request.path.startswith("/api"):
                return jsonify({"error": tr("Authentication required.")}), 401
            flash(tr("Administrator access is required to manage campaigns."))
            return redirect(url_for("home"))
        if not is_admin():
            if request.path.startswith("/api"):
                return jsonify({"error": tr("Administrator access is required.")}), 403
            abort(403)
        return fn(*args, **kwargs)

    wrapper.__name__ = fn.__name__
    return wrapper


# ---------------------------------------------------------------------------
# Campaign management (local administrators)
# ---------------------------------------------------------------------------
def _campaign_form_data():
    return {
        "name": request.form.get("name", "").strip(),
        "description": request.form.get("description", "").strip(),
        "objectives": request.form.get("objectives", "").strip(),
        "organizer": request.form.get("organizer", "").strip(),
        "start_date": request.form.get("start_date", "").strip(),
        "end_date": request.form.get("end_date", "").strip(),
        "location": request.form.get("location", "").strip(),
        "commons_category": wm_commons.normalize_category_name(
            request.form.get("commons_category", "")
        ),
        "project_url": request.form.get("project_url", "").strip(),
        "target_photos": request.form.get("target_photos", "").strip(),
        "target_items": request.form.get("target_items", "").strip(),
        "target_contributors": request.form.get("target_contributors", "").strip(),
        "is_active": request.form.get("is_active") == "1",
    }


def _parse_campaign_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _parse_campaign_target(value):
    """Return a positive integer target, or None when left blank."""
    if value in (None, ""):
        return None
    text = str(value).strip()
    if not text.isdigit():
        return None
    number = int(text)
    return number if number > 0 else None


def _validate_campaign(data, exclude_id=None):
    errors = []
    if not data["name"]:
        errors.append(tr("Campaign name is required."))
    elif len(data["name"]) > 120:
        errors.append(tr("Campaign name must be 120 characters or fewer."))
    else:
        existing = db.find_campaign_by_name(data["name"], exclude_id=exclude_id)
        if existing:
            errors.append(tr("A campaign with this name already exists."))
    if not data["description"]:
        errors.append(tr("Campaign description is required."))
    elif len(data["description"]) > 1000:
        errors.append(tr("Campaign description must be 1000 characters or fewer."))
    if len(data["objectives"]) > 2000:
        errors.append(tr("Campaign objectives must be 2000 characters or fewer."))
    for field, message in (
        ("target_photos", "Photo target must be a whole number greater than zero."),
        ("target_items", "Wikidata item target must be a whole number greater than zero."),
        (
            "target_contributors",
            "Contributor target must be a whole number greater than zero.",
        ),
    ):
        value = data[field]
        if value and (not value.isdigit() or int(value) <= 0):
            errors.append(tr(message))
    if not data["organizer"]:
        errors.append(tr("Organizer or contact is required."))
    elif len(data["organizer"]) > 200:
        errors.append(tr("Organizer or contact must be 200 characters or fewer."))
    if not data["location"]:
        errors.append(tr("Location or region is required."))
    elif len(data["location"]) > 200:
        errors.append(tr("Location or region must be 200 characters or fewer."))
    if not data["commons_category"]:
        errors.append(tr("Commons category is required."))
    elif len(data["commons_category"]) > 255:
        errors.append(tr("Commons category must be 255 characters or fewer."))

    start_date = _parse_campaign_date(data["start_date"])
    end_date = _parse_campaign_date(data["end_date"])
    if not data["start_date"]:
        errors.append(tr("Start date is required."))
    elif not start_date:
        errors.append(tr("Enter valid dates in YYYY-MM-DD format."))
    if not data["end_date"]:
        errors.append(tr("End date is required."))
    elif not end_date:
        errors.append(tr("Enter valid dates in YYYY-MM-DD format."))
    if start_date and end_date and end_date < start_date:
        errors.append(tr("End date must be on or after the start date."))

    project_url = data["project_url"]
    if not project_url:
        errors.append(tr("Project link is required."))
    elif (
        len(project_url) > 500
        or " " in project_url
        or not (project_url.startswith("http://") or project_url.startswith("https://"))
    ):
        errors.append(tr("Project link must start with http:// or https://."))
    return errors


def _render_campaigns_page(campaign=None, form_data=None, errors=None):
    if form_data is None:
        if campaign:
            form_data = {
                "name": campaign.get("name") or "",
                "description": campaign.get("description") or "",
                "objectives": campaign.get("objectives") or "",
                "organizer": campaign.get("organizer") or "",
                "start_date": campaign.get("start_date") or "",
                "end_date": campaign.get("end_date") or "",
                "location": campaign.get("location") or "",
                "commons_category": campaign.get("commons_category") or "",
                "project_url": campaign.get("project_url") or "",
                "target_photos": campaign.get("target_photos") or "",
                "target_items": campaign.get("target_items") or "",
                "target_contributors": campaign.get("target_contributors") or "",
                "is_active": bool(campaign.get("is_active")),
            }
        else:
            form_data = {
                "name": "",
                "description": "",
                "objectives": "",
                "organizer": "",
                "start_date": "",
                "end_date": "",
                "location": "",
                "commons_category": "",
                "project_url": "",
                "target_photos": "",
                "target_items": "",
                "target_contributors": "",
                "is_active": True,
            }
    return render_template(
        "campaigns.html",
        campaigns=db.list_campaigns(),
        editing=campaign,
        form_data=form_data,
        errors=errors or [],
        session_username=(current_identity() or {}).get("username"),
    )


@app.get("/campaigns")
@requires_admin
def campaigns_page():
    clone_id = request.args.get("clone", "").strip()
    if clone_id:
        source = db.get_campaign(clone_id)
        if source:
            form_data = {
                "name": f"{source.get('name') or ''} (Copy)".strip(),
                "description": source.get("description") or "",
                "objectives": source.get("objectives") or "",
                "organizer": source.get("organizer") or "",
                "start_date": source.get("start_date") or "",
                "end_date": source.get("end_date") or "",
                "location": source.get("location") or "",
                "commons_category": source.get("commons_category") or "",
                "project_url": source.get("project_url") or "",
                "target_photos": source.get("target_photos") or "",
                "target_items": source.get("target_items") or "",
                "target_contributors": source.get("target_contributors") or "",
                "is_active": bool(source.get("is_active")),
            }
            return _render_campaigns_page(form_data=form_data)
    return _render_campaigns_page()


@app.post("/campaigns")
@requires_admin
def create_campaign_view():
    data = _campaign_form_data()
    errors = _validate_campaign(data)
    if errors:
        return _render_campaigns_page(form_data=data, errors=errors), 400
    db.create_campaign({
        **data,
        "objectives": data["objectives"] or None,
        "target_photos": _parse_campaign_target(data["target_photos"]),
        "target_items": _parse_campaign_target(data["target_items"]),
        "target_contributors": _parse_campaign_target(data["target_contributors"]),
        "created_by": current_identity().get("username"),
    })
    flash(tr("Campaign created."))
    return redirect(url_for("campaigns_page"))


@app.get("/campaigns/<campaign_id>/edit")
@requires_admin
def edit_campaign_page(campaign_id):
    campaign = db.get_campaign(campaign_id)
    if not campaign:
        flash(tr("Campaign not found."))
        return redirect(url_for("campaigns_page"))
    return _render_campaigns_page(campaign=campaign)


@app.post("/campaigns/<campaign_id>")
@requires_admin
def update_campaign_view(campaign_id):
    campaign = db.get_campaign(campaign_id)
    if not campaign:
        flash(tr("Campaign not found."))
        return redirect(url_for("campaigns_page"))
    data = _campaign_form_data()
    errors = _validate_campaign(data, exclude_id=campaign_id)
    if errors:
        return _render_campaigns_page(campaign=campaign, form_data=data, errors=errors), 400
    db.update_campaign(
        campaign_id,
        name=data["name"],
        description=data["description"] or None,
        objectives=data["objectives"] or None,
        organizer=data["organizer"] or None,
        start_date=data["start_date"] or None,
        end_date=data["end_date"] or None,
        location=data["location"] or None,
        commons_category=data["commons_category"] or None,
        project_url=data["project_url"] or None,
        target_photos=_parse_campaign_target(data["target_photos"]),
        target_items=_parse_campaign_target(data["target_items"]),
        target_contributors=_parse_campaign_target(data["target_contributors"]),
        is_active=int(bool(data["is_active"])),
    )
    flash(tr("Campaign updated."))
    return redirect(url_for("campaigns_page"))


@app.post("/campaigns/<campaign_id>/delete")
@requires_admin
def delete_campaign_view(campaign_id):
    campaign = db.get_campaign(campaign_id)
    if not campaign:
        flash(tr("Campaign not found."))
        return redirect(url_for("campaigns_page"))
    if not db.delete_campaign(campaign_id):
        flash(tr(
            "This campaign cannot be deleted because contributions use it. Deactivate it instead."
        ))
    else:
        flash(tr("Campaign deleted."))
    return redirect(url_for("campaigns_page"))


@app.post("/campaigns/<campaign_id>/toggle")
@requires_admin
def toggle_campaign_view(campaign_id):
    new_state = db.toggle_campaign_active(campaign_id)
    if new_state is None:
        flash(tr("Campaign not found."))
    elif new_state:
        flash(tr("Campaign activated."))
    else:
        flash(tr("Campaign deactivated."))
    return redirect(url_for("campaigns_page"))


def _target_progress(value, target):
    try:
        target = int(target or 0)
    except (TypeError, ValueError):
        target = 0
    if target <= 0:
        return None
    return {
        "value": value,
        "target": target,
        "percent": min(100, round(value * 100 / target)),
    }


def _campaign_dashboard_data(report):
    campaign = report["campaign"]
    totals = report["totals"]
    today = date.today()
    start = _parse_campaign_date(campaign.get("start_date") or "")
    end = _parse_campaign_date(campaign.get("end_date") or "")
    if start and today < start:
        phase = "upcoming"
    elif end and today > end:
        phase = "ended"
    else:
        phase = "active"
    time_percent = 0
    days_remaining = None
    if start and end:
        total_days = max((end - start).days, 1)
        if phase == "upcoming":
            time_percent = 0
            days_remaining = max((end - today).days, 0)
        elif phase == "ended":
            time_percent = 100
            days_remaining = 0
        else:
            elapsed = max((today - start).days, 0)
            time_percent = max(0, min(100, round(elapsed * 100 / total_days)))
            days_remaining = max((end - today).days, 0)
    return {
        "campaign": campaign,
        "totals": totals,
        "history": report["history"],
        "recent_successes": report["recent_successes"],
        "recent_failures": report["recent_failures"],
        "contributor_leaderboard": report["contributor_leaderboard"],
        "phase": phase,
        "time_percent": time_percent,
        "days_remaining": days_remaining,
        "target_progress": {
            "photos": _target_progress(
                totals["uploaded_photos"], campaign.get("target_photos")
            ),
            "wikidata": _target_progress(
                totals["items_total"], campaign.get("target_items")
            ),
            "contributors": _target_progress(
                totals["contributors"], campaign.get("target_contributors")
            ),
        },
    }


@app.get("/campaigns/<campaign_id>")
@requires_admin
def campaign_dashboard_page(campaign_id):
    report = db.campaign_report(campaign_id)
    if not report:
        flash(tr("Campaign not found."))
        return redirect(url_for("campaigns_page"))
    return render_template(
        "campaign_dashboard.html",
        status_labels=COMBINED_STATUS_LABELS,
        session_username=(current_identity() or {}).get("username"),
        **_campaign_dashboard_data(report),
    )


@app.get("/campaigns/<campaign_id>/report.csv")
@requires_admin
def campaign_report_csv(campaign_id):
    report = db.campaign_report(campaign_id)
    if not report:
        flash(tr("Campaign not found."))
        return redirect(url_for("campaigns_page"))
    campaign = report["campaign"]
    totals = report["totals"]
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([tr("Campaign report")])
    writer.writerow([tr("Campaign"), campaign["name"]])
    writer.writerow([
        tr("Status"),
        tr("Active") if campaign.get("is_active") else tr("Inactive"),
    ])
    writer.writerow([tr("Organizer"), campaign.get("organizer") or ""])
    writer.writerow([tr("Location"), campaign.get("location") or ""])
    writer.writerow([tr("Start date"), campaign.get("start_date") or ""])
    writer.writerow([tr("End date"), campaign.get("end_date") or ""])
    writer.writerow([tr("Commons category"), campaign.get("commons_category") or ""])
    writer.writerow([tr("Project link"), campaign.get("project_url") or ""])
    writer.writerow([tr("Objectives"), campaign.get("objectives") or ""])
    writer.writerow([])
    writer.writerow([tr("Summary")])
    writer.writerow([tr("Contributors"), totals["contributors"]])
    writer.writerow([tr("Contributions"), totals["contributions"]])
    writer.writerow([tr("Published contributions"), totals["published"]])
    writer.writerow([tr("Partially published contributions"), totals["partial"]])
    writer.writerow([tr("Failed contributions"), totals["failed"]])
    writer.writerow([tr("Pending contributions"), totals["pending"]])
    writer.writerow([
        tr("Completion percent"),
        f"{totals['contribution_completion']}%",
    ])
    writer.writerow([tr("Photographs uploaded"), totals["uploaded_photos"]])
    writer.writerow([tr("Total photographs"), totals["total_photos"]])
    writer.writerow([tr("Wikidata items created"), totals["items_created"]])
    writer.writerow([tr("Existing items enriched"), totals["items_enriched"]])
    writer.writerow([])
    writer.writerow([tr("Contribution history")])
    writer.writerow([
        tr("Date"),
        tr("Contributor"),
        tr("Site"),
        tr("Status"),
        tr("Photos"),
        tr("Photographs uploaded"),
        tr("Wikidata item"),
        tr("Commons file"),
        tr("Error"),
    ])
    for item in report["history"]:
        status_value = item.get("combined_status") or ""
        status_label = COMBINED_STATUS_LABELS.get(status_value, status_value)
        writer.writerow([
            (item.get("created_at") or "")[:10],
            item.get("username") or "",
            item.get("site_name") or "",
            tr(status_label) if status_label else "",
            item.get("photo_count") or 0,
            item.get("uploaded_photo_count") or 0,
            item.get("qid") or "",
            item.get("commons_file") or "",
            item.get("publish_error") or "",
        ])
    filename = f"{secure_filename(campaign['name']) or campaign['id']}-report.csv"
    response = app.response_class(
        "\ufeff" + output.getvalue(),
        mimetype="text/csv; charset=utf-8",
    )
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@app.get("/campaigns/<campaign_id>/report.geojson")
@requires_admin
def campaign_report_geojson(campaign_id):
    report = db.campaign_report(campaign_id)
    if not report:
        flash(tr("Campaign not found."))
        return redirect(url_for("campaigns_page"))
    campaign = report["campaign"]
    features = []
    for item in report["history"]:
        lat = item.get("latitude")
        lon = item.get("longitude")
        if lat is None or lon is None:
            continue
        features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [lon, lat],
            },
            "properties": {
                "id": item.get("id"),
                "site_name": item.get("site_name"),
                "site_type": item.get("site_type"),
                "username": item.get("username"),
                "combined_status": item.get("combined_status"),
                "photo_count": item.get("photo_count") or 0,
                "uploaded_photo_count": item.get("uploaded_photo_count") or 0,
                "qid": item.get("qid"),
                "commons_file": item.get("commons_file"),
                "created_at": item.get("created_at"),
            },
        })
    payload = {
        "type": "FeatureCollection",
        "name": campaign["name"],
        "features": features,
    }
    filename = f"{secure_filename(campaign['name']) or campaign['id']}-report.geojson"
    response = app.response_class(
        json.dumps(payload, indent=2),
        mimetype="application/geo+json; charset=utf-8",
    )
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
@app.route("/")
def home():
    identity = current_identity()
    username = identity.get("username") if identity else None
    selected_campaign_id = request.args.get("campaign", "").strip()
    return render_template(
        "index.html",
        drafts=_attach_statements(db.list_open_submissions(username)),
        published=_attach_statements(db.list_published_submissions(username)),
        draft_limit=10,
        status_labels=COMBINED_STATUS_LABELS,
        commons_status_labels=COMMONS_STATUS_LABELS,
        wikidata_status_labels=WIKIDATA_STATUS_LABELS,
        campaign=config.CAMPAIGN,
        campaigns=db.list_campaigns(active_only=True),
        selected_campaign_id=selected_campaign_id,
        config_allowed_licenses=config.ALLOWED_LICENSES,
        license_options=config.LICENSE_OPTIONS,
        site_types=config.SITE_TYPES,
        default_license=config.DEFAULT_LICENSE,
        session_username=username,
        live_writes=config.LIVE_WM_WRITES,
        oauth_configured=wm_oauth.is_configured(),
        dev_auth=config.DEV_AUTH,
    )


@app.route("/sw.js")
def service_worker():
    """Serve the offline service worker with root scope for the app shell."""
    response = app.send_static_file("sw.js")
    response.headers["Content-Type"] = "application/javascript; charset=utf-8"
    response.headers["Cache-Control"] = "no-cache"
    response.headers["Service-Worker-Allowed"] = "/"
    return response


@app.route("/map")
def map_page():
    submissions = db.list_published_submissions()
    campaign_filter = request.args.get("campaign", "").strip()
    if campaign_filter:
        submissions = [
            s for s in submissions
            if s.get("campaign_id") == campaign_filter or s.get("campaign") == campaign_filter
        ]
    return render_template(
        "map.html",
        submissions=submissions,
        session_username=(current_identity() or {}).get("username"),
    )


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
            flash(tr(
                "Signed in (development mode) as {username}. Real Wikimedia OAuth will replace this once you configure credentials.",
                username=config.DEV_USERNAME,
            ))
            return redirect(url_for("home"))
        flash(tr(
            "Wikimedia OAuth is not configured yet. Set OAUTH_CONSUMER_KEY / "
            "OAUTH_CONSUMER_SECRET in config.py (or env) to enable Wikimedia sign-in."
        ))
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
    flash(tr("Signed in (development mode) as {username}.", username=config.DEV_USERNAME))
    return redirect(url_for("home"))


@app.route("/login/callback")
def login_callback():
    if not wm_oauth.is_configured():
        flash(tr("Wikimedia OAuth is not configured yet."))
        return redirect(url_for("home"))
    req_key = session.pop("req_key", None)
    req_secret = session.pop("req_secret", None)
    verifier = request.args.get("oauth_verifier")
    callback_key = request.args.get("oauth_token")
    if not (req_key and req_secret and verifier and callback_key):
        flash(tr("OAuth callback missing required parameters."))
        return redirect(url_for("home"))
    if callback_key != req_key:
        flash(tr("OAuth callback did not match the login request."))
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
        flash(tr("Signed in as {username}.", username=identity.get("username")))
        missing = missing_wikimedia_grants(grants) if grants else []
        if missing:
            flash(tr(
                "Your Wikimedia authorization is missing: {missing}. Update the OAuth consumer grants and sign in again before publishing.",
                missing=", ".join(missing),
            ))
    except Exception as exc:  # pragma: no cover
        flash(tr("OAuth login failed: {error}", error=exc))
    return redirect(url_for("home"))


@app.route("/logout")
def logout():
    session.pop("identity", None)
    flash(tr("Signed out."))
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
        return jsonify({"error": tr("Wikidata search failed: {error}", error=exc)}), 502


@app.get("/api/wikidata/nearby")
def wikidata_nearby():
    """Find nearby Wikidata places with coordinates but no Commons image (P18)."""
    latitude = request.args.get("lat", type=float)
    longitude = request.args.get("lon", type=float)
    if latitude is None or longitude is None:
        return jsonify({"error": tr("Latitude and longitude are required.")}), 400
    radius = request.args.get("radius", default=5000, type=int)
    limit = request.args.get("limit", default=30, type=int)
    if radius is None:
        radius = 5000
    if limit is None:
        limit = 30
    try:
        result = wm_wikidata.find_nearby_missing_photos(
            latitude,
            longitude,
            radius_m=radius,
            limit=limit,
            lang=ui_language(),
        )
        return jsonify(result)
    except ValueError:
        return jsonify({"error": tr("Latitude and longitude must be valid coordinates.")}), 400
    except Exception as exc:
        return jsonify({"error": tr("Nearby Wikidata lookup failed: {error}", error=exc)}), 502


@app.get("/api/wikidata/item/<qid>")
def wikidata_item(qid):
    try:
        details = wm_wikidata.get_item_details(qid)
    except Exception as exc:
        return jsonify({"error": tr("Wikidata lookup failed: {error}", error=exc)}), 502
    if not details:
        return jsonify({"error": tr("Wikidata item not found.")}), 404
    return jsonify(details)


@app.get("/api/wikidata/properties/search")
def wikidata_property_search():
    """Search Wikidata properties for the statement editor."""
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"results": []})
    try:
        return jsonify({"results": wm_wikidata.search_properties(q)})
    except Exception as exc:
        return jsonify({"error": tr("Wikidata property search failed: {error}", error=exc)}), 502


@app.get("/api/wikidata/entities/search")
def wikidata_entity_search():
    """Search Wikidata items or properties used as statement values."""
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"results": []})
    kind = request.args.get("type", "item")
    try:
        return jsonify({"results": wm_wikidata.search_entities(q, kind=kind)})
    except Exception as exc:
        return jsonify({"error": tr("Wikidata search failed: {error}", error=exc)}), 502


@app.get("/api/commons/categories/search")
def commons_category_search():
    """Search Wikimedia Commons categories for the setup and contribution forms."""
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"results": []})
    try:
        return jsonify({"results": wm_commons.search_categories(q)})
    except Exception as exc:
        return (
            jsonify({"error": tr("Commons category search failed: {error}", error=exc)}),
            502,
        )


@app.get("/api/wikidata/property/<pid>")
def wikidata_property(pid):
    try:
        prop = wm_wikidata.get_property(pid)
    except Exception as exc:
        return jsonify({"error": tr("Wikidata property lookup failed: {error}", error=exc)}), 502
    if not prop:
        return jsonify({"error": tr("Wikidata property not found.")}), 404
    return jsonify(prop)


# ---------------------------------------------------------------------------
# Submission
# ---------------------------------------------------------------------------
@app.post("/api/photo/location")
@requires_auth
def photo_location():
    """Read GPS coordinates from the selected photo's EXIF metadata."""
    photo = request.files.get("photo")
    if not photo or not photo.filename:
        return jsonify({"error": tr("Please choose a photo first.")}), 400

    original = secure_filename(photo.filename)
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    if ext not in ALLOWED:
        return jsonify({"error": tr("Photo must be JPG, JPEG, PNG or WEBP.")}), 400

    try:
        photo.stream.seek(0)
        with Image.open(photo.stream) as image:
            coordinates = image_metadata.gps_from_image(image)
    except Exception:
        return jsonify({"error": tr("Could not read this photo.")}), 400

    if not coordinates:
        return jsonify({
            "error": tr("This photo does not contain GPS location data.")
        }), 404

    latitude, longitude = coordinates
    return jsonify({
        "latitude": round(latitude, 7),
        "longitude": round(longitude, 7),
        "source": "exif",
    })


@app.post("/api/photo/duplicate-check")
@requires_auth
def photo_duplicate_check():
    """Check whether a photo is already used locally or exists on Commons.

    Mirrors Commons UploadWizard: the SHA-1 of the image is compared with
    local drafts and with files indexed on Wikimedia Commons.
    """
    payload = request.get_json(silent=True) or request.form
    image_sha1 = (payload.get("sha1") or "").strip().lower()
    photo = request.files.get("photo")

    if not image_sha1 and photo and photo.filename:
        original = secure_filename(photo.filename)
        ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
        if ext not in ALLOWED:
            return jsonify({"error": tr("Photo must be JPG, JPEG, PNG or WEBP.")}), 400
        try:
            image_sha1 = wm_commons.sha1_stream(photo.stream)
        except Exception:
            return jsonify({"error": tr("Could not read this photo.")}), 400

    if not (
        len(image_sha1) == 40
        and all(c in "0123456789abcdef" for c in image_sha1)
    ):
        return jsonify({"error": tr("Provide a photo or a valid SHA-1 hash.")}), 400

    local = db.find_submission_by_image_sha1(image_sha1)
    local_info = None
    if local:
        local_info = {
            "id": local.get("id"),
            "site_name": local.get("site_name"),
            "username": local.get("username"),
            "commons_file": local.get("matched_commons_file") or local.get("commons_file"),
            "status": local.get("combined_status"),
            "is_own": local.get("username") == current_identity().get("username"),
        }

    commons_info = None
    commons_error = None
    try:
        matches = wm_commons.find_duplicates(
            wm_commons.public_session(), image_sha1
        )
        if matches:
            commons_info = matches[0]
    except Exception as exc:
        commons_error = str(exc)

    return jsonify({
        "sha1": image_sha1,
        "duplicate": bool(local_info or commons_info),
        "local": local_info,
        "commons": commons_info,
        "commons_error": commons_error,
    })


@app.post("/api/submissions")
@requires_auth
def create_submission():
    form = request.form
    username = current_identity().get("username", "")
    client_id = form.get("client_id", "").strip()
    if client_id:
        existing = db.find_submission_by_client_id(client_id)
        if existing:
            if existing.get("username") != username:
                return jsonify({
                    "error": tr("This offline contribution belongs to another account.")
                }), 409
            existing["statements"] = _parse_stored_statements(
                existing.get("statements")
            )
            return jsonify({
                "ok": True,
                "existing": True,
                "deduplicated": True,
                "submission": existing,
            })
        if len(client_id) > 100 or not all(
            ch.isalnum() or ch in "-_.:" for ch in client_id
        ):
            return jsonify({"error": tr("Invalid client identifier.")}), 400
    name = form.get("site_name", "").strip()
    site_type_value = form.get("site_type", "place").strip() or "place"
    site_type_label = form.get("site_type_label", "").strip()
    site_type = site_type_label or site_type_value
    site_type_qid = form.get("site_type_qid", "").strip().upper()
    if site_type_qid and not (
        site_type_qid.startswith("Q")
        and site_type_qid[1:].isdigit()
    ):
        return jsonify({"error": tr("Please choose a valid Wikidata type.")}), 400
    if not site_type_qid:
        site_type_qid = config.site_type_qid(site_type_value) or config.site_type_qid(site_type) or ""
    description = form.get("description", "").strip()
    commons_category = wm_commons.normalize_category_name(
        form.get("commons_category", "")
    )
    latitude = form.get("latitude", "").strip()
    longitude = form.get("longitude", "").strip()
    qid = form.get("qid", "").strip() or None
    qid_confirmed = form.get("qid_confirmed") == "1"
    new_item_confirmed = form.get("new_item_confirmed") == "1"
    license_choice = form.get("license", config.DEFAULT_LICENSE).strip()
    license_other = form.get("license_other", "").strip()
    work_origin = form.get("work_origin", "").strip()
    authorship = form.get("authorship", "").strip()
    source_author = form.get("source_author", "").strip()
    source_url = form.get("source_url", "").strip()
    campaign_id = form.get("campaign_id", "").strip() or None
    campaign_name = config.CAMPAIGN
    if campaign_id:
        selected_campaign = db.get_campaign(campaign_id)
        if not selected_campaign or not selected_campaign.get("is_active"):
            return jsonify({"error": tr("Please choose a valid campaign.")}), 400
        campaign_name = selected_campaign["name"]
    photo_files = [p for p in request.files.getlist("photo") if p and p.filename]

    # Backward compatibility for clients that still send the old own_work flag.
    if not work_origin and form.get("own_work") == "1":
        work_origin = "own"
        authorship = authorship or "self"

    if not name:
        return jsonify({"error": tr("Site name is required.")}), 400
    if len(commons_category) > 255:
        return jsonify({
            "error": tr("Commons category must be 255 characters or fewer.")
        }), 400
    if work_origin not in ("own", "other"):
        return jsonify({"error": tr("Please choose who created this work.")}), 400
    if work_origin == "own":
        if authorship not in ("self", "contains_others", "ai"):
            return jsonify({"error": tr("Please say whether this work is entirely your own.")}), 400
        if authorship == "ai":
            return jsonify({
                "error": tr("AI-generated works are not accepted on Wikimedia Commons.")
            }), 400
    else:
        if not source_author:
            return jsonify({"error": tr("Enter the author or creator of this work.")}), 400
        if not source_url:
            return jsonify({"error": tr("Enter the source link for this work.")}), 400

    if license_choice == "other":
        license_name = config.normalize_custom_license(license_other)
        if not license_name:
            return jsonify({
                "error": tr("Enter a valid Commons license template, e.g. {{cc-by-sa-3.0}}.")
            }), 400
        license_wikitext = license_name
    else:
        license_name = license_choice
        license_wikitext = None
        resolved_license = config.resolve_license(license_name, None)
        if not resolved_license:
            # Also accept a custom template passed directly as the license value.
            custom = config.normalize_custom_license(license_choice)
            resolved_license = config.resolve_license(custom, custom) if custom else None
            if not resolved_license:
                return jsonify({"error": tr("Please choose a supported free license.")}), 400
            license_name = custom
            license_wikitext = custom

    if qid and not qid_confirmed:
        return jsonify({"error": tr("Please confirm the selected Wikidata item.")}), 400
    if not qid and not new_item_confirmed:
        return jsonify({"error": tr("Please confirm whether a new Wikidata item may be created.")}), 400
    if not latitude or not longitude:
        return jsonify({"error": tr("Coordinates are required.")}), 400

    try:
        statements = wm_wikidata.normalize_statements(form.get("statements", ""))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        lat, lon = float(latitude), float(longitude)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError
    except ValueError:
        return jsonify({"error": tr("Please provide valid latitude and longitude.")}), 400

    if not photo_files:
        return jsonify({"error": tr("Please upload a photo.")}), 400
    if len(photo_files) > 10:
        return jsonify({"error": tr("Please choose up to 10 photos at a time.")}), 400

    user_id = db.upsert_user(username)
    saved_paths = []
    prepared = []
    seen_sha1 = set()

    def cleanup_saved():
        for path in saved_paths:
            try:
                os.remove(path)
            except OSError:
                pass

    for photo in photo_files:
        original = secure_filename(photo.filename)
        ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
        if ext not in ALLOWED:
            cleanup_saved()
            return jsonify({"error": tr("Photos must be JPG, JPEG, PNG or WEBP.")}), 400
        try:
            image_sha1 = wm_commons.sha1_stream(photo.stream)
        except Exception:
            cleanup_saved()
            return jsonify({"error": tr("Could not read one of the selected photos.")}), 400
        if image_sha1 in seen_sha1:
            cleanup_saved()
            return jsonify({
                "error": tr("The same photo was selected more than once ({filename}).", filename=photo.filename),
                "duplicate": True,
            }), 409
        duplicate = db.find_submission_by_image_sha1(image_sha1)
        if duplicate:
            cleanup_saved()
            if duplicate.get("username") != username:
                message = tr("One of these photos has already been submitted.")
            elif (
                duplicate.get("matched_commons_file")
                or duplicate.get("commons_file")
                or duplicate.get("combined_status") == "PUBLISHED"
            ):
                message = tr("One of these photos has already been published, so it cannot be saved again.")
            else:
                message = tr("One of these photos has already been saved. Cancel the existing contribution before saving it again.")
            return jsonify({"error": message, "duplicate": True}), 409

        filename = f"{uuid.uuid4().hex}.{ext}"
        local_path = os.path.join(config.UPLOAD_FOLDER, filename)
        photo.stream.seek(0)
        photo.save(local_path)
        saved_paths.append(local_path)

        width = height = None
        try:
            with Image.open(local_path) as img:
                width, height = img.size
        except Exception:
            pass

        prepared.append({
            "id": db.new_id(),
            "photo": filename,
            "image_sha1": image_sha1,
            "image_width": width,
            "image_height": height,
            "commons_status": "PENDING",
            "local_path": local_path,
        })
        seen_sha1.add(image_sha1)

    first = prepared[0]
    submission = {
        "id": db.new_id(),
        "client_id": client_id or None,
        "user_id": user_id,
        "username": username,
        "campaign": campaign_name,
        "campaign_id": campaign_id,
        "site_name": name,
        "site_type": site_type,
        "site_type_qid": site_type_qid or None,
        "description": description,
        "commons_category": commons_category or None,
        "latitude": lat,
        "longitude": lon,
        "photo": first["photo"],
        "image_sha1": first["image_sha1"],
        "license": license_name,
        "license_wikitext": license_wikitext,
        "work_origin": work_origin,
        "authorship": authorship or None,
        "source_author": source_author or None,
        "source_url": source_url or None,
        "source": source_url if work_origin == "other" else "Own work",
        "author": source_author if work_origin == "other" else username,
        "image_width": first["image_width"],
        "image_height": first["image_height"],
        "qid": qid,
        "statements": json.dumps(statements),
        "qid_confirmed": qid_confirmed,
        "new_item_confirmed": new_item_confirmed,
        "commons_file": None,
        "commons_status": "PENDING",
        "wikidata_status": "PENDING",
        "combined_status": "SAVED",
    }
    photo_rows = [
        {k: v for k, v in item.items() if k != "local_path"}
        for item in prepared
    ]
    try:
        db.create_submission(submission, photos=photo_rows)
    except sqlite3.IntegrityError:
        cleanup_saved()
        # Two sync attempts can race with the same client identifier. The
        # unique index lets only one create the contribution; return it to the
        # owner instead of reporting a duplicate upload error.
        if client_id:
            existing = db.find_submission_by_client_id(client_id)
            if existing and existing.get("username") == username:
                existing["statements"] = _parse_stored_statements(
                    existing.get("statements")
                )
                return jsonify({
                    "ok": True,
                    "existing": True,
                    "deduplicated": True,
                    "submission": existing,
                })
        return jsonify({
            "error": tr("One of these photos has already been saved."),
            "duplicate": True,
        }), 409

    submission["photos"] = photo_rows
    submission["statements"] = statements
    return jsonify({"ok": True, "submission": submission})


@app.get("/api/submissions/lookup")
@requires_auth
def lookup_submission():
    """Return a contributor's own submission for an offline queue client id."""
    client_id = request.args.get("client_id", "").strip()
    if not client_id:
        return jsonify({"error": tr("Missing client identifier.")}), 400
    submission = db.find_submission_by_client_id(client_id)
    if not submission or submission.get("username") != current_identity().get("username"):
        return jsonify({"error": tr("Submission not found.")}), 404
    submission["statements"] = _parse_stored_statements(
        submission.get("statements")
    )
    return jsonify({"ok": True, "submission": submission})


@app.get("/api/submissions/<sid>")
@requires_auth
def get_submission(sid):
    """Return the latest server state for one of the contributor's records."""
    submission = db.get_submission(sid)
    if not submission:
        return jsonify({"error": tr("Submission not found.")}), 404
    if submission.get("username") != current_identity().get("username"):
        return jsonify({
            "error": tr("You can only view your own contributions.")
        }), 403
    submission["statements"] = _parse_stored_statements(
        submission.get("statements")
    )
    return jsonify({"ok": True, "submission": submission})


@app.delete("/api/submissions/<sid>")
@requires_auth
def cancel_submission(sid):
    """Remove a saved contribution that has not been published yet."""
    submission = db.get_submission(sid)
    if not submission:
        return jsonify({"error": tr("Submission not found.")}), 404

    if submission["username"] != current_identity().get("username"):
        return jsonify({"error": tr("You can only cancel your own contributions.")}), 403

    photos = submission.get("photos") or db.list_submission_photos(sid)
    if (
        submission.get("commons_file")
        or submission.get("combined_status") in ("PUBLISHED", "PARTIAL_COMMONS")
        or any(p.get("commons_file") for p in photos)
    ):
        return jsonify({
            "error": tr("This contribution has already been published and cannot be cancelled.")
        }), 400

    db.delete_submission(sid)

    filenames = {
        os.path.basename(p.get("photo") or "")
        for p in photos
        if p.get("photo")
    }
    if submission.get("photo"):
        filenames.add(os.path.basename(submission["photo"]))
    for photo in filenames:
        try:
            os.remove(os.path.join(config.UPLOAD_FOLDER, photo))
        except OSError:
            pass

    return jsonify({"ok": True})


_publish_locks = {}
_publish_locks_guard = threading.Lock()


@app.post("/api/submissions/<sid>/publish")
@requires_auth
def publish_submission(sid):
    """Serialise publish attempts for a submission within this worker."""
    with _publish_locks_guard:
        lock = _publish_locks.setdefault(sid, threading.Lock())
    if not lock.acquire(blocking=False):
        return jsonify({
            "error": tr("This contribution is already being published.")
        }), 409
    try:
        return _publish_submission_impl(sid)
    finally:
        lock.release()


def _publish_submission_impl(sid):
    """Upload to Commons and update/create the Wikidata item."""
    submission = db.get_submission(sid)
    if not submission:
        return jsonify({"error": tr("Submission not found.")}), 404

    # Only the contributor can publish
    if submission["username"] != current_identity().get("username"):
        return jsonify({"error": tr("You can only publish your own contributions.")}), 403

    # A retried sync must not upload photos or create Wikidata items twice.
    if submission.get("combined_status") == "PUBLISHED":
        response = {
            "ok": True,
            "already_published": True,
            "commons_file": submission.get("commons_file"),
            "qid": submission.get("qid"),
            "submission": submission,
        }
        if submission.get("publish_error"):
            response["warning"] = submission["publish_error"]
        return jsonify(response)

    if submission.get("authorship") == "ai":
        return jsonify({
            "error": tr("AI-generated works are not accepted on Wikimedia Commons.")
        }), 400
    resolved_license = config.resolve_license(
        submission.get("license"), submission.get("license_wikitext")
    )
    if not resolved_license:
        return jsonify({"error": tr("This submission needs a valid free-license confirmation.")}), 400
    work_origin = submission.get("work_origin") or "own"
    if work_origin == "other" and not (
        submission.get("source_author") and submission.get("source_url")
    ):
        return jsonify({
            "error": tr("This submission is missing the author or source link.")
        }), 400
    # The app stores the QID after creating a new item. Treat that QID as
    # confirmed so a retry can repair metadata instead of being blocked.
    qid_confirmed = (
        submission.get("qid_confirmed")
        or submission.get("new_item_confirmed")
        or submission.get("wikidata_status") in ("CREATED", "UPDATED")
    )
    if submission.get("qid") and not qid_confirmed:
        return jsonify({"error": tr("The Wikidata item must be confirmed before publishing.")}), 400
    if not submission.get("qid") and not submission.get("new_item_confirmed"):
        return jsonify({"error": tr("Creating a new Wikidata item must be confirmed first.")}), 400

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
            "note": tr(
                "Live Wikimedia writes are disabled (LIVE_WM_WRITES=0). Everything was prepared locally; nothing was published."
            ),
            "submission": db.get_submission(sid),
        })

    access_token = current_identity().get("access_token")
    if not access_token:
        return jsonify({"error": tr("Not authenticated.")}), 401

    grants = (current_identity() or {}).get("grants")
    missing = missing_wikimedia_grants(grants) if grants else []
    if missing:
        return jsonify({
            "error": tr(
                "Your Wikimedia authorization is missing: {missing}. Update the OAuth consumer grants and sign in again before publishing.",
                missing=", ".join(missing),
            )
        }), 403

    session_auth = wm_oauth.authenticated_session(access_token)

    selected_campaign = (
        db.get_campaign(submission.get("campaign_id"))
        if submission.get("campaign_id")
        else None
    )
    photos = submission.get("photos") or db.list_submission_photos(sid)
    if not photos:
        photos = [{
            "id": None,
            "photo": submission["photo"],
            "image_sha1": submission.get("image_sha1"),
            "commons_file": submission.get("commons_file"),
            "commons_status": submission.get("commons_status"),
        }]

    # 1) Reuse an existing file or upload each photo exactly once.
    for photo in photos:
        if photo.get("commons_file"):
            continue
        local_path = os.path.join(
            config.UPLOAD_FOLDER,
            os.path.basename(photo.get("photo") or submission["photo"]),
        )
        try:
            image_sha1 = photo.get("image_sha1") or wm_commons.sha1_file(local_path)
            duplicate = wm_commons.find_duplicate(session_auth, image_sha1)
            if duplicate:
                commons_file = duplicate
                photo_status = "DUPLICATE_REUSED"
            else:
                ext = photo["photo"].rsplit(".", 1)[-1].lower()
                suffix = image_sha1[:8] if len(photos) > 1 else None
                filename_kwargs = {"suffix": suffix}
                description_kwargs = {}
                if selected_campaign:
                    filename_kwargs["campaign"] = selected_campaign["name"]
                    description_kwargs["campaign"] = selected_campaign["name"]
                    description_kwargs["commons_category"] = (
                        selected_campaign.get("commons_category") or ""
                    )
                submission_category = wm_commons.normalize_category_name(
                    submission.get("commons_category")
                )
                if submission_category:
                    description_kwargs["extra_categories"] = [submission_category]
                filename = wm_commons.build_commons_filename(
                    submission["site_name"], ext, **filename_kwargs
                )
                description = wm_commons.build_description_text(
                    submission["site_name"],
                    submission["description"],
                    (submission["latitude"], submission["longitude"]),
                    submission["username"],
                    submission["license"],
                    license_wikitext=resolved_license,
                    work_origin=work_origin,
                    source_author=submission.get("source_author"),
                    source_url=submission.get("source_url"),
                    **description_kwargs,
                )
                commons_file = wm_commons.upload(
                    session_auth, local_path, filename, description
                )
                photo_status = "UPLOADED"
            photo["commons_file"] = commons_file
            photo["commons_status"] = photo_status
            if photo.get("id"):
                db.update_photo(
                    photo["id"],
                    image_sha1=image_sha1,
                    commons_file=commons_file,
                    commons_status=photo_status,
                    publish_error=None,
                )
        except Exception as exc:
            if photo.get("id"):
                db.update_photo(
                    photo["id"], commons_status="FAILED", publish_error=str(exc)
                )
            db.update_submission(
                sid,
                combined_status="FAILED",
                publish_error=tr(
                    "Commons publishing failed for {photo}: {error}",
                    photo=photo.get("photo"),
                    error=exc,
                ),
            )
            return jsonify({
                "error": tr(
                    "Commons publishing failed for {photo}: {error}",
                    photo=photo.get("photo", tr("a photo")),
                    error=exc,
                )
            }), 502

    primary = photos[0]
    commons_file = primary.get("commons_file")

    # Commons is done; record that even if the Wikidata call is slow or the
    # worker is interrupted, a retry will resume at Wikidata instead of
    # uploading the images twice.
    db.update_submission(
        sid,
        commons_file=commons_file,
        commons_status=primary.get("commons_status") or "UPLOADED",
        wikidata_status="PENDING",
        combined_status="PARTIAL_COMMONS",
        publish_error=None,
    )

    # 2) Wikidata create/update
    try:
        statements = wm_wikidata.normalize_statements(
            _parse_stored_statements(submission.get("statements"))
        )
    except ValueError as exc:
        db.update_submission(
            sid,
            commons_file=commons_file,
            wikidata_status="FAILED",
            combined_status="PARTIAL_COMMONS",
            publish_error=str(exc),
        )
        return jsonify({
            "error": tr("Commons succeeded, but a Wikidata statement is invalid: {error}", error=exc),
            "commons_file": commons_file,
        }), 400
    try:
        qid, created = wm_wikidata.create_item(
            access_token=access_token,
            site_name=submission["site_name"],
            description=submission["description"],
            lat=submission["latitude"],
            lon=submission["longitude"],
            commons_file=commons_file,
            qid=submission["qid"],
            instance_of_qid=submission.get("site_type_qid"),
            statements=statements,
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
            "error": tr("Commons succeeded, but Wikidata publishing failed: {error}", error=exc),
            "commons_file": commons_file,
        }), 502
    # Persist the Wikidata result immediately so a retry after a later failure
    # resumes against this QID instead of creating a duplicate item.
    db.update_submission(
        sid,
        qid=qid,
        qid_confirmed=1,
        wikidata_status="CREATED" if created else "UPDATED",
        combined_status="PUBLISHED",
        publish_error=None,
    )
    metadata_warning = None
    for photo in photos:
        try:
            wm_commons.update_file_metadata(
                session_auth,
                photo.get("commons_file") or commons_file,
                qid,
                (submission["latitude"], submission["longitude"]),
            )
        except Exception as exc:
            metadata_warning = str(exc)

    if metadata_warning:
        db.update_submission(sid, publish_error=metadata_warning)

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

"""Upload contributor-created photos to Wikimedia Commons.

Uses the MediaWiki action API `upload` action with OAuth-authenticated
requests.  A meaningful filename, description, author/source, license and
campaign category are applied.
"""
import hashlib
import json
import re
from urllib.parse import quote

import requests

import config

DEFAULT_UPLOAD_COMMENT = "Uploaded using WikiPin"


def sha1_file(photo_path):
    digest = hashlib.sha1()
    with open(photo_path, "rb") as photo:
        for chunk in iter(lambda: photo.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha1_stream(stream):
    """Return the SHA-1 of an uploaded file stream without persisting it."""
    digest = hashlib.sha1()
    stream.seek(0)
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    stream.seek(0)
    return digest.hexdigest()


def public_session():
    """Return an unauthenticated session with the required Wikimedia UA."""
    session = requests.Session()
    session.headers.update({"User-Agent": config.USER_AGENT})
    return session


def normalize_category_name(value):
    """Return a Commons category name without the Category: prefix."""
    text = (value or "").strip()
    text = re.sub(r"(?i)^category\s*:\s*", "", text)
    return text.strip()


def search_categories(query, limit=8, session=None):
    """Search Wikimedia Commons categories for typeahead suggestions."""
    cleaned_query = normalize_category_name(query)
    if not cleaned_query:
        return []
    active_session = session or public_session()
    try:
        limit = max(1, min(int(limit), 20))
    except (TypeError, ValueError):
        limit = 8
    response = active_session.get(
        config.COMMONS_API,
        params={
            "action": "query",
            "list": "search",
            "srsearch": cleaned_query,
            "srnamespace": "14",
            "srlimit": str(limit),
            "format": "json",
        },
        timeout=30,
    )
    response.raise_for_status()
    rows = response.json().get("query", {}).get("search", [])
    categories = []
    seen = set()
    for row in rows:
        name = normalize_category_name(row.get("title"))
        key = name.lower()
        if name and key not in seen:
            seen.add(key)
            categories.append(name)
    return categories


def find_duplicates(session, image_sha1, limit=5):
    """Return Commons files with this exact SHA-1 content hash.

    This mirrors Commons' UploadWizard duplicate check, which asks the
    MediaWiki API for files indexed under the same SHA-1.
    """
    response = session.get(
        config.COMMONS_API,
        params={
            "action": "query",
            "list": "allimages",
            "aisha1": image_sha1,
            "aiprop": "url|timestamp|user|size|mime",
            "ailimit": str(limit),
            "format": "json",
        },
        timeout=30,
    )
    response.raise_for_status()
    rows = response.json().get("query", {}).get("allimages", [])
    matches = []
    for row in rows:
        name = row.get("name")
        if not name:
            continue
        matches.append({
            "name": name,
            "title": "File:" + name.replace("_", " "),
            "url": row.get("url"),
            "page_url": (
                "https://commons.wikimedia.org/wiki/File:"
                + quote(name.replace(" ", "_"))
            ),
            "user": row.get("user"),
            "timestamp": row.get("timestamp"),
            "size": row.get("size"),
            "mime": row.get("mime"),
        })
    return matches


def find_duplicate(session, image_sha1):
    """Return an existing Commons filename for an exact SHA-1 match."""
    matches = find_duplicates(session, image_sha1, limit=1)
    return matches[0]["name"] if matches else None


def _sanitize_name(value, limit=180):
    """Match MediaWiki title normalization so uploads avoid badfilename."""
    cleaned = "".join(c if (c.isalnum() or c in " -_") else " " for c in value)
    cleaned = re.sub(r"[\s_]+", "_", cleaned).strip("_")
    cleaned = cleaned.encode("utf-8")[:limit].decode("utf-8", "ignore").strip("_")
    if cleaned and cleaned[0].isalpha():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned


def build_commons_filename(site_name, extension, suffix=None, campaign=None):
    safe = _sanitize_name(site_name) or "Tourist_site"
    campaign_name = config.CAMPAIGN if campaign is None else campaign
    if campaign_name:
        campaign = _sanitize_name(campaign_name, limit=40)
        if campaign:
            safe = f"{safe}_-_{campaign}"
    if suffix:
        cleaned_suffix = _sanitize_name(str(suffix), limit=24)
        if cleaned_suffix:
            safe = f"{safe}_{cleaned_suffix}"
    return f"{safe}.{extension.lower()}"


def build_description_text(
    site_name,
    description,
    coordinates,
    username,
    license_name,
    license_wikitext=None,
    work_origin="own",
    source_author=None,
    source_url=None,
    campaign=None,
    commons_category=None,
    extra_categories=None,
):
    # {{Location dec}} takes decimal latitude and longitude only. Extra
    # positional arguments are parsed as attributes/Wikidata/bare flags and
    # produce "coordinates are missing or not numeric" on the file page.
    location = f"{coordinates[0]}|{coordinates[1]}"
    license_text = (
        license_wikitext
        or config.ALLOWED_LICENSES.get(license_name)
        or license_name
    )
    if work_origin == "other":
        source_line = f"|source={source_url or ''}"
        author_line = f"|author={source_author or ''}"
    else:
        source_line = "|source={{own}}"
        author_line = f"|author=[[User:{username}|{username}]]"
    lines = [
        "=={{int:filedesc}}==",
        "{{Information",
        f"|description={{{{en|1={site_name}. {description}}}}}",
        "|date={{subst:CURRENTTIMESTAMP}}",
        source_line,
        author_line,
        "|permission=",
        "|other versions=",
        "}}",
        "",
        f"{{{{Location dec|{location}}}}}",
        "",
        "=={{int:license-header}}==",
        license_text,
        "",
    ]
    campaign_name = config.CAMPAIGN if campaign is None else campaign
    category_name = (
        config.COMMONS_CAMPAIGN_CATEGORY
        if commons_category is None
        else commons_category
    )
    categories = []
    seen_categories = set()
    for raw_name in [category_name, campaign_name, *(extra_categories or [])]:
        cleaned = normalize_category_name(raw_name)
        key = cleaned.lower()
        if cleaned and key not in seen_categories:
            seen_categories.add(key)
            categories.append(cleaned)
    for category in categories:
        lines.append(f"[[Category:{category}]]")
    lines.append("")
    return "\n".join(lines)


def _csrf_token(session):
    token_response = session.get(
        config.COMMONS_API,
        params={"action": "query", "meta": "tokens", "type": "csrf", "format": "json"},
        timeout=30,
    )
    token_response.raise_for_status()
    token = token_response.json().get("query", {}).get("tokens", {}).get("csrftoken")
    if not token:
        raise RuntimeError("Commons did not provide an upload token")
    return token


def _post_upload(
    session, token, photo_path, filename, description, comment, filekey=None
):
    data = {
        "action": "upload",
        "format": "json",
        "token": token,
        "filename": filename,
        # `comment` is the short file-history summary. Never put the
        # description wikitext here; that belongs in `text`.
        "comment": comment,
        "text": description,
    }
    if filekey:
        # Complete an upload MediaWiki already stashed (for example after a warning).
        data["filekey"] = filekey
        response = session.post(config.COMMONS_API, data=data, timeout=60)
    else:
        with open(photo_path, "rb") as photo:
            files = {"file": (filename, photo)}
            response = session.post(
                config.COMMONS_API, data=data, files=files, timeout=60
            )
    response.raise_for_status()
    return response.json()


def upload(session, photo_path, filename, description, comment=None):
    """Upload a file to Commons. Returns the final page title on success.

    `description` is the full file-page wikitext (stored via `text`), while
    `comment` is the short upload-log summary shown in file history.
    """
    comment = comment or DEFAULT_UPLOAD_COMMENT
    token = _csrf_token(session)
    payload = _post_upload(
        session, token, photo_path, filename, description, comment
    )
    if "error" in payload:
        raise RuntimeError(f"Commons upload failed: {payload['error']}")

    result = payload.get("upload", {})
    warnings = result.get("warnings") or {}
    corrected = warnings.get("badfilename")

    # MediaWiki may normalize the title (e.g. collapse repeated underscores)
    # and stash the file. Retry with the normalized filename to finish it.
    if result.get("result") == "Warning" and corrected and result.get("filekey"):
        if isinstance(corrected, list):
            corrected = corrected[0]
        payload = _post_upload(
            session,
            token,
            photo_path,
            corrected,
            description,
            comment,
            filekey=result["filekey"],
        )
        if "error" in payload:
            raise RuntimeError(f"Commons upload failed: {payload['error']}")
        result = payload.get("upload", {})
        warnings = result.get("warnings") or {}

    if warnings:
        raise RuntimeError(f"Commons upload requires review: {warnings}")
    if result.get("result") != "Success":
        raise RuntimeError(f"Commons upload did not succeed: {payload}")
    return result.get("filename") or corrected or filename


def _get_json(session, params):
    response = session.get(
        config.COMMONS_API, params={**params, "format": "json"}, timeout=30
    )
    response.raise_for_status()
    return response.json()


def _post_json(session, data):
    response = session.post(
        config.COMMONS_API, data={**data, "format": "json"}, timeout=60
    )
    response.raise_for_status()
    return response.json()


def _has_item_claim(claims, qid):
    for claim in claims:
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
        if isinstance(value, dict) and value.get("id") == qid:
            return True
    return False


def _has_coordinate_claim(claims, coordinates):
    latitude, longitude = float(coordinates[0]), float(coordinates[1])
    for claim in claims:
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
        if not isinstance(value, dict):
            continue
        try:
            if (
                abs(float(value.get("latitude")) - latitude) < 0.000001
                and abs(float(value.get("longitude")) - longitude) < 0.000001
            ):
                return True
        except (TypeError, ValueError):
            continue
    return False


def _item_claim(prop, qid):
    return {
        "mainsnak": {
            "snaktype": "value",
            "property": prop,
            "datavalue": {
                "value": {
                    "entity-type": "item",
                    "numeric-id": int(qid.lstrip("Qq")),
                    "id": qid,
                },
                "type": "wikibase-entityid",
            },
        },
        "type": "statement",
        "rank": "normal",
    }


def _coordinate_claim(prop, coordinates):
    return {
        "mainsnak": {
            "snaktype": "value",
            "property": prop,
            "datavalue": {
                "value": {
                    "latitude": float(coordinates[0]),
                    "longitude": float(coordinates[1]),
                    "altitude": None,
                    "precision": 0.0001,
                    "globe": "http://www.wikidata.org/entity/Q2",
                },
                "type": "globecoordinate",
            },
        },
        "type": "statement",
        "rank": "normal",
    }


def _fix_location_template(session, title, coordinates, token):
    payload = _get_json(
        session,
        {
            "action": "query",
            "prop": "revisions",
            "rvprop": "content|ids",
            "rvslots": "main",
            "titles": title,
            "formatversion": "2",
        },
    )
    pages = payload.get("query", {}).get("pages", [])
    page = pages[0] if pages else {}
    if page.get("missing"):
        raise RuntimeError(f"Commons file page not found: {title}")
    revision = (page.get("revisions") or [{}])[0]
    text = (revision.get("slots", {}).get("main", {}) or {}).get("content")
    if text is None:
        return

    location = f"{{{{Location dec|{coordinates[0]}|{coordinates[1]}}}}}"
    new_text, count = re.subn(
        r"\{\{\s*Location(?:\s+dec)?\s*\|[^{}]*\}\}",
        location,
        text,
        count=1,
        flags=re.IGNORECASE,
    )
    if count == 0:
        marker = "=={{int:license-header}}=="
        if marker in text:
            new_text = text.replace(marker, f"{location}\n\n{marker}", 1)
        else:
            new_text = f"{text.rstrip()}\n\n{location}\n"
    if new_text == text:
        return

    result = _post_json(
        session,
        {
            "action": "edit",
            "title": title,
            "text": new_text,
            "summary": "Fix camera location coordinates",
            "baserevid": revision.get("revid"),
            "token": token,
            "nocreate": "1",
        },
    )
    if "error" in result:
        raise RuntimeError(f"Commons file page edit failed: {result['error']}")


def _add_structured_data(session, title, qid, coordinates, token):
    payload = _get_json(
        session,
        {
            "action": "wbgetentities",
            "sites": "commonswiki",
            "titles": title,
            "props": "claims",
        },
    )
    entities = payload.get("entities", {})
    entity_id = next(iter(entities), None)
    if not entity_id:
        raise RuntimeError("Commons did not return a structured-data entity.")

    entity = entities[entity_id]
    # MediaInfo serialises statements under "statements"; older responses used
    # "claims". Accept both so a retry never adds duplicate statements.
    claims = entity.get("claims") or entity.get("statements") or {}
    new_claims = []
    if qid and not _has_item_claim(claims.get("P180", []), qid):
        new_claims.append(_item_claim("P180", qid))
    # P1259 is the SDC counterpart of the {{Location}} camera-location
    # template used in the file wikitext.
    if not _has_coordinate_claim(claims.get("P1259", []), coordinates):
        new_claims.append(_coordinate_claim("P1259", coordinates))
    if not new_claims:
        return

    result = _post_json(
        session,
        {
            "action": "wbeditentity",
            "id": entity_id,
            "data": json.dumps({"claims": new_claims}, separators=(",", ":")),
            "summary": "Add structured data from WikiPin",
            "token": token,
        },
    )
    if "error" in result:
        raise RuntimeError(f"Commons structured-data edit failed: {result['error']}")


def _purge_file_page(session, title, token):
    result = _post_json(
        session, {"action": "purge", "titles": title, "token": token}
    )
    if "error" in result:
        raise RuntimeError(f"Commons purge failed: {result['error']}")


def update_file_metadata(session, commons_file, qid, coordinates):
    """Repair the camera-location template and add structured data.

    Existing uploads may still contain the old malformed Location template, so
    this is safe to call on every publish attempt.
    """
    title = f"File:{commons_file.removeprefix('File:').strip()}"
    token = _csrf_token(session)
    _fix_location_template(session, title, coordinates, token)
    _add_structured_data(session, title, qid, coordinates, token)
    # Refresh the rendered page so tracking categories and the SDC display
    # reflect the edits immediately.
    _purge_file_page(session, title, token)

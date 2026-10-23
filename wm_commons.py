"""Upload contributor-created photos to Wikimedia Commons.

Uses the MediaWiki action API `upload` action with OAuth-authenticated
requests.  A meaningful filename, description, author/source, license and
campaign category are applied.
"""
import hashlib
import re
import requests

import config


def _format_declination(latitude, longitude):
    lat_dir = "N" if latitude >= 0 else "S"
    lon_dir = "E" if longitude >= 0 else "W"
    return {
        "lat": f"{abs(latitude):.6f}",
        "lon": f"{abs(longitude):.6f}",
        "lat_dir": lat_dir,
        "lon_dir": lon_dir,
    }


def sha1_file(photo_path):
    digest = hashlib.sha1()
    with open(photo_path, "rb") as photo:
        for chunk in iter(lambda: photo.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_duplicate(session, image_sha1):
    """Return an existing Commons filename for an exact SHA-1 match."""
    response = session.get(
        config.COMMONS_API,
        params={
            "action": "query",
            "list": "allimages",
            "aisha1": image_sha1,
            "ailimit": "max",
            "format": "json",
        },
        timeout=30,
    )
    response.raise_for_status()
    rows = response.json().get("query", {}).get("allimages", [])
    return rows[0].get("name") if rows else None


def _sanitize_name(value, limit=180):
    """Match MediaWiki title normalization so uploads avoid badfilename."""
    cleaned = "".join(c if (c.isalnum() or c in " -_") else " " for c in value)
    cleaned = re.sub(r"[\s_]+", "_", cleaned).strip("_")
    cleaned = cleaned.encode("utf-8")[:limit].decode("utf-8", "ignore").strip("_")
    if cleaned and cleaned[0].isalpha():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned


def build_commons_filename(site_name, extension):
    safe = _sanitize_name(site_name) or "Tourist_site"
    if config.CAMPAIGN:
        campaign = _sanitize_name(config.CAMPAIGN, limit=40)
        if campaign:
            safe = f"{safe}_-_{campaign}"
    return f"{safe}.{extension.lower()}"


def build_description_text(site_name, description, coordinates, username, license_name):
    coords = _format_declination(coordinates[0], coordinates[1])
    location = "|".join(
        [
            str(coordinates[0]),
            str(coordinates[1]),
            coords["lat"],
            coords["lon"],
            coords["lat_dir"],
            coords["lon_dir"],
        ]
    )
    lines = [
        "=={{int:filedesc}}==",
        "{{Information",
        f"|description={{{{en|1={site_name}. {description}}}}}",
        "|date={{subst:CURRENTTIMESTAMP}}",
        "|source={{own}}",
        f"|author=[[User:{username}|{username}]]",
        "|permission=",
        "|other versions=",
        "}}",
        "",
        f"{{{{Location dec|{location}}}}}",
        "",
        "=={{int:license-header}}==",
        config.ALLOWED_LICENSES[license_name],
        "",
    ]
    if config.COMMONS_CAMPAIGN_CATEGORY:
        lines.append(f"[[Category:{config.COMMONS_CAMPAIGN_CATEGORY}]]")
    if config.CAMPAIGN:
        lines.append(f"[[Category:{config.CAMPAIGN}]]")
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


def _post_upload(session, token, photo_path, filename, description, filekey=None):
    data = {
        "action": "upload",
        "format": "json",
        "token": token,
        "filename": filename,
        "comment": description or "Uploading a tourist site photo.",
        "text": description or "",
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


def upload(session, photo_path, filename, description):
    """Upload a file to Commons. Returns the final page title on success."""
    token = _csrf_token(session)
    payload = _post_upload(session, token, photo_path, filename, description)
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

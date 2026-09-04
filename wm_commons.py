"""Upload photos to Wikimedia Commons with the authenticated user's session.

Uses the MediaWiki action API `upload` action with OAuth-authenticated
requests.  A meaningful filename, description, author/source, license and
campaign category are applied.
"""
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


def build_commons_filename(site_name, extension):
    safe = "".join(c if (c.isalnum() or c in " -_") else "_" for c in site_name).strip()
    safe = "_".join(safe.split())
    return f"{safe} - tourist site - {config.CAMPAIGN.replace(' ', '_')}.{extension}"


def build_description_text(site_name, description, coordinates, username):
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
        f"|description={{en|1={site_name}. {description}}}",
        "|date={{subst:CURRENTTIMESTAMP}}",
        f"|source={{own}}",
        f"|author=[[User:{username}|{username}]]",
        f"|permission={config.LICENSE_TEMPLATE}",
        "|other versions=",
        "}}",
        "",
        f"{{{{Location dec|{location}}}}}",
        "",
        f"[[Category:{config.COMMONS_CAMPAIGN_CATEGORY}]]",
        f"[[Category:{config.CAMPAIGN}]]",
        "",
    ]
    return "\n".join(lines)


def upload(session, photo_path, filename, description):
    """Upload a file to Commons. Returns the final page title on success."""
    with open(photo_path, "rb") as f:
        files = {"file": (filename, f)}
        data = {
            "action": "upload",
            "format": "json",
            "filename": filename,
            "comment": description or "Uploading a tourist site photo.",
            "text": description or "",
            "ignorewarnings": "1",
        }
        response = session.post(config.COMMONS_API, data=data, files=files, timeout=60)
    response.raise_for_status()
    payload = response.json()
    if "error" in payload:
        raise RuntimeError(f"Commons upload failed: {payload['error']}")
    if "warnings" in payload:
        # Warnings are tolerated for the prototype, but surfaced for review.
        raise RuntimeError(f"Commons upload returned warnings: {payload['warnings']}")
    result = payload.get("upload", {})
    if not result.get("result") == "Success":
        raise RuntimeError(f"Commons upload did not succeed: {payload}")
    return result.get("filename") or filename

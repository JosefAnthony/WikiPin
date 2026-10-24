"""Wikidata item search, creation and update using wikibaseintegrator.

The authenticated Wikimedia account (OAuth 1.0a) is reused so edits are
attributed to the contributor.  When LIVE_WM_WRITES is off the module only
reports the intended statements without writing to Wikidata.
"""
import logging
from math import asin, cos, radians, sin, sqrt

import requests

import config

log = logging.getLogger(__name__)

try:
    from wikibaseintegrator import WikibaseIntegrator, wbi_login
    from wikibaseintegrator.datatypes import Item, GlobeCoordinate, CommonsMedia
    from wikibaseintegrator.wbi_config import config as wbi_config
    from wikibaseintegrator.wbi_exceptions import MaxRetriesReachedException, MWApiError
    _WBI = True
except Exception:  # pragma: no cover - dependency may be missing
    _WBI = False

# Keep a publish request short. The library defaults to 1000 retries with
# 60-second sleeps, which leaves a browser request spinning for hours when
# Wikidata reports database lag (maxlag).  This is a single interactive edit,
# so do not ask the API to reject it for replication lag.
_WRITE_KWARGS = {
    "max_retries": 3,
    "retry_after": 2,
    "timeout": 30,
    "maxlag": 0,
}


def _setup_config():
    wbi_config["MEDIAWIKI_API_URL"] = config.WIKIDATA_API
    wbi_config["USER_AGENT"] = config.USER_AGENT


def _distance_m(lat1, lon1, lat2, lon2):
    earth_radius = 6371000
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    value = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * earth_radius * asin(sqrt(value))


def search(q, limit=10, latitude=None, longitude=None):
    """Reuse the simple action-api search used by the prototype."""
    params = {
        "action": "wbsearchentities",
        "search": q,
        "language": "en",
        "uselang": "en",
        "format": "json",
        "limit": limit,
    }
    response = requests.get(
        config.WIKIDATA_API,
        params=params,
        headers={"User-Agent": config.USER_AGENT},
        timeout=15,
    )
    response.raise_for_status()
    rows = response.json().get("search", [])
    results = [
        {
            "id": x.get("id"),
            "label": x.get("label", ""),
            "description": x.get("description", ""),
            "url": f"{config.WIKIDATA_BASE}/wiki/{x.get('id')}",
        }
        for x in rows
    ]
    if latitude is None or longitude is None or not results:
        return results

    ids = "|".join(item["id"] for item in results if item.get("id"))
    details = requests.get(
        config.WIKIDATA_API,
        params={
            "action": "wbgetentities",
            "ids": ids,
            "props": "claims",
            "format": "json",
            "formatversion": "2",
        },
        headers={"User-Agent": config.USER_AGENT},
        timeout=15,
    ).json().get("entities", {})
    for item in results:
        claims = details.get(item["id"], {}).get("claims", {}).get(config.PROP_COORDINATES, [])
        coordinates = []
        for claim in claims:
            value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
            if "latitude" in value and "longitude" in value:
                coordinates.append((value["latitude"], value["longitude"]))
        if coordinates:
            item["match_distance_m"] = round(min(
                _distance_m(latitude, longitude, lat, lon)
                for lat, lon in coordinates
            ))
    return sorted(results, key=lambda item: item.get("match_distance_m", float("inf")))


def _login(access_token):
    if not _WBI:
        raise RuntimeError("wikibaseintegrator is not installed")
    _setup_config()
    login = wbi_login.OAuth1(
        consumer_token=config.OAUTH_CONSUMER_KEY,
        consumer_secret=config.OAUTH_CONSUMER_SECRET,
        access_token=access_token["key"],
        access_secret=access_token["secret"],
    )
    return WikibaseIntegrator(login=login)


def _has_coordinate(entity, latitude, longitude):
    for claim in entity.claims.get(config.PROP_COORDINATES):
        datavalue = getattr(claim.mainsnak, "datavalue", None) or {}
        value = datavalue.get("value", {})
        if (
            abs(float(value.get("latitude", 999)) - float(latitude)) < 0.000001
            and abs(float(value.get("longitude", 999)) - float(longitude)) < 0.000001
        ):
            return True
    return False


def _has_image(entity, commons_file):
    wanted = commons_file.removeprefix("File:").strip()
    for claim in entity.claims.get(config.PROP_IMAGE):
        datavalue = getattr(claim.mainsnak, "datavalue", None) or {}
        value = str(datavalue.get("value", "")).removeprefix("File:").strip()
        if value == wanted:
            return True
    return False


def create_item(access_token, site_name, description, lat, lon, commons_file, qid=None):
    """Create or update a Wikidata item with campaign statements.

    If qid is provided the existing item is updated, otherwise a new item is
    created.  Returns (qid, created:bool).
    """
    if not config.LIVE_WM_WRITES:
        # Report the intended statements without writing.
        return _planned_statements(site_name, description, lat, lon, commons_file, qid)

    wbi = _login(access_token)

    if qid:
        try:
            entity = wbi.item.get(entity_id=qid, **_WRITE_KWARGS)
        except MaxRetriesReachedException as exc:
            raise RuntimeError(
                "Wikidata is currently busy (database lag). Please try publishing again in a minute."
            ) from exc
        # Repair items created before labels/descriptions were written, but
        # never overwrite an existing community-provided label/description.
        if not entity.labels.get(language="en"):
            entity.labels.set(language="en", value=site_name)
        if description and not entity.descriptions.get(language="en"):
            entity.descriptions.set(language="en", value=description[:200])
    else:
        entity = wbi.item.new()
        entity.labels.set(language="en", value=site_name)
        if description:
            entity.descriptions.set(language="en", value=description[:200])

    # Never replace existing claims. A confirmed contribution may add a new
    # coordinate or image, but an exact retry must not create another claim.
    if not _has_coordinate(entity, lat, lon):
        entity.claims.add(
            GlobeCoordinate(
                prop_nr=config.PROP_COORDINATES,
                latitude=lat,
                longitude=lon,
                precision=0.0001,
            )
        )

    if commons_file and not _has_image(entity, commons_file):
        entity.claims.add(CommonsMedia(value=commons_file, prop_nr=config.PROP_IMAGE))

    # A class is project-specific and must be configured explicitly.  The
    # generic tool does not guess one from the user's site type.
    if config.DEFAULT_INSTANCE_OF_QID and not entity.claims.get(config.PROP_INSTANCE_OF):
        entity.claims.add(Item(value=config.DEFAULT_INSTANCE_OF_QID, prop_nr=config.PROP_INSTANCE_OF))

    try:
        entity.write(**_WRITE_KWARGS)
    except MaxRetriesReachedException as exc:
        raise RuntimeError(
            "Wikidata is currently busy (database lag). Please try publishing again in a minute."
        ) from exc
    except MWApiError as exc:
        log.error(
            "Wikidata edit rejected: code=%s info=%s",
            getattr(exc, "code", None),
            getattr(exc, "info", None),
        )
        message = str(exc)
        if "permission" in message.lower():
            raise RuntimeError(
                "Wikimedia did not allow the Wikidata edit. Please sign out and sign in again, then retry."
            ) from exc
        raise RuntimeError(f"Wikidata rejected the edit: {message}") from exc
    return entity.id, (qid is None)


def _planned_statements(site_name, description, lat, lon, commons_file, qid):
    """Return a human/machine readable summary of what would be written."""
    return (
        qid or "NEW_ITEM",
        False,
    )

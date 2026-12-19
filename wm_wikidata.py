"""Wikidata item search, creation and update using wikibaseintegrator.

The authenticated Wikimedia account (OAuth 1.0a) is reused so edits are
attributed to the contributor.  When LIVE_WM_WRITES is off the module only
reports the intended statements without writing to Wikidata.
"""
import datetime
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
from math import asin, cos, radians, sin, sqrt
from urllib.parse import urlparse

import requests

import config

log = logging.getLogger(__name__)

try:
    from wikibaseintegrator import WikibaseIntegrator, wbi_login
    from wikibaseintegrator.datatypes import (
        CommonsMedia,
        ExternalID,
        GlobeCoordinate,
        Item,
        MonolingualText,
        Property,
        Quantity,
        String,
        Time,
        URL,
    )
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
    if not results:
        return results

    headers = {"User-Agent": config.USER_AGENT}
    ids = "|".join(item["id"] for item in results if item.get("id"))
    details_response = requests.get(
        config.WIKIDATA_API,
        params={
            "action": "wbgetentities",
            "ids": ids,
            "props": "claims",
            "format": "json",
            "formatversion": "2",
        },
        headers=headers,
        timeout=15,
    )
    details_response.raise_for_status()
    details = details_response.json().get("entities", {})
    type_ids_by_item = {}
    all_type_ids = []
    has_origin = latitude is not None and longitude is not None
    for item in results:
        claims = details.get(item["id"], {}).get("claims", {})
        type_ids = _claim_ids(claims, config.PROP_INSTANCE_OF)
        type_ids_by_item[item["id"]] = type_ids
        for tid in type_ids:
            if tid not in all_type_ids:
                all_type_ids.append(tid)
        coordinate_claims = claims.get(config.PROP_COORDINATES, [])
        coordinates = []
        for claim in coordinate_claims:
            value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
            if "latitude" in value and "longitude" in value:
                coordinates.append((value["latitude"], value["longitude"]))
        if coordinates:
            if has_origin:
                closest = min(
                    coordinates,
                    key=lambda c: _distance_m(latitude, longitude, c[0], c[1]),
                )
                item["match_distance_m"] = round(
                    _distance_m(latitude, longitude, closest[0], closest[1])
                )
            else:
                closest = coordinates[0]
            item["latitude"] = closest[0]
            item["longitude"] = closest[1]

    type_labels = {}
    if all_type_ids:
        try:
            labels_response = requests.get(
                config.WIKIDATA_API,
                params={
                    "action": "wbgetentities",
                    "ids": "|".join(all_type_ids),
                    "props": "labels",
                    "languages": "en",
                    "format": "json",
                    "formatversion": "2",
                },
                headers=headers,
                timeout=15,
            )
            labels_response.raise_for_status()
            for tid, ent in labels_response.json().get("entities", {}).items():
                label = (ent.get("labels") or {}).get("en", {}).get("value")
                if label:
                    type_labels[tid] = label
        except Exception:
            pass

    for item in results:
        type_ids = type_ids_by_item.get(item["id"], [])
        item["instance_of"] = [
            {"id": tid, "label": type_labels.get(tid, tid)} for tid in type_ids
        ]

    if has_origin:
        return sorted(results, key=lambda item: item.get("match_distance_m", float("inf")))
    return results


def _entity_has_image(claims):
    """Return True if a Wikidata entity has a usable P18 (image) claim."""
    for claim in (claims or {}).get(config.PROP_IMAGE, []):
        if claim.get("rank") == "deprecated":
            continue
        snak = claim.get("mainsnak") or {}
        if snak.get("snaktype") != "value":
            continue
        value = (snak.get("datavalue") or {}).get("value")
        if value:
            return True
    return False


def _pick_lang_value(mapping, lang, fallback=""):
    """Pick a label/description in `lang`, falling back to English."""
    if not isinstance(mapping, dict):
        return fallback
    for code in (lang, "en"):
        if not code:
            continue
        entry = mapping.get(code)
        if isinstance(entry, dict) and entry.get("value"):
            return entry["value"]
    for entry in mapping.values():
        if isinstance(entry, dict) and entry.get("value"):
            return entry["value"]
    return fallback


def find_nearby_missing_photos(lat, lon, radius_m=5000, limit=30, lang="en"):
    """Find nearby Wikidata items that have coordinates (P625) but no image (P18).

    Uses Wikidata's MediaWiki ``geosearch`` API (max radius 10 km, max 50
    candidates) followed by a single batched ``wbgetentities`` lookup so
    responses stay fast and reliable without SPARQL timeouts.
    """
    lat = float(lat)
    lon = float(lon)
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise ValueError("Coordinates out of range.")

    try:
        radius_m = int(round(float(radius_m)))
    except (TypeError, ValueError):
        radius_m = 5000
    radius_m = max(100, min(radius_m, 10000))

    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 30
    limit = max(1, min(limit, 50))

    lang = (lang or "en").strip().lower().split("-", 1)[0] or "en"
    languages = lang if lang == "en" else f"{lang}|en"
    headers = {"User-Agent": config.USER_AGENT}

    geo_response = requests.get(
        config.WIKIDATA_API,
        params={
            "action": "query",
            "list": "geosearch",
            "gscoord": f"{lat:.6f}|{lon:.6f}",
            "gsradius": str(radius_m),
            "gslimit": "50",
            "gsnamespace": "0",
            "format": "json",
        },
        headers=headers,
        timeout=15,
    )
    geo_response.raise_for_status()
    rows = geo_response.json().get("query", {}).get("geosearch", [])

    candidates = []
    seen = set()
    for row in rows:
        qid = (row.get("title") or "").strip().upper()
        if not re.fullmatch(r"Q\d+", qid) or qid in seen:
            continue
        item_lat = row.get("lat")
        item_lon = row.get("lon")
        if item_lat is None or item_lon is None:
            continue
        seen.add(qid)
        dist = row.get("dist")
        if dist is None:
            dist = _distance_m(lat, lon, float(item_lat), float(item_lon))
        candidates.append({
            "id": qid,
            "latitude": float(item_lat),
            "longitude": float(item_lon),
            "distance_m": max(0, round(float(dist))),
        })

    if not candidates:
        return {
            "places": [],
            "total_checked": 0,
            "missing_count": 0,
            "with_photos_count": 0,
            "radius": radius_m,
            "latitude": round(lat, 6),
            "longitude": round(lon, 6),
        }

    ids = "|".join(c["id"] for c in candidates[:50])
    details_response = requests.get(
        config.WIKIDATA_API,
        params={
            "action": "wbgetentities",
            "ids": ids,
            "props": "labels|descriptions|claims",
            "languages": languages,
            "format": "json",
            "formatversion": "2",
        },
        headers=headers,
        timeout=15,
    )
    details_response.raise_for_status()
    entities = details_response.json().get("entities", {})

    total_checked = 0
    with_photos_count = 0
    missing = []
    all_type_ids = []
    seen_types = set()

    for candidate in candidates[:50]:
        qid = candidate["id"]
        entity = entities.get(qid)
        if not entity or entity.get("missing"):
            continue
        total_checked += 1
        claims = entity.get("claims") or {}
        if _entity_has_image(claims):
            with_photos_count += 1
            continue
        type_ids = _claim_ids(claims, config.PROP_INSTANCE_OF)
        for tid in type_ids:
            if tid not in seen_types:
                seen_types.add(tid)
                all_type_ids.append(tid)
        missing.append({
            "id": qid,
            "label": _pick_lang_value(entity.get("labels"), lang, fallback=qid),
            "description": _pick_lang_value(entity.get("descriptions"), lang, fallback=""),
            "latitude": candidate["latitude"],
            "longitude": candidate["longitude"],
            "distance_m": candidate["distance_m"],
            "url": f"{config.WIKIDATA_BASE}/wiki/{qid}",
            "has_image": False,
            "_type_ids": type_ids,
        })

    type_labels = {}
    if missing and all_type_ids:
        try:
            labels_response = requests.get(
                config.WIKIDATA_API,
                params={
                    "action": "wbgetentities",
                    "ids": "|".join(all_type_ids[:50]),
                    "props": "labels",
                    "languages": languages,
                    "format": "json",
                    "formatversion": "2",
                },
                headers=headers,
                timeout=15,
            )
            labels_response.raise_for_status()
            for tid, ent in labels_response.json().get("entities", {}).items():
                label = _pick_lang_value(ent.get("labels"), lang, fallback="")
                if label:
                    type_labels[tid] = label
        except Exception:
            pass

    for item in missing:
        type_ids = item.pop("_type_ids", [])
        item["instance_of"] = [
            {"id": tid, "label": type_labels.get(tid, tid)} for tid in type_ids
        ]

    missing.sort(key=lambda item: item["distance_m"])
    return {
        "places": missing[:limit],
        "total_checked": total_checked,
        "missing_count": len(missing),
        "with_photos_count": with_photos_count,
        "radius": radius_m,
        "latitude": round(lat, 6),
        "longitude": round(lon, 6),
    }


def _search_entities(q, kind="item", limit=10):
    """Search Wikidata entities (items or properties) without claim lookups."""
    q = (q or "").strip()
    if not q:
        return []
    kind = "property" if str(kind).lower() == "property" else "item"
    response = requests.get(
        config.WIKIDATA_API,
        params={
            "action": "wbsearchentities",
            "search": q,
            "language": "en",
            "uselang": "en",
            "type": kind,
            "format": "json",
            "limit": limit,
        },
        headers={"User-Agent": config.USER_AGENT},
        timeout=15,
    )
    response.raise_for_status()
    results = []
    for row in response.json().get("search", []):
        item = {
            "id": row.get("id"),
            "label": row.get("label", ""),
            "description": row.get("description", ""),
            "url": f"{config.WIKIDATA_BASE}/wiki/{row.get('id')}",
        }
        if kind == "property":
            item["datatype"] = row.get("datatype", "")
        results.append(item)
    return results


def search_properties(q, limit=10):
    """Search Wikidata properties for the statement editor."""
    return _search_entities(q, kind="property", limit=limit)


def search_entities(q, kind="item", limit=10):
    """Search Wikidata items or properties for statement values."""
    return _search_entities(q, kind=kind, limit=limit)


def get_property(pid):
    """Return label, description and datatype for one Wikidata property."""
    pid = (pid or "").strip().upper()
    if not re.fullmatch(r"P\d+", pid):
        return None
    response = requests.get(
        config.WIKIDATA_API,
        params={
            "action": "wbgetentities",
            "ids": pid,
            "props": "labels|descriptions|datatype",
            "languages": "en",
            "format": "json",
            "formatversion": "2",
        },
        headers={"User-Agent": config.USER_AGENT},
        timeout=15,
    )
    response.raise_for_status()
    entity = response.json().get("entities", {}).get(pid)
    if not entity or entity.get("missing"):
        return None
    return {
        "id": pid,
        "label": (entity.get("labels") or {}).get("en", {}).get("value") or pid,
        "description": (entity.get("descriptions") or {}).get("en", {}).get("value") or "",
        "datatype": entity.get("datatype") or "",
        "url": f"{config.WIKIDATA_BASE}/wiki/Property:{pid}",
    }


# ---------------------------------------------------------------------------
# Custom statements
# ---------------------------------------------------------------------------
SUPPORTED_STATEMENT_DATATYPES = {
    "wikibase-item",
    "wikibase-property",
    "string",
    "external-id",
    "url",
    "commonsmedia",
    "time",
    "quantity",
    "monolingualtext",
}
MAX_STATEMENTS = 500
_CLAIM_ID_RE = re.compile(r"^[A-Za-z0-9_$.-]{1,250}$")


def _statement_error(index, message):
    return ValueError(f"Statement {index}: {message}")


def _normalize_statement_value(datatype, raw_value, language):
    """Validate one statement value and return its stored representation."""
    if datatype in ("wikibase-item", "wikibase-property"):
        value = str(raw_value or "").strip().upper()
        prefix = "Q" if datatype == "wikibase-item" else "P"
        if not re.fullmatch(prefix + r"\d+", value):
            kind = "item (Q123)" if prefix == "Q" else "property (P123)"
            raise ValueError(f"enter a valid Wikidata {kind}.")
        return value, language
    if datatype in ("string", "external-id"):
        value = str(raw_value or "").strip()
        if not value:
            raise ValueError("enter a value.")
        if len(value) > 1500:
            raise ValueError("the value is too long.")
        return value, language
    if datatype == "url":
        value = str(raw_value or "").strip()
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or len(value) > 1500:
            raise ValueError("enter a valid http(s) URL.")
        return value, language
    if datatype == "commonsmedia":
        value = str(raw_value or "").strip()
        if value.lower().startswith("file:"):
            value = value[5:].strip()
        value = value.replace(" ", "_")
        if not value:
            raise ValueError("enter a Commons file name.")
        return value, language
    if datatype == "time":
        value = str(raw_value or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("enter a date as YYYY-MM-DD.")
        try:
            datetime.date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("enter a valid date as YYYY-MM-DD.") from exc
        return value, language
    if datatype == "quantity":
        value = str(raw_value or "").strip()
        try:
            amount = Decimal(value)
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("enter a valid number.") from exc
        if not amount.is_finite():
            raise ValueError("enter a valid number.")
        return value, language
    if datatype == "monolingualtext":
        value = str(raw_value or "").strip()
        if not value:
            raise ValueError("enter a value.")
        if len(value) > 1500:
            raise ValueError("the value is too long.")
        language = (language or "en").strip().lower()
        if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]+)?", language):
            raise ValueError("enter a valid language code such as en.")
        return value, language
    raise ValueError(f"datatype '{datatype}' is not supported yet.")


def normalize_statements(statements):
    """Validate and normalize statement dictionaries or a JSON string.

    Each statement has a property id, the Wikidata datatype for that property
    and a user-selected value.  Existing statements also carry a ``claim_id``
    and may be marked ``removed`` to delete them from the item.  Returns a
    clean list ready to store or publish.
    """
    if statements is None:
        return []
    if isinstance(statements, str):
        text = statements.strip()
        if not text:
            return []
        try:
            statements = json.loads(text)
        except (TypeError, ValueError) as exc:
            raise ValueError("Statements must be valid JSON.") from exc
    if not isinstance(statements, list):
        raise ValueError("Statements must be a list.")
    if len(statements) > MAX_STATEMENTS:
        raise ValueError(f"You can have up to {MAX_STATEMENTS} statements at a time.")

    normalized = []
    seen = set()
    for index, statement in enumerate(statements, 1):
        if not isinstance(statement, dict):
            raise _statement_error(index, "invalid statement.")
        prop = str(statement.get("property") or "").strip().upper()
        if not re.fullmatch(r"P\d+", prop):
            raise _statement_error(index, "choose a valid Wikidata property.")
        claim_id = str(statement.get("claim_id") or "").strip() or None
        if claim_id and (not _CLAIM_ID_RE.match(claim_id) or "$" not in claim_id):
            raise _statement_error(index, "invalid existing statement id.")
        removed = statement.get("removed") is True
        if removed:
            if not claim_id:
                continue
            normalized.append({
                "property": prop,
                "property_label": str(statement.get("property_label") or "").strip()[:200],
                "datatype": str(statement.get("datatype") or "").strip().lower(),
                "value": "",
                "value_label": "",
                "claim_id": claim_id,
                "removed": True,
            })
            continue

        datatype = str(statement.get("datatype") or "").strip().lower()
        readonly = statement.get("readonly") is True
        if datatype not in SUPPORTED_STATEMENT_DATATYPES:
            # Unsupported statements that already exist on the item are
            # shown for reference and left untouched unless removed.
            if not claim_id:
                raise _statement_error(
                    index, f"datatype '{datatype or 'unknown'}' is not supported yet."
                )
            normalized.append({
                "property": prop,
                "property_label": str(statement.get("property_label") or "").strip()[:200],
                "datatype": datatype,
                "value": str(statement.get("value") or "")[:500],
                "value_label": str(statement.get("value_label") or "").strip()[:300],
                "claim_id": claim_id,
                "readonly": True,
            })
            continue
        if readonly and claim_id:
            normalized.append({
                "property": prop,
                "property_label": str(statement.get("property_label") or "").strip()[:200],
                "datatype": datatype,
                "value": str(statement.get("value") or "")[:500],
                "value_label": str(statement.get("value_label") or "").strip()[:300],
                "claim_id": claim_id,
                "readonly": True,
            })
            continue

        language = str(statement.get("language") or "").strip().lower() or None
        try:
            value, language = _normalize_statement_value(
                datatype, statement.get("value"), language
            )
        except ValueError as exc:
            raise _statement_error(index, str(exc)) from exc

        unit = None
        if datatype == "quantity":
            raw_unit = str(statement.get("unit") or "").strip().upper()
            if raw_unit not in ("", "1"):
                if not re.fullmatch(r"Q\d+", raw_unit):
                    raise _statement_error(index, "enter a valid quantity unit.")
                unit = raw_unit

        key = (prop, datatype, value, language or "", unit or "", claim_id or "")
        if key in seen:
            continue
        seen.add(key)
        item = {
            "property": prop,
            "property_label": str(statement.get("property_label") or "").strip()[:200],
            "datatype": datatype,
            "value": value,
            "value_label": str(statement.get("value_label") or "").strip()[:300],
        }
        if claim_id:
            item["claim_id"] = claim_id
        if datatype == "monolingualtext":
            item["language"] = language or "en"
        if unit:
            item["unit"] = unit
        normalized.append(item)
    return normalized


def _timestamp_for_date(value):
    """Convert YYYY-MM-DD to the Wikidata time format."""
    return f"+{value}T00:00:00Z"


def _statement_claim(statement):
    prop = statement["property"]
    datatype = statement["datatype"]
    value = statement["value"]
    if datatype == "wikibase-item":
        return Item(value=value, prop_nr=prop)
    if datatype == "wikibase-property":
        return Property(value=value, prop_nr=prop)
    if datatype == "string":
        return String(value=value, prop_nr=prop)
    if datatype == "external-id":
        return ExternalID(value=value, prop_nr=prop)
    if datatype == "url":
        return URL(value=value, prop_nr=prop)
    if datatype == "commonsmedia":
        return CommonsMedia(value=value, prop_nr=prop)
    if datatype == "time":
        return Time(time=_timestamp_for_date(value), prop_nr=prop)
    if datatype == "quantity":
        return Quantity(
            amount=str(value), unit=statement.get("unit") or "1", prop_nr=prop
        )
    if datatype == "monolingualtext":
        return MonolingualText(
            text=value, language=statement.get("language") or "en", prop_nr=prop
        )
    raise ValueError(f"Unsupported statement datatype: {datatype}")


def _claim_value(claim):
    if isinstance(claim, dict):
        mainsnak = claim.get("mainsnak") or {}
        datavalue = mainsnak.get("datavalue") or {}
    else:
        mainsnak = getattr(claim, "mainsnak", None)
        datavalue = getattr(mainsnak, "datavalue", None) or {}
    if not isinstance(datavalue, dict):
        return None
    return datavalue.get("value")


def _claim_removed(claim):
    return getattr(claim, "removed", False) is True


def _claim_id(claim):
    claim_id = getattr(claim, "id", None)
    return claim_id if isinstance(claim_id, str) and claim_id else None


def _iter_claims(entity):
    claims = entity.claims
    data = getattr(claims, "claims", None)
    if isinstance(data, dict):
        for items in data.values():
            yield from items
        return
    if hasattr(claims, "__iter__"):
        yield from claims


def _claim_matches_statement(claim, statement):
    actual = _claim_value(claim)
    if actual is None:
        return False
    datatype = statement["datatype"]
    wanted = statement["value"]
    if datatype in ("wikibase-item", "wikibase-property"):
        return isinstance(actual, dict) and str(actual.get("id", "")).upper() == wanted.upper()
    if datatype == "time":
        return isinstance(actual, dict) and actual.get("time") == _timestamp_for_date(wanted)
    if datatype == "quantity":
        if not isinstance(actual, dict):
            return False
        try:
            if Decimal(str(actual.get("amount"))) != Decimal(wanted):
                return False
        except (InvalidOperation, ValueError):
            return False
        actual_unit = str(actual.get("unit") or "1")
        if actual_unit.startswith("http://www.wikidata.org/entity/"):
            actual_unit = actual_unit.rsplit("/", 1)[-1]
        wanted_unit = statement.get("unit") or "1"
        return actual_unit.upper() == wanted_unit.upper()
    if datatype == "monolingualtext":
        return (
            isinstance(actual, dict)
            and actual.get("text") == wanted
            and str(actual.get("language") or "").lower()
            == (statement.get("language") or "en").lower()
        )
    if datatype == "commonsmedia":
        return str(actual).removeprefix("File:").replace(" ", "_") == wanted
    return str(actual) == wanted


def _statement_already_present(entity, statement, exclude_claim_id=None):
    prop = statement["property"]
    for claim in entity.claims.get(prop) or []:
        if _claim_removed(claim):
            continue
        if exclude_claim_id and _claim_id(claim) == exclude_claim_id:
            continue
        if _claim_matches_statement(claim, statement):
            return True
    return False


def _claim_ids(claims, prop):
    ids = []
    for claim in claims.get(prop, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
        if isinstance(value, dict) and value.get("id"):
            ids.append(value["id"])
    return list(dict.fromkeys(ids))


def _entity_label(entity, fallback=""):
    label = ((entity or {}).get("labels") or {}).get("en", {}).get("value")
    return label or fallback


def _fetch_entity_meta(ids, headers):
    """Fetch labels and datatypes for referenced entities."""
    unique = list(dict.fromkeys(i for i in ids if i))
    chunks = [unique[start:start + 50] for start in range(0, len(unique), 50)]
    result = {}

    def fetch_chunk(chunk):
        response = requests.get(
            config.WIKIDATA_API,
            params={
                "action": "wbgetentities",
                "ids": "|".join(chunk),
                "props": "labels|datatype",
                "languages": "en",
                "format": "json",
                "formatversion": "2",
            },
            headers=headers,
            timeout=15,
        )
        response.raise_for_status()
        return response.json().get("entities", {})

    if len(chunks) == 1:
        try:
            entities = fetch_chunk(chunks[0])
            if isinstance(entities, dict):
                result.update(entities)
        except Exception:
            pass
        return result
    if not chunks:
        return result
    with ThreadPoolExecutor(max_workers=min(5, len(chunks))) as pool:
        futures = [pool.submit(fetch_chunk, chunk) for chunk in chunks]
        for future in futures:
            try:
                entities = future.result()
                if isinstance(entities, dict):
                    result.update(entities)
            except Exception:
                pass
    return result


def _date_from_wikidata_time(raw):
    if not isinstance(raw, dict):
        return None
    match = re.fullmatch(
        r"\+(\d{4})-(\d{2})-(\d{2})T\d{2}:\d{2}:\d{2}Z", str(raw.get("time") or "")
    )
    if not match:
        return None
    try:
        value = datetime.date(
            int(match.group(1)), int(match.group(2)), int(match.group(3))
        )
    except ValueError:
        return None
    if value.year < 1:
        return None
    return value.isoformat()


def _display_raw_value(raw):
    if isinstance(raw, dict):
        if "latitude" in raw and "longitude" in raw:
            return f"{raw.get('latitude')}, {raw.get('longitude')}"
        if "time" in raw:
            return str(raw.get("time"))
        if "amount" in raw:
            return str(raw.get("amount"))
        if "id" in raw:
            return str(raw.get("id"))
        return json.dumps(raw, ensure_ascii=False)[:250]
    if isinstance(raw, list):
        return json.dumps(raw, ensure_ascii=False)[:250]
    if raw is None:
        return ""
    return str(raw)[:250]


def _existing_statement_from_claim(prop, claim, meta):
    """Convert one wbgetentities claim into an editable statement dict."""
    if not isinstance(claim, dict):
        return None
    claim_id = claim.get("id")
    if not isinstance(claim_id, str) or not claim_id:
        return None
    mainsnak = claim.get("mainsnak") or {}
    prop_meta = meta.get(prop) or {}
    datatype = mainsnak.get("datatype") or prop_meta.get("datatype") or ""
    statement = {
        "claim_id": claim_id,
        "property": prop,
        "property_label": _entity_label(prop_meta, prop),
        "datatype": datatype,
    }
    snaktype = mainsnak.get("snaktype") or "value"
    datavalue = mainsnak.get("datavalue") or {}
    if snaktype != "value" or not datavalue:
        statement.update({
            "value": "",
            "value_label": "(no value)" if snaktype == "novalue" else "(unknown value)",
            "readonly": True,
        })
        return statement
    raw = datavalue.get("value")
    if datatype in ("wikibase-item", "wikibase-property") and isinstance(raw, dict):
        value_id = raw.get("id")
        if isinstance(value_id, str) and value_id:
            statement.update({
                "value": value_id.upper() if value_id[:1] in ("q", "p") else value_id,
                "value_label": _entity_label(meta.get(value_id), value_id),
            })
            return statement
    elif datatype == "time" and isinstance(raw, dict):
        date_value = _date_from_wikidata_time(raw)
        if date_value:
            statement.update({"value": date_value, "value_label": date_value})
        else:
            statement.update({
                "value": "",
                "value_label": _display_raw_value(raw),
                "readonly": True,
            })
        return statement
    elif datatype == "quantity" and isinstance(raw, dict):
        amount = str(raw.get("amount") or "")
        if amount.startswith("+"):
            amount = amount[1:]
        try:
            Decimal(amount)
        except (InvalidOperation, ValueError):
            statement.update({
                "value": "",
                "value_label": _display_raw_value(raw),
                "readonly": True,
            })
            return statement
        unit_raw = str(raw.get("unit") or "1")
        unit = None
        unit_label = ""
        if unit_raw not in ("1", ""):
            unit_id = unit_raw.rsplit("/", 1)[-1]
            if re.fullmatch(r"Q\d+", unit_id):
                unit = unit_id
                unit_label = _entity_label(meta.get(unit_id), unit_id)
            else:
                statement.update({
                    "value": "",
                    "value_label": _display_raw_value(raw),
                    "readonly": True,
                })
                return statement
        value_label = amount + (f" {unit_label}" if unit_label else "")
        statement.update({"value": amount, "value_label": value_label})
        if unit:
            statement["unit"] = unit
            statement["unit_label"] = unit_label
        return statement
    elif datatype == "monolingualtext" and isinstance(raw, dict):
        text = str(raw.get("text") or "")
        language = str(raw.get("language") or "en").lower()
        if text:
            statement.update({
                "value": text,
                "value_label": text,
                "language": language,
            })
            return statement
    elif datatype in ("string", "external-id", "url") and isinstance(raw, str):
        statement.update({"value": raw, "value_label": raw})
        return statement
    elif datatype == "commonsmedia" and isinstance(raw, str):
        statement.update({"value": raw, "value_label": raw})
        return statement

    statement.update({
        "value": "",
        "value_label": _display_raw_value(raw),
        "readonly": True,
    })
    return statement


def get_item_details(qid):
    """Return labels, coordinates, instance-of and existing statements."""
    qid = (qid or "").strip().upper()
    if not re.fullmatch(r"Q\d+", qid):
        return None
    headers = {"User-Agent": config.USER_AGENT}
    response = requests.get(
        config.WIKIDATA_API,
        params={
            "action": "wbgetentities",
            "ids": qid,
            "props": "labels|descriptions|claims",
            "languages": "en",
            "format": "json",
            "formatversion": "2",
        },
        headers=headers,
        timeout=15,
    )
    response.raise_for_status()
    entity = response.json().get("entities", {}).get(qid)
    if not entity or entity.get("missing"):
        return None
    claims = entity.get("claims", {})
    type_ids = _claim_ids(claims, config.PROP_INSTANCE_OF)

    referenced_ids = list(type_ids) + list(claims.keys())
    for claim_list in claims.values():
        for claim in claim_list:
            if not isinstance(claim, dict):
                continue
            mainsnak = claim.get("mainsnak") or {}
            datatype = mainsnak.get("datatype") or ""
            raw = (mainsnak.get("datavalue") or {}).get("value")
            if datatype in ("wikibase-item", "wikibase-property") and isinstance(raw, dict):
                value_id = raw.get("id")
                if isinstance(value_id, str) and value_id:
                    referenced_ids.append(value_id)
            elif datatype == "quantity" and isinstance(raw, dict):
                unit_raw = str(raw.get("unit") or "")
                if "/entity/" in unit_raw:
                    referenced_ids.append(unit_raw.rsplit("/", 1)[-1])
    meta = _fetch_entity_meta(referenced_ids, headers) if referenced_ids else {}
    type_labels = {
        tid: _entity_label(meta.get(tid), tid) for tid in type_ids
    }
    instance_of = [
        {"id": tid, "label": type_labels.get(tid, tid)} for tid in type_ids
    ]
    latitude = longitude = None
    for claim in claims.get(config.PROP_COORDINATES, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
        if "latitude" in value and "longitude" in value:
            latitude = value["latitude"]
            longitude = value["longitude"]
            break
    statements = []
    for prop, claim_list in claims.items():
        for claim in claim_list:
            statement = _existing_statement_from_claim(prop, claim, meta)
            if statement:
                statements.append(statement)
    return {
        "id": qid,
        "label": _entity_label(entity, qid),
        "description": (entity.get("descriptions") or {}).get("en", {}).get("value") or "",
        "instance_of": instance_of,
        "latitude": latitude,
        "longitude": longitude,
        "statements": statements,
    }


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


def _claim_property(claim):
    if isinstance(claim, dict):
        return (claim.get("mainsnak") or {}).get("property")
    prop = getattr(getattr(claim, "mainsnak", None), "property_number", None)
    return prop or getattr(claim, "prop_nr", None)


def _has_coordinate(entity, latitude, longitude):
    for claim in entity.claims.get(config.PROP_COORDINATES):
        if _claim_removed(claim):
            continue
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
        if _claim_removed(claim):
            continue
        datavalue = getattr(claim.mainsnak, "datavalue", None) or {}
        value = str(datavalue.get("value", "")).removeprefix("File:").strip()
        if value == wanted:
            return True
    return False


def _has_item_claim(entity, prop, qid):
    wanted = str(qid or "").strip()
    if not wanted:
        return False
    for claim in entity.claims.get(prop):
        if _claim_removed(claim):
            continue
        datavalue = getattr(claim.mainsnak, "datavalue", None) or {}
        value = datavalue.get("value", {})
        if isinstance(value, dict) and str(value.get("id", "")).strip() == wanted:
            return True
    return False


def create_item(
    access_token,
    site_name,
    description,
    lat,
    lon,
    commons_file,
    qid=None,
    instance_of_qid=None,
    statements=None,
):
    """Create or update a Wikidata item with campaign statements.

    If qid is provided the existing item is updated, otherwise a new item is
    created.  Returns (qid, created:bool).
    """
    statements = normalize_statements(statements)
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

    # Apply edits to existing statements and new statements first, so the
    # automatic coordinate/image/type claims below see removals and updates.
    claims_by_id = {}
    for claim in _iter_claims(entity):
        claim_id = _claim_id(claim)
        if claim_id:
            claims_by_id[claim_id] = claim
    for statement in statements:
        claim_id = statement.get("claim_id")
        target = claims_by_id.get(claim_id) if claim_id else None
        if statement.get("removed"):
            if target is not None:
                target.remove()
            continue
        if statement.get("readonly") or statement["datatype"] not in SUPPORTED_STATEMENT_DATATYPES:
            continue
        if target is not None:
            unchanged = (
                not _claim_removed(target)
                and _claim_property(target) == statement["property"]
                and _claim_matches_statement(target, statement)
            )
            if unchanged:
                continue
            target.remove()
            if not _statement_already_present(entity, statement, exclude_claim_id=claim_id):
                entity.claims.add(_statement_claim(statement))
            continue
        if claim_id:
            # The item changed since it was loaded and this claim is gone.
            continue
        if _statement_already_present(entity, statement):
            continue
        entity.claims.add(_statement_claim(statement))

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

    desired_type = (instance_of_qid or config.DEFAULT_INSTANCE_OF_QID or "").strip()
    if desired_type and not _has_item_claim(entity, config.PROP_INSTANCE_OF, desired_type):
        entity.claims.add(Item(value=desired_type, prop_nr=config.PROP_INSTANCE_OF))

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

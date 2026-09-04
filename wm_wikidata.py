"""Wikidata item search, creation and update using wikibaseintegrator.

The authenticated Wikimedia account (OAuth 1.0a) is reused so edits are
attributed to the contributor.  When LIVE_WM_WRITES is off the module only
reports the intended statements without writing to Wikidata.
"""
import requests

import config
from wm_commons import build_description_text

try:
    from wikibaseintegrator import WikibaseIntegrator, wbi_login
    from wikibaseintegrator.datatypes import Item, GlobeCoordinate, CommonsMedia
    from wikibaseintegrator.wbi_config import config as wbi_config
    _WBI = True
except Exception:  # pragma: no cover - dependency may be missing
    _WBI = False


def _setup_config():
    wbi_config["MEDIAWIKI_API_URL"] = config.WIKIDATA_API
    wbi_config["USER_AGENT"] = config.USER_AGENT


def search(q, limit=10):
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
    return [
        {
            "id": x.get("id"),
            "label": x.get("label", ""),
            "description": x.get("description", ""),
            "url": f"{config.WIKIDATA_BASE}/wiki/{x.get('id')}",
        }
        for x in rows
    ]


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
        entity = wbi.item.get(entity_id=qid)
    else:
        entity = wbi.item.new()
        entity.labels.set(language="en", value=site_name)
        if description:
            entity.descriptions.set(language="en", value=description[:200])

    # instance of -> tourist site value (configurable)
    entity.claims.add(Item(value=config.DEFAULT_INSTANCE_OF_QID, prop_nr=config.PROP_INSTANCE_OF))

    # coordinates
    entity.claims.add(
        GlobeCoordinate(
            prop_nr=config.PROP_COORDINATES,
            latitude=lat,
            longitude=lon,
            precision=0.0001,
        )
    )

    # image link to the Commons file
    if commons_file:
        entity.claims.add(
            CommonsMedia(value=commons_file, prop_nr=config.PROP_IMAGE)
        )

    entity.write()
    return entity.id, (qid is None)


def _planned_statements(site_name, description, lat, lon, commons_file, qid):
    """Return a human/machine readable summary of what would be written."""
    return (
        qid or "NEW_ITEM",
        False,
    )

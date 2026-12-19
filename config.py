import os
import re

BASE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Minimal .env loader
#
# Reads a local, git-ignored `.env` file (key=value lines) into the process
# environment BEFORE the config values below are resolved.  This keeps real
# secrets (OAuth tokens, secrets) out of version control.  Real environment
# variables always take precedence over the file.
# ---------------------------------------------------------------------------
def _load_dotenv(path):
    if not os.path.exists(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except OSError:
        pass


_load_dotenv(os.path.join(BASE, ".env"))


def _env_flag(name, default="0"):
    """Read a 0/1 env var, tolerating stray whitespace.

    `toolforge envvars create` stores stdin verbatim, so a piped "1\n" ends up
    with a trailing newline.  Without strip() the tool would silently treat
    live writes as disabled even though the envvar looks set.
    """
    return os.environ.get(name, default).strip() == "1"


# ---------------------------------------------------------------------------
# Flask / local storage
# ---------------------------------------------------------------------------
SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me-in-production")
UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", os.path.join(BASE, "uploads"))
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(BASE, "data"))
DB_PATH = os.path.join(DATA_DIR, "tourism.sqlite3")

# Runtime profile (see note below)
RUN_PROFILE = os.environ.get("RUN_PROFILE", "develop")

# Force debug on/off (defaults off for production/toolforge)
DEBUG = _env_flag("FLASK_DEBUG")

# Hosts allowed to serve this app (defends against Host-header attacks).
# Toolforge does not set the Host header to the public name, so in the
# "toolforge" profile we allow the internal host too.
TRUSTED_HOSTS = [
    h.strip()
    for h in os.environ.get(
        "TRUSTED_HOSTS",
        "127.0.0.1,localhost,tourism-mapper.toolforge.org",
    ).split(",")
    if h.strip()
]

# ---------------------------------------------------------------------------
# Optional project metadata (the core tool does not require a campaign)
# ---------------------------------------------------------------------------
CAMPAIGN = os.environ.get("CAMPAIGN", "")
# Comma-separated Wikimedia usernames allowed to manage campaigns from the UI.
# Development sign-ins are also treated as administrators when DEV_AUTH is on.
ADMIN_USERS = [
    name.strip()
    for name in os.environ.get("ADMIN_USERS", "").split(",")
    if name.strip()
]

# ---------------------------------------------------------------------------
# Wikimedia OAuth configuration
#
# To go live, register a consumer application at
#   https://meta.wikimedia.org/wiki/Special:OAuthConsumerRegistration/propose
# and put the returned consumer token + secret in a local `.env` file
# (copy `.env.example` to `.env` and fill it in).  Do NOT commit real
# credentials: `.env` is git-ignored.
#
# For a web app select OAuth version "1.0".  The callback URL should point at
# /login/callback of this app.
#
# The consumer needs these grants for both Commons and Wikidata:
#   - Create, edit, and move pages (createeditmovepage)
#   - Edit existing pages (editpage) -- required for labels/descriptions
#   - Upload new files (uploadfile) or Upload, replace, and move files
#     (uploadeditmovefile)
# ---------------------------------------------------------------------------
OAUTH_CONSUMER_KEY = os.environ.get("OAUTH_CONSUMER_KEY", "REPLACE_WITH_CONSUMER_TOKEN")
OAUTH_CONSUMER_SECRET = os.environ.get("OAUTH_CONSUMER_SECRET", "REPLACE_WITH_CONSUMER_SECRET")

# Base URL of the app as seen by the browser (used to build the OAuth callback)
# On Toolforge override this with the tool's public URL, e.g.
#   https://tourism-mapper.toolforge.org
APP_BASE_URL = os.environ.get("APP_BASE_URL", "http://127.0.0.1:5000")

# Detected at import time via config.load(); set in Toolforge profile below.
IS_TOOLFORGE = False

# ---------------------------------------------------------------------------
# Wikimedia endpoints
# ---------------------------------------------------------------------------
WIKIMEDIA_INDEX = "https://www.wikidata.org/w/index.php"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
WIKIDATA_BASE = "https://www.wikidata.org"

USER_AGENT = (
    "WikiPin/1.0 "
    "(Wikimedia Commons and Wikidata place contribution tool; contact@example.org)"
)

# ---------------------------------------------------------------------------
# Wikidata properties used by the contribution assistant.
# ---------------------------------------------------------------------------
PROP_INSTANCE_OF = "P31"
PROP_COORDINATES = "P625"
PROP_IMAGE = "P18"
PROP_LOCATED_IN = "P131"

# No Wikidata class is assumed by the generic tool.  A deployment may provide
# a verified value for a specific project, but an empty value is safest.
DEFAULT_INSTANCE_OF_QID = os.environ.get("DEFAULT_INSTANCE_OF_QID", "").strip()

# Form "Type" choices mapped to Wikidata P31 (instance of) items.
SITE_TYPES = [
    {"key": "place", "label": "Place", "qid": "Q618123"},
    {"key": "building", "label": "Building", "qid": "Q41176"},
    {"key": "historical site", "label": "Historical site", "qid": "Q1081138"},
    {"key": "cultural site", "label": "Cultural site", "qid": "Q210272"},
    {"key": "museum", "label": "Museum", "qid": "Q33506"},
    {"key": "monument", "label": "Monument", "qid": "Q4989906"},
    {"key": "natural feature", "label": "Natural feature", "qid": "Q271669"},
    {"key": "tourist attraction", "label": "Tourist attraction", "qid": "Q570116"},
    {"key": "other", "label": "Other", "qid": ""},
]


def site_type_qid(value):
    """Resolve a site type key, label or QID to its Wikidata P31 QID."""
    text = (value or "").strip().lower()
    if not text:
        return None
    for item in SITE_TYPES:
        if text in (item["key"].lower(), item["label"].lower(), item["qid"].lower()):
            return item["qid"] or None
    return None

# Optional Commons category supplied by a project organizer.
COMMONS_CAMPAIGN_CATEGORY = os.environ.get("COMMONS_CAMPAIGN_CATEGORY", "").strip()

# The first release accepts contributor-created photos only.  The license is
# still explicitly confirmed by the contributor in the submission form.
ALLOWED_LICENSES = {
    "CC BY-SA 4.0": "{{cc-by-sa-4.0}}",
    "CC BY 4.0": "{{cc-by-4.0}}",
    "CC0 1.0": "{{cc-zero}}",
}
# UploadWizard-style release-rights choices shown in the form.
LICENSE_OPTIONS = [
    {
        "key": "CC0 1.0",
        "label": "Creative Commons CC0 Waiver (CC0)",
        "help": "release all rights, anyone is free to use this work in any way",
    },
    {
        "key": "CC BY 4.0",
        "label": "Creative Commons Attribution 4.0 (CC BY 4.0)",
        "help": "requires the person using this media to give appropriate credit",
    },
    {
        "key": "CC BY-SA 4.0",
        "label": "Creative Commons Attribution ShareAlike 4.0 (CC BY-SA 4.0)",
        "help": (
            "requires the person using this media to give appropriate credit "
            "and distribute under the same license"
        ),
    },
]
DEFAULT_LICENSE = os.environ.get("DEFAULT_LICENSE", "CC BY-SA 4.0")
if DEFAULT_LICENSE not in ALLOWED_LICENSES:
    DEFAULT_LICENSE = "CC BY-SA 4.0"

_CUSTOM_LICENSE_RE = re.compile(r"^\{\{\s*[A-Za-z0-9][A-Za-z0-9 _.,|=/\-]*\s*\}\}$")


def normalize_custom_license(value):
    """Return a safe Commons license template such as ``{{cc-by-sa-3.0}}``."""
    text = (value or "").strip()
    if not text:
        return None
    text = re.sub(r"\s+", " ", text)
    if not text.startswith("{{"):
        text = "{{" + text + "}}"
    if len(text) > 200 or not _CUSTOM_LICENSE_RE.match(text):
        return None
    return text


def resolve_license(license_name, license_wikitext=None):
    """Return the Commons license wikitext for a stored license, or None."""
    if license_name in ALLOWED_LICENSES:
        return ALLOWED_LICENSES[license_name]
    if license_wikitext and normalize_custom_license(license_wikitext) == license_wikitext:
        return license_wikitext
    return None

# ---------------------------------------------------------------------------
# Live-write switch
#
# When False (default in this build until credentials are configured) the
# app records everything locally and reports the intended Wikimedia actions
# without publishing.  Set to True once OAuth credentials are active.
# ---------------------------------------------------------------------------
LIVE_WM_WRITES = _env_flag("LIVE_WM_WRITES")

# ---------------------------------------------------------------------------
# Development-only local sign-in
#
# Real Wikimedia OAuth requires registering a consumer application.  To let
# you test the full UI/flow right now without credentials, set DEV_AUTH=1 to
# enable /login/dev which signs you in as a local username (no real OAuth).
# Disable this in production.
# ---------------------------------------------------------------------------
DEV_AUTH = _env_flag("DEV_AUTH", "1")
DEV_USERNAME = os.environ.get("DEV_USERNAME", "TestContributor")

# ---------------------------------------------------------------------------
# Toolforge profile
#
# When deploying to Toolforge, set RUN_PROFILE=toolforge (via envvars).  This
# switches secret handling from the local `.env` file to environment variables
# injected by `toolforge envvars`, points persistent storage at the tool's
# NFS data dir, and disables the unsafe development auth by default.
# ---------------------------------------------------------------------------
if RUN_PROFILE == "toolforge":
    IS_TOOLFORGE = True
    # Persistent, writable home on NFS (never the src dir).
    tool_data_dir = os.environ.get("TOOL_DATA_DIR", os.path.expanduser("~"))
    DATA_DIR = os.path.join(tool_data_dir, "data")
    DB_PATH = os.path.join(DATA_DIR, "tourism.sqlite3")
    UPLOAD_FOLDER = os.path.join(tool_data_dir, "uploads")
    # Secret values come from `toolforge envvars`, not the repo `.env`.
    OAUTH_CONSUMER_KEY = os.environ.get("OAUTH_CONSUMER_KEY", "")
    OAUTH_CONSUMER_SECRET = os.environ.get("OAUTH_CONSUMER_SECRET", "")
    # Never fall back to the unsafe local dev sign-in on Toolforge unless the
    # operator explicitly opts back in.
    DEV_AUTH = _env_flag("DEV_AUTH", "0")
    # Default public URL if not overridden via envvars.
    if not os.environ.get("APP_BASE_URL") or APP_BASE_URL.startswith("http://127.0.0.1"):
        APP_BASE_URL = "https://tourism-mapper.toolforge.org"


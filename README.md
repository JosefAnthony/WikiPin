# Wikimedia Commons + Wikidata Contribution Assistant

A Flask web app that helps contributors upload their own photographs to
Wikimedia Commons and add conservative structured information to the matching
Wikidata item under their own Wikimedia account. Optional project metadata can
organise a campaign, but the core tool is not campaign-specific.

## Contribution flow

1. A contributor opens the tool.
2. They sign in with their Wikimedia account (OAuth 1.0a).
3. They upload/take a photo and enter the tourist site's name.
4. The tool captures their coordinates (browser GPS).
5. They search for an existing Wikidata item using the name and coordinates.
6. The tool checks for an exact Commons duplicate.
7. The contributor confirms the target item or explicitly permits a new item.
8. The contributor publishes: photo → Commons, item/statements → Wikidata.

## Current status

This version implements the full production data flow:

- Wikimedia OAuth 1.0a sign-in (`mwoauth`)
- SQLite persistence (replaces `submissions.json`)
- Commons image upload with explicit ownership/license confirmation and
  duplicate detection
- Wikidata matching and conservative editing without replacing existing claims
- Optional project/campaign tagging
- A Leaflet map page showing all campaign submissions

Real publishing to Commons/Wikidata is **gated by a live-write switch** so the
app can be safely tested before you enable live credentials.

## Running locally

Windows:

```text
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Then open http://127.0.0.1:5000

Configuration is loaded from a local, git-ignored `.env` file.
Copy the template to get started:

```text
copy .env.example .env
```

Fill in your values (secrets stay out of version control — `.env` is ignored).

## Development mode (no Wikimedia credentials needed)

By default `DEV_AUTH=1`, so **the "Sign in with Wikimedia" button lets you in
as a local test user** (`TestContributor`) without real OAuth. This lets you
test the whole UI and data flow immediately. Submissions are saved to SQLite,
and the "Publish" button reports the intended Wikimedia actions without
writing anywhere (because `LIVE_WM_WRITES=0`).

Environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `DEV_AUTH` | `1` | Enable local (non-OAuth) sign-in |
| `DEV_USERNAME` | `TestContributor` | Local test username |
| `LIVE_WM_WRITES` | `0` | When `1`, actually upload to Commons / edit Wikidata |
| `OAUTH_CONSUMER_KEY` | placeholder | Wikimedia OAuth consumer token |
| `OAUTH_CONSUMER_SECRET` | placeholder | Wikimedia OAuth consumer secret |
| `APP_BASE_URL` | `http://127.0.0.1:5000` | Public URL used to build the OAuth callback |
| `SECRET_KEY` | dev value | Flask session signing key (set in production) |
| `CAMPAIGN` | empty | Optional project name |
| `COMMONS_CAMPAIGN_CATEGORY` | empty | Optional Commons category |
| `DEFAULT_INSTANCE_OF_QID` | empty | Optional verified Wikidata class |

## Enabling real Wikimedia publishing

1. **Register an OAuth consumer** at
   `https://meta.wikimedia.org/wiki/Special:OAuthConsumerRegistration/propose`.
   - OAuth version: **1.0a**, consumer version **1.2**
   - Callback URL: `<APP_BASE_URL>/login/callback`
   - Required grants:
     - **"Edit existing pages"** (`editpage`) to edit labels, descriptions, and
       existing claims. This one is easy to miss, and without it `wbeditentity`
       fails with `permissiondenied` when adding terms.
     - **"Create, edit, and move pages"** (`createeditmovepage`) to create
       Wikidata items.
     - **"Upload new files"** (`uploadfile`) or
       **"Upload, replace, and move files"** (`uploadeditmovefile`) for Commons.
   - The site warns at sign-in when any of these grants is missing and blocks
     publishing until it is fixed. `GET /api/auth/status` shows the grants the
     current session actually received, which is the quickest way to verify a
     consumer.
   - Wikimedia issues a **new consumer version** whenever grants change, so an
     updated consumer has a new key/secret. Revoke the old version at
     `https://meta.wikimedia.org/wiki/Special:OAuthManageMyGrants`, replace the
     credentials, then sign in again. Keep the previous credentials until the
     new version is verified so you can roll back.
2. Copy the returned **consumer token** and **consumer secret** into `config.py`
   (or `OAUTH_CONSUMER_KEY` / `OAUTH_CONSUMER_SECRET` env vars).
3. Sign in once and open `/api/auth/status` to confirm the session has
   `editpage`, `createeditmovepage`, and `uploadfile`.
4. Set `LIVE_WM_WRITES=1` once the credentials and grants are verified.
5. Optionally set `DEV_AUTH=0` to disable the local fallback in production.

For safe testing against non-production Wikimedia endpoints, consider the
Wikimedia beta cluster and point the endpoints in `config.py` at
`https://test.wikidata.org` / `https://commons.wikimedia.beta.wmflabs.org`.

## Configuration notes

The generic tool does not guess a Wikidata class or overwrite existing claims.
Optional project configuration can provide a verified class and Commons
category. The first release accepts contributor-created photographs only and
requires an explicit free-license confirmation.

- `DEFAULT_INSTANCE_OF_QID` — "instance of" target for new items
- `COMMONS_CAMPAIGN_CATEGORY` — category applied to every upload
- `PROP_INSTANCE_OF`, `PROP_COORDINATES`, `PROP_IMAGE`, `PROP_LOCATED_IN`

## Deployment (Wikimedia Toolforge)

The app is ready to deploy to Toolforge. See [`toolforge/README.md`](toolforge/README.md)
for complete step-by-step instructions (create the tool account, bootstrap the
venv inside a container, load secrets via `toolforge envvars`, start the
uWSGI web service).

Key points:
- Set `RUN_PROFILE=toolforge` via `toolforge envvars` so the app reads secrets
  from environment variables (never committed) and stores data/uploads under
  the tool's NFS data directory.
- Secrets (`SECRET_KEY`, `OAUTH_CONSUMER_KEY`, `OAUTH_CONSUMER_SECRET`) are
  injected through `toolforge envvars`, never from the repo.
- `toolforge/deploy.sh` syncs the repo into the expected `www/python/src/`
  layout and reminds you to restart the web service.
- The live-write switch defaults OFF; enable `LIVE_WM_WRITES=1` only once real
  OAuth credentials are configured.

## Project layout

```
app.py             Flask application + routes
config.py          All configuration (OAuth, endpoints, Wikidata model, switches)
db.py              SQLite schema + data access
wm_oauth.py        Wikimedia OAuth 1.0a handshake
wm_commons.py      Commons image upload + description/category builders
wm_wikidata.py     Wikidata search + item create/update
templates/         index.html, map.html
static/            app.js, style.css
toolforge/         Toolforge deploy script, uWSGI config, deployment guide
data/              SQLite database (tourism.sqlite3)
uploads/           locally saved source photos
```

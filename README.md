# WikiPin

WikiPin helps contributors add a place photo to Wikimedia Commons and connect it to a matching Wikidata item in one guided flow. Contributions are saved as local drafts first, then reviewed and published under the contributor's Wikimedia account.

## Project setup

### 1. Clone the repository

```bash
git clone https://github.com/JosefAnthony/WikiPin.git
cd WikiPin
```

### 2. Create and activate a virtual environment

**Windows:**

```bash
python -m venv venv
venv\Scripts\activate
```

**macOS/Linux:**

```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Copy the example environment file:

**Windows:**

```bash
copy .env.example .env
```

**macOS/Linux:**

```bash
cp .env.example .env
```

Update `.env` with your configuration if needed. The default development setup
uses local authentication and does not publish changes to Wikimedia.

### 5. Run the application

```bash
python app.py
```

Open http://127.0.0.1:5000 in your browser.

## Campaign setup

Campaigns group contributions and apply campaign metadata when publishing to
Wikimedia Commons: the campaign name is added to uploaded filenames and
categories, and its Commons category and project link are shown in the campaign
manager.

1. Set `ADMIN_USERS` in `.env` to a comma-separated list of Wikimedia usernames
   that may manage campaigns, for example `ADMIN_USERS=Alice,Bob`. In local
   development with `DEV_AUTH=1`, the development sign-in is also treated as an
   administrator.
2. Sign in and open `/campaigns` (also linked in the header as **Campaigns**
   for administrators).
3. Create or edit campaigns with a required name, short description,
   organizer/contact, start and end dates, location/region, Commons category,
   and project link, plus an active/inactive status. Campaigns can also store
   optional objectives and optional photo, Wikidata item, and contributor
   targets. The Commons category field suggests matching categories pulled live
   from Wikimedia Commons.
4. Active campaigns appear in the contribution form so contributors can choose
   which campaign a place photo belongs to. Inactive campaigns stay attached to
   existing contributions but are hidden from the form. The contribution form
   also offers an optional Commons category field with suggestions pulled from
   Wikimedia Commons; when chosen, that category is added to the published
   file description.
5. Campaigns that already have contributions cannot be deleted; deactivate them
   instead. The legacy `CAMPAIGN` and `COMMONS_CAMPAIGN_CATEGORY` environment
   variables continue to work as a default when no database campaign is chosen.
6. Open a campaign's dashboard from `/campaigns` (or `/campaigns/<id>`) to see
   verified outcomes: participating contributors, contributions, photographs on
   Commons, Wikidata items created, existing items enriched, completion
   statistics, recent successful and failed uploads, and the full contribution
   history. Progress indicators cover the campaign timeline, published
   contributions, photos on Commons, and any configured targets.
7. Dashboard metrics are derived from stored publication records rather than
   estimates. A contribution counts as published only when its combined status
   is `PUBLISHED`, a photo counts once it has a Commons file, Wikidata items
   created come from `CREATED` records, and existing items enriched come from
   `UPDATED` records. Photos that reuse an existing Commons file and partial
   uploads remain visible in the history and status breakdown.
8. Administrators can export the same summary and contribution history as a
   CSV report with the **Export report (CSV)** button on the dashboard
   (`/campaigns/<id>/report.csv`). The export follows the selected interface
   language.

## Offline contributions and synchronisation

Contributors can prepare photo contributions without internet access and
upload them safely when connectivity returns.

1. Open the contribution form while online at least once so the browser can
   install the service worker and cache the app shell, active campaigns, and
   localized pages. Offline caching requires a secure context: HTTPS in
   production, or `localhost` / `127.0.0.1` during local development.
2. When the connection drops, the page shows an **Offline queue** panel with a
   clear offline indicator. You can still select photos (with previews), edit
   all metadata, choose the interface language, enter or adjust latitude and
   longitude manually, and select an already-downloaded active campaign.
   Photo GPS is read locally from the photo's EXIF metadata in the browser, so
   it works offline and without signing in; when local parsing finds no GPS and
   the contributor is online, the server `/api/photo/location` lookup remains
   available as a fallback (signed-in contributors only). Duplicate checks are
   still paused while offline and are handled on the server when the draft is
   published.
3. Choose **Save on this device**. The contribution metadata and the original
   photo files are stored in the browser's IndexedDB database
   (`wikipin-offline`, `queue` and `meta` stores). The queue shows the number of
   photographs waiting to upload, a thumbnail preview, campaign and coordinates,
   and a status badge. Local drafts are never labelled as uploaded to Wikimedia
   Commons.
4. Any queued record that has not started syncing and is not already published or
   staged can be reopened with **Edit** in the Offline queue panel. Editing loads
   the saved metadata, campaign, coordinates, statement changes and stored photos
   back into the contribution form under the same `client_id`. Change fields, add
   or remove photos, then choose **Update saved contribution** to replace the
   queued record in place; **Cancel edit** leaves it untouched. While a record is
   open for editing, automatic and manual sync skip it and its retry and remove
   actions are disabled. If a server draft was created before the edit, the next
   sync deletes that draft and recreates it with the edited fields, photos and
   same `client_id` before publishing. Records that are syncing, published,
   staged, or already partially published on Commons cannot be edited.
5. The synchronisation engine watches browser online/offline events and probes
   `/api/health` whenever the page loads or connectivity changes. When a signed-in
   contributor is online, **Sync now** can be pressed manually, and pending
   photographs are also sent automatically. Browser background sync support is
   used as a wake-up hint where available; returning to the tab also schedules a
   retry.
6. Queued contributions are processed one at a time. Each item first looks up
   its stable `client_id` on the server, creates the draft once if needed, and
   then calls the publish endpoint. The server enforces a unique `client_id` and
   one publish at a time, persists uploaded Commons files and the Wikidata QID
   immediately, and returns early for already-published records. This prevents
   duplicate Commons uploads and duplicate Wikidata items if the connection
   drops mid-sync or multiple tabs retry.
7. Temporary network failures, timeouts, throttling and server errors are
   retried automatically with exponential backoff (starting at 2 seconds and
   capped at 5 minutes). One failed contribution does not discard another
   contribution that succeeded; a failure that needs attention stays in the
   queue with an error message, while a failed or unauthenticated item can be
   retried manually or after signing in again.
8. Queue statuses distinguish local and server outcomes:
   - **Saved on this device — waiting to upload**: queued locally only.
   - **Syncing…** / **Sync failed — retry scheduled**: in progress or waiting
     for the next backoff attempt.
   - **Published to Wikimedia Commons**: Commons file and Wikidata item are
     recorded.
   - **Saved on server — live uploads are off**: the draft was stored on the
     server with `LIVE_WM_WRITES=0`; nothing was uploaded to Commons.
   - **Needs attention — not uploaded** / **Sign in to synchronise**: manual
     action is required.
9. If the browser or app closes unexpectedly, queued records remain in
   IndexedDB. Records left in `syncing` are reset and retried on the next sync.
   **Remove from this device** deletes a local queue entry and its stored photos
   only; anything already published on Wikimedia is not deleted.
10. While a contributor is filling in the contribution form (outside queued-draft
    edit mode), WikiPin debounces changes and autosaves the in-progress form
    state to the browser's `wikipin-offline` `meta` store: metadata, release
    rights, coordinates, statements, selected Wikidata item and selected photos.
    If the tab is killed or crashes before saving, reopening the page shows a
    restore prompt with **Restore draft** and **Discard** actions. Restoring
    rebuilds the fields and photo previews and re-runs duplicate checks; photos
    are stored separately so typing does not rewrite photo blobs. The autosave
    is cleared after a successful draft save or when discarded, and autosave
    pauses while editing a queued contribution because that record is already
    stored in the queue.

Relevant endpoints: `POST /api/submissions` is idempotent for a given
`client_id`; `GET /api/submissions/lookup?client_id=...` and
`GET /api/submissions/<id>` return a contributor's own saved state;
`DELETE /api/submissions/<id>` removes an unpublished draft (used when replacing
an edited queued draft); `POST /api/submissions/<id>/publish` publishes safely
across retries; and
`/sw.js` serves the service worker with root scope. The interface language
switcher works offline using cached localized pages, and prefetch requests do
not change the visitor's saved language.

### Install as a mobile app

WikiPin is installable as a Progressive Web App on Android, desktop, and iOS.
`static/manifest.webmanifest` defines a stable app `id`, standalone display,
theme colors, and PNG icons: 192×192 and 512×512 standard icons, dedicated
maskable icons with the pin inside the safe zone, and the existing SVG icon.
`templates/_pwa_head.html` is included by every page template and adds
`viewport-fit=cover`, theme-color, iOS standalone metadata, the web app manifest
link, an Apple touch icon, and PNG favicons.

- Browsers that fire `beforeinstallprompt` (Android Chrome and desktop
  Chromium-based browsers) show an **Install app** button in the header. It
  opens the browser install prompt, reports **WikiPin installed on this
  device.** after installation, and hides itself when WikiPin is already
  running in standalone mode.
- iOS Safari does not implement `beforeinstallprompt`, so on iPhone and iPad
  the **Install app** button opens an install hint explaining how to tap
  **Share** and choose **Add to Home Screen**. The hint is also shown after the
  first visit until dismissed with **Got it**; the dismissal is stored in
  `localStorage` under `wikipin.installHintDismissed`.
- Mobile pages respect `safe-area-inset-*` on the sticky header, main content,
  cards, toasts, and bottom action bars so content clears notches and home
  indicators when installed in standalone mode. Form controls use a 16px font
  size to avoid automatic zoom on iOS, and latitude/longitude fields accept a
  decimal keyboard.
- On screens up to 640px wide, `.form-actions` rows such as the contribution
  form's **Save draft** area stick to the bottom of the viewport with a 44px
  primary button. A `#mobilePendingBadge` link to the Offline queue appears in
  the contribution action bar whenever photographs are waiting to upload,
  showing the same pending-photograph count as the offline panel.
- The service worker precaches the PNG icons and Apple touch icon alongside the
  SVG icon, manifest, styles, scripts, and home page so installed launches
  stay complete offline.

### Camera, gallery, and HEIC photos

The photo step offers two separate controls. **Take photo** uses
`capture="environment"` so phones open the rear camera directly, while
**Choose from gallery** opens the photo library with multi-select enabled.
Dragging and dropping photos onto the picker still works on desktop, and the
selected-photo list, duplicate checks, offline queue and autosave behave the
same regardless of which control was used.

The gallery and camera inputs request JPG, PNG, or WebP. On iPhone, Safari
normally converts HEIC photos to JPEG when they are selected. If a HEIC or
HEIF file is still returned, WikiPin shows a clear message explaining how to
export it as JPG before uploading instead of silently dropping it.

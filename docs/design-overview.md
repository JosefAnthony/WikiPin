# WikiPin — Design Overview

**Capture. Upload. Connect.**

WikiPin helps contributors add a place photo to Wikimedia Commons and connect it to a matching Wikidata item in one guided flow. Contributions are saved as drafts or queued offline first, then reviewed and published under the contributor's Wikimedia account. Campaigns group contributions and add shared metadata.

This document explains the design thinking behind the interface, its main components, the key UX decisions, the screenshots in `docs/screenshots/`, and the functionality that is still limited or under development.

> **Capture context:** Every app screen below was captured from the running WikiPin application at a 1440×1000 desktop viewport (2× device scale factor, headless Chrome via Playwright) using realistic demo data created through the real UI. Live Wikimedia writes were disabled (`LIVE_WM_WRITES=0`), so no Commons file or Wikidata edit was published.

## Presentation board

![WikiPin design overview board](screenshots/wikipin-design-overview.png)

The board combines the WikiPin name, short description, the tagline **"Capture. Upload. Connect."**, design principles and six selected screens with short captions. Open the full-resolution board at [`screenshots/wikipin-design-overview.png`](screenshots/wikipin-design-overview.png).

## Design philosophy

- **One guided path.** A contributor sees two named steps — *Photo & release rights* and *Place & location* — instead of a dense upload form. Required inputs sit in the main flow; optional details (full rights editor, map adjustment, Wikidata statements, campaign) use collapsible sections or supporting controls.
- **Truthful status over optimistic status.** A saved draft, a pending offline upload, a synced server record waiting for live writes, and a published contribution are visually and semantically distinct. Nothing is ever labelled "published" in demo mode, and the interface states exactly where a contribution is.
- **Local first and resilient.** WikiPin is an installable PWA. Form autosave, the IndexedDB offline queue and a cached app shell let contributors prepare work with poor or no connectivity, then sync safely when they reconnect.
- **Wikimedia-native metadata.** Release-rights choices use plain-language ownership options mapped to Commons licences (default: own work, CC BY-SA 4.0), including attribution fields for someone else's work. Place search queries live Wikidata and loads statements for review; Commons category suggestions come from live Commons data; a SHA-1 duplicate check runs against local drafts and Commons.
- **Calm, familiar visual identity.** The app keeps its existing design system: a blue-to-teal pin brand mark, light `#f4f6fa` canvas, white cards, clear typographic hierarchy and generous touch targets. No screens were redesigned for this presentation.
- **Organizer visibility built on verified outcomes.** Campaign dashboards derive metrics from stored publication records — published contributions, photos with Commons files, Wikidata items created or enriched — rather than manual estimates.

## Main interface components

1. **Header and navigation.** Brand mark, primary links (*Contribute*, *Map*, *Campaigns* for administrators), interface-language dropdown, signed-in contributor name / sign-in link, and an *Install app* control when the browser supports installation.
2. **Offline queue panel.** Persistent connection indicator (*Online*, *Offline — saved on this device only*, *Syncing pending photographs…*), pending-upload count, *Sync now* button, and queued contribution cards showing a thumbnail, place name, photo count, coordinates, campaign, truthful status badge and actions (*Edit*, *Retry now*, *Remove from this device*, *Review saved details*).
3. **Contribution form.**
   - **Stepper and validation state** for the two steps, with completed-state markers.
   - **Photo picker:** large drop zone with separate **Take photo** (`capture="environment"`) and **Choose from gallery** (multi-select) actions, drag-and-drop support, HEIC guidance, photo previews and duplicate-check feedback.
   - **Release rights:** a one-line summary of the selected rights (for example *Created by someone else · CC BY-SA 4.0*) with an expandable editor for ownership, attribution, source URL and licence.
   - **Commons category:** optional live typeahead.
   - **Place & location:** Wikidata typeahead for place names with a create-new-item fallback when nothing matches; description field; location buttons (*Use my location*, *Use photo GPS*, *Clear*), a *Location from Wikidata* badge and a manual/map adjustment section.
   - **Wikidata statements:** shows how many existing statements were loaded from the selected item, lists them as editable/removable rows and offers *Add statement* for new facts.
   - **Campaign selector** (active campaigns only) and **Save draft**.
4. **Your contributions.** Saved drafts and submissions show a photo thumbnail, place, description, coordinates, licence, QID link, Commons category, a combined status badge, and actions to preview, publish or remove. The preview modal repeats the saved metadata before publishing.
5. **Campaign management (`/campaigns`).** A creation/edit form with organizer, dates, location, Commons category typeahead, project link, active toggle, objectives and optional targets; below it, a filterable list of configured campaigns. Each card exposes *View dashboard*, *Copy invite link*, *QR code*, *Edit*, *Duplicate*, *Activate/Deactivate* and *Delete* (where no contributions are attached).
6. **Campaign dashboard (`/campaigns/<id>`).** Verified outcome cards, progress and timeline bars, upload history and export actions (*Export report CSV*, *Export GeoJSON*), plus shortcuts to edit, contribute and view campaign items on the map.
7. **Map (`/map`).** A Leaflet map and campaign filter pills/list for geotagged contributions that have reached the published/submitted set.
8. **Localization and PWA shell.** Seven interface locales (English, French, Spanish, Arabic, Hausa, Igbo, Yorùbá), right-to-left layout for Arabic, manifest/icons, install prompt or iOS install hint, offline service worker caching, and a mobile sticky action bar with a pending-upload badge.

## Key UX decisions

- **Draft first, publish explicitly.** Saving creates a local draft that can be previewed and removed; publishing is a separate action. This lowers the stakes of starting a contribution and avoids accidental publication.
- **Explain rights in contributor language.** Ownership is framed as choices such as "I created this work myself" or "Created by someone else" with a recommended default, rather than exposing wikitext templates. The app still records the underlying licence for Commons.
- **Let Wikidata do the tedious work, keep the contributor in control.** Selecting a search result fills the place description and coordinates and pulls existing statements. Coordinates from Wikidata are clearly badged, can be adjusted, or overridden with device/photo GPS; loaded statements that cannot yet be edited are marked as read-only rather than silently changed.
- **Pause, don't guess, when offline.** Offline uploads show *Offline — saved on this device* and defer duplicate checks and Wikimedia uploads until reconnect. The queue uses a stable `client_id`, one-at-a-time processing and exponential backoff so retries do not duplicate uploads.
- **Honest staging when live writes are off.** In demo mode the sync engine still sends the queued draft to the server, but the card clearly reads **Saved on server — live uploads are off** with an explanation that nothing was published. That state is never presented as a Commons upload.
- **Campaign context is optional for contributors, structured for organizers.** Choosing a campaign adds shared metadata at publish time; inactive campaigns remain attached to existing contributions but disappear from the contributor selector.
- **Mobile-first capture without desktop compromise.** Separate camera and gallery controls follow phone behaviour, inputs use 16px text to prevent iOS zoom, and sticky actions keep Save within reach; the same workflow remains a centered, readable desktop form.
- **Localization is interface-level.** The header language selector translates labels and switches document direction for Arabic. It is not a content filter, and translator-visible copy is kept concise.

## Screenshot guide

| File | What it shows | Why it matters |
| --- | --- | --- |
| [`homepage.png`](screenshots/homepage.png) | Signed-in contribution page at the top: header, page lead, online offline-queue panel and the first step of the form. | Establishes the single-entry contribution flow and makes offline status visible before any work starts. |
| [`photo-upload.png`](screenshots/photo-upload.png) | Filled step 1 with the `lekki-1.jpg` preview, "No duplicate found on Wikimedia Commons", third-party CC BY-SA 4.0 rights summary, Commons category and the start of *Place & location*. | Shows the photo upload feedback loop: preview, duplicate check, rights in plain language and category context. |
| [`wikidata-integration.png`](screenshots/wikidata-integration.png) | Step 2 after selecting **Lekki Conservation Centre (Q25041855)**: Wikidata-filled description and coordinates, *Location from Wikidata* badge, and "Loaded 21 existing statements from Q25041855" with statement rows. | Demonstrates real live Wikidata search, prefill and statement loading — the "Connect" part of the tagline. |
| [`campaign-management.png`](screenshots/campaign-management.png) | Configured campaigns list with filter controls and three demo campaigns, status chips, targets and management actions. | Shows how organizers set up shared campaign metadata and reach dashboards, invite links, QR codes and lifecycle actions. |
| [`offline-sync.png`](screenshots/offline-sync.png) | Labelled two-panel composite of real captures: (1) an offline queue item saved on device and waiting to upload, (2) the same item after reconnecting, labelled *Saved on server — live uploads are off*. | Documents the PWA offline queue end to end while keeping the demo-mode limitation visible rather than faking a successful publish. |
| [`language-filter.png`](screenshots/language-filter.png) | Labelled contact sheet of real localized captures for `en`, `fr`, `es`, `ar`, `ha`, `ig` and `yo`, with Arabic shown in RTL. | Shows the seven-locale header language switcher, including RTL layout. See the naming note below. |
| [`wikipin-design-overview.png`](screenshots/wikipin-design-overview.png) | Presentation board with name, short description, tagline, design principles and six selected screens with captions. | Single overview asset for the WMA Innov-a-thon submission. |

### Notes on the composites and naming

- **`language-filter.png` is not a content filter.** WikiPin currently has no feature that filters photos, places or Wikidata content by language. What exists is the seven-locale **interface language switcher** in the header. The filename follows the requested deliverable name, but the image and captions state plainly that it shows the UI language selector. Because the native `<select>` popup is rendered by the operating system and cannot be captured by a page screenshot, the image is a clearly labelled contact sheet of the real pages the switcher opens (`/?lang=…`) rather than a picture of the open dropdown.
- **`offline-sync.png` is a composite of two real states.** Each panel is an unedited crop of a real 1440×1000 capture from the running app; the numbered headers, status pills, connector and footnote sit outside the screenshots. The same flow was exercised live: a contribution was saved while the browser context was offline (IndexedDB queue), then connectivity was restored and the item synced to a staged server record.
- All other screenshot files are single-viewport captures. In `campaign-management.png` the contribution count for *Lagos Parks & Heritage 2026* reads "1 contributions" because one Lekki draft had been saved at capture time; the later offline sync added a second record after that shot was taken.

## Under-development functionality and limitations

- **Live Wikimedia publishing is disabled in this environment.** With `LIVE_WM_WRITES=0`, queued or saved drafts are prepared locally and, when synced, stored on the server as staged (`PENDING_LIVE_WRITE`) without uploading to Commons or writing to Wikidata. Completing the publish path requires Wikimedia OAuth credentials and live writes enabled. The interface and screenshots label this honestly.
- **Statement editing is partial.** Existing statements with complex value types (for example coordinates and dates) are displayed read-only with the note "This existing statement can't be edited here yet. Leave it unchanged or remove it." New statements can be added and some values edited, but not every Wikidata datatype is editable yet.
- **Language switching is UI localization only.** There is no language-based search or content filter, and contributor-entered content and fetched Wikidata labels remain in their source language.
- **Offline limitations.** While offline, Commons duplicate checks and uploads are deferred until reconnect; local EXIF GPS parsing is the primary location source, with the server lookup only as an online fallback. Sync requires a signed-in session and pauses with a "Sign in to synchronise" status if auth expires. The map needs connectivity for map tiles.
- **Demo-mode and capture tooling.** The app was run locally with `DEV_AUTH=1` (demo contributor `DemoContributor`), seeded campaigns and sample drafts; Playwright scripts and downloaded demo photos live outside the repository. Two capture-blocking UI issues were fixed in the working tree: the campaigns list and campaign dashboard now pass `session_username` so the header reflects the signed-in contributor, and hidden form inputs are respected by the checkbox styling (`input[hidden] { display: none; }`) so the hidden "new item confirmed" field no longer appears above the campaign selector.

## Demo data and attribution

- **Demo contributor:** `DemoContributor` via local development sign-in.
- **Demo campaigns (created through the real `/campaigns` form):** *Lagos Parks & Heritage 2026* (active), *Wiki Loves Monuments 2026* (active) and *Abuja Museums Archive (pilot)* (inactive).
- **Saved draft:** *Lekki Conservation Centre* (`Q25041855`), campaign *Lagos Parks & Heritage 2026*, status *Draft*.
- **Offline queue item:** *Freedom Park* (`Q25203190`), campaign *Lagos Parks & Heritage 2026*, saved on device while offline and then synced to the staged state *Saved on server — live uploads are off*.

Demo photographs are real Wikimedia Commons files under **CC BY-SA 4.0**. They were entered in the form as *Created by someone else* with the original author and source URL, not as the contributor's own work:

| Local fixture | Commons file | Author | Licence |
| --- | --- | --- | --- |
| `lekki-1.jpg` | [Koi Pond at LEKKI CONSERVATION CENTRE LAGOS, NIGERIA (LCC) 15.jpg](https://commons.wikimedia.org/wiki/File:Koi_Pond_at_LEKKI_CONSERVATION_CENTRE_LAGOS,_NIGERIA_(LCC)_15.jpg) | Ashinze | CC BY-SA 4.0 |
| `freedom-5.jpg` | [Freedom Park Obelisk.jpg](https://commons.wikimedia.org/wiki/File:Freedom_Park_Obelisk.jpg) | Folu Oyefeso | CC BY-SA 4.0 |

Wikidata item data shown in the screenshots (Lekki Conservation Centre and Freedom Park labels, descriptions, coordinates and statements) was fetched live from the Wikidata API during capture. All screenshots use a 1440×1000 CSS viewport at 2× DPR; the board uses the app's brand icon and palette with embedded copies of the selected captures.

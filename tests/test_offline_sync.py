import io
import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from werkzeug.datastructures import MultiDict

import app as app_module
import config
import db
import i18n

ROOT = pathlib.Path(__file__).resolve().parent.parent
LOCALE_CODES = ["fr", "es", "ar", "ha", "ig", "yo"]


class OfflineSyncBase(unittest.TestCase):
    def setUp(self):
        app_module.app.config["TESTING"] = True
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp.name, "test.sqlite3")
        db.init_db()
        self.upload_dir = os.path.join(self.tmp.name, "uploads")
        os.makedirs(self.upload_dir)
        self.client = app_module.app.test_client()

    def tearDown(self):
        db.DB_PATH = self.old_db_path
        self.tmp.cleanup()

    def login(self, username="Tester", dev=True, grants=None, access_token=None):
        with self.client.session_transaction() as sess:
            sess["identity"] = {
                "username": username,
                "dev": dev,
                "grants": grants or [],
                "access_token": access_token,
            }

    def anonymous_client(self):
        return app_module.app.test_client()

    def _form(self, client_id=None, photo_bytes=b"offline-photo-bytes", **extra):
        values = {
            "site_name": "Tinubu Square",
            "site_type": "place",
            "latitude": "6.45407",
            "longitude": "3.39467",
            "work_origin": "own",
            "authorship": "self",
            "license": "CC BY-SA 4.0",
            "new_item_confirmed": "1",
        }
        if client_id is not None:
            values["client_id"] = client_id
        values.update(extra)
        form = MultiDict(values)
        form.add("photo", (io.BytesIO(photo_bytes), "photo.jpg"))
        return form

    def create_offline_draft(self, client_id="client-1", photo_bytes=b"offline-photo-bytes", **extra):
        with patch.object(app_module.config, "UPLOAD_FOLDER", self.upload_dir):
            return self.client.post(
                "/api/submissions",
                data=self._form(client_id, photo_bytes, **extra),
                content_type="multipart/form-data",
            )

    def insert_submission_row(self, sid, sha1, client_id=None, **overrides):
        row = {
            "id": sid,
            "client_id": client_id,
            "user_id": 1,
            "username": "Tester",
            "campaign": "Legacy Campaign",
            "campaign_id": None,
            "site_name": "Tinubu Square",
            "site_type": "place",
            "site_type_qid": None,
            "description": "",
            "commons_category": None,
            "latitude": 6.45407,
            "longitude": 3.39467,
            "photo": "",
            "image_sha1": sha1,
            "license": "CC BY-SA 4.0",
            "license_wikitext": None,
            "work_origin": "own",
            "authorship": "self",
            "source_author": None,
            "source_url": None,
            "source": "Own work",
            "author": "Tester",
            "image_width": None,
            "image_height": None,
            "qid": None,
            "statements": "[]",
            "commons_file": None,
            "commons_status": "PENDING",
            "wikidata_status": "PENDING",
            "combined_status": "SAVED",
            "qid_confirmed": 0,
            "new_item_confirmed": 1,
            "publish_error": None,
        }
        row.update(overrides)
        row["user_id"] = db.upsert_user(row.get("username") or "Tester")
        db.create_submission(row)
        return row


class OfflineSubmissionIdempotencyTests(OfflineSyncBase):
    def setUp(self):
        super().setUp()
        self.login()

    def test_same_client_id_returns_existing_submission_without_duplicating(self):
        first = self.create_offline_draft(client_id="offline-abc")
        self.assertEqual(first.status_code, 200)
        first_data = first.get_json()
        self.assertFalse(first_data.get("existing", False))
        sid = first_data["submission"]["id"]
        self.assertEqual(first_data["submission"]["client_id"], "offline-abc")

        second = self.create_offline_draft(client_id="offline-abc")
        self.assertEqual(second.status_code, 200)
        second_data = second.get_json()
        self.assertTrue(second_data["existing"])
        self.assertTrue(second_data["deduplicated"])
        self.assertEqual(second_data["submission"]["id"], sid)
        self.assertEqual(second_data["submission"]["statements"], [])
        self.assertEqual(len(db.list_submissions()), 1)

    def test_same_client_id_belongs_to_one_account(self):
        first = self.create_offline_draft(client_id="offline-owned")
        self.assertEqual(first.status_code, 200)
        self.login(username="OtherUser")
        res = self.create_offline_draft(client_id="offline-owned")
        self.assertEqual(res.status_code, 409)
        self.assertIn("belongs to another account", res.get_json()["error"])
        self.assertEqual(len(db.list_submissions()), 1)

    def test_invalid_client_identifier_is_rejected(self):
        res = self.create_offline_draft(client_id="bad id with spaces")
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.get_json()["error"], "Invalid client identifier.")
        res = self.create_offline_draft(client_id="x" * 101)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(len(db.list_submissions()), 0)

    def test_client_identifier_is_optional_for_existing_online_flow(self):
        res = self.create_offline_draft(client_id=None)
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.get_json()["submission"]["client_id"])

    def test_race_on_client_id_unique_index_returns_existing_record(self):
        existing = self.insert_submission_row(
            "race-existing", "1" * 40, client_id="race-client"
        )
        existing = db.get_submission(existing["id"])
        with patch.object(
            app_module.db,
            "find_submission_by_client_id",
            side_effect=[None, existing],
        ), patch.object(
            app_module.db,
            "create_submission",
            side_effect=sqlite3.IntegrityError("UNIQUE constraint failed: submissions.client_id"),
        ):
            res = self.client.post(
                "/api/submissions",
                data=self._form("race-client", b"race-photo-bytes"),
                content_type="multipart/form-data",
            )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["existing"])
        self.assertEqual(data["submission"]["id"], "race-existing")

    def test_database_enforces_one_submission_per_client_id(self):
        self.insert_submission_row("db-1", "2" * 40, client_id="same-client")
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_submission_row("db-2", "3" * 40, client_id="same-client")
        # Submissions without a client id are not constrained.
        self.insert_submission_row("db-3", "4" * 40, client_id=None)
        self.insert_submission_row("db-4", "5" * 40, client_id=None)
        self.assertEqual(len(db.list_submissions()), 3)

    def test_lookup_returns_own_submission_and_hides_other_accounts(self):
        res = self.create_offline_draft(client_id="offline-lookup")
        self.assertEqual(res.status_code, 200)
        sid = res.get_json()["submission"]["id"]

        anonymous = self.anonymous_client()
        res = anonymous.get("/api/submissions/lookup?client_id=offline-lookup")
        self.assertEqual(res.status_code, 401)

        res = self.client.get("/api/submissions/lookup?client_id=offline-lookup")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()["submission"]
        self.assertEqual(data["id"], sid)
        self.assertEqual(data["statements"], [])
        self.assertTrue(data["photos"])

        res = self.client.get("/api/submissions/lookup?client_id=missing")
        self.assertEqual(res.status_code, 404)
        res = self.client.get("/api/submissions/lookup")
        self.assertEqual(res.status_code, 400)

        self.login(username="OtherUser")
        res = self.client.get("/api/submissions/lookup?client_id=offline-lookup")
        self.assertEqual(res.status_code, 404)

    def test_get_submission_returns_server_state_only_to_owner(self):
        res = self.create_offline_draft(client_id="offline-get")
        sid = res.get_json()["submission"]["id"]

        res = self.client.get(f"/api/submissions/{sid}")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["submission"]["statements"], [])
        self.assertTrue(res.get_json()["submission"]["photos"])

        self.login(username="OtherUser")
        self.assertEqual(self.client.get(f"/api/submissions/{sid}").status_code, 403)
        self.assertEqual(self.client.get("/api/submissions/missing").status_code, 404)


class OfflinePublishSafetyTests(OfflineSyncBase):
    def setUp(self):
        super().setUp()
        self.login(username="Tester", dev=False, grants=[], access_token=None)

    def test_publish_early_returns_for_already_published_submission(self):
        self.insert_submission_row(
            "already-published",
            "6" * 40,
            client_id="offline-published",
            combined_status="PUBLISHED",
            commons_file="Already.jpg",
            commons_status="UPLOADED",
            qid="Q123",
            qid_confirmed=1,
            wikidata_status="CREATED",
            publish_error="Commons metadata update failed",
        )
        with patch.object(
            app_module.wm_commons, "find_duplicate", side_effect=AssertionError("must not re-upload")
        ), patch.object(
            app_module.wm_commons, "upload", side_effect=AssertionError("must not re-upload")
        ), patch.object(
            app_module.wm_wikidata, "create_item", side_effect=AssertionError("must not recreate item")
        ):
            res = self.client.post("/api/submissions/already-published/publish")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["already_published"])
        self.assertEqual(data["commons_file"], "Already.jpg")
        self.assertEqual(data["qid"], "Q123")
        self.assertEqual(data["warning"], "Commons metadata update failed")
        self.assertEqual(res.get_json()["submission"]["combined_status"], "PUBLISHED")

    def test_publish_still_requires_ownership(self):
        self.insert_submission_row(
            "someone-elses",
            "7" * 40,
            combined_status="PUBLISHED",
            username="OtherUser",
            qid="Q1",
        )
        res = self.client.post("/api/submissions/someone-elses/publish")
        self.assertEqual(res.status_code, 403)

    def test_live_writes_off_marks_offline_sync_as_staged_not_published(self):
        res = self.create_offline_draft(client_id="offline-staged")
        sid = res.get_json()["submission"]["id"]
        with patch.object(app_module.config, "LIVE_WM_WRITES", False), patch.object(
            app_module.wm_commons, "find_duplicate", side_effect=AssertionError("no Commons calls")
        ), patch.object(
            app_module.wm_commons, "upload", side_effect=AssertionError("no Commons calls")
        ), patch.object(
            app_module.wm_wikidata, "create_item", side_effect=AssertionError("no Wikidata calls")
        ):
            res = self.client.post(f"/api/submissions/{sid}/publish")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIn("Live Wikimedia writes are disabled", data["note"])
        self.assertEqual(data["submission"]["combined_status"], "PENDING_LIVE_WRITE")
        self.assertIsNone(data["submission"]["commons_file"])
        self.assertIsNone(data["submission"]["qid"])

    def test_retried_publish_after_partial_commons_keeps_uploaded_file(self):
        self.insert_submission_row(
            "partial-row",
            "8" * 40,
            client_id="offline-partial",
            combined_status="PARTIAL_COMMONS",
            commons_file="Uploaded Once.jpg",
            commons_status="UPLOADED",
            qid="Q777",
            qid_confirmed=1,
        )
        with patch.object(app_module.config, "LIVE_WM_WRITES", False):
            res = self.client.post("/api/submissions/partial-row/publish")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["submission"]["combined_status"], "PENDING_LIVE_WRITE")
        self.assertEqual(data["submission"]["commons_file"], "Uploaded Once.jpg")


class OfflineShellAssetsTests(OfflineSyncBase):
    def test_service_worker_route_and_headers(self):
        res = self.client.get("/sw.js")
        try:
            self.assertEqual(res.status_code, 200)
            self.assertIn("javascript", res.headers["Content-Type"])
            self.assertEqual(res.headers["Service-Worker-Allowed"], "/")
            self.assertIn("no-cache", res.headers["Cache-Control"])
            body = res.get_data(as_text=True)
        finally:
            res.close()
        self.assertIn("wikipin-pages-v1", body)
        self.assertIn("wikipin-pending-uploads", body)

    def test_manifest_is_served_with_json_mime_type(self):
        res = self.client.get("/static/manifest.webmanifest")
        try:
            self.assertEqual(res.status_code, 200)
            self.assertIn("application/manifest+json", res.headers["Content-Type"])
            manifest = json.loads(res.get_data(as_text=True))
        finally:
            res.close()
        self.assertEqual(manifest["id"], "/")
        self.assertEqual(manifest["start_url"], "/")
        self.assertEqual(manifest["display"], "standalone")
        icons = {icon["src"]: icon for icon in manifest["icons"]}
        expected_icons = {
            "/static/icon-192.png": ("192x192", "image/png", "any"),
            "/static/icon-512.png": ("512x512", "image/png", "any"),
            "/static/icon-maskable-192.png": ("192x192", "image/png", "maskable"),
            "/static/icon-maskable-512.png": ("512x512", "image/png", "maskable"),
            "/static/icon.svg": ("any", "image/svg+xml", "any"),
        }
        for src, (sizes, mime_type, purpose) in expected_icons.items():
            self.assertIn(src, icons, src)
            self.assertEqual(icons[src]["sizes"], sizes, src)
            self.assertEqual(icons[src]["type"], mime_type, src)
            self.assertEqual(icons[src]["purpose"], purpose, src)
            icon_res = self.client.get(src)
            try:
                self.assertEqual(icon_res.status_code, 200, src)
                self.assertIn(mime_type, icon_res.headers["Content-Type"], src)
            finally:
                icon_res.close()

    def test_pwa_icons_are_valid_pngs_with_safe_area_layout(self):
        expected = {
            "static/icon-192.png": (192, 192, True),
            "static/icon-512.png": (512, 512, True),
            "static/icon-maskable-192.png": (192, 192, False),
            "static/icon-maskable-512.png": (512, 512, False),
            "static/apple-touch-icon.png": (180, 180, False),
        }
        for rel, (width, height, rounded) in expected.items():
            with Image.open(ROOT / rel) as icon:
                self.assertEqual(icon.format, "PNG", rel)
                self.assertEqual(icon.size, (width, height), rel)
                self.assertEqual(icon.mode, "RGBA", rel)
                corner_alpha = icon.getpixel((0, 0))[3]
                if rounded:
                    self.assertEqual(corner_alpha, 0, rel)
                else:
                    self.assertEqual(corner_alpha, 255, rel)

    def test_home_page_includes_offline_ui_and_cacheable_campaign_data(self):
        campaign_id = db.create_campaign({
            "name": "Offline Campaign",
            "description": "Saved for offline selection.",
            "organizer": "Team",
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
            "location": "Nigeria",
            "commons_category": "Wiki Loves Monuments",
            "project_url": "https://example.org/campaign",
            "is_active": True,
        })
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        for snippet in [
            'id="offlinePanel"',
            'id="offlineIndicator"',
            'id="pendingUploadSummary"',
            'id="syncNowBtn"',
            'id="offlineQueueList"',
            'id="offlineQueueEmpty"',
            'id="uiLanguage"',
            "data-language-switcher",
            "offline.js",
            "manifest.webmanifest",
            'data-offline-campaigns',
            'id="campaignId"',
            'id="autosaveBanner"',
            'id="autosaveBannerText"',
            'id="restoreAutosaveBtn"',
            'id="discardAutosaveBtn"',
            'content="width=device-width,initial-scale=1,viewport-fit=cover"',
            'name="theme-color" content="#1d5f8a"',
            'name="apple-mobile-web-app-capable" content="yes"',
            'name="apple-mobile-web-app-title" content="WikiPin"',
            'rel="apple-touch-icon"',
            'id="installAppBtn"',
            'id="installHint"',
            'id="dismissInstallHintBtn"',
            'id="mobilePendingBadge"',
            'inputmode="decimal"',
        ]:
            self.assertIn(snippet, html)
        self.assertIn(f'value="{campaign_id}"', html)
        self.assertIn('data-commons-category="Wiki Loves Monuments"', html)
        self.assertIn('data-project-url="https://example.org/campaign"', html)
        self.assertIn("languages:", html)
        self.assertIn('"fr"', html)

    def test_in_progress_autosave_wiring_is_served(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn('id="autosaveBanner"', res.get_data(as_text=True))
        app_js = (ROOT / "static/app.js").read_text(encoding="utf-8")
        offline_js = (ROOT / "static/offline.js").read_text(encoding="utf-8")
        style_css = (ROOT / "static/style.css").read_text(encoding="utf-8")
        for snippet in [
            "scheduleAutosave",
            "loadPendingAutosave",
            "restorePendingAutosave",
            "discardPendingAutosave",
            "getAutosaveDraft",
            "saveAutosaveDraft",
            "clearAutosaveDraft",
            'addEventListener("pagehide"',
        ]:
            self.assertIn(snippet, app_js)
        for snippet in [
            "getAutosaveDraft",
            "saveAutosaveDraft",
            "clearAutosaveDraft",
        ]:
            self.assertIn(snippet, offline_js)
        self.assertIn(".autosave-banner", style_css)

    def test_pwa_head_metadata_is_shared_by_all_page_templates(self):
        for rel in [
            "templates/index.html",
            "templates/map.html",
            "templates/campaigns.html",
            "templates/campaign_dashboard.html",
        ]:
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("{% include '_pwa_head.html' %}", text, rel)

        campaign_id = db.create_campaign({
            "name": "PWA Campaign",
            "description": "Shared head metadata check.",
            "organizer": "Team",
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
            "location": "Nigeria",
            "commons_category": "Wiki Loves Monuments",
            "project_url": "https://example.org/campaign",
            "is_active": True,
        })
        self.login()
        with patch.object(config, "DEV_AUTH", True):
            for path in ["/", "/map", "/campaigns", f"/campaigns/{campaign_id}"]:
                res = self.client.get(path)
                self.assertEqual(res.status_code, 200, path)
                html = res.get_data(as_text=True)
                for snippet in [
                    'content="width=device-width,initial-scale=1,viewport-fit=cover"',
                    'name="theme-color" content="#1d5f8a"',
                    'name="mobile-web-app-capable" content="yes"',
                    'name="apple-mobile-web-app-capable" content="yes"',
                    'name="apple-mobile-web-app-status-bar-style" content="default"',
                    'name="apple-mobile-web-app-title" content="WikiPin"',
                    'rel="manifest"',
                    'rel="apple-touch-icon"',
                    "apple-touch-icon.png",
                    "icon-192.png",
                ]:
                    self.assertIn(snippet, html, f"{path} missing {snippet!r}")

    def test_mobile_pwa_install_and_sticky_action_bar_wiring(self):
        app_js = (ROOT / "static/app.js").read_text(encoding="utf-8")
        offline_js = (ROOT / "static/offline.js").read_text(encoding="utf-8")
        style_css = (ROOT / "static/style.css").read_text(encoding="utf-8")
        sw_res = self.client.get("/sw.js")
        try:
            sw_js = sw_res.get_data(as_text=True)
        finally:
            sw_res.close()

        for snippet in [
            "INSTALL_HINT_STORAGE_KEY",
            '"wikipin.installHintDismissed"',
            "isStandaloneMode",
            "isIosDevice",
            "installHintDismissed",
            "setInstallHintDismissed",
            "updateInstallUi",
            "handleInstallClick",
            "initInstallPrompt",
            'addEventListener("beforeinstallprompt"',
            'addEventListener("appinstalled"',
            'promptEvent.prompt()',
            '$("#installAppBtn")',
            '$("#installHint")',
            '$("#dismissInstallHintBtn")',
            't("WikiPin installed on this device.")',
        ]:
            self.assertIn(snippet, app_js)

        for snippet in [
            'document.getElementById("mobilePendingBadge")',
            "mobileBadge.hidden = pending === 0",
            "mobileBadge.textContent = pendingText",
            "mobileBadge.dataset.pendingItems",
            "pendingText",
        ]:
            self.assertIn(snippet, offline_js)

        for snippet in [
            "env(safe-area-inset-top",
            "env(safe-area-inset-bottom",
            "env(safe-area-inset-left",
            "env(safe-area-inset-right",
            ".install-app-btn",
            ".install-hint",
            ".mobile-pending-badge",
            "position: sticky",
            "min-height: 44px",
        ]:
            self.assertIn(snippet, style_css)
        self.assertRegex(
            style_css,
            r"input,\s*select,\s*textarea\s*\{[^}]*font-size:\s*16px",
        )
        self.assertRegex(
            style_css,
            r"\.language-switcher select\s*\{[^}]*font-size:\s*16px",
        )

        for asset in [
            "/static/icon-192.png",
            "/static/icon-512.png",
            "/static/icon-maskable-192.png",
            "/static/icon-maskable-512.png",
            "/static/apple-touch-icon.png",
        ]:
            self.assertIn(asset, sw_js)

    def test_mobile_camera_and_gallery_picker_wiring(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        for snippet in [
            'id="photoCamera"',
            'capture="environment"',
            'id="photoGallery"',
            'accept="image/jpeg,image/png,image/webp" multiple',
            'id="takePhotoBtn"',
            'id="choosePhotosBtn"',
            "Take photo",
            "Choose from gallery",
            'id="photoPickerHelp"',
            "iPhone HEIC photos are converted to JPEG automatically. If a file is still HEIC, export it as JPG first.",
        ]:
            self.assertIn(snippet, html)
        self.assertNotIn('id="photo"', html)

        app_js = (ROOT / "static/app.js").read_text(encoding="utf-8")
        for snippet in [
            '$("#photoCamera")',
            '$("#photoGallery")',
            '$("#takePhotoBtn")',
            '$("#choosePhotosBtn")',
            "cameraInput.click()",
            "galleryInput.click()",
            '["heic", "heif"]',
            '"image/heic"',
            '"image/heif"',
            't(\'"{name}" is a HEIC/HEIF photo. Export it as JPG before uploading.\'',
        ]:
            self.assertIn(snippet, app_js)

        style_css = (ROOT / "static/style.css").read_text(encoding="utf-8")
        for snippet in [
            ".photo-picker-actions",
            ".photo-picker-note",
            ".photo-picker-actions .button",
        ]:
            self.assertIn(snippet, style_css)

    def test_offline_photo_gps_is_read_locally_before_server_fallback(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("photo-exif.js", html)
        self.assertLess(html.index("photo-exif.js"), html.index("app.js"))

        exif_res = self.client.get("/static/photo-exif.js")
        try:
            self.assertEqual(exif_res.status_code, 200)
            exif_js = exif_res.get_data(as_text=True)
        finally:
            exif_res.close()
        for snippet in [
            "TMPhotoExif",
            "parseGpsFromBuffer",
            "parseTiffGps",
            "readGpsFromFile",
            "0x8825",
        ]:
            self.assertIn(snippet, exif_js)

        sw_res = self.client.get("/sw.js")
        try:
            sw_js = sw_res.get_data(as_text=True)
        finally:
            sw_res.close()
        self.assertIn("/static/photo-exif.js", sw_js)

        app_js = (ROOT / "static/app.js").read_text(encoding="utf-8")
        for snippet in [
            "TMPhotoExif",
            "readGpsFromFile",
            "readLocalPhotoGps",
            "applyPhotoLocation",
            'fetch("/api/photo/location"',
        ]:
            self.assertIn(snippet, app_js)
        read_fn = app_js.index("async function readPhotoLocation(")
        local_call = app_js.index("await readLocalPhotoGps(file)", read_fn)
        offline_branch = app_js.index("if (isOfflineMode())", read_fn)
        fetch_call = app_js.index('fetch("/api/photo/location"', read_fn)
        self.assertLess(read_fn, local_call)
        self.assertLess(local_call, offline_branch)
        self.assertLess(offline_branch, fetch_call)
        self.assertNotIn(
            "Offline — enter latitude and longitude manually. Photo GPS is read when you reconnect.",
            app_js,
        )
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("Photo GPS is read locally", readme)
        self.assertIn("/api/photo/location", readme)

    def test_prefetch_request_does_not_change_saved_interface_language(self):
        with self.client.session_transaction() as sess:
            sess["ui_language"] = "en"
        res = self.client.get("/?lang=fr", headers={"X-WikiPin-Prefetch": "1"})
        self.assertEqual(res.status_code, 200)
        self.assertIn('<html lang="fr"', res.get_data(as_text=True))
        with self.client.session_transaction() as sess:
            self.assertEqual(sess["ui_language"], "en")

        res = self.client.get("/?lang=es")
        self.assertEqual(res.status_code, 200)
        self.assertIn('<html lang="es"', res.get_data(as_text=True))
        with self.client.session_transaction() as sess:
            self.assertEqual(sess["ui_language"], "es")

    def test_offline_ui_strings_have_translations_in_all_supported_languages(self):
        pattern = re.compile(r"""(?:\bt|translate)\(\s*(['"])((?:\\.|(?!\1).)*)\1""", re.S)
        keys = set()
        for rel in [
            "templates/index.html",
            "static/offline.js",
            "static/app.js",
            "static/category-typeahead.js",
            "templates/campaign_dashboard.html",
            "templates/campaigns.html",
        ]:
            text = (ROOT / rel).read_text(encoding="utf-8")
            for match in pattern.finditer(text):
                keys.add(match.group(2).replace('\\"', '"').replace("\\'", "'"))
        offline_text = (ROOT / "static/offline.js").read_text(encoding="utf-8")
        offline_keys = {
            m.group(2).replace('\\"', '"').replace("\\'", "'")
            for m in pattern.finditer(offline_text)
        }
        self.assertIn("Sync now", offline_keys)
        self.assertIn("Offline queue", keys)
        for key in [
            "Install app",
            "Install WikiPin",
            "Tap Share, then Add to Home Screen to install WikiPin for faster access and reliable offline storage.",
            "Got it",
            "WikiPin installed on this device.",
        ]:
            self.assertIn(key, keys)
        for code in LOCALE_CODES:
            catalog = i18n.TRANSLATIONS[code]
            missing = sorted(key for key in keys if key not in catalog)
            self.assertEqual(missing, [], f"{code} missing translations")
            for key in offline_keys:
                self.assertIn(key, catalog, f"{code} missing offline key {key!r}")

    def test_offline_client_javascript_suite_passes(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is not available")
        script = pathlib.Path(__file__).with_name("offline_client.test.js")
        result = subprocess.run(
            [node, str(script)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"Offline client tests failed:\n{result.stdout}\n{result.stderr}",
        )


if __name__ == "__main__":
    unittest.main()

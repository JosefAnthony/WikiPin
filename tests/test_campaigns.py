import io
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from werkzeug.datastructures import MultiDict

import app as app_module
import config
import db
import wm_commons


class CampaignTestBase(unittest.TestCase):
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

    def make_campaign(self, name="Wiki Loves Monuments", **extra):
        campaign = {
            "name": name,
            "description": "Document local heritage.",
            "organizer": "Wiki Loves Monuments team",
            "start_date": "2026-01-15",
            "end_date": "2026-06-30",
            "location": "Nigeria",
            "commons_category": "Wiki Loves Monuments",
            "project_url": "https://example.org/campaign",
            "is_active": True,
            "created_by": "Tester",
        }
        campaign.update(extra)
        return db.create_campaign(campaign)

    def campaign_data(self, **overrides):
        data = {
            "name": "Wiki Loves Monuments 2026",
            "description": "Photograph listed monuments.",
            "organizer": "Wiki Loves Monuments team",
            "start_date": "2026-01-15",
            "end_date": "2026-06-30",
            "location": "Nigeria",
            "commons_category": "Wiki Loves Monuments 2026",
            "project_url": "https://example.org/wlm",
            "is_active": "1",
        }
        data.update(overrides)
        return data


class CampaignAdminAccessTests(CampaignTestBase):
    def test_anonymous_visitor_is_redirected_from_campaign_setup(self):
        res = self.client.get("/campaigns")
        self.assertEqual(res.status_code, 302)
        self.assertTrue(res.headers["Location"].endswith("/"))

        res = self.client.post("/campaigns", data={"name": "Hidden Campaign"})
        self.assertEqual(res.status_code, 302)
        self.assertIsNone(db.find_campaign_by_name("Hidden Campaign"))

    def test_regular_contributor_cannot_manage_campaigns(self):
        self.login(username="RegularUser", dev=False)
        with patch.object(config, "ADMIN_USERS", ["Organizer"]):
            res = self.client.get("/campaigns")
            self.assertEqual(res.status_code, 403)
            res = self.client.post("/campaigns", data={"name": "Blocked Campaign"})
            self.assertEqual(res.status_code, 403)
        self.assertIsNone(db.find_campaign_by_name("Blocked Campaign"))

    def test_admin_users_list_is_case_insensitive(self):
        self.login(username="organizer", dev=False)
        with patch.object(config, "ADMIN_USERS", ["Organizer"]):
            res = self.client.get("/campaigns")
        self.assertEqual(res.status_code, 200)
        self.assertIn("Campaigns", res.get_data(as_text=True))

    def test_development_sign_in_is_an_admin(self):
        self.login(username="DevUser", dev=True)
        with patch.object(config, "DEV_AUTH", True):
            res = self.client.get("/campaigns")
        self.assertEqual(res.status_code, 200)


class CampaignManagementTests(CampaignTestBase):
    def setUp(self):
        super().setUp()
        self.login()
        self.patch_dev = patch.object(config, "DEV_AUTH", True)
        self.patch_dev.start()

    def tearDown(self):
        self.patch_dev.stop()
        super().tearDown()

    def test_create_campaign(self):
        res = self.client.post(
            "/campaigns",
            data=self.campaign_data(
                name="  Wiki Loves Monuments 2026  ",
                description="  Photograph listed monuments.  ",
            ),
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("Campaign created.", html)
        self.assertIn("Wiki Loves Monuments 2026", html)
        self.assertIn("Wiki Loves Monuments team", html)
        self.assertIn("Nigeria", html)
        self.assertIn("2026-01-15", html)
        self.assertIn("2026-06-30", html)

        campaign = db.find_campaign_by_name("Wiki Loves Monuments 2026")
        self.assertIsNotNone(campaign)
        self.assertEqual(campaign["description"], "Photograph listed monuments.")
        self.assertEqual(campaign["organizer"], "Wiki Loves Monuments team")
        self.assertEqual(campaign["start_date"], "2026-01-15")
        self.assertEqual(campaign["end_date"], "2026-06-30")
        self.assertEqual(campaign["location"], "Nigeria")
        self.assertEqual(campaign["commons_category"], "Wiki Loves Monuments 2026")
        self.assertEqual(campaign["project_url"], "https://example.org/wlm")
        self.assertEqual(campaign["is_active"], 1)
        self.assertEqual(campaign["created_by"], "Tester")

    def test_create_campaign_requires_all_core_details(self):
        res = self.client.post("/campaigns", data={})
        self.assertEqual(res.status_code, 400)
        html = res.get_data(as_text=True)
        for message in [
            "Campaign name is required.",
            "Campaign description is required.",
            "Organizer or contact is required.",
            "Location or region is required.",
            "Commons category is required.",
            "Start date is required.",
            "End date is required.",
            "Project link is required.",
        ]:
            self.assertIn(message, html)

    def test_campaign_category_uses_commons_typeahead(self):
        res = self.client.get("/campaigns")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn('id="campaignCategory"', html)
        self.assertIn('data-commons-category', html)
        self.assertIn('id="campaignCategorySuggestions"', html)
        self.assertIn("category-typeahead.js", html)

    def test_create_campaign_normalizes_category_prefix(self):
        res = self.client.post(
            "/campaigns",
            data=self.campaign_data(commons_category="Category:Wiki Loves Monuments"),
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        campaign = db.find_campaign_by_name("Wiki Loves Monuments 2026")
        self.assertEqual(campaign["commons_category"], "Wiki Loves Monuments")

    def test_create_campaign_validates_dates(self):
        res = self.client.post(
            "/campaigns",
            data=self.campaign_data(start_date="2026-07-01", end_date="2026-06-30"),
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn(
            "End date must be on or after the start date.",
            res.get_data(as_text=True),
        )

        res = self.client.post(
            "/campaigns",
            data=self.campaign_data(start_date="not-a-date"),
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn(
            "Enter valid dates in YYYY-MM-DD format.",
            res.get_data(as_text=True),
        )

    def test_create_campaign_validation_errors(self):
        res = self.client.post(
            "/campaigns",
            data=self.campaign_data(name="", project_url="ftp://example.org"),
        )
        self.assertEqual(res.status_code, 400)
        html = res.get_data(as_text=True)
        self.assertIn("Campaign name is required.", html)
        self.assertIn("Project link must start with http:// or https://.", html)

        self.client.post("/campaigns", data=self.campaign_data(name="Duplicate Campaign"))
        res = self.client.post(
            "/campaigns", data=self.campaign_data(name="duplicate campaign")
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("A campaign with this name already exists.", res.get_data(as_text=True))

    def test_edit_campaign_and_keep_same_name(self):
        campaign_id = self.make_campaign(name="Old Campaign")

        res = self.client.get(f"/campaigns/{campaign_id}/edit")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("Old Campaign", html)
        self.assertIn("Wiki Loves Monuments team", html)
        self.assertIn("Nigeria", html)

        res = self.client.post(
            f"/campaigns/{campaign_id}",
            data=self.campaign_data(
                name="Old Campaign",
                description="Updated description",
                organizer="Updated organizer",
                start_date="2026-02-01",
                end_date="2026-08-31",
                location="Lagos",
                commons_category="Updated category",
                project_url="https://example.org/updated",
                is_active="",
            ),
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("Campaign updated.", res.get_data(as_text=True))
        campaign = db.get_campaign(campaign_id)
        self.assertEqual(campaign["description"], "Updated description")
        self.assertEqual(campaign["organizer"], "Updated organizer")
        self.assertEqual(campaign["start_date"], "2026-02-01")
        self.assertEqual(campaign["end_date"], "2026-08-31")
        self.assertEqual(campaign["location"], "Lagos")
        self.assertEqual(campaign["commons_category"], "Updated category")
        self.assertEqual(campaign["project_url"], "https://example.org/updated")
        self.assertEqual(campaign["is_active"], 0)

    def test_edit_campaign_rejects_duplicate_name(self):
        first = self.make_campaign(name="First Campaign")
        second = self.make_campaign(name="Second Campaign")
        res = self.client.post(
            f"/campaigns/{second}",
            data=self.campaign_data(name="first campaign"),
        )
        self.assertEqual(res.status_code, 400)
        self.assertIsNotNone(db.get_campaign(first))
        self.assertEqual(db.get_campaign(second)["name"], "Second Campaign")

    def test_delete_unused_campaign(self):
        campaign_id = self.make_campaign(name="Temporary Campaign")
        res = self.client.post(
            f"/campaigns/{campaign_id}/delete", follow_redirects=True
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("Campaign deleted.", res.get_data(as_text=True))
        self.assertIsNone(db.get_campaign(campaign_id))

    def test_delete_campaign_in_use_is_blocked(self):
        campaign_id = self.make_campaign(name="Used Campaign")
        db.upsert_user("Tester")
        db.create_submission({
            "id": "sub-used",
            "username": "Tester",
            "campaign_id": campaign_id,
            "campaign": "Used Campaign",
            "site_name": "A place",
            "latitude": 6.45,
            "longitude": 3.39,
            "license": "CC BY-SA 4.0",
            "combined_status": "SAVED",
        })
        res = self.client.post(
            f"/campaigns/{campaign_id}/delete", follow_redirects=True
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn(
            "This campaign cannot be deleted because contributions use it. Deactivate it instead.",
            res.get_data(as_text=True),
        )
        self.assertIsNotNone(db.get_campaign(campaign_id))

    def test_missing_campaign_flashes_not_found(self):
        res = self.client.post("/campaigns/missing-id/delete", follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        self.assertIn("Campaign not found.", res.get_data(as_text=True))


class ContributionCampaignTests(CampaignTestBase):
    def setUp(self):
        super().setUp()
        self.login()

    def _form(self, campaign_id=None, **extra):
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
        if campaign_id is not None:
            values["campaign_id"] = campaign_id
        values.update(extra)
        form = MultiDict(values)
        form.add("photo", (io.BytesIO(b"campaign-photo-bytes"), "photo.jpg"))
        return form

    def test_home_lists_only_active_campaigns(self):
        active_id = self.make_campaign(name="Active Campaign X")
        self.make_campaign(name="Inactive Campaign Y", is_active=False)
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn("Active Campaign X", html)
        self.assertIn(f'value="{active_id}"', html)
        self.assertNotIn("Inactive Campaign Y", html)

    def test_submission_stores_selected_campaign(self):
        campaign_id = self.make_campaign(name="My Campaign")
        with patch.object(app_module.config, "UPLOAD_FOLDER", self.upload_dir):
            res = self.client.post(
                "/api/submissions",
                data=self._form(campaign_id),
                content_type="multipart/form-data",
            )
        self.assertEqual(res.status_code, 200)
        submission = res.get_json()["submission"]
        self.assertEqual(submission["campaign_id"], campaign_id)
        self.assertEqual(submission["campaign"], "My Campaign")
        saved = db.get_submission(submission["id"])
        self.assertEqual(saved["campaign_id"], campaign_id)
        self.assertEqual(saved["campaign"], "My Campaign")

    def test_submission_stores_optional_commons_category(self):
        with patch.object(app_module.config, "UPLOAD_FOLDER", self.upload_dir):
            res = self.client.post(
                "/api/submissions",
                data=self._form(commons_category="Category:Wiki Loves Monuments"),
                content_type="multipart/form-data",
            )
        self.assertEqual(res.status_code, 200)
        submission = res.get_json()["submission"]
        self.assertEqual(submission["commons_category"], "Wiki Loves Monuments")
        saved = db.get_submission(submission["id"])
        self.assertEqual(saved["commons_category"], "Wiki Loves Monuments")

    def test_submission_without_commons_category_keeps_it_empty(self):
        with patch.object(app_module.config, "UPLOAD_FOLDER", self.upload_dir):
            res = self.client.post(
                "/api/submissions",
                data=self._form(),
                content_type="multipart/form-data",
            )
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.get_json()["submission"]["commons_category"])

    def test_submission_rejects_overlong_commons_category(self):
        with patch.object(app_module.config, "UPLOAD_FOLDER", self.upload_dir):
            res = self.client.post(
                "/api/submissions",
                data=self._form(commons_category="x" * 256),
                content_type="multipart/form-data",
            )
        self.assertEqual(res.status_code, 400)
        self.assertEqual(
            res.get_json()["error"],
            "Commons category must be 255 characters or fewer.",
        )

    def test_home_has_optional_commons_category_typeahead(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('name="commons_category"', html)
        self.assertIn('id="commonsCategory"', html)
        self.assertIn("data-commons-category", html)
        self.assertIn('id="commonsCategorySuggestions"', html)
        self.assertIn("category-typeahead.js", html)
        self.assertIn("Optional category applied to uploaded files", html)

    def test_commons_category_search_endpoint(self):
        with patch.object(
            app_module.wm_commons,
            "search_categories",
            return_value=["Wiki Loves Monuments", "Wiki Loves Earth"],
        ) as search:
            res = self.client.get("/api/commons/categories/search?q=Wiki+Loves")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            res.get_json()["results"],
            ["Wiki Loves Monuments", "Wiki Loves Earth"],
        )
        search.assert_called_once_with("Wiki Loves")

        res = self.client.get("/api/commons/categories/search?q=")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["results"], [])

    def test_commons_category_search_endpoint_reports_errors(self):
        with patch.object(
            app_module.wm_commons,
            "search_categories",
            side_effect=RuntimeError("Commons unavailable"),
        ):
            res = self.client.get("/api/commons/categories/search?q=Wiki")
        self.assertEqual(res.status_code, 502)
        self.assertIn("Commons unavailable", res.get_json()["error"])

    def test_submission_rejects_unknown_or_inactive_campaign(self):
        with patch.object(app_module.config, "UPLOAD_FOLDER", self.upload_dir):
            res = self.client.post(
                "/api/submissions",
                data=self._form("does-not-exist"),
                content_type="multipart/form-data",
            )
            self.assertEqual(res.status_code, 400)
            self.assertEqual(res.get_json()["error"], "Please choose a valid campaign.")

            inactive_id = self.make_campaign(name="Inactive Campaign", is_active=False)
            res = self.client.post(
                "/api/submissions",
                data=self._form(inactive_id),
                content_type="multipart/form-data",
            )
            self.assertEqual(res.status_code, 400)
            self.assertEqual(res.get_json()["error"], "Please choose a valid campaign.")


class CampaignPublishingTests(CampaignTestBase):
    def test_commons_helpers_accept_campaign_overrides(self):
        with patch.object(config, "CAMPAIGN", "Legacy Campaign"), patch.object(
            config, "COMMONS_CAMPAIGN_CATEGORY", "Legacy Category"
        ):
            filename = wm_commons.build_commons_filename(
                "Tinubu Square", "jpg", campaign="Wiki Loves Monuments 2026"
            )
            self.assertIn("Wiki_Loves_Monuments_2026", filename)
            self.assertNotIn("Legacy_Campaign", filename)

            text = wm_commons.build_description_text(
                "Tinubu Square",
                "A photo",
                (6.45, 3.39),
                "Tester",
                "CC BY-SA 4.0",
                campaign="Wiki Loves Monuments 2026",
                commons_category="Wiki Loves Monuments",
            )
            self.assertIn("[[Category:Wiki Loves Monuments]]", text)
            self.assertIn("[[Category:Wiki Loves Monuments 2026]]", text)
            self.assertNotIn("Legacy Category", text)
            self.assertNotIn("Legacy Campaign", text)

    def test_publish_uses_selected_campaign_metadata(self):
        campaign_id = self.make_campaign(
            name="My Campaign", commons_category="My Category"
        )
        photo_name = "photo.jpg"
        with open(os.path.join(self.upload_dir, photo_name), "wb") as fh:
            fh.write(b"photo-bytes")
        db.upsert_user("Tester")
        db.create_submission(
            {
                "id": "pub-sub",
                "username": "Tester",
                "campaign_id": campaign_id,
                "campaign": "My Campaign",
                "site_name": "Test Place",
                "commons_category": "Extra Place Category",
                "latitude": 6.45,
                "longitude": 3.39,
                "license": "CC BY-SA 4.0",
                "work_origin": "own",
                "authorship": "self",
                "new_item_confirmed": 1,
                "combined_status": "SAVED",
                "statements": "[]",
            },
            photos=[{
                "photo": photo_name,
                "image_sha1": "a" * 40,
                "commons_status": "PENDING",
            }],
        )
        self.login(
            username="Tester",
            dev=True,
            grants=["editpage", "createeditmovepage", "uploadfile"],
            access_token="token",
        )

        with patch.object(config, "LIVE_WM_WRITES", True), patch.object(
            config, "UPLOAD_FOLDER", self.upload_dir
        ), patch.object(
            app_module.wm_oauth, "authenticated_session", return_value=MagicMock()
        ), patch.object(
            wm_commons, "find_duplicate", return_value=None
        ), patch.object(
            wm_commons, "upload", return_value="Test_Place.jpg"
        ) as upload, patch.object(
            wm_commons, "update_file_metadata", return_value=None
        ), patch.object(
            app_module.wm_wikidata, "create_item", return_value=("Q12345", True)
        ):
            res = self.client.post("/api/submissions/pub-sub/publish")

        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.get_json()["ok"])
        upload.assert_called_once()
        args = upload.call_args[0]
        filename = args[2]
        description = args[3]
        self.assertIn("My_Campaign", filename)
        self.assertIn("[[Category:My Category]]", description)
        self.assertIn("[[Category:My Campaign]]", description)
        self.assertIn("[[Category:Extra Place Category]]", description)

    def test_publish_without_database_campaign_keeps_legacy_config(self):
        with open(os.path.join(self.upload_dir, "photo.jpg"), "wb") as fh:
            fh.write(b"photo-bytes")
        db.upsert_user("Tester")
        db.create_submission(
            {
                "id": "legacy-sub",
                "username": "Tester",
                "site_name": "Legacy Place",
                "latitude": 6.45,
                "longitude": 3.39,
                "license": "CC BY-SA 4.0",
                "work_origin": "own",
                "authorship": "self",
                "new_item_confirmed": 1,
                "combined_status": "SAVED",
                "statements": "[]",
            },
            photos=[{
                "photo": "photo.jpg",
                "image_sha1": "b" * 40,
                "commons_status": "PENDING",
            }],
        )
        self.login(
            username="Tester",
            dev=True,
            grants=["editpage", "createeditmovepage", "uploadfile"],
            access_token="token",
        )

        with patch.object(config, "LIVE_WM_WRITES", True), patch.object(
            config, "UPLOAD_FOLDER", self.upload_dir
        ), patch.object(config, "CAMPAIGN", "Env Campaign"), patch.object(
            config, "COMMONS_CAMPAIGN_CATEGORY", "Env Category"
        ), patch.object(
            app_module.wm_oauth, "authenticated_session", return_value=MagicMock()
        ), patch.object(
            wm_commons, "find_duplicate", return_value=None
        ), patch.object(
            wm_commons, "upload", return_value="Legacy_Place.jpg"
        ) as upload, patch.object(
            wm_commons, "update_file_metadata", return_value=None
        ), patch.object(
            app_module.wm_wikidata, "create_item", return_value=("Q12346", True)
        ):
            res = self.client.post("/api/submissions/legacy-sub/publish")

        self.assertEqual(res.status_code, 200)
        upload.assert_called_once()
        filename = upload.call_args[0][2]
        description = upload.call_args[0][3]
        self.assertIn("Env_Campaign", filename)
        self.assertIn("[[Category:Env Category]]", description)
        self.assertIn("[[Category:Env Campaign]]", description)


if __name__ == "__main__":
    unittest.main()

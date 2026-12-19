import json
import os
import tempfile
import unittest

import app as app_module
import config
import db


class CampaignSetupEnhancementsTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db = db.DB_PATH
        self.orig_upload = config.UPLOAD_FOLDER
        self.orig_dev_auth = config.DEV_AUTH
        db.DB_PATH = os.path.join(self.tmpdir.name, "test.sqlite3")
        config.UPLOAD_FOLDER = os.path.join(self.tmpdir.name, "uploads")
        config.DEV_AUTH = True
        os.makedirs(config.UPLOAD_FOLDER, exist_ok=True)
        db.init_db()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()
        self.client.get("/login/dev", follow_redirects=False)

        self.cid = db.create_campaign({
            "name": "Lagos Heritage Walk",
            "description": "Mapping monuments in Lagos",
            "organizer": "Wikimedia Nigeria",
            "location": "Lagos",
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
            "commons_category": "Cultural heritage of Lagos State",
            "project_url": "https://wikimedia.org.ng",
            "is_active": True,
        })
        uid = db.upsert_user("TestContributor")
        db.create_submission({
            "id": "sub1",
            "user_id": uid,
            "username": "TestContributor",
            "campaign": "Lagos Heritage Walk",
            "campaign_id": self.cid,
            "site_name": "Tinubu Square",
            "site_type": "monument",
            "description": "Historic square",
            "latitude": 6.453,
            "longitude": 3.389,
            "photo": "a.jpg",
            "qid": "Q7808543",
            "commons_file": "Tinubu_Square.jpg",
            "commons_status": "UPLOADED",
            "wikidata_status": "UPDATED",
            "combined_status": "PUBLISHED",
        })

    def tearDown(self):
        db.DB_PATH = self.orig_db
        config.UPLOAD_FOLDER = self.orig_upload
        config.DEV_AUTH = self.orig_dev_auth
        self.tmpdir.cleanup()

    def test_toggle_campaign_active(self):
        res = self.client.post(f"/campaigns/{self.cid}/toggle", follow_redirects=False)
        self.assertEqual(res.status_code, 302)
        self.assertFalse(bool(db.get_campaign(self.cid)["is_active"]))

        res2 = self.client.post(f"/campaigns/{self.cid}/toggle", follow_redirects=False)
        self.assertEqual(res2.status_code, 302)
        self.assertTrue(bool(db.get_campaign(self.cid)["is_active"]))

    def test_geojson_export_and_leaderboard(self):
        geo = self.client.get(f"/campaigns/{self.cid}/report.geojson")
        self.assertEqual(geo.status_code, 200)
        data = json.loads(geo.get_data(as_text=True))
        self.assertEqual(data["type"], "FeatureCollection")
        self.assertEqual(len(data["features"]), 1)
        self.assertEqual(data["features"][0]["properties"]["site_name"], "Tinubu Square")

        dash = self.client.get(f"/campaigns/{self.cid}")
        self.assertEqual(dash.status_code, 200)
        html = dash.get_data(as_text=True)
        self.assertIn("Contributor leaderboard", html)
        self.assertIn("TestContributor", html)
        self.assertIn("historyStatusFilter", html)

    def test_invite_link_preselects_campaign_and_campaigns_ui(self):
        home_html = self.client.get(f"/?campaign={self.cid}").get_data(as_text=True)
        self.assertIn(f'value="{self.cid}"', home_html)
        self.assertIn("selected", home_html)

        camp_html = self.client.get("/campaigns").get_data(as_text=True)
        self.assertIn("campaignFilterSearch", camp_html)
        self.assertIn("campaignQrDialog", camp_html)
        self.assertIn("copy-invite-btn", camp_html)

    def test_clone_campaign_and_map_filter(self):
        clone_html = self.client.get(f"/campaigns?clone={self.cid}").get_data(as_text=True)
        self.assertIn("Lagos Heritage Walk (Copy)", clone_html)

        map_match = self.client.get(f"/map?campaign={self.cid}").get_data(as_text=True)
        self.assertIn("Tinubu Square", map_match)

        map_other = self.client.get("/map?campaign=nonexistent-id").get_data(as_text=True)
        self.assertNotIn("Tinubu Square", map_other)


if __name__ == "__main__":
    unittest.main()

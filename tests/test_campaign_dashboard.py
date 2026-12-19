import csv
import io
import os
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import config
import db
import i18n


class DashboardTestBase(unittest.TestCase):
    def setUp(self):
        app_module.app.config["TESTING"] = True
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp.name, "test.sqlite3")
        db.init_db()
        self.client = app_module.app.test_client()
        self._photo_counter = 0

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

    def as_admin(self):
        self.login(username="Tester", dev=True)
        patcher = patch.object(config, "DEV_AUTH", True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_campaign(self, name="Wiki Loves Monuments", **extra):
        campaign = {
            "name": name,
            "description": "Document local heritage.",
            "objectives": "Photograph 100 monuments and enrich Wikidata.",
            "organizer": "Wiki Loves Monuments team",
            "start_date": "2026-01-15",
            "end_date": "2026-06-30",
            "location": "Nigeria",
            "commons_category": "Wiki Loves Monuments",
            "project_url": "https://example.org/campaign",
            "target_photos": 10,
            "target_items": 5,
            "target_contributors": 4,
            "is_active": True,
            "created_by": "Tester",
        }
        campaign.update(extra)
        return db.create_campaign(campaign)

    def campaign_data(self, **overrides):
        data = {
            "name": "Wiki Loves Monuments 2026",
            "description": "Photograph listed monuments.",
            "objectives": "Improve coverage of heritage sites.",
            "organizer": "Wiki Loves Monuments team",
            "start_date": "2026-01-15",
            "end_date": "2026-06-30",
            "location": "Nigeria",
            "commons_category": "Wiki Loves Monuments 2026",
            "project_url": "https://example.org/wlm",
            "target_photos": "100",
            "target_items": "25",
            "target_contributors": "10",
            "is_active": "1",
        }
        data.update(overrides)
        return data

    def add_submission(
        self,
        sid,
        campaign_id,
        username,
        status,
        photos=None,
        campaign_name="Wiki Loves Monuments",
        **extra,
    ):
        db.upsert_user(username)
        photo_rows = []
        for photo in photos or []:
            self._photo_counter += 1
            row = {
                "photo": photo.get("photo", f"photo-{self._photo_counter}.jpg"),
                "image_sha1": photo.get(
                    "image_sha1", f"{self._photo_counter:040d}"
                ),
                "commons_status": photo.get("commons_status", "PENDING"),
            }
            if photo.get("commons_file"):
                row["commons_file"] = photo["commons_file"]
            photo_rows.append(row)
        submission = {
            "id": sid,
            "username": username,
            "campaign_id": campaign_id,
            "campaign": campaign_name,
            "site_name": extra.pop("site_name", sid),
            "latitude": 6.45,
            "longitude": 3.39,
            "license": "CC BY-SA 4.0",
            "combined_status": status,
            "wikidata_status": extra.pop("wikidata_status", "PENDING"),
            "commons_status": "PENDING",
            "photo": photo_rows[0]["photo"] if photo_rows else None,
            "image_sha1": photo_rows[0]["image_sha1"] if photo_rows else None,
        }
        submission.update(extra)
        db.create_submission(submission, photos=photo_rows)


class CampaignDashboardMetricsTests(DashboardTestBase):
    def setUp(self):
        super().setUp()
        self.campaign_id = self.make_campaign()
        self.add_submission(
            "s1",
            self.campaign_id,
            "Alice",
            "PUBLISHED",
            photos=[
                {
                    "photo": "one-a.jpg",
                    "commons_file": "File One A.jpg",
                    "commons_status": "UPLOADED",
                },
                {
                    "photo": "one-b.jpg",
                    "commons_file": "File One B.jpg",
                    "commons_status": "UPLOADED",
                },
            ],
            wikidata_status="CREATED",
            qid="Q1",
            commons_file="File One A.jpg",
            site_name="First Site",
        )
        self.add_submission(
            "s2",
            self.campaign_id,
            "Bob",
            "PUBLISHED",
            photos=[{
                "photo": "two.jpg",
                "commons_file": "File Two.jpg",
                "commons_status": "UPLOADED",
            }],
            wikidata_status="UPDATED",
            qid="Q2",
            commons_file="File Two.jpg",
            site_name="Second Site",
        )
        # Partial with a pre-selected QID must not be counted as published.
        self.add_submission(
            "s3",
            self.campaign_id,
            "Alice",
            "PARTIAL_COMMONS",
            photos=[{
                "photo": "three.jpg",
                "commons_file": "File Three.jpg",
                "commons_status": "UPLOADED",
            }],
            wikidata_status="FAILED",
            qid="Q9",
            commons_file="File Three.jpg",
            publish_error="Wikidata unavailable",
            site_name="Third Site",
        )
        self.add_submission(
            "s4",
            self.campaign_id,
            "Carol",
            "SAVED",
            photos=[{"photo": "four.jpg"}],
            site_name="Fourth Site",
        )
        self.add_submission(
            "s5",
            self.campaign_id,
            "Carol",
            "FAILED",
            photos=[{"photo": "five.jpg"}],
            publish_error="Commons unavailable",
            site_name="Fifth Site",
        )

    def test_report_counts_verified_outcomes_only(self):
        report = db.campaign_report(self.campaign_id)
        totals = report["totals"]
        self.assertEqual(totals["contributions"], 5)
        self.assertEqual(totals["contributors"], 3)
        self.assertEqual(totals["published"], 2)
        self.assertEqual(totals["partial"], 1)
        self.assertEqual(totals["failed"], 1)
        self.assertEqual(totals["pending"], 1)
        self.assertEqual(totals["total_photos"], 6)
        self.assertEqual(totals["uploaded_photos"], 4)
        self.assertEqual(totals["items_created"], 1)
        self.assertEqual(totals["items_enriched"], 1)
        self.assertEqual(totals["items_total"], 2)
        self.assertEqual(totals["contribution_completion"], 40)
        self.assertEqual(totals["photo_completion"], 67)

        self.assertEqual(len(report["history"]), 5)
        self.assertEqual(
            {item["id"] for item in report["recent_successes"]},
            {"s1", "s2"},
        )
        self.assertEqual(
            {item["id"] for item in report["recent_failures"]},
            {"s3", "s5"},
        )
        self.assertEqual(
            {item["id"] for item in report["history"]},
            {"s1", "s2", "s3", "s4", "s5"},
        )

    def test_report_counts_distinct_enriched_items(self):
        self.add_submission(
            "s6",
            self.campaign_id,
            "Dana",
            "PUBLISHED",
            photos=[{
                "photo": "six.jpg",
                "commons_file": "File Six.jpg",
                "commons_status": "UPLOADED",
            }],
            wikidata_status="UPDATED",
            qid="Q2",
            commons_file="File Six.jpg",
        )
        report = db.campaign_report(self.campaign_id)
        self.assertEqual(report["totals"]["items_enriched"], 1)
        self.assertEqual(report["totals"]["items_total"], 2)
        self.assertEqual(report["totals"]["contributors"], 4)

    def test_report_returns_none_for_missing_campaign(self):
        self.assertIsNone(db.campaign_report("missing"))
        self.assertIsNone(db.campaign_report(""))

    def test_dashboard_shows_metrics_progress_and_history(self):
        self.as_admin()
        res = self.client.get(f"/campaigns/{self.campaign_id}")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("Campaign dashboard", html)
        self.assertIn("Wiki Loves Monuments", html)
        self.assertIn("Photograph 100 monuments", html)
        self.assertIn("Contributors", html)
        self.assertIn("Photographs uploaded", html)
        self.assertIn("Wikidata items created", html)
        self.assertIn("Existing items enriched", html)
        self.assertIn("40%", html)
        self.assertIn("4 of 10", html)
        self.assertIn("2 of 5", html)
        self.assertIn("3 of 4", html)
        self.assertIn("First Site", html)
        self.assertIn("Second Site", html)
        self.assertIn("Wikidata unavailable", html)
        self.assertIn("Commons unavailable", html)
        self.assertIn("Contribution history", html)
        self.assertIn("Export report (CSV)", html)
        self.assertIn("View dashboard", self.client.get("/campaigns").get_data(as_text=True))

    def test_dashboard_route_requires_admin(self):
        res = self.client.get(f"/campaigns/{self.campaign_id}")
        self.assertEqual(res.status_code, 302)
        self.assertTrue(res.headers["Location"].endswith("/"))

        self.login(username="RegularUser", dev=False)
        with patch.object(config, "ADMIN_USERS", ["Organizer"]):
            res = self.client.get(f"/campaigns/{self.campaign_id}")
        self.assertEqual(res.status_code, 403)

    def test_dashboard_missing_campaign_redirects(self):
        self.as_admin()
        res = self.client.get(
            "/campaigns/missing-id", follow_redirects=True
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("Campaign not found.", res.get_data(as_text=True))

    def test_dashboard_translates_new_strings(self):
        self.as_admin()
        with self.client.session_transaction() as sess:
            sess["ui_language"] = "fr"
        res = self.client.get(f"/campaigns/{self.campaign_id}")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn(i18n.translate("Contributors", "fr"), html)
        self.assertIn(i18n.translate("Campaign progress", "fr"), html)
        self.assertIn(i18n.translate("Contribution history", "fr"), html)


class CampaignDashboardEmptyTests(DashboardTestBase):
    def test_empty_campaign_dashboard_states(self):
        self.as_admin()
        campaign_id = self.make_campaign(
            objectives="",
            target_photos=None,
            target_items=None,
            target_contributors=None,
        )
        res = self.client.get(f"/campaigns/{campaign_id}")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("No objectives provided.", html)
        self.assertIn("No successful uploads yet.", html)
        self.assertIn("No failed uploads.", html)
        self.assertIn("No contributions yet.", html)
        self.assertIn("No photos uploaded yet.", html)
        self.assertIn("Targets are not set for this campaign.", html)


class CampaignDashboardCsvTests(DashboardTestBase):
    def setUp(self):
        super().setUp()
        self.campaign_id = self.make_campaign()
        self.add_submission(
            "s1",
            self.campaign_id,
            "Alice",
            "PUBLISHED",
            photos=[{
                "photo": "one.jpg",
                "commons_file": "File One.jpg",
                "commons_status": "UPLOADED",
            }],
            wikidata_status="CREATED",
            qid="Q1",
            commons_file="File One.jpg",
            site_name="First Site",
        )
        self.add_submission(
            "s2",
            self.campaign_id,
            "Bob",
            "FAILED",
            photos=[{"photo": "two.jpg"}],
            publish_error="Commons unavailable",
            site_name="Second Site",
        )

    def _parsed_csv(self, res):
        text = res.get_data(as_text=True)
        if text.startswith("\ufeff"):
            text = text[1:]
        return list(csv.reader(io.StringIO(text)))

    def test_csv_export_contains_summary_and_history(self):
        self.as_admin()
        res = self.client.get(f"/campaigns/{self.campaign_id}/report.csv")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.headers["Content-Type"].startswith("text/csv"))
        self.assertIn("attachment", res.headers["Content-Disposition"])
        self.assertIn("Wiki_Loves_Monuments-report.csv", res.headers["Content-Disposition"])
        rows = self._parsed_csv(res)
        self.assertEqual(rows[0], ["Campaign report"])
        lookup = {row[0]: row[1] for row in rows if len(row) >= 2}
        self.assertEqual(lookup["Campaign"], "Wiki Loves Monuments")
        self.assertEqual(lookup["Contributors"], "2")
        self.assertEqual(lookup["Contributions"], "2")
        self.assertEqual(lookup["Published contributions"], "1")
        self.assertEqual(lookup["Failed contributions"], "1")
        self.assertEqual(lookup["Photographs uploaded"], "1")
        self.assertEqual(lookup["Total photographs"], "2")
        self.assertEqual(lookup["Wikidata items created"], "1")
        self.assertEqual(lookup["Existing items enriched"], "0")
        self.assertEqual(lookup["Completion percent"], "50%")
        flat = ["|".join(row) for row in rows]
        self.assertTrue(any("First Site" in row and "Q1" in row for row in flat))
        self.assertTrue(any("Second Site" in row and "Commons unavailable" in row for row in flat))

    def test_csv_export_requires_admin(self):
        res = self.client.get(f"/campaigns/{self.campaign_id}/report.csv")
        self.assertEqual(res.status_code, 302)

        self.login(username="RegularUser", dev=False)
        with patch.object(config, "ADMIN_USERS", ["Organizer"]):
            res = self.client.get(f"/campaigns/{self.campaign_id}/report.csv")
        self.assertEqual(res.status_code, 403)

    def test_csv_export_missing_campaign_redirects(self):
        self.as_admin()
        res = self.client.get(
            "/campaigns/missing-id/report.csv", follow_redirects=True
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("Campaign not found.", res.get_data(as_text=True))

    def test_csv_export_uses_selected_language(self):
        self.as_admin()
        with self.client.session_transaction() as sess:
            sess["ui_language"] = "fr"
        res = self.client.get(f"/campaigns/{self.campaign_id}/report.csv")
        rows = self._parsed_csv(res)
        self.assertEqual(rows[0], [i18n.translate("Campaign report", "fr")])
        lookup = {row[0]: row[1] for row in rows if len(row) >= 2}
        self.assertEqual(
            lookup[i18n.translate("Contributors", "fr")], "2"
        )


class CampaignObjectivesTargetsTests(DashboardTestBase):
    def setUp(self):
        super().setUp()
        self.as_admin()

    def test_create_campaign_saves_objectives_and_targets(self):
        res = self.client.post(
            "/campaigns", data=self.campaign_data(), follow_redirects=True
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("Campaign created.", res.get_data(as_text=True))
        campaign = db.find_campaign_by_name("Wiki Loves Monuments 2026")
        self.assertEqual(
            campaign["objectives"], "Improve coverage of heritage sites."
        )
        self.assertEqual(campaign["target_photos"], 100)
        self.assertEqual(campaign["target_items"], 25)
        self.assertEqual(campaign["target_contributors"], 10)

    def test_blank_targets_are_stored_as_none(self):
        res = self.client.post(
            "/campaigns",
            data=self.campaign_data(
                target_photos="", target_items="", target_contributors=""
            ),
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        campaign = db.find_campaign_by_name("Wiki Loves Monuments 2026")
        self.assertIsNone(campaign["target_photos"])
        self.assertIsNone(campaign["target_items"])
        self.assertIsNone(campaign["target_contributors"])

    def test_invalid_targets_and_objectives_are_rejected(self):
        res = self.client.post(
            "/campaigns",
            data=self.campaign_data(
                target_photos="0",
                target_items="abc",
                target_contributors="-1",
                objectives="x" * 2001,
            ),
        )
        self.assertEqual(res.status_code, 400)
        html = res.get_data(as_text=True)
        for message in [
            "Photo target must be a whole number greater than zero.",
            "Wikidata item target must be a whole number greater than zero.",
            "Contributor target must be a whole number greater than zero.",
            "Campaign objectives must be 2000 characters or fewer.",
        ]:
            self.assertIn(message, html)

    def test_edit_campaign_updates_objectives_and_targets(self):
        campaign_id = self.make_campaign(name="Editable Campaign")
        res = self.client.post(
            f"/campaigns/{campaign_id}",
            data=self.campaign_data(
                name="Editable Campaign",
                objectives="Updated objectives",
                target_photos="20",
                target_items="",
                target_contributors="7",
            ),
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        campaign = db.get_campaign(campaign_id)
        self.assertEqual(campaign["objectives"], "Updated objectives")
        self.assertEqual(campaign["target_photos"], 20)
        self.assertIsNone(campaign["target_items"])
        self.assertEqual(campaign["target_contributors"], 7)

    def test_form_lists_new_fields_and_dashboard_link(self):
        campaign_id = self.make_campaign(name="Listed Campaign")
        html = self.client.get("/campaigns").get_data(as_text=True)
        for marker in [
            'id="campaignObjectives"',
            'name="target_photos"',
            'name="target_items"',
            'name="target_contributors"',
            f'/campaigns/{campaign_id}"',
        ]:
            self.assertIn(marker, html)
        self.assertIn("View dashboard", html)


if __name__ == "__main__":
    unittest.main()

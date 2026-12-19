import hashlib
import io
import unittest
from unittest.mock import patch

import app as app_module


class DuplicateCheckEndpointTests(unittest.TestCase):
    def setUp(self):
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()
        with self.client.session_transaction() as sess:
            sess["identity"] = {"username": "Tester", "dev": True}

    def test_requires_authentication(self):
        client = app_module.app.test_client()
        res = client.post("/api/photo/duplicate-check", json={"sha1": "a" * 40})
        self.assertEqual(res.status_code, 401)

    def test_rejects_invalid_sha1(self):
        res = self.client.post(
            "/api/photo/duplicate-check", json={"sha1": "not-a-hash"}
        )
        self.assertEqual(res.status_code, 400)

    def test_reports_unique_photo(self):
        with patch.object(
            app_module.db, "find_submission_by_image_sha1", return_value=None
        ), patch.object(
            app_module.wm_commons, "find_duplicates", return_value=[]
        ):
            res = self.client.post(
                "/api/photo/duplicate-check", json={"sha1": "a" * 40}
            )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertFalse(data["duplicate"])
        self.assertIsNone(data["local"])
        self.assertIsNone(data["commons"])

    def test_reports_commons_duplicate(self):
        commons = {
            "name": "Tinubu_Square.jpg",
            "title": "File:Tinubu Square.jpg",
            "page_url": "https://commons.wikimedia.org/wiki/File:Tinubu_Square.jpg",
        }
        with patch.object(
            app_module.db, "find_submission_by_image_sha1", return_value=None
        ), patch.object(
            app_module.wm_commons, "find_duplicates", return_value=[commons]
        ):
            res = self.client.post(
                "/api/photo/duplicate-check", json={"sha1": "a" * 40}
            )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["duplicate"])
        self.assertEqual(data["commons"]["name"], "Tinubu_Square.jpg")

    def test_reports_local_duplicate_for_same_contributor(self):
        local = {
            "id": "abc123",
            "site_name": "Tinubu Square",
            "username": "Tester",
            "commons_file": None,
            "combined_status": "SAVED",
        }
        with patch.object(
            app_module.db, "find_submission_by_image_sha1", return_value=local
        ), patch.object(
            app_module.wm_commons, "find_duplicates", return_value=[]
        ):
            res = self.client.post(
                "/api/photo/duplicate-check", json={"sha1": "a" * 40}
            )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["duplicate"])
        self.assertTrue(data["local"]["is_own"])
        self.assertEqual(data["local"]["site_name"], "Tinubu Square")

    def test_hashes_uploaded_photo_when_sha1_not_supplied(self):
        content = b"photo-bytes"
        expected = hashlib.sha1(content).hexdigest()
        with patch.object(
            app_module.db, "find_submission_by_image_sha1", return_value=None
        ) as find_local, patch.object(
            app_module.wm_commons, "find_duplicates", return_value=[]
        ):
            res = self.client.post(
                "/api/photo/duplicate-check",
                data={"photo": (io.BytesIO(content), "photo.jpg")},
                content_type="multipart/form-data",
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["sha1"], expected)
        find_local.assert_called_once_with(expected)

    def test_commons_failure_does_not_break_unique_check(self):
        with patch.object(
            app_module.db, "find_submission_by_image_sha1", return_value=None
        ), patch.object(
            app_module.wm_commons,
            "find_duplicates",
            side_effect=RuntimeError("Commons unavailable"),
        ):
            res = self.client.post(
                "/api/photo/duplicate-check", json={"sha1": "a" * 40}
            )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertFalse(data["duplicate"])
        self.assertEqual(data["commons_error"], "Commons unavailable")


if __name__ == "__main__":
    unittest.main()

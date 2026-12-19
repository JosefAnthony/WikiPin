import io
import os
import tempfile
import unittest
from unittest.mock import patch

from werkzeug.datastructures import MultiDict

import app as app_module
import db


class MultiPhotoDbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp.name, "test.sqlite3")
        db.init_db()

    def tearDown(self):
        db.DB_PATH = self.old_db_path
        self.tmp.cleanup()

    def _submission(self, sid):
        return {
            "id": sid,
            "username": "Tester",
            "site_name": "Test Place",
            "latitude": 6.45,
            "longitude": 3.39,
            "license": "CC BY-SA 4.0",
            "combined_status": "SAVED",
        }

    def test_create_and_fetch_multiple_photos(self):
        db.upsert_user("Tester")
        db.create_submission(
            self._submission("sub1"),
            photos=[
                {"photo": "one.jpg", "image_sha1": "a" * 40, "commons_status": "PENDING"},
                {"photo": "two.jpg", "image_sha1": "b" * 40, "commons_status": "PENDING"},
            ],
        )

        submission = db.get_submission("sub1")
        self.assertEqual([p["photo"] for p in submission["photos"]], ["one.jpg", "two.jpg"])

        matched = db.find_submission_by_image_sha1("b" * 40)
        self.assertEqual(matched["id"], "sub1")
        self.assertEqual(matched["matched_photo"], "two.jpg")

    def test_duplicate_sha1_across_submissions_is_rejected(self):
        db.upsert_user("Tester")
        db.create_submission(
            self._submission("sub1"),
            photos=[{"photo": "one.jpg", "image_sha1": "a" * 40}],
        )
        with self.assertRaises(Exception):
            db.create_submission(
                self._submission("sub2"),
                photos=[{"photo": "dup.jpg", "image_sha1": "a" * 40}],
            )


class CreateSubmissionMultiplePhotosTests(unittest.TestCase):
    def setUp(self):
        app_module.app.config["TESTING"] = True
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp.name, "test.sqlite3")
        db.init_db()
        self.upload_dir = os.path.join(self.tmp.name, "uploads")
        os.makedirs(self.upload_dir)
        self.client = app_module.app.test_client()
        with self.client.session_transaction() as sess:
            sess["identity"] = {"username": "Tester", "dev": True}

    def tearDown(self):
        db.DB_PATH = self.old_db_path
        self.tmp.cleanup()

    def _form(self):
        form = MultiDict([
            ("site_name", "Tinubu Square"),
            ("site_type", "place"),
            ("latitude", "6.45407"),
            ("longitude", "3.39467"),
            ("license", "CC BY-SA 4.0"),
            ("own_work", "1"),
            ("new_item_confirmed", "1"),
        ])
        form.add("photo", (io.BytesIO(b"first-photo"), "first.jpg"))
        form.add("photo", (io.BytesIO(b"second-photo"), "second.jpg"))
        return form

    def test_saves_each_selected_photo(self):
        with patch.object(app_module.config, "UPLOAD_FOLDER", self.upload_dir):
            res = self.client.post(
                "/api/submissions",
                data=self._form(),
                content_type="multipart/form-data",
            )

        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        photos = data["submission"]["photos"]
        self.assertEqual(len(photos), 2)
        for photo in photos:
            self.assertTrue(os.path.exists(os.path.join(self.upload_dir, photo["photo"])))
        saved = db.get_submission(data["submission"]["id"])
        self.assertEqual(len(saved["photos"]), 2)

    def test_rejects_duplicate_photo_in_same_batch(self):
        form = MultiDict([
            ("site_name", "Tinubu Square"),
            ("latitude", "6.45407"),
            ("longitude", "3.39467"),
            ("license", "CC BY-SA 4.0"),
            ("own_work", "1"),
            ("new_item_confirmed", "1"),
        ])
        form.add("photo", (io.BytesIO(b"same-photo"), "first.jpg"))
        form.add("photo", (io.BytesIO(b"same-photo"), "copy.jpg"))
        with patch.object(app_module.config, "UPLOAD_FOLDER", self.upload_dir):
            res = self.client.post(
                "/api/submissions",
                data=form,
                content_type="multipart/form-data",
            )

        self.assertEqual(res.status_code, 409)
        self.assertTrue(res.get_json()["duplicate"])
        self.assertEqual(os.listdir(self.upload_dir), [])


if __name__ == "__main__":
    unittest.main()

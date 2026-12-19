import io
import os
import tempfile
import unittest
from unittest.mock import patch

from werkzeug.datastructures import MultiDict

import app as app_module
import config
import db
import wm_commons


class ReleaseRightsTests(unittest.TestCase):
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

    def _form(self, **overrides):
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
        values.update(overrides)
        form = MultiDict(values)
        form.add("photo", (io.BytesIO(b"photo-bytes-" + str(id(form)).encode()), "photo.jpg"))
        return form

    def _post(self, form):
        with patch.object(app_module.config, "UPLOAD_FOLDER", self.upload_dir):
            return self.client.post(
                "/api/submissions",
                data=form,
                content_type="multipart/form-data",
            )

    def test_own_work_with_standard_license(self):
        res = self._post(self._form())
        self.assertEqual(res.status_code, 200)
        sub = res.get_json()["submission"]
        self.assertEqual(sub["work_origin"], "own")
        self.assertEqual(sub["authorship"], "self")
        self.assertEqual(sub["license"], "CC BY-SA 4.0")

    def test_ai_authorship_is_rejected(self):
        res = self._post(self._form(authorship="ai"))
        self.assertEqual(res.status_code, 400)
        self.assertIn("AI-generated", res.get_json()["error"])

    def test_other_work_requires_author_and_source(self):
        res = self._post(self._form(work_origin="other"))
        self.assertEqual(res.status_code, 400)

        form = self._form(
            work_origin="other",
            source_author="Jane Doe",
            source_url="https://example.org/photo",
        )
        res = self._post(form)
        self.assertEqual(res.status_code, 200)
        sub = res.get_json()["submission"]
        self.assertEqual(sub["source_author"], "Jane Doe")
        self.assertEqual(sub["source_url"], "https://example.org/photo")

    def test_custom_license_template_is_normalized(self):
        res = self._post(self._form(license="other", license_other="cc-by-sa-3.0"))
        self.assertEqual(res.status_code, 200)
        sub = res.get_json()["submission"]
        self.assertEqual(sub["license"], "{{cc-by-sa-3.0}}")
        self.assertEqual(sub["license_wikitext"], "{{cc-by-sa-3.0}}")
        self.assertEqual(config.resolve_license(sub["license"], sub["license_wikitext"]), "{{cc-by-sa-3.0}}")

    def test_invalid_custom_license_is_rejected(self):
        res = self._post(self._form(license="other", license_other="<script>bad</script>"))
        self.assertEqual(res.status_code, 400)

    def test_site_type_is_saved_with_wikidata_qid(self):
        res = self._post(self._form())
        self.assertEqual(res.status_code, 200)
        sub = res.get_json()["submission"]
        self.assertEqual(sub["site_type"], "place")
        self.assertEqual(sub["site_type_qid"], "Q618123")

    def test_pulled_wikidata_type_is_saved(self):
        res = self._post(self._form(
            site_type="wikidata:Q16970",
            site_type_label="church",
            site_type_qid="Q16970",
        ))
        self.assertEqual(res.status_code, 200)
        sub = res.get_json()["submission"]
        self.assertEqual(sub["site_type"], "church")
        self.assertEqual(sub["site_type_qid"], "Q16970")

    def test_description_supports_other_work_and_custom_license(self):
        text = wm_commons.build_description_text(
            "Tinubu Square",
            "A photo",
            (6.45, 3.39),
            "Tester",
            "{{cc-by-sa-3.0}}",
            license_wikitext="{{cc-by-sa-3.0}}",
            work_origin="other",
            source_author="Jane Doe",
            source_url="https://example.org/photo",
        )
        self.assertIn("|source=https://example.org/photo", text)
        self.assertIn("|author=Jane Doe", text)
        self.assertIn("{{cc-by-sa-3.0}}", text)
        self.assertNotIn("{{own}}", text)


if __name__ == "__main__":
    unittest.main()

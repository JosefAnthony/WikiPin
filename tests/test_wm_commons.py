import hashlib
import io
import os
import tempfile
import unittest
from unittest.mock import MagicMock

import wm_commons


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class UploadCommentTests(unittest.TestCase):
    def setUp(self):
        self.token_response = _Response(
            {"query": {"tokens": {"csrftoken": "csrf-token"}}}
        )
        handle, self.photo_path = tempfile.mkstemp(suffix=".jpeg")
        os.write(handle, b"photo-bytes")
        os.close(handle)

    def tearDown(self):
        try:
            os.remove(self.photo_path)
        except OSError:
            pass

    def _session(self, *post_responses):
        session = MagicMock()
        session.get.return_value = self.token_response
        session.post.side_effect = list(post_responses)
        return session

    def test_upload_comment_is_separate_from_description_wikitext(self):
        description = wm_commons.build_description_text(
            "RCCG, Christ the Life Parish",
            "local parish of the Redeemed Christian Church of God in Nigeria",
            (8.970767366444422, 7.509684712956521),
            "JosefAnthony",
            "CC BY-SA 4.0",
        )
        session = self._session(
            _Response(
                {
                    "upload": {
                        "result": "Success",
                        "filename": "RCCG_Christ_the_Life_Parish.jpeg",
                    }
                }
            )
        )

        filename = wm_commons.upload(
            session,
            self.photo_path,
            "RCCG_Christ_the_Life_Parish.jpeg",
            description,
            comment="Uploaded using Naija Wiki Tourist Mapper",
        )

        self.assertEqual(filename, "RCCG_Christ_the_Life_Parish.jpeg")
        data = session.post.call_args.kwargs["data"]
        self.assertEqual(data["text"], description)
        self.assertIn("{{Information", data["text"])
        self.assertIn("{{Location dec|", data["text"])
        self.assertIn("{{cc-by-sa-4.0}}", data["text"])
        self.assertEqual(
            data["comment"], "Uploaded using Naija Wiki Tourist Mapper"
        )
        self.assertNotIn("{{Information", data["comment"])
        self.assertNotIn("{{Location dec", data["comment"])
        self.assertNotIn("{{cc-by-sa-4.0}}", data["comment"])
        self.assertNotEqual(data["comment"], data["text"])

    def test_default_upload_comment_is_concise(self):
        description = "=={{int:filedesc}}==\n{{Information}}\n"
        session = self._session(
            _Response(
                {"upload": {"result": "Success", "filename": "Example.jpeg"}}
            )
        )

        wm_commons.upload(session, self.photo_path, "Example.jpeg", description)

        data = session.post.call_args.kwargs["data"]
        self.assertEqual(data["comment"], wm_commons.DEFAULT_UPLOAD_COMMENT)
        self.assertEqual(data["text"], description)

    def test_normalized_filename_retry_keeps_comment_concise(self):
        description = "=={{int:filedesc}}==\n{{Information}}\n"
        session = self._session(
            _Response(
                {
                    "upload": {
                        "result": "Warning",
                        "warnings": {"badfilename": "Example.jpeg"},
                        "filekey": "stash-key",
                    }
                }
            ),
            _Response(
                {"upload": {"result": "Success", "filename": "Example.jpeg"}}
            ),
        )

        wm_commons.upload(
            session,
            self.photo_path,
            "Example__file.jpeg",
            description,
            comment="Uploaded using Naija Wiki Tourist Mapper",
        )

        first, second = session.post.call_args_list
        for call in (first, second):
            self.assertEqual(
                call.kwargs["data"]["comment"],
                "Uploaded using Naija Wiki Tourist Mapper",
            )
            self.assertEqual(call.kwargs["data"]["text"], description)
            self.assertNotEqual(
                call.kwargs["data"]["comment"], call.kwargs["data"]["text"]
            )
        self.assertEqual(second.kwargs["data"]["filekey"], "stash-key")


class DuplicateLookupTests(unittest.TestCase):
    def test_search_categories_returns_clean_names(self):
        session = MagicMock()
        session.get.return_value = _Response({
            "query": {
                "search": [
                    {"title": "Category:Wiki Loves Monuments"},
                    {"title": "Category:Wiki Loves Earth"},
                    {"title": "Category:Wiki Loves Monuments"},
                    {"title": ""},
                ]
            }
        })
        results = wm_commons.search_categories("Category:Wiki Loves", session=session)
        self.assertEqual(results, ["Wiki Loves Monuments", "Wiki Loves Earth"])
        params = session.get.call_args.kwargs["params"]
        self.assertEqual(params["action"], "query")
        self.assertEqual(params["list"], "search")
        self.assertEqual(params["srnamespace"], "14")
        self.assertEqual(params["srsearch"], "Wiki Loves")
        self.assertEqual(params["format"], "json")

    def test_search_categories_ignores_empty_queries(self):
        session = MagicMock()
        self.assertEqual(wm_commons.search_categories("   ", session=session), [])
        session.get.assert_not_called()

    def test_find_duplicates_returns_file_metadata(self):
        session = MagicMock()
        session.get.return_value = _Response({
            "query": {
                "allimages": [{
                    "name": "Tinubu_Square.jpg",
                    "url": "https://upload.wikimedia.org/wikipedia/commons/a/ab/Tinubu_Square.jpg",
                    "user": "Uploader",
                    "timestamp": "2026-01-01T00:00:00Z",
                    "size": 1234,
                    "mime": "image/jpeg",
                }]
            }
        })

        matches = wm_commons.find_duplicates(session, "a" * 40)

        self.assertEqual(len(matches), 1)
        match = matches[0]
        self.assertEqual(match["name"], "Tinubu_Square.jpg")
        self.assertEqual(match["title"], "File:Tinubu Square.jpg")
        self.assertEqual(
            match["page_url"],
            "https://commons.wikimedia.org/wiki/File:Tinubu_Square.jpg",
        )
        params = session.get.call_args.kwargs["params"]
        self.assertEqual(params["list"], "allimages")
        self.assertEqual(params["aisha1"], "a" * 40)

    def test_find_duplicate_returns_first_name(self):
        session = MagicMock()
        session.get.return_value = _Response({
            "query": {"allimages": [{"name": "Tinubu_Square.jpg"}]}
        })

        self.assertEqual(
            wm_commons.find_duplicate(session, "b" * 40), "Tinubu_Square.jpg"
        )

    def test_commons_filename_can_include_unique_suffix(self):
        self.assertEqual(
            wm_commons.build_commons_filename("Tinubu Square", "jpg", suffix="a1b2c3d4"),
            "Tinubu_Square_A1b2c3d4.jpg",
        )

    def test_sha1_stream_hashes_and_rewinds(self):
        stream = io.BytesIO(b"photo-bytes")
        expected = hashlib.sha1(b"photo-bytes").hexdigest()

        self.assertEqual(wm_commons.sha1_stream(stream), expected)
        self.assertEqual(stream.read(), b"photo-bytes")


if __name__ == "__main__":
    unittest.main()

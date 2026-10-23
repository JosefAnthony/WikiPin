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


if __name__ == "__main__":
    unittest.main()

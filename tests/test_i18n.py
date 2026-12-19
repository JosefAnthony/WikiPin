import re
import unittest

import app as app_module
import i18n

PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


class LocaleFileTests(unittest.TestCase):
    def test_every_supported_language_has_translations(self):
        for language in i18n.LANGUAGES:
            code = language["code"]
            if code == "en":
                continue
            self.assertIn(code, i18n.TRANSLATIONS, code)
            self.assertTrue(i18n.TRANSLATIONS[code], code)

    def test_translations_preserve_placeholders(self):
        for code, catalog in i18n.TRANSLATIONS.items():
            for source, translated in catalog.items():
                self.assertIsInstance(translated, str, (code, source))
                self.assertTrue(translated.strip(), (code, source))
                self.assertEqual(
                    set(PLACEHOLDER_RE.findall(translated)),
                    set(PLACEHOLDER_RE.findall(source)),
                    f"placeholder mismatch in {code} for: {source!r} -> {translated!r}",
                )

    def test_translate_falls_back_to_english(self):
        self.assertEqual(i18n.translate("Language", "en"), "Language")
        self.assertEqual(i18n.translate("Not a real key", "fr"), "Not a real key")
        self.assertEqual(
            i18n.translate("{count} photos", "fr", count=3),
            i18n.translate("{count} photos", "fr").replace("{count}", "3"),
        )


class InterfaceLanguageTests(unittest.TestCase):
    def setUp(self):
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

    def test_language_route_stores_selection_and_redirects(self):
        res = self.client.get("/language?lang=fr&next=/map")
        self.assertEqual(res.status_code, 302)
        self.assertTrue(res.headers["Location"].endswith("/map"))
        with self.client.session_transaction() as sess:
            self.assertEqual(sess["ui_language"], "fr")
        res = self.client.get("/language?lang=fr-ca")
        self.assertEqual(res.status_code, 302)
        with self.client.session_transaction() as sess:
            self.assertEqual(sess["ui_language"], "fr")

    def test_language_route_rejects_unsupported_codes(self):
        res = self.client.get("/language?lang=xx-invalid")
        self.assertEqual(res.status_code, 400)

    def test_language_route_blocks_external_redirects(self):
        res = self.client.get("/language?lang=fr&next=//evil.example/")
        self.assertEqual(res.status_code, 302)
        self.assertNotIn("evil.example", res.headers["Location"])

    def test_home_page_uses_selected_language(self):
        with self.client.session_transaction() as sess:
            sess["ui_language"] = "fr"
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        translated = i18n.translate("Language", "fr")
        self.assertIn(f'<html lang="fr"', html)
        self.assertIn(translated, html)
        self.assertIn(f'value="fr" selected', html)

    def test_arabic_sets_rtl_direction(self):
        with self.client.session_transaction() as sess:
            sess["ui_language"] = "ar"
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn('<html lang="ar" dir="rtl">', html)

    def test_api_errors_follow_interface_language(self):
        with self.client.session_transaction() as sess:
            sess["ui_language"] = "fr"
        res = self.client.get("/api/wikidata/item/not-a-qid")
        self.assertEqual(res.status_code, 404)
        self.assertEqual(
            res.get_json()["error"],
            i18n.translate("Wikidata item not found.", "fr"),
        )

    def test_map_page_uses_selected_language(self):
        with self.client.session_transaction() as sess:
            sess["ui_language"] = "es"
        res = self.client.get("/map")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn(f'<html lang="es"', html)
        self.assertIn(i18n.translate("Published places", "es"), html)
        self.assertIn("window.TM_I18N", html)


if __name__ == "__main__":
    unittest.main()

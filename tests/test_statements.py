import io
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from werkzeug.datastructures import MultiDict

import app as app_module
import db
import wm_wikidata


class FakeLanguageValues:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, language=None):
        return self.values.get(language)

    def set(self, language, value):
        self.values[language] = value


class FakeClaims:
    def __init__(self):
        self.claims = {}

    def get(self, prop):
        return self.claims.get(prop, [])

    def add(self, claim):
        prop = getattr(claim, "prop_nr", None) or getattr(
            getattr(claim, "mainsnak", None), "property_number", None
        )
        self.claims.setdefault(prop, []).append(claim)


class FakeEntity:
    def __init__(self, qid=None):
        self.id = qid
        self.labels = FakeLanguageValues()
        self.descriptions = FakeLanguageValues()
        self.claims = FakeClaims()

    def write(self, **kwargs):
        if self.id is None:
            self.id = "Q999"


class FakeItem:
    def __init__(self, existing):
        self.existing = existing

    def get(self, entity_id=None, **kwargs):
        return self.existing

    def new(self):
        return self.existing


class NormalizeStatementsTests(unittest.TestCase):
    def test_normalizes_supported_statement_types(self):
        statements = wm_wikidata.normalize_statements(json.dumps([
            {
                "property": "p1082", "property_label": "population",
                "datatype": "quantity", "value": "1200",
            },
            {
                "property": "P31", "datatype": "wikibase-item",
                "value": "q5", "value_label": "human",
            },
            {
                "property": "P856", "datatype": "url",
                "value": "https://example.org",
            },
            {
                "property": "P571", "datatype": "time",
                "value": "2024-05-01",
            },
            {
                "property": "P37", "datatype": "monolingualtext",
                "value": "English", "language": "en",
            },
        ]))
        self.assertEqual([s["property"] for s in statements],
                         ["P1082", "P31", "P856", "P571", "P37"])
        self.assertEqual(statements[1]["value"], "Q5")
        self.assertEqual(statements[4]["language"], "en")

    def test_deduplicates_identical_statements(self):
        statements = wm_wikidata.normalize_statements([
            {"property": "P856", "datatype": "url", "value": "https://example.org"},
            {"property": "P856", "datatype": "url", "value": "https://example.org"},
        ])
        self.assertEqual(len(statements), 1)

    def test_rejects_bad_values_and_unsupported_types(self):
        bad = [
            [{"property": "P31", "datatype": "wikibase-item", "value": "human"}],
            [{"property": "P571", "datatype": "time", "value": "not-a-date"}],
            [{"property": "P1082", "datatype": "quantity", "value": "abc"}],
            [{"property": "P856", "datatype": "url", "value": "ftp://example.org"}],
            [{"property": "P1", "datatype": "geoshape", "value": "x"}],
            [{"property": "not-a-prop", "datatype": "string", "value": "x"}],
        ]
        for value in bad:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    wm_wikidata.normalize_statements(value)


class FakeEditableClaim:
    def __init__(self, claim_id, prop, datatype, value):
        self.id = claim_id
        self.prop_nr = prop
        self.removed = False
        self.mainsnak = SimpleNamespace(
            property_number=prop,
            datavalue={"value": value},
            datatype=datatype,
        )

    def remove(self):
        self.removed = True


class ExistingStatementDetailsTests(unittest.TestCase):
    def test_get_item_details_returns_all_supported_statements(self):
        entity_response = MagicMock()
        entity_response.json.return_value = {
            "entities": {
                "Q1": {
                    "labels": {"en": {"value": "Example"}},
                    "descriptions": {"en": {"value": "desc"}},
                    "claims": {
                        "P31": [{
                            "id": "Q1$type",
                            "mainsnak": {
                                "snaktype": "value",
                                "datatype": "wikibase-item",
                                "datavalue": {"value": {"id": "Q5"}},
                            },
                        }],
                        "P1082": [{
                            "id": "Q1$pop",
                            "mainsnak": {
                                "snaktype": "value",
                                "datatype": "quantity",
                                "datavalue": {"value": {
                                    "amount": "+1200", "unit": "1",
                                }},
                            },
                        }],
                        "P856": [{
                            "id": "Q1$url",
                            "mainsnak": {
                                "snaktype": "value",
                                "datatype": "url",
                                "datavalue": {"value": "https://example.org"},
                            },
                        }],
                        "P571": [{
                            "id": "Q1$date",
                            "mainsnak": {
                                "snaktype": "value",
                                "datatype": "time",
                                "datavalue": {"value": {
                                    "time": "+2024-05-01T00:00:00Z",
                                }},
                            },
                        }],
                        "P2046": [{
                            "id": "Q1$area",
                            "mainsnak": {
                                "snaktype": "value",
                                "datatype": "quantity",
                                "datavalue": {"value": {
                                    "amount": "+12.5",
                                    "unit": "http://www.wikidata.org/entity/Q35852",
                                }},
                            },
                        }],
                        "P625": [{
                            "id": "Q1$coord",
                            "mainsnak": {
                                "snaktype": "value",
                                "datatype": "globe-coordinate",
                                "datavalue": {"value": {
                                    "latitude": 6.45, "longitude": 3.39,
                                }},
                            },
                        }],
                    },
                }
            }
        }
        meta_response = MagicMock()
        meta_response.json.return_value = {
            "entities": {
                "P31": {"labels": {"en": {"value": "instance of"}}, "datatype": "wikibase-item"},
                "Q5": {"labels": {"en": {"value": "human"}}},
                "P1082": {"labels": {"en": {"value": "population"}}, "datatype": "quantity"},
                "P856": {"labels": {"en": {"value": "official website"}}, "datatype": "url"},
                "P571": {"labels": {"en": {"value": "inception"}}, "datatype": "time"},
                "P2046": {"labels": {"en": {"value": "area"}}, "datatype": "quantity"},
                "Q35852": {"labels": {"en": {"value": "square kilometre"}}},
                "P625": {"labels": {"en": {"value": "coordinate location"}}, "datatype": "globe-coordinate"},
            }
        }
        with patch.object(
            wm_wikidata.requests, "get", side_effect=[entity_response, meta_response]
        ):
            details = wm_wikidata.get_item_details("Q1")

        by_prop = {s["property"]: s for s in details["statements"]}
        self.assertEqual(by_prop["P31"]["value"], "Q5")
        self.assertEqual(by_prop["P31"]["value_label"], "human")
        self.assertEqual(by_prop["P31"]["claim_id"], "Q1$type")
        self.assertEqual(by_prop["P1082"]["value"], "1200")
        self.assertEqual(by_prop["P1082"]["property_label"], "population")
        self.assertEqual(by_prop["P856"]["value"], "https://example.org")
        self.assertEqual(by_prop["P571"]["value"], "2024-05-01")
        self.assertEqual(by_prop["P2046"]["unit"], "Q35852")
        self.assertEqual(by_prop["P2046"]["unit_label"], "square kilometre")
        self.assertTrue(by_prop["P625"]["readonly"])
        self.assertEqual(by_prop["P625"]["value_label"], "6.45, 3.39")

    def test_normalize_accepts_existing_claim_edits_and_removals(self):
        statements = wm_wikidata.normalize_statements([
            {
                "property": "P1082", "datatype": "quantity", "value": "2000",
                "claim_id": "Q1$pop", "unit": "Q35852",
            },
            {
                "property": "P856", "datatype": "url", "value": "",
                "claim_id": "Q1$url", "removed": True,
            },
            {
                "property": "P625", "datatype": "globe-coordinate", "value": "",
                "value_label": "6.45, 3.39", "claim_id": "Q1$coord", "readonly": True,
            },
        ])
        self.assertEqual(statements[0]["claim_id"], "Q1$pop")
        self.assertEqual(statements[0]["unit"], "Q35852")
        self.assertTrue(statements[1]["removed"])
        self.assertTrue(statements[2]["readonly"])


class CustomStatementPublishTests(unittest.TestCase):
    def test_create_item_adds_statements_and_skips_existing(self):
        entity = FakeEntity(qid="Q1")
        existing_claim = MagicMock()
        existing_claim.mainsnak.datavalue = {"value": "https://example.org"}
        entity.claims.claims["P856"] = [existing_claim]
        fake_item = FakeItem(entity)
        fake_wbi = MagicMock()
        fake_wbi.item = fake_item

        statements = wm_wikidata.normalize_statements([
            {"property": "P856", "datatype": "url", "value": "https://example.org"},
            {"property": "P1082", "datatype": "quantity", "value": "1200"},
            {"property": "P31", "datatype": "wikibase-item", "value": "Q5"},
        ])
        with patch.object(wm_wikidata, "_login", return_value=fake_wbi), patch.object(
            wm_wikidata.config, "LIVE_WM_WRITES", True
        ):
            result = wm_wikidata.create_item(
                access_token={"key": "key", "secret": "secret"},
                site_name="Example",
                description="desc",
                lat=6.45,
                lon=3.39,
                commons_file="Example.jpg",
                qid="Q1",
                statements=statements,
            )

        self.assertEqual(result, ("Q1", False))
        # The matching P856 URL is not duplicated; the other two are added.
        self.assertEqual(len(entity.claims.get("P856")), 1)
        self.assertEqual(len(entity.claims.get("P1082")), 1)
        self.assertEqual(len(entity.claims.get("P31")), 1)
        # Auto-generated P625 and P18 claims are still added.
        self.assertEqual(len(entity.claims.get("P625")), 1)
        self.assertEqual(len(entity.claims.get("P18")), 1)

    def test_existing_statements_can_be_updated_and_removed(self):
        entity = FakeEntity(qid="Q1")
        pop_claim = FakeEditableClaim(
            "Q1$pop", "P1082", "quantity", {"amount": "+1000", "unit": "1"}
        )
        url_claim = FakeEditableClaim(
            "Q1$url", "P856", "url", "https://old.example"
        )
        unchanged_claim = FakeEditableClaim(
            "Q1$type", "P31", "wikibase-item", {"id": "Q5"}
        )
        entity.claims.claims = {
            "P1082": [pop_claim],
            "P856": [url_claim],
            "P31": [unchanged_claim],
        }
        fake_wbi = MagicMock()
        fake_wbi.item = FakeItem(entity)

        statements = wm_wikidata.normalize_statements([
            {
                "property": "P1082", "datatype": "quantity", "value": "2000",
                "claim_id": "Q1$pop",
            },
            {
                "property": "P856", "datatype": "url", "value": "",
                "claim_id": "Q1$url", "removed": True,
            },
        ])
        with patch.object(wm_wikidata, "_login", return_value=fake_wbi), patch.object(
            wm_wikidata.config, "LIVE_WM_WRITES", True
        ):
            result = wm_wikidata.create_item(
                access_token={"key": "key", "secret": "secret"},
                site_name="Example",
                description="desc",
                lat=6.45,
                lon=3.39,
                commons_file="Example.jpg",
                qid="Q1",
                statements=statements,
            )

        self.assertEqual(result, ("Q1", False))
        self.assertTrue(pop_claim.removed)
        pop_claims = entity.claims.get("P1082")
        self.assertEqual(len(pop_claims), 2)
        new_pop = pop_claims[-1]
        self.assertNotEqual(getattr(new_pop, "id", None), "Q1$pop")
        self.assertTrue(url_claim.removed)
        self.assertEqual(len(entity.claims.get("P856")), 1)
        # Unchanged existing P31 is kept untouched, so no duplicate is added.
        self.assertEqual(entity.claims.get("P31"), [unchanged_claim])


class StatementApiTests(unittest.TestCase):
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

    def _form(self, statements):
        values = {
            "site_name": "Tinubu Square",
            "site_type": "place",
            "latitude": "6.45407",
            "longitude": "3.39467",
            "work_origin": "own",
            "authorship": "self",
            "license": "CC BY-SA 4.0",
            "new_item_confirmed": "1",
            "statements": statements,
        }
        form = MultiDict(values)
        form.add("photo", (io.BytesIO(b"photo-bytes"), "photo.jpg"))
        return form

    def test_submission_saves_statements(self):
        payload = json.dumps([
            {
                "property": "P1082",
                "property_label": "population",
                "datatype": "quantity",
                "value": "1200",
            },
            {
                "property": "P31",
                "property_label": "instance of",
                "datatype": "wikibase-item",
                "value": "Q5",
                "value_label": "human",
            },
        ])
        with patch.object(app_module.config, "UPLOAD_FOLDER", self.upload_dir):
            res = self.client.post(
                "/api/submissions",
                data=self._form(payload),
                content_type="multipart/form-data",
            )
        self.assertEqual(res.status_code, 200)
        body = res.get_json()["submission"]
        self.assertEqual(len(body["statements"]), 2)
        saved = db.get_submission(body["id"])
        self.assertEqual(json.loads(saved["statements"])[1]["value_label"], "human")

    def test_submission_rejects_invalid_statement(self):
        with patch.object(app_module.config, "UPLOAD_FOLDER", self.upload_dir):
            res = self.client.post(
                "/api/submissions",
                data=self._form(json.dumps([
                    {"property": "P31", "datatype": "wikibase-item", "value": "not-a-qid"}
                ])),
                content_type="multipart/form-data",
            )
        self.assertEqual(res.status_code, 400)
        self.assertIn("Statement 1", res.get_json()["error"])

    def test_property_and_value_search_endpoints(self):
        search_response = MagicMock()
        search_response.json.return_value = {
            "search": [{
                "id": "P1082",
                "label": "population",
                "description": "number of people",
                "datatype": "quantity",
            }]
        }
        with patch.object(wm_wikidata.requests, "get", return_value=search_response) as mock_get:
            res = self.client.get("/api/wikidata/properties/search?q=population")
        self.assertEqual(res.status_code, 200)
        result = res.get_json()["results"][0]
        self.assertEqual(result["id"], "P1082")
        self.assertEqual(result["datatype"], "quantity")
        self.assertEqual(mock_get.call_args.kwargs["params"]["type"], "property")

        with patch.object(wm_wikidata.requests, "get", return_value=search_response) as mock_get:
            res = self.client.get("/api/wikidata/entities/search?q=something&type=item")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(mock_get.call_args.kwargs["params"]["type"], "item")


if __name__ == "__main__":
    unittest.main()

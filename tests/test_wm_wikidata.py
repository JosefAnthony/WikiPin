import unittest
from unittest.mock import MagicMock, patch

from wikibaseintegrator.wbi_exceptions import MWApiError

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
        prop = getattr(claim, "prop_nr", None)
        self.claims.setdefault(prop, []).append(claim)


class FakeEntity:
    def __init__(self, qid=None, labels=None, descriptions=None):
        self.id = qid
        self.labels = FakeLanguageValues(labels)
        self.descriptions = FakeLanguageValues(descriptions)
        self.claims = FakeClaims()
        self.write_kwargs = None

    def write(self, **kwargs):
        self.write_kwargs = kwargs
        if self.id is None:
            self.id = "Q999"


class FakeItem:
    def __init__(self, existing=None, new_entity=None):
        self.existing = existing
        self.new_entity = new_entity

    def get(self, entity_id=None, **kwargs):
        return self.existing

    def new(self):
        if self.new_entity is None:
            self.new_entity = FakeEntity()
        return self.new_entity


class CreateItemTests(unittest.TestCase):
    def _create(self, fake_item, qid=None):
        fake_wbi = MagicMock()
        fake_wbi.item = fake_item
        with patch.object(wm_wikidata, "_login", return_value=fake_wbi), patch.object(
            wm_wikidata.config, "LIVE_WM_WRITES", True
        ):
            return wm_wikidata.create_item(
                access_token={"key": "key", "secret": "secret"},
                site_name="RCCG, Christ the Life Parish",
                description="local parish of the Redeemed Christian Church of God in Nigeria",
                lat=8.970767366444422,
                lon=7.509684712956521,
                commons_file="RCCG_Christ_the_Life_Parish.jpeg",
                qid=qid,
            )

    def test_new_item_gets_label_and_description(self):
        fake_item = FakeItem()

        result = self._create(fake_item)

        self.assertEqual(result, ("Q999", True))
        entity = fake_item.new_entity
        self.assertEqual(
            entity.labels.values["en"], "RCCG, Christ the Life Parish"
        )
        self.assertEqual(
            entity.descriptions.values["en"],
            "local parish of the Redeemed Christian Church of God in Nigeria",
        )
        self.assertIsNotNone(entity.write_kwargs)
        self.assertEqual(entity.write_kwargs.get("maxlag"), 0)

    def test_existing_item_missing_label_is_repaired(self):
        existing = FakeEntity(qid="Q141817527")
        fake_item = FakeItem(existing=existing)

        result = self._create(fake_item, qid="Q141817527")

        self.assertEqual(result, ("Q141817527", False))
        self.assertEqual(
            existing.labels.values["en"], "RCCG, Christ the Life Parish"
        )
        self.assertEqual(
            existing.descriptions.values["en"],
            "local parish of the Redeemed Christian Church of God in Nigeria",
        )

    def test_permission_error_suggests_signing_in_again(self):
        entity = FakeEntity()

        def fail_write(**kwargs):
            raise MWApiError(
                {
                    "code": "permissiondenied",
                    "info": "You do not have the permissions needed to carry out this action.",
                }
            )

        entity.write = fail_write
        fake_item = FakeItem(new_entity=entity)

        with self.assertRaises(RuntimeError) as raised:
            self._create(fake_item)

        self.assertIn("sign out and sign in again", str(raised.exception))

    def test_existing_label_and_description_are_not_overwritten(self):
        existing = FakeEntity(
            qid="Q1",
            labels={"en": "Community label"},
            descriptions={"en": "Community description"},
        )
        fake_item = FakeItem(existing=existing)

        self._create(fake_item, qid="Q1")

        self.assertEqual(existing.labels.values["en"], "Community label")
        self.assertEqual(
            existing.descriptions.values["en"], "Community description"
        )


if __name__ == "__main__":
    unittest.main()

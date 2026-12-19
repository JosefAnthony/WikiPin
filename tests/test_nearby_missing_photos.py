import unittest
from unittest.mock import Mock, patch

import app as app_module
import wm_wikidata


def _mock_response(payload):
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = payload
    return response


class NearbyMissingPhotosUnitTests(unittest.TestCase):
    def test_filters_items_with_usable_p18_and_sorts_by_distance(self):
        geosearch_payload = {
            "query": {
                "geosearch": [
                    {"title": "Q3", "lat": 6.53, "lon": 3.39, "dist": 900},
                    {"title": "Q1", "lat": 6.52, "lon": 3.38, "dist": 120},
                    {"title": "Q2", "lat": 6.525, "lon": 3.385, "dist": 450},
                    {"title": "Category:IgnoreMe", "lat": 6.52, "lon": 3.38, "dist": 10},
                    {"title": "Q1", "lat": 6.52, "lon": 3.38, "dist": 120},
                ]
            }
        }
        entities_payload = {
            "entities": {
                "Q1": {
                    "id": "Q1",
                    "labels": {"en": {"value": "Old Market"}},
                    "descriptions": {"en": {"value": "Historic market"}},
                    "claims": {
                        "P31": [
                            {
                                "mainsnak": {
                                    "snaktype": "value",
                                    "datavalue": {"value": {"id": "Q330284"}},
                                }
                            }
                        ],
                        # Deprecated P18 should NOT hide this item.
                        "P18": [
                            {
                                "rank": "deprecated",
                                "mainsnak": {
                                    "snaktype": "value",
                                    "datavalue": {"value": "Wrong.jpg"},
                                },
                            }
                        ],
                    },
                },
                "Q2": {
                    "id": "Q2",
                    "labels": {"en": {"value": "Central Bridge"}},
                    "descriptions": {"en": {"value": "Bridge"}},
                    "claims": {
                        "P18": [
                            {
                                "rank": "normal",
                                "mainsnak": {
                                    "snaktype": "value",
                                    "datavalue": {"value": "Bridge.jpg"},
                                },
                            }
                        ]
                    },
                },
                "Q3": {
                    "id": "Q3",
                    "labels": {"fr": {"value": "Grande Mosquée"}, "en": {"value": "Great Mosque"}},
                    "descriptions": {"en": {"value": "Place of worship"}},
                    "claims": {"P31": []},
                },
            }
        }
        type_labels_payload = {
            "entities": {
                "Q330284": {"id": "Q330284", "labels": {"en": {"value": "market"}}}
            }
        }

        with patch.object(
            wm_wikidata.requests,
            "get",
            side_effect=[
                _mock_response(geosearch_payload),
                _mock_response(entities_payload),
                _mock_response(type_labels_payload),
            ],
        ) as mock_get:
            result = wm_wikidata.find_nearby_missing_photos(
                6.52, 3.38, radius_m=50000, limit=10, lang="fr"
            )

        self.assertEqual(mock_get.call_count, 3)
        geo_params = mock_get.call_args_list[0].kwargs["params"]
        self.assertEqual(geo_params["gsradius"], "10000")
        self.assertEqual(geo_params["gsnamespace"], "0")

        self.assertEqual(result["total_checked"], 3)
        self.assertEqual(result["with_photos_count"], 1)
        self.assertEqual(result["missing_count"], 2)
        self.assertEqual(result["radius"], 10000)

        places = result["places"]
        self.assertEqual([p["id"] for p in places], ["Q1", "Q3"])
        self.assertEqual(places[0]["label"], "Old Market")
        self.assertEqual(places[0]["instance_of"], [{"id": "Q330284", "label": "market"}])
        self.assertEqual(places[1]["label"], "Grande Mosquée")
        self.assertEqual(places[1]["description"], "Place of worship")
        self.assertFalse(places[0]["has_image"])

    def test_empty_geosearch_skips_follow_up_calls(self):
        with patch.object(
            wm_wikidata.requests,
            "get",
            return_value=_mock_response({"query": {"geosearch": []}}),
        ) as mock_get:
            result = wm_wikidata.find_nearby_missing_photos(6.52, 3.38, radius_m=50)

        self.assertEqual(mock_get.call_count, 1)
        self.assertEqual(result["radius"], 100)
        self.assertEqual(result["places"], [])
        self.assertEqual(result["total_checked"], 0)

    def test_rejects_invalid_coordinates(self):
        with self.assertRaises(ValueError):
            wm_wikidata.find_nearby_missing_photos(95, 0)
        with self.assertRaises(ValueError):
            wm_wikidata.find_nearby_missing_photos(0, -181)
        with self.assertRaises(ValueError):
            wm_wikidata.find_nearby_missing_photos(float("nan"), 3.0)


class NearbyApiAndMapTests(unittest.TestCase):
    def setUp(self):
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

    def test_nearby_requires_coordinates(self):
        res = self.client.get("/api/wikidata/nearby")
        self.assertEqual(res.status_code, 400)
        self.assertIn("error", res.get_json())

    def test_nearby_rejects_out_of_range_coordinates(self):
        res = self.client.get("/api/wikidata/nearby?lat=120&lon=3.4")
        self.assertEqual(res.status_code, 400)

    def test_nearby_returns_results_and_passes_ui_language(self):
        fake_result = {
            "places": [
                {
                    "id": "Q42",
                    "label": "Test Landmark",
                    "description": "Needs a photo",
                    "latitude": 6.5,
                    "longitude": 3.4,
                    "distance_m": 250,
                    "url": "https://www.wikidata.org/wiki/Q42",
                    "has_image": False,
                    "instance_of": [],
                }
            ],
            "total_checked": 4,
            "missing_count": 1,
            "with_photos_count": 3,
            "radius": 3000,
            "latitude": 6.5,
            "longitude": 3.4,
        }
        with self.client.session_transaction() as sess:
            sess["ui_language"] = "fr"

        with patch.object(
            app_module.wm_wikidata, "find_nearby_missing_photos", return_value=fake_result
        ) as mock_find:
            res = self.client.get("/api/wikidata/nearby?lat=6.5&lon=3.4&radius=3000&limit=15")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["places"][0]["id"], "Q42")
        mock_find.assert_called_once_with(6.5, 3.4, radius_m=3000, limit=15, lang="fr")

    def test_nearby_returns_502_on_upstream_error(self):
        with patch.object(
            app_module.wm_wikidata,
            "find_nearby_missing_photos",
            side_effect=RuntimeError("Wikidata unavailable"),
        ):
            res = self.client.get("/api/wikidata/nearby?lat=6.5&lon=3.4")

        self.assertEqual(res.status_code, 502)
        self.assertIn("Wikidata unavailable", res.get_json()["error"])

    def test_map_page_renders_photo_gap_finder_without_placeholder_question_marks(self):
        res = self.client.get("/map")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn('id="findNearbyBtn"', html)
        self.assertIn('id="searchAreaBtn"', html)
        self.assertIn('id="nearbyRadius"', html)
        self.assertIn("/api/wikidata/nearby", html)
        self.assertNotIn(">??<", html)


if __name__ == "__main__":
    unittest.main()


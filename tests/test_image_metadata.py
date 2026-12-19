import io
import unittest

from PIL import Image
from PIL.TiffImagePlugin import IFDRational

import image_metadata


def _jpeg_with_gps(lat_ref, latitude, lon_ref, longitude):
    image = Image.new("RGB", (10, 10), "white")
    exif = Image.Exif()
    exif[image_metadata.GPS_IFD_TAG] = {
        image_metadata.GPS_LATITUDE_REF: lat_ref,
        image_metadata.GPS_LATITUDE: tuple(IFDRational(v, 1) for v in latitude),
        image_metadata.GPS_LONGITUDE_REF: lon_ref,
        image_metadata.GPS_LONGITUDE: tuple(IFDRational(v, 1) for v in longitude),
    }
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif)
    buffer.seek(0)
    return buffer


class DmsConversionTests(unittest.TestCase):
    def test_converts_degrees_minutes_seconds(self):
        value = (6, 27, 0)
        self.assertAlmostEqual(image_metadata._dms_to_degrees(value), 6.45)

    def test_rejects_incomplete_or_non_numeric_values(self):
        self.assertIsNone(image_metadata._dms_to_degrees((6, 27)))
        self.assertIsNone(image_metadata._dms_to_degrees(("north", 27, 0)))


class GpsFromImageTests(unittest.TestCase):
    def test_reads_north_east_coordinates(self):
        with Image.open(_jpeg_with_gps("N", (6, 27, 0), "E", (3, 24, 0))) as image:
            latitude, longitude = image_metadata.gps_from_image(image)

        self.assertAlmostEqual(latitude, 6.45)
        self.assertAlmostEqual(longitude, 3.4)

    def test_applies_south_west_signs(self):
        with Image.open(_jpeg_with_gps("S", (6, 27, 0), "W", (3, 24, 0))) as image:
            latitude, longitude = image_metadata.gps_from_image(image)

        self.assertAlmostEqual(latitude, -6.45)
        self.assertAlmostEqual(longitude, -3.4)

    def test_returns_none_without_gps_metadata(self):
        with Image.open(_plain_jpeg()) as image:
            self.assertIsNone(image_metadata.gps_from_image(image))

    def test_handles_null_terminated_direction_refs(self):
        with Image.open(_jpeg_with_gps(b"S\x00", (6, 27, 0), b"W\x00", (3, 24, 0))) as image:
            latitude, longitude = image_metadata.gps_from_image(image)

        self.assertAlmostEqual(latitude, -6.45)
        self.assertAlmostEqual(longitude, -3.4)

    def test_returns_none_for_out_of_range_coordinates(self):
        with Image.open(_jpeg_with_gps("N", (100, 0, 0), "E", (3, 24, 0))) as image:
            self.assertIsNone(image_metadata.gps_from_image(image))


class XmpCoordinateTests(unittest.TestCase):
    def test_parses_xmp_degrees_minutes_with_hemisphere(self):
        self.assertAlmostEqual(image_metadata._parse_xmp_coordinate("6,27.0N"), 6.45)
        self.assertAlmostEqual(image_metadata._parse_xmp_coordinate("3,24.0W"), -3.4)

    def test_parses_xmp_degrees_minutes_seconds(self):
        self.assertAlmostEqual(image_metadata._parse_xmp_coordinate("6,27,0S"), -6.45)

    def test_rejects_non_coordinate_values(self):
        self.assertIsNone(image_metadata._parse_xmp_coordinate(""))
        self.assertIsNone(image_metadata._parse_xmp_coordinate("north"))


def _plain_jpeg():
    image = Image.new("RGB", (10, 10), "white")
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG")
    buffer.seek(0)
    return buffer


if __name__ == "__main__":
    unittest.main()

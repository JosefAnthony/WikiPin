"""Helpers for reading location metadata from uploaded photographs.

Wikimedia Commons accepts the photo's own EXIF metadata, so reusing the GPS
coordinates recorded by the camera/phone avoids asking contributors to type
them again.  Only metadata is read here; no image pixels are modified.
"""

import re

GPS_IFD_TAG = 0x8825
GPS_LATITUDE_REF = 1
GPS_LATITUDE = 2
GPS_LONGITUDE_REF = 3
GPS_LONGITUDE = 4


def _as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _dms_to_degrees(value):
    """Convert an EXIF (degrees, minutes, seconds) sequence to decimal degrees."""
    try:
        if not value or len(value) != 3:
            return None
        degrees, minutes, seconds = (_as_float(part) for part in value)
    except (TypeError, ValueError):
        return None
    if None in (degrees, minutes, seconds):
        return None
    return degrees + minutes / 60 + seconds / 3600


def _as_text(value):
    if isinstance(value, bytes):
        return value.decode("ascii", "ignore").strip("\x00 ").strip()
    return str(value or "").strip("\x00 ").strip()


def _coords_from_gps(gps):
    if not isinstance(gps, dict) or not gps:
        return None

    latitude = _dms_to_degrees(gps.get(GPS_LATITUDE))
    longitude = _dms_to_degrees(gps.get(GPS_LONGITUDE))
    if latitude is None or longitude is None:
        return None

    if _as_text(gps.get(GPS_LATITUDE_REF)).upper().startswith("S"):
        latitude = -latitude
    if _as_text(gps.get(GPS_LONGITUDE_REF)).upper().startswith("W"):
        longitude = -longitude

    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    return latitude, longitude


def _gps_from_exif(image):
    try:
        exif = image.getexif()
    except Exception:
        exif = None

    if exif:
        # Modern Pillow exposes the GPS IFD through get_ifd().
        try:
            gps = exif.get_ifd(GPS_IFD_TAG)
        except Exception:
            gps = None
        coordinates = _coords_from_gps(gps)
        if coordinates:
            return coordinates

        # Some files expose the GPS IFD directly on the EXIF mapping.
        try:
            gps = exif.get(GPS_IFD_TAG)
        except Exception:
            gps = None
        coordinates = _coords_from_gps(gps)
        if coordinates:
            return coordinates

    # Older Pillow versions / unusual files may only expose GPS via _getexif.
    try:
        legacy = image._getexif()
    except Exception:
        legacy = None
    if isinstance(legacy, dict):
        coordinates = _coords_from_gps(legacy.get(GPS_IFD_TAG))
        if coordinates:
            return coordinates
    return None


def _xmp_text(image):
    chunks = []
    try:
        info = getattr(image, "info", {}) or {}
        for key in ("xmp", "XML:com.adobe.xmp", "Raw profile type xmp"):
            value = info.get(key)
            if isinstance(value, bytes):
                chunks.append(value.decode("utf-8", "ignore"))
            elif isinstance(value, str):
                chunks.append(value)
    except Exception:
        pass
    return "\n".join(chunks)


def _parse_xmp_coordinate(value):
    text = _as_text(value)
    if not text:
        return None
    match = re.match(
        r"^([+-]?\d+(?:\.\d+)?)"
        r"(?:\s*,\s*(\d+(?:\.\d+)?))?"
        r"(?:\s*,\s*(\d+(?:\.\d+)?))?"
        r"\s*([NSEW])?$",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    degrees = float(match.group(1))
    minutes = float(match.group(2) or 0)
    seconds = float(match.group(3) or 0)
    sign = -1 if degrees < 0 else 1
    result = abs(degrees) + minutes / 60 + seconds / 3600
    hemisphere = (match.group(4) or "").upper()
    if hemisphere in ("S", "W"):
        result = -result
    elif hemisphere in ("N", "E"):
        result = abs(result)
    else:
        result *= sign
    return result


def _xmp_field(xmp, name):
    patterns = [
        rf'(?:\w+:)?{name}\s*=\s*["\']([^"\']+)["\']',
        rf"<(?:\w+:)?{name}>\s*([^<]+?)\s*</(?:\w+:)?{name}>",
    ]
    for pattern in patterns:
        match = re.search(pattern, xmp, re.IGNORECASE)
        if match:
            return match.group(1)
    return None


def _gps_from_xmp(image):
    xmp = _xmp_text(image)
    if not xmp:
        return None
    latitude = _parse_xmp_coordinate(_xmp_field(xmp, "GPSLatitude"))
    longitude = _parse_xmp_coordinate(_xmp_field(xmp, "GPSLongitude"))
    if latitude is None or longitude is None:
        return None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    return latitude, longitude


def gps_from_image(image):
    """Return ``(latitude, longitude)`` from an opened PIL image, or ``None``."""
    coordinates = _gps_from_exif(image)
    if coordinates:
        return coordinates
    return _gps_from_xmp(image)

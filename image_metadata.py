"""Helpers for reading location metadata from uploaded photographs.

Wikimedia Commons accepts the photo's own EXIF metadata, so reusing the GPS
coordinates recorded by the camera/phone avoids asking contributors to type
them again.  Only the GPS IFD is read here; no image pixels are modified.
"""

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
        return value.decode("ascii", "ignore")
    return str(value or "")


def gps_from_image(image):
    """Return ``(latitude, longitude)`` from an opened PIL image, or ``None``."""
    try:
        exif = image.getexif()
        gps = exif.get_ifd(GPS_IFD_TAG) if exif else {}
    except Exception:
        return None

    if not gps:
        return None

    latitude = _dms_to_degrees(gps.get(GPS_LATITUDE))
    longitude = _dms_to_degrees(gps.get(GPS_LONGITUDE))
    if latitude is None or longitude is None:
        return None

    if _as_text(gps.get(GPS_LATITUDE_REF)).upper() == "S":
        latitude = -latitude
    if _as_text(gps.get(GPS_LONGITUDE_REF)).upper() == "W":
        longitude = -longitude

    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    return latitude, longitude

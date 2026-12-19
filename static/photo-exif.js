/* Local photo GPS metadata reader for WikiPin. */
(function (global) {
  "use strict";

  const TYPE_SIZES = { 1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8 };
  const GPS_IFD_TAG = 0x8825;
  const EXIF_IFD_TAG = 0x8769;
  const GPS_LATITUDE_REF = 1;
  const GPS_LATITUDE = 2;
  const GPS_LONGITUDE_REF = 3;
  const GPS_LONGITUDE = 4;
  const EXIF_HEADER = [0x45, 0x78, 0x69, 0x66, 0x00, 0x00];
  const PNG_SIGNATURE = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];

  function toBytes(input) {
    if (!input) return null;
    if (input instanceof Uint8Array) return input;
    if (input instanceof ArrayBuffer) return new Uint8Array(input);
    if (ArrayBuffer.isView(input)) {
      return new Uint8Array(input.buffer, input.byteOffset, input.byteLength);
    }
    return null;
  }

  function bytesEqual(bytes, offset, expected) {
    if (offset < 0 || offset + expected.length > bytes.length) return false;
    for (let i = 0; i < expected.length; i += 1) {
      if (bytes[offset + i] !== expected[i]) return false;
    }
    return true;
  }

  function asciiAt(bytes, offset, length) {
    let out = "";
    const limit = Math.min(bytes.length, offset + length);
    for (let i = Math.max(0, offset); i < limit; i += 1) {
      out += String.fromCharCode(bytes[i]);
    }
    return out;
  }

  function hasExifHeader(bytes) {
    return bytesEqual(bytes, 0, EXIF_HEADER);
  }

  function ifdEntries(view, bytes, offset, little) {
    if (offset < 8 || offset + 2 > bytes.length) return null;
    const count = view.getUint16(offset, little);
    const entryStart = offset + 2;
    if (entryStart + count * 12 > bytes.length) return null;
    const entries = [];
    for (let i = 0; i < count; i += 1) {
      const entryOffset = entryStart + i * 12;
      entries.push({
        tag: view.getUint16(entryOffset, little),
        type: view.getUint16(entryOffset + 2, little),
        count: view.getUint32(entryOffset + 4, little),
        entryOffset
      });
    }
    return entries;
  }

  function readAsciiValue(view, bytes, entry, little) {
    if (entry.type !== 2 || !entry.count || entry.count > 64) return "";
    const size = TYPE_SIZES[entry.type];
    const byteLength = size * entry.count;
    const dataOffset = byteLength <= 4
      ? entry.entryOffset + 8
      : view.getUint32(entry.entryOffset + 8, little);
    if (dataOffset < 0 || dataOffset + byteLength > bytes.length) return "";
    return asciiAt(bytes, dataOffset, byteLength).replace(/\0/g, "").trim();
  }

  function readDmsValue(view, bytes, entry, little) {
    if (![5, 10].includes(entry.type) || entry.count !== 3) return null;
    const dataOffset = view.getUint32(entry.entryOffset + 8, little);
    if (dataOffset < 0 || dataOffset + 24 > bytes.length) return null;
    const signed = entry.type === 10;
    let degrees = 0;
    for (let i = 0; i < 3; i += 1) {
      const offset = dataOffset + i * 8;
      const numerator = signed ? view.getInt32(offset, little) : view.getUint32(offset, little);
      const denominator = signed ? view.getInt32(offset + 4, little) : view.getUint32(offset + 4, little);
      if (!denominator) return null;
      const value = numerator / denominator;
      if (!Number.isFinite(value)) return null;
      if (i === 0) degrees += value;
      else if (i === 1) degrees += value / 60;
      else degrees += value / 3600;
    }
    return degrees;
  }

  function findGpsOffset(view, entries, little) {
    const entry = entries.find((item) => item.tag === GPS_IFD_TAG);
    if (!entry || entry.type !== 4 || entry.count !== 1) return null;
    const offset = view.getUint32(entry.entryOffset + 8, little);
    return offset > 0 ? offset : null;
  }

  function readGpsIfd(view, bytes, offset, little) {
    const entries = ifdEntries(view, bytes, offset, little);
    if (!entries) return null;
    let latRef = "";
    let lonRef = "";
    let latitude = null;
    let longitude = null;
    for (const entry of entries) {
      if (entry.tag === GPS_LATITUDE_REF) latRef = readAsciiValue(view, bytes, entry, little);
      else if (entry.tag === GPS_LATITUDE) latitude = readDmsValue(view, bytes, entry, little);
      else if (entry.tag === GPS_LONGITUDE_REF) lonRef = readAsciiValue(view, bytes, entry, little);
      else if (entry.tag === GPS_LONGITUDE) longitude = readDmsValue(view, bytes, entry, little);
    }
    if (latitude === null || longitude === null) return null;
    if (latRef.toUpperCase().startsWith("S")) latitude = -latitude;
    if (lonRef.toUpperCase().startsWith("W")) longitude = -longitude;
    if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) return null;
    if (latitude < -90 || latitude > 90 || longitude < -180 || longitude > 180) return null;
    return { latitude, longitude };
  }

  function parseTiffGps(input) {
    const bytes = toBytes(input);
    if (!bytes || bytes.length < 8) return null;
    const little = bytes[0] === 0x49 && bytes[1] === 0x49;
    const big = bytes[0] === 0x4d && bytes[1] === 0x4d;
    if (!little && !big) return null;
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    if (view.getUint16(2, little) !== 42) return null;
    const ifd0Offset = view.getUint32(4, little);
    const ifd0 = ifdEntries(view, bytes, ifd0Offset, little);
    if (!ifd0) return null;

    let gpsOffset = findGpsOffset(view, ifd0, little);
    if (!gpsOffset) {
      const exifEntry = ifd0.find((entry) =>
        entry.tag === EXIF_IFD_TAG && entry.type === 4 && entry.count === 1
      );
      if (exifEntry) {
        const exifOffset = view.getUint32(exifEntry.entryOffset + 8, little);
        const exifEntries = ifdEntries(view, bytes, exifOffset, little);
        if (exifEntries) gpsOffset = findGpsOffset(view, exifEntries, little);
      }
    }
    if (!gpsOffset) return null;
    return readGpsIfd(view, bytes, gpsOffset, little);
  }

  function parseJpegGps(bytes) {
    let offset = 2;
    while (offset + 4 <= bytes.length) {
      if (bytes[offset] !== 0xff) {
        offset += 1;
        continue;
      }
      while (offset < bytes.length && bytes[offset] === 0xff) offset += 1;
      if (offset >= bytes.length) break;
      const marker = bytes[offset];
      offset += 1;
      if (marker === 0xd9 || marker === 0xda) break;
      if (marker === 0x01 || (marker >= 0xd0 && marker <= 0xd8)) continue;
      if (offset + 2 > bytes.length) break;
      const length = (bytes[offset] << 8) | bytes[offset + 1];
      if (length < 2) break;
      const payloadStart = offset + 2;
      const payloadEnd = offset + length;
      if (payloadEnd > bytes.length) break;
      if (marker === 0xe1) {
        const payload = bytes.subarray(payloadStart, payloadEnd);
        if (hasExifHeader(payload)) {
          const gps = parseTiffGps(payload.subarray(6));
          if (gps) return gps;
        }
      }
      offset = payloadEnd;
    }
    return null;
  }

  function parseWebpGps(bytes) {
    if (bytes.length < 12) return null;
    if (asciiAt(bytes, 0, 4) !== "RIFF" || asciiAt(bytes, 8, 4) !== "WEBP") return null;
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    let offset = 12;
    while (offset + 8 <= bytes.length) {
      const type = asciiAt(bytes, offset, 4);
      const size = view.getUint32(offset + 4, true);
      const dataStart = offset + 8;
      const dataEnd = dataStart + size;
      if (dataEnd > bytes.length) break;
      if (type === "EXIF" || type === "Exif") {
        let tiff = bytes.subarray(dataStart, dataEnd);
        if (hasExifHeader(tiff)) tiff = tiff.subarray(6);
        const gps = parseTiffGps(tiff);
        if (gps) return gps;
      }
      offset = dataEnd + (size % 2);
    }
    return null;
  }

  function parsePngGps(bytes) {
    if (!bytesEqual(bytes, 0, PNG_SIGNATURE)) return null;
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    let offset = 8;
    while (offset + 12 <= bytes.length) {
      const length = view.getUint32(offset, false);
      const type = asciiAt(bytes, offset + 4, 4);
      const dataStart = offset + 8;
      const dataEnd = dataStart + length;
      if (dataEnd + 4 > bytes.length) break;
      if (type === "eXIf") {
        let tiff = bytes.subarray(dataStart, dataEnd);
        if (hasExifHeader(tiff)) tiff = tiff.subarray(6);
        const gps = parseTiffGps(tiff);
        if (gps) return gps;
      }
      if (type === "IEND") break;
      offset = dataEnd + 4;
    }
    return null;
  }

  function parseGpsFromBuffer(input) {
    const bytes = toBytes(input);
    if (!bytes || bytes.length < 8) return null;
    if (bytes[0] === 0xff && bytes[1] === 0xd8) return parseJpegGps(bytes);
    if (bytesEqual(bytes, 0, PNG_SIGNATURE)) return parsePngGps(bytes);
    if (asciiAt(bytes, 0, 4) === "RIFF" && asciiAt(bytes, 8, 4) === "WEBP") {
      return parseWebpGps(bytes);
    }
    if (
      (bytes[0] === 0x49 && bytes[1] === 0x49) ||
      (bytes[0] === 0x4d && bytes[1] === 0x4d)
    ) {
      return parseTiffGps(bytes);
    }
    return null;
  }

  async function readGpsFromFile(file) {
    if (!file || typeof file.arrayBuffer !== "function") return null;
    try {
      const buffer = await file.arrayBuffer();
      return parseGpsFromBuffer(buffer);
    } catch (_) {
      return null;
    }
  }

  const api = {
    parseGpsFromBuffer,
    parseTiffGps,
    readGpsFromFile
  };

  global.TMPhotoExif = api;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof window !== "undefined" ? window : globalThis);

/* Offline queue and synchronisation engine tests (run with Node 18+). */
"use strict";

const assert = require("node:assert/strict");

// ---- Tiny in-memory IndexedDB shim --------------------------------------
const stores = new Map();

function cloneValue(value) {
  try {
    return structuredClone(value);
  } catch (_) {
    return value;
  }
}

function openFakeRequest(request) {
  const db = {
    objectStoreNames: {
      contains: (name) => stores.has(name)
    },
    createObjectStore(name) {
      if (!stores.has(name)) stores.set(name, new Map());
      return { createIndex() {} };
    },
    transaction(storeName) {
      const map = stores.get(storeName);
      if (!map) throw new Error("No object store: " + storeName);
      const tx = {
        error: null,
        oncomplete: null,
        onerror: null,
        onabort: null
      };
      tx.objectStore = (name) => {
        const data = stores.get(name);
        if (!data) throw new Error("No object store: " + name);
        return {
          getAll: () => makeRequest(tx, () => [...data.values()].map(cloneValue)),
          get: (key) => makeRequest(tx, () => (data.has(key) ? cloneValue(data.get(key)) : undefined)),
          put: (value) => makeRequest(tx, () => {
            const copy = cloneValue(value);
            data.set(copy.key !== undefined ? copy.key : copy.id, copy);
            return copy.key !== undefined ? copy.key : copy.id;
          }),
          delete: (key) => makeRequest(tx, () => {
            data.delete(key);
            return undefined;
          }),
          createIndex() {}
        };
      };
      return tx;
    }
  };
  queueMicrotask(() => {
    request.result = db;
    try {
      if (typeof request.onupgradeneeded === "function") request.onupgradeneeded();
      if (typeof request.onsuccess === "function") request.onsuccess();
    } catch (err) {
      request.error = err;
      if (typeof request.onerror === "function") request.onerror();
    }
  });
  return request;
}

function makeRequest(tx, producer) {
  const request = { result: undefined, error: null };
  queueMicrotask(() => {
    try {
      request.result = producer();
    } catch (err) {
      request.error = err;
      tx.error = err;
      if (typeof tx.onerror === "function") tx.onerror();
      return;
    }
    queueMicrotask(() => {
      if (typeof tx.oncomplete === "function") tx.oncomplete();
    });
  });
  return request;
}

global.indexedDB = {
  open() {
    return openFakeRequest({});
  }
};

// Keep timers inert so retry scheduling never keeps the test process alive.
let nextTimerId = 1;
const scheduledTimers = [];
global.setTimeout = (callback, delay) => {
  const id = nextTimerId++;
  scheduledTimers.push({ id, callback, delay });
  return id;
};
global.clearTimeout = () => {};

try {
  Object.defineProperty(globalThis, "navigator", {
    value: { onLine: true },
    configurable: true,
    writable: true
  });
} catch (_) {}

const localData = new Map();
global.localStorage = {
  getItem: (key) => (localData.has(key) ? localData.get(key) : null),
  setItem: (key, value) => localData.set(key, String(value)),
  removeItem: (key) => localData.delete(key)
};

global.TM_CONFIG = {
  signedIn: true,
  username: "Tester",
  campaigns: [],
  languages: ["en", "fr"]
};
global.toast = () => {};
const offline = require("../static/offline.js");
const photoExif = require("../static/photo-exif.js");

// ---- Fetch mock ---------------------------------------------------------
let fetchCalls = [];
let fetchHandler = async () => {
  throw new Error("Unexpected network request");
};

global.fetch = async (url, options = {}) => {
  const call = { url: String(url), method: options.method || "GET", options };
  fetchCalls.push(call);
  return fetchHandler(call);
};

function jsonResponse(status, data) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => data
  };
}

function resetQueue() {
  stores.clear();
  stores.set("queue", new Map());
  stores.set("meta", new Map());
  localData.clear();
  fetchCalls = [];
  scheduledTimers.length = 0;
  offline.setOnline(true, { schedule: false, autoSync: false });
  fetchHandler = async () => {
    throw new Error("Unexpected network request");
  };
}

let photoCounter = 0;
function makePhoto(sha) {
  photoCounter += 1;
  return {
    blob: new Blob([`photo-${photoCounter}`], { type: "image/jpeg" }),
    name: `photo-${photoCounter}.jpg`,
    type: "image/jpeg",
    size: 16,
    sha1: sha || String(photoCounter).padStart(40, "0")
  };
}

function basePayload(name) {
  return {
    site_name: name,
    site_type: "place",
    description: `Description for ${name}`,
    commons_category: "",
    latitude: "6.45407",
    longitude: "3.39467",
    work_origin: "own",
    authorship: "self",
    license: "CC BY-SA 4.0",
    new_item_confirmed: "1"
  };
}

async function enqueue(clientId, name, photo) {
  return offline.enqueueContribution({
    clientId,
    payload: basePayload(name),
    photos: [photo || makePhoto()],
    campaignName: "Campaign"
  });
}

// ---- EXIF GPS fixtures --------------------------------------------------
function concatBytes(...parts) {
  const total = parts.reduce((sum, part) => sum + part.length, 0);
  const output = new Uint8Array(total);
  let offset = 0;
  for (const part of parts) {
    output.set(part, offset);
    offset += part.length;
  }
  return output;
}

function asciiBytes(text) {
  return Uint8Array.from(text, (ch) => ch.charCodeAt(0));
}

function uint16Bytes(value, little) {
  const bytes = new Uint8Array(2);
  new DataView(bytes.buffer).setUint16(0, value, little);
  return bytes;
}

function uint32Bytes(value, little) {
  const bytes = new Uint8Array(4);
  new DataView(bytes.buffer).setUint32(0, value, little);
  return bytes;
}

function tiffWithGps({
  little = true,
  latRef = "N",
  lonRef = "E",
  lat = [6, 27, 0],
  lon = [3, 24, 0],
  signed = false
} = {}) {
  const gpsOffset = 26;
  const gpsCount = 4;
  const gpsSize = 2 + gpsCount * 12 + 4;
  const latDataOffset = gpsOffset + gpsSize;
  const lonDataOffset = latDataOffset + 24;
  const bytes = new Uint8Array(lonDataOffset + 24);
  const view = new DataView(bytes.buffer);
  bytes.set(asciiBytes(little ? "II" : "MM"), 0);
  view.setUint16(2, 42, little);
  view.setUint32(4, 8, little);
  view.setUint16(8, 1, little);
  view.setUint16(10, 0x8825, little);
  view.setUint16(12, 4, little);
  view.setUint32(14, 1, little);
  view.setUint32(18, gpsOffset, little);
  view.setUint32(22, 0, little);
  view.setUint16(gpsOffset, gpsCount, little);
  let entry = gpsOffset + 2;
  const writeAsciiRef = (tag, text) => {
    view.setUint16(entry, tag, little);
    view.setUint16(entry + 2, 2, little);
    view.setUint32(entry + 4, text.length + 1, little);
    bytes.set(asciiBytes(text), entry + 8);
    entry += 12;
  };
  const writeDms = (tag, parts, dataOffset) => {
    view.setUint16(entry, tag, little);
    view.setUint16(entry + 2, signed ? 10 : 5, little);
    view.setUint32(entry + 4, 3, little);
    view.setUint32(entry + 8, dataOffset, little);
    for (let i = 0; i < 3; i += 1) {
      const scaled = Math.round(Number(parts[i]) * 1000000);
      if (signed) {
        view.setInt32(dataOffset + i * 8, scaled, little);
        view.setInt32(dataOffset + i * 8 + 4, 1000000, little);
      } else {
        view.setUint32(dataOffset + i * 8, scaled, little);
        view.setUint32(dataOffset + i * 8 + 4, 1000000, little);
      }
    }
    entry += 12;
  };
  writeAsciiRef(1, latRef);
  writeDms(2, lat, latDataOffset);
  writeAsciiRef(3, lonRef);
  writeDms(4, lon, lonDataOffset);
  view.setUint32(entry, 0, little);
  return bytes;
}

function jpegWithExif(tiff) {
  const exif = concatBytes(asciiBytes("Exif\0\0"), tiff);
  const scan = new Uint8Array([0xff, 0xda, 0x00, 0x02, 0xff, 0xd9]);
  return concatBytes(
    new Uint8Array([0xff, 0xd8, 0xff, 0xe1]),
    uint16Bytes(exif.length + 2, false),
    exif,
    scan
  );
}

function webpWithExif(tiff) {
  const chunk = concatBytes(
    asciiBytes("EXIF"),
    uint32Bytes(tiff.length, true),
    tiff,
    new Uint8Array(tiff.length % 2)
  );
  const body = concatBytes(asciiBytes("WEBP"), chunk);
  return concatBytes(asciiBytes("RIFF"), uint32Bytes(body.length, true), body);
}

function pngChunk(type, data) {
  return concatBytes(
    uint32Bytes(data.length, false),
    asciiBytes(type),
    data,
    new Uint8Array(4)
  );
}

function pngWithExif(tiff) {
  const signature = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  return concatBytes(signature, pngChunk("eXIf", tiff), pngChunk("IEND", new Uint8Array(0)));
}

function assertCoords(gps, latitude, longitude) {
  assert.ok(gps, "expected GPS coordinates");
  assert.ok(
    Math.abs(gps.latitude - latitude) < 1e-9,
    `latitude ${gps.latitude} should be ${latitude}`
  );
  assert.ok(
    Math.abs(gps.longitude - longitude) < 1e-9,
    `longitude ${gps.longitude} should be ${longitude}`
  );
}

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

// ---- Tests --------------------------------------------------------------
test("computeBackoffDelay grows exponentially and caps", () => {
  assert.equal(offline.computeBackoffDelay(1), offline.BASE_RETRY_MS);
  assert.equal(offline.computeBackoffDelay(2), offline.BASE_RETRY_MS * 2);
  assert.equal(offline.computeBackoffDelay(3), offline.BASE_RETRY_MS * 4);
  assert.equal(offline.computeBackoffDelay(20), offline.MAX_RETRY_MS);
  assert.equal(offline.computeBackoffDelay(0), offline.BASE_RETRY_MS);
});

test("queue stores photos, metadata and prevents local duplicates", async () => {
  resetQueue();
  const photo = makePhoto("a".repeat(40));
  const record = await enqueue("client-a", "Tinubu Square", photo);
  assert.equal(record.status, "pending");
  assert.equal(record.payload.site_name, "Tinubu Square");
  assert.equal(record.payload.client_id, "client-a");
  assert.equal(record.campaignName, "Campaign");
  const queue = await offline.getQueue();
  assert.equal(queue.length, 1);
  assert.equal(queue[0].photos.length, 1);
  assert.equal(queue[0].photos[0].sha1, "a".repeat(40));
  assert.equal(queue[0].photos[0].blob instanceof Blob, true);
  assert.equal(offline.pendingPhotoCount(queue), 1);
  assert.equal(offline.isPendingStatus("retry"), true);
  assert.equal(offline.isPendingStatus("failed"), true);
  assert.equal(offline.isPendingStatus("needs_auth"), true);
  assert.equal(offline.isPendingStatus("published"), false);
  assert.equal(offline.isPendingStatus("staged"), false);

  await assert.rejects(
    () => enqueue("client-b", "Duplicate", makePhoto("a".repeat(40))),
    (err) => err && err.code === "duplicate_local"
  );
  assert.equal((await offline.getQueue()).length, 1);
});

test("editing a queued contribution updates it in place under the same client id", async () => {
  resetQueue();
  const original = await enqueue("client-edit", "Original Place", makePhoto("c".repeat(40)));
  const updatedPayload = {
    ...basePayload("Updated Place"),
    campaign_id: "camp-1",
    latitude: "7.123456",
    longitude: "3.654321",
    statements: JSON.stringify([
      { property: "P1082", property_label: "population", datatype: "quantity", value: "250000" }
    ])
  };
  const updated = await offline.updateContribution("client-edit", {
    payload: updatedPayload,
    photos: [makePhoto("d".repeat(40)), makePhoto("e".repeat(40))],
    campaignName: "Wiki Loves Monuments"
  });
  assert.equal(updated.id, "client-edit");
  assert.equal(updated.clientId, "client-edit");
  assert.equal(updated.createdAt, original.createdAt);
  assert.equal(updated.payload.client_id, "client-edit");
  assert.equal(updated.payload.site_name, "Updated Place");
  assert.equal(updated.payload.campaign_id, "camp-1");
  assert.equal(updated.payload.latitude, "7.123456");
  assert.equal(updated.payload.statements, updatedPayload.statements);
  assert.equal(updated.campaignName, "Wiki Loves Monuments");
  assert.equal(updated.status, "pending");
  assert.equal(updated.dirty, false);
  assert.equal(updated.photos.length, 2);
  assert.equal(updated.photos[0].sha1, "d".repeat(40));
  assert.equal(updated.photos[0].blob instanceof Blob, true);
  const queue = await offline.getQueue();
  assert.equal(queue.length, 1);
  assert.equal(queue[0].id, "client-edit");
  assert.equal(queue[0].payload.site_name, "Updated Place");
  assert.equal(queue[0].photos[0].sha1, "d".repeat(40));

  await assert.rejects(
    () => offline.updateContribution("missing-id", {
      payload: basePayload("Missing"),
      photos: [makePhoto("f".repeat(40))]
    }),
    /no longer on this device/i
  );
});

test("editing a queued contribution rejects photos queued on another item but keeps its own", async () => {
  resetQueue();
  await enqueue("client-a", "Place A", makePhoto("1".repeat(40)));
  const bPhoto = makePhoto("2".repeat(40));
  await enqueue("client-b", "Place B", bPhoto);

  await assert.rejects(
    () => offline.updateContribution("client-b", {
      payload: basePayload("Place B changed"),
      photos: [makePhoto("1".repeat(40))]
    }),
    (err) => err && err.code === "duplicate_local"
  );
  let b = await offline.getQueueItem("client-b");
  assert.equal(b.payload.site_name, "Place B");
  assert.equal(b.photos[0].sha1, "2".repeat(40));

  const updated = await offline.updateContribution("client-b", {
    payload: basePayload("Place B changed"),
    photos: [bPhoto],
    campaignName: "Campaign 2"
  });
  assert.equal(updated.payload.site_name, "Place B changed");
  assert.equal(updated.photos[0].sha1, "2".repeat(40));
  assert.equal(updated.campaignName, "Campaign 2");
});

test("published, staged and syncing records cannot be edited", async () => {
  resetQueue();
  assert.equal(offline.canEditRecord({ status: "pending" }), true);
  assert.equal(offline.canEditRecord({ status: "retry" }), true);
  assert.equal(offline.canEditRecord({ status: "failed" }), true);
  assert.equal(offline.canEditRecord({ status: "needs_auth" }), true);
  assert.equal(offline.canEditRecord({ status: "staged" }), false);
  assert.equal(offline.canEditRecord({ status: "published" }), false);
  assert.equal(offline.canEditRecord({ status: "syncing" }), false);
  assert.equal(offline.canEditRecord({ status: "retry", commonsFile: "Locked.jpg" }), false);
  assert.equal(offline.canEditRecord({ status: "retry", serverStatus: "PARTIAL_COMMONS" }), false);
  assert.equal(offline.canEditRecord({ status: "retry", serverStatus: "PUBLISHED" }), false);
  assert.equal(offline.canEditRecord(null), false);

  await enqueue("client-locked", "Locked", makePhoto("9".repeat(40)));
  const queued = await offline.getQueueItem("client-locked");
  await offline.putQueueItem({ ...queued, status: "staged", serverStatus: "PENDING_LIVE_WRITE" });
  assert.equal(await offline.beginEdit("client-locked"), null);
  assert.equal(offline.isEditing("client-locked"), false);
  await assert.rejects(
    () => offline.updateContribution("client-locked", {
      payload: basePayload("Nope"),
      photos: [makePhoto("8".repeat(40))]
    }),
    /can no longer be edited/i
  );

  const lockedStates = [
    { status: "published", serverStatus: "PUBLISHED", commonsFile: "Locked.jpg" },
    { status: "retry", serverStatus: "PARTIAL_COMMONS", commonsFile: "Partial.jpg" },
    { status: "syncing" },
    { status: "retry", commonsFile: "Done.jpg" }
  ];
  for (const locked of lockedStates) {
    await offline.putQueueItem({ ...queued, ...locked });
    assert.equal(await offline.beginEdit("client-locked"), null);
    await assert.rejects(
      () => offline.updateContribution("client-locked", {
        payload: basePayload("Nope"),
        photos: [makePhoto("7".repeat(40))]
      }),
      /can no longer be edited/i
    );
  }
});

test("editing a queued item replaces its server draft before publishing", async () => {
  resetQueue();
  await enqueue("client-dirty", "Place One", makePhoto("3".repeat(40)));
  let item = await offline.getQueueItem("client-dirty");
  await offline.putQueueItem({
    ...item,
    serverId: "sid-old",
    serverStatus: "SAVED",
    qid: "Q1"
  });

  assert.equal((await offline.beginEdit("client-dirty")).id, "client-dirty");
  assert.equal(offline.isEditing("client-dirty"), true);
  const editedPayload = {
    ...basePayload("Place One Edited"),
    qid: "Q2",
    qid_confirmed: "1",
    campaign_id: "camp-9",
    latitude: "6.500000",
    statements: JSON.stringify([
      { property: "P1082", property_label: "population", datatype: "quantity", value: "123" }
    ])
  };
  const updated = await offline.updateContribution("client-dirty", {
    payload: editedPayload,
    photos: [makePhoto("4".repeat(40))],
    campaignName: "Edited Campaign"
  });
  assert.equal(updated.dirty, true);
  assert.equal(updated.serverId, "sid-old");
  assert.equal(updated.qid, "Q2");
  assert.equal(updated.status, "pending");
  offline.endEdit("client-dirty");
  assert.equal(offline.isEditing("client-dirty"), false);

  const order = [];
  const created = [];
  fetchHandler = async (call) => {
    if (call.method === "DELETE" && call.url === "/api/submissions/sid-old") {
      order.push("delete:sid-old");
      return jsonResponse(200, { ok: true });
    }
    if (call.method === "GET" && call.url === "/api/submissions/lookup?client_id=client-dirty") {
      order.push("lookup:client-dirty");
      return jsonResponse(404, { error: "Submission not found." });
    }
    if (call.method === "POST" && call.url === "/api/submissions") {
      const form = call.options.body;
      const entry = {
        clientId: form.get("client_id"),
        siteName: form.get("site_name"),
        latitude: form.get("latitude"),
        qid: form.get("qid"),
        campaignId: form.get("campaign_id"),
        statements: form.get("statements"),
        photos: form.getAll("photo").length
      };
      created.push(entry);
      order.push("create:client-dirty");
      return jsonResponse(200, {
        ok: true,
        submission: {
          id: "sid-new",
          client_id: entry.clientId,
          site_name: entry.siteName,
          combined_status: "SAVED",
          qid: entry.qid,
          commons_file: null,
          photos: []
        }
      });
    }
    if (call.method === "POST" && call.url === "/api/submissions/sid-new/publish") {
      order.push("publish:sid-new");
      return jsonResponse(200, {
        ok: true,
        qid: "Q77",
        commons_file: "Edited.jpg",
        submission: {
          id: "sid-new",
          combined_status: "PUBLISHED",
          qid: "Q77",
          commons_file: "Edited.jpg",
          photos: [{ commons_file: "Edited.jpg" }]
        }
      });
    }
    throw new Error(`Unexpected ${call.method} ${call.url}`);
  };

  const summary = await offline.syncPendingQueue({ manual: true });
  assert.equal(summary.published, 1);
  assert.deepEqual(order, [
    "delete:sid-old",
    "lookup:client-dirty",
    "create:client-dirty",
    "publish:sid-new"
  ]);
  assert.equal(created.length, 1);
  assert.equal(created[0].clientId, "client-dirty");
  assert.equal(created[0].siteName, "Place One Edited");
  assert.equal(created[0].latitude, "6.500000");
  assert.equal(created[0].qid, "Q2");
  assert.equal(created[0].campaignId, "camp-9");
  assert.equal(created[0].statements, editedPayload.statements);
  assert.equal(created[0].photos, 1);
  item = await offline.getQueueItem("client-dirty");
  assert.equal(item.status, "published");
  assert.equal(item.serverId, "sid-new");
  assert.equal(item.dirty, false);
  assert.equal(item.qid, "Q77");
});

test("editing a queued item whose server draft disappeared recreates it", async () => {
  resetQueue();
  await enqueue("client-gone", "Gone", makePhoto("5".repeat(40)));
  const queued = await offline.getQueueItem("client-gone");
  await offline.putQueueItem({
    ...queued,
    serverId: "sid-gone",
    serverStatus: "SAVED",
    dirty: true
  });
  const order = [];
  fetchHandler = async (call) => {
    if (call.method === "DELETE" && call.url === "/api/submissions/sid-gone") {
      order.push("delete:sid-gone");
      return jsonResponse(404, { error: "Submission not found." });
    }
    if (call.method === "GET" && call.url === "/api/submissions/lookup?client_id=client-gone") {
      order.push("lookup:client-gone");
      return jsonResponse(404, { error: "Submission not found." });
    }
    if (call.method === "POST" && call.url === "/api/submissions") {
      order.push("create:client-gone");
      return jsonResponse(200, {
        ok: true,
        submission: { id: "sid-recreated", combined_status: "SAVED", qid: null, commons_file: null }
      });
    }
    if (call.method === "POST" && call.url === "/api/submissions/sid-recreated/publish") {
      order.push("publish:sid-recreated");
      return jsonResponse(200, {
        ok: true,
        qid: "Q55",
        commons_file: "Gone.jpg",
        submission: {
          id: "sid-recreated",
          combined_status: "PUBLISHED",
          qid: "Q55",
          commons_file: "Gone.jpg"
        }
      });
    }
    throw new Error(`Unexpected ${call.method} ${call.url}`);
  };
  const summary = await offline.syncPendingQueue({ manual: true });
  assert.equal(summary.published, 1);
  assert.deepEqual(order, [
    "delete:sid-gone",
    "lookup:client-gone",
    "create:client-gone",
    "publish:sid-recreated"
  ]);
  const item = await offline.getQueueItem("client-gone");
  assert.equal(item.status, "published");
  assert.equal(item.serverId, "sid-recreated");
  assert.equal(item.dirty, false);
});

test("a queued item open for editing is skipped until the edit ends", async () => {
  resetQueue();
  await enqueue("client-open", "Open", makePhoto("6".repeat(40)));
  await enqueue("client-other", "Other", makePhoto("7".repeat(40)));
  const opened = await offline.beginEdit("client-open");
  assert.equal(opened.id, "client-open");
  assert.equal(offline.isEditing("client-open"), true);

  fetchHandler = async (call) => {
    if (call.url.includes("client-open")) {
      throw new Error(`Edited item must not sync: ${call.method} ${call.url}`);
    }
    if (call.method === "GET" && call.url === "/api/submissions/lookup?client_id=client-other") {
      return jsonResponse(404, { error: "Submission not found." });
    }
    if (call.method === "POST" && call.url === "/api/submissions") {
      return jsonResponse(200, {
        ok: true,
        submission: { id: "sid-other", combined_status: "SAVED", qid: null, commons_file: null }
      });
    }
    if (call.method === "POST" && call.url === "/api/submissions/sid-other/publish") {
      return jsonResponse(200, {
        ok: true,
        qid: "Q66",
        commons_file: "Other.jpg",
        submission: {
          id: "sid-other",
          combined_status: "PUBLISHED",
          qid: "Q66",
          commons_file: "Other.jpg"
        }
      });
    }
    throw new Error(`Unexpected ${call.method} ${call.url}`);
  };

  const summary = await offline.syncPendingQueue({ manual: true });
  assert.equal(summary.processed, 1);
  assert.equal(summary.published, 1);
  assert.equal((await offline.getQueueItem("client-open")).status, "pending");
  assert.equal((await offline.getQueueItem("client-other")).status, "published");

  await offline.retryQueueItem("client-open");
  await offline.removeQueueItem("client-open");
  assert.equal((await offline.getQueueItem("client-open")).status, "pending");

  scheduledTimers.length = 0;
  offline.endEdit("client-open");
  assert.equal(offline.isEditing("client-open"), false);
  assert.equal(scheduledTimers.length, 1);
  assert.equal(scheduledTimers[0].delay, 600);
});

test("campaigns are cached locally for offline selection", async () => {
  resetQueue();
  await offline.cacheCampaigns([
    { id: "camp-1", name: "Wiki Loves Monuments", commons_category: "WLM", project_url: "https://example.org", extra: "ignored" }
  ]);
  const cached = offline.loadCachedCampaigns();
  assert.deepEqual(cached, [
    { id: "camp-1", name: "Wiki Loves Monuments", commons_category: "WLM", project_url: "https://example.org" }
  ]);
  localData.clear();
  const fromMeta = await offline.loadCachedCampaignsAsync();
  assert.equal(fromMeta.length, 1);
  assert.equal(fromMeta[0].id, "camp-1");
});

test("sync processes queued photos one at a time and publishes each", async () => {
  resetQueue();
  await enqueue("client-a", "Place A", makePhoto("1".repeat(40)));
  await enqueue("client-b", "Place B", makePhoto("2".repeat(40)));

  const forms = [];
  const order = [];
  fetchHandler = async (call) => {
    if (call.method === "GET" && call.url.startsWith("/api/submissions/lookup?client_id=")) {
      const clientId = new URL(call.url, "http://localhost").searchParams.get("client_id");
      order.push(`lookup:${clientId}`);
      return jsonResponse(404, { error: "Submission not found." });
    }
    if (call.method === "POST" && call.url === "/api/submissions") {
      const form = call.options.body;
      const clientId = form.get("client_id");
      const name = form.get("site_name");
      forms.push({ clientId, name, photos: form.getAll("photo").length });
      order.push(`create:${clientId}`);
      return jsonResponse(200, {
        ok: true,
        submission: {
          id: `sid-${clientId}`,
          client_id: clientId,
          site_name: name,
          combined_status: "SAVED",
          qid: null,
          commons_file: null,
          photos: []
        }
      });
    }
    const publishMatch = call.url.match(/^\/api\/submissions\/([^/]+)\/publish$/);
    if (call.method === "POST" && publishMatch) {
      const sid = decodeURIComponent(publishMatch[1]);
      order.push(`publish:${sid}`);
      const clientId = sid.replace(/^sid-/, "");
      const file = `${clientId}-photo.jpg`;
      return jsonResponse(200, {
        ok: true,
        qid: clientId === "client-a" ? "Q101" : "Q102",
        commons_file: file,
        submission: {
          id: sid,
          combined_status: "PUBLISHED",
          qid: clientId === "client-a" ? "Q101" : "Q102",
          commons_file: file,
          photos: [{ commons_file: file }]
        }
      });
    }
    throw new Error(`Unexpected ${call.method} ${call.url}`);
  };

  const summary = await offline.syncPendingQueue({ manual: true });
  assert.equal(summary.processed, 2);
  assert.equal(summary.published, 2);
  assert.equal(summary.failed, 0);
  assert.deepEqual(forms, [
    { clientId: "client-a", name: "Place A", photos: 1 },
    { clientId: "client-b", name: "Place B", photos: 1 }
  ]);
  assert.deepEqual(order, [
    "lookup:client-a",
    "create:client-a",
    "publish:sid-client-a",
    "lookup:client-b",
    "create:client-b",
    "publish:sid-client-b"
  ]);
  const queue = await offline.getQueue();
  const a = queue.find((item) => item.clientId === "client-a");
  const b = queue.find((item) => item.clientId === "client-b");
  assert.equal(a.status, "published");
  assert.equal(a.qid, "Q101");
  assert.equal(a.commonsFile, "client-a-photo.jpg");
  assert.equal(a.serverId, "sid-client-a");
  assert.equal(b.status, "published");
  assert.equal(b.qid, "Q102");
  assert.equal(offline.pendingPhotoCount(queue), 0);
});

test("sync reuses an already published server record without re-uploading", async () => {
  resetQueue();
  await enqueue("client-c", "Place C", makePhoto("3".repeat(40)));
  fetchHandler = async (call) => {
    if (call.method === "GET" && call.url === "/api/submissions/lookup?client_id=client-c") {
      return jsonResponse(200, {
        ok: true,
        submission: {
          id: "sid-c",
          combined_status: "PUBLISHED",
          qid: "Q9",
          commons_file: "Already.jpg",
          photos: [{ commons_file: "Already.jpg" }]
        }
      });
    }
    throw new Error(`Must not call ${call.method} ${call.url}`);
  };
  const summary = await offline.syncPendingQueue({ manual: true });
  assert.equal(summary.published, 1);
  assert.equal(fetchCalls.length, 1);
  const item = await offline.getQueueItem("client-c");
  assert.equal(item.status, "published");
  assert.equal(item.serverId, "sid-c");
  assert.equal(item.qid, "Q9");
  assert.equal(item.commonsFile, "Already.jpg");
});

test("temporary publish failure backs off and resumes without recreating the draft", async () => {
  resetQueue();
  await enqueue("client-d", "Place D", makePhoto("4".repeat(40)));
  let createCalls = 0;
  let publishCalls = 0;
  fetchHandler = async (call) => {
    if (call.method === "GET" && call.url === "/api/submissions/lookup?client_id=client-d") {
      return jsonResponse(404, { error: "Submission not found." });
    }
    if (call.method === "POST" && call.url === "/api/submissions") {
      createCalls += 1;
      return jsonResponse(200, {
        ok: true,
        submission: { id: "sid-d", combined_status: "SAVED", qid: null, commons_file: null }
      });
    }
    if (call.method === "POST" && call.url === "/api/submissions/sid-d/publish") {
      publishCalls += 1;
      if (publishCalls === 1) {
        return jsonResponse(502, {
          error: "Wikidata is currently busy",
          commons_file: "Commons D.jpg"
        });
      }
      return jsonResponse(200, {
        ok: true,
        qid: "Q404",
        commons_file: "Commons D.jpg",
        submission: {
          id: "sid-d",
          combined_status: "PUBLISHED",
          qid: "Q404",
          commons_file: "Commons D.jpg"
        }
      });
    }
    if (call.method === "GET" && call.url === "/api/submissions/sid-d") {
      return jsonResponse(200, {
        ok: true,
        submission: {
          id: "sid-d",
          combined_status: "PARTIAL_COMMONS",
          qid: null,
          commons_file: "Commons D.jpg",
          photos: [{ commons_file: "Commons D.jpg" }]
        }
      });
    }
    throw new Error(`Unexpected ${call.method} ${call.url}`);
  };

  const before = Date.now();
  const first = await offline.syncPendingQueue({ manual: true });
  assert.equal(first.retry, 1);
  assert.equal(first.published, 0);
  const afterFirst = await offline.getQueueItem("client-d");
  assert.equal(afterFirst.status, "retry");
  assert.equal(afterFirst.attempts, 1);
  assert.equal(afterFirst.serverId, "sid-d");
  assert.equal(afterFirst.commonsFile, "Commons D.jpg");
  assert.equal(afterFirst.serverStatus, "PARTIAL_COMMONS");
  assert.ok(afterFirst.nextRetryAt >= before + 2000 - 50);
  assert.ok(afterFirst.nextRetryAt < Date.now() + 2000 + 200);
  assert.equal(createCalls, 1);
  assert.equal(publishCalls, 1);

  // Automatic sync must respect the backoff deadline.
  const callsBefore = fetchCalls.length;
  const skipped = await offline.syncPendingQueue();
  assert.equal(skipped.processed, 0);
  assert.equal(fetchCalls.length, callsBefore);

  // Once due, sync resumes from the saved server draft and publishes once.
  await offline.putQueueItem({ ...afterFirst, nextRetryAt: 0 });
  const second = await offline.syncPendingQueue();
  assert.equal(second.published, 1);
  assert.equal(createCalls, 1);
  assert.equal(publishCalls, 2);
  const done = await offline.getQueueItem("client-d");
  assert.equal(done.status, "published");
  assert.equal(done.qid, "Q404");
  assert.equal(done.attempts, 0);
});

test("network failure marks connectivity offline and leaves remaining queue untouched", async () => {
  resetQueue();
  await enqueue("client-e", "Place E", makePhoto("5".repeat(40)));
  await enqueue("client-f", "Place F", makePhoto("6".repeat(40)));
  fetchHandler = async (call) => {
    if (call.method === "GET" && call.url === "/api/submissions/lookup?client_id=client-e") {
      return jsonResponse(404, { error: "Submission not found." });
    }
    if (call.method === "POST" && call.url === "/api/submissions") {
      throw new TypeError("Failed to fetch");
    }
    throw new Error(`Unexpected ${call.method} ${call.url}`);
  };
  const summary = await offline.syncPendingQueue({ manual: true });
  assert.equal(summary.retry, 1);
  assert.equal(summary.offline, true);
  assert.equal(offline.isOnline(), false);
  const queue = await offline.getQueue();
  const e = queue.find((item) => item.clientId === "client-e");
  const f = queue.find((item) => item.clientId === "client-f");
  assert.equal(e.status, "retry");
  assert.equal(e.attempts, 1);
  assert.equal(f.status, "pending");
  assert.equal(f.attempts, 0);
  assert.equal(fetchCalls.filter((call) => call.url.includes("client-f")).length, 0);
});

test("a permanent failure does not discard another successful upload", async () => {
  resetQueue();
  await enqueue("client-g", "Place G", makePhoto("7".repeat(40)));
  await enqueue("client-h", "Place H", makePhoto("8".repeat(40)));
  fetchHandler = async (call) => {
    if (call.method === "GET" && call.url.startsWith("/api/submissions/lookup?")) {
      return jsonResponse(404, { error: "Submission not found." });
    }
    if (call.method === "POST" && call.url === "/api/submissions") {
      const clientId = call.options.body.get("client_id");
      if (clientId === "client-g") {
        return jsonResponse(400, { error: "Photo rejected" });
      }
      return jsonResponse(200, {
        ok: true,
        submission: { id: "sid-h", combined_status: "SAVED", qid: null, commons_file: null }
      });
    }
    if (call.method === "POST" && call.url === "/api/submissions/sid-h/publish") {
      return jsonResponse(200, {
        ok: true,
        qid: "Q8",
        commons_file: "H.jpg",
        submission: { id: "sid-h", combined_status: "PUBLISHED", qid: "Q8", commons_file: "H.jpg" }
      });
    }
    throw new Error(`Unexpected ${call.method} ${call.url}`);
  };
  const summary = await offline.syncPendingQueue({ manual: true });
  assert.equal(summary.processed, 2);
  assert.equal(summary.failed, 1);
  assert.equal(summary.published, 1);
  const g = await offline.getQueueItem("client-g");
  const h = await offline.getQueueItem("client-h");
  assert.equal(g.status, "failed");
  assert.equal(g.lastError, "Photo rejected");
  assert.equal(h.status, "published");
  assert.equal(h.qid, "Q8");
});

test("auth failure pauses sync until a later manual retry succeeds", async () => {
  resetQueue();
  await enqueue("client-i", "Place I", makePhoto("9".repeat(40)));
  let attempt = 0;
  fetchHandler = async (call) => {
    if (call.method === "GET" && call.url === "/api/submissions/lookup?client_id=client-i") {
      attempt += 1;
      if (attempt === 1) return jsonResponse(401, { error: "Authentication required." });
      return jsonResponse(200, {
        ok: true,
        submission: { id: "sid-i", combined_status: "PUBLISHED", qid: "Q11", commons_file: "I.jpg" }
      });
    }
    throw new Error(`Unexpected ${call.method} ${call.url}`);
  };
  const first = await offline.syncPendingQueue({ manual: true });
  assert.equal(first.needsAuth, 1);
  let item = await offline.getQueueItem("client-i");
  assert.equal(item.status, "needs_auth");
  // Auto sync alone does not hammer the server while auth is missing.
  const auto = await offline.syncPendingQueue();
  assert.equal(auto.processed, 0);
  assert.equal(attempt, 1);
  const manual = await offline.syncPendingQueue({ manual: true });
  assert.equal(manual.published, 1);
  item = await offline.getQueueItem("client-i");
  assert.equal(item.status, "published");
  assert.equal(item.qid, "Q11");
});

test("an interrupted syncing item is recovered and synced after restart", async () => {
  resetQueue();
  await enqueue("client-j", "Place J", makePhoto("a1".repeat(20)));
  const queue = await offline.getQueue();
  await offline.putQueueItem({ ...queue[0], status: "syncing", nextRetryAt: 0 });
  fetchHandler = async (call) => {
    if (call.method === "GET" && call.url === "/api/submissions/lookup?client_id=client-j") {
      return jsonResponse(404, { error: "Submission not found." });
    }
    if (call.method === "POST" && call.url === "/api/submissions") {
      return jsonResponse(200, {
        ok: true,
        submission: { id: "sid-j", combined_status: "SAVED", qid: null, commons_file: null }
      });
    }
    if (call.method === "POST" && call.url === "/api/submissions/sid-j/publish") {
      return jsonResponse(200, {
        ok: true,
        qid: "Q12",
        commons_file: "J.jpg",
        submission: { id: "sid-j", combined_status: "PUBLISHED", qid: "Q12", commons_file: "J.jpg" }
      });
    }
    throw new Error(`Unexpected ${call.method} ${call.url}`);
  };
  const summary = await offline.syncPendingQueue();
  assert.equal(summary.published, 1);
  const item = await offline.getQueueItem("client-j");
  assert.equal(item.status, "published");
  assert.equal(item.qid, "Q12");
});

test("staged server drafts are reported separately from published uploads", async () => {
  resetQueue();
  await enqueue("client-k", "Place K", makePhoto("b2".repeat(20)));
  fetchHandler = async (call) => {
    if (call.method === "GET" && call.url === "/api/submissions/lookup?client_id=client-k") {
      return jsonResponse(404, { error: "Submission not found." });
    }
    if (call.method === "POST" && call.url === "/api/submissions") {
      return jsonResponse(200, {
        ok: true,
        submission: { id: "sid-k", combined_status: "SAVED", qid: null, commons_file: null }
      });
    }
    if (call.method === "POST" && call.url === "/api/submissions/sid-k/publish") {
      return jsonResponse(200, {
        ok: true,
        note: "Live Wikimedia writes are disabled.",
        submission: { id: "sid-k", combined_status: "PENDING_LIVE_WRITE", qid: null, commons_file: null }
      });
    }
    throw new Error(`Unexpected ${call.method} ${call.url}`);
  };
  const summary = await offline.syncPendingQueue({ manual: true });
  assert.equal(summary.staged, 1);
  assert.equal(summary.published, 0);
  const item = await offline.getQueueItem("client-k");
  assert.equal(item.status, "staged");
  assert.equal(item.commonsFile, null);
  assert.equal(offline.pendingPhotoCount(await offline.getQueue()), 0);
});

test("language pages are precached with the prefetch header and exact locale URLs", async () => {
  resetQueue();
  const cacheStore = new Map();
  const fakeCaches = {
    open: async () => ({
      match: async (key) => cacheStore.get(String(key)),
      put: async (key, value) => {
        cacheStore.set(String(key), value);
      }
    })
  };
  const previousCaches = global.caches;
  global.caches = fakeCaches;
  try {
    fetchHandler = async (call) => {
      return {
        ok: true,
        status: 200,
        clone() {
          return { ok: true, status: 200 };
        }
      };
    };
    await offline.precacheLanguagePages();
    assert.deepEqual(
      fetchCalls.map((call) => call.url),
      ["/?lang=en", "/?lang=fr"]
    );
    assert.ok(fetchCalls.every((call) => call.options.headers["X-WikiPin-Prefetch"] === "1"));
    assert.equal(cacheStore.size, 2);
    assert.ok(cacheStore.has("/?lang=en"));
    assert.ok(cacheStore.has("/?lang=fr"));

    // A second run reuses the cached locale pages without refetching.
    const callsBefore = fetchCalls.length;
    await offline.precacheLanguagePages();
    assert.equal(fetchCalls.length, callsBefore);
  } finally {
    if (previousCaches === undefined) delete global.caches;
    else global.caches = previousCaches;
  }
});

test("status labels distinguish local, staged and published states", () => {
  assert.match(offline.statusLabel({ status: "pending" }), /this device/i);
  assert.match(offline.statusLabel({ status: "published" }), /Published/i);
  assert.match(offline.statusLabel({ status: "staged" }), /live uploads are off/i);
  assert.match(offline.statusLabel({ status: "failed" }), /not uploaded/i);
  assert.notEqual(
    offline.statusLabel({ status: "pending" }),
    offline.statusLabel({ status: "published" })
  );
});

test("autosave draft round-trips form state and selected photos", async () => {
  resetQueue();
  const photo = makePhoto("ab".repeat(20));
  const statements = JSON.stringify([
    { property: "P1082", property_label: "population", datatype: "quantity", value: "250000" }
  ]);
  const saved = await offline.saveAutosaveDraft({
    payload: {
      site_name: "Autosaved Place",
      description: "Half-written description",
      commons_category: "Monuments",
      latitude: "6.45407",
      longitude: "3.39467",
      work_origin: "own",
      authorship: "self",
      license: "CC BY-SA 4.0",
      statements,
      qid: "Q42",
      qid_confirmed: "1",
      campaign_id: "camp-1"
    },
    photos: [photo],
    metadata: {
      selectedWd: {
        qid: "Q42",
        label: "Autosaved Place",
        description: "Desc",
        latitude: 6.4,
        longitude: 3.3
      },
      descriptionAutofilled: "Half-written description",
      campaignName: "Wiki Loves Monuments",
      lastPhotoCoords: { latitude: 6.45407, longitude: 3.39467 }
    }
  });
  assert.ok(saved.savedAt);
  assert.equal(saved.photos.length, 1);
  const draft = await offline.getAutosaveDraft();
  assert.ok(draft.savedAt);
  assert.equal(draft.payload.site_name, "Autosaved Place");
  assert.equal(draft.payload.commons_category, "Monuments");
  assert.equal(draft.payload.latitude, "6.45407");
  assert.equal(draft.payload.longitude, "3.39467");
  assert.equal(draft.payload.work_origin, "own");
  assert.equal(draft.payload.license, "CC BY-SA 4.0");
  assert.equal(draft.payload.qid, "Q42");
  assert.equal(draft.payload.campaign_id, "camp-1");
  assert.equal(draft.payload.statements, statements);
  assert.deepEqual(draft.metadata.selectedWd, {
    qid: "Q42",
    label: "Autosaved Place",
    description: "Desc",
    latitude: 6.4,
    longitude: 3.3
  });
  assert.equal(draft.metadata.descriptionAutofilled, "Half-written description");
  assert.equal(draft.metadata.campaignName, "Wiki Loves Monuments");
  assert.deepEqual(draft.metadata.lastPhotoCoords, { latitude: 6.45407, longitude: 3.39467 });
  assert.equal(draft.photos.length, 1);
  assert.equal(draft.photos[0].name, photo.name);
  assert.equal(draft.photos[0].type, "image/jpeg");
  assert.equal(draft.photos[0].size, photo.size);
  assert.equal(draft.photos[0].blob instanceof Blob, true);
  assert.equal(await draft.photos[0].blob.text(), await photo.blob.text());
  assert.equal((await offline.getQueue()).length, 0);
});

test("autosave updates preserve photos until replaced and clear independently of the queue", async () => {
  resetQueue();
  const queued = await enqueue("client-keep", "Queued Place", makePhoto("c".repeat(40)));
  const firstPhoto = makePhoto("1".repeat(40));
  await offline.saveAutosaveDraft({
    payload: basePayload("Draft One"),
    photos: [firstPhoto],
    metadata: { selectedWd: null, descriptionAutofilled: null, campaignName: "" }
  });

  // A text-only autosave keeps the previously stored photo blobs.
  await offline.saveAutosaveDraft({
    payload: { ...basePayload("Draft Two"), description: "Updated description" },
    metadata: { selectedWd: { qid: "Q7", label: "Draft Two" }, campaignName: "Campaign" }
  });
  let draft = await offline.getAutosaveDraft();
  assert.equal(draft.payload.site_name, "Draft Two");
  assert.equal(draft.metadata.campaignName, "Campaign");
  assert.equal(draft.photos.length, 1);
  assert.equal(draft.photos[0].name, firstPhoto.name);

  // Passing an explicit empty photo list removes the stored photos.
  await offline.saveAutosaveDraft({
    payload: basePayload("Draft Two"),
    photos: [],
    metadata: { selectedWd: null, descriptionAutofilled: null, campaignName: "" }
  });
  draft = await offline.getAutosaveDraft();
  assert.equal(draft.payload.site_name, "Draft Two");
  assert.equal(draft.photos.length, 0);

  // Re-add photos and clear the autosave; the queued contribution is untouched.
  await offline.saveAutosaveDraft({
    payload: basePayload("Draft Three"),
    photos: [makePhoto("2".repeat(40))],
    metadata: {}
  });
  assert.equal((await offline.getAutosaveDraft()).photos.length, 1);
  await offline.clearAutosaveDraft();
  assert.equal(await offline.getAutosaveDraft(), null);
  const queue = await offline.getQueue();
  assert.equal(queue.length, 1);
  assert.equal(queue[0].id, queued.id);
  assert.equal(queue[0].photos.length, 1);
});

test("autosave draft can hold selected photos before text is entered", async () => {
  resetQueue();
  const photo = makePhoto("9".repeat(40));
  await offline.saveAutosaveDraft({ payload: {}, photos: [photo], metadata: {} });
  const draft = await offline.getAutosaveDraft();
  assert.ok(draft);
  assert.deepEqual(draft.payload, {});
  assert.equal(draft.photos.length, 1);
  assert.equal(draft.photos[0].name, photo.name);
  await offline.clearAutosaveDraft();
  assert.equal(await offline.getAutosaveDraft(), null);
});

test("rendering the queue updates the mobile pending upload badge", () => {
  resetQueue();
  function fakeElement() {
    const classes = new Set();
    return {
      hidden: false,
      textContent: "",
      innerHTML: "",
      dataset: {},
      disabled: false,
      classList: {
        add: (name) => classes.add(name),
        remove: (name) => classes.delete(name),
        toggle: (name, force) => {
          if (force) classes.add(name);
          else classes.delete(name);
        },
        contains: (name) => classes.has(name)
      },
      setAttribute() {}
    };
  }
  const elements = {
    offlineQueueList: fakeElement(),
    offlineQueueEmpty: fakeElement(),
    pendingUploadSummary: fakeElement(),
    mobilePendingBadge: fakeElement(),
    offlineIndicator: fakeElement(),
    offlineIndicatorText: fakeElement(),
    syncNowBtn: fakeElement(),
    offlineHelp: fakeElement()
  };
  const previousDocument = global.document;
  global.document = {
    getElementById: (id) => elements[id] || null
  };
  try {
    const pending = {
      id: "badge-pending",
      status: "pending",
      createdAt: "2026-01-01T00:00:00.000Z",
      updatedAt: "2026-01-01T00:00:00.000Z",
      payload: basePayload("Badge Place"),
      photos: [makePhoto("6".repeat(40)), makePhoto("7".repeat(40))]
    };

    offline.renderQueue([pending]);
    assert.match(elements.offlineQueueList.innerHTML, /Badge Place/);
    assert.equal(elements.mobilePendingBadge.hidden, false);
    assert.equal(elements.mobilePendingBadge.textContent, "2 photographs pending upload");
    assert.equal(elements.mobilePendingBadge.dataset.pendingItems, "1");
    assert.equal(elements.pendingUploadSummary.textContent, "2 photographs pending upload");
    assert.equal(elements.pendingUploadSummary.dataset.pendingItems, "1");

    offline.renderQueue([{ ...pending, status: "published" }]);
    assert.equal(elements.mobilePendingBadge.hidden, true);
    assert.equal(elements.mobilePendingBadge.textContent, "");
    assert.equal("pendingItems" in elements.mobilePendingBadge.dataset, false);
    assert.equal(elements.pendingUploadSummary.textContent, "No pending uploads");
    assert.equal(elements.pendingUploadSummary.dataset.pendingItems, "0");

    offline.renderQueue([pending, { ...pending, id: "badge-done", status: "published" }]);
    assert.equal(elements.mobilePendingBadge.hidden, false);
    assert.equal(elements.mobilePendingBadge.textContent, "2 photographs pending upload");
    assert.equal(elements.mobilePendingBadge.dataset.pendingItems, "1");

    offline.renderQueue([]);
    assert.equal(elements.mobilePendingBadge.hidden, true);
    assert.equal(elements.mobilePendingBadge.textContent, "");
  } finally {
    if (previousDocument === undefined) delete global.document;
    else global.document = previousDocument;
  }
});

test("local EXIF parser reads little-endian JPEG GPS metadata", () => {
  const tiff = tiffWithGps({ little: true, latRef: "N", lonRef: "E", lat: [6, 27, 0], lon: [3, 24, 0] });
  assertCoords(photoExif.parseTiffGps(tiff), 6.45, 3.4);
  assertCoords(photoExif.parseGpsFromBuffer(tiff), 6.45, 3.4);
  assertCoords(photoExif.parseGpsFromBuffer(jpegWithExif(tiff)), 6.45, 3.4);
});

test("local EXIF parser handles big-endian JPEG and southern/western hemispheres", () => {
  const tiff = tiffWithGps({
    little: false,
    latRef: "S",
    lonRef: "W",
    lat: [33, 51, 54],
    lon: [151, 12, 36]
  });
  assertCoords(
    photoExif.parseGpsFromBuffer(jpegWithExif(tiff)),
    -(33 + 51 / 60 + 54 / 3600),
    -(151 + 12 / 60 + 36 / 3600)
  );
});

test("local EXIF parser reads GPS from WebP, PNG and ArrayBuffer metadata", () => {
  const tiff = tiffWithGps({
    latRef: "S",
    lonRef: "W",
    lat: [1, 2, 3],
    lon: [4, 5, 6]
  });
  const latitude = -(1 + 2 / 60 + 3 / 3600);
  const longitude = -(4 + 5 / 60 + 6 / 3600);
  assertCoords(photoExif.parseGpsFromBuffer(webpWithExif(tiff)), latitude, longitude);
  assertCoords(photoExif.parseGpsFromBuffer(pngWithExif(tiff)), latitude, longitude);
  assertCoords(photoExif.parseGpsFromBuffer(jpegWithExif(tiff).buffer), latitude, longitude);
});

test("local EXIF parser supports signed rational GPS values", () => {
  const tiff = tiffWithGps({
    signed: true,
    latRef: "",
    lonRef: "",
    lat: [-6, -27, 0],
    lon: [3, 24, 0]
  });
  assertCoords(photoExif.parseGpsFromBuffer(jpegWithExif(tiff)), -6.45, 3.4);
});

test("local EXIF parser rejects missing, truncated and out-of-range GPS data", () => {
  assert.equal(photoExif.parseGpsFromBuffer(null), null);
  assert.equal(photoExif.parseGpsFromBuffer(new Uint8Array(0)), null);
  assert.equal(photoExif.parseGpsFromBuffer(asciiBytes("not an image at all")), null);
  const valid = tiffWithGps();
  assert.equal(photoExif.parseTiffGps(valid.subarray(0, 16)), null);
  const outOfRange = tiffWithGps({ lat: [95, 0, 0], lon: [3, 24, 0] });
  assert.equal(photoExif.parseGpsFromBuffer(jpegWithExif(outOfRange)), null);
  assert.equal(photoExif.parseGpsFromBuffer(new Uint8Array([0xff, 0xd8, 0xff, 0xd9])), null);
});

test("local EXIF file reader supports blobs and tolerates unreadable files", async () => {
  const tiff = tiffWithGps({ lat: [6, 27, 0], lon: [3, 24, 0] });
  const blob = new Blob([jpegWithExif(tiff)], { type: "image/jpeg" });
  assertCoords(await photoExif.readGpsFromFile(blob), 6.45, 3.4);
  assert.equal(await photoExif.readGpsFromFile(null), null);
  assert.equal(
    await photoExif.readGpsFromFile({
      arrayBuffer: async () => {
        throw new Error("read failed");
      }
    }),
    null
  );
  assert.equal(await photoExif.readGpsFromFile({ arrayBuffer: async () => asciiBytes("nope") }), null);
});

// ---- Runner -------------------------------------------------------------
(async () => {
  let failed = 0;
  for (const { name, fn } of tests) {
    try {
      await fn();
      console.log(`ok - ${name}`);
    } catch (err) {
      failed += 1;
      console.error(`not ok - ${name}`);
      console.error(err && err.stack ? err.stack : err);
    }
  }
  if (failed) {
    console.error(`${failed} of ${tests.length} offline client tests failed`);
    process.exitCode = 1;
  } else {
    console.log(`${tests.length} offline client tests passed`);
  }
})();

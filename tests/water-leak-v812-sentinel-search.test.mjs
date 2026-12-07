import test, { beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const source = await readFile(new URL("../cloudflare-preview/functions/api/sentinel-search.js", import.meta.url), "utf8");
const moduleUrl = "data:text/javascript;base64," + Buffer.from(source).toString("base64");
const { onRequest } = await import(moduleUrl);

let originalFetch;
let calls;

beforeEach(() => {
  originalFetch = globalThis.fetch;
  calls = [];
});
afterEach(() => {
  globalThis.fetch = originalFetch;
});

function makeRequest(query = "", method = "GET") {
  return new Request("https://example.test/api/sentinel-search" + query, { method });
}

function validQuery(overrides = {}) {
  const q = new URLSearchParams({
    bbox: "-4.12,5.32,-3.92,5.52",
    start: "2026-10-01T00:00:00.000Z",
    stop: "2026-11-01T23:59:59.000Z",
    limit: "10",
    ...overrides
  });
  return "?" + q.toString();
}

test("OPTIONS répond sans appeler le catalogue", async () => {
  globalThis.fetch = async () => { throw new Error("fetch ne doit pas être appelé"); };
  const response = await onRequest({ request: makeRequest("", "OPTIONS") });
  assert.equal(response.status, 200);
  assert.equal(await response.text(), "");
});

test("refuse les méthodes autres que GET", async () => {
  globalThis.fetch = async () => { throw new Error("fetch ne doit pas être appelé"); };
  const response = await onRequest({ request: makeRequest("", "POST") });
  assert.equal(response.status, 405);
  assert.match((await response.json()).error, /Méthode non autorisée/);
});

test("refuse une emprise hors limites", async () => {
  globalThis.fetch = async () => { throw new Error("fetch ne doit pas être appelé"); };
  const response = await onRequest({ request: makeRequest(validQuery({ bbox: "-4,5,-3,95" })) });
  assert.equal(response.status, 400);
  assert.match((await response.json()).error, /Emprise invalide/);
});

test("refuse une période inversée", async () => {
  globalThis.fetch = async () => { throw new Error("fetch ne doit pas être appelé"); };
  const response = await onRequest({ request: makeRequest(validQuery({
    start: "2026-11-02T00:00:00.000Z",
    stop: "2026-11-01T00:00:00.000Z"
  })) });
  assert.equal(response.status, 400);
  assert.match((await response.json()).error, /Dates invalides/);
});

test("refuse une limite non autorisée", async () => {
  globalThis.fetch = async () => { throw new Error("fetch ne doit pas être appelé"); };
  const response = await onRequest({ request: makeRequest(validQuery({ limit: "7" })) });
  assert.equal(response.status, 400);
  assert.match((await response.json()).error, /limite doit être 5, 10 ou 20/);
});

test("normalise une scène STAC et signe les liens raster", async () => {
  globalThis.fetch = async (input, init = {}) => {
    const url = String(input);
    calls.push({ url, init });
    if (url.endsWith("/api/stac/v1/search")) {
      return Response.json({
        type: "FeatureCollection",
        links: [],
        features: [{
          id: "S1_TEST_SCENE",
          geometry: { type: "Polygon", coordinates: [[[-4.1,5.3],[-3.9,5.3],[-3.9,5.5],[-4.1,5.5],[-4.1,5.3]]] },
          properties: {
            datetime: "2026-10-15T06:12:00Z",
            platform: "sentinel-1a",
            "sat:orbit_state": "ascending",
            "sat:relative_orbit": 42,
            "sar:instrument_mode": "IW",
            "sar:product_type": "GRD",
            "sar:incidence_angle": null,
            "sar:polarizations": ["VV", "VH"]
          },
          assets: {
            vv: { href: "https://example.blob.core.windows.net/data/vv.tif?old=1" },
            vh: { href: "https://example.blob.core.windows.net/data/vh.tif" }
          }
        }]
      });
    }
    if (url.endsWith("/api/sas/v1/token/sentinel-1-rtc")) {
      return Response.json({ token: "sig=test-token" });
    }
    throw new Error("Unexpected URL: " + url);
  };

  const response = await onRequest({ request: makeRequest(validQuery()) });
  assert.equal(response.status, 200);
  const data = await response.json();
  assert.equal(data.source, "Microsoft Planetary Computer STAC");
  assert.equal(data.count, 1);
  assert.equal(data.scenes[0].id, "S1_TEST_SCENE");
  assert.equal(data.scenes[0].relativeOrbit, 42);
  assert.equal(data.scenes[0].instrumentMode, "IW");
  assert.equal(data.scenes[0].productType, "GRD");
  assert.equal(data.scenes[0].incidenceAngle, null);
  assert.deepEqual(data.scenes[0].polarizations, ["VV", "VH"]);
  assert.match(data.scenes[0].assets.vv.href, /sig=test-token/);
  assert.match(data.scenes[0].assets.vh.href, /sig=test-token/);
  // 1 STAC request + 2 per-asset direct-sign attempts + 1 cached collection token.
  assert.equal(calls.length, 4);
  assert.equal(calls.filter(call => call.url.endsWith("/api/stac/v1/search")).length, 1);
  assert.equal(calls.filter(call => call.url.includes("/api/sas/v1/sign?")).length, 2);
  assert.equal(calls.filter(call => call.url.endsWith("/api/sas/v1/token/sentinel-1-rtc")).length, 1);
});

test("retourne une liste vide sans inventer de scène", async () => {
  globalThis.fetch = async input => {
    const url = String(input);
    if (url.endsWith("/api/stac/v1/search")) return Response.json({ type: "FeatureCollection", links: [], features: [] });
    if (url.endsWith("/api/sas/v1/token/sentinel-1-rtc")) return Response.json({ token: "" });
    throw new Error("Unexpected URL: " + url);
  };
  const response = await onRequest({ request: makeRequest(validQuery()) });
  assert.equal(response.status, 200);
  const data = await response.json();
  assert.equal(data.count, 0);
  assert.equal(data.scenes.length, 0);
  assert.match(data.diagnostic, /aucune scène/);
});

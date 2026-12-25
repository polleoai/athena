"use strict";

/**
 * 12-capture-local-network: the plugin's own page capture, in the real Obsidian,
 * must not reach this computer (scripts/lib/capture-proxy.js). Electron's session,
 * its proxy settings and electron.remote are what tests/test-capture-proxy.js can
 * only stand in for.
 *
 * A server on the guest's 127.0.0.1 plays a local device. browserCapture() refuses its
 * address by itself, so the session is tested directly too: a window opened in it asks
 * for the device in every way a page can.
 */

const http = require("http");
const { test, expect } = require("./_helpers");

test("page capture stays off this computer, is granted nothing, and still captures a public page", async ({ obsidian }, testInfo) => {
  test.setTimeout(240_000);
  const { page } = obsidian;
  const hits = [];
  const device = http.createServer((q, r) => {
    hits.push(q.url);
    r.setHeader("content-type", "text/html");
    r.end(`<h1>Local device</h1><p>${"settings page of a local device ".repeat(20)}</p>`);
  });
  await new Promise((ok) => device.listen(0, "127.0.0.1", ok));
  const { port } = device.address();
  const PUBLIC = "https://en.wikipedia.org/wiki/Knowledge_base";
  try {
    const text = (url) => page.evaluate(async (u) => {
      const r = await window.app.plugins.plugins.athena.browserCapture(u);
      return r && r.text;
    }, url);
    expect(await text(PUBLIC)).toContain("knowledge");
    for (const host of ["127.0.0.1", "localhost"]) expect(await text(`http://${host}:${port}/start`), host).toBeNull();

    // The session itself, opened as _browserWindowCapture opens it.
    const got = await page.evaluate(async ({ url, port }) => {
      const athena = window.app.plugins.plugins.athena;
      const partition = await athena._capturePartition(url);
      const BW = athena._electronBrowserWindow;
      const open = (webPreferences) => new BW({ show: false, webPreferences: { sandbox: true, contextIsolation: true, ...webPreferences } });
      const out = { partition };
      const win = open({ partition });
      try {
        out.direct = await win.loadURL(`http://127.0.0.1:${port}/direct`).then(() => "loaded", () => "refused");
        out.byName = await win.loadURL(`http://localhost:${port}/by-name`).then(() => "loaded", () => "refused");
        const frames = `<iframe src="http://127.0.0.1:${port}/frame"></iframe><img src="http://localhost:${port}/image">`;
        await win.loadURL("data:text/html," + encodeURIComponent(frames));
        await win.loadURL(url);
        out.page = await win.webContents.executeJavaScript(`(async () => {
          const r = {};
          r.location = await new Promise((ok) => navigator.geolocation.getCurrentPosition(() => ok("granted"), (e) => ok("error " + e.code)));
          r.notify = await Notification.requestPermission();
          r.media = await navigator.mediaDevices.getUserMedia({ audio: true }).then(() => "granted", (e) => e.name);
          r.popup = window.open("https://example.com/") ? "opened" : "blocked";
          return r;
        })()`);
        await new Promise((ok) => setTimeout(ok, 1500));
        out.windows = BW.getAllWindows().length;
      } finally { win.destroy(); }
      return out;
    }, { url: PUBLIC, port });
    await testInfo.attach("session.json", { body: JSON.stringify({ got, hits }, null, 2), contentType: "application/json" });
    expect(got.partition).toMatch(/^athena-capture-/);
    expect([got.direct, got.byName]).toEqual(["refused", "refused"]);
    expect(got.page).toMatchObject({ location: "error 1", notify: "denied", popup: "blocked" });
    // A guest without a microphone answers before anyone asks for permission.
    expect(["NotAllowedError", "NotFoundError"]).toContain(got.page.media);
    expect(hits, "the local device was asked").toEqual([]);

    // The control: Obsidian's ordinary session does reach it, so the refusals above mean something.
    expect(await page.evaluate(async (u) => {
      const win = new window.app.plugins.plugins.athena._electronBrowserWindow({ show: false, webPreferences: { sandbox: true } });
      try { await win.loadURL(u); return "loaded"; } catch { return "refused"; } finally { win.destroy(); }
    }, `http://127.0.0.1:${port}/control`)).toBe("loaded");
    expect(hits).toContain("/control");
  } finally {
    device.closeAllConnections();
    device.close();
  }
});

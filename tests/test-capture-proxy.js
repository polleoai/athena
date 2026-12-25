/**
 * test-capture-proxy.js — node --test
 *
 * The plugin's own browser capture (`kb add <url>` in the chat, inbox/url-new.txt)
 * must not reach this computer or the local network: not at the start address, not
 * through a redirect, a frame or a script request, and not through a public name
 * that resolves to a private address.
 *
 * The same for the Chromium of `kb capture-deep` (last tests).
 *
 * The plugin's real browserCapture() runs here. Electron is a stand-in: a window
 * that really fetches over HTTP, follows redirects as a browser does, and sends
 * everything to the proxy its session was given (none: straight out). Two real
 * servers on 127.0.0.1 play "a public site" and "a device on the local network".
 * tests/test_capture_proxy_chromium.py is the twin with a real Chromium.
 */
// prebook-scans: scripts/
"use strict";

const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const dns = require("node:dns");
const fs = require("node:fs");
const http = require("node:http");
const Module = require("node:module");
const net = require("node:net");
const path = require("node:path");

const ROOT = path.resolve(__dirname, "..");
const PUBLIC_IP = "93.184.215.14";
const SECRET = "ROUTER ADMIN PAGE ".repeat(20);
const ARTICLE = "An ordinary article with enough words to be kept. ".repeat(10);

const realConnect = net.connect.bind(net);
const realLookup = dns.promises.lookup;
const realLoad = Module._load;
let site, device, sitePort, devicePort, deviceHits, siteHits, dials, names;

// ── the stand-in browser ──

/** One GET as the browser would send it: through `proxy` when the session has one. */
function get(url, proxy, agent = "Obsidian") {
  const u = new URL(url);
  const at = proxy ? { host: "127.0.0.1", port: proxy, path: url }
    // No proxy: the browser resolves the name itself.
    : { host: "127.0.0.1", port: u.port || 80, path: u.pathname + u.search };
  return new Promise((resolve, reject) => {
    const req = http.request({ ...at, headers: { host: u.host, "user-agent": agent },
      createConnection: () => realConnect({ host: at.host, port: Number(at.port) }) }, (res) => {
      let body = "";
      res.on("data", (d) => (body += d)).on("end", () => resolve({ status: res.statusCode, headers: res.headers, body }));
    });
    req.on("error", reject);
    req.end();
  });
}

async function browse(url, portFor, agent) {
  for (let hop = 0; hop < 5; hop++) {
    const r = await get(url, portFor(url), agent);
    if (r.status >= 300 && r.status < 400) { url = new URL(r.headers.location, url).href; continue; }
    const frame = /<iframe src="([^"]+)"/.exec(r.body);
    if (frame) r.body += await get(frame[1], portFor(frame[1])).then((f) => f.body, () => "");
    return r.body;
  }
  throw new Error("ERR_TOO_MANY_REDIRECTS");
}

function fakeElectron({ remote = true, ignoresProxy = false, systemProxy = false } = {}) {
  const sessions = new Map();
  const session = (name) => {
    if (!sessions.has(name)) {
      const s = { name, port: 0, bypass: "", asked: null, listeners: {},
        // As Electron: with no handler, a page is granted whatever it asks for.
        setPermissionRequestHandler(f) { s.asked = f; }, setPermissionCheckHandler() {}, setDevicePermissionHandler() {},
        on(event, f) { (s.listeners[event] ||= []).push(f); },
        async setProxy(c) {
          if (ignoresProxy) return;
          s.port = Number((/:(\d+)$/.exec(c.proxyRules || "") || [])[1] || 0);
          s.bypass = c.proxyBypassRules || "";
        },
        // As Chromium: this computer's own names go around a proxy unless "<-loopback>" is set.
        portFor(url) {
          const local = /^(localhost|127\.|\[::1\])/.test(new URL(url).hostname);
          return local && s.bypass !== "<-loopback>" ? 0 : s.port;
        },
        async resolveProxy(url) { const p = s.portFor(url); return p ? `PROXY 127.0.0.1:${p}` : "DIRECT"; } };
      sessions.set(name, s);
    }
    return sessions.get(name);
  };
  const defaultSession = { resolveProxy: async () => (systemProxy ? "PROXY proxy.corp:3128" : "DIRECT") };
  class BrowserWindow {
    constructor(o) {
      BrowserWindow.made.push(o);
      this.s = session((o.webPreferences || {}).partition || "default");
      this.webContents = {
        executeJavaScript: async () => ({ title: "T", text: this.body, images: [] }),
        setWebRTCIPHandlingPolicy: (p) => { BrowserWindow.webrtc = p; },
        setWindowOpenHandler: (f) => { BrowserWindow.popup = f(); },
      };
    }
    async loadURL(url, o = {}) { BrowserWindow.agents.push(o.userAgent || "own"); this.body = await browse(url, (u) => this.s.portFor(u), o.userAgent); }
    destroy() { BrowserWindow.gone++; } close() { this.destroy(); } isDestroyed() { return false; }
  }
  Object.assign(BrowserWindow, { made: [], agents: [], gone: 0 });
  const electron = remote ? { remote: { BrowserWindow, session: { fromPartition: (n) => session(n), defaultSession } } } : {};
  return { electron, BrowserWindow, sessions };
}

function loadPlugin(electron) {
  // Obsidian, and Gryphon's code: neither has a part in a capture. Whatever is asked of them is
  // a function that does nothing (and can be called, extended or spread).
  const stub = new Proxy(function () {}, { get: (t, k) => (k === "prototype" ? t.prototype : k === "buildEnhancedPath" ? () => process.env.PATH : function () {}) });
  Module._load = function (request, ...rest) {
    if (request === "obsidian" || /vendor\/gryphon\//.test(request) || request.startsWith("@polleoai/")) return stub;
    if (request === "electron") return electron;
    if (request === "@electron/remote") throw Object.assign(new Error("no @electron/remote"), { code: "MODULE_NOT_FOUND" });
    return realLoad.call(this, request, ...rest);
  };
  const file = path.join(ROOT, "src", "athena", "plugin.js");
  delete require.cache[file];
  const Plugin = require(file);
  const p = Object.create((Plugin.default || Plugin).prototype);
  p.app = { vault: { adapter: { basePath: "/nowhere" } }, workspace: { getLeavesOfType: () => [] } };
  return p;
}

const pub = (p) => `http://public.example:${sitePort}${p}`;
const priv = () => `http://127.0.0.1:${devicePort}/admin`;

before(async () => {
  device = http.createServer((q, r) => { deviceHits.push(q.url); r.end(SECRET); });
  site = http.createServer((q, r) => {
    siteHits.push(q.url);
    const to = new URL(q.url, "http://x").searchParams.get("to");
    if (q.url.startsWith("/redirect")) { r.writeHead(302, { location: to }); return r.end(); }
    if (q.url.startsWith("/broken")) { q.socket.end("HTTP/1.1 099 x\r\ncontent-length: 2\r\n\r\nhi"); return; }
    if (q.url.startsWith("/for-chrome")) return r.end(/Chrome/.test(q.headers["user-agent"] || "") ? ARTICLE : "go away");
    if (q.url.startsWith("/frame")) return r.end(`${ARTICLE}<iframe src="${to}"></iframe>`);
    r.end(ARTICLE);
  });
  for (const s of [device, site]) await new Promise((ok) => s.listen(0, "127.0.0.1", ok));
  devicePort = device.address().port; sitePort = site.address().port;
  // The internet, as Athena's own Node code sees it: names from a table, and the
  // public address leads to the test's site. Every connection it makes is noted.
  dns.promises.lookup = async (host) => {
    if (!names[host]) throw Object.assign(new Error(`ENOTFOUND ${host}`), { code: "ENOTFOUND" });
    return names[host].map((address) => ({ address, family: net.isIP(address) }));
  };
  net.connect = (o, ...rest) => {
    const go = (address) => { dials.push(address); return realConnect({ host: address === PUBLIC_IP ? "127.0.0.1" : address, port: o.port }, ...rest); };
    if (net.isIP(o.host)) return go(o.host);
    let sock; o.lookup(o.host, { all: true }, (e, list) => { sock = go(list[0].address); }); return sock;
  };
});
after(() => {
  net.connect = realConnect; dns.promises.lookup = realLookup; Module._load = realLoad;
  for (const s of [device, site]) { s.closeAllConnections(); s.close(); }
});
beforeEach(() => {
  deviceHits = []; siteHits = []; dials = [];
  names = { "public.example": [PUBLIC_IP], "rebind.example": ["127.0.0.1"], "mixed.example": [PUBLIC_IP, "10.0.0.1"] };
});

async function capture(url, opts = {}) {
  const e = fakeElectron(opts);
  const plugin = loadPlugin(e.electron);
  try { return { got: await plugin.browserCapture(url), ...e, plugin }; }
  finally { if (plugin._captureProxy) (await plugin._captureProxy).close(); }
}

// what it leads through, the address, whether the public site must have been asked first
const PRIVATE = [
  ["the start address", () => priv(), false],
  ["a redirect", () => pub(`/redirect?to=${encodeURIComponent(priv())}`), true],
  ["two redirects", () => pub(`/redirect?to=${encodeURIComponent(pub(`/redirect?to=${encodeURIComponent(priv())}`))}`), true],
  ["a public name that resolves to a private address", () => `http://rebind.example:${devicePort}/admin`, false],
  ["a redirect to such a name", () => pub(`/redirect?to=${encodeURIComponent(`http://rebind.example:${devicePort}/admin`)}`), true],
];
for (const [what, url, viaSite] of PRIVATE) {
  test(`nothing on the local network is reached through ${what}`, async () => {
    const { got } = await capture(url());
    assert.equal(siteHits.length > 0, viaSite, "the public site");
    assert.deepEqual(deviceHits, [], "the device was asked");
    assert.equal(got, null, "and its page came back");
  });
}

test("a frame can't read the local network; the page around it is still captured", async () => {
  const { got } = await capture(pub(`/frame?to=${encodeURIComponent(priv())}`));
  assert.deepEqual(deviceHits, []);
  assert.match(got.text, /ordinary article/);
  assert.doesNotMatch(got.text, /ROUTER ADMIN/);
});

test("an ordinary page is captured, through an address that was checked, in a session granted nothing", async () => {
  const { got, BrowserWindow, sessions } = await capture(pub("/article"));
  assert.match(got.text, /ordinary article/);
  assert.deepEqual([...new Set(dials)], [PUBLIC_IP]);
  const { partition, sandbox } = BrowserWindow.made[0].webPreferences;
  assert.equal(sandbox, true);
  assert.ok(!partition.startsWith("persist:"), "nothing of the session stays on disk");
  assert.equal(BrowserWindow.webrtc, "disable_non_proxied_udp");
  assert.deepEqual(BrowserWindow.popup, { action: "deny" });
  assert.equal(BrowserWindow.gone, BrowserWindow.made.length, "no window is left");
  const s = sessions.get(partition);
  for (const p of ["openExternal", "media", "geolocation", "notifications"]) {
    let answer = "granted: nobody was asked";
    if (s.asked) s.asked(null, p, (yes) => { answer = yes; });
    assert.equal(answer, false, p);
  }
  let cancelled = false;
  for (const f of s.listeners["will-download"] || []) f({}, { cancel: () => { cancelled = true; } });
  assert.ok(cancelled, "a download is cancelled");
});

test("a site that turns Obsidian's browser away gets a second try as Chrome", async () => {
  const { got, BrowserWindow } = await capture(pub("/for-chrome"));
  assert.match(got.text, /ordinary article/);
  assert.equal(BrowserWindow.agents.length, 2);
  assert.match(BrowserWindow.agents[1], /Chrome/);
});

test("one private address among a name's answers is enough to refuse it, and the plugin can say so", async () => {
  const { got, plugin, BrowserWindow } = await capture(`http://mixed.example:${sitePort}/article`);
  assert.equal(got, null);
  assert.deepEqual(dials, []);
  assert.match(plugin._couldNotOpen().summary, /non-public address 10\.0\.0\.1.*Web Clipper/);
  assert.equal(plugin._captureLocal, true, "the ingest stops here");
  assert.equal(BrowserWindow.made.length, 1, "no second try");
});

test("no guarded session, or a proxy of the user's own: no window is opened", async () => {
  for (const opts of [{ remote: false }, { ignoresProxy: true }, { systemProxy: true }]) {
    const { got, BrowserWindow, plugin } = await capture(pub("/article"), opts);
    assert.equal(got, null, JSON.stringify(opts));
    assert.equal(BrowserWindow.made.length, 0, JSON.stringify(opts));
    assert.equal(plugin._captureLocal, false, "Python may still try");
    if (opts.systemProxy) assert.match(plugin._couldNotOpen().summary, /uses a proxy/);
  }
});

// ── the proxy by itself ──

const { startCaptureProxy, chromiumOptions } = (() => {
  try { return require("../scripts/lib/capture-proxy"); } catch { return {}; }
})();

/** What a browser does for https:// and ws://: ask the proxy for a tunnel. */
function connectVia(port, target) {
  return new Promise((resolve) => {
    const s = realConnect({ host: "127.0.0.1", port });
    let got = "";
    s.on("data", (d) => { got += d; if (/\r\n\r\n/.test(got)) resolve({ s, got }); });
    s.on("close", () => resolve({ s, got }));
    s.on("error", () => {});
    s.write(`CONNECT ${target} HTTP/1.1\r\nhost: ${target}\r\n\r\n`);
  });
}

test("a tunnel (https, websocket) opens only to a public address", async () => {
  const proxy = await startCaptureProxy();
  try {
    for (const t of [`127.0.0.1:${devicePort}`, `localhost:${devicePort}`, `[::1]:${devicePort}`, "10.0.0.1:443", "169.254.169.254:80",
      `[::ffff:127.0.0.1]:${devicePort}`, `2130706433:${devicePort}`, `rebind.example:${devicePort}`, "mixed.example:443", "gone.example:443",
      `user@public.example:${sitePort}`, "public.example", `127.0.0.1:${proxy.port}`, ""]) {
      const { got } = await connectVia(proxy.port, t);
      assert.equal(got, "", `a tunnel to ${t || "(nothing)"} was answered`);
    }
    assert.deepEqual(dials, []);
    const { s, got } = await connectVia(proxy.port, `public.example:${sitePort}`);
    assert.match(got, /^HTTP\/1\.1 200 /);
    const page = await new Promise((ok) => { let b = ""; s.on("data", (d) => (b += d)).on("end", () => ok(b)); s.write("GET /article HTTP/1.1\r\nhost: x\r\nconnection: close\r\n\r\n"); });
    assert.match(page, /ordinary article/);
    assert.deepEqual(dials, [PUBLIC_IP]);
  } finally { proxy.close(); }
});

test("the proxy listens on this computer only, refuses to be a web page, and closes", async () => {
  const proxy = await startCaptureProxy();
  await assert.rejects(get(`http://127.0.0.1:${proxy.port}/`, 0), "a plain request to the proxy itself");
  assert.equal(proxy.address, "127.0.0.1");
  proxy.close();
  await assert.rejects(get(pub("/article"), proxy.port));
});

test("a malformed answer ends that request, not the plugin", async () => {
  const proxy = await startCaptureProxy();
  try {
    await assert.rejects(get(pub("/broken"), proxy.port));
    assert.match((await get(pub("/article"), proxy.port)).body, /ordinary article/);
  } finally { proxy.close(); }
});

test("this computer's own network counts as local, by its public addresses too, and nothing else does", () => {
  const { onOwnNetwork, ipIsInternal } = require("../scripts/lib/url-guard");
  // Every computer has ::1; an IPv4 address must not be found in the network around it.
  const mine = { lo0: [{ address: "::1" }, { address: "127.0.0.1" }, { address: "fe80::1%lo0" }],
    en0: [{ address: "2601:db00:1:2::5" }, { address: "203.0.114.9" }], utun0: [{ address: "198.41.0.4" }] };
  for (const [ip, fam, want] of [["2601:db00:1:2::5", "ipv6", true], ["2601:db00:1:2:aaaa::1", "ipv6", true], ["2601:db00:1:3::1", "ipv6", false],
    ["203.0.114.9", "ipv4", true], ["203.0.114.1", "ipv4", false], ["198.41.0.4", "ipv4", true], ["198.41.0.5", "ipv4", false],
    ["8.8.8.8", "ipv4", false], ["2606:4700:4700::1111", "ipv6", false]]) assert.equal(onOwnNetwork(ip, fam, mine), want, ip);
  assert.equal(onOwnNetwork("8.8.8.8", "ipv4", {}), false);
  // With this computer's real interfaces: well-known public addresses stay public.
  for (const ip of ["8.8.8.8", "1.1.1.1", "93.184.215.14", "2606:4700:4700::1111", "::ffff:8.8.8.8"]) assert.equal(ipIsInternal(ip), false, ip);
});

// ── who uses it ──

test("stopping a capture ends it: no second window", async () => {
  const e = fakeElectron(), plugin = loadPlugin(e.electron);
  try {
    const running = plugin.browserCapture(pub("/for-chrome"));
    while (!e.BrowserWindow.made.length) await new Promise((ok) => setTimeout(ok, 5));
    plugin.abortBrowserCapture();
    assert.equal(await running, null);
    assert.equal(e.BrowserWindow.made.length, 1);
  } finally { (await plugin._captureProxy).close(); }
});

test("the plugin opens a capture window in one place, and a page that leads somewhere local goes to no other path", () => {
  const src = fs.readFileSync(path.join(ROOT, "src", "athena", "plugin.js"), "utf8");
  const open = src.indexOf("await this.browserCapture(cleanUrl"), stop = src.indexOf("this._captureLocal) return this._couldNotOpen()");
  assert.ok(open > 0 && open < stop && stop < src.indexOf('this.runMechanical("add", [cleanUrl]'));
  assert.equal(src.split("new BW(").length, 2);
  assert.doesNotMatch(src, /createElement\("webview"\)|new BrowserWindow\(/);
});

test("capture-deep starts its Chromium behind the proxy, and nothing else in scripts/ or bin/ opens pages without it", () => {
  const src = fs.readFileSync(path.join(ROOT, "scripts", "capture-deep.js"), "utf8");
  assert.match(src, /startCaptureProxy\([\s\S]*?launchPersistentContext\(AUTH_DIR, \{[\s\S]*?\.\.\.captureProxy\.chromiumOptions\(proxy\.port\)/);
  const o = chromiumOptions(4242);
  assert.deepEqual(o.proxy, { server: "http://127.0.0.1:4242", bypass: "<-loopback>" });
  assert.ok(o.args.some((a) => /^--force-webrtc-ip-handling-policy=disable_non_proxied_udp$/.test(a)));
  // x-cookie-import opens x.com only.
  assert.equal(src.split("await stopIfLocal();").length, 3, "checked after loading, and again before saving");
  assert.ok(src.lastIndexOf("await stopIfLocal();") < src.indexOf("safeWrite.mkdir(VAULT_ROOT, clipDir)"));
  for (const f of fs.readdirSync(path.join(ROOT, "scripts")).filter((f) => /\.(js|mjs|py)$/.test(f) && !["capture-deep.js", "x-cookie-import.js"].includes(f))) {
    assert.doesNotMatch(fs.readFileSync(path.join(ROOT, "scripts", f), "utf8"), /launchPersistentContext\(|chromium\.launch\(/, f);
  }
});

// Here because only this file loads the real plugin class (tests/test-pinned-gryphon-start.js has the rest).
test("the plugin itself names .athena as the second folder closed to the assistant's file tools", () => {
  assert.equal(loadPlugin(fakeElectron().electron).absolutePluginDir(), path.join("/nowhere", ".athena"));
});

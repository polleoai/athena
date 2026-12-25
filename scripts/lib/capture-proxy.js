"use strict";

/**
 * capture-proxy.js: keeps Athena's own browsers off this computer and the local
 * network. Both use it: the hidden window the plugin opens a page in (plugin.js)
 * and the Chromium of capture-deep.js. The `kb` commands' own downloads have
 * bin/lib/url_safety.py, and arcus its own proxy.
 *
 * The address of a capture comes from the user or the inbox, but where the page
 * then leads does not: a redirect, a frame, a script or a public name with a
 * private address could reach a router or a service on this computer, and its
 * answer would be saved as a page. Checking requests from inside the browser isn't
 * enough: Playwright doesn't show a redirect's target to page.route at all.
 *
 * So the browser gets a session that sends everything to a small proxy in this
 * process, which
 *   - refuses local names and addresses that aren't public,
 *   - looks every other name up itself and refuses it if ANY answer isn't public,
 *   - connects to the address it checked, never to a second lookup.
 * A redirect, a frame, a websocket or a popup is a new request to the same proxy.
 * https stays end to end: the proxy opens a tunnel and doesn't read it.
 *
 * Refusing is closing the connection. An answer would become the page.
 *
 * Other programs on this computer could use the proxy while it runs. It takes no
 * password: they gain nothing they can't reach directly, and a page that calls the
 * port itself is refused.
 *
 * Not covered: a router's settings page on its public address. A computer whose DNS
 * answers with placeholder addresses can't capture here.
 */

const dns = require("dns");
const http = require("http");
const net = require("net");
const { internalUrlReason, ipIsInternal } = require("./url-guard");

const bare = (hostname) => hostname.replace(/^\[|\]$/g, "").replace(/\.$/, "");

/** The checked addresses of `host`; throws if there is none, or if one isn't public. */
async function publicAddresses(host) {
  const family = net.isIP(host);
  const found = family ? [{ address: host, family }] : await dns.promises.lookup(host, { all: true });
  if (!found.length) throw new Error(`${host} has no address`);
  const bad = found.find((a) => ipIsInternal(a.address));
  if (bad) throw new Error(`${host} resolves to non-public address ${bad.address}`);
  return found;
}

/** A socket to one of the addresses checked for `u`; nothing is looked up again. */
async function dial(u, defaultPort) {
  const host = bare(u.hostname);
  const found = await publicAddresses(host);
  return net.connect({
    host,
    port: Number(u.port) || defaultPort,
    autoSelectFamily: true,
    autoSelectFamilyAttemptTimeout: 1000,
    lookup: (_host, o, cb) => (o && o.all ? cb(null, found) : cb(null, found[0].address, found[0].family)),
  });
}

/**
 * Start the proxy on 127.0.0.1. Resolves to { address, port, close() }.
 * `refused(target, why, host)` hears of every refusal; host is "" if there is none.
 */
async function startCaptureProxy({ refused = () => {} } = {}) {
  const open = new Set();
  const track = (s) => {
    open.add(s);
    s.on("close", () => open.delete(s));
    s.on("error", () => s.destroy());
    return s;
  };
  const refuse = (socket, target, why) => {
    socket.destroy();
    let host = "";
    try { host = new URL(/^[a-z]+:\/\//i.test(target) ? target : `https://${target}/`).hostname; } catch { /* none */ }
    refused(String(target).slice(0, 200), why, host);
  };

  // http:// pages: the browser sends the whole address.
  const server = http.createServer(async (req, res) => {
    const reason = internalUrlReason(req.url);
    if (reason) return refuse(req.socket, req.url, reason);
    const u = new URL(req.url);
    if (u.protocol !== "http:") return refuse(req.socket, req.url, `scheme ${u.protocol} needs a tunnel`);
    let up;
    try { up = track(await dial(u, 80)); } catch (e) { return refuse(req.socket, req.url, e.message); }
    if (req.socket.destroyed) return up.destroy();
    const drop = () => { up.destroy(); req.socket.destroy(); };
    try {
      const headers = { ...req.headers, host: u.host };
      delete headers["proxy-connection"];
      delete headers["proxy-authorization"];
      // No `agent` here, not even false: with one, Node ignores createConnection
      // and opens its own connection, to localhost.
      const out = http.request({ method: req.method, path: u.pathname + u.search, headers, createConnection: () => up });
      out.on("error", drop);
      out.on("response", (r) => {
        r.on("error", drop);
        r.on("aborted", drop);
        try { res.writeHead(r.statusCode, r.statusMessage, r.rawHeaders); } catch { return drop(); }  // a malformed answer
        r.pipe(res);
      });
      res.on("error", drop);
      res.on("close", () => up.destroy());
      req.pipe(out);
    } catch { drop(); }
  });

  // https:// and websockets: the browser asks for a tunnel to host:port.
  server.on("connect", async (req, client, head) => {
    const target = String(req.url);
    if (!/^[^/?#@\\\s]+:\d+$/.test(target)) return refuse(client, target, "not host:port");
    const reason = internalUrlReason(`https://${target}/`);
    if (reason) return refuse(client, target, reason);
    let up;
    try { up = track(await dial(new URL(`https://${target}/`), 443)); } catch (e) { return refuse(client, target, e.message); }
    if (client.destroyed) return up.destroy();
    up.on("connect", () => {
      client.write("HTTP/1.1 200 Connection Established\r\n\r\n");
      if (head.length) up.write(head);
      up.pipe(client);
      client.pipe(up);
    });
    up.on("close", () => client.destroy());
    client.on("close", () => up.destroy());
  });

  server.on("connection", track);
  server.on("clientError", (_e, socket) => socket.destroy());
  await new Promise((ok, fail) => { server.once("error", fail); server.listen(0, "127.0.0.1", ok); });
  server.on("error", () => {});
  server.unref();  // it never keeps a finished capture-deep running
  const { address, port } = server.address();
  return { address, port, close() { server.close(); for (const s of open) s.destroy(); } };
}

/** Playwright launch options that send a Chromium's every request to the proxy on `port`. */
function chromiumOptions(port) {
  return {
    // "<-loopback>": without it Chromium goes to localhost directly.
    proxy: { server: `http://127.0.0.1:${port}`, bypass: "<-loopback>" },
    args: ["--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--webrtc-ip-handling-policy=disable_non_proxied_udp"],
  };
}

const locked = new Set();

/**
 * Give the Electron session named `partition` the proxy on `port`, and ask the
 * session where it would send a request, for this computer's own names too. False
 * unless every answer is our proxy: then nothing may be opened in it.
 *
 * A session of its own also starts without the limits Obsidian puts on its own, and
 * Electron then grants everything a page asks for, opening other programs included.
 * So it is refused here. Called through electron.remote, a handler's return value is
 * lost and counts as "no"; an event can't be stopped in time, so a download is
 * cancelled instead.
 */
async function guardSession(electronSession, partition, port) {
  if (!electronSession || typeof electronSession.fromPartition !== "function") return false;
  const ses = electronSession.fromPartition(partition, { cache: false });
  ses.setPermissionRequestHandler((_wc, _permission, answer) => answer(false));
  ses.setPermissionCheckHandler(() => false);
  ses.setDevicePermissionHandler(() => false);
  if (!locked.has(partition)) {
    ses.on("will-download", (_event, item) => item.cancel());
    locked.add(partition);
  }
  await ses.setProxy({ mode: "fixed_servers", proxyRules: `127.0.0.1:${port}`, proxyBypassRules: "<-loopback>" });
  for (const url of ["http://example.com/", "https://example.com/", "http://localhost/", "http://127.0.0.1/", "ws://[::1]/"]) {
    if ((await ses.resolveProxy(url)).trim() !== `PROXY 127.0.0.1:${port}`) return false;
  }
  return true;
}

module.exports = { startCaptureProxy, chromiumOptions, guardSession };

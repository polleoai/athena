"""The capture proxy (scripts/lib/capture-proxy.js) in front of a real Chromium.

The plugin's capture window and capture-deep's Chromium send every request to it.
Here Playwright's Chromium (sandbox on, headless) starts with the options capture-deep
uses (chromiumOptions). The
proxy runs in Node with Athena's own code; only its view of the internet is set by the
test: `public.example` is a public address that leads to a local test site.

  * without the proxy, the page a public address leads to really does read a server
    on 127.0.0.1 (redirect, frame, image, script fetch, websocket): the gap is real;
  * with it, that server is never asked, and the public page still loads.

No Chromium is a failure, not a skip.
"""
from __future__ import annotations

import http.server
import json
import shutil
import subprocess
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
PUBLIC_IP = "93.184.215.14"

PROXY_JS = r"""
const dns = require("node:dns"), net = require("node:net"), path = require("node:path");
const siteIp = process.argv[1];
const real = net.connect.bind(net);
dns.promises.lookup = async (h) => {
  if (h === "public.example") return [{ address: siteIp, family: 4 }];
  if (h === "rebind.example") return [{ address: "127.0.0.1", family: 4 }];
  throw Object.assign(new Error("ENOTFOUND"), { code: "ENOTFOUND" });
};
net.connect = (o, ...r) => {
  const go = (a) => real({ host: a === siteIp ? "127.0.0.1" : a, port: o.port }, ...r);
  if (net.isIP(o.host)) return go(o.host);
  let s; o.lookup(o.host, { all: true }, (e, l) => { s = go(l[0].address); }); return s;
};
const c = require(path.resolve("scripts/lib/capture-proxy"));
c.startCaptureProxy().then((p) => console.log(JSON.stringify(c.chromiumOptions(p.port))));
process.stdin.on("end", () => process.exit()).resume();
"""


class Server(http.server.ThreadingHTTPServer):
    """A site that notes what it is asked. `pages` maps a path to (status, headers, body)."""
    daemon_threads = True

    def __init__(self, pages):
        self.hits, outer = [], self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits.append(self.path)
                status, headers, body = pages.get(self.path, (200, {}, "<h1>LOCAL DEVICE</h1>"))
                self.send_response(status)
                for k, v in {"content-type": "text/html", "access-control-allow-origin": "*", **headers}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *a):
                pass

        super().__init__(("127.0.0.1", 0), Handler)
        self.port = self.server_address[1]
        threading.Thread(target=self.serve_forever, daemon=True).start()


class CaptureProxy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)

    def setUp(self):
        self.device = Server({})
        d = f"http://127.0.0.1:{self.device.port}"
        self.site = Server({
            "/plain": (200, {}, "<h1>PUBLIC PAGE</h1>"),
            "/redirect": (302, {"location": f"{d}/redirected"}, ""),
            "/script": (200, {}, f"""<h1>PUBLIC PAGE</h1><iframe src="{d}/frame"></iframe><img src="{d}/image">
              <script>fetch("{d}/fetched").catch(() => 0); new WebSocket("ws://127.0.0.1:{self.device.port}/socket");
              window.open("{d}/popup"); fetch("http://localhost:{self.device.port}/by-name").catch(() => 0);</script>"""),
            "/refresh": (200, {}, f'<meta http-equiv="refresh" content="0;url={d}/refreshed">'),
        })
        for s in (self.device, self.site):
            self.addCleanup(s.server_close)
            self.addCleanup(s.shutdown)

    def proxy(self):
        p = subprocess.Popen([NODE, "-e", PROXY_JS, PUBLIC_IP], cwd=ROOT, text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(p.wait, 10)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.stdin.close)
        line = p.stdout.readline().strip()
        self.assertTrue(line, "the capture proxy didn't start")
        return json.loads(line)

    def launch(self, options=None):
        options = options or {"args": ["--host-resolver-rules=MAP public.example 127.0.0.1"]}
        browser = self.pw.chromium.launch(headless=True, chromium_sandbox=True, **options)
        self.addCleanup(browser.close)
        return browser

    def visit(self, paths, options=None, until=lambda: False):
        browser, seen = self.launch(options), {}
        for path in paths:
            page = browser.new_page()
            try:
                page.goto(f"http://public.example:{self.site.port}{path}", timeout=8000)
                for _ in range(20):  # scripts, frames and a refresh need a moment
                    if until():
                        break
                    page.wait_for_timeout(100)
                seen[path] = page.content()
            except Exception as e:  # a refused navigation
                seen[path] = f"ERROR {type(e).__name__}"
        return seen

    FROM_THE_PAGE = {"/redirected", "/frame", "/image", "/fetched", "/socket", "/popup", "/by-name", "/refreshed"}

    def test_without_the_proxy_a_public_page_reaches_the_local_network(self):
        seen = self.visit(["/redirect", "/refresh", "/script"], until=lambda: self.FROM_THE_PAGE <= set(self.device.hits))
        self.assertIn("LOCAL DEVICE", seen["/redirect"])
        self.assertEqual(self.FROM_THE_PAGE - set(self.device.hits), set(), "the ways this test tries really work")

    def test_a_guard_inside_the_browser_misses_the_redirect(self):
        """Why the proxy: Playwright never shows page.route where a redirect leads."""
        page, asked = self.launch().new_page(), []
        page.route("**/*", lambda route: (asked.append(route.request.url), route.continue_()))
        page.goto(f"http://public.example:{self.site.port}/redirect", timeout=8000)
        self.assertIn("/redirected", self.device.hits)
        self.assertNotIn("/redirected", " ".join(asked))

    def test_with_the_proxy_it_does_not_and_the_page_still_loads(self):
        seen = self.visit(["/plain", "/redirect", "/script", "/refresh"], self.proxy())
        self.assertIn("PUBLIC PAGE", seen["/plain"])
        self.assertIn("PUBLIC PAGE", seen["/script"])
        self.assertTrue({"/plain", "/redirect", "/script", "/refresh"} <= set(self.site.hits), self.site.hits)
        self.assertNotIn("LOCAL DEVICE", "".join(seen.values()))
        self.assertEqual(self.device.hits, [])

    def test_a_name_that_resolves_to_this_computer_is_refused(self):
        page = self.launch(self.proxy()).new_page()
        for url in (f"http://rebind.example:{self.device.port}/", f"https://rebind.example:{self.device.port}/",
                    f"http://localhost:{self.device.port}/", f"http://127.0.0.1:{self.device.port}/"):
            with self.assertRaises(Exception, msg=url):
                page.goto(url, timeout=8000)
        self.assertEqual(self.device.hits, [])


if __name__ == "__main__":
    unittest.main()

"""Disposable real-host smoke harness (NOT shipped in the plugin artifact).

Runs, in ONE isolated process started under ``env -i`` with a synthetic HERMES_HOME outside ~/.hermes:
  * the REAL Hermes host app ``hermes_cli.web_server.app`` (real plugin discovery, ``plugins.enabled`` gate,
    ``/api/plugins/ruby-controls/*`` mount and ``_require_token`` guard) on 127.0.0.1:<api_port>, lifespan off
    (no cron ticker / gateway / self-test loops are started);
  * a stdlib page server on 127.0.0.1:<page_port> that serves the harness page, the plugin's desktop/plugin.js,
    an esbuild ESM build of the host Desktop's own React, the host's built stylesheet (read only), and forwards
    ``/api/plugins/ruby-controls/*`` to the host app attaching the session credential -- the role Desktop's main
    process plays for ``ctx.rest``. The page never sees the credential.
Usage: serve.py <api_port> <page_port> <plugin_dir> <vendor_dir> <css_file>
"""
import http.server
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

API_PORT, PAGE_PORT = int(sys.argv[1]), int(sys.argv[2])
PLUGIN_DIR, VENDOR_DIR, CSS = Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5])
HARNESS = Path(__file__).resolve().parent
home = Path(os.environ["HERMES_HOME"]).resolve()
assert not str(home).startswith(str((Path.home() / ".hermes").resolve())), "synthetic home only"

import uvicorn  # noqa: E402
import hermes_cli.web_server as ws  # noqa: E402

TOKEN, HEADER = ws._SESSION_TOKEN, ws._SESSION_HEADER_NAME
FILES = {"/": (HARNESS / "index.html", "text/html"), "/sdk.mjs": (HARNESS / "sdk.mjs", "text/javascript"),
         "/plugin.js": (PLUGIN_DIR / "desktop" / "plugin.js", "text/javascript"),
         "/host.css": (CSS, "text/css")}
for name in ("react.mjs", "jsx-runtime.mjs", "react-dom-client.mjs", "theme-presets.mjs"):
    FILES["/vendor/" + name] = (VENDOR_DIR / name, "text/javascript")
for p in VENDOR_DIR.glob("chunk-*.js"):
    FILES["/vendor/" + p.name] = (p, "text/javascript")
LOG = []


class Page(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, body, ctype):
        self.send_response(status)
        self.send_header("content-type", ctype)
        self.send_header("cache-control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _proxy(self, method):
        n = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(n) if n else None
        req = urllib.request.Request(f"http://127.0.0.1:{API_PORT}{self.path}", data=body, method=method,
                                     headers={"content-type": "application/json", HEADER: TOKEN})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                status, data = r.status, r.read()
        except urllib.error.HTTPError as exc:
            status, data = exc.code, exc.read()
        LOG.append({"method": method, "path": self.path.split("?")[0], "status": status})
        self._send(status, data, "application/json")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path.startswith("/api/plugins/ruby-controls/"):
            return self._proxy("GET")
        if path == "/__harness/log":
            return self._send(200, json.dumps(LOG).encode(), "application/json")
        f = FILES.get(path)
        if not f:
            return self._send(404, b"not found", "text/plain")
        return self._send(200, f[0].read_bytes(), f[1])

    def do_POST(self):
        if self.path.startswith("/api/plugins/ruby-controls/"):
            return self._proxy("POST")
        return self._send(404, b"not found", "text/plain")


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", PAGE_PORT), Page)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"HARNESS_READY api={API_PORT} page={PAGE_PORT} home={home.name}", flush=True)
    uvicorn.run(ws.app, host="127.0.0.1", port=API_PORT, lifespan="off", log_level="warning")


if __name__ == "__main__":
    main()

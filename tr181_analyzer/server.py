#!/usr/bin/env python3
"""
HTTP server that receives TR-181 stat reports and analyzes them with rules.json.
Standard library only (no pip installs needed).

  POST /report          body = JSON {"device_id": "gw-01", "stats": {"Device.X.Y": value, ...}}
                        (header X-Device-Id also accepted; "stats" may be omitted if body is flat)
  GET  /summary/<id>    latest analysis for a device (add ?format=text for plain text)
  GET  /devices         list devices and their latest overall status
  POST /reload          re-read rules.json without restarting

Run:  python3 server.py --port 8080 --rules rules.json
"""
import argparse
import json
import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import analyzer

STATE = {"rules": None, "rules_path": None, "latest": {}, "data_dir": "data"}
SAFE_ID = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
MAX_BODY = 5 * 1024 * 1024


def flatten(obj, prefix=""):
    """Accept nested JSON too and flatten it to dotted TR-181 paths."""
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else k))
    else:
        out[prefix] = obj
    return out


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else (
            body.encode() if isinstance(body, str) else json.dumps(body, indent=2).encode())
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0))
        if n > MAX_BODY:
            raise ValueError("body too large")
        return self.rfile.read(n)

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            if path == "/reload":
                STATE["rules"] = analyzer.load_rules(STATE["rules_path"])
                return self._send(200, {"status": "rules reloaded"})
            if path != "/report":
                return self._send(404, {"error": "not found"})

            payload = json.loads(self._body() or b"{}")
            dev = self.headers.get("X-Device-Id") or payload.pop("device_id", None)
            if not dev or not SAFE_ID.match(str(dev)):
                return self._send(400, {"error": "missing or invalid device_id"})
            stats = payload.get("stats", payload)
            report = flatten(stats)

            result = analyzer.analyze(report, STATE["rules"])
            result["device_id"] = dev
            result["received_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            STATE["latest"][dev] = result

            os.makedirs(STATE["data_dir"], exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S")
            with open(os.path.join(STATE["data_dir"], f"{dev}_{stamp}.json"), "w") as f:
                json.dump({"device_id": dev, "stats": report, "analysis": result}, f, indent=2)

            self._send(200, result)
        except (ValueError, json.JSONDecodeError) as e:
            self._send(400, {"error": str(e)})
        except Exception as e:  # keep server alive on bad rules/data
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/devices":
            return self._send(200, {d: {"overall": r["overall"], "received_at": r["received_at"]}
                                    for d, r in STATE["latest"].items()})
        m = re.fullmatch(r"/summary/([A-Za-z0-9_.\-]+)", u.path)
        if m:
            r = STATE["latest"].get(m.group(1))
            if not r:
                return self._send(404, {"error": "no report for device"})
            if parse_qs(u.query).get("format") == ["text"]:
                return self._send(200, r["summary"] + "\n", "text/plain")
            return self._send(200, r)
        self._send(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--rules", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "rules.json"))
    ap.add_argument("--data-dir", default="data")
    a = ap.parse_args()
    STATE.update(rules_path=a.rules, rules=analyzer.load_rules(a.rules), data_dir=a.data_dir)
    print(f"Listening on 0.0.0.0:{a.port}  rules={a.rules}")
    ThreadingHTTPServer(("0.0.0.0", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()

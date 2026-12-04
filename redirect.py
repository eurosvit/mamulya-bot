# Legacy mamulya-bot.onrender.com -> new host (Render free plan, remove after New Year 2027).
# GET/HEAD: 302 (browsers: /track, /confirm, /b/, /px, /eb, /es). POST: forwarded as-is (LiqPay server_url callback).
import os, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NEW = os.environ.get("NEW_BASE", "https://mamulya-bot.memoram.com.ua").rstrip("/")


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(302); self.send_header("Location", NEW + self.path); self.end_headers()

    do_HEAD = do_GET

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        req = urllib.request.Request(NEW + self.path, body, method="POST",
                                     headers={"Content-Type": self.headers.get("Content-Type", "application/octet-stream")})
        try:
            with urllib.request.urlopen(req, timeout=60) as r: code, out = r.status, r.read()
        except urllib.error.HTTPError as e: code, out = e.code, e.read()
        except Exception: code, out = 502, b""
        self.send_response(code); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 10000))), H).serve_forever()

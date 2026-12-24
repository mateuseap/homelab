"""Keeps Google from asking for the account twice.

ArgoCD, Grafana and 9Router sign in with Google themselves, right after the gate did. Google does not
connect the two, so it shows the account list again. This answers for the page that starts the second
sign-in: it asks the app for its Google link and adds the address to it, and Google goes straight back.
It runs behind the gate, so a stranger never sees the address.
"""
import http.client
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

# The only pages it answers for: host -> app, path.
STARTS = {
    "argo.lab.mateuseap.com": ("argocd-server.argocd:80", "/auth/login"),
    "grafana.lab.mateuseap.com": ("monitoring-grafana.monitoring:80", "/login/google"),
    "9router.lab.mateuseap.com": ("router.9router:80", "/api/auth/oidc/start"),
}
GOOGLE = "https://accounts.google.com/"
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "upgrade", "te", "trailer"}


def hinted(location, email):
    return f"{location}&login_hint={quote(email, safe='')}" if location.startswith(GOOGLE) else location


class Handler(BaseHTTPRequestHandler):
    email = ""
    timeout = 15

    def do_GET(self):
        if self.path == "/healthz":
            return self.reply(200, [], b"ok")
        app, path = STARTS.get(self.headers.get("Host", ""), (None, None))
        if self.path.partition("?")[0] != path:
            return self.reply(404, [], b"")
        conn = http.client.HTTPConnection(app, timeout=10)
        try:
            conn.request("GET", self.path, headers={k: v for k, v in self.headers.items() if k.lower() not in HOP | {"accept-encoding"}})
            res = conn.getresponse()
            body = res.read()
        except (OSError, http.client.HTTPException) as e:
            print("no answer from", app, type(e).__name__, file=sys.stderr, flush=True)
            return self.reply(502, [], b"The app did not answer. Try again.")
        finally:
            conn.close()
        self.reply(res.status, [(k, hinted(v, self.email) if k.lower() == "location" else v)
                                for k, v in res.getheaders() if k.lower() not in HOP], body)

    def reply(self, status, headers, body):
        self.send_response_only(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):  # the links carry one-time codes
        pass


if __name__ == "__main__":
    with open("/etc/sso/emails") as f:
        Handler.email = f.readline().strip()
    ThreadingHTTPServer(("", 8080), Handler).serve_forever()

#!/usr/bin/env python3
"""Local Asterisk control and live call-stage dashboard."""

import json
import os
import secrets
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, build_opener


EVENT_PATH = Path(os.environ.get("FYP_EVENT_PATH", "/var/log/asterisk/fyp_events.jsonl"))
PAGE_PATH = Path(__file__).with_name("dashboard.html")
PORT = int(os.environ.get("FYP_DASHBOARD_PORT", "8765"))
REMOTE_CONFIG = Path("/etc/asterisk/fyp_remote.conf")
PGPORT = os.environ.get("PGPORT", "5432")
PGDATABASE = os.environ.get("PGDATABASE", "kaavish_demo")
SESSIONS = set()


def command(*args, timeout=5):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        return error


def service_state(name):
    result = command("systemctl", "is-active", name)
    return result.stdout.strip() if isinstance(result, subprocess.CompletedProcess) else "unknown"


def ollama_state():
    if REMOTE_CONFIG.is_file():
        for line in REMOTE_CONFIG.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            if separator and key == "FYP_OLLAMA_URL":
                try:
                    with build_opener(ProxyHandler({})).open(value.strip().rstrip("/") + "/api/version", timeout=2):
                        return "active"
                except OSError:
                    return "inactive"
    return service_state("ollama")


def call_state():
    result = command("asterisk", "-rx", "core show channels concise")
    if not isinstance(result, subprocess.CompletedProcess) or result.returncode:
        return []
    calls = []
    for line in result.stdout.splitlines():
        fields = line.split("!")
        if len(fields) >= 6 and fields[0].startswith("PJSIP/"):
            calls.append({
                "channel": fields[0],
                "extension": fields[2],
                "state": fields[4],
                "activity": fields[5],
            })
    return calls


def database_query(query):
    result = command(
        "runuser", "-u", "postgres", "--", "psql", "-X", "-q", "-A", "-t",
        "-p", PGPORT, "-d", PGDATABASE, "-c", query,
        timeout=10,
    )
    if not isinstance(result, subprocess.CompletedProcess) or result.returncode:
        message = result.stderr.strip() if isinstance(result, subprocess.CompletedProcess) else str(result)
        raise RuntimeError(message or "Database query failed")
    return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]


def list_calls():
    return database_query(
        "SELECT row_to_json(t) FROM ("
        "SELECT id, logged_at, call_id, transcript, intent, score, programme, reply, "
        "whisper_model, reply_source, faq_id, faq_distance "
        "FROM test_calls ORDER BY logged_at DESC, id DESC) t"
    )


def delete_call(call_id):
    if not call_id.isdigit():
        raise ValueError("Invalid call record")
    result = command(
        "runuser", "-u", "postgres", "--", "psql", "-X", "-q", "-t",
        "-p", PGPORT, "-d", PGDATABASE, "-c",
        f"DELETE FROM test_calls WHERE id = {int(call_id)}",
        timeout=10,
    )
    if not isinstance(result, subprocess.CompletedProcess) or result.returncode:
        message = result.stderr.strip() if isinstance(result, subprocess.CompletedProcess) else str(result)
        raise RuntimeError(message or "Delete failed")


def events_after(offset):
    if not EVENT_PATH.is_file():
        return offset, []
    with EVENT_PATH.open("rb") as log:
        size = log.seek(0, 2)
        if offset <= 0 and size > 256_000:
            start = size - 256_000
            log.seek(start)
            log.readline()
        else:
            log.seek(offset if offset <= size else 0)
        start = log.tell()
        data = log.read(256_000)
    end = data.rfind(b"\n")
    if end < 0:
        return start, []
    complete = data[:end + 1]
    events = []
    for line in complete.splitlines():
        try:
            events.append(json.loads(line))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return start + len(complete), events


class Handler(BaseHTTPRequestHandler):
    def session_token(self):
        cookie = self.headers.get("Cookie", "")
        for part in cookie.split(";"):
            name, separator, value = part.strip().partition("=")
            if separator and name == "fyp_session" and value in SESSIONS:
                return value
        return None

    def authenticated(self):
        return self.session_token() is not None

    def send_bytes(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, value):
        self.send_bytes(status, "application/json; charset=utf-8", json.dumps(value, ensure_ascii=False).encode())

    def require_auth(self):
        if not self.authenticated():
            self.send_json(401, {"error": "Login required"})
            return False
        return True

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/":
            self.send_bytes(200, "text/html; charset=utf-8", PAGE_PATH.read_bytes())
        elif url.path == "/api/session":
            self.send_json(200, {"authenticated": self.authenticated()})
        elif url.path == "/api/calls":
            if not self.require_auth():
                return
            try:
                self.send_json(200, {"calls": list_calls()})
            except RuntimeError as error:
                self.send_json(500, {"error": str(error)})
        elif url.path == "/api/status":
            if not self.require_auth():
                return
            self.send_json(200, {
                "asterisk": service_state("asterisk"),
                "ollama": ollama_state(),
                "postgresql": service_state("postgresql"),
                "calls": call_state(),
            })
        elif url.path == "/api/events":
            if not self.require_auth():
                return
            try:
                offset = max(0, int(parse_qs(url.query).get("offset", ["0"])[0]))
            except ValueError:
                self.send_json(400, {"error": "Invalid event offset"})
                return
            next_offset, events = events_after(offset)
            self.send_json(200, {"offset": next_offset, "events": events})
        elif url.path == "/favicon.ico":
            self.send_bytes(204, "text/plain", b"")
        else:
            self.send_json(404, {"error": "Not found"})

    def do_POST(self):
        if self.path == "/api/login":
            length = int(self.headers.get("Content-Length", "0"))
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                self.send_json(400, {"error": "Invalid login request"})
                return
            if body.get("username") != "admin" or body.get("password") != "admin":
                self.send_json(401, {"error": "Incorrect username or password"})
                return
            token = secrets.token_urlsafe(32)
            SESSIONS.add(token)
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Set-Cookie", f"fyp_session={token}; HttpOnly; SameSite=Strict; Path=/")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
            return
        if self.path == "/api/logout":
            token = self.session_token()
            if token:
                SESSIONS.discard(token)
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Set-Cookie", "fyp_session=; Max-Age=0; HttpOnly; SameSite=Strict; Path=/")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
            return
        if self.path.startswith("/api/calls/") and self.path.endswith("/delete"):
            if not self.require_auth():
                return
            call_id = self.path[len("/api/calls/"):-len("/delete")].strip("/")
            try:
                delete_call(call_id)
                self.send_json(200, {"deleted": call_id})
            except (RuntimeError, ValueError) as error:
                self.send_json(400, {"error": str(error)})
            return
        if self.path != "/api/start-asterisk" or self.headers.get("X-FYP-Dashboard") != "1":
            self.send_json(403, {"error": "Action not allowed"})
            return
        if not self.require_auth():
            return
        origin = self.headers.get("Origin")
        if origin and origin not in {f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}"}:
            self.send_json(403, {"error": "Invalid origin"})
            return
        result = command("systemctl", "start", "asterisk", timeout=15)
        if not isinstance(result, subprocess.CompletedProcess):
            self.send_json(500, {"error": str(result)})
        elif result.returncode:
            self.send_json(500, {"error": result.stderr.strip() or result.stdout.strip()})
        else:
            self.send_json(200, {"asterisk": service_state("asterisk")})


def main():
    if os.geteuid() != 0:
        raise SystemExit("Start the dashboard as root in WSL so it can start Asterisk.")
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    print(f"Dashboard: http://localhost:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()

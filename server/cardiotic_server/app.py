"""HTTP API and web app host (standard library). Put TLS in front (the hospital's reverse proxy, or set
CARDIOTIC_COOKIE_SECURE=1 behind one): the server speaks plain HTTP on the address it is given.

Sign-in sets an HttpOnly, SameSite=Strict cookie; API clients may send `Authorization: Bearer <token>`.
State-changing requests that authenticate by cookie must carry `X-Requested-With: cardiotic`
(a header a cross-site page cannot add), so another site cannot drive a signed-in browser.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import mimetypes
import os
import re
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from cardiotic_engine.api import Engine, InputError

from . import auth, export, feeds, hl7in, live, notify, security
from .db import Database
from .store import Conflict, Forbidden, NotFound, Store

log = logging.getLogger("cardiotic_server")
MAX_JSON = 1 << 20
MAX_UPLOAD = int(os.environ.get("CARDIOTIC_MAX_UPLOAD", str(256 * 1024 * 1024)))
COOKIE = "cardiotic_session"
SOCKET_TIMEOUT = float(os.environ.get("CARDIOTIC_SOCKET_TIMEOUT", "60"))  # a stalled or idle connection is closed after this many seconds
MAX_CONNECTIONS = int(os.environ.get("CARDIOTIC_MAX_CONNECTIONS", "128"))  # more at once get "503 busy" instead of another thread
SECURE = os.environ.get("CARDIOTIC_COOKIE_SECURE") == "1"
CSP = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"


def _csp_for_page(html: bytes) -> str:
    """The page's own inline scripts (the theme set-up that runs before first paint) are allowed by hash; nothing else inline."""
    hashes = []
    for m in re.finditer(rb"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, flags=re.S):
        hashes.append("'sha256-" + base64.b64encode(hashlib.sha256(m.group(1)).digest()).decode() + "'")
    return CSP + ("; script-src 'self' " + " ".join(hashes) if hashes else "")


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """One thread per connection, but never more than MAX_CONNECTIONS at once: beyond that a connection gets an immediate
    503 and is closed, so a flood of connections cannot exhaust threads or memory."""

    def __init__(self, *a, max_connections: int | None = None, **k):
        import threading as _t
        super().__init__(*a, **k)
        self._slots = _t.BoundedSemaphore(max_connections or MAX_CONNECTIONS)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            try:
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Type: application/json\r\nContent-Length: 34\r\nConnection: close\r\nRetry-After: 5\r\n\r\n"
                                b'{"error": "server busy, try again"}')
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class HttpError(Exception):
    def __init__(self, code: int, message: str):
        self.code, self.message = code, message


def _role(user, *roles):
    if user["role"] not in roles:
        raise Forbidden(f"this needs the role: {' or '.join(roles)}")


def make_app(db_path: str | Path, static_dir: str | Path | None = None, engine: Engine | None = None, host: str = "127.0.0.1", port: int = 8720,
             start_worker: bool = True):
    db = Database(db_path)
    store = Store(db, engine or Engine())
    worker = export.Worker(store)
    folders, dicom = feeds.FolderFeeds(store), feeds.DicomFeed(store)
    store.folders, store.dicom = folders, dicom
    store.hl7in = hl7in.Listener(store)
    store.live = live.LiveHub(store)
    store.mailer = notify.Mailer(store)
    from . import siteconfigs
    siteconfigs.restore_on_start(store)
    if store.site().get("afMode", "balanced") in store.engine.af_modes():
        store.engine.set_af_mode(store.site().get("afMode", "balanced"))
    limiter, views = security.LoginLimiter(), security.ViewLog(db)
    static = Path(static_dir).resolve() if static_dir else None

    class Handler(BaseHTTPRequestHandler):
        server_version = "cardiotic-server"
        protocol_version = "HTTP/1.1"
        timeout = SOCKET_TIMEOUT  # slow-loris protection: reads and idle keep-alive connections time out

        # ------------------------------------------------------------ plumbing
        def log_message(self, fmt, *args):  # request lines only: no bodies, no patient data
            # the browser's address as the trusted reverse proxy reports it (else the proxy's own, e.g. Docker's gateway)
            fwd = self.headers.get("X-Forwarded-For") if getattr(self, "headers", None) else None
            log.info("%s %s", security.client_ip(self.client_address[0], fwd), fmt % args)

        def _headers(self, code, ctype, length, extra=(), csp=CSP):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", csp)
            self.send_header("X-Frame-Options", "DENY")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()

        def _json(self, code, payload, extra=()):
            body = json.dumps(payload, default=float).encode()
            self._headers(code, "application/json", len(body), [("Cache-Control", "no-store"), *extra])
            self.wfile.write(body)

        def _bytes(self, code, data, ctype, extra=()):
            self._headers(code, ctype, len(data), [("Cache-Control", "no-store"), *extra])
            self.wfile.write(data)

        def _body(self, limit) -> bytes:
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise HttpError(400, "bad Content-Length") from None
            if n < 0:
                raise HttpError(400, "bad Content-Length")
            if n > limit:
                raise HttpError(413, f"body larger than {limit} bytes")
            self._read = True
            return self.rfile.read(n)

        def _json_body(self) -> dict:
            raw = self._body(MAX_JSON)
            try:
                v = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                raise HttpError(400, "body must be JSON") from None
            if not isinstance(v, dict):
                raise HttpError(400, "body must be a JSON object")
            return v

        def _token(self):
            h = self.headers.get("Authorization", "")
            if h.startswith("Bearer "):
                return h[7:].strip(), "bearer"
            c = SimpleCookie(self.headers.get("Cookie", ""))
            return (c[COOKIE].value, "cookie") if COOKIE in c else (None, None)

        def _user(self, mutating: bool):
            token, how = self._token()
            user = auth.session_user(db, token)
            if mutating and how == "cookie" and self.headers.get("X-Requested-With") != "cardiotic":
                raise HttpError(403, "missing X-Requested-With header")
            self._tok = token
            return user

        def _dispatch(self, method):
            self._read = False
            try:
                self._dispatch_inner(method)
            finally:
                try:
                    self._drain()
                except OSError:
                    self.close_connection = True

        def _drain(self):
            """Keep-alive connections: a body nobody read (logout, a refused upload) must not be parsed as the next request."""
            if self._read:
                return
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = -1
            if n > MAX_JSON or n < 0:
                self.close_connection = True
            elif n > 0:
                self.rfile.read(n)

        def _dispatch_inner(self, method):
            u = urlparse(self.path)
            path, q = u.path, {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if path.startswith("/api/"):
                    self._api(method, path[4:], q)
                elif method == "GET" and static:
                    self._static(path)
                else:
                    raise HttpError(404, "not found")
            except HttpError as e:
                self._json(e.code, {"error": e.message})
            except auth.AuthError as e:
                self._json(401, {"error": str(e)})
            except auth.ReauthError as e:
                self._json(403, {"error": str(e), "reauth": True})
            except security.RateLimited as e:
                self._json(429, {"error": str(e)}, [("Retry-After", "900")])
            except Forbidden as e:
                self._json(403, {"error": str(e)})
            except NotFound as e:
                self._json(404, {"error": f"not found: {e}"})
            except Conflict as e:
                self._json(409, {"error": str(e)})
            except (InputError, ValueError) as e:
                self._json(400, {"error": str(e)})
            except (BrokenPipeError, ConnectionResetError):  # the browser went away (page closed or reloaded): nothing to answer
                self.close_connection = True
            except Exception:  # never leak internals or patient data
                log.exception("request failed")
                try:
                    self._json(500, {"error": "internal error; see the server log"})
                except (BrokenPipeError, ConnectionResetError):
                    self.close_connection = True

        def do_GET(self): self._dispatch("GET")
        def do_POST(self): self._dispatch("POST")
        def do_PUT(self): self._dispatch("PUT")
        def do_PATCH(self): self._dispatch("PATCH")
        def do_DELETE(self): self._dispatch("DELETE")

        # ------------------------------------------------------------ static web app
        def _static(self, path):
            root = static
            rel = path.lstrip("/") or "index.html"
            f = (root / rel).resolve()
            if root not in f.parents and f != root or not f.is_file():
                f = root / "index.html"  # single-page app: unknown paths go to the app
                if not f.is_file():
                    raise HttpError(404, "web app not installed")
            data = f.read_bytes()
            immutable = "assets/" in rel
            self._headers(200, mimetypes.guess_type(f.name)[0] or "application/octet-stream", len(data),
                          [("Cache-Control", "public, max-age=31536000, immutable" if immutable else "no-cache")],
                          csp=_csp_for_page(data) if f.suffix == ".html" else CSP)
            self.wfile.write(data)

        # ------------------------------------------------------------ API
        def _api(self, method, path, q):
            m = re.fullmatch
            if method == "GET" and path == "/health":
                oidc = db.get_setting("auth", {}).get("oidc", {})
                return self._json(200, {"status": "ok", "models_verified": True, "site_name": store.site()["siteName"],  # the sign-in page shows these
                                        "sso": oidc.get("display_name") or "single sign-on" if oidc.get("enabled") else None})
            if method == "POST" and path in ("/login", "/login/totp"):
                b = self._json_body()
                ip = self._ip()
                limiter.check(ip)
                try:
                    res = (auth.login(db, str(b.get("username", "")), str(b.get("password", ""))) if path == "/login"
                           else auth.login_totp(db, str(b.get("challenge", "")), str(b.get("code", ""))))
                except auth.AuthError:
                    if limiter.failed(ip):
                        db.audit(ip, "Sign-in blocked for this address", f"more than {limiter.limit} failures in {limiter.window // 60} minutes")
                    raise
                if "token" in res:
                    limiter.succeeded(ip)
                if "token" not in res:
                    return self._json(200, res)
                return self._json(200, res, [("Set-Cookie", self._cookie(res["token"]))])
            if method == "POST" and path == "/live/ingest":  # monitor gateways: a device token, not a user session
                if not store.live.known_token(self.headers.get("X-Device-Token", "")):
                    raise HttpError(401, "unknown device token")  # checked before anything is read from the body
                body = self._body(4 * 1024 * 1024)
                try:
                    payload = json.loads(body or b"{}")
                except json.JSONDecodeError:
                    raise HttpError(400, "body must be JSON") from None
                try:
                    return self._json(200, store.live.ingest(self.headers.get("X-Device-Token", ""), payload))
                except PermissionError as e:
                    raise HttpError(401, str(e)) from None
            if method == "GET" and path == "/auth/oidc/start":
                return self._oidc_start(q)
            if method == "GET" and path == "/auth/oidc/callback":
                return self._oidc_callback(q)
            user = self._user(method != "GET")
            if user.get("scope") == "password" and path not in ("/me", "/me/password", "/logout"):
                raise Forbidden("choose a new password first")
            if user.get("scope") == "enrol" and path not in ("/me", "/me/totp/setup", "/me/totp/enable", "/me/password", "/logout"):
                raise Forbidden("set up two-factor sign-in first (required at this hospital)")
            if method == "POST" and path == "/logout":
                auth.logout(db, self._tok, user)
                return self._json(200, {"ok": True}, [("Set-Cookie", f"{COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")])
            if method == "GET" and path == "/me":
                me = {k: v for k, v in user.items() if k != "session_created"}
                return self._json(200, {"user": {**me, "enrol_2fa": user.get("scope") == "enrol", "change_password": user.get("scope") == "password"}, "site": store.site()})
            if method == "POST" and path == "/me/password":
                b = self._json_body()
                auth.change_own_password(db, user, str(b.get("current", "")), str(b.get("new", "")), self._tok)
                return self._json(200, {"ok": True})
            if method == "POST" and path == "/me/totp/setup":
                return self._json(200, auth.totp_setup(db, user, f"Cardiotic AI ({store.site()['siteName']})"))
            if method == "POST" and path == "/me/totp/enable":
                auth.totp_enable(db, user, str(self._json_body().get("code", "")), self._tok)
                return self._json(200, {"ok": True})
            if path == "/auth-settings":
                _role(user, "admin")
                return self._auth_settings(method, user)
            if method == "GET" and path == "/models":
                return self._json(200, {**store.engine.info(), "af_modes": store.engine.af_modes()})
            if method == "GET" and path == "/catalog":
                return self._json(200, store.catalog([x for x in q.get("include", "").split(",") if x]))
            if method == "GET" and (g := m(r"/ecg/(E\d+)", path)):
                rec = store.recording(g[1], "ecg12")
                views.record(user, "Viewed ECG", g[1])
                return self._json(200, rec)
            if method == "GET" and (g := m(r"/holter/(H\d+)", path)):
                rec = store.recording(g[1], "holter")
                views.record(user, "Viewed Holter recording", g[1])
                return self._json(200, rec)
            if method == "GET" and (g := m(r"/holter/(H\d+)/signal", path)):
                sig = store.holter_signal(g[1])
                if "from" in q or "to" in q:  # long recordings: the app loads only the minutes on screen
                    fs = float(store.recording(g[1], "holter")["fs"])
                    try:
                        a, b = max(0.0, float(q.get("from", 0))), float(q.get("to", 1e9))
                    except ValueError:
                        raise HttpError(400, "from / to must be seconds") from None
                    sig = sig[2 * int(a * fs): 2 * int(b * fs)]
                return self._bytes(200, sig, "application/octet-stream")
            if (g := m(r"/holter/(H\d+)/beats", path)):
                if method == "GET":
                    return self._json(200, store.beat_labels(g[1]))
                if method == "PUT":
                    b = self._json_body()
                    try:
                        return self._json(200, store.relabel_beat(user, g[1], float(b.get("time_s")), b.get("label")))
                    except (TypeError, ValueError) as e:
                        if "label" in str(e) or "beat" in str(e):
                            raise
                        raise ValueError("time_s must be a number of seconds") from None
            if method == "GET" and path == "/reviews":
                return self._json(200, store.reviews())
            if (g := m(r"/reviews/([EH]\d+)", path)):
                if method == "GET":
                    return self._json(200, store.review(g[1]))
                if method == "PUT":
                    b = self._json_body()
                    return self._json(200, store.update_review(user, g[1], {k: v for k, v in b.items() if k not in ("version", "audit")}, b.get("version"), b["audit"][:100] if isinstance(b.get("audit"), str) else None))
            if method == "GET" and (g := m(r"/reviews/([EH]\d+)/history", path)):
                return self._json(200, store.history(g[1]))
            if method == "POST" and (g := m(r"/reviews/([EH]\d+)/sign", path)):
                b = self._json_body()
                if user["role"] != "cardiologist":
                    raise Forbidden("only a cardiologist can sign")
                how = auth.reauthenticate(db, user, str(b.get("password", "")), str(b.get("code", ""))) if store.site().get("signReauth", True) else ""
                return self._json(200, store.sign(user, g[1], b.get("note"), b.get("version"), how))
            if method == "POST" and path == "/upload":
                data = self._body(MAX_UPLOAD)
                if not data:
                    raise HttpError(400, "the request body must be the ECG file")
                h = self.headers
                fs = h.get("X-Fs")
                try:
                    fs = float(fs) if fs else None
                except ValueError:
                    raise HttpError(400, "X-Fs must be a number") from None
                rec = store.add_file(user, data, filename=os.path.basename(h.get("X-Filename", ""))[:200], fs=fs, units=h.get("X-Units"), mrn=h.get("X-Patient-MRN"),
                                     location=h.get("X-Location", "")[:100], ordered_by=h.get("X-Ordered-By", "")[:100])
                return self._json(201, rec)
            if method == "POST" and path == "/patients":
                b = self._json_body()
                return self._json(201, store.create_patient(user, str(b.get("mrn", "")), str(b.get("name", "")), str(b.get("sex", "")), b.get("birth_date")))
            if method == "POST" and (g := m(r"/recordings/([EH]\d+)/patient", path)):
                return self._json(200, store.assign_patient(user, g[1], str(self._json_body().get("mrn", ""))))
            if method == "GET" and path == "/search":
                from . import records
                try:
                    return self._json(200, records.search(store, q.get("q", ""), q.get("kind", ""), q.get("status", ""), int(q.get("limit", 50)), int(q.get("offset", 0))))
                except ValueError:
                    raise HttpError(400, "limit and offset must be numbers") from None
            if method == "GET" and (g := m(r"/patients/(P\d+)/export", path)):
                _role(user, "admin")
                from . import records
                return self._bytes(200, records.export_patient(store, user, g[1]), "application/zip", [("Content-Disposition", f'attachment; filename="patient-{g[1]}.zip"')])
            if method == "DELETE" and (g := m(r"/patients/(P\d+)", path)):
                _role(user, "admin")
                from . import records
                return self._json(200, records.erase_patient(store, user, g[1], str(self._json_body().get("confirm_mrn", ""))))
            if method == "GET" and path == "/retention":
                _role(user, "admin")
                from . import records
                return self._json(200, {"retentionYears": records.retention_years(store), "eligible": records.expired(store)})
            if method == "GET" and path == "/audit":
                _role(user, "admin", "cardiologist")
                rows = db.conn().execute("SELECT at, user, action, target FROM audit ORDER BY id DESC LIMIT ?", (min(int(q.get("limit", 300)), 2000),)).fetchall()
                return self._json(200, [dict(r) for r in rows])
            if method == "GET" and path == "/audit/verify":
                _role(user, "admin")
                return self._json(200, db.verify_audit(q.get("anchor")))
            if method == "GET" and path == "/audit/anchor":
                _role(user, "admin")
                return self._json(200, db.anchor())
            if method == "GET" and path == "/settings":
                return self._json(200, store.site())
            if method == "PUT" and path == "/settings":
                return self._json(200, store.update_site(user, self._json_body()))
            if path == "/his":
                _role(user, "admin")
                if method == "GET":
                    return self._json(200, db.get_setting("his", {"enabled": False}))
                if method == "PUT":
                    b = self._json_body()
                    inb = b.get("inbound", {}) if isinstance(b.get("inbound"), dict) else {}
                    allowed = [str(x).strip() for x in inb.get("allowed_hosts", []) if str(x).strip()]
                    security.parse_networks(allowed)  # a bad entry is refused here, not when the port starts
                    his = {"enabled": bool(b.get("enabled")), "host": str(b.get("host", "")).strip(), "port": int(b.get("port", 2575)), "facility": str(b.get("facility", ""))[:40],
                           "application": str(b.get("application", "HIS"))[:40], "attach_pdf": bool(b.get("attach_pdf", True)), "tls": security.tls_settings(b.get("tls")),
                           "inbound": {"enabled": bool(inb.get("enabled")), "port": int(inb.get("port", 2576)), "allowed_hosts": allowed, "tls": security.tls_settings(inb.get("tls"))}}
                    if not 0 < his["inbound"]["port"] < 65536:
                        raise ValueError("inbound port must be 1-65535")
                    if his["enabled"] and not his["host"]:
                        raise ValueError("host is required to enable the HIS connection")
                    if not 0 < his["port"] < 65536:
                        raise ValueError("port must be 1-65535")
                    db.set_setting("his", his)
                    try:
                        store.hl7in.apply(his["inbound"])
                    except (OSError, ValueError) as e:
                        raise ValueError(f"HL7 listener could not start on port {his['inbound']['port']}: {e}") from None
                    db.audit(user["name"], "Changed HIS connection", f"{his['host']}:{his['port']} enabled={his['enabled']}")
                    return self._json(200, his)
            if path == "/feeds":
                _role(user, "admin", "technician", "cardiologist")
                if method == "GET":
                    return self._json(200, {**db.get_setting("feeds", {"folders": [], "dicom": {"enabled": False, "port": 11112, "ae_title": "CARDIOTIC"}}),
                                            "status": db.get_setting("feed_status", {}), "dicom_running": store.dicom.server is not None})
                if method == "PUT":
                    _role(user, "admin")
                    b = self._json_body()
                    folders_cfg = []
                    for f in b.get("folders", []):
                        name, fpath = str(f.get("name", "")).strip()[:60], str(f.get("path", "")).strip()
                        if not name or not fpath.startswith("/"):
                            raise ValueError("each folder feed needs a name and an absolute path")
                        folders_cfg.append({"name": name, "path": fpath, "location": str(f.get("location", ""))[:100], "enabled": bool(f.get("enabled", True))})
                    d = b.get("dicom", {})
                    allowed = [str(x).strip() for x in d.get("allowed_hosts", []) if str(x).strip()]
                    security.parse_networks(allowed)
                    aets = [str(x).strip().upper()[:16] for x in d.get("allowed_ae_titles", []) if str(x).strip()]
                    dcfg = {"enabled": bool(d.get("enabled")), "port": int(d.get("port", 11112)), "ae_title": str(d.get("ae_title", "CARDIOTIC"))[:16].upper(),
                            "location": str(d.get("location", ""))[:100], "allowed_ae_titles": aets, "allowed_hosts": allowed, "tls": security.tls_settings(d.get("tls"))}
                    if not 0 < dcfg["port"] < 65536:
                        raise ValueError("port must be 1-65535")
                    db.set_setting("feeds", {"folders": folders_cfg, "dicom": dcfg})
                    try:
                        store.dicom.apply(dcfg)
                    except (OSError, ValueError) as e:
                        raise ValueError(f"DICOM receiver could not start on port {dcfg['port']}: {e}") from None
                    db.audit(user["name"], "Changed machine feeds", f"{len(folders_cfg)} folders, DICOM {'on' if dcfg['enabled'] else 'off'}")
                    return self._json(200, {"ok": True})
            if path.startswith("/live"):
                return self._live(method, path, q, user)
            if method == "GET" and path == "/outbox":
                _role(user, "admin", "cardiologist")
                rows = db.conn().execute("SELECT id, ecg_id, kind, status, attempts, last_error, created_at, sent_at FROM outbox ORDER BY id DESC LIMIT 200").fetchall()
                return self._json(200, [dict(r) for r in rows])
            if method == "POST" and (g := m(r"/outbox/(\d+)/retry", path)):
                _role(user, "admin")
                with db.tx() as c:
                    if c.execute("UPDATE outbox SET status='pending', next_try=0 WHERE id=? AND status!='sent'", (int(g[1]),)).rowcount == 0:
                        raise NotFound(g[1])
                    db.audit(user["name"], "Retried HIS delivery", g[1], c)
                return self._json(200, {"ok": True})
            if method == "GET" and (g := m(r"/report/([EH]\d+)\.pdf", path)):
                try:
                    data = export.report_pdf(store, g[1], allow_draft=True)
                except KeyError:
                    raise NotFound(g[1]) from None
                views.record(user, "Viewed report (PDF)", g[1])
                return self._bytes(200, data, "application/pdf", [("Content-Disposition", f'inline; filename="ECG-report-{g[1]}.pdf"')])
            if method == "GET" and (g := m(r"/report/([EH]\d+)\.(hl7|fhir\.json)", path)):
                _role(user, "admin", "cardiologist", "technician")
                try:
                    if g[1].startswith("H"):
                        from . import holter_report
                        rep = holter_report.content(store, g[1])
                        views.record(user, "Exported report (" + ("HL7" if g[2] == "hl7" else "FHIR") + ")", g[1])
                        pdf_b = export.report_pdf(store, g[1])
                        if g[2] == "hl7":
                            his = db.get_setting("his", {})
                            return self._bytes(200, holter_report.hl7(rep, sending_facility=rep["site"][:20], receiving_facility=his.get("facility", ""), receiving_app=his.get("application", "HIS"),
                                                                       pdf_bytes=pdf_b if his.get("attach_pdf", True) else None).encode("latin-1", "replace"), "text/plain; charset=iso-8859-1")
                        return self._json(200, holter_report.fhir(rep, pdf_b))
                    rep = export.report_content(store, g[1])
                except KeyError:
                    raise NotFound(g[1]) from None
                except ValueError as e:
                    raise Conflict(str(e)) from None
                views.record(user, "Exported report (" + ("HL7" if g[2] == "hl7" else "FHIR") + ")", g[1])
                if g[2] == "hl7":
                    his = db.get_setting("his", {})
                    return self._bytes(200, export.hl7_oru(rep, sending_facility=rep["site"][:20], receiving_facility=his.get("facility", ""), receiving_app=his.get("application", "HIS"),
                                                          pdf_bytes=export.report_pdf(store, g[1]) if his.get("attach_pdf", True) else None).encode("latin-1", "replace"), "text/plain; charset=iso-8859-1")
                return self._json(200, export.fhir_bundle(rep, export.report_pdf(store, g[1])))
            if path.startswith("/site-config"):
                return self._site_config(method, path, user)
            if path.startswith("/notifications") or path == "/notify-settings" or path == "/notify-settings/test":
                return self._notifications(method, path, user)
            if path == "/users" or m(r"/users/[a-z0-9._-]+", path):
                _role(user, "admin")
                return self._users(method, path, user)
            raise HttpError(404, "not found")

        def _live(self, method, path, q, user):
            hub = store.live
            m_ = re.fullmatch
            if method == "GET" and path == "/live":
                return self._json(200, hub.board(user))
            if method == "GET" and (g := m_(r"/live/([A-Z0-9-]+)/trace", path)):
                try:
                    return self._json(200, hub.trace(g[1], min(30.0, float(q.get("seconds", 10)))))
                except KeyError:
                    raise NotFound(g[1]) from None
            if method == "POST" and (g := m_(r"/live/([A-Z0-9-]+)/flags/([0-9a-f]+)/ack", path)):
                _role(user, "cardiologist", "technician")
                try:
                    hub.acknowledge(user, g[1], g[2])
                except KeyError:
                    raise NotFound(g[2]) from None
                return self._json(200, {"ok": True})
            _role(user, "admin")
            if method == "GET" and path == "/live/beds":
                return self._json(200, [{k: v for k, v in c.items() if k != "token_sha256"} for c in db.get_setting("live_beds", [])])
            if method == "POST" and path == "/live/beds":
                b = self._json_body()
                token = hub.add_bed(str(b.get("bed", "")), str(b.get("unit", "")), str(b.get("label", "")), str(b.get("mrn", "")), b.get("silent"))
                db.audit(user["name"], "Connected monitor bed", f"{b.get('bed')} ({b.get('unit')})")
                return self._json(201, {"bed": str(b.get("bed")).upper(), "device_token": token, "note": "shown once: enter it in the monitor gateway"})
            if (g := m_(r"/live/beds/([A-Z0-9-]+)", path)):
                if method == "DELETE":
                    hub.remove_bed(g[1])
                    db.audit(user["name"], "Removed monitor bed", g[1])
                    return self._json(200, {"ok": True})
                if method == "PATCH":
                    hub.update_bed(g[1], self._json_body())
                    db.audit(user["name"], "Changed monitor bed", g[1])
                    return self._json(200, {"ok": True})
            if method == "PUT" and path == "/live/settings":
                silent = bool(self._json_body().get("silent", True))
                db.set_setting("live", {"silent": silent})
                db.audit(user["name"], "Live Assist silent mode " + ("on" if silent else "off"), "site")
                return self._json(200, {"silent": silent})
            raise HttpError(404, "not found")

        def _site_config(self, method, path, user):
            from cardiotic_engine.api import SiteConfigError
            from . import siteconfigs
            try:
                if method == "GET" and path == "/site-config":
                    _role(user, "admin", "cardiologist")
                    return self._json(200, siteconfigs.listing(store))
                _role(user, "admin")
                if method == "POST" and path == "/site-config":
                    return self._json(201, siteconfigs.upload(store, user, self._body(1 << 20)))
                if method == "POST" and path == "/site-config/deactivate":
                    return self._json(200, siteconfigs.deactivate(store, user))
                if method == "POST" and (g := re.fullmatch(r"/site-config/(\d+)/activate", path)):
                    return self._json(200, siteconfigs.activate(store, user, int(g[1])))
            except SiteConfigError as e:
                raise HttpError(400, str(e)) from None
            raise HttpError(404, "not found")

        def _ip(self) -> str:
            return security.client_ip(self.client_address[0], self.headers.get("X-Forwarded-For"))

        def _notifications(self, method, path, user):
            if method == "GET" and path == "/notifications":
                cfg = notify.settings(db)
                items = notify.open_items(db) if user["role"] in ("cardiologist", "technician") else []
                return self._json(200, {"items": items, "sound": cfg["sound"]})
            if method == "POST" and (g := re.fullmatch(r"/notifications/(\d+)/ack", path)):
                _role(user, "cardiologist", "technician")
                try:
                    notify.acknowledge(db, user, int(g[1]))
                except KeyError:
                    raise NotFound(g[1]) from None
                return self._json(200, {"ok": True})
            _role(user, "admin")
            if method == "GET" and path == "/notifications/history":
                return self._json(200, notify.recent(db))
            if path == "/notify-settings":
                if method == "GET":
                    return self._json(200, notify.public(notify.settings(db)))
                if method == "PUT":
                    new = notify.validate(self._json_body(), notify.settings(db))
                    db.set_setting("notify", new)
                    db.audit(user["name"], "Changed result notifications", f"levels={','.join(new['levels']) or 'none'}, e-mail={'on' if new['email']['enabled'] else 'off'}")
                    return self._json(200, notify.public(new))
            if method == "POST" and path == "/notify-settings/test":
                cfg = notify.settings(db)
                if not cfg["email"]["host"]:
                    raise ValueError("set the mail server first")
                try:
                    notify.send_email(cfg, notify.compose(cfg, {"level": "test", "recording_id": "E000000", "location": "", "reason": "Test message", "at": "now"}, store.site()["siteName"]))
                except Exception as e:  # noqa: BLE001 - report the mail server's answer to the administrator
                    raise ValueError(f"the mail server refused: {str(e)[:200]}") from None
                db.audit(user["name"], "Sent test notification e-mail", ", ".join(cfg["email"]["to"]))
                return self._json(200, {"ok": True})
            raise HttpError(404, "not found")

        def _cookie(self, token: str) -> str:
            return f"{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={auth.ABSOLUTE_SECONDS}" + ("; Secure" if SECURE else "")

        def _redirect(self, location: str, extra=()):
            self._headers(302, "text/plain", 0, [("Location", location), ("Cache-Control", "no-store"), *extra])

        def _oidc_start(self, q):
            import secrets as _s
            import time as _t
            from . import sso
            cfg = db.get_setting("auth", {}).get("oidc", {})
            if not cfg.get("enabled"):
                raise HttpError(404, "single sign-on is not configured")
            url, saved = sso.oidc_start(cfg)
            nxt = q.get("next", "/")
            saved["next"] = nxt if nxt.startswith("/") and not nxt.startswith("//") else "/"
            with db.tx() as c:
                c.execute("DELETE FROM challenges WHERE expires < ?", (_t.time(),))
                c.execute("INSERT INTO challenges(token_hash, kind, data, expires) VALUES (?,?,?,?)", (auth._th(saved["state"]), "oidc", json.dumps(saved), _t.time() + 600))
            return self._redirect(url)

        def _oidc_callback(self, q):
            import time as _t
            from urllib.parse import quote
            from . import sso
            cfg = db.get_setting("auth", {}).get("oidc", {})
            with db.tx() as c:
                row = c.execute("SELECT * FROM challenges WHERE token_hash=? AND kind='oidc'", (auth._th(q.get("state", "")),)).fetchone()
                if row:
                    c.execute("DELETE FROM challenges WHERE token_hash=?", (row["token_hash"],))
            if not cfg.get("enabled") or row is None or row["expires"] < _t.time():
                return self._redirect("/login?error=" + quote("The sign-in expired; try again"))
            if q.get("error"):
                return self._redirect("/login?error=" + quote(f"The identity provider refused: {q.get('error_description') or q['error']}"[:200]))
            saved = json.loads(row["data"])
            try:
                info = sso.oidc_finish(cfg, q.get("code", ""), saved)
                token, _ = auth.oidc_session(db, info)
            except (ValueError, auth.AuthError) as e:
                db.audit("identity provider", "Sign-in refused", str(e)[:120])
                return self._redirect("/login?error=" + quote(str(e)[:200]))
            return self._redirect(saved.get("next", "/"), [("Set-Cookie", self._cookie(token))])

        def _auth_settings(self, method, admin):
            cfg = db.get_setting("auth", {})
            masked = lambda d, k: {**d, k: "********" if d.get(k) else ""}  # noqa: E731
            if method == "GET":
                return self._json(200, {"require_2fa": bool(cfg.get("require_2fa")), "password_max_days": int(cfg.get("password_max_days", 0) or 0), "ldap": masked(cfg.get("ldap", {}), "bind_password"),
                                        "oidc": masked(cfg.get("oidc", {}), "client_secret")})
            if method != "PUT":
                raise HttpError(405, "method not allowed")
            b = self._json_body()
            new = {"require_2fa": bool(b.get("require_2fa", cfg.get("require_2fa", False))), "password_max_days": int(b.get("password_max_days", cfg.get("password_max_days", 0)) or 0)}
            if not 0 <= new["password_max_days"] <= 730:
                raise ValueError("password_max_days must be 0 (never) to 730")
            for kind, secret in (("ldap", "bind_password"), ("oidc", "client_secret")):
                d = b.get(kind, cfg.get(kind, {})) or {}
                if not isinstance(d, dict):
                    raise ValueError(f"{kind} must be an object")
                if d.get(secret) == "********":
                    d = {**d, secret: cfg.get(kind, {}).get(secret, "")}
                if d.get("enabled"):
                    need = ("url",) if kind == "ldap" else ("issuer", "client_id", "redirect_uri")
                    missing = [k for k in need if not d.get(k)]
                    if kind == "ldap" and not (d.get("user_dn_template") or (d.get("bind_dn") and d.get("base_dn"))):
                        missing.append("user_dn_template or bind_dn + base_dn")
                    if missing:
                        raise ValueError(f"{kind}: missing {', '.join(missing)}")
                    roles = d.get("role_groups" if kind == "ldap" else "role_map", {})
                    if not roles:
                        raise ValueError(f"{kind}: map at least one group or claim value to a role")
                new[kind] = d
            db.set_setting("auth", new)
            db.audit(admin["name"], "Changed sign-in settings", f"2FA required={new['require_2fa']}, password expiry={new['password_max_days'] or 'off'} days, LDAP={'on' if new['ldap'].get('enabled') else 'off'}, OIDC={'on' if new['oidc'].get('enabled') else 'off'}")
            return self._json(200, {"ok": True})

        def _users(self, method, path, admin):
            if method == "GET" and path == "/users":
                rows = db.conn().execute("SELECT id, username, name, role, title, active, source, totp_enabled AS two_factor, must_change, locked_until > strftime('%s','now') AS locked FROM users ORDER BY name").fetchall()
                return self._json(200, [dict(r) for r in rows])
            if method == "POST" and path == "/users":
                b = self._json_body()
                uid = auth.create_user(db, str(b.get("username", "")), str(b.get("name", "")), str(b.get("role", "")), str(b.get("password", "")), str(b.get("title", "")), must_change=True)
                db.audit(admin["name"], "Created user", f"{b.get('username')} ({b.get('role')})")
                return self._json(201, {"id": uid})
            if method == "PATCH":
                uname = path.rsplit("/", 1)[1]
                b = self._json_body()
                if "password" in b:
                    auth.set_password(db, uname, str(b["password"]), must_change=True)
                    db.audit(admin["name"], "Reset password", uname)
                if b.get("reset_totp"):
                    with db.tx() as c:
                        if c.execute("UPDATE users SET totp_enabled=0, totp_secret=NULL WHERE username=?", (uname,)).rowcount == 0:
                            raise NotFound(uname)
                        db.audit(admin["name"], "Reset two-factor sign-in", uname, c)
                if "active" in b:
                    if uname == admin["username"] and not b["active"]:
                        raise Conflict("you cannot deactivate your own account")
                    with db.tx() as c:
                        if c.execute("UPDATE users SET active=? WHERE username=?", (1 if b["active"] else 0, uname)).rowcount == 0:
                            raise NotFound(uname)
                        if not b["active"]:
                            c.execute("DELETE FROM sessions WHERE user_id=(SELECT id FROM users WHERE username=?)", (uname,))
                        db.audit(admin["name"], "Activated user" if b["active"] else "Deactivated user", uname, c)
                return self._json(200, {"ok": True})
            raise HttpError(405, "method not allowed")

    httpd = BoundedThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    if start_worker:
        worker.start()
        folders.start()
        store.live.start()
        store.mailer.start()
        try:
            dicom.apply(db.get_setting("feeds", {}).get("dicom", {}))
        except (OSError, ValueError) as e:  # port in use or a TLS file missing: the server still runs; Integrations shows the error
            log.error("DICOM receiver could not start: %s", e)
        try:
            store.hl7in.apply(db.get_setting("his", {}).get("inbound", {}))
        except (OSError, ValueError) as e:
            log.error("HL7 listener could not start: %s", e)
    return httpd, store, worker

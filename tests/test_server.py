import copy
import csv
import http.client
import io
import json
import os
import socket
import stat
import sys
import tempfile
import threading
import unittest
from unittest import mock

import _util  # noqa: F401

from scpanel import __version__, model
from scpanel import server as server_mod
from scpanel.collector import Collector
from scpanel.config import ConfigStore
from scpanel.demo import FakeSco
from scpanel.server import CSP, PanelApp, PanelHTTPServer, build_summary, make_server, to_csv
from scpanel.store import Store

# Cookies other local web apps on 127.0.0.1 may set; none of them may hide the panel's own.
FOREIGN_COOKIES = ('prefs={"theme":"dark"}', "name=John Doe", "justflag", "a[b]=1", "@k=1",
                   'q="unterminated', "back=sl\\ash", "utf=\u00e9t\u00e9", "=novalue", ";;")


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = cls.tmp.name
        cls.cfg = ConfigStore(os.path.join(d, "config.json"), demo=True)
        cls.store = Store(os.path.join(d, "panel.db"))
        cls.sco = FakeSco()
        cls.collector = Collector(cls.cfg, cls.store, cls.sco, demo=True)
        cls.collector.run_cycle(backfill="sync")
        cls.collector.run_cycle(backfill="sync")
        cls.app = PanelApp(cls.cfg, cls.store, cls.collector, cls.sco, None, data_dir=d, demo=True)
        cls.httpd = make_server(cls.app, 0)
        cls.port = cls.httpd.server_address[1]
        cls.app.port = cls.port
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.collector.stop()
        cls.store.close()
        cls.tmp.cleanup()

    def cookie_name(self):
        return "scpanel_t_%d" % self.port

    def request(self, method, path, token=False, cookie=False, host=None, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": host or "127.0.0.1:%d" % self.port}
        if token:
            h["X-SCPanel-Token"] = self.app.token if token is True else token
        if cookie:
            h["Cookie"] = "%s=%s" % (self.cookie_name(), self.app.cookie_secret if cookie is True else cookie)
        if body is not None:
            body = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
            h["Content-Length"] = str(len(body))
        h.update(headers or {})
        conn.putrequest(method, path, skip_host=True)
        for k, v in h.items():
            conn.putheader(k, v)
        conn.endheaders(body)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def get_json(self, path, **kw):
        resp, data = self.request("GET", path, token=True, **kw)
        self.assertEqual(resp.status, 200, data)
        return json.loads(data)

    # ---------------------------------------------------------------- auth

    def test_health_without_token(self):
        resp, data = self.request("GET", "/api/health")
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(data), {"ok": True, "version": __version__})

    def test_snapshot_requires_token(self):
        resp, _ = self.request("GET", "/api/snapshot")
        self.assertIn(resp.status, (401, 403))
        resp, _ = self.request("GET", "/api/snapshot", token="wrong")
        self.assertIn(resp.status, (401, 403))
        resp, _ = self.request("GET", "/api/snapshot", cookie="wrong")
        self.assertIn(resp.status, (401, 403))
        # The cookie holds its own secret, not the API token.
        resp, _ = self.request("GET", "/api/snapshot", cookie=self.app.token)
        self.assertIn(resp.status, (401, 403))

    def test_cookie_secret_is_not_the_token(self):
        self.assertTrue(self.app.cookie_secret)
        self.assertNotEqual(self.app.cookie_secret, self.app.token)
        resp, _ = self.request("POST", "/api/refresh", token=self.app.cookie_secret)
        self.assertEqual(resp.status, 403)
        resp, _ = self.request("GET", "/api/snapshot", token=self.app.cookie_secret)
        self.assertEqual(resp.status, 401)

    def test_cookie_is_port_specific(self):
        for name in ("scpanel_t", "scpanel_t_1", "scpanel_t_%d0" % self.port):
            resp, _ = self.request("GET", "/static/app.js",
                                   headers={"Cookie": "%s=%s" % (name, self.app.cookie_secret)})
            self.assertEqual(resp.status, 401, name)
        # Another instance's cookie next to ours does not get in the way.
        resp, _ = self.request("GET", "/static/app.js", headers={"Cookie": "scpanel_t_1=other; %s=%s" % (
            self.cookie_name(), self.app.cookie_secret)})
        self.assertEqual(resp.status, 200)

    def test_malformed_foreign_cookies(self):
        own = "%s=%s" % (self.cookie_name(), self.app.cookie_secret)
        for foreign in FOREIGN_COOKIES:
            for header in ("%s; %s" % (foreign, own), "%s; %s" % (own, foreign)):
                for path in ("/static/app.js", "/", "/api/export?what=users&fmt=json"):
                    resp, _ = self.request("GET", path, headers={"Cookie": header})
                    self.assertEqual(resp.status, 200, (header, path))
            resp, _ = self.request("GET", "/static/app.js", headers={"Cookie": foreign})
            self.assertEqual(resp.status, 401, foreign)
        resp, _ = self.request("GET", "/static/app.js", headers={"Cookie": '%s="%s"' % (
            self.cookie_name(), self.app.cookie_secret)})
        self.assertEqual(resp.status, 200)

    def test_snapshot_with_header_and_cookie(self):
        snap = self.get_json("/api/snapshot")
        for key in ("version", "generated_at", "setup_required", "demo", "config", "sources", "summary",
                    "clusters", "jobs", "recent", "users", "cci_apps", "afs", "alerts", "events"):
            self.assertIn(key, snap)
        self.assertTrue(snap["demo"])
        self.assertEqual(set(snap["sources"]), {"jobs_active", "jobs_recent", "cci", "afs"})
        self.assertIn("backfill", snap["sources"]["jobs_recent"])
        resp, _ = self.request("GET", "/api/snapshot", cookie=True)
        self.assertEqual(resp.status, 200)

    def test_wrong_host(self):
        for host in ("evil.example.com", "127.0.0.1:1", "localhost", "evil.example.com:%d" % self.port):
            resp, _ = self.request("GET", "/api/health", host=host)
            self.assertIn(resp.status, (403, 421), host)
            resp, _ = self.request("POST", "/api/refresh", token=True, host=host)
            self.assertIn(resp.status, (403, 421), host)
        resp, _ = self.request("GET", "/api/health", host="localhost:%d" % self.port)
        self.assertEqual(resp.status, 200)

    def test_post_requires_header(self):
        resp, _ = self.request("POST", "/api/refresh")
        self.assertIn(resp.status, (401, 403))
        resp, _ = self.request("POST", "/api/refresh", cookie=True)
        self.assertIn(resp.status, (401, 403))
        resp, data = self.request("POST", "/api/refresh", token=True)
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(data), {"ok": True})
        resp, _ = self.request("POST", "/api/refresh", token=True, headers={"Origin": "http://evil.example.com"})
        self.assertEqual(resp.status, 403)

    def test_security_headers(self):
        resp, _ = self.request("GET", "/api/health")
        self.assertEqual(resp.getheader("Content-Security-Policy"), CSP)
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")

    # -------------------------------------------------------------- pages

    def test_index_sets_cookie_with_token(self):
        resp, body = self.request("GET", "/?t=%s" % self.app.token)
        self.assertEqual(resp.status, 200)
        cookie = resp.getheader("Set-Cookie")
        self.assertTrue(cookie.startswith("%s=%s;" % (self.cookie_name(), self.app.cookie_secret)), cookie)
        self.assertNotIn(self.app.token, cookie)
        for attr in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(attr, cookie)
        resp, _ = self.request("GET", "/", cookie=True)
        self.assertEqual(resp.status, 200)
        resp, body = self.request("GET", "/?t=wrong")
        self.assertNotEqual(resp.status, 200)
        self.assertIsNone(resp.getheader("Set-Cookie"))
        self.assertIn("请从应用菜单或命令行打印的链接打开", body.decode())

    def test_index_carries_token_for_post_header(self):
        resp, body = self.request("GET", "/?t=%s" % self.app.token)
        self.assertEqual(resp.status, 200)
        self.assertIn('<meta name="scpanel-token" content="%s">' % self.app.token, body.decode())
        resp, body = self.request("GET", "/", token=True)
        self.assertEqual(resp.status, 200)
        self.assertIn('<meta name="scpanel-token" content="%s">' % self.app.token, body.decode())
        # A load that only has the cookie gets the page without the token.
        resp, body = self.request("GET", "/", cookie=True)
        self.assertEqual(resp.status, 200)
        self.assertIn('<meta name="scpanel-token" content="">', body.decode())
        self.assertNotIn(self.app.token, body.decode())
        resp, body = self.request("GET", "/?t=wrong", cookie=True)
        self.assertEqual(resp.status, 200)
        self.assertNotIn(self.app.token, body.decode())
        self.assertIsNone(resp.getheader("Set-Cookie"))
        # The raw static copy is not filled in, and the landing page never carries it.
        resp, body = self.request("GET", "/static/index.html", cookie=True)
        self.assertNotIn(self.app.token, body.decode())
        resp, body = self.request("GET", "/")
        self.assertNotIn(self.app.token, body.decode())

    # -------------------------------------------------------- launch codes

    def assert_page_with_token(self, resp, body):
        self.assertEqual(resp.status, 200)
        self.assertIn('<meta name="scpanel-token" content="%s">' % self.app.token, body.decode())
        cookie = resp.getheader("Set-Cookie")
        self.assertTrue(cookie.startswith("%s=%s;" % (self.cookie_name(), self.app.cookie_secret)), cookie)
        for attr in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(attr, cookie)

    def assert_page_without_token(self, resp, body, cookie):
        self.assertEqual(resp.status, 200 if cookie else 401)
        self.assertNotIn(self.app.token, body.decode())
        self.assertIsNone(resp.getheader("Set-Cookie"))

    def test_launch_code_opens_the_page_once(self):
        code = self.app.issue_launch_code()
        self.assertNotIn(self.app.token, code)
        self.assertGreaterEqual(len(code), 24)
        resp, body = self.request("GET", "/?c=%s" % code)
        self.assert_page_with_token(resp, body)
        # Used up: the same link is now a link without a token.
        resp, body = self.request("GET", "/?c=%s" % code)
        self.assert_page_without_token(resp, body, cookie=False)
        self.assertIn("请从应用菜单或命令行打印的链接打开", body.decode())
        resp, body = self.request("GET", "/?c=%s" % code, cookie=True)
        self.assert_page_without_token(resp, body, cookie=True)
        self.assertIn('<meta name="scpanel-token" content="">', body.decode())

    def test_launch_url(self):
        url = self.app.launch_url()
        prefix = "http://127.0.0.1:%d/?c=" % self.port
        self.assertTrue(url.startswith(prefix), url)
        self.assertNotIn(self.app.token, url)
        self.assertNotEqual(url, self.app.launch_url())  # a new code every time
        resp, body = self.request("GET", url[len("http://127.0.0.1:%d" % self.port):])
        self.assert_page_with_token(resp, body)
        unbound = PanelApp(self.cfg, self.store, self.collector, self.sco)
        with self.assertRaises(RuntimeError):
            unbound.launch_url()

    def test_expired_wrong_and_foreign_codes(self):
        expired = self.app.issue_launch_code(ttl=0)
        for c in (expired, "wrong", "", self.app.token, self.app.cookie_secret, "%E4%B8%AD"):
            resp, body = self.request("GET", "/?c=%s" % c)
            self.assert_page_without_token(resp, body, cookie=False)
            resp, body = self.request("GET", "/?c=%s" % c, cookie=True)
            self.assert_page_without_token(resp, body, cookie=True)
        # The token still works next to a bad code, and does not use up a good one.
        code = self.app.issue_launch_code()
        resp, body = self.request("GET", "/?c=wrong&t=%s" % self.app.token)
        self.assert_page_with_token(resp, body)
        resp, body = self.request("GET", "/?c=%s&t=%s" % (code, self.app.token))
        self.assert_page_with_token(resp, body)
        resp, body = self.request("GET", "/?c=%s" % code)
        self.assert_page_with_token(resp, body)

    def test_launch_code_does_not_open_the_api(self):
        code = self.app.issue_launch_code()
        for path in ("/api/snapshot?c=%s" % code, "/static/app.js?c=%s" % code):
            resp, _ = self.request("GET", path)
            self.assertEqual(resp.status, 401, path)
        resp, _ = self.request("POST", "/api/refresh", token=code)
        self.assertEqual(resp.status, 403)
        resp, _ = self.request("GET", "/api/snapshot", token=code)
        self.assertEqual(resp.status, 401)
        # Wrong Host: refused before the code is looked at, so it stays usable.
        resp, _ = self.request("GET", "/?c=%s" % code, host="evil.example.com")
        self.assertEqual(resp.status, 403)
        resp, body = self.request("GET", "/?c=%s" % code)
        self.assert_page_with_token(resp, body)

    def test_demo_page_is_marked(self):
        # A demo copy marks its title (and tells the page so) from the first frame; the
        # Windows tray tells a demo window from a real one by it.
        resp, body = self.request("GET", "/", cookie=True)
        text = body.decode()
        self.assertIn('<meta name="scpanel-demo" content="1">', text)
        self.assertIn("<title>SLAI 算力面板（演示数据）</title>", text)
        real = PanelApp(self.cfg, self.store, self.collector, self.sco, None, data_dir=self.tmp.name)
        httpd = make_server(real, 0)
        real.port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", real.port, timeout=30)
            conn.request("GET", "/?t=%s" % real.token)
            resp = conn.getresponse()
            text = resp.read().decode()
            conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
        self.assertEqual(resp.status, 200)
        self.assertIn('<meta name="scpanel-demo" content="">', text)
        self.assertIn("<title>SLAI 算力面板</title>", text)
        self.assertNotIn("（演示数据）", text)

    # ---------------------------------------------- launch code and other users

    def proc_table(self, uid, client_port, family="tcp"):
        """A /proc/net/tcp (or tcp6) text with the client's socket owned by ``uid``, next to
        the server's own accepted socket (ports the other way round, owned by us)."""
        lo = server_mod._proc_net_address("127.0.0.1" if family == "tcp" else "::ffff:127.0.0.1")
        head = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
        row = "%4d: %s:%04X %s:%04X 01 00000000:00000000 00:00000000 00000000 %5d        0 %d 1 0 20 4 30 10 -1\n"
        return head + row % (0, lo, self.port, lo, client_port, os.getuid(), 111) + \
            row % (1, lo, client_port, lo, self.port, uid, 222)

    def get_index_from(self, path, table):
        """GET ``path`` over a connection whose /proc entry ``table(client_port)`` describes."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.connect()
        tables = {}
        client_port = conn.sock.getsockname()[1]
        tables.update(table(client_port))

        def read(name):
            if name not in tables:
                raise FileNotFoundError(name)
            if isinstance(tables[name], Exception):
                raise tables[name]
            return tables[name]

        self.httpd.check_peer_uid = True
        self.httpd.read_proc_net = read
        try:
            conn.request("GET", path, headers={"Host": "127.0.0.1:%d" % self.port})
            resp = conn.getresponse()
            body = resp.read()
        finally:
            conn.close()
            del self.httpd.check_peer_uid, self.httpd.read_proc_net
        return resp, body

    @unittest.skipUnless(hasattr(os, "getuid"), "user ids are a POSIX notion")
    def test_launch_code_refused_from_another_user(self):
        code = self.app.issue_launch_code()
        other = os.getuid() + 1
        for family in ("tcp", "tcp6"):
            resp, body = self.get_index_from(
                "/?c=%s" % code, lambda port: {family: self.proc_table(other, port, family)})
            self.assert_page_without_token(resp, body, cookie=False)
        # Not used up by those attempts: the user's own browser still gets in with it.
        resp, body = self.get_index_from(
            "/?c=%s" % code, lambda port: {"tcp": self.proc_table(os.getuid(), port)})
        self.assert_page_with_token(resp, body)
        resp, body = self.get_index_from(
            "/?c=%s" % code, lambda port: {"tcp": self.proc_table(os.getuid(), port)})
        self.assert_page_without_token(resp, body, cookie=False)  # and now it is used

    @unittest.skipUnless(hasattr(os, "getuid"), "user ids are a POSIX notion")
    def test_launch_code_when_the_owner_is_unknown(self):
        # No /proc, an unreadable table or no matching row: the check steps aside.
        for tables in (lambda port: {},
                       lambda port: {"tcp": PermissionError(13, "denied")},
                       lambda port: {"tcp": self.proc_table(os.getuid() + 1, port + 1)},
                       lambda port: {"tcp": "garbage\n 0: x y\n"}):
            code = self.app.issue_launch_code()
            resp, body = self.get_index_from("/?c=%s" % code, tables)
            self.assert_page_with_token(resp, body)

    def test_peer_check_is_on_for_linux_only(self):
        self.assertEqual(PanelHTTPServer.check_peer_uid, sys.platform.startswith("linux"))

    def test_index_carries_saved_theme(self):
        resp, body = self.request("GET", "/", cookie=True)
        self.assertIn('<html lang="zh-CN">', body.decode())
        self.app.cfg_store.update({"ui": {"theme": "dark"}}, from_api=True)
        resp, body = self.request("GET", "/", cookie=True)
        self.assertEqual(resp.status, 200)
        self.assertIn('<html lang="zh-CN" data-theme="dark">', body.decode())
        self.app.cfg_store.update({"ui": {"theme": "auto"}}, from_api=True)
        resp, body = self.request("GET", "/", cookie=True)
        self.assertIn('<html lang="zh-CN">', body.decode())

    def test_about(self):
        resp, _ = self.request("GET", "/api/about")
        self.assertIn(resp.status, (401, 403))
        about = self.get_json("/api/about")
        self.assertEqual(about["version"], __version__)
        self.assertTrue(about["demo"])
        self.assertEqual(about["data_dir"], self.tmp.name)
        self.assertIn("python", about)

    def test_static_files(self):
        resp, _ = self.request("GET", "/static/index.html")
        self.assertIn(resp.status, (401, 403))
        resp, _ = self.request("GET", "/static/index.html", cookie=True)
        self.assertEqual(resp.status, 200)
        self.assertTrue(resp.getheader("Content-Type").startswith("text/html"))
        for path in ("/static/../server.py", "/static/%2e%2e/server.py", "/static/..%2fserver.py",
                     "/static/%2e%2e%2f%2e%2e%2fsetup.py", "/static/", "/static/nope.js",
                     "/static//etc/passwd", "/static/..\\server.py"):
            resp, _ = self.request("GET", path, cookie=True)
            self.assertEqual(resp.status, 404, path)

    # ---------------------------------------------------------------- API

    def test_summary(self):
        s = self.get_json("/api/summary")
        self.assertIn(s["status"], ("ok", "stale", "error", "setup"))
        self.assertTrue(s["title"].startswith("▶"))
        for k in ("running_gpus", "queued_gpus", "running_jobs", "queued_jobs"):
            self.assertIn(k, s["mine"])
            self.assertIn(k, s["ws"])
        self.assertIsInstance(s["alerts"], int)
        self.assertTrue(s["updated_at"].endswith("Z"))

    def test_summary_without_user_name(self):
        snap = copy.deepcopy(self.collector.snapshot())
        snap["config"]["user_name"] = ""
        s = build_summary(snap)
        self.assertIsNone(s["mine"])
        ws = snap["summary"]["ws"]
        self.assertEqual(s["title"], "▶%d ⏳%d" % (ws["running_jobs"], ws["queued_jobs"]))
        self.assertEqual(json.loads(json.dumps(s))["mine"], None)

    def test_possibly_idle_gpus_do_not_raise_the_menu_bar_alert(self):
        from scpanel.desktop import core
        snap = copy.deepcopy(self.collector.snapshot())
        idle = {"kind": "gpu_idle", "level": "warn", "title": "显卡可能空闲", "body": "x", "job": "pt-a"}
        snap["alerts"] = [idle, dict(idle, job="pt-b")]
        s = build_summary(snap)
        self.assertEqual((s["alerts"], s["gpu_idle"]), (0, 2))
        # The tray and menu bar read only `alerts`: no warning sign, no alert icon.
        self.assertEqual(core.icon_state_for("ready", s, 0), "normal")
        self.assertNotIn(core.WARN, core.status_title("ready", s, 0))
        snap["alerts"].append({"kind": "afs_high", "level": "warn", "title": "AFS 存储快满了", "body": ""})
        s = build_summary(snap)
        self.assertEqual((s["alerts"], s["gpu_idle"]), (1, 2))

    def test_history_and_waits(self):
        h = self.get_json("/api/history?hours=24")
        self.assertEqual(h["hours"], 24)
        self.assertGreaterEqual(len(h["points"]), 2)
        p = h["points"][0]
        self.assertEqual(set(p), {"t", "ws", "mine", "c", "afs_used"})
        self.assertEqual(set(p["ws"]), {"rj", "rg", "qj", "qg"})
        self.assertEqual(set(p["mine"]), {"rj", "rg", "qj", "qg", "res_g"})
        for c in p["c"].values():
            self.assertEqual(set(c), {"rj", "rg", "qj", "qg", "spot_rg", "res_rg", "spot_qg", "res_qg"})
        w = self.get_json("/api/waits?hours=24")
        self.assertEqual(w["hours"], 24)
        self.assertGreater(len(w["clusters"]), 0)
        block = next(iter(w["clusters"].values()))
        self.assertEqual(set(block), {"ALL", "SPOT", "RESERVED"})
        self.assertEqual(len(block["ALL"]["hist"]), 8)
        self.assertGreater(len(w["trend"]), 0)
        self.assertEqual(self.get_json("/api/history?hours=bogus")["hours"], 24)

    def test_jobs(self):
        active = self.get_json("/api/jobs?scope=active")["jobs"]
        self.assertGreater(len(active), 0)
        recent = self.get_json("/api/jobs?scope=recent&hours=24")["jobs"]
        self.assertGreater(len(recent), 0)
        self.assertTrue(all(j["phase"] not in ("queued", "running", "starting") for j in recent))
        resp, _ = self.request("GET", "/api/jobs?scope=weird", token=True)
        self.assertEqual(resp.status, 400)

    def test_job_detail(self):
        snap = self.get_json("/api/snapshot")
        running = next(j for j in snap["jobs"] if j["phase"] == "running")
        detail = self.get_json("/api/job?name=%s" % running["name"])
        self.assertEqual(detail["job"]["name"], running["name"])
        self.assertGreaterEqual(len(detail["workers"]), 1)
        self.assertEqual(set(detail["workers"][0]), {"name", "resource", "host_ip", "pod_ip", "phase"})
        self.assertNotIn("startup_script", json.dumps(detail))
        resp, data = self.request("GET", "/api/job?name=pt-doesnotexist", token=True)
        self.assertEqual(resp.status, 404)
        self.assertEqual(json.loads(data)["kind"], "not_found")

    def test_job_rejects_bad_names(self):
        calls = len(self.sco.calls)
        for name in ("", "../etc", "Bad_Name", "--debug", "a" * 64, "pt%20x", "-pt", "pt;ls"):
            resp, _ = self.request("GET", "/api/job?name=%s" % name, token=True)
            self.assertEqual(resp.status, 400, name)
        self.assertEqual(len(self.sco.calls), calls)

    def test_events(self):
        events = self.get_json("/api/events?after=0&limit=5")["events"]
        self.assertLessEqual(len(events), 5)
        if events:
            self.assertEqual(set(events[0]), {"id", "t", "level", "kind", "title", "body", "job"})
            later = self.get_json("/api/events?after=%d" % events[-1]["id"])["events"]
            self.assertTrue(all(e["id"] > events[-1]["id"] for e in later))

    def test_config_get_and_post(self):
        cfg = self.get_json("/api/config")
        self.assertEqual(cfg["workspace"], "demo-ws")
        resp, data = self.request("POST", "/api/config", token=True, body={"poll_seconds": 5})
        self.assertEqual(resp.status, 400)
        self.assertIn("任务轮询间隔", json.loads(data)["error"])
        resp, data = self.request("POST", "/api/config", token=True, body={"bogus": 1})
        self.assertEqual(resp.status, 400)
        resp, data = self.request("POST", "/api/config", token=True, body=["x"])
        self.assertEqual(resp.status, 400)
        resp, data = self.request("POST", "/api/config", token=True, body={"poll_seconds": 45,
                                                                          "notify": {"afs_warn_pct": 85}})
        self.assertEqual(resp.status, 200, data)
        new = json.loads(data)
        self.assertEqual(new["poll_seconds"], 45)
        self.assertEqual(new["notify"]["afs_warn_pct"], 85)
        self.assertEqual(self.cfg.get()["poll_seconds"], 45)
        resp, _ = self.request("POST", "/api/config", body={"poll_seconds": 60}, cookie=True)
        self.assertIn(resp.status, (401, 403))
        self.assertEqual(self.cfg.get()["poll_seconds"], 45)

    def test_config_post_wakes_collector(self):
        with mock.patch.object(self.app.collector, "wake") as wake:
            resp, data = self.request("POST", "/api/config", token=True, body={"poll_seconds": 30})
            self.assertEqual(resp.status, 200, data)
            self.assertEqual(wake.call_count, 1)

    def test_ui_preferences(self):
        events = self.store.last_event_id()
        cycles = self.collector.stats["cycles"]
        snap = self.collector.snapshot()
        prefs = {"theme": "dark", "trend_scope": "mine", "trend_range": 24, "queue_quota": "SPOT",
                 "last_seen_event": 12, "queue_hours": 6.5, "compact": True}
        with mock.patch.object(self.app.collector, "wake") as wake:
            resp, data = self.request("POST", "/api/config", token=True, body={"ui": prefs})
            self.assertEqual(resp.status, 200, data)
            self.assertEqual(json.loads(data)["ui"], prefs)
            self.assertEqual(self.get_json("/api/config")["ui"], prefs)
            # The whole object is replaced, not merged.
            resp, data = self.request("POST", "/api/config", token=True, body={"ui": {"theme": "light"}})
            self.assertEqual(resp.status, 200, data)
            self.assertEqual(self.get_json("/api/config")["ui"], {"theme": "light"})
            for bad in ({"Theme": "x"}, {"theme": {"a": 1}}, {"theme": ["a"]}, {"theme": None},
                        {"theme": "x" * 65}, {"theme": "a\nb"}, {"k%d" % i: 1 for i in range(25)}, "dark"):
                resp, data = self.request("POST", "/api/config", token=True, body={"ui": bad})
                self.assertEqual(resp.status, 400, bad)
                self.assertIn("error", json.loads(data))
            self.assertEqual(wake.call_count, 0)
        self.assertEqual(self.store.last_event_id(), events)
        self.assertEqual(self.collector.stats["cycles"], cycles)
        self.assertIs(self.collector.snapshot(), snap)
        self.assertEqual(self.cfg.get()["ui"], {"theme": "light"})
        self.cfg.update({"ui": {}})

    def test_sco_path_over_api(self):
        before = self.cfg.get()["sco_path"]
        with tempfile.TemporaryDirectory() as d:
            os.chmod(d, 0o700)
            fake = os.path.join(d, "not-sco.sh")
            sco = os.path.join(d, "sco")
            for path in (fake, sco):
                with open(path, "w", encoding="utf-8") as f:
                    f.write("#!/bin/sh\n")
                os.chmod(path, stat.S_IRWXU)
            with mock.patch.object(self.app.collector, "wake"):
                for bad in (fake, "sco", "relative/sco", os.path.join(d, "missing", "sco")):
                    resp, data = self.request("POST", "/api/config", token=True, body={"sco_path": bad})
                    self.assertEqual(resp.status, 400, bad)
                    msg = json.loads(data)["error"]
                    self.assertTrue(msg.startswith("sco 路径"), msg)  # shown next to that field
                    self.assertIn("先退出面板", msg)
                    self.assertIn("config.json", msg)
                    self.assertEqual(self.cfg.get()["sco_path"], before)
                if os.name == "posix":
                    resp, data = self.request("POST", "/api/config", token=True, body={"sco_path": sco})
                    self.assertEqual(resp.status, 200, data)
                    self.assertEqual(self.cfg.get()["sco_path"], sco)
                    os.chmod(sco, 0o777)
                    resp, _ = self.request("POST", "/api/config", token=True,
                                           body={"sco_path": os.path.join(d, ".", "sco")})
                    self.assertEqual(resp.status, 400)
                # A path set by editing config.json can be sent back unchanged.
                self.cfg.update({"sco_path": fake})
                resp, data = self.request("POST", "/api/config", token=True,
                                          body={"sco_path": fake, "poll_seconds": 30})
                self.assertEqual(resp.status, 200, data)
                resp, data = self.request("POST", "/api/config", token=True, body={"sco_path": ""})
                self.assertEqual(resp.status, 200, data)
                self.assertEqual(self.cfg.get()["sco_path"], "")
        self.cfg.update({"sco_path": before})

    def test_export(self):
        for what in ("active", "recent", "users", "clusters"):
            resp, data = self.request("GET", "/api/export?what=%s&fmt=csv" % what, token=True)
            self.assertEqual(resp.status, 200)
            self.assertIn('attachment; filename="scpanel-%s-' % what, resp.getheader("Content-Disposition"))
            self.assertTrue(resp.getheader("Content-Type").startswith("text/csv"))
            self.assertTrue(data.decode("utf-8").lstrip("﻿").split("\n")[0])
        resp, data = self.request("GET", "/api/export?what=users&fmt=json", token=True)
        self.assertEqual(resp.status, 200)
        self.assertIsInstance(json.loads(data), list)
        resp, _ = self.request("GET", "/api/export?what=secrets&fmt=csv", token=True)
        self.assertEqual(resp.status, 400)

    def export_csv(self, what):
        resp, data = self.request("GET", "/api/export?what=%s&fmt=csv" % what, token=True)
        self.assertEqual(resp.status, 200)
        return list(csv.reader(io.StringIO(data.decode("utf-8").lstrip("\ufeff"))))

    def test_export_columns_and_booleans(self):
        # Active jobs come from memory and recent ones from the database; both use one order.
        active, recent = self.export_csv("active"), self.export_csv("recent")
        self.assertGreater(len(recent), 1)
        self.assertEqual(active[0], list(model.JOB_FIELDS))
        self.assertEqual(recent[0], list(model.JOB_FIELDS))
        for what in ("active", "recent", "users"):
            rows = self.export_csv(what)
            col = rows[0].index("mine")
            self.assertTrue({r[col] for r in rows[1:]} <= {"true", "false"}, what)
        resp, data = self.request("GET", "/api/export?what=recent&fmt=json", token=True)
        self.assertEqual(list(json.loads(data)[0]), list(model.JOB_FIELDS))

    def test_to_csv(self):
        text = to_csv([{"a": True, "b": None, "c": "=1+1"}, {"d": False}], fields=("d", "a"))
        self.assertEqual(text.lstrip("\ufeff").splitlines(), ["d,a,b,c", ",true,,'=1+1", "false,,,"])
        self.assertEqual(to_csv([], fields=("x", "y")).lstrip("\ufeff").strip(), "x,y")

    def test_doctor_and_notify_test(self):
        d = self.get_json("/api/doctor")
        self.assertTrue(d["checks"])
        self.assertEqual(set(d["checks"][0]) - {"warn"}, {"name", "ok", "detail"})
        resp, data = self.request("POST", "/api/notify-test", token=True)
        self.assertEqual(resp.status, 200)
        self.assertTrue(json.loads(data)["ok"])

    def test_gpu_endpoints(self):
        snap = self.get_json("/api/snapshot")
        self.assertIn("node_mix", snap)
        sizes = [r["gpus"] for r in snap["node_mix"]["running"]["by_gpus"]]
        self.assertTrue({1, 2, 4, 8} <= set(sizes))
        self.assertEqual(sizes, sorted(sizes))
        for key in ("enabled", "supported", "interval_seconds", "max_nodes", "summary", "round", "reason"):
            self.assertIn(key, snap["gpu"])
        self.collector.gpu.run_round()
        d = self.get_json("/api/gpu")
        self.assertEqual(set(d), {"status", "nodes"})
        if self.collector.gpu.supported:
            ok = [n for n in d["nodes"] if n["state"] == "ok"]
            self.assertTrue(ok)
            g = ok[0]["gpus"][0]
            for key in ("index", "name", "util", "mem_util", "mem_used_mib", "mem_total_mib", "mem_pct", "temp_c",
                        "power_w", "power_limit_w", "procs", "low", "maybe_idle"):
                self.assertIn(key, g)
            self.assertNotIn("uuid", json.dumps(d))
            self.assertGreater(d["status"]["summary"]["gpus"], 0)
        else:
            self.assertEqual(d["status"]["reason"], "unsupported")
        h = self.get_json("/api/gpu/history?hours=6")
        self.assertEqual(h["hours"], 6)
        if self.collector.gpu.supported:
            self.assertTrue(h["points"])
            self.assertEqual(set(h["points"][-1]) >= {"t", "util", "mem_pct", "gpus", "low", "idle"}, True)
        resp, _ = self.request("GET", "/api/gpu")
        self.assertEqual(resp.status, 401)

    def test_gpu_sample_button(self):
        resp, _ = self.request("POST", "/api/gpu/sample")
        self.assertEqual(resp.status, 403)
        resp, data = self.request("POST", "/api/gpu/sample", token=True, body={})
        if not self.collector.gpu.supported:
            self.assertEqual(resp.status, 409)
            self.assertEqual(json.loads(data)["reason"], "unsupported")
            return
        self.assertEqual(resp.status, 200, data)
        self.assertTrue(json.loads(data)["ok"])
        resp, data = self.request("POST", "/api/gpu/sample", token=True, body={})
        self.assertEqual(resp.status, 429)
        body = json.loads(data)
        self.assertEqual(body["reason"], "rate_limited")
        self.assertIn("秒后再试", body["error"])
        self.assertEqual(resp.getheader("Retry-After"), str(body["retry_after"]))

    def test_aoss_snapshot_history_and_scan_button(self):
        from scpanel import demo
        snap = self.get_json("/api/snapshot")
        a = snap["aoss"]
        self.assertTrue(a["enabled"])
        self.assertEqual([b["spec"] for b in a["buckets"]], ["demo-bucket", "demo-archive", "demo-locked"])
        self.assertTrue(a["credentials"]["demo"])
        hist = self.get_json("/api/aoss/history?hours=168")
        self.assertEqual(hist["hours"], 168)
        self.assertEqual(set(hist["buckets"]), {"demo-bucket", "demo-archive", "demo-locked"})
        resp, _ = self.request("POST", "/api/aoss/scan")
        self.assertEqual(resp.status, 403)
        resp, data = self.request("POST", "/api/aoss/scan", token=True, body={})
        self.assertEqual(resp.status, 200, data)
        self.assertTrue(json.loads(data)["started"])
        resp, data = self.request("POST", "/api/aoss/scan", token=True, body={})
        self.assertEqual(resp.status, 429)
        body = json.loads(data)
        self.assertEqual(body["reason"], "rate_limited")
        self.assertEqual(resp.getheader("Retry-After"), str(body["retry_after"]))
        # A scan (the demo answers at once) fills in the buckets; no key text reaches the page.
        self.collector.aoss.run_scan()
        self.collector.rebuild_snapshot()
        snap = self.get_json("/api/snapshot")
        states = {b["spec"]: b["state"] for b in snap["aoss"]["buckets"]}
        self.assertEqual(states["demo-bucket"], "ok")
        self.assertEqual(states["demo-locked"], "error")
        blob = json.dumps(snap) + json.dumps(self.get_json("/api/config"))
        self.assertNotIn(demo.AOSS_SECRET, blob)
        self.assertNotIn(demo.AOSS_KEY_ID, blob)
        names = [c["name"] for c in self.get_json("/api/doctor")["checks"]]
        self.assertIn("AOSS 存储桶 demo-locked", names)

    def test_aoss_endpoint_is_limited_through_the_api(self):
        resp, data = self.request("POST", "/api/config", token=True,
                                  body={"aoss": {"endpoint": "https://s3.example.com"}})
        self.assertEqual(resp.status, 400)
        self.assertTrue(json.loads(data)["error"].startswith("AOSS 地址"))
        self.assertEqual(self.cfg.get()["aoss"]["endpoint"], "https://aoss.cn-sh-01b.sensecoreapi-oss.cn")

    def test_busy_port_falls_back(self):
        other = make_server(self.app, self.port)
        try:
            self.assertNotEqual(other.server_address[1], self.port)
            self.assertEqual(other.server_address[0], "127.0.0.1")
        finally:
            other.server_close()

    def test_busy_port_without_fallback_fails(self):
        with self.assertRaises(OSError):
            make_server(self.app, self.port, fallback=False)

    def test_unknown_routes(self):
        resp, _ = self.request("GET", "/api/nope", token=True)
        self.assertEqual(resp.status, 404)
        resp, _ = self.request("POST", "/api/nope", token=True)
        self.assertEqual(resp.status, 404)
        resp, _ = self.request("GET", "/nope")
        self.assertEqual(resp.status, 404)


class PeerUidTests(unittest.TestCase):
    HEAD = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"

    @unittest.skipUnless(sys.byteorder == "little", "/proc writes addresses in host byte order")
    def test_address_format(self):
        self.assertEqual(server_mod._proc_net_address("127.0.0.1"), "0100007F")
        self.assertEqual(server_mod._proc_net_address("::ffff:127.0.0.1"),
                         "0000000000000000FFFF00000100007F")

    @unittest.skipUnless(sys.byteorder == "little", "/proc writes addresses in host byte order")
    def test_finds_the_client_end(self):
        tcp = self.HEAD + (
            "   0: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 1 1\n"
            "   1: 0100007F:1F90 0100007F:C350 01 00000000:00000000 00:00000000 00000000  1000        0 2 1\n"
            "   2: 0100007F:C350 0100007F:1F90 01 00000000:00000000 00:00000000 00000000  1001        0 3 1\n"
            "   3: 0200007F:C351 0100007F:1F90 01 00000000:00000000 00:00000000 00000000  1002        0 4 1\n")
        tcp6 = self.HEAD + (
            "   0: 0000000000000000FFFF00000100007F:C352 0000000000000000FFFF00000100007F:1F90 01 "
            "00000000:00000000 00:00000000 00000000  1003        0 5 1\n")
        read = {"tcp": tcp, "tcp6": tcp6}.__getitem__
        server = ("127.0.0.1", 0x1F90)
        self.assertEqual(server_mod.peer_uid(("127.0.0.1", 0xC350), server, read), 1001)
        self.assertEqual(server_mod.peer_uid(("127.0.0.1", 0xC352), server, read), 1003)
        # Same ports but another local address (127.0.0.2): not this connection.
        self.assertIsNone(server_mod.peer_uid(("127.0.0.1", 0xC351), server, read))
        self.assertIsNone(server_mod.peer_uid(("127.0.0.1", 0xC353), server, read))

    def test_read_errors_mean_unknown(self):
        def read(name):
            raise FileNotFoundError(name)
        self.assertIsNone(server_mod.peer_uid(("127.0.0.1", 50000), ("127.0.0.1", 8080), read))


class LaunchCodeTests(unittest.TestCase):
    def setUp(self):
        self.app = PanelApp(None, None, None, None)

    def test_single_use(self):
        code = self.app.issue_launch_code()
        self.assertTrue(self.app.redeem_launch_code(code))
        self.assertFalse(self.app.redeem_launch_code(code))
        for bad in ("", None, "x", code + "x", code[:-1]):
            self.assertFalse(self.app.redeem_launch_code(bad))

    def test_expiry(self):
        t = [1000.0]
        with mock.patch.object(server_mod.time, "monotonic", side_effect=lambda: t[0]):
            code = self.app.issue_launch_code(ttl=120)
            other = self.app.issue_launch_code(ttl=120)
            t[0] += 119
            self.assertTrue(self.app.redeem_launch_code(code))
            t[0] += 1
            self.assertFalse(self.app.redeem_launch_code(other))
            # An expired code is dropped as well, not kept around.
            self.assertEqual(self.app._launch_codes, {})
        self.assertEqual(server_mod.LAUNCH_CODE_TTL, 120)
        self.assertFalse(self.app.redeem_launch_code(self.app.issue_launch_code(ttl=0)))

    def test_outstanding_codes_are_bounded(self):
        codes = [self.app.issue_launch_code() for _ in range(server_mod.MAX_LAUNCH_CODES + 5)]
        self.assertEqual(len(self.app._launch_codes), server_mod.MAX_LAUNCH_CODES)
        self.assertFalse(self.app.redeem_launch_code(codes[0]))  # the oldest made room
        self.assertTrue(self.app.redeem_launch_code(codes[-1]))

    def test_codes_are_unique_and_url_safe(self):
        codes = {self.app.issue_launch_code() for _ in range(20)}
        self.assertEqual(len(codes), 20)
        for c in codes:
            self.assertRegex(c, r"^[A-Za-z0-9_-]{24}$")

    def test_thread_safe_single_use(self):
        for _ in range(20):
            code = self.app.issue_launch_code()
            barrier = threading.Barrier(8)
            wins = []

            def redeem():
                barrier.wait()
                wins.append(self.app.redeem_launch_code(code))

            threads = [threading.Thread(target=redeem) for _ in range(8)]
            for th in threads:
                th.start()
            for th in threads:
                th.join(10)
            self.assertEqual(sorted(wins), [False] * 7 + [True])


class ExclusiveBindTests(unittest.TestCase):
    """On Windows the server owns its port with SO_EXCLUSIVEADDRUSE instead of SO_REUSEADDR."""

    def bind_with(self, windows):
        sock = mock.MagicMock()
        sock.getsockname.return_value = ("127.0.0.1", 54321)
        with mock.patch.object(server_mod, "_WINDOWS", windows):
            httpd = PanelHTTPServer(("127.0.0.1", 0), server_mod.Handler, bind_and_activate=False)
            real = httpd.socket
            httpd.socket = sock
            try:
                httpd.server_bind()
            finally:
                real.close()
        return httpd, sock

    def test_windows_branch(self):
        httpd, sock = self.bind_with(True)
        self.assertFalse(httpd.allow_reuse_address)
        calls = [c for c in sock.mock_calls if c[0] in ("setsockopt", "bind")]
        self.assertEqual(calls[0], mock.call.setsockopt(socket.SOL_SOCKET, server_mod.SO_EXCLUSIVEADDRUSE, 1))
        self.assertEqual(calls[-1], mock.call.bind(("127.0.0.1", 0)))
        for c in calls:
            if c[0] == "setsockopt":
                self.assertNotEqual(c[1][1], socket.SO_REUSEADDR)
        self.assertEqual(httpd.server_port, 54321)
        self.assertEqual(httpd.server_name, "127.0.0.1")
        # The Windows headers define SO_EXCLUSIVEADDRUSE as ~SO_REUSEADDR.
        self.assertEqual(server_mod.SO_EXCLUSIVEADDRUSE, getattr(socket, "SO_EXCLUSIVEADDRUSE", ~4))

    @unittest.skipIf(os.name == "nt", "checks the POSIX branch")
    def test_posix_branch(self):
        httpd, sock = self.bind_with(False)
        self.assertTrue(httpd.allow_reuse_address)
        opts = [c[1][1] for c in sock.mock_calls if c[0] == "setsockopt"]
        self.assertNotIn(server_mod.SO_EXCLUSIVEADDRUSE, opts)

    def test_class_setting_matches_platform(self):
        self.assertEqual(PanelHTTPServer.allow_reuse_address, os.name != "nt")


if __name__ == "__main__":
    unittest.main()

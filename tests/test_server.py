import copy
import csv
import datetime
import http.client
import io
import json
import os
import socket
import sqlite3
import stat
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import quote

import _util  # noqa: F401

from scpanel import __version__, analytics, model
from scpanel import config as config_mod
from scpanel import server as server_mod
from scpanel.collector import Collector
from scpanel.config import ConfigStore
from scpanel.demo import FakeSco
from scpanel.logs import IDLE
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
        cls.app.close()
        cls.collector.stop()
        cls.store.close()
        cls.tmp.cleanup()

    def cookie_name(self):
        return "scpanel_t_%d" % self.port

    def request(self, method, path, token=False, cookie=False, host=None, body=None, headers=None, raw=None):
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
        body = raw if raw is not None else body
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
            resp, _ = self.request("GET", "/static/js/main.js",
                                   headers={"Cookie": "%s=%s" % (name, self.app.cookie_secret)})
            self.assertEqual(resp.status, 401, name)
        # Another instance's cookie next to ours does not get in the way.
        resp, _ = self.request("GET", "/static/js/main.js", headers={"Cookie": "scpanel_t_1=other; %s=%s" % (
            self.cookie_name(), self.app.cookie_secret)})
        self.assertEqual(resp.status, 200)

    def test_malformed_foreign_cookies(self):
        own = "%s=%s" % (self.cookie_name(), self.app.cookie_secret)
        for foreign in FOREIGN_COOKIES:
            for header in ("%s; %s" % (foreign, own), "%s; %s" % (own, foreign)):
                for path in ("/static/js/main.js", "/", "/api/export?what=users&fmt=json"):
                    resp, _ = self.request("GET", path, headers={"Cookie": header})
                    self.assertEqual(resp.status, 200, (header, path))
            resp, _ = self.request("GET", "/static/js/main.js", headers={"Cookie": foreign})
            self.assertEqual(resp.status, 401, foreign)
        resp, _ = self.request("GET", "/static/js/main.js", headers={"Cookie": '%s="%s"' % (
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

    def test_snapshot_that_has_not_changed(self):
        self.collector.run_cycle(backfill="skip")
        snap = self.get_json("/api/snapshot")
        same = self.get_json("/api/snapshot?since=%r" % snap["generated_at"])
        self.assertEqual(same, {"unchanged": True, "generated_at": snap["generated_at"]})
        for since in ("", "0", "nan", "x", "%r" % (snap["generated_at"] + .5)):
            self.assertEqual(self.get_json("/api/snapshot?since=" + since)["generated_at"], snap["generated_at"], since)
        # JavaScript writes a whole number without its decimals.
        with mock.patch.object(self.collector, "snapshot", return_value=dict(snap, generated_at=1796675400.0)):
            self.assertEqual(self.get_json("/api/snapshot?since=1796675400")["unchanged"], True)

    def test_a_collection_that_stopped_is_news(self):
        self.collector.run_cycle(backfill="skip")
        snap = self.get_json("/api/snapshot")
        since = "/api/snapshot?since=%r" % snap["generated_at"]
        self.assertEqual((snap["stopped"], self.get_json(since).get("unchanged")), (False, True))
        status = self.get_json("/api/summary")
        with mock.patch.object(self.collector, "clock", return_value=snap["generated_at"] + 3600):
            late = self.get_json(since)
            self.assertEqual((late["generated_at"], late["stopped"]), (snap["generated_at"], True))
            self.assertTrue(all(s["stale"] for s in late["sources"].values()))
            self.assertEqual(self.get_json("/api/summary")["status"], "stale")
        # A round that failed says why at once, not only after a while.
        with mock.patch.object(self.collector, "_round", side_effect=sqlite3.OperationalError("disk I/O error")):
            self.assertRaises(sqlite3.OperationalError, self.collector.run_cycle)
        late, after = self.get_json(since), self.get_json("/api/summary")
        self.assertEqual((late["alerts"][0]["kind"], late["alerts"][0]["body"]),
                         ("collect_error", "磁盘读写出错。页面上是之前取到的数。"))
        self.assertEqual((status["status"], after["status"], after["alerts"]), ("ok", "stale", status["alerts"] + 1))
        self.collector.run_cycle(backfill="skip")
        self.assertEqual(self.get_json("/api/summary")["status"], "ok")

    def test_snapshot_carries_the_settings_of_the_page(self):
        self.cfg.update({"ui": {}})
        snap = self.get_json("/api/snapshot")
        self.assertEqual((snap["config"]["ui"], snap["config"]["logs_enabled"]), ({}, True))
        self.request("POST", "/api/config", token=True, body={"ui": {"theme": "dark"}})
        again = self.get_json("/api/snapshot")
        self.assertEqual((again["generated_at"], again["config"]["ui"]), (snap["generated_at"], {"theme": "dark"}))
        self.assertNotIn("ui", self.collector.snapshot()["config"])
        self.cfg.update({"ui": {}})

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
        for path in ("/api/snapshot?c=%s" % code, "/static/js/main.js?c=%s" % code):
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

    def test_cards_that_do_nothing_do_not_raise_the_menu_bar_alert(self):
        from scpanel.desktop import core
        snap = copy.deepcopy(self.collector.snapshot())
        idle = {"kind": "gpu_idle", "level": "warn", "title": "有卡没在算", "body": "x", "job": "pt-a"}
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
        p = h["points"][-1]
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

    def test_jobs_have_their_project(self):
        projects = {p["id"] for p in self.get_json("/api/snapshot")["projects"]}
        for scope in ("active", "recent"):
            jobs = self.get_json("/api/jobs?scope=" + scope)["jobs"]
            self.assertTrue({j["project"] for j in jobs if j["mine"]} <= projects, scope)
            self.assertEqual({j["project"] for j in jobs if not j["mine"]}, {None}, scope)
        mine = next(j for j in self.collector.snapshot()["jobs"] if j["mine"])
        self.assertEqual(self.get_json("/api/job?name=" + mine["name"])["job"]["project"], mine["project"])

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

    # ---------------------------------------------------------- statistics

    def table(self, answer):
        return [dict(zip(answer["fields"], row)) for row in answer["rows"]]

    def test_runs(self):
        mine = self.get_json("/api/runs")
        self.assertEqual(set(mine), {"now", "from", "to", "scope", "fields", "rows", "waves", "projects", "truncated"})
        self.assertEqual((mine["scope"], mine["to"] - mine["from"], mine["truncated"]), ("mine", 86400, False))
        self.assertNotIn("user", mine["fields"])
        every = self.get_json("/api/runs?scope=all&hours=24")
        self.assertEqual(every["fields"], list(analytics.RUN_FIELDS))
        rows = self.table(every)
        self.assertEqual({r["key"] for r in rows if r["user"] == self.cfg.get()["user_name"]},
                         {r["key"] for r in self.table(mine)})
        self.assertGreater(len(rows), len(mine["rows"]))
        self.assertTrue({r["project"] for r in rows if r["project"]} <= {p["id"] for p in every["projects"]})

    def test_others_may_be_hidden(self):
        me = self.cfg.get()["user_name"]
        self.cfg.update({"show_other_users": False})
        try:
            rows = self.table(self.get_json("/api/runs?scope=all"))
            self.assertEqual({r["user"] for r in rows}, {me})
            theirs = next(j for j in self.collector.snapshot()["jobs"] if not j["mine"])
            resp, _ = self.request("GET", "/api/job/history?key=" + quote(model.job_key(theirs)), token=True)
            self.assertEqual(resp.status, 404)
        finally:
            self.cfg.update({"show_other_users": True})

    def test_series(self):
        for by in ("project", "cluster", "quota"):
            out = self.get_json("/api/series?hours=6&by=" + by)
            self.assertEqual(set(out), {"now", "from", "to", "step", "by", "scope", "t", "groups", "queued"})
            self.assertEqual((out["by"], out["scope"], out["step"], out["t"][-1]), (by, "mine", 60, out["now"]))
            self.assertTrue(out["groups"])
            for g in out["groups"]:
                self.assertEqual((set(g), len(g["values"])), ({"id", "name", "slot", "values"}, len(out["t"])))
        every = self.get_json("/api/series?hours=6&by=cluster&scope=all")
        self.assertEqual(every["scope"], "all")
        resp, data = self.request("GET", "/api/series?by=project&scope=all", token=True)
        self.assertEqual(resp.status, 400)
        self.assertIn("mine", json.loads(data)["error"])

    def test_usage_and_report(self):
        out = self.get_json("/api/usage?days=3")
        self.assertEqual((out["days"], len(out["daily"]), out["today"]), (3, 3, out["daily"][-1]["day"]))
        self.assertTrue({"coverage_from", "projects", "hours", "totals", "previous"} <= set(out))
        report = self.get_json("/api/report?days=3")
        self.assertEqual((set(report), report["days"]), ({"days", "from", "to", "markdown"}, 3))
        self.assertTrue(report["markdown"].startswith("# 算力小结"))
        for u in self.collector.snapshot()["users"]:
            self.assertNotIn(u["user"], report["markdown"])

    def test_usage_and_report_of_other_days(self):
        """A month, or the days between two dates, both of them included."""
        today = datetime.date.fromisoformat(self.get_json("/api/usage?days=1")["today"])
        first, last = [(today - datetime.timedelta(n)).isoformat() for n in (5, 3)]
        month = today.isoformat()[:7]
        for path in ("usage", "report"):
            some = self.get_json("/api/%s?from=%s&to=%s" % (path, first, last))
            self.assertEqual((some["days"], [datetime.date.fromtimestamp(some[k]).isoformat() for k in ("from", "to")]),
                             (3, [first, last]))
            self.assertEqual(self.get_json("/api/%s?month=%s" % (path, month))["days"], today.day)
            for words in ("month=2026-13", "month=x", "month=2099-01", "from=" + first, "to=" + last,
                          "from=%s&to=%s" % (last, first), "from=2020-01-01&to=" + last, "from=x&to=y"):
                resp, data = self.request("GET", "/api/%s?%s" % (path, words), token=True)
                self.assertEqual((resp.status, bool(json.loads(data)["error"])), (400, True), (path, words))
            for words in ("month=9999-12", "month=2099-01", "from=9999-12-31&to=9999-12-31"):  # no day comes after the first
                resp, data = self.request("GET", "/api/%s?%s" % (path, words), token=True)
                self.assertEqual((resp.status, json.loads(data)["error"]), (400, "这些天还没到"), (path, words))
            for words in ("month=", "from=&to="):  # an empty field of a form asks for nothing
                self.assertEqual(self.get_json("/api/%s?days=2&%s" % (path, words))["days"], 2, (path, words))

    def test_spot_and_forecast(self):
        out = self.get_json("/api/spot")
        self.assertEqual((set(out), out["hours"]), ({"hours", "now", "clusters", "waves", "submit"}, 72))
        for c in out["clusters"]:
            self.assertIn("first_day_h", c)
        named = [c for c in out["clusters"] if c["name"] == out["submit"]["cluster"]][0]
        self.assertEqual(named["first_day_h"], max(c["first_day_h"] or 0 for c in out["clusters"]))
        ahead = self.get_json("/api/forecast")
        self.assertEqual(set(ahead), {"now", "jobs", "whatif", "supply"})
        self.assertTrue(ahead["whatif"])

    def test_matrix(self):
        self.collector.gpu.run_round()
        out = self.get_json("/api/gpu/matrix")
        self.assertEqual(set(out), {"now", "from", "step", "n", "cards"})
        self.assertGreaterEqual(out["n"] * out["step"], 6 * 3600)
        self.assertTrue(all(len(c["util"]) == len(c["mem"]) == out["n"] and c["ended"] is None for c in out["cards"]))
        snap = self.collector.snapshot()
        # A job that is being recovered or stopped still has its cards. A part of a card (MIG) has a row once it was read,
        # and that is not so where nothing can be read, or before its turn has come.
        read = {key for _, _, key, _ in analytics.by_card(self.store.gpu_samples_since(0))}
        held = sum(j["gpus"] + (j["mig"] if model.job_key(j) in read else 0) for j in snap["jobs"] if j["mine"] and j["started"])
        self.assertEqual(len(out["cards"]), held)
        # One that is over counts when the panel has looked at its cards.
        since = snap["generated_at"] - 3e4
        over = next(j for j in snap["recent"] if j["mine"] and j["started"] and (j["completed"] or 0) > since)
        key = model.job_key(over)
        self.store.add_gpu_samples(over["completed"] - 60, [(key + "|w0", 0, key, 70, 50, 60, 500)])
        ended = self.get_json("/api/gpu/matrix?hours=24&all=1")["cards"]
        self.assertEqual((len(ended), [c["job"] for c in ended if c["ended"]]), (held + 1, [over["name"]]))
        # What only the page of the cards needs has to be asked for.
        more = self.get_json("/api/gpu/matrix?more=1")
        self.assertEqual(len(more["cards"]), held)
        self.assertLess(set(out["cards"][0]), set(more["cards"][0]))

    def test_one_figure_everywhere(self):
        """What several pages show is the same number, whichever endpoint it comes from."""
        self.collector.gpu.run_round()
        self.collector.rebuild_snapshot()
        snap = self.collector.snapshot()
        mine, all_, me = snap["summary"]["mine"], snap["summary"]["ws"], self.cfg.get()["user_name"]
        cards = self.get_json("/api/gpu/matrix")["cards"]
        spot = {c["name"]: c for c in self.get_json("/api/spot")["clusters"]}
        self.assertGreater(mine["running_gpus"], 50)
        for scope, block in (("mine", mine), ("all", all_)):
            last = self.get_json("/api/series?by=cluster&scope=" + scope)
            self.assertEqual((sum(g["values"][-1] for g in last["groups"]), last["queued"][-1]),
                             (block["running_gpus"], block["queued_gpus"]), scope)
            runs = self.table(self.get_json("/api/runs?hours=1&scope=" + scope))
            self.assertEqual(sum(r["gpus"] for r in runs if r["started"] and r["ended"] is None), block["running_gpus"])
        self.assertEqual(sum(1 for c in cards if c["gpus"]), mine["running_gpus"])
        self.assertEqual(sum(p["running_gpus"] for p in snap["projects"]), mine["running_gpus"])
        self.assertEqual(snap["node_mix"]["running"]["gpus"], mine["running_gpus"])
        self.assertEqual(next(u["running_gpus"] for u in snap["users"] if u["user"] == me), mine["running_gpus"])
        for c in snap["clusters"]:
            if c["name"] in spot:
                self.assertEqual((spot[c["name"]]["running_gpus"], spot[c["name"]]["queued_gpus"]),
                                 (c["running_gpus"], c["queued_gpus"]), c["name"])
        # The notice about cards that do nothing counts those that the wall marks.
        idle = [c for c in cards if c["state"] in ("idle", "stall")]
        told = [i["metric"] for i in snap["insights"] if i["kind"] == "idle_cards"]
        self.assertEqual(told, ["%d 张" % len(idle)] if idle else [])

    def test_job_history(self):
        me = self.cfg.get()["user_name"]
        job = next(j for j in self.collector.snapshot()["recent"] if j["mine"])
        out = self.get_json("/api/job/history?key=" + quote(model.job_key(job)))
        self.assertEqual(set(out), {"job", "cards", "events", "siblings"})
        self.assertEqual({k: out["job"][k] for k in ("name", "uid", "user", "project")},
                         {"name": job["name"], "uid": job["uid"], "user": me, "project": job["project"]})
        self.assertIn(model.job_key(job), [r["key"] for r in self.table(out["siblings"])])
        for key in ("", "pt-demo", ":x", "../a:b", "pt-a:b%0A", "pt-a:" + "b" * 101, "--debug:x"):
            resp, data = self.request("GET", "/api/job/history?key=" + key, token=True)
            self.assertEqual((resp.status, json.loads(data)["error"]), (400, "key 要写成任务名、冒号和 uid，例如 pt-demo0001:1a2b3c"), key)
        resp, _ = self.request("GET", "/api/job/history?key=pt-nothing1:u1", token=True)
        self.assertEqual(resp.status, 404)

    def test_how_far_back(self):
        days = self.cfg.get()["retention_days"]
        for hours, want in (("99999", days * 24), ("0", 1), ("-5", 1), ("x", None), ("", None)):
            for path, usual, seen in (("runs", 24, lambda a: (a["to"] - a["from"]) / 3600.0),
                                      ("series", 24, lambda a: (a["to"] - a["from"]) / 3600.0),
                                      ("spot", 72, lambda a: a["hours"]), ("history", 24, lambda a: a["hours"])):
                got = seen(self.get_json("/api/%s?hours=%s" % (path, hours)))
                self.assertAlmostEqual(got, want or usual, delta=.2, msg=(path, hours))
        for n, want in (("9999", 400), ("0", 1), ("", 14)):
            self.assertEqual(self.get_json("/api/usage?days=" + n)["days"], want)
        self.assertEqual(self.get_json("/api/report?days=9999")["days"], 400)

    def test_arguments_that_make_no_sense(self):
        for path in ("runs?scope=ours", "series?by=user", "series?scope=x", "gpu/matrix?all=yes", "gpu/matrix?more=2",
                     "jobs?scope=mine"):
            resp, data = self.request("GET", "/api/" + path, token=True)
            self.assertEqual(resp.status, 400, path)
            self.assertIn("只能是", json.loads(data)["error"])

    def test_statistics_need_the_token(self):
        for path in ("runs", "series", "usage", "spot", "forecast", "report", "gpu/matrix", "job/history", "logs/read"):
            self.assertEqual(self.request("GET", "/api/" + path)[0].status, 401, path)
        for path in ("logs/open", "logs/close"):
            self.assertEqual(self.request("POST", "/api/" + path, cookie=True, body={"name": "pt-a"})[0].status, 403, path)

    def test_new_rules_show_in_the_next_answer(self):
        rules = self.cfg.get()["projects"]
        self.assertGreater(len(self.get_json("/api/runs")["projects"]), 1)
        body = {"projects": [{"id": "all", "name": "全部", "prefixes": sorted({p for r in rules for p in r["prefixes"]})}]}
        with mock.patch.object(self.collector, "wake"):
            resp, data = self.request("POST", "/api/config", token=True, body=body)
            self.assertEqual(resp.status, 200, data)
            for answer in (self.get_json("/api/runs"), self.get_json("/api/snapshot")):
                self.assertIn("all", [p["id"] for p in answer["projects"]])
                self.assertNotIn(rules[0]["id"], [p["id"] for p in answer["projects"]])
            self.request("POST", "/api/config", token=True, body={"projects": rules})
        self.assertIn(rules[0]["id"], [p["id"] for p in self.get_json("/api/runs")["projects"]])

    # ---------------------------------------------------------------- logs

    def post(self, path, body):
        resp, data = self.request("POST", path, token=True, body=body)
        return resp.status, json.loads(data)

    def test_logs(self):
        jobs = self.collector.snapshot()["jobs"]
        mine = [j for j in jobs if j["mine"] and j["phase"] == "running"]
        status, opened = self.post("/api/logs/open", {"name": mine[0]["name"]})
        self.assertEqual((status, set(opened), opened["name"]), (200, {"id", "name", "state", "until"}, mine[0]["name"]))
        lines, after, deadline = [], 0, time.monotonic() + 20
        while not lines and time.monotonic() < deadline:
            out = self.get_json("/api/logs/read?id=%s&after=%d" % (opened["id"], after))
            self.assertEqual(set(out), {"id", "state", "error", "until", "first", "next", "lines", "dropped", "partial"})
            lines, after = lines + out["lines"], out["next"]
            time.sleep(.02)
        self.assertGreater(len(lines), 5)
        # At most two at a time, and only my own. The reader of the one that had to go hears why.
        for job in mine[1:3]:
            self.assertEqual(self.post("/api/logs/open", {"name": job["name"]})[0], 200)
        gone = self.get_json("/api/logs/read?id=%s&after=%d" % (opened["id"], after))
        self.assertEqual((gone["state"], gone["lines"], gone["next"]), ("closed", [], after))
        self.assertIn("又打开了别的日志", gone["error"])
        theirs = next(j for j in jobs if not j["mine"] and j["phase"] == "running")
        self.assertEqual(self.post("/api/logs/open", {"name": theirs["name"]})[0], 404)
        for body in ({}, {"name": 5}, {"name": "../x"}, ["pt-a"]):
            self.assertEqual(self.post("/api/logs/open", body)[0], 400, body)
        opened = self.post("/api/logs/open", {"name": mine[1]["name"]})[1]
        self.assertEqual(self.post("/api/logs/close", {"id": opened["id"]}), (200, {"ok": True}))
        resp, data = self.request("GET", "/api/logs/read?id=%s" % opened["id"], token=True)
        self.assertEqual((resp.status, json.loads(data)["kind"]), (404, "closed"))
        self.assertEqual(self.post("/api/logs/close", None)[0], 200)
        # Switched off: what is open is closed at once.
        with mock.patch.object(self.collector, "wake"):
            self.post("/api/config", {"logs": {"enabled": False}})
            self.assertEqual(self.app.logs._sessions, {})
            status, refused = self.post("/api/logs/open", {"name": mine[0]["name"]})
            self.assertEqual((status, refused["kind"]), (409, "disabled"))
            self.assertEqual(self.get_json("/api/snapshot")["config"]["logs_enabled"], False)
            self.post("/api/config", {"logs": {"enabled": True}})

    def test_logs_that_nobody_asks_for_any_more(self):
        name = next(j["name"] for j in self.collector.snapshot()["jobs"] if j["mine"] and j["phase"] == "running")
        account = self.cfg.get()["user_name"]
        with mock.patch.object(self.collector, "wake"):
            for user in ("L900000009", account):  # another account: what is open is closed at once
                self.assertEqual(self.post("/api/logs/open", {"name": name})[0], 200)
                self.assertEqual(self.post("/api/config", {"user_name": user})[0], 200)
                self.assertEqual(self.app.logs._sessions, {}, user)
        now = [0.0]
        app = PanelApp(self.cfg, self.store, self.collector, self.sco)
        self.addCleanup(app.close)
        app.logs.clock = lambda: now[0]
        app.logs.open(name)
        for now[0], left in ((IDLE - 1, 1), (IDLE, 0)):  # and what nobody reads after the next round
            self.collector.on_round()
            self.assertEqual(len(app.logs._sessions), left)

    def test_log_of_a_run_that_is_over(self):
        snap = self.collector.snapshot()
        name = next(j["name"] for j in snap["jobs"] if j["mine"] and j["phase"] == "running")
        opened = self.post("/api/logs/open", {"name": name})[1]
        path, deadline = "/api/logs/read?id=%s" % opened["id"], time.monotonic() + 20
        while not self.get_json(path)["lines"] and time.monotonic() < deadline:
            time.sleep(.02)
        over = dict(snap, jobs=[j for j in snap["jobs"] if j["name"] != name])
        with mock.patch.object(self.collector, "snapshot", lambda: over):
            self.post("/api/logs/close", {"id": opened["id"]})
            self.collector.on_round()
            status, opened = self.post("/api/logs/open", {"name": name})
            self.assertEqual((status, opened["state"]), (200, "ended"))
            out = self.get_json("/api/logs/read?id=%s" % opened["id"])
        self.assertEqual((out["state"], len(out["lines"]), out["error"]), ("ended", 200, None))
        self.assertAlmostEqual(out["until"], time.time(), delta=60)
        self.assertEqual(out["until"], opened["until"])

    def other_store(self):
        """An empty store in the place of the usual one, for this test."""
        store = Store(":memory:")
        self.addCleanup(store.close)
        patch = mock.patch.object(self.app, "store", store)
        patch.start()
        self.addCleanup(patch.stop)
        return store

    def test_a_long_history_is_thinned_out(self):
        store, now = self.other_store(), time.time()
        with store._writing() as db:
            db.executemany("INSERT INTO history (t, data) VALUES (?, ?)", [
                (now - 30 * i, json.dumps({"t": now - 30 * i, "ws": {"rg": i}})) for i in range(6000)])
        for hours, most, least in ((24, 600, 590), (48, 600, 590), (1, 120, 110)):
            points = self.get_json("/api/history?hours=%d" % hours)["points"]
            self.assertTrue(least <= len(points) <= most, (hours, len(points)))
            self.assertEqual(points[-1], {"t": now, "ws": {"rg": 0}})  # the newest one is always there
            self.assertEqual([p["t"] for p in points], sorted({p["t"] for p in points}))

    def test_events(self):
        events = self.get_json("/api/events?after=0&limit=5")["events"]
        self.assertLessEqual(len(events), 5)
        if events:
            self.assertEqual(set(events[0]), {"id", "t", "level", "kind", "title", "body", "job"})
            later = self.get_json("/api/events?after=%d" % events[-1]["id"])["events"]
            self.assertTrue(all(e["id"] > events[-1]["id"] for e in later))

    def test_events_back_in_time(self):
        store = self.other_store()
        for i in range(10):
            store.add_event(1000 + i, "info", "job_running", "第 %d 件" % i, job="pt-demo0001")
        rows = {e["id"]: e for e in self.get_json("/api/events")["events"]}
        self.assertEqual(len(rows), 10)

        def before(value, more=""):
            events = self.get_json("/api/events?before=%s%s" % (value, more))["events"]
            self.assertEqual(events, [rows[e["id"]] for e in events])  # the same rows as going forward
            return [e["id"] for e in events]

        newest = max(rows)
        self.assertEqual(before(newest, "&limit=3"), [newest - 1, newest - 2, newest - 3])
        self.assertEqual(before(newest - 3, "&limit=500"), list(range(newest - 4, newest - 10, -1)))
        for none in (min(rows), 0, -5, "-" + "9" * 30):
            self.assertEqual(before(none), [])
        for nonsense in ("abc", "1e3", "9" * 30, "%00", "1;DROP"):  # as in every address: what is no number does not count
            self.assertEqual(before(nonsense, "&limit=2"), [newest, newest - 1], nonsense)
        for both in ("before=5&after=0", "after=5&before=5", "before=x&after=y"):
            resp, data = self.request("GET", "/api/events?" + both, token=True)
            self.assertEqual((resp.status, json.loads(data)["error"]), (400, "after 和 before 只能用一个"))

    def test_events_without_the_runs(self):
        """What the panel says of itself is one in a hundred: the page must not read all others to find it."""
        store = self.other_store()
        kinds = ["job_failed", "source_error", "job_running", "jobless", "afs_high", "job_finished", "source_recovered"]
        ids = [store.add_event(1000 + i, "info", kind, kind) for i, kind in enumerate(kinds * 3)]
        own = [e["id"] for e in self.get_json("/api/events?limit=500")["events"] if not e["kind"].startswith("job_")]
        self.assertEqual((len(ids), len(own)), (21, 12))

        def asked(args):
            d = self.get_json("/api/events?" + args)
            self.assertEqual(set(d), {"events", "more"})
            return [e["id"] for e in d["events"]], d["more"]
        self.assertEqual(asked("runs=0"), (own, False))
        self.assertEqual(asked("runs=0&limit=12"), (own, False))
        self.assertEqual(asked("runs=0&limit=11"), (own[:11], True))
        self.assertEqual(asked("runs=0&limit=5&after=%d" % own[2]), (own[3:8], True))
        self.assertEqual(asked("runs=0&limit=5&before=%d" % own[5]), (own[4::-1], False))
        self.assertEqual(asked("runs=0&limit=4&before=%d" % own[5]), (own[4:0:-1], True))
        self.assertEqual([more for _, more in (asked("limit=20"), asked("limit=21"), asked("runs=1&limit=3"),
                                               asked("before=0"))], [True, False, True, False])

    def test_errors_are_for_people(self):
        """In Chinese, and with what would be right."""
        def said(method, path, status, **kw):
            resp, data = self.request(method, path, **dict({"token": True}, **kw))
            text = json.loads(data)["error"]
            self.assertEqual(resp.status, status, (path, text))
            self.assertRegex(text, "[\u4e00-\u9fff]")
            return text
        self.assertEqual(said("GET", "/api/none", 404), "没有这个地址")
        self.assertEqual(said("POST", "/api/none", 404), "没有这个地址")
        self.assertEqual(said("GET", "/api/job?name=A_b", 400), "任务名不对，只能有小写字母、数字和连字符")
        self.assertEqual(said("GET", "/api/export?fmt=xml", 400), "fmt 只能是 csv 或 json")
        self.assertEqual(said("GET", "/api/export?what=all", 400), "what 只能是 active、recent、users 或 clusters")
        self.assertEqual(said("GET", "/api/events?runs=no", 400), "runs 只能是 1 或 0")
        self.assertEqual(said("POST", "/api/config", 400, body=[1]), "设置的格式不对，应该是一组名字和值")
        self.assertEqual(said("POST", "/api/logs/open", 400, body={"name": 3}), "任务名不对，只能有小写字母、数字和连字符")
        self.assertEqual(said("GET", "/api/snapshot", 401, token=False), "要从应用菜单或命令行打印的链接打开面板")
        self.assertEqual(said("GET", "/api/snapshot", 403, host="example.com"), "不让从这个地址访问面板")
        self.assertEqual(said("POST", "/api/refresh", 403, headers={"Origin": "http://example.com"}), "不让别的网页改面板")
        # By this word the page knows that its token is out of date.
        self.assertIn("Token", said("POST", "/api/refresh", 403, token=False))
        self.assertEqual(said("POST", "/api/config", 413, headers={"Content-Length": "70000"}), "请求太大，最多 64 KB")

    def test_what_was_lent(self):
        store, now, me = self.other_store(), time.time(), self.cfg.get()["user_name"]
        self.assertEqual({k: v for k, v in self.get_json("/api/pool/history").items() if k in ("coverage_from", "pairs", "hours")},
                         {"coverage_from": None, "pairs": [], "hours": 24})

        def run(name, user=me, gpus=1):
            return {"name": name, "uid": "u", "user": user, "phase": "running", "gpus": gpus, "created": now - 90000,
                    "started": now - 90000, "updated": now}

        store.upsert_jobs([run("pt-1", gpus=2), run("pt-2"), run("pt-3", "L900000002"), run("pt-4")])
        store.kv_set("ws:pool_lines", {"line-x": "longctx", "line-y": "gone"})
        store.add_lending([("", "", "", now - 36000, now, 1)] + [
            (job, owner, line, now - 7200, now - 3600, 0) for job, owner, line in (
                ("pt-1", "agent", "rm"), ("pt-2", "rm", "line-x"), ("pt-3", "agent", "rm"), ("pt-4", "line-y", "agent"))])
        got = self.get_json("/api/pool/history?hours=12")
        self.assertEqual((got["hours"], got["coverage_from"]), (12, now - 36000))
        self.assertLess(abs(got["now"] - now), 30)
        # The lines of the snapshot by their projects, one without a file by what it was, and one whose project is
        # gone by its own name. Cards of others never count.
        self.assertEqual([(p["from"], p["to"], p["gpu_hours"]) for p in got["pairs"]],
                         [("agent", "rm", 2.0), ("line-y", "agent", 1.0), ("rm", "longctx", 1.0)])
        self.assertEqual({len(p["course"]) for p in got["pairs"]}, {48})
        self.assertEqual(self.get_json("/api/pool/history?hours=1")["pairs"], [])
        with mock.patch.object(self.collector, "snapshot", lambda: dict(self.collector._snapshot, pool=None)):
            self.assertEqual(len(self.get_json("/api/pool/history")["pairs"]), 3)
        for nonsense in ("hours=x", "hours=-1", "hours=1e9", "hours=99999999999"):
            self.assertIn(self.get_json("/api/pool/history?" + nonsense)["hours"], (24, 1, 336))

    def test_config_get_and_post(self):
        cfg = self.get_json("/api/config")
        self.assertEqual(cfg["workspace"], "demo-ws")
        resp, data = self.request("POST", "/api/config", token=True, body={"poll_seconds": 5})
        self.assertEqual(resp.status, 400)
        self.assertTrue(json.loads(data)["error"].startswith(config_mod._LABELS["poll_seconds"]))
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

    def test_what_makes_no_sense(self):
        """A mistake of the client is answered as one, and leaves nothing behind."""
        def post(body):
            resp, data = self.request("POST", "/api/config", token=True, headers={"Content-Length": str(len(body))},
                                      raw=body)
            return resp.status, json.loads(data)["error"]
        before = self.cfg.get()
        for body in (b"[" * 60000, b'{"ui": ' + b"[" * 60000, b"{", b"\xff"):
            self.assertEqual(post(body), (400, "请求体不是合法的 JSON"))
        half = b'"x\\ud83d"'
        for body in (b'{"projects": [{"name": %s, "prefixes": ["agent-"]}]}' % half, b'{"ui": {"note": %s}}' % half,
                     b'{"aoss": {"credentials_file": %s}}' % half, b'{%s: 1}' % half,
                     b'{"poll_seconds": "%s"}' % (b"9" * 5000), b'{"notify": {"queue_long_minutes": "%s"}}' % (b"9" * 5000),
                     b'{"ui": {"n": %s}}' % (b"9" * 5000)):
            status, error = post(body)
            self.assertEqual((status, bool(error)), (400, True), body[:40])
        self.assertEqual(self.get_json("/api/config"), before)
        self.assertEqual(ConfigStore(self.cfg.path, demo=True).get(), before)
        for method in ("GET", "POST"):
            self.assertEqual(self.request(method, "http://[::1", token=True)[0].status, 400)

    def test_requests_without_a_path(self):
        for line, status in ((b"\x16\x03\x01\xff\xfe \x01\x02", b"400"), (b"GET / HTTP/9.9", b"505"),
                             (b"GET /" + b"x" * 70000 + b" HTTP/1.1", b"414")):
            errors = []
            with mock.patch.object(self.httpd, "handle_error", lambda *args: errors.append(sys.exc_info()[1])):
                with socket.create_connection(("127.0.0.1", self.port), timeout=30) as conn:
                    conn.sendall(line + b"\r\n\r\n")
                    conn.shutdown(socket.SHUT_WR)
                    answer = b"".join(iter(lambda: conn.recv(65536), b""))
            self.assertIn(status, answer.split(b"\n")[0] + answer[:400], line[:20])
            self.assertEqual(errors, [], line[:20])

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
                        {"theme": "x" * (config_mod.UI_MAX_STR + 1)}, {"theme": "a\nb"},
                        {"k%d" % i: 1 for i in range(config_mod.UI_MAX_KEYS + 1)}, "dark"):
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
                    self.assertTrue(msg.startswith(config_mod._LABELS["sco_path"]), msg)  # shown next to that field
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

    def export_csv(self, what, more=""):
        resp, data = self.request("GET", "/api/export?what=%s&fmt=csv%s" % (what, more), token=True)
        self.assertEqual(resp.status, 200)
        return list(csv.reader(io.StringIO(data.decode("utf-8").lstrip("\ufeff"))))

    def test_export_columns_and_booleans(self):
        # Active jobs come from memory and recent ones from the database; both use one order.
        active, recent = self.export_csv("active"), self.export_csv("recent")
        self.assertGreater(len(recent), 1)
        columns = list(model.JOB_FIELDS) + ["project", "serving"]
        self.assertEqual(active[0], columns)
        self.assertEqual(recent[0], columns)
        for what in ("active", "recent", "users"):
            rows = self.export_csv(what)
            col = rows[0].index("mine")
            self.assertTrue({r[col] for r in rows[1:]} <= {"true", "false"}, what)
        resp, data = self.request("GET", "/api/export?what=recent&fmt=json", token=True)
        self.assertEqual(list(json.loads(data)[0]), columns)
        # A list without a job still has its columns.
        self.other_store()
        empty = dict(self.collector.snapshot(), jobs=[], recent=[])
        with mock.patch.object(self.collector, "snapshot", lambda: empty):
            self.assertEqual([self.export_csv(what) for what in ("active", "recent")], [[columns], [columns]])
            _, data = self.request("GET", "/api/export?what=recent&fmt=json", token=True)
            self.assertEqual(data, b"[]")

    def ended_runs(self, store, n, every):
        """``n`` runs of mine that ended one after the other, the last one half a minute ago."""
        now, me = time.time(), self.cfg.get()["user_name"]
        store.upsert_jobs([model.refresh(dict(
            {f: None for f in model.JOB_FIELDS}, name="pt-x%05d" % i, uid="u%d" % i, display_name="agent-x-%d" % i,
            user=me, quota="SPOT", state="FAILED", phase="failed", gpus=1, nodes=1, created=now - 30 - every * i - 900,
            started=now - 30 - every * i - 600, completed=now - 30 - every * i, updated=now), now, me) for i in range(n)])

    def test_export_of_all_that_ended(self):
        """Not only the few hundred that the snapshot has."""
        store = self.other_store()
        self.ended_runs(store, 1700, 60)  # one a minute: more than a day
        store.upsert_jobs([dict(store.get_job("pt-x00000"), name="pt-live", phase="running", completed=None)])
        for more, want in (("", 1440), ("&hours=1", 60), ("&hours=0", 60), ("&hours=99999", 1700), ("&hours=x", 1440)):
            with mock.patch.object(store, "ended_since", wraps=store.ended_since) as read:
                rows = self.export_csv("recent", more)[1:]
            self.assertEqual([r[0] for r in rows], ["pt-x%05d" % i for i in range(want)], more)
            self.assertEqual(read.call_count, want // 500 + 2)  # page by page
        head = self.export_csv("recent")[0]
        row = dict(zip(head, rows[0]))
        self.assertEqual((row["project"], row["serving"], row["run_s"], row["mine"], row["maybe_preempted"]),
                         ("agent", "", "600.0", "true", "true"))
        _, data = self.request("GET", "/api/export?what=recent&fmt=json", token=True)
        text, rows = data.decode("utf-8"), json.loads(data)
        self.assertEqual(text, json.dumps(rows, ensure_ascii=False, indent=1))
        self.assertEqual((len(rows), set(map(tuple, rows))), (1440, {tuple(head)}))
        # What only the snapshot knows is there for the runs in it, and empty for older ones.
        known = dict(self.collector.snapshot(), recent=[dict(rows[0], note="x", more={"a": 1}), dict(rows[2], note="y")])
        with mock.patch.object(self.collector, "snapshot", lambda: known):
            rows = self.export_csv("recent")
            _, data = self.request("GET", "/api/export?what=recent&fmt=json", token=True)
        self.assertEqual(rows[0], head + ["note", "more.a"])
        self.assertEqual([r[-2:] for r in rows[1:5]], [["x", "1"], ["", ""], ["y", ""], ["", ""]])
        self.assertEqual([(r["note"], r["more"]) for r in json.loads(data)[:3]], [("x", {"a": 1}), (None, None), ("y", None)])

    def test_an_export_that_breaks_off(self):
        store = self.other_store()
        self.ended_runs(store, 700, 60)
        read, calls = store.ended_since, []

        def fails(at):
            def ended_since(*args):
                calls.append(args)
                if len(calls) >= at:
                    raise sqlite3.OperationalError("disk I/O error")
                return read(*args)
            return ended_since

        for fmt in ("csv", "json"):
            # Nothing has been sent yet: an error like any other.
            with mock.patch.object(store, "ended_since", fails(1)), self.assertLogs("scpanel.server", "ERROR"):
                resp, data = self.request("GET", "/api/export?what=recent&fmt=" + fmt, token=True)
            self.assertEqual((resp.status, json.loads(data)), (500, {"error": "面板自己出错了，原因写在它的日志里"}))
            del calls[:]
            # In the middle the file can only say itself that it is not whole.
            with mock.patch.object(store, "ended_since", fails(2)), self.assertLogs("scpanel.server", "ERROR"):
                resp, data = self.request("GET", "/api/export?what=recent&fmt=" + fmt, token=True)
            del calls[:]
            self.assertEqual((resp.status, data.count(b"HTTP/")), (200, 0))
            self.assertTrue(data.decode("utf-8").endswith("\n中断了，后面的没有读到\n"))
            self.assertIn(b"pt-x00499", data)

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
        self.assertEqual(json.loads(data), {"ok": True, "sent": False, "method": "none"})

    def test_a_link_for_the_browser(self):
        """The browser that a shell opens gets a code that works once, not the token."""
        self.assertEqual(self.request("POST", "/api/launch-link")[0].status, 403)
        self.assertEqual(self.request("POST", "/api/launch-link", cookie=True)[0].status, 403)
        resp, data = self.request("POST", "/api/launch-link", token=True)
        url = json.loads(data)["url"]
        self.assertEqual(resp.status, 200)
        self.assertTrue(url.startswith("http://127.0.0.1:%d/?c=" % self.port), url)
        self.assertNotIn(self.app.token, url)
        path = url[url.index("/?"):]
        self.assertEqual([self.request("GET", path)[0].status for _ in range(2)], [200, 401])

    def test_messages(self):
        """What a shell shows that has no notifier of its own here. This is the demo: only the test of the settings."""
        self.collector.tell("任务跑完", "eval-1 跑了 2 小时")
        noted, stored = self.collector.messages()["messages"], self.store.recent_events(500)
        self.request("POST", "/api/notify-test", token=True)
        d = self.get_json("/api/messages?after=%d" % noted[-1]["id"])
        self.assertEqual(set(d), {"messages", "open"})
        last = noted[-1]["id"] + 1
        self.assertEqual([{k: v for k, v in m.items() if k != "t"} for m in d["messages"]],
                         [{"id": last, "title": "测试通知", "body": "这是一条测试通知，通知功能正常。", "job": None}])
        self.assertEqual(self.get_json("/api/messages?after=%d" % last)["messages"], [])
        self.assertEqual({m["title"] for m in self.get_json("/api/messages?after=x")["messages"]}, {"测试通知"})
        self.assertEqual(self.store.recent_events(500), stored)  # it is no event, and nothing to look after
        self.assertIn(self.request("GET", "/api/messages")[0].status, (401, 403))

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
        self.assertTrue(json.loads(data)["error"].startswith(config_mod._LABELS["aoss.endpoint"]))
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
        self.app = PanelApp(None, None, mock.Mock(), None)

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

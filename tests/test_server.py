import copy
import csv
import http.client
import io
import json
import os
import stat
import tempfile
import threading
import unittest
from unittest import mock

import _util  # noqa: F401

from scpanel import model
from scpanel.collector import Collector
from scpanel.config import ConfigStore
from scpanel.demo import FakeSco
from scpanel.server import CSP, PanelApp, build_summary, make_server, to_csv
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
        self.assertEqual(json.loads(data), {"ok": True, "version": "0.1.0"})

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
        self.assertEqual(about["version"], "0.1.0")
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
                with open(path, "w") as f:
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


if __name__ == "__main__":
    unittest.main()

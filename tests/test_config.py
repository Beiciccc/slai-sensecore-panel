import errno
import json
import os
import re
import stat
import tempfile
import unittest
from unittest import mock

import _util  # noqa: F401  (sets sys.path)

from scpanel import config
from scpanel.config import ConfigError, ConfigStore, apply_patch, check_trusted_sco


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.base = config.from_file_data(None)

    def test_defaults(self):
        self.assertEqual(self.base, config.DEFAULTS)
        self.assertEqual(self.base["port"], 8765)
        self.assertEqual(self.base["notify"]["source_error_cycles"], 3)

    def test_valid_patch(self):
        new = apply_patch(self.base, {"workspace": "demo-ws", "user_name": "L900000001", "poll_seconds": "45",
                                      "notify": {"afs_warn_pct": 80}, "show_other_users": False,
                                      "afs_volume_id": "11111111-2222-4333-8444-555555555555",
                                      "afs_dir": "/L900000001/sub"})
        self.assertEqual(new["poll_seconds"], 45)
        self.assertEqual(new["notify"]["afs_warn_pct"], 80)
        self.assertTrue(new["notify"]["enabled"])
        self.assertFalse(new["show_other_users"])
        self.assertEqual(self.base["poll_seconds"], 30)  # original untouched

    def test_ranges(self):
        bad = [{"poll_seconds": 14}, {"poll_seconds": 601}, {"cci_poll_seconds": 29}, {"afs_poll_seconds": 59},
               {"history_hours": 73}, {"history_hours": 0}, {"retention_days": 91}, {"poll_seconds": True},
               {"poll_seconds": "abc"}, {"poll_seconds": 30.5}, {"notify": {"afs_warn_pct": 0}},
               {"notify": {"source_error_cycles": 0}}, {"port": 70000}, {"poll_seconds": "9" * 5000},
               {"notify": {"queue_long_minutes": "-" + "1" * 5000}}]
        for patch in bad:
            with self.assertRaises(ConfigError, msg=str(patch)):
                apply_patch(self.base, patch)

    def test_strings(self):
        bad = [{"workspace": "ws;rm -rf"}, {"workspace": "ws name"}, {"user_name": "a$b"},
               {"afs_dir": "/x y"}, {"afs_volume_id": "zzzz-not-uuid"}, {"profile": "a/b"}, {"profile": "--debug"},
               {"sco_path": "/bin/s\nco"}, {"workspace": 5}]
        for patch in bad:
            with self.assertRaises(ConfigError, msg=str(patch)):
                apply_patch(self.base, patch)

    def test_half_an_emoji(self):
        """JSON can carry one, but it can be neither written nor sent."""
        half, rule = "x\ud83d", {"name": "Agent", "prefixes": ["agent-"]}
        for patch in ({"projects": [dict(rule, name=half)]}, {"projects": [dict(rule, prefixes=[half])]},
                      {"projects": [dict(rule, id=half)]}, {"ui": {"note": half}}, {"ui": {half: 1}},
                      {"aoss": {"credentials_file": "/tmp/" + half}}, {"aoss": {"buckets": ["demo-bucket/" + half]}},
                      {"aoss": {"profile": half}}, {"pool": {"dir": "/tmp/" + half}}, {"sco_path": "/opt/%s/sco" % half},
                      {"workspace": half}, {"profile": half}):
            with self.assertRaises(ConfigError, msg=ascii(patch)):
                apply_patch(self.base, patch)
            self.assertEqual(config.from_file_data(dict(patch, notify=self.base["notify"])), self.base, ascii(patch))
        self.assertEqual(apply_patch(self.base, {"ui": {"note": "\U0001f642"}})["ui"], {"note": "\U0001f642"})

    def test_messages_begin_with_what_the_page_calls_the_setting(self):
        for patch, begin in (({"workspace": "ws name"}, "工作空间只能有"), ({"user_name": "a" * 129}, "账号最长 128 个字符"),
                             ({"afs_dir": 5}, "AFS 目录必须是字符串"), ({"afs_volume_id": "xyz"}, "AFS 卷只能有"),
                             ({"profile": "-x"}, "sco 的配置名只能有"), ({"sco_path": "/bin/s\nco"}, "sco 的位置"),
                             ({"poll_seconds": 14}, "任务多久取一次必须在 15 到 600 之间"), ({"port": "x"}, "端口必须是整数"),
                             ({"show_other_users": "maybe"}, "显示其他成员必须是 true 或 false"),
                             ({"notify": {"queue_long_minutes": -1}}, "等得太久"), ({"notify": {"digest": "daily"}}, "怎么发"),
                             ({"notify": {"gpu_idle": 5}}, "有卡没在算")):
            with self.assertRaises(ConfigError) as ctx:
                apply_patch(self.base, patch)
            self.assertTrue(str(ctx.exception).startswith(begin), str(ctx.exception))

    def test_messages_are_for_people(self):
        """No words of the file or of a programming language, no parentheses."""
        for patch in ([{key: "x"} for key in ("notify", "gpu", "aoss", "logs", "pool", "ui")]
                      + [{"ui": ui} for ui in ({"Bad Key": 1}, {"n": 1e300}, {"n": "a\nb"}, {"n": None}, {"n": "x" * 257},
                                               {"k%d" % i: i for i in range(49)})]
                      + [{"projects": ["x"]}, {"notify": {"digest": "daily"}}, {"notify": {"digest": ["each"]}},
                         {"projects": [{"name": "n", "prefixes": ["a\x00"]}]}, {"aoss": {"buckets": ["demo\x01"]}}, []]):
            with self.assertRaises(ConfigError) as ctx:
                apply_patch(self.base, patch)
            text = str(ctx.exception)
            for word in ("对象，", "必须是对象", "布尔", "字符串", "键名", "ui", "notify", "JSON", "（", "\x00", "\x01", "waves"):
                self.assertNotIn(word, text)
        with self.assertRaises(ConfigError) as ctx:
            apply_patch(self.base, {"notify": {"digest": "daily"}})
        self.assertEqual(str(ctx.exception), "怎么发只能选“逐条”、“十分钟一条”、“回收潮和失败”")

    def test_every_setting_goes_by_its_name_on_the_page(self):
        with open(os.path.join(os.path.dirname(config.__file__), "web", "js", "parts", "form.js"), encoding="utf-8") as f:
            page = f.read()
        nested = {"%s.%s" % (k, x) for k in config._NESTED for x in config.DEFAULTS[k]}
        self.assertEqual(set(config._LABELS), (set(config.DEFAULTS) - set(config._NESTED) - {"projects", "ui"}) | nested)
        for key, label in config._LABELS.items():
            line = re.search(r"(?m)^ *'?%s'?: (.+)$" % re.escape(key), page)
            names = re.findall(r"'([^']*[\u4e00-\u9fff][^']*)'", line.group(1)) if line else []
            self.assertEqual(names[:1], [label], key)
            if key == "notify.digest":
                self.assertEqual(names[1:1 + len(config.DIGESTS)], list(config.DIGESTS.values()))

    def test_unknown_keys(self):
        with self.assertRaises(ConfigError):
            apply_patch(self.base, {"nope": 1})
        with self.assertRaises(ConfigError):
            apply_patch(self.base, {"notify": {"nope": True}})
        with self.assertRaises(ConfigError):
            apply_patch(self.base, ["not", "a", "dict"])

    def test_bools(self):
        self.assertTrue(apply_patch(self.base, {"notify": {"enabled": "true"}})["notify"]["enabled"])
        with self.assertRaises(ConfigError):
            apply_patch(self.base, {"show_other_users": "maybe"})

    def test_ui_preferences(self):
        self.assertEqual(self.base["ui"], {})
        prefs = {"theme": "dark", "trend_range": 24, "queue_hours": 6.5, "compact": False,
                 "last_seen_event": 120, "x" * 32: "ok", "label": "排队 6 小时"}
        new = apply_patch(self.base, {"ui": prefs})
        self.assertEqual(new["ui"], prefs)
        # Replaced as a whole, not merged.
        self.assertEqual(apply_patch(new, {"ui": {"theme": "light"}})["ui"], {"theme": "light"})
        self.assertEqual(apply_patch(new, {"ui": {}})["ui"], {})
        self.assertEqual(apply_patch(self.base, {"ui": {"k%d" % i: i for i in range(48)}})["ui"]["k47"], 47)
        self.assertEqual(len(apply_patch(self.base, {"ui": {"put_aside": "x" * 256}})["ui"]["put_aside"]), 256)

    def test_ui_rejects_bad_shapes(self):
        bad = ["dark", ["theme"], None, {"k%d" % i: i for i in range(49)},
               {"Theme": 1}, {"1st": 1}, {"_x": 1}, {"a-b": 1}, {"x" * 33: 1}, {"": 1}, {"theme\n": 1},
               {"theme": None}, {"theme": {"nested": 1}}, {"theme": [1]}, {"theme": "x" * 257},
               {"theme": "a\tb"}, {"theme": "a\x00"}, {"theme": "\x7f"}, {"n": float("nan")},
               {"n": float("inf")}, {"n": 1e300}, {"n": -10 ** 400}]
        for value in bad:
            with self.assertRaises(ConfigError, msg=repr(value)):
                apply_patch(self.base, {"ui": value})

    def test_ui_from_file(self):
        self.assertEqual(config.from_file_data({"ui": {"theme": "dark"}})["ui"], {"theme": "dark"})
        self.assertEqual(config.from_file_data({"ui": {"Bad Key": 1}})["ui"], {})
        self.assertEqual(config.from_file_data({"ui": "dark"})["ui"], {})

    def test_effective_afs_dir(self):
        cfg = dict(self.base, user_name="L900000001")
        self.assertEqual(config.effective_afs_dir(cfg), "/L900000001")
        cfg["afs_dir"] = "/shared"
        self.assertEqual(config.effective_afs_dir(cfg), "/shared")
        self.assertEqual(config.effective_afs_dir(self.base), "")

    def test_public_config(self):
        pub = config.public_config(self.base)
        for key in ("workspace", "user_name", "poll_seconds", "show_other_users", "reserved_quota_gpus",
                    "ui_refresh_seconds"):
            self.assertIn(key, pub)
        self.assertNotIn("afs_volume_id", pub)


@unittest.skipUnless(os.name == "posix", "ownership and mode checks are POSIX only")
class TrustedScoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "bin")
        os.mkdir(self.dir, 0o700)
        self.sco = self.make("sco")

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, name, mode=0o700, where=None):
        path = os.path.join(where or self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
        os.chmod(path, mode)
        return path

    def rejected(self, path):
        with self.assertRaises(ConfigError) as ctx:
            check_trusted_sco(path)
        msg = str(ctx.exception)
        # The settings page attaches messages that start with the field label to that field.
        self.assertTrue(msg.startswith("sco 的位置"), msg)
        self.assertIn("先退出面板", msg)
        self.assertIn("config.json", msg)
        return msg

    def test_accepts_private_sco(self):
        check_trusted_sco(self.sco)
        os.chmod(self.sco, 0o755)
        check_trusted_sco(self.sco)
        link = os.path.join(self.tmp.name, "link")
        os.mkdir(link, 0o700)
        os.symlink(self.sco, os.path.join(link, "sco"))
        check_trusted_sco(os.path.join(link, "sco"))

    def test_rejects(self):
        self.assertIn("绝对路径", self.rejected("bin/sco"))
        self.assertIn("文件名", self.rejected(self.make("not-sco.sh")))
        self.assertIn("文件名", self.rejected(self.make("sco.sh")))
        self.rejected(os.path.join(self.dir, "missing", "sco"))
        self.rejected(self.dir + "/")
        os.chmod(self.sco, 0o600)
        self.rejected(self.sco)  # not executable
        os.chmod(self.sco, 0o720)
        self.assertIn("其他用户", self.rejected(self.sco))
        os.chmod(self.sco, 0o702)
        self.assertIn("其他用户", self.rejected(self.sco))
        os.chmod(self.sco, 0o700)
        os.chmod(self.dir, 0o777)
        try:
            self.assertIn("目录", self.rejected(self.sco))
        finally:
            os.chmod(self.dir, 0o700)
        # A symlink named sco that points at a file in a world-writable directory.
        shared = os.path.join(self.tmp.name, "shared")
        os.mkdir(shared)
        os.chmod(shared, 0o777)
        target = self.make("payload", where=shared)
        link = os.path.join(self.dir, "sco2")
        os.mkdir(link, 0o700)
        os.symlink(target, os.path.join(link, "sco"))
        self.rejected(os.path.join(link, "sco"))

    def test_only_api_changes_are_checked(self):
        base = config.from_file_data(None)
        fake = self.make("not-sco.sh")
        with self.assertRaises(ConfigError):
            apply_patch(base, {"sco_path": fake}, from_api=True)
        self.assertEqual(apply_patch(base, {"sco_path": fake})["sco_path"], fake)
        self.assertEqual(apply_patch(base, {"sco_path": self.sco}, from_api=True)["sco_path"], self.sco)
        self.assertEqual(apply_patch(base, {"sco_path": ""}, from_api=True)["sco_path"], "")
        hand = dict(base, sco_path=fake)
        self.assertEqual(apply_patch(hand, {"sco_path": fake}, from_api=True)["sco_path"], fake)
        self.assertEqual(apply_patch(hand, {"sco_path": ""}, from_api=True)["sco_path"], "")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"sco_path": fake}, f)
            cs = ConfigStore(path)
            self.assertEqual(cs.get()["sco_path"], fake)
            with self.assertRaises(ConfigError):
                cs.update({"sco_path": fake + "2"}, from_api=True)
            self.assertEqual(cs.update({"sco_path": fake + "2"})["sco_path"], fake + "2")


class WindowsTrustedScoTests(unittest.TestCase):
    """The Windows rules (run anywhere): sco.exe is accepted inside the user's profile or
    Program Files, and refused in the temp folders and everywhere else."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = self.tmp.name
        self.profile = os.path.join(base, "Users", "me")
        self.local = os.path.join(self.profile, "AppData", "Local")
        self.temp = os.path.join(self.local, "Temp")
        self.tmp2 = os.path.join(self.local, "Tmp")
        self.safe = os.path.join(self.profile, ".sco", "bin")
        self.program_files = os.path.join(base, "Program Files")
        self.program_files_x86 = os.path.join(base, "Program Files (x86)")
        self.public = os.path.join(base, "Users", "Public", "Documents")
        self.program_data = os.path.join(base, "ProgramData", "x")
        self.drive_dir = os.path.join(base, "tools")
        for d in (self.temp, self.tmp2, self.safe, self.program_files, self.program_files_x86,
                  self.public, self.program_data, self.drive_dir):
            os.makedirs(d)
        env = {"TEMP": self.temp, "TMP": self.tmp2, "USERPROFILE": self.profile,
               "LOCALAPPDATA": self.local, "ProgramFiles": self.program_files,
               "ProgramFiles(x86)": self.program_files_x86, "ProgramW6432": self.program_files}
        patches = [mock.patch.object(config, "_WINDOWS", True), mock.patch.dict(os.environ, env)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def make(where, name="sco.exe"):
        path = os.path.join(where, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
        os.chmod(path, stat.S_IRWXU)
        return path

    def rejected(self, path):
        with self.assertRaises(ConfigError) as ctx:
            check_trusted_sco(path)
        msg = str(ctx.exception)
        self.assertTrue(msg.startswith("sco 的位置"), msg)
        self.assertIn("config.json", msg)
        return msg

    def test_accepts_sco_outside_temp(self):
        check_trusted_sco(self.make(self.safe))
        check_trusted_sco(self.make(self.safe, "sco"))
        other = os.path.join(self.safe, "upper")
        os.mkdir(other)
        check_trusted_sco(self.make(other, "SCO.EXE"))
        self.assertIn("文件名", self.rejected(self.make(self.safe, "sco.cmd")))

    def test_accepts_profile_and_program_files(self):
        downloads = os.path.join(self.profile, "Downloads")
        programs = os.path.join(self.local, "Programs", "sco")
        for d in (downloads, programs):
            os.makedirs(d)
        for where in (downloads, programs, self.program_files, self.program_files_x86):
            check_trusted_sco(self.make(where))

    def test_rejects_folders_other_accounts_can_write(self):
        # Public, ProgramData, a new folder at a drive root: any local account can put a
        # sco.exe there, so a leaked token must not be able to point the panel at it.
        for where in (self.public, self.program_data, self.drive_dir):
            msg = self.rejected(self.make(where))
            self.assertIn("用户目录", msg)
            self.assertIn("先退出面板", msg)

    def test_rejects_links_out_of_or_into_allowed_folders(self):
        outside = self.make(self.public)
        inside = os.path.join(self.safe, "sco.exe")
        try:
            os.symlink(outside, inside)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create symbolic links here")
        self.assertIn("用户目录", self.rejected(inside))  # resolves into Public
        real = self.make(self.program_files)
        link = os.path.join(self.drive_dir, "sco.exe")
        os.symlink(real, link)
        self.assertIn("用户目录", self.rejected(link))  # the link itself can be repointed

    def test_drive_root_variable_does_not_allow_everything(self):
        root = os.path.abspath(os.sep)
        with mock.patch.dict(os.environ, {"USERPROFILE": root, "LOCALAPPDATA": "",
                                          "ProgramFiles": root}):
            self.rejected(self.make(self.drive_dir))
        with mock.patch.dict(os.environ, {v: "" for v in config._WINDOWS_SCO_ROOTS}):
            self.rejected(self.make(self.safe))

    def test_rejects_temp_folders(self):
        for root in (self.temp, self.tmp2):
            nested = os.path.join(root, "x")
            os.makedirs(nested, exist_ok=True)
            self.assertIn("临时目录", self.rejected(self.make(root)))
            self.assertIn("临时目录", self.rejected(self.make(nested)))
        if os.name == "nt":
            # Paths are case-insensitive there.
            self.assertIn("临时目录", self.rejected(self.make(self.temp).upper()))

    def test_rejects_link_into_temp(self):
        target = self.make(self.temp)
        link = os.path.join(self.safe, "sco.exe")
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create symbolic links here")
        self.assertIn("临时目录", self.rejected(link))

    def test_unset_temp_variables(self):
        # Without the variables the temp folder is just a folder inside the profile.
        with mock.patch.dict(os.environ, {"TEMP": "", "TMP": ""}):
            check_trusted_sco(self.make(self.temp))


class StoreTests(unittest.TestCase):
    def test_saved_file_has_single_line_endings(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            config.write_json_atomic(path, {"a": 1, "b": "中文"})
            with open(path, "rb") as f:
                raw = f.read()
            self.assertNotIn(b"\r\r", raw)
            if os.name != "nt":
                self.assertNotIn(b"\r", raw)
            self.assertEqual(json.loads(raw.decode("utf-8")), {"a": 1, "b": "中文"})

    def test_roundtrip_and_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            cs = ConfigStore(path)
            self.assertTrue(os.path.exists(path))
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            cs.update({"workspace": "demo-ws", "notify": {"queue_long_minutes": 30}})
            again = ConfigStore(path).get()
            self.assertEqual(again["workspace"], "demo-ws")
            self.assertEqual(again["notify"]["queue_long_minutes"], 30)
            with self.assertRaises(ConfigError):
                cs.update({"poll_seconds": 1})
            self.assertEqual(ConfigStore(path).get()["poll_seconds"], 30)

    def test_bad_file_values_fall_back(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"poll_seconds": 3, "workspace": "ok-ws", "extra": 1, "notify": {"afs_warn_pct": 500}}, f)
            cfg = ConfigStore(path).get()
            self.assertEqual(cfg["poll_seconds"], 30)
            self.assertEqual(cfg["workspace"], "ok-ws")
            self.assertEqual(cfg["notify"]["afs_warn_pct"], 90)
            self.assertNotIn("extra", cfg)

    def test_corrupt_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            for bad in ("{not json", "[1, 2]", "[" * 100000, '{"notify": ' * 100000):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(bad)
                self.assertEqual(ConfigStore(path).get(), config.DEFAULTS)
                # The broken file is kept next to the new one, not overwritten.
                with open(path + ".invalid", encoding="utf-8") as f:
                    self.assertEqual(f.read(), bad)
                with open(path, encoding="utf-8") as f:
                    self.assertEqual(json.load(f), config.DEFAULTS)

    @staticmethod
    def edit_by_hand(path, change):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        data.update(change)
        mtime = os.stat(path).st_mtime_ns
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.utime(path, ns=(mtime + 5 * 10 ** 9, mtime + 5 * 10 ** 9))

    def test_hand_edits_while_running_are_kept(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            cs = ConfigStore(path)
            cs.update({"workspace": "demo-ws", "ui": {"theme": "dark"}})
            self.edit_by_hand(path, {"sco_path": "/opt/tools/bin/sco-wrapper", "poll_seconds": 60})
            # A display preference saved from the page afterwards keeps the hand edits.
            cfg = cs.update({"ui": {"theme": "light"}}, from_api=True)
            self.assertEqual(cfg["sco_path"], "/opt/tools/bin/sco-wrapper")
            self.assertEqual(cfg["poll_seconds"], 60)
            self.assertEqual(cfg["workspace"], "demo-ws")
            self.assertEqual(cfg["ui"], {"theme": "light"})
            self.assertEqual(cs.get(), cfg)
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f), cfg)
            # Its own saves are not mistaken for hand edits.
            cs.update({"ui": {"theme": "dark"}})
            self.assertEqual(ConfigStore(path).get()["ui"], {"theme": "dark"})

    def test_broken_hand_edit_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            cs = ConfigStore(path)
            mtime = os.stat(path).st_mtime_ns
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"workspace": "demo-ws",')
            os.utime(path, ns=(mtime + 5 * 10 ** 9, mtime + 5 * 10 ** 9))
            with self.assertRaises(ConfigError) as ctx:
                cs.update({"ui": {"theme": "dark"}})
            self.assertIn("config.json", str(ctx.exception))
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), '{"workspace": "demo-ws",')
            self.assertEqual(cs.get()["ui"], {})

    def test_a_file_with_half_an_emoji(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"workspace": "demo-ws", "ui": {"note": "\\ud83d"}, "poll_seconds": 60}')
            cfg = ConfigStore(path).get()
            self.assertEqual((cfg["workspace"], cfg["ui"], cfg["poll_seconds"]), ("demo-ws", {}, 60))

    def test_what_cannot_be_saved(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            cs = ConfigStore(path)
            self.assertIsNone(cs.unsaved)
            full = OSError(errno.ENOSPC, "No space left on device")
            with mock.patch.object(config.os, "replace", side_effect=full):
                self.assertEqual(cs.update({"poll_seconds": 77})["poll_seconds"], 77)  # it counts for now
                self.assertIs(cs.unsaved, full)
                cs.save_again()
                self.assertIs(cs.unsaved, full)
            self.assertEqual((cs.get()["poll_seconds"], ConfigStore(path).get()["poll_seconds"]), (77, 30))
            self.assertEqual(os.listdir(d), ["config.json"])
            cs.save_again()
            self.assertIsNone(cs.unsaved)
            self.assertEqual(ConfigStore(path).get()["poll_seconds"], 77)
            # What has no form as JSON does not count at all.
            with mock.patch.object(config, "validate_value", return_value="\ud83d"):
                self.assertRaises(ValueError, cs.update, {"profile": "x"})
            self.assertEqual((cs.get()["profile"], os.listdir(d)), ("", ["config.json"]))

    def test_an_edit_by_hand_wins_over_what_could_not_be_saved(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            cs = ConfigStore(path)
            with mock.patch.object(config.os, "replace", side_effect=OSError(errno.ENOSPC, "No space left on device")):
                cs.update({"poll_seconds": 77})
            self.edit_by_hand(path, {"history_hours": 48})
            cs.save_again()
            self.assertEqual((cs.get()["poll_seconds"], cs.get()["history_hours"], cs.unsaved), (30, 48, None))
            with open(path, "w", encoding="utf-8") as f:
                f.write("{")
            cs.unsaved = OSError()
            cs.save_again()  # not over a file that somebody is writing
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), "{")

    def test_demo_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = ConfigStore(os.path.join(d, "config.json"), demo=True).get()
            self.assertEqual(cfg["workspace"], "demo-ws")
            self.assertEqual(cfg["user_name"], "L900000001")

    def test_get_returns_copy(self):
        with tempfile.TemporaryDirectory() as d:
            cs = ConfigStore(os.path.join(d, "config.json"))
            cfg = cs.get()
            cfg["notify"]["enabled"] = False
            self.assertTrue(cs.get()["notify"]["enabled"])



class GpuSettingsTests(unittest.TestCase):
    def test_defaults(self):
        g = config.DEFAULTS["gpu"]
        self.assertEqual(g, {"enabled": True, "interval_seconds": 300, "concurrency": 3, "timeout_seconds": 45,
                             "max_nodes": 64})

    def test_patch_merges_and_validates(self):
        cfg = config.apply_patch(config.DEFAULTS, {"gpu": {"interval_seconds": 600}, "notify": {"gpu_idle": False}})
        self.assertEqual(cfg["gpu"]["interval_seconds"], 600)
        self.assertEqual(cfg["gpu"]["concurrency"], 3)  # untouched keys stay
        self.assertFalse(cfg["notify"]["gpu_idle"])
        for bad, text in (({"interval_seconds": 119}, "多久读一轮"), ({"concurrency": 7}, "同时读几个任务"),
                          ({"concurrency": 0}, "同时读几个任务"), ({"timeout_seconds": 5}, "一个任务最久等多久"),
                          ({"max_nodes": 0}, "一轮最多读几个任务"), ({"enabled": "maybe"}, "读显卡"),
                          ({"command": "nvidia-smi"}, "未知的显卡采样设置")):
            with self.assertRaises(config.ConfigError) as ctx:
                config.apply_patch(config.DEFAULTS, {"gpu": bad})
            self.assertIn(text, str(ctx.exception))
        with self.assertRaises(config.ConfigError):
            config.apply_patch(config.DEFAULTS, {"gpu": "on"})

    def test_bad_file_values_fall_back_one_by_one(self):
        cfg = config.from_file_data({"gpu": {"interval_seconds": 10, "concurrency": 2, "x": 1}})
        self.assertEqual(cfg["gpu"]["interval_seconds"], 300)
        self.assertEqual(cfg["gpu"]["concurrency"], 2)
        self.assertNotIn("x", cfg["gpu"])


class NotifySettingsTests(unittest.TestCase):
    def test_defaults(self):
        n = config.DEFAULTS["notify"]
        self.assertEqual((n["digest"], n["job_failed"], n["job_reclaimed"], n["gpu_idle"]), ("each", True, True, True))

    def test_digest(self):
        for way in ("each", "10min", "waves"):
            self.assertEqual(config.apply_patch(config.DEFAULTS, {"notify": {"digest": way}})["notify"]["digest"], way)
        for bad in ("hourly", "", None, 10, ["each"], {}):
            with self.assertRaises(config.ConfigError, msg=repr(bad)):
                config.apply_patch(config.DEFAULTS, {"notify": {"digest": bad}})
            self.assertEqual(config.from_file_data({"notify": {"digest": bad}})["notify"]["digest"], "each")

    def test_a_file_of_an_older_version(self):
        """Nobody hears more or less than before because the panel is a newer one."""
        def switches(notify):
            n = config.from_file_data({"notify": notify})["notify"]
            return n["job_failed"], n["job_reclaimed"], n["gpu_idle"]
        self.assertEqual(switches({"job_failed": False, "gpu_idle": True}), (False, False, True))
        self.assertEqual(switches({"job_failed": True, "gpu_idle": False}), (True, True, False))
        self.assertEqual(switches({"job_failed": True}), (True, True, False))  # from before cards were read
        self.assertEqual(switches({"job_failed": "nonsense"}), (True, True, False))
        # What was chosen in this version stays.
        self.assertEqual(switches({"job_failed": False, "job_reclaimed": True, "gpu_idle": False}), (False, True, False))
        # Written by hand, without a word about notifications: an older version told nothing of idle cards.
        for data in ({"workspace": "demo-ws"}, {"notify": None}, {"notify": "on"}, {"notify": {}}):
            self.assertEqual(config.from_file_data(data)["notify"], dict(config.DEFAULTS["notify"], gpu_idle=False), data)
        with tempfile.TemporaryDirectory() as d:  # a new one has them all
            self.assertEqual(ConfigStore(os.path.join(d, "config.json")).get(), config.DEFAULTS)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"notify": {"enabled": True, "job_failed": False, "gpu_idle": False}}, f)
            ConfigStore(path).update({"notify": {"job_failed": True}})
            n = ConfigStore(path).get()["notify"]  # the first start has written it down: now they are two
            self.assertEqual((n["job_failed"], n["job_reclaimed"], n["gpu_idle"]), (True, False, False))


class AossSettingsTests(unittest.TestCase):
    def test_defaults_are_off(self):
        a = config.DEFAULTS["aoss"]
        self.assertFalse(a["enabled"])
        self.assertEqual(a["buckets"], [])
        self.assertEqual(a["endpoint"], "https://aoss.cn-sh-01b.sensecoreapi-oss.cn")
        self.assertEqual((a["region"], a["profile"], a["credentials_file"]), ("cn-sh-01b", "default", ""))
        self.assertEqual((a["poll_seconds"], a["max_pages"], a["path_style"]), (1800, 40, False))

    def test_patch_normalizes(self):
        cfg = config.apply_patch(config.DEFAULTS, {"aoss": {
            "enabled": True, "buckets": "demo-bucket, demo-bucket/proj//run1，other.bucket\n demo-bucket",
            "endpoint": "https://AOSS-Internal.cn-sh-01b.sensecoreapi-oss.cn/", "poll_seconds": "600",
            "max_pages": 5, "region": " cn-sh-01b ", "profile": "work", "credentials_file": " ~/k/aoss "}})
        a = cfg["aoss"]
        self.assertEqual(a["buckets"], ["demo-bucket", "demo-bucket/proj/run1/", "other.bucket"])
        self.assertEqual(a["endpoint"], "https://aoss-internal.cn-sh-01b.sensecoreapi-oss.cn")
        self.assertEqual((a["poll_seconds"], a["max_pages"], a["region"]), (600, 5, "cn-sh-01b"))
        self.assertEqual(a["credentials_file"], "~/k/aoss")
        self.assertFalse(a["path_style"])  # untouched keys stay
        self.assertEqual(config.DEFAULTS["aoss"]["buckets"], [])

    def test_folders_may_have_spaces(self):
        # Only commas and line breaks separate items: a space belongs to the folder name.
        cfg = config.apply_patch(config.DEFAULTS, {"aoss": {"buckets": ["demo-bucket/my project/", " demo-bucket/中文 资料 "]}})
        self.assertEqual(cfg["aoss"]["buckets"], ["demo-bucket/my project/", "demo-bucket/中文 资料/"])
        cfg = config.apply_patch(config.DEFAULTS, {"aoss": {"buckets": "demo-bucket/my project/, demo-bucket/中文 资料/"}})
        self.assertEqual(cfg["aoss"]["buckets"], ["demo-bucket/my project/", "demo-bucket/中文 资料/"])
        with self.assertRaises(config.ConfigError) as ctx:
            config.apply_patch(config.DEFAULTS, {"aoss": {"buckets": "demo-bucket other-bucket"}})
        self.assertIn("多个桶请用逗号分开", str(ctx.exception))
        with self.assertRaises(config.ConfigError) as ctx:
            config.apply_patch(config.DEFAULTS, {"aoss": {"buckets": ["Demo"]}})
        self.assertNotIn("逗号", str(ctx.exception))

    def test_rejects(self):
        for bad, text in (
                ({"poll_seconds": 299}, "多久扫描一次"), ({"poll_seconds": 86401}, "多久扫描一次"),
                ({"max_pages": 0}, "一个桶最多列几页"), ({"max_pages": 1001}, "一个桶最多列几页"),
                ({"endpoint": "http://aoss.cn-sh-01b.sensecoreapi-oss.cn"}, "地址"),
                ({"endpoint": "https://aoss.cn-sh-01b.sensecoreapi-oss.cn/path"}, "地址"),
                ({"endpoint": "https://user@host.example"}, "地址"), ({"endpoint": ""}, "地址"),
                ({"endpoint": "https://host.example:0"}, "地址"),
                ({"buckets": ["Demo"]}, "存储桶"), ({"buckets": ["ab"]}, "存储桶"),
                ({"buckets": ["a..b"]}, "存储桶"), ({"buckets": ["demo-bucket/../x"]}, "存储桶"),
                ({"buckets": ["demo-bucket/a\nb"]}, "存储桶"),
                ({"buckets": ["bucket-%d" % i for i in range(9)]}, "最多 8 个"), ({"buckets": 3}, "存储桶"),
                ({"region": "CN"}, "区域"), ({"region": ""}, "区域"),
                ({"profile": "-x"}, "凭据里的一节"), ({"credentials_file": "a\x00b"}, "凭据文件"),
                ({"enabled": "maybe"}, "扫描存储桶"), ({"secret": "x"}, "未知的 AOSS 设置")):
            with self.assertRaises(config.ConfigError) as ctx:
                config.apply_patch(config.DEFAULTS, {"aoss": bad})
            self.assertIn(text, str(ctx.exception), bad)
        with self.assertRaises(config.ConfigError):
            config.apply_patch(config.DEFAULTS, {"aoss": "on"})

    def test_api_may_only_point_at_sensecore_hosts(self):
        other = {"aoss": {"endpoint": "https://s3.example.com"}}
        with self.assertRaises(config.ConfigError) as ctx:
            config.apply_patch(config.DEFAULTS, other, from_api=True)
        self.assertIn("config.json", str(ctx.exception))
        self.assertTrue(str(ctx.exception).startswith("地址"))
        cfg = config.apply_patch(config.DEFAULTS, other)  # a hand edit is not limited
        self.assertEqual(cfg["aoss"]["endpoint"], "https://s3.example.com")
        # An unchanged value is not checked again; sensecore hosts pass.
        config.apply_patch(cfg, {"aoss": {"endpoint": "https://s3.example.com", "max_pages": 3}}, from_api=True)
        config.apply_patch(config.DEFAULTS, {"aoss": {"endpoint": "https://aoss-internal.cn-sh-01b.sensecoreapi-oss.cn"}},
                           from_api=True)
        with self.assertRaises(config.ConfigError):
            config.apply_patch(config.DEFAULTS, {"aoss": {"endpoint": "https://sensecoreapi-oss.cn.example.com"}},
                               from_api=True)
        with self.assertRaises(config.ConfigError) as ctx:
            config.apply_patch(config.DEFAULTS, {"aoss": {"credentials_file": "keys/aoss"}}, from_api=True)
        self.assertIn("绝对路径", str(ctx.exception))
        config.apply_patch(config.DEFAULTS, {"aoss": {"credentials_file": os.path.abspath("aoss_keys")}}, from_api=True)

    def test_bad_file_values_fall_back_one_by_one(self):
        cfg = config.from_file_data({"aoss": {"enabled": True, "max_pages": 0, "buckets": ["UPPER"],
                                              "endpoint": "https://s3.example.com"}})
        self.assertTrue(cfg["aoss"]["enabled"])
        self.assertEqual(cfg["aoss"]["max_pages"], 40)
        self.assertEqual(cfg["aoss"]["buckets"], [])
        self.assertEqual(cfg["aoss"]["endpoint"], "https://s3.example.com")

    def test_demo_buckets(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            cfg = ConfigStore(path, demo=True).get()
            self.assertTrue(cfg["aoss"]["enabled"])
            self.assertEqual(cfg["aoss"]["buckets"], config.DEMO_AOSS["buckets"])
            # A demo copy from before AOSS existed gets them as well; a later choice is kept.
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"workspace": "demo-ws", "user_name": "L900000001"}, f)
            self.assertTrue(ConfigStore(path, demo=True).get()["aoss"]["enabled"])
            ConfigStore(path, demo=True).update({"aoss": {"enabled": False}})
            self.assertFalse(ConfigStore(path, demo=True).get()["aoss"]["enabled"])
            self.assertFalse(ConfigStore(os.path.join(d, "real.json")).get()["aoss"]["enabled"])


class ProjectSettingsTests(unittest.TestCase):
    AGENT = {"id": "agent", "name": "Agent RL", "prefixes": ["agent-", "agt-"], "slot": 0}

    @staticmethod
    def patched(*rules, **kw):
        return apply_patch(config.DEFAULTS, {"projects": list(rules)}, **kw)["projects"]

    def refused(self, *rules):
        with self.assertRaises(ConfigError, msg=str(rules)) as ctx:
            self.patched(*rules)
        msg = str(ctx.exception)
        self.assertTrue(msg.startswith("项目"), msg)  # the settings page finds the field by it
        return msg

    def test_rules_are_replaced_as_a_whole(self):
        self.assertEqual(config.DEFAULTS["projects"], [])
        cfg = apply_patch(config.DEFAULTS, {"projects": [self.AGENT]}, from_api=True)
        self.assertEqual(cfg["projects"], [self.AGENT])
        rm = {"id": "rm", "name": "奖励模型", "prefixes": ["rm-"]}
        self.assertEqual(apply_patch(cfg, {"projects": [rm]})["projects"], [rm])
        self.assertEqual(apply_patch(cfg, {"projects": []})["projects"], [])
        self.assertEqual(config.DEFAULTS["projects"], [])

    def test_normal_form(self):
        self.assertEqual(self.patched({"id": "", "name": " 评测 ", "prefixes": " eval- ，bench_,EVAL-\n", "slot": None}),
                         [{"id": "eval", "name": "评测", "prefixes": ["eval-", "bench_"]}])
        self.assertEqual(self.patched(dict(self.AGENT, slot="7"))[0]["slot"], 7)
        self.assertEqual(len(self.patched({"name": "长" * 24, "prefixes": ["x" * 40]})), 1)

    def test_id_from_the_first_prefix(self):
        def ids(*prefixes):
            return [r["id"] for r in self.patched(*[{"name": "n", "prefixes": [p]} for p in prefixes])]
        self.assertEqual(ids("agent-", "RM_v2.", "a.-_b", "---", "..."),
                         ["agent", "rm-v2", "a-b", "project", "project-2"])
        self.assertEqual(ids("agent-", "agent_", "Agent."), ["agent", "agent-2", "agent-3"])
        self.assertEqual(ids("other-"), ["other-2"])  # `other` holds what is left over
        # An id that was given wins, wherever it stands in the list.
        rules = self.patched({"name": "new", "prefixes": ["agent-x"]}, dict(self.AGENT, id="agent-x"))
        self.assertEqual([r["id"] for r in rules], ["agent-x-2", "agent-x"])
        # Cut to the length an id may have, with room for the number.
        long = ids("x" * 40, "x" * 39 + "-")
        self.assertEqual(long, ["x" * 32, "x" * 29 + "-2"])
        for pid in long:
            self.assertEqual(self.patched(dict(self.AGENT, id=pid))[0]["id"], pid)

    def test_refused(self):
        a = self.AGENT
        for rule, text in (
                ("agent-", "格式不对"), (dict(a, color=1), "未知的设置：color"),
                (dict(a, name=""), "名称"), (dict(a, name="n" * 25), "名称"), (dict(a, name="a\x07b"), "名称"),
                (dict(a, name=5), "名称"), ({"id": "agent", "prefixes": ["agent-"]}, "名称"),
                (dict(a, prefixes=[]), "任务名开头"), (dict(a, prefixes=" , "), "任务名开头"), (dict(a, prefixes=None), "任务名开头"),
                (dict(a, prefixes=[""]), "任务名开头"), (dict(a, prefixes=["x" * 41]), "任务名开头"), (dict(a, prefixes=[5]), "任务名开头"),
                (dict(a, prefixes=["a/b"]), "“a/b”"), (dict(a, prefixes=["a b"]), "用逗号分开"),
                (dict(a, prefixes=["训练"]), "任务名开头"), (dict(a, prefixes=["a\x00"]), "“a□”"),
                (dict(a, prefixes=["p%d" % n for n in range(9)]), "最多 8 个"),
                (dict(a, slot=8), "颜色"), (dict(a, slot=-1), "颜色"), (dict(a, slot=True), "颜色"),
                (dict(a, slot="red"), "颜色"), (dict(a, id="Agent"), "id"), (dict(a, id="-a"), "id"),
                (dict(a, id="a" * 33), "id"), (dict(a, id=5), "id"), (dict(a, id="other"), "other")):
            msg = self.refused(rule)
            self.assertIn(text, msg)
            self.assertIn("项目 1 ", msg)
        self.assertIn("项目 2 的id和项目 1 的相同", self.refused(a, dict(a, slot=1)))
        self.assertIn("项目 3 的颜色和项目 1 的相同", self.refused(a, dict(a, id="b", slot=1), dict(a, id="c")))
        rules = [{"name": "n", "prefixes": ["p%d-" % n]} for n in range(25)]
        self.assertEqual(len(self.patched(*rules[:24])), 24)
        self.assertIn("最多 24 个", self.refused(*rules))
        for bad in ({"agent": self.AGENT}, "agent-", 1):
            with self.assertRaises(ConfigError):
                apply_patch(config.DEFAULTS, {"projects": bad})

    def test_one_bad_rule_in_the_file_does_not_cost_the_others(self):
        good = {"name": "评测", "prefixes": ["eval-"]}
        with self.assertLogs("scpanel.config", "WARNING"):
            cfg = config.from_file_data({"projects": [self.AGENT, "x", dict(self.AGENT, name="twice"), good]})
        self.assertEqual(cfg["projects"], [self.AGENT, dict(good, id="eval")])
        with self.assertLogs("scpanel.config", "WARNING"):
            self.assertEqual(config.from_file_data({"projects": {"a": 1}})["projects"], [])

    def test_saved_and_read_back(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            ConfigStore(path).update({"projects": [{"name": "长上下文", "prefixes": "longctx-"}]}, from_api=True)
            self.assertEqual(ConfigStore(path).get()["projects"],
                             [{"id": "longctx", "name": "长上下文", "prefixes": ["longctx-"]}])

    def test_demo_projects(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            cfg = ConfigStore(path, demo=True).get()
            self.assertEqual([p["name"] for p in cfg["projects"]], ["Agent RL", "奖励模型", "长上下文", "评测"])
            self.assertEqual(self.patched(*cfg["projects"]), cfg["projects"])  # they pass their own check
            # A demo copy from before projects existed gets them as well; a later choice is kept.
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"workspace": "demo-ws", "user_name": "L900000001"}, f)
            self.assertEqual(len(ConfigStore(path, demo=True).get()["projects"]), 4)
            ConfigStore(path, demo=True).update({"projects": []})
            self.assertEqual(ConfigStore(path, demo=True).get()["projects"], [])
            self.assertEqual(ConfigStore(os.path.join(d, "real.json")).get()["projects"], [])


class LogsAndPoolSettingsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.realpath(tmp.name)

    @staticmethod
    def pool(value, **kw):
        return apply_patch(config.DEFAULTS, {"pool": value}, **kw)["pool"]

    def refused(self, value, **kw):
        with self.assertRaises(ConfigError, msg=str(value)) as ctx:
            self.pool(value, **kw)
        return str(ctx.exception)

    def test_defaults_and_merge(self):
        self.assertEqual(config.DEFAULTS["logs"], {"enabled": True})
        self.assertEqual(config.DEFAULTS["pool"], {"enabled": True, "dir": ""})
        cfg = apply_patch(config.DEFAULTS, {"logs": {"enabled": False}, "pool": {"dir": self.dir}})
        self.assertEqual(cfg["logs"], {"enabled": False})
        self.assertEqual(cfg["pool"], {"enabled": True, "dir": self.dir})
        self.assertEqual(apply_patch(cfg, {"pool": {"enabled": False}})["pool"], {"enabled": False, "dir": self.dir})

    def test_refused(self):
        for patch in ({"logs": True}, {"logs": {"enabled": "maybe"}}, {"logs": {"lines": 5}},
                      {"pool": "on"}, {"pool": {"enabled": None}}, {"pool": {"path": "/x"}}):
            with self.assertRaises(ConfigError, msg=str(patch)):
                apply_patch(config.DEFAULTS, patch)
        for bad in ("relay", "./relay", self.dir + "\n", "/a\x00b", "/" + "x" * 1024, 5, ["/x"]):
            self.assertTrue(self.refused({"dir": bad}).startswith("卡池目录"), bad)

    def test_dir_is_stored_as_an_absolute_path(self):
        self.assertEqual(self.pool({"dir": None})["dir"], "")
        self.assertEqual(self.pool({"dir": "  "})["dir"], "")
        self.assertEqual(self.pool({"dir": " %s " % self.dir})["dir"], self.dir)
        with mock.patch.dict(os.environ, {"HOME": self.dir, "USERPROFILE": self.dir}):
            self.assertEqual(self.pool({"dir": "~/relay"})["dir"], self.dir + "/relay")

    def test_api_may_only_name_a_directory_of_this_user(self):
        env = {"USERPROFILE": self.dir}  # Windows looks at the place, not at the owner
        with mock.patch.dict(os.environ, env):
            self.assertEqual(self.pool({"dir": self.dir}, from_api=True)["dir"], self.dir)
            missing = os.path.join(self.dir, "missing")
            self.assertIn("不存在", self.refused({"dir": missing}, from_api=True))
            path = os.path.join(self.dir, "file")
            with open(path, "w", encoding="utf-8"):
                pass
            self.assertIn("不是文件夹", self.refused({"dir": path}, from_api=True))
            # Other keys of a pool whose directory is gone can still be changed.
            cfg = apply_patch(config.DEFAULTS, {"pool": {"dir": missing}})
            cfg = apply_patch(cfg, {"pool": {"dir": missing, "enabled": False}}, from_api=True)
            self.assertEqual(cfg["pool"], {"enabled": False, "dir": missing})
            self.assertEqual(apply_patch(cfg, {"pool": {"dir": ""}}, from_api=True)["pool"]["dir"], "")

    @unittest.skipIf(os.name != "posix", "POSIX owners")
    def test_api_refuses_a_directory_of_somebody_else(self):
        with mock.patch.object(os, "getuid", return_value=os.getuid() + 1):
            msg = self.refused({"dir": self.dir}, from_api=True)
            self.assertIn("不属于我", msg)
            self.assertIn("config.json", msg)
            self.assertEqual(self.pool({"dir": self.dir})["dir"], self.dir)  # a hand edit is not limited

    def test_windows_wants_a_directory_in_the_profile(self):
        profile, public = os.path.join(self.dir, "Users", "me"), os.path.join(self.dir, "Users", "Public")
        inside = os.path.join(profile, "relay")
        for d in (inside, public):
            os.makedirs(d)
        with mock.patch.object(config, "_WINDOWS", True), \
                mock.patch.dict(os.environ, {"USERPROFILE": profile, "LOCALAPPDATA": ""}):
            self.assertEqual(self.pool({"dir": inside}, from_api=True)["dir"], inside)
            real, looked_at = os.path.realpath, []
            with mock.patch.object(os.path, "realpath", lambda p, **kw: looked_at.append(p) or real(p, **kw)):
                self.assertIn("不属于我", self.refused({"dir": public}, from_api=True))
            self.assertNotIn(public, looked_at)  # judged by its name alone
            self.assertIn("不存在", self.refused({"dir": os.path.join(profile, "missing")}, from_api=True))
            try:
                os.symlink(public, os.path.join(profile, "link"))
            except (OSError, NotImplementedError):
                return  # links need a privilege on Windows
            self.assertIn("不属于我", self.refused({"dir": os.path.join(profile, "link")}, from_api=True))


if __name__ == "__main__":
    unittest.main()

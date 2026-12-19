import json
import os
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
               {"notify": {"source_error_cycles": 0}}, {"port": 70000}]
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
        self.assertEqual(apply_patch(self.base, {"ui": {"k%d" % i: i for i in range(24)}})["ui"]["k23"], 23)

    def test_ui_rejects_bad_shapes(self):
        bad = ["dark", ["theme"], None, {"k%d" % i: i for i in range(25)},
               {"Theme": 1}, {"1st": 1}, {"_x": 1}, {"a-b": 1}, {"x" * 33: 1}, {"": 1}, {"theme\n": 1},
               {"theme": None}, {"theme": {"nested": 1}}, {"theme": [1]}, {"theme": "x" * 65},
               {"theme": "a\tb"}, {"theme": "a\x00"}, {"theme": "\x7f"}, {"n": float("nan")},
               {"n": float("inf")}]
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
        self.assertTrue(msg.startswith("sco 路径"), msg)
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
        self.assertTrue(msg.startswith("sco 路径"), msg)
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
            for bad in ("{not json", "[1, 2]"):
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
        self.assertFalse(config.DEFAULTS["notify"]["gpu_idle"])

    def test_patch_merges_and_validates(self):
        cfg = config.apply_patch(config.DEFAULTS, {"gpu": {"interval_seconds": 600}, "notify": {"gpu_idle": True}})
        self.assertEqual(cfg["gpu"]["interval_seconds"], 600)
        self.assertEqual(cfg["gpu"]["concurrency"], 3)  # untouched keys stay
        self.assertTrue(cfg["notify"]["gpu_idle"])
        for bad, text in (({"interval_seconds": 119}, "显卡采样间隔"), ({"concurrency": 7}, "显卡采样并发数"),
                          ({"concurrency": 0}, "显卡采样并发数"), ({"timeout_seconds": 5}, "显卡采样单次超时"),
                          ({"max_nodes": 0}, "每轮最多采样节点数"), ({"enabled": "maybe"}, "gpu.enabled"),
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


class AossSettingsTests(unittest.TestCase):
    def test_defaults_are_off(self):
        a = config.DEFAULTS["aoss"]
        self.assertFalse(a["enabled"])
        self.assertEqual(a["buckets"], [])
        self.assertEqual(a["endpoint"], "https://aoss.cn-sh-01b.sensecoreapi-oss.cn")
        self.assertEqual((a["region"], a["profile"], a["credentials_file"]), ("cn-sh-01b", "default", ""))
        self.assertEqual((a["poll_seconds"], a["max_pages"], a["path_style"]), (1800, 20, False))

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
                ({"poll_seconds": 299}, "AOSS 扫描间隔"), ({"poll_seconds": 86401}, "AOSS 扫描间隔"),
                ({"max_pages": 0}, "AOSS 每次最多页数"), ({"max_pages": 1001}, "AOSS 每次最多页数"),
                ({"endpoint": "http://aoss.cn-sh-01b.sensecoreapi-oss.cn"}, "AOSS 地址"),
                ({"endpoint": "https://aoss.cn-sh-01b.sensecoreapi-oss.cn/path"}, "AOSS 地址"),
                ({"endpoint": "https://user@host.example"}, "AOSS 地址"), ({"endpoint": ""}, "AOSS 地址"),
                ({"endpoint": "https://host.example:0"}, "AOSS 地址"),
                ({"buckets": ["Demo"]}, "AOSS 存储桶"), ({"buckets": ["ab"]}, "AOSS 存储桶"),
                ({"buckets": ["a..b"]}, "AOSS 存储桶"), ({"buckets": ["demo-bucket/../x"]}, "AOSS 存储桶"),
                ({"buckets": ["demo-bucket/a\nb"]}, "AOSS 存储桶"),
                ({"buckets": ["bucket-%d" % i for i in range(9)]}, "最多 8 个"), ({"buckets": 3}, "AOSS 存储桶"),
                ({"region": "CN"}, "AOSS 区域"), ({"region": ""}, "AOSS 区域"),
                ({"profile": "-x"}, "AOSS profile 名"), ({"credentials_file": "a\x00b"}, "AOSS 凭据文件"),
                ({"enabled": "maybe"}, "aoss.enabled"), ({"secret": "x"}, "未知的 AOSS 设置")):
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
        self.assertTrue(str(ctx.exception).startswith("AOSS 地址"))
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
        self.assertEqual(cfg["aoss"]["max_pages"], 20)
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


if __name__ == "__main__":
    unittest.main()

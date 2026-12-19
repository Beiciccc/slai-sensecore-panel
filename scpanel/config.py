"""Configuration: defaults, validation and an atomic, thread-safe file store."""

import copy
import json
import logging
import math
import os
import re
import stat
import threading
from urllib.parse import urlsplit

log = logging.getLogger("scpanel.config")

_WINDOWS = os.name == "nt"
# Without O_BINARY, a descriptor from os.open is in text mode on Windows and the C runtime
# turns every "\n" into "\r\n" a second time, after the text layer already did.
O_BINARY = getattr(os, "O_BINARY", 0)

DEFAULTS = {
    "sco_path": "",
    "profile": "",
    "workspace": "",
    "user_name": "",
    "afs_volume_id": "",
    "afs_dir": "",
    "poll_seconds": 30,
    "cci_poll_seconds": 60,
    "afs_poll_seconds": 300,
    "history_hours": 24,
    "retention_days": 14,
    "reserved_quota_gpus": 1,
    "show_other_users": True,
    "ui_refresh_seconds": 5,
    "notify": {
        "enabled": True,
        "job_running": True,
        "job_finished": True,
        "job_failed": True,
        "queue_long_minutes": 120,
        "afs_warn_pct": 90,
        "reserved_idle_minutes": 10,
        "source_error_cycles": 3,
        "gpu_idle": False,
    },
    # GPU sampling: a read-only nvidia-smi query run over `sco acp jobs exec` in my own
    # running nodes (see gpu.py).
    "gpu": {
        "enabled": True,
        "interval_seconds": 300,
        "concurrency": 3,
        "timeout_seconds": 45,
        "max_nodes": 64,
    },
    # AOSS object storage (S3 compatible): bucket usage from ListObjectsV2, signed with an
    # AccessKey read from a credentials file (see aoss.py). Off until the user turns it on.
    "aoss": {
        "enabled": False,
        "endpoint": "https://aoss.cn-sh-01b.sensecoreapi-oss.cn",
        "region": "cn-sh-01b",
        "buckets": [],
        "path_style": False,
        "credentials_file": "",
        "profile": "default",
        "poll_seconds": 1800,
        "max_pages": 20,
    },
    "port": 8765,
    # Display preferences of the web page (theme, chart ranges, ...). A flat object
    # written by the front end; the backend only validates its shape.
    "ui": {},
}

# Synthetic values used by demo mode; the AFS volume is discovered from job mounts.
DEMO_DEFAULTS = {
    "workspace": "demo-ws",
    "user_name": "L900000001",
}
# Demo buckets: one listed in full, one larger than the default page cap and one that
# refuses the listing, so every state of the storage page has something to show.
DEMO_AOSS = {"enabled": True, "buckets": ["demo-bucket", "demo-archive", "demo-locked"]}

_NAME_RE = re.compile(r"^[A-Za-z0-9._/-]*$")
_UUID_RE = re.compile(r"^[0-9A-Fa-f-]*$")
_PROFILE_RE = re.compile(r"^(?:[A-Za-z0-9][A-Za-z0-9._-]*)?$")
_UI_KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")  # used with fullmatch
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
UI_MAX_KEYS = 24
UI_MAX_STR = 64

# key -> (min, max) for integer fields
_INT_RANGES = {
    "poll_seconds": (15, 600),
    "cci_poll_seconds": (30, 3600),
    "afs_poll_seconds": (60, 86400),
    "history_hours": (1, 72),
    "retention_days": (1, 90),
    "reserved_quota_gpus": (0, 1024),
    "ui_refresh_seconds": (2, 600),
    "port": (0, 65535),
}
_NOTIFY_INT_RANGES = {
    "queue_long_minutes": (0, 10080),
    "afs_warn_pct": (1, 100),
    "reserved_idle_minutes": (0, 1440),
    "source_error_cycles": (1, 100),
}
_NOTIFY_BOOLS = ("enabled", "job_running", "job_finished", "job_failed", "gpu_idle")
_GPU_INT_RANGES = {
    "interval_seconds": (120, 86400),
    "concurrency": (1, 6),
    "timeout_seconds": (20, 300),
    "max_nodes": (1, 1000),
}
_GPU_BOOLS = ("enabled",)
_AOSS_INT_RANGES = {
    "poll_seconds": (300, 86400),
    "max_pages": (1, 1000),
}
_AOSS_BOOLS = ("enabled", "path_style")
AOSS_MAX_BUCKETS = 8
# The settings page may only point AOSS at hosts in this domain (see check_trusted_endpoint).
AOSS_TRUSTED_DOMAIN = "sensecoreapi-oss.cn"
_LABEL_RE = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_ENDPOINT_RE = re.compile(r"https://(%s(?:\.%s)+)(?::(\d{1,5}))?/?" % (_LABEL_RE, _LABEL_RE), re.I)
# S3 bucket names: 3 to 63 lower-case letters, digits, dots and hyphens.
_BUCKET_RE = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
_REGION_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_AOSS_PROFILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# Items of a list given as one string: commas (also full-width ones) or line breaks, never
# spaces, which a folder name may contain.
_LIST_SPLIT_RE = re.compile(r"[,，\r\n]+")
# Nested objects whose keys are merged into the current values on update.
_NESTED = ("notify", "gpu", "aoss")

_LABELS = {
    "poll_seconds": "任务轮询间隔",
    "cci_poll_seconds": "CCI 轮询间隔",
    "afs_poll_seconds": "AFS 轮询间隔",
    "history_hours": "历史窗口",
    "retention_days": "数据保留天数",
    "reserved_quota_gpus": "标准卡配额",
    "ui_refresh_seconds": "界面刷新间隔",
    "port": "端口",
    "queue_long_minutes": "排队过久阈值",
    "afs_warn_pct": "AFS 告警阈值",
    "reserved_idle_minutes": "标准卡空闲阈值",
    "source_error_cycles": "数据源失败轮数",
    "interval_seconds": "显卡采样间隔",
    "concurrency": "显卡采样并发数",
    "timeout_seconds": "显卡采样单次超时",
    "max_nodes": "每轮最多采样节点数",
    "aoss.poll_seconds": "AOSS 扫描间隔",
    "aoss.max_pages": "AOSS 每次最多页数",
}


class ConfigError(ValueError):
    pass


def _as_int(key, value, lo, hi):
    label = _LABELS.get(key, key)
    if isinstance(value, bool):
        raise ConfigError("%s 必须是整数" % label)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    elif isinstance(value, str) and re.match(r"^\s*-?\d+\s*$", value):
        value = int(value)
    if not isinstance(value, int):
        raise ConfigError("%s 必须是整数" % label)
    if value < lo or value > hi:
        raise ConfigError("%s 必须在 %d 到 %d 之间" % (label, lo, hi))
    return value


def _as_bool(key, value):
    if isinstance(value, bool):
        return value
    if value in ("true", "1", 1):
        return True
    if value in ("false", "0", 0):
        return False
    raise ConfigError("%s 必须是 true 或 false" % key)


def _as_str(key, value, pattern, what, max_len=256):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ConfigError("%s 必须是字符串" % key)
    value = value.strip()
    if len(value) > max_len or (pattern is not None and not pattern.fullmatch(value)):
        raise ConfigError("%s 只能包含%s" % (key, what))
    return value


def _validate_ui(value):
    if not isinstance(value, dict):
        raise ConfigError("ui 必须是对象")
    if len(value) > UI_MAX_KEYS:
        raise ConfigError("ui 最多 %d 项" % UI_MAX_KEYS)
    out = {}
    for k, v in value.items():
        if not isinstance(k, str) or not _UI_KEY_RE.fullmatch(k):
            raise ConfigError("ui 的键名只能是小写字母开头的小写字母、数字和下划线（最长 32 个字符）")
        if isinstance(v, bool):
            pass
        elif isinstance(v, (int, float)):
            if isinstance(v, float) and not math.isfinite(v):
                raise ConfigError("ui.%s 必须是有限的数字" % k)
        elif isinstance(v, str):
            if len(v) > UI_MAX_STR or _CONTROL_RE.search(v):
                raise ConfigError("ui.%s 必须是不超过 %d 个字符、不含控制字符的字符串" % (k, UI_MAX_STR))
        else:
            raise ConfigError("ui.%s 只能是布尔值、数字或字符串" % k)
        out[k] = v
    return out


def _printable(text, limit=64):
    """``text`` for an error message, or a placeholder when it has control characters."""
    return text[:limit] if not _CONTROL_RE.search(text) else "（含控制字符）"


def normalize_bucket_spec(text):
    """``bucket`` or ``bucket/folder/...`` in its normal form; raises ConfigError.

    A folder is a key prefix ending in ``/``: the scan then lists only that folder and
    sums its sizes per subfolder."""
    if not isinstance(text, str):
        raise ConfigError("AOSS 存储桶必须是字符串")
    bucket, _, prefix = text.strip().partition("/")
    if (not _BUCKET_RE.fullmatch(bucket) or ".." in bucket or ".-" in bucket or "-." in bucket):
        raise ConfigError("AOSS 存储桶“%s”不是合法的桶名：3 到 63 个小写字母、数字、点或短横线，"
                          "以字母或数字开头和结尾%s" % (_printable(bucket),
                                                    "；多个桶请用逗号分开" if re.search(r"\s", bucket) else ""))
    if len(prefix) > 512 or _CONTROL_RE.search(prefix) or "\\" in prefix:
        raise ConfigError("AOSS 存储桶“%s”后面的文件夹太长或含有不能用的字符" % bucket)
    parts = [p for p in prefix.split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise ConfigError("AOSS 存储桶“%s”后面的文件夹不能含有 . 或 .. 这样的路径段" % bucket)
    return bucket + ("/" + "/".join(parts) + "/" if parts else "")


def _validate_buckets(value):
    if value is None:
        value = []
    if isinstance(value, str):
        value = [v.strip() for v in _LIST_SPLIT_RE.split(value) if v.strip()]
    if not isinstance(value, list):
        raise ConfigError("AOSS 存储桶必须是列表")
    out = []
    for item in value:
        spec = normalize_bucket_spec(item)
        if spec not in out:
            out.append(spec)
    if len(out) > AOSS_MAX_BUCKETS:
        raise ConfigError("AOSS 存储桶最多 %d 个" % AOSS_MAX_BUCKETS)
    return out


def normalize_endpoint(value):
    """``https://host[:port]`` without a trailing slash; raises ConfigError."""
    if not isinstance(value, str):
        raise ConfigError("AOSS 地址必须是字符串")
    m = _ENDPOINT_RE.fullmatch(value.strip())
    if not m or len(m.group(1)) > 253 or (m.group(2) and not 0 < int(m.group(2)) <= 65535):
        raise ConfigError("AOSS 地址必须是 https:// 开头、不带路径的地址，"
                          "例如 https://aoss.cn-sh-01b.sensecoreapi-oss.cn")
    return "https://" + m.group(1).lower() + (":" + m.group(2) if m.group(2) else "")


def check_trusted_endpoint(url):
    """Raise ConfigError unless ``url`` is a host in AOSS_TRUSTED_DOMAIN.

    Applied when the endpoint is changed through the HTTP API: requests are signed with
    the user's AccessKey, so a leaked API token must not send them to another server.
    Editing config.json by hand is not limited."""
    host = urlsplit(url).hostname or ""
    if host != AOSS_TRUSTED_DOMAIN and not host.endswith("." + AOSS_TRUSTED_DOMAIN):
        raise ConfigError("AOSS 地址在设置页只能是 %s 下的地址（例如 https://aoss.cn-sh-01b.%s）。"
                          "确实要用别的地址时，请先退出面板，再直接编辑数据目录里的 config.json，然后重新打开。"
                          % (AOSS_TRUSTED_DOMAIN, AOSS_TRUSTED_DOMAIN))


def _validate_aoss(value):
    if not isinstance(value, dict):
        raise ConfigError("aoss 必须是对象")
    out = {}
    for k, v in value.items():
        if k in _AOSS_BOOLS:
            out[k] = _as_bool("aoss." + k, v)
        elif k in _AOSS_INT_RANGES:
            lo, hi = _AOSS_INT_RANGES[k]
            out[k] = _as_int("aoss." + k, v, lo, hi)
        elif k == "endpoint":
            out[k] = normalize_endpoint(v)
        elif k == "buckets":
            out[k] = _validate_buckets(v)
        elif k == "region":
            v = v.strip() if isinstance(v, str) else v
            if not isinstance(v, str) or not _REGION_RE.fullmatch(v):
                raise ConfigError("AOSS 区域只能包含小写字母、数字和短横线，例如 cn-sh-01b")
            out[k] = v
        elif k == "profile":
            v = v.strip() if isinstance(v, str) else v
            if not isinstance(v, str) or not _AOSS_PROFILE_RE.fullmatch(v):
                raise ConfigError("AOSS profile 名只能包含字母、数字和 . _ -（不能以符号开头），默认 default")
            out[k] = v
        elif k == "credentials_file":
            v = "" if v is None else v
            if not isinstance(v, str) or len(v.strip()) > 1024 or _CONTROL_RE.search(v):
                raise ConfigError("AOSS 凭据文件必须是不超过 1024 个字符、不含控制字符的路径")
            out[k] = v.strip()
        else:
            raise ConfigError("未知的 AOSS 设置：%s" % k)
    return out


def validate_value(key, value):
    """Validate one top-level key, returning the normalized value."""
    if key in _INT_RANGES:
        lo, hi = _INT_RANGES[key]
        return _as_int(key, value, lo, hi)
    if key in ("workspace", "user_name", "afs_dir"):
        return _as_str(key, value, _NAME_RE, "字母、数字和 . _ / -", 128)
    if key == "afs_volume_id":
        return _as_str(key, value, _UUID_RE, " UUID 字符", 64)
    if key == "profile":
        return _as_str(key, value, _PROFILE_RE, "字母、数字和 . _ -", 64)
    if key == "sco_path":
        value = _as_str(key, value, None, "", 1024)
        if any(ch in value for ch in "\r\n\x00"):
            raise ConfigError("sco_path 含有非法字符")
        return value
    if key == "show_other_users":
        return _as_bool(key, value)
    if key == "ui":
        return _validate_ui(value)
    if key == "notify":
        if not isinstance(value, dict):
            raise ConfigError("notify 必须是对象")
        out = {}
        for k, v in value.items():
            if k in _NOTIFY_BOOLS:
                out[k] = _as_bool(k, v)
            elif k in _NOTIFY_INT_RANGES:
                lo, hi = _NOTIFY_INT_RANGES[k]
                out[k] = _as_int(k, v, lo, hi)
            else:
                raise ConfigError("未知的通知设置：%s" % k)
        return out
    if key == "gpu":
        if not isinstance(value, dict):
            raise ConfigError("gpu 必须是对象")
        out = {}
        for k, v in value.items():
            if k in _GPU_BOOLS:
                out[k] = _as_bool("gpu." + k, v)
            elif k in _GPU_INT_RANGES:
                lo, hi = _GPU_INT_RANGES[k]
                out[k] = _as_int(k, v, lo, hi)
            else:
                raise ConfigError("未知的显卡采样设置：%s" % k)
        return out
    if key == "aoss":
        return _validate_aoss(value)
    raise ConfigError("未知的设置项：%s" % key)


# Every reason starts with the field label "sco 路径" so the settings page can show the
# message next to that field.
_SCO_PATH_HINT = ("如果确实要用这个文件，请先退出面板，再直接编辑数据目录里的 config.json"
                  "（数据目录在设置页底部的“关于”里），然后重新打开。")


def _inside(path, root):
    """True if ``path`` is ``root`` or lies below it (case-insensitive where the OS is)."""
    p = os.path.normcase(os.path.realpath(path))
    for r in {os.path.abspath(root), os.path.realpath(root)}:
        r = os.path.normcase(r)
        try:
            if os.path.commonpath([p, r]) == r:
                return True
        except ValueError:
            pass  # different drives
    return False


# Folders an API-supplied sco_path may lie in on Windows. The profile folders can only be
# written by the user, SYSTEM and administrators by default, and ordinary users cannot write
# below Program Files; folders such as C:\Users\Public, C:\ProgramData or a new folder at a
# drive root are open to every local account.
_WINDOWS_SCO_ROOTS = ("USERPROFILE", "LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)",
                      "ProgramW6432")


def _under(path, root):
    """True if ``path``, taken as it is (links not followed), is ``root`` or lies below it."""
    p = os.path.normcase(path)
    for r in {os.path.abspath(root), os.path.realpath(root)}:
        r = os.path.normcase(r)
        # A drive root (a broken variable) would let everything through.
        if os.path.dirname(r) == r:
            continue
        try:
            if os.path.commonpath([p, r]) == r:
                return True
        except ValueError:
            pass  # different drives
    return False


def _windows_sco_roots():
    return [os.environ[v] for v in _WINDOWS_SCO_ROOTS if os.environ.get(v)]


def check_trusted_sco(path):
    """Raise ConfigError unless ``path`` looks like a sco binary only its owner can change.

    Applied when sco_path is changed through the HTTP API, so a leaked API token cannot
    point the panel at an arbitrary program. Editing config.json by hand is not limited.
    On POSIX the owner and permissions of the file and its folder are checked; on Windows
    the file must lie in the user's profile or in Program Files, outside the temp folders.
    """
    names = ("sco", "sco.exe") if _WINDOWS else ("sco",)

    def fail(reason):
        raise ConfigError("%s%s" % (reason, _SCO_PATH_HINT))

    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        fail("sco 路径必须是绝对路径。")
    name = os.path.basename(path)
    if _WINDOWS:
        name = name.lower()  # file names are case-insensitive there
    if name not in names:
        fail("sco 路径的文件名必须是 %s。" % " 或 ".join(names))
    real = os.path.realpath(path)
    if not os.path.isfile(real) or not os.access(real, os.X_OK):
        fail("sco 路径不是可执行文件。")
    if _WINDOWS:
        # File ACLs are not read on Windows; the location stands in for them. The temporary
        # folders lie inside the profile but are refused, because any program running as
        # the user drops files there.
        for var in ("TEMP", "TMP"):
            root = os.environ.get(var)
            if root and (_inside(path, root) or _inside(real, root)):
                fail("sco 路径在临时目录 %s 里，各种程序都会往那里放文件。" % root)
        # Both the path as given and the file it leads to must lie in an allowed folder: a
        # link in a shared folder could be repointed by another account.
        roots = _windows_sco_roots()
        given = os.path.abspath(path)
        if not (any(_under(given, r) for r in roots) and any(_under(real, r) for r in roots)):
            fail("sco 路径必须在你的用户目录（%USERPROFILE%、%LOCALAPPDATA%）或 "
                 "Program Files 里，其他位置可能被本机其他账户放入文件。")
        return
    if os.name != "posix":
        return
    trusted = (os.getuid(), 0)
    st = os.stat(real)
    if not stat.S_ISREG(st.st_mode):
        fail("sco 路径不是普通文件。")
    if st.st_uid not in trusted:
        fail("sco 路径指向的文件既不属于你，也不属于 root。")
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        fail("sco 路径指向的文件可以被其他用户修改。")
    for d in {os.path.dirname(os.path.abspath(path)), os.path.dirname(real)}:
        try:
            dst = os.stat(d)
        except OSError:
            fail("sco 路径所在的目录无法访问，没法检查它的权限。")
        if dst.st_mode & stat.S_IWOTH:
            fail("sco 路径所在的目录 %s 对所有用户可写。" % d)


def apply_patch(current, patch, from_api=False):
    """Return a new config with ``patch`` applied; raise ConfigError on bad input.

    ``from_api`` marks a change requested over HTTP: a new non-empty sco_path must then
    pass :func:`check_trusted_sco`, a new AOSS endpoint :func:`check_trusted_endpoint`, and
    a new AOSS credentials file must be an absolute path.
    """
    if not isinstance(patch, dict):
        raise ConfigError("请求体必须是 JSON 对象")
    new = copy.deepcopy(current)
    for key, value in patch.items():
        checked = validate_value(key, value)
        if key == "sco_path" and from_api and checked and checked != current.get("sco_path"):
            check_trusted_sco(checked)
        if key == "aoss" and from_api:
            old = current.get("aoss") or {}
            if "endpoint" in checked and checked["endpoint"] != old.get("endpoint"):
                check_trusted_endpoint(checked["endpoint"])
            cred = checked.get("credentials_file")
            if cred and cred != old.get("credentials_file") and not os.path.isabs(os.path.expanduser(cred)):
                raise ConfigError("AOSS 凭据文件必须是绝对路径，或者留空（用数据目录里的 aoss_credentials）")
        if key in _NESTED:
            new[key].update(checked)
        else:
            new[key] = checked
    return new


def from_file_data(data):
    """Merge file contents over defaults, falling back to defaults for bad values."""
    cfg = copy.deepcopy(DEFAULTS)
    if not isinstance(data, dict):
        return cfg
    for key, value in data.items():
        if key not in DEFAULTS:
            continue
        if key in _NESTED and isinstance(value, dict):
            for k, v in value.items():
                try:
                    cfg[key].update(validate_value(key, {k: v}))
                except ConfigError as e:
                    log.warning("ignoring config %s.%s: %s", key, k, e)
            continue
        try:
            cfg[key] = validate_value(key, value)
        except ConfigError as e:
            log.warning("ignoring config %s: %s", key, e)
    return cfg


def effective_afs_dir(cfg):
    if cfg.get("afs_dir"):
        return cfg["afs_dir"]
    if cfg.get("user_name"):
        return "/" + cfg["user_name"]
    return ""


def public_config(cfg):
    """The config subset embedded in snapshots."""
    return {
        "workspace": cfg["workspace"],
        "user_name": cfg["user_name"],
        "poll_seconds": cfg["poll_seconds"],
        "show_other_users": cfg["show_other_users"],
        "reserved_quota_gpus": cfg["reserved_quota_gpus"],
        "ui_refresh_seconds": cfg["ui_refresh_seconds"],
        "history_hours": cfg["history_hours"],
    }


def write_json_atomic(path, data):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | O_BINARY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


class ConfigStore:
    """Holds the current configuration and persists changes atomically.

    The file is read at start. Before each save it is checked again: if it was edited
    while the panel was running, those edits are read back first, so a save (for example
    of a display preference) does not silently undo them.
    """

    def __init__(self, path, demo=False):
        self.path = path
        self.demo = demo
        self._lock = threading.Lock()
        self._sig = None
        data, parsed = self._read()
        if not parsed:
            self._set_aside()
        self._cfg = self._from_data(data)
        if data is None or self._cfg != data:
            self._save()
        else:
            self._sig = self._file_sig()

    def _from_data(self, data):
        cfg = from_file_data(data)
        if self.demo:
            if not cfg["workspace"]:
                cfg.update(DEMO_DEFAULTS)
            if not isinstance(data, dict) or "aoss" not in data:
                # Also demo copies made before AOSS existed get the demo buckets.
                cfg["aoss"].update(copy.deepcopy(DEMO_AOSS))
        return cfg

    def _file_sig(self):
        try:
            st = os.stat(self.path)
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size, st.st_ino)

    def _read(self):
        """``(data, parsed)``: the file contents, or None when missing or unreadable.

        ``parsed`` is False only when the file exists but does not hold a JSON object.
        """
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return None, True
        except ValueError as e:
            log.warning("config is not valid JSON: %s", e)
            return None, False
        except OSError as e:
            log.warning("config unreadable, using defaults: %s", e)
            return None, True
        if not isinstance(data, dict):
            log.warning("config is not a JSON object")
            return None, False
        return data, True

    def _set_aside(self):
        """Keep a config file that cannot be parsed instead of overwriting it with defaults."""
        bad = self.path + ".invalid"
        try:
            os.replace(self.path, bad)
            log.warning("config could not be parsed; moved it to %s and started with defaults", bad)
        except OSError as e:
            log.warning("cannot move the invalid config aside: %s", e)

    def _reload_if_changed(self):
        sig = self._file_sig()
        if sig is None or sig == self._sig:
            return
        data, parsed = self._read()
        if not parsed:
            raise ConfigError("config.json 在面板运行时被改过，但内容不是合法的 JSON 对象。"
                              "请先修正它，再保存设置。")
        if data is None:
            return
        log.info("config was edited outside the panel; reading it back before saving")
        self._cfg = self._from_data(data)
        self._sig = sig

    def _save(self):
        try:
            write_json_atomic(self.path, self._cfg)
        except OSError as e:
            log.warning("cannot write config: %s", e)
            return
        self._sig = self._file_sig()

    def get(self):
        with self._lock:
            return copy.deepcopy(self._cfg)

    def update(self, patch, from_api=False):
        """Validate and apply a partial update; returns the new config."""
        with self._lock:
            self._reload_if_changed()
            new = apply_patch(self._cfg, patch, from_api)
            if new != self._cfg:
                self._cfg = new
                self._save()
            return copy.deepcopy(self._cfg)

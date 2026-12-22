"""Configuration: defaults, validation and an atomic, thread-safe file store."""

import contextlib
import copy
import json
import logging
import os
import re
import stat
import threading
from urllib.parse import urlsplit

from .projects import OTHER, SLOTS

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
    # What is sent as a system notification. ``digest`` is how the news of my runs come: "each" one by itself,
    # one message for "10min", or only the "waves" in which cards are taken back (see notify.Digest).
    "notify": {
        "enabled": True,
        "digest": "each",
        "job_running": True,
        "job_finished": True,
        "job_failed": True,
        "job_reclaimed": True,
        "queue_long_minutes": 120,
        "afs_warn_pct": 90,
        "reserved_idle_minutes": 10,
        "source_error_cycles": 3,
        "gpu_idle": True,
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
        "max_pages": 40,
    },
    # Rules that group my jobs into projects by the start of their display name (see projects.py):
    # {"id", "name", "prefixes", "slot"}. The longest matching start wins, whatever the order of the rules; between
    # two equal ones the first rule. Other jobs are grouped by themselves.
    "projects": [],
    # The log viewer: `sco acp jobs stream-logs` for my own running jobs, opened by hand (see logs.py).
    "logs": {
        "enabled": True,
    },
    # Status files of several schedulers on this computer that share their nodes (see pool.py).
    # An empty dir means the usual place; without files nothing is shown.
    "pool": {
        "enabled": True,
        "dir": "",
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
# The projects of the demo jobs. The slots are fixed, so the pictures in the README keep their colours.
DEMO_PROJECTS = [
    {"id": "agent", "name": "Agent RL", "prefixes": ["agent-"], "slot": 0},
    {"id": "rm", "name": "奖励模型", "prefixes": ["rm-"], "slot": 1},
    {"id": "longctx", "name": "长上下文", "prefixes": ["longctx-"], "slot": 2},
    {"id": "eval", "name": "评测", "prefixes": ["eval-"], "slot": 3},
]

_NAME_RE = re.compile(r"^[A-Za-z0-9._/-]*$")
_UUID_RE = re.compile(r"^[0-9A-Fa-f-]*$")
_PROFILE_RE = re.compile(r"^(?:[A-Za-z0-9][A-Za-z0-9._-]*)?$")
_UI_KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")  # used with fullmatch
# Control characters, and halves of characters, such as one half of an emoji: JSON can carry them, but there is no way
# to write them into a file or an answer.
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]")
UI_MAX_KEYS = 48
UI_MAX_STR = 256  # room for the notices that somebody has put aside
UI_MAX_NUMBER = 2 ** 53  # what a page can count to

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
_NOTIFY_BOOLS = ("enabled", "job_running", "job_finished", "job_failed", "job_reclaimed", "gpu_idle")
DIGESTS = {"each": "逐条", "10min": "十分钟一条", "waves": "回收潮和失败"}  # with the words of the page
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
PROJECTS_MAX = 24
PROJECT_MAX_NAME = 24
PROJECT_MAX_PREFIXES = 8
_PROJECT_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_PREFIX_RE = re.compile(r"[A-Za-z0-9._-]{1,40}")
# Nested objects whose keys are merged into the current values on update.
_NESTED = ("notify", "gpu", "aoss", "logs", "pool")
_GROUPS = {"notify": "通知", "gpu": "显卡采样", "aoss": "对象存储", "logs": "任务日志", "pool": "卡池", "ui": "页面"}

# What the page 设置 calls them (js/parts/form.js). A message about a value begins with that name, so that the page
# can show it at the field.
_LABELS = {
    "workspace": "工作空间",
    "user_name": "账号",
    "reserved_quota_gpus": "标准卡",
    "sco_path": "sco 的位置",
    "profile": "sco 的配置名",
    "afs_volume_id": "AFS 卷",
    "afs_dir": "AFS 目录",
    "poll_seconds": "任务多久取一次",
    "retention_days": "保留记录",
    "show_other_users": "显示其他成员",
    "logs.enabled": "任务日志",
    "pool.enabled": "卡池",
    "pool.dir": "卡池目录",
    "port": "端口",
    "history_hours": "近期任务",
    "ui_refresh_seconds": "页面多久更新一次",
    "cci_poll_seconds": "CCI 容器多久取一次",
    "afs_poll_seconds": "AFS 用量多久取一次",
    "gpu.enabled": "读显卡",
    "gpu.interval_seconds": "多久读一轮",
    "gpu.concurrency": "同时读几个任务",
    "gpu.max_nodes": "一轮最多读几个任务",
    "gpu.timeout_seconds": "一个任务最久等多久",
    "aoss.enabled": "扫描存储桶",
    "aoss.buckets": "存储桶",
    "aoss.poll_seconds": "多久扫描一次",
    "aoss.max_pages": "一个桶最多列几页",
    "aoss.endpoint": "地址",
    "aoss.region": "区域",
    "aoss.path_style": "用路径方式访问",
    "aoss.credentials_file": "凭据文件",
    "aoss.profile": "凭据里的一节",
    "notify.enabled": "系统通知",
    "notify.digest": "怎么发",
    "notify.job_running": "任务开跑",
    "notify.job_finished": "任务跑完或停掉",
    "notify.job_failed": "任务失败",
    "notify.job_reclaimed": "被收回",
    "notify.queue_long_minutes": "等得太久",
    "notify.reserved_idle_minutes": "标准卡空着",
    "notify.gpu_idle": "有卡没在算",
    "notify.afs_warn_pct": "AFS 快满",
    "notify.source_error_cycles": "连续取不到数据",
}


class ConfigError(ValueError):
    pass


def _as_int(key, value, lo, hi):
    label = _LABELS.get(key, key)
    if isinstance(value, bool):
        raise ConfigError("%s必须是整数" % label)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    elif isinstance(value, str) and re.match(r"^\s*-?\d{1,20}\s*$", value):  # Python may refuse to read thousands
        value = int(value)
    if not isinstance(value, int):
        raise ConfigError("%s必须是整数" % label)
    if value < lo or value > hi:
        raise ConfigError("%s必须在 %d 到 %d 之间" % (label, lo, hi))
    return value


def _as_bool(key, value):
    if isinstance(value, bool):
        return value
    if value in ("true", "1", 1):
        return True
    if value in ("false", "0", 0):
        return False
    raise ConfigError("%s必须是 true 或 false" % _LABELS.get(key, key))


def _as_str(key, value, pattern, what, max_len=256):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ConfigError("%s必须是字符串" % _LABELS[key])
    value = value.strip()
    if len(value) > max_len:
        raise ConfigError("%s最长 %d 个字符" % (_LABELS[key], max_len))
    if pattern is not None and not pattern.fullmatch(value):
        raise ConfigError("%s只能有%s" % (_LABELS[key], what))
    return value


def _group(key, value):
    """``value`` if it is what a group of settings has to be."""
    if not isinstance(value, dict):
        raise ConfigError("%s的设置格式不对，应该是一组名字和值" % _GROUPS[key])
    return value


def _validate_ui(value):
    if len(_group("ui", value)) > UI_MAX_KEYS:
        raise ConfigError("页面的设置最多 %d 项" % UI_MAX_KEYS)
    out = {}
    for k, v in value.items():
        if not isinstance(k, str) or not _UI_KEY_RE.fullmatch(k):
            raise ConfigError("页面的设置里有一项的名字不能用，只能是小写字母、数字和下划线，以字母开头，最长 32 个字符")
        if isinstance(v, bool):
            pass
        elif isinstance(v, (int, float)):
            if not -UI_MAX_NUMBER <= v <= UI_MAX_NUMBER:  # NaN is never in a range
                raise ConfigError("页面的设置 %s 不是能用的数字" % k)
        elif isinstance(v, str):
            if len(v) > UI_MAX_STR or _CONTROL_RE.search(v):
                raise ConfigError("页面的设置 %s 最长 %d 个字符，不能换行，也不能有别的控制字符" % (k, UI_MAX_STR))
        else:
            raise ConfigError("页面的设置 %s 只能是开关、数字或文字" % k)
        out[k] = v
    return out


def _printable(text, limit=64):
    """``text`` for an error message, with a box for each control character."""
    return _CONTROL_RE.sub("□", text[:limit])


def normalize_bucket_spec(text):
    """``bucket`` or ``bucket/folder/...`` in its normal form; raises ConfigError.

    A folder is a key prefix ending in ``/``: the scan then lists only that folder and
    sums its sizes per subfolder."""
    if not isinstance(text, str):
        raise ConfigError("存储桶必须是字符串")
    bucket, _, prefix = text.strip().partition("/")
    if (not _BUCKET_RE.fullmatch(bucket) or ".." in bucket or ".-" in bucket or "-." in bucket):
        raise ConfigError("存储桶“%s”不是桶的名字，要 3 到 63 个小写字母、数字、点或短横线，"
                          "以字母或数字开头和结尾%s" % (_printable(bucket),
                                                    "。多个桶请用逗号分开" if re.search(r"\s", bucket) else ""))
    if len(prefix) > 512 or _CONTROL_RE.search(prefix) or "\\" in prefix:
        raise ConfigError("存储桶“%s”后面的文件夹太长或含有不能用的字符" % bucket)
    parts = [p for p in prefix.split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise ConfigError("存储桶“%s”后面的文件夹不能含有 . 或 .. 这样的路径段" % bucket)
    return bucket + ("/" + "/".join(parts) + "/" if parts else "")


def _validate_buckets(value):
    if value is None:
        value = []
    if isinstance(value, str):
        value = [v.strip() for v in _LIST_SPLIT_RE.split(value) if v.strip()]
    if not isinstance(value, list):
        raise ConfigError("存储桶必须是列表")
    out = []
    for item in value:
        spec = normalize_bucket_spec(item)
        if spec not in out:
            out.append(spec)
    if len(out) > AOSS_MAX_BUCKETS:
        raise ConfigError("存储桶最多 %d 个" % AOSS_MAX_BUCKETS)
    return out


def normalize_endpoint(value):
    """``https://host[:port]`` without a trailing slash; raises ConfigError."""
    if not isinstance(value, str):
        raise ConfigError("地址必须是字符串")
    m = _ENDPOINT_RE.fullmatch(value.strip())
    if not m or len(m.group(1)) > 253 or (m.group(2) and not 0 < int(m.group(2)) <= 65535):
        raise ConfigError("地址要以 https:// 开头，后面不带路径，"
                          "例如 https://aoss.cn-sh-01b.sensecoreapi-oss.cn")
    return "https://" + m.group(1).lower() + (":" + m.group(2) if m.group(2) else "")


def check_trusted_endpoint(url):
    """Raise ConfigError unless ``url`` is a host in AOSS_TRUSTED_DOMAIN.

    Applied when the endpoint is changed through the HTTP API: requests are signed with
    the user's AccessKey, so a leaked API token must not send them to another server.
    Editing config.json by hand is not limited."""
    host = urlsplit(url).hostname or ""
    if host != AOSS_TRUSTED_DOMAIN and not host.endswith("." + AOSS_TRUSTED_DOMAIN):
        raise ConfigError("地址在设置页只能是 %s 下的，例如 https://aoss.cn-sh-01b.%s。"
                          "确实要用别的地址时，请先退出面板，再直接编辑数据目录里的 config.json，然后重新打开。"
                          % (AOSS_TRUSTED_DOMAIN, AOSS_TRUSTED_DOMAIN))


def _validate_aoss(value):
    out = {}
    for k, v in _group("aoss", value).items():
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
                raise ConfigError("区域只能有小写字母、数字和短横线，例如 cn-sh-01b")
            out[k] = v
        elif k == "profile":
            v = v.strip() if isinstance(v, str) else v
            if not isinstance(v, str) or not _AOSS_PROFILE_RE.fullmatch(v):
                raise ConfigError("凭据里的一节只能有字母、数字和 . _ -，不能以符号开头，一般是 default")
            out[k] = v
        elif k == "credentials_file":
            v = "" if v is None else v
            if not isinstance(v, str) or len(v.strip()) > 1024 or _CONTROL_RE.search(v):
                raise ConfigError("凭据文件必须是不超过 1024 个字符、不含控制字符的路径")
            out[k] = v.strip()
        else:
            raise ConfigError("未知的 AOSS 设置：%s" % k)
    return out


def _validate_prefixes(what, value):
    if isinstance(value, str):
        value = [v.strip() for v in _LIST_SPLIT_RE.split(value) if v.strip()]
    if not isinstance(value, list) or not value:
        raise ConfigError("%s 至少要有一个任务名开头" % what)
    out = []
    for prefix in value:
        prefix = prefix.strip() if isinstance(prefix, str) else ""
        if not _PREFIX_RE.fullmatch(prefix):
            raise ConfigError("%s 的任务名开头“%s”不能用，只能是 1 到 40 个字母、数字和 . _ -%s" % (
                what, _printable(prefix), "。多个开头请用逗号分开" if re.search(r"\s", prefix) else ""))
        if prefix.lower() not in [p.lower() for p in out]:  # compared without case
            out.append(prefix)
    if len(out) > PROJECT_MAX_PREFIXES:
        raise ConfigError("%s 的任务名开头最多 %d 个" % (what, PROJECT_MAX_PREFIXES))
    return out


def _validate_project(what, rule):
    """One project rule in its normal form; it may still lack an id. ``what`` names it in messages."""
    if not isinstance(rule, dict):
        raise ConfigError("%s 的格式不对，要有名称和任务名开头" % what)
    unknown = set(rule) - {"id", "name", "prefixes", "slot"}
    if unknown:
        raise ConfigError("%s 有未知的设置：%s" % (what, min(unknown)))
    name = rule.get("name")
    name = name.strip() if isinstance(name, str) else ""
    if not 1 <= len(name) <= PROJECT_MAX_NAME or _CONTROL_RE.search(name):
        raise ConfigError("%s 的名称要有 1 到 %d 个字符，不能含控制字符" % (what, PROJECT_MAX_NAME))
    out = {"name": name, "prefixes": _validate_prefixes(what, rule.get("prefixes"))}
    if rule.get("slot") is not None:
        out["slot"] = _as_int("%s 的颜色" % what, rule["slot"], 0, SLOTS - 1)
    pid = rule.get("id")
    if pid not in (None, ""):
        if not isinstance(pid, str) or not _PROJECT_ID_RE.fullmatch(pid) or pid == OTHER:
            raise ConfigError("%s 的 id 只能有小写字母、数字和短横线，最长 32 个字符，不能是 %s" % (what, OTHER))
        out["id"] = pid
    return out


def _project_id(prefix, taken):
    """An id for a rule without one: its first prefix, numbered when that id is ``taken``.

    For ``agent-`` it is ``agent``, the id of the automatic group: a group keeps its colour and
    its past when it gets a rule."""
    base = re.sub(r"[^a-z0-9]+", "-", prefix.lower()).strip("-")[:32].strip("-") or "project"
    pid, n = base, 2
    while pid in taken:
        pid, n = "%s-%d" % (base[:29].strip("-"), n), n + 1
    return pid


def _validate_projects(value):
    if value is None:
        value = []
    if not isinstance(value, list):
        raise ConfigError("项目必须是列表")
    if len(value) > PROJECTS_MAX:
        raise ConfigError("项目最多 %d 个" % PROJECTS_MAX)
    rules = [_validate_project("项目 %d" % n, rule) for n, rule in enumerate(value, 1)]
    for key, label in (("id", "id"), ("slot", "颜色")):
        first = {}
        for n, rule in enumerate(rules, 1):
            if key in rule and first.setdefault(rule[key], n) != n:
                raise ConfigError("项目 %d 的%s和项目 %d 的相同" % (n, label, first[rule[key]]))
    taken = {rule["id"] for rule in rules if "id" in rule} | {OTHER}
    for rule in rules:
        if "id" not in rule:
            rule["id"] = _project_id(rule["prefixes"][0], taken)
            taken.add(rule["id"])
    return rules


def _validate_logs(value):
    for k in _group("logs", value):
        if k != "enabled":
            raise ConfigError("未知的日志设置：%s" % k)
    return {k: _as_bool("logs." + k, v) for k, v in value.items()}


def _validate_pool(value):
    out = {}
    for k, v in _group("pool", value).items():
        if k == "enabled":
            out[k] = _as_bool("pool." + k, v)
        elif k == "dir":
            v = "" if v is None else v
            if isinstance(v, str) and not _CONTROL_RE.search(v):
                v = os.path.expanduser(v.strip())
            if not isinstance(v, str) or len(v) > 1024 or _CONTROL_RE.search(v):
                raise ConfigError("卡池目录必须是不超过 1024 个字符、不含控制字符的路径")
            if v and not os.path.isabs(v):
                raise ConfigError("卡池目录必须是绝对路径，留空就用默认的")
            out[k] = v
        else:
            raise ConfigError("未知的卡池设置：%s" % k)
    return out


def validate_value(key, value):
    """Validate one top-level key, returning the normalized value."""
    if key in _INT_RANGES:
        lo, hi = _INT_RANGES[key]
        return _as_int(key, value, lo, hi)
    if key in ("workspace", "user_name", "afs_dir"):
        return _as_str(key, value, _NAME_RE, "字母、数字和 . _ / -", 128)
    if key == "afs_volume_id":
        return _as_str(key, value, _UUID_RE, " 0–9、a–f 和短横线", 64)
    if key == "profile":
        return _as_str(key, value, _PROFILE_RE, "字母、数字和 . _ -", 64)
    if key == "sco_path":
        value = _as_str(key, value, None, "", 1024)
        if _CONTROL_RE.search(value):
            raise ConfigError("sco 的位置含有不能用的字符")
        return value
    if key == "show_other_users":
        return _as_bool(key, value)
    if key == "ui":
        return _validate_ui(value)
    if key == "notify":
        out = {}
        for k, v in _group("notify", value).items():
            if k in _NOTIFY_BOOLS:
                out[k] = _as_bool("notify." + k, v)
            elif k in _NOTIFY_INT_RANGES:
                lo, hi = _NOTIFY_INT_RANGES[k]
                out[k] = _as_int("notify." + k, v, lo, hi)
            elif k == "digest":
                if not isinstance(v, str) or v not in DIGESTS:
                    raise ConfigError("%s只能选“%s”" % (_LABELS["notify.digest"], "”、“".join(DIGESTS.values())))
                out[k] = v
            else:
                raise ConfigError("未知的通知设置：%s" % k)
        return out
    if key == "gpu":
        out = {}
        for k, v in _group("gpu", value).items():
            if k in _GPU_BOOLS:
                out[k] = _as_bool("gpu." + k, v)
            elif k in _GPU_INT_RANGES:
                lo, hi = _GPU_INT_RANGES[k]
                out[k] = _as_int("gpu." + k, v, lo, hi)
            else:
                raise ConfigError("未知的显卡采样设置：%s" % k)
        return out
    if key == "aoss":
        return _validate_aoss(value)
    if key == "projects":
        return _validate_projects(value)
    if key == "logs":
        return _validate_logs(value)
    if key == "pool":
        return _validate_pool(value)
    raise ConfigError("未知的设置项：%s" % key)


# Every reason starts with the name of the field, "sco 的位置", so that the page can show it there.
_SCO_PATH_HINT = ("确实要用这个文件时，请先退出面板，再直接编辑数据目录里的 config.json，然后重新打开。"
                  "数据目录写在“设置 → 关于”里。")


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
        fail("sco 的位置必须是绝对路径。")
    name = os.path.basename(path)
    if _WINDOWS:
        name = name.lower()  # file names are case-insensitive there
    if name not in names:
        fail("sco 的位置要写到文件，文件名必须是 %s。" % " 或 ".join(names))
    real = os.path.realpath(path)
    if not os.path.isfile(real) or not os.access(real, os.X_OK):
        fail("sco 的位置上没有可以执行的文件。")
    if _WINDOWS:
        # File ACLs are not read on Windows; the location stands in for them. The temporary
        # folders lie inside the profile but are refused, because any program running as
        # the user drops files there.
        for var in ("TEMP", "TMP"):
            root = os.environ.get(var)
            if root and (_inside(path, root) or _inside(real, root)):
                fail("sco 的位置在临时目录 %s 里，各种程序都会往那里放文件。" % root)
        # Both the path as given and the file it leads to must lie in an allowed folder: a
        # link in a shared folder could be repointed by another account.
        roots = _windows_sco_roots()
        given = os.path.abspath(path)
        if not (any(_under(given, r) for r in roots) and any(_under(real, r) for r in roots)):
            fail("sco 的位置必须在我的用户目录或 Program Files 里，别的地方其他用户也能放文件。")
        return
    if os.name != "posix":
        return
    trusted = (os.getuid(), 0)
    st = os.stat(real)
    if not stat.S_ISREG(st.st_mode):
        fail("sco 的位置上不是普通文件。")
    if st.st_uid not in trusted:
        fail("sco 的位置指向的文件既不属于我，也不属于 root。")
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        fail("sco 的位置指向的文件可以被其他用户修改。")
    for d in {os.path.dirname(os.path.abspath(path)), os.path.dirname(real)}:
        try:
            dst = os.stat(d)
        except OSError:
            fail("sco 的位置所在的目录无法访问，没法检查它的权限。")
        if dst.st_mode & stat.S_IWOTH:
            fail("sco 的位置所在的目录 %s 对所有用户可写。" % d)


def _is_mine(path):
    """True if ``path`` belongs to this user; OSError when it is not there.

    Windows gives no owner to compare with, so the path must lie in the user's profile there. Its
    name is checked first: even looking at a network path would send the user's login to that host."""
    if _WINDOWS:
        roots = [os.environ[v] for v in ("USERPROFILE", "LOCALAPPDATA") if os.environ.get(v)]
        return (any(_under(os.path.abspath(path), r) for r in roots)
                and any(_under(os.path.realpath(path), r) for r in roots))
    return os.name != "posix" or os.stat(path).st_uid == os.getuid()


def check_own_directory(path):
    """Raise ConfigError unless ``path`` is a directory that belongs to this user.

    Applied when pool.dir is changed through the HTTP API, so a leaked API token cannot make the
    panel read the files of others. Editing config.json by hand is not limited."""
    try:
        mine = _is_mine(path)
    except OSError:
        mine = None
    if mine is False:
        raise ConfigError("卡池目录不属于我。确实要用它时，请先退出面板，再直接编辑数据目录里的 config.json，"
                          "然后重新打开。")
    if mine is None or not os.path.isdir(path):
        raise ConfigError("卡池目录不存在，或者不是文件夹")


def apply_patch(current, patch, from_api=False):
    """Return a new config with ``patch`` applied; raise ConfigError on bad input.

    ``from_api`` marks a change requested over HTTP: a new non-empty sco_path must then
    pass :func:`check_trusted_sco`, a new AOSS endpoint :func:`check_trusted_endpoint`, a new
    pool directory :func:`check_own_directory`, and a new AOSS credentials file must be an
    absolute path.
    """
    if not isinstance(patch, dict):
        raise ConfigError("设置的格式不对，应该是一组名字和值")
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
                raise ConfigError("凭据文件必须是绝对路径，留空就用数据目录里的 aoss_credentials")
        if key == "pool" and from_api:
            path = checked.get("dir")
            if path and path != (current.get("pool") or {}).get("dir"):
                check_own_directory(path)
        if key in _NESTED:
            new[key].update(checked)
        else:
            new[key] = checked
    return new


def _projects_from_file(value):
    """The rules of a config file; one that is wrong does not cost the others."""
    try:
        return _validate_projects(value)
    except ConfigError as e:
        log.warning("ignoring part of config projects: %s", e)
    rules = []
    for rule in value if isinstance(value, list) else ():
        try:
            rules = _validate_projects(rules + [rule])
        except ConfigError:
            pass
    return rules


def _older_notify(notify):
    """``notify`` of a file of an older version, with the switches that it did not have as they were then. Nobody
    is to hear more or less than before because the panel is a newer one. A file without it is one that somebody
    wrote by hand for such a version."""
    known = dict(notify) if isinstance(notify, dict) else {}
    if "job_failed" in known:
        known.setdefault("job_reclaimed", known["job_failed"])  # that one was for both
    known.setdefault("gpu_idle", False)
    return known


def from_file_data(data):
    """Merge file contents over defaults, falling back to defaults for bad values."""
    cfg = copy.deepcopy(DEFAULTS)
    if not isinstance(data, dict):
        return cfg
    for key, value in dict(data, notify=_older_notify(data.get("notify"))).items():
        if key not in DEFAULTS:
            continue
        if key in _NESTED and isinstance(value, dict):
            for k, v in value.items():
                try:
                    cfg[key].update(validate_value(key, {k: v}))
                except ConfigError as e:
                    log.warning("ignoring config %s.%s: %s", key, k, e)
            continue
        if key == "projects":
            cfg[key] = _projects_from_file(value)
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
        "logs_enabled": cfg["logs"]["enabled"],
    }


def write_json_atomic(path, data):
    """Replace the file as a whole, or leave everything as it was and raise."""
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | O_BINARY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


class ConfigStore:
    """Holds the current configuration and persists changes atomically.

    The file is read at start. Before each save it is checked again: if it was edited
    while the panel was running, those edits are read back first, so a save (for example
    of a display preference) does not silently undo them.

    Settings that cannot be written, because the disk is full for example, count until the
    panel ends. ``unsaved`` is then the reason, an OSError, else None.
    """

    def __init__(self, path, demo=False):
        self.path = path
        self.demo = demo
        self.unsaved = None
        self._lock = threading.Lock()
        self._sig = None
        data, parsed = self._read()
        if not parsed:
            self._set_aside()
        self._cfg = self._from_data(data)
        if data is None or self._cfg != data:
            self._save(self._cfg)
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
            if not isinstance(data, dict) or "projects" not in data:
                cfg["projects"] = copy.deepcopy(DEMO_PROJECTS)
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
        except (ValueError, RecursionError) as e:  # the latter for thousands of brackets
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
            raise ConfigError("config.json 在面板运行时被改过，现在的内容不是合法的 JSON。先改好它，再保存设置。")
        if data is None:
            return
        log.info("config was edited outside the panel; reading it back before saving")
        self._cfg = self._from_data(data)
        self._sig = sig

    def _save(self, cfg):
        """Make ``cfg`` the configuration and write it. It does not count before it is known that it can be written
        in principle: every answer would fail with it."""
        try:
            write_json_atomic(self.path, cfg)
            self._sig, self.unsaved = self._file_sig(), None
        except OSError as e:
            log.warning("cannot write config: %s", e)
            self.unsaved = e
        self._cfg = cfg

    def save_again(self):
        """Another try to write settings that could not be written."""
        with self._lock:
            if self.unsaved is not None:
                with contextlib.suppress(ConfigError):  # somebody is editing the file
                    self._reload_if_changed()
                    self._save(self._cfg)

    def get(self):
        with self._lock:
            return copy.deepcopy(self._cfg)

    def update(self, patch, from_api=False):
        """Validate and apply a partial update; returns the new config."""
        with self._lock:
            self._reload_if_changed()
            new = apply_patch(self._cfg, patch, from_api)
            if new != self._cfg:
                self._save(new)
            return copy.deepcopy(self._cfg)

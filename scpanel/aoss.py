"""AOSS object storage: bucket usage from the S3 API, read-only.

AOSS is SenseCore's S3-compatible object storage. ``sco`` has no command for it, so the
panel lists the configured buckets itself: ListObjectsV2 over HTTPS, signed with AWS
Signature Version 4 (implemented here with hmac and hashlib), 1000 keys per page. Sizes
are summed per bucket and per top-level folder. Every request counts against the tenant's
monthly request budget, so scans are rare (``aoss.poll_seconds``, 30 minutes by default),
at most ``aoss.max_pages`` pages long (the totals of a capped scan are lower bounds), and
the page's "scan now" button works at most once a minute.

The AccessKey is read from a credentials file in the AWS shared-credentials format, written
by the user with ``python3 -m scpanel aoss-key``. Its values never go into config.json, the
snapshot, the log, an exception or an error message: the page only learns whether the file
exists and can be read. Errors carry a kind and a hint written here, never the server's
text (a SignatureDoesNotMatch reply quotes the AccessKey ID and the string that was signed).
"""

import codecs
import configparser
import hashlib
import hmac
import http.client
import logging
import ntpath
import os
import re
import shlex
import socket
import ssl
import stat
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from . import config as config_mod
from . import paths
from .gpu import _HOST as HOST_ID  # the same digest of the host name the GPU marks store
from .metrics import growth_per_day

log = logging.getLogger("scpanel.aoss")

PUBLIC_ENDPOINT = "https://aoss.cn-sh-01b.sensecoreapi-oss.cn"
INTERNAL_HOST_PREFIX = "aoss-internal."
CREDENTIALS_FILE = "aoss_credentials"
SERVICE = "s3"
ALGORITHM = "AWS4-HMAC-SHA256"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
PAGE_KEYS = 1000
REQUEST_TIMEOUT = 30
MAX_RESPONSE = 16 * 1024 * 1024
# A shared ~/.aws/credentials with many profiles and session tokens can pass 64 KiB.
MAX_CREDENTIALS_FILE = 1024 * 1024
MANUAL_MIN_INTERVAL = 60
TICK = 10
FOLDER_LIMIT = 50
GROWTH_DAYS = 7
DAY = 86400.0
# A scan that another copy of the panel started and has not finished is shown as running for
# at most this long; after that the copy is assumed to have died mid-scan.
RUNNING_GRACE = 1800
# A start time further in the future than this means the clock was set back since: an
# interval measured from it would be off by the whole skew, so it is not used.
CLOCK_TOLERANCE = 300
STATE_KEY = "aoss:state"
REQUESTS_KEY = "aoss:requests"
# The request budget is counted per calendar month in China Standard Time.
BUDGET_TZ = 8 * 3600

# AccessKey ID and secret: visible ASCII only. Anything else (a newline from a broken
# file) would end up inside the Authorization header and in the HTTP library's errors.
_KEY_RE = re.compile(r"[\x21-\x7e]{1,256}")
_PROFILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# The Code element of an S3 error reply (MinIO and AWS spell it the same).
_CODE_RE = re.compile(rb"<Code>\s*([A-Za-z][A-Za-z0-9.]{0,63})\s*</Code>")
# S3 replies never carry a DTD; refusing one keeps entity expansion out of the parser.
_DTD_RE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)", re.I)

# How to write the AccessKey, in hints that have no better command (see key_command).
DEFAULT_KEY_COMMAND = "python3 -m scpanel aoss-key"

# System CA bundles, for a Python whose own default locations hold no certificates
# (see fallback_ca_bundle). Only looked at on macOS and Linux, where /etc belongs to root.
CA_BUNDLES = (
    "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu, Arch, Alpine
    "/etc/pki/tls/certs/ca-bundle.crt",  # Fedora, RHEL, CentOS
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # RHEL 7 and later
    "/etc/ssl/ca-bundle.pem",  # openSUSE
    "/etc/ssl/cert.pem",  # macOS, Alpine, the BSDs
)

# Error kinds a new AccessKey can cure. After one of them a bucket is due again before the
# interval is up once the credentials file changes: at once when that attempt sent no request
# (no key could be read), else only when the profile's key differs from the one the server
# refused, and no sooner than KEY_RETRY_MIN after that attempt. A tool that rewrites a shared
# credentials file often thus adds no requests, also with two copies of the panel on one data
# directory (see AossScanner._learn_key). Other kinds (rate limits, network, server errors)
# wait for the interval.
CREDENTIAL_KINDS = ("no_credentials", "bad_credentials", "invalid_key", "signature", "denied", "no_bucket")
# The shortest interval the settings allow (config.py, aoss.poll_seconds).
KEY_RETRY_MIN = 300

# Windows API values used by _pid_alive.
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
ERROR_INVALID_PARAMETER = 87

ERROR_LABELS = {
    "no_credentials": "没有凭据",
    "bad_credentials": "凭据文件格式不对",
    "denied": "被拒绝",
    "invalid_key": "AccessKey 无效",
    "signature": "签名不对",
    "clock_skew": "本机时间不准",
    "region": "区域不对",
    "no_bucket": "桶不存在",
    "redirect": "地址不对",
    "unreachable": "连不上",
    "timeout": "超时",
    "tls": "证书校验失败",
    "rate_limited": "请求过于频繁",
    "server": "服务端错误",
    "parse": "无法解析",
}

_CODE_KINDS = {
    "AccessDenied": "denied",
    "AllAccessDisabled": "denied",
    "AccountProblem": "denied",
    "InvalidAccessKeyId": "invalid_key",
    "SignatureDoesNotMatch": "signature",
    "RequestTimeTooSkewed": "clock_skew",
    "RequestExpired": "clock_skew",
    "AuthorizationHeaderMalformed": "region",
    "InvalidRegion": "region",
    "NoSuchBucket": "no_bucket",
    "InvalidBucketName": "no_bucket",
    "PermanentRedirect": "redirect",
    "TemporaryRedirect": "redirect",
    "Redirect": "redirect",
    "SlowDown": "rate_limited",
    "SlowDownRead": "rate_limited",
    "TooManyRequests": "rate_limited",
    "RequestLimitExceeded": "rate_limited",
}


class Credentials:
    """An AccessKey. Its text form names neither part, so it cannot leak through a log line."""

    __slots__ = ("key_id", "secret")

    def __init__(self, key_id, secret):
        self.key_id = key_id
        self.secret = secret

    def __repr__(self):
        return "<AOSS credentials>"

    __str__ = __repr__


class AossError(Exception):
    """A failed scan or request. ``kind`` is stable; ``hint`` is the text for the page.

    The text of the exception is the kind only, so a traceback shows nothing else."""

    def __init__(self, kind, hint="", status=None, code=None):
        Exception.__init__(self, kind)
        self.kind = kind
        self.hint = hint or hint_for(kind, status=status, code=code)
        self.status = status
        self.code = code

    def info(self, t=None):
        return {"kind": self.kind, "label": ERROR_LABELS.get(self.kind, self.kind), "status": self.status,
                "code": self.code, "hint": self.hint, "at": t}


def hint_for(kind, status=None, code=None, host=None, command=None, virtual=False, dns=False):
    """A plain Chinese explanation of an error kind (no server text, no credentials).

    ``host`` is the host that was contacted, ``command`` how to run ``aoss-key`` on this
    computer (see key_command), ``virtual`` whether the bucket was addressed as a subdomain
    of the endpoint, and ``dns`` whether that name did not resolve."""
    where = host or "AOSS 地址"
    cmd = command or DEFAULT_KEY_COMMAND
    if kind == "no_credentials":
        return ("没有找到 AOSS 凭据。请在终端运行 %s，按提示输入 AccessKey ID 和 Secret"
                "（输入时不显示）；面板会在 10 秒内发现新写入的凭据。" % cmd)
    if kind == "bad_credentials":
        return ("AOSS 凭据文件的格式不对（应为 AWS 凭据文件的格式，保存为 UTF-8 文本），或者 AccessKey 里有空格、"
                "换行这类字符。请重新运行 %s 写一次。" % cmd)
    if kind == "denied":
        return ("AOSS 拒绝了列举请求（%s）。常见原因是租户设置了“禁止公网读，允许公网写”：从你的电脑（公网）"
                "列不出桶里的对象，只有在平台内用内网地址才能看到；也可能是这个 AccessKey 没有这个桶的读权限。"
                "需要在电脑上看到用量时，请联系租户管理员放开公网读，或者确认 AccessKey 的权限；"
                "换了 AccessKey 后，面板会自动用新的 AccessKey 重新扫描（离上次扫描开始至少 5 分钟），想马上看结果可以按“立即扫描”。"
                % (code or ("HTTP %d" % status if status else "AccessDenied")))
    if kind == "invalid_key":
        return "AOSS 不认识这个 AccessKey ID（可能填错了或已停用）。请检查后重新运行 %s。" % cmd
    if kind == "signature":
        return ("请求签名不对：AccessKey Secret 可能填错了（重新运行 %s），"
                "或者本机时间不准（请打开系统的自动校时）。" % cmd)
    if kind == "clock_skew":
        return "本机时间和 AOSS 服务器相差太多，签名被拒绝。请打开系统的自动设置时间，校准后会自动重试。"
    if kind == "region":
        return "签名里的区域和服务器要求的不一致。请检查设置里的“AOSS 区域”（例如 cn-sh-01b）。"
    if kind == "no_bucket":
        return "这个存储桶不存在。请检查桶名，以及 AOSS 地址是不是这个桶所在的站点。"
    if kind == "redirect":
        return "AOSS 要求改用别的地址访问这个桶（HTTP %s），请检查 AOSS 地址和区域。" % (status or "3xx")
    if kind == "unreachable":
        text = ("连不上 %s：请检查网络。内网地址（aoss-internal 开头）只能在平台内使用，"
                "在自己的电脑上请用公网地址 %s。" % (where, PUBLIC_ENDPOINT))
        if virtual and dns:
            text += ("这个“桶名.地址”形式的域名解析不了时，可以在设置里打开“用路径方式访问桶”再试"
                     "（只用 AOSS 地址本身的域名）。")
        return text
    if kind == "timeout":
        return "请求 %s 超过 %d 秒没有完成，可能是网络慢或地址不通；会按扫描间隔自动重试。" % (where, REQUEST_TIMEOUT)
    if kind == "tls":
        text = "和 %s 的 TLS 证书校验失败。" % where
        if virtual:
            text += "证书可能不覆盖“桶名.地址”形式的域名，可以在设置里打开“用路径方式访问桶”再试；"
        return text + ("所在网络的代理拦截 HTTPS，或者本机 Python 没有可用的根证书时也会这样"
                       "（python.org 安装的 Python 请运行它的 Install Certificates.command，或者设置环境变量 SSL_CERT_FILE）。")
    if kind == "rate_limited":
        return "AOSS 要求放慢请求（%s），会按扫描间隔自动重试；也可以把扫描间隔调大。" % (code or "HTTP %s" % (status or 503))
    if kind == "parse":
        return "AOSS 的返回内容无法解析（不是 ListObjectsV2 的结果）。请检查 AOSS 地址是不是 S3 接口的地址。"
    if kind == "server":
        return "AOSS 返回了错误（%s），会按扫描间隔自动重试。" % (code or ("HTTP %d" % status if status else "内部错误"))
    return kind


def _ps_quote(text):
    """``text`` as one PowerShell argument (single quotes take everything literally)."""
    return "'" + text.replace("'", "''") + "'"


def key_command(data_dir=None, frozen=None, windows=None, executable=None, environ=None):
    """The line to type in a terminal to run ``aoss-key`` for this installation.

    From a checkout (and from the macOS app, which runs the package from its Resources
    folder): ``python3 -m scpanel aoss-key`` in the folder that holds the package, ``py`` on
    Windows. From a frozen build: the command-line program, ``scpanel.exe`` next to the
    running program on Windows (PowerShell syntax), the program itself on Linux.
    ``--data-dir`` is added when the panel does not use the default data directory, so the
    key goes where this panel reads it."""
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    windows = os.name == "nt" if windows is None else windows
    quote = _ps_quote if windows else shlex.quote
    args = ["aoss-key"]
    if data_dir:
        env = dict(os.environ if environ is None else environ)
        env.pop("SCPANEL_HOME", None)  # the user's terminal may not have it
        default = paths.data_dir(None, environ=env)
        if os.path.normcase(os.path.abspath(data_dir)) != os.path.normcase(os.path.abspath(default)):
            args += ["--data-dir", quote(data_dir)]
    if frozen:
        exe = executable or sys.executable
        if windows:
            return "& %s %s" % (quote(ntpath.join(ntpath.dirname(exe), "scpanel.exe")), " ".join(args))
        return "%s %s" % (quote(exe), " ".join(args))
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return "cd %s%s%s -m scpanel %s" % (quote(root), "; " if windows else " && ", "py" if windows else "python3",
                                         " ".join(args))


# ------------------------------------------------------------------- SigV4

def uri_encode(text, safe="-_.~"):
    """RFC 3986 percent-encoding as SigV4 wants it: everything but unreserved characters."""
    return urllib.parse.quote(text, safe=safe)


def canonical_uri(path):
    """The path, each segment encoded once (S3 does not encode it a second time)."""
    return uri_encode(path or "/", safe="/-_.~")


def canonical_query(params):
    """``[(name, value)]`` -> the sorted, encoded query string (also used in the URL)."""
    pairs = sorted((uri_encode(str(k)), uri_encode(str(v))) for k, v in params)
    return "&".join("%s=%s" % kv for kv in pairs)


def canonical_request(method, path, params, headers, payload_hash):
    """``(canonical request, signed header names)``. ``headers`` maps names to values."""
    hdrs = {}
    for k, v in headers.items():
        hdrs[k.strip().lower()] = " ".join(str(v).split())
    names = sorted(hdrs)
    lines = "".join("%s:%s\n" % (n, hdrs[n]) for n in names)
    signed = ";".join(names)
    return "\n".join([method, canonical_uri(path), canonical_query(params), lines, signed, payload_hash]), signed


def credential_scope(amz_date, region, service=SERVICE):
    return "%s/%s/%s/aws4_request" % (amz_date[:8], region, service)


def string_to_sign(amz_date, scope, canonical):
    return "\n".join([ALGORITHM, amz_date, scope, hashlib.sha256(canonical.encode("utf-8")).hexdigest()])


def signing_key(secret, date, region, service=SERVICE):
    key = hmac.new(("AWS4" + secret).encode("utf-8"), date.encode("utf-8"), hashlib.sha256).digest()
    for part in (region, service, "aws4_request"):
        key = hmac.new(key, part.encode("utf-8"), hashlib.sha256).digest()
    return key


def authorization(credentials, method, path, params, headers, region, amz_date,
                  payload_hash=EMPTY_SHA256, service=SERVICE):
    """The Authorization header of a SigV4 request.

    ``headers`` are the headers to sign; they must include ``host`` and ``x-amz-date``."""
    canonical, signed = canonical_request(method, path, params, headers, payload_hash)
    scope = credential_scope(amz_date, region, service)
    to_sign = string_to_sign(amz_date, scope, canonical)
    signature = hmac.new(signing_key(credentials.secret, amz_date[:8], region, service),
                         to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return "%s Credential=%s/%s, SignedHeaders=%s, Signature=%s" % (
        ALGORITHM, credentials.key_id, scope, signed, signature)


def amz_date(t):
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(t))


# ------------------------------------------------------------- credentials

def credentials_path(cfg, data_dir):
    """Path of the credentials file: ``aoss.credentials_file``, else the one in the data dir."""
    configured = ((cfg.get("aoss") or {}).get("credentials_file") or "").strip()
    if configured:
        return os.path.abspath(os.path.expanduser(configured))
    return os.path.join(data_dir, CREDENTIALS_FILE) if data_dir else None


def credentials_status(path):
    """Whether the file is there and readable; never its contents."""
    out = {"path": path, "exists": False, "readable": False, "private": None}
    if not path:
        return out
    try:
        st = os.stat(path)
    except OSError:
        return out
    out["exists"] = stat.S_ISREG(st.st_mode)
    out["readable"] = out["exists"] and os.access(path, os.R_OK)
    if out["exists"] and os.name == "posix":
        out["private"] = not st.st_mode & (stat.S_IRWXG | stat.S_IRWXO)
    return out


def file_signature(path):
    """``[mtime_ns, size]`` of the file, to notice when it is written; None if missing."""
    try:
        st = os.stat(path) if path else None
    except OSError:
        return None
    return [st.st_mtime_ns, st.st_size] if st is not None else None


def _parser():
    # Raw: no interpolation, so a secret with "%" in it is read as written.
    return configparser.RawConfigParser()


def valid_key(text):
    """Whether ``text`` can be an AccessKey ID or secret (visible ASCII, no spaces)."""
    return bool(_KEY_RE.fullmatch(text or ""))


def valid_profile(name):
    return bool(_PROFILE_RE.fullmatch(name or ""))


class CredentialsFileError(Exception):
    """A credentials file that cannot be read or safely rewritten. ``reason`` is one of
    ``too_large``, ``unreadable``, ``not_ini`` and ``unsafe``; the text is the reason only."""

    def __init__(self, reason):
        Exception.__init__(self, reason)
        self.reason = reason


def read_credentials_text(path):
    """``(text, encoding)`` of a credentials file, read in full.

    UTF-8 with or without a byte order mark (PowerShell 5.1 and Notepad write one), or UTF-16
    with one (PowerShell 5.1's Out-File without -Encoding). Raises OSError, or
    CredentialsFileError (``too_large`` past MAX_CREDENTIALS_FILE, ``unreadable`` when the
    bytes are not text in one of these encodings)."""
    with open(path, "rb") as f:
        data = f.read(MAX_CREDENTIALS_FILE + 1)
    if len(data) > MAX_CREDENTIALS_FILE:
        raise CredentialsFileError("too_large")
    try:
        if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return data.decode("utf-16"), "utf-16"
        if data.startswith(codecs.BOM_UTF8):
            return data[len(codecs.BOM_UTF8):].decode("utf-8"), "utf-8-sig"
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        raise CredentialsFileError("unreadable") from None


def check_credentials_file(path):
    """None when ``path`` is missing or a credentials file that write_credentials can update,
    else the CredentialsFileError reason (``unreadable`` also for an OSError)."""
    if not os.path.lexists(path):
        return None
    try:
        text, _ = read_credentials_text(path)
        _parser().read_string(text, source=CREDENTIALS_FILE)
    except CredentialsFileError as e:
        return e.reason
    except OSError:
        return "unreadable"
    except configparser.Error:
        return "not_ini"
    return None


def load_credentials(path, profile="default", command=None):
    """Read the AccessKey of ``profile`` from an AWS shared-credentials file.

    Raises AossError(``no_credentials`` or ``bad_credentials``). The parser's own errors
    quote lines of the file, so they are dropped, not chained. ``command`` is how to run
    ``aoss-key`` here, for the hints."""
    cmd = command or DEFAULT_KEY_COMMAND
    if not path:
        raise AossError("no_credentials", hint_for("no_credentials", command=cmd))
    try:
        text, _ = read_credentials_text(path)
    except FileNotFoundError:
        raise AossError("no_credentials", "没有找到 AOSS 凭据文件 %s。请在终端运行 %s，"
                        "按提示输入 AccessKey ID 和 Secret（输入时不显示）；面板会在 10 秒内发现它。"
                        % (path, cmd)) from None
    except CredentialsFileError as e:
        if e.reason == "too_large":
            raise AossError("bad_credentials", "AOSS 凭据文件 %s 超过 %d KB，面板不读这么大的文件。请改用只放 AOSS "
                            "这一节的文件，例如运行 %s 写到数据目录里的 aoss_credentials。"
                            % (path, MAX_CREDENTIALS_FILE // 1024, cmd)) from None
        raise AossError("bad_credentials", "AOSS 凭据文件 %s 不是 UTF-8 文本。请把它另存为 UTF-8，"
                        "或者重新运行 %s 写一次。" % (path, cmd)) from None
    except OSError:
        raise AossError("no_credentials", "AOSS 凭据文件 %s 读不了（权限不够，或者不是普通文件）。"
                        "请重新运行 %s。" % (path, cmd)) from None
    parser = _parser()
    try:
        parser.read_string(text, source=CREDENTIALS_FILE)
    except configparser.Error:
        raise AossError("bad_credentials", hint_for("bad_credentials", command=cmd)) from None
    section = None
    for name in (profile, "profile " + profile):
        if parser.has_section(name):
            section = name
            break
    key_id = parser.get(section, "aws_access_key_id", fallback="").strip() if section else ""
    secret = parser.get(section, "aws_secret_access_key", fallback="").strip() if section else ""
    if not key_id or not secret:
        raise AossError("no_credentials", "AOSS 凭据文件 %s 里没有 [%s] 这一节，或者缺少 aws_access_key_id、"
                        "aws_secret_access_key。请运行 %s --profile %s。" % (path, profile, cmd, profile))
    if not _KEY_RE.fullmatch(key_id) or not _KEY_RE.fullmatch(secret):
        raise AossError("bad_credentials", hint_for("bad_credentials", command=cmd))
    return Credentials(key_id, secret)


# configparser's own patterns: a section header, and the name of an option line.
_SECTION_RE = re.compile(r"\[(?P<header>.+)\]")
_OPTION_NAME_RE = re.compile(r"(?P<option>.*?)\s*[=:]")
_KEY_OPTIONS = ("aws_access_key_id", "aws_secret_access_key")
# Lines as configparser reads them from a string: split at "\n" only.
_LINE_RE = re.compile(r"[^\n]*\n|[^\n]+\Z")


def _line_kinds(lines):
    """For each line: ``(kind, section, option)``, following configparser's reading rules.

    ``kind`` is ``blank``, ``comment``, ``header``, ``option`` or ``cont`` (a continuation of
    the option above it, indented deeper)."""
    out = []
    section = option = None
    indent = 0
    for line in lines:
        value = line.strip()
        if not value:
            out.append(("blank", section, option))
            continue
        if value.startswith(("#", ";")):
            out.append(("comment", section, None))
            continue
        level = len(line) - len(line.lstrip())
        if section is not None and option is not None and level > indent:
            out.append(("cont", section, option))
            continue
        indent = level
        m = _SECTION_RE.match(value)
        if m:
            section, option = m.group("header"), None
            out.append(("header", section, None))
            continue
        m = _OPTION_NAME_RE.match(value)
        option = m.group("option").rstrip().lower() if m else None
        out.append(("option", section, option))
    return out


def _with_profile(text, profile, key_id, secret):
    """``text`` with the AccessKey of ``[profile]`` set. Every other line, comments included,
    is kept as it is; the two keys replace their old lines (or go at the end of the section,
    or in a new section at the end of the file)."""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = _LINE_RE.findall(text)
    kinds = _line_kinds(lines)
    values = {"aws_access_key_id": key_id, "aws_secret_access_key": secret}
    head = next((i for i, (k, sec, _) in enumerate(kinds) if k == "header" and sec == profile), None)
    if head is None:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += nl
        block = ([nl] if lines and lines[-1].strip() else []) + ["[%s]%s" % (profile, nl)]
        block += ["%s = %s%s" % (k, values[k], nl) for k in _KEY_OPTIONS]
        return "".join(lines + block)
    end = next((i for i in range(head + 1, len(lines)) if kinds[i][0] == "header"), len(lines))
    out, done, last = [], set(), None
    for i, line in enumerate(lines):
        kind, sec, opt = kinds[i]
        inside = head < i < end
        if inside and opt in values and kind in ("option", "cont"):
            if kind == "option" and opt not in done:
                # Same indent as the old line: the lines below it are read against it, and
                # an indented option after a line at column 0 would join its value.
                indent = line[:len(line) - len(line.lstrip())]
                ending = line[len(line.rstrip("\r\n")):] or nl
                out.append("%s%s = %s%s" % (indent, opt, values[opt], ending))
                done.add(opt)
                last = len(out)
            continue  # the old value's continuation lines go with it
        out.append(line)
        if i == head or (inside and kind in ("option", "cont")):
            last = len(out)
    missing = ["%s = %s%s" % (k, values[k], nl) for k in _KEY_OPTIONS if k not in done]
    if missing:
        if not out[last - 1].endswith("\n"):
            out[last - 1] += nl
        out[last:last] = missing
    return "".join(out)


def _sections(text):
    parser = _parser()
    parser.read_string(text, source=CREDENTIALS_FILE)
    return {name: dict(parser.items(name, raw=True)) for name in parser.sections()}


def write_credentials(path, profile, key_id, secret):
    """Store an AccessKey under ``[profile]`` of the credentials file at ``path``.

    An existing file is edited as text: its other profiles, comments and line endings stay
    as they are, and the new text is checked to parse to the same profiles plus the new
    key before it is written. A symbolic link stays a link: the file it points to is
    replaced. The new file is written to a temporary file of mode 0600 next to it and moved
    into place, so it is never readable by others, not even for a moment. On Windows the
    mode bits mean little; the file relies on the default permissions of the user's
    folders there. Raises CredentialsFileError, OSError or ValueError (bad arguments)."""
    if not valid_profile(profile):
        raise ValueError("bad profile name")
    if not valid_key(key_id) or not valid_key(secret):
        raise ValueError("AccessKey must be visible ASCII without spaces")
    target = os.path.realpath(path)
    text, encoding = "", "utf-8"
    if os.path.lexists(path):
        text, encoding = read_credentials_text(target)
    try:
        before = _sections(text)
    except configparser.Error:
        raise CredentialsFileError("not_ini") from None
    new = _with_profile(text, profile, key_id, secret)
    expected = dict(before)
    expected[profile] = dict(before.get(profile) or {}, aws_access_key_id=key_id, aws_secret_access_key=secret)
    try:
        ok = _sections(new) == expected
    except configparser.Error:
        ok = False
    if not ok:
        raise CredentialsFileError("unsafe")
    data = new.encode(encoding)
    folder = os.path.dirname(target)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix="." + os.path.basename(target) + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return target


# ------------------------------------------------------------------ client

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Report a redirect as an error: the request was signed for the original host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _has_entries(folder):
    try:
        return bool(os.listdir(folder))
    except OSError:
        return False


def fallback_ca_bundle(verify_paths=None, candidates=CA_BUNDLES, isfile=os.path.isfile):
    """A system CA bundle to add when Python's default locations hold no certificates; None
    when they are fine, or off macOS and Linux.

    Python's ``ssl`` looks only where its OpenSSL was built to look: a python.org Python on
    macOS has nothing there until its Install Certificates.command is run, and the Linux
    build, made on Debian, looks in /usr/lib/ssl, which Fedora, RHEL or Arch do not have.
    SSL_CERT_FILE and SSL_CERT_DIR count as default locations."""
    if os.name != "posix":
        return None  # on Windows the system store is used; a path like /etc would be on C:
    vp = verify_paths or ssl.get_default_verify_paths()
    if vp.cafile or (vp.capath and _has_entries(vp.capath)):
        return None
    for path in candidates:
        if isfile(path):
            return path
    return None


def tls_context():
    """Certificate checks with Python's defaults, plus a system CA bundle when those are empty."""
    ctx = ssl.create_default_context()
    extra = fallback_ca_bundle()
    if extra:
        try:
            ctx.load_verify_locations(cafile=extra)
        except (OSError, ssl.SSLError) as e:
            log.warning("cannot load the CA bundle %s: %s", extra, type(e).__name__)
    return ctx


def build_opener():
    """The default opener: HTTPS with certificate checks, proxies from the environment."""
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=tls_context()), _NoRedirect())


def error_code(body):
    """The ``<Code>`` of an S3 error reply, if it looks like one; never its message."""
    m = _CODE_RE.search(body[:65536] if body else b"")
    return m.group(1).decode("ascii") if m else None


def classify(status, code):
    kind = _CODE_KINDS.get(code or "")
    if kind:
        return kind
    if status in (301, 302, 303, 307, 308):
        return "redirect"
    if status in (401, 403):
        return "denied"
    if status == 404:
        return "no_bucket"
    if status in (429, 503):
        return "rate_limited"
    return "server"


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_list(body, command=None):
    """Parse a ListObjectsV2 reply: ``{"objects": [(key, size)], "truncated", "token"}``.

    Namespaces are ignored. Keys are URL-decoded when the reply says ``EncodingType`` url
    (the panel asks for it, so keys with characters XML cannot carry still parse).
    ``command`` goes into the hint of an error reply (see hint_for)."""
    if not body or _DTD_RE.search(body):
        raise AossError("parse")
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise AossError("parse") from None
    name = _local(root.tag)
    if name == "Error":
        code = error_code(body)
        kind = classify(200, code)
        raise AossError(kind, hint_for(kind, code=code, command=command), code=code)
    if name != "ListBucketResult":
        raise AossError("parse")
    encoded = truncated = False
    token = None
    items = []
    for child in root:
        tag = _local(child.tag)
        if tag == "EncodingType":
            encoded = (child.text or "").strip().lower() == "url"
        elif tag == "IsTruncated":
            truncated = (child.text or "").strip().lower() == "true"
        elif tag == "NextContinuationToken":
            token = (child.text or "").strip() or None
        elif tag == "Contents":
            key = size = None
            for c in child:
                t = _local(c.tag)
                if t == "Key":
                    key = c.text or ""
                elif t == "Size":
                    try:
                        size = int((c.text or "").strip())
                    except ValueError:
                        raise AossError("parse") from None
            if key is None or size is None or size < 0:
                raise AossError("parse")
            items.append((key, size))
    if encoded:
        # S3 (and MinIO) encode keys like a form value: spaces become "+".
        items = [(urllib.parse.unquote_plus(k), s) for k, s in items]
    return {"objects": items, "truncated": truncated, "token": token}


def split_spec(spec):
    """``"bucket/folder/"`` -> ``("bucket", "folder/")``; a plain bucket has prefix ""."""
    bucket, _, prefix = spec.partition("/")
    return bucket, prefix


class AossClient:
    """Signs and sends ListObjectsV2 requests to one endpoint. ``requests`` counts them all.

    ``command`` is how to run ``aoss-key`` on this computer, for the hints of key errors."""

    def __init__(self, endpoint, region, credentials, path_style=False, opener=None,
                 timeout=REQUEST_TIMEOUT, clock=time.time, command=None):
        parts = urllib.parse.urlsplit(endpoint)
        if parts.scheme not in ("https", "http") or not parts.hostname:
            raise AossError("unreachable", "AOSS 地址不对：%s" % endpoint)
        self.scheme = parts.scheme
        self.host = parts.hostname.lower()
        self.port = parts.port
        self.region = region
        self.credentials = credentials
        self.path_style = bool(path_style)
        self.opener = opener or build_opener()
        self.timeout = timeout
        self.clock = clock
        self.command = command
        self.requests = 0

    def _netloc(self, host):
        default = 443 if self.scheme == "https" else 80
        return host if self.port in (None, default) else "%s:%d" % (host, self.port)

    def request_target(self, bucket):
        """``(host, path)`` for a bucket: virtual-hosted, or path style when asked for or when
        the bucket name has a dot (a wildcard certificate covers one label only)."""
        if self.path_style or "." in bucket:
            return self._netloc(self.host), "/" + bucket
        return self._netloc(bucket + "." + self.host), "/"

    def list_page(self, bucket, prefix="", token=None, max_keys=PAGE_KEYS):
        """One page of ListObjectsV2; raises AossError."""
        netloc, path = self.request_target(bucket)
        params = [("list-type", "2"), ("max-keys", str(max_keys)), ("encoding-type", "url")]
        if prefix:
            params.append(("prefix", prefix))
        if token:
            params.append(("continuation-token", token))
        when = amz_date(self.clock())
        headers = {"host": netloc, "x-amz-date": when, "x-amz-content-sha256": EMPTY_SHA256}
        auth = authorization(self.credentials, "GET", path, params, headers, self.region, when)
        url = "%s://%s%s?%s" % (self.scheme, netloc, canonical_uri(path), canonical_query(params))
        req = urllib.request.Request(url, method="GET")
        req.add_header("Host", netloc)
        req.add_header("X-Amz-Date", when)
        req.add_header("X-Amz-Content-Sha256", EMPTY_SHA256)
        req.add_header("Authorization", auth)
        req.add_header("Accept", "application/xml")
        self.requests += 1
        # Virtual-hosted (path "/"): the host contacted is <bucket>.<endpoint host>.
        return parse_list(self._send(req, netloc, path == "/"), self.command)

    def _send(self, req, netloc, virtual):
        """The body of a 200 reply; raises AossError. ``netloc`` is the host actually
        contacted (``<bucket>.<endpoint host>`` when ``virtual``), named in the hints."""
        try:
            resp = self.opener.open(req, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            try:
                body = e.read(65536)
            except Exception:
                body = b""
            finally:
                e.close()
            code = error_code(body)
            raise self._error(classify(e.code, code), status=e.code, code=code) from None
        except urllib.error.URLError as e:
            raise self._network_error(e.reason, netloc, virtual) from None
        except Exception as e:  # sockets, TLS, http.client, a header the library refused
            raise self._network_error(e, netloc, virtual) from None
        try:
            with resp:
                status = getattr(resp, "status", None) or resp.getcode()
                body = resp.read(MAX_RESPONSE + 1)
        except Exception as e:
            raise self._network_error(e, netloc, virtual) from None
        if len(body) > MAX_RESPONSE:
            raise AossError("parse")
        if status != 200:
            code = error_code(body)
            raise self._error(classify(status, code), status=status, code=code)
        return body

    def _error(self, kind, status=None, code=None, host=None, virtual=False, dns=False):
        return AossError(kind, hint_for(kind, status=status, code=code, host=host, command=self.command,
                                        virtual=virtual, dns=dns), status=status, code=code)

    def _network_error(self, reason, host, virtual):
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return self._error("timeout", host=host)
        if isinstance(reason, (ssl.SSLError, ssl.CertificateError)):
            return self._error("tls", host=host, virtual=virtual)
        if isinstance(reason, (OSError, http.client.HTTPException, str)):
            return self._error("unreachable", host=host, virtual=virtual, dns=isinstance(reason, socket.gaierror))
        return AossError("server", "请求 AOSS 时出错（%s）。" % type(reason).__name__)


# --------------------------------------------------------------- processes

def _kernel32():
    """kernel32 with prototypes for the calls of _pid_alive (Windows only)."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.GetExitCodeProcess.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    return k


def _last_error():
    import ctypes
    return ctypes.get_last_error()


def _pid_alive_windows(pid):
    try:
        import ctypes
        from ctypes import wintypes
        k = _kernel32()
    except (OSError, AttributeError, ImportError, ValueError):
        return True
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return _last_error() != ERROR_INVALID_PARAMETER  # access denied: it exists
    try:
        code = wintypes.DWORD()
        if not k.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == STILL_ACTIVE
    finally:
        k.CloseHandle(handle)


def _pid_alive(pid):
    """Whether process ``pid`` of this computer may still be running (True when unsure).

    Never os.kill(pid, 0) on Windows: there it terminates the process."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        return _pid_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # it exists but belongs to someone else
    return True


# ------------------------------------------------------------------- scans

def folder_of(key, prefix=""):
    """The first folder below ``prefix`` that holds ``key`` (``"name/"``), or "" for a file
    directly at that level."""
    rest = key[len(prefix):] if prefix and key.startswith(prefix) else key
    i = rest.find("/")
    return rest[:i + 1] if i >= 0 else ""


def folder_rows(folders, limit=FOLDER_LIMIT):
    """``(rows, other)``: the ``limit`` largest folders, and the rest summed up (or None)."""
    ranked = sorted(folders.items(), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0]))
    rows = [{"name": n, "bytes": b, "objects": o} for n, (b, o) in ranked[:limit]]
    rest = ranked[limit:]
    other = None
    if rest:
        other = {"folders": len(rest), "bytes": sum(v[0] for _, v in rest),
                 "objects": sum(v[1] for _, v in rest)}
    return rows, other


def scan_bucket(client, bucket, prefix="", max_pages=20, stop=None):
    """List a bucket (or one folder of it) page by page and sum the sizes.

    Stops after ``max_pages`` pages: the result is then ``truncated`` and its totals are
    lower bounds. Raises AossError if a page fails (``cancelled`` when ``stop`` is set)."""
    folders = {}
    total = objects = pages = 0
    token = None
    truncated = False
    while True:
        if stop is not None and stop.is_set():
            raise AossError("cancelled", "面板正在退出")
        page = client.list_page(bucket, prefix, token)
        pages += 1
        for key, size in page["objects"]:
            entry = folders.setdefault(folder_of(key, prefix), [0, 0])
            entry[0] += size
            entry[1] += 1
            total += size
            objects += 1
        if not page["truncated"]:
            break
        nxt = page["token"]
        if not nxt or nxt == token or pages >= max(1, max_pages):
            truncated = True  # capped, or the server gave no way on: what was listed is a lower bound
            break
        token = nxt
    rows, other = folder_rows(folders)
    return {"total_bytes": total, "objects": objects, "truncated": truncated, "pages": pages,
            "folders": rows, "folders_total": len(folders), "other": other}


def _month(t):
    return time.strftime("%Y-%m", time.gmtime(t + BUDGET_TZ))


def settings(cfg):
    """``cfg["aoss"]`` with every key present (older configs and hand-made test configs)."""
    out = dict(config_mod.DEFAULTS["aoss"])
    out.update(cfg.get("aoss") or {})
    return out


class AossScanner:
    """Scans the configured buckets on a thread of its own.

    A bucket is due ``aoss.poll_seconds`` after its last attempt started, at once when it
    was never scanned or the connection settings changed, and sooner after an attempt that
    failed because of the key or its permissions once a new key is written (see
    CREDENTIAL_KINDS). The state (last attempt and last good scan of each bucket) is kept in
    the database, so a restart does not scan again before the interval is up, and a second
    copy of the panel on the same data directory sees the scans of the first one instead of
    repeating them.
    """

    def __init__(self, cfg_store, store, data_dir=None, clock=time.time, monotonic=time.monotonic,
                 opener=None, credentials=None, on_scan=None, demo=False):
        self.cfg_store = cfg_store
        self.store = store
        self.data_dir = data_dir
        self.clock = clock
        self.monotonic = monotonic
        self.opener = opener
        self.on_scan = on_scan
        self.demo = demo
        # Returns the Credentials to sign with for a config; raises AossError. The demo
        # passes its own; normally they are read from the file on every scan.
        self._credentials = credentials or self._read_credentials
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        self._running = False
        self._current = None
        self._manual_mono = None  # self.monotonic() of the last press of "scan now"
        self._manual_pending = False
        self._state = None
        self.key_command = key_command(data_dir)
        # Digests of keys, memory only, salted per process; never stored or shown. _tried: the
        # key each spec's last known attempt signed with, spec -> (attempt start, digest), for
        # this process's own attempts and those _learn_key could tell. _key_cache: the key the
        # file holds now, ((path, profile, file signature), digest). _key_seen: ((path,
        # profile), digest, mtime_ns) with the mtime of the oldest version of the file this
        # process found that key in, every version it has read since holding the same key.
        self._key_salt = os.urandom(16)
        self._tried = {}
        self._key_cache = None
        self._key_seen = None

    # ------------------------------------------------------------ lifecycle

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="aoss-scanner", daemon=True)
            self._thread.start()

    def stop(self, join=True):
        self._stop.set()
        self._wake.set()
        if join and self._thread is not None:
            self._thread.join(timeout=2)

    def wake(self):
        """Look again whether a scan is due (after a settings change); never forces one."""
        self._wake.set()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as e:
                log.warning("AOSS scheduling failed: %s", _where(e))
            self._wake.wait(timeout=TICK)
            self._wake.clear()

    def _tick(self):
        cfg = self.cfg_store.get()
        a = settings(cfg)
        with self._lock:
            manual, self._manual_pending = self._manual_pending, False
        if not a["enabled"] or not a["buckets"]:
            return
        if not self.demo:
            # Follow the key in the file even while nothing failed, so that a refusal another
            # copy of the panel gets later can be matched to the key (see _learn_key).
            self._observe_key(cfg)
        state = self._load(force=True)
        now = self.clock()
        due = [spec for spec in a["buckets"] if manual or self._due_at(cfg, spec, state, now) <= now]
        if due:
            self.run_scan(due, manual=manual)

    # -------------------------------------------------------------- state

    def _load(self, force=False):
        with self._lock:
            if self._state is not None and not force:
                return self._state
        try:
            state = self.store.kv_get(STATE_KEY) or {}
        except Exception as e:
            log.warning("cannot read the AOSS state: %s", type(e).__name__)
            state = {}
        if not isinstance(state, dict):
            state = {}
        with self._lock:
            self._state = state
        return state

    def _update(self, spec, fn):
        """Apply ``fn(record)`` to the stored record of ``spec`` (read fresh: another copy
        of the panel may have written meanwhile) and save it."""
        with self._lock:
            state = self._load(force=True)
            rec = dict(state.get(spec) or {})
            fn(rec)
            state = dict(state)
            state[spec] = rec
            try:
                self.store.kv_set(STATE_KEY, state)
            except Exception as e:
                log.warning("cannot save the AOSS state: %s", type(e).__name__)
            self._state = state

    def _conn(self, cfg):
        a = settings(cfg)
        return [a["endpoint"], a["region"], bool(a["path_style"]),
                credentials_path(cfg, self.data_dir) if not self.demo else "demo", a["profile"]]

    def _cred_sig(self, cfg):
        return None if self.demo else file_signature(credentials_path(cfg, self.data_dir))

    def _live_running(self, spec, rec, now):
        """The ``running`` mark of ``spec`` if a scan may really be going on, else None.

        Not honoured: this panel's own mark while it is not scanning that bucket (a save that
        failed), the mark of a process on this computer that has ended (a panel that quit or
        was killed in the middle of a page), a start time in the future (the clock was set
        back since) and a mark older than RUNNING_GRACE."""
        running = rec.get("running")
        if not isinstance(running, dict):
            return None
        started = running.get("started_at")
        if not _number(started) or started > now + CLOCK_TOLERANCE or now - started >= RUNNING_GRACE:
            return None
        pid = running.get("pid")
        if running.get("host", HOST_ID) == HOST_ID:
            if pid == os.getpid():
                with self._lock:
                    if not (self._running and self._current == spec):
                        return None
            elif not _pid_alive(pid):
                return None
        return running

    def _due_at(self, cfg, spec, state, now=None):
        """When ``spec`` should be scanned next (0 means now)."""
        now = self.clock() if now is None else now
        a = settings(cfg)
        rec = state.get(spec) or {}
        att = rec.get("attempt") or {}
        running = self._live_running(spec, rec, now) or {}
        att_started = att.get("started_at") if _number(att.get("started_at")) else 0
        if att_started > now + CLOCK_TOLERANCE:
            att_started = 0  # the clock was set back since that attempt
        started = max(att_started, running.get("started_at") or 0)
        if not started:
            return 0.0
        if att and att.get("conn") != self._conn(cfg):
            return 0.0  # another endpoint, region or key file: the old result says nothing
        due = started + a["poll_seconds"]
        # The last attempt (no newer one is running) failed because of the key.
        if started == att_started and (att.get("error") or {}).get("kind") in CREDENTIAL_KINDS:
            if att.get("requests"):
                self._learn_key(cfg, spec, att, att_started)
            if att.get("cred") != self._cred_sig(cfg):  # and the key file was written since
                if not att.get("requests"):
                    return 0.0  # no key could be read then, nothing was sent: trying again is free
                if self._key_changed(cfg, spec, att_started):
                    return min(due, att_started + KEY_RETRY_MIN)
        return due

    def _key_digest(self, creds):
        return hmac.new(self._key_salt, ("%s\n%s" % (creds.key_id, creds.secret)).encode("utf-8"),
                        hashlib.sha256).digest()

    def _observe_key(self, cfg):
        """The key the file holds now: ``(digest, file signature)``, the digest None when none
        can be read. The file is read again only when its signature changes.

        Also keeps _key_seen. Versions of the file with no readable key leave it as it is:
        an attempt that sent a request did not read one of them."""
        path, profile = credentials_path(cfg, self.data_dir), settings(cfg)["profile"]
        sig = self._cred_sig(cfg)
        ident = (path, profile, sig)
        with self._lock:
            cache = self._key_cache
        if cache is not None and cache[0] == ident:
            digest = cache[1]
        else:
            try:
                digest = self._key_digest(self._credentials(cfg))
            except Exception:  # none can be read: a scan would stop before sending anything
                digest = None
        with self._lock:
            self._key_cache = (ident, digest)
            seen = self._key_seen
            if digest is not None and sig and (seen is None or seen[:2] != ((path, profile), digest)):
                self._key_seen = ((path, profile), digest, sig[0])
        return digest, sig

    def _current_key(self, cfg):
        """Digest of the key the file holds now, None when none can be read."""
        return self._observe_key(cfg)[0]

    def _learn_key(self, cfg, spec, att, att_started):
        """Note in _tried which key the attempt ``att`` of ``spec`` signed with, when another
        copy of the panel on this data directory made it (or this process before a restart).

        That is the key the file holds now when the file is still the version that attempt
        read, or when this process found this key in a version written no later than that one
        and in every version it has read since. Otherwise the key stays unknown, and any
        rewrite of the file counts as a new key (_key_changed). A version that held another
        key for less than one TICK can be missed; then a new key waits for the interval here,
        but the copy that made the attempt still knows its key."""
        with self._lock:
            tried = self._tried.get(spec)
        if tried is not None and tried[0] >= att_started:
            return  # known already, or a newer attempt of this process is
        current, sig = self._observe_key(cfg)
        if current is None:
            return
        read = att.get("cred")
        with self._lock:
            seen = self._key_seen
        same = read == sig or (
            isinstance(read, list) and len(read) == 2 and _number(read[0]) and seen is not None
            and seen[:2] == ((credentials_path(cfg, self.data_dir), settings(cfg)["profile"]), current)
            and seen[2] <= read[0])
        if same:
            with self._lock:
                tried = self._tried.get(spec)
                if tried is None or tried[0] < att_started:
                    self._tried[spec] = (att_started, current)

    def _key_changed(self, cfg, spec, att_started):
        """Whether the file now holds another key than the attempt of ``spec`` that started at
        ``att_started`` signed with. Unknown (see _learn_key) counts as changed."""
        with self._lock:
            tried = self._tried.get(spec)
        if tried is None or tried[0] != att_started:
            return True
        return self._current_key(cfg) != tried[1]

    def _read_credentials(self, cfg):
        return load_credentials(credentials_path(cfg, self.data_dir), settings(cfg)["profile"], self.key_command)

    # --------------------------------------------------------------- scans

    def request_scan(self):
        """The page's "scan now" button; at most once per MANUAL_MIN_INTERVAL seconds."""
        a = settings(self.cfg_store.get())
        if not a["enabled"]:
            return {"ok": False, "reason": "disabled"}
        if not a["buckets"]:
            return {"ok": False, "reason": "no_buckets"}
        # Measured on the monotonic clock: a wall clock set back would block the button.
        mono = self.monotonic()
        with self._lock:
            if self._running:
                return {"ok": True, "started": False, "running": True}
            if self._manual_mono is not None and mono - self._manual_mono < MANUAL_MIN_INTERVAL:
                return {"ok": False, "reason": "rate_limited",
                        "retry_after": int(MANUAL_MIN_INTERVAL - (mono - self._manual_mono)) + 1}
            self._manual_mono = mono
            self._manual_pending = True
        self._wake.set()
        return {"ok": True, "started": True, "running": False}

    def run_scan(self, specs=None, manual=False):
        """Scan ``specs`` (default: every configured bucket) one after another, synchronously.

        Returns ``{spec: result or error info}``, or None when skipped."""
        cfg = self.cfg_store.get()
        a = settings(cfg)
        if not a["enabled"]:
            return None
        specs = [s for s in (specs if specs is not None else a["buckets"]) if s in a["buckets"]]
        with self._lock:
            if self._running or not specs:
                return None
            self._running = True
        out = {}
        try:
            conn, cred_sig = self._conn(cfg), self._cred_sig(cfg)
            try:
                creds, cred_error = self._credentials(cfg), None
            except AossError as e:
                creds, cred_error = None, e
            for spec in specs:
                if self._stop.is_set():
                    break
                out[spec] = self._scan_one(cfg, a, spec, creds, cred_error, conn, cred_sig, manual)
        finally:
            with self._lock:
                self._running = False
                self._current = None
        if self.on_scan is not None and not self._stop.is_set():
            try:
                self.on_scan()
            except Exception as e:
                log.warning("AOSS scan callback failed: %s", _where(e))
        return out

    def _scan_one(self, cfg, a, spec, creds, cred_error, conn, cred_sig, manual):
        bucket, prefix = split_spec(spec)
        started = self.clock()
        t0 = self.monotonic()
        with self._lock:
            self._current = spec
        self._update(spec, lambda r: r.update(running={"started_at": started, "pid": os.getpid(), "host": HOST_ID}))
        client = None
        result = error = None
        try:
            if creds is None:
                raise cred_error
            client = AossClient(a["endpoint"], a["region"], creds, a["path_style"], opener=self.opener,
                                clock=self.clock, command=self.key_command)
            result = scan_bucket(client, bucket, prefix, a["max_pages"], self._stop)
        except AossError as e:
            error = e
        except Exception as e:  # a bug: keep the thread alive, and the message out of the log
            log.warning("AOSS scan of %s failed: %s", spec, _where(e))
            error = AossError("server", "扫描时出现内部错误（%s），详情见 panel.log。" % type(e).__name__)
        requests = client.requests if client is not None else 0
        finished = self.clock()
        duration = round(self.monotonic() - t0, 2)
        self._count_requests(finished, requests)
        if error is not None and error.kind == "cancelled":
            self._update(spec, lambda r: r.pop("running", None))
            return None
        attempt = {"started_at": started, "finished_at": finished, "duration_s": duration, "manual": bool(manual),
                   "requests": requests, "conn": conn, "cred": cred_sig,
                   "error": error.info(finished) if error is not None else None}
        good = None
        if result is not None:
            good = dict(result, started_at=started, finished_at=finished, duration_s=duration, requests=requests,
                        endpoint=a["endpoint"], max_pages=a["max_pages"])
            try:
                self.store.add_aoss_sample(started, spec, result["total_bytes"], result["objects"],
                                           result["truncated"])
                good["growth_bytes_per_day"] = self._growth(spec, finished)
            except Exception as e:
                log.warning("cannot save the AOSS sample: %s", type(e).__name__)
            log.info("AOSS %s: %d objects in %d pages%s", spec, result["objects"], result["pages"],
                     " (capped)" if result["truncated"] else "")
        else:
            log.warning("AOSS scan of %s failed (%s)", spec, error.kind)

        def save(rec):
            rec.pop("running", None)
            rec["attempt"] = attempt
            if good is not None:
                rec["ok"] = good
        self._update(spec, save)
        with self._lock:
            self._tried[spec] = (started, self._key_digest(creds) if creds is not None else None)
        return good if good is not None else attempt["error"]

    def _growth(self, spec, now):
        """Bytes per day over the last week, from complete (not capped) scans only."""
        samples = [(s["t"], s["bytes"]) for s in self.store.aoss_samples_since(now - GROWTH_DAYS * DAY, spec)
                   if not s["truncated"]]
        g = growth_per_day(samples)
        return int(g) if g is not None else None

    def _count_requests(self, now, n):
        if not n:
            return
        month = _month(now)
        with self._lock:
            try:
                cur = self.store.kv_get(REQUESTS_KEY) or {}
                if not isinstance(cur, dict) or cur.get("month") != month:
                    cur = {"month": month, "requests": 0}
                cur["requests"] = int(cur.get("requests") or 0) + int(n)
                self.store.kv_set(REQUESTS_KEY, cur)
            except Exception as e:
                log.warning("cannot count AOSS requests: %s", type(e).__name__)

    # ---------------------------------------------------------------- views

    def status(self, cfg, now):
        """The ``aoss`` block of the snapshot. Holds no credentials, only the file's state."""
        a = settings(cfg)
        state = self._load()
        with self._lock:
            running, current, manual_mono = self._running, self._current, self._manual_mono
        path = credentials_path(cfg, self.data_dir)
        if self.demo:
            cred = {"path": None, "exists": True, "readable": True, "private": True, "demo": True}
        else:
            cred = dict(credentials_status(path), demo=False)
        cred["profile"] = a["profile"]
        cred["key_command"] = self.key_command
        try:
            req = self.store.kv_get(REQUESTS_KEY) or {}
        except Exception:
            req = {}
        month = _month(now)
        requests = {"month": month, "requests": int(req.get("requests") or 0) if req.get("month") == month else 0}
        host = urllib.parse.urlsplit(a["endpoint"]).hostname or ""
        buckets, next_at = [], None
        for spec in a["buckets"]:
            view = self._bucket_view(spec, state.get(spec) or {}, now, a, running and current == spec)
            buckets.append(view)
            if a["enabled"]:
                due = self._due_at(cfg, spec, state, now)
                next_at = due if next_at is None else min(next_at, due)
        manual_ready = None
        if manual_mono is not None:
            left = MANUAL_MIN_INTERVAL - (self.monotonic() - manual_mono)
            if left > 0:
                manual_ready = now + left
        return {
            "enabled": bool(a["enabled"]),
            "demo": self.demo,
            "endpoint": a["endpoint"],
            "internal": host.startswith(INTERNAL_HOST_PREFIX),
            "region": a["region"],
            "path_style": bool(a["path_style"]),
            "poll_seconds": a["poll_seconds"],
            "max_pages": a["max_pages"],
            "page_keys": PAGE_KEYS,
            "manual_min_interval": MANUAL_MIN_INTERVAL,
            "manual_ready_at": manual_ready,
            "running": running,
            "next_scan_at": max(next_at, now) if next_at is not None and not running else None,
            "credentials": cred,
            "requests_month": requests,
            "buckets": buckets,
        }

    def _bucket_view(self, spec, rec, now, a, scanning):
        bucket, prefix = split_spec(spec)
        att = rec.get("attempt") or {}
        good = rec.get("ok")
        err = att.get("error")
        # A scan another copy of the panel started and has not finished (see _live_running).
        elsewhere = not scanning and self._live_running(spec, rec, now) is not None
        if scanning or elsewhere:
            state = "running"
        elif err:
            state = "error"
        elif good:
            state = "ok"
        else:
            state = "pending"
        stale = bool(good) and now - (good.get("finished_at") or 0) > 3 * a["poll_seconds"] + 600
        return {"spec": spec, "bucket": bucket, "prefix": prefix, "state": state, "scanning": bool(scanning),
                "elsewhere": bool(elsewhere), "scan": good, "error": err, "stale": stale,
                "last_attempt_at": att.get("started_at"), "last_requests": att.get("requests")}

    def history(self, cfg, since, max_points=600):
        """``{spec: [{"t", "bytes", "objects", "truncated"}]}`` for the configured buckets."""
        out = {}
        for spec in settings(cfg)["buckets"]:
            pts = [{"t": s["t"], "bytes": s["bytes"], "objects": s["objects"], "truncated": s["truncated"]}
                   for s in self.store.aoss_samples_since(since, spec)]
            out[spec] = _downsample(pts, max_points)
        return out

    def doctor_checks(self, cfg):
        """Self-check items: the credentials, then one one-key listing per bucket."""
        a = settings(cfg)
        if not a["enabled"]:
            return []
        items = []
        if not a["buckets"]:
            return [{"name": "AOSS", "ok": False, "warn": True, "detail": "已启用，但还没有填写要扫描的存储桶"}]
        try:
            creds = self._credentials(cfg)
            items.append({"name": "AOSS 凭据", "ok": True,
                          "detail": "演示模式" if self.demo else "已读取 %s（profile %s）" % (
                              credentials_path(cfg, self.data_dir), a["profile"])})
        except AossError as e:
            items.append({"name": "AOSS 凭据", "ok": False, "warn": True, "detail": e.hint})
            return items
        client = AossClient(a["endpoint"], a["region"], creds, a["path_style"], opener=self.opener,
                            clock=self.clock, command=self.key_command)
        for spec in a["buckets"]:
            bucket, prefix = split_spec(spec)
            name = "AOSS 存储桶 %s" % spec
            try:
                client.list_page(bucket, prefix, max_keys=1)
                items.append({"name": name, "ok": True, "detail": "可以列出对象（%s）" % a["endpoint"]})
            except AossError as e:
                items.append({"name": name, "ok": False, "warn": True,
                              "detail": "%s：%s" % (ERROR_LABELS.get(e.kind, e.kind), e.hint)})
        self._count_requests(self.clock(), client.requests)
        return items


def _number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _downsample(points, max_points):
    if len(points) <= max_points:
        return points
    t0, t1 = points[0]["t"], points[-1]["t"]
    width = (t1 - t0) / float(max_points) or 1.0
    groups = {}
    for p in points:
        groups.setdefault(min(max_points - 1, int((p["t"] - t0) / width)), []).append(p)
    out = []
    for _, g in sorted(groups.items()):
        out.append({"t": sum(p["t"] for p in g) / len(g),
                    "bytes": int(sum(p["bytes"] or 0 for p in g) / len(g)),
                    "objects": int(sum(p["objects"] or 0 for p in g) / len(g)),
                    "truncated": any(p["truncated"] for p in g)})
    return out


def _where(e):
    """Type and innermost location of an exception, without its message (which might quote
    a header value)."""
    tb = traceback.extract_tb(e.__traceback__)
    if tb:
        f = tb[-1]
        return "%s at %s:%d" % (type(e).__name__, os.path.basename(f.filename), f.lineno)
    return type(e).__name__

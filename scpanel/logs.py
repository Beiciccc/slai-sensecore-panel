"""Log viewer: the output of a running job of mine, read with ``sco acp jobs stream-logs``.

:class:`LogManager` holds the open logs. Each one has a stream (:class:`scpanel.sco.LogStream`)
and a :class:`LogText`, which turns the bytes of the stream into lines that are fit to be shown:
terminal sequences go, a progress bar is reduced to its last state, and everything that looks like
a secret is replaced by ``MASK`` before the line is kept. A log is only held in memory, as long as
somebody reads it; of one whose run ended meanwhile the last lines stay until the panel stops,
because the platform hands out nothing of a run that is over. No line of it may go to a file or to
the panel's own log.
"""

import collections
import copy
import itertools
import logging
import re
import secrets
import threading
import time

from . import model
from .sco import STREAM_IDLE, ScoError, explained, strip_terminal

log = logging.getLogger("scpanel.logs")

MAX_OPEN = 2
MAX_TAILS = 20  # logs of runs that are over of which the end is kept
TAIL_LINES = 200
MAX_LINES = 5000  # kept per log
MAX_BYTES = 2 << 20
MAX_CHARS = 4000  # of a line
READ_LINES = 500  # per answer
# Bytes of a line that are looked at: more than MAX_CHARS, because colours take space and a secret
# that begins before the cut has to be recognised as a whole.
MAX_RAW = 64 << 10
# Looking for secrets takes time. A read goes through the text in pieces of this many bytes and
# answers after this many seconds; what is left stays in the stream until the next one.
PIECE = 64 << 10
WORK = 0.3
IDLE = STREAM_IDLE  # seconds without a read after which a log is closed
# An unfinished line is shown the way it is once nothing was added to it for this long.
REST = 1.0
# The log of a job that is over counts as complete after this much silence: the tool does not end
# with the job, and what was printed last, often the reason, needs a moment to arrive.
QUIET = 5.0
# For this many seconds after its end a run may still be listed as running.
LATE = 60.0

# ------------------------------------------------------------------- secrets
#
# A secret is found by its own shape, by the name in front of it, or by the block it is in. After a
# name such as "password" every value is one. After "key" or "token", which training output is full
# of, only a long random string is. All patterns are bounded, so that no line can keep the panel
# busy for long.

MASK = "••••"

# Secrets with a shape of their own, wherever they are. The last one is "-----BEGIN " in base64.
_SHAPE_RE = re.compile(r"(?<![A-Za-z0-9])(?:%s)|LS0tLS1CRUdJTi[A-Za-z0-9+/=]*" % "|".join((
    r"(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])",  # AWS
    r"LTAI[A-Za-z0-9]{12,30}(?![A-Za-z0-9])",  # Alibaba Cloud
    r"sk-(?!ssh-|ecdsa-)(?=[A-Za-z0-9_-]{0,100}\d)[A-Za-z0-9_-]{20,}",  # several model services
    r"(?:hf_|gh[opsur]_|npm_)[A-Za-z0-9]{20,}",
    r"(?:github_pat_|glpat-|nvapi-|pypi-Ag)[A-Za-z0-9_-]{16,}",
    r"xox[a-z]-[A-Za-z0-9-]{10,}",  # Slack
    r"AIza[A-Za-z0-9_-]{35}",  # Google
    r"ms-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",  # ModelScope
    r"eyJ[A-Za-z0-9_-]{8,2000}\.[A-Za-z0-9_-]{8,4000}(?:\.[A-Za-z0-9_-]{0,2000})?",  # JWT
)))

# A last word that can become one of them, or an address with a password in it.
_BEGUN_RE = re.compile(
    r"(?:(?<![A-Za-z0-9])(?:A[KS]IA|LTAI|sk-|hf_|gh[opsur]_|npm_|github_|glpat|nvapi|pypi-|xox|AIza|ms-|eyJ)"
    r"|LS0t|://|[Bb]earer\s{1,8})\S*$")

# An address up to its password. A number up to a slash or the end is a port.
_ADDRESS_RE = re.compile(r"://[^/:@]{0,200}:(?!\d{1,5}(?:[/?#]|$))")
_NO_SPACE_RE = re.compile(r"[^\s\"'<>]+")

# What comes after group 1 is a secret.
_AFTER_RES = [re.compile(p, re.I) for p in (
    r"(\bBearer\s{1,8})(?=\S{0,100}\d)[^\s\"',;]{8,}",
    r"(\s(?:-u|--user|--proxy-user)[=\s][\"']?[^\s:\"']{1,200}:)(?!\d+\b)[^\s\"']+",  # curl
    r"(\bsshpass\s{1,8}-p\s{0,8})\S+",
    r"(\blogin\s(?:.{0,200}\s)?-p\s{1,8}|\bmysql\w{0,8}\s(?:.{0,200}\s)?-p)(?!\d{1,5}\b)[^\s-]\S*",  # docker
    r"(\b(?:(?:ossutil\w{0,8}|obsutil)\s(?:.{0,200}?\s)?-k|coscmd\s{1,8}config\s(?:.{0,200}?\s)?-s)"  # object storage
    r"[=\s]\s{0,8})[^\s-]\S*",
    r"(\bmc\s{1,8}(?:alias\s{1,8}set|config\s{1,8}host\s{1,8}add)\s{1,8}\S{1,200}\s{1,8}https?://\S{1,200}\s{1,8}"
    r"\S{1,200}\s{1,8})\S+",
    r"(\bswanlab\s{1,8}login\s(?:.{0,200}?\s)?(?:-k|--api-key)[=\s]\s{0,8})[^\s-]\S*",
    r"(\bredis-cli\s(?:.{0,200}?\s)?-a\s{1,8})\S+",
    r"(\blogin\s{1,8}\S{1,200}\s{1,8}password\s{1,8})\S+",  # .netrc
    r"(/open-apis/bot/v2/hook/|hooks\.slack\.com/services/)[\w/-]+",  # messages to a group chat
    r"(<[\w:.-]{0,60}(?:password|secret|accesskey|accesskeyid|apikey|(?:session|security)token)>)[^<]{1,4000}(?=</)",
    # A pair: ("api_key", "...")
    r"(\([bu]?[\"'][\w.-]{0,60}(?:password|passwd|secret|token|api_?key|access_?key|authorization|cookie)[\"'],\s{0,8}"
    r"[bu]?[\"'](?:(?:Bearer|Basic)\s{1,8})?)[^\"']{1,4000}(?=[\"']\))",
)]
_URL_USER_RE = re.compile(r"(?<=://)[A-Za-z0-9_-]{16,200}(?=@|:%s@)" % MASK)

_NAME_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z_][A-Za-z0-9_.-]{0,99}|密码|口令|密钥|令牌")
# Lines without any of this need no closer look at their names.
_HINT_RE = re.compile(
    r"key|token|pass|pwd|secret|cred|auth|login|cookie|sig|(?:\b|_)[as]k\b|密码|口令|密钥|令牌", re.I)
_BEFORE_RE = re.compile(r"[A-Za-z]{2,12} $")  # the word before a name: "API key"
_FOLDER_RE = re.compile(r"(?:^|[\s\"'=:(,])(?:~|\.{1,2})?/[\w.@+/-]{0,200}$")  # the name is that of a file
_NAME_WORD_RE = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
# Last words that say nothing about what a name holds: access_key_id, password_hash, HF_TOKEN_READ.
_NAME_ENDS = ("id", "ids", "value", "hash", "string", "str", "raw", "b", "base", "json", "text", "data", "read",
              "write", "prod", "dev", "test", "default", "old", "new")
_SECRET_NAMES = ("password", "passwd", "passphrase", "passcode", "secret", "credential", "apikey", "accesskey",
                 "secretkey", "privatekey", "authkey", "authtoken", "accesstoken", "apitoken", "sshpass")
# After one of these, "key" and "token" mean a secret: api_key, HF_TOKEN, "Access key".
_OWNERS = frozenset((
    "access", "account", "api", "app", "auth", "client", "deploy", "encryption", "gh", "github", "gitlab", "hf",
    "huggingface", "license", "modelscope", "openai", "private", "sdk", "secret", "security", "shared", "signing",
    "ssh", "subscription", "wandb", "webhook"))
# These only before "token": a session_key or a storage key is an ordinary name.
_TOKEN_OWNERS = frozenset((
    "bearer", "bot", "csrf", "hub", "jupyter", "jwt", "oauth", "personal", "refresh", "service", "session"))
_MAYBE_NAMES = ("ak", "sk", "auth", "signature", "sign", "sig", "pass")

# Between a name and its value: NAME=value, "name": "value", environ["NAME"] = value, name -> value,
# a table, and the dots in Megatron's list of arguments. Also after "Key ID", "Token (read only)" and
# "Password for demo".
_REMARK = (r"(?:\s{0,3}[Ii][Dd]|\s{1,3}\([^()]{0,60}\)"
           r"|\s{1,8}for\s(?:[^:=]|[:=](?!\s|$)){1,60}?(?=[:=](?:\s|$)|\s{1,8}(?:is|was)\s))?")
_SEPARATOR_RE = re.compile(
    _REMARK + r"\\{0,4}[\"'`]?\]?\s{0,60}(?:=+>?|:=?|：|->|[│┃]|\.{3,}|[为是])\s{0,60}")
# --password value, and the same in a list: ['--password', 'value']
_OPTION_VALUE_RE = re.compile(r"\s{1,8}(?!-)|[\"'],\s{0,8}(?=[bu]?[\"'][^\"'-])")
_MEMBER_RE = re.compile(r"[\"'],\s{0,9}[\"']value[\"']\s{0,9}:\s{0,9}", re.I)  # "name": "password", "value": "..."
_CELL_RE = re.compile(r"\s{0,60}\|\s{0,60}")  # | password | value |
_SAID_RE = re.compile(
    _REMARK + r"\s{1,8}(?:is|was)\s{0,8}[:=]?\s{1,8}(?=\S{0,100}\d)", re.I)  # the password is hunter2
_FILLER = r"[\s\"'`(\[<>|│┃.,:;：=\\-]"
_FILLER_RE = re.compile(
    _REMARK + r"%s{0,200}(?:(?:is|was|are|set|to|for|of|from|and|with|value|id|env|new|now|the|your|provided"
    r"|generated|created|为|是|和)(?![A-Za-z])%s{0,60}){0,3}" % (_FILLER, _FILLER), re.I)
_RUN = r"[A-Za-z0-9+/=_.~%-]"
_RUN_RE = re.compile(_RUN + "{16,120}")
_RUN_REST_RE = re.compile(_RUN + "*")

_QUOTED_RE = re.compile(r"[bBrRuUfF]{0,2}(\\{0,4}[\"'])")
_UNQUOTED_RE = re.compile(r"[^\s\"'`]*")
_QUERY_VALUE_RE = re.compile(r"[^\s\"'`&#]*")
_HEADER_VALUE_RE = re.compile(r"[^\"']*")
_SCHEME_RE = re.compile(r"(?:Bearer|Basic|Token|Digest|Negotiate|AWS4-HMAC-SHA256)\s+", re.I)
# The start of a line of `env`, `export -p` or `set -x`, or of a simple configuration file.
_LINE_START_RE = re.compile(
    r"[\s+#$>]{0,60}(?:-\s{1,8})?(?:(?:export|declare|typeset|set|setenv|env|-x|-gx)\s{1,8}){0,3}'?")
# Values that are none, or that somebody else has masked already.
_NO_SECRET_RE = re.compile(
    r"(?:none|null|nil|true|false|yes|no|empty|n/a|无|空"
    r"|<[A-Z_]+>|<\|[^\s<>]{1,60}\|>|[<\[(](?:redacted|hidden|masked|removed|secret)[>\])]|\*{2,}|•+"
    r"|SecretStr\(['\"]\*+['\"]\)|\{\}|\[\]|\(\)|[|>]-?)(?=\s*(?:[,;:.)\]}\"'`│┃|\\#]|[\w.-]+=|$))"
    r"|(?:not[ _](?:set|found|provided|given|required|available)|unset|missing|undefined|required|optional"
    r"|未设置|未配置)(?![A-Za-z0-9])|[\[({\\]\s*$", re.I)
_PATH_RE = re.compile(r"(?:~|\.{0,2}|[A-Za-z]:)(?:[/\\][\w.@+=-]+){2,40}[/\\]?")

_PERCENT_RE = re.compile(r"%[0-9A-Fa-f]{2}")
_HEX_RE = re.compile(r"[0-9a-f-]+|[0-9A-F-]+")
_ALTERNATING_RE = re.compile(r"(?:[A-Za-z]+[0-9]+){2,}[A-Za-z]|(?:[0-9]+[A-Za-z]+){2,}[0-9]")
_WORD_RE = re.compile(r"[A-Z]?[a-z]{2,}|[A-Z]{3,}")
_VOWEL_RE = re.compile(r"[aeiouy]", re.I)
_JOINT_RE = re.compile(r"[-_./]")

# A name whose value comes on the lines below: a list, a block of YAML, "Your token:".
_HEADING_RE = re.compile(
    r"(%s)[\"'`]?\]?\s{0,9}(?:[:=：]|->|is|为|是)\s{0,9}([\[(|>]-?)?\s{0,9}$" % _NAME_RE.pattern)
_HEADING_ENDS = tuple(":=：>s为是[(|-")
_NAMED_RE = re.compile(r"\bname[\"']?\s{0,9}[:=]\s{0,9}[\"']?([\w.-]{1,100})[\"']?,?\s{0,9}$")  # its value comes below
_VALUE_RE = re.compile(r"([\s-]{0,60}[\"']?value[\"']?\s{0,9}[:=]\s{0,9}[\"']?)([^\"']+)([\"']?,?\s*)", re.I)
_LONE_RE = re.compile(r"([\s│|]*(?:-\s+)?[\"']?)([^\s\"',\[\](){}][^\s\"',]*)([\"']?,?[\s│|]*)")

_KEY_BEGIN_RE = re.compile(r"-{4,5} ?BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)? ?-{4,5}")
_KEY_END_RE = re.compile(r"-{4,5} ?END [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)? ?-{4,5}")
_BASE64_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{1,2000}={0,3}(?![A-Za-z0-9+/=])")
_MIXED_RE = re.compile(r"(?=[^a-z]*[a-z])(?=[^A-Z]*[A-Z])(?=[^0-9]*[0-9]).{40}")
# A full line of a key file. A log can start in the middle of a block, whose BEGIN is then gone.
_KEY_LINE_RE = re.compile(r"[A-Za-z0-9+/]{60,76}={0,2}")
# The END may be missing, and other processes may print between the lines of a key: a block is over
# after this many lines in a row without a part of the key.
_KEY_GAP = 20


def _has_folders(text, letters):
    """Whether a good part of the ``letters`` in ``text`` are plain words before a slash, as in a
    path."""
    return 3 * sum(len(p) for p in text.split("/")[:-1] if len(p) > 2 and p.isalpha() and p.islower()) >= letters


def _looks_random(text):
    """Whether ``text`` looks like a generated key, not like a name, a path or a number."""
    s = _PERCENT_RE.sub("+", text[:120]).rstrip("=")
    letters = sum(c.isalpha() for c in s)
    digits = sum(c.isdigit() for c in s)
    if letters + digits < 14 or letters < 3 or _has_folders(s, letters):
        return False
    if digits and _HEX_RE.fullmatch(s):
        return True
    if not digits and (s == s.lower() or s == s.upper()):
        return False
    # Letters and digits in turn, but not in a short piece, such as the id of a run in a longer name.
    if any(len(piece) >= 12 and _ALTERNATING_RE.search(piece) for piece in _JOINT_RE.split(s)):
        return True
    # A name is mostly words. Where separators join many short pieces, as in the name of a run,
    # fewer words will do: a random string has hardly any separators.
    words = sum(len(w) for w in _WORD_RE.findall(s) if len(w) > 2 and _VOWEL_RE.search(w))
    return words < (0.35 if 8 * len(_JOINT_RE.findall(s)) >= len(s) else 0.7) * letters


def _name_kind(name):
    """What a name says about its value: "secret", "header" (so is the rest of the line), "maybe"
    (it is a secret if it looks random) or None."""
    if not _HINT_RE.search(name):
        return None
    if not name.isascii():
        return "maybe" if name == "令牌" else "secret"
    words = [w.lower() for w in _NAME_WORD_RE.findall(name)]
    while len(words) > 1 and words[-1] in _NAME_ENDS:
        words.pop()
    if not words:
        return None
    owner, last = words[-2] if len(words) > 1 else "", words[-1]
    if last == "tokens":
        return "maybe"  # mostly a number of them
    if last.endswith("s") and not last.endswith("ss"):
        last = last[:-1]
    if (last.endswith(_SECRET_NAMES) or (last in ("key", "token") and owner in _OWNERS)
            or (last == "token" and owner in _TOKEN_OWNERS)):
        return "secret"
    if last == "pwd":
        return "secret" if owner or not name.isupper() else None  # PWD is a folder
    if last == "pass" and owner and name.isupper():
        return "secret"  # DB_PASS, but not forward_pass
    if last in ("authorization", "cookie"):
        return "header"
    return "maybe" if last.endswith(("key", "token", "login")) or last in _MAYBE_NAMES else None


def _closing(line, start):
    """The position after the bracket that closes the one at ``start``, else the end of the line."""
    depth = 0
    for i in range(start, len(line)):
        if line[i] in "[({":
            depth += 1
        elif line[i] in "])}":
            depth -= 1
            if not depth:
                return i + 1
    return len(line)


def _value_end(line, name_start, start):
    """Where a value without quotes ends."""
    if line[start:start + 1] in ("[", "(", "{"):
        return _closing(line, start)
    if _LINE_START_RE.fullmatch(line, 0, name_start):
        return len(line)  # nothing else is on such a line, and a password may have spaces in it
    if line[name_start - 1:name_start] in ("?", "&"):
        return _QUERY_VALUE_RE.match(line, start).end()
    end = _UNQUOTED_RE.match(line, start).end()
    while end > start + 1 and line[end - 1] in ",;)]}":
        end -= 1
    return end


def _value_span(line, name_start, start, header):
    """Start and end of the value that begins at ``start``, without its quotes."""
    m = _QUOTED_RE.match(line, start)
    if m:
        start, quote = m.end(), m.group(1)
        end = line.find(quote, start)
        while end > start and len(quote) == 1 and line[end - 1] == "\\":
            end = line.find(quote, end + 1)
        end = len(line) if end < 0 else end
    elif header:
        end = _HEADER_VALUE_RE.match(line, start).end()
    else:
        end = _value_end(line, name_start, start)
    scheme = _SCHEME_RE.match(line, start, end) if header else None
    return (scheme.end() if scheme else start), end


def _is_no_secret(line, start, end):
    """Whether the value after the name of a secret is none: empty, "None", masked, or a path."""
    value = line[start:end].strip()
    return (not value or _NO_SECRET_RE.match(line, start) is not None
            or (_PATH_RE.fullmatch(value) is not None and not _looks_random(value)))


def _named_secrets(line, name):
    """Start and end of the secrets that belong to ``name``, a match of _NAME_RE."""
    kind = _name_kind(name.group())
    if kind is None:
        return []
    before = _BEFORE_RE.search(line, max(0, name.start() - 14), name.start())
    if kind == "maybe" and before:
        kind = _name_kind(before.group().strip() + "_" + name.group())
    elif kind == "secret" and _FOLDER_RE.search(line, max(0, name.start() - 200), name.start()):
        kind = "maybe"
    if kind != "maybe":
        sep = next(filter(None, (r.match(line, name.end()) for r in (_SEPARATOR_RE, _SAID_RE, _MEMBER_RE))), None)
        if sep is None and line[max(0, name.start() - 2):name.start()] == "--":
            sep, kind = _OPTION_VALUE_RE.match(line, name.end()), "secret"
        elif sep is None and line.lstrip().startswith("|"):
            sep = _CELL_RE.match(line, name.end())
        if sep:
            start, end = _value_span(line, name.start(), sep.end(), kind == "header")
            return [] if _is_no_secret(line, start, end) else [(start, end)]
    spans, pos = [], name.end()
    while True:
        run = _RUN_RE.match(line, _FILLER_RE.match(line, pos).end())
        if run is None or not _looks_random(run.group()):
            return spans
        pos = _RUN_REST_RE.match(line, run.end()).end()
        spans.append((run.start(), pos))


def _mask_password(m):
    """A piece of a line without spaces, without the password of the address in it. That goes up to
    the last "@", because it can contain one."""
    text, end = m.group(), m.group().rfind("@")
    begin = _ADDRESS_RE.search(text) if end > 0 else None
    return text[:begin.end()] + MASK + text[end:] if begin and begin.end() < end else text


def mask_line(line):
    """``line`` with the secrets in it replaced. What goes over several lines, such as a private
    key, is the business of Masker."""
    line = _SHAPE_RE.sub(MASK, line)
    if "://" in line and "@" in line:
        line = _NO_SPACE_RE.sub(_mask_password, line)
    for rule in _AFTER_RES:
        line = rule.sub(lambda m: m.group(1) + MASK, line)
    line = _URL_USER_RE.sub(lambda m: MASK if _looks_random(m.group()) else m.group(), line)
    if not _HINT_RE.search(line):
        return line
    out, pos = [], 0
    for name in _NAME_RE.finditer(line):
        for start, end in _named_secrets(line, name) if name.start() >= pos else ():
            out += [line[pos:start], MASK]
            pos = end
    return "".join(out) + line[pos:]


def _is_key_part(text):
    """Whether a run of base64 inside a key block belongs to the key; a hash in hex does not."""
    if text.endswith("=="):
        return True
    return (not _HEX_RE.fullmatch(text) and not _has_folders(text, sum(c.isalpha() for c in text))
            and (_MIXED_RE.match(text) is not None or _looks_random(text)))


class Masker:
    """Replaces the secrets in the lines of one log. They have to come in order, because a private
    key goes over several lines."""

    def __init__(self):
        self._left = 0  # inside a key block: lines without a part of the key until it counts as over
        self._column = None  # where the key text began in the last line that had some
        self._below = None  # what a line that is nothing but a value holds, see _heading

    def line(self, text):
        if not text.strip():  # there can be a great many of them
            self._left = max(0, self._left - 1)
            return text
        if not self._left and _KEY_LINE_RE.fullmatch(text.strip()) and _is_key_part(text.strip()):
            self._enter()
        text = mask_line(self._blocks(text))
        value = (_VALUE_RE if self._below == "value" else _LONE_RE).fullmatch(text) if self._below else None
        if value and not _is_no_secret(text, *value.span(2)) and (
                self._below != "maybe" or _looks_random(value.group(2))):
            return value.group(1) + MASK + value.group(3)
        self._below = self._heading(text) or (value and self._below)
        return text

    @staticmethod
    def _heading(text):
        """What the lines below ``text`` hold if it ends with a name: "secret" in a list after a
        name such as "passwords", "value" when that is a member of its own, else "maybe"; None
        without such a name."""
        text = text[-200:]
        name = _NAMED_RE.search(text)
        if name and _name_kind(name.group(1)) in ("secret", "header"):
            return "value"
        name = _HEADING_RE.search(text) if text.rstrip().endswith(_HEADING_ENDS) else None
        kind = _name_kind(name.group(1)) if name else None
        return kind and ("secret" if kind == "secret" and name.group(2) else "maybe")

    def unfinished(self, text):
        """Like :meth:`line`, for the beginning of a line that is still being written: it does not
        count for the lines after it, and a secret of which only a part has come is left out."""
        ahead = copy.copy(self)
        if not text[-1:].isspace() and (self._below or _BEGUN_RE.search(text)
                                        or any(_name_kind(m.group()) for m in _NAME_RE.finditer(text))):
            text = text[:max(text.rfind(" "), text.rfind("\t")) + 1]
        text = ahead.line(text)
        return "" if ahead._left else text

    def _enter(self):
        self._left, self._column = _KEY_GAP, None

    def _blocks(self, text):
        """``text`` without what stands between BEGIN and END."""
        out, pos = "", 0
        while True:
            if not self._left:
                begin = _KEY_BEGIN_RE.search(text, pos)
                if begin is None:
                    return out + text[pos:]
                out, pos = out + text[pos:begin.end()], begin.end()
                self._enter()
            end = _KEY_END_RE.search(text, pos)
            if end is None:
                return out + self._inside(text[pos:])
            body = text[pos:end.start()]
            out += MASK if pos and body else self._inside(body)
            out, pos = out + end.group(), end.end()
            self._left = 0

    def _inside(self, text):
        """A line inside a block, with the parts of the key replaced. The rest stays: an error
        message can quote a BEGIN, and other processes print, too."""
        parts = [m for m in _BASE64_RE.finditer(text) if _is_key_part(m.group())]
        if parts:
            self._enter()
            self._column = parts[-1].start()
            for m in reversed(parts):
                text = text[:m.start()] + MASK + text[m.end():]
            return text
        self._left -= 1
        # The last line of a key can be too short to look like anything but its place.
        if self._column is not None and _BASE64_RE.fullmatch(text.rstrip(), self._column):
            return text[:self._column] + MASK
        return text


# ---------------------------------------------------------------------- text

def _shorten(raw):
    """At most MAX_RAW bytes of a line: the latest states of a progress bar, else its beginning."""
    if len(raw) <= MAX_RAW:
        return raw
    states = raw.find(b"\r", len(raw) - MAX_RAW)
    if states >= 0:
        return raw[states:]
    begin = raw.rfind(b"\r") + 1
    return raw[begin:begin + MAX_RAW]


# Control characters that are none in ASCII, ends of lines, and marks that turn the direction of the
# text around, so that a line would show something else than it says.
_ODD_RE = re.compile("[\x80-\x9f\u200e\u200f\u2028-\u202e\u2066-\u2069\ufeff]")


def _plain(raw):
    """What a terminal shows of a line in the end: the last state of a progress bar that is not
    blank, without colours and control characters."""
    for state in reversed(raw.split(b"\r")):
        text = _ODD_RE.sub("", strip_terminal(state.decode("utf-8", "replace"))) if state.strip() else ""
        if text.strip():
            return text[:2 * MAX_CHARS]  # what comes later is not shown, but a secret may be cut there
    return ""


def _cut(text):
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS - 1] + "…"


class LogText:
    """The lines of one log, numbered from 0. Only the last ones are kept, up to MAX_LINES and
    MAX_BYTES, and nothing that was not masked except the line that is still being written."""

    def __init__(self):
        self.first = 0  # number of the oldest line that is still there
        self._lines = collections.deque()
        self._sizes = collections.deque()
        self._bytes = 0
        self._rest = b""  # what came after the last newline
        self._masker = Masker()

    def feed(self, data):
        *lines, rest = (self._rest + data).split(b"\n")
        for line in lines:
            self._add(line)
        self._rest = _shorten(rest)

    def finish(self, whole):
        """The log is over: what came after the last newline is a line, too. ``whole``: nothing
        is missing at its end."""
        if self._rest.strip():
            self._add(self._rest, whole)
        self._rest = b""

    def _add(self, raw, whole=True):
        mask = self._masker.line if whole else self._masker.unfinished
        text = _cut(mask(_plain(_shorten(raw))))
        self._lines.append(text)
        self._sizes.append(len(text.encode("utf-8")) + 1)
        self._bytes += self._sizes[-1]
        while len(self._lines) > MAX_LINES or self._bytes > MAX_BYTES:
            self._lines.popleft()
            self._bytes -= self._sizes.popleft()
            self.first += 1

    def since(self, after):
        """The lines from number ``after`` on, at most READ_LINES; ``dropped`` are those before
        them that are gone."""
        start = min(max(after, self.first), self.end)
        lines = list(itertools.islice(self._lines, start - self.first, start - self.first + READ_LINES))
        return {"first": start, "next": start + len(lines), "lines": lines, "dropped": max(0, start - after)}

    @property
    def end(self):
        """The number of the line that comes next."""
        return self.first + len(self._lines)

    def tail(self, n):
        """A text of its own with only the last ``n`` complete lines of this one, under their numbers."""
        out = LogText()
        out._lines.extend(itertools.islice(self._lines, max(0, len(self._lines) - n), None))
        out.first = self.end - len(out._lines)
        return out

    def partial(self, rested):
        """The line that is still being written, such as a running progress bar, or None. Unless
        it has ``rested``, only a state counts that another one follows."""
        rest = self._rest if rested else self._rest[:self._rest.rfind(b"\r") + 1]
        text = _cut(self._masker.unfinished(_plain(rest)))
        return text if text.strip() else None


# ------------------------------------------------------------------ sessions

class LogError(Exception):
    """A request that was refused: HTTP status, a stable class, and a message for a person."""

    def __init__(self, status, kind, message):
        Exception.__init__(self, message)
        self.status = status
        self.kind = kind
        self.message = message


OVER = ("ended", "error")


class _Session:
    """One open log."""

    def __init__(self, name, key, account, stream, now):
        self.id = secrets.token_hex(8)
        self.name = name
        self.key = key  # the run of the job: its name can be used again
        self.account = account  # workspace and user it was opened for
        self.stream = stream
        self.lock = threading.Lock()
        self.state, self.error = "opening", None
        self.text = LogText()
        self.seen = None  # when the stream was read last, by the clock on the wall
        self.read_at = self.fed_at = now
        self.over_at = None  # when the job was first seen to be over

    def collect(self, now, active):
        """Take over what the tool has printed since the last time. ``active()`` says whether the
        job goes on; it is only asked when nothing has come for a while."""
        until = time.monotonic() + WORK
        while True:
            try:
                data = self.stream.read(limit=PIECE)
            except ScoError as e:
                log.info("log stream failed: %s", e.kind)
                return self._end("error", explained(e.kind, mask_line(e.message), "平台上没有这个任务"), whole=False)
            if not data:
                break
            self.state, self.fed_at = "live", now
            self.text.feed(data)
            if time.monotonic() >= until:
                return
        if data is not None:
            self._end("ended")
        elif now - self.fed_at >= QUIET:
            self.over_at = None if active() else self.over_at or now
            if self.over_at and now - self.over_at >= QUIET:
                self._end("ended")

    def _end(self, state, error=None, whole=True):
        self.stream.close()
        self.finish(state, error, whole)

    def finish(self, state, error=None, whole=True):
        """The log is over; the stream has to be closed, too."""
        self.text.finish(whole)
        self.state, self.error = state, error

    def answer(self, after, now):
        """The lines from number ``after`` on, and how it stands. That a log is over is said with its
        last line and not before, because nobody asks again after that."""
        out = {"id": self.id, "state": self.state, "error": None, "until": None}
        out.update(self.text.since(after))
        out["partial"] = self.text.partial(now - self.fed_at >= REST)
        if self.state in OVER:
            if out["next"] < self.text.end:
                out["state"] = "live"
            else:
                out.update(error=self.error, until=self.seen)
        return out

    def tail(self, sure):
        """The end of this log, as a log of its own that is over. ``sure``: the run is, too."""
        out = _Session(self.name, self.key, self.account, None, self.read_at)
        out.state, out.text, out.seen, out.sure = "ended", self.text.tail(TAIL_LINES), self.seen, sure
        return out


def _line_number(value):
    """A line number out of a request; 0 for anything that is none."""
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


class LogManager:
    """The open logs, at most MAX_OPEN: one more closes the one that was not read for longest.
    ``jobs()`` returns the active jobs of the snapshot.

    Nothing is read between two requests: the text waits in the stream until somebody asks, and a
    stream that nobody reads stops by itself after the same time as its session here. Whoever
    owns this calls :meth:`sweep` after a change of the settings, and :meth:`after_round` when the
    jobs were listed anew."""

    def __init__(self, cfg_store, sco, jobs, clock=time.monotonic, wall=time.time):
        self.cfg_store = cfg_store
        self.sco = sco
        self.jobs = jobs
        self.clock = clock
        self.wall = wall
        self._lock = threading.Lock()  # who holds the lock of a session may take it, but not the other way round
        self._sessions = {}
        self._tails = {}  # run -> the end of its log, see _keep; the oldest first
        self._evicted = collections.deque(maxlen=MAX_TAILS)  # the numbers of the logs that had to make room

    def open(self, name):
        """Open the log of my running job ``name``. One that is open already is used again, so
        that a page that was reloaded does not wait for its old session to run out. When the run is
        over, there is the end of its log if that was open until then."""
        cfg = self._settings()
        jobs = [j for j in self.jobs() if j.get("name") == name]
        job = next((j for j in jobs if j.get("mine") and j.get("phase") == "running"), None)
        if job is None:
            return self._opened(self._tail(name, jobs))
        key, gone = model.job_key(job), []
        with self._lock:
            session = next((s for s in self._sessions.values() if s.key == key and s.state not in OVER), None)
            if session is None:
                session, gone = self._start(cfg, name, key)
            session.read_at = self.clock()
        self._close(gone)
        return self._opened(session)

    @staticmethod
    def _opened(session):
        return {"id": session.id, "name": session.name, "state": session.state,
                "until": session.seen if session.state in OVER else None}

    def _tail(self, name, jobs):
        """The end of the log of my last run with this name, which is none of the active ``jobs``."""
        active = {model.job_key(j) for j in jobs}
        with self._lock:
            tail = next((t for k, t in reversed(list(self._tails.items())) if t.name == name and k not in active), None)
        if tail is None:
            raise LogError(404, "not_found", "只能看我在跑的任务的日志。跑完的只留着看过的最后 %d 行。" % TAIL_LINES)
        return tail

    def read(self, sid, after=0):
        """The lines of log ``sid`` from number ``after`` on.

        ``partial`` is the unfinished line after the last one, or None; it changes until it is
        complete and comes again in ``lines``. ``until``, of a log that is over, says up to when its
        lines go."""
        self._settings()
        after, session = _line_number(after), self._find(sid)
        if session is None:
            return self._missing(sid, after)
        with session.lock:
            now = session.read_at = self.clock()
            if session.state not in OVER:
                session.seen = self.wall()
                session.collect(now, lambda: self._goes_on(session.key))
                if session.state in OVER:
                    self._keep(session)
            out = session.answer(after, now)
        # One that was closed at this moment looks as if its run was over.
        return out if self._find(sid) is session else self._missing(sid, after)

    def _find(self, sid):
        with self._lock:
            return next((s for s in (*self._sessions.values(), *self._tails.values()) if s.id == sid), None)

    def _goes_on(self, key):
        return any(model.job_key(j) == key for j in self.jobs())

    def _missing(self, sid, after):
        """The answer for a log that is not open any more. Its reader hears why when it had to make
        room for another one. That is no error, because a page opens a log again after one, and two
        pages would go on taking each other's place."""
        with self._lock:
            evicted = sid in self._evicted
        if not evicted:
            raise LogError(404, "closed", "日志已经断开，请重新打开")
        return {"id": sid, "state": "closed", "error": "又打开了别的日志，最多同时看 %d 个，这个先关了" % MAX_OPEN,
                "until": None, "first": after, "next": after, "lines": [], "dropped": 0, "partial": None}

    def close(self, sid):
        self._drop(lambda s: s.id == sid)
        return {"ok": True}

    def close_all(self):
        self._drop(lambda s: True)

    def sweep(self):
        """Close what must not be open any more: all of it when logs are switched off, else the
        logs of another account and those that nobody reads. Returns the configuration."""
        cfg, now = self.cfg_store.get(), self.clock()
        on, account = cfg["logs"]["enabled"], (cfg["workspace"], cfg["user_name"])
        self._drop(lambda s: not on or s.account != account or now - s.read_at >= IDLE)
        with self._lock:
            for key in [k for k, t in self._tails.items() if not on or t.account != account]:
                del self._tails[key]
        return cfg

    def after_round(self, listed):
        """The active jobs were ``listed`` at that time, or never: this tells which of the logs that
        _keep has kept belong to a run that is over. The others are forgotten."""
        self.sweep()
        active = {model.job_key(j) for j in self.jobs()}
        with self._lock:
            for key, tail in list(self._tails.items()):
                tail.sure = key not in active
                if not tail.sure and listed is not None and listed - tail.seen >= LATE:
                    del self._tails[key]
            self._trim()

    def _settings(self):
        """The configuration, when it allows to look at logs."""
        cfg = self.sweep()
        if not cfg["logs"]["enabled"]:
            raise LogError(409, "disabled", "任务日志已关闭，可以在设置里打开")
        return cfg

    def _drop(self, unwanted):
        with self._lock:
            gone = [s for s in self._sessions.values() if unwanted(s)]
            for s in gone:
                del self._sessions[s.id]
        self._close(gone)

    def _close(self, gone):
        """Stop sessions that are not in the list any more. Nobody may hold its lock: it takes a
        moment until the process is gone."""
        for s in gone:
            s.stream.close()
            with s.lock:
                if s.state not in OVER:
                    s.finish("ended", whole=False)
                    self._keep(s)

    def _keep(self, session):
        """Keep the end of a log that is over or was closed. Its run may have ended without the
        panel knowing yet, so whether it did is decided later, in after_round."""
        if not session.text.end:
            return  # it never said anything
        tail = session.tail(sure=not self._goes_on(session.key))
        with self._lock:
            self._tails.pop(tail.key, None)
            self._tails[tail.key] = tail
            self._trim()

    def _trim(self):
        """At most MAX_TAILS ends of runs that are over, and as many of those that may be."""
        for sure in (True, False):
            for key in [k for k, t in self._tails.items() if t.sure == sure][:-MAX_TAILS]:
                del self._tails[key]

    def _start(self, cfg, name, key):
        """A new session, and those that make room for it."""
        try:
            stream = self.sco.stream_logs(cfg["workspace"], name)
        except ScoError as e:
            raise LogError(404 if e.kind == "not_found" else 502, e.kind,
                           explained(e.kind, e.message, "平台上没有这个任务"))
        for s in [s for s in self._sessions.values() if s.key == key]:
            del self._sessions[s.id]  # that one is over
        live = sorted((s for s in self._sessions.values() if s.state not in OVER), key=lambda s: s.read_at)
        gone = live[:max(0, len(live) + 1 - MAX_OPEN)]
        for s in gone:
            del self._sessions[s.id]
            self._evicted.append(s.id)
        session = _Session(name, key, (cfg["workspace"], cfg["user_name"]), stream, self.clock())
        self._sessions[session.id] = session
        return session, gone

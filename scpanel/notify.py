"""Desktop notifications: how they are shown (macOS osascript, Linux notify-send, Windows toasts via PowerShell), and
what is told about my runs, and when."""

import base64
import logging
import ntpath
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter, namedtuple
from xml.sax.saxutils import escape as _xml_escape

from . import analytics, model
from .analytics import WAVE_GAP_S
from .metrics import cluster_label, joined
from .projects import own_name

log = logging.getLogger("scpanel.notify")

SUBTITLE = "SLAI 算力面板"

# A toast needs a registered application id. Windows PowerShell ships with one, so the
# browser-mode panel can show toasts without installing anything.
POWERSHELL_APP_ID = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe"
# Defined by the subprocess module only on Windows.
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

_NOT_XML_CHARS = re.compile("[\ud800-\udfff￾￿]")


def _clean(text, limit=240):
    text = "".join(ch if ch >= " " else " " for ch in str(text or ""))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def applescript_string(text):
    """Quote ``text`` as an AppleScript string literal."""
    return '"' + _clean(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def osascript_command(title, body, subtitle=SUBTITLE):
    script = "display notification %s with title %s subtitle %s" % (
        applescript_string(body), applescript_string(title), applescript_string(subtitle))
    return ["osascript", "-e", script]


def xml_text(text):
    """Escape ``text`` for an XML text node or attribute; drops characters XML cannot hold."""
    text = _NOT_XML_CHARS.sub("�", text)
    return _xml_escape(text, {'"': "&quot;", "'": "&apos;"})


def toast_xml(title, body, attribution=SUBTITLE):
    return ('<toast><visual><binding template="ToastGeneric">'
            '<text>%s</text><text>%s</text><text placement="attribution">%s</text>'
            '</binding></visual></toast>') % (
        xml_text(_clean(title, 120)), xml_text(_clean(body)), xml_text(attribution))


def toast_script(title, body):
    """PowerShell that shows a toast. Title and body travel base64-encoded, so no text of
    theirs ever becomes part of a PowerShell string literal."""
    payload = base64.b64encode(toast_xml(title, body).encode("utf-8")).decode("ascii")
    return "; ".join([
        "$ErrorActionPreference = 'Stop'",
        "$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
        "ContentType = WindowsRuntime]",
        "$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, "
        "ContentType = WindowsRuntime]",
        "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument",
        "$xml.LoadXml([System.Text.Encoding]::UTF8.GetString("
        "[System.Convert]::FromBase64String('%s')))" % payload,
        "$toast = New-Object Windows.UI.Notifications.ToastNotification $xml",
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "'%s').Show($toast)" % POWERSHELL_APP_ID,
    ])


def powershell_path(environ=None):
    """Windows PowerShell from the system folder (not whatever comes first on PATH); None
    when it is not installed."""
    env = os.environ if environ is None else environ
    root = env.get("SystemRoot") or env.get("SYSTEMROOT") or env.get("windir")
    if root:
        path = ntpath.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        if os.path.isfile(path):
            return path
    return shutil.which("powershell.exe")


def powershell_toast_command(exe, title, body):
    return [exe, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
            "-Command", toast_script(title, body)]


def native_shell_handles_notifications():
    return os.environ.get("SCPANEL_NATIVE_NOTIFY") == "1"


class Notifier:
    def __init__(self, platform=None):
        self.platform = platform or sys.platform
        self._senders = []

    def method(self):
        if native_shell_handles_notifications():
            return "native-shell"
        if self.platform == "darwin":
            return "osascript"
        if self.platform.startswith("linux") and shutil.which("notify-send"):
            return "notify-send"
        if self.platform == "win32" and powershell_path():
            return "powershell-toast"
        return "none"

    def command(self, title, body):
        m = self.method()
        if m == "osascript":
            return osascript_command(title, body)
        if m == "notify-send":
            return ["notify-send", "-a", SUBTITLE, _clean(title, 120), _clean(body)]
        if m == "powershell-toast":
            return powershell_toast_command(powershell_path(), title, body)
        return None

    def send(self, title, body):
        """Fire-and-forget notification; returns True if a command was started."""
        cmd = self.command(title, body)
        if cmd is None:
            log.info("notification (not shown, method=%s): %s", self.method(), _clean(title, 80))
            return False
        kwargs = {}
        if self.platform == "win32":
            kwargs["creationflags"] = CREATE_NO_WINDOW  # no console window flashing up

        def run():
            try:
                subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=15, check=False, **kwargs)
            except (OSError, subprocess.SubprocessError, ValueError) as e:
                log.warning("notification failed: %s", e)

        sender = threading.Thread(target=run, name="notify", daemon=True)
        self._senders = [t for t in self._senders if t.is_alive()] + [sender]
        sender.start()
        return True

    def flush(self, timeout=3.0):
        """Wait until what was sent is shown, before the program ends."""
        end = time.monotonic() + timeout
        for sender in list(self._senders):
            sender.join(max(0.0, end - time.monotonic()))


# ------------------------------------------------------------------ what a message says

# What can happen to a run, by the kind of its event, in the order in which a summary counts it. A run that was
# taken back has the event job_failed as well: the platform does not tell the two apart.
TAKEN = "taken"
WHAT = (("job_running", "开跑"), ("job_finished", "跑完"), (TAKEN, "被收回"), ("job_failed", "失败"),
        ("job_stopped", "停掉"))
CARD_NAMES = {"SPOT": "闲时卡", "RESERVED": "标准卡"}


def _lasted(seconds):
    return analytics.span_text((seconds or 0) / 60.0)


def _waited(seconds):
    return "" if seconds is None else joined("，等了", _lasted(seconds))


def about_run(j, kind):
    """``(title, body)`` for an event about a run. ``j``: the job as in the snapshot, ``kind``: that of the event."""
    where = joined(j.get("display_name") or j["name"], "在", cluster_label(j.get("cluster")))
    if kind == "job_running":
        cards = "，用 %d 张%s" % (j["gpus"], CARD_NAMES.get(j.get("quota"), "卡")) if j.get("gpus") else ""
        return "任务开跑", joined(where, "开跑") + cards + _waited(j.get("wait_s"))
    if j.get("started") is None:
        end = model.end_time(j)
        course = joined(where, "还没开跑") + _waited(end - j["created"] if end and j.get("created") else None)
    else:
        course = joined(where, "跑了", _lasted(j.get("run_s")))
    if kind == "job_finished":
        return "任务跑完", course
    if kind == "job_stopped":
        return ("任务已删除" if j.get("phase") == "deleted" else "任务停掉了"), course
    if j.get("maybe_preempted"):
        return "闲时任务被收回", course + "。平台不说原因，程序自己出错也会这样"
    return "任务失败", course


def about_wait(j, usual=None):
    """The same for a request that has waited for longer than the set time. ``usual``: what one like it waits for
    there, as in /api/forecast, or None."""
    name, where = j.get("display_name") or j["name"], cluster_label(j.get("cluster"))
    waited = joined("等了", _lasted(j.get("wait_s"))) + "，到了我设的提醒时间"
    if not usual or usual.get("p50") is None:
        return "请求等得太久", joined(name, "在", where, waited)
    size = "要 %d 张的请求" % j["gpus"] if j.get("gpus") else "这样的请求"
    return "请求等得太久", joined(name, waited) + "。" + joined(where, size, "一般等", _lasted(usual["p50"] * 60))


def _about_wave(wave, losses, v):
    """The message about a wave that took runs of mine: ``losses``, or more of them than were noticed one by one. One
    that may still go on is told as such."""
    mine = wave["mine_gpus"]
    title = "收回我的 %d 张" % mine if _over(wave, v) else "已经收回我的 %d 张" % mine
    body, job = _others(wave) if _over(wave, v) else "到现在为止，" + _others(wave), None
    if wave["mine_jobs"] == 1:
        job = losses[0].job
        body += joined("。我的是", losses[0].name) + joined("，跑了", _lasted(losses[0].ran))
    else:
        body += _whose(wave, v)
    return joined(cluster_label(wave["cluster"]), title), body, job


def _others(wave):
    n = wave["gpus"] - wave["mine_gpus"]
    return "别人的也收回了 %d 张" % n if n else "没有收回别人的"


def _whose(wave, v):
    """Which of my projects the runs were that a wave took, as the end of a message."""
    if len(wave["projects"]) == 1:
        return joined("。我的都是", v.project_name(next(iter(wave["projects"]))), "的")
    some = sorted(wave["projects"].items(), key=lambda kv: (-kv[1], kv[0]))
    return joined("。我的是", "、".join("%s %d 张" % (v.project_name(pid), n) for pid, n in some[:3])) + (
        "等" if len(some) > 3 else "")


def _much_more(wave, told):
    """Whether a wave took clearly more of my cards than the ``told`` ones its message spoke of. That message goes
    out while the wave is going on, or at once when the panel is closed."""
    more = wave["mine_gpus"] - told
    return more >= TOTAL_MORE or 0 < told <= more * TOTAL_SHARE


def _about_total(wave, v):
    """The message about what a wave took in the end, when all of it has been asked for again."""
    title = joined(cluster_label(wave["cluster"]), "的回收潮结束，一共收回我的 %d 张" % wave["mine_gpus"])
    return title, _others(wave) + _whose(wave, v), None


def _about_left(left, wave, told, v):
    """The message about the runs of a wave whose names nobody has asked for again. ``told``: how many of my cards
    the message about the wave spoke of; it was sent before the wave was over."""
    first, more = left[0], "，一共收回我的 %d 张" % wave["mine_gpus"] if wave["mine_gpus"] > told else ""
    body = joined(cluster_label(wave["cluster"]), "的回收潮", _lasted(v.now - wave["t_end"]), "前结束") + more + "。"
    if len(left) == 1:
        body += joined("它跑了", _lasted(first.ended - first.started))
        return joined(first.display_name, "没有再排队"), body, first.name
    body += "，".join(joined(r.display_name, "跑了", _lasted(r.ended - r.started)) for r in left[:2])
    rest = "，还有 %d 个" % (len(left) - 2) if len(left) > 2 else ""
    return "%d 个被收回的任务没有再排队" % len(left), body + rest, None


def _summed(some, seconds):
    """One message for what happened within ``seconds``. A single thing speaks for itself."""
    if len(some) == 1:
        return some[0].title, some[0].body, some[0].job
    n, failed = Counter(x.what for x in some), [x.name for x in some if x.what == "job_failed"]
    body = "，".join("%d 个%s" % (n[what], word) for what, word in WHAT if n[what])
    if 0 < len(failed) < 3:  # what one would look up at once
        body += joined("。失败的是", joined(failed[0], "和", failed[1]) if failed[1:] else failed[0])
    return "%d 分钟里 %d 件事" % (max(1, round(seconds / 60.0)), len(some)), body, None


# ------------------------------------------------------------------- when it is said

WINDOW_S = 600        # with "10min": what one message sums up
WAVE_QUIET_S = 120    # the message about a wave waits until none of my runs was taken back for this long,
WAVE_WAIT_S = 420     # but not longer than this after the first one: half of the waves are over by then
LOSS_WAIT_S = 600     # and a single loss no longer than this for others, also when a wave comes of it later
WAVE_AGAIN_S = 3600   # a cluster can go on taking cards back for hours: then it is told again this often
FOLLOW_S = 600        # so long after a wave its runs should be queued again
FOLLOW_LATE_S = 1800  # later than this the page says it (see insights.LEFT_AFTER_S)
TOTAL_MORE, TOTAL_SHARE = 3, 4  # what a wave took in the end is said when it is so many cards or a 4th more than told
WAVES_BACK_S = 2 * 3600

# Something that happened to a run of mine at ``t`` (when the panel noticed it). ``what``: see WHAT; ``ended`` and
# ``ran``: when a run that was taken back ended, by the platform's clock, and for how long it had run.
News = namedtuple("News", "t what title body job name cluster ended ran")

# One round of the collector, for the digest. ``known``: up to when the list of jobs is true; ``way``: the setting
# notify.digest; ``poll``: the seconds between two rounds; ``runs``: everybody's (see Digest.runs_since), or none
# when they are not needed or cannot be read; ``waves``: what analytics.waves finds in them; ``project_name(id)``.
Round = namedtuple("Round", "now known way poll runs waves me project_name")


def round_of(now, known, cfg, runs, grouper):
    """The Round of ``now``, with the settings ``cfg``."""
    me = cfg["user_name"]
    waves = analytics.waves(runs, now, now - WAVES_BACK_S, me=me,
                            project=lambda run: grouper.of(run.display_name, run.name)) if runs else []
    return Round(now, known, cfg["notify"]["digest"], cfg["poll_seconds"], runs, waves, me, grouper.name_of)


def news_of(j, now, kind, title, body):
    taken = kind == "job_failed" and bool(j.get("maybe_preempted"))
    return News(now, TAKEN if taken else kind, title, body, j["name"], j.get("display_name") or j["name"],
                j.get("cluster"), model.end_time(j) or now, j.get("run_s"))


def _over(wave, v):
    """Whether nothing can belong to this wave any more."""
    return v.known - wave["t_end"] >= WAVE_GAP_S


def _same_wave(told, wave):
    """The beginning and the end of a wave move while the panel still learns of the runs that it took."""
    return told["cluster"] == wave["cluster"] and wave["t"] <= told["t_end"] and wave["t_end"] >= told["t"]


class Digest:
    """What is told about my runs, and when: one by one, one message for ten minutes, or only the reclaim waves and
    the runs that failed by themselves (the setting notify.digest). Such a failure is what somebody has to look at,
    so there is no way in which it is only counted or left out.

    In every way the runs that one wave takes are one message. The first of them looks like any other loss, so each
    is held back until no other one can belong to it: a wave is what a cluster takes back with less than
    WAVE_GAP_S in between (see analytics.waves). Ten minutes after a wave one more message says which of its names
    nobody has asked for again, or, if there are none, how many cards it took in the end, if that is clearly more
    than was told.

    This class neither knows the clock nor sends anything: :meth:`due` says what is to be sent in a round, and
    :meth:`open` what would have to be sent if it were the last one. Messages are ``(title, body, job)``, ``job``
    being the name of the run that it is about, or None."""

    def __init__(self, told=()):
        self.news = []            # what can be told
        self.losses = []          # runs that were taken back, as long as it is not clear whether more will be
        self.told = list(told)    # the waves of the last hours: {"cluster", "t", "t_end", "sent", "gpus", "followed"}
        self.way = None

    def add(self, item):
        (self.losses if item.what == TAKEN else self.news).append(item)

    def learn(self, told):
        """The waves that another copy of the panel with the same data has told of, or this one before it was closed."""
        for w in told:
            same = next((x for x in self.told if _same_wave(x, w)), None)
            if same is None:
                self.told.append(dict(w))
            else:
                last = max(same, w, key=lambda x: x["sent"])
                same.update(sent=last["sent"], gpus=last["gpus"], followed=same["followed"] or w["followed"])

    def runs_since(self, now):
        """From when on everybody's runs are needed in this round, None when they are not."""
        busy = self.losses or any(not w["followed"] for w in self.told)
        return analytics.waves_since(now - WAVES_BACK_S) if busy else None

    def due(self, v):
        """The messages to send in this round, the waves first."""
        out = []
        if self.way == "10min" != v.way and self.news:  # the setting was changed: what was held back for it goes out
            out, self.news = [_summed(self.news, v.now - self.news[0].t)], []
        self.way = v.way
        waves = self._waves(v)
        self.told = [w for w in self.told if v.now - w["t_end"] < WAVES_BACK_S]
        alone, taken, doubt, known = self._sorted(waves, v)
        self.losses = doubt + known
        for wave, some in taken:
            if self._complete(wave, some, v):
                out.append(self._tell(wave, some, v))
            else:
                self.losses += some
        self.news = sorted(self.news + alone, key=lambda x: x.t)
        return out + self._of_news(v, doubt) + self._of_left(waves, v)

    def open(self, v):
        """What there would be to say if the panel were closed now, in few words."""
        return self._last(v, _about_wave)

    def close(self, v):
        """The same when it is closed: nothing of it is held back any more."""
        out = self._last(v, self._tell)
        self.news, self.losses = [], []
        return out

    def _last(self, v, about_wave):
        alone, taken, doubt, _ = self._sorted(self._waves(v), v)
        rest = sorted(self._told_alone(v.way) + ([] if v.way == "waves" else alone + doubt), key=lambda x: x.t)
        return [about_wave(wave, some, v) for wave, some in taken] + (
            [_summed(rest, v.now - rest[0].t)] if rest else [])

    def _tell(self, wave, some, v):
        """The message about a wave, which is told now."""
        self.told = [w for w in self.told if not _same_wave(w, wave)] + [
            {"cluster": wave["cluster"], "t": wave["t"], "t_end": wave["t_end"], "sent": v.now,
             "gpus": wave["mine_gpus"], "followed": False}]
        return _about_wave(wave, some, v)

    def _waves(self, v):
        """The waves that took something of mine, as far as they are known now, oldest first. What was told of one
        goes with it. A burst that goes on for long can turn out to be a wave of its own, so it is the first one."""
        waves = [w for w in v.waves if w["mine_gpus"]]
        for told in self.told:
            wave = next((w for w in waves if _same_wave(told, w)), None)
            if wave is not None:
                told["t"], told["t_end"] = wave["t"], wave["t_end"]
        return waves

    def _sorted(self, waves, v):
        """The losses that are held back: those that came alone, ``[(wave, its losses)]``, those of which it is not
        clear yet, and those of a wave that was told and may still fall into two."""
        alone, taken, doubt, known = [], [], [], []
        for x in self.losses:
            wave = next((w for w in waves if w["cluster"] == x.cluster and w["t"] <= x.ended <= w["t_end"]), None)
            if wave is None:
                (alone if self._alone(x, v) else doubt).append(x)
            elif any(_same_wave(w, wave) and x.t - w["sent"] < WAVE_AGAIN_S for w in self.told):
                known += [] if _over(wave, v) else [x]
            else:
                some = next((some for w, some in taken if w is wave), None)
                if some is None:
                    taken.append((wave, [x]))
                else:
                    some.append(x)
        return alone, taken, doubt, known

    @staticmethod
    def _alone(x, v):
        """Whether no other loss can make a wave of this one. The clocks of the platform and of this computer differ,
        so it must have been known here for a while as well, unless the rounds are further apart than that."""
        last = x.ended
        later = (r.ended for r in v.runs if r.cluster == x.cluster and analytics.reclaimed(r) and r.ended > last)
        for end in sorted(later):
            if end - last >= WAVE_GAP_S:
                break
            last = end
        seen = WAVE_GAP_S - 60 if v.poll < WAVE_GAP_S else 0
        return v.known - last >= WAVE_GAP_S and v.known - x.t >= seen or v.now - x.t >= LOSS_WAIT_S

    @staticmethod
    def _complete(wave, some, v):
        """Whether the message about a wave has waited for long enough: it should say how many it were."""
        return _over(wave, v) or v.now - some[-1].t >= WAVE_QUIET_S or v.now - some[0].t >= WAVE_WAIT_S

    def _told_alone(self, way):
        """What is told of single runs: with "waves" only those that failed by themselves."""
        return [x for x in self.news if way != "waves" or x.what == "job_failed"]

    def _of_news(self, v, doubt):
        """The messages about what happened to single runs."""
        if v.way != "10min":
            some, self.news = self._told_alone(v.way), []
            return [(x.title, x.body, x.job) for x in some]
        out = []
        while self.news:
            begin = min(x.t for x in self.news + doubt)
            end = begin + WINDOW_S
            # The round that comes nearest to its end closes a window. A loss of which it is not clear yet how it has
            # to be told keeps it open.
            if begin <= v.now < end - v.poll / 2.0 or any(x.t < end for x in doubt):
                break
            out.append(_summed([x for x in self.news if x.t < end], WINDOW_S))
            self.news = [x for x in self.news if x.t >= end]
        return out

    def _of_left(self, waves, v):
        """What there is to say when a wave is over: which runs nobody has asked for again, else what it took."""
        out = []
        for told in self.told:
            wave = next((w for w in waves if _same_wave(told, w)), None)
            if told["followed"] or told["sent"] == v.now or v.known - told["t_end"] < FOLLOW_S:
                continue
            told["followed"] = True
            if wave is None or v.now - told["t_end"] >= FOLLOW_LATE_S:
                continue
            left = _not_asked_for(v, wave)
            if left:
                out.append(_about_left(left, wave, told["gpus"], v))
            elif _much_more(wave, told["gpus"]):
                out.append(_about_total(wave, v))
        return out


def _not_asked_for(v, wave):
    """The runs that a wave took from me and that were the last of their name, the longest first."""
    def when(r):  # one that has not ended is the last one
        return r.ended is None, r.ended or 0

    last = {}
    for r in v.runs:
        name = own_name(r.display_name, r.name) if r.user == v.me else None
        if name and (name not in last or when(r) > when(last[name])):
            last[name] = r
    left = [r for r in last.values() if r.cluster == wave["cluster"] and analytics.reclaimed(r)
            and wave["t"] <= r.ended <= wave["t_end"]]
    return sorted(left, key=lambda r: (r.started - r.ended, r.key))

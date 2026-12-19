"""Command line: python3 -m scpanel [serve|app|doctor|top|snapshot|aoss-key|version]."""

import argparse
import errno
import getpass
import json
import logging
import os
import shutil
import signal
import sys
import threading
import time
import unicodedata
import warnings
import webbrowser

from . import __version__
from . import aoss as aoss_mod
from . import config as config_mod
from . import paths
from .collector import SOURCE_LABELS, doctor_checks
from .runtime import PrivateRotatingFileHandler, build, setup_logging  # noqa: F401 (re-exported)
from .server import PanelApp, make_server

COMMANDS = ("serve", "app", "doctor", "top", "snapshot", "aoss-key", "version")
PHASE_CN = {"queued": "排队", "starting": "启动中", "running": "运行", "recovering": "恢复中",
            "stopping": "停止中", "succeeded": "完成", "failed": "失败", "stopped": "已停止",
            "deleted": "已删除", "unknown": "未知"}
QUOTA_CN = {"SPOT": "闲时", "RESERVED": "标准"}

_WINDOWS = os.name == "nt"

# Windows API constants used below.
STD_OUTPUT_HANDLE = 0xFFFFFFF5  # (DWORD)-11
ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
SYNCHRONIZE = 0x00100000
INFINITE = 0xFFFFFFFF
ERROR_INVALID_PARAMETER = 87
WSAEACCES = 10013


def _kernel32():
    """kernel32 with prototypes for the calls made here (Windows only).

    A private WinDLL instance, so the prototypes do not clash with other modules that
    describe the same functions on ``ctypes.windll.kernel32``.
    """
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetStdHandle.argtypes = [wintypes.DWORD]
    k.GetStdHandle.restype = wintypes.HANDLE
    k.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.GetConsoleMode.restype = wintypes.BOOL
    k.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.SetConsoleMode.restype = wintypes.BOOL
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    return k


def prepare_stdio():
    """Make printing safe on Windows.

    A console or pipe using a legacy code page (GBK on Chinese systems) cannot encode
    characters such as ✓, and a program built without a console has no stdout/stderr at all.
    """
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
        elif _WINDOWS:
            try:
                stream.reconfigure(errors="replace")
            except (AttributeError, ValueError, OSError):
                pass  # not a regular text stream (e.g. replaced by a test)


# ------------------------------------------------------------------- text output

def _width(s):
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in s)


def _pad(s, n, right=False):
    s = str(s)
    gap = max(0, n - _width(s))
    return (" " * gap + s) if right else (s + " " * gap)


def _num(v, suffix=""):
    return "—" if v is None else "%s%s" % (v, suffix)


def _ago(t, now):
    if not t:
        return "从未"
    d = max(0, int(now - t))
    if d < 60:
        return "%d 秒前" % d
    if d < 3600:
        return "%d 分钟前" % (d // 60)
    return "%d 小时前" % (d // 3600)


def _gpu_text(j):
    """GPUs of a job as on the web page: "N卡", or "MIG×N" for jobs that only use MIG slices."""
    if j.get("gpus"):
        return "%d卡" % j["gpus"]
    if j.get("mig"):
        return "MIG×%d" % j["mig"]
    return "0卡"


def _dur(seconds):
    if seconds is None:
        return "—"
    m = int(seconds // 60)
    return "%d分" % m if m < 60 else "%d时%02d分" % (m // 60, m % 60)


def _bytes(b):
    """1024-based size as on the web page: "1.3 TB"."""
    if b is None:
        return "—"
    units = ("B", "KB", "MB", "GB", "TB", "PB")
    v, i = float(b), 0
    while abs(v) >= 1024 and i < len(units) - 1:
        v /= 1024
        i += 1
    return "%s %s" % (("%.1f" % v).rstrip("0").rstrip(".") if i else "%d" % v, units[i])


def aoss_lines(snap, now):
    """One line per AOSS bucket: totals of the last good scan, and the last error if any."""
    a = snap.get("aoss") or {}
    if not a.get("enabled"):
        return []
    out = []
    for b in a.get("buckets") or []:
        scan = b.get("scan")
        if scan:
            text = "%s  %s%s / %s 个对象（%s）" % (
                b["spec"], "至少 " if scan.get("truncated") else "", _bytes(scan.get("total_bytes")),
                "{:,}".format(scan.get("objects") or 0), _ago(scan.get("finished_at"), now))
        else:
            text = "%s  %s" % (b["spec"], "扫描中" if b.get("state") == "running" else "还没有扫描结果")
        if b.get("error"):
            text += "  ✗ %s" % b["error"].get("label", b["error"].get("kind"))
        out.append(("AOSS    " if not out else "        ") + text)
    if not out:
        out.append("AOSS    已启用，但还没有填写存储桶")
    return out


def _mix_text(mix):
    parts = ["%d卡×%d" % (r["gpus"], r["nodes"]) for r in mix.get("by_gpus") or [] if r["nodes"]]
    return "  ".join(parts) if parts else "无"


def node_lines(snap, now):
    """My node composition and average GPU use, for the terminal views."""
    out = []
    mix = snap.get("node_mix") or {}
    run, queued = mix.get("running") or {}, mix.get("queued") or {}
    if run or queued:
        text = "节点    在跑 %d 个节点 / %d 卡：%s" % (run.get("nodes", 0), run.get("gpus", 0), _mix_text(run))
        if queued.get("nodes"):
            text += "   排队 %d 个节点 / %d 卡：%s" % (queued["nodes"], queued["gpus"], _mix_text(queued))
        out.append(text)
    g = snap.get("gpu")
    if g:
        summ = g.get("summary") or {}
        if g.get("reason") in ("unsupported", "disabled"):
            out.append("显卡    %s" % ("本平台暂不支持显卡采样" if g["reason"] == "unsupported" else "显卡采样已关闭"))
        elif summ.get("gpus"):
            text = "显卡    平均利用率 %s%%  显存占用 %s%%  采样 %d 张卡 / %d 个节点（%s）" % (
                _num(summ.get("avg_util")), _num(summ.get("avg_mem_pct")), summ["gpus"], summ.get("nodes", 0),
                _ago(summ.get("newest_at"), now))
            if summ.get("low_gpus"):
                text += "  低利用率 %d 张" % summ["low_gpus"]
            if summ.get("idle_gpus"):
                text += "（可能空闲 %d 张）" % summ["idle_gpus"]
            out.append(text)
        else:
            out.append("显卡    还没有采样数据")
    return out


def render_text(snap, width=100, now=None):
    now = now or time.time()
    cfg = snap["config"]
    lines = []
    if snap["setup_required"]:
        lines.append("SLAI 算力面板：还没有设置工作空间。运行 serve 打开面板进入设置向导，")
        lines.append("或编辑数据目录里的 config.json（workspace、user_name）。")
        return "\n".join(lines) + "\n"
    src = snap["sources"]["jobs_active"]
    head = "SLAI 算力面板  工作空间 %s  账号 %s  更新于 %s" % (
        cfg["workspace"], cfg["user_name"] or "未设置", _ago(src.get("updated_at"), now))
    if snap.get("demo"):
        head += "  [演示数据]"
    lines.append(head)
    ws, mine, cci = snap["summary"]["ws"], snap["summary"]["mine"], snap["summary"]["cci"]
    lines.append("全空间  运行 %d 任务 / %d 卡   排队 %d 任务 / %d 卡   启动中 %d   活跃成员 %d" % (
        ws["running_jobs"], ws["running_gpus"], ws["queued_jobs"], ws["queued_gpus"],
        ws["starting_jobs"], ws["active_users"]))
    lines.append("        闲时 运行 %d 卡 / 排队 %d 卡    标准 运行 %d 卡 / 排队 %d 卡" % (
        ws["spot_running_gpus"], ws["spot_queued_gpus"], ws["reserved_running_gpus"],
        ws["reserved_queued_gpus"]))
    if cfg["user_name"]:
        lines.append("我的    运行 %d 任务 / %d 卡   排队 %d 任务 / %d 卡   标准卡 %d/%d   24h GPU 时 %s" % (
            mine["running_jobs"], mine["running_gpus"], mine["queued_jobs"], mine["queued_gpus"],
            mine["reserved_running_gpus"], mine["reserved_quota_gpus"], mine["gpu_hours_24h"]))
        lines.append("        24h 完成 %d   失败 %d（其中可能被回收 %d）" % (
            mine["finished_24h"], mine["failed_24h"], mine["maybe_preempted_24h"]))
    if cfg["user_name"]:
        lines.extend(node_lines(snap, now))
    lines.append("CCI     应用 %d 个，运行中 %d 个" % (cci["apps"], cci["running"]))
    afs = snap.get("afs")
    if afs:
        lines.append("AFS     %s 已用 %s / %s（%s%%）" % (afs["dir"], afs["used_text"], afs["quota_text"],
                                                    _num(afs["used_pct"])))
    lines.extend(aoss_lines(snap, now))
    lines.append("")
    # Cards and jobs side by side: a queue of MIG or CPU jobs holds no whole cards.
    cols = [("集群", 22), ("运行卡/任务", 12), ("排队卡/任务", 12), ("闲时 运/排", 11), ("标准 运/排", 11),
            ("最久排队", 9), ("6h P50/P90", 11), ("1卡闲时预计", 11)]
    lines.append("".join(_pad(c, w) for c, w in cols))
    for c in snap["clusters"]:
        bq = c["by_quota"]
        row = [c["name"], "%d/%d" % (c["running_gpus"], c["running_jobs"]),
               "%d/%d" % (c["queued_gpus"], c["queued_jobs"]),
               "%d/%d" % (bq["SPOT"]["running_gpus"], bq["SPOT"]["queued_gpus"]),
               "%d/%d" % (bq["RESERVED"]["running_gpus"], bq["RESERVED"]["queued_gpus"]),
               _num(c["oldest_queue_min"], "分"),
               "%s/%s" % (_num(c["wait_recent"]["p50"]), _num(c["wait_recent"]["p90"])),
               _num(c["eta_1gpu_spot_min"], "分")]
        lines.append("".join(_pad(v, w) for v, (_, w) in zip(row, cols)))
    my_jobs = [j for j in snap["jobs"] if j.get("mine")]
    if cfg["user_name"]:
        lines.append("")
        lines.append("我的活跃任务（%d）" % len(my_jobs))
        for j in my_jobs[:15]:
            lines.append("  %s%s%s%s%s%s" % (
                _pad(j["name"], 22), _pad((j["display_name"] or "")[:18], 20), _pad(PHASE_CN.get(j["phase"], j["phase"]), 8),
                _pad(j["cluster"], 22), _pad("%s%s" % (_gpu_text(j), QUOTA_CN.get(j["quota"], "")), 11),
                "排队 %s" % _dur(j["wait_s"]) if j["phase"] == "queued"
                else ("运行 %s" % _dur(j["run_s"]) if j["run_s"] is not None else "")))
    if snap["alerts"]:
        lines.append("")
        for a in snap["alerts"]:
            lines.append("⚠ %s：%s" % (a["title"], a["body"]))
    lines.append("")
    parts = []
    for name, s in snap["sources"].items():
        if not s.get("enabled", True):
            continue
        mark = "✓" if s["ok"] else ("…" if s["ok"] is None else "✗")
        parts.append("%s%s" % (SOURCE_LABELS.get(name, name), mark))
    coll = snap.get("collector") or {}
    lines.append("数据源 %s   本轮 %s ms" % (" ".join(parts), _num(coll.get("cycle_ms"))))
    return "\n".join(line[:width * 2] for line in lines) + "\n"


# ---------------------------------------------------------------------- commands

def _last_error():
    import ctypes
    return ctypes.get_last_error()


def _parent_waiter(ppid):
    """Windows: a function that returns once process ``ppid`` has exited, or None if that
    process cannot be watched (for example when it runs with higher privileges)."""
    try:
        k = _kernel32()
    except (OSError, AttributeError, ImportError, ValueError):
        return None
    handle = k.OpenProcess(SYNCHRONIZE, False, ppid)
    if not handle:
        if _last_error() == ERROR_INVALID_PARAMETER:
            return lambda: None  # no such process: the parent is already gone
        return None

    def wait():
        try:
            k.WaitForSingleObject(handle, INFINITE)
        finally:
            k.CloseHandle(handle)

    return wait


def _watch_parent(callback):
    """Call ``callback`` when the launching process goes away (e.g. the app shell was killed).

    On POSIX an orphan is adopted by another process, so its parent id changes. On Windows
    the parent id never changes, so the parent's process handle is waited on instead.
    """
    ppid = os.getppid()
    if _WINDOWS:
        wait = _parent_waiter(ppid)
        if wait is None:
            logging.getLogger("scpanel").warning("cannot watch parent process %d", ppid)
            return

        def run():
            wait()
            callback()
    else:
        def run():
            while True:
                time.sleep(3)
                if os.getppid() != ppid:
                    callback()
                    return

    threading.Thread(target=run, name="parent-watch", daemon=True).start()


def _port_error_reason(e):
    if e.errno == errno.EADDRINUSE:
        return "已被占用"
    if _WINDOWS and e.errno == getattr(errno, "WSAEACCES", WSAEACCES):
        # Taken by a program that asked for exclusive use, or inside a range Windows keeps
        # for itself (Hyper-V and WinNAT reserve blocks of ports).
        return "已被占用或被系统保留"
    return "无法使用（%s）" % (e.strerror or e)


def cmd_serve(args):
    base, cfg_store, store, sco, notifier, collector = build(args, log_to_stderr=not args.announce)
    cfg = cfg_store.get()
    app = PanelApp(cfg_store, store, collector, sco, notifier, data_dir=base, demo=args.demo)
    port = cfg["port"] if args.port is None else args.port
    try:
        # Only the configured default may move to a random port; a port given with --port
        # is part of a setup (e.g. an SSH tunnel) and must not change silently.
        httpd = make_server(app, port, fallback=args.port is None)
    except OSError as e:
        sys.stderr.write("端口 %d %s，面板没有启动。请换一个端口，或去掉 --port 让面板自动选择。\n"
                         % (port, _port_error_reason(e)))
        sys.stderr.flush()
        collector.stop()
        store.close()
        return 1
    port = httpd.server_address[1]
    app.port = port
    url = "http://127.0.0.1:%d/?t=%s" % (port, app.token)
    stopping = threading.Event()

    def shutdown(*_):
        if not stopping.is_set():
            stopping.set()
            threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, shutdown)  # Ctrl-Break in a Windows console
    collector.start()
    if args.announce:
        sys.stdout.write(json.dumps({"event": "ready", "port": port, "token": app.token, "url": url}) + "\n")
        sys.stdout.flush()
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
        _watch_parent(shutdown)
    else:
        print("SLAI 算力面板已启动：%s" % url)
        print("数据目录：%s    按 Ctrl-C 退出" % base)
        sys.stdout.flush()
    if not args.no_browser:
        # The browser gets the link on its command line, which other users may be able to
        # read. A one-time launch code is useless to them once the browser has used it, and
        # on Linux the server refuses it from another user's connection before that
        # (server.peer_uid); the token would stay valid for the whole run.
        webbrowser.open(app.launch_url())
    logging.getLogger("scpanel").info("serving on 127.0.0.1:%d (demo=%s)", port, args.demo)
    try:
        httpd.serve_forever(poll_interval=0.5)
    finally:
        collector.stop()
        httpd.server_close()
        store.close()
    # Exit right away: a normal interpreter exit would wait for executor threads that may
    # still be finishing a cancelled sco call, and the app shell only waits a few seconds.
    logging.shutdown()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError):
            pass
    os._exit(0)


def cmd_app(args):
    # Imported here: only this command needs the desktop shell and its platform modules.
    from .desktop import main as desktop_main
    return desktop_main(args)


def cmd_doctor(args):
    base, cfg_store, store, sco, notifier, collector = build(args)
    checks = doctor_checks(cfg_store.get(), sco, base, aoss=collector.aoss)
    for c in checks:
        mark = "✓" if c["ok"] else ("!" if c.get("warn") else "✗")
        print("%s %s：%s" % (mark, c["name"], c["detail"]))
    hard = [c for c in checks if not c["ok"] and not c.get("warn")]
    print("")
    if hard:
        print("有 %d 项检查未通过。配置文件：%s" % (len(hard), paths.config_path(base)))
    else:
        print("自检通过。")
    collector.stop()
    return 1 if hard else 0


def cmd_snapshot(args):
    base, cfg_store, store, sco, notifier, collector = build(args)
    snap = collector.run_cycle(backfill="sync")
    if args.demo:
        # The demo answers the GPU query instantly, so take one round to fill in the figures.
        # Against the real workspace the latest saved samples are shown instead of running
        # a round of exec from a one-off command.
        collector.gpu.run_round()
        collector.aoss.run_scan()
        collector.rebuild_snapshot()
        snap = collector.snapshot()
    if args.json:
        print(json.dumps(snap, ensure_ascii=False, indent=1))
    else:
        sys.stdout.write(render_text(snap, shutil.get_terminal_size((100, 40)).columns))
    collector.stop()
    return 0


def _config_on_disk(base):
    """The settings in ``base``, read without writing anything (no config.json is created)."""
    try:
        with open(paths.config_path(base), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = None
    return config_mod.from_file_data(data)


def _same_file(a, b):
    """Whether two paths name the same file (after following links), as far as can be told."""
    if not a or not b:
        return False
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


CREDENTIALS_REFUSALS = {
    "too_large": "已有的文件 %%s 超过 %d KB，没有改动它。请用 --file 写到另一个文件。" % (aoss_mod.MAX_CREDENTIALS_FILE // 1024),
    "unreadable": "已有的文件 %s 读不了，或者不是 UTF-8 文本，没有改动它。",
    "not_ini": "已有的文件 %s 不是 AWS 凭据文件的格式，没有改动它。请先把它改名或删掉，再运行一次。",
    "unsafe": "已有的文件 %s 的格式没法在保留原有内容的前提下改写，没有改动它。请用 --file 写到另一个文件。",
}


def cmd_aoss_key(args):
    """Ask for an AOSS AccessKey without echoing it and store it in the credentials file.

    Prints only where the key went: the values never appear on screen, in the log or in
    config.json. Refuses to read the key where the input would show (a terminal whose echo
    cannot be turned off, such as an IDE's run console)."""
    base = paths.data_dir(args.data_dir)
    cfg = _config_on_disk(base)
    profile = (args.profile or cfg["aoss"]["profile"]).strip()
    if not aoss_mod.valid_profile(profile):
        sys.stderr.write("profile 名只能包含字母、数字和 . _ -（不能以符号开头）。\n")
        return 2
    panel_path = aoss_mod.credentials_path(cfg, base)
    path = os.path.abspath(os.path.expanduser(args.file)) if args.file else panel_path
    folder = os.path.dirname(os.path.realpath(path))
    if os.path.normcase(folder) == os.path.normcase(os.path.realpath(base)):
        paths.ensure_dir(base)
    elif not os.path.isdir(folder):
        sys.stderr.write("目录 %s 不存在，什么都没有写。\n" % folder)
        return 1
    # Checked before asking for anything: an existing file is edited in place, which needs
    # it to be readable and to parse.
    reason = aoss_mod.check_credentials_file(path)
    if reason:
        sys.stderr.write(CREDENTIALS_REFUSALS[reason] % path + "\n")
        return 1
    print("AOSS 的 AccessKey 会写入 %s（profile %s，文件权限 0600%s）。"
          % (path, profile, "；文件里原有的其他内容，包括注释，保留不变" if os.path.lexists(path) else ""))
    print("输入的内容不会显示在屏幕上，也不会写进日志和 config.json。按 Ctrl-C 取消。")
    sys.stdout.flush()
    try:
        with warnings.catch_warnings():
            # getpass falls back to reading a visible line when it cannot turn echo off.
            warnings.simplefilter("error", getpass.GetPassWarning)
            key_id = getpass.getpass("AccessKey ID：").strip()
            if not key_id:
                sys.stderr.write("没有输入 AccessKey ID，什么都没有写。\n")
                return 1
            secret = getpass.getpass("AccessKey Secret：").strip()
    except getpass.GetPassWarning:
        sys.stderr.write("\n这里无法隐藏输入的内容（例如 IDE 的运行窗口，或者标准输入被重定向了），什么都没有读，"
                         "什么都没有写。请在系统的终端里运行这个命令（macOS、Linux 的“终端”，Windows 的 PowerShell）。\n")
        return 1
    except (KeyboardInterrupt, EOFError):
        sys.stderr.write("\n已取消，什么都没有写。\n")
        return 1
    if not secret:
        sys.stderr.write("没有输入 AccessKey Secret，什么都没有写。\n")
        return 1
    if not (aoss_mod.valid_key(key_id) and aoss_mod.valid_key(secret)):
        sys.stderr.write("AccessKey 只能由可见的 ASCII 字符组成（不能有空格或中文），什么都没有写。\n")
        return 1
    try:
        aoss_mod.write_credentials(path, profile, key_id, secret)
    except aoss_mod.CredentialsFileError as e:
        sys.stderr.write(CREDENTIALS_REFUSALS[e.reason] % path + "\n")
        return 1
    except OSError as e:
        sys.stderr.write("写入 %s 失败：%s\n" % (path, e.strerror or type(e).__name__))
        return 1
    print("已写入 %s（profile %s）。" % (path, profile))
    a = cfg["aoss"]
    same_file = _same_file(path, panel_path)
    if not same_file:
        print("注意：面板读取的凭据文件是 %s，不是这个文件；要让面板用刚写入的文件，请在设置里把“AOSS 凭据文件”改成 %s。"
              % (panel_path, path))
    if profile != a["profile"]:
        print("注意：设置里的“AOSS profile 名”是 %s，面板读取的是那一节；要用刚写入的这一节，请在设置里改成 %s。"
              % (a["profile"], profile))
    if not a["enabled"] or not a["buckets"]:
        print("下一步：在面板的“设置 → AOSS 对象存储”里打开扫描并填写存储桶。")
    elif same_file and profile == a["profile"]:
        print("正在运行的面板会在 10 秒内发现新的凭据，重新扫描上次因为凭据或权限出错（没有凭据、被拒绝、签名不对等）的桶："
              "上次没读到凭据的桶马上扫描，上次被服务器拒绝的桶离上次扫描开始满 5 分钟后扫描；"
              "其余的桶照常按扫描间隔扫描，想马上看可以在存储页按“立即扫描”。")
    if _WINDOWS:
        print("Windows 上不用文件权限位，文件靠你的用户目录的默认权限保护。")
    return 0


def _enable_vt():
    """Let the Windows console interpret ANSI escape codes; False if it cannot."""
    try:
        import ctypes
        from ctypes import wintypes
        k = _kernel32()
        handle = k.GetStdHandle(STD_OUTPUT_HANDLE)
        mode = wintypes.DWORD()
        if not handle or not k.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(k.SetConsoleMode(handle, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING))
    except (OSError, AttributeError, ImportError, ValueError):
        return False


def _screen_clearer():
    """Function that clears the terminal before each frame of ``top``."""
    if _WINDOWS and not _enable_vt():
        # Consoles before Windows 10 (and some redirections) do not understand ANSI codes.
        return lambda: os.system("cls")
    return lambda: sys.stdout.write("\x1b[H\x1b[2J")


def cmd_top(args):
    base, cfg_store, store, sco, notifier, collector = build(args)
    clear = _screen_clearer()
    collector.start()
    try:
        while True:
            cols = shutil.get_terminal_size((100, 40)).columns
            text = render_text(collector.snapshot(), cols)
            clear()
            sys.stdout.write(text)
            sys.stdout.write("\n（Ctrl-C 退出）\n")
            sys.stdout.flush()
            time.sleep(2)
    except KeyboardInterrupt:
        pass
    finally:
        collector.stop()
    return 0


def parse_args(argv):
    argv = list(argv)
    cmd_pos = next((i for i, a in enumerate(argv) if a in COMMANDS), None)
    if cmd_pos is None:
        if not any(a in ("-h", "--help") for a in argv) or not argv:
            argv.insert(0, "serve")
    elif cmd_pos > 0:
        argv.insert(0, argv.pop(cmd_pos))
    parser = argparse.ArgumentParser(prog="python3 -m scpanel", description="SLAI 算力面板（只读）")
    sub = parser.add_subparsers(dest="cmd")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", help="数据目录（默认按系统惯例，或环境变量 SCPANEL_HOME）")
    common.add_argument("--demo", action="store_true", help="使用演示数据")
    p = sub.add_parser("serve", parents=[common], help="启动本地面板（默认）")
    p.add_argument("--port", type=int, default=None, help="端口；0 表示随机")
    p.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    p.add_argument("--announce", action="store_true", help="就绪后在标准输出打印一行 JSON")
    p = sub.add_parser("app", parents=[common], help="桌面应用：托盘图标和面板窗口（Windows、Linux）")
    p.add_argument("--background", action="store_true", help="启动时不打开面板窗口")
    p.add_argument("--quit", action="store_true", help="让正在运行的桌面应用退出")
    p.add_argument("--autostart", choices=("on", "off", "refresh"),
                   help="打开（on）或关闭（off）开机自动启动，然后退出；refresh 只在自启项指向的"
                        "程序已不存在、或它是从仓库直接运行时写下的时候，按本次安装重写它"
                        "（保留原来的 --data-dir）")
    p.add_argument("--self-test", metavar="PATH", help="启动、自检、退出，结果 JSON 写到 PATH")
    sub.add_parser("doctor", parents=[common], help="环境自检")
    sub.add_parser("top", parents=[common], help="终端实时摘要")
    p = sub.add_parser("snapshot", parents=[common], help="采集一次并打印")
    p.add_argument("--json", action="store_true", help="输出完整 JSON 快照")
    p = sub.add_parser("aoss-key", help="写入 AOSS 的 AccessKey（输入时不显示）")
    p.add_argument("--data-dir", help="数据目录（默认按系统惯例，或环境变量 SCPANEL_HOME）")
    p.add_argument("--profile", help="写到凭据文件的哪一节（默认取设置里的 aoss.profile，即 default）")
    p.add_argument("--file", help="凭据文件（默认取设置里的 aoss.credentials_file，留空时是数据目录里的 aoss_credentials）")
    sub.add_parser("version", parents=[common], help="打印版本")
    return parser.parse_args(argv)


def main(argv=None):
    prepare_stdio()
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.cmd == "version":
        print("scpanel %s" % __version__)
        return 0
    handler = {"serve": cmd_serve, "app": cmd_app, "doctor": cmd_doctor, "top": cmd_top,
               "snapshot": cmd_snapshot, "aoss-key": cmd_aoss_key}[args.cmd]
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())

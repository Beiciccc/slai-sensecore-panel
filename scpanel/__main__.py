"""Command line: python3 -m scpanel [serve|doctor|top|snapshot|version]."""

import argparse
import errno
import json
import logging
import logging.handlers
import os
import shutil
import signal
import sys
import threading
import time
import unicodedata
import webbrowser

from . import __version__
from . import config as config_mod
from . import paths
from .collector import SOURCE_LABELS, Collector, doctor_checks
from .notify import Notifier
from .sco import Sco
from .server import PanelApp, make_server
from .store import Store

COMMANDS = ("serve", "doctor", "top", "snapshot", "version")
PHASE_CN = {"queued": "排队", "starting": "启动中", "running": "运行", "recovering": "恢复中",
            "stopping": "停止中", "succeeded": "完成", "failed": "失败", "stopped": "已停止",
            "deleted": "已删除", "unknown": "未知"}
QUOTA_CN = {"SPOT": "闲时", "RESERVED": "标准"}


class PrivateRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """Rotating log whose files (including each new one after a rollover) are mode 0600."""

    def _open(self):
        fd = os.open(self.baseFilename, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.chmod(self.baseFilename, 0o600)  # files left by older versions
        except OSError:
            pass
        return os.fdopen(fd, self.mode, encoding=self.encoding, errors=getattr(self, "errors", None))


def setup_logging(log_file, to_stderr=False):
    logger = logging.getLogger("scpanel")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = PrivateRotatingFileHandler(log_file, maxBytes=1000000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    if to_stderr:
        sh = logging.StreamHandler(sys.stderr)
        sh.setLevel(logging.WARNING)
        sh.setFormatter(fmt)
        logger.addHandler(sh)


def build(args, log_to_stderr=False):
    base = paths.ensure_dir(paths.data_dir(args.data_dir))
    if args.demo:
        base = paths.ensure_dir(paths.demo_dir(base))
    setup_logging(paths.log_path(base), log_to_stderr)
    cfg_store = config_mod.ConfigStore(paths.config_path(base), demo=args.demo)
    store = Store(paths.db_path(base))
    if args.demo:
        from .demo import FakeSco, seed_history
        sco = FakeSco(latency=0.2)
        cfg = cfg_store.get()
        seed_history(store, sco.world, cfg["user_name"], time.time())
    else:
        cfg = cfg_store.get()
        sco = Sco(cfg["sco_path"], cfg["profile"])
    notifier = Notifier()
    collector = Collector(cfg_store, store, sco, notifier, demo=args.demo)
    return base, cfg_store, store, sco, notifier, collector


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
    lines.append("CCI     应用 %d 个，运行中 %d 个" % (cci["apps"], cci["running"]))
    afs = snap.get("afs")
    if afs:
        lines.append("AFS     %s 已用 %s / %s（%s%%）" % (afs["dir"], afs["used_text"], afs["quota_text"],
                                                    _num(afs["used_pct"])))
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

def _watch_parent(callback):
    """Exit when the launching process goes away (e.g. the app shell was killed)."""
    ppid = os.getppid()

    def run():
        while True:
            time.sleep(3)
            if os.getppid() != ppid:
                callback()
                return

    threading.Thread(target=run, name="parent-watch", daemon=True).start()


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
        if e.errno == errno.EADDRINUSE:
            reason = "已被占用"
        else:
            reason = "无法使用（%s）" % (e.strerror or e)
        sys.stderr.write("端口 %d %s，面板没有启动。请换一个端口，或去掉 --port 让面板自动选择。\n"
                         % (port, reason))
        sys.stderr.flush()
        collector.stop()
        store.close()
        return 1
    port = httpd.server_address[1]
    url = "http://127.0.0.1:%d/?t=%s" % (port, app.token)
    stopping = threading.Event()

    def shutdown(*_):
        if not stopping.is_set():
            stopping.set()
            threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    collector.start()
    if args.announce:
        sys.stdout.write(json.dumps({"event": "ready", "port": port, "token": app.token, "url": url}) + "\n")
        sys.stdout.flush()
        sys.stdout = open(os.devnull, "w")
        _watch_parent(shutdown)
    else:
        print("SLAI 算力面板已启动：%s" % url)
        print("数据目录：%s    按 Ctrl-C 退出" % base)
        sys.stdout.flush()
    if not args.no_browser:
        webbrowser.open(url)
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


def cmd_doctor(args):
    base, cfg_store, store, sco, notifier, collector = build(args)
    checks = doctor_checks(cfg_store.get(), sco, base)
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
    if args.json:
        print(json.dumps(snap, ensure_ascii=False, indent=1))
    else:
        sys.stdout.write(render_text(snap, shutil.get_terminal_size((100, 40)).columns))
    collector.stop()
    return 0


def cmd_top(args):
    base, cfg_store, store, sco, notifier, collector = build(args)
    collector.start()
    try:
        while True:
            cols = shutil.get_terminal_size((100, 40)).columns
            sys.stdout.write("\x1b[H\x1b[2J" + render_text(collector.snapshot(), cols))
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
    sub.add_parser("doctor", parents=[common], help="环境自检")
    sub.add_parser("top", parents=[common], help="终端实时摘要")
    p = sub.add_parser("snapshot", parents=[common], help="采集一次并打印")
    p.add_argument("--json", action="store_true", help="输出完整 JSON 快照")
    sub.add_parser("version", parents=[common], help="打印版本")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.cmd == "version":
        print("scpanel %s" % __version__)
        return 0
    handler = {"serve": cmd_serve, "doctor": cmd_doctor, "top": cmd_top, "snapshot": cmd_snapshot}[args.cmd]
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())

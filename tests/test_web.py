"""Static checks of the page structure (there is no JavaScript runtime in the test suite)."""

import os
import re
import unittest
from html.parser import HTMLParser

from _util import ROOT

WEB = os.path.join(ROOT, "scpanel", "web")


def read(name):
    with open(os.path.join(WEB, name), encoding="utf-8") as f:
        return f.read()


class Sections(HTMLParser):
    """Collects the ids of all elements inside each <section id="tab-...">, and the nav links."""

    def __init__(self):
        HTMLParser.__init__(self)
        self.stack = []
        self.sections = {}
        self.current = None
        self.depth = 0
        self.nav = []
        self.nav_spans = []
        self.in_nav = False
        self.in_link = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "section" and (a.get("id") or "").startswith("tab-"):
            self.current = a["id"][4:]
            self.sections[self.current] = set()
            self.depth = 0
        if self.current is not None:
            self.depth += 1
            if a.get("id"):
                self.sections[self.current].add(a["id"])
        if tag == "nav" and a.get("id") == "sidenav":
            self.in_nav = True
        if self.in_nav and tag == "a":
            self.nav.append((a.get("href"), a.get("data-tab")))
            self.in_link = a.get("data-tab")
        if self.in_nav and tag == "span" and self.in_link:
            self.nav_spans.append((self.in_link, a.get("class") or "", a.get("id")))

    def handle_endtag(self, tag):
        if self.current is not None:
            self.depth -= 1
            if tag == "section" and self.depth <= 0:
                self.current = None
        if tag == "nav":
            self.in_nav = False
        if tag == "a":
            self.in_link = None


def parsed():
    p = Sections()
    p.feed(read("index.html"))
    return p


def js_function(src, name):
    """The source of ``function name(...) { ... }`` in app.js (brace matching)."""
    m = re.search(r"\n  function %s\(" % re.escape(name), src)
    if not m:
        raise AssertionError("function %s not found" % name)
    i = src.index("{", m.end())
    depth = 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[m.start():j + 1]
    raise AssertionError("unbalanced function %s" % name)


class NavigationTests(unittest.TestCase):
    def test_sidebar_pages(self):
        p = parsed()
        tabs = [t for _, t in p.nav]
        self.assertEqual(tabs[:3], ["overview", "workspace", "nodes"])
        for href, tab in p.nav:
            self.assertEqual(href, "#" + tab)
            self.assertIn(tab, p.sections, tab)
        app = read("app.js")
        tabs_js = re.search(r"var TABS = \[([^\]]*)\]", app).group(1)
        for tab in tabs:
            self.assertIn("'%s'" % tab, tabs_js)
            self.assertIn("%s: '" % tab, js_function(app, "updateTitle") + app[app.index("var TAB_TITLES"):])
        # Old bookmarks: an unknown or empty hash, and #overview, open the overview.
        show = js_function(app, "showTab")
        self.assertIn("if (TABS.indexOf(name) < 0) name = 'overview';", show)

    def test_events_link_has_no_unread_badge(self):
        p = parsed()
        events = [s for s in p.nav_spans if s[0] == "events"]
        self.assertEqual(events, [])
        html = read("index.html")
        app = read("app.js")
        css = read("style.css")
        for text in (html, app, css):
            self.assertNotIn("nav-unread", text)
            self.assertNotIn("nav-events", text)
        self.assertNotIn("renderUnread", app)
        self.assertNotIn("last_seen_event", app)
        self.assertNotIn("未读", app)


class OverviewTests(unittest.TestCase):
    WS_IDS = {"kpi-ws", "cluster-bars", "cluster-table", "trend-scope", "trend-chart", "cluster-partial"}

    def test_workspace_figures_moved_off_the_overview(self):
        p = parsed()
        overview, workspace = p.sections["overview"], p.sections["workspace"]
        self.assertEqual(overview & self.WS_IDS, set())
        self.assertEqual(workspace & self.WS_IDS, self.WS_IDS)
        for wanted in ("kpi-mine", "mine-trend-chart", "mine-cluster-bars", "ov-nodes", "ov-gpu", "ov-alerts"):
            self.assertIn(wanted, overview)

    def test_overview_renders_only_my_numbers(self):
        app = read("app.js")
        body = "\n".join(js_function(app, n) for n in (
            "renderOverview", "renderMineKpis", "renderMineTrend", "renderMineClusterBars", "renderOvNodes",
            "renderOvGpu"))
        for needle in ("summary.ws", "kpi-ws", "renderWsKpis", "cluster-table", "clusterTable(", "p.ws",
                       "renderClusterBars", "'cluster-bars'", "active_users"):
            self.assertNotIn(needle, body)
        self.assertIn("p.mine", js_function(app, "renderMineTrend"))
        self.assertIn("j.mine", js_function(app, "renderMineClusterBars"))
        # The workspace page is where those numbers are drawn now.
        ws = js_function(app, "renderWorkspace")
        for needle in ("renderWsKpis", "renderClusterBars", "clusterTable()", "renderTrend"):
            self.assertIn(needle, ws)
        scope = js_function(app, "renderTrendScope")
        self.assertNotIn("'mine'", scope)


class NodesPageTests(unittest.TestCase):
    def test_nodes_page_parts(self):
        p = parsed()
        nodes = p.sections["nodes"]
        for wanted in ("gpu-status", "mix-running", "mix-breakdown", "mix-queued", "gpu-kpis", "gpu-trend",
                       "gpu-range", "gpu-table", "gf-cluster", "gf-quota", "gf-state", "gf-q"):
            self.assertIn(wanted, nodes)
        app = read("app.js")
        for endpoint in ("/api/gpu'", "/api/gpu/history?hours=", "/api/gpu/sample"):
            self.assertIn(endpoint, app)
        for size in ("[1, 2, 4, 8]",):
            self.assertIn(size, js_function(app, "mixTiles"))

    def test_settings_have_the_sampling_switches(self):
        app = read("app.js")
        for key in ("gpu.enabled", "gpu.interval_seconds", "gpu.concurrency", "gpu.timeout_seconds",
                    "gpu.max_nodes", "notify.gpu_idle"):
            self.assertIn("key: '%s'" % key, app)
        self.assertIn("min: 120, max: 86400", app)
        self.assertIn("min: 1, max: 6", app)

    def test_bars_show_every_reading_of_a_gpu(self):
        app = read("app.js")
        readings = js_function(app, "gpuReadings")
        for field in ("g.util", "g.mem_used_mib", "g.mem_total_mib", "g.mem_util", "g.temp_c", "g.power_w",
                      "g.power_limit_w", "g.procs", "g.maybe_idle"):
            self.assertIn(field, readings)
        bars = js_function(app, "gpuBars")
        self.assertIn("title: gpuReadings(g)", bars)
        self.assertIn("gpus.map(gpuReadings)", bars)  # the same text for screen readers
        html = read("index.html")
        self.assertNotIn("上面一行是 GPU 利用率", html)
        self.assertIn("“显存”列是显存占用", html)

    def test_sampling_status_follows_settings_and_account(self):
        app = read("app.js")
        snap = js_function(app, "loadSnapshot")
        for part in ("g.reason", "g.enabled", "g.interval_seconds", "g.concurrency", "g.timeout_seconds",
                     "g.max_nodes", "snap.config.user_name", "snap.config.workspace"):
            self.assertIn(part, snap)
        self.assertIn("S.gpuAt = 0", snap)
        self.assertIn("S.gpuHistAt = 0", snap)
        # Whichever copy of the status is newer wins.
        self.assertIn("generated_at", js_function(app, "gpuStatus"))
        # Another account or workspace: the previous one's rows and trend are dropped, not shown
        # until the new figures arrive; answers asked for before the change are ignored.
        self.assertIn("S.gpu = null;", snap)
        self.assertIn("S.gpuHist = null;", snap)
        for fn in ("loadGpu", "loadGpuHistory"):
            self.assertIn("sameGpuWho(who)", js_function(app, fn))

    def test_another_copy_sampling_reads_as_sampling(self):
        app = read("app.js")
        self.assertIn("g.elsewhere", js_function(app, "renderGpuStatus"))
        self.assertIn("g.elsewhere", js_function(app, "updateSampleButton"))
        self.assertIn("g.elsewhere", js_function(app, "sampleBlocked"))
        self.assertIn("g.elsewhere", js_function(app, "gpuEmptyText"))
        self.assertIn("st.elsewhere", js_function(app, "loadGpu"))
        self.assertIn("g.elsewhere", js_function(app, "loadSnapshot"))

    def test_node_table_is_not_rebuilt_under_the_pointer(self):
        app = read("app.js")
        table = js_function(app, "renderGpuTable")
        self.assertIn("if (sig === S.gpuTableSig) return;", table)
        self.assertIn("host.matches(':hover')", table)
        self.assertIn("selectionInside(host)", table)
        self.assertIn("renderGpuTable(true)", js_function(app, "loadGpu"))
        self.assertIn("$('gpu-table').addEventListener('mouseleave'", app)
        # A node takes about 12 seconds: polling every 3 seconds only rebuilt the table for nothing.
        self.assertNotIn("3000", js_function(app, "loadGpu"))
        # The pointer holds the rows for a minute at most, so a new round still shows up.
        self.assertIn("GPU_TABLE_HOLD_MS", table)
        self.assertIn("var GPU_TABLE_HOLD_MS = 60000;", app)

    def test_sampled_time_in_the_node_table_keeps_up(self):
        # The relative time ("2 分钟前") is updated in place every second, so it neither stays at
        # "刚刚" between rounds nor makes the table rebuild (which would drop a selection).
        app = read("app.js")
        self.assertNotIn("fmtAgo", js_function(app, "gpuTableSig"))
        self.assertIn("'data-ago'", js_function(app, "gpuTable"))
        self.assertIn("refreshAgo($('gpu-table'))", js_function(app, "tick"))
        self.assertIn("selectionInside(host)", js_function(app, "refreshAgo"))

    def test_a_selection_in_the_node_table_holds_it(self):
        app = read("app.js")
        table = js_function(app, "renderGpuTable")
        self.assertIn("if (selecting) return;", table)
        # The pointer's hold ends on time: a timer catches up when GPU_TABLE_HOLD_MS runs out.
        self.assertIn("var left = GPU_TABLE_HOLD_MS - (Date.now() - S.gpuTableHeldAt);", table)
        self.assertIn("S.gpuTableTimer = setTimeout(", table)
        self.assertIn("S.gpuTablePending && !selectionInside(this)", app)
        self.assertIn("document.addEventListener('selectionchange'", app)

    def test_a_rebuild_keeps_the_sideways_scroll(self):
        render = read("app.js").split("DataTable.prototype.render = function", 1)[1].split("\n  };", 1)[0]
        self.assertIn("scrollLeft = oldWrap ? oldWrap.scrollLeft : 0", render)
        self.assertIn("wrap.scrollLeft = scrollLeft", render)
        # Restored after the pager is back, so a page at its bottom does not jump.
        self.assertLess(render.index("host.appendChild(pager)"), render.index("wrap.scrollLeft = scrollLeft"))

    def test_trend_gaps_follow_the_period(self):
        self.assertIn("g.period_seconds", js_function(read("app.js"), "renderGpuTrend"))

    def test_sampling_times_match_the_measured_exec(self):
        app = read("app.js")
        self.assertNotIn("一两分钟", js_function(app, "sampleNow"))
        self.assertIn("一次正常的采样约 12 秒，其中约 6 秒是登录。", app)
        self.assertNotIn("大约 10 秒", app)

    def test_sample_button_keeps_keyboard_focus(self):
        app = read("app.js")
        update = js_function(app, "updateSampleButton")
        self.assertNotIn(".disabled", update)
        self.assertIn("aria-disabled", update)
        self.assertTrue(js_function(app, "sampleNow").split("{", 1)[1].strip().startswith("if (sampleBlocked()) return;"))
        self.assertIn('.btn[aria-disabled="true"]', read("style.css"))

    def test_idle_alert_opens_the_node_table(self):
        app = read("app.js")
        self.assertIn("goNodeTable()", js_function(app, "renderAlerts"))
        self.assertIn("S.scrollTarget = 'gpu-filters'", js_function(app, "goNodeTable"))
        show = js_function(app, "showTab")
        self.assertIn("scrollIntoView", show)
        self.assertIn("if (changed && !target) window.scrollTo(0, 0);", show)
        self.assertIn("gpu-filters", parsed().sections["nodes"])
        self.assertIn("ov-gpu-link", parsed().sections["overview"])
        self.assertIn("$('ov-gpu-link').addEventListener('click'", app)
        self.assertIn("#gpu-filters { scroll-margin-top:", read("style.css"))  # not under the sticky top bar
        # On the first visit the parts above the table are still loading: the jump is repeated
        # once they have rendered, unless the user scrolled meanwhile.
        self.assertIn("S.scrollHold = {", show)
        self.assertIn("keepScroll('gpu')", js_function(app, "loadGpu"))
        self.assertIn("keepScroll('hist')", js_function(app, "loadGpuHistory"))
        self.assertIn("['wheel', 'touchstart', 'pointerdown', 'keydown']", app)

    def test_empty_states_say_why(self):
        app = read("app.js")
        nodes = js_function(app, "renderNodes")
        self.assertIn("'填写账号名后显示你的节点'", nodes)
        self.assertIn("'完成设置后显示你的节点'", nodes)
        empty = js_function(app, "gpuEmptyText")
        self.assertIn("noRunningNodes()", empty)
        self.assertIn("'上一轮 ' + fmtClock(r.started_at) + ' 没有采到数据'", empty)
        self.assertIn("fetched('jobs_active')", js_function(app, "noRunningNodes"))
        for fn in ("renderOvGpu", "renderGpuKpis"):
            self.assertIn("gpuEmptyText(g)", js_function(app, fn))
        self.assertIn("NO_NODES_TEXT", js_function(app, "renderGpuTable"))
        # The overview no longer says "first round" next to a round that already happened.
        self.assertNotIn("第一轮", js_function(app, "renderOvGpu"))

    def test_text_goes_in_with_text_content_only(self):
        app = read("app.js")
        self.assertNotIn("innerHTML", app)
        self.assertNotIn("insertAdjacentHTML", app)


if __name__ == "__main__":
    unittest.main()

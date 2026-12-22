"""The front end, checked without a browser.

Read as text: that every file, module, name and address a page asks for exists, that text from data never becomes HTML, and
that the colours can be read. With Node.js (these tests are skipped where it is not installed): the syntax of every module,
how times and figures are written, and every page drawn against a backend in demo mode and pressed through. Node runs the
pages in tests/web/browser.mjs, a very small stand-in for a browser, which also notes a NaN in a coordinate or a text.
"""

import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading
import unittest

from _util import ROOT

WEB = os.path.join(ROOT, "scpanel", "web")
HERE = os.path.join(ROOT, "tests", "web")
NODE = shutil.which("node")


def read(*name):
    with open(os.path.join(WEB, *name), encoding="utf-8") as f:
        return f.read()


def files(folder, end):
    """The files below web/<folder>, as paths with slashes from web/."""
    out = []
    for at, _, names in os.walk(os.path.join(WEB, folder)):
        for n in names:
            if n.endswith(end) and not n.startswith("."):
                out.append(os.path.relpath(os.path.join(at, n), WEB).replace(os.sep, "/"))
    return sorted(out)


def bare(text):
    """CSS or JavaScript without its block comments and the comments that fill a line."""
    return re.sub(r"(?m)^\s*//.*$", "", re.sub(r"/\*.*?\*/", "", text, flags=re.S))


SCRIPTS = {name: read(name) for name in files("js", ".js")}
STYLES = {name: bare(read(name)) for name in files("css", ".css")}
IMPORT = re.compile(r"^import\s*\{([^}]*)\}\s*from\s*'([^']+)';", re.M)
LATER = re.compile(r"\bimport\('([^']+)'\)")
EXPORT = re.compile(r"^export\s+(?:async\s+)?(?:function\*?|const|let|class)\s+([\w$]+)", re.M)
EXPORTS = re.compile(r"^export\s*\{([^}]*)\}(?:\s*from\s*'[^']+')?;", re.M)


def names(text):
    """'a, b as c' as [(a, a), (b, c)]."""
    out = []
    for part in text.replace("\n", " ").split(","):
        words = part.split()
        if words:
            out.append((words[0], words[-1]))
    return out


def beside(name, path):
    return os.path.normpath(os.path.join(os.path.dirname(name), path)).replace(os.sep, "/")


class PageTests(unittest.TestCase):
    def test_what_the_server_fills_in(self):
        html = read("index.html")
        for text in ('<html lang="zh-CN">', '<meta name="scpanel-token" content="">',
                     '<meta name="scpanel-demo" content="">', "<title>SLAI 算力面板</title>"):
            self.assertEqual(html.count(text), 1, text)

    def test_nothing_the_content_policy_refuses(self):
        html = read("index.html")
        for script in re.findall(r"<script[^>]*>", html):
            self.assertIn(' src="/static/', script)
        self.assertNotRegex(html, r"\son\w+=")
        self.assertNotIn("http", re.sub(r"http-equiv", "", html))
        for name, css in STYLES.items():
            self.assertNotIn("@import", css, name)
            self.assertNotRegex(css, r"url\((?!['\"]?(?:data:image/|#))", name)

    def test_every_file_is_linked_and_there(self):
        html = read("index.html")
        linked = re.findall(r'(?:href|src)="/static/([^"]+)"', html)
        self.assertEqual(len(linked), len(set(linked)))
        for name in linked:
            self.assertTrue(os.path.isfile(os.path.join(WEB, *name.split("/"))), name)
        self.assertEqual(sorted(n for n in linked if n.endswith(".css")), sorted(STYLES))
        self.assertEqual([n for n in linked if n.endswith(".css")][0], "css/tokens.css")


class ModuleTests(unittest.TestCase):
    def test_every_import_is_there(self):
        exported = {}
        for name, src in SCRIPTS.items():
            exported[name] = set(EXPORT.findall(src))
            for part in EXPORTS.findall(src):
                exported[name].update(b for _, b in names(part))
        for name, src in SCRIPTS.items():
            found = IMPORT.findall(src)
            self.assertEqual(len(found), len(re.findall(r"^import\b(?!\()", src, re.M)), name + ": an import in another form")
            for part, path in found:
                self.assertTrue(path.startswith(("./", "../")), "%s: %s" % (name, path))
                to = beside(name, path)
                self.assertIn(to, SCRIPTS, "%s imports %s" % (name, path))
                for wanted, local in names(part):
                    self.assertIn(wanted, exported[to], "%s imports %s from %s" % (name, wanted, to))
                    self.assertRegex(src.replace(part, "", 1), r"(?:(?<![\w$.])|(?<=\.\.\.))%s(?![\w$])" % re.escape(local),
                                     "%s: %s is imported and not used" % (name, local))
            for path in LATER.findall(src):
                self.assertIn(beside(name, path), SCRIPTS, name)

    def test_every_module_is_reached(self):
        seen, todo = {"js/boot.js"}, ["js/main.js"]
        while todo:
            name = todo.pop()
            if name not in seen:
                seen.add(name)
                todo += [beside(name, p) for _, p in IMPORT.findall(SCRIPTS[name])]
                todo += [beside(name, p) for p in LATER.findall(SCRIPTS[name])]
        self.assertEqual(sorted(set(SCRIPTS) - seen), [])

    def test_text_never_becomes_html(self):
        for name, src in SCRIPTS.items():
            for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "srcdoc", "DOMParser",
                         "createContextualFragment", "new Function", "eval("):
                self.assertNotIn(word, src, name)

    def test_the_pages_of_the_menu(self):
        main, frame = SCRIPTS["js/main.js"], SCRIPTS["js/frame.js"]
        load = dict(re.findall(r"(\w+): \(\) => import\('\./pages/(\w+)\.js'\)", main))
        self.assertTrue(load)
        for page, module in load.items():
            self.assertEqual(page, module)
        self.assertEqual(sorted(load), sorted(n[len("js/pages/"):-3] for n in SCRIPTS if n.startswith("js/pages/")))
        nav = frame[frame.index("const NAV"):frame.index("export const PAGES")]
        menu = re.findall(r"\['(\w+)', '([^']+)', '(\w)'\]", nav)
        self.assertGreaterEqual(len(menu), 13)
        self.assertEqual(len({m[2] for m in menu}), len(menu), "two pages with one key")
        for page, _, _ in menu:
            self.assertIn(page, load)
            self.assertIn("view", EXPORT.findall(SCRIPTS["js/pages/%s.js" % page]))
        # Addresses of earlier versions still lead somewhere.
        old = dict(re.findall(r"(\w+): '(\w+)'", re.search(r"const OLD = \{([^}]*)\}", SCRIPTS["js/core/router.js"]).group(1)))
        for page in ("workspace", "nodes", "queue", "users"):
            self.assertIn(old[page], load)

    def test_the_backend_has_every_address(self):
        from scpanel import server
        for name, src in SCRIPTS.items():
            for call, path in re.findall(r"(\w+)\(\s*'(/api/[\w/-]+)", src):
                routes = server.POST_ROUTES if call == "post" else server.GET_ROUTES
                if call == "api" and re.search(r"api\('%s[^)]*(?:body|method)" % re.escape(path), src):
                    routes = server.POST_ROUTES
                self.assertIn(path, routes, "%s: %s('%s')" % (name, call, path))

    def test_the_backend_takes_every_choice_that_is_kept(self):
        """What is chosen on the pages is saved as one object: a single name the backend refuses would keep all of it from being saved."""
        from scpanel import config
        kept = {key for src in SCRIPTS.values() for key in re.findall(r"\b(?:pref|setPref|range|setRange)\('([^']+)'", src)}
        self.assertGreater(len(kept), 15)
        self.assertLessEqual(len(kept), config.UI_MAX_KEYS)
        self.assertEqual(config.validate_value("ui", dict.fromkeys(kept, "x")), dict.fromkeys(kept, "x"))


def colour(text):
    """#rrggbb or rgba() as (r, g, b, a), 0…1."""
    text = text.strip()
    if text.startswith("#"):
        x = text[1:]
        x = "".join(c * 2 for c in x) if len(x) < 5 else x
        v = [int(x[i:i + 2], 16) / 255.0 for i in range(0, len(x), 2)]
        return tuple(v) if len(v) == 4 else tuple(v) + (1.0,)
    v = [float(n) for n in re.findall(r"[\d.]+", text)]
    return tuple(c / 255.0 for c in v[:3]) + ((v[3],) if len(v) > 3 else (1.0,))


def over(front, back):
    a = front[3]
    return tuple(f * a + b * (1 - a) for f, b in zip(front[:3], back[:3])) + (1.0,)


def selectors(text):
    """The selectors of a rule, one by one: a comma inside of brackets belongs to one of them."""
    out, depth = [""], 0
    for ch in text:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and not depth:
            out.append("")
        else:
            out[-1] += ch
    return out


def contrast(front, back):
    def light(c):
        r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in c[:3])
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    a, b = light(over(front, back)), light(back)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


class StyleTests(unittest.TestCase):
    @staticmethod
    def theme(name):
        block = re.search(r'html\[data-theme="%s"\]\s*\{([^}]*)\}' % name, STYLES["css/tokens.css"]).group(1)
        return {k: v.strip() for k, v in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", block)}

    def test_both_themes_have_the_same_names(self):
        self.assertEqual(sorted(self.theme("dark")), sorted(self.theme("light")))
        for name in ("dark", "light"):
            block = re.search(r'html\[data-theme="%s"\]\s*\{([^}]*)\}' % name, STYLES["css/tokens.css"]).group(1)
            names = re.findall(r"(--[\w-]+)\s*:", block)
            self.assertEqual([n for n in set(names) if names.count(n) > 1], [], name + ": given twice")

    def test_every_name_in_use_is_defined(self):
        css, js = "\n".join(STYLES.values()), "\n".join(SCRIPTS.values())
        known = set(re.findall(r"(--[\w-]+)\s*:", css)) | set(re.findall(r"""['"`](--[\w-]+)['"`]""", js))
        for name in sorted(set(re.findall(r"var\((--[\w-]+)[),]", css + js))):
            self.assertIn(name, known)

    def test_text_can_be_read(self):
        for name in ("dark", "light"):
            t = self.theme(name)
            for back in ("--win0", "--win1", "--pan0", "--pan1", "--surface", "--pop"):
                for ink, least in (("--ink", 7), ("--ink-2", 4.5), ("--ink-3", 4.5), ("--crit", 3), ("--warn", 3), ("--good", 3)):
                    got = contrast(colour(t[ink]), colour(t[back]))
                    self.assertGreaterEqual(got, least, "%s: %s on %s is %.2f" % (name, ink, back, got))
            # Marks that carry a project's colour stand out from the plate they lie on.
            for i in range(8):
                got = contrast(colour(t["--p%d" % i]), colour(t["--surface"]))
                self.assertGreaterEqual(got, 2.5, "%s: --p%d is %.2f" % (name, i, got))

    def test_styles_of_a_page_stay_on_it(self):
        """All styles are loaded at once: a selector made of state classes alone (.is-now) would reach the parts of every other page."""
        for name, css in STYLES.items():
            if not name.startswith("css/p-"):
                continue
            css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
            for block in re.findall(r"([^{}]+)\{", css):
                if block.strip().startswith("@") or re.match(r"\s*(from|to|[\d.]+%)", block):
                    continue
                for one in selectors(block):
                    if re.search(r"\.(is|has)-", one):
                        self.assertRegex(one, r"\.(?!is-|has-)[a-zA-Z]", name + ": names no part of its page")

    def test_rules_for_a_window_stay_off_the_paper(self):
        """On paper a browser measures the rules for narrow windows by the sheet, and the page would fall
        into another form: they are for the screen, and js/main.js brings those that hold there."""
        for name, css in STYLES.items():
            for m in re.finditer(r"@media\s+([^{]*)\{", css):
                if re.search(r"width|height|aspect", m.group(1)):
                    self.assertTrue(m.group(1).startswith("screen and "), "%s: @media %s" % (name, m.group(1)))

    def test_one_scale_of_type(self):
        """Ten sizes and four weights for all pages; the large screen and the small window have units of their own."""
        sizes, weights = {"7", "4", "2.8", "2", "1.9", "1.6", "1.5", "1.3", "1.2", "1.1"}, {"400", "500", "600", "640"}
        off = []
        for name, css in STYLES.items():
            if name in ("css/p-board.css", "css/p-mini.css"):
                continue
            for n, line in enumerate(css.split("\n"), 1):
                off += ["%s:%d: %srem" % (name, n, v) for v in re.findall(r"font(?:-size)?:[^;}]*?([\d.]+)rem", line) if v not in sizes]
                off += ["%s:%d: %s" % (name, n, v) for v in re.findall(r"font(?:-weight)?: *(\d{3})\b", line) if v not in weights]
        self.assertEqual(off, [])

    def test_nothing_newer_than_safari_16(self):
        """The macOS app runs from macOS 13 on, whose web view is that of Safari 16.0."""
        for name, css in STYLES.items():
            plain = re.sub(r"@supports[^{]*\{(?:[^{}]|\{[^{}]*\})*\}", "", css)
            for word in ("color-mix(", "light-dark(", "@starting-style", "@property", "linear(", "field-sizing",
                         "anchor-name", ":popover-open", "@scope", "interpolate-size", "text-box"):
                if word == "linear(":
                    self.assertNotRegex(plain, r"(?<![-\w])linear\(", name)
                else:
                    self.assertNotIn(word, plain, name)
            self.assertNotRegex(css, r"(?m)^\s*&", name + ": nested rules")
        for name, src in SCRIPTS.items():
            for word in ("showPopover", "startViewTransition", "Object.groupBy", "Promise.withResolvers", "structuredClone(",
                         ".toSorted(", ".toReversed(", ".toSpliced(", ".difference(", ".intersection("):
                self.assertNotIn(word, src, name)


# As much of a browser as the modules without a page need.
PAGE = """
globalThis.window = globalThis;
Object.defineProperty(globalThis, 'navigator', { value: { platform: 'Linux x86_64', userAgent: '' }, configurable: true });
globalThis.document = { hidden: false, documentElement: { dataset: {}, getAttribute: () => null }, querySelector: () => null, addEventListener() {} };
globalThis.location = new URL('http://127.0.0.1:1/');
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
globalThis.addEventListener = () => {};
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class InNode(unittest.TestCase):
    """The modules run in Node.js. The names end in .js, so Node needs a package.json that says they are modules: a copy."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.web = os.path.join(cls.tmp.name, "web")
        for part in ("js", "css"):
            shutil.copytree(os.path.join(WEB, part), os.path.join(cls.web, part))
        with open(os.path.join(cls.web, "package.json"), "w", encoding="utf-8") as f:
            f.write('{"type": "module"}')

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def node(self, src, *args, flags=(), zone="UTC"):
        env = dict(os.environ, TZ=zone, NODE_OPTIONS="")
        r = subprocess.run([NODE, "--input-type=module"] + list(flags) + ["-", *args], input=src.encode("utf-8"),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120, cwd=self.web, env=env)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[-3000:])
        return json.loads(r.stdout.decode("utf-8"))

    def drawn(self, src):
        """Like node(), with the stand-in browser around it: `w` is what install() gives, and answer(path) may be set to answer requests."""
        return self.node("""
const { install } = await import(process.argv[2]);
let answer = () => null;
const w = install({ html: '<html lang="zh-CN"><meta name="scpanel-token" content=""><title>x</title></html>', tokens: {}, base: 'http://127.0.0.1:1', token: 'x', width: 440, height: 126, answers: (method, path) => answer(path) });
const { h, render } = await import('./js/core/dom.js'), { state } = await import('./js/core/data.js');
""" + src + """
process.stdout.write(JSON.stringify([out, w.faults]), () => process.exit(0));
""", pathlib.Path(os.path.join(HERE, "browser.mjs")).as_uri())


class NodeTests(InNode):
    """Single modules, with what goes in and what comes out."""

    def test_syntax(self):
        bad = self.node("""
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
const bad = [];
for (const f of %s) {
  try { new vm.SourceTextModule(readFileSync(f, 'utf8'), { identifier: f }); } catch (e) { bad.push(f + ': ' + String(e.stack).split('\\n').slice(0, 5).join(' ')); }
}
process.stdout.write(JSON.stringify(bad));
""" % json.dumps(sorted(SCRIPTS)), flags=("--experimental-vm-modules", "--no-warnings"))
        self.assertEqual(bad, [])

    def test_times_and_figures(self):
        r = self.node("""
import * as f from './js/core/format.js';
const t = Date.UTC(2026, 11, 22, 4, 10, 0) / 1000, H = 3600, D = 86400;
process.stdout.write(JSON.stringify({
  num: [f.num(0), f.num(1234567), f.num(null), f.num(NaN), f.num(2.345, 1)],
  pct: [f.pctText(0), f.pctText(72.4), f.pctText(undefined)],
  span: [f.spanMin(0.4), f.spanMin(59), f.spanMin(90), f.spanMin(60 * 47), f.spanMin(null), f.spanSec(45)],
  signed: [f.signed(0), f.signed(-3), f.signed(12)],
  when: [f.when(t - 60, t), f.when(t - 6 * H, t), f.when(t - D - 6 * H, t), f.when(t + D, t)],
  ago: [f.ago(t, t), f.ago(t - 180, t), f.ago(t - 5 * H, t), f.ago(t + 30, t)],
  median: [f.median([]), f.median([3]), f.median([1, 9]), f.median([5, null, 1])],
  midnight: f.midnight(t),
  there: [f.beijing(t), f.beijing(t + 13 * H), f.beijing(null)],
}));
""")
        self.assertEqual(r["num"][:4], ["0", "1,234,567", "—", "—"])
        self.assertEqual(r["pct"][0], "0%")
        self.assertEqual(r["pct"][2], "—")
        self.assertEqual(r["span"][4], "—")
        self.assertEqual(r["signed"][0], "0")
        self.assertTrue(r["signed"][1].endswith("3") and r["signed"][1] != "3", r["signed"])
        self.assertTrue(r["signed"][2].startswith("+"), r["signed"])
        self.assertIn("04:09", r["when"][0])
        # 22:10 of the day before is yesterday, 22:10 of the day before that is not.
        self.assertIn("昨天", r["when"][1])
        self.assertNotIn("昨天", r["when"][2])
        self.assertNotIn("昨天", r["when"][3])
        self.assertEqual(r["median"], [None, 3, 5, 3])
        self.assertEqual(r["midnight"], 1797897600)
        # The platform is in Beijing: its time is told where the clock on the wall is another one.
        self.assertEqual(r["there"], ["北京 12:10", "北京 12-23 01:10", ""])
        for text in sum((v for v in r.values() if isinstance(v, list)), []):
            self.assertNotRegex(str(text), "NaN|undefined|Infinity")

    def test_days_of_another_length(self):
        """The days on which the clocks change have 23 or 25 hours; yesterday is still yesterday."""
        src = """
import { when } from './js/core/format.js';
const at = (text) => new Date(text).getTime() / 1000;
process.stdout.write(JSON.stringify(%s.map(([t, ref]) => when(at(t), at(ref)))));
"""
        self.assertEqual(self.node(src % json.dumps([
            ["2027-10-31T23:30", "2027-10-31T23:40"], ["2027-03-29T00:30", "2027-03-28T22:30"], ["2027-03-27T23:30", "2027-03-29T10:00"],
            ["2027-10-31T00:30", "2027-11-01T09:00"], ["2027-10-30T23:00", "2027-10-31T23:00"], ["2027-11-01T00:10", "2027-10-31T00:20"]]), zone="Europe/London"),
            ["23:30", "明天 00:30", "03-27 23:30", "昨天 00:30", "昨天 23:00", "明天 00:10"])
        self.assertEqual(self.node(src % json.dumps([["2027-11-07T23:30", "2027-11-07T23:40"]]), zone="America/New_York"), ["23:30"])
        # The marks of a time axis stay at the same hours of the clock.
        for a, b in (["2027-10-30T12:00", "2027-11-02T12:00"], ["2027-03-26T12:00", "2027-03-29T12:00"]):
            marks = self.node(PAGE + """
const { timeTicks } = await import('./js/charts/core.js'), at = (text) => new Date(text).getTime() / 1000;
process.stdout.write(JSON.stringify(timeTicks(at('%s'), at('%s'), 900).map((t) => [t.text, t.day, t.t])));
""" % (a, b), zone="Europe/London")
            self.assertEqual({text for text, day, _ in marks if not day}, {"06:00", "12:00", "18:00"})
            self.assertGreater(min(y[2] - x[2] for x, y in zip(marks, marks[1:])), 4.9 * 3600)

    def test_what_a_log_says(self):
        """How far the work is and its figures are read from the lines of the trainers in use, and from nothing else."""
        r = self.node(PAGE + r"""
const { readout } = await import('./js/core/readout.js');
let seed = 7;
const x = (a, b, d = 3) => (a + (b - a) * ((seed = seed * 16807 % 2147483647) / 2147483647)).toFixed(d), two = (v) => String(v).padStart(2, '0');
const of = (line, n = 30, clock) => { const r = readout(); for (let i = 0; i < n; i++) r.add(line(i), i, clock ? clock(i) : null); const w = r.way(), f = r.figures(); return [w && [w.word, w.now, w.total, w.left === null ? null : Math.round(w.left)], f.map((q) => q.name + (q.unit ? ' ' + q.unit : '')), f.length ? f[0].last.step : null]; };
process.stdout.write(JSON.stringify({
  plain: of((i) => `[2026-12-22 15:${two(i)}:00] step ${70 + i}/900 | loss ${x(1, 2)} | grad ${x(0, 1)} | lr ${(1e-5 - i * i * 1e-9).toExponential(2)} | ${x(80, 90, 1)}k tok/s`),
  midnight: of((i) => `${two((23 + Math.floor(i / 10)) % 24)}:${two(i % 10 * 6)}:00 step ${i + 1}/40 loss: ${x(1, 2)}`),
  trainer: of((i) => `  5%|▌         | ${500 + i * 10}/10000 [10:00<3:10:00,  1.2s/it]{'loss': ${x(1, 2)}, 'grad_norm': ${x(0, 1)}, 'learning_rate': 4.${i % 7}e-05, 'epoch': 0.${10 + i}}`),
  verl: of((i) => `(main_task pid=12) step:${i} - actor/pg_loss:${x(1, 2)} - actor/ppo_kl:${x(0, 1)} - critic/vf_loss:${x(1, 2)} - timing_s/step:${x(50, 60)}`),
  lightning: of((i) => `Epoch 3:  45%|████▌     | ${450 + i}/1000 [05:00<06:06,  1.50it/s, v_num=0, train_loss=${x(0, 1)}]`),
  megatron: of((i) => ` iteration     ${100 + i}/  5000 | consumed samples:   ${3200 + 32 * i} | elapsed time per iteration (ms): 1234.${i} | learning rate: 1.${i % 7}E-05 | global batch size:    32 | lm loss: ${x(8, 9)}E+00 | loss scale: 1.0 | grad norm: ${x(1, 2)} |`, 30, (i) => 1000 + 2 * i),
  mmengine: of((i) => `12/22 15:${two(i)}:10 - mmengine - INFO - Epoch(train)  [1][${50 + i * 50}/7330]  lr: ${(1e-3 + i * i * 1e-7).toExponential(4)}  eta: 5 days, 1:04:41  time: ${x(0, 1)}  memory: 8123  loss: ${x(1, 2)}`),
  logging: of((i) => `2026-12-22 15:${two(i)}:10,123 - INFO - trainer.py:${100 + i * 7 % 5} - Epoch [2/10] Iter [${i * 50}/2000] loss: ${x(0, 1)} (0.4) acc: ${x(80, 90, 2)}%`),
  json: of((i) => `{"step": ${i * 10}, "train/loss": ${x(1, 2)}, "eval/acc": ${x(0, 1)}, "time": 17${i}.2}`),
  held: of((i) => i % 2 ? `eval at step ${i} | loss ${x(1, 2)}` : `step ${i} | loss ${x(1, 2)}`),
  server: of((i) => `INFO 12-22 15:${two(i)}:10 metrics.py:351] Avg generation throughput: ${x(400, 500, 1)} tokens/s, Running: 4 reqs, GPU KV cache usage: ${x(10, 20, 1)}%, CPU KV cache usage: 0.0%.`),
  mixed: of((i) => i % 6 === 5 ? `2026-12-22 10:${two(Math.floor(i / 6))}:51,120 INFO saved` : `[10:${two(Math.floor(i * 10 / 60))}:${two(i * 10 % 60)}] step ${i + 1}/100 loss ${x(1, 2)}`),
  epochs: [121, 161, 200].map((n) => of((i) => { const at = Math.floor(i / 40), k = i % 40 + 1; return `Epoch [${at + 1}/5], Step [${k * 10}/400], Loss: ${x(1, 2)}`; }, n, (i) => i * 90)[0].slice(1)),
  ended: of((i) => `Epoch ${i + 1}/30 train_loss=${x(1, 2)}`, 30, (i) => i * 60)[0],
  again: of((i) => `iter ${Math.floor(i / 10)} episode ${i % 10 + 1}/10 | reward ${i % 2}.0`),
  words: of((i) => ['loading model 7 from /mnt/afs/models/x', `took ${x(10, 20, 1)} s`, 'GET /health HTTP/1.1 200', `claimed task ${i * i}`, `heartbeat age ${x(6, 14, 1)} s`, `10.0.${i}.7:${i * 31} connected`, `| N/A   ${30 + i % 9}C    P0   ${100 + i * 7 % 70}W /  700W |   ${1000 + 13 * i}MiB /  81559MiB |`][i % 7], 210),
}));
process.exit(0);
""")
        self.assertEqual(r["plain"], [["step", 99, 900, 801 * 60], ["loss", "grad", "lr", "tok/s"], "step 99/900"])
        self.assertEqual(r["midnight"][0], ["step", 30, 40, 10 * 360], "a clock without a date goes past midnight")
        self.assertEqual(r["trainer"], [["step", 790, 10000, 11400], ["loss", "grad_norm", "learning_rate"], "790/10000"])
        self.assertEqual(r["verl"], [None, ["actor/pg_loss", "critic/vf_loss", "actor/ppo_kl", "timing_s/step"], "step 29"])
        self.assertEqual(r["lightning"], [["Epoch 3", 479, 1000, 366], ["train_loss"], "479/1000"])
        self.assertEqual(r["megatron"], [["iteration", 129, 5000, 4871 * 2], ["lm loss", "grad norm", "learning rate"], "iteration 129/5000"])
        self.assertEqual(r["mmengine"][0][:3], ["step", 1500, 7330])
        self.assertEqual(r["mmengine"][1:], [["loss", "lr"], "1500/7330"])
        self.assertEqual(r["logging"], [["Iter", 1450, 2000, 11 * 60], ["loss", "acc %"], "Epoch 2/10 Iter 1450/2000"])
        self.assertEqual(r["mixed"][0][:3], ["step", 29, 100], r["mixed"])
        self.assertEqual(r["mixed"][0][3], 710, "a line with a date among those with only a time adds no day")
        # The number of an epoch says which one is under way: at its beginning it is still to come, at its end it is done.
        self.assertEqual([e[:2] for e in r["epochs"]], [[4, 5], [5, 5], [5, 5]])
        self.assertEqual([round(e[2] / 360) / 10 for e in r["epochs"]], [2, 1, 0], r["epochs"])
        self.assertEqual(r["ended"], ["Epoch", 30, 30, 0], "one line at the end of each epoch")
        self.assertEqual(r["json"], [None, ["train/loss", "eval/acc"], "step 290"])
        self.assertEqual(r["held"][1], ["loss", "eval loss"])
        self.assertEqual(r["server"], [None, ["Avg generation throughput tokens/s", "GPU KV cache usage %"], ""])
        self.assertEqual(r["again"], [None, [], None], "what begins again and again says nothing about the whole")
        self.assertEqual(r["words"], [None, [], None])

    def test_waves_and_advice(self):
        r = self.node(PAGE + """
const { wavesOf } = await import('./js/core/waves.js'), { byLength } = await import('./js/core/advice.js');
const wave = (min, long, gpus, cluster = 'a') => ({ cluster, t: min * 60, t_end: (min + long) * 60, gpus, jobs: gpus, mine_gpus: 1, mine_jobs: 1, projects: { p: 1 } });
const told = (list) => wavesOf(list, true).map((w) => [w.cluster, w.t / 60, w.t_end / 60, w.gpus]);
const flat = (t) => new Array(49).fill(t), lane = (name, means) => ({ c: { name }, course: { mean: { over: means } } });
const parts = (...lanes) => byLength(lanes, 'over').map((p) => [p.lane.c.name, p.from, p.to]);
process.stdout.write(JSON.stringify({
  near: told([wave(0, 1, 5), wave(8, 1, 6), wave(30, 1, 7)]),
  long: told([wave(0, 1, 5), wave(9, 1, 5), wave(18, 1, 5), wave(27, 1, 5), wave(36, 1, 5)]),
  apart: told([wave(0, 1, 5), wave(2, 1, 6, 'b')]),
  same: parts(lane('a', flat(100)), lane('b', flat(104))),
  turn: parts(lane('a', flat(100).map((v, i) => i > 20 ? 200 : v)), lane('b', flat(150))),
  blip: parts(lane('a', flat(100).map((v, i) => i === 10 || i === 11 ? 130 : v)), lane('b', flat(115))),
}));
process.exit(0);
""")
        self.assertEqual(sorted(r["near"]), [["a", 0, 9, 11], ["a", 30, 31, 7]])
        for _, begin, end, _ in r["long"]:
            self.assertLessEqual(end - begin, 30, "one wave is not longer than half an hour")
        self.assertEqual(sum(w[3] for w in r["long"]), 25)
        self.assertEqual(len(r["apart"]), 2)
        # A length keeps its cluster unless another is clearly better, and a change of less than two hours is none.
        self.assertEqual(len(r["same"]), 1)
        self.assertEqual([p[0] for p in r["turn"]], ["a", "b"])
        self.assertEqual([p[0] for p in r["blip"]], ["a"])

    def test_an_answer_does_not_flicker(self):
        """Close to the border between two clusters what was said last stays, until the figures are clearly on the other side."""
        r = self.node(PAGE + """
const { advise } = await import('./js/core/advice.js');
const flat = (t) => new Array(49).fill(t), lane = (name, mean) => ({ size: 1, name, c: { name }, wait: { p50: 1 }, course: { mean: { over: flat(mean) }, once: flat(1) } });
const same = (b, mode = 'over') => !!advise([lane('a', 100), lane('b', b)], 12, mode).near;
process.stdout.write(JSON.stringify({ up: [108, 112, 113, 115, 112, 107, 105, 108].map((b) => same(b)) }));
process.exit(0);
""")
        self.assertEqual(r["up"], [True, True, True, False, False, False, True, True])

    def test_names_in_small_cells(self):
        """A name is cut at its hyphens, names that begin alike at the same place, and one without any room says nothing."""
        r = self.node(PAGE + """
document.createElement = () => ({ getContext: () => ({ measureText: (s) => ({ width: [...s].length * 6 }) }) });
globalThis.getComputedStyle = () => ({ getPropertyValue: () => 'x' });
const { endsIn } = await import('./js/charts/core.js');
const say = (room, ...names) => [...endsIn(names.map((n, i) => { const p = n.split('-'); return { key: i, head: p.slice(0, -1).join('-'), tail: p[p.length - 1] }; }), room, 11).values()];
process.stdout.write(JSON.stringify({ wide: say(60, 'gaia-s2', 'alfworld-s4', 's7'), tight: say(48, 'gaia-s2', 'alfworld-s4', 's7'), alike: say(48, 'gaia-s2', 'gaia-s1234', 'moe-s1'), none: say(20, 'gaia-s1234', 's7'), two: say(54, 'ab-cd-s1', 'ab-efgh-s1') }));
process.exit(0);
""")
        self.assertEqual(r["wide"], ["gaia-s2", "s4", "s7"])
        self.assertEqual(r["tight"], ["gaia-s2", "s4", "s7"])
        self.assertEqual(r["alike"], ["s2", "s1234", "moe-s1"])
        self.assertEqual(r["none"], ["", "s7"])
        self.assertEqual(r["two"], ["ab-cd-s1", "ab-s1"])

    def test_lines_for_a_terminal(self):
        """What is copied calls the same program with the same profile as the panel, and no name can break out of its place."""
        src = """
const { state } = await import('./js/core/data.js'), { containerCommand, quoted, scoLine, stopCommand } = await import('./js/core/runs.js'), out = {};
state.snap = { config: { workspace: 'demo-ws' } };
out.plain = [stopCommand('pt-1'), containerCommand('app', true), containerCommand('app', false), scoLine('init', '/opt/R&D/sco')];
Object.assign(state.snap.config, { sco_command: "'/opt/my tools/sco'", sco_flags: ' --profile=work' });
out.own = [stopCommand('pt-1'), scoLine('init', '/elsewhere')];
out.odd = ["a'b", 'a b', 'x;rm', '$(x)', '~/ok', 'demo-ws'].map(quoted);
process.stdout.write(JSON.stringify(out));
process.exit(0);
"""
        r = self.node(PAGE + src)
        self.assertEqual(r["plain"], ["~/.sco/bin/sco acp jobs stop --workspace-name=demo-ws pt-1", "~/.sco/bin/sco cci apps stop app -w demo-ws",
                                      "~/.sco/bin/sco cci apps start app -w demo-ws", "'/opt/R&D/sco' init"])
        self.assertEqual(r["own"], ["'/opt/my tools/sco' acp jobs stop --workspace-name=demo-ws pt-1 --profile=work", "'/opt/my tools/sco' init --profile=work"])
        self.assertEqual(r["odd"], ["'a'\\''b'", "'a b'", "'x;rm'", "'$(x)'", "~/ok", "demo-ws"])
        r, sco = self.node(PAGE + "navigator.platform = 'Win32';" + src), '& "$env:USERPROFILE\\.sco\\bin\\sco.exe" '      # for PowerShell
        self.assertEqual(r["plain"], [sco + "acp jobs stop --workspace-name='demo-ws' 'pt-1'", sco + "cci apps stop 'app' -w 'demo-ws'",
                                      sco + "cci apps start 'app' -w 'demo-ws'", "& '/opt/R&D/sco' init"])
        self.assertEqual(r["odd"], ["'a''b'", "'a b'", "'x;rm'", "'$(x)'", "'~/ok'", "'demo-ws'"])

    def test_what_a_card_does(self):
        """When a card rests, and what became of a name after a loss."""
        r = self.node(PAGE + """
const { state } = await import('./js/core/data.js'), { restsOf, afterwards } = await import('./js/core/cards.js'), { tailsOf } = await import('./js/core/runs.js');
state.snap = { config: {}, jobs: [], recent: [], gpu: { thresholds: { low_util_pct: 5, idle_mem_pct: 10, idle_streak: 2, settle_seconds: 900 } } };
const rests = (values, step = 300, started) => restsOf(values, 10000, step, started).map((x) => x ? 'x' : '.').join('');
const T = Math.floor(Date.now() / 60000) * 60 - 7200, H = 3600;                       // the loss, two hours ago
const run = (key, created, started, ended, o) => Object.assign({ key, name: key, display_name: 'a-s1', created: T + created * H, started: started === null ? null : T + started * H, ended: ended === null ? null : T + ended * H,
  phase: started === null ? 'queued' : ended === null ? 'running' : 'failed', reclaimed: ended !== null, gpus: 1 }, o);
const lost = run('one', -3, -2, 0), after = (...list) => { const a = afterwards(lost, [lost, ...list]); return [a.runs, a.run && a.run.key, a.text.replace(/\\d\\d:\\d\\d/g, 'T'), a.short.replace(/\\d\\d:\\d\\d/g, 'T')]; };
process.stdout.write(JSON.stringify({
  rests: [rests([80, 2, 70, 1, 1, 1, 60]), rests([null, 1, null, 1, null]), rests([1, 1, 1, 1, 1, 1], 300, 9900), rests([80, 3, 80], 1800), rests([]),
    restsOf([80, 2, 80, 1, 2, 80], 10000, 600, undefined, 600).map((x) => x ? 'x' : '.').join('')],
  twin: after(run('old', -5, -1, null)), older_waits: after(run('old', -5, null, null)), older_runs: after(run('old', -5, .5, null)),
  none: after(), another: after(run('two', .1, .2, null, { display_name: 'a-s2' })), runs: after(run('two', .1, .5, null)), waits: after(run('two', .1, null, null)),
  twice: after(run('two', .1, .5, .8)), thrice: after(run('two', .1, .5, .8), run('three', .9, null, null)), done: after(run('two', .1, .5, .8, { phase: 'succeeded', reclaimed: false })),
  older: after(run('zero', -5, -4, -3.5)), back: after(run('two', .1, .5, .8), run('three', .9, 1, null)),
  often: after(run('two', .1, .5, .8), run('three', .9, 1, 1.2), run('four', 1.3, 1.4, null)), gone: after(run('two', .1, .5, .8), run('three', .9, 1, 1.2)),
  least: after(run('two', .1, .5, .8), run('three', .9, 1, 1.2), run('four', 1.3, 1.4, 1.6, { phase: 'succeeded', reclaimed: false })),
  both: after(run('two', .1, .5, null), run('three', .9, 1, null)),
  first: (() => { const a = afterwards(lost, [lost, run('two', .1, .5, .8), run('three', .9, 1, null)]); return [a.kind, (a.again - T) / H]; })(),
  tails: tailsOf(['x-gaia-dapo-s4', 'x-gaia-ppo-s4', 'x-node-s2', 'word']), numbers: [['eval-mmlu-ck800', 'eval-ruler-ck7600'], ['eval-mmlu-ck800']].map((l) => tailsOf(l).map((x) => x.tail)),
}));
process.exit(0);
""")
        # One low reading is a pause, readings that are missing say nothing, and the first quarter of an hour is the start.
        self.assertEqual(r["rests"], ["...xxx.", ".xxx.", "...xxx", ".x.", "", "...xx."])
        self.assertEqual(r["twin"], [False, None, "没有再排队，同名的另一个还在跑", "没有再排队"])
        self.assertEqual(r["older_waits"], [False, "old", "又在排队", "又在排队"], "it asked before the lost one did, and still waits")
        self.assertEqual(r["older_runs"], [True, "old", "T 又开跑", "T 又开跑"])
        self.assertEqual(r["none"], [False, None, "没有再排队", "没有再排队"])
        self.assertEqual(r["another"], r["none"], "another name is another job")
        self.assertEqual(r["older"], r["none"])
        self.assertEqual(r["runs"], [True, "two", "T 又开跑", "T 又开跑"])
        self.assertEqual(r["waits"], [False, "two", "又在排队", "又在排队"])
        self.assertEqual(r["twice"], [False, "two", "T 又开跑，T 又被收回，没有再排队", "没有再排队"])
        self.assertEqual(r["thrice"], [False, "three", "T 又开跑，T 又被收回，又在排队", "又在排队"])
        self.assertEqual(r["done"], [False, "two", "T 又开跑，T 跑完", "T 跑完"])
        # How long the name was without a card: the first start after the loss counts, whatever runs now.
        self.assertEqual(r["back"], [True, "three", "T 又开跑，T 又被收回，现在在跑", "现在在跑"])
        self.assertEqual(r["often"], [True, "four", "T 又开跑，后来又被收回 2 次，现在在跑", "现在在跑"])
        self.assertEqual(r["gone"], [False, "three", "T 又开跑，后来又被收回 2 次，没有再排队", "没有再排队"])
        self.assertEqual(r["least"], [False, "four", "T 又开跑，后来又被收回 2 次，T 跑完", "T 跑完"])
        self.assertEqual(r["first"], ["runs", 0.5])
        self.assertEqual(r["both"], [True, "three", "T 又开跑", "T 又开跑"], "two of one name can run at once")
        self.assertEqual(r["tails"], [{"tail": "s4", "head": "dapo"}, {"tail": "s4", "head": "ppo"}, {"tail": "s2", "head": ""}, {"tail": "", "head": ""}])
        self.assertEqual(r["numbers"], [["800", "7600"], ["ck800"]], "one way to write the numbers of a group")

    def test_how_long_a_card_stays(self):
        """A chance is only told where enough cards have been watched for as long."""
        r = self.node(PAGE + """
const { chanceOf, chanceText, halfText, leftAt } = await import('./js/parts/fate.js'), { hoursAlong } = await import('./js/charts/lives.js');
const H = 3600, life = (n, end = 48 * H) => ({ name: 'A', n, half: 24 * H, end, wave: false, curve: [[0, 1], [6 * H, .8], [12 * H, .6], [24 * H, .5], [end, .4]] });
const seen = { ...life(100), curve: life(100).curve.map(([t, v], i) => [t, v, [100, 40, 12, 4, 1][i]]) };
process.stdout.write(JSON.stringify({
  left: [0, 6, 7, 47].map((t) => leftAt(life(100), t * H)),
  chance: [chanceOf(life(100), 0), chanceOf(life(100), 6 * H), chanceOf(life(100), 45 * H), chanceOf(life(12), 24 * H), chanceOf(null, 0), chanceOf(life(100), null), chanceOf(seen, 12 * H), chanceOf(seen, 24 * H)],
  words: [.99, .943, .5, .02].map(chanceText),
  half: [halfText(life(9)), halfText({ ...life(9), half: null })],
  hours: [hoursAlong(5 * H), hoursAlong(30 * H), hoursAlong(1800), hoursAlong(14 * 24 * H)],
}));
process.exit(0);
""")
        self.assertEqual(r["left"], [1, 0.8, 0.8, 0.5])
        self.assertEqual(r["chance"][0], 0.8)
        self.assertAlmostEqual(r["chance"][1], 0.75)
        self.assertEqual(r["chance"][2:6], [None, None, None, None], "beyond the record, too few of them, nothing known")
        self.assertAlmostEqual(r["chance"][6], 1)
        self.assertIsNone(r["chance"][7], "how many were really watched counts, not how many it would be")
        self.assertEqual(r["words"], ["95% 以上", "约 94%", "约 50%", "不到 5%"])
        self.assertEqual(r["half"], ["一半跑满 24 小时", "一半以上跑满 2 天"])
        self.assertEqual(r["hours"], [[1, 2, 3, 4, 5], [6, 12, 18, 24, 30], [], [72, 144, 216, 288]])

    def test_the_queue(self):
        """Several requests race: the first start comes sooner than any one of them is expected."""
        r = self.node(PAGE + """
const { asked, first, stepsOf, supply } = await import('./js/core/queue.js');
const ask = (key, cards, project = 'a', slices = 0) => ({ key, cards, slices, gpus: Math.max(1, cards), project }), eta = new Map([['1', { p20: 30, p50: 60, p80: 120 }], ['2', { p20: 30, p50: 60, p80: 120 }], ['3', { p20: 200, p50: 400, p80: 800 }], ['4', { p20: null, p50: null, p80: null }]]);
const one = first([ask('1', 1)], eta), two = first([ask('1', 1), ask('2', 1, 'b')], eta), three = first([ask('3', 1, 'b'), ask('1', 1)], eta), s = supply([ask('1', 1), ask('2', 4), ask('4', 2)], eta), steps = stepsOf(s, 6 * 3600);
process.stdout.write(JSON.stringify({ one, two, three, none: first([ask('4', 1)], eta), empty: supply([], eta),
  text: [asked([ask('1', 2), ask('2', 1)]).text, asked([ask('1', 2), ask('2', 0, 'a', 1)]).text, asked([ask('2', 0, 'a', 1)]).text],
  cards: [s.cards, s.known], likely: s.upTo(60)[0], sure: [s.upTo(0)[1], s.upTo(60)[1], s.upTo(3000)[1]], after: s.after(.5), names: steps.map((x) => x.name), grows: steps[0].points.every((p, i, all) => !i || p[1] >= all[i - 1][1]) }));
process.exit(0);
""")
        self.assertAlmostEqual(r["one"]["p50"], 60, delta=1)
        self.assertEqual(r["one"]["share"][0][0], "a")
        self.assertLess(r["two"]["p50"], 50)
        self.assertAlmostEqual(r["two"]["share"][0][1], 0.5, delta=0.02)
        self.assertLessEqual(r["three"]["p50"], 60.2)
        self.assertEqual(r["three"]["share"][0][0], "a")
        self.assertGreater(r["three"]["share"][0][1], 0.8)
        self.assertIsNone(r["none"])
        self.assertIsNone(r["empty"])
        self.assertEqual(r["text"], ["3 张", "2 张和 1 份 MIG", "1 份 MIG"])
        self.assertEqual(r["cards"], [7, 5], "what has no forecast is asked for, but not promised")
        self.assertAlmostEqual(r["likely"], 2.5, delta=0.05)
        self.assertEqual(r["sure"][0], 0)
        self.assertLessEqual(r["sure"][1], 2)
        self.assertEqual(r["sure"][2], 5)
        self.assertAlmostEqual(r["after"], 60, delta=1.5)
        self.assertEqual(r["names"], ["大约再开跑", "八成可能至少"])
        self.assertTrue(r["grows"])

    def test_flags(self):
        """The figures of the largest waves come first, then that of the latest one where there is room."""
        r = self.node(PAGE + """
globalThis.getComputedStyle = () => ({ fontSize: '10px', getPropertyValue: () => '' });
document.createElement = () => ({ style: {}, getContext: () => ({ measureText: (text) => ({ width: text.length * 7 }) }) });
const { flagsOf } = await import('./js/charts/flags.js');
const at = (list, o) => flagsOf(list.map(([t, n]) => ({ t, n })), Object.assign({ x: (t) => t, from: 0, to: 600 }, o)).map((f) => [f.w.t, f.text]);
process.stdout.write(JSON.stringify({ all: at([[100, 5], [300, 20], [500, 9]]), most: at([[100, 5], [300, 20], [400, 9], [560, 2]], { most: 2 }), close: at([[300, 20], [306, 9]]), out: at([[-50, 3], [700, 4], [10, 1]]), none: at([[100, 0]]),
  twins: at([[300, 63], [330, 63], [100, 5]]), crowd: at([[300, 63], [306, 62], [312, 61], [100, 5], [500, 7]]),
  mine: [600, 330].map((to) => flagsOf([{ t: 100, n: 63, mine: 19 }, { t: 250, n: 8, mine: 0 }], { x: (t) => t, from: 0, to, mine: true }).map((f) => f.sub)),
  tight: flagsOf([{ t: 100, n: 63, mine: 19 }, { t: 145, n: 50, mine: 9 }, { t: 190, n: 40, mine: 2 }], { x: (t) => t, from: 60, to: 230, mine: true }).map((f) => [f.text, f.sub]) }));
process.exit(0);
""")
        self.assertEqual(r["all"], [[100, "−5"], [300, "−20"], [500, "−9"]])
        self.assertEqual(r["most"], [[100, None], [300, "−20"], [400, "−9"], [560, "−2"]])
        self.assertEqual(r["close"], [[300, "−20"], [306, None]])
        self.assertEqual(r["out"], [[10, "−1"]])
        self.assertEqual(r["none"], [[100, None]])
        self.assertEqual(r["twins"], [[100, "−5"], [300, "−63"], [330, "−63"]], "the one on the left has its number on its left")
        self.assertEqual(r["crowd"], [[100, None], [300, "−63"], [306, None], [312, None], [500, "−7"]], "no number is smaller than a wave without one, but for the latest")
        self.assertEqual(r["mine"], [["我 −19", None], ["我 −19", None]])
        self.assertEqual(r["tight"], [["−63", "我 −19"], [None, None], [None, None]], "rather fewer waves speak than that mine are missing")

    def test_what_i_took_note_of(self):
        """A notice counts again when it has got worse, or when it was over and has come back."""
        r = self.node(PAGE + """
const real = Date.now;
const { isSeen, see, forget } = await import('./js/core/seen.js'), { pref } = await import('./js/core/prefs.js'), { state } = await import('./js/core/data.js');
const idle = (n) => ({ id: 'idle_cards', kind: 'idle_cards', metric: `${n} 张` }), easy = { id: 'easy:a', kind: 'easy' }, out = {};
const full = (days) => { state.snap = { afs: { days_to_full: days } }; return { id: 'afs', kind: 'afs', metric: '约 12-26' }; };   // its words are a date
see(idle(2)); see(full(4)); see(easy);
out.same = [isSeen(idle(2)), isSeen(idle(1)), isSeen(full(4)), isSeen(full(6)), isSeen(easy)];
out.worse = [isSeen(idle(3)), isSeen(full(2)), isSeen({ id: 'easy:b', kind: 'easy' })];
see(idle(2), false);
out.back = isSeen(idle(2));
see(idle(2));
forget([full(4)]);
out.gone = isSeen(idle(2));                       // it has been over for a moment only
Date.now = () => real() + 700e3;
forget([full(4)]);
out.over = [isSeen(idle(2)), isSeen(full(4))];
const room = (used, days, level = 'warning') => { state.snap = { afs: { used_pct: used, days_to_full: days } }; return { id: 'afs', kind: 'afs', level }; };
const pairs = [[[86, null], [86, 5.1]], [[86, null], [97, null, 'critical']], [[97, null, 'critical'], [100, null, 'critical']], [[86, 13], [86, 5.1]], [[86, null], [86, 40]], [[86, 5], [86, null]]];
out.afs = pairs.map(([a, b]) => { see(room(...a), false); see(room(...a)); return isSeen(room(...b)); });
for (let i = 0; i < 90; i++) see({ id: 'x' + i, kind: 'other' });
out.long = [pref('seen', '').length <= 256, isSeen({ id: 'x89', kind: 'other' }), isSeen({ id: 'x0', kind: 'other' })];
process.stdout.write(JSON.stringify(out));
process.exit(0);
""")
        self.assertEqual(r["same"], [True] * 5)
        self.assertEqual(r["worse"], [False] * 3)
        self.assertEqual([r["back"], r["gone"]], [False, True])
        self.assertEqual(r["over"], [False, True])
        self.assertEqual(r["afs"], [False, False, False, False, True, True], "a disk that fills up counts again, one that no longer grows does not")
        self.assertEqual(r["long"], [True, True, False], "the newest ones stay when there are too many")

    def test_two_windows_keep_their_choices(self):
        """The backend replaces the preferences as a whole; a page that has been open for long saves only what was changed on it."""
        r = self.node(PAGE + """
let stored = { theme: 'dark', jobs_hours: 24 }, posts = [], leave = null, down = false;
globalThis.addEventListener = (name, f) => { if (name === 'pagehide') leave = f; };
globalThis.fetch = async (path, o) => {
  if (down) throw new Error('away');
  if (o.method === 'POST') { stored = JSON.parse(o.body).ui; posts.push(Object.keys(stored).sort().join()); }
  return { ok: true, status: 200, text: async () => JSON.stringify({ ui: stored }) };
};
const { mergeServer, pref, setPref } = await import('./js/core/prefs.js'), rest = (ms) => new Promise((f) => setTimeout(f, ms)), out = {};
mergeServer(stored);
stored = { theme: 'light', jobs_hours: 168 };                       // another window
setPref('board_turns', false);
await rest(900);
out.kept = [stored, pref('theme', ''), pref('jobs_hours', 0)];
mergeServer({ theme: 'light', jobs_hours: 168, board_turns: false });
out.followed = [pref('theme', ''), pref('jobs_hours', 0)];          // the theme goes with it, a range stays as it is read
setPref('theme', 'dark');
await rest(900);
mergeServer({ theme: 'light', jobs_hours: 168, board_turns: false });  // made before it was saved
out.older = [pref('theme', ''), stored.theme];
down = true;
setPref('wall_by', 'cluster');
await rest(900);
down = false;
setPref('spot_mode', 'on');
await rest(900);
out.late = [stored.wall_by, stored.spot_mode];
setPref('hello', 1);
leave();
await rest(20);
out.left = [stored.hello, stored.theme, stored.wall_by];
mergeServer(Object.assign({}, stored));                             // all of it has arrived
stored = Object.assign({}, stored, { theme: 'light' });             // the other window once more
mergeServer(Object.assign({}, stored));
setPref('hello', 2);
leave();
await rest(20);
out.again = [stored.hello, stored.theme];
process.stdout.write(JSON.stringify(out));
process.exit(0);
""")
        self.assertEqual(r["kept"], [{"theme": "light", "jobs_hours": 168, "board_turns": False}, "dark", 24])
        self.assertEqual(r["followed"], ["light", 24])
        self.assertEqual(r["older"], ["dark", "dark"], "an older snapshot does not take back what was chosen since")
        self.assertEqual(r["late"], ["cluster", "on"], "what could not be saved goes with the next")
        self.assertEqual(r["left"], [1, "dark", "cluster"], "what was changed just before the page closed")
        self.assertEqual(r["again"], [2, "light"], "what was saved here once does not come back over a later choice")

    def test_names_on_a_curve(self):
        """Wherever two moments lie on a curve, their names touch neither each other nor the edge."""
        (names, width), faults = self.drawn("""
const { CurveChart } = await import('./js/charts/curve.js');
const box = document.createElement('div'), names = [];
w.root.appendChild(box);
for (let at = 0; at <= 40; at += 0.5) {
  const y = (x) => Math.exp(-x / 60);
  render(box, h(CurveChart, { key: at, label: 'x', height: 126, x0: 0, x1: at * 1.2 + 7, max: 1, coarse: true, axis: (v) => v * 100 + '%', series: [{ id: 'a', name: 'a', color: 'red', step: true, points: Array.from({ length: 60 }, (_, x) => [x, y(x)]) }],
    marks: [{ x: at, y: y(at), name: `现在 ${Math.round(y(at) * 100)}%` }, { x: at + 6, y: y(at + 6), name: `再过 6 小时 ${Math.round(y(at + 6) * 100)}%` }] }));
  await w.settle();
  names.push([...box.querySelectorAll('.ref-name')].map((t) => [t.textContent, Number(t.getAttribute('x')), Number(t.getAttribute('y'))]));
}
const out = [names, 440];
""")
        self.assertEqual(faults, [])
        self.assertEqual(len(names), 81)
        room = lambda text: sum(12.2 if c > "\u2e80" else 3.6 if c == " " else 7.6 for c in text)
        for pair in names:
            self.assertEqual(len(pair), 2)
            for text, x, y in pair:
                self.assertGreaterEqual(x, 0, pair)
                self.assertLessEqual(x + room(text), width, pair)
                self.assertGreater(y, 9, pair)
            (a, ax, ay), (b, bx, by) = pair
            self.assertTrue(ax + room(a) <= bx or bx + room(b) <= ax or abs(ay - by) >= 12, pair)

    def test_a_curve_with_a_hole(self):
        """Where nothing was measured the line breaks off, and nothing is said about it. Values that differ in their last digits only end in a drawing as well."""
        out, faults = self.drawn("""
const { CurveChart } = await import('./js/charts/curve.js'), { CourseChart } = await import('./js/charts/course.js');
const box = document.createElement('div'), points = [[0, 0.5], [1, 0.6], [2, 0.7], [3, null], [4, 0.2], [5, 0.3]], key = (k) => box.querySelector('svg').dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true })), out = [];
w.root.appendChild(box);
const draw = (more = 0) => render(box, h(CurveChart, { label: 'x', height: 126, x0: 0, x1: 5, max: 1, axis: (v) => v * 100 + '%', format: (v) => v.toFixed(2), series: [{ id: 'a', name: 'a', color: 'red', fill: true, points: points.map(([x, y]) => [x, y === null ? null : y + more]) }] }));
draw();
await w.settle();
out.push(box.querySelector('path.line').getAttribute('d').split('M').length - 1, box.querySelectorAll('path.wash').length);
const said = new Set();
for (let i = 0; i < 60; i++) { key('ArrowRight'); said.add(document.querySelector('.tip .tip-value')?.textContent ?? 'nothing'); }
out.push([...said]);
draw(0.1);                                                   // new figures: what is pointed at is told with them
await w.settle();
out.push(document.querySelector('.tip .tip-value').textContent);
render(box, h(CourseChart, { label: 'y', name: 'y', height: 132, format: String, seen: [0, 2], points: [1, 0.9999999999999999, 0.9999999999999998].map((v, n) => ({ n, v, step: String(n) })) }));
await w.settle();
""")
        self.assertEqual(faults, [])
        self.assertEqual(out[:2], [2, 2])
        self.assertIn("nothing", out[2])
        self.assertEqual(out[2][-1], "0.30")
        self.assertEqual(out[3], "0.40")

    def test_waiting_cards_stay_in_their_channel(self):
        """On the large screen the cards that wait never lie on each other or above their channel, and stand in the order they start in."""
        rounds, faults = self.drawn("""
const { places } = await import('./js/charts/pulse.js');
let seed = 7;
const any = (n) => (seed = (seed * 48271) % 2147483647) % n, out = [];
for (let round = 0; round < 400; round++) {
  const rows = 1 + any(3), cols = 2 + any(9), fine = any(2) ? 8 : 1, room = rows * cols, queue = [];
  for (let n = 0; ;) { const gpus = [1, 1, 1, 2, 4][any(5)]; if (n + gpus > room) break; queue.push({ key: 'k' + queue.length, gpus, at: any(4) ? any(1000) / 1000 : 1 }); n += gpus; if (!any(6)) break; }
  const lead = Math.min(...queue.map((q) => q.at)), list = places(queue, cols, cols - 1, rows, (q) => q.at, fine, lead);
  out.push([rows, cols, sum(queue), list.map((x) => [x.col, x.row, x.q.at])]);
}
function sum(queue) { return queue.reduce((n, q) => n + q.gpus, 0); }
""")
        self.assertEqual(faults, [])
        for rows, cols, cards, list_ in rounds:
            self.assertEqual(len(list_), cards)
            for i, (col, row, at) in enumerate(list_):
                self.assertTrue(0 <= col <= cols - 1 and 0 <= row < rows, (rows, cols, list_))
                for other, line, later in list_[i + 1:]:
                    self.assertTrue(row != line or abs(col - other) >= 1, (rows, cols, list_))
                    self.assertTrue(later < at or other >= col, (rows, cols, list_))

    def test_what_is_said_of_a_request(self):
        out, faults = self.drawn("""
state.snap = { clusters: [{ name: 'gpu-cluster-a', display_name: 'gpu_cluster_a' }], projects: [], config: {} };
answer = (path) => path.startsWith('/api/forecast') ? { now: Date.now() / 1000, supply: [], whatif: [], jobs: [['a', 40], ['fresh', 40], ['few', 4], ['other', 40]].map(([uid, n]) => ({ key: 'pt-1:' + uid, usual: { gpus: 1, n, p50: 60, p80: 120, days: 3 } })) } : null;
const { requestTip } = await import('./js/parts/cards.js'), { forecast } = await import('./js/core/queue.js');
forecast();
await w.settle();
const ask = (o) => { const of = Object.assign({ name: 'pt-1', uid: 'a', phase: 'queued', quota: 'SPOT', cluster: 'gpu-cluster-a', gpus: 1, created: Date.now() / 1000 - 3 * 3600, mine: true }, o); return { of, title: 'x-1', project: 'p', cluster: of.cluster, gpus: of.gpus }; };
const said = (q, f) => requestTip(q, f).textContent;
const out = { known: said(ask(), { p20: 5, p50: 30, p80: 90 }), none: said(ask(), null), fresh: said(ask({ uid: 'fresh', created: Date.now() / 1000 - 60 }), null), few: said(ask({ uid: 'few', gpus: 8 }), null), other: said(ask({ uid: 'other', mine: false })), starting: said(ask({ phase: 'starting' }), { p50: 30, p80: 90 }) };
""")
        self.assertEqual(faults, [])
        for word in ("在排队", "已经等了", "3 小时", "一半可能", "八成可能"):
            self.assertIn(word, out["known"])
        self.assertNotIn("说不准", out["known"])
        self.assertIn("什么时候开跑说不准近 3 天要 1 张的请求，八成等 2 小时以内，它等得比这久", out["none"])
        self.assertTrue(out["fresh"].endswith("八成等 2 小时以内"), out["fresh"])
        self.assertTrue(out["few"].endswith("说不准"), "four cases say nothing")
        self.assertNotIn("说不准", out["other"], "nobody asked when the requests of others start")
        self.assertIn("启动中", out["starting"])
        self.assertNotIn("可能", out["starting"])

    def test_the_way_back(self):
        """Back finds a page as it was left, the large screen goes back to where it was opened, and Escape takes back what was chosen last."""
        out, faults = self.drawn("""
const r = await import('./js/core/router.js'), { undoes, undo, forgetChoices } = await import('./js/core/keys.js');
const went = [], told = [], done = [];
window.history.go = (n) => went.push(n);
r.startRouter(['one', 'two', 'board'], 'one', (moved, place) => told.push([moved, place.length]));
r.leave('two');
const byAddress = r.route.page;
r.go('board');
r.leave('one');
r.setArgs({ scene: 'day' }, true);
r.leave('one');
r.setArgs({ scene: 'next' });
r.leave('one');
const draw = () => { forgetChoices(); undoes(() => done.push('window')); for (const k of ['project', 'state']) if (r.route.args[k]) undoes(() => { done.push(k); r.setArgs({ [k]: null }); }, k); };
r.go('two', { state: 'failed' });
r.setArgs({ project: 'rm' });
for (let i = 0; i < 4; i++) { draw(); undo(); }
r.go('one', { state: 'failed', project: 'rm' });
draw(); undo(); undoes(() => done.push('inner')); undo();
const { score } = await import('./js/parts/palette.js');
const out = { byAddress, went, told, done, loose: score('agent-node-s01-j', 'anoj').value > 0, hidden: score('dark theme waiguan', 'mig', true).value, whole: score('dark theme waiguan', 'theme', true).value > 0 };
""")
        self.assertEqual(faults, [])
        self.assertEqual(out["byAddress"], "two", "a page that was opened by its address has nothing behind it")
        self.assertEqual(out["went"], [-1, -1, -2], "a scene that was changed on the way is one step more, unless it took the place of the last")
        self.assertTrue(all(n >= 1 for _, n in out["told"]))
        self.assertEqual(out["done"][:4], ["project", "state", "window", "window"], "the filter that was set last goes first, the window after all of them")
        self.assertEqual(out["done"][4:], ["state", "inner"], "of two that came with one address the inner one")
        self.assertEqual([out["loose"], out["hidden"], out["whole"]], [True, 0, True], "letters that only follow each other count in what one can read")

    def test_what_asks_for_me(self):
        """The notices: the worst first, one entry for all requests that wait too long, and nothing twice."""
        out, faults = self.drawn("""
const { leads, notices } = await import('./js/frame.js');
const t = Math.floor(Date.now() / 1000), ask = (name, hours) => ({ name, uid: 'u', display_name: 'run-' + name, phase: 'queued', mine: true, gpus: 1, quota: 'SPOT', cluster: 'a', created: t - hours * 3600 });
const long = ['pt-1', 'pt-2', 'pt-3'].map((job) => ({ kind: 'queue_long', level: 'warn', title: '排队时间过长', body: 'x', job })), idle = { kind: 'gpu_idle', level: 'warn', title: '显卡可能空闲', body: 'x', job: 'pt-9' };
const due = { id: 'overdue', kind: 'overdue', level: 'warning', title: '有个请求等得太久', body: '它等了 5 小时。', page: 'jobs', args: { state: 'queued', job: 'pt-2' } }, resting = { id: 'idle_cards', kind: 'idle_cards', level: 'warning', title: '2 张卡没在算', body: 'x', page: 'wall', args: {} };
const full = { id: 'afs', kind: 'afs', level: 'critical', title: 'AFS 写满了', body: 'x', page: 'storage', args: {} }, over = { id: 'wave_over', kind: 'wave_over', level: 'good', title: '回收潮过去了', body: 'x' };
const told = (insights, alerts, all) => {
  state.snap = { generated_at: t, config: { user_name: 'me' }, clusters: [], projects: [], jobs: [ask('pt-1', 3), ask('pt-2', 5), ask('pt-3', 4)], recent: [], sources: {}, insights, alerts };
  return notices(all).map((n) => ({ kind: n.kind, title: n.title, body: n.body, metric: n.metric, args: n.args, leads: leads(n) }));
};
const out = { three: told([], long), one: told([], long.slice(0, 1)), due: told([due], long), alone: told([due], long.slice(1, 2)), twice: told([resting], [idle]), once: told([], [idle]), order: told([resting, full, over], long), good: told([over], [], true), quiet: told([over], []),
  lost: told([], [{ kind: 'source_error', source: 'afs', level: 'error', title: 'AFS 用量获取失败', body: 'x' }, { kind: 'collect_error', level: 'error', title: '采集出错', body: 'x' }]) };
""")
        self.assertEqual(faults, [])
        self.assertEqual([(n["title"], n["metric"], n["args"]) for n in out["three"]], [("3 个请求等得太久", "5 小时", {"state": "queued"})])
        self.assertIn("run-pt-2 等了 5 小时", out["three"][0]["body"])
        self.assertEqual([(n["title"], n["args"]) for n in out["one"]], [("有个请求等得太久", {"state": "queued", "job": "pt-1:u"})])
        self.assertEqual([n["title"] for n in out["due"]], ["有个请求等得太久"])
        self.assertIn("一共 3 个等得比我设的提醒线久", out["due"][0]["body"])
        self.assertEqual(out["alone"][0]["body"], "它等了 5 小时。", "the one that is late is the only one")
        self.assertEqual([n["kind"] for n in out["twice"]], ["idle_cards"], "one card, told once")
        self.assertEqual([n["kind"] for n in out["once"]], ["gpu_idle"])
        self.assertEqual([n["kind"] for n in out["order"]], ["afs", "idle_cards", "queue_long"], "the worst first, good news only in the list")
        self.assertEqual([[n["kind"], n["leads"]] for n in out["good"]], [["wave_over", False]], "it leads nowhere and is no button")
        self.assertEqual(out["quiet"], [])
        self.assertEqual([n["leads"] for n in out["lost"]], [True, True], "to the list of sources")

    def test_whose_work_it_is(self):
        """Without an account nothing is mine, and the pages about my own work say so instead of showing that there is none."""
        out, faults = self.drawn("""
const { isMine } = await import('./js/core/runs.js'), { needsMe, whoAmI } = await import('./js/parts/first.js');
const as = (user, setup) => { state.snap = { config: { user_name: user }, setup_required: setup, clusters: [], projects: [] }; }, rows = [{ mine: true }, { mine: false, user: 'me' }, { user: 'me' }, { user: 'you' }, {}], pages = ['overview', 'wall', 'timeline', 'usage', 'jobs', 'clusters', 'events'], out = {};
as('me'); out.me = [rows.map(isMine), pages.filter(needsMe)];
as(''); out.nobody = [rows.map(isMine), pages.filter(needsMe)];
as('', true); out.setup = pages.filter(needsMe);
const box = document.createElement('div');
w.root.appendChild(box);
as(''); render(box, whoAmI()); out.said = box.textContent;
""")
        self.assertEqual(faults, [])
        self.assertEqual(out["me"], [[True, False, True, False, True], []], "answers that hold only my runs name nobody")
        self.assertEqual(out["nobody"], [[True, False, False, False, True], ["overview", "wall", "timeline", "usage"]])
        self.assertEqual(out["setup"], [], "the first start asks for it itself")
        self.assertIn("没有填账号", out["said"])
        self.assertIn("去填账号", out["said"])

    def test_the_next_cards(self):
        """How many of the waiting cards start in the next hours, in words that fit beside a chart."""
        out, faults = self.drawn("""
const near = { p20: 20, p50: 60, p80: 150 };
answer = (path) => path.startsWith('/api/forecast') ? { now: Date.now() / 1000, supply: [], whatif: [], jobs: [{ key: 'a', name: 'a', ...near }, { key: 'b', name: 'b', ...near }, { key: 'c', name: 'c', p20: null, p50: null, p80: null }] } : null;
state.snap = { generated_at: 1, config: {}, clusters: [], projects: [] };
const { ahead, forecast } = await import('./js/core/queue.js');
const ask = (key, cards, starting = false) => ({ key, cards, slices: 0, gpus: cards, project: 'p', starting }), told = (...asks) => { const a = ahead(asks); return a && { hours: a.hours, cards: a.cards, say: a.say, steps: a.steps.map((x) => x.name), tip: a.tip(3600) }; };
const early = told(ask('a', 1));
forecast();
await w.settle();
const out = { early, none: told(), one: told(ask('a', 4)), two: told(ask('a', 1), ask('b', 2)), dark: told(ask('a', 1), ask('b', 1), ask('c', 3)), blind: told(ask('c', 1)), soon: told(ask('c', 1, true)) };
""")
        self.assertEqual(faults, [])
        self.assertEqual(out["early"]["say"], [], "nothing is said before there is an answer")
        self.assertEqual([out["none"], out["blind"]], [None, None], "nothing waits, or nobody knows")
        self.assertEqual(len(out["one"]["say"]), 3)
        self.assertRegex(out["one"]["say"][0][0], r"^4 张约 .+ 开跑$")
        self.assertRegex(out["two"]["say"][0][0], r"^\d 小时内再开跑约 [23] 张$")
        self.assertEqual(out["dark"]["cards"], 5)
        self.assertIn("其中 3 张什么时候开跑说不准", out["dark"]["tip"]["foot"])
        self.assertIsNone(out["two"]["tip"]["foot"])
        self.assertRegex(out["soon"]["say"][0][0], r"^1 张约 .+ 开跑$", "what is starting needs no forecast")
        for part in out["two"]["say"]:
            self.assertLessEqual(len(part), 2)

    def test_a_record_with_too_much_in_it(self):
        """事件: cells as long as they have room, columns when they do not, and every card is counted once either way."""
        out, faults = self.drawn("""
const { arrange, cellsOf } = await import('./js/charts/bursts.js');
const KINDS = ['start', 'done', 'taken', 'failed', 'stopped'], H = 3600;
const sheet = (bands, each, most) => Array.from({ length: bands }, (_, i) => { const t0 = (bands - i) * H; return { t0, t1: t0 + H, a: t0, b: t0 + H, day: null, strikes: [], moments: Array.from({ length: each }, (_, k) => { const kind = KINDS[k % 5]; return { key: i + '-' + k, run: {}, t: t0 + (k * 977) % H, up: kind === 'start', kind, n: k === 3 ? most : 1 }; }) }; });
const told = (lines) => {
  const s = arrange(lines, 1200, 700, [0, .25, .5, .75, 1], null), all = lines.reduce((n, l) => n + l.moments.reduce((m, x) => m + cellsOf(x), 0), 0);
  const cells = s.lines.reduce((n, l) => n + (l.cells ? l.cells.length : 0) + (l.more ? l.more.reduce((m, x) => m + (x ? x.n : 0), 0) : 0), 0), columns = s.lines.reduce((n, l) => n + (l.slots || []).reduce((m, x) => m + [...x.up, ...x.down].reduce((q, y) => q + y.n, 0), 0), 0);
  return { all, cells, columns, step: s.step || 0, full: s.full, over: s.over, within: s.lines.every((l) => (l.slots || []).every((x) => x.x >= 0 && x.x + x.w <= s.W + 1)) };
};
const out = { few: told(sheet(24, 10, 1)), many: told(sheet(24, 1600, 1)), spike: told([...sheet(1, 1600, 4000), ...sheet(23, 1600, 1)]) };
""")
        self.assertEqual(faults, [])
        self.assertEqual(out["few"]["step"], 0)
        self.assertEqual(out["few"]["cells"], out["few"]["all"])
        for name in ("many", "spike"):
            self.assertGreater(out[name]["step"], 0, name)
            self.assertEqual(out[name]["columns"], out[name]["all"], name)
            self.assertTrue(out[name]["within"], name)
        self.assertEqual(out["many"]["over"], 0)
        self.assertGreater(out["spike"]["over"], 0, "one hour with very many cards does not press all others flat")
        self.assertLess(out["spike"]["full"], 200)

    def test_answers_and_accounts(self):
        """An answer is kept when it was asked for before the first snapshot, and dropped when it is about another account."""
        out, faults = self.drawn("""
const { use, loadSnapshot, beginRender, endRender, trouble } = await import('./js/core/data.js');
const held = [], out = [], shot = (user) => ({ generated_at: Math.random(), config: { workspace: 'w', user_name: user, ui_refresh_seconds: 5 } });
let user = 'a';
globalThis.fetch = (path) => path.startsWith('/api/snapshot') ? Promise.resolve(new Response(JSON.stringify(shot(user)), { status: 200, headers: { 'Content-Type': 'application/json' } }))
  : new Promise((done) => held.push([path, (data, status = 200) => done(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }))]));
const look = (...paths) => { beginRender(); const r = paths.map(([p, q]) => use(p, q)); endRender(); return r.map((x) => [x.data === undefined ? null : x.data, x.pending, x.old]); }, tick = () => w.settle();
out.push(look(['/api/one']));                              // before anything is known
await loadSnapshot();
held.shift()[1]({ v: 1 });
await tick();
out.push(look(['/api/one']));                              // it came late and is still right
out.push(look(['/api/one', { hours: 24 }]));                // another range: the last one stays until it comes
user = 'b';
await loadSnapshot();
held.shift()[1]({ v: 'of a' });
await tick();
out.push(look(['/api/one', { hours: 24 }]));                // of the account before: asked again
held.shift()[1]({ v: 'of b' });
await tick();
out.push(look(['/api/one', { hours: 24 }]));
look(['/api/two'], ['/api/three']);
held.splice(0).forEach((x) => x[1]({ error: '太忙' }, 500));
await tick();
look(['/api/two'], ['/api/three']);
const t = trouble();
out.push([t && t.message, t && t.n, t && t.blank]);
look(['/api/four', { scope: 'mine' }]);
held.shift()[1]({ v: 'mine' });
await tick();
look(['/api/four', { scope: 'mine' }]);
out.push(look(['/api/four', { scope: 'mine', hours: 2 }]), look(['/api/four', { scope: 'all' }]));      // everybody's does not stand in for mine
held.splice(0).forEach((x) => x[1]({ error: '坏了' }, 500));
await tick();
out.push(look(['/api/four', { scope: 'mine', hours: 2 }]));                                             // nor the last range for one that failed
""")
        self.assertEqual(faults, [])
        self.assertEqual(out[0], [[None, True, False]])
        self.assertEqual(out[1], [[{"v": 1}, False, False]])
        self.assertEqual(out[2], [[{"v": 1}, True, True]])
        self.assertEqual(out[3], [[None, True, False]])
        self.assertEqual(out[4], [[{"v": "of b"}, False, False]])
        self.assertEqual(out[5], ["太忙", 2, 2])
        self.assertEqual(out[6], [[{"v": "mine"}, True, True]])
        self.assertEqual(out[7], [[None, True, False]])
        self.assertEqual(out[8], [[None, False, False]])

    def test_short_words(self):
        """The figure of a notice beside the name of its page, and whose clock a log tells."""
        out, faults = self.drawn("""
const { brief } = await import('./js/frame.js'), { zoneOf } = await import('./js/parts/logview.js');
const t = Date.now() / 1000, H = 3600, zone = (at, o) => { const z = zoneOf(at, o); return [z.zone, z.sure]; };
const out = {
  brief: [['afs', '今天'], ['afs', '约 12-26'], ['afs', '4 天'], ['idle_cards', '2 张'], ['overdue', '7.4 小时'], ['wave', '−11'], ['hard', '3 小时', '最久的请求已经等了 3 小时'], ['hard', '2 小时', '现在要等 2 小时，一般等 1 小时'], ['other', '12']].map(([kind, metric, body = '']) => brief({ kind, metric, body })),
  // It ended two hours ago: both clocks would do, until another log has shown which one is in use here.
  open: zone(t - 2 * H, { started: t - 20 * H }), rest: zone(t - 2 * H + 8 * H, { started: t - 20 * H, rest: 2 * H }), here: zone(t - 5, { started: t - H }), beijing: zone(t + 8 * H - 5, { started: t - H }), after: zone(t - 2 * H, { started: t - 20 * H }),
};
""")
        self.assertEqual(faults, [])
        self.assertEqual(out["brief"], ["今天写满", "约 12-26 写满", "4 天后写满", "2 张没在算", "等了 7.4 小时", "收回 11 张", "等了 3 小时", "要等 2 小时", "12"])
        self.assertEqual(out["open"], [0, False])
        self.assertEqual(out["rest"], [8, True])
        self.assertEqual(out["here"], [0, True])
        self.assertEqual(out["beijing"], [8, True])
        self.assertEqual(out["after"], [8, True])

    def test_names_of_clusters(self):
        """Clusters and nodes are called by the part of their name that tells them apart, clusters in the sentences of the backend too."""
        r = self.node(PAGE + """
const { state } = await import('./js/core/data.js');
const n = await import('./js/core/names.js'), { tailOf } = await import('./js/core/runs.js');
const pair = (name) => ({ name, display_name: name.replace(/-/g, '_') });
const told = (names, ...texts) => { state.snap = { clusters: names.map(pair), projects: [] }; return texts.map(n.inShort); };
process.stdout.write(JSON.stringify({
  tails: ['agent-node-s27', 'eval-mmlu-ck11200', 'eval_mmlu_ck8000', 'rm-longname', 'eval2024', ''].map(tailOf),
  short: ['gpu-cluster-a', 'debug_mig_cluster_a', 'compute-cluster-07x', 'compute-cluster-07x-02', 'cluster', '', 'west'].map(n.clusterShort),
  one: told(['gpu-cluster-a', 'gpu-cluster-ab'], 'gpu_cluster_a 现在好抢', 'x-node-s1 在 gpu_cluster_a 等了 9 小时', '放 gpu-cluster-ab 更快', '没有提到集群', null),
  two: told(['compute-cluster-07x', 'compute-cluster-07x-02'], '在 compute_cluster_07x_02 等了 9 小时，在 compute_cluster_07x 只等了 1 小时', 'compute-cluster-07x-021 不是这一个'),
}));
process.exit(0);
""")
        self.assertEqual(r["tails"], ["s27", "11200", "8000", "", "", ""])
        self.assertEqual(r["short"], ["集群 A", "调试 MIG A", "07x", "07x-02", "cluster", "未知", "west"])
        self.assertEqual(r["one"], ["集群 A 现在好抢", "x-node-s1 在集群 A 等了 9 小时", "放集群 AB 更快", "没有提到集群", ""])
        self.assertEqual(r["two"], ["在 07x-02 等了 9 小时，在 07x 只等了 1 小时", "compute-cluster-07x-021 不是这一个"])


@unittest.skipUnless(NODE, "Node.js is not installed")
class DrawTests(InNode):
    """Every page drawn against a backend in demo mode, and everything on it pressed."""

    GROUPS = ("overview,wall,timeline,board", "usage,jobs,members", "clusters,spot,replay,mini",
              "pool,cci,storage,events", "settings,frame,drawer")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from scpanel.collector import Collector
        from scpanel.config import ConfigStore
        from scpanel.demo import FakeSco
        from scpanel.server import PanelApp, make_server
        from scpanel.store import Store
        d = cls.tmp.name
        cls.cfg = ConfigStore(os.path.join(d, "config.json"), demo=True)
        cls.store = Store(os.path.join(d, "panel.db"))
        cls.sco = FakeSco()
        cls.collector = Collector(cls.cfg, cls.store, cls.sco, demo=True)
        cls.collector.run_cycle(backfill="sync")
        # With what the cards do, where a platform lets the panel ask them. One that does nothing is only told after two rounds.
        cls.readings = [cls.collector.gpu.run_round() for _ in range(2)][1] is not None
        cls.collector.run_cycle(backfill="sync")
        cls.app = PanelApp(cls.cfg, cls.store, cls.collector, cls.sco, None, data_dir=d, demo=True)
        cls.httpd = make_server(cls.app, 0)
        cls.app.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.collector.stop()
        cls.store.close()
        super().tearDownClass()

    def draw(self, *groups):
        """The pages of each group in a Node of their own, at the same time."""
        env = dict(os.environ, TZ="UTC", NODE_OPTIONS="")
        base = "http://127.0.0.1:%d" % self.app.port
        running = [subprocess.Popen([NODE, os.path.join(HERE, "pages.mjs"), self.web, base, self.app.token, g],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) for g in groups]
        pages, calls = {}, []
        try:
            for g, p in zip(groups, running):
                out, err = p.communicate(timeout=240)
                self.assertEqual(p.returncode, 0, g + ": " + err.decode("utf-8", "replace")[-3000:])
                r = json.loads(out.decode("utf-8"))
                pages.update(r["pages"])
                calls += r["calls"]
        finally:
            for p in running:
                if p.poll() is None:
                    p.kill()
                    p.communicate()
        return pages, calls

    def check(self, pages):
        for name, p in sorted(pages.items()):
            self.assertEqual(p["faults"], [], "%s (after pressing %s)" % (name, p.get("at")))
            for text in ("这一页出错了", "这一页没有加载出来", "连不上本机后端", "接口不存在"):
                self.assertNotIn(text, p["text"], name)

    def test_every_page(self):
        pages, calls = self.draw(*self.GROUPS)
        self.assertEqual(len(pages), 18)
        self.check(pages)
        for name, p in pages.items():
            self.assertGreater(len(p["text"]), 100, name)
            self.assertGreater(p["pressed"], 1, name)
        # The log says how far the work is, and that a figure has a course.
        for text in ("step 302/900", "loss", "tok/s", "还要约"):
            self.assertIn(text, pages["drawer"]["text"])
        self.search(pages["frame"])
        self.same(pages)
        # What the pages ask for is only ever the panel's own backend.
        for c in calls:
            self.assertRegex(c, r"^(GET|POST) /api/|^open https://github\.com/|^reload$", c)

    def same(self, pages):
        """A figure that several pages give is the same on all of them, and the one the backend gives."""
        s = self.collector.snapshot()
        mine = s["summary"]["mine"]
        large = [c["name"] for c in s["clusters"] if c["kind"] != "debug"]

        def of(running):
            return [sum(j["gpus"] for j in s["jobs"] if j["mine"] and j["cluster"] == c and bool(j["started"]) == running) for c in large]

        def says(page, pattern):
            found = re.findall(pattern, pages[page]["said"])
            self.assertTrue(found, "%s: nothing like %s in %s" % (page, pattern, pages[page]["said"][:600]))
            return [int(x.replace(",", "")) for x in found]

        ago = r"(?:[^|]*1 小时前[^|]*\|)?"
        used = {"overview": r"\|(\d+)\|" + ago + "张卡在用", "wall": r"\|(\d+) 张卡[|，]", "timeline": r"\|在用\|(\d+)\|张",
                "events": r"\|在用\|\d+\|(\d+)\|张", "members": r"\|我\|(?:[^|]*\|){3}(\d+)\|", "board": r"^(\d+)\|张我的卡在用",
                "mini": r"^(\d+)\|" + ago + "张卡在用"}
        for page, pattern in used.items():
            self.assertEqual(says(page, pattern)[0], mine["running_gpus"], "cards in use on " + page)
        # Whose they are is said in words where all of them or none are mine.
        held = re.findall(r"所有人\|([\d,]+)\|张在用(，都是我的)?(?:\|我的\|([\d,]+)\|张)?", pages["clusters"]["said"])
        self.assertEqual([int((n if all_mine else some or "0").replace(",", "")) for n, all_mine, some in held[:2]], of(True), "cards in use on clusters")
        # With "和 1 份 MIG" where a slice of a card waits too. The board counts those that start by themselves, and says then how many there are in all.
        mig = r"(?:和 \d+ 份 MIG )?"
        waits = {"timeline": r"\|在排队\|(\d+)\|张", "spot": r"\|(\d+)\|张" + mig + "在排队", "members": r"\|我\|(?:[^|]*\|){5}(\d+)\|",
                 "board": r"(\d+) 张" + mig + "在排队", "mini": r"\|(\d+)\|在排队"}
        if not re.search(waits["board"], pages["board"]["said"]):
            waits["board"] = r"\|(\d+)\|张(?:在排队|正在启动)"
        for page, pattern in waits.items() if mine["queued_gpus"] else ():
            self.assertEqual(says(page, pattern)[0], mine["queued_gpus"], "cards that wait on " + page)
        self.assertEqual(sorted(says("overview", r"\|(\d+)\|张在排队")[:2]), sorted(of(False)), "cards that wait on overview")
        lines = re.findall(r"所有人\|([\d,]+)\|张在排队\|(?:我的\|([\d,]+)\||(都是我的)|里面没有我的)|没有人在排队", pages["clusters"]["said"])
        self.assertEqual([int((n if all_mine else some or "0").replace(",", "")) for n, some, all_mine in lines[:2]], of(False), "cards that wait on clusters")
        # These go on while the pages are drawn one after the other.
        hours = {"overview": r"\|([\d,]+)\|比前 24 小时", "board": r"\|([\d,]+)\|过去一天的卡时", "mini": r"\|([\d,]+)\|卡时"}
        for page, pattern in hours.items():
            self.assertAlmostEqual(says(page, pattern)[0], mine["gpu_hours_24h"], delta=3, msg="card hours on " + page)
        # What became of the jobs of a day.
        words = ("跑完", "被收回", "失败")  # on the board in a row; its news tells of single jobs with the same words
        day = re.search(r"\|".join(word + r"\|([\d,]+) 个" for word in words), pages["board"]["said"])
        self.assertTrue(day, pages["board"]["said"][:600])
        for word, n in zip(words, day.groups()):
            self.assertAlmostEqual(says("jobs", r"\|(\d+)\|" + word)[0], int(n.replace(",", "")), delta=1, msg=word)
        if not self.readings:
            return
        # A page that does not speak of them has none.
        idle = {page: int((re.findall(pattern, pages[page]["said"]) or [0])[0]) for page, pattern in
                (("overview", r"\|没在算\|(\d+)"), ("wall", r"\|(\d+)\|没在算"), ("board", r"\|(\d+)\|张没在算"), ("mini", r"\|(\d+)\|没在算"))}
        self.assertLessEqual(max(idle.values()) - min(idle.values()), 1, idle)
        average = {page: says(page, pattern)[0] for page, pattern in
                   (("overview", r"\|(\d+)\|%\|平均利用率"), ("wall", r"^(\d+)\|%"), ("board", r"\|平均利用率\|(\d+)%"), ("mini", r"\|利用率\|(\d+)%"))}
        self.assertLessEqual(max(average.values()) - min(average.values()), 1, average)

    def search(self, p):
        run, found = p["run"], p["found"]
        names = {typed: [g[0] for g in r["groups"]] for typed, r in found.items()}
        # Nothing typed: what needs me first, then the commands and the pages.
        self.assertEqual([g for g in names[""] if g not in ("现在", "刚看过")], ["命令", "页面"])
        for typed in ("总览", "zonglan"):
            self.assertEqual(found[typed]["groups"][0][1][0], "总览", typed)
            self.assertEqual(found[typed]["at"], ["overview", {}], typed)
        # A state comes before the word that explains it, and leads to the jobs in that state.
        self.assertEqual(found["被收回"]["groups"][0], ["按状态看", ["被收回的任务"]])
        self.assertEqual(names["被收回"][-2:], ["名词", "记号"])
        self.assertEqual(found["被收回"]["at"], ["jobs", {"state": "taken"}])
        self.assertEqual(names["一半可能"][0], "名词")
        # A name is found once, however often it ran, and a number leads to that very run.
        self.assertEqual(found[run["title"]]["groups"][0][0], "任务")
        self.assertEqual(found[run["title"]]["groups"][0][1][0], run["title"])
        for typed in (run["name"], run["title"]):
            self.assertEqual(found[typed]["at"][1].get("job", "").split(":")[0], run["name"], typed)
        self.assertIn(run["title"], found[run["name"][:5]]["groups"][0][1] + [run["title"]])
        self.assertEqual(p["hasty"], "usage", "Enter came before the list was drawn")
        self.assertIn("没有找到", found["zz qq"]["text"])
        self.assertEqual(len(found["zz qq"]["groups"]), 1)
        if p["bell"][0]:
            self.assertEqual(p["bell"], [p["bell"][0], p["bell"][0] - 1, p["bell"][0]])

    def test_the_first_start(self):
        """Without a workspace the page 开始使用 stands in the place of every other."""
        was = self.cfg.get()
        self.cfg.update({"workspace": "", "user_name": ""})
        self.collector.run_cycle(backfill="skip")
        try:
            pages, _ = self.draw("overview")
        finally:
            self.cfg.update({"workspace": was["workspace"], "user_name": was["user_name"]})
            self.collector.run_cycle(backfill="sync")
        self.check(pages)
        self.assertIn("只看不动", pages["overview"]["text"])


if __name__ == "__main__":
    unittest.main()

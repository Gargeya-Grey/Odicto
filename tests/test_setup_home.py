"""Home says what is wrong and has the button that fixes it (bugs 53 and 62).

The page's own functions run in Node over a small fake page. No browser, server or Odicto.
"""

from __future__ import annotations

import shutil
import unittest

from tests.test_setup_structure import functions, run_node, view

FAKE = r"""
var WRITES = 0, SHOWN = [], TOASTS = [], FETCHED = [];
function Node_(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.className = ''; this._text = ''; this.hidden = false; this.disabled = false; this.listeners = {}; }
Node_.prototype.appendChild = function (c) { this.children.push(c); return c; };
Node_.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
Node_.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
Node_.prototype.hasAttribute = function (k) { return k in this.attrs; };
Node_.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
Node_.prototype.toggleAttribute = function (k, on) { if (on) this.attrs[k] = ''; else delete this.attrs[k]; };
Node_.prototype.addEventListener = function (type, fn) { this.listeners[type] = fn; };
Object.defineProperty(Node_.prototype, 'textContent', {
  get: function () { return this._text + this.children.map(function (c) { return c.textContent; }).join(''); },
  set: function (v) { WRITES += 1; this._text = String(v); this.children = []; }
});
var document = { createElement: function (t) { return new Node_(t); } };
var byId = {};
function el(id) { return byId[id] || (byId[id] = new Node_('div')); }
function showView(name) { SHOWN.push(name); }
var SYNCS = 0, NOW = 0, LEAF = { hero: null };
var performance = { now: function () { return NOW; } };
function leafPreviewSync() { SYNCS += 1; }
function pollStatus() {}
function toast(kind, text) { TOASTS.push([kind, text]); }
var ANSWER = null;
function fetch(url, options) {
  FETCHED.push([url, (options || {}).method || 'GET']);
  return new Promise(function (resolve) { ANSWER = function (data) { resolve({ json: function () { return Promise.resolve(data); } }); }; });
}
function URLSearchParams(v) { return v; }
function buttons(node) { return node.children.reduce(function (all, c) { return all.concat(c.tag === 'button' ? [c] : buttons(c)); }, []); }
function status(more) {
  return Object.assign({ running: false, ready: false, state: '', microphone: '', admin: false, waiting_for: '',
    waiting_detail: '', permission: null, mac_permissions_ready: false, notices: [], crashed_at: null }, more || {});
}
function hero() {
  var start = el('start_button'), restart = el('restart_button');
  return { title: el('hero_title').textContent, sub: el('hero_sub').textContent,
           main: start.hidden ? null : start.textContent, restart: !restart.hidden };
}
"""

NAMES = ("mk", "setStatusText", "setupActionLabel", "crashedAt", "renderNotices", "heroLeafState",
         "setHeroLeaf", "renderStatus", "startOdicto", "restartOdicto")


def run(steps: str):
    from tests.test_setup_structure import SCRIPT
    import re
    declared = "\n".join(re.search(r"^var %s = .*?;$" % name, SCRIPT, re.M | re.S).group(0) for name in (
        "STARTUP_WAIT_MESSAGES", "VIEW_BUTTON_NAMES", "SETUP_PERMISSION", "HERO_VIEW", "RESTARTING", "HERO_LEAF"))
    declared += "\n" + re.search(r"^const LEAF_WORDS = .*?;$", SCRIPT, re.M | re.S).group(0)
    return run_node(FAKE + declared + "\n" + functions(*NAMES)
                    + "\n(async function () {\n" + steps + "\nconsole.log(JSON.stringify(out));\n})();")


class TestHomeMarkup(unittest.TestCase):
    def test_the_notices_sit_right_below_the_hero(self):
        home = view("overview")
        self.assertLess(home.index('id="permission_guide"'), home.index('id="home_notices"'))
        self.assertLess(home.index('id="home_notices"'), home.index('id="try_dictation"'))
        self.assertIn('id="restart_button"', home)


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestHomeStates(unittest.TestCase):
    def test_stopped_offers_start_and_nothing_else(self):
        out = run("renderStatus(status()); var out = hero();")
        self.assertEqual(out, {"title": "Odicto is installed", "main": "Start Odicto", "restart": False,
                               "sub": "Start it to get ready for your first dictation."})

    def test_a_crash_is_said_with_its_time(self):
        out = run("""
var today = new Date(); today.setHours(14, 3, 0, 0);
renderStatus(status({ crashed_at: today.getTime() / 1000 })); var first = hero();
renderStatus(status({ crashed_at: new Date(2020, 0, 5, 9, 7).getTime() / 1000 }));
var out = [first, hero().title];""")
        self.assertEqual(out, [{"title": "Odicto stopped by itself at 14:03.", "sub": "Start it again.",
                                "main": "Start Odicto", "restart": False},
                               "Odicto stopped by itself at 09:07 on 5 January."])

    def test_an_odicto_that_came_back_after_a_crash_says_so_in_a_row(self):
        out = run("""
var today = new Date(); today.setHours(14, 3, 0, 0);
var ai = { code: 'ai', message: 'AI is off.', view: '' };
renderStatus(status({ running: true, ready: true, crashed_at: today.getTime() / 1000, notices: [ai] }));
var out = [hero().title, el('home_notices').children.map(function (row) { return row.textContent; })];""")
        self.assertEqual(out, ["Odicto is ready", ["Odicto stopped by itself at 14:03 and started again.",
                                                   "AI is off."]])

    def test_a_shortcut_that_does_not_work_leads_to_shortcuts(self):
        out = run("""
renderStatus(status({ running: true, waiting_for: 'hotkeys', waiting_detail: 'Another app already uses Ctrl+`.' }));
var out = hero(); await startOdicto(); out.shown = SHOWN; out.fetched = FETCHED;""")
        self.assertEqual(out, {"title": "A shortcut does not work", "main": "Open Shortcuts", "restart": True,
                               "sub": "Another app already uses Ctrl+`. Odicto keeps trying.",
                               "shown": ["controls"], "fetched": []})

    def test_a_microphone_wait_leads_to_speech(self):
        out = run("renderStatus(status({ running: true, waiting_for: 'mic' })); var out = hero();")
        self.assertEqual((out["title"], out["main"]), ("Waiting for a microphone", "Open Speech"))

    def test_while_odicto_runs_there_is_no_main_button_only_restart(self):
        out = run("""
var out = [];
[{ running: true, ready: true }, { running: true }, { running: true, waiting_for: 'speech-download' }]
  .forEach(function (more) { renderStatus(status(more)); out.push([hero().title, hero().main, hero().restart]); });""")
        self.assertEqual(out, [["Odicto is ready", None, True], ["Odicto is starting", None, True],
                               ["Downloading the speech model", None, True]])

    def test_the_same_state_again_writes_nothing(self):
        out = run("""
var out = [];
[status(), status({ running: true, ready: true, microphone: 'USB' }),
 status({ running: true, waiting_for: 'hotkeys', waiting_detail: 'Another app already uses F7.' }),
 status({ running: true, ready: true, notices: [{ code: 'ai', message: 'AI is off.', view: 'ai' }] })]
  .forEach(function (s) { renderStatus(s); var before = WRITES; renderStatus(s); out.push(WRITES - before); });""")
        self.assertEqual(out, [0, 0, 0, 0])


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestHomeNotices(unittest.TestCase):
    def test_each_notice_has_its_sentence_and_the_button_of_its_page(self):
        out = run("""
renderStatus(status({ running: true, ready: true, notices: [
  { code: 'gpu', message: 'The graphics card is not used.', view: 'speech' },
  { code: 'ai', message: 'AI is off.', view: 'ai' },
  { code: 'other', message: 'Just so you know.', view: '' }] }));
var box = el('home_notices');
var found = buttons(box); found.forEach(function (b) { b.listeners.click(); });
var out = { hidden: box.hidden, rows: box.children.map(function (row) { return row.textContent; }),
            buttons: found.map(function (b) { return [b.textContent, b.type]; }), shown: SHOWN };""")
        self.assertEqual(out, {
            "hidden": False,
            "rows": ["The graphics card is not used.Open Speech", "AI is off.Open AI", "Just so you know."],
            "buttons": [["Open Speech", "button"], ["Open AI", "button"]],
            "shown": ["speech", "ai"]})

    def test_the_rows_stay_the_same_nodes_until_the_notices_change(self):
        out = run("""
var one = status({ running: true, ready: true, notices: [{ code: 'ai', message: 'AI is off.', view: 'ai' }] });
renderStatus(one); var row = el('home_notices').children[0];
renderStatus(JSON.parse(JSON.stringify(one))); var same = el('home_notices').children[0] === row;
renderStatus(status({ running: true, ready: true }));
var out = { same: same, left: el('home_notices').children.length, hidden: el('home_notices').hidden };""")
        self.assertEqual(out, {"same": True, "left": 0, "hidden": True})


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestHomeLeaf(unittest.TestCase):
    """Bug 60: the leaf on Home shows Odicto's state, not always Listening."""

    def test_the_leaf_and_its_spoken_text_say_the_state(self):
        out = run("""
LEAF.hero = { inst: { state: 'check', stateAt: 0 } };
var out = [status(), status({ running: true }), status({ running: true, waiting_for: 'mic' }),
  status({ running: true, ready: true, state: 'IDLE' }), status({ running: true, ready: true, state: 'RECORDING' }),
  status({ running: true, ready: true, state: 'PROCESSING' })].map(function (s) {
    renderStatus(s);
    return [LEAF_WORDS[LEAF.hero.inst.state], el('hero_leaf').getAttribute('aria-label')];
  });""")
        self.assertEqual(out, [
            ["Off", "The Odicto leaf: off"], ["Starting", "The Odicto leaf: starting"],
            ["Waiting", "The Odicto leaf: waiting"], ["Ready", "The Odicto leaf: ready"],
            ["Listening", "The Odicto leaf: listening"], ["Transcribing", "The Odicto leaf: transcribing"]])

    def test_the_same_state_again_does_not_restart_the_leaf(self):
        out = run("""
LEAF.hero = { inst: { state: 'check', stateAt: 0 } };
var s = status({ running: true, ready: true, state: 'RECORDING' });
renderStatus(s); var at = LEAF.hero.inst.stateAt, syncs = SYNCS;
NOW += 4000; renderStatus(s);
var out = { moved: LEAF.hero.inst.stateAt - at, syncs: SYNCS - syncs };""")
        self.assertEqual(out, {"moved": 0, "syncs": 0})

    def test_the_hero_moves_only_while_odicto_works_and_motion_is_allowed(self):
        from tests.test_setup_structure import SCRIPT
        import re
        source = functions("heroShouldRun", "leafPreviewSync") + re.search(
            r"^var HERO_LEAF_MOVES = .*?;$", SCRIPT, re.M).group(0) + r"""
var STILL = false, FRAMES = 0, PAINTS = 0, CURRENT_VIEW = 'overview', document = { hidden: false };
var LEAF = { ready: true, still: false, raf: 0, hero: {} }, HERO_LEAF = '';
function leafIsStill() { return STILL; }
function leafHeroStill() { PAINTS += 1; }
function leafPaintStill() {}
function leafFrame() {}
function requestAnimationFrame() { FRAMES += 1; return 1; }
function cancelAnimationFrame() {}
var performance = { now: function () { return 0; } };
var out = [['off', false], ['ready', false], ['listen', false], ['work', false], ['starting', false], ['listen', true]]
  .map(function (c) {
    HERO_LEAF = c[0]; STILL = c[1]; LEAF.raf = 0; FRAMES = 0; PAINTS = 0; leafPreviewSync();
    return [c[0], c[1], FRAMES, PAINTS];
  });
console.log(JSON.stringify(out));"""
        self.assertEqual(run_node(source), [
            ["off", False, 0, 1], ["ready", False, 0, 1], ["listen", False, 1, 0], ["work", False, 1, 0],
            ["starting", False, 1, 0], ["listen", True, 0, 1]])


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestHomeRestart(unittest.TestCase):
    def test_one_restart_at_a_time_and_home_says_it_is_restarting(self):
        out = run("""
renderStatus(status({ running: true, ready: true }));
var first = restartOdicto(); restartOdicto();
renderStatus(status());   // the owner is gone for a moment
var during = hero(); during.button = [el('restart_button').textContent, el('restart_button').getAttribute('aria-disabled'), el('restart_button').disabled];
ANSWER({ ok: true, message: 'Odicto restarted.' }); await first;
var out = { fetched: FETCHED, during: during, toasts: TOASTS,
            after: [el('restart_button').textContent, el('restart_button').getAttribute('aria-disabled')] };""")
        self.assertEqual(out, {
            "fetched": [["/restart", "POST"]],
            "during": {"title": "Odicto is restarting", "sub": "This takes a moment.", "main": None,
                       "restart": True, "button": ["Restarting…", "true", False]},
            "toasts": [["ok", "Odicto restarted."]],
            "after": ["Restart", None]})

    def test_a_restart_that_fails_is_an_error_that_stays(self):
        out = run("""
renderStatus(status({ running: true, ready: true }));
var first = restartOdicto(); ANSWER({ ok: false, message: 'Odicto did not restart. Try again.' }); await first;
var out = TOASTS;""")
        self.assertEqual(out, [["err", "Odicto did not restart. Try again."]])


TOAST_FAKE = r"""
var TIMERS = [], CLOCK = 0;
function setTimeout(fn, ms) { TIMERS.push({ at: CLOCK + ms, fn: fn, on: true }); return TIMERS.length; }
function clearTimeout(id) { if (id && TIMERS[id - 1]) TIMERS[id - 1].on = false; }
function wait(ms) {
  var end = CLOCK + ms;
  for (;;) {
    var due = TIMERS.filter(function (t) { return t.on && t.at <= end; }).sort(function (a, b) { return a.at - b.at; })[0];
    if (!due) break;
    due.on = false; CLOCK = due.at; due.fn();
  }
  CLOCK = end;
}
function Node_(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.className = ''; this._text = ''; this.listeners = {}; this.parentNode = null; }
Node_.prototype.appendChild = function (c) { if (c.parentNode) c.parentNode.removeChild(c); c.parentNode = this; this.children.push(c); return c; };
Node_.prototype.removeChild = function (c) { this.children.splice(this.children.indexOf(c), 1); c.parentNode = null; return c; };
Node_.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
Node_.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
Node_.prototype.addEventListener = function (type, fn) { this.listeners[type] = fn; };
Node_.prototype.contains = function (n) { return n === this || this.children.some(function (c) { return c.contains(n); }); };
Node_.prototype.focus = function () { document.activeElement = this; };
Object.defineProperty(Node_.prototype, 'classList', { get: function () {
  var node = this;
  function all() { return node.className.split(' ').filter(Boolean); }
  return { contains: function (c) { return all().indexOf(c) >= 0; }, add: function (c) { if (all().indexOf(c) < 0) node.className = all().concat(c).join(' '); } };
} });
Object.defineProperty(Node_.prototype, 'textContent', {
  get: function () { return this._text + this.children.map(function (c) { return c.textContent; }).join(''); },
  set: function (v) { this._text = String(v); this.children = []; }
});
var document = { createElement: function (t) { return new Node_(t); }, activeElement: null };
var region = new Node_('div');
function el(id) { return id === 'toast_region' ? region : null; }
var CURRENT_VIEW = 'overview';
function focusViewHeading(name) { document.activeElement = 'heading of ' + name; }
function shown() { return region.children.map(function (n) { return n.children[0].textContent; }); }
"""


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestMessages(unittest.TestCase):
    """Bug 63: an error stays until it is closed."""

    def run_toasts(self, steps: str):
        return run_node(TOAST_FAKE + functions("mk", "dismissLater", "closeToast", "settleToast", "toast",
                                               "closeNewestError") + steps + "\nconsole.log(JSON.stringify(out));")

    def test_an_error_stays_and_ok_leaves_after_seven_seconds(self):
        out = self.run_toasts("""
toast('err', 'Could not save.'); toast('ok', 'Saved.');
wait(6999); var early = shown(); wait(300); var late = shown(); wait(3600000);
var out = [early, late, shown()];""")
        self.assertEqual(out, [["Could not save.", "Saved."], ["Could not save."], ["Could not save."]])

    def test_an_error_is_an_alert_with_a_named_close_button(self):
        out = self.run_toasts("""
toast('err', 'Could not save.');
var node = region.children[0], close = node.children[1];
var out = { role: node.getAttribute('role'), tag: close.tag, type: close.type, name: close.getAttribute('aria-label') };
close.focus(); close.listeners.click(); wait(200); out.left = shown(); out.focus = document.activeElement;""")
        self.assertEqual(out, {"role": "alert", "tag": "button", "type": "button", "name": "Close message",
                               "left": [], "focus": "heading of overview"})

    def test_the_same_error_twice_gives_one_toast(self):
        out = self.run_toasts("""
toast('err', 'Could not save.'); toast('err', 'Another thing.'); toast('err', 'Could not save.');
var out = shown();""")
        self.assertEqual(out, ["Another thing.", "Could not save."])

    def test_escape_closes_the_newest_error_first(self):
        out = self.run_toasts("""
toast('err', 'First.'); toast('err', 'Second.'); toast('ok', 'Saved.');
closeNewestError(); wait(200); var one = shown(); closeNewestError(); wait(200);
var out = [one, shown()];""")
        self.assertEqual(out, [["First.", "Saved."], ["Saved."]])

    def test_ok_waits_while_the_pointer_or_the_focus_is_on_it(self):
        out = self.run_toasts("""
toast('ok', 'Saved.'); var node = region.children[0];
node.listeners.mouseenter(); wait(60000); var held = shown().length;
node.listeners.focusin(); node.listeners.mouseleave(); wait(60000); var focused = shown().length;
node.listeners.focusout(); wait(7300);
var out = [held, focused, shown().length, node.tabIndex];""")
        self.assertEqual(out, [1, 1, 0, 0])


if __name__ == "__main__":
    unittest.main()

"""The Setup page's own colour scheme (System, Light, Dark): the first paint, the remembering route, and the promise that
the main Save neither carries nor changes it."""

from __future__ import annotations

import http.client
import os
import re
import shutil
import tempfile
import threading
import unittest
import urllib.parse
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import config
import setup_web
from tests.test_setup_page_truth import functions, run_node

TEMPLATE = (Path(__file__).resolve().parent.parent / "assets" / "setup_template.html").read_text(encoding="utf-8")


class _Server:
    """The real handler on a loopback port with a scratch .env; Odicto is never restarted."""

    def __init__(self, env_text: str = ""):
        self.tmp = tempfile.TemporaryDirectory()
        self.env_path = os.path.join(self.tmp.name, ".env")
        if env_text:
            Path(self.env_path).write_text(env_text, encoding="utf-8")
        self.patches = [mock.patch.object(setup_web, "ENV_PATH", self.env_path)]
        self.restart = mock.patch.object(setup_web, "restart_odicto", return_value="restarted")
        self.patches.append(self.restart)

    def __enter__(self):
        for p in self.patches:
            self.mock_restart = p.start()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), setup_web._Handler)
        self.server.odicto_token = "tok"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def post(self, path: str, fields: dict, token: bool = True):
        port = self.server.server_address[1]
        headers = {"Host": "127.0.0.1:%d" % port, "Content-Type": "application/x-www-form-urlencoded"}
        if token:
            headers["X-Odicto-Token"] = "tok"
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("POST", path, urllib.parse.urlencode(fields).encode(), headers)
        reply = conn.getresponse()
        body = reply.read().decode("utf-8")
        conn.close()
        return reply.status, body

    def env(self) -> str:
        return Path(self.env_path).read_text(encoding="utf-8") if os.path.exists(self.env_path) else ""


def _page_with(env_text: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, ".env")
        Path(path).write_text(env_text, encoding="utf-8")
        with mock.patch.object(setup_web, "ENV_PATH", path):
            return setup_web._page()


class TestTheFirstPaintHasTheRightScheme(unittest.TestCase):
    def test_a_saved_choice_is_seeded_on_html_and_in_the_meta(self):
        for scheme, meta in (("light", "light"), ("dark", "dark"), ("system", "light dark")):
            page = _page_with("SETUP_SCHEME=%s\n" % scheme)
            self.assertIn('<html lang="en" data-scheme="%s">' % scheme, page, scheme)
            self.assertIn('<meta name="color-scheme" content="%s">' % meta, page, scheme)

    def test_nothing_saved_or_something_unknown_means_system(self):
        for env in ("", "SETUP_SCHEME=\n", "SETUP_SCHEME=sepia\n"):
            page = _page_with(env)
            self.assertIn('<html lang="en" data-scheme="system">', page, env)
            self.assertIn('<meta name="color-scheme" content="light dark">', page, env)

    def test_the_mode_control_starts_on_the_saved_choice(self):
        page = _page_with("SETUP_SCHEME=light\n")
        seg = re.search(r'id="scheme_seg"[^>]*style="([^"]*)"', page).group(1)
        self.assertIn("--i:1", seg.replace(" ", ""))
        for choice, pressed in (("system", "false"), ("light", "true"), ("dark", "false")):
            self.assertRegex(page, r'data-scheme-choice="%s" aria-pressed="%s"' % (choice, pressed))

    def test_no_placeholder_is_left_in_the_page(self):
        self.assertNotRegex(_page_with(""), r"__SETUP_[A-Z_]+__|__SCHEME_[A-Z_]+__")


class TestTheRememberingRoute(unittest.TestCase):
    def test_a_token_is_required(self):
        with _Server() as s:
            status, _ = s.post("/page-scheme", {"scheme": "dark"}, token=False)
            self.assertEqual(status, 403)
            self.assertNotIn("SETUP_SCHEME", s.env())

    def test_a_choice_writes_only_that_key_and_never_restarts_odicto(self):
        before = "LLM_PROVIDER=groq\nTHEME_COLOR=ocean\nGROQ_API_KEY=gsk_keep_me_1234\nHOTKEY=ctrl+grave\n"
        with _Server(before) as s:
            status, body = s.post("/page-scheme", {"scheme": "dark"})
            self.assertEqual(status, 200)
            self.assertIn('"ok": true', body)
            written = config_values(s.env())
            self.assertEqual(written["SETUP_SCHEME"], "dark")
            for key, value in (("LLM_PROVIDER", "groq"), ("THEME_COLOR", "ocean"), ("GROQ_API_KEY", "gsk_keep_me_1234"),
                               ("HOTKEY", "ctrl+grave")):
                self.assertEqual(written[key], value, key)
            s.mock_restart.assert_not_called()

    def test_every_other_line_stays_byte_for_byte_and_a_missing_file_holds_one_line(self):
        before = ("# my notes\r\nexport LLM_PROVIDER = groq\r\nGROQ_API_KEY='gsk with space'\r\n\r\n"
                  "SETUP_SCHEME=system\r\nUNKNOWN_KEY=1\r\n# SETUP_SCHEME=light\r\nSYSTEM_PROMPT=\"a\\nb\"")
        with _Server() as s:
            Path(s.env_path).write_bytes(before.encode("utf-8"))
            s.post("/page-scheme", {"scheme": "light"})
            got = Path(s.env_path).read_bytes().decode("utf-8")
        self.assertEqual(got, before.replace("SETUP_SCHEME=system", "SETUP_SCHEME=light"))
        with _Server() as s:
            s.post("/page-scheme", {"scheme": "dark"})
            self.assertEqual(s.env(), "SETUP_SCHEME=dark\n")
            if os.name != "nt":
                self.assertEqual(os.stat(s.env_path).st_mode & 0o777, 0o600)
        with _Server("A=1") as s:  # no trailing newline: the new line starts on its own line
            s.post("/page-scheme", {"scheme": "dark"})
            self.assertEqual(s.env(), "A=1\nSETUP_SCHEME=dark\n")

    def test_an_unknown_choice_is_refused_and_nothing_is_written(self):
        with _Server("SETUP_SCHEME=light\n") as s:
            for bad in ("sepia", "", "DARK; rm", "dark\nHOTKEY=x"):
                status, body = s.post("/page-scheme", {"scheme": bad})
                self.assertEqual(status, 200)
                self.assertIn('"ok": false', body, bad)
            self.assertEqual(config_values(s.env()), {"SETUP_SCHEME": "light"})
            s.mock_restart.assert_not_called()

    def test_the_choice_is_read_back_by_the_next_page(self):
        with _Server() as s:
            s.post("/page-scheme", {"scheme": "light"})
            page = setup_web._page()
        self.assertIn('<html lang="en" data-scheme="light">', page)


class TestEnvWritersNeverRace(unittest.TestCase):
    def test_a_mode_click_during_a_save_neither_fails_nor_loses_the_choice(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(setup_web, "ENV_PATH", os.path.join(tmp, ".env")):
            errors = []

            def hammer(write):
                try:
                    for _ in range(150):
                        write()
                except Exception as e:  # noqa: BLE001 - any failure is the finding
                    errors.append(e)

            threads = [
                threading.Thread(target=hammer, args=(lambda: setup_web.set_env_key("SETUP_SCHEME", "light"),)),
                threading.Thread(target=hammer, args=(lambda: setup_web.merge_env({"HOTKEY": "ctrl+grave"}),)),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=60)
            self.assertEqual(errors, [])
            self.assertEqual(setup_web.read_env_raw().get("SETUP_SCHEME"), "light")


class TestSaveNeitherCarriesNorClobbersTheScheme(unittest.TestCase):
    def _save(self, s, fields):
        return s.post("/save", fields)

    def test_a_save_leaves_the_stored_scheme_alone(self):
        with _Server("SETUP_SCHEME=light\n") as s:
            status, _ = self._save(s, {"HUD_SIZE": "1.3x"})
            self.assertEqual(status, 200)
            written = config_values(s.env())
            self.assertEqual(written["SETUP_SCHEME"], "light")
            self.assertEqual(written["HUD_SIZE"], "1.3x")

    def test_a_save_that_names_the_scheme_still_cannot_change_it(self):
        with _Server("SETUP_SCHEME=light\n") as s:
            self._save(s, {"SETUP_SCHEME": "dark", "HUD_SIZE": "1.5x"})
            self.assertEqual(config_values(s.env())["SETUP_SCHEME"], "light")

    def test_a_save_with_no_stored_scheme_leaves_the_shipped_default(self):
        with _Server("") as s:
            self._save(s, {"HUD_SIZE": "1.3x", "SETUP_SCHEME": "dark"})
            self.assertEqual(config_values(s.env()).get("SETUP_SCHEME", "system"), "system")

    def test_the_form_has_no_scheme_field(self):
        form = TEMPLATE[TEMPLATE.index('<form'):TEMPLATE.index('</form>')]
        self.assertNotIn('name="SETUP_SCHEME"', form)
        self.assertNotRegex(form, r'<input[^>]*SETUP_SCHEME')


def config_values(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            if value.strip():
                out[key.strip()] = value.strip()
    return out


class TestTheKeyIsAConfigKey(unittest.TestCase):
    def test_default_and_allowed_values(self):
        self.assertEqual(config.ENV_DEFAULTS["SETUP_SCHEME"], "system")
        self.assertEqual(config.SETUP_SCHEMES, ("system", "light", "dark"))
        self.assertIn("SETUP_SCHEME", config.KNOWN_ENV_KEYS)
        self.assertIn("SETUP_SCHEME", setup_web.EDITABLE_KEYS)

    def test_the_example_documents_it_with_the_default(self):
        example = (Path(__file__).resolve().parent.parent / ".env.example").read_text(encoding="utf-8")
        self.assertRegex(example, r"(?m)^SETUP_SCHEME=system$")

    def test_a_bad_value_in_the_environment_uses_the_default(self):
        with mock.patch.dict(os.environ, {"SETUP_SCHEME": "sepia"}), mock.patch.object(config, "_warn_config"):
            self.assertEqual(config._env_choice("SETUP_SCHEME", config.SETUP_SCHEMES), "system")
        with mock.patch.dict(os.environ, {"SETUP_SCHEME": " Dark "}):
            self.assertEqual(config._env_choice("SETUP_SCHEME", config.SETUP_SCHEMES), "dark")

    def test_merge_env_ignores_an_unknown_scheme_and_keeps_the_stored_one(self):
        with _Server("SETUP_SCHEME=dark\n") as s:
            setup_web.merge_env({"SETUP_SCHEME": "sepia"})
            self.assertEqual(config_values(s.env())["SETUP_SCHEME"], "dark")
            setup_web.merge_env({"SETUP_SCHEME": " LIGHT "})
            self.assertEqual(config_values(s.env())["SETUP_SCHEME"], "light")


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestThePageSwitchesAtOnceWithoutTheSaveBar(unittest.TestCase):
    HARNESS = """
var attrs = {}, metaContent = 'light dark';
var document = {
  documentElement: { setAttribute: function (k, v) { attrs[k] = v; } },
  querySelector: function (sel) { return sel === 'meta[name="color-scheme"]' ? { setAttribute: function (k, v) { metaContent = v; } } : null; },
  querySelectorAll: function () { return buttons; }
};
function mkBtn(choice) { var b = { pressed: '', getAttribute: function (a) { return a === 'data-scheme-choice' ? choice : this.pressed; }, setAttribute: function (a, v) { if (a === 'aria-pressed') this.pressed = v; } }; return b; }
var buttons = [mkBtn('system'), mkBtn('light'), mkBtn('dark')];
var seg = { style: { vars: {}, setProperty: function (k, v) { this.vars[k] = v; } } };
function el(id) { return id === 'scheme_seg' ? seg : null; }
var calls = [], toasts = [], dirtyCalls = 0;
function markDirty() { dirtyCalls += 1; }
function toast(kind, text) { toasts.push(kind + ':' + text); }
var fetchReply = { ok: true };
function fetch(url, opts) { calls.push([url, opts.method, String(opts.body)]); return Promise.resolve({ json: function () { return Promise.resolve(fetchReply); } }); }
function URLSearchParams(o) { this.o = o; this.toString = function () { return 'scheme=' + o.scheme; }; }
""" + functions("applyScheme", "rememberScheme") + "\nvar SCHEMES = ['system', 'light', 'dark']; var SCHEME_SAVE = Promise.resolve();\n"

    def test_choosing_applies_the_scheme_the_meta_and_the_knob(self):
        got = run_node(self.HARNESS + """
applyScheme('light');
var a = [attrs['data-scheme'], metaContent, buttons.map(function (b) { return b.pressed; }), seg.style.vars['--i']];
applyScheme('system');
a.push(attrs['data-scheme'], metaContent);
applyScheme('nonsense');
a.push(attrs['data-scheme']);
console.log(JSON.stringify(a));""")
        self.assertEqual(got, ["light", "light", ["false", "true", "false"], "1", "system", "light dark", "system"])

    def test_remembering_posts_only_to_the_scheme_route_and_never_marks_the_form_dirty(self):
        got = run_node(self.HARNESS + """
rememberScheme('dark');
SCHEME_SAVE.then(function () { console.log(JSON.stringify([calls, dirtyCalls, toasts])); });""")
        self.assertEqual(got, [[["/page-scheme", "POST", "scheme=dark"]], 0, []])

    def test_a_failed_save_says_so_and_keeps_the_page_as_chosen(self):
        got = run_node(self.HARNESS + """
fetchReply = { ok: false, message: 'no' };
applyScheme('dark'); rememberScheme('dark');
SCHEME_SAVE.then(function () { console.log(JSON.stringify([attrs['data-scheme'], toasts, dirtyCalls])); });""")
        self.assertEqual(got[0], "dark")
        self.assertEqual(len(got[1]), 1)
        self.assertTrue(got[1][0].startswith("err:"))
        self.assertEqual(got[2], 0)

    def test_the_scheme_code_never_reaches_for_save_restart_or_the_dirty_flag(self):
        code = "\n".join(re.search(r"function %s\(.*?\n}\n" % n, TEMPLATE, re.S).group(0)
                         for n in ("applyScheme", "rememberScheme", "initScheme"))
        for banned in ("markDirty", "restart", "/save", "setupForm", "snapshotForm"):
            self.assertNotIn(banned, code, banned)

    def test_motion_moved_to_appearance_beside_mode(self):
        appearance = TEMPLATE[TEMPLATE.index('id="view-appearance"'):TEMPLATE.index('id="view-prompt"')]
        system = TEMPLATE[TEMPLATE.index('id="view-updates"'):TEMPLATE.index('<!-- ====', TEMPLATE.index('id="view-system"'))]
        self.assertIn('id="motion_seg"', appearance)
        self.assertIn('id="scheme_seg"', appearance)
        self.assertLess(appearance.index('id="scheme_seg"'), appearance.index('id="leaf_preview"'))  # "This page" comes first
        self.assertNotIn("motion_seg", system)

    def test_the_motion_control_says_when_the_system_asks_for_less_motion(self):
        self.assertIn('id="motion_note"', TEMPLATE)
        self.assertRegex(TEMPLATE, r"function syncMotionNote\(\)[^}]*prefers-reduced-motion: reduce")


if __name__ == "__main__":
    unittest.main()

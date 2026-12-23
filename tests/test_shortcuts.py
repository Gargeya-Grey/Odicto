"""Which keys Odicto takes as a shortcut: the rules Setup, Save and the start share."""

from __future__ import annotations

import http.client
import io
import json
import re
import sys
import tempfile
import threading
import unittest
import urllib.parse
from contextlib import ExitStack, redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from dotenv import dotenv_values  # noqa: E402

import config  # noqa: E402
import setup_web  # noqa: E402
import shortcuts  # noqa: E402
from config import Config, parse_hold_hotkey  # noqa: E402
from tests.test_setup_structure import PAGE, SCRIPT, functions, run_node, view, visible_text  # noqa: E402

# The shortcuts a new install has, written out here.
STANDARD = {
    "HOTKEY": "ctrl+grave", "AI_HOTKEY": "ctrl+shift+grave", "LIVE_HOTKEY": "f7",
    "POLISH_HOTKEY": "f8", "RECOVER_HOTKEY": "f9", "RESET_CONTEXT_HOTKEY": "f5",
    "CANCEL_HOTKEY": "esc", "CTRL_KEEP_CONTEXT_KEYS": "f6",
}
SYSTEMS = ("win32", "darwin", "linux")


def reasons(system="win32", changed="", **values):
    """{field: reason} for the standard shortcuts with these values put over them."""
    found = shortcuts.refusals({**STANDARD, **values}, system, changed)
    return {refusal.field: refusal.reason for refusal in found}


class TestWhatWorksTodayKeepsWorking(unittest.TestCase):
    def test_the_standard_shortcuts(self):
        for system in SYSTEMS:
            with self.subTest(system=system):
                self.assertEqual(reasons(system), {})

    def test_every_shortcut_in_the_example_file(self):
        example = Path(__file__).resolve().parents[1] / ".env.example"
        shown = {}
        for line in example.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.lstrip("# ").partition("=")
            if separator and key in STANDARD:
                shown.setdefault(key, []).append(value.strip())
        self.assertEqual(set(shown), set(STANDARD))
        for field, values in shown.items():
            for value in values:
                for system in SYSTEMS:
                    with self.subTest(field=field, value=value, system=system):
                        self.assertEqual(reasons(system, **{field: value}), {})

    def test_a_chord_of_modifiers_only(self):
        for system in SYSTEMS:
            for dictate, ask in (("ctrl+win", "ctrl+shift+win"), ("ctrl+cmd", "ctrl+alt+cmd"),
                                 ("ctrl+windows", "shift+ctrl+windows")):
                with self.subTest(system=system, dictate=dictate):
                    self.assertEqual(reasons(system, HOTKEY=dictate, AI_HOTKEY=ask), {})

    def test_a_function_key_alone(self):
        for system in SYSTEMS:
            with self.subTest(system=system):
                self.assertEqual(reasons(system, LIVE_HOTKEY="f8", POLISH_HOTKEY="f9",
                                         RECOVER_HOTKEY="f7"), {})

    def test_command_chords_on_a_mac(self):
        self.assertEqual(reasons("darwin", HOTKEY="cmd+grave", AI_HOTKEY="cmd+shift+grave",
                                 LIVE_HOTKEY="cmd+k", POLISH_HOTKEY="cmd+shift+v",
                                 RECOVER_HOTKEY="cmd+alt+c"), {})

    def test_keys_that_need_a_modifier_take_one(self):
        for value in ("ctrl+b", "alt+space", "cmd+e", "ctrl+shift+c", "alt+enter", "ctrl+page_up",
                      "ctrl+-", "ctrl+,", "ctrl+[", "ctrl+plus", "alt+q", "ctrl+alt+v"):
            for system in SYSTEMS:
                with self.subTest(value=value, system=system):
                    self.assertEqual(reasons(system, LIVE_HOTKEY=value), {})

    def test_lock_keys_and_the_menu_key_stand_alone_where_the_computer_has_them(self):
        for value in ("scroll lock", "scrolllock", "pause", "printscreen", "contextmenu", "numlock"):
            for system in ("win32", "linux"):
                with self.subTest(value=value, system=system):
                    self.assertEqual(reasons(system, LIVE_HOTKEY=value), {})

    def test_a_letter_of_another_keyboard_layout(self):
        for system in SYSTEMS:
            with self.subTest(system=system):
                self.assertEqual(reasons(system, POLISH_HOTKEY="ctrl+ü"), {})

    def test_the_fixed_keys_take_any_one_key(self):
        self.assertEqual(reasons(CANCEL_HOTKEY="f10", RESET_CONTEXT_HOTKEY="pause",
                                 CTRL_KEEP_CONTEXT_KEYS="f6,right shift"), {})

    def test_a_blank_shortcut_is_off(self):
        self.assertEqual(reasons(LIVE_HOTKEY="", POLISH_HOTKEY="", RECOVER_HOTKEY="",
                                 CANCEL_HOTKEY="", AI_HOTKEY=""), {})


class TestKeysThatWouldStopTyping(unittest.TestCase):
    def test_a_bare_key_that_types_edits_or_moves(self):  # bug 32
        self.assertEqual(reasons(POLISH_HOTKEY="g"),
                         {"POLISH_HOTKEY": "Polish cannot use G, because G would then stop typing."})
        self.assertEqual(reasons(LIVE_HOTKEY="space"),
                         {"LIVE_HOTKEY": "Live cannot use Space, because Space would then stop typing."})
        self.assertEqual(reasons(LIVE_HOTKEY="enter"),
                         {"LIVE_HOTKEY": "Live cannot use Enter, because Enter would then stop working."})
        self.assertEqual(reasons(RECOVER_HOTKEY="backspace"), {
            "RECOVER_HOTKEY": "Bring back speech cannot use Backspace, because Backspace would then stop working."})
        for value in ("7", ",", "tab", "delete", "insert", "up", "home", "page_down", "esc", "ü"):
            with self.subTest(value=value):
                self.assertIn("POLISH_HOTKEY", reasons(POLISH_HOTKEY=value, CANCEL_HOTKEY=""))

    def test_shift_is_not_enough(self):  # bug 35
        self.assertEqual(reasons(HOTKEY="shift+a", AI_HOTKEY="ctrl+shift+a"),
                         {"HOTKEY": "Dictate cannot use Shift+A, because Shift+A would then stop typing."})
        self.assertIn("HOTKEY", reasons(HOTKEY="shift+space", AI_HOTKEY="ctrl+shift+space"))

    def test_copy_paste_and_the_rest_stay_with_the_apps(self):  # bug 35
        self.assertEqual(reasons(HOTKEY="ctrl+c", AI_HOTKEY="ctrl+shift+c"),
                         {"HOTKEY": "Dictate cannot use Ctrl+C, because every app uses Ctrl+C to copy."})
        self.assertEqual(reasons("darwin", HOTKEY="cmd+v", AI_HOTKEY="cmd+shift+v"),
                         {"HOTKEY": "Dictate cannot use Cmd+V, because every app uses Cmd+V to paste."})
        for value in ("ctrl+a", "ctrl+s", "ctrl+x", "ctrl+z", "right ctrl+v", "cmd+c"):
            with self.subTest(value=value):
                self.assertIn("LIVE_HOTKEY", reasons(LIVE_HOTKEY=value))

    def test_one_modifier_alone(self):
        self.assertEqual(reasons(LIVE_HOTKEY="ctrl"),
                         {"LIVE_HOTKEY": "Live cannot use Ctrl alone, because it needs one more key."})
        self.assertIn("LIVE_HOTKEY", reasons(LIVE_HOTKEY="right shift"))
        self.assertIn("LIVE_HOTKEY", reasons(LIVE_HOTKEY="ctrl+"))

    def test_dictate_and_ask_ai_never_stand_alone(self):
        self.assertEqual(reasons(HOTKEY="f8", AI_HOTKEY="shift+f8", POLISH_HOTKEY=""), {
            "HOTKEY": "Dictate cannot use F8 alone, because it needs Ctrl, Alt, Shift or Win."})


class TestKeysThisComputerCannotUse(unittest.TestCase):
    def test_a_key_no_backend_can_bind(self):  # bugs 37, 38
        self.assertEqual(reasons(LIVE_HOTKEY="altgraph"), {
            "LIVE_HOTKEY": "Live cannot use AltGr, because this computer cannot use that key as a shortcut."})
        for value in ("audiovolumeup", "dead", "mediaplaypause", "ctrl+unidentified", "not-a-key"):
            for system in SYSTEMS:
                with self.subTest(value=value, system=system):
                    self.assertIn("LIVE_HOTKEY", reasons(system, LIVE_HOTKEY=value))

    def test_a_key_a_mac_does_not_have(self):
        for value in ("ctrl+insert", "scroll lock", "menu", "f21", "pause"):
            with self.subTest(value=value):
                self.assertIn("LIVE_HOTKEY", reasons("darwin", LIVE_HOTKEY=value))
                self.assertNotIn("LIVE_HOTKEY", reasons("win32", LIVE_HOTKEY=value))

    def test_two_keys_that_are_not_modifiers(self):
        self.assertEqual(reasons(LIVE_HOTKEY="f6+q"), {
            "LIVE_HOTKEY": "Live cannot use F6+Q, because a shortcut can have only one key "
                           "besides Ctrl, Alt, Shift and Win."})

    def test_both_sides_of_one_modifier(self):
        self.assertIn("LIVE_HOTKEY", reasons(LIVE_HOTKEY="left ctrl+right ctrl+q"))


class TestThePlusKey(unittest.TestCase):
    def test_the_plus_key_is_a_key(self):  # bug 41
        self.assertEqual(parse_hold_hotkey("ctrl++"), (("ctrl",), "plus"))
        self.assertEqual(parse_hold_hotkey("ctrl + +"), (("ctrl",), "plus"))
        self.assertEqual(parse_hold_hotkey("+"), ((), "plus"))
        self.assertEqual(reasons(LIVE_HOTKEY="ctrl++"), {})
        self.assertEqual(shortcuts.usable({**STANDARD, "LIVE_HOTKEY": "ctrl++"}, "win32")[0]["LIVE_HOTKEY"],
                         "ctrl+plus")


class TestOneKeyOneShortcut(unittest.TestCase):
    def test_two_shortcuts_on_one_key(self):  # bug 42
        self.assertEqual(reasons(changed="LIVE_HOTKEY", LIVE_HOTKEY="f6"), {
            "LIVE_HOTKEY": "Live cannot use F6, because Keep AI memory already uses that key."})
        self.assertEqual(reasons(changed="POLISH_HOTKEY", POLISH_HOTKEY="ctrl+esc"), {
            "POLISH_HOTKEY": "Polish cannot use Ctrl+Esc, because Cancel already uses that key."})
        self.assertEqual(reasons(changed="LIVE_HOTKEY", LIVE_HOTKEY="alt+`"), {
            "LIVE_HOTKEY": "Live cannot use Alt+`, because Dictate already uses that key."})

    def test_the_later_shortcut_is_named_unless_one_was_just_changed(self):
        self.assertEqual(list(reasons(LIVE_HOTKEY="f8")), ["POLISH_HOTKEY"])
        self.assertEqual(list(reasons(changed="LIVE_HOTKEY", LIVE_HOTKEY="f8")), ["LIVE_HOTKEY"])
        self.assertEqual(list(reasons(LIVE_HOTKEY="f5")), ["RESET_CONTEXT_HOTKEY"])

    def test_a_shortcut_that_keeps_its_key(self):
        found = shortcuts.refusals({**STANDARD, "LIVE_HOTKEY": "f5"}, "win32", keep=("RESET_CONTEXT_HOTKEY",))
        self.assertEqual([refusal.field for refusal in found], ["LIVE_HOTKEY"])

    def test_dictate_and_ask_ai_end_with_one_key(self):
        self.assertEqual(reasons(changed="AI_HOTKEY", AI_HOTKEY="ctrl+shift+f2"), {
            "AI_HOTKEY": "Ask AI cannot use Ctrl+Shift+F2, because it must end with the same key as Dictate."})
        self.assertEqual(reasons(changed="HOTKEY", HOTKEY="ctrl+f2"), {
            "HOTKEY": "Dictate cannot use Ctrl+F2, because it must end with the same key as Ask AI."})
        self.assertEqual(reasons(AI_HOTKEY="ctrl+`"), {
            "AI_HOTKEY": "Ask AI cannot use Ctrl+`, because Dictate already uses it."})
        # A key that is written twice is still one key.
        self.assertEqual(reasons(HOTKEY="ctrl+alt", AI_HOTKEY="ctrl+alt+alt"), {
            "AI_HOTKEY": "Ask AI cannot use Ctrl+Alt+Alt, because Dictate already uses it."})
        # Two keys on the keyboard, and Odicto listens to one.
        self.assertEqual(reasons(HOTKEY="ctrl+left win", AI_HOTKEY="ctrl+shift+right win"), {
            "AI_HOTKEY": "Ask AI cannot use Ctrl+Shift+Right Win, because it must end with the same key as Dictate."})

    def test_plus_is_on_the_equal_key(self):
        chosen = {"HOTKEY": "ctrl+=", "AI_HOTKEY": "ctrl+shift+=", "LIVE_HOTKEY": "ctrl++"}
        for system in ("win32", "linux"):
            with self.subTest(system):
                self.assertEqual(reasons(system, **chosen), {
                    "LIVE_HOTKEY": "Live cannot use Ctrl++, because Dictate already uses that key."})
        self.assertEqual(reasons("darwin", **chosen), {})  # a Mac finds the plus of the number pad

    def test_a_fixed_key_is_one_key(self):  # bug 44
        self.assertEqual(reasons(CANCEL_HOTKEY="ctrl+f5"),
                         {"CANCEL_HOTKEY": "Cancel can use only one key, not Ctrl+F5."})
        self.assertIn("RESET_CONTEXT_HOTKEY", reasons(RESET_CONTEXT_HOTKEY="ctrl+f10"))
        self.assertIn("CTRL_KEEP_CONTEXT_KEYS", reasons(CTRL_KEEP_CONTEXT_KEYS="f6,ctrl+f10"))

    def test_the_old_ai_modifier_keeps_its_key_when_ask_ai_has_no_shortcut(self):
        found = shortcuts.refusals({**STANDARD, "AI_HOTKEY": "", "AI_MODIFIER": "f9"}, "win32")
        self.assertEqual([refusal.field for refusal in found], ["RECOVER_HOTKEY"])

    def test_an_old_ai_modifier_that_cannot_tell_ask_ai_from_dictate_is_off(self):
        for dictate, modifier, reason in (
                ("ctrl+grave", "ctrl", "Ctrl, because Dictate already uses that key."),
                ("left ctrl+grave", "control", "Ctrl, because Dictate already uses that key."),
                # Almost everyone presses the left one, so every dictation would be an Ask AI.
                ("ctrl+grave", "left ctrl", "Left Ctrl, because Dictate already uses that key."),
                ("ctrl+win", "left win", "Left Win, because Dictate already uses that key."),
                ("ctrl+win", "win", "Win, because Dictate already uses that key."),
                ("ctrl+grave", "grave", "`, because Dictate already uses that key."),
                # A refused Dictate uses Ctrl+` instead.
                ("g", "ctrl", "Ctrl, because Dictate already uses that key."),
                ("ctrl+grave", "nokey", "Nokey, because this computer cannot use that key as a shortcut.")):
            with self.subTest(dictate=dictate, modifier=modifier):
                result, refused = shortcuts.usable(
                    {**STANDARD, "HOTKEY": dictate, "AI_HOTKEY": "", "AI_MODIFIER": modifier}, "win32")
                self.assertEqual(result["AI_MODIFIER"], "")
                self.assertEqual([refusal.reason for refusal in refused if refusal.field == "AI_MODIFIER"],
                                 [f"Ask AI cannot use {reason}"])

    def test_an_old_ai_modifier_that_works_stays(self):
        for dictate, modifier in (("ctrl+grave", "shift"), ("ctrl+grave", "right ctrl"), ("ctrl+grave", "f10"),
                                  ("right ctrl+grave", "left ctrl")):
            with self.subTest(dictate=dictate, modifier=modifier):
                result, refused = shortcuts.usable(
                    {**STANDARD, "HOTKEY": dictate, "AI_HOTKEY": "", "AI_MODIFIER": modifier}, "win32")
                self.assertEqual((result["AI_MODIFIER"], refused), (modifier, []))

    def test_an_old_ai_modifier_does_nothing_beside_a_shortcut_of_ask_ai(self):
        for ask_ai in ("ctrl+shift+grave", "ctrl+c"):  # the second one is refused, and Ctrl+Shift+` cannot replace it
            with self.subTest(ask_ai=ask_ai):
                result, refused = shortcuts.usable(
                    {**STANDARD, "HOTKEY": "ctrl+k", "AI_HOTKEY": ask_ai, "AI_MODIFIER": "ctrl"}, "win32")
                self.assertEqual(result["AI_MODIFIER"], "")
                self.assertNotIn("AI_MODIFIER", [refusal.field for refusal in refused])


class TestWhatTheStartUses(unittest.TestCase):
    def usable(self, system="win32", **values):
        result, refused = shortcuts.usable({**STANDARD, **values}, system)
        changed = {key: value for key, value in result.items() if value != STANDARD.get(key)}
        return changed, [refusal.field for refusal in refused]

    def test_good_shortcuts_stay(self):
        self.assertEqual(self.usable(), ({}, []))

    def test_a_refused_shortcut_takes_its_standard_key(self):
        self.assertEqual(self.usable(POLISH_HOTKEY="g"), ({}, ["POLISH_HOTKEY"]))
        self.assertEqual(self.usable(HOTKEY="ctrl+c", AI_HOTKEY="ctrl+shift+c"),
                         ({}, ["HOTKEY", "AI_HOTKEY"]))

    def test_it_is_off_when_the_standard_key_is_taken(self):
        self.assertEqual(self.usable(LIVE_HOTKEY="space", CTRL_KEEP_CONTEXT_KEYS="f7"),
                         ({"LIVE_HOTKEY": "", "CTRL_KEEP_CONTEXT_KEYS": "f7"}, ["LIVE_HOTKEY"]))

    def test_dictate_keeps_the_key_of_a_fixed_shortcut(self):  # bug 36
        self.assertEqual(self.usable(HOTKEY="ctrl+f5", AI_HOTKEY="ctrl+shift+f5"), (
            {"HOTKEY": "ctrl+f5", "AI_HOTKEY": "ctrl+shift+f5", "RESET_CONTEXT_HOTKEY": ""},
            ["RESET_CONTEXT_HOTKEY"]))

    def test_a_standard_shortcut_gives_way_to_a_chosen_one(self):
        self.assertEqual(self.usable(CANCEL_HOTKEY="f8"),
                         ({"CANCEL_HOTKEY": "f8", "POLISH_HOTKEY": ""}, ["POLISH_HOTKEY"]))
        self.assertEqual(self.usable(LIVE_HOTKEY="f9"),
                         ({"LIVE_HOTKEY": "f9", "RECOVER_HOTKEY": ""}, ["RECOVER_HOTKEY"]))

    def test_bring_back_speech_gives_way_to_every_other_shortcut(self):
        self.assertEqual(self.usable(RECOVER_HOTKEY="ctrl+f8"), ({}, ["RECOVER_HOTKEY"]))

    def test_a_standard_key_never_takes_a_chosen_one(self):
        self.assertEqual(self.usable(LIVE_HOTKEY="g", POLISH_HOTKEY="f7"),
                         ({"LIVE_HOTKEY": "", "POLISH_HOTKEY": "f7"}, ["LIVE_HOTKEY"]))

    def test_every_value_is_spelled_as_the_backends_bind_it(self):
        result, refused = shortcuts.usable(
            {**STANDARD, "HOTKEY": "Ctrl+`", "LIVE_HOTKEY": "scrolllock", "POLISH_HOTKEY": "ctrl+minus",
             "RECOVER_HOTKEY": "Win+PageUp", "CTRL_KEEP_CONTEXT_KEYS": "F6, Right Shift"}, "win32")
        self.assertEqual(refused, [])
        self.assertEqual(
            (result["HOTKEY"], result["LIVE_HOTKEY"], result["POLISH_HOTKEY"], result["RECOVER_HOTKEY"],
             result["CTRL_KEEP_CONTEXT_KEYS"]),
            ("ctrl+grave", "scroll_lock", "ctrl+-", "cmd+page_up", "f6,right shift"))


class SetupServer:
    """The Setup page's server on its own port, with a private .env and prompt."""

    def __init__(self, test, env=""):
        directory = tempfile.TemporaryDirectory()
        test.addCleanup(directory.cleanup)
        self.env = Path(directory.name, ".env")
        self.prompt = Path(directory.name, "prompt.txt")
        self.env.write_text(env, encoding="utf-8")
        stack = ExitStack()
        test.addCleanup(stack.close)
        stack.enter_context(patch.object(setup_web, "ENV_PATH", str(self.env)))
        stack.enter_context(patch.object(config, "_prompt_dir", return_value=directory.name))
        self.restart = stack.enter_context(patch.object(
            setup_web, "restart_odicto", return_value="Settings saved. Odicto restarted."))
        server = ThreadingHTTPServer(("127.0.0.1", 0), setup_web._Handler)
        server.odicto_token = "tok"
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        for stop in (thread.join, server.server_close, server.shutdown):
            test.addCleanup(stop)
        self.port = server.server_address[1]

    def post(self, path, fields, token="tok"):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request("POST", path, urllib.parse.urlencode(fields).encode(), {
                "Host": f"127.0.0.1:{self.port}", "X-Odicto-Token": token,
                "Content-Type": "application/x-www-form-urlencoded"})
            response = connection.getresponse()
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if response.status == 200 else body
        finally:
            connection.close()


class TestSetupAsksTheSameCheck(unittest.TestCase):
    def test_a_recorded_shortcut_is_checked_at_once(self):  # bug 32
        server = SetupServer(self)
        self.assertEqual(server.post("/shortcuts/check", {**STANDARD, "POLISH_HOTKEY": "g",
                                                          "changed": "POLISH_HOTKEY"}),
                         (200, {"refusals": {
                             "POLISH_HOTKEY": "Polish cannot use G, because G would then stop typing."}}))
        self.assertEqual(server.post("/shortcuts/check", {"LIVE_HOTKEY": "ctrl+k", "changed": "LIVE_HOTKEY"}),
                         (200, {"refusals": {}}))

    def test_the_check_needs_the_token(self):
        server = SetupServer(self)
        self.assertEqual(server.post("/shortcuts/check", {"LIVE_HOTKEY": "g"}, token="wrong")[0], 403)

    def test_a_refused_save_writes_nothing(self):  # bugs 32, 39
        server = SetupServer(self, "GROQ_API_KEY=old-test-key\n")
        server.prompt.write_text("my own prompt\n", encoding="utf-8")
        before = server.env.read_bytes(), server.prompt.read_bytes()
        status, answer = server.post("/save", {
            **STANDARD, "POLISH_HOTKEY": "g", "GROQ_API_KEY": "new-test-key",
            "SYSTEM_PROMPT": "another prompt"})
        self.assertEqual((status, answer), (200, {
            "saved": False, "kind": "err",
            "message": "Nothing was saved. See the reason under the shortcut.",
            "shortcuts": {"POLISH_HOTKEY": "Polish cannot use G, because G would then stop typing."}}))
        self.assertEqual((server.env.read_bytes(), server.prompt.read_bytes()), before)
        server.restart.assert_not_called()

    def test_a_key_that_keeps_ai_memory_is_not_free(self):  # bug 42
        server = SetupServer(self)
        answer = server.post("/save", {**STANDARD, "LIVE_HOTKEY": "f6"})[1]
        self.assertEqual(answer["shortcuts"], {
            "LIVE_HOTKEY": "Live cannot use F6, because Keep AI memory already uses that key."})

    def test_a_row_is_named_when_a_fixed_key_is_in_the_way(self):
        server = SetupServer(self)
        answer = server.post("/save", {**STANDARD, "HOTKEY": "ctrl+f5", "AI_HOTKEY": "ctrl+shift+f5"})[1]
        self.assertEqual(sorted(answer["shortcuts"]), ["AI_HOTKEY", "HOTKEY"])

    def test_save_refuses_every_kind_of_bad_shortcut(self):  # bugs 35, 38, 42
        server = SetupServer(self, "GROQ_API_KEY=old-test-key\n")
        for value in ("ctrl+c", "shift+a", "audiovolumeup", "f5"):
            with self.subTest(value=value):
                answer = server.post("/save", {**STANDARD, "LIVE_HOTKEY": value})[1]
                self.assertEqual((answer["saved"], list(answer["shortcuts"])), (False, ["LIVE_HOTKEY"]))
        self.assertEqual(server.env.read_text(encoding="utf-8"), "GROQ_API_KEY=old-test-key\n")

    def test_a_good_save_is_written_and_says_so(self):
        server = SetupServer(self)
        status, answer = server.post("/save", {**STANDARD, "LIVE_HOTKEY": "ctrl+k"})
        self.assertEqual((status, answer), (200, {
            "saved": True, "kind": "ok", "message": "Settings saved. Odicto restarted.", "shortcuts": {}}))
        self.assertIn("LIVE_HOTKEY=ctrl+k", server.env.read_text(encoding="utf-8"))
        server.restart.assert_called_once()

    def test_the_page_shows_a_chosen_shortcut_as_saved_and_an_unused_default_as_off(self):
        SetupServer(self, "POLISH_HOTKEY=g\nLIVE_HOTKEY=f9\n")
        page = setup_web._page()
        self.assertIn('id="POLISH_HOTKEY" value="g"', page)
        self.assertIn('id="RECOVER_HOTKEY" value=""', page)

    def test_a_fixed_key_that_cannot_work_is_shown_as_used_and_the_next_save_keeps_that(self):
        server = SetupServer(self, "RESET_CONTEXT_HOTKEY=ctrl+f5\nCANCEL_HOTKEY=insert+q\n"
                                   "CTRL_KEEP_CONTEXT_KEYS=f6,ctrl+f4\n")
        page = setup_web._page()
        for row, key in (("reset", "f5"), ("cancel", "esc"), ("keep", "f6")):
            self.assertIn(f'id="keycaps_row_{row}" data-chords="{key}"', page)
        self.assertTrue(server.post("/save", {"HUD_SIZE": "1.5x"})[1]["saved"])
        saved = dotenv_values(server.env)
        self.assertEqual([saved[name] for name in shortcuts.FIXED], ["f5", "esc", "f6"])

    def test_a_save_never_gives_up_a_fixed_key_that_can_still_work(self):
        for env, asked, name, kept in (
                # Live gives F4 back with this very Save.
                ("LIVE_HOTKEY=f4\nCTRL_KEEP_CONTEXT_KEYS=f4\n", {"LIVE_HOTKEY": "f7"}, "CTRL_KEEP_CONTEXT_KEYS", "f4"),
                # Its standard key is taken, so it is off only as long as Live is on F5.
                ("LIVE_HOTKEY=f5\nRESET_CONTEXT_HOTKEY=ctrl+f5\n", {"HUD_SIZE": "1.5x"}, "RESET_CONTEXT_HOTKEY", "ctrl+f5"),
                ("CANCEL_HOTKEY=\n", {"HUD_SIZE": "1.5x"}, "CANCEL_HOTKEY", "")):
            with self.subTest(env=env):
                server = SetupServer(self, env)
                self.assertTrue(server.post("/save", asked)[1]["saved"])
                self.assertEqual(dotenv_values(server.env)[name], kept)


# The page's recorder and Save, run in Node with a stand-in document.
_PAGE_STAND_IN = """
const listeners = {}, nodes = {}, posted = [], toasts = [], seen = [], store = {};
let timers = [], reloads = 0, status = 200, reply = () => Promise.resolve({ refusals: {} });
var CURRENT_VIEW = 'controls';
const nowhere = { focus() {} };
function node(value) {
  const said = {};
  return { value: value || '', textContent: '', hidden: true, innerHTML: '', getAttribute: name => name in said ? said[name] : null,
    setAttribute(name, text) { said[name] = text; }, removeAttribute(name) { delete said[name]; },
    focus() { document.activeElement = this; } };
}
function el(id) { return nodes[id] || (nodes[id] = node()); }
// A browser takes the focus out of a form that becomes inert.
nodes.setupForm = { get inert() { return !!this.off; },
  set inert(on) { this.off = on; if (on) document.activeElement = nowhere; }, elements: Object.entries({ HOTKEY: 'ctrl+grave', AI_HOTKEY: 'ctrl+shift+grave', LIVE_HOTKEY: 'f7',
  POLISH_HOTKEY: 'f8', RECOVER_HOTKEY: 'f9' }).map(([id, value]) =>
  nodes[id] = Object.assign(node(value), { name: id, type: 'hidden', getAttribute: () => null })) };
const target = {
  addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
  removeEventListener(type, fn) { listeners[type] = (listeners[type] || []).filter(other => other !== fn); },
};
const window = target;
const document = Object.assign(target, { body: nowhere, activeElement: nowhere, querySelector: selector => el(selector) });
function setTimeout(fn) { timers.push(fn); return timers.length; }
function clearTimeout(id) { timers[id - 1] = null; }
function wait() { timers.forEach((fn, i) => { timers[i] = null; if (fn) fn(); }); }
function fetch(url, options) {
  posted.push([url, Object.fromEntries(options.body)]);
  return reply(url).then(answer => ({ ok: status === 200, status,
    json: () => status === 200 ? Promise.resolve(answer) : Promise.reject(new SyntaxError('<!DOCTYPE HTML>')) }));
}
const sessionStorage = { getItem: k => k in store ? store[k] : null, setItem: (k, v) => { store[k] = v; },
  removeItem: k => { delete store[k]; } };
const history = { replaceState: (a, b, url) => seen.push(url) };
const location = { reload: () => { reloads += 1; } };
function toast(kind, text) { toasts.push([kind, text]); }
function showView(name) { seen.push('view ' + name); }
function updateKeycaps() {}
function updateMeters() {}
function choose(id, value) { el(id).value = value; markDirty(); }
function button(id) {
  const made = { textContent: 'Change', classList: { add() {}, remove() {} },
    getAttribute: () => id, setAttribute() {}, removeAttribute() {} };
  made.contains = other => other === made;
  return made;
}
function fire(type, props) {
  (listeners[type] || []).slice().forEach(fn => fn(Object.assign({ key: '', code: '', ctrlKey: false,
    shiftKey: false, altKey: false, metaKey: false, preventDefault() {}, stopPropagation() {} }, props)));
}
function press(key, code, mods) { fire('keydown', Object.assign({ key, code }, mods)); }
function settle() { return new Promise(done => setImmediate(done)); }
"""


def page(scenario: str):
    """Run ``scenario`` (the body of an async function that returns a value) against the page's script."""
    def part(start, end):
        return SCRIPT[SCRIPT.index(start):SCRIPT.index(end)]

    rule = "// ------------------------------------------------------------"
    code = (part(rule + "- dirty flag", "// ---------------------------------------------------------------- key reveal")
            + part(rule + " hotkey capture", rule + " status + test"))
    return run_node(_PAGE_STAND_IN + functions("setWorking") + code + "\nsnapshotForm();\n(async () => {" + scenario
                    + "})().then(result => console.log(JSON.stringify(result)));")


class TestTheSharedKeyRule(unittest.TestCase):
    def test_the_row_says_it_on_every_system(self):  # bug 49
        # The row itself, not the note under it: only the Mac text of that note said the rule.
        controls = view("controls")
        row = controls[controls.index('<label for="AI_HOTKEY">'):controls.index('<label for="LIVE_HOTKEY">')]
        self.assertIn("It ends with the same key as Dictate.", visible_text(row))


class TestTheRecorderStops(unittest.TestCase):
    def test_it_stops_and_keeps_the_old_shortcut(self):  # bug 33
        for stop in ("fire('click', { target: {} })", "fire('focusin', { target: {} })", "fire('blur')",
                     "wait()", "press('Escape', 'Escape')"):
            with self.subTest(stop=stop):
                self.assertEqual(page(f"""
                    recordHotkey(button('POLISH_HOTKEY'));
                    {stop};
                    press('g', 'KeyG');
                    return [el('POLISH_HOTKEY').value, posted.length];
                """), ["f8", 0])

    def test_a_click_on_its_own_button_does_not_stop_it(self):
        self.assertEqual(page("""
            const change = button('POLISH_HOTKEY');
            recordHotkey(change);
            fire('click', { target: change });
            press('F10', 'F10');
            return el('POLISH_HOTKEY').value;
        """), "f10")

    def test_ctrl_alone_asks_for_one_more_key(self):  # bug 50
        self.assertEqual(page("""
            recordHotkey(button('LIVE_HOTKEY'));
            press('Control', 'ControlLeft', { ctrlKey: true });
            fire('keyup', { key: 'Control', code: 'ControlLeft' });
            const said = [el('reason_LIVE_HOTKEY').textContent, el('reason_LIVE_HOTKEY').hidden];
            wait();
            return said.concat(el('LIVE_HOTKEY').value);
        """), ["Add one more key.", False, "f7"])

    def test_a_refused_key_gives_way_to_the_old_one_with_the_reason(self):
        self.assertEqual(page("""
            reply = () => Promise.resolve({ refusals: { POLISH_HOTKEY: 'No G.' } });
            recordHotkey(button('POLISH_HOTKEY'));
            press('g', 'KeyG');
            await settle(); await settle();
            const after = [posted[0][0], posted[0][1].changed, posted[0][1].POLISH_HOTKEY,
                           el('POLISH_HOTKEY').value, el('reason_POLISH_HOTKEY').textContent];
            recordHotkey(button('POLISH_HOTKEY'));
            return after.concat(el('reason_POLISH_HOTKEY').hidden);
        """), ["/shortcuts/check", "POLISH_HOTKEY", "g", "f8", "No G.", True])

    def test_a_refused_dictate_key_also_puts_ask_ai_back(self):
        self.assertEqual(page("""
            reply = () => Promise.resolve({ refusals: { HOTKEY: 'No.' } });
            recordHotkey(button('HOTKEY'));
            press('c', 'KeyC', { ctrlKey: true });
            await settle(); await settle();
            return [posted[0][1].AI_HOTKEY, el('HOTKEY').value, el('AI_HOTKEY').value];
        """), ["ctrl+shift+c", "ctrl+grave", "ctrl+shift+grave"])

    def test_the_plus_key_has_a_name(self):  # bug 41
        self.assertEqual(page("""
            recordHotkey(button('LIVE_HOTKEY'));
            press('+', 'NumpadAdd', { ctrlKey: true });
            return el('LIVE_HOTKEY').value;
        """), "ctrl+plus")

    def test_a_change_of_view_stops_it(self):
        start = SCRIPT.index("function showView(name, quiet) {")
        self.assertIn("if (typeof hotkeyRecorder !== 'undefined' && hotkeyRecorder) stopHotkeyRecording(true);",
                      SCRIPT[start:start + 200])


class TestTheKeyThatIsStored(unittest.TestCase):
    """Every system finds a key by the character it types alone on this keyboard, so that is what gets stored."""

    GERMAN = {"BracketLeft": "ü", "BracketRight": "+", "Minus": "ß", "Slash": "-", "KeyY": "z", "KeyL": "l"}
    FRENCH = {"KeyM": ",", "KeyQ": "a", "Digit1": "&"}

    def stored(self, *presses):
        return page(f"""
            const stored = [];
            for (const [key, code, held, layout] of {json.dumps(presses)}) {{
              Object.defineProperty(navigator, 'keyboard', {{ configurable: true, value: layout && {{
                getLayoutMap: () => Promise.resolve(new Map(Object.entries(layout))) }} }});
              recordHotkey(button('LIVE_HOTKEY'));
              await settle();
              press(key, code, Object.fromEntries(held.map(name => [name + 'Key', true])));
              stored.push(el('LIVE_HOTKEY').value);
              await settle();
            }}
            return stored;
        """)

    def test_a_letter_is_stored_as_itself(self):
        self.assertEqual(self.stored(
            ("ü", "BracketLeft", ["ctrl"], None), ("Ö", "Semicolon", ["ctrl", "shift"], None),
            ("ß", "Minus", ["ctrl"], None), ("K", "KeyK", ["ctrl", "shift"], None),
            # On a German keyboard this is the Z key, where an American one has Y. The second one is Ctrl+Z on a Mac.
            ("z", "KeyY", ["ctrl", "alt"], None), ("\x1a", "KeyY", ["ctrl", "alt"], None),
        ), ["ctrl+ü", "ctrl+shift+ö", "ctrl+ß", "ctrl+shift+k", "ctrl+alt+z", "ctrl+alt+z"])

    def test_a_key_that_shift_or_alt_changes_is_stored_as_what_it_types_alone(self):
        self.assertEqual(self.stored(
            ("?", "Minus", ["ctrl", "shift"], self.GERMAN), ("_", "Slash", ["ctrl", "shift"], self.GERMAN),
            ("*", "BracketRight", ["ctrl", "shift"], self.GERMAN), ("\u2022", "BracketLeft", ["alt"], self.GERMAN),
            ("@", "KeyL", ["alt"], self.GERMAN), ("?", "KeyM", ["ctrl", "shift"], self.FRENCH),
            ("\u00e6", "KeyQ", ["alt"], self.FRENCH), ("1", "Digit1", ["ctrl", "shift"], self.FRENCH),
        ), ["ctrl+shift+ß", "ctrl+shift+-", "ctrl+shift+plus", "alt+ü", "alt+l", "ctrl+shift+,", "alt+a",
            "ctrl+shift+&"])

    def test_a_browser_that_does_not_know_the_keyboard_uses_the_american_names(self):
        self.assertEqual(self.stored(
            ("!", "Digit1", ["ctrl", "shift"], None), ("\u0153", "KeyQ", ["alt"], None),
            ("Dead", "KeyE", ["alt"], None), ("{", "BracketLeft", ["ctrl", "shift"], None),
        ), ["ctrl+shift+1", "alt+q", "alt+e", "ctrl+shift+["])

    def test_a_letter_of_another_script_is_stored_as_the_latin_one_on_its_key(self):
        # Windows and Linux know that name whichever of the two layouts is on.
        for layout in (None, {"KeyA": "\u0444"}):
            self.assertEqual(self.stored(("\u0444", "KeyA", ["ctrl"], layout)), ["ctrl+a"])

    def test_the_key_left_of_1_is_the_one_of_this_keyboard(self):
        cases = (
            ("²", "ctrl", "²", "ctrl+²"), ("²", "ctrl", "", "ctrl+²"),  # a French keyboard
            ("º", "ctrl", "", "ctrl+º"), ("ª", "ctrl shift", "º", "ctrl+shift+º"),  # a Spanish one
            ("§", "ctrl", "", "ctrl+§"), ("°", "ctrl shift", "§", "ctrl+shift+§"),
            ("\\", "ctrl", "", "ctrl+\\"), ("|", "ctrl shift", "\\", "ctrl+shift+\\"),
            ("ё", "ctrl", "ё", "ctrl+grave"), ("~", "ctrl shift", "", "ctrl+shift+grave"),
            # An accent key. On a German keyboard it is ^, on a US International one `.
            ("Dead", "ctrl", "^", "ctrl+dead"), ("Dead", "ctrl", "", "ctrl+dead"), ("Dead", "ctrl", "`", "ctrl+grave"))
        self.assertEqual(self.stored(*((key, "Backquote", held.split(), {"Backquote": alone} if alone else None)
                                       for key, held, alone, _ in cases)), [stored for *_, stored in cases])

    def test_a_sign_of_another_key_is_not_mistaken_for_it(self):
        self.assertEqual(self.stored(
            ("`", "Digit7", ["ctrl", "alt"], {"Digit7": "è"}),  # AltGr+7 on a French keyboard
            # An embedded browser of a Mac sends control characters.
            ("\x1c", "Backslash", ["ctrl"], None), ("\x1b", "BracketLeft", ["ctrl"], None), ("\x00", "Digit2", ["ctrl"], None),
            ("\x7f", "Backspace", ["ctrl"], None),
        ), ["ctrl+alt+è", "ctrl+\\", "ctrl+[", "ctrl+2", "ctrl+backspace"])

    def test_an_accent_key_is_refused_and_not_mistaken_for_another_key(self):
        self.assertEqual(self.stored(("Dead", "Equal", ["ctrl"], None), ("Dead", "BracketLeft", ["ctrl"], self.FRENCH)),
                         ["ctrl+dead", "ctrl+dead"])
        for system in SYSTEMS:
            self.assertEqual(reasons(system, LIVE_HOTKEY="ctrl+dead"), {
                "LIVE_HOTKEY": "Live cannot use Ctrl+Accent, because this computer cannot use that key as a shortcut."})

    def test_a_key_with_a_name_keeps_it(self):
        self.assertEqual(self.stored(
            ("+", "NumpadAdd", ["ctrl"], None), ("F8", "F8", ["alt"], None), ("PageUp", "PageUp", ["ctrl"], None),
            ("ScrollLock", "ScrollLock", [], None), (" ", "Space", ["ctrl", "shift"], self.GERMAN),
            ("`", "Backquote", ["ctrl"], None), ("~", "IntlBackslash", ["ctrl", "shift"], {"IntlBackslash": "`"}),
            ("\r", "Enter", ["ctrl"], None),
        ), ["ctrl+plus", "alt+f8", "ctrl+page_up", "scroll_lock", "ctrl+shift+space", "ctrl+grave",
            "ctrl+shift+grave", "ctrl+enter"])

    def test_a_letter_without_a_capital_keeps_its_own_label(self):
        self.assertEqual([shortcuts.label(f"ctrl+{key}", "win32") for key in "üß"], ["Ctrl+Ü", "Ctrl+ß"])
        self.assertEqual(run_node("var KEY_NAMES = {};" + functions("keyName")
                                  + "console.log(JSON.stringify(['ü', 'ß'].map(keyName)));"), ["Ü", "ß"])


class TestSaveLosesNothing(unittest.TestCase):
    def test_save_sends_only_what_was_changed_on_this_page(self):
        # Another page or the tray can have saved something newer since this one opened.
        self.assertEqual(page("""
            choose('LIVE_HOTKEY', 'f10');
            reply = () => Promise.resolve({ saved: false, kind: 'err', message: 'No.', shortcuts: {} });
            await saveSettings();
            choose('LIVE_HOTKEY', 'f7');
            await saveSettings();
            return posted;
        """), [["/save", {"LIVE_HOTKEY": "f10"}]])

    def test_save_while_it_listens_leaves_the_old_shortcut(self):  # bug 34
        self.assertEqual(page("""
            choose('LIVE_HOTKEY', 'f10');
            recordHotkey(button('POLISH_HOTKEY'));
            reply = () => Promise.resolve({ saved: false, kind: 'err', message: 'No.', shortcuts: {} });
            await saveSettings();
            return [posted[0], el('POLISH_HOTKEY').value];
        """), [["/save", {"LIVE_HOTKEY": "f10"}], "f8"])

    def test_a_refused_save_keeps_the_page_and_shows_each_reason(self):  # bug 39
        self.assertEqual(page("""
            choose('POLISH_HOTKEY', 'g');
            reply = () => Promise.resolve({ saved: false, kind: 'err', message: 'Nothing was saved.',
                                            shortcuts: { POLISH_HOTKEY: 'No G.' } });
            await saveSettings();
            return [el('POLISH_HOTKEY').value, el('reason_POLISH_HOTKEY').textContent, seen, toasts,
                    reloads, DIRTY, el('save_button').getAttribute('aria-disabled')];
        """), ["g", "No G.", ["view controls"], [["err", "Nothing was saved."]], 0, True, None])

    def test_a_good_save_loads_the_main_address_and_says_so_once(self):  # bugs 54, 55
        self.assertEqual(page("""
            choose('POLISH_HOTKEY', 'f10');
            reply = () => Promise.resolve({ saved: true, kind: 'ok', message: 'Settings saved.', shortcuts: {} });
            await saveSettings();
            showSavedMessage(); showSavedMessage();
            return [seen, reloads, DIRTY, toasts];
        """), [["/#controls"], 1, False, [["ok", "Settings saved."]]])

    def test_nothing_can_be_typed_while_a_save_works(self):
        # A good Save reloads the page, and what was typed in the meantime would be gone.
        self.assertEqual(page("""
            const form = el('setupForm'), now = [], look = () => now.push([form.inert, el('save_button').getAttribute('aria-disabled')]);
            choose('POLISH_HOTKEY', 'f10');
            for (const saved of [false, true]) {
              reply = () => { look(); return Promise.resolve({ saved, kind: 'ok', message: 'Read this.', shortcuts: {} }); };
              await saveSettings();
              look();
            }
            return [now, posted.length, reloads];
        """), [[[True, "true"], [False, None], [True, "true"], [True, "true"]], 2, 1])

    def test_a_refused_save_gives_the_focus_back(self):
        self.assertEqual(page("""
            const field = el('languages'), menu = node(), refuse = () =>
              Promise.resolve({ saved: false, kind: 'err', message: 'No.', shortcuts: {} });
            choose('LIVE_HOTKEY', 'f10');
            reply = refuse;
            field.focus();
            await saveSettings();
            const back = document.activeElement === field;
            reply = () => { menu.focus(); return refuse(); };  // the person went on to the menu
            await saveSettings();
            return [back, document.activeElement === menu];
        """), [True, True])

    def test_the_first_refused_shortcut_gets_the_focus(self):
        self.assertEqual(page("""
            choose('LIVE_HOTKEY', 'g');
            reply = () => Promise.resolve({ saved: false, kind: 'err', message: 'No.',
                                            shortcuts: { LIVE_HOTKEY: 'No G.', POLISH_HOTKEY: 'No H.' } });
            await saveSettings();
            return document.activeElement === document.querySelector('[data-record-for="LIVE_HOTKEY"]');
        """), True)

    def test_a_save_without_an_answer_claims_nothing(self):
        for trouble, said in (
                ("reply = () => Promise.reject(new Error('gone'))",
                 "Setup did not answer, so your changes may not be saved. Try again, or open Setup again."),
                ("status = 500",
                 "Setup did not answer, so your changes may not be saved. Try again, or open Setup again."),
                ("status = 403", "Nothing was saved, because Setup was started again after this page opened. "
                                 "Copy what you typed, reload the page, then save again."),
                ("status = 413", "Nothing was saved, because the text is too long. Shorten the AI prompt, your "
                                 "editing notes or the vocabulary, then press Save again.")):
            with self.subTest(trouble=trouble):
                self.assertEqual(page(f"""
                    choose('POLISH_HOTKEY', 'f10');
                    {trouble};
                    await saveSettings();
                    return [toasts, reloads, DIRTY, el('save_button').getAttribute('aria-disabled'), el('POLISH_HOTKEY').value];
                """), [[["err", said]], 0, True, None, "f10"])

    def test_an_unusable_number_is_refused_with_words_on_every_page(self):
        # The browser's own check blocks Save without a word when the number is on a page that is not open.
        self.assertRegex(PAGE, r'<form id="setupForm"[^>]* novalidate')

    def test_the_reason_is_read_with_the_button_that_changes_the_shortcut(self):
        buttons = re.findall(r'<button [^>]*data-record-for="(\w+)"[^>]*aria-describedby="reason_(\w+)"', PAGE)
        self.assertEqual([name for name, _ in buttons], [
            "HOTKEY", "AI_HOTKEY", "LIVE_HOTKEY", "POLISH_HOTKEY", "RECOVER_HOTKEY"])
        self.assertTrue(all(name == reason for name, reason in buttons))


class TestTheStart(unittest.TestCase):
    """What Odicto does with saved shortcuts before it binds them."""

    def start(self, **saved):
        """Run the start's shortcut steps; returns (notices, hooked keys)."""
        import main
        from config import NOTICES
        from tests.test_reliability import app_fixture

        stack = ExitStack()
        self.addCleanup(stack.close)
        for name, value in {**STANDARD, "CTRL_KEEP_CONTEXT_KEYS": ("f6",), "AI_MODIFIER": "",
                            "HOTKEY_TOGGLE": True, **saved}.items():
            stack.enter_context(patch.object(Config, name, value))
        stack.enter_context(patch.object(Config, "LLM_PROVIDER", "none"))
        before = list(NOTICES)
        NOTICES.clear()
        self.addCleanup(lambda: NOTICES.__setitem__(slice(None), before))
        hooked = []
        stack.enter_context(patch("main.ensure_can_bind_hotkeys"))
        stack.enter_context(patch("main.platforms.hook_key",
                                  side_effect=lambda key, fn, **kw: hooked.append(key)))
        with redirect_stdout(io.StringIO()):
            main.use_usable_shortcuts()
            Config.validate()
            self.app = app_fixture()
            self.app._bind_hotkeys()
        return list(NOTICES), hooked

    def test_an_old_ai_modifier_never_sends_a_dictation_to_the_ai(self):
        notices, _ = self.start(AI_HOTKEY="", AI_MODIFIER="ctrl")
        with patch("main.platforms.is_pressed_exclusive", side_effect=lambda key: key == "ctrl"):
            self.assertIs(self.app._match_active_chord(("ctrl",)), False)
        self.assertEqual([(entry["message"], entry["view"]) for entry in notices], [
            ("Ask AI cannot use Ctrl, because Dictate already uses that key. It is off for now.", "controls")])

    def test_dictate_on_a_key_of_clear_ai_memory_still_starts(self):  # bug 36
        notices, hooked = self.start(HOTKEY="ctrl+f5", AI_HOTKEY="ctrl+shift+f5")
        self.assertEqual(hooked.count("f5"), 1)
        self.assertEqual(notices, [])

    def test_a_two_key_cancel_never_reaches_the_keyboard(self):  # bug 44
        notices, hooked = self.start(CANCEL_HOTKEY="ctrl+f10")
        self.assertIn("esc", hooked)
        self.assertNotIn("ctrl+f10", hooked)
        self.assertEqual([entry["message"] for entry in notices],
                         ["Cancel can use only one key, not Ctrl+F10. It uses Esc for now."])

    def test_a_chosen_shortcut_that_changed_is_said(self):
        notices, hooked = self.start(POLISH_HOTKEY="g")
        self.assertEqual(notices, [{
            "code": "shortcut_polish_hotkey", "view": "controls",
            "message": "Polish cannot use G, because G would then stop typing. It uses F8 for now."}])
        self.assertIn("f8", hooked)
        self.assertNotIn("g", hooked)

    def test_a_shortcut_without_a_free_standard_key_is_said_to_be_off(self):
        notices, hooked = self.start(LIVE_HOTKEY="space", CTRL_KEEP_CONTEXT_KEYS=("f7",))
        self.assertEqual([entry["message"] for entry in notices], [
            "Live cannot use Space, because Space would then stop typing. It is off for now."])
        self.assertNotIn("space", hooked)
        self.assertNotIn("f7", hooked)


# What X11 calls each key of the table. These names are from X's keysymdef.h.
X11_NAMES = {
    "grave": "grave", "-": "minus", "=": "equal", "[": "bracketleft", "]": "bracketright",
    "\\": "backslash", ";": "semicolon", "'": "apostrophe", ",": "comma", ".": "period", "/": "slash",
    "plus": "plus", "space": "space", "enter": "Return", "tab": "Tab", "backspace": "BackSpace",
    "delete": "Delete", "insert": "Insert", "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "home": "Home", "end": "End", "page_up": "Prior", "page_down": "Next", "esc": "Escape",
    "caps_lock": "Caps_Lock", "scroll_lock": "Scroll_Lock", "pause": "Pause", "print_screen": "Print",
    "num_lock": "Num_Lock", "menu": "Menu",
}


class TestEveryKeyOfTheTableBinds(unittest.TestCase):
    """The table offers a key on a system only when that system's backend can bind it."""

    def test_the_linux_backend_has_a_name_for_every_key(self):  # bug 37
        from platforms import _x11

        for name, expected in X11_NAMES.items():
            with self.subTest(key=name):
                self.assertEqual(_x11._key_names(name), (expected,))
        for name, pair in (("ctrl", ("Control_L", "Control_R")), ("cmd", ("Super_L", "Super_R")),
                           ("left windows", ("Super_L",)), ("right alt", ("Alt_R",))):
            with self.subTest(key=name):
                self.assertEqual(_x11._key_names(name), pair)

    def test_every_key_of_this_computer(self):
        system = sys.platform if sys.platform in ("win32", "darwin") else "linux"
        modifiers = ["ctrl", "shift", "alt", "cmd", "left ctrl", "right ctrl", "left shift",
                     "right shift", "left alt", "right alt", "left windows", "right windows"]
        names = [name for name, (_, systems) in shortcuts.KEYS.items() if system in systems] + modifiers
        self.assertGreater(len(names), 60)
        if system == "win32":
            import keyboard

            for name in names:
                with self.subTest(key=name):
                    self.assertTrue(keyboard.key_to_scan_codes(name))
        elif system == "darwin":
            from pynput.keyboard import Key

            from platforms import macos

            special = {key.name for key in Key}
            for name in names:
                with self.subTest(key=name):
                    token = macos._canonical_token(name)
                    self.assertTrue(len(token) == 1 or token == "grave" or token in special, token)
        else:
            from Xlib import XK

            from platforms import _x11

            for name in names:
                with self.subTest(key=name):
                    for symbol in _x11._key_names(name):
                        self.assertTrue(XK.string_to_keysym(symbol), symbol)


if __name__ == "__main__":
    unittest.main()

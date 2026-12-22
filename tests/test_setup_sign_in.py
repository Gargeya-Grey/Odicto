"""The switch on Home that starts Odicto at sign-in, and what the page and the command say about it.

The startup entry is a file in a temporary folder here, never the one of this computer.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch

import managed_autostart
import odicto
from tests.test_setup_home import FAKE
from tests.test_setup_lifecycle import _ServerCase
from tests.test_setup_structure import functions, run_node

ON, OFF = "Odicto now starts when you sign in.", "Odicto no longer starts when you sign in."


def installed(test) -> Path:
    """An installed Odicto in a temporary folder. The answer is where its startup entry goes."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    root = Path(folder.name).resolve()
    (root / "Odicto" / "bin").mkdir(parents=True)
    for name in ("odicto", "odicto.cmd"):
        (root / "Odicto" / "bin" / name).write_text("synthetic launcher", encoding="utf-8")
    entry = root / "startup" / "odicto-entry"
    for change in (patch.dict(os.environ, ODICTO_MANAGED_HOME=str(root / "Odicto")),
                   patch.object(managed_autostart, "_location", return_value=entry),
                   patch.object(managed_autostart, "_shortcut", return_value=b"synthetic shortcut"),
                   patch.object(managed_autostart, "_task_manager", return_value=False)):
        change.start()
        test.addCleanup(change.stop)
    return entry


class TestTheSwitch(_ServerCase):
    def setUp(self):
        super().setUp()
        self.entry = installed(self)

    def switch(self, wanted: bool) -> dict:
        status, _, body = self._post("/autostart", b"enabled=true" if wanted else b"enabled=false")
        self.assertEqual(status, 200)
        return json.loads(body)

    def shown(self) -> str:
        page = self._req("GET", "/")[2].decode("utf-8")
        if re.search(r'id="sign_in_start"[^>]* hidden', page):
            return "hidden"
        return "on" if re.search(r'id="sign_in_toggle"[^>]* checked', page) else "off"

    def test_on_and_off(self):
        self.assertEqual(self.shown(), "off")
        self.assertEqual(self.switch(True), {"ok": True, "enabled": True, "message": ON})
        self.assertTrue(self.entry.is_file())
        self.assertEqual(self.shown(), "on")
        self.assertEqual(self.switch(False), {"ok": True, "enabled": False, "message": OFF})
        self.assertFalse(self.entry.exists())
        self.assertEqual(self.shown(), "off")

    def test_an_entry_of_somebody_else_stays_and_the_page_names_it(self):
        self.entry.parent.mkdir()
        self.entry.write_bytes(b"belongs to someone else")
        answer = self.switch(True)
        self.assertEqual((answer["ok"], answer["enabled"]), (False, False))
        self.assertIn(str(self.entry), answer["message"])
        self.assertEqual(self.entry.read_bytes(), b"belongs to someone else")

    def test_a_computer_that_refuses_gives_the_reason_and_the_true_state(self):
        self.switch(True)
        with patch.object(managed_autostart, "configure", side_effect=PermissionError(13, "Permission denied")):
            answer = self.switch(False)
        self.assertEqual((answer["ok"], answer["enabled"]), (False, True))
        self.assertRegex(answer["message"], r"^The startup entry could not be changed: .*Permission denied")

    def test_a_source_checkout_has_no_switch(self):
        del os.environ["ODICTO_MANAGED_HOME"]
        self.assertEqual(self.shown(), "hidden")
        self.assertEqual(self._post("/autostart", b"enabled=true")[0], 404)
        self.assertFalse(self.entry.exists())


class TestTheCommands(unittest.TestCase):
    def run_command(self, command):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = command(None)
        return code, out.getvalue().strip(), err.getvalue().strip()

    def test_they_say_what_happens_at_the_next_sign_in(self):
        installed(self)
        self.assertEqual(self.run_command(odicto.cmd_autostart), (0, ON, ""))
        self.assertEqual(self.run_command(odicto.cmd_remove_autostart), (0, OFF, ""))

    def test_a_refusal_is_one_sentence_and_not_a_traceback(self):
        entry = installed(self)
        entry.parent.mkdir()
        entry.write_bytes(b"belongs to someone else")
        code, out, err = self.run_command(odicto.cmd_autostart)
        self.assertEqual((code, out), (1, ""))
        self.assertIn(str(entry), err)


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestThePage(unittest.TestCase):
    def run_steps(self, steps):
        return run_node(FAKE + "var SIGN_IN_BUSY = false;\n" + functions("setSignInStart")
                        + "\n(async function () {\nvar box = { checked: true };\n" + steps
                        + "\nconsole.log(JSON.stringify(out));\n})();")

    def test_the_switch_follows_the_answer(self):
        out = self.run_steps("""
var done = setSignInStart(box); ANSWER({ ok: false, enabled: false, message: 'Something is in the way.' }); await done;
var out = [box.checked, TOASTS];
done = setSignInStart(box); ANSWER({ ok: true, enabled: true, message: 'Odicto now starts when you sign in.' }); await done;
out.push(box.checked, FETCHED);""")
        self.assertEqual(out, [False, [["err", "Something is in the way."], ["ok", ON]], True,
                               [["/autostart", "POST"], ["/autostart", "POST"]]])

    def test_a_second_click_waits_for_the_first_answer(self):
        out = self.run_steps("""
var done = setSignInStart(box);
box.checked = false; setSignInStart(box);
var out = [box.checked, FETCHED.length];
ANSWER({ ok: true, enabled: true, message: 'on' }); await done;
out.push(box.checked);""")
        self.assertEqual(out, [True, 1, True])

    def test_without_setup_nothing_changed(self):
        out = self.run_steps("""
fetch = function () { return Promise.reject(new Error('closed')); };
await setSignInStart(box);
var out = [box.checked, TOASTS];""")
        self.assertEqual(out, [False, [["err", "Could not reach Setup. Nothing changed."]]])


if __name__ == "__main__":
    unittest.main()

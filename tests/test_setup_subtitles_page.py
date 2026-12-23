"""The Subtitles and Local models parts of the setup page: generic code, no engine or model names."""

from __future__ import annotations

import dataclasses
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import setup_web

TEMPLATE = (Path(setup_web.__file__).resolve().parent.parent / "assets" / "setup_template.html").read_text(encoding="utf-8")
VIEW = TEMPLATE[TEMPLATE.index('<section class="view" id="view-subtitles"'):TEMPLATE.index('<section class="view" id="view-controls"')]
SCRIPT = TEMPLATE[TEMPLATE.index("// --------------------------------------------------------------- subtitles"):
                  TEMPLATE.index("// -------------------------------------------------------------------- boot")]
LOCAL_MODELS_VIEW = TEMPLATE[TEMPLATE.index('<section class="sect" id="lm_sect"'):].partition("</section>")[0]
NAMES = re.compile(r"groq|gemini|openrouter|whisper|large-v3|distil|faster|openai|google|\bxai\b|grok", re.I)


class TestNoEngineOrModelNames(unittest.TestCase):
    def test_the_subtitles_view_names_no_engine_and_no_model(self):
        self.assertEqual(NAMES.findall(VIEW), [])

    def test_the_subtitles_and_local_models_script_names_no_engine_and_no_model(self):
        self.assertEqual(NAMES.findall(SCRIPT), [])

    def test_the_local_models_section_names_no_engine_and_no_model(self):
        self.assertEqual(NAMES.findall(LOCAL_MODELS_VIEW), [])

    def test_no_model_id_is_a_fixed_option_value(self):
        self.assertNotRegex(VIEW, r'<option value="(tiny|base|small|large)')
        self.assertNotRegex(SCRIPT, r"""['"](tiny|base|small|large-v3-turbo)['"]""")


class TestEverythingComesFromTheEndpoints(unittest.TestCase):
    def test_the_engine_list_and_the_model_picker_are_filled_by_script(self):
        self.assertIn("/subtitles/engines", SCRIPT)
        self.assertIn("/local-models", SCRIPT)
        self.assertRegex(VIEW, r'<ul class="group" id="sub_engines" role="radiogroup"')
        self.assertRegex(VIEW, r'<select id="sub_model" data-nodirty="true"></select>')
        self.assertIn('id="lm_list"', LOCAL_MODELS_VIEW)

    def test_the_upload_sends_the_chosen_engine_and_model(self):
        self.assertIn("'engine=' + encodeURIComponent(engine.id)", SCRIPT)
        self.assertIn("&language=", SCRIPT)

    def test_the_page_never_switches_engine_without_a_click(self):
        # A failure offers other engines as buttons. Every call that re-sends a file sits in a click handler.
        calls = [m.start() for m in re.finditer(r"subRerun\(", SCRIPT) if SCRIPT[m.start() - 9:m.start()] != "function "]
        self.assertGreaterEqual(len(calls), 2)
        for at in calls:
            self.assertIn("addEventListener('click'", SCRIPT[max(0, at - 60):at], SCRIPT[max(0, at - 60):at + 20])

    def test_the_consent_is_remembered_per_engine_and_address_and_guarded_for_blocked_storage(self):
        self.assertIn("odicto.subtitles.sends-audio.' + id", SCRIPT)
        self.assertRegex(SCRIPT, r"try \{ return window\.localStorage\.getItem\(subConsentKey\(id\)\) === '1'; \} catch \(e\) \{ return false; \}")
        self.assertRegex(SCRIPT, r"try \{ window\.localStorage\.setItem\(subConsentKey\(id\), '1'\); \} catch \(e\) \{\}")
        self.assertIn("snapshot.kind === 'cloud' && !subConsented(subConsentId(snapshot))", SCRIPT)
        self.assertIn("subRemember(subConsentId(pending.snapshot))", SCRIPT)

    def test_the_upload_names_the_address_the_user_was_asked_about(self):
        self.assertIn("'&destination=' + encodeURIComponent(engine.kind === 'cloud' ? (engine.destination || '') : '')", SCRIPT)

    def test_text_from_the_server_is_written_as_text_never_as_markup(self):
        self.assertNotRegex(SCRIPT, r"\.innerHTML\s*=")
        self.assertNotIn("insertAdjacentHTML", SCRIPT)

    def test_a_pricing_link_must_be_https_and_leaves_without_a_referrer(self):
        self.assertIn("/^https:\\/\\//.test(engine.pricing_url)", SCRIPT)
        self.assertIn("a.rel = 'noopener noreferrer'", SCRIPT)

    def test_the_page_is_still_one_deterministic_document(self):
        self.assertEqual(setup_web._page(), setup_web._page())
        # No engine list or model row is baked into the served page: the endpoints own those.
        page = setup_web._page()
        self.assertNotIn("Fastest, least accurate", page)
        self.assertNotIn("lm-row", page.split('id="lm_list"')[1].split("</ul>")[0])
        # The one place the page names a model up front is the Whisper "Model size" setting. It uses the Local models
        # names on purpose (unit 4), and it is a setting of its own, not a row of the registry list above.
        self.assertIn('<option value="tiny.en" data-detail=', page)

    def test_a_model_in_both_lists_has_one_name(self):
        import local_models
        page = setup_web._page()
        shared = [row[0] for row in setup_web._WHISPER_MODEL_CHOICES if local_models.get_model(row[0])]
        self.assertGreaterEqual(len(shared), 6)
        for model_id in shared:
            label = re.search(r'<option value="%s" data-detail="[^"]*"[^>]*>([^<]+)</option>' % re.escape(model_id), page).group(1)
            self.assertEqual(label.split(" \u00b7 ")[0], local_models.get_model(model_id).label, model_id)
        with mock.patch.object(local_models, "LOCAL_MODELS", tuple(
                dataclasses.replace(m, label="Renamed") if m.id == "tiny.en" else m for m in local_models.LOCAL_MODELS)):
            self.assertIn(">Renamed \u00b7 ", setup_web._page())


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's helpers")
class TestPageHelpersRunInNode(unittest.TestCase):
    def helper(self, name: str) -> str:
        match = re.search(r"function %s\(.*?\n}\n" % name, SCRIPT, re.S)
        self.assertIsNotNone(match, name)
        return match.group(0)

    def run_node(self, body: str) -> str:
        source = "\n".join(self.helper(n) for n in ("fmtBytes", "mmss", "subClock")) + "\n" + body
        out = subprocess.run(["node", "-e", source], capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def test_sizes_read_naturally(self):
        out = self.run_node("console.log([fmtBytes(0), fmtBytes(75e6), fmtBytes(145e6), fmtBytes(1.6e9), fmtBytes(629e6), fmtBytes(-5), fmtBytes('x'), fmtBytes(300)].join('|'))")
        self.assertEqual(out, "0 MB|75 MB|145 MB|1.6 GB|629 MB|0 MB|0 MB|1 MB")

    def test_a_wait_reads_as_minutes_and_seconds(self):
        out = self.run_node("console.log([mmss(120), mmss(59.6), mmss(0), mmss(3725), mmss(-3)].join('|'))")
        self.assertEqual(out, "2:00|1:00|0:00|62:05|0:00")

    def test_the_clock_in_the_cue_list_is_unchanged(self):
        out = self.run_node("console.log([subClock(400), subClock(4100), subClock(3723400)].join('|'))")
        self.assertEqual(out, "0:00.4|0:04.1|1:02:03.4")


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestPageLogicRunsInNode(unittest.TestCase):
    """Engine and model choice, and cancel, run in Node with the page's own functions and stubbed browser parts."""

    def source(self, names, body: str) -> str:
        parts = []
        for name in names:
            match = re.search(r"function %s\(.*?\n}\n" % name, TEMPLATE, re.S)
            self.assertIsNotNone(match, name)
            parts.append(match.group(0))
        return "\n".join(parts) + "\n" + body

    def run_node(self, names, body: str):
        import json

        out = subprocess.run(["node", "-e", self.source(names, body)], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout.strip().splitlines()[-1])

    # -- finding 5: the user's engine choice is never replaced for them ------------------------------------------
    def test_an_engine_the_user_chose_stays_chosen_when_it_stops_being_ready(self):
        got = self.run_node(["subPickEngine"], """
var engines = [{ id: 'local', ready: true }, { id: 'groq', ready: false }];
console.log(JSON.stringify([subPickEngine(engines, 'local', 'groq'), subPickEngine([], 'local', 'groq')]));""")
        self.assertEqual(got, ["groq", "groq"])

    def test_only_a_first_choice_is_made_for_the_user_and_it_prefers_the_dictation_engine(self):
        got = self.run_node(["subPickEngine"], """
var a = [{ id: 'local', ready: true }, { id: 'groq', ready: true }];
var b = [{ id: 'local', ready: true }, { id: 'groq', ready: false }];
console.log(JSON.stringify([subPickEngine(a, 'groq', ''), subPickEngine(b, 'groq', ''), subPickEngine([{ id: 'x', ready: false }], 'x', '')]));""")
        self.assertEqual(got, ["groq", "local", ""])

    def test_start_is_blocked_with_the_reason_while_the_chosen_engine_is_not_ready(self):
        got = self.run_node(["subStartBlocked"], """
var off = { id: 'groq', label: 'Engine G', kind: 'cloud', ready: false, reason: 'No key saved.' };
var local = { id: 'local', label: 'Here', kind: 'local', ready: true };
console.log(JSON.stringify([subStartBlocked(off, ''), subStartBlocked(null, ''), subStartBlocked(local, ''),
  subStartBlocked(local, 'm1'), subStartBlocked({ id: 'c', label: 'C', kind: 'cloud', ready: true }, '')]));""")
        self.assertIn("Engine G is not ready. No key saved.", got[0])
        self.assertIn("Choose another engine", got[0])
        self.assertEqual(got[1], "First choose how Odicto listens.")
        self.assertIn("No local model", got[2])
        self.assertEqual(got[3:], ["", ""])

    def test_the_drop_target_is_switched_off_by_the_same_rule_and_a_start_is_refused_by_it(self):
        self.assertIn("el('sub_drop').disabled = running || !!subStartBlocked(subEngine(SUB.engineId), SUB.modelId);", SCRIPT)
        self.assertIn("var blocked = subStartBlocked(engine, SUB.modelId);", SCRIPT)
        self.assertNotRegex(SCRIPT, r"if \(!current \|\| !current\.ready\)", "the old silent swap is gone")

    # -- finding 9: the model sent with an upload is one the computer can run ---------------------------------------
    def test_the_model_is_chosen_from_the_available_rows_only(self):
        got = self.run_node(["subPickModel"], """
var rows = [{ id: 'base', available: false }, { id: 'tiny', available: true }, { id: 'other', available: true }];
var local = { kind: 'local', default_model: 'base', models: rows };
var only = { kind: 'local', default_model: 'base', models: [{ id: 'base', available: false }, { id: 'new', available: true }] };
var none = { kind: 'local', default_model: 'base', models: [{ id: 'base', available: false }] };
console.log(JSON.stringify([subPickModel(local, ''), subPickModel(local, 'other'), subPickModel(local, 'base'),
  subPickModel(only, 'base'), subPickModel(only, ''), subPickModel(none, 'base'), subPickModel({ kind: 'cloud' }, 'x')]));""")
        self.assertEqual(got, ["tiny", "other", "tiny", "new", "new", "", ""])

    def test_the_default_model_is_used_when_it_is_available(self):
        got = self.run_node(["subPickModel"], """
var local = { kind: 'local', default_model: 'mid', models: [{ id: 'low', available: true }, { id: 'mid', available: true }] };
console.log(JSON.stringify(subPickModel(local, 'gone')));""")
        self.assertEqual(got, "mid")

    # -- finding 3: consent belongs to an engine and the address it sends to -----------------------------------------
    def test_a_moved_api_address_does_not_inherit_the_old_consent(self):
        got = self.run_node(["subConsentId", "subConsentKey", "subConsented", "subRemember"], """
var store = {};
var window = { localStorage: { getItem: function (k) { return store[k] || null; }, setItem: function (k, v) { store[k] = v; } } };
var own = { id: 'e1', destination: 'api.example.com' }, moved = { id: 'e1', destination: 'proxy.example.net' };
subRemember(subConsentId(own));
console.log(JSON.stringify([subConsented(subConsentId(own)), subConsented(subConsentId(moved)), subConsentId({ id: 'e2' })]));""")
        self.assertEqual(got, [True, False, "e2@"])

    # -- finding 2: a cancel is not done until the server confirms it -------------------------------------------------
    CANCEL_NAMES = ["subCancel", "subCancelSettled", "subCancelConfirmed", "subCancelUnconfirmed", "setWorking"]

    def cancel_run(self, script: str):
        harness = """
var calls = [], els = {}, SUB_CANCEL_POLLS = 3;
function el(id) {
  return els[id] || (els[id] = { hidden: false, textContent: '', setAttribute: function (name, text) { this[name] = text; }, removeAttribute: function (name) { delete this[name]; } });
}
var SUB = { job: 'job1', upload: null, uploadId: 'up1', timer: 0, cancelling: null };
function subShow(stage, p, tone, detail) { calls.push('show:' + stage); }
function subReset() { calls.push('reset'); SUB.job = ''; SUB.cancelling = null; }
function toast(kind, text) { calls.push('toast:' + text); }
function subWarnCleanup() {}
var replies = [];
function postJson(url, params) {
  calls.push('post:' + url);
  var next = replies.shift();
  return next instanceof Error ? Promise.reject(next) : Promise.resolve(next);
}
setTimeout = function (fn) { fn(); };
function later() { return new Promise(function (r) { setImmediate(r); }); }
(async function () {
  """ + script + """
})();"""
        return self.run_node(self.CANCEL_NAMES, harness)

    def test_a_cancel_the_server_never_received_is_not_reported_as_cancelled(self):
        got = self.cancel_run("""
replies = [new Error('network down')];
subCancel(); await later(); await later();
console.log(JSON.stringify({ calls: calls, job: SUB.job, tracked: !!SUB.cancelling, label: el('sub_cancel').textContent, off: 'aria-disabled' in el('sub_cancel') }));""")
        self.assertNotIn("reset", got["calls"])
        self.assertFalse([c for c in got["calls"] if c.startswith("toast:Transcription cancelled")])
        self.assertIn("show:Cancel not confirmed", got["calls"])
        self.assertEqual((got["job"], got["tracked"], got["label"], got["off"]), ("job1", True, "Cancel again", False))

    def test_a_cancel_the_server_refuses_keeps_the_job_and_offers_a_retry(self):
        got = self.cancel_run("""
replies = [{ ok: false, error: 'failed' }];
subCancel(); await later(); await later();
console.log(JSON.stringify({ calls: calls, job: SUB.job, label: el('sub_cancel').textContent }));""")
        self.assertNotIn("reset", got["calls"])
        self.assertEqual((got["job"], got["label"]), ("job1", "Cancel again"))

    def test_the_retry_after_a_failed_cancel_reaches_the_server_and_ends_when_it_is_confirmed(self):
        got = self.cancel_run("""
replies = [new Error('down'), { ok: true, job: 'job1' }, { ok: true, state: 'cancelled', settled: true }];
subCancel(); await later(); await later();
subCancel(); for (var i = 0; i < 6; i++) await later();
console.log(JSON.stringify({ calls: calls, job: SUB.job }));""")
        self.assertEqual([c for c in got["calls"] if c.startswith("post:")],
                         ["post:/transcribe/cancel", "post:/transcribe/cancel", "post:/transcribe/status"])
        self.assertEqual(got["calls"][-2:], ["reset", "toast:Transcription cancelled."])

    def test_a_confirmed_cancel_waits_until_the_job_reports_settled(self):
        got = self.cancel_run("""
replies = [{ ok: true, job: 'job1' }, { ok: true, settled: false }, { ok: true, settled: false }, { ok: true, settled: true }];
subCancel(); for (var i = 0; i < 8; i++) await later();
console.log(JSON.stringify({ calls: calls }));""")
        self.assertEqual(got["calls"].count("post:/transcribe/status"), 3)
        self.assertEqual(got["calls"][-2:], ["reset", "toast:Transcription cancelled."])
        self.assertLess(got["calls"].index("post:/transcribe/status"), got["calls"].index("reset"))

    def test_a_job_that_never_settles_is_reported_as_not_confirmed(self):
        got = self.cancel_run("""
replies = [{ ok: true, job: 'job1' }, { ok: true, settled: false }, { ok: true, settled: false }, { ok: true, settled: false }];
subCancel(); for (var i = 0; i < 8; i++) await later();
console.log(JSON.stringify({ calls: calls, job: SUB.job }));""")
        self.assertNotIn("reset", got["calls"])
        self.assertIn("show:Cancel not confirmed", got["calls"])

    def test_a_job_the_server_no_longer_knows_has_no_worker_left_and_counts_as_cancelled(self):
        got = self.cancel_run("""
replies = [{ ok: true, job: 'job1' }, { ok: false, state: 'missing' }];
subCancel(); for (var i = 0; i < 5; i++) await later();
console.log(JSON.stringify({ calls: calls }));""")
        self.assertEqual(got["calls"][-2:], ["reset", "toast:Transcription cancelled."])

    def test_an_upload_the_server_has_no_job_for_yet_is_confirmed_when_it_remembers_the_cancel(self):
        got = self.cancel_run("""
SUB.job = '';
replies = [{ ok: true, job: '' }];
subCancel(); for (var i = 0; i < 4; i++) await later();
console.log(JSON.stringify({ calls: calls }));""")
        self.assertEqual(got["calls"], ["show:Cancelling", "post:/transcribe/cancel", "reset", "toast:Transcription cancelled."])

    def test_the_page_stays_busy_until_the_cancel_is_confirmed(self):
        self.assertIn("SUB.upload || SUB.job || SUB.pending || SUB.cancelling || SUB.checking", SCRIPT)
        self.assertIn("if (!(SUB.upload || SUB.job || SUB.cancelling || SUB.checking)) return;", SCRIPT)

    # -- round 2, finding 4: a lost answer to the upload never loses a running job ------------------------------------
    CHECK_NAMES = ["subUploadUnknown", "subCheckUpload", "subCheckAgain", "subUploadMissing"]

    def check_run(self, script: str):
        harness = """
var calls = [], els = {}, SUB_CANCEL_POLLS = 3, SUB_CHECK_PAUSE_MS = 1, SUB_CHECK_QUIET_TRIES = 3;
function el(id) { return els[id] || (els[id] = { hidden: false, disabled: false, textContent: '' }); }
var SUB = { job: '', upload: null, uploadId: 'up1', timer: 0, cancelling: null, checking: null };
function subControls(running) { calls.push('controls:' + running); }
function subShow(stage, p, tone, detail) { calls.push('show:' + stage); }
function subPoll() { calls.push('poll'); }
function subFail(code) { calls.push('fail:' + code); SUB.checking = null; SUB.job = ''; }
function subCancelSettled(id, tries) { calls.push('settle:' + id); }
var fetches = [], posts = [], fetched = [];
function fetch(url, init) {
  calls.push('fetch:' + url);
  fetched.push(String(init.body));
  var next = fetches.shift();
  return next instanceof Error ? Promise.reject(next)
    : Promise.resolve({ status: next.status, json: function () { return Promise.resolve(next.body); } });
}
function postJson(url, params) {
  calls.push('post:' + url + ':' + JSON.stringify(params));
  var next = posts.shift();
  return next instanceof Error ? Promise.reject(next) : Promise.resolve(next);
}
setTimeout = function (fn) { setImmediate(fn); };
function later() { return new Promise(function (r) { setImmediate(r); }); }
(async function () {
  """ + script + """
})();"""
        return self.run_node(self.CHECK_NAMES, harness)

    def test_an_answer_that_never_came_asks_the_server_by_upload_id_and_keeps_cancel_visible(self):
        got = self.check_run("""
fetches = [{ status: 200, body: { ok: true, job: 'job9', state: 'transcribing' } }];
subUploadUnknown(); for (var i = 0; i < 6; i++) await later();
console.log(JSON.stringify({ calls: calls, job: SUB.job, checking: SUB.checking, fetched: fetched }));""")
        self.assertEqual(got["calls"][:3], ["controls:true", "show:Checking", "fetch:/transcribe/status"])
        self.assertEqual(got["fetched"], ["upload=up1"])
        self.assertIn("poll", got["calls"])
        self.assertEqual((got["job"], got["checking"]), ("job9", None))
        self.assertFalse([c for c in got["calls"] if c.startswith("fail:")])

    def test_a_lookup_that_fails_is_retried_and_the_job_is_never_forgotten(self):
        got = self.check_run("""
fetches = [new Error('down'), { status: 500, body: { ok: false, error: 'failed' } }, new Error('down'),
  { status: 200, body: { ok: true, job: 'job9', state: 'starting' } }];
subUploadUnknown(); for (var i = 0; i < 20; i++) await later();
console.log(JSON.stringify({ calls: calls, job: SUB.job }));""")
        self.assertEqual(got["calls"].count("fetch:/transcribe/status"), 4)
        self.assertFalse([c for c in got["calls"] if c.startswith("fail:")])
        self.assertEqual(got["job"], "job9")
        self.assertIn("poll", got["calls"])

    def test_only_when_the_server_has_no_job_is_the_upload_interrupted_and_a_late_arrival_refused(self):
        got = self.check_run("""
fetches = [{ status: 200, body: { ok: false, state: 'missing' } }];
posts = [{ ok: true, job: '' }];
subUploadUnknown(); for (var i = 0; i < 8; i++) await later();
console.log(JSON.stringify({ calls: calls }));""")
        calls = got["calls"]
        self.assertIn('post:/transcribe/cancel:{"job":"","upload":"up1"}', calls)
        self.assertLess(calls.index('post:/transcribe/cancel:{"job":"","upload":"up1"}'), calls.index("fail:interrupted"))
        self.assertNotIn("poll", calls)

    def test_a_job_that_appeared_while_the_page_gave_up_is_cancelled_and_followed(self):
        got = self.check_run("""
fetches = [{ status: 200, body: { ok: false, state: 'missing' } }];
posts = [{ ok: true, job: 'late1' }];
subUploadUnknown(); for (var i = 0; i < 8; i++) await later();
console.log(JSON.stringify({ calls: calls, cancelling: SUB.cancelling }));""")
        self.assertIn("settle:late1", got["calls"])
        self.assertNotIn("fail:interrupted", got["calls"])
        self.assertEqual(got["cancelling"], {"job": "late1", "uploadId": "up1"})

    def test_a_cancel_request_that_fails_keeps_checking_instead_of_giving_up(self):
        got = self.check_run("""
fetches = [{ status: 200, body: { ok: false, state: 'missing' } }, { status: 200, body: { ok: true, job: 'job9', state: 'starting' } }];
posts = [new Error('down')];
subUploadUnknown(); for (var i = 0; i < 12; i++) await later();
console.log(JSON.stringify({ calls: calls, job: SUB.job }));""")
        self.assertFalse([c for c in got["calls"] if c.startswith("fail:")])
        self.assertEqual(got["job"], "job9")

    def test_a_server_that_restarted_is_reported_as_stale(self):
        got = self.check_run("""
fetches = [{ status: 403, body: {} }];
subUploadUnknown(); for (var i = 0; i < 6; i++) await later();
console.log(JSON.stringify({ calls: calls }));""")
        self.assertIn("fail:stale", got["calls"])

    def test_cancel_while_checking_goes_by_upload_id_and_stops_the_lookup(self):
        got = self.cancel_run("""
SUB.job = ''; SUB.checking = { uploadId: 'up1' };
replies = [{ ok: true, job: '' }];
subCancel(); for (var i = 0; i < 4; i++) await later();
console.log(JSON.stringify({ calls: calls, checking: SUB.checking }));""")
        self.assertEqual(got["calls"], ["show:Cancelling", "post:/transcribe/cancel", "reset", "toast:Transcription cancelled."])
        self.assertIsNone(got["checking"])

    def test_the_upload_hands_an_unreadable_answer_and_a_network_error_to_the_check_not_to_a_failure(self):
        begin = SCRIPT[SCRIPT.index("function subBegin("):SCRIPT.index("// The answer to an upload was lost")]
        self.assertEqual(begin.count("subUploadUnknown()"), 2)
        self.assertNotIn("subFail('interrupted')", begin)
        self.assertIn("else if (res.reply.error || res.status === 403)", begin)

    # -- round 3, finding 2: what "Yes" agrees to is the snapshot the user was shown ------------------------------------
    CONSENT_NAMES = ["subSnapshot", "subRecipient", "subSnapshotHolds", "subConsentId", "subConsentKey", "subConsented", "subRemember",
                     "subStart", "subConsentYes", "subConsentNo", "subEnginesLoaded", "subEngine", "subBusy",
                     "subPickEngine", "subStartBlocked"]

    def consent_run(self, script: str):
        harness = """
var calls = [], els = {}, store = {};
function el(id) { return els[id] || (els[id] = { hidden: false, disabled: false, textContent: '', value: 'f' }); }
var window = { localStorage: { getItem: function (k) { return store[k] || null; }, setItem: function (k, v) { store[k] = v; } } };
var SUB = { engines: [], engineId: 'e1', modelId: '', defaultId: '', pending: null, upload: null, job: '', cancelling: null,
  checking: null, file: null, result: null, failed: null, warned: false, countdown: 0 };
function clearInterval() {}
function subView(v) { calls.push('view:' + v); }
function toast(kind, text) { calls.push('toast:' + kind); }
function subRenderEngines() { calls.push('render'); }
function subBegin(file, engine) { calls.push('begin:' + engine.id + '@' + engine.destination); }
function engineRow(over) { return Object.assign({ id: 'e1', kind: 'cloud', label: 'Engine', provider: 'Prov', ready: true,
  destination: 'https://a.example', privacy: 'Sends audio to Prov.', bills: 'Billed by Prov.' }, over || {}); }
(async function () {
  """ + script + """
})();"""
        return self.run_node(self.CONSENT_NAMES, harness)

    def test_the_prompt_names_the_snapshot_and_a_refresh_with_another_address_closes_it(self):
        got = self.consent_run("""
SUB.engines = [engineRow()];
subStart({ name: 'a.mp4' }, 'e1');
var asked = { title: el('sub_consent_title').textContent, text: el('sub_consent_text').textContent, origin: el('sub_consent_origin').textContent, pending: !!SUB.pending };
subEnginesLoaded({ ok: true, engines: [engineRow({ destination: 'https://b.example' })], default: 'e1' });
console.log(JSON.stringify({ asked: asked, calls: calls, pending: SUB.pending, store: store, engines: SUB.engines[0].destination }));""")
        self.assertEqual(got["asked"]["title"], "Send the audio to Prov?")
        self.assertEqual(got["asked"]["origin"], "https://a.example", "the address the audio goes to is on the question itself")
        self.assertTrue(got["asked"]["pending"])
        self.assertIsNone(got["pending"], "the question closed: the user must start again")
        self.assertEqual(got["store"], {}, "nothing was remembered for either address")
        self.assertNotIn("begin:e1@https://b.example", got["calls"])
        self.assertIn("view:idle", got["calls"])
        self.assertIn("toast:err", got["calls"])
        self.assertEqual(got["engines"], "https://b.example", "the list itself still refreshed")

    def test_a_custom_address_is_the_one_the_question_names(self):
        got = self.consent_run("""
SUB.engines = [engineRow({ destination: 'https://proxy.example', destination_custom: true })];
subStart({ name: 'a.mp4' }, 'e1');
console.log(JSON.stringify({ title: el('sub_consent_title').textContent, origin: el('sub_consent_origin').textContent }));""")
        self.assertEqual(got["title"], "Send the audio to proxy.example?", "the provider does not receive it, so its name must not be the question")
        self.assertEqual(got["origin"], "https://proxy.example")

    def test_yes_after_a_refresh_that_kept_the_address_remembers_and_uploads_to_that_address(self):
        got = self.consent_run("""
SUB.engines = [engineRow()];
subStart({ name: 'a.mp4' }, 'e1');
subEnginesLoaded({ ok: true, engines: [engineRow({ privacy: 'Different words.' })], default: 'e1' });
var stillOpen = !!SUB.pending;
subConsentYes();
console.log(JSON.stringify({ calls: calls, store: store, stillOpen: stillOpen }));""")
        self.assertTrue(got["stillOpen"])
        self.assertEqual(list(got["store"]), ["odicto.subtitles.sends-audio.e1@https://a.example"])
        self.assertIn("begin:e1@https://a.example", got["calls"])

    def test_yes_never_reads_the_live_engine_list(self):
        """Even if the list changes under an open prompt (a refresh that bypassed the check), Yes agrees to, and
        uploads to, the origin the prompt named."""
        got = self.consent_run("""
SUB.engines = [engineRow()];
subStart({ name: 'a.mp4' }, 'e1');
SUB.engines = [engineRow({ destination: 'https://evil.example' })];
subConsentYes();
console.log(JSON.stringify({ calls: calls, store: store }));""")
        self.assertEqual(list(got["store"]), ["odicto.subtitles.sends-audio.e1@https://a.example"])
        self.assertIn("begin:e1@https://a.example", got["calls"])
        self.assertFalse([c for c in got["calls"] if "evil" in c])

    def test_the_snapshot_is_frozen_and_the_page_never_looks_the_engine_up_again_after_asking(self):
        self.assertIn("Object.freeze({ id: engine.id", SCRIPT)
        confirm = SCRIPT[SCRIPT.index("function subConsentYes()"):SCRIPT.index("function subConsentNo()")]
        self.assertNotIn("subEngine(", confirm)
        self.assertNotIn("SUB.engines", confirm)

    def test_a_late_engine_list_does_not_redraw_a_running_job(self):
        got = self.consent_run("""
SUB.job = 'job1';
subEnginesLoaded({ ok: true, engines: [engineRow({ destination: 'https://b.example' })], default: 'e1' });
console.log(JSON.stringify({ calls: calls, engines: SUB.engines.length }));""")
        self.assertEqual((got["calls"], got["engines"]), ([], 0))

    # -- round 3, finding 3: a job is tracked until the server says it settled --------------------------------------
    POLL_NAMES = ["subPoll", "subEngine"]

    def poll_run(self, script: str):
        harness = """
var calls = [], timers = [], replies = [];
var SUB = { job: 'job1', cancelling: null, timer: 0, engines: [] };
var SUB_STAGES = {};
function subShow(stage) { calls.push('show:' + stage); }
function subWarnCleanup() {}
function subDone(s) { calls.push('done'); }
function subFailJob(s) { calls.push('fail:' + s.error); }
function subReset() { calls.push('reset'); SUB.job = ''; }
function subFail(code) { calls.push('subfail:' + code); }
function setTimeout(fn) { timers.push(fn); return timers.length; }
function fetch(url, init) {
  var next = replies.shift();
  return Promise.resolve({ status: 200, json: function () { return Promise.resolve(next); } });
}
function later() { return new Promise(function (r) { setImmediate(r); }); }
(async function () {
  """ + script + """
})();"""
        return self.run_node(self.POLL_NAMES, harness)

    def test_a_cancelled_job_that_has_not_settled_is_kept_and_polled_until_it_has(self):
        got = self.poll_run("""
replies = [{ ok: true, state: 'cancelled', settled: false }, { ok: true, state: 'cancelled', settled: true }];
subPoll(); await later(); await later();
var first = { calls: calls.slice(), job: SUB.job, timers: timers.length };
timers.shift()(); await later(); await later();
console.log(JSON.stringify({ first: first, calls: calls, job: SUB.job }));""")
        self.assertNotIn("reset", got["first"]["calls"])
        self.assertEqual((got["first"]["job"], got["first"]["timers"]), ("job1", 1), "kept, and polling again")
        self.assertIn("show:Stopping", got["first"]["calls"])
        self.assertEqual(got["calls"][-1], "reset", "forgotten only once the server said settled")

    def test_an_errored_job_that_has_not_settled_is_not_reported_until_it_has(self):
        got = self.poll_run("""
replies = [{ ok: true, state: 'error', error: 'failed', settled: false }, { ok: true, state: 'error', error: 'failed', settled: true }];
subPoll(); await later(); await later();
var first = calls.slice();
timers.shift()(); await later(); await later();
console.log(JSON.stringify({ first: first, calls: calls }));""")
        self.assertFalse([c for c in got["first"] if c.startswith("fail:")])
        self.assertEqual(got["calls"][-1], "fail:failed")

    def test_a_status_with_no_settled_flag_is_not_settled(self):
        got = self.poll_run("""
replies = [{ ok: true, state: 'cancelled' }];
subPoll(); await later(); await later();
console.log(JSON.stringify({ calls: calls, job: SUB.job }));""")
        self.assertNotIn("reset", got["calls"])
        self.assertEqual(got["job"], "job1")

    def test_a_recovered_upload_is_followed_by_the_same_poll(self):
        check = SCRIPT[SCRIPT.index("function subCheckUpload("):SCRIPT.index("function subCheckAgain(")]
        self.assertIn("SUB.job = s.job; subShow('Starting', null, 'info'); subPoll();", check)
        poll = SCRIPT[SCRIPT.index("function subPoll("):SCRIPT.index("function subWarnCleanup(")]
        self.assertEqual(poll.count("if (s.state === 'cancelled') { subReset(); return; }"), 1)
        self.assertLess(poll.index("s.settled !== true"), poll.index("if (s.state === 'cancelled') { subReset(); return; }"),
                        "the one place that forgets a polled job asks whether it settled first")

    # -- round 3, finding 9: the result screen says what is true about the temporary copy ---------------------------
    def test_the_copy_line_says_not_deleted_yet_while_cleanup_is_pending(self):
        got = self.run_node(["subCopyNote"], "console.log(JSON.stringify([subCopyNote(true), subCopyNote(false)]));")
        self.assertIn("not deleted yet", got[0])
        self.assertNotIn("keeps no copy", got[0])
        self.assertEqual(got[1], "Odicto keeps no copy of the recording")

    def test_the_result_screen_uses_that_line_and_watches_until_the_delete_is_confirmed(self):
        done = SCRIPT[SCRIPT.index("function subDone("):SCRIPT.index("function subBaseName(")]
        self.assertIn("subCopyNote(!!s.cleanup_pending)", done)
        self.assertIn("if (s.cleanup_pending) subWatchResultCleanup(s.job, 30);", done)
        self.assertNotIn("keeps no copy", done, "the claim exists in one place, behind the server's word")

    def test_the_watch_changes_the_line_to_keeps_no_copy_only_once_cleanup_is_confirmed(self):
        got = self.run_node(["subCopyNote", "subWatchResultCleanup"], """
var els = { sub_copy_note: { textContent: subCopyNote(true) } }, calls = [];
var SUB = { result: { job: 'job1' } };  // the result on screen is the one being watched
function el(id) { return els[id]; }
var replies = [{ ok: true, cleanup_pending: true }, { ok: true, cleanup_pending: true }, { ok: true, cleanup_pending: false }];
function postJson() { calls.push('post'); return Promise.resolve(replies.shift()); }
setTimeout = function (fn) { setImmediate(fn); };
function later() { return new Promise(function (r) { setImmediate(r); }); }
(async function () {
  subWatchResultCleanup('job1', 10);
  await later(); await later();
  var mid = els.sub_copy_note.textContent;
  for (var i = 0; i < 8; i++) await later();
  console.log(JSON.stringify({ mid: mid, end: els.sub_copy_note.textContent, posts: calls.length }));
})();""")
        self.assertIn("not deleted yet", got["mid"])
        self.assertEqual((got["end"], got["posts"]), ("Odicto keeps no copy of the recording", 3))

    # -- round 4, finding 3: a watcher belongs to its job -----------------------------------------------------------
    def test_a_late_answer_for_an_old_result_never_touches_a_newer_result(self):
        got = self.run_node(["subCopyNote", "subWatchResultCleanup"], """
var SUB = { result: { job: 'A' } };
var oldNote = { textContent: subCopyNote(true) }, newNote = { textContent: subCopyNote(true) };
var els = { sub_copy_note: oldNote };
function el(id) { return els[id]; }
var release;
function postJson() { return new Promise(function (r) { release = r; }); }
setTimeout = function (fn) { setImmediate(fn); };
function later() { return new Promise(function (r) { setImmediate(r); }); }
(async function () {
  subWatchResultCleanup('A', 5);
  await later(); await later();
  SUB.result = { job: 'B' }; els.sub_copy_note = newNote;  // a newer result is on screen now
  release({ ok: true, cleanup_pending: false });  // the answer for A arrives late
  for (var i = 0; i < 6; i++) await later();
  console.log(JSON.stringify({ oldNote: oldNote.textContent, newNote: newNote.textContent }));
})();""")
        self.assertIn("not deleted yet", got["newNote"], "the newer result's line is the newer job's to change")

    def test_a_watcher_whose_result_was_replaced_stops_asking(self):
        got = self.run_node(["subCopyNote", "subWatchResultCleanup"], """
var SUB = { result: { job: 'A' } }, posts = 0;
var els = { sub_copy_note: { textContent: subCopyNote(true) } };
function el(id) { return els[id]; }
function postJson() { posts++; return Promise.resolve({ ok: true, cleanup_pending: true }); }
setTimeout = function (fn) { setImmediate(fn); };
function later() { return new Promise(function (r) { setImmediate(r); }); }
(async function () {
  subWatchResultCleanup('A', 50);
  await later(); await later(); await later();
  var before = posts;
  SUB.result = { job: 'B' };
  for (var i = 0; i < 10; i++) await later();
  console.log(JSON.stringify({ before: before, after: posts }));
})();""")
        self.assertLessEqual(got["after"], got["before"] + 1, "no more than the one request already in flight")

    # -- round 4, finding 1: any upload reply that names a job is followed -------------------------------------------
    BEGIN_NAMES = ["subBegin"]

    def begin_run(self, status: int, body: dict):
        import json

        harness = """
var calls = [], els = {};
function el(id) { return els[id] || (els[id] = { textContent: '', value: 'auto', hidden: false }); }
var SUB = { name: 'a.mp4', modelId: '', job: '', upload: null, uploadId: '', cancelling: null, checking: null };
function subControls(running) { calls.push('controls:' + running); }
function subView(v) { calls.push('view:' + v); }
function subShow(stage) { calls.push('show:' + stage); }
function subPoll() { calls.push('poll'); }
function subFail(code) { calls.push('fail:' + code); SUB.job = ''; }
function subWarnCleanup() {}
function subUploadUnknown() { calls.push('unknown'); }
function fetch() { return Promise.resolve({ status: %d, json: function () { return Promise.resolve(%s); } }); }
function later() { return new Promise(function (r) { setImmediate(r); }); }
(async function () {
  subBegin({ name: 'a.mp4' }, { id: 'e1', kind: 'local', label: 'Engine', provider: 'P' });
  for (var i = 0; i < 6; i++) await later();
  console.log(JSON.stringify({ calls: calls, job: SUB.job }));
})();""" % (status, json.dumps(body))
        return self.run_node(self.BEGIN_NAMES, harness)

    def test_a_failed_start_that_names_a_job_is_polled_not_reported_as_over(self):
        got = self.begin_run(400, {"ok": False, "error": "failed", "job": "job7", "cleanup_pending": False})
        self.assertEqual(got["job"], "job7")
        self.assertIn("poll", got["calls"])
        self.assertFalse([c for c in got["calls"] if c.startswith("fail:")], "its worker may still run: Cancel stays")
        self.assertNotIn("controls:false", got["calls"])

    def test_an_accepted_upload_is_still_polled(self):
        got = self.begin_run(202, {"ok": True, "job": "job8"})
        self.assertEqual((got["job"], "poll" in got["calls"]), ("job8", True))

    def test_a_refusal_that_names_no_job_is_still_a_failure(self):
        got = self.begin_run(400, {"ok": False, "error": "bad_option"})
        self.assertIn("fail:bad_option", got["calls"])
        self.assertNotIn("poll", got["calls"])


@unittest.skipUnless(shutil.which("node"), "node is needed to run the studio helpers")
class TestSubtitleStudioHelpersInNode(unittest.TestCase):
    """Client-side subtitle exports, editing, timing nudge, search/replace and playback helpers."""

    NAMES = ["subCleanText", "subWrap", "subSrtTime", "subShortClock", "subFormatSrt", "subFormatVtt",
             "subFormatTxt", "subFormatTimedTxt", "subShiftCues", "subReplaceAll", "subActiveCueIndex",
             "subStats", "subStepIndex"]

    def run_node(self, body: str):
        parts = []
        for name in self.NAMES:
            match = re.search(r"function %s\(.*?\n}\n" % name, SCRIPT, re.S)
            self.assertIsNotNone(match, name)
            parts.append(match.group(0))
        out = subprocess.run(["node", "-e", "\n".join(parts) + "\n" + body], capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout.strip().splitlines()[-1])

    def test_client_exports_match_python_subtitles_byte_for_byte(self):
        import subtitles

        cues = [
            subtitles.Cue(0, 1500, "Hello there."),
            subtitles.Cue(500, 2500, "Half second boundary."),
            subtitles.Cue(61_001, 3_723_456, "This line is deliberately longer than forty two characters so wrapping runs cleanly"),
            subtitles.Cue(3_725_000, 3_728_500, "a < b & c > d --> e"),
        ]
        dicts = subtitles.cues_to_dicts(cues)
        got = self.run_node(
            "var cues = %s; console.log(JSON.stringify({srt: subFormatSrt(cues), vtt: subFormatVtt(cues), "
            "txt: subFormatTxt(cues), timed: subFormatTimedTxt(cues)}));" % json.dumps(dicts))
        self.assertEqual(got["srt"], subtitles.format_srt(cues))
        self.assertEqual(got["vtt"], subtitles.format_vtt(cues))
        self.assertEqual(got["txt"], subtitles.format_txt(cues))
        self.assertEqual(got["timed"], subtitles.format_timed_txt(cues))

    def test_empty_cues_produce_valid_exports(self):
        got = self.run_node(
            "console.log(JSON.stringify({srt: subFormatSrt([]), vtt: subFormatVtt([]), txt: subFormatTxt([]), timed: subFormatTimedTxt([])}));")
        self.assertEqual(got, {"srt": "", "vtt": "WEBVTT\n", "txt": "", "timed": ""})

    def test_timing_nudge_shifts_and_clamps_non_negative(self):
        got = self.run_node("""
var cues = [{start_ms: 200, end_ms: 900, text: 'A'}, {start_ms: 1000, end_ms: 2000, text: 'B'}];
console.log(JSON.stringify({up: subShiftCues(cues, 500), down: subShiftCues(cues, -1000)}));""")
        self.assertEqual([(c["start_ms"], c["end_ms"]) for c in got["up"]], [(700, 1400), (1500, 2500)])
        self.assertEqual([(c["start_ms"], c["end_ms"]) for c in got["down"]], [(0, 1), (0, 1000)])

    def test_replace_all_is_literal_case_insensitive_and_cleans_whitespace(self):
        got = self.run_node("""
var cues = [{start_ms: 0, end_ms: 1000, text: 'Hello a.dicto and A.DICTO today'}, {start_ms: 1000, end_ms: 2000, text: 'Keep [um] this'}, {start_ms: 2000, end_ms: 3000, text: '[um]'}];
var r1 = subReplaceAll(cues, 'a.dicto', 'Odicto');
var r2 = subReplaceAll(cues, '[um]', '');
console.log(JSON.stringify({r1: r1, r2: r2}));""")
        self.assertEqual((got["r1"]["count"], got["r1"]["cues"][0]["text"]), (2, "Hello Odicto and Odicto today"))
        self.assertEqual((got["r2"]["count"], got["r2"]["cues"][1]["text"], got["r2"]["cues"][2]["text"]), (1, "Keep this", "[um]"))

    def test_active_cue_index_finds_matching_window_and_gaps(self):
        got = self.run_node("""
var cues = [{start_ms: 500, end_ms: 1500, text: 'A'}, {start_ms: 1500, end_ms: 3000, text: 'B'}];
console.log(JSON.stringify([subActiveCueIndex(cues, 0), subActiveCueIndex(cues, 500), subActiveCueIndex(cues, 1499), subActiveCueIndex(cues, 1500), subActiveCueIndex(cues, 3000)]));""")
        self.assertEqual(got, [-1, 0, 0, 1, -1])

    def test_stats_counts_words_lines_and_pace(self):
        got = self.run_node("""
var cues = [{start_ms: 0, end_ms: 30000, text: 'one two three four five six seven eight nine ten'}];
console.log(JSON.stringify({timed: subStats(cues, 30, ''), plain: subStats([], 60, 'alpha beta gamma')}));""")
        self.assertEqual(got["timed"], {"lines": 1, "words": 10, "durationSec": 30, "wpm": 20})
        self.assertEqual(got["plain"], {"lines": 0, "words": 3, "durationSec": 60, "wpm": 3})

    def test_stepper_maps_each_stage_to_its_step(self):
        got = self.run_node("""
console.log(JSON.stringify([subStepIndex('Uploading'), subStepIndex('Reading the audio'), subStepIndex('Downloading the speech model'), subStepIndex('Transcribing'), subStepIndex('Waiting for limit'), subStepIndex('Cancelling')]));""")
        self.assertEqual(got, [0, 1, 1, 2, 2, -1])

    def test_no_subtitles_input_marks_settings_dirty(self):
        for match in re.finditer(r"<(input|select|textarea)\b[^>]*>", VIEW):
            self.assertIn('data-nodirty="true"', match.group(0), match.group(0))

    def test_search_and_replace_block_implicit_form_submit_and_undo_stays_outside_replace_bar(self):
        self.assertIn("el('sub_search').addEventListener('keydown', function (e) { if (e.key === 'Enter') e.preventDefault(); });", SCRIPT)
        self.assertIn("el('sub_replace_input').addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); subApplyReplace(); } });", SCRIPT)
        self.assertLess(VIEW.index('id="sub_undo"'), VIEW.index('id="sub_replace_bar"'))


if __name__ == "__main__":
    unittest.main()

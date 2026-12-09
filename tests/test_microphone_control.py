"""Preferred microphone selection, hijack immunity, live mic health, and Setup F9 editor.

Fakes only: no real audio devices, network, or keyboard hooks.
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import config  # noqa: E402
import indicator  # noqa: E402
import recorder  # noqa: E402
import setup_web  # noqa: E402
from config import Config  # noqa: E402
from recorder import AudioRecorder, list_input_devices, resolve_input_device  # noqa: E402
from tests.test_setup_appearance import _Roots  # noqa: E402


_HOSTAPIS = [
    {"name": "MME"},
    {"name": "Windows DirectSound"},
    {"name": "Windows WASAPI"},
]

_DEVICES = [
    {"index": 0, "name": "Microsoft Sound Mapper - Input", "hostapi": 0, "max_input_channels": 2},
    {"index": 1, "name": "Microphone (ZV-E10)", "hostapi": 0, "max_input_channels": 2},
    {"index": 2, "name": "Microphone (Yeti Stereo Microph", "hostapi": 0, "max_input_channels": 2},
    {"index": 3, "name": "Microphone Array (Realtek(R) Au", "hostapi": 0, "max_input_channels": 4},
    {"index": 4, "name": "Speakers (Realtek)", "hostapi": 0, "max_input_channels": 0},
    {"index": 5, "name": "Primary Sound Capture Driver", "hostapi": 1, "max_input_channels": 2},
    {"index": 6, "name": "Microphone (ZV-E10)", "hostapi": 1, "max_input_channels": 2},
    {"index": 7, "name": "Microphone (Yeti Stereo Microphone)", "hostapi": 1, "max_input_channels": 2},
    {"index": 8, "name": "Microphone (Yeti Stereo Microphone)", "hostapi": 2, "max_input_channels": 2},
]


def _fake_sd_query_devices(device=None, kind=None):
    if kind == "input":
        return dict(_DEVICES[1])  # ZV-E10 hijacked Windows default
    if device is None:
        return [dict(d) for d in _DEVICES]
    return dict(_DEVICES[int(device)])


def _fake_sd_query_hostapis(index=None):
    if index is None:
        return [dict(h) for h in _HOSTAPIS]
    return dict(_HOSTAPIS[int(index)])


class _FakeStream:
    def __init__(self, device=None, **_kwargs):
        self.device = 1 if device is None else device
        self.started = False
        self.closed = False

    def start(self):
        self.started = True

    def abort(self):
        pass

    def close(self, ignore_errors=True):
        self.closed = True


class TestMicrophoneDiscoveryAndResolution(unittest.TestCase):
    def _patch_sd(self):
        fake_default = MagicMock()
        fake_default.device = [1, 4]
        return (
            patch.object(recorder.sd, "query_devices", side_effect=_fake_sd_query_devices),
            patch.object(recorder.sd, "query_hostapis", side_effect=_fake_sd_query_hostapis),
            patch.object(recorder.sd, "default", fake_default),
        )

    def test_list_input_devices_shows_full_names_and_dedupes_on_default_host_api(self):
        p1, p2, p3 = self._patch_sd()
        with p1, p2, p3:
            rows = list_input_devices()
        # MME cuts the Yeti name at 31 characters; the picker shows the full
        # name from WASAPI. The Realtek cut has no longer match, so it stays.
        self.assertEqual([r["name"] for r in rows], [
            "Microphone (ZV-E10)",
            "Microphone (Yeti Stereo Microphone)",
            "Microphone Array (Realtek(R) Au",
        ])
        self.assertEqual([r["index"] for r in rows], [1, 2, 3])
        self.assertEqual([r["default"] for r in rows], [True, False, False])
        self.assertTrue(all(r["host_api"] == "MME" for r in rows))

    def test_list_input_devices_keeps_cut_name_when_two_longer_matches_tie(self):
        devices = [
            {"index": 2, "name": "Microphone (Yeti Stereo Microph", "hostapi": 0, "max_input_channels": 2},
            {"index": 7, "name": "Microphone (Yeti Stereo Microphone) A", "hostapi": 2, "max_input_channels": 2},
            {"index": 8, "name": "Microphone (Yeti Stereo Microphone) B", "hostapi": 2, "max_input_channels": 2},
        ]

        def query_devices(device=None, kind=None):
            if kind == "input":
                return dict(devices[0])
            if device is None:
                return [dict(d) for d in devices]
            return dict(devices[int(device)])

        fake_default = MagicMock()
        fake_default.device = [0, 4]
        with patch.object(recorder.sd, "query_devices", side_effect=query_devices), \
                patch.object(recorder.sd, "query_hostapis", side_effect=_fake_sd_query_hostapis), \
                patch.object(recorder.sd, "default", fake_default):
            rows = list_input_devices()
        # Two different full names on the same preferred API: never guess.
        self.assertEqual([r["name"] for r in rows], ["Microphone (Yeti Stereo Microph"])

    def test_short_complete_name_never_takes_a_longer_microphone(self):
        # A is complete at 29 characters and starts B's name; B's MME name is cut at 31.
        devices = [
            {"index": 0, "name": "Microphone (USB Audio Device)", "hostapi": 0, "max_input_channels": 1},
            {"index": 1, "name": "Microphone (USB Audio Device) ", "hostapi": 0, "max_input_channels": 1},
            {"index": 2, "name": "Microphone (USB Audio Device)", "hostapi": 2, "max_input_channels": 1},
            {"index": 3, "name": "Microphone (USB Audio Device) Rear", "hostapi": 2, "max_input_channels": 1},
        ]
        self.assertEqual(len(devices[1]["name"]), 30)
        devices[1]["name"] = "Microphone (USB Audio Device) R"

        def query_devices(device=None, kind=None):
            if kind == "input":
                return dict(devices[0])
            if device is None:
                return [dict(d) for d in devices]
            return dict(devices[int(device)])

        fake_default = MagicMock()
        fake_default.device = [0, 4]
        with patch.object(recorder.sd, "query_devices", side_effect=query_devices), \
                patch.object(recorder.sd, "query_hostapis", side_effect=_fake_sd_query_hostapis), \
                patch.object(recorder.sd, "default", fake_default):
            rows = list_input_devices()
            back = resolve_input_device("Microphone (USB Audio Device) Rear")
        self.assertEqual([(r["index"], r["name"]) for r in rows],
                         [(0, "Microphone (USB Audio Device)"), (1, "Microphone (USB Audio Device) Rear")])
        self.assertEqual(back[0], 1, "the saved full name must open the Rear microphone, not the short one")

    def test_list_input_devices_expands_a_cut_that_ended_in_a_space(self):
        devices = [
            {"index": 0, "name": "Headset Microphone (Jabra Link ", "hostapi": 0, "max_input_channels": 1},
            {"index": 1, "name": "Headset Microphone (Jabra Link 380)", "hostapi": 2, "max_input_channels": 1},
        ]

        def query_devices(device=None, kind=None):
            if kind == "input":
                return dict(devices[0])
            if device is None:
                return [dict(d) for d in devices]
            return dict(devices[int(device)])

        fake_default = MagicMock()
        fake_default.device = [0, 4]
        with patch.object(recorder.sd, "query_devices", side_effect=query_devices), \
                patch.object(recorder.sd, "query_hostapis", side_effect=_fake_sd_query_hostapis), \
                patch.object(recorder.sd, "default", fake_default):
            rows = list_input_devices()
        self.assertEqual([r["name"] for r in rows], ["Headset Microphone (Jabra Link 380)"])

    def test_list_input_devices_never_raises_when_portaudio_fails(self):
        with patch.object(recorder.sd, "query_devices", side_effect=RuntimeError("no audio")):
            self.assertEqual(list_input_devices(), [])

    def test_resolve_input_device_matches_exact_and_mme_truncated_names(self):
        p1, p2, p3 = self._patch_sd()
        with p1, p2, p3:
            self.assertEqual(resolve_input_device("Microphone (Yeti Stereo Microph"), (2, "Microphone (Yeti Stereo Microph"))
            # Full WASAPI/DirectSound name still resolves to MME's 31-char truncated device!
            self.assertEqual(resolve_input_device("Microphone (Yeti Stereo Microphone)"), (2, "Microphone (Yeti Stereo Microph"))
            # Unambiguous substring match works too.
            self.assertEqual(resolve_input_device("Yeti Stereo"), (2, "Microphone (Yeti Stereo Microph"))
            # Ambiguous substring ("Microphone") returns None instead of guessing wrong.
            self.assertIsNone(resolve_input_device("Microphone"))
            # Unplugged device returns None.
            self.assertIsNone(resolve_input_device("Shure MV7"))
            self.assertIsNone(resolve_input_device(""))

    def test_resolve_input_device_maps_saved_full_name_back_to_the_mme_device(self):
        # A saved full name (the picker now lists full names) must still open
        # the MME device the stream layer uses.
        p1, p2, p3 = self._patch_sd()
        with p1, p2, p3:
            self.assertEqual(resolve_input_device("Microphone (Yeti Stereo Microphone)"),
                             (2, "Microphone (Yeti Stereo Microph"))


class TestPreferredMicrophoneRecorder(unittest.TestCase):
    def test_recorder_locks_onto_preferred_mic_even_when_default_is_hijacked(self):
        opened = []

        def make_stream(**kwargs):
            s = _FakeStream(**kwargs)
            opened.append(kwargs.get("device"))
            return s

        fake_default = MagicMock()
        fake_default.device = [1, 4]
        with patch.object(recorder.sd, "query_devices", side_effect=_fake_sd_query_devices), \
                patch.object(recorder.sd, "query_hostapis", side_effect=_fake_sd_query_hostapis), \
                patch.object(recorder.sd, "default", fake_default), \
                patch.object(recorder.sd, "InputStream", side_effect=make_stream):
            rec = AudioRecorder(input_device="Microphone (Yeti Stereo Microph")
        self.assertEqual(opened, [2])
        # The heartbeat reports the full name, not MME's 31-character cut.
        self.assertEqual(rec.active_device_name(), "Microphone (Yeti Stereo Microphone)")
        snap = rec.health_snapshot()
        self.assertEqual(snap["preferred_device"], "Microphone (Yeti Stereo Microph")
        self.assertFalse(snap["device_fallback"])
        rec.close()

    def test_recorder_falls_back_gracefully_when_preferred_mic_is_unplugged(self):
        opened = []

        def make_stream(**kwargs):
            s = _FakeStream(**kwargs)
            opened.append(kwargs.get("device"))
            return s

        fake_default = MagicMock()
        fake_default.device = [1, 4]
        with patch.object(recorder.sd, "query_devices", side_effect=_fake_sd_query_devices), \
                patch.object(recorder.sd, "query_hostapis", side_effect=_fake_sd_query_hostapis), \
                patch.object(recorder.sd, "default", fake_default), \
                patch.object(recorder.sd, "InputStream", side_effect=make_stream):
            rec = AudioRecorder(input_device="Shure MV7")
        self.assertEqual(opened, [None])
        snap = rec.health_snapshot()
        self.assertEqual(snap["preferred_device"], "Shure MV7")
        self.assertTrue(snap["device_fallback"])
        rec.close()

    def test_recorder_falls_back_when_preferred_mic_fails_to_open(self):
        opened = []

        def make_stream(**kwargs):
            dev = kwargs.get("device")
            opened.append(dev)
            if dev == 2:
                raise OSError("device busy")
            return _FakeStream(**kwargs)

        fake_default = MagicMock()
        fake_default.device = [1, 4]
        with patch.object(recorder.sd, "query_devices", side_effect=_fake_sd_query_devices), \
                patch.object(recorder.sd, "query_hostapis", side_effect=_fake_sd_query_hostapis), \
                patch.object(recorder.sd, "default", fake_default), \
                patch.object(recorder.sd, "InputStream", side_effect=make_stream):
            rec = AudioRecorder(input_device="Microphone (Yeti Stereo Microph")
        self.assertIn(2, opened)
        self.assertIn(None, opened)
        self.assertTrue(rec.health_snapshot()["device_fallback"])
        self.assertEqual(rec.active_device_name(), "Microphone (ZV-E10)")
        rec.close()


class TestTrayTooltipMic(unittest.TestCase):
    def test_tooltip_shows_active_mic_on_second_line_and_truncates_long_names(self):
        with patch.object(Config, "effective_stt_provider", return_value="groq"), \
                patch.object(Config, "LLM_PROVIDER", "gemini"):
            self.assertEqual(indicator.tray_tooltip(), "Odicto · Groq speech · Gemini AI")
            self.assertEqual(
                indicator.tray_tooltip("Microphone (Yeti Stereo Microph"),
                "Odicto · Groq speech · Gemini AI\nMic: Microphone (Yeti Stereo Microph",
            )
            long_name = "A" * 80
            tip = indicator.tray_tooltip(long_name)
            self.assertTrue(tip.startswith("Odicto · Groq speech · Gemini AI\nMic: "))
            mic_line = tip.split("\nMic: ", 1)[1]
            self.assertLessEqual(len(mic_line), 48)
            self.assertTrue(mic_line.endswith("…"))


class TestSetupAudioDevicesAndRecoveryKey(_Roots):
    def test_audio_devices_payload_flags_low_signal_and_fallback_from_fresh_heartbeat(self):
        self._write_env({"AUDIO_INPUT_DEVICE": "Microphone (Yeti Stereo Microph"})
        health_path = os.path.join(os.path.dirname(setup_web.ENV_PATH), "dictation-health.json")
        with open(health_path, "w", encoding="utf-8") as handle:
            json.dump({
                "updated_at": time.time(),
                "microphone": {
                    "closed": False,
                    "callback_count": 200,
                    "input_peak": 3.1e-05,
                    "device": {"name": "Microphone (ZV-E10)"},
                    "device_fallback": True,
                },
            }, handle)
        fake_list = [{"index": 1, "name": "Microphone (ZV-E10)", "host_api": "MME", "default": True}]
        with patch.object(recorder, "list_input_devices", return_value=fake_list):
            payload = setup_web.audio_devices_payload()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["selected"], "Microphone (Yeti Stereo Microph")
        self.assertEqual(payload["active_device"], "Microphone (ZV-E10)")
        self.assertTrue(payload["signal_low"])
        self.assertTrue(payload["device_fallback"])
        self.assertEqual(len(payload["devices"]), 1)

    def _payload_with_fake_portaudio(self, saved: str) -> dict:
        self._write_env({"AUDIO_INPUT_DEVICE": saved})
        fake_default = MagicMock()
        fake_default.device = [1, 4]
        with patch.object(recorder.sd, "query_devices", side_effect=_fake_sd_query_devices), \
                patch.object(recorder.sd, "query_hostapis", side_effect=_fake_sd_query_hostapis), \
                patch.object(recorder.sd, "default", fake_default):
            return setup_web.audio_devices_payload()

    def test_audio_devices_payload_selected_match_expands_a_saved_truncated_name(self):
        payload = self._payload_with_fake_portaudio("Microphone (Yeti Stereo Microph")
        self.assertEqual(payload["selected"], "Microphone (Yeti Stereo Microph")
        self.assertEqual(payload["selected_match"], "Microphone (Yeti Stereo Microphone)")

    def test_audio_devices_payload_selected_match_follows_the_recorder_resolver(self):
        # Dictation resolves a unique substring, so the page must not call that device disconnected.
        payload = self._payload_with_fake_portaudio("Yeti Stereo")
        self.assertEqual(payload["selected_match"], "Microphone (Yeti Stereo Microphone)")

    def test_audio_devices_payload_selected_match_blank_when_not_connected(self):
        payload = self._payload_with_fake_portaudio("Headset (WH-1000XM4)")
        self.assertEqual(payload["selected_match"], "")

    def test_audio_devices_payload_ignores_stale_heartbeat(self):
        self._write_env({})
        health_path = os.path.join(os.path.dirname(setup_web.ENV_PATH), "dictation-health.json")
        with open(health_path, "w", encoding="utf-8") as handle:
            json.dump({
                "updated_at": time.time() - 60.0,
                "microphone": {"closed": False, "callback_count": 50, "input_peak": 0.0,
                               "device": {"name": "Old Mic"}},
            }, handle)
        with patch.object(recorder, "list_input_devices", return_value=[]):
            payload = setup_web.audio_devices_payload()
        self.assertEqual(payload["active_device"], "")
        self.assertFalse(payload["signal_low"])

    def test_audio_devices_route_requires_token_and_returns_no_store_json(self):
        self._write_env({})
        server = setup_web._SetupServer(("127.0.0.1", 0), setup_web._Handler)
        server.odicto_token = "test-secret-token"
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{port}/audio/devices"
            req_bad = urllib.request.Request(url, data=b"", method="POST")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_bad, timeout=5)
            self.assertEqual(ctx.exception.code, 403)

            with patch.object(recorder, "list_input_devices", return_value=[
                {"index": 2, "name": "Yeti", "host_api": "MME", "default": True}
            ]):
                req_ok = urllib.request.Request(
                    url,
                    data=b"",
                    headers={"X-Odicto-Token": "test-secret-token"},
                    method="POST",
                )
                with urllib.request.urlopen(req_ok, timeout=5) as resp:
                    self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
                    body = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(body["ok"])
            self.assertEqual(body["devices"][0]["name"], "Yeti")
        finally:
            server.shutdown()
            server.server_close()

    def test_setup_page_renders_mic_select_and_recover_hotkey_and_validates_on_save(self):
        self._write_env({"AUDIO_INPUT_DEVICE": "Microphone (Yeti)", "RECOVER_HOTKEY": "f10"})
        page = setup_web._page()
        self.assertIn('id="AUDIO_INPUT_DEVICE"', page)
        self.assertIn('<option value="Microphone (Yeti)" selected>Microphone (Yeti)</option>', page)
        self.assertIn('id="RECOVER_HOTKEY" value="f10"', page)

        # Switching back to system default ("") clears AUDIO_INPUT_DEVICE cleanly.
        setup_web.merge_env({"AUDIO_INPUT_DEVICE": "", "RECOVER_HOTKEY": ""})
        saved = setup_web.read_env()
        self.assertEqual(saved.get("AUDIO_INPUT_DEVICE"), "")
        self.assertEqual(saved.get("RECOVER_HOTKEY"), "")

    def test_validate_recover_hotkey_rejects_typing_keys_and_conflicts(self):
        Config.validate_recover_hotkey("", "ctrl+grave")
        Config.validate_recover_hotkey("f9", "ctrl+grave", "f7", "f8")
        Config.validate_recover_hotkey("ctrl+alt+r", "ctrl+grave", "f7", "f8")
        with self.assertRaises(ValueError):
            Config.validate_recover_hotkey("a", "ctrl+grave")
        with self.assertRaises(ValueError):
            Config.validate_recover_hotkey("f7", "ctrl+grave", "f7")


if __name__ == "__main__":
    unittest.main()

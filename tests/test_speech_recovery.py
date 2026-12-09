"""Speech kept in RAM after every speech service failed (app/speech_recovery.py)."""

import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import speech_recovery  # noqa: E402
from speech_recovery import SpeechKeeper  # noqa: E402

AUDIO = np.zeros(1600, dtype=np.float32)


class TestSpeechKeeper(unittest.TestCase):
    def setUp(self):
        self.keeper = SpeechKeeper()

    def test_keep_and_claim_newest_returns_latest_capture(self):
        older = self.keeper.keep(AUDIO, now=0.0, seq=1)
        newer = self.keeper.keep(AUDIO, now=5.0, seq=2)
        item, busy = self.keeper.claim_newest(now=6.0)
        self.assertIs(item, newer)
        self.assertFalse(busy)
        self.assertTrue(newer.claimed)
        self.assertFalse(older.claimed)

    def test_claimed_newest_reports_busy_instead_of_skipping_to_older(self):
        self.keeper.keep(AUDIO, now=0.0, seq=1)
        newer = self.keeper.keep(AUDIO, now=5.0, seq=2)
        item, busy = self.keeper.claim_newest(now=6.0)
        self.assertIs(item, newer)
        self.assertFalse(busy)
        second, busy = self.keeper.claim_newest(now=6.0)
        self.assertIsNone(second)
        self.assertTrue(busy)

    def test_min_seq_skips_older_kept_capture_even_when_claimed(self):
        older = self.keeper.keep(AUDIO, now=0.0, seq=1)
        self.keeper.claim_newest(now=1.0)
        item, busy = self.keeper.claim_newest(now=2.0, min_seq=2)
        self.assertIsNone(item)
        self.assertFalse(busy)
        self.keeper.release(older, now=2.0)
        item, busy = self.keeper.claim_newest(now=2.0, min_seq=2)
        self.assertIsNone(item)
        self.assertFalse(busy)

    def test_kept_speech_expires_and_frees_its_audio(self):
        item = self.keeper.keep(AUDIO, now=0.0, seq=1)
        got, busy = self.keeper.claim_newest(now=speech_recovery.KEEP_SECONDS)
        self.assertIsNone(got)
        self.assertFalse(busy)
        self.assertEqual(len(self.keeper), 0)
        self.assertEqual(self.keeper.count(speech_recovery.KEEP_SECONDS), 0)
        self.assertIsNone(item.audio)

    def test_claimed_speech_cannot_be_consumed_after_ten_minute_limit(self):
        item = self.keeper.keep(AUDIO, now=0.0, seq=1)
        got, _ = self.keeper.claim_newest(now=speech_recovery.KEEP_SECONDS - 1.0)
        self.assertIs(got, item)
        self.assertEqual(self.keeper.remaining(item, speech_recovery.KEEP_SECONDS), 0.0)
        self.assertEqual(self.keeper.count(speech_recovery.KEEP_SECONDS), 0)
        self.assertFalse(self.keeper.consume(item, speech_recovery.KEEP_SECONDS))
        self.assertEqual(len(self.keeper), 0)
        self.assertIsNone(item.audio)

    def test_release_drops_an_item_that_expired_while_claimed(self):
        item = self.keeper.keep(AUDIO, now=0.0, seq=1)
        self.keeper.claim_newest(now=1.0)
        self.keeper.release(item, now=speech_recovery.KEEP_SECONDS + 1.0)
        self.assertEqual(len(self.keeper), 0)
        self.assertIsNone(item.audio)

    def test_expired_claimed_item_does_not_report_busy(self):
        self.keeper.keep(AUDIO, now=0.0, seq=1)
        self.keeper.claim_newest(now=1.0)
        item, busy = self.keeper.claim_newest(now=speech_recovery.KEEP_SECONDS + 1.0)
        self.assertIsNone(item)
        self.assertFalse(busy)

    def test_consume_returns_true_once_and_frees_audio(self):
        item = self.keeper.keep(AUDIO, now=0.0, seq=1)
        self.keeper.claim_newest(now=1.0)
        self.assertTrue(self.keeper.consume(item, now=2.0))
        self.assertEqual(len(self.keeper), 0)
        self.assertIsNone(item.audio)
        self.assertFalse(self.keeper.consume(item, now=2.0))

    def test_oldest_items_give_way_when_the_store_is_full(self):
        items = [self.keeper.keep(AUDIO, now=float(i), seq=i + 1)
                 for i in range(speech_recovery.MAX_KEPT + 1)]
        self.assertEqual(len(self.keeper), speech_recovery.MAX_KEPT)
        self.assertIsNone(items[0].audio)
        self.assertEqual(self.keeper.newest_seq(10.0), speech_recovery.MAX_KEPT + 1)

    def test_newest_seq_sees_claimed_capture(self):
        self.keeper.keep(AUDIO, now=0.0, seq=4)
        self.keeper.claim_newest(now=1.0)
        self.assertEqual(self.keeper.newest_seq(now=2.0), 4)

    def test_a_cleared_item_cannot_be_consumed(self):
        item = self.keeper.keep(AUDIO, now=0.0, seq=1)
        self.keeper.claim_newest(now=1.0)
        self.keeper.clear()
        self.assertFalse(self.keeper.consume(item, now=2.0))
        self.assertEqual(self.keeper.remaining(item, now=2.0), 0.0)

    def test_clear_drops_everything(self):
        item = self.keeper.keep(AUDIO, now=0.0, seq=1)
        self.keeper.clear()
        self.assertEqual(len(self.keeper), 0)
        self.assertIsNone(item.audio)

    def test_remaining_reports_seconds_until_expiry(self):
        item = self.keeper.keep(AUDIO, now=10.0, seq=1)
        self.assertEqual(self.keeper.remaining(item, now=110.0), speech_recovery.KEEP_SECONDS - 100.0)
        self.assertEqual(self.keeper.remaining(item, now=10.0 + speech_recovery.KEEP_SECONDS), 0.0)


if __name__ == "__main__":
    unittest.main()

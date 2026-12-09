"""Subtitle cues from Whisper segments, and the SRT, WebVTT and plain-text exports."""

from __future__ import annotations

import unittest

import subtitles
from subtitles import Cue, Segment, Word


def _words(*items):
    return [Word(start, end, text) for start, end, text in items]


def _segment(words, start=None, end=None, text=None):
    start = words[0].start if start is None else start
    end = words[-1].end if end is None else end
    text = "".join(w.text for w in words) if text is None else text
    return Segment(start, end, text, tuple(words))


class TestBuildCues(unittest.TestCase):
    def test_a_short_sentence_is_one_cue_with_word_times(self):
        cues = subtitles.build_cues([_segment(_words((0.5, 0.9, " Hello"), (1.0, 1.4, " world.")))])
        self.assertEqual(cues, [Cue(500, 1400, "Hello world.")])

    def test_a_long_pause_starts_a_new_cue(self):
        words = _words((0.0, 0.4, " One"), (0.5, 0.9, " two"), (2.0, 2.4, " three"), (2.5, 2.9, " four"))
        cues = subtitles.build_cues([_segment(words)])
        self.assertEqual([c.text for c in cues], ["One two", "three four"])
        self.assertEqual((cues[0].end_ms, cues[1].start_ms), (900, 2000), "the gap stays")

    def test_a_sentence_end_closes_the_cue_once_it_lasts_long_enough(self):
        words = _words((0.0, 0.6, " First"), (0.6, 1.3, " sentence."), (1.4, 1.8, " Second"), (1.8, 2.4, " one."))
        cues = subtitles.build_cues([_segment(words)])
        self.assertEqual([c.text for c in cues], ["First sentence.", "Second one."])

    def test_no_cue_is_longer_than_the_duration_limit(self):
        words = [Word(i * 0.5, i * 0.5 + 0.45, " w%d" % i) for i in range(40)]
        cues = subtitles.build_cues([_segment(words)])
        self.assertGreater(len(cues), 1)
        for cue in cues:
            self.assertLessEqual(cue.end_ms - cue.start_ms, subtitles.MAX_CUE_SECONDS * 1000)

    def test_no_cue_has_more_than_two_lines_of_the_line_limit(self):
        words = [Word(i * 0.2, i * 0.2 + 0.18, " word%d" % i) for i in range(60)]
        cues = subtitles.build_cues([_segment(words)])
        for block in subtitles.format_srt(cues).strip().split("\n\n"):
            lines = block.split("\n")[2:]
            self.assertLessEqual(len(lines), 2, block)
            for line in lines:
                self.assertLessEqual(len(line), subtitles.MAX_LINE_CHARS, block)

    def test_a_cue_over_one_line_wraps_into_two_balanced_lines_on_screen(self):
        text = " This sentence is long enough that it needs two lines on screen"
        words = [Word(i * 0.25, i * 0.25 + 0.2, " " + w) for i, w in enumerate(text.split())]
        cues = subtitles.build_cues([_segment(words)])
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].text, text.strip(), "the cue keeps the line as spoken")
        top, bottom = subtitles.format_vtt(cues).strip().split("\n")[-2:]
        self.assertLess(abs(len(top) - len(bottom)), 12)
        self.assertEqual(" ".join([top, bottom]), text.strip())

    def test_text_without_spaces_wraps_by_character_on_screen_only(self):
        chars = "这是一个没有空格的很长的中文句子需要被分成两行来显示在屏幕上面才可以吧对吧好的嗯嗯"
        words = [Word(i * 0.1, i * 0.1 + 0.09, ch) for i, ch in enumerate(chars)]
        cues = subtitles.build_cues([_segment(words)])
        self.assertEqual("".join(c.text for c in cues), chars)
        self.assertEqual(subtitles.format_txt(cues).replace("\n", ""), chars, "no space is added inside the text")
        for block in subtitles.format_srt(cues).strip().split("\n\n"):
            for line in block.split("\n")[2:]:
                self.assertLessEqual(len(line), subtitles.MAX_LINE_CHARS)

    def test_a_long_word_is_not_split_in_the_text_file(self):
        url = "https://example.com/" + "a" * 50
        cues = subtitles.build_cues([Segment(0.0, 2.0, " see " + url, ())])
        self.assertIn(url, subtitles.format_txt(cues).replace("\n", ""))

    def test_a_long_word_from_whisper_stays_in_one_cue(self):
        url = "https://example.com/" + "b" * 80
        cues = subtitles.build_cues([_segment(_words((0.0, 0.5, " see"), (0.6, 2.0, " " + url)))])
        self.assertIn(url, subtitles.format_txt(cues).split("\n"))
        for block in subtitles.format_srt(cues).strip().split("\n\n"):
            for line in block.split("\n")[2:]:
                self.assertLessEqual(len(line), subtitles.MAX_LINE_CHARS)

    def test_a_long_address_in_a_segment_without_word_times_stays_whole(self):
        url = "https://example.com/" + "c" * 80
        cues = subtitles.build_cues([Segment(0.0, 3.0, " " + url, ())])
        self.assertEqual(subtitles.format_txt(cues), url + "\n")

    def test_one_stretched_word_still_leaves_the_screen_in_time(self):
        cues = subtitles.build_cues([_segment(_words((1.0, 10.0, " Hello")))])
        self.assertEqual(cues, [Cue(1000, 1000 + int(subtitles.MAX_CUE_SECONDS * 1000), "Hello")])

    def test_a_segment_without_word_times_keeps_its_own_times(self):
        cues = subtitles.build_cues([Segment(3.0, 5.5, " No word times here.", ())])
        self.assertEqual(cues, [Cue(3000, 5500, "No word times here.")])

    def test_a_long_segment_without_word_times_is_split_with_interpolated_times(self):
        text = " " + " ".join("word%d" % i for i in range(40))
        cues = subtitles.build_cues([Segment(10.0, 30.0, text, ())])
        self.assertGreater(len(cues), 1)
        self.assertEqual(cues[0].start_ms, 10000)
        self.assertEqual(cues[-1].end_ms, 30000)
        self.assertEqual(" ".join(c.text for c in cues), text.strip())

    def test_cues_are_ordered_never_overlap_and_always_last(self):
        segments = [
            _segment(_words((1.0, 2.0, " A"))),
            _segment(_words((1.8, 2.5, " B"))),
            _segment(_words((2.5, 2.5, " C"))),
        ]
        cues = subtitles.build_cues(segments)
        for cue in cues:
            self.assertGreater(cue.end_ms, cue.start_ms)
        for before, after in zip(cues, cues[1:]):
            self.assertLessEqual(before.end_ms, after.start_ms)

    def test_blank_words_and_segments_make_no_cue(self):
        self.assertEqual(subtitles.build_cues([Segment(0.0, 1.0, "   ", ())]), [])
        self.assertEqual(subtitles.build_cues([]), [])

    def test_control_characters_are_removed(self):
        cues = subtitles.build_cues([Segment(0.0, 1.0, " bad\x00\x1b text\r", ())])
        self.assertEqual(cues[0].text, "bad text")


def _ws(text):
    return "".join(text.split())


class TestCueTextIsTheSegmentsOwn(unittest.TestCase):
    """Round 4, finding 4: word times choose WHEN a cue starts and ends; the text and its spacing come from the
    segment, so symbols and numbers are never pulled apart by a provider that lists them as separate words."""

    def _check(self, segments, expected_text):
        cues = subtitles.build_cues(segments)
        self.assertEqual(_ws("".join(c.text for c in cues)), _ws(expected_text))
        return cues

    def test_a_price_listed_as_separate_words_keeps_its_own_spacing(self):
        words = _words((0.0, 0.2, " Pay"), (0.2, 0.4, " $"), (0.4, 0.6, " 10"), (0.6, 0.7, " ."), (0.7, 0.9, " 50"),
                       (0.9, 1.2, " now."))
        cues = self._check([Segment(0.0, 1.2, "Pay $10.50 now.", tuple(words))], "Pay $10.50 now.")
        self.assertEqual([c.text for c in cues], ["Pay $10.50 now."])

    def test_a_cue_never_ends_inside_a_number_even_at_a_dot_and_a_pause(self):
        words = _words((0.0, 0.5, " Pay"), (0.5, 1.0, " $"), (1.0, 1.4, " 10"), (1.4, 1.5, " ."), (3.0, 3.4, " 50"),
                       (3.4, 3.9, " now."))
        cues = self._check([Segment(0.0, 3.9, "Pay $10.50 now.", tuple(words))], "Pay $10.50 now.")
        for cue in cues:
            self.assertNotIn(cue.text[-1:], ("$",))
            self.assertFalse(cue.text.endswith("10."), cue.text)
            self.assertFalse(cue.text.startswith("50"), cue.text)

    def test_a_cue_may_still_end_between_words_at_a_pause(self):
        words = _words((0.0, 0.4, " Pay"), (0.5, 0.8, " $"), (0.8, 1.0, " 10"), (3.0, 3.4, " now."))
        cues = self._check([Segment(0.0, 3.4, "Pay $10 now.", tuple(words))], "Pay $10 now.")
        self.assertEqual([c.text for c in cues], ["Pay $10", "now."])

    def test_chinese_with_one_word_per_character_keeps_its_text_and_can_still_be_cut_anywhere(self):
        text = "你好，世界。再见。" + "很长的句子" * 20
        words = [Word(i * 0.4, i * 0.4 + 0.35, ch) for i, ch in enumerate(text)]
        cues = self._check([Segment(0.0, len(text) * 0.4, text, tuple(words))], text)
        self.assertGreater(len(cues), 2)
        self.assertEqual("".join(c.text for c in cues), text, "no space is added inside the text")

    def test_a_normal_english_sentence_is_unchanged(self):
        text = "The quick brown fox jumps over the lazy dog, and then it sleeps."
        words = [Word(i * 0.3, i * 0.3 + 0.25, " " + w) for i, w in enumerate(text.split())]
        cues = self._check([Segment(0.0, len(words) * 0.3, text, tuple(words))], text)
        self.assertEqual(" ".join(c.text for c in cues), text)

    def test_segments_are_joined_with_a_space(self):
        a = Segment(0.0, 0.6, "Hi there.", tuple(_words((0.0, 0.3, " Hi"), (0.3, 0.6, " there."))))
        b = Segment(0.7, 1.3, "Bye now.", tuple(_words((0.7, 1.0, "Bye"), (1.0, 1.3, "now."))))
        cues = self._check([a, b], "Hi there. Bye now.")
        self.assertEqual([c.text for c in cues], ["Hi there. Bye now."])

    def test_the_bare_words_of_a_provider_with_no_spaces_still_read_right(self):
        words = [Word(0.0, 0.3, "Pay"), Word(0.3, 0.5, "$"), Word(0.5, 0.7, "10"), Word(0.7, 0.8, "."),
                 Word(0.8, 1.0, "50")]
        cues = self._check([Segment(0.0, 1.0, "Pay $10.50", tuple(words))], "Pay $10.50")
        self.assertEqual([c.text for c in cues], ["Pay $10.50"])

    def test_a_decomposed_letter_in_the_segment_is_kept_as_its_composed_form(self):
        words = _words((0.0, 0.3, " caf\u00e9"), (0.3, 0.6, " now"))
        cues = self._check([Segment(0.0, 0.6, "cafe\u0301 now", tuple(words))], "caf\u00e9 now")
        self.assertEqual(cues[0].text, "caf\u00e9 now")

    def test_a_long_unbroken_token_with_a_word_per_character_is_still_cut_at_the_cue_limit(self):
        token = "x" * 200
        words = [Word(i * 0.01, i * 0.01 + 0.009, ch) for i, ch in enumerate(token)]
        cues = self._check([Segment(0.0, 2.0, token, tuple(words))], token)
        self.assertGreater(len(cues), 1)
        for cue in cues:
            self.assertLessEqual(len(cue.text), subtitles.MAX_CUE_CHARS)


class TestFormats(unittest.TestCase):
    # A stray line break in cue text is flattened; only the writer's own wrap breaks lines.
    CUES = [Cue(0, 1500, "Hello there."), Cue(61001, 3_723_456, "Line one\nline two")]

    def test_srt(self):
        self.assertEqual(
            subtitles.format_srt(self.CUES),
            "1\n00:00:00,000 --> 00:00:01,500\nHello there.\n\n"
            "2\n00:01:01,001 --> 01:02:03,456\nLine one line two\n",
        )

    def test_vtt(self):
        self.assertEqual(
            subtitles.format_vtt(self.CUES),
            "WEBVTT\n\n"
            "00:00:00.000 --> 00:00:01.500\nHello there.\n\n"
            "00:01:01.001 --> 01:02:03.456\nLine one line two\n",
        )

    def test_txt_is_one_line_per_cue(self):
        self.assertEqual(subtitles.format_txt(self.CUES), "Hello there.\nLine one line two\n")

    def test_timed_txt_prefixes_each_line_with_its_clock_time(self):
        self.assertEqual(
            subtitles.format_timed_txt(self.CUES),
            "[00:00] Hello there.\n[01:01] Line one line two\n",
        )
        long_cue = [Cue(3_665_000, 3_668_000, "Hour mark.")]
        self.assertEqual(subtitles.format_timed_txt(long_cue), "[1:01:05] Hour mark.\n")

    def test_no_cues_still_make_valid_files(self):
        self.assertEqual(subtitles.format_srt([]), "")
        self.assertEqual(subtitles.format_vtt([]), "WEBVTT\n")
        self.assertEqual(subtitles.format_txt([]), "")
        self.assertEqual(subtitles.format_timed_txt([]), "")

    def test_vtt_escapes_markup_and_arrows(self):
        out = subtitles.format_vtt([Cue(0, 1000, "a < b & c > d --> e")])
        self.assertIn("a &lt; b &amp; c &gt; d --&gt; e", out)

    def test_srt_neutralises_tags_and_arrows(self):
        out = subtitles.format_srt([Cue(0, 1000, "<i>x</i> --> y")])
        body = out.split("\n")[2]
        self.assertNotIn("<", body)
        self.assertNotIn("-->", body)

    def test_hours_beyond_99_still_format(self):
        self.assertIn("100:00:00,000", subtitles.format_srt([Cue(360_000_000, 360_001_000, "x")]))

    def test_cue_dicts_round_trip(self):
        self.assertEqual(subtitles.cues_from_dicts(subtitles.cues_to_dicts(self.CUES)), self.CUES)


class TestMergeResults(unittest.TestCase):
    def _result(self, text, start, end, timing="word", language="en"):
        words = (Word(start, end, " " + text),)
        return subtitles.TranscribeResult([Segment(start, end, " " + text, words)], text, timing, language)

    def test_each_part_moves_by_its_offset_and_the_order_is_kept(self):
        merged = subtitles.merge_results([(0.0, self._result("one", 0.5, 1.0)), (600.0, self._result("two", 0.5, 1.0))])
        self.assertEqual([(s.start, s.end) for s in merged.segments], [(0.5, 1.0), (600.5, 601.0)])
        self.assertEqual(merged.segments[1].words[0].start, 600.5)
        self.assertEqual((merged.timing, merged.plain_text, merged.language), ("word", "one two", "en"))

    def test_the_weakest_part_with_words_sets_the_timing(self):
        word, phrase = self._result("a", 0, 1), self._result("b", 0, 1, "segment")
        self.assertEqual(subtitles.merge_results([(0, word), (10, word)]).timing, "word")
        self.assertEqual(subtitles.merge_results([(0, word), (10, phrase)]).timing, "segment")
        text_only = subtitles.TranscribeResult([], "c", "none", "")
        merged = subtitles.merge_results([(0, word), (10, phrase), (20, text_only)])
        self.assertEqual((merged.timing, merged.segments, merged.plain_text), ("none", [], "a b c"))

    def test_a_mix_of_word_timed_and_phrase_timed_segments_is_labelled_by_the_weakest(self):
        mixed = subtitles.TranscribeResult(
            [Segment(0, 1, " one", (Word(0, 1, " one"),)), Segment(1, 2, " two three", ())], "one two three", "word")
        merged = subtitles.merge_results([(0, mixed)])
        self.assertEqual(merged.timing, "segment")
        self.assertEqual(len(merged.segments), 2, "both are still timed")

    def test_the_label_is_word_only_when_every_segment_with_text_has_usable_words(self):
        good = subtitles.TranscribeResult(
            [Segment(0, 1, " one", (Word(0, 1, " one"),)), Segment(1, 2, " two", (Word(1, 2, " two"),))], "one two", "word")
        self.assertEqual(subtitles.merge_results([(0, good)]).timing, "word")
        # a word list that does not spell its segment is a phrase time, even beside a good segment
        bad = subtitles.TranscribeResult(
            [Segment(0, 1, " one", (Word(0, 1, " one"),)), Segment(1, 2, " two three", (Word(1, 2, " two"),))],
            "one two three", "word")
        self.assertEqual(subtitles.merge_results([(0, bad)]).timing, "segment")

    def test_segments_with_no_time_span_and_no_words_are_text_only(self):
        flat = subtitles.TranscribeResult([Segment(0, 0, " hi there", ())], "hi there", "word")
        merged = subtitles.merge_results([(0, flat)])
        self.assertEqual((merged.timing, merged.segments, merged.plain_text), ("none", [], "hi there"))

    def test_a_phrase_with_a_span_beside_one_without_is_still_phrase_timed(self):
        part = subtitles.TranscribeResult(
            [Segment(0, 1, " one", ()), Segment(1, 1, " two", ())], "one two", "word")
        self.assertEqual(subtitles.merge_results([(0, part)]).timing, "segment")

    def test_a_silent_part_changes_nothing(self):
        silent = subtitles.TranscribeResult([], "", "none", "")
        merged = subtitles.merge_results([(0, self._result("a", 0, 1)), (10, silent)])
        self.assertEqual((merged.timing, len(merged.segments)), ("word", 1))

    def test_a_silent_recording_is_silent_not_text_only(self):
        silent = subtitles.TranscribeResult([], "  ", "none", "")
        merged = subtitles.merge_results([(0, silent), (10, silent)])
        self.assertEqual((merged.timing, merged.plain_text, merged.segments), ("word", "", []))

    def test_the_first_language_a_part_names_is_kept(self):
        merged = subtitles.merge_results([(0, self._result("a", 0, 1, language="")), (5, self._result("b", 0, 1, language="fr"))])
        self.assertEqual(merged.language, "fr")

    def test_nothing_to_merge_is_an_empty_result(self):
        self.assertEqual(subtitles.merge_results([]).plain_text, "")


class TestSpokenWordAndErrors(unittest.TestCase):
    def test_a_bare_word_gets_the_space_that_joins_cues(self):
        self.assertEqual(subtitles.spoken_word("Hello"), " Hello")
        self.assertEqual(subtitles.spoken_word(" Hello"), " Hello")
        self.assertEqual(subtitles.spoken_word("你好"), "你好", "no space inside an unspaced script")
        self.assertEqual(subtitles.spoken_word("  "), "  ")

    def test_cloud_style_words_join_into_readable_cues(self):
        words = [Word(0.0, 0.3, subtitles.spoken_word("Hi")), Word(0.4, 0.8, subtitles.spoken_word("there."))]
        cues = subtitles.build_cues([Segment(0.0, 0.8, "Hi there.", tuple(words))])
        self.assertEqual([c.text for c in cues], ["Hi there."])

    def test_an_engine_error_is_its_code_and_carries_no_message(self):
        error = subtitles.EngineError("rate_limited", 30.0)
        self.assertEqual((str(error), error.code, error.retry_after, error.partial), ("rate_limited", "rate_limited", 30.0, None))
        self.assertIn("rate_limited", subtitles.ENGINE_ERROR_CODES)
        self.assertIn("failed", subtitles.ENGINE_ERROR_CODES)


if __name__ == "__main__":
    unittest.main()

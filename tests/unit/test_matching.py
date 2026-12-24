"""Keyword/phrase matching over OCR words."""

from __future__ import annotations

import pytest

from screenwatcher.core.coordinates import Rect
from screenwatcher.core.matching import (
    RuleMatcher,
    best_match,
    group_lines,
    normalise_phrase,
    partial_similarity,
    similarity,
)
from screenwatcher.models.detection import OcrWord, TextMatch
from screenwatcher.models.keyword import KeywordRule, MatchMode


def word(
    text: str, x: float, y: float = 0, w: float | None = None, h: float = 20, conf: float = 95
) -> OcrWord:
    return OcrWord(text, conf, Rect(x, y, w if w is not None else 10 * len(text), h))


def line_of(*texts: str, y: float = 0, conf: float = 95, gap: float = 10) -> list[OcrWord]:
    """Words laid out left to right, 10 px per character with ``gap`` px spaces."""
    words, x = [], 0.0
    for text in texts:
        words.append(word(text, x, y, conf=conf))
        x += 10 * len(text) + gap
    return words


def find(rule: KeywordRule, words: list[OcrWord], default_conf: float = 0) -> list[TextMatch]:
    return RuleMatcher(rule, default_conf).find(group_lines(words))


def rule(pattern: str, mode: MatchMode = MatchMode.CONTAINS, **kwargs) -> KeywordRule:
    return KeywordRule(pattern=pattern, match_mode=mode, **kwargs)


# ----------------------------------------------------------------------------- exact
class TestExactMatching:
    def test_single_word_exact(self):
        matches = find(rule("Continue", MatchMode.EXACT), line_of("Please", "Continue", "now"))
        assert len(matches) == 1
        assert matches[0].matched_text == "Continue"
        assert matches[0].box == Rect(70, 0, 80, 20)  # 'Please' (60) + 10 gap

    def test_exact_does_not_match_inside_longer_word(self):
        assert find(rule("Accept", MatchMode.EXACT), line_of("Accepted", "terms")) == []

    def test_exact_matches_every_occurrence(self):
        matches = find(rule("OK", MatchMode.EXACT), line_of("OK", "then", "OK"))
        assert [m.box.x for m in matches] == [0, 80]

    def test_exact_phrase_must_be_contiguous(self):
        assert find(rule("Accept cookies", MatchMode.EXACT), line_of("Accept", "all", "cookies")) == []


class TestPhraseMatching:
    def test_multi_word_phrase_spans_boxes_and_unions_them(self):
        words = line_of("Click", "Accept", "all", "cookies", "here")
        matches = find(rule("accept all cookies", MatchMode.EXACT), words)
        assert len(matches) == 1
        m = matches[0]
        # "Accept" starts at x=60 (Click=50 + gap 10); "cookies" ends at 60+60+10+30+10+70 = 240
        assert m.box == Rect(60, 0, 180, 20)
        assert m.box.center.x == pytest.approx(150)
        assert m.matched_text == "Accept all cookies"

    def test_phrase_with_irregular_heights_uses_union_box(self):
        words = [word("Sign", 0, 2, h=18), word("in", 50, 0, h=24)]
        (m,) = find(rule("Sign in", MatchMode.EXACT), words)
        assert m.box == Rect(0, 0, 70, 24)

    def test_phrase_does_not_bridge_separate_lines(self):
        words = [word("Accept", 0, 0), word("cookies", 0, 100)]
        assert find(rule("Accept cookies", MatchMode.EXACT), words) == []

    def test_phrase_whitespace_in_pattern_is_normalised(self):
        (m,) = find(rule("Sign    in", MatchMode.CONTAINS), line_of("Sign", "in"))
        assert m.box == Rect(0, 0, 70, 20)


class TestCaseSensitivity:
    def test_case_insensitive_by_default(self):
        assert len(find(rule("continue", MatchMode.EXACT), line_of("CONTINUE"))) == 1

    def test_case_sensitive_rejects_other_case(self):
        assert find(rule("continue", MatchMode.EXACT, case_sensitive=True), line_of("Continue")) == []

    def test_case_sensitive_accepts_same_case(self):
        assert len(find(rule("Continue", MatchMode.EXACT, case_sensitive=True), line_of("Continue"))) == 1

    def test_case_sensitive_contains(self):
        assert find(rule("ACC", case_sensitive=True), line_of("Accept")) == []
        assert len(find(rule("Acc", case_sensitive=True), line_of("Accept"))) == 1


class TestContainsMatching:
    def test_contains_inside_word_uses_proportional_sub_box(self):
        # "Continue" = 8 chars over 80 px; "tinu" = chars 3..7
        (m,) = find(rule("tinu"), [word("Continue", 100, 0, w=80)])
        assert m.box.x == pytest.approx(130)
        assert m.box.width == pytest.approx(40)
        assert m.matched_text == "Continue"

    def test_contains_across_words_trims_partial_words(self):
        # "ept all coo" within "Accept all cookies"
        words = line_of("Accept", "all", "cookies")
        (m,) = find(rule("ept all coo"), words)
        assert m.box.left == pytest.approx(30)  # "Acc" trimmed off 60 px "Accept"
        assert m.box.right == pytest.approx(110 + 30)  # "coo" = 3 of 7 chars of the 70 px word at x=110

    def test_contains_finds_multiple_occurrences(self):
        matches = find(rule("ab"), line_of("abab"))
        assert len(matches) == 2
        assert matches[0].box.x == pytest.approx(0)
        assert matches[1].box.x == pytest.approx(20)

    def test_contains_no_match(self):
        assert find(rule("xyz"), line_of("Accept")) == []


class TestRegexMatching:
    def test_regex_matches_and_boxes_span(self):
        (m,) = find(rule(r"#\d+", MatchMode.REGEX), line_of("Order", "#12345"))
        assert m.matched_text == "#12345"
        assert m.box == Rect(60, 0, 60, 20)

    def test_regex_case_insensitive_flag(self):
        assert len(find(rule(r"^accept", MatchMode.REGEX), line_of("ACCEPT", "all"))) == 1
        assert find(rule(r"^accept", MatchMode.REGEX, case_sensitive=True), line_of("ACCEPT")) == []

    def test_regex_spanning_words(self):
        (m,) = find(rule(r"sign\s+in", MatchMode.REGEX), line_of("Please", "sign", "in"))
        assert m.box == Rect(70, 0, 70, 20)

    def test_zero_length_matches_are_skipped(self):
        assert find(rule(r"x*", MatchMode.REGEX), line_of("abc")) == []

    def test_invalid_regex_rejected_by_model(self):
        with pytest.raises(ValueError, match="invalid regular expression"):
            rule("(unclosed", MatchMode.REGEX)


class TestFuzzyMatching:
    def test_exact_fuzzy_tolerates_ocr_errors(self):
        (m,) = find(
            rule("Accept all", MatchMode.EXACT, fuzzy=True, fuzzy_threshold=0.8), line_of("Acccpt", "al")
        )
        assert m.score >= 0.8
        assert m.score < 1.0
        assert m.box == Rect(0, 0, 90, 20)

    def test_exact_fuzzy_respects_threshold(self):
        r = rule("Continue", MatchMode.EXACT, fuzzy=True, fuzzy_threshold=0.95)
        assert find(r, line_of("Contlnue")) == []
        r2 = rule("Continue", MatchMode.EXACT, fuzzy=True, fuzzy_threshold=0.8)
        assert len(find(r2, line_of("Contlnue"))) == 1

    def test_contains_fuzzy_uses_partial_similarity(self):
        r = rule("cookie", MatchMode.CONTAINS, fuzzy=True, fuzzy_threshold=0.8)
        (m,) = find(r, line_of("Acceptcookles"))
        assert m.score >= 0.8

    def test_fuzzy_picks_non_overlapping_best_windows(self):
        r = rule("Next", MatchMode.EXACT, fuzzy=True, fuzzy_threshold=0.7)
        matches = find(r, line_of("Next", "page", "Nxet"))
        assert len(matches) == 2
        assert matches[0].score == 1.0

    def test_similarity_helpers(self):
        assert similarity("abc", "abc") == 1.0
        assert similarity("", "abc") == 0.0
        assert partial_similarity("cook", "acookies") == 1.0
        assert 0 < partial_similarity("cook", "acxokies") < 1.0


class TestConfidence:
    def test_default_threshold_filters(self):
        words = line_of("Continue", conf=40)
        assert find(rule("Continue"), words, default_conf=50) == []
        assert len(find(rule("Continue"), words, default_conf=30)) == 1

    def test_rule_override_beats_default(self):
        words = line_of("Continue", conf=40)
        assert len(find(rule("Continue", min_confidence=10), words, default_conf=90)) == 1
        assert find(rule("Continue", min_confidence=60), words, default_conf=0) == []

    def test_phrase_confidence_is_minimum_of_words(self):
        words = [word("Accept", 0, conf=99), word("cookies", 70, conf=55)]
        (m,) = find(rule("Accept cookies", MatchMode.EXACT), words)
        assert m.confidence == 55
        assert find(rule("Accept cookies", MatchMode.EXACT), words, default_conf=60) == []


class TestPunctuation:
    def test_exact_ignores_edge_punctuation_by_default(self):
        assert len(find(rule("Continue", MatchMode.EXACT), line_of("Continue."))) == 1
        assert len(find(rule("OK", MatchMode.EXACT), line_of('"OK!"'))) == 1

    def test_exact_respects_punctuation_when_disabled(self):
        r = rule("Continue", MatchMode.EXACT, ignore_punctuation=False)
        assert find(r, line_of("Continue.")) == []
        assert len(find(r, line_of("Continue"))) == 1

    def test_pure_punctuation_tokens_are_skipped(self):
        assert len(find(rule("Next page", MatchMode.EXACT), line_of("Next", "|", "page"))) == 1

    def test_normalise_phrase(self):
        assert normalise_phrase("  Hello,  World! ", case_sensitive=False, ignore_punctuation=True) == [
            "hello",
            "world",
        ]


class TestLineGrouping:
    def test_words_grouped_by_vertical_overlap_and_sorted(self):
        words = [word("b", 50, 2), word("a", 0, 0), word("next", 0, 100)]
        lines = group_lines(words)
        assert [line.text for line in lines] == ["a b", "next"]

    def test_large_gap_splits_line(self):
        words = [word("OK", 0, 0), word("Cancel", 400, 0)]
        lines = group_lines(words)
        assert [line.text for line in lines] == ["OK", "Cancel"]

    def test_small_gap_keeps_line(self):
        words = [word("Sign", 0, 0), word("in", 55, 0)]
        assert [line.text for line in group_lines(words)] == ["Sign in"]

    def test_empty_and_blank_words_ignored(self):
        assert group_lines([word(" ", 0, 0), OcrWord("x", 90, Rect(0, 0, 0, 0))]) == []

    def test_spans_map_to_text(self):
        (line,) = group_lines(line_of("ab", "cde"))
        assert line.text == "ab cde"
        assert line.spans == [(0, 2), (3, 6)]
        assert line.box == Rect(0, 0, 60, 20)


class TestBestMatch:
    def test_best_match_prefers_score_then_reading_order(self):
        a = TextMatch("r", "a", "", Rect(100, 100, 10, 10), 90, 0.9)
        b = TextMatch("r", "b", "", Rect(0, 200, 10, 10), 90, 1.0)
        c = TextMatch("r", "c", "", Rect(0, 0, 10, 10), 90, 1.0)
        assert best_match([a, b, c]) is c
        assert best_match([a]) is a
        assert best_match([]) is None

    def test_template_rule_rejected_by_text_matcher(self):
        r = KeywordRule(pattern="t", match_mode=MatchMode.TEMPLATE, template_path="x.png")
        with pytest.raises(ValueError):
            RuleMatcher(r, 0)

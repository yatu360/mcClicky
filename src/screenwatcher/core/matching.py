"""Keyword and phrase matching over OCR output.

OCR engines return individual words with boxes. Matching works on *lines*:
words are grouped geometrically (independently of engine-specific line ids so
results from partial re-OCR can be merged), then each rule is evaluated against
each line. A phrase may span several word boxes; the resulting box is the union
of the spanned words, with partially matched words trimmed proportionally so
the click lands on the matched characters rather than the whole token.
"""

from __future__ import annotations

import re
import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cached_property

from screenwatcher.core.coordinates import Rect, union_all
from screenwatcher.models.detection import OcrWord, TextMatch
from screenwatcher.models.keyword import KeywordRule, MatchMode

_EDGE_PUNCTUATION = re.compile(r"^[^\w]+|[^\w]+$", re.UNICODE)
_WHITESPACE = re.compile(r"\s+")


@dataclass(eq=False)
class TextLine:
    """Words on one visual line, left to right, with character spans into ``text``."""

    words: list[OcrWord]

    @cached_property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @cached_property
    def spans(self) -> list[tuple[int, int]]:
        spans: list[tuple[int, int]] = []
        pos = 0
        for word in self.words:
            spans.append((pos, pos + len(word.text)))
            pos += len(word.text) + 1
        return spans

    @cached_property
    def box(self) -> Rect:
        rect = union_all(w.box for w in self.words)
        assert rect is not None
        return rect


def group_lines(words: Iterable[OcrWord], gap_factor: float = 3.0) -> list[TextLine]:
    """Group words into lines by vertical overlap, splitting on large horizontal gaps.

    ``gap_factor`` is relative to the line's median word height: UI elements on
    the same row (e.g. ``OK`` and ``Cancel`` buttons) become separate lines so a
    phrase cannot accidentally bridge unrelated controls.
    """
    items = [w for w in words if w.text.strip() and not w.box.is_empty]
    items.sort(key=lambda w: (w.box.center.y, w.box.x))
    rows: list[list[OcrWord]] = []
    row_bounds: list[tuple[float, float]] = []
    for word in items:
        top, bottom = word.box.top, word.box.bottom
        best_index = -1
        best_overlap = 0.0
        for index, (row_top, row_bottom) in enumerate(row_bounds):
            overlap = min(bottom, row_bottom) - max(top, row_top)
            if overlap <= 0:
                continue
            ratio = overlap / max(1e-6, min(bottom - top, row_bottom - row_top))
            if ratio >= 0.5 and ratio > best_overlap:
                best_index, best_overlap = index, ratio
        if best_index < 0:
            rows.append([word])
            row_bounds.append((top, bottom))
        else:
            rows[best_index].append(word)
            row_top, row_bottom = row_bounds[best_index]
            row_bounds[best_index] = (min(row_top, top), max(row_bottom, bottom))

    lines: list[TextLine] = []
    for row in rows:
        row.sort(key=lambda w: w.box.x)
        height = statistics.median(w.box.height for w in row)
        max_gap = max(4.0, gap_factor * height)
        segment = [row[0]]
        for word in row[1:]:
            gap = word.box.left - segment[-1].box.right
            if gap > max_gap:
                lines.append(TextLine(segment))
                segment = [word]
            else:
                segment.append(word)
        lines.append(TextLine(segment))
    lines.sort(key=lambda line: (line.box.top, line.box.left))
    return lines


def normalise_token(token: str, *, case_sensitive: bool, ignore_punctuation: bool) -> str:
    if ignore_punctuation:
        token = _EDGE_PUNCTUATION.sub("", token)
    return token if case_sensitive else token.casefold()


def normalise_phrase(text: str, *, case_sensitive: bool, ignore_punctuation: bool) -> list[str]:
    tokens = [
        normalise_token(t, case_sensitive=case_sensitive, ignore_punctuation=ignore_punctuation)
        for t in _WHITESPACE.split(text.strip())
    ]
    return [t for t in tokens if t]


def similarity(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def partial_similarity(needle: str, haystack: str) -> float:
    """Best similarity of ``needle`` against any equally long slice of ``haystack``."""
    if len(haystack) <= len(needle):
        return similarity(needle, haystack)
    if needle in haystack:
        return 1.0
    width = len(needle)
    best = 0.0
    for start in range(len(haystack) - width + 1):
        best = max(best, similarity(needle, haystack[start : start + width]))
        if best >= 0.999:
            break
    return best


def _span_box(
    words: Sequence[OcrWord], spans: Sequence[tuple[int, int]], start: int, end: int
) -> Rect | None:
    """Box covering characters ``[start, end)`` of a line, trimming partial words proportionally."""
    parts: list[Rect] = []
    for word, (w_start, w_end) in zip(words, spans, strict=True):
        lo, hi = max(start, w_start), min(end, w_end)
        if hi <= lo:
            continue
        length = max(1, w_end - w_start)
        f0 = (lo - w_start) / length
        f1 = (hi - w_start) / length
        box = word.box
        parts.append(Rect(box.x + box.width * f0, box.y, box.width * (f1 - f0), box.height))
    return union_all(parts)


def _span_confidence(
    words: Sequence[OcrWord], spans: Sequence[tuple[int, int]], start: int, end: int
) -> float:
    confidences = [
        w.confidence for w, (ws, we) in zip(words, spans, strict=True) if min(end, we) > max(start, ws)
    ]
    return min(confidences) if confidences else 0.0


@dataclass(slots=True)
class _NormalisedLine:
    """A line re-joined from normalised tokens, keeping a mapping back to original words."""

    words: list[OcrWord]
    tokens: list[str]
    text: str
    spans: list[tuple[int, int]]

    @classmethod
    def build(cls, line: TextLine, *, case_sensitive: bool, ignore_punctuation: bool) -> _NormalisedLine:
        words: list[OcrWord] = []
        tokens: list[str] = []
        spans: list[tuple[int, int]] = []
        pos = 0
        for word in line.words:
            token = normalise_token(
                word.text, case_sensitive=case_sensitive, ignore_punctuation=ignore_punctuation
            )
            if not token:
                continue
            words.append(word)
            tokens.append(token)
            spans.append((pos, pos + len(token)))
            pos += len(token) + 1
        return cls(words, tokens, " ".join(tokens), spans)


class RuleMatcher:
    """Finds all occurrences of one text rule in a set of lines."""

    def __init__(self, rule: KeywordRule, default_min_confidence: float) -> None:
        if rule.match_mode is MatchMode.TEMPLATE:
            raise ValueError("template rules are handled by the template matcher")
        self.rule = rule
        self.min_confidence = (
            rule.min_confidence if rule.min_confidence is not None else default_min_confidence
        )
        self._phrase_tokens = normalise_phrase(
            rule.pattern, case_sensitive=rule.case_sensitive, ignore_punctuation=rule.ignore_punctuation
        )
        self._phrase = " ".join(self._phrase_tokens)
        self._regex: re.Pattern[str] | None = None
        if rule.match_mode is MatchMode.REGEX:
            self._regex = re.compile(rule.pattern, 0 if rule.case_sensitive else re.IGNORECASE)

    def find(self, lines: Iterable[TextLine]) -> list[TextMatch]:
        matches: list[TextMatch] = []
        for line in lines:
            matches.extend(self.find_in_line(line))
        return [m for m in matches if m.confidence >= self.min_confidence]

    def find_in_line(self, line: TextLine) -> list[TextMatch]:
        rule = self.rule
        if rule.match_mode is MatchMode.REGEX:
            return self._regex_matches(line)
        if not self._phrase_tokens:
            return []
        norm = _NormalisedLine.build(
            line, case_sensitive=rule.case_sensitive, ignore_punctuation=rule.ignore_punctuation
        )
        if not norm.tokens:
            return []
        if rule.fuzzy:
            return self._fuzzy_matches(line, norm)
        if rule.match_mode is MatchMode.EXACT:
            return self._exact_matches(line, norm)
        return self._contains_matches(line, norm)

    # -- strategies --------------------------------------------------------------------

    def _make(
        self, line: TextLine, words: Sequence[OcrWord], box: Rect, conf: float, score: float
    ) -> TextMatch:
        return TextMatch(
            rule_id=self.rule.id,
            matched_text=" ".join(w.text for w in words),
            line_text=line.text,
            box=box,
            confidence=conf,
            score=score,
        )

    def _exact_matches(self, line: TextLine, norm: _NormalisedLine) -> list[TextMatch]:
        n = len(self._phrase_tokens)
        results: list[TextMatch] = []
        i = 0
        while i <= len(norm.tokens) - n:
            if norm.tokens[i : i + n] == self._phrase_tokens:
                words = norm.words[i : i + n]
                box = union_all(w.box for w in words)
                assert box is not None
                results.append(self._make(line, words, box, min(w.confidence for w in words), 1.0))
                i += n
            else:
                i += 1
        return results

    def _contains_matches(self, line: TextLine, norm: _NormalisedLine) -> list[TextMatch]:
        results: list[TextMatch] = []
        start = norm.text.find(self._phrase)
        while start >= 0:
            end = start + len(self._phrase)
            box = _span_box(norm.words, norm.spans, start, end)
            if box is not None:
                words = [
                    w
                    for w, (ws, we) in zip(norm.words, norm.spans, strict=True)
                    if min(end, we) > max(start, ws)
                ]
                conf = _span_confidence(norm.words, norm.spans, start, end)
                results.append(self._make(line, words, box, conf, 1.0))
            start = norm.text.find(self._phrase, end)
        return results

    def _regex_matches(self, line: TextLine) -> list[TextMatch]:
        assert self._regex is not None
        results: list[TextMatch] = []
        for found in self._regex.finditer(line.text):
            start, end = found.span()
            if end <= start:
                continue
            box = _span_box(line.words, line.spans, start, end)
            if box is None:
                continue
            conf = _span_confidence(line.words, line.spans, start, end)
            results.append(TextMatch(self.rule.id, found.group(0), line.text, box, conf, 1.0))
        return results

    def _fuzzy_matches(self, line: TextLine, norm: _NormalisedLine) -> list[TextMatch]:
        n = len(self._phrase_tokens)
        threshold = self.rule.fuzzy_threshold
        partial = self.rule.match_mode is MatchMode.CONTAINS
        candidates: list[tuple[float, int, int]] = []
        for size in sorted({max(1, n - 1), n, n + 1}):
            for i in range(len(norm.tokens) - size + 1):
                window = " ".join(norm.tokens[i : i + size])
                score = (
                    partial_similarity(self._phrase, window) if partial else similarity(self._phrase, window)
                )
                if score >= threshold:
                    candidates.append((score, i, i + size))
        # Keep the best non-overlapping windows (prefer higher score, then tighter windows).
        candidates.sort(key=lambda c: (-c[0], c[2] - c[1], c[1]))
        taken: list[tuple[int, int]] = []
        results: list[TextMatch] = []
        for score, lo, hi in candidates:
            if any(lo < t_hi and t_lo < hi for t_lo, t_hi in taken):
                continue
            taken.append((lo, hi))
            words = norm.words[lo:hi]
            box = union_all(w.box for w in words)
            assert box is not None
            results.append(self._make(line, words, box, min(w.confidence for w in words), score))
        results.sort(key=lambda m: (m.box.y, m.box.x))
        return results


def best_match(matches: Sequence[TextMatch]) -> TextMatch | None:
    """Pick the match to act on: highest score, then reading order (top-to-bottom, left-to-right)."""
    if not matches:
        return None
    return min(matches, key=lambda m: (-round(m.score, 3), round(m.box.y / 4), m.box.x))

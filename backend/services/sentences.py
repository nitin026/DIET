"""Cut a model's answer into sentences as it arrives, so each can be checked before it is shown.

A sentence is complete at . ! ? ; or a danda followed by a space. A new line completes one only
after such a mark or a colon, before a list item or heading, or when a blank line follows: a model
that wraps "take 10 / units" must not have the two halves judged apart. Whatever is left when the
stream ends is the last sentence. Nothing is cut inside a [citation tag], after an
abbreviation such as "e.g." or after the number of a list item.
"""

import re
from dataclasses import dataclass

_END = re.compile(r"\n|[.!?;।॥][\"')\]*]*(?=\s)")
_MARKED = re.compile(r"[.!?;:\u0964\u0965][\"')\]*]*[ \t]*$")
_NEW_BLOCK = re.compile(r"[ \t\r]*(?:\n|[-*\u2022#|]|\d{1,2}[.)]\s)")
_NOT_AN_END = re.compile(r"(?:\b(?:e\.g|i\.e|approx|vs|dr|mr|mrs)|^\s*\d{1,2})\.$", re.IGNORECASE)


@dataclass(frozen=True)
class Sentence:
    text: str
    new_line: bool  # it started a new line in the answer


class SentenceSplitter:
    def __init__(self) -> None:
        self._buffer = ""
        self._new_line = False

    def feed(self, piece: str) -> list[Sentence]:
        """Add what has arrived; return the sentences that are now complete."""
        self._buffer += piece
        done: list[Sentence] = []
        start = 0
        for match in _END.finditer(self._buffer):
            ends_line = match.group() == "\n"
            head = self._buffer[start : match.end()]
            if ends_line:
                after = self._buffer[match.end() :]
                if not _MARKED.search(head[:-1]) and not _NEW_BLOCK.match(after):
                    # "- " or "2." may still be arriving: decide when there is more.
                    if len(after.strip()) < 3 and "\n" not in after:
                        break
                    continue
            elif head.count("[") > head.count("]") or _NOT_AN_END.search(head):
                continue
            self._take(head, done)
            self._new_line = self._new_line or ends_line
            start = match.end()
        self._buffer = self._buffer[start:]
        return done

    def flush(self) -> list[Sentence]:
        done: list[Sentence] = []
        self._take(self._buffer, done)
        self._buffer = ""
        return done

    def _take(self, text: str, done: list[Sentence]) -> None:
        text = text.strip()
        if text:
            done.append(Sentence(text, self._new_line))
            self._new_line = False

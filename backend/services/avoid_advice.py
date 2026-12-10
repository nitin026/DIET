"""Is a sentence nothing but advice to avoid or limit certain foods?

Pure code, and deliberately narrow: the sentence must have one of two shapes, with nothing before or
after it but the fixed openings and endings in answer_guard.yaml.

    English:          CUE food [and|or food ...]        "Avoid sugar and jaggery."
    Hindi, Hinglish:  food [aur food ...] CUE           "Chini kam karo."

A list with commas must close with "and" or "or" ("pickles, papad and namkeen"), so a food cannot be
tacked on after a comma. Anything the shapes do not cover is not advice only.
"""

import re
from collections.abc import Callable, Sequence, Set
from dataclasses import dataclass

Runs = tuple[tuple[str, ...], ...]
Span = tuple[int, int]  # first word and the word after the last, of a food the user must not have

_LIST_MARKER = re.compile(r"^\s*(?:[-*•#]+|\d{1,2}[.)])\s+")
_END_MARKS = " \t\r\n.!;।॥*"
# Any other mark (dash, colon, bracket, slash, question mark, emoji) can start a second thought.
_OTHER_MARK = re.compile(r"[^\w\s,'\u2019\u0900-\u0963\u0966-\u097F]")
_DECIMAL_POINT = re.compile(r"(?<=\d)\.(?=\d)")


@dataclass(frozen=True)
class AdviceWords:
    cues_before: Runs
    cues_after: Runs
    openings: Runs
    modifiers: Runs  # may come before a food: "the", "added", "too much"
    kinds: Runs  # modifiers that make a bare noun a food item: "sugary drinks"
    nouns: Runs  # may follow a food: "intake", "ka sevan"
    joiners: Runs
    endings: Runs
    units: frozenset[str]
    per_day: Runs


def _at(tokens: Sequence[str], i: int, runs: Runs) -> int:
    """Where the longest of `runs` that starts at word i ends, or i if none does."""
    lengths = [len(r) for r in runs if r and tuple(tokens[i : i + len(r)]) == r]
    return i + max(lengths, default=0)


def _skip(tokens: Sequence[str], i: int, runs: Runs) -> int:
    while (j := _at(tokens, i, runs)) > i:
        i = j
    return i


class _Sentence:
    def __init__(
        self, tokens: Sequence[str], commas: Set[int], foods: Sequence[Span], w: AdviceWords
    ) -> None:
        self.t = tokens
        self.commas = commas  # positions of the words that have a comma before them
        self.w = w
        self.food_end: dict[int, int] = {}
        for start, end in foods:
            if not any(start < c < end for c in commas):
                self.food_end[start] = max(end, self.food_end.get(start, 0))

    def item(self, i: int) -> int:
        """One food, with what may stand around it. Returns i if there is none."""
        j, kind = i, False
        while True:
            if j in self.food_end:
                return _skip(self.t, self.food_end[j], self.w.nouns)
            if (k := _at(self.t, j, self.w.kinds)) > j:
                j, kind = k, True
            elif (k := _at(self.t, j, self.w.modifiers)) > j:
                j = k
            else:
                end = _skip(self.t, j, self.w.nouns)
                return end if kind and end > j else i

    def items(self, i: int, cue: Callable[[int], int]) -> int:
        """A list of foods from word i. Returns i if there is no well-formed list."""
        end = self.item(i)
        if end == i:
            return i
        open_comma = False
        while end < len(self.t):
            joined = _at(self.t, end, self.w.joiners)
            nxt = self.item(cue(joined))
            if nxt == cue(joined):
                break
            if joined > end:
                open_comma = False
            elif end in self.commas:
                open_comma = True
            else:
                break
            end = nxt
        return i if open_comma else end

    def ending(self, i: int) -> int:
        """Past the fixed endings: "to control diabetes", "to 5 g a day"."""
        while True:
            if (j := _at(self.t, i, self.w.endings)) > i:
                i = j
                continue
            j = _at(self.t, i, (("to",),))
            j = _at(self.t, j, (("less", "than"),))
            if (
                j > i
                and j + 1 < len(self.t)
                and self.t[j].isdigit()
                and self.t[j + 1] in self.w.units
            ):
                i = _at(self.t, j + 2, self.w.per_day)
                continue
            return i

    def only_warns(self) -> bool:
        i = self.ending(_skip(self.t, 0, self.w.openings))
        i = _skip(self.t, i, self.w.openings)
        before = _at(self.t, i, self.w.cues_before)
        if before > i:  # CUE foods, perhaps "and limit ..." more foods
            end = self.items(before, lambda at: _at(self.t, at, self.w.cues_before))
            if end == before:
                return False
        else:  # foods CUE, perhaps "aur ..." more foods CUE
            while True:
                listed = self.items(i, lambda at: at)
                end = _at(self.t, listed, self.w.cues_after)
                if listed == i or end == listed:
                    return False
                i = _at(self.t, end, self.w.joiners)
                if i == end or i == len(self.t):
                    break
        return self.ending(end) == len(self.t)


def clauses(sentence: str) -> list[str] | None:
    """The sentence cut at its commas, or None if it has a mark that advice may not have."""
    text = _LIST_MARKER.sub("", sentence).strip(_END_MARKS).replace("**", "")
    if _OTHER_MARK.search(_DECIMAL_POINT.sub("", text)):
        return None
    return text.split(",")


def only_warns(parts: Sequence[Sequence[str]], foods: Sequence[Span], w: AdviceWords) -> bool:
    """`parts`: the words of each comma clause. `foods`: spans over all the words joined."""
    tokens = [t for part in parts for t in part]
    commas, at = set(), 0
    for part in parts[:-1]:
        at += len(part)
        commas.add(at)
    return _Sentence(tokens, commas, foods, w).only_warns()

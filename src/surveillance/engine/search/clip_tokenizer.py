"""
CLIP's byte-pair tokenizer, so text search needs no extra dependency.

Reads the vocab.json and merges.txt that ship with the model. Matches the
reference tokenizer for the lowercase phrases a person types into search.
"""
from __future__ import annotations

import html
import json
import re
from functools import lru_cache
from pathlib import Path

MAX_TOKENS = 77
_START = "<|startoftext|>"
_END = "<|endoftext|>"
# Words, single digits, contractions and runs of punctuation, as CLIP splits them.
_PIECES = re.compile(r"'s|'t|'re|'ve|'m|'ll|'d|[^\W\d_]+|\d|(?:[^\s\w]|_)+")


def _byte_alphabet() -> dict[int, str]:
    """Each byte mapped to a printable character (the GPT-2 table)."""
    printable = [*range(33, 127), *range(161, 173), *range(174, 256)]
    table = {b: chr(b) for b in printable}
    spare = 0
    for b in range(256):
        if b not in table:
            table[b] = chr(256 + spare)
            spare += 1
    return table


class ClipTokenizer:
    def __init__(self, vocab_path: str | Path, merges_path: str | Path):
        self.vocab: dict[str, int] = json.loads(Path(vocab_path).read_text(encoding="utf-8"))
        lines = Path(merges_path).read_text(encoding="utf-8").splitlines()
        pairs = [tuple(line.split()) for line in lines if line and not line.startswith("#")]
        self.ranks = {pair: rank for rank, pair in enumerate(pairs)}
        self.bytes = _byte_alphabet()
        self._bpe = lru_cache(maxsize=4096)(self._merge)

    def _merge(self, word: str) -> tuple[str, ...]:
        """Join the best-ranked neighbouring pair until none is left."""
        parts = [*word[:-1], word[-1] + "</w>"]
        while len(parts) > 1:
            ranked = [(self.ranks.get((a, b)), i) for i, (a, b) in enumerate(zip(parts, parts[1:]))]
            found = [(rank, i) for rank, i in ranked if rank is not None]
            if not found:
                break
            i = min(found)[1]
            parts[i:i + 2] = [parts[i] + parts[i + 1]]
        return tuple(parts)

    def encode(self, text: str) -> list[int]:
        """Token ids with the start and end markers, at most MAX_TOKENS long."""
        clean = " ".join(html.unescape(text).split()).lower()
        ids = [self.vocab[_START]]
        for piece in _PIECES.findall(clean):
            word = "".join(self.bytes[b] for b in piece.encode("utf-8"))
            ids.extend(self.vocab[part] for part in self._bpe(word) if part in self.vocab)
        return [*ids[:MAX_TOKENS - 1], self.vocab[_END]]

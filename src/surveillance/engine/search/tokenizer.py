"""
The SigLIP 2 byte-pair tokenizer, so text search needs no extra dependency.

Reads the tokenizer.json that ships with the model and matches the reference
tokenizer for the phrases a person types into search.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

MAX_TOKENS = 64
_PAD = 0
_END = "<eos>"
_SPACE = "\u2581"


class Tokenizer:
    def __init__(self, path: str | Path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.vocab: dict[str, int] = data["model"]["vocab"]
        self.vocab.update({t["content"]: t["id"] for t in data.get("added_tokens", [])})
        pairs = (p.split(" ") if isinstance(p, str) else p for p in data["model"]["merges"])
        self.ranks = {tuple(pair): rank for rank, pair in enumerate(pairs)}
        self._bpe = lru_cache(maxsize=1024)(self._merge)

    def _symbols(self, text: str) -> list[str]:
        """Characters, with any the vocabulary lacks spelled out as bytes."""
        out: list[str] = []
        for char in text:
            if char in self.vocab:
                out.append(char)
            else:
                out.extend(f"<0x{byte:02X}>" for byte in char.encode("utf-8"))
        return out

    def _merge(self, text: str) -> tuple[str, ...]:
        """Join the best-ranked neighbouring pair until none is left."""
        parts = self._symbols(text)
        while len(parts) > 1:
            ranked = [(self.ranks.get((a, b)), i) for i, (a, b) in enumerate(zip(parts, parts[1:]))]
            found = [(rank, i) for rank, i in ranked if rank is not None]
            if not found:
                break
            i = min(found)[1]
            parts[i:i + 2] = [parts[i] + parts[i + 1]]
        return tuple(parts)

    def encode(self, text: str) -> list[int]:
        """Exactly MAX_TOKENS ids: the text, the end marker, then padding."""
        clean = " ".join(text.split()).lower().replace(" ", _SPACE)
        ids = [self.vocab[part] for part in self._bpe(clean) if part in self.vocab] if clean else []
        ids = [*ids[:MAX_TOKENS - 1], self.vocab[_END]]
        return ids + [_PAD] * (MAX_TOKENS - len(ids))

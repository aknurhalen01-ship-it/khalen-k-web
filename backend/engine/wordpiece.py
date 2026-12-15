"""Pure-Python BERT WordPiece tokenizer for rubert-tiny2 (no `tokenizers` / `huggingface_hub`).

Reproduces the model's tokenizer.json: BertNormalizer(clean_text, handle_chinese_chars, lowercase=False,
strip_accents=None) -> BertPreTokenizer (whitespace + every punctuation char as its own token) -> WordPiece
(greedy longest match, «##» continuation, words over 100 chars -> [UNK]) -> [CLS] … [SEP].
Checked token-for-token against the official `tokenizers` library (backend/engine/build_model.py --verify)."""
import re
import unicodedata

_SPECIAL_RX = re.compile(r"(\[PAD\]|\[UNK\]|\[CLS\]|\[SEP\]|\[MASK\])")
_PUNCT_CATS = {"Pc", "Pd", "Pe", "Pf", "Pi", "Po", "Ps"}


def _is_punct(ch: str) -> bool:
    cp = ord(ch)
    if 33 <= cp <= 47 or 58 <= cp <= 64 or 91 <= cp <= 96 or 123 <= cp <= 126:   # ASCII punctuation and symbols
        return True
    return unicodedata.category(ch) in _PUNCT_CATS


def _is_cjk(cp: int) -> bool:
    return (0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or 0x20000 <= cp <= 0x2A6DF or 0x2A700 <= cp <= 0x2B73F
            or 0x2B740 <= cp <= 0x2B81F or 0x2B820 <= cp <= 0x2CEAF or 0xF900 <= cp <= 0xFAFF or 0x2F800 <= cp <= 0x2FA1F)


def _normalize(text: str) -> str:
    out = []
    for ch in text:
        cp = ord(ch)
        if cp == 0 or cp == 0xFFFD:
            continue
        if ch in "\t\n\r" or unicodedata.category(ch) == "Zs":
            out.append(" ")
        elif unicodedata.category(ch).startswith("C"):
            continue
        elif _is_cjk(cp):
            out.append(f" {ch} ")
        else:
            out.append(ch)
    return "".join(out)


def _pre_tokenize(text: str) -> list[str]:
    words, cur = [], []
    for ch in text:
        if ch.isspace():
            if cur:
                words.append("".join(cur))
                cur = []
        elif _is_punct(ch):
            if cur:
                words.append("".join(cur))
                cur = []
            words.append(ch)
        else:
            cur.append(ch)
    if cur:
        words.append("".join(cur))
    return words


class WordPiece:
    def __init__(self, vocab_path: str, max_chars: int = 100):
        with open(vocab_path, encoding="utf-8") as f:
            self.vocab = {line.rstrip("\n"): i for i, line in enumerate(f)}
        self.max_chars = max_chars
        self.unk, self.cls, self.sep = self.vocab["[UNK]"], self.vocab["[CLS]"], self.vocab["[SEP]"]

    def _word(self, word: str) -> list[int]:
        if len(word) > self.max_chars:
            return [self.unk]
        ids, start = [], 0
        while start < len(word):
            end, found = len(word), None
            while start < end:
                piece = word[start:end] if start == 0 else "##" + word[start:end]
                found = self.vocab.get(piece)
                if found is not None:
                    break
                end -= 1
            if found is None:
                return [self.unk]
            ids.append(found)
            start = end
        return ids

    def encode(self, text: str, max_len: int = 256) -> list[int]:
        """[CLS] tokens [SEP], truncated to max_len ids in all. Special tokens written in the text ([MASK] …)
        stay whole, as in the official tokenizer."""
        ids = []
        for i, part in enumerate(_SPECIAL_RX.split(text or "")):
            if i % 2:
                ids.append(self.vocab[part])
                continue
            for w in _pre_tokenize(_normalize(part)):
                ids.extend(self._word(w))
                if len(ids) >= max_len - 2:
                    break
            if len(ids) >= max_len - 2:
                break
        return [self.cls] + ids[:max_len - 2] + [self.sep]

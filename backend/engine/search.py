"""Hybrid search over codes_rk.db: the FTS5 / bm25 candidates (top 60, the legacy index untouched) re-ranked by
rubert-tiny2 cosine + lemma overlap (pymorphy3). Without the model it returns the legacy order (graceful fallback).

    final = W_SEM · cos(query, unit) + W_LEX · bm25_rank_score + W_LEM · lemma_overlap
For Kazakh queries the semantic weight is lowered (rubert-tiny2 is a Russian model)."""
from engine import embedder
from engine.text import lemmas

W = {"ru": (0.55, 0.25, 0.20), "kz": (0.25, 0.45, 0.30)}


def unit_text(hit: dict) -> str:
    return f"{hit['title']}. {hit['text'][:600]}"


def rerank(query: str, hits: list[dict], lang: str = "ru") -> list[dict]:
    if len(hits) < 2 or not embedder.available():
        return hits
    w_sem, w_lex, w_lem = W.get(lang, W["ru"])
    vecs = embedder.embed([query] + [unit_text(h) for h in hits])
    sem = vecs[1:] @ vecs[0]
    n = len(hits)
    ql = set(lemmas(query))
    out = []
    for i, h in enumerate(hits):                    # hits arrive in bm25 order: rank -> 1 … 0
        lex = 1.0 - i / (n - 1)
        dl = set(lemmas(unit_text(h)))
        lem = len(ql & dl) / max(len(ql), 1)
        out.append({**h, "sem": round(float(sem[i]), 4),
                    "rank_score": round(w_sem * float(sem[i]) + w_lex * lex + w_lem * lem, 4)})
    out.sort(key=lambda h: -h["rank_score"])
    return out


def search(query: str, codes=None, lang: str = "ru", k: int = 3, per_article: int = 1) -> list[dict]:
    import pilot_engine
    hits = pilot_engine.search_units(query, codes, lang, k=60, per_article=per_article)
    return rerank(query, hits, lang)[:k]

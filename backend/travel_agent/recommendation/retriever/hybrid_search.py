"""Local BM25 + multilingual dense retrieval, RRF fusion and cross-encoder rerank."""

from __future__ import annotations

from travel_agent.poi_identity import poi_identity

import hashlib
import math
from pathlib import Path
import re
import unicodedata

import numpy as np
from .rating import DEFAULT_REVIEW_SHARE, blend_candidate_ratings, rating_reward


DENSE_MODEL = "BAAI/bge-m3"
RERANK_MODEL = "BAAI/bge-reranker-v2-m3"
CANDIDATE_LIMIT = 10
RATING_FAMILIES = frozenset({'food_drink', 'accommodation'})


def poi_of(record):
    poi = record.get("poi", record)
    if not isinstance(poi, dict) or not isinstance(poi_identity(poi), str):
        raise ValueError("POI must contain _id")
    return poi


def unique_pois(records):
    """Same-ID duplicates: keep first, report duplicates separately in run metadata."""
    result, seen = [], set()
    for record in records:
        poi = poi_of(record)
        identity = poi_identity(poi)
        if not identity.strip():
            raise ValueError("Blank POI _id")
        if identity not in seen:
            seen.add(identity)
            result.append(poi)
    return result


def dense_text(poi):
    lines = []
    for label, field in [("Name", "canonical_name"), ("Category", "category"),
                         ("Activities", "activities"), ("Facilities", "facilities"),
                         ("Description", "description")]:
        value = poi.get(field)
        if isinstance(value, list):
            value = "; ".join(str(v).replace("_", " ") for v in value)
        elif value:
            value = str(value).replace("_", " ")
        if value:
            lines.append(f"{label}: {value}")
    return "\n".join(lines)


def vi_tokens(text):
    from underthesea import word_tokenize

    text = unicodedata.normalize("NFC", text).casefold()
    return re.findall(r"\w+", word_tokenize(text, format="text"), flags=re.UNICODE)


def bm25_rank(pois, query, limit, tokenize=vi_tokens):
    from rank_bm25 import BM25Okapi

    if not pois:
        return []
    # Repeat name tokens to give explicit names more influence than description.
    corpus = [tokenize(p.get("canonical_name") or "") * 3 +
              tokenize(p.get("description") or "") for p in pois]
    if not any(corpus):
        return []
    tokens = tokenize(query)
    if not tokens:
        return []
    scores = BM25Okapi(corpus).get_scores(tokens)
    # Only lexical matches participate; no arbitrary zero-score tail in RRF.
    overlap = set(tokens)
    indexes = [i for i, doc in enumerate(corpus) if overlap.intersection(doc)]
    indexes.sort(key=lambda i: (-float(scores[i]), poi_identity(pois[i])))
    return indexes[:limit]


def rrf(rankings, k=60):
    if k <= 0:
        raise ValueError("RRF k must be positive")
    scores = {}
    for ranking in rankings:
        seen = set()
        for position, identity in enumerate(ranking, 1):
            if identity in seen:
                raise ValueError("Duplicate item in branch ranking")
            seen.add(identity)
            scores[identity] = scores.get(identity, 0.0) + 1.0 / (k + position)
    return sorted(scores, key=lambda i: (-scores[i], i)), scores


class LocalModels:
    """Lazy local models. Dense document embeddings persist by model/text hash."""

    def __init__(self, cache_dir, device="cpu"):
        self.cache_dir = Path(cache_dir)
        self.device = device
        self.encoder = None
        self.reranker = None

    def encode(self, texts):
        from sentence_transformers import SentenceTransformer

        if self.encoder is None:
            self.encoder = SentenceTransformer(DENSE_MODEL, device=self.device)
            self.encoder.max_seq_length = 2048
        elif self.device.startswith('cuda'):
            if self.reranker is not None:self.reranker.model.to('cpu')
            self.encoder.to(self.device)
        return np.asarray(self.encoder.encode(
            texts, normalize_embeddings=True, batch_size=1 if self.device.startswith('cuda') else 8,
            convert_to_numpy=True, show_progress_bar=False,
        ), dtype=np.float32)

    def documents(self, texts):
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        vectors, missing, paths = [None] * len(texts), [], []
        for i, text in enumerate(texts):
            key = hashlib.sha256((DENSE_MODEL + "|2048|v1|" + text).encode()).hexdigest()
            path = self.cache_dir / f"{key}.npy"
            if path.is_file():
                vectors[i] = np.load(path, allow_pickle=False)
            else:
                missing.append((i, text))
                paths.append(path)
        if missing:
            encoded = self.encode([text for _, text in missing])
            for (i, _), vector, path in zip(missing, encoded, paths, strict=True):
                vectors[i] = vector
                np.save(path, vector, allow_pickle=False)
        return np.stack(vectors)

    def rerank(self, query, texts):
        from sentence_transformers import CrossEncoder
        from torch import nn
        if self.device.startswith('cuda') and self.encoder is not None:
            import torch
            self.encoder.to('cpu')
            torch.cuda.empty_cache()

        if self.reranker is None:
            self.reranker = CrossEncoder(RERANK_MODEL, device=self.device, max_length=512)
        else:self.reranker.model.to(self.device)
        return np.asarray(self.reranker.predict(
            [(query, text) for text in texts], batch_size=1 if self.device.startswith('cuda') else 8, show_progress_bar=False,
            activation_fn=nn.Identity(),
        )).reshape(-1)


def criterion_reward(relevances, *, mode="threshold", weight=0.10, threshold=0.8, cap=0.30):
    """Ranking reward only: relevance scores do not establish facility truth."""
    if mode not in {"threshold", "continuous"}:
        raise ValueError("Unknown criterion scoring mode")
    if not all(math.isfinite(v) and 0 <= v <= 1 for v in (weight, threshold)):
        raise ValueError("Invalid criterion scoring settings")
    if cap is not None and not (math.isfinite(cap) and 0 <= cap <= 1):
        raise ValueError("Invalid criterion bonus cap")
    values = list(relevances)
    if not all(math.isfinite(v) and 0 <= v <= 1 for v in values):
        raise ValueError("Invalid criterion relevance")
    total = sum(values) if mode == "continuous" else sum(v >= threshold for v in values)
    return weight * total if cap is None else min(cap, weight * total)


def retrieve(records, query, requested_count, models, *, tokenize=vi_tokens, rrf_k=60,
             criteria=(), criterion_threshold=0.8, criterion_bonus=1.0,
             bonus_cap=None, return_full_window=False, criterion_scoring="continuous",
             rating=True, rating_bonus=1.0, candidate_limit=None, rating_families=RATING_FAMILIES,
             rating_review_share=DEFAULT_REVIEW_SHARE):
    # Planning can request a larger pool; legacy recommendation defaults stay
    # at ten candidates and a forty-item rerank window.
    if candidate_limit is not None and (type(candidate_limit) is not int or candidate_limit < 1):
        raise ValueError("Candidate limit must be a positive integer")
    if (not query.strip() or type(requested_count) is not int or requested_count < 1
            or (candidate_limit is None and requested_count > 50)):
        raise ValueError("Invalid query or requested count")
    if not 0<=criterion_threshold<=1 or not 0<=criterion_bonus<=1:
        raise ValueError('Invalid criterion scoring settings')
    criterion_reward([], mode=criterion_scoring, weight=criterion_bonus, threshold=criterion_threshold, cap=bonus_cap)
    rating_reward({}, enabled=rating, weight=rating_bonus)
    pois = unique_pois(records)
    if not pois:
        return []
    branch_count = min(len(pois), max(30, 3 * requested_count, 3 * (candidate_limit or 0)))
    candidate_count = min(len(pois), CANDIDATE_LIMIT if candidate_limit is None else candidate_limit)
    texts = [dense_text(poi) for poi in pois]
    documents = models.documents(texts)
    query_vector = models.encode([query])[0]
    # Explicit cosine normalization also validates injected/cache vectors.
    if documents.ndim != 2 or len(documents) != len(pois) or query_vector.ndim != 1:
        raise ValueError("Invalid embedding shape")
    if not np.isfinite(documents).all() or not np.isfinite(query_vector).all():
        raise ValueError("Non-finite embeddings")
    norms = np.linalg.norm(documents, axis=1)
    query_norm = np.linalg.norm(query_vector)
    if (norms == 0).any() or query_norm == 0:
        raise ValueError("Zero embedding")
    cosine = documents @ query_vector / (norms * query_norm)
    dense = sorted(range(len(pois)), key=lambda i: (-float(cosine[i]), poi_identity(pois[i])))[:branch_count]
    lexical = bm25_rank(pois, query, branch_count, tokenize)
    fused, fused_scores = rrf([lexical, dense], rrf_k)
    # Score the wider RRF window before selecting the final ten candidates.
    # return_full_window keeps this complete window available for offline audits.
    window_limit = 40 if candidate_limit is None else max(40, 3 * candidate_limit)
    rerank_window = fused[:window_limit]
    scores = models.rerank(query, [texts[i] for i in rerank_window])
    if len(scores) != len(rerank_window) or not all(math.isfinite(float(s)) for s in scores):
        raise ValueError("Invalid reranker scores")
    # Reranker relevance transformed with sigmoid; not a calibrated facility probability.
    def sigmoid(value):
        value=float(value)
        return 1/(1+math.exp(-value)) if value>=0 else math.exp(value)/(1+math.exp(value))
    criterion_rows=[[] for _ in rerank_window]
    for criterion in criteria:
        criterion_query=criterion.query if hasattr(criterion,'query') else criterion['query']
        values=models.rerank(criterion_query,[texts[i] for i in rerank_window])
        if len(values)!=len(rerank_window) or not all(math.isfinite(float(v)) for v in values):
            raise ValueError('Invalid criterion reranker scores')
        for row,value in zip(criterion_rows,values,strict=True):
            normalized=sigmoid(value)
            row.append({'query':criterion_query,'relevance':normalized,
                        'threshold_match':normalized>=criterion_threshold})
    scored=[]
    rating_scores={index: rating_reward(pois[index],
        enabled=rating and (rating_families is None or bool(set(pois[index].get('family') or []) & set(rating_families))),
        weight=rating_bonus) for index in rerank_window}
    blend_candidate_ratings(rating_scores.values(), rating_review_share)
    for pos,(index,score) in enumerate(zip(rerank_window,scores,strict=True)):
        base=sigmoid(score)
        bonus=criterion_reward((c['relevance'] for c in criterion_rows[pos]), mode=criterion_scoring,
                               weight=criterion_bonus, threshold=criterion_threshold, cap=bonus_cap)
        scored.append((index,float(score),base,bonus,base+bonus+rating_scores[index]['bonus'],criterion_rows[pos]))
    reranked = sorted(scored, key=lambda pair: (-pair[4], -pair[2], -fused_scores[pair[0]], pair[0]))
    return [
        {"poi": pois[i], "scores": {
            "bm25_rank": lexical.index(i) + 1 if i in lexical else None,
            "dense_rank": dense.index(i) + 1 if i in dense else None,
            "rrf": fused_scores[i], "rerank": score, 'rerank_normalized':base,
            'criteria':criterion_scores, 'criterion_bonus':bonus, 'final':final,
            'criterion_scoring':criterion_scoring,
            'rating':rating_scores[i],
        }} for i, score, base, bonus, final, criterion_scores in
        (reranked if return_full_window else reranked[:candidate_count])
    ]

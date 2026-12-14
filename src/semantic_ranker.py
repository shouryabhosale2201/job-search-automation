from __future__ import annotations

import logging
import math
import os
import re
from collections import Counter
from typing import Dict, List, Optional, Sequence, Tuple

from src.models import JobPosting

logger = logging.getLogger(__name__)

# Embedding models tried in order when GEMINI_API_KEY is available
GEMINI_EMBEDDING_MODELS = ("gemini-embedding-001", "text-embedding-004")

STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "in", "on", "at", "to", "for", "of", "with",
    "by", "from", "as", "is", "are", "was", "were", "be", "been", "being", "have", "has",
    "had", "do", "does", "did", "will", "would", "should", "can", "could", "may", "might",
    "we", "you", "your", "our", "they", "their", "this", "that", "these", "those", "it",
    "its", "about", "into", "over", "under", "through", "across", "using", "used", "use",
    "work", "working", "team", "role", "experience", "years", "strong", "ability", "skills",
    "build", "building", "develop", "developing", "engineer", "engineering", "software",
}

TOKEN_PATTERN = re.compile(r"[a-z0-9][a-z0-9.+#/-]{1,}")


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Compute cosine similarity in [0.0, 1.0] for two numeric vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (norm_a * norm_b)))


def _tokenize_with_bigrams(text: str) -> List[str]:
    """Tokenize into clean unigrams + technical bigrams for high-signal local TF-IDF."""
    raw_tokens = [t.strip(".-/") for t in TOKEN_PATTERN.findall(text.lower())]
    unigrams = [t for t in raw_tokens if len(t) >= 2 and t not in STOPWORDS]
    bigrams = [f"{unigrams[i]}_{unigrams[i + 1]}" for i in range(len(unigrams) - 1)]
    return unigrams + bigrams


def compute_tfidf_similarities(profile_text: str, job_texts: List[str]) -> List[float]:
    """
    Pure-Python TF-IDF cosine similarity between candidate profile text and each job description.
    Fast, zero heavy ML dependencies, works offline/in CI as a reliable semantic fallback.
    """
    if not job_texts:
        return []

    docs = [profile_text] + job_texts
    tokenized = [_tokenize_with_bigrams(doc) for doc in docs]
    num_docs = len(docs)

    df: Counter = Counter()
    for tokens in tokenized:
        df.update(set(tokens))

    idf: Dict[str, float] = {
        term: math.log((1.0 + num_docs) / (1.0 + freq)) + 1.0
        for term, freq in df.items()
    }

    def to_tfidf(tokens: List[str]) -> Dict[str, float]:
        if not tokens:
            return {}
        tf = Counter(tokens)
        total = float(len(tokens))
        return {term: (count / total) * idf[term] for term, count in tf.items()}

    def sparse_cosine(a: Dict[str, float], b: Dict[str, float]) -> float:
        if not a or not b:
            return 0.0
        dot = sum(val * b.get(term, 0.0) for term, val in a.items())
        norm_a = math.sqrt(sum(v * v for v in a.values()))
        norm_b = math.sqrt(sum(v * v for v in b.values()))
        if norm_a == 0.0 or norm_b == 0.0:
            return 0.0
        return max(0.0, min(1.0, dot / (norm_a * norm_b)))

    profile_vec = to_tfidf(tokenized[0])
    return [round(sparse_cosine(profile_vec, to_tfidf(tok)), 4) for tok in tokenized[1:]]


def _compute_gemini_embedding_similarities(
    profile_text: str,
    job_texts: List[str],
    api_key: str,
) -> Optional[Tuple[List[float], str]]:
    """Compute dense embedding cosine similarity via Google Gemini Embeddings API."""
    from google import genai

    client = genai.Client(api_key=api_key)
    contents = [profile_text[:6000]] + [t[:6000] for t in job_texts]

    for model_name in GEMINI_EMBEDDING_MODELS:
        try:
            resp = client.models.embed_content(model=model_name, contents=contents)
            embeddings = getattr(resp, "embeddings", None)
            if not embeddings or len(embeddings) != len(contents):
                continue
            vectors = [list(e.values) for e in embeddings]
            profile_vec = vectors[0]
            sims = [round(cosine_similarity(profile_vec, vec), 4) for vec in vectors[1:]]
            return sims, f"gemini:{model_name}"
        except Exception as exc:  # noqa: BLE001
            logger.debug("Gemini embedding model %s unavailable (%s); trying fallback.", model_name, exc)
            continue

    return None


def compute_semantic_similarities(
    profile_text: str,
    jobs: List[JobPosting],
    allow_api: bool = True,
) -> Tuple[List[float], str]:
    """
    Compute semantic similarity [0.0, 1.0] between candidate profile and each candidate JobPosting.
    Prefers Gemini dense embeddings when GEMINI_API_KEY is available and allow_api=True;
    otherwise seamlessly falls back to pure-Python TF-IDF unigram+bigram cosine similarity.
    """
    if not jobs:
        return [], "none"

    job_texts = [f"{j.title}\n{j.description}" for j in jobs]
    enabled = os.getenv("ENABLE_SEMANTIC_RANKING", "true").strip().lower() not in ("0", "false", "no")
    if not enabled:
        return [0.0] * len(jobs), "disabled"

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if allow_api and api_key:
        gemini_result = _compute_gemini_embedding_similarities(profile_text, job_texts, api_key)
        if gemini_result is not None:
            sims, method = gemini_result
            logger.info("Computed semantic similarity for %d job(s) using %s.", len(jobs), method)
            return sims, method

    sims = compute_tfidf_similarities(profile_text, job_texts)
    logger.info("Computed semantic similarity for %d job(s) using local TF-IDF fallback.", len(jobs))
    return sims, "tfidf"

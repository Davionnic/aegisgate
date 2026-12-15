"""Zero-dependency deterministic 256-dim L2-normalized semantic embedder."""

from __future__ import annotations

import hashlib
import math
import re

EMBEDDING_DIM = 256

_TOKEN_RE = re.compile(r"[a-z0-9]+")

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "about",
        "after",
        "again",
        "all",
        "am",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "because",
        "been",
        "before",
        "being",
        "between",
        "but",
        "by",
        "can",
        "could",
        "describe",
        "did",
        "do",
        "does",
        "doing",
        "explain",
        "for",
        "from",
        "get",
        "give",
        "had",
        "has",
        "have",
        "having",
        "he",
        "help",
        "her",
        "here",
        "him",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "know",
        "make",
        "may",
        "me",
        "might",
        "must",
        "my",
        "need",
        "of",
        "off",
        "on",
        "or",
        "our",
        "out",
        "please",
        "shall",
        "she",
        "should",
        "show",
        "tell",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "under",
        "until",
        "use",
        "want",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "work",
        "works",
        "would",
        "you",
        "your",
    }
)

_SYNONYMS: dict[str, str] = {
    # Billing periods
    "yearly": "annual",
    "annual": "annual",
    "annually": "annual",
    "year": "annual",
    "monthly": "monthly",
    "month": "monthly",
    # Policy / rules
    "rule": "policy",
    "rules": "policy",
    "policy": "policy",
    "policies": "policy",
    "guideline": "policy",
    "guidelines": "policy",
    "term": "policy",
    "terms": "policy",
    "regulation": "policy",
    "regulations": "policy",
    # Refund / reimbursement
    "refund": "refund",
    "refunds": "refund",
    "refunded": "refund",
    "refunding": "refund",
    "reimburse": "refund",
    "reimbursement": "refund",
    "reimbursements": "refund",
    "reimbursed": "refund",
    "moneyback": "refund",
    "return": "refund",
    "creditback": "refund",
    # Cost / pricing
    "cost": "cost",
    "costs": "cost",
    "price": "cost",
    "prices": "cost",
    "pricing": "cost",
    "fee": "cost",
    "fees": "cost",
    "charge": "cost",
    "charges": "cost",
    "rate": "cost",
    "rates": "cost",
    "billing": "cost",
    "bill": "cost",
    "expense": "cost",
    "expenses": "cost",
    # Latency / speed
    "latency": "latency",
    "delay": "latency",
    "delays": "latency",
    "speed": "latency",
    "slow": "latency",
    "slowness": "latency",
    "fast": "latency",
    "responsiveness": "latency",
    "ttft": "latency",
    "duration": "latency",
    # Cancellation
    "cancel": "cancel",
    "cancels": "cancel",
    "canceled": "cancel",
    "cancelled": "cancel",
    "canceling": "cancel",
    "cancelling": "cancel",
    "cancellation": "cancel",
    "cancellations": "cancel",
    "terminate": "cancel",
    "termination": "cancel",
    "unsubscribe": "cancel",
    "stop": "cancel",
    # Subscription / plan
    "subscription": "subscription",
    "subscriptions": "subscription",
    "plan": "subscription",
    "plans": "subscription",
    "tier": "subscription",
    "tiers": "subscription",
    "membership": "subscription",
    "memberships": "subscription",
    "package": "subscription",
    "packages": "subscription",
    # Support / errors / security / limits
    "support": "support",
    "assistance": "support",
    "contact": "support",
    "error": "error",
    "errors": "error",
    "bug": "error",
    "bugs": "error",
    "issue": "error",
    "issues": "error",
    "problem": "error",
    "problems": "error",
    "failure": "error",
    "failures": "error",
    "fault": "error",
    "faults": "error",
    "outage": "error",
    "security": "security",
    "secure": "security",
    "privacy": "security",
    "private": "security",
    "protect": "security",
    "protection": "security",
    "encrypt": "security",
    "encryption": "security",
    "limit": "limit",
    "limits": "limit",
    "quota": "limit",
    "quotas": "limit",
    "cap": "limit",
    "caps": "limit",
    "threshold": "limit",
    "throttle": "limit",
    "budget": "budget",
    "budgets": "budget",
    "spend": "budget",
    "spending": "budget",
    "invoice": "invoice",
    "invoices": "invoice",
    "receipt": "invoice",
    "receipts": "invoice",
    "payment": "invoice",
    "payments": "invoice",
    "enterprise": "enterprise",
    "business": "enterprise",
    "company": "enterprise",
    "organization": "enterprise",
    "corporate": "enterprise",
    "customer": "customer",
    "customers": "customer",
    "client": "customer",
    "clients": "customer",
    "user": "customer",
    "users": "customer",
}

_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("ations", ""),
    ("ation", ""),
    ("ments", ""),
    ("ment", ""),
    ("ness", ""),
    ("ings", ""),
    ("ing", ""),
    ("ies", "y"),
    ("ied", "y"),
    ("es", ""),
    ("ed", ""),
    ("ly", ""),
    ("er", ""),
    ("s", ""),
)


def _stem(word: str) -> str:
    """Apply lightweight deterministic English suffix stripping."""
    if word in _SYNONYMS:
        return _SYNONYMS[word]
    if len(word) <= 3:
        return word
    for suffix, replacement in _SUFFIXES:
        if word.endswith(suffix) and (len(word) - len(suffix) + len(replacement)) >= 3:
            stemmed = word[: -len(suffix)] + replacement
            return _SYNONYMS.get(stemmed, stemmed)
    return word


def _hash_feature(feature: str) -> tuple[int, float]:
    """Deterministically map a feature string to (bucket_index, sign)."""
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    raw_int = int.from_bytes(digest, byteorder="big")
    bucket = raw_int % EMBEDDING_DIM
    sign = 1.0 if ((raw_int >> 32) & 1) == 0 else -1.0
    return bucket, sign


def _canonicalize_tokens(text: str) -> list[str]:
    """Tokenize, remove stopwords, stem, and map synonyms to canonical forms."""
    raw_tokens = _TOKEN_RE.findall(text.lower())
    if not raw_tokens:
        return []
    filtered = [_stem(tok) for tok in raw_tokens if tok not in _STOPWORDS]
    if not filtered:
        filtered = [_stem(tok) for tok in raw_tokens]
    return filtered


def embed_text(text: str) -> list[float]:
    """Produce a deterministic 256-dim L2-normalized semantic vector."""
    tokens = _canonicalize_tokens(text)
    vec = [0.0] * EMBEDDING_DIM
    if not tokens:
        return vec

    for token in tokens:
        bucket, sign = _hash_feature(f"tok:{token}")
        vec[bucket] += 3.0 * sign

        padded = f"^{token}$"
        if len(padded) >= 3:
            for idx in range(len(padded) - 2):
                trigram = padded[idx : idx + 3]
                t_bucket, t_sign = _hash_feature(f"tri:{trigram}")
                vec[t_bucket] += 0.45 * t_sign

    if len(tokens) >= 2:
        sorted_pairs = sorted({f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1)})
        for pair in sorted_pairs:
            b_bucket, b_sign = _hash_feature(f"bi:{pair}")
            vec[b_bucket] += 0.35 * b_sign

    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return vec
    return [v / norm for v in vec]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two equal-length embedding vectors."""
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    score = dot / (norm_a * norm_b)
    return max(-1.0, min(1.0, score))

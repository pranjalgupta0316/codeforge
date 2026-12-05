"""Lexical code search with light natural-language handling.

This is deliberately a transparent ranking (identifier-aware tokens + a small synonym
table), not embeddings: results can always be explained by the matched terms.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass

STOPWORDS = {
    "a",
    "an",
    "the",
    "is",
    "are",
    "where",
    "what",
    "which",
    "how",
    "does",
    "do",
    "of",
    "in",
    "on",
    "for",
    "to",
    "and",
    "or",
    "that",
    "this",
    "it",
    "be",
    "by",
    "with",
    "from",
    "code",
    "function",
    "functions",
    "class",
    "file",
    "files",
    "find",
    "show",
    "me",
    "handled",
    "handle",
    "implemented",
    "defined",
    "located",
    "there",
    "any",
    "all",
    "we",
    "i",
    "my",
    "our",
    "get",
}

SYNONYMS = {
    "auth": ["authentication", "login", "token", "session", "oauth", "password"],
    "authentication": ["auth", "login", "token", "session"],
    "login": ["auth", "signin", "session"],
    "db": ["database", "sql", "query", "session", "model"],
    "database": ["db", "sql", "query", "model", "repository"],
    "error": ["exception", "raise", "fail", "handler"],
    "errors": ["error", "exception"],
    "config": ["settings", "configuration", "env"],
    "settings": ["config", "configuration"],
    "test": ["tests", "spec", "pytest"],
    "route": ["router", "endpoint", "api", "handler"],
    "api": ["route", "router", "endpoint"],
    "user": ["users", "account", "profile"],
    "payment": ["payments", "billing", "charge", "invoice"],
    "cache": ["redis", "memo", "caching"],
    "parse": ["parser", "parsing"],
    "upload": ["file", "storage"],
    "email": ["mail", "smtp", "notification"],
}


def split_identifier(text: str) -> list[str]:
    """'parseHTTPRequest_body' -> ['parse', 'http', 'request', 'body']"""
    parts = re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", text)
    return [p.lower() for p in parts if p]


def _stem(token: str) -> str:
    """Tiny suffix stripper so 'authenticated', 'authenticate' and 'authenticates' meet."""
    for suffix in ("ing", "ers", "er", "es", "s", "ed"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            token = token[: -len(suffix)]
            break
    if token.endswith("e") and len(token) > 4:
        token = token[:-1]
    return token


def query_terms(query: str) -> dict[str, float]:
    """Return term -> weight. Original terms weigh 1.0, synonyms 0.4."""
    terms: dict[str, float] = {}
    for raw in re.findall(r"[A-Za-z0-9_]+", query):
        for token in split_identifier(raw) or [raw.lower()]:
            if token in STOPWORDS or len(token) < 2:
                continue
            terms[_stem(token)] = 1.0
            for syn in SYNONYMS.get(token, []):
                terms.setdefault(_stem(syn), 0.4)
    return terms


@dataclass
class SearchDoc:
    key: str
    name: str
    path: str
    doc: str | None
    payload: dict


def search(docs: list[SearchDoc], query: str, limit: int = 30) -> list[dict]:
    terms = query_terms(query)
    if not terms:
        return []
    tokenized = []
    df: Counter[str] = Counter()
    for d in docs:
        name_tokens = {_stem(t) for t in split_identifier(d.name)}
        path_tokens = {_stem(t) for t in split_identifier(d.path.replace("/", " "))}
        doc_tokens = {_stem(t) for t in split_identifier(d.doc or "")[:200]}
        tokenized.append((d, name_tokens, path_tokens, doc_tokens))
        for t in name_tokens | path_tokens | doc_tokens:
            if t in terms:
                df[t] += 1
    n = max(len(docs), 1)
    scored = []
    for d, name_t, path_t, doc_t in tokenized:
        score = 0.0
        matched = []
        for term, weight in terms.items():
            idf = math.log(1 + n / (1 + df[term]))
            hit = 3.0 * (term in name_t) + 1.5 * (term in path_t) + 1.0 * (term in doc_t)
            if hit:
                score += weight * idf * hit
                matched.append(term)
        if score > 0:
            if d.name.lower() == query.strip().lower():
                score *= 2
            scored.append((score, d, matched))
    scored.sort(key=lambda item: -item[0])
    return [{**d.payload, "score": round(s, 3), "matched_terms": m} for s, d, m in scored[:limit]]

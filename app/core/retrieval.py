import json
import re
from collections import Counter
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

import numpy as np
from fastembed import TextEmbedding
from rank_bm25 import BM25Okapi


def terms(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


def chunks(text: str):
    # Keep adjacent context and preserve paragraph boundaries when possible.
    start = 0
    while start < len(text):
        end = min(len(text), start + 900)
        if end < len(text):
            boundary = text.rfind("\n", start + 500, end)
            if boundary > 0:
                end = boundary
        passage = text[start:end].strip()
        if passage and terms(passage):
            yield passage
        if end == len(text):
            break
        start = end - 120


class KnowledgeBase:
    def __init__(self, directory: str, cache: str):
        self.passages = []
        for path in sorted(Path(directory).glob("*")):
            if (
                path.is_symlink()
                or not path.is_file()
                or path.suffix.lower() not in (".txt", ".md")
            ):
                continue
            if path.stat().st_size > 1_000_000:
                raise ValueError("Document exceeds 1 MB")
            for number, text in enumerate(
                chunks(path.read_text(encoding="utf-8-sig")), 1
            ):
                self.passages.append(
                    {"document": path.name, "passage": number, "excerpt": text}
                )
                if len(self.passages) > 5000:
                    raise ValueError("Knowledge base exceeds 5000 passages")
        if not self.passages:
            raise ValueError("No usable documents in KNOWLEDGE_DIR")
        self.version = sha256(json.dumps(self.passages).encode()).hexdigest()
        texts = [passage["excerpt"] for passage in self.passages]
        self.keywords = BM25Okapi([terms(text) for text in texts])
        self.embedder = TextEmbedding(
            "BAAI/bge-small-en-v1.5", cache_dir=cache, threads=2, local_files_only=True
        )
        self.vectors = np.stack(list(self.embedder.passage_embed(texts, batch_size=32)))
        self.query_vectors = lru_cache(maxsize=256)(self._embed_queries)

    def _embed_queries(self, queries: tuple[str, ...]):
        return tuple(self.embedder.query_embed(queries))

    def retrieve(self, queries: list[str]) -> list[dict]:
        scores = Counter()
        unique = tuple(dict.fromkeys(queries))
        for query, vector in zip(unique, self.query_vectors(unique)):
            lexical = self.keywords.get_scores(terms(query))
            semantic = self.vectors @ vector
            for ranking in (lexical, semantic):
                for rank, index in enumerate(
                    np.argsort(-ranking, kind="stable")[:12], 1
                ):
                    if ranking[index] > 0:
                        scores[index] += 1 / (60 + rank)
        return [self.passages[index] for index, _ in scores.most_common(6)]

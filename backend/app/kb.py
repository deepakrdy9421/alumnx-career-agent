"""Knowledge base: read the Alumnx Google Doc, split it by heading, and search it two ways."""
import asyncio
import hashlib
import logging
import math
import re
from collections import Counter

import httpx
import numpy as np

from . import config
from .db import KBIndex, Session, now
from .llm import LLMUnavailable, Meter, embed

log = logging.getLogger("kb")
MAX_CHARS = 1800


def _clean(line: str) -> str:
    line = re.sub(r"!\[[^\]]*\]\[[^\]]*\]", "", line)          # image references
    line = re.sub(r"\\([^\w\s])", r"\1", line)                  # "\." -> "."
    return re.sub(r"\*\*|__", "", line).rstrip()


def split_markdown(md: str) -> list[dict]:
    """One chunk per heading. The heading path travels with the text so every chunk makes sense alone."""
    path: list[str] = []
    sections: list[tuple[str, list[str]]] = [("Overview", [])]
    for raw in md.splitlines():
        if re.match(r"^\[[^\]]+\]:\s*<?data:", raw):            # embedded image data
            continue
        line = _clean(raw)
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m and m.group(2).strip():
            level = len(m.group(1))
            path = path[:level - 1] + [""] * (level - 1 - len(path)) + [m.group(2).strip()]
            sections.append((" > ".join(p for p in path if p), []))
        elif line.strip() and not re.fullmatch(r"[|\s:\-]+", line):
            sections[-1][1].append(line.strip())
    chunks = []
    for title, lines in sections:
        part, size = [], 0
        header = lines[0] if lines and lines[0].startswith("|") else None
        for line in lines:
            if part and size + len(line) > MAX_CHARS:
                chunks.append({"title": title, "text": "\n".join(part)})
                part = [header] if header and line.startswith("|") else []   # repeat the table header
                size = sum(map(len, part))
            part.append(line)
            size += len(line)
        if part:
            chunks.append({"title": title, "text": "\n".join(part)})
    return chunks


def tokenize(text: str) -> list[str]:
    text = re.sub(r"(?<=\d),(?=\d)", "", text.lower())          # 20,060 -> 20060
    words = re.findall(r"[a-z0-9]+", text)
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words]


class BM25:
    """Standard keyword ranking. Good at exact names, fees and dates."""
    def __init__(self, docs: list[list[str]], k1=1.5, b=0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = sum(self.len) / max(len(docs), 1) or 1
        df = Counter(w for d in docs for w in set(d))
        self.idf = {w: math.log(1 + (len(docs) - n + 0.5) / (n + 0.5)) for w, n in df.items()}

    def scores(self, query: list[str]) -> np.ndarray:
        out = []
        for tf, n in zip(self.tf, self.len):
            norm = self.k1 * (1 - self.b + self.b * n / self.avg)
            out.append(sum(self.idf[w] * tf[w] * (self.k1 + 1) / (tf[w] + norm) for w in set(query) if w in tf))
        return np.array(out)


class KnowledgeBase:
    def __init__(self):
        self.chunks: list[dict] = []
        self.bm25: BM25 | None = None
        self.vectors: np.ndarray | None = None

    def _set(self, chunks: list[dict]) -> None:
        self.bm25 = BM25([tokenize(c["title"] + " " + c["text"]) for c in chunks])
        if chunks and all(c.get("vector") for c in chunks):
            v = np.array([c["vector"] for c in chunks], dtype=np.float32)
            self.vectors = v / np.linalg.norm(v, axis=1, keepdims=True)
        else:
            self.vectors = None
        self.chunks = chunks

    def load_saved(self) -> str | None:
        with Session() as s:
            row = s.get(KBIndex, 1)
        if row:
            self._set(row.chunks)
            return row.fingerprint
        return None

    async def refresh(self) -> None:
        """Fetch the document. Only embed it again if the text has changed."""
        saved = self.load_saved()
        async with httpx.AsyncClient(follow_redirects=True, timeout=30) as http:
            res = await http.get(config.KB_URL)
            res.raise_for_status()
        await self.index(res.content.decode("utf-8"), saved)

    async def index(self, md: str, saved: str | None = None) -> None:
        chunks = split_markdown(md)
        if len(chunks) < 5:
            raise ValueError("The knowledge base looks empty; keeping the previous version")
        text = config.EMBED_MODEL + "".join(c["title"] + c["text"] for c in chunks)
        fingerprint = hashlib.sha256(text.encode()).hexdigest()
        if fingerprint == saved and self.vectors is not None:
            return
        meter = Meter()
        try:
            vectors = await embed([f"{c['title']}\n{c['text']}" for c in chunks], "RETRIEVAL_DOCUMENT", meter, "kb_indexing")
            for c, v in zip(chunks, vectors):
                c["vector"] = [round(x, 6) for x in v]
        except LLMUnavailable:
            log.warning("Embeddings unavailable; using keyword search only until the next refresh")
        self._set(chunks)
        from .store import save_usage
        save_usage(meter)
        with Session() as s:
            s.merge(KBIndex(id=1, fingerprint=fingerprint, chunks=chunks, updated_at=now()))
            s.commit()
        log.info("Knowledge base ready: %d chunks", len(chunks))

    async def keep_fresh(self) -> None:
        while True:
            wait = config.KB_REFRESH_HOURS * 3600
            try:
                await self.refresh()
                if self.vectors is None:
                    wait = 300
            except Exception as e:
                log.warning("Knowledge base refresh failed: %s", e)
                wait = 300
            await asyncio.sleep(wait)

    async def search(self, query: str, meter: Meter, k: int = 5) -> list[dict]:
        """Merge the keyword ranking and the meaning ranking with reciprocal rank fusion."""
        if not self.chunks:
            raise LookupError("knowledge base not loaded")
        fused = np.zeros(len(self.chunks))
        kw = self.bm25.scores(tokenize(query))
        for rank, i in enumerate(np.argsort(-kw)[:20]):
            if kw[i] > 0:
                fused[i] += 1 / (60 + rank)
        if self.vectors is not None:
            try:
                q = np.array((await embed([query], "RETRIEVAL_QUERY", meter, "kb_search"))[0])
                sim = self.vectors @ (q / np.linalg.norm(q))
                for rank, i in enumerate(np.argsort(-sim)[:20]):
                    fused[i] += 1 / (60 + rank)
            except LLMUnavailable:
                log.warning("Query embedding failed; keyword search only")
        best = [i for i in np.argsort(-fused)[:k] if fused[i] > 0]
        # Related facts often sit one heading away: fees in "3. Programs", dates in "3.1 Accelerator".
        # So each result, best first, brings its parent section and its first two subsections.
        first = {}
        for i, c in enumerate(self.chunks):
            first.setdefault(c["title"], i)
        for i in list(best):
            title = self.chunks[i]["title"]
            parent = [first[p] for p in [title.rpartition(" > ")[0]] if p in first]
            children = [n for t, n in first.items() if t.rpartition(" > ")[0] == title][:2]
            for n in parent + children:
                if n not in best and len(best) < k + 5:
                    best.append(n)
        return [{"title": self.chunks[i]["title"], "text": self.chunks[i]["text"]} for i in best]


kb = KnowledgeBase()

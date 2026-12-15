"""Base locale de documents de référence, indexée par empreintes (SQLite).

Un seul fichier SQLite, utilisable aussi bien sur le serveur que sur le PC de
l'étudiant. Le texte des sources est stocké compressé pour afficher les passages
correspondants dans le rapport.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .fingerprint import FingerprintConfig, fingerprints
from .normalize import detect_language, tokenize_words

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents (
    id          INTEGER PRIMARY KEY,
    title       TEXT NOT NULL,
    source      TEXT NOT NULL,          -- 'local', 'wikipedia', 'hal', …
    url         TEXT,
    language    TEXT,
    word_count  INTEGER NOT NULL,
    content_sha TEXT NOT NULL UNIQUE,   -- évite les doublons
    added_at    REAL NOT NULL,
    text_z      BLOB NOT NULL           -- texte compressé (zlib)
);
CREATE TABLE IF NOT EXISTS fingerprints (
    hash   INTEGER NOT NULL,
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    pos    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fp_hash ON fingerprints(hash);
CREATE INDEX IF NOT EXISTS idx_fp_doc ON fingerprints(doc_id);
CREATE INDEX IF NOT EXISTS idx_doc_url ON documents(url);
CREATE TABLE IF NOT EXISTS sentence_vectors (
    doc_id  INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    model   TEXT NOT NULL,
    count   INTEGER NOT NULL,
    dim     INTEGER NOT NULL,
    spans   BLOB NOT NULL,              -- int64 (début, fin) par phrase
    vectors BLOB NOT NULL,              -- float16, count × dim
    PRIMARY KEY (doc_id, model)
);
"""


@dataclass(frozen=True, slots=True)
class CorpusDocument:
    id: int
    title: str
    source: str
    url: str | None
    language: str | None
    word_count: int
    added_at: float


@dataclass(frozen=True, slots=True)
class Hit:
    query_pos: int  # position du k-gram dans le document analysé
    doc_id: int
    source_pos: int  # position du k-gram dans la source


class Corpus:
    def __init__(self, path: str | Path, config: FingerprintConfig = FingerprintConfig()):
        self.path = str(path)
        self.config = config
        self._lock = threading.RLock()
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript(SCHEMA)
        self._check_config()

    def _check_config(self) -> None:
        wanted = f"{self.config.k},{self.config.w}"
        row = self._db.execute("SELECT value FROM meta WHERE key='kw'").fetchone()
        if row is None:
            self._db.execute("INSERT INTO meta VALUES ('kw', ?)", (wanted,))
            self._db.commit()
        elif row[0] != wanted:
            raise ValueError(
                f"Cette base a été créée avec k,w = {row[0]} ; impossible de l'utiliser avec {wanted}."
            )

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ------------------------------------------------------------------ #
    # Ajout / suppression
    # ------------------------------------------------------------------ #

    def add(self, title: str, text: str, *, source: str = "local", url: str | None = None) -> int:
        """Ajoute un document et renvoie son identifiant. Si le même texte est
        déjà présent, renvoie l'identifiant existant."""
        words = tokenize_words(text)
        sha = hashlib.sha256(" ".join(words).encode("utf-8")).hexdigest()
        with self._lock:
            row = self._db.execute("SELECT id FROM documents WHERE content_sha=?", (sha,)).fetchone()
            if row:
                return row[0]
            cur = self._db.execute(
                "INSERT INTO documents (title, source, url, language, word_count, content_sha, added_at, text_z)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (title, source, url, detect_language(words), len(words), sha, time.time(),
                 zlib.compress(text.encode("utf-8"), 6)),
            )
            doc_id = cur.lastrowid
            self._db.executemany(
                "INSERT INTO fingerprints (hash, doc_id, pos) VALUES (?, ?, ?)",
                ((h, doc_id, pos) for h, pos in fingerprints(words, self.config)),
            )
            self._db.commit()
            return doc_id

    def remove(self, doc_id: int) -> bool:
        with self._lock:
            cur = self._db.execute("DELETE FROM documents WHERE id=?", (doc_id,))
            self._db.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------ #
    # Lecture
    # ------------------------------------------------------------------ #

    def __len__(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM documents").fetchone()[0]

    def list(self) -> list[CorpusDocument]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, title, source, url, language, word_count, added_at FROM documents ORDER BY id"
            ).fetchall()
        return [CorpusDocument(*row) for row in rows]

    def get(self, doc_id: int) -> CorpusDocument | None:
        with self._lock:
            row = self._db.execute(
                "SELECT id, title, source, url, language, word_count, added_at FROM documents WHERE id=?",
                (doc_id,),
            ).fetchone()
        return CorpusDocument(*row) if row else None

    def find_by_url(self, url: str) -> int | None:
        with self._lock:
            row = self._db.execute("SELECT id FROM documents WHERE url=? LIMIT 1", (url,)).fetchone()
        return row[0] if row else None

    def get_vectors(self, doc_id: int, model: str):
        """Vecteurs des phrases d'un document (spans, vectors) ou None s'ils ne
        sont pas encore calculés pour ce modèle."""
        import numpy as np

        with self._lock:
            row = self._db.execute(
                "SELECT count, dim, spans, vectors FROM sentence_vectors WHERE doc_id=? AND model=?",
                (doc_id, model),
            ).fetchone()
        if row is None:
            return None
        count, dim, spans, vectors = row
        return (
            np.frombuffer(spans, dtype=np.int64).reshape(count, 2),
            np.frombuffer(vectors, dtype=np.float16).reshape(count, dim).astype(np.float32),
        )

    def put_vectors(self, doc_id: int, model: str, spans, vectors) -> None:
        import numpy as np

        dim = vectors.shape[1] if len(vectors) else 0
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO sentence_vectors (doc_id, model, count, dim, spans, vectors)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (doc_id, model, len(vectors), dim,
                 np.ascontiguousarray(spans, dtype=np.int64).tobytes(),
                 np.ascontiguousarray(vectors, dtype=np.float16).tobytes()),
            )
            self._db.commit()

    def ids_with_vectors(self, model: str) -> list[int]:
        with self._lock:
            rows = self._db.execute("SELECT doc_id FROM sentence_vectors WHERE model=?", (model,)).fetchall()
        return [r[0] for r in rows]

    def text(self, doc_id: int) -> str:
        with self._lock:
            row = self._db.execute("SELECT text_z FROM documents WHERE id=?", (doc_id,)).fetchone()
        if row is None:
            raise KeyError(doc_id)
        return zlib.decompress(row[0]).decode("utf-8")

    # ------------------------------------------------------------------ #
    # Recherche
    # ------------------------------------------------------------------ #

    def lookup(
        self,
        query: Iterable[tuple[int, int]],
        *,
        exclude_doc_ids: Iterable[int] = (),
        max_doc_frequency: float = 0.2,
        batch: int = 50_000,
    ) -> list[Hit]:
        """Cherche les empreintes `query` (empreinte, position) dans la base.

        Les empreintes présentes dans une trop grande part des documents (formules
        toutes faites du type « dans le cadre de la ») sont ignorées dès que la
        base contient au moins 20 documents.
        """
        excluded = set(exclude_doc_ids)
        query = list(query)
        hits: list[Hit] = []
        with self._lock:
            total_docs = len(self)
            if total_docs == 0 or not query:
                return hits
            limit = max(2, int(total_docs * max_doc_frequency)) if total_docs >= 20 else None
            db = self._db
            db.execute("CREATE TEMP TABLE IF NOT EXISTS q (hash INTEGER NOT NULL, qpos INTEGER NOT NULL)")
            try:
                for start in range(0, len(query), batch):
                    db.execute("DELETE FROM q")
                    db.executemany("INSERT INTO q VALUES (?, ?)", query[start : start + batch])
                    if limit is not None:
                        sql = (
                            "WITH common AS (SELECT f.hash FROM fingerprints f"
                            " WHERE f.hash IN (SELECT hash FROM q)"
                            " GROUP BY f.hash HAVING COUNT(DISTINCT f.doc_id) > ?)"
                            " SELECT q.qpos, f.doc_id, f.pos FROM q JOIN fingerprints f ON f.hash = q.hash"
                            " WHERE q.hash NOT IN (SELECT hash FROM common)"
                        )
                        rows = db.execute(sql, (limit,))
                    else:
                        rows = db.execute(
                            "SELECT q.qpos, f.doc_id, f.pos FROM q JOIN fingerprints f ON f.hash = q.hash"
                        )
                    hits.extend(Hit(qp, d, sp) for qp, d, sp in rows if d not in excluded)
            finally:
                db.execute("DELETE FROM q")
        return hits

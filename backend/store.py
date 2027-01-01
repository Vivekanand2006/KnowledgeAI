"""store.py — small persistent registry (documents, counters, saved texts), separated per owner.

ChromaDB keeps the vectors; this keeps everything else that must survive a restart:
the document list, summaries, dashboard counters and the full text of each document.

An "owner" is a user id when accounts are enabled, or the single shared owner "public" otherwise.
"""

import hashlib
import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_OWNER = "public"
COUNTERS = ("questions_asked", "comparisons_done", "reports_generated")
STORE_RECENT_QUESTIONS = os.getenv("STORE_RECENT_QUESTIONS", "true").lower() not in {"0", "false", "no"}


def _empty_owner() -> dict:
    return {"counters": {name: 0 for name in COUNTERS}, "recent_questions": []}


class Store:
    def __init__(self, root: str):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.texts_dir = self.root / "texts"
        self.texts_dir.mkdir(exist_ok=True)
        self.path = self.root / "registry.json"
        self._lock = threading.RLock()
        self._data = self._read()

    # ── persistence ──────────────────────────────────────────────────────────
    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError) as exc:
            logger.warning("Registry unreadable (%s); starting fresh.", exc)
            data = {}

        documents = []
        for doc in data.get("documents", []):
            if isinstance(doc, dict) and doc.get("name"):
                doc.setdefault("owner", DEFAULT_OWNER)   # version 1/2 registries had no owners
                documents.append(doc)

        owners = {}
        for owner, info in (data.get("owners") or {}).items():
            entry = _empty_owner()
            entry["counters"].update({k: int(v) for k, v in (info.get("counters") or {}).items() if k in COUNTERS})
            entry["recent_questions"] = [str(q) for q in info.get("recent_questions", [])][-10:]
            owners[owner] = entry
        if "owners" not in data and ("counters" in data or "recent_questions" in data):   # old single-owner layout
            entry = _empty_owner()
            entry["counters"].update({k: int(v) for k, v in (data.get("counters") or {}).items() if k in COUNTERS})
            entry["recent_questions"] = [str(q) for q in data.get("recent_questions", [])][-10:]
            owners[DEFAULT_OWNER] = entry
        return {"documents": documents, "owners": owners}

    def _write(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)  # atomic: a crash never leaves a half-written file

    def _owner(self, owner: str) -> dict:
        return self._data["owners"].setdefault(owner, _empty_owner())

    # ── documents ────────────────────────────────────────────────────────────
    def documents(self, owner: str = DEFAULT_OWNER) -> list[dict]:
        with self._lock:
            return [dict(d) for d in self._data["documents"] if d["owner"] == owner]

    def all_documents(self) -> list[dict]:
        with self._lock:
            return [dict(d) for d in self._data["documents"]]

    def get_document(self, owner: str, name: str) -> dict | None:
        with self._lock:
            return next((dict(d) for d in self._data["documents"] if d["owner"] == owner and d["name"] == name), None)

    def upsert_document(self, owner: str, meta: dict) -> None:
        with self._lock:
            docs = [d for d in self._data["documents"] if not (d["owner"] == owner and d["name"] == meta["name"])]
            docs.append({**meta, "owner": owner})
            self._data["documents"] = docs
            self._write()

    def remove_document(self, owner: str, name: str) -> None:
        with self._lock:
            self._data["documents"] = [d for d in self._data["documents"] if not (d["owner"] == owner and d["name"] == name)]
            self._write()
        self.delete_text(owner, name)

    def clear_documents(self, owner: str = DEFAULT_OWNER) -> None:
        with self._lock:
            names = [d["name"] for d in self._data["documents"] if d["owner"] == owner]
            self._data["documents"] = [d for d in self._data["documents"] if d["owner"] != owner]
            self._write()
        for name in names:
            self.delete_text(owner, name)

    # ── counters ─────────────────────────────────────────────────────────────
    def bump(self, owner: str, counter: str) -> None:
        with self._lock:
            counters = self._owner(owner)["counters"]
            counters[counter] = counters.get(counter, 0) + 1
            self._write()

    def log_question(self, owner: str, question: str) -> None:
        with self._lock:
            entry = self._owner(owner)
            entry["counters"]["questions_asked"] += 1
            if STORE_RECENT_QUESTIONS:
                entry["recent_questions"] = (entry["recent_questions"] + [question[:80]])[-10:]
            self._write()

    def forget_questions(self, owner: str) -> None:
        with self._lock:
            self._owner(owner)["recent_questions"] = []
            self._write()

    def delete_owner(self, owner: str) -> None:
        """Remove all owner-specific counters and question history."""
        with self._lock:
            self._data["owners"].pop(owner, None)
            self._write()

    def stats(self, owner: str = DEFAULT_OWNER) -> dict:
        with self._lock:
            docs = [{k: v for k, v in d.items() if k != "owner"} for d in self._data["documents"] if d["owner"] == owner]
            entry = self._owner(owner)
            return {
                "documents": docs,
                "total_documents": len(docs),
                **entry["counters"],
                "recent_questions": list(entry["recent_questions"]),
            }

    # ── full document text ───────────────────────────────────────────────────
    def _text_path(self, owner: str, name: str) -> Path:
        key = name if owner == DEFAULT_OWNER else f"{owner}\0{name}"   # "public" keeps the old file names
        return self.texts_dir / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".txt")

    def save_text(self, owner: str, name: str, text: str) -> None:
        self._text_path(owner, name).write_text(text, encoding="utf-8")

    def load_text(self, owner: str, name: str) -> str | None:
        try:
            return self._text_path(owner, name).read_text(encoding="utf-8")
        except OSError:
            return None

    def delete_text(self, owner: str, name: str) -> None:
        try:
            self._text_path(owner, name).unlink()
        except OSError:
            pass


def now_label() -> str:
    return datetime.now().strftime("%d %b %Y, %H:%M")

"""main.py — KnowledgeAI HTTP API (FastAPI)."""

import sys

if sys.version_info < (3, 10):
    raise SystemExit(f"KnowledgeAI needs Python 3.10 or newer (this is {sys.version.split()[0]}).")

import contextvars
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Literal, Optional

import uvicorn
from fastapi import Depends, FastAPI, File, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

import llm
from accounts import AccountStore, ForbiddenError, UnauthorizedError
from comparison import compare_documents
from errors import AppError, BadRequestError, NotFoundError, PayloadTooLargeError, UnsupportedMediaError
from extractors import SUPPORTED_EXTENSIONS, extension_of
from jobs import JobManager
from rag import get_kb
from report import delete_owner_reports, generate_report, report_path
from store import DEFAULT_OWNER

VERSION = "3.0.0"
MAX_UPLOAD_BYTES = int(float(os.getenv("MAX_UPLOAD_MB", "15")) * 1024 * 1024)
RATE_LIMIT_PER_MIN = int(os.getenv("RATE_LIMIT_PER_MIN", "30"))
AUTH_RATE_LIMIT_PER_MIN = int(os.getenv("AUTH_RATE_LIMIT_PER_MIN", "10"))


# ── Logging with a request id on every line ───────────────────────────────────
request_id_var: contextvars.ContextVar = contextvars.ContextVar("request_id", default="-")


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {"time": self.formatTime(record), "level": record.levelname, "logger": record.name,
                 "request_id": getattr(record, "request_id", "-"), "message": record.getMessage()}
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


def _configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.addFilter(_RequestIdFilter())
    if os.getenv("LOG_FORMAT", "text").lower() == "json":
        handler.setFormatter(_JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(os.getenv("LOG_LEVEL", "INFO"))


_configure_logging()
logger = logging.getLogger("knowledgeai")


# ── Mode switches (read on every call so they can be changed in tests) ────────
def accounts_enabled() -> bool:
    return os.getenv("ENABLE_ACCOUNTS", "false").lower() in {"1", "true", "yes"}


def registration_open() -> bool:
    return os.getenv("ALLOW_REGISTRATION", "true").lower() in {"1", "true", "yes"}


def _access_key() -> str:
    return os.getenv("APP_ACCESS_KEY", "").strip()


def auth_mode() -> str:
    return "accounts" if accounts_enabled() else ("key" if _access_key() else "none")


_accounts: AccountStore | None = None
_accounts_lock = threading.Lock()


def get_accounts() -> AccountStore:
    global _accounts
    with _accounts_lock:
        if _accounts is None:
            _accounts = AccountStore(str(get_kb().store.root))
        return _accounts


jobs = JobManager()


# ── Startup ───────────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    kb = get_kb()   # open ChromaDB and rebuild the in-memory indexes
    if os.getenv("WARMUP_EMBEDDINGS", "true").lower() not in {"0", "false", "no"}:
        threading.Thread(target=kb.warm_up, daemon=True, name="embedding-warmup").start()
    if not llm.is_configured():
        logger.warning("GROQ_API_KEY is not set: uploads work, but AI answers are unavailable.")
    if accounts_enabled():
        get_accounts()
        logger.info("Accounts are enabled (registration %s).", "open" if registration_open() else "closed")
    yield


app = FastAPI(title="KnowledgeAI — Document Assistant", version=VERSION, lifespan=lifespan)


def _parse_origins(raw: str) -> list:
    """Comma-separated origins; a trailing slash is removed because browsers never send one."""
    return [o.strip().rstrip("/") or "*" for o in raw.split(",") if o.strip()]


_origins = _parse_origins(os.getenv(
    "ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000"
))
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if "*" in _origins else _origins,
    allow_origin_regex=os.getenv("ALLOWED_ORIGIN_REGEX") or None,   # e.g. https://.*\.vercel\.app
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Accept", "X-Access-Key", "Authorization", "X-Request-ID"],
    expose_headers=["X-Request-ID", "Retry-After"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    supplied = request.headers.get("X-Request-ID", "")
    request_id = supplied if re.fullmatch(r"[A-Za-z0-9_-]{4,64}", supplied) else uuid.uuid4().hex[:12]
    token = request_id_var.set(request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    finally:
        request_id_var.reset(token)
    response.headers["X-Request-ID"] = request_id
    if request.url.path != "/health":
        logger.info("%s %s -> %s in %dms [%s]", request.method, request.url.path, response.status_code,
                    (time.perf_counter() - started) * 1000, request_id)
    return response


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status_code, headers=exc.headers)


# ── Access control and rate limiting ──────────────────────────────────────────
def get_owner(request: Request) -> str:
    """Who is calling? A signed-in user (accounts mode), the shared owner (open or access-key mode)."""
    if accounts_enabled():
        header = request.headers.get("Authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        user = get_accounts().user_from_token(token) if token else None
        if not user:
            raise UnauthorizedError("Please sign in to continue.")
        return user["id"]
    expected = _access_key()
    if expected:
        supplied = request.headers.get("X-Access-Key") or ""   # header only: keys in URLs leak into logs
        if not secrets.compare_digest(supplied.encode(), expected.encode()):
            raise UnauthorizedError("A valid access key is required.")
    return DEFAULT_OWNER


_hits: dict = defaultdict(deque)
_hits_lock = threading.Lock()


def _limit(key: str, limit: int, message: str) -> None:
    """Sliding-window limit: at most `limit` calls per minute for this key."""
    if limit <= 0:
        return
    now = time.monotonic()
    with _hits_lock:
        window = _hits[key]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= limit:
            retry = max(1, int(60 - (now - window[0])))
            raise AppError(message, 429, {"Retry-After": str(retry)})
        window.append(now)
        if len(_hits) > 1000:   # forget clients that have been quiet for a minute
            for stale in [k for k, w in _hits.items() if not w or now - w[-1] > 60]:
                del _hits[stale]


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def rate_limit(request: Request) -> None:
    _limit(_client(request), RATE_LIMIT_PER_MIN, "Too many requests. Please slow down.")


def auth_rate_limit(request: Request) -> None:
    _limit(f"auth:{_client(request)}", AUTH_RATE_LIMIT_PER_MIN, "Too many sign-in attempts. Please wait a minute.")


def owner_only(request: Request) -> str:
    return get_owner(request)


def owner_limited(request: Request) -> str:
    owner = get_owner(request)
    rate_limit(request)
    return owner


# ── Models ────────────────────────────────────────────────────────────────────
class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    chat_history: list[ChatMessage] = Field(default_factory=list, max_length=40)
    doc_name: Optional[str] = None   # restrict the search to one document

    @field_validator("question")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Question must not be empty.")
        return value


class CompareRequest(BaseModel):
    doc1_name: str
    doc2_name: str


class ReportRequest(BaseModel):
    doc_name: Optional[str] = None
    report_type: str = "summary"


class Credentials(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


def _history(body: AskRequest) -> list:
    return [m.model_dump() for m in body.chat_history]


# ── Health ────────────────────────────────────────────────────────────────────
@app.get("/health")
def health():
    kb = get_kb()
    mode = auth_mode()
    data = {
        "status": "ok",
        "version": VERSION,
        "llm_configured": llm.is_configured(),
        "auth_mode": mode,
        "access_key_required": mode == "key",
        "registration_open": mode == "accounts" and registration_open(),
    }
    if mode != "accounts":   # never reveal anything about stored data to anonymous callers in accounts mode
        data.update(documents=len(kb.list_doc_names(DEFAULT_OWNER)), indexed=kb.chunk_count)
    return data


# ── Accounts ──────────────────────────────────────────────────────────────────
def _require_accounts() -> AccountStore:
    if not accounts_enabled():
        raise NotFoundError("Accounts are not enabled on this server.")
    return get_accounts()


@app.post("/auth/register", dependencies=[Depends(auth_rate_limit)])
def register(body: Credentials):
    accounts = _require_accounts()
    if not registration_open():
        raise ForbiddenError("Sign-ups are closed on this server.")
    user = accounts.register(body.email, body.password)
    return {"token": accounts.token_for(user), "user": user}


@app.post("/auth/login", dependencies=[Depends(auth_rate_limit)])
def login(body: Credentials):
    accounts = _require_accounts()
    user = accounts.login(body.email, body.password)
    return {"token": accounts.token_for(user), "user": user}


@app.get("/auth/me")
def me(owner: str = Depends(owner_only)):
    user = _require_accounts().get(owner)
    if not user:
        raise UnauthorizedError("Please sign in to continue.")
    return {"user": user}


@app.delete("/auth/me")
def delete_account(owner: str = Depends(owner_only)):
    """Erase the account and everything it owns: documents, vectors, counters, questions and reports."""
    accounts = _require_accounts()

    with jobs.owner_deletion(owner):
        kb = get_kb()
        kb.clear(owner)
        kb.store.delete_owner(owner)
        delete_owner_reports(owner)
        accounts.delete(owner)

    return {"message": "Your account and all of its data were deleted."}


# ── Documents ─────────────────────────────────────────────────────────────────
def _read_upload(file: UploadFile) -> tuple:
    name = os.path.basename((file.filename or "").replace("\\", "/")).strip()[:150]
    if not name:
        raise BadRequestError("The uploaded file has no name.")
    if extension_of(name) not in SUPPORTED_EXTENSIONS:
        raise UnsupportedMediaError(
            f"Unsupported file type. Supported: {', '.join('.' + e for e in SUPPORTED_EXTENSIONS)}."
        )
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise PayloadTooLargeError(f"File is too large. The limit is {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
    if not data:
        raise BadRequestError("The uploaded file is empty.")
    return name, data


@app.post("/upload")
def upload(file: UploadFile = File(...), owner: str = Depends(owner_limited)):
    """Process the file before responding. A large file may exceed a host's request timeout."""
    with jobs.owner_operation(owner):
        name, data = _read_upload(file)
        return get_kb().add_document(data, name, owner=owner)


@app.post("/uploads", status_code=202)
def start_upload(file: UploadFile = File(...), owner: str = Depends(owner_limited)):
    """Accept the file, process it in the background and let the browser poll /uploads/{job_id}."""
    name, data = _read_upload(file)
    kb = get_kb()
    job_id = jobs.submit(
        owner,
        name,
        lambda progress: kb.add_document(
            data,
            name,
            owner=owner,
            progress=progress,
            cancelled=progress.is_cancelled,
        ),
    )
    return {"job_id": job_id, "filename": name}


@app.get("/uploads/{job_id}")
def upload_status(job_id: str, owner: str = Depends(owner_only)):
    job = jobs.get(job_id, owner)
    if not job:
        raise NotFoundError("Upload not found.")
    return job


@app.get("/documents")
def list_documents(owner: str = Depends(owner_only)):
    return {"documents": get_kb().store.stats(owner)["documents"]}


@app.delete("/documents/{name}")
def delete_document(name: str, owner: str = Depends(owner_only)):
    with jobs.owner_operation(owner):
        get_kb().delete_document(name, owner)
    return {"message": f"'{name}' deleted"}


@app.delete("/documents")
def clear_all(owner: str = Depends(owner_only)):
    with jobs.owner_operation(owner):
        get_kb().clear(owner)
    return {"message": "All documents cleared"}


@app.delete("/history")
def forget_history(owner: str = Depends(owner_only)):
    with jobs.owner_operation(owner):
        get_kb().store.forget_questions(owner)
    return {"message": "Recent questions cleared"}


# ── Questions ─────────────────────────────────────────────────────────────────
@app.post("/ask")
def ask(body: AskRequest, owner: str = Depends(owner_limited)):
    with jobs.owner_operation(owner):
        kb = get_kb()
        result = kb.answer_question(body.question, _history(body), body.doc_name, owner)
        kb.store.log_question(owner, body.question)
        return result


def _owner_answer_stream(owner: str, kb, question: str, history: list, doc_name: str | None):
    """Hold the owner lock for the entire streaming response."""
    with jobs.owner_operation(owner):
        kb.store.log_question(owner, question)
        yield from kb.stream_answer(question, history, doc_name, owner)


@app.post("/ask/stream")
def ask_stream(body: AskRequest, owner: str = Depends(owner_limited)):
    kb = get_kb()
    return StreamingResponse(
        _owner_answer_stream(owner, kb, body.question, _history(body), body.doc_name),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ── Compare and reports ───────────────────────────────────────────────────────
@app.post("/compare")
def compare(body: CompareRequest, owner: str = Depends(owner_limited)):
    with jobs.owner_operation(owner):
        result = compare_documents(body.doc1_name, body.doc2_name, owner)
        get_kb().store.bump(owner, "comparisons_done")
        return result


@app.post("/report")
def report(body: ReportRequest, owner: str = Depends(owner_limited)):
    with jobs.owner_operation(owner):
        result = generate_report(body.doc_name, body.report_type, owner)
        get_kb().store.bump(owner, "reports_generated")
        return result


def _owner_report_stream(owner: str, file_path):
    """Stream a report while holding the owner's operation lock."""
    with jobs.owner_operation(owner):
        with file_path.open("rb") as report_file:
            while True:
                chunk = report_file.read(64 * 1024)
                if not chunk:
                    break
                yield chunk


@app.get("/report/download/{filename}")
def download_report(filename: str, owner: str = Depends(owner_only)):
    file_path = report_path(filename, owner)
    return StreamingResponse(
        _owner_report_stream(owner, file_path),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{file_path.name}"'},
    )


# ── Stats ─────────────────────────────────────────────────────────────────────
@app.get("/stats")
def get_stats(owner: str = Depends(owner_only)):
    kb = get_kb()
    return {**kb.store.stats(owner), "indexed_chunks": kb.chunk_count_for(owner), "llm_configured": llm.is_configured()}


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", 8000)), reload=False)

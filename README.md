# KnowledgeAI

Ask questions about your own documents and get answers with checked, clickable sources.
Upload PDF, DOCX, PPTX, XLSX, TXT, MD or CSV files (scanned PDFs too, with OCR), then chat, compare two documents,
or generate PDF reports. Run it privately for yourself, behind a shared passphrase, or with a full account per person.

**Stack:** FastAPI · ChromaDB · FastEmbed (all-MiniLM-L6-v2) · BM25 · optional cross-encoder reranker · Groq (`gpt-oss-20b`) · React + Vite

## How it works

```
 Browser (React) ──HTTP/SSE──▶ FastAPI ──▶ KnowledgeBase (one index per user)
                                              │
 upload ─▶ checks ─▶ (OCR) ─▶ chunk ─▶ embed ─▶ ChromaDB   ← runs in a background job with live progress
 ask    ─▶ rewrite follow-up ─▶ semantic search ┐
                                 keyword (BM25) ──┴▶ Reciprocal Rank Fusion ─▶ (reranker) ─▶ top 3 chunks
        ─▶ Groq streams the answer ─▶ one call verifies every source ─▶ clickable citations with the passage
```

* **Chunking** is paragraph-aware, ~150 words with a small overlap, and never discards text.
* **Hybrid search** combines meaning (vectors) and exact words (BM25); the rankings are merged with RRF.
  An optional **cross-encoder reranker** (`RERANKER_ENABLED=true`) re-orders the best 10 candidates.
* **Follow-ups** ("what about its tax?") are rewritten into standalone questions before searching.
* **Citation check** asks the model once whether each source supports the answer, then verifies in code that quoted
  text really exists. Click a citation tag to read the passage, with the verified quote highlighted.
* **Match score** is how close the best passage is to the question. It is *not* a probability that the answer is right.
* **Cache** serves repeated questions instantly and is cleared whenever *that user's* documents change.

## Run it

Requires **Python 3.10+** and **Node 18+** (or just Docker).

```bash
cp .env.example .env            # add your GROQ_API_KEY

# Option A: Docker
docker compose up --build       # frontend :5173, backend :8000
#   scanned PDFs: INSTALL_OCR=true OCR_ENABLED=true docker compose up --build

# Option B: manually
cd backend && pip install -r requirements.txt && uvicorn main:app --reload
cd frontend && npm install && npm run dev
#   scanned PDFs without Docker: install Tesseract yourself, then set OCR_ENABLED=true
```

## Who can use it (choose one)

| Mode | Set | What happens |
| --- | --- | --- |
| Open | nothing | Everyone shares the same documents. Fine on your own computer. |
| Passphrase | `APP_ACCESS_KEY=...` | The app asks for the key once. Protects your Groq quota on a public demo. |
| Accounts | `ENABLE_ACCOUNTS=true` | Sign up / sign in. **Each person sees, searches, caches and deletes only their own documents.** Passwords use scrypt, sessions are signed expiring tokens, "Delete my account" erases everything. Set `ALLOW_REGISTRATION=false` to close sign-ups after you have created your accounts. |

Existing data from earlier versions is migrated automatically and becomes the shared "public" workspace.

## Configuration (environment variables)

| Variable | Default | Purpose |
| --- | --- | --- |
| `GROQ_API_KEY` | – | Required for answers, summaries, comparisons, reports |
| `ALLOWED_ORIGINS` | localhost dev URLs | Comma-separated frontends allowed by CORS (set your Vercel URL) |
| `APP_ACCESS_KEY` | empty | Shared passphrase mode (see above) |
| `ENABLE_ACCOUNTS` / `ALLOW_REGISTRATION` / `AUTH_SECRET` / `TOKEN_TTL_HOURS` | false / true / generated / 168 | Accounts mode |
| `OCR_ENABLED` / `OCR_LANGUAGES` / `OCR_MAX_PAGES` | false / eng / 50 | Read scanned PDFs (needs the Tesseract program) |
| `RERANKER_ENABLED` / `RERANK_CANDIDATES` | false / 10 | Cross-encoder reranking (downloads ~80 MB once) |
| `MAX_UPLOAD_MB` / `MAX_PDF_PAGES` / `MAX_UNZIPPED_MB` | 15 / 400 / 200 | Upload limits (file type and content are always checked) |
| `RATE_LIMIT_PER_MIN` / `AUTH_RATE_LIMIT_PER_MIN` | 30 / 10 | Per-IP limits on expensive and sign-in routes (0 disables) |
| `TOP_K` / `MIN_COSINE` | 3 / 0.10 | Chunks sent to the model; below this match (and no keyword hit) the app answers "not found" without calling the model |
| `STORE_RECENT_QUESTIONS` | true | `false` keeps only a counter, never the question text |
| `LOG_FORMAT` / `LOG_LEVEL` | text / INFO | `json` for log tools. Every line carries a request id (also returned as `X-Request-ID`) |
| `CHROMA_PATH` / `REPORTS_DIR` | ./chroma_db / reports | Where data lives (point both at a persistent disk in production) |
| `FORWARDED_ALLOW_IPS` | 127.0.0.1 | Proxy addresses whose `X-Forwarded-For` is trusted. Set `*` only behind a proxy you control, such as Render |
| `GROQ_MODEL` | `openai/gpt-oss-20b` | Model name |
| `VITE_API_URL` | `http://localhost:8000` | Backend URL, read by the frontend at build time |

## API

| Route | Purpose |
| --- | --- |
| `GET /health` | Status and auth mode (reveals no data in accounts mode) |
| `POST /auth/register` · `POST /auth/login` · `GET /auth/me` · `DELETE /auth/me` | Accounts mode only |
| `POST /uploads` → `GET /uploads/{job_id}` | Upload in the background; poll for stage and percent. Bad files are rejected immediately (400, 413, 415, 422) |
| `POST /upload` | Same, but waits and returns the result (simple scripts; may hit host timeouts on huge files) |
| `GET /documents` · `DELETE /documents/{name}` · `DELETE /documents` · `DELETE /history` | List, remove one, remove all, forget recent questions |
| `POST /ask` · `POST /ask/stream` | Answer a question (`question`, `chat_history`, optional `doc_name`). Stream uses Server-Sent Events |
| `POST /compare` · `POST /report` · `GET /report/download/{filename}` | Compare two documents; generate a report and its PDF (each user can fetch only their own) |
| `GET /stats` | Dashboard numbers for the caller |

Errors always use real HTTP status codes with `{"detail": "..."}`. Interactive docs: `http://localhost:8000/docs`.

## Tests and evaluation

```bash
cd backend && pip install -r requirements-dev.txt && pytest     # 96 tests, offline (fake embeddings + fake LLM)
cd frontend && npm test                                         # 32 tests, including the whole UI in a simulated browser
cd backend && python evaluate.py                                # retrieval quality with the real model
```

The tests include isolation checks between users, a real OCR test (when Tesseract is installed), legacy-data
migration, and mutation checks that fail if owner separation is broken.

`evaluate.py` indexes `eval/sample_handbook.txt` (a synthetic ~50-chunk handbook) in a temporary store and runs
45 questions through the **same retrieval code the app uses**:
35 answerable (exact / paraphrase / keyword) and 10 that have **no** answer in the document.
It reports Hit@3 and MRR@10 for semantic-only, BM25-only, hybrid and hybrid-with-expansion, and how often the
retrieval gate declines unanswerable questions.
`--rerank` adds the reranker; `--answers` generates real answers with Groq and checks them (correct text, a cited
source that contains it, and whether the model declines unanswerable questions). `--live` tests your own documents.
Keep questions about private documents in `backend/eval/private/` (git-ignored). With 35 answerable questions, a
difference of one question is noise.

## Deploying

* **Free (Render + Vercel):** `render.yaml`. Render's free plan has **no persistent disk**, so uploads vanish on restart.
* **Durable:** `render.paid.yaml` mounts a disk, enables accounts and OCR (Docker runtime). The Render settings in that file
  are untested by me; check them against Render's current docs.
* Set `ALLOWED_ORIGINS` to your frontend URL, and either `APP_ACCESS_KEY` or `ENABLE_ACCOUNTS=true` on any public site.

## What changed

**v3 (this version)**
* **Accounts with per-user isolation** (optional), including account deletion and a private report folder per user.
* **Background uploads** with live progress (reading, embedding passages, summarising, saving).
* **OCR** for scanned PDFs (Tesseract, optional) and **upload hardening**: file contents must match the extension,
  Office files are checked inside, zip-bomb and page-count limits.
* **Clickable citations** showing the source passage with the verified quote highlighted.
* **Optional cross-encoder reranker**, wired into retrieval and the evaluation.
* **Evaluation**: 45 questions including unanswerable ones, optional answer-quality checks, reranker comparison.
* **Observability and privacy**: request ids, per-stage timings, JSON logs, "clear history", optional no-question-text mode.
* **Frontend**: split into components, an error boundary, citation panel, sign-in screens.
* Fewer wasted calculations: BM25 reuses cached tokens instead of re-tokenising every document on each upload.

**v2:** fixed the chunker that dropped text, stale cache, duplicate uploads, state lost on restart, blocking routes,
HTTP 200 errors, weak citation checks, and added tests, CI, Docker hardening and the evaluation script.

## Known limits (honest list)

* The reranker model, OCR inside the Docker image, the real Groq calls and the paid Render file were verified only with
  stand-ins or not at all (OCR itself was tested for real with a local Tesseract). Try each once before relying on it.
* Accounts are intentionally simple: email + password, no email verification and no password reset.
  Passwords can only be changed by deleting and recreating the account. For serious use, put a proper identity provider in front.
* Accounts, documents and vectors live in files and SQLite on one server. It does not scale horizontally;
  for many users move to Postgres + a hosted vector database.
* The keyword index is rebuilt per user on each upload (fast up to many thousands of chunks, not millions).
* Answers still depend on the language model. The match score and source check reduce, but do not remove, the risk of mistakes.

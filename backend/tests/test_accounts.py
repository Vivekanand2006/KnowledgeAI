import threading
import time

import pytest
from fastapi.testclient import TestClient

import accounts
import main
import report
from tests.conftest import HANDBOOK

SECRET = b"unit-test-secret"


# ── passwords and tokens ─────────────────────────────────────────────────────
def test_passwords_are_hashed_salted_and_verified():
    first, second = accounts.hash_password("correct horse"), accounts.hash_password("correct horse")
    assert first != second and "correct horse" not in first          # random salt, never plain text
    assert accounts.verify_password("correct horse", first)
    assert not accounts.verify_password("wrong", first)
    assert not accounts.verify_password("x", "not-a-valid-hash")


def test_tokens_expire_and_cannot_be_forged():
    token = accounts.issue_token("user-1", SECRET)
    assert accounts.verify_token(token, SECRET) == "user-1"
    assert accounts.verify_token(token, b"another-secret") is None
    payload, signature = token.split(".")
    forged = accounts._b64(b'{"sub": "admin", "exp": 99999999999}') + "." + signature
    assert accounts.verify_token(forged, SECRET) is None
    expired = accounts.issue_token("user-1", SECRET, ttl=10, now=time.time() - 100)
    assert accounts.verify_token(expired, SECRET) is None
    assert accounts.verify_token("garbage", SECRET) is None


# ── API with accounts switched on ────────────────────────────────────────────
@pytest.fixture
def client(kb, tmp_path, monkeypatch):
    monkeypatch.setattr(report, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(main, "RATE_LIMIT_PER_MIN", 0)
    monkeypatch.setattr(main, "AUTH_RATE_LIMIT_PER_MIN", 0)
    monkeypatch.setattr(main, "_accounts", None)
    monkeypatch.setenv("ENABLE_ACCOUNTS", "true")
    monkeypatch.setenv("AUTH_SECRET", "unit-test-secret")
    monkeypatch.delenv("APP_ACCESS_KEY", raising=False)
    monkeypatch.delenv("ALLOW_REGISTRATION", raising=False)
    main._hits.clear()
    with TestClient(main.app) as test_client:
        yield test_client


def signup(client, email, password="a-good-password"):
    response = client.post("/auth/register", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def put(client, headers, name="handbook.txt", text=HANDBOOK):
    return client.post("/upload", files={"file": (name, text.encode(), "text/plain")}, headers=headers)


def test_register_login_me_and_validation(client):
    headers = signup(client, "Alice@Example.com")
    assert client.get("/auth/me", headers=headers).json()["user"]["email"] == "alice@example.com"   # normalised
    assert client.post("/auth/register", json={"email": "alice@example.com", "password": "another-password"}).status_code == 409
    assert client.post("/auth/register", json={"email": "not-an-email", "password": "a-good-password"}).status_code == 400
    assert client.post("/auth/register", json={"email": "b@example.com", "password": "short"}).status_code == 400
    login = client.post("/auth/login", json={"email": "ALICE@example.com", "password": "a-good-password"})
    assert login.status_code == 200 and login.json()["token"]


def test_login_errors_do_not_reveal_which_part_was_wrong(client):
    signup(client, "alice@example.com")
    wrong_password = client.post("/auth/login", json={"email": "alice@example.com", "password": "nope-nope-nope"})
    unknown_email = client.post("/auth/login", json={"email": "ghost@example.com", "password": "nope-nope-nope"})
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()


def test_every_data_route_requires_a_valid_token(client):
    for method, path in [("get", "/stats"), ("get", "/documents"), ("delete", "/documents"), ("get", "/uploads/x"),
                         ("delete", "/history"), ("get", "/auth/me")]:
        assert getattr(client, method)(path).status_code == 401, path
    assert client.post("/ask", json={"question": "hello there"}).status_code == 401
    assert client.get("/stats", headers={"Authorization": "Bearer garbage"}).status_code == 401
    assert client.get("/health").status_code == 200


def test_health_hides_data_in_accounts_mode(client):
    health = client.get("/health").json()
    assert health["auth_mode"] == "accounts" and health["registration_open"] is True
    assert "documents" not in health and "indexed" not in health


def test_registration_can_be_closed_and_accounts_can_be_off(client, monkeypatch):
    monkeypatch.setenv("ALLOW_REGISTRATION", "false")
    assert client.post("/auth/register", json={"email": "a@example.com", "password": "a-good-password"}).status_code == 403
    monkeypatch.setenv("ENABLE_ACCOUNTS", "false")
    assert client.post("/auth/login", json={"email": "a@example.com", "password": "a-good-password"}).status_code == 404


def test_sign_in_attempts_are_rate_limited(client, monkeypatch):
    monkeypatch.setattr(main, "AUTH_RATE_LIMIT_PER_MIN", 3)
    codes = [client.post("/auth/login", json={"email": "x@example.com", "password": "whatever-1"}).status_code for _ in range(5)]
    assert codes == [401, 401, 401, 429, 429]


# ── isolation between users ──────────────────────────────────────────────────
def test_users_cannot_see_search_or_delete_each_others_documents(client, fake_llm):
    alice, bob = signup(client, "alice@example.com"), signup(client, "bob@example.com")
    assert put(client, alice).status_code == 200
    assert client.get("/documents", headers=alice).json()["documents"][0]["name"] == "handbook.txt"
    assert client.get("/documents", headers=bob).json()["documents"] == []
    assert client.get("/stats", headers=bob).json()["total_documents"] == 0
    assert client.post("/ask", json={"question": "What is the notice period for resigning?"}, headers=bob).status_code == 400
    assert client.delete("/documents/handbook.txt", headers=bob).status_code == 404
    assert client.get("/documents", headers=alice).json()["documents"]            # still there


def test_same_filename_for_two_users_does_not_collide(client):
    alice, bob = signup(client, "alice@example.com"), signup(client, "bob@example.com")
    put(client, alice, text=HANDBOOK)
    put(client, bob, text="Bob's file about parking permits issued every Monday at the front desk.")
    bob_stats, alice_stats = client.get("/stats", headers=bob).json(), client.get("/stats", headers=alice).json()
    assert alice_stats["total_documents"] == bob_stats["total_documents"] == 1
    client.delete("/documents/handbook.txt", headers=bob)
    assert client.get("/stats", headers=alice).json()["total_documents"] == 1
    assert client.get("/stats", headers=bob).json()["total_documents"] == 0


def test_search_results_never_cross_users(client, kb, fake_llm):
    alice, bob = signup(client, "alice@example.com"), signup(client, "bob@example.com")
    put(client, alice)
    put(client, bob, text="Bob's document is about bicycle parking and showers in building C.")
    bob_id = client.get("/auth/me", headers=bob).json()["user"]["id"]
    result = kb.retrieve("notice period resigning", plan_with_llm=False, owner=bob_id)
    assert result.hits and all(h["owner"] == bob_id and "Bob's" in h["text"] for h in result.hits)


def test_answer_cache_is_not_shared_between_users(client, fake_llm):
    alice, bob = signup(client, "alice@example.com"), signup(client, "bob@example.com")
    put(client, alice)
    put(client, bob, text="The notice period at Bob's company is sixty days for everyone.")
    question = {"question": "What is the notice period?"}
    assert client.post("/ask", json=question, headers=alice).json()["from_cache"] is False
    assert client.post("/ask", json=question, headers=alice).json()["from_cache"] is True
    assert client.post("/ask", json=question, headers=bob).json()["from_cache"] is False   # Alice's answer is not served


def test_uploading_changes_only_that_users_cache(client, fake_llm):
    alice, bob = signup(client, "alice@example.com"), signup(client, "bob@example.com")
    put(client, alice)
    put(client, bob, text="Bob's handbook says the notice period is sixty days.")
    question = {"question": "What is the notice period?"}
    client.post("/ask", json=question, headers=alice)
    put(client, bob, name="more.txt", text="Another Bob file about holidays and bank closures.")
    assert client.post("/ask", json=question, headers=alice).json()["from_cache"] is True


def test_counters_questions_and_reports_are_per_user(client, fake_llm, monkeypatch):
    alice, bob = signup(client, "alice@example.com"), signup(client, "bob@example.com")
    put(client, alice)
    client.post("/ask", json={"question": "What is the notice period for resigning?"}, headers=alice)
    assert client.get("/stats", headers=alice).json()["questions_asked"] == 1
    assert client.get("/stats", headers=bob).json()["questions_asked"] == 0
    assert client.get("/stats", headers=bob).json()["recent_questions"] == []
    monkeypatch.setattr("llm.chat", lambda *a, **k: "## Summary\n- point")
    pdf = client.post("/report", json={"doc_name": "handbook.txt"}, headers=alice).json()["pdf_filename"]
    assert client.get(f"/report/download/{pdf}", headers=alice).status_code == 200
    assert client.get(f"/report/download/{pdf}", headers=bob).status_code == 404         # Bob cannot fetch Alice's PDF
    assert client.post("/report", json={"doc_name": "handbook.txt"}, headers=bob).status_code == 404


def test_background_upload_jobs_belong_to_their_owner(client):
    alice, bob = signup(client, "alice@example.com"), signup(client, "bob@example.com")
    job = client.post("/uploads", files={"file": ("a.txt", HANDBOOK.encode(), "text/plain")}, headers=alice).json()["job_id"]
    assert client.get(f"/uploads/{job}", headers=bob).status_code == 404
    assert client.get(f"/uploads/{job}", headers=alice).status_code == 200


def test_deleting_an_account_erases_all_of_its_data(client, kb, monkeypatch):
    alice, bob = signup(client, "alice@example.com"), signup(client, "bob@example.com")
    put(client, alice)
    put(client, bob, text="Bob keeps his own document about bicycle parking.")

    alice_id = client.get("/auth/me", headers=alice).json()["user"]["id"]

    # Create owner-specific history, counters and a real test PDF report.
    kb.store.bump(alice_id, "comparisons_done")
    kb.store.log_question(alice_id, "Alice's private test question")
    monkeypatch.setattr("llm.chat", lambda *a, **k: "## Summary\\n- point")

    report_response = client.post(
        "/report", json={"doc_name": "handbook.txt"}, headers=alice
    )
    assert report_response.status_code == 200, report_response.text

    alice_report_dir = report._owner_dir(alice_id)
    assert list(alice_report_dir.glob("report_*.pdf"))

    before = client.get("/stats", headers=alice).json()
    assert before["comparisons_done"] == 1
    assert before["reports_generated"] == 1
    assert before["recent_questions"]

    # Delete Alice and verify all of her data is removed.
    response = client.delete("/auth/me", headers=alice)
    assert response.status_code == 200, response.text

    assert kb.chunk_count_for(alice_id) == 0
    assert kb.collection.get(where={"owner": alice_id})["ids"] == []
    assert kb.store.documents(alice_id) == []
    assert alice_id not in kb.store._data["owners"]
    assert not alice_report_dir.exists()

    assert client.get("/auth/me", headers=alice).status_code == 401
    assert client.post(
        "/auth/login",
        json={"email": "alice@example.com", "password": "a-good-password"},
    ).status_code == 401

    # Bob's documents and stored data must remain untouched.
    assert client.get("/stats", headers=bob).json()["total_documents"] == 1
    assert client.get("/stats", headers=bob).json()["questions_asked"] == 0


def test_deleting_account_waits_for_inflight_sync_upload(client, kb, monkeypatch):
    alice = signup(client, "alice@example.com")
    alice_id = client.get("/auth/me", headers=alice).json()["user"]["id"]

    entered = threading.Event()
    release = threading.Event()
    deletion_started = threading.Event()
    deletion_finished = threading.Event()

    original_add_document = kb.add_document
    upload_result = {}
    deletion_result = {}

    def paused_add_document(data, filename, **kwargs):
        entered.set()
        if not release.wait(timeout=10):
            raise RuntimeError("Test upload was not released.")
        return original_add_document(data, filename, **kwargs)

    monkeypatch.setattr(kb, "add_document", paused_add_document)

    def send_upload():
        upload_result["response"] = client.post(
            "/upload",
            files={"file": ("sync-pending.txt", HANDBOOK.encode(), "text/plain")},
            headers=alice,
        )

    def delete_account():
        deletion_started.set()
        try:
            deletion_result["response"] = client.delete("/auth/me", headers=alice)
        finally:
            deletion_finished.set()

    upload_worker = threading.Thread(target=send_upload, daemon=True)
    deletion_worker = threading.Thread(target=delete_account, daemon=True)

    upload_worker.start()

    try:
        assert entered.wait(timeout=5), "Upload did not reach the controlled pause."

        deletion_worker.start()
        assert deletion_started.wait(timeout=3)

        # Deletion must wait while the upload owns the account lock.
        assert not deletion_finished.wait(timeout=0.2), (
            "Account deletion should wait for the active synchronous upload."
        )
    finally:
        release.set()
        upload_worker.join(timeout=5)
        if deletion_worker.ident is not None:
            deletion_worker.join(timeout=5)

    assert not upload_worker.is_alive()
    assert not deletion_worker.is_alive()

    assert upload_result["response"].status_code == 200
    assert deletion_result["response"].status_code == 200

    # The upload may finish first, but deletion must remove its data afterward.
    assert kb.chunk_count_for(alice_id) == 0
    assert kb.collection.get(where={"owner": alice_id})["ids"] == []
    assert kb.store.documents(alice_id) == []



def test_deleting_account_cancels_inflight_upload(client, kb, monkeypatch):
    alice = signup(client, "alice@example.com")
    alice_id = client.get("/auth/me", headers=alice).json()["user"]["id"]

    entered = threading.Event()
    release = threading.Event()
    original_add_document = kb.add_document

    def paused_add_document(data, filename, **kwargs):
        entered.set()
        if not release.wait(timeout=10):
            raise RuntimeError("Test upload was not released.")
        return original_add_document(data, filename, **kwargs)

    monkeypatch.setattr(kb, "add_document", paused_add_document)

    response = client.post(
        "/uploads",
        files={"file": ("pending.txt", HANDBOOK.encode(), "text/plain")},
        headers=alice,
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]

    entered_ok = entered.wait(timeout=5)
    try:
        assert entered_ok, "Background upload did not reach the controlled pause."

        deletion = client.delete("/auth/me", headers=alice)
        assert deletion.status_code == 200, deletion.text
    finally:
        # Always release the worker, even when an assertion fails.
        release.set()

    deadline = time.monotonic() + 5
    job = None
    while time.monotonic() < deadline:
        job = main.jobs.get(job_id, alice_id)
        if job and job["status"] not in ("queued", "processing"):
            break
        time.sleep(0.01)

    assert job is not None
    assert job["status"] == "error"
    assert job["status_code"] == 409
    assert kb.chunk_count_for(alice_id) == 0
    assert kb.collection.get(where={"owner": alice_id})["ids"] == []
    assert kb.store.documents(alice_id) == []


def test_deleting_account_waits_for_inflight_question(client, kb, monkeypatch):
    alice = signup(client, "alice@example.com")
    put(client, alice)
    alice_id = client.get("/auth/me", headers=alice).json()["user"]["id"]

    entered = threading.Event()
    release = threading.Event()
    deletion_started = threading.Event()
    deletion_finished = threading.Event()

    original_answer = kb.answer_question
    ask_result = {}
    deletion_result = {}

    def paused_answer(*args, **kwargs):
        entered.set()
        if not release.wait(timeout=10):
            raise RuntimeError("Test question was not released.")
        return original_answer(*args, **kwargs)

    monkeypatch.setattr(kb, "answer_question", paused_answer)

    def send_question():
        ask_result["response"] = client.post(
            "/ask",
            json={"question": "What is the notice period?"},
            headers=alice,
        )

    def delete_account():
        deletion_started.set()
        try:
            deletion_result["response"] = client.delete("/auth/me", headers=alice)
        finally:
            deletion_finished.set()

    ask_worker = threading.Thread(target=send_question, daemon=True)
    deletion_worker = threading.Thread(target=delete_account, daemon=True)

    ask_worker.start()

    try:
        assert entered.wait(timeout=5), "Question request did not reach the controlled pause."

        deletion_worker.start()
        assert deletion_started.wait(timeout=3)

        assert not deletion_finished.wait(timeout=0.2), (
            "Account deletion should wait for the active question request."
        )
    finally:
        release.set()
        ask_worker.join(timeout=5)
        if deletion_worker.ident is not None:
            deletion_worker.join(timeout=5)

    assert not ask_worker.is_alive()
    assert not deletion_worker.is_alive()

    assert ask_result["response"].status_code == 200
    assert deletion_result["response"].status_code == 200

    assert alice_id not in kb.store._data["owners"]
    assert kb.store.documents(alice_id) == []
    assert kb.chunk_count_for(alice_id) == 0
    assert kb.collection.get(where={"owner": alice_id})["ids"] == []


def test_deleting_account_waits_for_inflight_report(client, kb, monkeypatch):
    alice = signup(client, "alice@example.com")
    put(client, alice)
    alice_id = client.get("/auth/me", headers=alice).json()["user"]["id"]

    entered = threading.Event()
    release = threading.Event()
    deletion_started = threading.Event()
    deletion_finished = threading.Event()

    original_generate = main.generate_report
    report_result = {}
    deletion_result = {}

    def paused_generate(*args, **kwargs):
        entered.set()
        if not release.wait(timeout=10):
            raise RuntimeError("Test report generation was not released.")
        return original_generate(*args, **kwargs)

    monkeypatch.setattr(main, "generate_report", paused_generate)

    def generate():
        report_result["response"] = client.post(
            "/report",
            json={"doc_name": "handbook.txt"},
            headers=alice,
        )

    def delete_account():
        deletion_started.set()
        try:
            deletion_result["response"] = client.delete("/auth/me", headers=alice)
        finally:
            deletion_finished.set()

    report_worker = threading.Thread(target=generate, daemon=True)
    deletion_worker = threading.Thread(target=delete_account, daemon=True)

    report_worker.start()

    try:
        assert entered.wait(timeout=5), "Report generation did not reach the controlled pause."

        deletion_worker.start()
        assert deletion_started.wait(timeout=3)

        assert not deletion_finished.wait(timeout=0.2), (
            "Account deletion should wait for active report generation."
        )
    finally:
        release.set()
        report_worker.join(timeout=5)
        if deletion_worker.ident is not None:
            deletion_worker.join(timeout=5)

    assert not report_worker.is_alive()
    assert not deletion_worker.is_alive()

    assert report_result["response"].status_code == 200
    assert deletion_result["response"].status_code == 200

    assert alice_id not in kb.store._data["owners"]
    assert not report._owner_dir(alice_id).exists()
    assert kb.store.documents(alice_id) == []


def test_deleting_account_waits_for_inflight_comparison(client, kb, monkeypatch):
    alice = signup(client, "alice@example.com")
    put(client, alice, name="first.txt")
    put(client, alice, name="second.txt", text="A separate handbook about parking and office facilities.")

    alice_id = client.get("/auth/me", headers=alice).json()["user"]["id"]

    entered = threading.Event()
    release = threading.Event()
    deletion_started = threading.Event()
    deletion_finished = threading.Event()

    original_compare = main.compare_documents
    compare_result = {}
    deletion_result = {}

    def paused_compare(*args, **kwargs):
        entered.set()
        if not release.wait(timeout=10):
            raise RuntimeError("Test comparison was not released.")
        return original_compare(*args, **kwargs)

    monkeypatch.setattr(main, "compare_documents", paused_compare)

    def run_comparison():
        compare_result["response"] = client.post(
            "/compare",
            json={"doc1_name": "first.txt", "doc2_name": "second.txt"},
            headers=alice,
        )

    def delete_account():
        deletion_started.set()
        try:
            deletion_result["response"] = client.delete("/auth/me", headers=alice)
        finally:
            deletion_finished.set()

    comparison_worker = threading.Thread(target=run_comparison, daemon=True)
    deletion_worker = threading.Thread(target=delete_account, daemon=True)

    comparison_worker.start()

    try:
        assert entered.wait(timeout=5), "Comparison did not reach the controlled pause."

        deletion_worker.start()
        assert deletion_started.wait(timeout=3)

        assert not deletion_finished.wait(timeout=0.2), (
            "Account deletion should wait for the active comparison."
        )
    finally:
        release.set()
        comparison_worker.join(timeout=5)
        if deletion_worker.ident is not None:
            deletion_worker.join(timeout=5)

    assert not comparison_worker.is_alive()
    assert not deletion_worker.is_alive()

    assert compare_result["response"].status_code == 200
    assert deletion_result["response"].status_code == 200

    assert alice_id not in kb.store._data["owners"]
    assert kb.store.documents(alice_id) == []
    assert kb.chunk_count_for(alice_id) == 0
    assert kb.collection.get(where={"owner": alice_id})["ids"] == []


def test_forget_history_clears_recent_questions(client, fake_llm):
    alice = signup(client, "alice@example.com")
    put(client, alice)
    client.post("/ask", json={"question": "What is the notice period for resigning?"}, headers=alice)
    assert client.get("/stats", headers=alice).json()["recent_questions"]
    assert client.delete("/history", headers=alice).status_code == 200
    assert client.get("/stats", headers=alice).json()["recent_questions"] == []

"""Ingestion through the API and the worker: upload → index → status, duplicates, replace,
re-index, delete, access levels, scanned and corrupt files, retries, limits."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from api_fixtures import Api
from sqlalchemy import func, select

from app.db.models import Chunk, DocumentPage, DocumentVersion, IndexConfig, IngestionJob
from app.embeddings import EmbeddingError
from app.ingest.worker import drain
from app.services import storage

PACK = Path(__file__).resolve().parents[2] / "sample_data" / "knowledge_pack"
EDITOR = "editor@demo.local"
ADMIN = "admin@demo.local"
READER = "reader@demo.local"


def upload(
    api: Api,
    name: str,
    data: bytes | None = None,
    who: str = EDITOR,
    workspace: str | None = None,
    **form: str,
) -> Any:
    content = data if data is not None else (PACK / name).read_bytes()
    return api.client.post(
        "/api/v1/documents",
        files={"file": (name, content)},
        data=form,
        headers=api.login(who, workspace),
    )


def ingest(api: Api, name: str, **kw: Any) -> dict[str, Any]:
    r = upload(api, name, **kw)
    assert r.status_code == 202, r.text
    drain(api.maker)
    doc_id = r.json()["document"]["id"]
    detail = api.client.get(f"/api/v1/documents/{doc_id}", headers=api.login(ADMIN))
    assert detail.status_code == 200
    body: dict[str, Any] = detail.json()
    return body


def count_chunks(api: Api, **where: Any) -> int:
    with api.session() as db:
        q = select(func.count()).select_from(Chunk)
        for k, v in where.items():
            q = q.where(getattr(Chunk, k) == v)
        return db.scalar(q) or 0


def test_every_supported_type_is_indexed(api: Api) -> None:
    for name in (
        "employee-handbook.md",
        "it-security-policy.pdf",
        "travel-and-expenses.docx",
        "product-faq.txt",
        "spare-parts-pricelist.csv",
    ):
        doc = ingest(api, name)
        latest = doc["latest"]
        assert latest["status"] == "ready", (name, latest["failure_reason"])
        assert latest["scan_status"] == "skipped"
        assert latest["parser_version"] == "1.1"
        assert doc["current_version_id"] == latest["id"]
        assert count_chunks(api, document_id=doc["id"], active=True) > 0


def test_chunks_point_into_stored_pages(api: Api) -> None:
    doc = ingest(api, "it-security-policy.pdf")
    with api.session() as db:
        pages = {
            p.page_number: p.text
            for p in db.scalars(
                select(DocumentPage).where(DocumentPage.version_id == doc["current_version_id"])
            )
        }
        assert sorted(pages) == [1, 2, 3, 4, 5, 6]
        for c in db.scalars(select(Chunk).where(Chunk.document_id == doc["id"])):
            assert pages[c.page_number][c.char_start : c.char_end] == c.text


def test_page_endpoint(api: Api) -> None:
    doc = ingest(api, "it-security-policy.pdf")
    r = api.client.get(f"/api/v1/documents/{doc['id']}/pages/4", headers=api.login(READER))
    assert r.status_code == 200
    body = r.json()
    assert body["page_count"] == 6 and "within 1 hour" in body["text"]
    assert (
        api.client.get(
            f"/api/v1/documents/{doc['id']}/pages/9", headers=api.login(READER)
        ).status_code
        == 404
    )


def test_scanned_pdf_is_reported_not_indexed(api: Api) -> None:
    doc = ingest(api, "scanned-memo.pdf")
    assert doc["latest"]["status"] == "needs_ocr"
    assert "OCR is not configured" in doc["latest"]["failure_reason"]
    assert count_chunks(api, document_id=doc["id"]) == 0
    jobs = api.client.get("/api/v1/ingestion-jobs", headers=api.login(EDITOR)).json()
    assert jobs["items"][0]["status"] == "failed"


def test_corrupt_pdf_fails_with_reason(api: Api) -> None:
    doc = ingest(api, "broken.pdf", data=b"%PDF-1.4\n" + b"\x8f" * 300)
    assert doc["latest"]["status"] == "failed"
    assert "damaged" in doc["latest"]["failure_reason"]


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("virus.exe", b"MZ", 422),
        ("fake.pdf", b"not a pdf", 422),
        ("empty.txt", b"", 422),
    ],
)
def test_invalid_uploads_are_rejected_before_storage(
    api: Api, name: str, data: bytes, code: int
) -> None:
    r = upload(api, name, data=data)
    assert r.status_code == code
    with api.session() as db:
        assert db.scalar(select(func.count()).select_from(DocumentVersion)) == 0


def test_size_limit(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "max_upload_mb", 1)
    r = upload(api, "big.txt", data=b"a" * (1024 * 1024 + 1))
    assert r.status_code == 413


def test_duplicate_checksum_is_409_with_existing_ids(api: Api) -> None:
    first = ingest(api, "product-faq.txt")
    r = upload(api, "copy-of-faq.txt", data=(PACK / "product-faq.txt").read_bytes())
    assert r.status_code == 409
    assert r.json()["detail"]["document_id"] == first["id"]
    # The same file in another workspace is not a duplicate.
    other = upload(api, "product-faq.txt", who="admin@tidewater.local")
    assert other.status_code == 202


def test_replace_supersedes_and_only_new_version_is_searchable(api: Api) -> None:
    doc = ingest(api, "notes.md", data=b"# Notes\nThe old answer is blue.")
    r = api.client.post(
        f"/api/v1/documents/{doc['id']}/versions",
        files={"file": ("notes.md", b"# Notes\nThe new answer is green.")},
        headers=api.login(EDITOR),
    )
    assert r.status_code == 202
    drain(api.maker)
    detail = api.client.get(f"/api/v1/documents/{doc['id']}", headers=api.login(EDITOR)).json()
    statuses = {v["version_no"]: v["status"] for v in detail["versions"]}
    assert statuses == {1: "superseded", 2: "ready"}
    with api.session() as db:
        active = list(db.scalars(select(Chunk).where(Chunk.document_id == doc["id"], Chunk.active)))
        assert active and all("green" in c.text for c in active)
        # Old chunks are kept (inactive) so earlier citations still resolve.
        assert db.scalar(
            select(func.count()).select_from(Chunk).where(Chunk.version_id == doc["latest"]["id"])
        )


def test_reindex_uses_new_active_configuration(api: Api) -> None:
    doc = ingest(api, "employee-handbook.md")
    before = count_chunks(api, document_id=doc["id"], active=True)
    with api.session() as db:
        from app.services.workspaces import new_index_config

        cfg = new_index_config(api.workspaces["quillmoor"], "small", 300, 0)
        db.add(cfg)
        db.commit()
        cfg_id = cfg.id
    h = api.login(ADMIN)
    assert (
        api.client.patch(
            "/api/v1/workspace", json={"active_index_config_id": cfg_id}, headers=h
        ).status_code
        == 200
    )
    r = api.client.post(f"/api/v1/documents/{doc['id']}/reindex", headers=h)
    assert r.status_code == 202 and r.json()["index_config_id"] == cfg_id
    drain(api.maker)
    after = count_chunks(api, document_id=doc["id"], index_config_id=cfg_id, active=True)
    assert after > before


def test_delete_removes_chunks_pages_and_file(api: Api) -> None:
    doc = ingest(api, "product-faq.txt")
    with api.session() as db:
        key = db.get(DocumentVersion, doc["current_version_id"]).storage_key  # type: ignore[union-attr]
    assert (
        api.client.delete(f"/api/v1/documents/{doc['id']}", headers=api.login(READER)).status_code
        == 403
    )
    assert (
        api.client.delete(f"/api/v1/documents/{doc['id']}", headers=api.login(EDITOR)).status_code
        == 204
    )
    assert count_chunks(api, document_id=doc["id"]) == 0
    with api.session() as db:
        assert db.scalar(select(func.count()).select_from(DocumentPage)) == 0
    with pytest.raises(FileNotFoundError):
        storage.get(key)
    h = api.login(EDITOR)
    assert api.client.get(f"/api/v1/documents/{doc['id']}", headers=h).status_code == 404
    # After deletion the same file can be uploaded again.
    assert upload(api, "product-faq.txt").status_code == 202


def test_shared_file_survives_delete_in_other_workspace(api: Api) -> None:
    a = ingest(api, "product-faq.txt")
    b = upload(api, "product-faq.txt", who="admin@tidewater.local")
    assert b.status_code == 202
    api.client.delete(f"/api/v1/documents/{a['id']}", headers=api.login(EDITOR))
    with api.session() as db:
        v = db.get(DocumentVersion, b.json()["document"]["latest"]["id"])
        assert v is not None
        assert storage.get(v.storage_key)  # still there for the other workspace


def test_access_levels_hide_documents(api: Api) -> None:
    admin_doc = ingest(
        api, "secret.md", data=b"# Payroll\nRestricted.", who=ADMIN, access_level="admins_only"
    )
    editor_doc = ingest(
        api, "eds.md", data=b"# Editors\nFor editors.", access_level="editors_and_admins"
    )
    lists = {
        who: {
            d["id"]
            for d in api.client.get("/api/v1/documents", headers=api.login(who)).json()["items"]
        }
        for who in (READER, EDITOR, ADMIN)
    }
    assert lists[READER] == set()
    assert lists[EDITOR] == {editor_doc["id"]}
    assert lists[ADMIN] == {admin_doc["id"], editor_doc["id"]}
    # Hidden documents are 404 on every route, including writes.
    h = api.login(EDITOR)
    assert api.client.get(f"/api/v1/documents/{admin_doc['id']}", headers=h).status_code == 404
    assert api.client.delete(f"/api/v1/documents/{admin_doc['id']}", headers=h).status_code == 404
    assert (
        api.client.get(f"/api/v1/documents/{admin_doc['id']}/pages/1", headers=h).status_code == 404
    )
    # An editor cannot create an admins_only document.
    assert upload(api, "x.md", data=b"# x\ny", access_level="admins_only").status_code == 403


def test_access_level_change_updates_chunks(api: Api) -> None:
    doc = ingest(api, "employee-handbook.md")
    r = api.client.patch(
        f"/api/v1/documents/{doc['id']}",
        json={"access_level": "admins_only"},
        headers=api.login(ADMIN),
    )
    assert r.status_code == 200
    assert count_chunks(api, document_id=doc["id"], access_level="all_members") == 0


def test_other_workspace_documents_are_404(api: Api) -> None:
    doc = ingest(api, "product-faq.txt")
    h = api.login("admin@tidewater.local")
    for method, path in [
        ("get", f"/api/v1/documents/{doc['id']}"),
        ("get", f"/api/v1/documents/{doc['id']}/pages/1"),
        ("post", f"/api/v1/documents/{doc['id']}/reindex"),
        ("delete", f"/api/v1/documents/{doc['id']}"),
    ]:
        assert getattr(api.client, method)(path, headers=h).status_code == 404, path
    assert api.client.get("/api/v1/documents", headers=h).json()["total"] == 0


def test_reindex_with_foreign_index_config_is_404(api: Api) -> None:
    doc = ingest(api, "product-faq.txt")
    with api.session() as db:
        foreign = db.scalar(
            select(IndexConfig.id).where(IndexConfig.workspace_id == api.workspaces["tidewater"])
        )
    r = api.client.post(
        f"/api/v1/documents/{doc['id']}/reindex",
        json={"index_config_id": foreign},
        headers=api.login(EDITOR),
    )
    assert r.status_code == 404


def test_transient_embedding_error_is_retried_then_fails(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"n": 0}

    class Broken:
        provider, model = "hash", "broken"

        def embed(self, texts: list[str], input_type: str) -> list[list[float]]:
            calls["n"] += 1
            raise EmbeddingError("provider down")

    monkeypatch.setattr("app.ingest.worker.get_embedder", lambda *a: Broken())
    r = upload(api, "product-faq.txt")
    drain(api.maker)
    with api.session() as db:
        job = db.scalar(select(IngestionJob))
        assert job is not None
        assert job.status == "failed" and job.attempts == 3
        v = db.get(DocumentVersion, r.json()["document"]["latest"]["id"])
        assert v is not None and v.status == "failed"
    assert calls["n"] == 3


def test_transient_error_then_success(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.embeddings import HashEmbedder

    state = {"fail": True}

    class Flaky(HashEmbedder):
        def embed(self, texts: list[str], input_type: Any) -> list[list[float]]:
            if state["fail"]:
                state["fail"] = False
                raise EmbeddingError("blip")
            return super().embed(texts, input_type)

    monkeypatch.setattr("app.ingest.worker.get_embedder", lambda *a: Flaky())
    doc = ingest(api, "product-faq.txt")
    assert doc["latest"]["status"] == "ready"


def test_upload_rate_limit(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "uploads_per_hour", 2)
    codes = [upload(api, f"n{i}.txt", data=f"note {i}".encode()).status_code for i in range(3)]
    assert codes == [202, 202, 429]


def test_filename_is_metadata_only(api: Api) -> None:
    r = upload(api, "../../etc/passwd.txt", data=b"harmless text")
    assert r.status_code == 202
    latest = r.json()["document"]["latest"]
    assert latest["original_filename"] == "passwd.txt"
    assert "storage_key" not in latest  # never exposed


def test_deleted_document_jobs_are_cancelled(api: Api) -> None:
    r = upload(api, "product-faq.txt")
    doc_id = r.json()["document"]["id"]
    api.client.delete(f"/api/v1/documents/{doc_id}", headers=api.login(EDITOR))
    assert drain(api.maker) == 0
    with api.session() as db:
        job = db.scalar(select(IngestionJob))
        assert job is not None and job.status == "failed"

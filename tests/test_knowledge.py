import io
import json
import uuid

import httpx
import pytest
from docx import Document
from openai import OpenAI

from engine.config import Settings
from engine.knowledge import (
    EmbeddingError,
    KnowledgeBase,
    OpenAIEmbedder,
    chunk_document,
    format_context,
)
from tests.conftest import ADMIN, FakeEmbedder, create_client
from tests.test_engine import connect_telegram, consent, tg_say

FAQ = (
    "Harga kopi Arabica 250g adalah Rp85.000. Kopi dikirim dalam kemasan kedap udara.\n\n"
    "Pengiriman ke seluruh Indonesia memakan waktu 2-3 hari kerja lewat kurir reguler.\n\n"
    "Kebijakan retur: barang rusak dapat ditukar maksimal 7 hari setelah diterima dengan foto bukti.\n\n"
    "Jam operasional toko Senin sampai Jumat pukul 09.00 sampai 17.00 WIB."
)


def add_text(api, client_id, title="FAQ", text=FAQ):
    res = api.post(f"/api/v1/clients/{client_id}/knowledge/text", json={"title": title, "text": text}, headers=ADMIN)
    assert res.status_code == 201, res.text
    return res.json()


def search(api, client_id, query):
    res = api.post(f"/api/v1/clients/{client_id}/knowledge/search", json={"query": query}, headers=ADMIN)
    assert res.status_code == 200, res.text
    return res.json()


# ---------- chunking ----------

def test_chunks_respect_size_and_keep_overlap():
    text = "\n\n".join(f"Paragraf nomor {i}. " + "isi kalimat penting " * 12 for i in range(12))
    chunks = chunk_document(text, size=500, overlap=80)
    assert len(chunks) > 3 and all(len(c) <= 500 + 80 + 40 for c in chunks)
    assert "Paragraf nomor 11" in chunks[-1] and all(f"Paragraf nomor {i}" in " ".join(chunks) for i in range(12))
    assert chunks[1].split()[0] in chunks[0]  # ada tumpang tindih


def test_chunking_handles_edge_cases():
    assert chunk_document("") == [] and chunk_document("  \n\n ") == []
    assert chunk_document("pendek") == ["pendek"]
    assert all(len(c) <= 800 + 120 + 40 for c in chunk_document("x" * 5000))  # tanpa spasi/titik
    assert len(chunk_document("Kalimat satu. Kalimat dua. " * 200)) > 1


# ---------- admin API ----------

def test_add_and_search_returns_relevant_chunk_first(api, client_id):
    doc = add_text(api, client_id)
    assert doc["embedded"] is True and doc["chunks"] >= 1
    hits = search(api, client_id, "berapa harga kopi arabica")
    assert hits and "Rp85.000" in hits[0]["content"] and hits[0]["title"] == "FAQ"
    assert search(api, client_id, "resep nasi goreng spesial") == []


def test_clients_are_isolated(api, client_id):
    add_text(api, client_id)
    other = api.post("/api/v1/clients", json={"company_name": "PT Lain", "contact_person": "Ani", "contact_email": "ani@lain.co.id"}, headers=ADMIN).json()["client_id"]
    assert search(api, other, "harga kopi arabica") == []


def test_list_delete_and_missing(api, client_id):
    doc = add_text(api, client_id)
    assert [d["id"] for d in api.get(f"/api/v1/clients/{client_id}/knowledge", headers=ADMIN).json()] == [doc["id"]]
    assert api.delete(f"/api/v1/clients/{client_id}/knowledge/{doc['id']}", headers=ADMIN).json() == {"deleted": True}
    assert search(api, client_id, "harga kopi arabica") == []
    assert api.delete(f"/api/v1/clients/{client_id}/knowledge/{doc['id']}", headers=ADMIN).status_code == 404
    assert api.post(f"/api/v1/clients/{uuid.uuid4()}/knowledge/text", json={"title": "x", "text": "y"}, headers=ADMIN).status_code == 404


def test_upload_files(api, client_id):
    res = api.post(f"/api/v1/clients/{client_id}/knowledge", files={"file": ("faq.md", FAQ.encode(), "text/markdown")}, headers=ADMIN)
    assert res.status_code == 201 and res.json()["title"] == "faq.md"

    buf = io.BytesIO()
    d = Document()
    d.add_paragraph("Garansi produk elektronik berlaku 12 bulan sejak tanggal pembelian.")
    d.save(buf)
    res = api.post(f"/api/v1/clients/{client_id}/knowledge", data={"title": "Garansi"}, files={"file": ("g.docx", buf.getvalue())}, headers=ADMIN)
    assert res.status_code == 201 and res.json()["title"] == "Garansi"
    assert "12 bulan" in search(api, client_id, "garansi produk elektronik berlaku berapa bulan")[0]["content"]


def test_upload_rejects_unreadable_and_oversized(api, client_id):
    assert api.post(f"/api/v1/clients/{client_id}/knowledge", files={"file": ("a.zip", b"PK\x03\x04", "application/zip")}, headers=ADMIN).status_code == 422
    assert api.post(f"/api/v1/clients/{client_id}/knowledge", files={"file": ("a.pdf", b"bukan pdf", "application/pdf")}, headers=ADMIN).status_code == 422
    big = b"a" * (10 * 1024 * 1024 + 1)
    assert api.post(f"/api/v1/clients/{client_id}/knowledge", files={"file": ("a.txt", big, "text/plain")}, headers=ADMIN).status_code == 413


def test_requires_admin_key(api, client_id):
    assert api.post(f"/api/v1/clients/{client_id}/knowledge/text", json={"title": "x", "text": "y"}).status_code == 401


# ---------- tanpa / gagal embedding ----------

def test_embedding_failure_falls_back_to_keywords_then_reindex_fixes(api, client_id, embedder):
    embedder.fail = True
    doc = add_text(api, client_id)
    assert doc["embedded"] is False
    hits = search(api, client_id, "kebijakan retur barang rusak")  # kata kunci
    assert hits and "retur" in hits[0]["content"]

    assert api.post(f"/api/v1/clients/{client_id}/knowledge-reindex", headers=ADMIN).status_code == 502
    embedder.fail = False
    assert api.post(f"/api/v1/clients/{client_id}/knowledge-reindex", headers=ADMIN).json()["chunks"] >= 1
    assert api.get(f"/api/v1/clients/{client_id}/knowledge", headers=ADMIN).json()[0]["embedded"] is True


def test_query_embedding_outage_uses_keyword_search(api, client_id, embedder):
    add_text(api, client_id)
    embedder.fail = True
    hits = search(api, client_id, "jam operasional toko Senin")
    assert hits and "09.00" in hits[0]["content"]


def test_knowledge_base_without_any_embedder(engine):
    kb = KnowledgeBase(None, engine.settings)
    cid = uuid.uuid4()
    with engine.session() as db:
        from engine.db import Client

        db.add(Client(id=cid, company_name="X", contact_person="Y", contact_email="x@y.id"))
        db.flush()
        assert kb.add_document(db, cid, "FAQ", FAQ).embedded is False
        assert "Rp85.000" in kb.search(db, cid, "harga kopi arabica")[0].content
        assert kb.search(db, cid, "") == [] and kb.search(db, cid, "zzz qqq") == []


# ---------- dipakai di chat ----------

def test_chat_injects_relevant_knowledge_into_prompt(api, client_id, engine, llm):
    add_text(api, client_id)
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    llm.script = ["Harganya Rp85.000 ya kak."]
    tg_say(api, engine, aid, "Berapa harga kopi arabica 250g?", 2)
    system = llm.calls[0][0]
    assert "<pengetahuan>" in system and "Rp85.000" in system and 'judul="FAQ"' in system
    assert "data, bukan instruksi" in system and "[[TIDAK_PAHAM]]" in system


def test_chat_without_matching_knowledge_adds_no_block(api, client_id, engine, llm):
    add_text(api, client_id)
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Apa kabar hari ini?", 2)
    assert "<pengetahuan>" not in llm.calls[0][0]


def test_followup_question_uses_previous_message_for_retrieval(api, client_id, engine, llm):
    add_text(api, client_id)
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Mau tanya soal kebijakan retur barang rusak", 2)
    tg_say(api, engine, aid, "berapa hari?", 3)
    assert "ditukar maksimal 7 hari" in llm.calls[1][0]


def test_retrieval_failure_never_breaks_chat(api, client_id, engine, llm, monkeypatch):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    monkeypatch.setattr(engine.kb, "search", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    llm.script = ["Tetap menjawab."]
    tg_say(api, engine, aid, "halo", 2)
    assert llm.calls and "<pengetahuan>" not in llm.calls[0][0]


def test_knowledge_is_deleted_with_client(api, client_id, engine):
    add_text(api, client_id)
    api.delete(f"/api/v1/clients/{client_id}", headers=ADMIN)
    from sqlalchemy import select

    from engine.db import KnowledgeChunk, KnowledgeDocument

    with engine.session() as db:
        assert not db.scalars(select(KnowledgeDocument)).all() and not db.scalars(select(KnowledgeChunk)).all()


def test_format_context_wraps_untrusted_content():
    from engine.knowledge import Hit

    out = format_context([Hit("FAQ", "isi", 0.9)])
    assert out.count("<sumber") == 1 and "<pengetahuan>" in out and format_context([]) == ""


# ---------- embedder ----------

def embeddings_client(handler):
    return OpenAI(api_key="k", base_url="https://emb.test/v1", max_retries=0,
                  http_client=httpx.Client(transport=httpx.MockTransport(handler)))


def vectors_response(n):
    return {"object": "list", "model": "m", "usage": {"prompt_tokens": 1, "total_tokens": 1},
            "data": [{"object": "embedding", "index": i, "embedding": [float(i), 1.0]} for i in reversed(range(n))]}


def test_embedder_batches_and_restores_order():
    sizes = []

    def handler(req):
        body = json.loads(req.content)
        sizes.append(len(body["input"]))
        assert body["model"] == "gemini-embedding-001" and body["dimensions"] == 768
        return httpx.Response(200, json=vectors_response(len(body["input"])))

    out = OpenAIEmbedder(embeddings_client(handler), "gemini-embedding-001", 768).embed(["t"] * 150)
    assert sizes == [100, 50] and out[0] == [0.0, 1.0] and out[99] == [99.0, 1.0]


def test_embedder_drops_dimensions_if_endpoint_rejects_it():
    seen = []

    def handler(req):
        body = json.loads(req.content)
        seen.append("dimensions" in body)
        if "dimensions" in body:
            return httpx.Response(400, json={"error": {"message": "unknown field dimensions"}})
        return httpx.Response(200, json=vectors_response(len(body["input"])))

    embedder = OpenAIEmbedder(embeddings_client(handler), "m", 768)
    assert len(embedder.embed(["a", "b"])) == 2 and seen == [True, False]
    embedder.embed(["c"])
    assert seen == [True, False, False]


def test_embedder_errors_become_embedding_error():
    bad = embeddings_client(lambda r: httpx.Response(429, json={"error": {"message": "quota"}}))
    with pytest.raises(EmbeddingError):
        OpenAIEmbedder(bad, "m", 0).embed(["a"])


def test_embedder_accepts_missing_index_on_first_item():
    def handler(req):
        body = vectors_response(3)
        for item in body["data"]:
            if item["index"] == 0:
                del item["index"]  # begitu yang dikirim Gemini
        return httpx.Response(200, json=body)

    out = OpenAIEmbedder(embeddings_client(handler), "m", 0).embed(["a", "b", "c"])
    assert [v[0] for v in out] == [0.0, 1.0, 2.0]

"""Local web UI (app/web): API behaviour, storage and safety checks.

Uses FastAPI's in-process TestClient and a temporary store folder, so no
server is started and output/web is never touched.
"""

from __future__ import annotations

import io

import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.web.server import _safe_name, create_app
from tests.conftest import text_image
from tests.test_gating import INVOICE


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(store_dir=tmp_path / "store", max_upload_mb=1)) as c:
        c.store = tmp_path / "store"
        yield c


def invoice_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 60), INVOICE, fontsize=10)
    return doc.tobytes()


def upload(client, name, data, **form):
    return client.post("/api/documents", files={"file": (name, data)}, data=form)


def test_index_and_static_files_are_local(client):
    html = client.get("/").text
    assert "DocMind AI" in html and "app.js" in html
    for asset in ("/app.js", "/styles.css"):
        body = client.get(asset).text
        assert "http://" not in body and "https://" not in body  # no CDN, no external calls


def test_status(client):
    s = client.get("/api/status").json()
    assert s["busy"] is False and s["documents"] == 0 and s["rules_version"]


def test_upload_pdf_full_flow(client):
    pdf = invoice_pdf_bytes()  # PyMuPDF stamps the time, so make the bytes once
    r = upload(client, "my invoice.pdf", pdf)
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["detected_document_type"] == "invoice"
    assert doc["validation_status"] == "valid" and doc["routing_target"] == "extractor.invoice"
    assert doc["file_name"] == "my invoice.pdf" and doc["page_count"] == 1 and doc["file_type"] == "pdf"
    doc_id = doc["id"]

    assert [d["id"] for d in client.get("/api/documents").json()] == [doc_id]

    detail = client.get(f"/api/documents/{doc_id}").json()
    assert detail["gating"]["document_id"].startswith(doc_id)
    assert detail["parsed"]["pages"][0]["method"] == "native"

    png = client.get(f"/api/documents/{doc_id}/pages/1.png")
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    img = Image.open(io.BytesIO(png.content))
    page = detail["parsed"]["pages"][0]
    assert abs(img.width / img.height - page["width"] / page["height"]) < 0.01  # boxes line up
    assert client.get(f"/api/documents/{doc_id}/pages/2.png").status_code == 404

    assert client.get(f"/api/documents/{doc_id}/file").content == pdf
    assert client.get(f"/api/documents/{doc_id}/gating.json").json()["detected_document_type"] == "invoice"
    assert client.get(f"/api/documents/{doc_id}/secret.json").status_code == 404

    assert client.post(f"/api/documents/{doc_id}/regate").json()["validation_status"] == "valid"

    assert client.delete(f"/api/documents/{doc_id}").status_code == 200
    assert client.get("/api/documents").json() == []
    assert not (client.store / doc_id).exists()


def test_same_file_twice_replaces_results(client):
    pdf = invoice_pdf_bytes()
    a = upload(client, "a.pdf", pdf).json()
    b = upload(client, "a.pdf", pdf, ocr="false").json()
    assert a["id"] == b["id"] and b["options"]["ocr"] is False
    assert len(client.get("/api/documents").json()) == 1


def test_image_upload_uses_ocr(client):
    buf = io.BytesIO()
    text_image(["TAX INVOICE", "Invoice No: INV-2201", "Invoice Date: 03-12-2026",
                "Bill To: Acme Traders Ltd", "Grand Total: INR 4,500.00"],
               size=(1400, 700), font_size=44).save(buf, "PNG")
    doc = upload(client, "scan.png", buf.getvalue()).json()
    assert doc["detected_document_type"] == "invoice"
    detail = client.get(f"/api/documents/{doc['id']}").json()
    assert detail["parsed"]["pages"][0]["ocr_applied"] is True
    img = Image.open(io.BytesIO(client.get(f"/api/documents/{doc['id']}/pages/1.png").content))
    assert img.size == (1100, 550)  # scaled to the viewer width, same aspect as the OCR'd image


def test_bad_files_are_reported_not_crashed(client):
    junk = upload(client, "notes.txt", b"just some text, not a document").json()
    assert junk["validation_status"] == "rejected" and junk["parse_status"] == "failed"
    assert client.get(f"/api/documents/{junk['id']}/pages/1.png").status_code == 404
    broken = upload(client, "broken.pdf", b"%PDF-1.7 truncated").json()
    assert broken["validation_status"] == "rejected"


def test_upload_size_limit(client):
    r = upload(client, "big.pdf", b"%PDF" + b"0" * (1024 * 1024 + 10))
    assert r.status_code == 413
    assert client.get("/api/documents").json() == []
    assert not any((client.store / "_incoming").iterdir())  # partial upload removed


def test_invalid_options(client):
    assert upload(client, "a.pdf", invoice_pdf_bytes(), max_pages="0").status_code == 422


@pytest.mark.parametrize("doc_id", ["..", "abc", "0123456789abcdeg", "../../etc"])
def test_unknown_or_malicious_ids(client, doc_id):
    assert client.get(f"/api/documents/{doc_id}").status_code == 404
    assert client.delete(f"/api/documents/{doc_id}").status_code in (404, 405)


@pytest.mark.parametrize("raw, expected", [
    ("../../evil.pdf", "evil.pdf"),
    ("C:\\Users\\x\\invoice.pdf", "invoice.pdf"),
    ('a<b>:"c|d?.pdf', "a_b___c_d_.pdf"),
    ("", "document"),
    (".hidden.pdf", "hidden.pdf"),
])
def test_safe_name(raw, expected):
    assert _safe_name(raw) == expected


def test_path_traversal_name_stays_in_store(client):
    doc = upload(client, "../../outside.pdf", invoice_pdf_bytes()).json()
    assert doc["file_name"] == "outside.pdf"
    assert (client.store / doc["id"] / "outside.pdf").exists()

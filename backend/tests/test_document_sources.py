"""Synthetic fixtures only. Exercise the same isolated worker as the chat and workspace paths."""

import base64
import json
import subprocess
import sys
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.agents.sandbox import LocalSandbox
from app.core.attachments import AttachmentError, decode_text, prepare, prepare_for_chat
from app.main import create_app
from app.schemas import ContextAttachment
from app.tools import document_worker
from app.tools.base import ToolContext
from app.tools.documents import (
    DOCUMENT_TYPES,
    MAX_DOCUMENT_BYTES,
    DocumentError,
    DocumentReadTool,
    extract_document,
)


def pdf(text=True):
    out = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    if text:
        page = writer.add_blank_page(width=300, height=300)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 20 200 Td (Invoice: 49.25) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(out)
    return out.getvalue()


def archive(parts):
    out = BytesIO()
    with ZipFile(out, "w", compression=ZIP_DEFLATED) as zf:
        for name, content in parts.items():
            zf.writestr(name, content)
    return out.getvalue()


def word(text="Dana owns QA"):
    return archive(
        {
            "word/document.xml": f"""<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
        <w:body><w:p/><w:p><w:r><w:t>{text}</w:t></w:r></w:p>
        <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Friday</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
        </w:body></w:document>"""
        }
    )


def workbook():
    return archive(
        {
            "xl/workbook.xml": '<workbook xmlns:r="urn:relationships"><sheets><sheet name="Costs" r:id="rId2"/></sheets></workbook>',
            "xl/_rels/workbook.xml.rels": '<Relationships><Relationship Id="rId2" Target="/xl/worksheets/sheet2.xml"/></Relationships>',
            "xl/sharedStrings.xml": "<sst><si><t>Invoice</t></si></sst>",
            "xl/worksheets/sheet2.xml": """<worksheet><dimension ref="A1:XFD1048576"/><sheetData>
            <row r="7"><c r="A7" t="s"><v>0</v></c><c r="B7"><v>49.25</v></c>
            <c r="C7"><f>1+1</f><v>2</v></c><c r="D7" t="inlineStr"><is><t>Paid</t></is></c>
            <c r="E7"><f>1/0</f></c></row></sheetData></worksheet>""",
        }
    )


def item(name, data):
    return {"name": name, "mime": "application/octet-stream", "data": base64.b64encode(data).decode()}


def test_pdf_real_page_numbers_and_blank_pages():
    result = extract_document("invoice.PDF", pdf())
    assert "[page 1] (no extractable text" in result["text"]
    assert "[page 2] Invoice: 49.25" in result["text"]
    assert not result["truncated"]


def test_word_exact_paragraph_and_cell():
    (doc,) = prepare([item("notes.docx", word())])
    assert decode_text(doc) == ("[paragraph 2] Dana owns QA\n[table 1 R1C1] Friday", False)


def test_excel_sparse_cells_are_cited_without_computing_formulas():
    result = extract_document("ledger.xlsx", workbook())
    assert result["text"].splitlines() == [
        "[Costs!A7] Invoice",
        "[Costs!B7] 49.25",
        "[Costs!C7] (formula; cached value: 2)",
        "[Costs!D7] Paid",
        "[Costs!E7] (formula; no cached value)",
    ]


def test_truncation_marked_at_both_budgets():
    (doc,) = prepare([item("long.docx", word("x" * 30_000))])
    assert doc.truncated and len(doc.data) <= 20_000
    text, truncated = decode_text(doc)
    assert truncated and len(text) <= 4000


@pytest.mark.parametrize(
    "name,data,reason",
    [
        ("blank.pdf", pdf(False), "OCR"),
        ("cut.pdf", pdf()[:-15], "truncated"),
        ("broken.xlsx", workbook()[:-50], "truncated"),
        ("macro.docx", archive({"word/vbaProject.bin": b"", "word/document.xml": ""}), "Macro"),
        ("doctype.docx", archive({"word/document.xml": "<!DOCTYPE a><a/>"}), "Invalid"),
        ("large.xlsx", archive({"xl/workbook.xml": b"0" * (16 * 1024**2 + 1)}), "expanded"),
    ],
)
def test_refuse_unreadable_or_unsafe(name, data, reason):
    with pytest.raises(DocumentError, match=reason):
        extract_document(name, data)


def test_document_size_cap():
    with pytest.raises(AttachmentError, match="4 MB"):
        prepare([item("too-big.pdf", b"x" * (MAX_DOCUMENT_BYTES + 1))])


def test_chat_advertises_formats_and_explains_scans(settings):
    with TestClient(create_app(settings)) as client:
        limits = client.get("/chat/attachments").json()["files"]
        assert DOCUMENT_TYPES.keys() <= set(limits["extensions"])
        assert limits["document_max_bytes"] == MAX_DOCUMENT_BYTES
        response = client.post(
            "/chat", json={"message": "read", "context": {"attachments": [item("scan.pdf", pdf(False))]}}
        )
        assert response.status_code == 422
        assert "OCR" in response.json()["error"]["message"]


async def test_workspace_read_checks_sandbox_and_revalidates(settings, tmp_path):
    ctx = ToolContext(settings=settings, sandbox=LocalSandbox(settings))
    tool = DocumentReadTool()
    path = tmp_path / "notes.docx"
    params = {"path": str(path)}
    path.write_bytes(word())
    result = await tool.run(params, ctx)
    assert result.ok and "[paragraph 2]" in result.output["text"]
    assert (await tool.verify(params, result, ctx)).verified
    path.write_bytes(word("Kai owns QA"))
    assert not (await tool.verify(params, result, ctx)).verified
    outside = await tool.run({"path": str(tmp_path.parent / "unavailable.docx")}, ctx)
    assert not outside.ok and "outside" in outside.error


def test_chat_extract_preserves_source_name_and_shares_budget():
    files = [ContextAttachment(**item(f"notes-{i}.docx", word("x" * 5000))) for i in range(2)]
    prepare_for_chat(files)
    excerpts = prepare([file.model_dump() for file in files])
    assert [f.name for f in excerpts] == ["notes-0.docx", "notes-1.docx"]
    assert sum(len(f.data) for f in excerpts) <= 6000
    assert all(
        f.kind == "text" and f.data.startswith(b"[paragraph 2]") and b"TRUNCATED" in f.data for f in excerpts
    )
    with pytest.raises(AttachmentError, match="original document"):
        prepare_for_chat(files)


def test_missing_pdf_parser_is_not_reported_as_a_broken_document():
    # -S removes site packages without changing the environment under the test runner.
    output = subprocess.run(
        [sys.executable, "-I", "-S", document_worker.__file__, "--dobot-document", ".pdf"],
        input=pdf(),
        capture_output=True,
        check=True,
        timeout=8,
    )
    assert "parser unavailable" in json.loads(output.stdout)["error"]

"""One-shot parser for untrusted bytes. Also a PyInstaller runtime hook, before runner.py.

No Office automation, file extraction, relationship fetching, formula or PDF action execution.
Only text-layer PDFs, main-body Word paragraphs/tables and stored spreadsheet values.
"""

from __future__ import annotations

import json
import re
import sys
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

MAX_EXPANDED = 16 * 1024 * 1024
MAX_CHARS = 20_000


class Refused(Exception):
    pass


def _pdf(data):
    from pypdf import PdfReader, apply_configuration

    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        raise Refused("Invalid or truncated PDF.")
    with apply_configuration(
        jbig2dec_binary=None,
        disable_legacy_handling=True,
        stream_decoding_work_maximum_length=MAX_EXPANDED * 2,
        zlib_maximum_output_length=MAX_EXPANDED,
        page_tree_maximum_entries=2048,
        xform_maximum_invocations_per_extraction=256,
    ):
        reader = PdfReader(BytesIO(data), strict=True, xref_stream_maximum_entries=100_000)
        if reader.is_encrypted:
            raise Refused("Encrypted PDF: provide an unlocked copy.")
        for number, page in enumerate(reader.pages, 1):
            if number > 100:
                yield None
                return
            yield f"page {number}", page.extract_text().strip()


def _xml(archive, part):
    from defusedxml.ElementTree import iterparse

    with archive.open(part) as stream:
        elements = iterparse(stream, events=("start",), forbid_dtd=True)
        for count, _ in enumerate(elements, 1):
            if count > 150_000:
                raise Refused("Office part exceeds the XML element limit.")
        return elements.root


def _word(archive):
    body = _xml(archive, "word/document.xml").find("{*}body")
    paragraph = table = 0
    for block in body:
        if block.tag.endswith("}p"):
            paragraph += 1
            yield f"paragraph {paragraph}", _paragraph(block)
        elif block.tag.endswith("}tbl"):
            table += 1
            for row, tr in enumerate(block.findall("{*}tr"), 1):
                for col, tc in enumerate(tr.findall("{*}tc"), 1):
                    text = "\n".join(_paragraph(p) for p in tc.iterfind(".//{*}p"))
                    yield f"table {table} R{row}C{col}", text


def _paragraph(p):
    parts = []
    for node in p.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag == "t":
            parts.append(node.text or "")
        elif tag in {"br", "cr", "tab"}:
            parts.append("\t" if tag == "tab" else "\n")
    return "".join(parts)


def _string(node):
    return "".join(t.text or "" for t in node.iterfind(".//{*}t"))


def _excel(archive):
    shared = []
    if "xl/sharedStrings.xml" in archive.namelist():
        shared = [_string(item) for item in _xml(archive, "xl/sharedStrings.xml")]
    rels = _xml(archive, "xl/_rels/workbook.xml.rels")
    targets = {r.attrib["Id"]: r.attrib["Target"] for r in rels if r.get("TargetMode") != "External"}
    seen = set()
    for sheet in _xml(archive, "xl/workbook.xml").iterfind("./{*}sheets/{*}sheet"):
        rid = next(v for k, v in sheet.attrib.items() if k.endswith("}id"))
        target = targets[rid]
        part = target[1:] if target.startswith("/") else "xl/" + target
        if not part.startswith("xl/worksheets/") or ".." in part or part in seen:
            raise Refused("Unsupported worksheet relationship.")
        seen.add(part)
        # Visit actual cells, not the claimed sheet dimensions (which may be enormous).
        for cell in _xml(archive, part).iterfind("./{*}sheetData/{*}row/{*}c"):
            address = cell.attrib["r"]
            if not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}", address):
                raise Refused("Invalid spreadsheet cell address.")
            value = cell.findtext("{*}v") or ""
            kind = cell.get("t")
            if kind == "s":
                if not value.isdecimal():
                    raise Refused("Invalid shared string reference.")
                value = shared[int(value)]
            elif kind == "inlineStr":
                value = _string(cell)
            elif kind == "b":
                value = "TRUE" if value == "1" else "FALSE"
            if cell.find("{*}f") is not None:
                value = f"(formula; cached value: {value})" if value else "(formula; no cached value)"
            yield f"{sheet.attrib['name']}!{address}", value


def _office(data, suffix):
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > 1024 or sum(i.file_size for i in entries) > MAX_EXPANDED:
            raise Refused("Office archive exceeds the expanded size or entry limit.")
        if any(i.compress_type not in {ZIP_STORED, ZIP_DEFLATED} for i in entries):
            raise Refused("Unsupported Office archive compression.")
        if len(set(archive.namelist())) != len(entries) or any(i.flag_bits & 1 for i in entries):
            raise Refused("Duplicate or encrypted Office parts are not supported.")
        if any(i.filename.lower().endswith("vbaproject.bin") for i in entries):
            raise Refused("Macro-enabled Office documents are not supported.")
        yield from (_word(archive) if suffix == ".docx" else _excel(archive))


def parse(suffix, data):
    lines = []
    remaining = MAX_CHARS
    truncated = readable = False
    for entry in _pdf(data) if suffix == ".pdf" else _office(data, suffix):
        if entry is None:
            truncated = True
            break
        ref, text = entry
        if not text.strip():
            if suffix != ".pdf":
                continue
            text = "(no extractable text; blank page or scan)"
        else:
            readable = True
        line = f"[{ref}] {text}\n"
        if len(line) > remaining:
            # Never cut a spreadsheet amount in half and present it as a complete value.
            if not lines or suffix == ".pdf":
                lines.append(line[:remaining])
            truncated = True
            break
        lines.append(line)
        remaining -= len(line)
    if not readable:
        raise Refused(
            "No extractable text; this may be a scan. OCR is required for scanned pages."
            if suffix == ".pdf"
            else "No readable body text or cells found."
        )
    return {"text": "".join(lines).rstrip(), "truncated": truncated}


def _main():
    if sys.platform.startswith("linux"):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))
    try:
        result = parse(sys.argv[2], sys.stdin.buffer.read(4 * 1024**2))
    except ImportError:
        result = {"error": "Document parser unavailable. Repair the Dobot backend installation."}
    except Refused as exc:
        result = {"error": str(exc)}
    except Exception:
        result = {"error": "Invalid, truncated, encrypted or overly complex document."}
    print(json.dumps(result, ensure_ascii=True))


if sys.argv[1:2] == ["--dobot-document"]:
    _main()
    raise SystemExit(0)

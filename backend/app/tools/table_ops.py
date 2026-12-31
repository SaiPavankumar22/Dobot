"""Bounded calculations over supplied observations. No paths, network, expressions or writes."""

from __future__ import annotations

import csv
import io
import json
import re
import time
from collections import Counter
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.schemas import CheckResult, ExecutionResult, RiskLevel, VerificationResult
from app.tools.base import Tool, ToolContext

MAX_ROWS = 200
MAX_BYTES = 96_000
Column = Annotated[str, Field(min_length=1, max_length=64)]
Cell = str | int | float | None
Row = dict[Column, Cell]
Table = Annotated[list[Row], Field(min_length=1, max_length=MAX_ROWS)] | str
_RESERVED = {"rank", "calculated_total", "reference_value", "reference_source", "difference", "status"}


class TableRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    operation: Literal["rank", "reconcile", "extract"]
    rows: Table
    source: str = ""
    columns: list[Column] = Field(min_length=1, max_length=16)
    key: Column = "id"
    currency: str = Field(default="", pattern="^([A-Z]{3})?$")
    maximum: Cell = None
    descending: bool = False
    reference: Table | None = None
    reference_source: str = ""
    reference_column: Column = "amount"
    shared_limit: bool = False


def _read(table: Table, source: str) -> list[Row]:
    if isinstance(table, str):
        reader = csv.reader(io.StringIO(table.removeprefix("\ufeff"), newline=""), strict=True)
        headers = next(reader, [])
        if not headers or len(headers) != len(set(headers)):
            raise ValueError("CSV needs unique column names")
        data = []
        for fields in reader:
            if len(data) >= MAX_ROWS or len(fields) != len(headers):
                raise ValueError("CSV exceeds row limit or has inconsistent columns")
            data.append(dict(zip(headers, fields, strict=True)))
        if not data:
            raise ValueError("CSV has no data rows")
    else:
        data = table
    rows = []
    for index, raw in enumerate(data, 2):
        if len(raw) > 32 or any(
            not k.strip() or not k.isprintable() or len(k) > 64 or k in _RESERVED for k in raw
        ):
            raise ValueError("Invalid, reserved or excessive input columns")
        row = dict(raw)
        if source:
            if not source.strip() or row.get("source"):
                raise ValueError("Use either a table citation or per-row citations")
            row["source"] = f"{source}#row={index}"
        if any(len(str(v)) > 1024 or "\0" in str(v) for v in row.values()):
            raise ValueError("Invalid or oversized cell")
        rows.append(row)
    return rows


def _number(value: Cell, label: str) -> Decimal:
    text = str(value).strip()
    if not re.fullmatch(r"-?[0-9]{1,16}(?:\.[0-9]{1,6})?", text):
        raise ValueError(f"Missing or ambiguous number: {label}")
    return Decimal(text)


def _identity(row: Row, key: str) -> str:
    value = row.get(key)
    return "" if value is None else str(value).strip()


def _check_source(row: Row, currency: str) -> None:
    source = row.get("source")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("Missing source citation")
    if source.strip().lower().startswith(("http:", "https:")):
        try:
            observed = datetime.fromisoformat(str(row.get("observed_at")))
            if observed.tzinfo is None:
                raise ValueError
        except ValueError:
            raise ValueError("Web observations require observed_at with time zone") from None
    if (currency or row.get("currency")) and row.get("currency") != currency:
        raise ValueError("Missing or incompatible currency")


def _csv(rows: list[Row]) -> str:
    # Spreadsheet readers may evaluate quoted cells as formulas. Escape headers as well as data.
    def safe(value: Cell) -> Cell:
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
            if not re.fullmatch(r"-[0-9]+(?:\.[0-9]+)?", value):
                return "'" + value
        return value

    headers = list(dict.fromkeys(k for row in rows for k in row))
    if len(headers) > 40:
        raise ValueError("Too many distinct output columns")
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    writer.writerow([safe(k) for k in headers])
    for row in rows:
        writer.writerow([safe(row.get(k)) for k in headers])
    return buf.getvalue()


def calculate(params: dict[str, Any]) -> dict[str, Any]:
    """Rank numeric sums, reconcile by exact ID or project required fields with attribution."""
    if len(json.dumps(params, ensure_ascii=False).encode()) > MAX_BYTES:
        raise ValueError("Table input exceeds 96 KB")
    try:
        req = TableRequest.model_validate(params)
    except ValidationError as exc:
        raise ValueError("Invalid table parameters: " + str(exc.errors()[0]["loc"])) from None
    if len(set(req.columns)) != len(req.columns):
        raise ValueError("Repeated column")
    if req.operation == "reconcile" and req.reference is None:
        raise ValueError("Reconciliation requires a reference table")
    if req.operation != "rank" and (req.maximum is not None or req.descending):
        raise ValueError("Filters and ordering require rank")
    if req.operation == "extract" and req.reference is not None:
        raise ValueError("Extraction does not join a reference table")
    if req.maximum is not None and req.reference is not None:
        raise ValueError("Use either a fixed maximum or joined limits")
    limit = _number(req.maximum, "maximum") if req.maximum is not None else None
    inputs = _read(req.rows, req.source)
    refs = _read(req.reference, req.reference_source) if req.reference is not None else []
    if req.shared_limit and (req.operation != "rank" or len(refs) != 1):
        raise ValueError("shared_limit requires rank and exactly one reference row")
    counts = Counter(_identity(row, req.key) for row in inputs)
    ref_counts = Counter(_identity(row, req.key) for row in refs)
    lookup = {_identity(row, req.key): row for row in refs}
    rows: list[Row] = []
    issues: list[Row] = []
    excluded: list[Row] = []
    for row in inputs:
        key = _identity(row, req.key)
        try:
            _check_source(row, req.currency)
            if req.operation == "extract":
                if not all(_identity(row, name) for name in req.columns):
                    raise ValueError("Missing required field")
                fields = [*req.columns, "source", "observed_at"]
                rows.append({k: row[k] for k in fields if k in row})
                continue
            if not key or counts[key] != 1:
                raise ValueError("Missing or duplicate key; check for changed observations")
            total = sum((_number(row.get(name), name) for name in req.columns), Decimal(0))
            row["calculated_total"] = format(total, "f")
            threshold = limit
            if refs:
                if not req.shared_limit and ref_counts[key] != 1:
                    raise ValueError("Duplicate reference key" if key in lookup else "Missing reference")
                ref = refs[0] if req.shared_limit else lookup[key]
                row["reference_source"] = ref.get("source")
                _check_source(ref, req.currency)
                threshold = _number(ref.get(req.reference_column), req.reference_column)
                row["reference_value"] = format(threshold, "f")
            if req.operation == "reconcile":
                assert threshold is not None
                row["difference"] = format(total - threshold, "f")
                if total != threshold:
                    raise ValueError("Amount mismatch")
            elif threshold is not None and total > threshold:
                excluded.append({**row, "status": "Above maximum"})
                continue
            row["status"] = "matched" if req.operation == "reconcile" else "eligible"
            rows.append(row)
        except ValueError as exc:
            issues.append({**row, "status": str(exc)})
    for ref in [] if req.shared_limit else refs:
        key = _identity(ref, req.key)
        if not key or ref_counts[key] > 1 or key not in counts:
            issues.append(
                {**ref, "status": "Duplicate reference key" if ref_counts[key] > 1 else "Unmatched reference"}
            )
    if req.operation == "rank":
        rows.sort(key=lambda r: _identity(r, req.key))
        rows.sort(key=lambda r: Decimal(str(r["calculated_total"])), reverse=req.descending)
        rows = [{"rank": i, **row} for i, row in enumerate(rows, 1)]
    # Save only eligible rows in a shortlist. Reconciliation reports must include discrepancies.
    report = rows + issues if req.operation == "reconcile" else rows
    verb = {"reconcile": "matched", "extract": "extracted", "rank": "ranked"}[req.operation]
    summary = f"{len(rows)} {verb}, {len(excluded)} above maximum, {len(issues)} issues."
    if issues:
        # Keep the narrator's bounded summary free of arbitrary source text.
        reasons = Counter(str(row["status"]).partition(":")[0] for row in issues)
        summary += " " + "; ".join(f"{reason}: {count}" for reason, count in reasons.items())
    output = {
        "summary": summary,
        "rows": rows,
        "excluded": excluded,
        "issues": issues,
        "csv": _csv(report) if report else "",
        "scope": "Computed from supplied observations only; citations are not independently fetched.",
    }
    if len(json.dumps(output, ensure_ascii=False).encode()) > 384_000:
        raise ValueError("Table output exceeds 384 KB; use a smaller batch")
    return output


class TableOpsTool(Tool):
    name = "table_ops"
    description = (
        "Local calculation from cited rows or CSV text: extract required fields, rank sums "
        "under a fixed or joined cap, or reconcile totals by key. Returns rows, exclusions, issues and CSV."
    )
    parameters = TableRequest.model_json_schema()
    risk_floor = RiskLevel.LOW

    async def run(self, params: dict[str, Any], ctx: ToolContext) -> ExecutionResult:
        started = time.perf_counter()
        ctx.check_cancelled()
        try:
            return self.ok(self.name, calculate(params), started)
        except (ValueError, TypeError, csv.Error, RecursionError) as exc:
            return self.fail(self.name, str(exc), started)

    async def verify(
        self, params: dict[str, Any], result: ExecutionResult, ctx: ToolContext
    ) -> VerificationResult:
        ctx.check_cancelled()
        try:
            valid = result.ok and calculate(params) == result.output
        except (ValueError, TypeError, csv.Error, RecursionError):
            valid = False
        return VerificationResult(
            verified=valid,
            checks=[CheckResult(name="table_recomputed", passed=valid)],
            notes="Checks calculations and citation preservation, not external facts.",
        )

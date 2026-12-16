"""Universal Gradelink Admin Report parser (HTML/JS-escaped tables -> JSON & Excel)."""

from __future__ import annotations

import io
import re
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from bs4 import BeautifulSoup, Tag
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from parser import KST, _normalize_spaces, unescape_js_html

_HEADER_FILL = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
_HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
_BODY_FONT = Font(name="Calibri", size=10)


def _extract_report_title(soup: BeautifulSoup, source_url: str) -> str:
    """Infer a human-readable report title from DOM headings or source URL."""
    for tag_name in ("h1", "h2", "h3", "title"):
        tag = soup.find(tag_name)
        if tag:
            txt = _normalize_spaces(tag.get_text(" ", strip=True))
            if txt and txt.lower() not in ("gradelink", "report"):
                return txt

    if source_url:
        path = urlparse(source_url).path.rstrip("/")
        if path:
            return path.split("/")[-1]
    return "Gradelink Admin Report"


def _is_leaf_data_table(table: Tag) -> bool:
    """Return True if table contains direct data rows rather than only wrapping nested tables."""
    # Ignore tables that wrap another table inside their cells unless they have direct data rows
    nested_tables = table.find_all("table")
    direct_rows = _get_direct_rows(table)
    if len(direct_rows) < 2:
        return False
    if nested_tables:
        # Check if most direct rows actually contain nested tables
        rows_with_nested = sum(1 for tr in direct_rows if tr.find("table") is not None)
        if rows_with_nested >= len(direct_rows) / 2:
            return False
    return True


def _get_direct_rows(table: Tag) -> list[Tag]:
    """Collect direct <tr> children of table or its direct thead/tbody/tfoot."""
    rows: list[Tag] = []
    for child in table.children:
        if not isinstance(child, Tag):
            continue
        if child.name == "tr":
            rows.append(child)
        elif child.name in ("thead", "tbody", "tfoot"):
            for sub in child.children:
                if isinstance(sub, Tag) and sub.name == "tr":
                    rows.append(sub)
    return rows


def _row_cells_text(tr: Tag) -> list[str]:
    """Extract normalized cell text from direct th/td children of a row."""
    cells: list[str] = []
    for child in tr.children:
        if isinstance(child, Tag) and child.name in ("th", "td"):
            txt = _normalize_spaces(child.get_text(" ", strip=True))
            colspan_raw = child.get("colspan")
            try:
                colspan = max(1, int(str(colspan_raw))) if colspan_raw else 1
            except ValueError:
                colspan = 1
            cells.append(txt)
            for _ in range(colspan - 1):
                cells.append("")
    return cells


def _dedupe_headers(raw_headers: list[str], width: int) -> list[str]:
    """Ensure unique, non-empty column names matching table width."""
    seen: dict[str, int] = {}
    headers: list[str] = []
    for idx in range(width):
        base = raw_headers[idx] if idx < len(raw_headers) and raw_headers[idx] else f"Column_{idx + 1}"
        count = seen.get(base, 0) + 1
        seen[base] = count
        headers.append(base if count == 1 else f"{base}_{count}")
    return headers


def _looks_like_header_row(tr: Tag, cells: list[str]) -> bool:
    """Heuristic to detect whether the first row is a column header row."""
    if tr.find("th") is not None:
        return True
    if tr.parent and isinstance(tr.parent, Tag) and tr.parent.name == "thead":
        return True
    non_empty = [c for c in cells if c]
    if len(non_empty) >= 2:
        # Check if cells are bolded or short labels
        bold_count = sum(
            1
            for child in tr.children
            if isinstance(child, Tag)
            and child.name in ("th", "td")
            and (
                child.find(["b", "strong"]) is not None
                or "bold" in (child.get("style") or "").lower()
            )
        )
        if bold_count >= len(non_empty) / 2:
            return True
    return False


def parse_generic_gradelink_report(
    raw_content: str,
    source_url: str = "",
    school_name: str = "Lighthouse International School",
) -> dict[str, Any]:
    """Parse any Gradelink Admin Report HTML/XML into a standardized table-based JSON schema."""
    restored_html = unescape_js_html(raw_content)
    soup = BeautifulSoup(restored_html, "lxml")
    report_title = _extract_report_title(soup, source_url)

    extracted_tables: list[dict[str, Any]] = []
    total_records = 0

    for table in soup.find_all("table"):
        if not _is_leaf_data_table(table):
            continue

        direct_rows = _get_direct_rows(table)
        parsed_rows = [_row_cells_text(tr) for tr in direct_rows]
        parsed_rows = [r for r in parsed_rows if any(cell != "" for cell in r)]
        if len(parsed_rows) < 2:
            continue

        max_cols = max(len(r) for r in parsed_rows)
        if max_cols < 2:
            continue

        first_tr = direct_rows[0]
        first_row = parsed_rows[0]
        if _looks_like_header_row(first_tr, first_row) or len(parsed_rows) >= 2:
            columns = _dedupe_headers(first_row, max_cols)
            data_rows = parsed_rows[1:]
        else:
            columns = [f"Column_{i + 1}" for i in range(max_cols)]
            data_rows = parsed_rows

        records: list[dict[str, str]] = []
        for row in data_rows:
            padded = row + [""] * (max_cols - len(row))
            record = {columns[i]: padded[i] for i in range(max_cols)}
            if any(v != "" for v in record.values()):
                records.append(record)

        if not records:
            continue

        total_records += len(records)
        extracted_tables.append(
            {
                "table_index": len(extracted_tables) + 1,
                "title": f"{report_title} - Table {len(extracted_tables) + 1}",
                "columns": columns,
                "records": records,
            }
        )

    return {
        "metadata": {
            "school_name": school_name,
            "report_title": report_title,
            "source_url": source_url,
            "exported_at": datetime.now(KST).isoformat(timespec="seconds"),
            "total_tables": len(extracted_tables),
            "total_records": total_records,
        },
        "tables": extracted_tables,
    }


def merge_generic_reports(
    reports: list[dict[str, Any]],
    school_name: str = "Lighthouse International School",
) -> dict[str, Any]:
    """Combine multiple parsed generic reports into a single payload."""
    all_tables: list[dict[str, Any]] = []
    titles: list[str] = []
    total_records = 0

    for rep in reports:
        meta = rep.get("metadata", {})
        rtitle = meta.get("report_title", "")
        if rtitle and rtitle not in titles:
            titles.append(rtitle)
        for tbl in rep.get("tables", []):
            new_tbl = dict(tbl)
            new_tbl["table_index"] = len(all_tables) + 1
            all_tables.append(new_tbl)
            total_records += len(tbl.get("records", []))

    return {
        "metadata": {
            "school_name": school_name,
            "report_title": ", ".join(titles) if titles else "Gradelink Admin Reports",
            "source_url": "",
            "exported_at": datetime.now(KST).isoformat(timespec="seconds"),
            "total_tables": len(all_tables),
            "total_records": total_records,
        },
        "tables": all_tables,
    }


def export_generic_excel_bytes(generic_data: dict[str, Any]) -> bytes:
    """Export generic report tables into an Excel workbook (.xlsx) with one sheet per table."""
    wb = Workbook()
    tables = generic_data.get("tables", [])

    if not tables:
        ws = wb.active
        ws.title = "No_Data"
        ws.append(["Message"])
        ws.append(["No structured tables were found in the captured report."])
    else:
        for idx, tbl in enumerate(tables):
            ws = wb.active if idx == 0 else wb.create_sheet()
            raw_title = re.sub(r'[\\/*?:\[\]]', "_", f"Table_{idx + 1}")[:31]
            ws.title = raw_title

            columns: list[str] = tbl.get("columns", [])
            records: list[dict[str, Any]] = tbl.get("records", [])
            ws.append(columns)

            for rec in records:
                ws.append([rec.get(col, "") for col in columns])

            num_cols = max(1, len(columns))
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = f"A1:{get_column_letter(num_cols)}{ws.max_row}"

            for col_idx in range(1, num_cols + 1):
                cell = ws.cell(row=1, column=col_idx)
                cell.fill = _HEADER_FILL
                cell.font = _HEADER_FONT
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

            for row_idx in range(2, ws.max_row + 1):
                for col_idx in range(1, num_cols + 1):
                    cell = ws.cell(row=row_idx, column=col_idx)
                    cell.font = _BODY_FONT
                    cell.alignment = Alignment(vertical="top", wrap_text=True)

            for col_idx in range(1, num_cols + 1):
                col_letter = get_column_letter(col_idx)
                best = 12
                for row_idx in range(1, min(ws.max_row + 1, 150)):
                    val = ws.cell(row=row_idx, column=col_idx).value
                    if val is not None:
                        est = sum(1.7 if ord(ch) > 127 else 1.0 for ch in str(val).split("\n")[0]) + 3
                        if est > best:
                            best = int(est)
                ws.column_dimensions[col_letter].width = min(best, 48)

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()

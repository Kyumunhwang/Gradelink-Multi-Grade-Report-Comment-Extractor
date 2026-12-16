"""Export parsed Gradelink report data to schema_v1 JSON and multi-sheet Excel (.xlsx)."""

from __future__ import annotations

import io
import json
import zipfile
from collections import defaultdict
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

STANDARD_ATTENDANCE_ORDER: list[str] = [
    "Present",
    "Absent",
    "Unexcused Tardy",
    "Excused Tardy",
    "Excused Absent",
    "Early Departure",
    "Half Day Absent",
]

_HEADER_FILL = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
_HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
_BODY_FONT = Font(name="Calibri", size=10)
_MISSING_FILL = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")


def build_comments_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Build flat per-student per-course comment rows for UI preview and Excel Sheet 1."""
    rows: list[dict[str, Any]] = []
    default_term = data.get("metadata", {}).get("term", "")

    for student in data.get("students", []):
        sid = student.get("student_id", "")
        sname = student.get("student_name", "")
        glevel = student.get("grade_level", "")
        sterm = student.get("term", "") or default_term
        grade_map = {g.get("course", ""): g.get("grade", "") for g in student.get("grades", [])}

        for item in student.get("comments", []):
            course = item.get("course", "")
            teacher = item.get("teacher", "")
            comment = item.get("comment", "") or ""
            char_count = item.get("char_count", len(comment))
            rows.append(
                {
                    "Student ID": sid,
                    "Student Name": sname,
                    "Grade Level": glevel,
                    "Term": sterm,
                    "Course": course,
                    "Teacher": teacher,
                    "Grade": grade_map.get(course, ""),
                    "Comment": comment,
                    "Char Count": char_count,
                    "Status": "Missing" if not comment.strip() else "OK",
                }
            )
    return rows


def build_teacher_stats_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Aggregate comment completion and character count statistics per teacher."""
    grouped: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"courses": set(), "total": 0, "completed": 0, "missing": 0, "lengths": []}
    )

    for row in build_comments_rows(data):
        teacher = row["Teacher"] or "(Unassigned)"
        entry = grouped[teacher]
        if row["Course"]:
            entry["courses"].add(row["Course"])
        entry["total"] += 1
        if row["Status"] == "OK":
            entry["completed"] += 1
            entry["lengths"].append(row["Char Count"])
        else:
            entry["missing"] += 1

    stats: list[dict[str, Any]] = []
    for teacher in sorted(grouped.keys()):
        entry = grouped[teacher]
        lengths = entry["lengths"]
        total = entry["total"]
        completed = entry["completed"]
        rate = round((completed / total) * 100, 1) if total > 0 else 0.0
        avg_len = round(sum(lengths) / len(lengths), 1) if lengths else 0.0
        min_len = min(lengths) if lengths else 0
        max_len = max(lengths) if lengths else 0
        stats.append(
            {
                "Teacher": teacher,
                "Courses": ", ".join(sorted(entry["courses"])),
                "Total Entries": total,
                "Completed": completed,
                "Missing": entry["missing"],
                "Completion Rate (%)": rate,
                "Avg Char Count": avg_len,
                "Min Char Count": min_len,
                "Max Char Count": max_len,
            }
        )
    return stats


def _style_header_row(ws: Any, num_cols: int) -> None:
    """Apply header styling, freeze top row, and enable auto-filter."""
    ws.freeze_panes = "A2"
    if ws.max_row >= 1 and num_cols >= 1:
        ws.auto_filter.ref = f"A1:{get_column_letter(num_cols)}{ws.max_row}"
    for col_idx in range(1, num_cols + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 24


def _auto_fit_columns(ws: Any, max_width: int = 50, overrides: dict[int, int] | None = None) -> None:
    """Set readable column widths based on cell content length."""
    overrides = overrides or {}
    for col_idx in range(1, ws.max_column + 1):
        col_letter = get_column_letter(col_idx)
        if col_idx in overrides:
            ws.column_dimensions[col_letter].width = overrides[col_idx]
            continue
        best = 10
        for row_idx in range(1, min(ws.max_row + 1, 200)):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is None:
                continue
            text = str(val)
            # Approximate wider display width for CJK characters
            est = sum(1.8 if ord(ch) > 127 else 1.0 for ch in text.split("\n")[0]) + 3
            if est > best:
                best = int(est)
        ws.column_dimensions[col_letter].width = min(best, max_width)


def export_to_json_bytes(data: dict[str, Any]) -> bytes:
    """Serialize parsed report data to UTF-8 JSON bytes with Korean characters preserved."""
    return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")


def export_to_excel_bytes(data: dict[str, Any]) -> bytes:
    """Generate a 3-sheet Excel workbook (Comments_All, Grades_Summary, By_Teacher) in memory."""
    wb = Workbook()

    # Sheet 1: Comments_All
    ws_comments = wb.active
    ws_comments.title = "Comments_All"
    comment_headers = [
        "Student ID",
        "Student Name",
        "Grade Level",
        "Term",
        "Course",
        "Teacher",
        "Grade",
        "Comment",
        "Char Count",
        "Status",
    ]
    ws_comments.append(comment_headers)
    comment_rows = build_comments_rows(data)
    for row_data in comment_rows:
        ws_comments.append([row_data[h] for h in comment_headers])

    for row_idx in range(2, ws_comments.max_row + 1):
        status_val = ws_comments.cell(row=row_idx, column=10).value
        for col_idx in range(1, len(comment_headers) + 1):
            cell = ws_comments.cell(row=row_idx, column=col_idx)
            cell.font = _BODY_FONT
            if col_idx == 8:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
            else:
                cell.alignment = Alignment(vertical="top")
            if status_val == "Missing":
                cell.fill = _MISSING_FILL

    _style_header_row(ws_comments, len(comment_headers))
    _auto_fit_columns(ws_comments, max_width=32, overrides={8: 72})

    # Sheet 2: Grades_Summary
    ws_grades = wb.create_sheet(title="Grades_Summary")
    students = data.get("students", [])
    default_term = data.get("metadata", {}).get("term", "")

    all_courses = sorted(
        {g.get("course", "") for s in students for g in s.get("grades", []) if g.get("course", "")}
    )
    extra_att_keys = sorted(
        {
            k
            for s in students
            for k in s.get("attendance", {}).keys()
            if k not in STANDARD_ATTENDANCE_ORDER
        }
    )
    att_keys = [
        k for k in STANDARD_ATTENDANCE_ORDER if any(k in s.get("attendance", {}) for s in students)
    ] + extra_att_keys

    grade_headers: list[str] = ["Student ID", "Student Name", "Grade Level", "Term", "GPA"]
    for ak in att_keys:
        grade_headers.extend([f"{ak} (Days)", f"{ak} (%)"])
    grade_headers.extend(all_courses)
    ws_grades.append(grade_headers)

    for s in students:
        att = s.get("attendance", {})
        grade_map = {g.get("course", ""): g.get("grade", "") for g in s.get("grades", [])}
        row_vals: list[Any] = [
            s.get("student_id", ""),
            s.get("student_name", ""),
            s.get("grade_level", ""),
            s.get("term", "") or default_term,
            s.get("gpa", ""),
        ]
        for ak in att_keys:
            ak_info = att.get(ak, {})
            row_vals.append(ak_info.get("count", ""))
            row_vals.append(ak_info.get("rate", ""))
        for course in all_courses:
            row_vals.append(grade_map.get(course, ""))
        ws_grades.append(row_vals)

    for row_idx in range(2, ws_grades.max_row + 1):
        for col_idx in range(1, len(grade_headers) + 1):
            cell = ws_grades.cell(row=row_idx, column=col_idx)
            cell.font = _BODY_FONT
            cell.alignment = Alignment(horizontal="center" if col_idx >= 3 else "left", vertical="center")

    _style_header_row(ws_grades, len(grade_headers))
    _auto_fit_columns(ws_grades, max_width=24)

    # Sheet 3: By_Teacher
    ws_teacher = wb.create_sheet(title="By_Teacher")
    teacher_headers = [
        "Teacher",
        "Courses",
        "Total Entries",
        "Completed",
        "Missing",
        "Completion Rate (%)",
        "Avg Char Count",
        "Min Char Count",
        "Max Char Count",
    ]
    ws_teacher.append(teacher_headers)
    for t_row in build_teacher_stats_rows(data):
        ws_teacher.append([t_row[h] for h in teacher_headers])

    for row_idx in range(2, ws_teacher.max_row + 1):
        for col_idx in range(1, len(teacher_headers) + 1):
            cell = ws_teacher.cell(row=row_idx, column=col_idx)
            cell.font = _BODY_FONT
            cell.alignment = Alignment(
                horizontal="left" if col_idx <= 2 else "right",
                vertical="center",
                wrap_text=(col_idx == 2),
            )

    _style_header_row(ws_teacher, len(teacher_headers))
    _auto_fit_columns(ws_teacher, max_width=40)

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()



def export_per_grade_json_zip_bytes(data: dict[str, Any]) -> bytes:
    """Package per-grade schema_v1 JSON files (e.g., m6.json..h12.json) and unified all_grades.json into a ZIP."""
    meta = data.get("metadata", {})
    students = data.get("students", [])
    by_grade: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for s in students:
        gl = str(s.get("grade_level") or "unknown").strip()
        by_grade[gl].append(s)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("all_grades.json", export_to_json_bytes(data))
        for gl, group_students in sorted(by_grade.items()):
            prefix = "m" if gl.isdigit() and int(gl) <= 8 else ("h" if gl.isdigit() else "g")
            filename = f"{prefix}{gl}.json"
            grade_payload = {
                "metadata": {
                    "school_name": meta.get("school_name", "Lighthouse International School"),
                    "term": meta.get("term", ""),
                    "exported_at": meta.get("exported_at", ""),
                    "total_students": len(group_students),
                },
                "students": group_students,
            }
            zf.writestr(filename, export_to_json_bytes(grade_payload))

    buffer.seek(0)
    return buffer.getvalue()

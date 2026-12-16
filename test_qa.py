"""QA verification suite covering all requirements in QA.md and SKILLS.md."""

from __future__ import annotations

import io
import json
from pathlib import Path

from openpyxl import load_workbook

from exporter import export_to_excel_bytes, export_to_json_bytes
from parser import merge_parsed_reports, parse_gradelink_html

REPORT_PATH = Path(__file__).parent / "report.html"


def _load_primary_report_html() -> tuple[str, int]:
    """Load local report.html if present, otherwise return a synthetic bilingual fixture."""
    if REPORT_PATH.exists():
        return REPORT_PATH.read_text(encoding="utf-8"), 13
    script_payload = (
        "document.write('<div style=\"font-weight:bold\">Coding (Mr. Hwang)</div>"
        "<div><p style=\\'margin: 0px; padding: 0px;\\'>Scratch Project로 \\'점프게임\\'을 제작했습니다.</p></div>"
        "<div style=\"font-weight:bold\">M6-7 English Lab (Ms. Lee)</div>"
        "<div><p style=\\'margin: 0px; padding: 0px;\\'>Strong growth in grammar.</p></div>"
        "<div style=\"font-weight:bold\">Physical Education (Mr. Pyung)</div>"
        "<div><p style=\\'margin: 0px; padding: 0px;\\'>학급 전체에 건강한 스포츠 맨십을 보였습니다.</p></div>')"
    )
    html = _make_sample_html(
        "1393",
        "KANG, Dongho",
        "6",
        script_payload,
        [("Coding", "Mr. Hwang", "A+"), ("M6-7 English Lab", "Ms. Lee", "C+"), ("Physical Education", "Mr. Pyung", "A")],
    )
    return html, 1


def _make_sample_html(student_id: str, name: str, grade_level: str, comment_script: str, courses: list[tuple[str, str, str]]) -> str:
    """Build a minimal Gradelink-compatible HTML fixture."""
    rows_html = []
    for idx, (course, teacher, grade) in enumerate(courses):
        if idx > 0:
            rows_html.append("<script LANGUAGE='JavaScript'>document.write(\"</tr><tr class='TDCellHeight'>\")</script>")
        rows_html.append(
            f"""
            <td class="ClassTitleTD"><span class="SubjectName">{course} ({teacher})</span></td>
            <td><table><tr><td class="GradeTD">{grade}</td></tr></table></td>
            """
        )
    return f"""
    <!DOCTYPE html>
    <html>
    <body>
      <table class="MainTable">
        <tr><td>Semester 2 2025-2026 Report Card</td></tr>
        <tr><td><span>Student Name: </span><b>{name}\xa0({student_id})</b></td><td>Grade Level: {grade_level}</td></tr>
        <tr><td>
          <table class="StandardClassesTable">
            <tr class="TDCellHeight">{''.join(rows_html)}</tr>
            <tr class="TDCellHeight"><td><span>GPA</span></td><td>3.75</td></tr>
          </table>
          <table>
            <tr><td><b>School Attendance</b></td></tr>
            <tr><td class="AttenTitleWidth">Present</td><td class="SchAttTD">90</td><td class="SchAttPercTD">97.83%</td></tr>
            <tr><td class="AttenTitleWidth">Absent</td><td class="SchAttTD">2</td><td class="SchAttPercTD">2.17%</td></tr>
          </table>
        </td></tr>
      </table>
      <table class="MainTable">
        <tr><td class="TermCommentsTD">
          <script Language="JavaScript">
            {comment_script}
          </script>
        </td></tr>
      </table>
    </body>
    </html>
    """


def test_qa1_escaped_html_and_apostrophes() -> None:
    """QA 1: Escaped quotes and English apostrophes inside <script> must not truncate comments."""
    script_payload = (
        "document.write('<div style=\"font-weight:bold\">English (Ms. Yu)</div>"
        "<div><p style=\\'margin: 0px; padding: 0px;\\'>"
        "Dongho\\'s writing improved and he\\'s participating actively in \\'peer\\' reviews."
        "</p></div><br style=\"line-height:.5\"/>')"
    )
    html = _make_sample_html(
        "1001",
        "TEST, Student",
        "6",
        script_payload,
        [("English", "Ms. Yu", "A")],
    )
    parsed = parse_gradelink_html(html)
    assert parsed["metadata"]["total_students"] == 1
    comment = parsed["students"][0]["comments"][0]["comment"]
    assert "Dongho's writing improved" in comment
    assert "he's participating actively" in comment
    assert "'peer' reviews." in comment


def test_qa2_korean_english_mixed_and_parentheses() -> None:
    """QA 2: Korean/English mixed comments and course/teacher parentheses split cleanly."""
    raw, expected_count = _load_primary_report_html()
    parsed = parse_gradelink_html(raw)
    assert parsed["metadata"]["total_students"] == expected_count
    first = parsed["students"][0]
    assert first["student_id"] == "1393"
    assert first["student_name"] == "KANG, Dongho"
    assert first["grade_level"] == "6"

    courses = {c["course"]: c for c in first["comments"]}
    assert "M6-7 English Lab" in courses
    assert courses["M6-7 English Lab"]["teacher"] == "Ms. Lee"
    assert "Coding" in courses
    assert "'점프게임'" in courses["Coding"]["comment"]
    assert "Physical Education" in courses
    assert "스포츠 맨십" in courses["Physical Education"]["comment"]


def test_qa3_multi_grade_merge_and_deduplication() -> None:
    """QA 3: Multiple grade files merge cleanly and duplicate uploads do not create duplicate rows."""
    raw, base_count = _load_primary_report_html()
    g6 = parse_gradelink_html(raw)
    g7_html = _make_sample_html(
        "2001",
        "LEE, Minji",
        "7",
        "document.write('<div style=\"font-weight:bold\">Math 7 (Mr. Kim)</div><div><p style=\\'margin: 0px; padding: 0px;\\'>Great work.</p></div>')",
        [("Math 7", "Mr. Kim", "A+")],
    )
    g8_html = _make_sample_html(
        "3001",
        "PARK, Joon",
        "8",
        "document.write('<div style=\"font-weight:bold\">Science 8 (Dr. Choi)</div><div><p style=\\'margin: 0px; padding: 0px;\\'>Strong lab skills.</p></div>')",
        [("Science 8", "Dr. Choi", "A")],
    )
    g7 = parse_gradelink_html(g7_html)
    g8 = parse_gradelink_html(g8_html)

    # Include g6 twice to test duplicate-file deduplication
    merged = merge_parsed_reports([g6, g7, g8, g6])
    assert merged["metadata"]["total_students"] == base_count + 2
    ids = [s["student_id"] for s in merged["students"]]
    assert len(ids) == len(set(ids))


def test_qa4_missing_comment_handling() -> None:
    """QA 4: Missing comment for one course must become empty string without shifting subsequent courses."""
    script_payload = (
        "document.write('<div style=\"font-weight:bold\">Bible (Mr. Yoo)</div><div><p style=\\'margin: 0px; padding: 0px;\\'></p></div>"
        "<div style=\"font-weight:bold\">Coding (Mr. Hwang)</div><div><p style=\\'margin: 0px; padding: 0px;\\'>Solid project.</p></div>')"
    )
    html = _make_sample_html(
        "1002",
        "KIM, Hana",
        "6",
        script_payload,
        [("Bible", "Mr. Yoo", "B"), ("Math", "Ms. Kwak", "A"), ("Coding", "Mr. Hwang", "A+")],
    )
    parsed = parse_gradelink_html(html)
    comments = {c["course"]: c for c in parsed["students"][0]["comments"]}
    assert comments["Bible"]["comment"] == ""
    assert comments["Bible"]["char_count"] == 0
    assert comments["Math"]["comment"] == ""
    assert comments["Coding"]["comment"] == "Solid project."
    assert comments["Coding"]["teacher"] == "Mr. Hwang"


def test_qa5_output_excel_and_json_integrity() -> None:
    """QA 5: Exported .xlsx has 3 valid sheets with wrap_text and .json matches SKILLS.md schema_v1."""
    raw, expected_count = _load_primary_report_html()
    data = parse_gradelink_html(raw)

    # Validate JSON schema_v1
    json_bytes = export_to_json_bytes(data)
    loaded_json = json.loads(json_bytes.decode("utf-8"))
    assert set(loaded_json.keys()) == {"metadata", "students"}
    assert {"school_name", "term", "exported_at", "total_students"}.issubset(loaded_json["metadata"].keys())
    s0 = loaded_json["students"][0]
    for req_key in ("student_id", "student_name", "grade_level", "gpa", "grades", "attendance", "comments"):
        assert req_key in s0
    assert {"course", "teacher", "grade"}.issubset(s0["grades"][0].keys())
    assert {"count", "rate"}.issubset(s0["attendance"]["Present"].keys())
    assert {"course", "teacher", "comment", "char_count"}.issubset(s0["comments"][0].keys())

    # Validate Excel 3 sheets & wrap_text
    xlsx_bytes = export_to_excel_bytes(data)
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.sheetnames == ["Comments_All", "Grades_Summary", "By_Teacher"]

    ws_comments = wb["Comments_All"]
    assert ws_comments.max_row >= 4
    assert ws_comments.cell(row=2, column=8).alignment.wrap_text is True

    ws_grades = wb["Grades_Summary"]
    assert ws_grades.max_row == expected_count + 1

    ws_teacher = wb["By_Teacher"]
    assert ws_teacher.max_row >= 3


def test_qa6_generic_admin_report_parser_and_export() -> None:
    """QA 6: Universal Admin Report parser handles JS-escaped tables and exports valid JSON & Excel."""
    from generic_report_parser import export_generic_excel_bytes, parse_generic_gradelink_report

    sample_admin_html = """
    <!DOCTYPE html>
    <html>
    <head><title>Student Roster</title></head>
    <body>
      <h2>Student Roster - Spring 2026</h2>
      <script>
        document.write('<table border="1"><thead><tr><th>ID</th><th>Student Name</th><th>Grade</th><th>Homeroom</th></tr></thead><tbody><tr><td>1393</td><td>KANG, Dongho</td><td>6</td><td>Mr. Hwang</td></tr><tr><td>1332</td><td>KIM, Dayeon</td><td>6</td><td>Ms. Kim</td></tr></tbody></table>');
      </script>
    </body>
    </html>
    """
    parsed = parse_generic_gradelink_report(sample_admin_html, source_url="https://secure.gradelink.com/StudentRoster.xml")
    assert parsed["metadata"]["report_title"] == "Student Roster - Spring 2026"
    assert parsed["metadata"]["total_tables"] == 1
    assert parsed["metadata"]["total_records"] == 2
    assert parsed["tables"][0]["columns"] == ["ID", "Student Name", "Grade", "Homeroom"]
    assert parsed["tables"][0]["records"][0]["Student Name"] == "KANG, Dongho"

    xlsx_bytes = export_generic_excel_bytes(parsed)
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.sheetnames == ["Table_1"]
    assert wb["Table_1"].max_row == 3

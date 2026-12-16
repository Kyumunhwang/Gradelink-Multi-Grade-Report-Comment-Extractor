"""Gradelink ReportCard-MultiTerm HTML/JS parser and multi-grade batch merger."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from bs4 import BeautifulSoup, Tag

KST = timezone(timedelta(hours=9))

_COURSE_TEACHER_RE = re.compile(r"^(?P<course>.+?)\s*\((?P<teacher>[^()]+)\)\s*$")
_STUDENT_NAME_ID_RE = re.compile(r"^(?P<name>.+?)\s*\((?P<id>[^()]+)\)\s*$")
_TERM_TITLE_RE = re.compile(r"(.+?)\s+Report\s+Card\b", re.IGNORECASE)
_DOC_WRITE_PREFIX_RE = re.compile(r"document\.write\s*\(", re.IGNORECASE)


def _normalize_spaces(text: str) -> str:
    """Collapse internal whitespace/NBSP into single spaces and strip ends."""
    cleaned = text.replace("\xa0", " ").replace("\u200b", "")
    return re.sub(r"\s+", " ", cleaned).strip()


def _unescape_js_literal(raw_literal: str, quote_char: str) -> str:
    """Decode JavaScript string escape sequences into standard text."""
    out: list[str] = []
    i = 0
    n = len(raw_literal)
    while i < n:
        ch = raw_literal[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw_literal[i + 1]
            if nxt == quote_char:
                out.append(quote_char)
                i += 2
                continue
            if nxt in ("'", '"', "\\", "/"):
                out.append(nxt)
                i += 2
                continue
            if nxt == "n":
                out.append("\n")
                i += 2
                continue
            if nxt == "r":
                out.append("\r")
                i += 2
                continue
            if nxt == "t":
                out.append("\t")
                i += 2
                continue
            if nxt == "x" and i + 3 < n:
                hex_part = raw_literal[i + 2 : i + 4]
                if re.fullmatch(r"[0-9a-fA-F]{2}", hex_part):
                    out.append(chr(int(hex_part, 16)))
                    i += 4
                    continue
            if nxt == "u" and i + 5 < n:
                hex_part = raw_literal[i + 2 : i + 6]
                if re.fullmatch(r"[0-9a-fA-F]{4}", hex_part):
                    out.append(chr(int(hex_part, 16)))
                    i += 6
                    continue
        out.append(ch)
        i += 1
    return "".join(out)


def _scan_js_string_literal(text: str, start_idx: int) -> tuple[str, int] | None:
    """Scan a JS string literal starting at start_idx (' or \") and return (unescaped, end_idx_exclusive)."""
    quote = text[start_idx]
    if quote not in ("'", '"'):
        return None
    i = start_idx + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == quote:
            raw_inner = text[start_idx + 1 : i]
            return _unescape_js_literal(raw_inner, quote), i + 1
        i += 1
    return None


def _extract_document_writes(script_body: str) -> str:
    """Extract and unescape HTML fragments passed to document.write(...) inside a script block."""
    fragments: list[str] = []
    pos = 0
    n = len(script_body)
    while pos < n:
        match = _DOC_WRITE_PREFIX_RE.search(script_body, pos)
        if not match:
            break
        idx = match.end()
        while idx < n and script_body[idx].isspace():
            idx += 1
        if idx < n and script_body[idx] in ("'", '"'):
            scanned = _scan_js_string_literal(script_body, idx)
            if scanned is not None:
                unescaped, end_idx = scanned
                fragments.append(unescaped)
                pos = end_idx
                continue
        pos = match.end()
    return "".join(fragments)


def _extract_longest_html_string_literal(script_body: str) -> str:
    """Find the longest JS string literal in a script block that contains HTML markup."""
    best = ""
    i = 0
    n = len(script_body)
    while i < n:
        ch = script_body[i]
        if ch in ("'", '"'):
            scanned = _scan_js_string_literal(script_body, i)
            if scanned is not None:
                unescaped, end_idx = scanned
                if (
                    "<div" in unescaped
                    or "<table" in unescaped
                    or "Student Name:" in unescaped
                ) and len(unescaped) > len(best):
                    best = unescaped
                i = end_idx
                continue
        i += 1
    return best


def unescape_js_html(raw_content: str) -> str:
    """Restore JS-escaped HTML fragments inside <script> blocks into standard HTML.

    Handles both:
    1. Full-report HTML wrapped inside a <script> JS string literal.
    2. Inline document.write('...') / document.write(\"...\") calls inside <script> tags.
    3. Plain HTML without JS-escaped content.
    """
    if not raw_content or not raw_content.strip():
        return ""

    script_pattern = re.compile(r"<script\b[^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL)

    def _replace_script(match: re.Match[str]) -> str:
        body = match.group(1)
        if not body or not body.strip():
            return ""
        doc_writes = _extract_document_writes(body)
        if doc_writes:
            # Preserve only HTML-bearing or structural fragments, ignoring scripts like PageNumber
            if "<" in doc_writes or "Student Name:" in doc_writes:
                return doc_writes
        longest_html = _extract_longest_html_string_literal(body)
        if longest_html:
            return longest_html
        return ""

    restored = script_pattern.sub(_replace_script, raw_content)

    # If the unescaped content itself contains nested <script> blocks, run one more pass
    if "<script" in restored.lower():
        restored = script_pattern.sub(_replace_script, restored)

    return restored


def split_course_and_teacher(raw_label: str) -> tuple[str, str]:
    """Split 'Course Name (Teacher Name)' into (course, teacher)."""
    cleaned = _normalize_spaces(raw_label)
    if not cleaned:
        return "", ""
    match = _COURSE_TEACHER_RE.match(cleaned)
    if match:
        return match.group("course").strip(), match.group("teacher").strip()
    return cleaned, ""


def _split_student_blocks(soup: BeautifulSoup) -> list[Tag]:
    """Split a parsed Gradelink document into per-student container tags."""
    # Each student starts with a MainTable containing 'Student Name:'
    student_tables: list[Tag] = []
    for table in soup.find_all("table", class_="MainTable"):
        if table.find(string=re.compile(r"Student Name:", re.IGNORECASE)):
            student_tables.append(table)

    if not student_tables:
        # Fallback: locate any table/div containing Student Name:
        for marker in soup.find_all(string=re.compile(r"Student Name:", re.IGNORECASE)):
            parent_table = marker.find_parent("table")
            if parent_table and parent_table not in student_tables:
                student_tables.append(parent_table)

    return student_tables


def _gather_student_scope(start_table: Tag, next_start: Tag | None) -> list[Tag]:
    """Collect the MainTable for a student and any following sibling MainTables (e.g. comments page) until next student."""
    scope: list[Tag] = [start_table]
    curr = start_table.next_sibling
    while curr is not None:
        if curr is next_start:
            break
        if isinstance(curr, Tag):
            if curr is next_start or (next_start is not None and next_start in curr.descendants):
                break
            if curr.name == "table" and "MainTable" in (curr.get("class") or []):
                if curr.find(string=re.compile(r"Student Name:", re.IGNORECASE)):
                    break
                scope.append(curr)
            else:
                for nested in curr.find_all("table", class_="MainTable"):
                    if nested.find(string=re.compile(r"Student Name:", re.IGNORECASE)):
                        return scope
                    if nested not in scope:
                        scope.append(nested)
        curr = curr.next_sibling
    return scope


def _parse_student_header(tables: list[Tag]) -> dict[str, str]:
    """Extract student_name, student_id, grade_level, and term from student scope."""
    student_name = ""
    student_id = ""
    grade_level = ""
    term = ""

    for tbl in tables:
        text_full = tbl.get_text(" ", strip=True)
        if not term:
            term_match = _TERM_TITLE_RE.search(text_full)
            if term_match:
                candidate = _normalize_spaces(term_match.group(1))
                # Exclude page-number suffix if present
                candidate = re.sub(r"\s*-\s*Page\s*\d+.*$", "", candidate, flags=re.IGNORECASE).strip()
                if candidate:
                    term = candidate

        sn_label = tbl.find(string=re.compile(r"Student Name:", re.IGNORECASE))
        if sn_label and not student_name:
            td = sn_label.find_parent("td")
            if td:
                bold = td.find("b")
                raw_name = _normalize_spaces(bold.get_text(" ", strip=True) if bold else td.get_text(" ", strip=True))
                raw_name = re.sub(r"^Student Name:\s*", "", raw_name, flags=re.IGNORECASE).strip()
                id_match = _STUDENT_NAME_ID_RE.match(raw_name)
                if id_match:
                    student_name = id_match.group("name").strip()
                    student_id = id_match.group("id").strip()
                else:
                    student_name = raw_name

        gl_label = tbl.find(string=re.compile(r"Grade Level:", re.IGNORECASE))
        if gl_label and not grade_level:
            td = gl_label.find_parent("td")
            if td:
                raw_gl = _normalize_spaces(td.get_text(" ", strip=True))
                gl_match = re.search(r"Grade Level:\s*(.+)$", raw_gl, re.IGNORECASE)
                if gl_match:
                    grade_level = gl_match.group(1).strip()

    return {
        "student_name": student_name,
        "student_id": student_id,
        "grade_level": grade_level,
        "term": term,
    }


def _parse_grades_and_gpa(tables: list[Tag]) -> tuple[list[dict[str, str]], float | None]:
    """Extract course grades and GPA from StandardClassesTable."""
    grades: list[dict[str, str]] = []
    gpa: float | None = None

    for tbl in tables:
        classes_table = tbl.find("table", class_="StandardClassesTable")
        if not classes_table:
            continue

        for tr in classes_table.find_all("tr", recursive=False):
            # Check for GPA row
            gpa_span = tr.find("span", string=re.compile(r"^\s*GPA\s*$", re.IGNORECASE))
            if gpa_span:
                tds = tr.find_all("td", recursive=False)
                if len(tds) >= 2:
                    gpa_text = _normalize_spaces(tds[1].get_text(" ", strip=True))
                    try:
                        gpa = float(gpa_text)
                    except ValueError:
                        pass
                continue

            # Course row has ClassTitleTD + GradeTD
            title_td = tr.find("td", class_="ClassTitleTD")
            grade_td = tr.find("td", class_="GradeTD")
            if title_td and grade_td:
                subject_span = title_td.find("span", class_="SubjectName") or title_td
                raw_subject = _normalize_spaces(subject_span.get_text(" ", strip=True))
                course, teacher = split_course_and_teacher(raw_subject)
                grade_val = _normalize_spaces(grade_td.get_text(" ", strip=True))
                if course:
                    grades.append(
                        {
                            "course": course,
                            "teacher": teacher,
                            "grade": grade_val,
                        }
                    )

        # Fallback if trs are inside tbody
        if not grades:
            for title_td in classes_table.find_all("td", class_="ClassTitleTD"):
                parent_tr = title_td.find_parent("tr")
                if not parent_tr:
                    continue
                grade_td = parent_tr.find("td", class_="GradeTD")
                subject_span = title_td.find("span", class_="SubjectName") or title_td
                course, teacher = split_course_and_teacher(_normalize_spaces(subject_span.get_text(" ", strip=True)))
                grade_val = _normalize_spaces(grade_td.get_text(" ", strip=True)) if grade_td else ""
                if course:
                    grades.append({"course": course, "teacher": teacher, "grade": grade_val})

            if gpa is None:
                gpa_label = classes_table.find(string=re.compile(r"^\s*GPA\s*$", re.IGNORECASE))
                if gpa_label:
                    gpa_tr = gpa_label.find_parent("tr")
                    if gpa_tr:
                        tds = gpa_tr.find_all("td", recursive=False)
                        if len(tds) >= 2:
                            try:
                                gpa = float(_normalize_spaces(tds[1].get_text(" ", strip=True)))
                            except ValueError:
                                pass

    return grades, gpa


def _parse_attendance(tables: list[Tag]) -> dict[str, dict[str, Any]]:
    """Extract School Attendance counts and rates."""
    attendance: dict[str, dict[str, Any]] = {}

    for tbl in tables:
        att_header = tbl.find("b", string=re.compile(r"School Attendance", re.IGNORECASE))
        if not att_header:
            continue
        att_table = att_header.find_parent("table")
        if not att_table:
            continue

        for tr in att_table.find_all("tr", recursive=False):
            label_td = tr.find("td", class_="AttenTitleWidth")
            if not label_td:
                continue
            label = _normalize_spaces(label_td.get_text(" ", strip=True))
            count_td = tr.find("td", class_="SchAttTD")
            rate_td = tr.find("td", class_="SchAttPercTD")

            count_val = 0
            if count_td:
                count_str = _normalize_spaces(count_td.get_text(" ", strip=True))
                try:
                    count_val = int(float(count_str))
                except ValueError:
                    count_val = 0

            rate_str = _normalize_spaces(rate_td.get_text(" ", strip=True)) if rate_td else "0%"
            if label:
                attendance[label] = {
                    "count": count_val,
                    "rate": rate_str,
                }

    return attendance


def _extract_comment_paragraphs(container: Tag) -> str:
    """Extract paragraph text from comment container, preserving paragraph breaks as newlines."""
    paragraphs = container.find_all("p")
    if paragraphs:
        lines: list[str] = []
        for p in paragraphs:
            text = _normalize_spaces(p.get_text(" ", strip=True))
            if text:
                lines.append(text)
        return "\n".join(lines)
    return _normalize_spaces(container.get_text(" ", strip=True))


def _parse_comments(tables: list[Tag]) -> list[dict[str, Any]]:
    """Extract per-course teacher comments from TermCommentsTD sections."""
    comments: list[dict[str, Any]] = []

    for tbl in tables:
        for comment_td in tbl.find_all("td", class_="TermCommentsTD"):
            # Find bold course headers: <div style="font-weight:bold">Course (Teacher)</div>
            header_divs = [
                div
                for div in comment_td.find_all("div")
                if div.get("style") and "font-weight" in div.get("style", "").lower() and "bold" in div.get("style", "").lower()
            ]
            for header_div in header_divs:
                raw_header = _normalize_spaces(header_div.get_text(" ", strip=True))
                course, teacher = split_course_and_teacher(raw_header)
                if not course:
                    continue

                # Comment body is the next sibling <div>
                comment_text = ""
                sibling = header_div.find_next_sibling()
                while sibling is not None:
                    if isinstance(sibling, Tag):
                        if sibling.name == "div":
                            # Stop if we somehow hit another bold header div
                            sib_style = (sibling.get("style") or "").lower()
                            if "font-weight" in sib_style and "bold" in sib_style:
                                break
                            comment_text = _extract_comment_paragraphs(sibling)
                            break
                        if sibling.name == "br":
                            sibling = sibling.find_next_sibling()
                            continue
                    sibling = sibling.find_next_sibling()

                comments.append(
                    {
                        "course": course,
                        "teacher": teacher,
                        "comment": comment_text,
                        "char_count": len(comment_text),
                    }
                )

    return comments


def parse_gradelink_html(
    raw_content: str,
    school_name: str = "Lighthouse International School",
) -> dict[str, Any]:
    """Parse a single Gradelink ReportCard-MultiTerm HTML/XML string into schema_v1 dict."""
    restored_html = unescape_js_html(raw_content)
    soup = BeautifulSoup(restored_html, "lxml")

    student_starts = _split_student_blocks(soup)
    students: list[dict[str, Any]] = []
    detected_terms: list[str] = []

    for idx, start_table in enumerate(student_starts):
        next_start = student_starts[idx + 1] if idx + 1 < len(student_starts) else None
        scope = _gather_student_scope(start_table, next_start)

        header = _parse_student_header(scope)
        if not header["student_name"] and not header["student_id"]:
            continue

        if header["term"] and header["term"] not in detected_terms:
            detected_terms.append(header["term"])

        grades, gpa = _parse_grades_and_gpa(scope)
        attendance = _parse_attendance(scope)
        comments = _parse_comments(scope)

        # Ensure every grade course has a comment entry (empty string if missing)
        comment_by_course = {c["course"]: c for c in comments}
        merged_comments: list[dict[str, Any]] = []
        seen_courses: set[str] = set()

        for g in grades:
            c_name = g["course"]
            seen_courses.add(c_name)
            if c_name in comment_by_course:
                entry = comment_by_course[c_name]
                if not entry["teacher"] and g["teacher"]:
                    entry["teacher"] = g["teacher"]
                merged_comments.append(entry)
            else:
                merged_comments.append(
                    {
                        "course": c_name,
                        "teacher": g["teacher"],
                        "comment": "",
                        "char_count": 0,
                    }
                )

        # Append any comments whose course wasn't in the grades table
        for c in comments:
            if c["course"] not in seen_courses:
                merged_comments.append(c)

        students.append(
            {
                "student_id": header["student_id"],
                "student_name": header["student_name"],
                "grade_level": header["grade_level"],
                "term": header["term"],
                "gpa": gpa,
                "grades": grades,
                "attendance": attendance,
                "comments": merged_comments,
            }
        )

    term_summary = ", ".join(detected_terms) if detected_terms else ""
    return {
        "metadata": {
            "school_name": school_name,
            "term": term_summary,
            "exported_at": datetime.now(KST).isoformat(timespec="seconds"),
            "total_students": len(students),
        },
        "students": students,
    }


def merge_parsed_reports(
    reports: list[dict[str, Any]],
    school_name: str = "Lighthouse International School",
) -> dict[str, Any]:
    """Merge multiple parsed report payloads, deduplicating students cleanly."""
    merged_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    terms: list[str] = []

    for report in reports:
        rep_term = report.get("metadata", {}).get("term", "")
        if rep_term:
            for t in [x.strip() for x in rep_term.split(",") if x.strip()]:
                if t not in terms:
                    terms.append(t)

        for student in report.get("students", []):
            sid = (student.get("student_id") or "").strip()
            sname = (student.get("student_name") or "").strip()
            glevel = (student.get("grade_level") or "").strip()
            key = (sid, sname) if sid else (sname, glevel)

            if key in merged_by_key:
                # Overwrite with latest upload so duplicate files never produce duplicate rows
                merged_by_key[key] = student
            else:
                merged_by_key[key] = student

            sterm = (student.get("term") or "").strip()
            if sterm and sterm not in terms:
                terms.append(sterm)

    students_list = sorted(
        merged_by_key.values(),
        key=lambda s: (
            int(s["grade_level"]) if str(s.get("grade_level", "")).isdigit() else 999,
            s.get("student_name", ""),
        ),
    )

    return {
        "metadata": {
            "school_name": school_name,
            "term": ", ".join(terms),
            "exported_at": datetime.now(KST).isoformat(timespec="seconds"),
            "total_students": len(students_list),
        },
        "students": students_list,
    }

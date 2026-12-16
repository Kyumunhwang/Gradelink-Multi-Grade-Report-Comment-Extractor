# SKILLS: Gradelink 파서 및 출력 스키마 명세

## Skill 1: JS-Escaped HTML Unescaper & Multi-Student Splitter
- **입력:** 원시 HTML 문자열 (`raw_content: str`)
- **처리 절차:**
  1. `<script>` 태그 내 가장 긴 HTML 문자열 리터럴(또는 `Student Name:`을 포함한 문자열)을 추출한다.
  2. 이스케이프된 따옴표(`\'` -> `'`, `\"` -> `"`)를 디코딩하여 유효한 HTML DOM 트리를 구성한다.
  3. `Student Name:` 텍스트 노드를 기준으로 전체 문서를 개별 학생 단위 서브트리(Subtree)로 분할한다.
  4. 각 학생 블록에서 성적 테이블(`Course Title`), 출결 테이블(`School Attendance`), 코멘트 섹션(`Comments`)을 독립적으로 파싱한다.

## Skill 2: 표준 JSON 출력 스키마 (`schema_v1`)
웹 열람 시스템 연동 시 아래 JSON 구조를 정확히 따른다.
```json
{
  "metadata": {
    "school_name": "Lighthouse International School",
    "term": "Semester 2 2025-2026",
    "exported_at": "2026-12-16T23:15:00+09:00",
    "total_students": 45
  },
  "students": [
    {
      "student_id": "1393",
      "student_name": "KANG, Dongho",
      "grade_level": "6",
      "gpa": 3.21,
      "grades": [
        {
          "course": "Coding",
          "teacher": "Mr. Hwang",
          "grade": "A+"
        }
      ],
      "attendance": {
        "Present": { "count": 92, "rate": "98.92%" },
        "Absent": { "count": 2, "rate": "2.13%" }
      },
      "comments": [
        {
          "course": "Coding",
          "teacher": "Mr. Hwang",
          "comment": "이번 학기에 Scratch Project를 통해...",
          "char_count": 248
        }
      ]
    }
  ]
}
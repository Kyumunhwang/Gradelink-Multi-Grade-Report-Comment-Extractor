# PRD: Gradelink Multi-Grade Report & Comment Extractor

## 1. 프로젝트 개요
- **목적:** Gradelink(`secure.gradelink.com`)에서 공식적으로 제공하지 않는 학년별·과목별 교사 코멘트 통합 엑셀 문서 및 자체 웹 열람 시스템용 JSON 데이터를 생성한다.
- **대상 사용자:** 학교 교무·행정 담당자 및 커리큘럼 디렉터
- **실행 환경:** 로컬 PC (Python FastAPI + 단일 HTML/JS 프론트엔드 또는 Streamlit 기반 로컬 웹 앱)

## 2. 핵심 문제 해결
- HTTP Toolkit 무료 버전에서 Response Body 직접 다운로드가 비활성화된 환경을 고려하여, **복사한 HTML 텍스트 붙여넣기**, **다중 `.html` 파일 일괄 업로드**, **cURL/쿠키 기반 학년별 자동 요청**의 3가지 입력 방식을 모두 지원한다.
- 여러 학년(예: Grade 6 ~ Grade 12)의 리포트 데이터를 한 번에 병합하여 중복 없이 단일 Excel 및 JSON으로 출력한다.

## 3. 주요 기능 요구사항
1. **다중 입력 및 일괄 처리 (Batch Input)**
   - 여러 학년의 `report_gradeX.html` 파일을 한 번에 드래그 앤 드롭으로 업로드.
   - HTTP Toolkit에서 `Ctrl+A` → `Ctrl+C`로 복사한 원본 텍스트를 직접 붙여넣어 즉시 파싱.
   - (선택 기능) HTTP Toolkit에서 내보낸 `cURL` 명령어나 `Cookie` 값을 입력하면 `Terms` 및 학년 파라미터를 순회하며 자동 수집.
2. **정밀 데이터 추출 엔진**
   - **학생 기본 정보:** 학생 이름(`Student Name`), 학번(`ID`), 학년(`Grade Level`), 학기(`Term`).
   - **과목별 성적 및 GPA:** 과목명(`Course Title`), 담당 교사(`Teacher`), 학기 성적(`Grade`), 평점(`GPA`).
   - **출결 요약:** `Present`, `Absent`, `Unexcused Tardy`, `Excused Tardy`, `Excused Absent`, `Early Departure`, `Half Day Absent`의 일수 및 비율.
   - **과목별 교사 코멘트:** 과목명, 담당 교사, 코멘트 원문(한글/영문 혼용 및 문단 보존).
3. **데이터 미리보기 및 내보내기**
   - 웹 화면에서 학년별·과목별·교사별 필터링 및 코멘트 누락/오탈자 사전 검수 테이블 제공.
   - **Excel (`.xlsx`) 다운로드:**
     - `Sheet 1 (Comments_All)`: 학생별-과목별 평탄화(Flat) 코멘트 전체 목록 (필터링/검수용)
     - `Sheet 2 (Grades_Summary)`: 학생별 과목 성적 매트릭스 및 GPA, 출결 요약
     - `Sheet 3 (By_Teacher)`: 담당 교사별 코멘트 작성 현황 및 글자 수 통계
   - **JSON (`.json`) 다운로드:** 자체 웹 리포트 뷰어에서 즉시 렌더링할 수 있는 계층형(Hierarchical) 스키마 출력.
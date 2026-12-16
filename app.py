"""FastAPI local web server for Gradelink Multi-Grade Report & Comment Extractor."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from browser_collector import GradelinkBrowserCollector
from exporter import (
    build_comments_rows,
    build_teacher_stats_rows,
    export_per_grade_json_zip_bytes,
    export_to_excel_bytes,
    export_to_json_bytes,
)
from fetcher import fetch_gradelink_reports, parse_curl_command
from generic_report_parser import (
    export_generic_excel_bytes,
    merge_generic_reports,
    parse_generic_gradelink_report,
)
from parser import merge_parsed_reports, parse_gradelink_html

PORT = 3501
STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="Gradelink Multi-Grade Report & Comment Extractor")
collector = GradelinkBrowserCollector()


class ParseTextRequest(BaseModel):
    """Request payload for raw HTML/XML paste parsing."""

    raw_html: str = Field(..., min_length=1)
    school_name: str = Field(default="Lighthouse International School")


class FetchRequest(BaseModel):
    """Request payload for in-memory cURL/Cookie batch fetching."""

    curl_command: str = Field(default="")
    url: str = Field(default="")
    cookie: str = Field(default="")
    grades: list[str] = Field(default_factory=list)
    school_name: str = Field(default="Lighthouse International School")


class BrowserCollectRequest(BaseModel):
    """Request payload for 1-click Playwright multi-grade collection."""

    grades: list[str] = Field(default_factory=lambda: ["6", "7", "8", "9", "10", "11", "12"])
    school_name: str = Field(default="Lighthouse International School")


class BrowserSchoolRequest(BaseModel):
    """Request payload carrying school_name for captured browser pages."""

    school_name: str = Field(default="Lighthouse International School")


def _build_response_payload(merged: dict[str, Any], sources: list[str]) -> dict[str, Any]:
    """Build unified API response containing schema_v1 data and flat UI tables."""
    return {
        "data": merged,
        "comment_rows": build_comments_rows(merged),
        "teacher_rows": build_teacher_stats_rows(merged),
        "sources": sources,
    }


@app.get("/")
async def serve_index() -> FileResponse:
    """Serve the single-page HTML/JS frontend."""
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found.")
    return FileResponse(index_path)


@app.post("/api/browser/launch")
async def browser_launch() -> dict[str, Any]:
    """Launch visible Chromium window for Gradelink login."""
    try:
        return await collector.launch()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to launch browser: {exc}") from exc


@app.get("/api/browser/status")
async def browser_status() -> dict[str, Any]:
    """Return current Playwright browser status and captured report count."""
    return collector.get_status()


@app.post("/api/browser/collect-all")
async def browser_collect_all(payload: BrowserCollectRequest) -> dict[str, Any]:
    """Replay captured ReportCard-MultiTerm request across selected grades using live browser session."""
    try:
        collected = await collector.collect_grades(payload.grades)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not collected:
        raise HTTPException(status_code=400, detail="No grade reports were returned.")

    reports: list[dict[str, Any]] = []
    sources: list[str] = []
    for label, body in collected:
        rep = parse_gradelink_html(body, school_name=payload.school_name)
        reports.append(rep)
        sources.append(f"{label}: {rep['metadata']['total_students']} student(s)")

    merged = merge_parsed_reports(reports, school_name=payload.school_name)
    return _build_response_payload(merged, sources)


@app.post("/api/browser/parse-captured")
async def browser_parse_captured(payload: BrowserSchoolRequest) -> dict[str, Any]:
    """Parse all ReportCard-MultiTerm responses passively captured during browsing."""
    captured = collector.get_captured_only()
    if not captured:
        raise HTTPException(
            status_code=400,
            detail="No ReportCard-MultiTerm responses captured yet. Open a Report Card in the browser first.",
        )

    reports: list[dict[str, Any]] = []
    sources: list[str] = []
    for label, body in captured:
        rep = parse_gradelink_html(body, school_name=payload.school_name)
        reports.append(rep)
        sources.append(f"{label}: {rep['metadata']['total_students']} student(s)")

    merged = merge_parsed_reports(reports, school_name=payload.school_name)
    return _build_response_payload(merged, sources)


@app.post("/api/browser/close")
async def browser_close() -> dict[str, Any]:
    """Close the Playwright browser session."""
    await collector.close()
    return collector.get_status()


@app.post("/api/browser/clear-captured")
async def browser_clear_captured() -> dict[str, Any]:
    """Clear captured responses in memory while keeping the browser open."""
    collector.clear_captured()
    return collector.get_status()


@app.post("/api/browser/parse-generic")
async def browser_parse_generic(payload: BrowserSchoolRequest) -> dict[str, Any]:
    """Parse all captured non-MultiTerm Admin Reports into standard table JSON."""
    captured = collector.get_generic_captured()
    if not captured:
        raise HTTPException(
            status_code=400,
            detail="No Admin Report tables captured yet. Open any report in the browser first.",
        )

    reports = [
        parse_generic_gradelink_report(
            item["body"],
            source_url=item["url"],
            school_name=payload.school_name,
        )
        for item in captured
    ]
    merged = merge_generic_reports(reports, school_name=payload.school_name)
    return {
        "generic_data": merged,
        "sources": [item["label"] for item in captured],
    }


@app.post("/api/parse-generic-files")
async def parse_generic_files(
    files: list[UploadFile] = File(...),
    school_name: str = Form("Lighthouse International School"),
) -> dict[str, Any]:
    """Parse uploaded Admin Report HTML/XML files into standard table JSON."""
    if not files:
        raise HTTPException(status_code=400, detail="No files were uploaded.")

    reports: list[dict[str, Any]] = []
    sources: list[str] = []
    for uf in files:
        raw_text = (await uf.read()).decode("utf-8", errors="replace")
        rep = parse_generic_gradelink_report(
            raw_text,
            source_url=uf.filename or "",
            school_name=school_name,
        )
        reports.append(rep)
        sources.append(f"{uf.filename}: {rep['metadata']['total_records']} record(s)")

    merged = merge_generic_reports(reports, school_name=school_name)
    return {
        "generic_data": merged,
        "sources": sources,
    }


@app.post("/api/export/generic-excel")
async def download_generic_excel(generic_data: dict[str, Any]) -> Response:
    """Export universal Admin Report tables as an Excel workbook (.xlsx)."""
    xlsx_bytes = export_generic_excel_bytes(generic_data)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="gradelink_admin_report_{ts}.xlsx"'},
    )


@app.post("/api/export/generic-json")
async def download_generic_json(generic_data: dict[str, Any]) -> Response:
    """Export universal Admin Report tables as UTF-8 JSON (.json)."""
    json_bytes = export_to_json_bytes(generic_data)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Response(
        content=json_bytes,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="gradelink_admin_report_{ts}.json"'},
    )


@app.post("/api/parse-files")
async def parse_uploaded_files(
    files: list[UploadFile] = File(...),
    school_name: str = Form("Lighthouse International School"),
) -> dict[str, Any]:
    """Parse and merge uploaded Gradelink HTML/XML or schema_v1 JSON files."""
    if not files:
        raise HTTPException(status_code=400, detail="No files were uploaded.")

    reports: list[dict[str, Any]] = []
    sources: list[str] = []
    for uf in files:
        raw_bytes = await uf.read()
        raw_text = raw_bytes.decode("utf-8", errors="replace")
        fname = (uf.filename or "").lower()
        if fname.endswith(".json"):
            try:
                rep = json.loads(raw_text)
                if not isinstance(rep, dict) or "students" not in rep:
                    raise ValueError("Invalid schema_v1 JSON structure.")
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"{uf.filename}: {exc}") from exc
        else:
            rep = parse_gradelink_html(raw_text, school_name=school_name)

        reports.append(rep)
        count = len(rep.get("students", []))
        sources.append(f"{uf.filename}: {count} student(s)")

    merged = merge_parsed_reports(reports, school_name=school_name)
    return _build_response_payload(merged, sources)


@app.post("/api/parse-text")
async def parse_pasted_text(payload: ParseTextRequest) -> dict[str, Any]:
    """Parse pasted raw ReportCard-MultiTerm HTML/XML text."""
    rep = parse_gradelink_html(payload.raw_html, school_name=payload.school_name)
    merged = merge_parsed_reports([rep], school_name=payload.school_name)
    return _build_response_payload(
        merged,
        [f"Pasted Text: {merged['metadata']['total_students']} student(s)"],
    )


@app.post("/api/fetch")
async def fetch_and_parse(payload: FetchRequest) -> dict[str, Any]:
    """Fetch Gradelink reports in memory using cURL or Cookie parameters."""
    target_url = payload.url.strip()
    headers: dict[str, str] = {}
    cookie_val = payload.cookie.strip()

    try:
        if payload.curl_command.strip():
            parsed_url, parsed_headers = parse_curl_command(payload.curl_command)
            target_url = parsed_url
            headers = parsed_headers
            if not cookie_val and "Cookie" in parsed_headers:
                cookie_val = parsed_headers["Cookie"]

        if not target_url:
            raise HTTPException(
                status_code=400,
                detail="Please provide either a cURL command or a target URL.",
            )

        fetched = fetch_gradelink_reports(
            base_url=target_url,
            cookie_header=cookie_val,
            grade_levels=[g.strip() for g in payload.grades if g.strip()],
            extra_headers=headers,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Fetch failed: {exc}") from exc

    reports: list[dict[str, Any]] = []
    sources: list[str] = []
    for label, body in fetched:
        rep = parse_gradelink_html(body, school_name=payload.school_name)
        reports.append(rep)
        sources.append(f"{label}: {rep['metadata']['total_students']} student(s)")

    merged = merge_parsed_reports(reports, school_name=payload.school_name)
    return _build_response_payload(merged, sources)


@app.post("/api/export/excel")
async def download_excel(data: dict[str, Any]) -> Response:
    """Export parsed schema_v1 data as a 3-sheet Excel workbook (.xlsx)."""
    xlsx_bytes = export_to_excel_bytes(data)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="gradelink_reports_{ts}.xlsx"'},
    )


@app.post("/api/export/json")
async def download_json(data: dict[str, Any]) -> Response:
    """Export parsed schema_v1 data as UTF-8 JSON (.json)."""
    json_bytes = export_to_json_bytes(data)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Response(
        content=json_bytes,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="gradelink_reports_{ts}.json"'},
    )


@app.post("/api/export/json-zip")
async def download_json_zip(data: dict[str, Any]) -> Response:
    """Export per-grade JSON files plus all_grades.json packaged in a single ZIP."""
    zip_bytes = export_per_grade_json_zip_bytes(data)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="gradelink_json_bundle_{ts}.zip"'},
    )


@app.on_event("shutdown")
async def shutdown_browser() -> None:
    """Ensure Playwright browser closes cleanly on server shutdown."""
    await collector.close()


if __name__ == "__main__":
    uvicorn.run("app:app", host="127.0.0.1", port=PORT, reload=False)

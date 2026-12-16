"""In-memory Gradelink cURL/Cookie fetcher (never persists credentials to disk or logs)."""

from __future__ import annotations

import re
import shlex
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import httpx


def parse_curl_command(curl_text: str) -> tuple[str, dict[str, str]]:
    """Extract target URL and HTTP headers (including Cookie) from a copied cURL command."""
    cleaned = curl_text.replace("\\\r\n", " ").replace("\\\n", " ").replace("^\n", " ").strip()
    if not cleaned:
        raise ValueError("cURL command is empty.")

    tokens = shlex.split(cleaned)
    url = ""
    headers: dict[str, str] = {}

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("-H", "--header") and i + 1 < len(tokens):
            raw_h = tokens[i + 1]
            if ":" in raw_h:
                k, v = raw_h.split(":", 1)
                headers[k.strip()] = v.strip()
            i += 2
            continue
        if tok in ("-b", "--cookie") and i + 1 < len(tokens):
            headers["Cookie"] = tokens[i + 1]
            i += 2
            continue
        if tok.startswith("http://") or tok.startswith("https://"):
            url = tok
        i += 1

    if not url:
        raise ValueError("Could not find a valid http(s) URL in the cURL command.")
    return url, headers


def fetch_gradelink_reports(
    base_url: str,
    cookie_header: str,
    grade_levels: list[str],
    extra_headers: dict[str, str] | None = None,
    timeout_sec: float = 30.0,
) -> list[tuple[str, str]]:
    """Fetch ReportCard-MultiTerm responses across grade levels using in-memory session cookies."""
    headers = dict(extra_headers or {})
    if cookie_header.strip():
        headers["Cookie"] = cookie_header.strip()

    parsed = urlparse(base_url)
    base_qs = parse_qs(parsed.query, keep_blank_values=True)

    results: list[tuple[str, str]] = []
    targets = grade_levels if grade_levels else [""]

    with httpx.Client(headers=headers, timeout=timeout_sec, follow_redirects=True) as client:
        for grade in targets:
            qs = {k: list(v) for k, v in base_qs.items()}
            if grade:
                # Update common Gradelink grade query parameter if present, or set GradeLevel
                grade_key = next(
                    (k for k in qs.keys() if re.search(r"grade", k, re.IGNORECASE)),
                    "GradeLevel",
                )
                qs[grade_key] = [grade]

            new_query = urlencode(qs, doseq=True)
            target_url = urlunparse(parsed._replace(query=new_query))
            resp = client.get(target_url)
            resp.raise_for_status()
            label = f"Grade {grade}" if grade else "Fetched Report"
            results.append((label, resp.text))

    return results

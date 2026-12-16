"""Playwright-based in-memory Gradelink browser session and 1-click multi-grade collector."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from playwright.async_api import Browser, BrowserContext, Page, Playwright, Request, Response, async_playwright


@dataclass
class CapturedRequestTemplate:
    """Stores the latest observed ReportCard-MultiTerm HTTP request for authenticated replay."""

    url: str
    method: str
    headers: dict[str, str]
    post_data: str | None = None


@dataclass
class BrowserSessionState:
    """Holds live Playwright browser resources and in-memory captured Gradelink responses."""

    playwright: Playwright | None = None
    browser: Browser | None = None
    context: BrowserContext | None = None
    page: Page | None = None
    captured_responses: list[dict[str, str]] = field(default_factory=list)
    captured_generic_responses: list[dict[str, str]] = field(default_factory=list)
    request_template: CapturedRequestTemplate | None = None


class GradelinkBrowserCollector:
    """Manages an interactive Chromium window and captures/replays ReportCard-MultiTerm responses."""

    def __init__(self) -> None:
        self._state = BrowserSessionState()

    @property
    def is_running(self) -> bool:
        """Return True if the Playwright browser and page are currently open."""
        return (
            self._state.browser is not None
            and self._state.browser.is_connected()
            and self._state.page is not None
            and not self._state.page.is_closed()
        )

    def get_status(self) -> dict[str, Any]:
        """Return current browser session status without exposing sensitive cookies."""
        current_url = ""
        if self.is_running and self._state.page is not None:
            current_url = self._state.page.url
        return {
            "running": self.is_running,
            "current_url": current_url,
            "captured_count": len(self._state.captured_responses),
            "captured_labels": [item["label"] for item in self._state.captured_responses],
            "generic_captured_count": len(self._state.captured_generic_responses),
            "generic_captured_labels": [item["label"] for item in self._state.captured_generic_responses],
            "has_request_template": self._state.request_template is not None,
            "template_url": self._state.request_template.url if self._state.request_template else "",
        }

    async def launch(self, start_url: str = "https://secure.gradelink.com") -> dict[str, Any]:
        """Launch a visible Chromium browser for manual login and attach network listeners."""
        if self.is_running:
            return self.get_status()

        await self.close()
        pw = await async_playwright().start()
        browser = await pw.chromium.launch(headless=False)
        context = await browser.new_context(viewport={"width": 1280, "height": 900})
        page = await context.new_page()

        self._state.playwright = pw
        self._state.browser = browser
        self._state.context = context
        self._state.page = page
        self._state.captured_responses = []
        self._state.captured_generic_responses = []
        self._state.request_template = None

        context.on("page", self._attach_page_listeners)
        self._attach_page_listeners(page)

        await page.goto(start_url, wait_until="domcontentloaded")
        return self.get_status()

    def _attach_page_listeners(self, page: Page) -> None:
        """Attach response listener to capture ReportCard-MultiTerm payloads in memory."""
        page.on("response", self._on_response)

    async def _on_response(self, response: Response) -> None:
        """Capture Multi-Term and any other Gradelink Admin Report responses in memory."""
        url = response.url
        url_lower = url.lower()
        if response.status >= 400:
            return

        # Skip static assets
        if any(url_lower.split("?")[0].endswith(ext) for ext in (".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".woff", ".woff2")):
            return

        content_type = (response.headers.get("content-type") or "").lower()
        if content_type and not any(t in content_type for t in ("html", "xml", "text/plain")):
            return

        try:
            body = await response.text()
        except Exception:
            return

        if "reportcard-multiterm" in url_lower and ("Student Name:" in body or "StandardClassesTable" in body):
            req: Request = response.request
            safe_headers = {
                k: v
                for k, v in req.headers.items()
                if k.lower() not in ("cookie", "host", "content-length")
            }
            self._state.request_template = CapturedRequestTemplate(
                url=req.url,
                method=req.method,
                headers=safe_headers,
                post_data=req.post_data,
            )

            label = f"Captured #{len(self._state.captured_responses) + 1} ({len(body) // 1024} KB)"
            for existing in self._state.captured_responses:
                if existing["url"] == url and len(existing["body"]) == len(body):
                    existing["body"] = body
                    return

            self._state.captured_responses.append(
                {
                    "label": label,
                    "url": url,
                    "body": body,
                }
            )
            return

        # Capture any other Gradelink report / table-bearing response
        if "gradelink.com" in url_lower and ("<table" in body.lower() or "<tr" in body.lower()):
            if body.lower().count("<tr") >= 2 and "login" not in url_lower:
                short_name = url.split("?")[0].rstrip("/").split("/")[-1] or "Report"
                glabel = f"{short_name} ({len(body) // 1024} KB)"
                for existing in self._state.captured_generic_responses:
                    if existing["url"] == url and len(existing["body"]) == len(body):
                        existing["body"] = body
                        return
                self._state.captured_generic_responses.append(
                    {
                        "label": glabel,
                        "url": url,
                        "body": body,
                    }
                )

    def clear_captured(self) -> None:
        """Clear in-memory captured responses while keeping the browser open."""
        self._state.captured_responses = []
        self._state.captured_generic_responses = []

    def _substitute_grade_param(self, raw_params: dict[str, list[str]], grade: str) -> dict[str, list[str]]:
        """Replace Gradelink grade parameter in query or form dict."""
        updated = {k: list(v) for k, v in raw_params.items()}
        grade_keys = [k for k in updated.keys() if re.search(r"grade", k, re.IGNORECASE)]
        if grade_keys:
            for gk in grade_keys:
                updated[gk] = [grade]
        else:
            updated["GradeLevel"] = [grade]
        return updated

    async def collect_grades(self, grade_levels: list[str]) -> list[tuple[str, str]]:
        """Replay captured ReportCard-MultiTerm request across grade levels using live browser session."""
        if not self.is_running or self._state.context is None:
            raise RuntimeError("Gradelink browser is not running. Click 'Launch Gradelink Browser' first.")

        tpl = self._state.request_template
        if tpl is None:
            if self._state.captured_responses:
                return [(item["label"], item["body"]) for item in self._state.captured_responses]
            raise RuntimeError(
                "No ReportCard-MultiTerm response captured yet. In the browser, open Report Card for at least 1 grade first."
            )

        targets = [g.strip() for g in grade_levels if g.strip()]
        if not targets:
            return [(item["label"], item["body"]) for item in self._state.captured_responses]

        results: list[tuple[str, str]] = []
        api_req = self._state.context.request
        parsed_url = urlparse(tpl.url)
        base_qs = parse_qs(parsed_url.query, keep_blank_values=True)

        for grade in targets:
            if tpl.method.upper() == "POST" and tpl.post_data:
                form_qs = parse_qs(tpl.post_data, keep_blank_values=True)
                new_form = urlencode(self._substitute_grade_param(form_qs, grade), doseq=True)
                resp = await api_req.post(
                    tpl.url,
                    headers=tpl.headers,
                    data=new_form,
                )
            else:
                new_query = urlencode(self._substitute_grade_param(base_qs, grade), doseq=True)
                target_url = urlunparse(parsed_url._replace(query=new_query))
                resp = await api_req.get(target_url, headers=tpl.headers)

            if resp.ok:
                text = await resp.text()
                if "Student Name:" in text or "StandardClassesTable" in text:
                    results.append((f"Grade {grade}", text))

        # Fallback to any manually captured responses if replay yielded none
        if not results and self._state.captured_responses:
            return [(item["label"], item["body"]) for item in self._state.captured_responses]

        return results

    def get_captured_only(self) -> list[tuple[str, str]]:
        """Return all ReportCard-MultiTerm responses captured passively during browsing."""
        return [(item["label"], item["body"]) for item in self._state.captured_responses]

    def get_generic_captured(self) -> list[dict[str, str]]:
        """Return all generic Admin Report responses captured passively during browsing."""
        return list(self._state.captured_generic_responses)

    async def close(self) -> None:
        """Close the Chromium browser and Playwright runtime cleanly."""
        try:
            if self._state.browser is not None:
                await self._state.browser.close()
        except Exception:
            pass
        try:
            if self._state.playwright is not None:
                await self._state.playwright.stop()
        except Exception:
            pass
        self._state = BrowserSessionState()

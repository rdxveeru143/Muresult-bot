"""Magadhonline portal client for MuGayaBot (test v1).

Fetches result forms, submits Registration + Roll numbers and parses the
marksheet response. Captcha handling:
- Server-image captcha: the image is fetched with the same session and shown
  to the student; the student types the code (no bypass).
- Canvas (client-side jquery-captcha) pages: the portal validates the code
  only in the browser, so the bot generates its own captcha image, the
  student solves it in Telegram, and the bot submits that code. The human
  check stays with the student, exactly as on the website.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

# session key -> label + semesters [(label, form_url)]
SESSIONS: dict[str, dict] = {
    "2023-27": {
        "label": "2023-27",
        "semesters": [
            ("Sem-I", "https://www.magadhonline.in/marksheet/sem-I"),
            ("Sem-II", "https://www.magadhonline.in/marksheet/sem-II"),
            ("Sem-III", "https://www.magadhonline.in/marksheet/sem-III"),
            ("Sem-IV", "https://www.magadhonline.in/marksheet/sem-IV"),
            # Portal slug is sem-VI but the page heading says "Result Sem-V".
            ("Sem-V", "https://www.magadhonline.in/marksheet/sem-VI"),
        ],
    },
    "2024-28": {
        "label": "2024-28",
        "semesters": [
            ("Sem-II", "https://www.magadhonline.in/2024-28/result/sem-II"),
            ("Sem-III", "https://www.magadhonline.in/2024-28/result/sem-III"),
            ("Sem-IV", "https://www.magadhonline.in/2024-28/result/sem-IV"),
        ],
    },
    "2025-29": {
        "label": "2025-29",
        "semesters": [
            ("Sem-I", "https://www.magadhonline.com/ug-2025-29/result/sem-I"),
            ("Sem-II", "https://www.magadhonline.com/ug-2025-29/result/sem-II"),
        ],
        "roll_len": 11,
    },
    "2026-30": {
        "label": "2026-30",
        "semesters": [],
    },
}

OFFICIAL_HOME = "https://www.magadhonline.in/"


class PortalError(Exception):
    """User-facing portal problem. `kind`: unreachable|closed|not_found|invalid|unknown."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass
class FormInfo:
    page_url: str
    action: str
    method: str
    fields: dict[str, str] = field(default_factory=dict)  # hidden/default inputs
    reg_field: str = "registration_no"
    roll_field: str = "roll_no"
    captcha_field: str | None = None
    captcha_kind: str = "none"  # none | canvas | image
    captcha_img_url: str | None = None


@dataclass
class ResultData:
    pdf_bytes: bytes | None = None
    details: dict[str, str] = field(default_factory=dict)
    tables: list[list[list[str]]] = field(default_factory=list)
    text_lines: list[str] = field(default_factory=list)


class _FormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.form_action = ""
        self.form_method = "post"
        self.inputs: list[dict[str, str]] = []
        self.imgs: list[str] = []
        self.has_canvas = False
        self._in_form = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self._in_form = True
            self.form_action = a.get("action", "")
            self.form_method = (a.get("method") or "post").lower()
        elif tag == "input" and self._in_form:
            self.inputs.append(a)
        elif tag == "img":
            if a.get("src"):
                self.imgs.append(a["src"])
        elif tag == "canvas":
            self.has_canvas = True

    def handle_endtag(self, tag):
        if tag == "form":
            self._in_form = False


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []
        self.tables: list[list[list[str]]] = []
        self._skip = 0
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag in ("br", "p", "div", "tr", "h1", "h2", "h3", "h4", "li"):
            self.lines.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None and self._table is not None:
            if any(c for c in self._row):
                self._table.append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            if self._table:
                self.tables.append(self._table)
            self._table = None

    def handle_data(self, data):
        if self._skip:
            return
        text = data.strip()
        if not text:
            return
        self.lines.append(text)
        if self._cell is not None:
            self._cell.append(text + " ")


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-IN,en;q=0.9"})
    return s


def _get_with_retry(s: requests.Session, url: str, **kw) -> requests.Response:
    last: Exception | None = None
    for attempt in range(3):
        try:
            return s.get(url, timeout=30, **kw)
        except requests.RequestException as e:  # connection reset, timeout, proxy
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise PortalError(
        "unreachable",
        "Portal abhi jawab nahi de raha hai. Thodi der baad phir try karo.",
    ) from last


def fetch_form(url: str) -> tuple[requests.Session, FormInfo]:
    s = _session()
    resp = _get_with_retry(s, url)
    if resp.status_code >= 400:
        raise PortalError("unreachable", "Portal ka page abhi khul nahi raha hai.")
    html = resp.text
    if "portal has been closed" in html.lower():
        raise PortalError("closed", "Ye result portal par band hai.")
    p = _FormParser()
    p.feed(html)
    info = FormInfo(page_url=url, action=urljoin(url, p.form_action or url), method=p.form_method)
    for inp in p.inputs:
        name = inp.get("name", "")
        if not name:
            continue
        lname = name.lower()
        if "registration" in lname or lname in ("reg_no", "regno"):
            info.reg_field = name
        elif "roll" in lname:
            info.roll_field = name
        elif "captcha" in lname:
            info.captcha_field = name
        else:
            info.fields[name] = inp.get("value", "")
    if info.captcha_field:
        if p.has_canvas:
            info.captcha_kind = "canvas"
        else:
            for src in p.imgs:
                if "captcha" in src.lower():
                    info.captcha_img_url = urljoin(url, src)
                    info.captcha_kind = "image"
                    break
            else:
                info.captcha_kind = "canvas"
    return s, info


def fetch_captcha_image(s: requests.Session, info: FormInfo) -> bytes | None:
    if info.captcha_kind != "image" or not info.captcha_img_url:
        return None
    resp = _get_with_retry(s, info.captcha_img_url, headers={"Referer": info.page_url})
    return resp.content


_DETAIL_PATTERNS = [
    ("Name", r"(?:student\s*)?name\s*[:\-]?\s*([A-Z][A-Z .]{2,60})"),
    ("Father's Name", r"father'?s?\s*name\s*[:\-]?\s*([A-Z][A-Z .]{2,60})"),
    ("Mother's Name", r"mother'?s?\s*name\s*[:\-]?\s*([A-Z][A-Z .]{2,60})"),
    ("Registration No", r"registration\s*(?:no\.?|number)\s*[:\-]?\s*([A-Z0-9/\-]{5,30})"),
    ("Roll No", r"(?:exam\s*)?roll\s*(?:no\.?|number)\s*[:\-]?\s*([0-9]{5,20})"),
    ("College", r"college\s*(?:name)?\s*[:\-]?\s*([A-Za-z][A-Za-z .,&\-]{3,80})"),
    ("Course", r"course\s*[:\-]?\s*([A-Za-z][A-Za-z .()\-]{2,60})"),
    ("Semester", r"semester\s*[:\-]?\s*([IVX0-9]{1,4})"),
    ("Total Marks", r"total\s*(?:marks)?\s*[:\-]?\s*([0-9]{2,4}(?:\.[0-9]+)?)"),
    ("SGPA", r"sgpa\s*[:\-]?\s*([0-9]\.[0-9]{1,2})"),
    ("CGPA", r"cgpa\s*[:\-]?\s*([0-9]\.[0-9]{1,2})"),
    ("Result", r"result\s*[:\-]?\s*(pass|fail|promoted|first division|second division|third division)"),
]

_ERROR_HINTS = [
    ("closed", "portal has been closed"),
    ("not_found", "not found"),
    ("not_found", "no record"),
    ("not_found", "record not"),
    ("invalid", "invalid"),
    ("invalid", "wrong"),
    ("invalid", "incorrect"),
    ("invalid", "does not match"),
]


def _parse_result_html(html: str) -> ResultData:
    p = _TextParser()
    p.feed(html)
    raw = "\n".join(p.lines)
    lines = [ln.strip() for ln in raw.splitlines()]
    lines = [ln for ln in lines if ln]
    text = "\n".join(lines)
    lower = text.lower()
    result = ResultData(tables=p.tables, text_lines=lines)
    for label, pat in _DETAIL_PATTERNS:
        m = re.search(pat, text, re.I)
        if m:
            result.details[label] = " ".join(m.group(1).split()).strip(" :-")
    # Pull label:value pairs out of two-column table rows too.
    for table in p.tables:
        for row in table:
            if len(row) == 2 and row[0] and row[1] and len(row[0]) < 40:
                key = row[0].rstrip(":").strip()
                if key and key not in result.details and not key.isdigit():
                    result.details[key] = row[1]
    has_marks = bool(result.tables) or "marks" in lower or "sgpa" in lower or "total" in lower
    if not has_marks and len(lines) < 8:
        for kind, hint in _ERROR_HINTS:
            if hint in lower:
                if kind == "closed":
                    raise PortalError("closed", "Ye result portal par band hai.")
                if kind == "not_found":
                    raise PortalError(
                        "not_found",
                        "Is number par result nahi mila. Registration aur Roll number "
                        "registration slip se mila kar phir try karo.",
                    )
                raise PortalError(
                    "invalid",
                    "Number galat lag raha hai. Registration aur Roll number check karke phir daalo.",
                )
        raise PortalError(
            "unknown",
            "Portal se result samajh nahi aaya. Thodi der baad phir try karo.",
        )
    return result


def submit_result(
    s: requests.Session, info: FormInfo, reg_no: str, roll_no: str, captcha_code: str = ""
) -> ResultData:
    data = dict(info.fields)
    data[info.reg_field] = reg_no
    data[info.roll_field] = roll_no
    if info.captcha_field:
        data[info.captcha_field] = captcha_code
    try:
        resp = s.post(
            info.action,
            data=data,
            headers={"Referer": info.page_url},
            timeout=45,
            allow_redirects=True,
        )
    except requests.RequestException as e:
        raise PortalError(
            "unreachable", "Portal abhi jawab nahi de raha hai. Thodi der baad phir try karo."
        ) from e
    ctype = resp.headers.get("content-type", "").lower()
    if "pdf" in ctype or resp.content[:4] == b"%PDF":
        return ResultData(pdf_bytes=resp.content)
    if resp.status_code >= 400:
        raise PortalError("unreachable", "Portal par abhi dikkat hai. Thodi der baad try karo.")
    return _parse_result_html(resp.text)


def session_with_cookies(cookies: dict[str, str] | None) -> requests.Session:
    """Rebuild a portal session from stored cookies (serverless captcha flow)."""
    s = _session()
    for name, value in (cookies or {}).items():
        s.cookies.set(name, value)
    return s


def cookies_of(s: requests.Session) -> dict[str, str]:
    return {c.name: c.value for c in s.cookies}

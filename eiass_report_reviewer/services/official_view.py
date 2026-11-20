# -*- coding: utf-8 -*-
"""Safe, user-driven EIASS portal links for *viewing*, never PDF downloads.

The official EIASS generalView(...) control can invoke a session-scoped POST
and StreamDocs iframe. A GET to /common/pdf/view.do is not an equivalent
request. Until the real POST payload is verified, open the portal's public
listing and let the user select the documented item in their browser session.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

_ORIGIN = "https://www.eiass.go.kr"
_ALLOWED_HOSTS = {"eiass.go.kr", "www.eiass.go.kr"}
_PART_RE = re.compile(
    r"^/partcptn/(?P<sec>state|result|choan)/"
    r"(?P=sec)(?:Eiass|Sperss|Mperss|Perss)(?:List|ListData|View)\.do$",
    re.IGNORECASE,
)
_BOARD_RE = re.compile(
    r"^/partcptn/board/(?P<sec>notice|law|write)/"
    r"(?P=sec)(?:List|View)\.do$",
    re.IGNORECASE,
)


def official_listing_url(source_page_url: str = "", *, section: str = "", eval_type: str = "") -> str:
    """Return a verified EIASS *listing* URL, never a guessed PDF URL.

    A View.do page may rely on a POST/session and cannot be safely deep-linked.
    This function deliberately strips detail query strings/IDs and falls back
    to an official public list page, not a guessed StreamDocs token.
    """
    source = str(source_page_url or "").strip()
    if source:
        try:
            p = urlsplit(source)
            if (p.scheme.lower() == "https" and p.hostname in _ALLOWED_HOSTS
                and p.port in (None, 443) and p.username is None and p.password is None):
                if _PART_RE.fullmatch(p.path) or _BOARD_RE.fullmatch(p.path):
                    listing_path = re.sub(r"(?:ListData|View)\.do$", "List.do", p.path, flags=re.I)
                    return urlunsplit(("https", "www.eiass.go.kr", listing_path, "", ""))
        except (ValueError, TypeError):
            pass
    if section == "notice":
        return _ORIGIN + "/partcptn/board/notice/noticeList.do"
    if section not in {"state", "result", "choan"}:
        return ""
    category = "Sperss" if "전략" in str(eval_type or "") else "Eiass"
    return f"{_ORIGIN}/partcptn/{section}/{section}{category}List.do"

# -*- coding: utf-8 -*-
"""Validated navigation plan for an in-app, official EIASS web document viewer.

A registered ``generalView(seq, title)`` link is an *action*, not a PDF URL.
This module never fabricates `/common/pdf/view.do` queries or StreamDocs IDs.
When the official list supplies a verified detail POST, the embedded browser
replays that public detail navigation *on the EIASS origin*, then clicks the
actual official document anchor in the loaded detail. Otherwise it displays
EIASS's public list in the same application window for manual navigation.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from urllib.parse import parse_qsl, urlsplit

from ..models import Attachment
from .official_view import official_listing_url

_HOST = "www.eiass.go.kr"
_ALLOWED_VIEW_PATH = re.compile(
    r"^/partcptn/(?:state|choan|result)/(?:state|choan|result)"
    r"(?:Eiass|Sperss|Mperss|Perss)View\.do$"
    r"|^/partcptn/board/(?:notice|law|write)/"
    r"(?:notice|law|write)View\.do$", re.I
)
_GENERAL_HREF = re.compile(
    r"^\s*javascript\s*:\s*generalView\s*\(\s*['\"]([0-9]+)['\"]\s*,",
    re.I,
)
_ALLOWED_KEY = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,63}$")


def verified_detail_url(url: str) -> str:
    """No arbitrary URLs, query-injection, credentials, HTTP, or foreign sites."""
    try:
        parsed = urlsplit(str(url or "").strip())
        if (parsed.scheme == "https" and parsed.hostname == _HOST
            and parsed.port in (None, 443) and parsed.username is None
            and parsed.password is None and not parsed.query and not parsed.fragment
            and _ALLOWED_VIEW_PATH.fullmatch(parsed.path)):
            return f"https://{_HOST}{parsed.path}"
    except (ValueError, TypeError):
        pass
    return ""


def verified_form_fields(encoded: str) -> tuple[tuple[str, str], ...]:
    """Restrict submitted values to public official form keys and short strings.

    No authentication values, session IDs, arbitrary URLs or dynamic JS are
    copied from a server response into an embedded POST form.
    """
    result = []
    allowed = {
        "JONG_CD", "BIZ_CD", "BIZ_SEQ", "BIZ_NM", "WRI_MEM_SEQ",
        "PUB_COMM_SEQ", "EIA_CD", "EIA_DISC_SEQ", "REVIRPT_SEQ",
        "PER_CD", "BBS_SEQ", "currentPage", "SYSTEM_NAME",
    }
    try:
        pairs = parse_qsl(str(encoded or ""), keep_blank_values=True, strict_parsing=False, max_num_fields=40)
    except (ValueError, TypeError):
        return ()
    for name, value in pairs:
        if (name in allowed and _ALLOWED_KEY.fullmatch(name)
            and len(value) <= 320 and not any(ord(c) < 32 for c in value)):
            result.append((name, value))
    return tuple(result)


@dataclass(frozen=True)
class OfficialDocumentRoute:
    listing_url: str
    detail_url: str
    fields: tuple[tuple[str, str], ...]
    file_seq: str
    filename: str
    can_autoselect: bool
    verified_file_link: bool = False


def route_for_attachment(attachment: Attachment, *, section: str = "", eval_type: str = "") -> OfficialDocumentRoute | None:
    """Plan a legitimate same-origin official-browser navigation.

    `can_autoselect` is enabled only when the *original* official HTML linked
    this exact numeric file identifier with generalView; never for a fabricated
    notice attachment or an unrelated project record.
    """
    listing = official_listing_url(
        getattr(attachment, "source_page_url", "") or getattr(attachment, "official_view_action", ""),
        section=section, eval_type=eval_type,
    )
    if not listing:
        return None
    detail = verified_detail_url(
        getattr(attachment, "official_view_action", "") or getattr(attachment, "source_page_url", "")
    )
    fields = verified_form_fields(getattr(attachment, "official_view_form", ""))
    seq = str(attachment.seq or "")
    href = str(attachment.source_href or "")
    match = _GENERAL_HREF.match(href)
    has_identity = bool(match and match.group(1) == seq and seq.isascii() and seq.isdecimal())
    identity = dict(fields)
    has_form_identity = (
        bool(identity.get("BBS_SEQ", "").isdigit())
        if "/board/" in detail
        else bool(identity.get("BIZ_CD") and identity.get("BIZ_SEQ", "").isdigit())
    )
    return OfficialDocumentRoute(
        listing_url=listing, detail_url=detail,
        fields=fields, file_seq=seq,
        filename=str(attachment.title or "")[:255],
        can_autoselect=bool(detail and has_identity and has_form_identity),
        verified_file_link=has_identity,
    )


def submit_detail_form_script(route: OfficialDocumentRoute) -> str:
    """Run only after the loaded page is the verified official *list* origin."""
    if not route.can_autoselect:
        return ""
    payload = json.dumps(list(route.fields), ensure_ascii=False)
    url = json.dumps(route.detail_url)
    return f"""(function() {{
      if (location.protocol !== 'https:' || location.hostname !== '{_HOST}') return 'wrong-origin';
      const f = document.createElement('form');
      f.method = 'POST'; f.action = {url}; f.target = '_self';
      for (const [k,v] of {payload}) {{
        const i = document.createElement('input');
        i.type = 'hidden'; i.name = k; i.value = v; f.appendChild(i);
      }}
      (document.body || document.documentElement).appendChild(f);
      f.submit(); return 'submitted';
    }})()"""


def click_official_anchor_script(seq: str) -> str:
    """Click the exact official link in the loaded EIASS detail, not a PDF GET.

    A frameset may have its HTML in mainFrame: same-origin frame traversal
    enables document selection without guessing generalView's POST payload.
    """
    if not seq or not seq.isascii() or not seq.isdecimal():
        return ""
    target = json.dumps(seq)
    return f"""(function() {{
      if (location.protocol !== 'https:' || location.hostname !== '{_HOST}') return 'wrong-origin';
      const target = {target};
      const queue = [document], seen = new Set();
      while (queue.length) {{
        const doc = queue.shift();
        if (!doc || seen.has(doc)) continue;
        seen.add(doc);
        for (const a of doc.querySelectorAll('a[href]')) {{
          const h = a.getAttribute('href') || '';
          const m = /^\\s*javascript\\s*:\\s*generalView\\s*\\(\\s*['\"]([0-9]+)['\"]/i.exec(h);
          if (m && m[1] === target) {{ a.click(); return 'clicked'; }}
        }}
        for (const frame of doc.querySelectorAll('iframe,frame')) {{
          try {{ if (frame.contentDocument && frame.contentWindow.location.hostname === '{_HOST}') queue.push(frame.contentDocument); }}
          catch (_) {{}}
        }}
      }}
      return 'file-link-not-found';
    }})()"""


def submit_official_pdf_post_script(route: OfficialDocumentRoute) -> str:
    """Submit the *observed* EIASS goPdf form from an EIASS-origin page.

    Official 2026-11-10 HTML: fpdf2 POST /common/pdf/view.do with exactly
    FILE_SEQ, FILE_NM, SYSTEM_NAME="". No guessed download URL, token or
    document-body synthesis. Only links verified against generalView qualify.
    """
    if not route.verified_file_link or not route.file_seq.isascii() or not route.file_seq.isdecimal():
        return ""
    payload = json.dumps({
        "FILE_SEQ": route.file_seq,
        "FILE_NM": route.filename,
        "SYSTEM_NAME": "",
    }, ensure_ascii=False)
    return f"""(function() {{
      if (location.protocol !== 'https:' || location.hostname !== '{_HOST}') return 'wrong-origin';
      const values = {payload};
      const f = document.createElement('form');
      f.method = 'POST'; f.action = '/common/pdf/view.do'; f.target = '_self';
      for (const key of ['FILE_SEQ', 'FILE_NM', 'SYSTEM_NAME']) {{
        const i = document.createElement('input');
        i.type = 'hidden'; i.name = key; i.value = values[key]; f.appendChild(i);
      }}
      (document.body || document.documentElement).appendChild(f);
      f.submit(); return 'submitted';
    }})()"""

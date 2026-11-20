# -*- coding: utf-8 -*-
from __future__ import annotations

import mimetypes
import os
import re
import subprocess
import sys
import unicodedata
import urllib.parse
from email.header import decode_header, make_header
from email.message import Message
from email.parser import Parser
from functools import lru_cache
from pathlib import Path
from typing import Tuple

from .constants import (
    DOC_FILTER_NONE, DOC_HEADWORD_ORDER, DOC_STATIC_HEADWORDS,
    WINDOWS_RESERVED_NAMES, ORG_OPTIONS,
)
from .exceptions import EIASSDownloadError
from .logging_config import LOGGER
from .models import Attachment

_WHITESPACE_RE = re.compile(r"\s+")

@lru_cache(maxsize=8192)
def normalize_space(value: str) -> str:
    if not value:
        return ""
    value = value.replace("\xa0", " ").replace("\u200b", " ")
    return _WHITESPACE_RE.sub(" ", value).strip()


def extract_road_endpoint_addresses(value: str) -> tuple[str, str]:
    """Extract labelled road-project start/end locations from EIASS text.

    EIASS may separate the labels with new lines, bullets (``*``, ``•``),
    commas or slashes.  The parser therefore does not depend on one visual
    separator and never inserts an arbitrary split into an ordinary address.
    """
    text = normalize_space(value)
    if not text or "시점" not in text or "종점" not in text:
        return "", ""

    marker = r"[;,/·|*•○●▶▷-]"
    start_pattern = re.compile(
        rf"(?:^|{marker})?\s*시점(?:\s*(?:주소|위치))?\s*[:：=~-]?\s*(.*?)"
        rf"(?=\s*(?:{marker})?\s*종점(?:\s*(?:주소|위치))?\s*[:：=~-]?|$)",
        re.IGNORECASE,
    )
    end_pattern = re.compile(
        rf"(?:^|{marker})?\s*종점(?:\s*(?:주소|위치))?\s*[:：=~-]?\s*(.*)$",
        re.IGNORECASE,
    )
    start_match = start_pattern.search(text)
    end_match = end_pattern.search(text)
    if not start_match or not end_match:
        return "", ""

    def clean(address: str) -> str:
        return re.sub(r"^[\s:：=~\-·,;/|*•○●▶▷]+|[\s:：=~\-·,;/|*•○●▶▷]+$", "", address).strip()

    return clean(start_match.group(1)), clean(end_match.group(1))


_MAP_PREFIX_RE = re.compile(
    r"^(?:사업\s*위치|위치|주소|시점(?:\s*(?:주소|위치))?|종점(?:\s*(?:주소|위치))?)\s*[:：=~-]?\s*",
    re.IGNORECASE,
)
_MAP_TRAILING_NOISE_RE = re.compile(
    r"(?:[,;/·|\s]+)?(?:일원|일대|주변|인근|부근|일부|사업지구|대상지)"
    r"(?:\s*(?:일원|일대|주변|인근|부근|일부|등))?(?:\s*[.,;]*)$",
    re.IGNORECASE,
)
_MAP_PROJECT_NOTE_RE = re.compile(
    r"\s*(?:[,;/·|])\s*(?:사업구간|연장|면적|규모|노선|구간)\s*[:：=]?.*$",
    re.IGNORECASE,
)


def clean_naver_map_address(value: str) -> str:
    """Return the useful address portion of an EIASS location value.

    Words such as ``일원`` or ``일대`` describe the project extent and are not
    part of the postal/road address.  Common bullets, labels and trailing
    project notes are removed while the actual administrative/road address is
    preserved.  The function intentionally avoids geocoding guesses: when a
    place name is the only useful value it is retained for NAVER place search.
    """
    text = normalize_space(value)
    if not text or text in {"-", "로딩 중..."}:
        return ""
    text = re.sub(r"^[*•○●▶▷\-]+\s*", "", text)
    text = _MAP_PREFIX_RE.sub("", text).strip()
    text = _MAP_PROJECT_NOTE_RE.sub("", text).strip()

    previous = None
    while text and text != previous:
        previous = text
        text = _MAP_TRAILING_NOISE_RE.sub("", text).strip()
        text = re.sub(r"[\s,;/·|]+$", "", text).strip()

    # When a long descriptive sentence precedes the actual Korean address,
    # begin at the first metropolitan/provincial address token.
    address_start = re.search(
        r"(?:서울특별시|부산광역시|대구광역시|인천광역시|광주광역시|대전광역시|"
        r"울산광역시|세종특별자치시|제주특별자치도|강원특별자치도|전북특별자치도|"
        r"경기도|충청북도|충청남도|전라남도|경상북도|경상남도)",
        text,
    )
    if address_start and address_start.start() > 0:
        text = text[address_start.start():].strip()

    return text

def extract_map_addresses_from_details(details: dict) -> list[tuple[str, str]]:
    """Extract cleaned NAVER Map queries from EIASS detail fields."""
    normalized = {
        normalize_space(str(key)): normalize_space(str(value))
        for key, value in (details or {}).items()
    }
    separate: list[tuple[str, str]] = []
    for label in ("시점", "종점"):
        for key, value in normalized.items():
            if label in key and value and value not in {"-", "로딩 중..."}:
                cleaned = clean_naver_map_address(value)
                if cleaned:
                    separate.append((label, cleaned))
                break
    if len(separate) == 2:
        return separate

    location_keys = ("사업위치", "사업 위치", "사업지", "소재지")
    location = next(
        (
            value
            for candidate in location_keys
            for key, value in normalized.items()
            if candidate in key
        ),
        "",
    )
    if not location or location in {"-", "로딩 중..."}:
        return separate

    start_address, end_address = extract_road_endpoint_addresses(location)
    if start_address and end_address:
        cleaned_start = clean_naver_map_address(start_address)
        cleaned_end = clean_naver_map_address(end_address)
        return [
            ("시점", cleaned_start or start_address),
            ("종점", cleaned_end or end_address),
        ]

    cleaned_location = clean_naver_map_address(location)
    return separate or ([("사업위치", cleaned_location)] if cleaned_location else [])


def naver_map_search_url(query: str) -> str:
    """Return a NAVER Map search URL for an address or place query."""
    normalized = normalize_space(query)
    return f"https://map.naver.com/p/search/{urllib.parse.quote(normalized, safe='')}"


@lru_cache(maxsize=8192)
def normalize_project_search_text(value: str) -> str:
    """사업명 정확도 보정을 위한 비교용 문자열을 만든다.

    EIASS 검색 API는 검색어를 토큰화하여 일부 글자만 포함된 사업도 반환할 수 있다.
    프로그램에서는 사용자가 입력한 검색어 전체 문자열이 사업명에 포함된 경우만 통과시킨다.
    공백 차이만 보정하기 위해 모든 공백을 제거하고, 영문은 소문자로 통일한다.
    """
    text = normalize_space(value).lower()
    return re.sub(r"\s+", "", text)


def _split_search_terms(value: str) -> list[str]:
    return [normalize_project_search_text(token) for token in re.split(r"[,;\s]+", normalize_space(value)) if normalize_project_search_text(token)]


def project_name_matches_keyword(
    project_name: str,
    keyword: str,
    mode: str = "contains",
    exclude_keywords: str = "",
) -> bool:
    """사업명 로컬 후처리 검색.

    사업명이 비어 있으면 평가유형·협의기관·진행상태 조건만으로 조회할 수 있다.
    정규식 모드는 공백을 제거하지 않은 원문 사업명을 대상으로 대소문자 무시 검색한다.
    """
    title_raw = normalize_space(project_name)
    title = normalize_project_search_text(project_name)

    excludes = _split_search_terms(exclude_keywords)
    if excludes and any(term in title for term in excludes):
        return False

    query_raw = normalize_space(keyword)
    query = normalize_project_search_text(keyword)
    if not query_raw:
        return True

    if mode == "exact":
        return title == query
    if mode == "all_words":
        terms = _split_search_terms(keyword)
        return bool(terms) and all(term in title for term in terms)
    if mode == "any_words":
        terms = _split_search_terms(keyword)
        return bool(terms) and any(term in title for term in terms)
    if mode == "regex":
        try:
            return re.search(query_raw, title_raw, flags=re.IGNORECASE) is not None
        except re.error as exc:
            raise ValueError(f"정규식 검색식이 올바르지 않습니다: {exc}") from exc
    return query in title


def _regex_literal_anchor(pattern: str) -> str:
    """정규식에서 서버 1차 검색에 사용할 가장 긴 일반 문자열을 추출한다."""
    literals = re.findall(r"[0-9A-Za-z가-힣]{2,}", pattern or "")
    return max(literals, key=len, default="")


def api_search_keywords(keyword: str, mode: str) -> list[str]:
    """빈 검색어 전체순회를 피하는 서버 검색어 계획을 반환한다.

    - AND: 가장 변별력 높은 토큰으로 서버 후보를 줄이고 로컬에서 전체 토큰을 검증한다.
    - OR: 토큰별 서버 검색 후 사업키로 합친다.
    - 정규식: 정규식 안의 일반 문자열을 앵커로 사용하며 앵커 없는 패턴은 거부한다.
    """
    keyword = normalize_space(keyword)
    if not keyword:
        return [""]
    if mode == "all_words":
        terms = _split_search_terms(keyword)
        return [max(terms, key=len)] if terms else []
    if mode == "any_words":
        terms = _split_search_terms(keyword)
        return list(dict.fromkeys(terms))
    if mode == "regex":
        if "|" in keyword:
            anchors: list[str] = []
            for branch in keyword.split("|"):
                b_anchor = _regex_literal_anchor(branch)
                if b_anchor and b_anchor not in anchors:
                    anchors.append(b_anchor)
            if anchors:
                return anchors
        anchor = _regex_literal_anchor(keyword)
        if not anchor:
            raise ValueError("정규식 검색은 2글자 이상의 일반 문자열을 하나 이상 포함해야 합니다.")
        return [anchor]
    return [keyword]


def api_search_keyword(keyword: str, mode: str) -> str:
    """이전 호출 호환용 단일 검색어 함수."""
    planned = api_search_keywords(keyword, mode)
    return planned[0] if planned else ""


@lru_cache(maxsize=8192)
def normalize_attachment_keyword_text(value: str) -> str:
    """파일명 포함 검색용 비교 문자열을 만든다.

    EIASS 원문 파일명은 공백, 괄호, 밑줄, 전각문자 및 URL 인코딩이 혼재한다.
    사용자가 입력한 단어가 파일명에 실질적으로 포함되면 모두 수집되도록 NFKC 정규화 후
    한글·영문·숫자만 남겨 비교한다.
    """
    decoded = decode_filename_text(value)
    normalized = unicodedata.normalize("NFKC", decoded).casefold()
    return re.sub(r"[^0-9a-z가-힣]+", "", normalized)


def attachment_filename_candidates(attachment: Attachment) -> list[str]:
    """Return filename-bearing strings without treating the stage/category as a filename.

    EIASS sometimes exposes the real filename in ``data-filename``/``download`` attributes
    while the visible link text is only ``보기`` or ``다운로드``. ``source_href`` stores
    those source attributes, so both values must participate in filename matching.
    """
    values: list[str] = []
    for raw in (attachment.title, attachment.source_href):
        value = decode_filename_text(raw)
        if value and value not in values:
            values.append(value)
    return values


def attachment_has_reliable_filename(attachment: Attachment) -> bool:
    """Whether the parsed HTML already contains a useful, filename-like title."""
    title = decode_filename_text(attachment.title)
    if not title or is_unhelpful_filename(title):
        return False
    suffix = Path(title).suffix.lower()
    return suffix in {
        ".pdf", ".hwp", ".hwpx", ".zip", ".doc", ".docx",
        ".xls", ".xlsx", ".ppt", ".pptx",
    }


def attachment_title_contains_keyword(attachment: Attachment, keyword: str) -> bool:
    """Match a keyword against every filename-bearing value exposed by EIASS.

    Category/stage labels are intentionally excluded. The visible title and source filename
    attributes are normalized for spacing, punctuation, full-width text and URL encoding.
    """
    query = normalize_attachment_keyword_text(keyword)
    if not query:
        return False
    for candidate in attachment_filename_candidates(attachment):
        normalized = normalize_attachment_keyword_text(candidate)
        if normalized and query in normalized:
            return True
    return False


_CANONICAL_AGENCY_ALIASES = {
    "환경부": "기후에너지환경부",
    "기후환경부": "기후에너지환경부",
    "전남광주통합특별시": "전남광주통합특별시청",
    "광주전남통합특별시청": "전남광주통합특별시청",
}
_KNOWN_ORGS_DESC = tuple(
    sorted(
        {label for label, code in ORG_OPTIONS if code} | set(_CANONICAL_AGENCY_ALIASES),
        key=len,
        reverse=True,
    )
)
_STAGE_WORDS = (
    "변경협의본안", "변경협의보완", "변경협의초안", "변경협의",
    "본협의", "재협의", "약식평가", "초안", "평가서", "본안", "보완", "재보완",
    "정보입력중", "검토중", "정보반려", "승인완료", "협의완료",
    "진행중", "진행", "완료", "반려", "취하", "철회",
)
_STAGE_PATTERN_STR = "|".join(re.escape(w) for w in _STAGE_WORDS)
_STAGE_SPLIT_RE = re.compile(rf"\s+(?=(?:{_STAGE_PATTERN_STR})(?:\s*\(|\s|$))")
_STAGE_SUFFIX_RE = re.compile(rf"\s*(?:{_STAGE_PATTERN_STR})\s*(?:\([^)]*\))?\s*$")
_STAGE_PAREN_RE = re.compile(r"\s*\((?:완료|진행중|진행|승인완료|검토중|정보입력중|정보반려|협의완료|반려|취하|철회)\)\s*$")


@lru_cache(maxsize=8192)
def clean_agency_display(value: str) -> str:
    """검색결과 협의기관 칸에 붙는 초안/본협의/변경협의 등의 진행단계 문구를 제거한다."""
    text = normalize_space(value)
    if not text:
        return "-"

    found_orgs = []
    compact_text = text.replace(" ", "")
    for org in _KNOWN_ORGS_DESC:
        if org in compact_text:
            canonical = _CANONICAL_AGENCY_ALIASES.get(org, org)
            if canonical not in found_orgs:
                found_orgs.append(canonical)
    if len(found_orgs) > 1:
        return text
    for org in _KNOWN_ORGS_DESC:
        if org and org in text:
            return _CANONICAL_AGENCY_ALIASES.get(org, org)

    split_match = _STAGE_SPLIT_RE.search(text)
    if split_match and split_match.start() > 0:
        text = text[:split_match.start()]

    text = _STAGE_SUFFIX_RE.sub("", text)
    text = _STAGE_PAREN_RE.sub("", text)
    return normalize_space(text) or "-"

def sanitize_filename(name: str, max_length: int = 150) -> str:
    name = normalize_space(name)
    if not name: name = "untitled"
    name = re.sub(r"[\x00-\x1f\x7f]", "", name)
    name = re.sub(r"[\\/:*?\"<>|]", "_", name)
    name = re.sub(r"_+", "_", name)
    name = name.strip(" ._")
    if not name: name = "untitled"
    stem = Path(name).stem
    suffix = Path(name).suffix
    if stem.upper() in WINDOWS_RESERVED_NAMES: stem = f"_{stem}"
    max_stem_len = max(20, max_length - len(suffix))
    if len(stem) > max_stem_len: stem = stem[:max_stem_len].rstrip(" ._")
    return f"{stem}{suffix}".strip(" .") or "untitled"

def unique_path(path: Path) -> Path:
    path = path.with_name(sanitize_filename(path.name))
    if not path.exists(): return path
    stem = path.stem
    suffix = path.suffix
    for i in range(1, 10000):
        candidate = path.with_name(f"{stem} ({i}){suffix}")
        if not candidate.exists(): return candidate
    raise EIASSDownloadError(f"중복 파일명을 처리할 수 없습니다: {path}")

def parse_content_disposition_filename(value: str) -> str:
    if not value: return ""
    # RFC 5987 filename* parameters are percent-encoded bytes.  The email
    # compatibility parser can expose them as a tuple-like string on some
    # Python versions, so decode this form explicitly before using the generic
    # MIME parser.
    extended_match = re.search(
        r"(?:^|;)\s*filename\*\s*=\s*(?:\"([^\"]*)\"|([^;]*))",
        value,
        flags=re.I,
    )
    if extended_match:
        raw_extended = (extended_match.group(1) or extended_match.group(2) or "").strip()
        charset, separator, encoded = raw_extended.partition("''")
        try:
            if separator:
                decoded = urllib.parse.unquote_to_bytes(encoded).decode(
                    charset or "utf-8", errors="replace"
                )
            else:
                decoded = urllib.parse.unquote(raw_extended)
            decoded = decode_filename_text(decoded)
            if decoded:
                return decoded
        except (LookupError, UnicodeError, ValueError):
            pass
    try:
        msg: Message = Parser().parsestr(f"Content-Disposition: {value}\n\n")
        filename = msg.get_param("filename*", header="content-disposition")
        if filename:
            if isinstance(filename, tuple):
                charset, _lang, encoded = filename
                return decode_filename_text(encoded.encode("latin-1", errors="ignore").decode(charset or "utf-8", errors="ignore"))
            return decode_filename_text(str(filename))
        filename = msg.get_param("filename", header="content-disposition")
        if filename: return decode_filename_text(str(filename))
    except Exception:
        pass
    m = re.search(r"filename\*?=(?:UTF-8''|\")?([^\";]+)", value, flags=re.I)
    if m: return decode_filename_text(m.group(1).strip().strip('"'))
    return ""

def guess_extension_from_content(header: bytes, content_type: str, fallback_name: str = "") -> str:
    suffix = Path(fallback_name).suffix.lower()
    if suffix and 1 < len(suffix) <= 10: return suffix
    header = header or b""
    ct = (content_type or "").lower()
    if header.startswith(b"%PDF") or "application/pdf" in ct: return ".pdf"
    if header.startswith(b"PK\x03\x04"): return ".zip"
    if header.startswith(b"\xd0\xcf\x11\xe0"): return ".hwp"
    guessed = mimetypes.guess_extension(ct.split(";")[0].strip()) if ct else ""
    return guessed or ""

def looks_like_html(header: bytes, content_type: str) -> bool:
    ct = (content_type or "").lower()
    raw = header or b""
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    stripped = raw.lstrip().lower()
    return (
        "text/html" in ct
        or stripped.startswith(b"<!doctype html")
        or stripped.startswith(b"<html")
        or stripped.startswith(b"<script")
        or stripped.startswith(b"<head")
        or stripped.startswith(b"<body")
        or stripped.startswith(b"<!--")
        or b"alert(" in stripped[:64]
    )

@lru_cache(maxsize=8192)
def decode_filename_text(value: str) -> str:
    if not value: return ""
    text_value = normalize_space(str(value)).strip().strip('"')
    if not text_value: return ""
    try: text_value = str(make_header(decode_header(text_value)))
    except Exception: pass
    for _ in range(3):
        if "%" not in text_value and "+" not in text_value: break
        decoded = urllib.parse.unquote_plus(text_value)
        if decoded == text_value: break
        text_value = decoded
    if any(marker in text_value for marker in ("Ã", "Â", "ì", "í", "ë", "ê", "ë")):
        try:
            repaired = text_value.encode("latin-1", errors="ignore").decode("utf-8", errors="ignore")
            if repaired and len(repaired) >= max(2, len(text_value) // 3): text_value = repaired
        except Exception: pass
    return normalize_space(text_value).strip().strip('"')

def is_unhelpful_filename(name: str) -> bool:
    name = normalize_space(name)
    if not name: return True
    lower = name.lower()
    stem = Path(name).stem.lower()
    if lower in {"download", "file", "pdf", "첨부", "첨부문서", "다운로드", "원문", "보기"}: return True
    if stem.startswith("file_seq_") or stem.startswith("fileseq_"): return True
    if re.fullmatch(r"[0-9_\- .]+", stem or ""): return True
    return False

@lru_cache(maxsize=4096)
def canonicalize_doc_headword(raw_value: str) -> str:
    raw_value = decode_filename_text(raw_value)
    if not raw_value:
        return ""
    value = raw_value.strip()
    value = re.sub(r"^[\[\]【】\(\)（）{}<>〈〉《》\s]+|[\[\]【】\(\)（）{}<>〈〉《》\s]+$", "", value)
    compact = re.sub(r"[\s_\-]+", "", value)
    m = re.fullmatch(r"보완(\d+)차", compact)
    if m:
        return f"보완 {int(m.group(1))}차"
    return DOC_STATIC_HEADWORDS.get(compact, value)


@lru_cache(maxsize=4096)
def detect_doc_headword(title: str) -> str:
    title = decode_filename_text(title)
    if not title:
        return DOC_FILTER_NONE
    working = re.sub(r"^\s*\[[^\]]{1,20}\]\s*", "", title).strip()
    bracket_match = re.match(
        r"^\s*[\(（\[【{〈《]\s*([^\)）\]】}〉》]{1,30})\s*[\)）\]】}〉》]",
        working,
    )
    if bracket_match:
        canonical = canonicalize_doc_headword(bracket_match.group(1))
        if canonical:
            return canonical
    direct_patterns = [
        r"^(변경협의본안)", r"^(변경협의보완)", r"^(변경협의초안)",
        r"^(재보완)", r"^(초안)", r"^(본안)",
        r"^(보완\s*\d+\s*차)", r"^(보완)\b",
    ]
    for pattern in direct_patterns:
        m = re.match(pattern, working)
        if m:
            canonical = canonicalize_doc_headword(m.group(1))
            if canonical:
                return canonical
    return DOC_FILTER_NONE


def doc_headword_sort_key(value: str) -> Tuple[int, str]:
    if value == DOC_FILTER_NONE:
        return (900, value)
    if value in DOC_HEADWORD_ORDER:
        return (DOC_HEADWORD_ORDER.index(value), value)
    m = re.fullmatch(r"보완\s*(\d+)차", value)
    if m:
        return (100 + int(m.group(1)), value)
    return (500, value)


def classify_attachment(attachment: Attachment) -> str:
    headword = detect_doc_headword(attachment.title)
    if headword != DOC_FILTER_NONE:
        return headword
    category = canonicalize_doc_headword(attachment.category)
    if category and category != "첨부문서":
        return category
    return DOC_FILTER_NONE


# EIASS 상세화면에는 평가서 원문 외에도 작성자 정보, 초안공람, 결정내용공개,
# 주민의견수렴 자료가 같은 HTML에 존재한다. 아래 함수들은 원문정보 영역의
# 실제 평가 단계만 허용하기 위한 엄격한 분류 규칙이다. 최초 원본의 4개 분류
# 함수는 호환성 검증을 위해 그대로 보존하고, 화면/파서에서는 이 규칙을 사용한다.
_ORIGINAL_STAGE_SIMPLE = {
    "초안": "초안",
    "초안원문": "초안",
    "초안평가서": "초안",
    "평가서초안": "초안",
    "평가서초안원문": "초안",
    "초안보고서": "초안",
    "초안보고서원문": "초안",
    "검토서초안": "초안",
    "기평초안": "초안",
    "기후변화초안": "초안",
    "본안": "본안",
    "본안원문": "본안",
    "본안평가서": "본안",
    "평가서본안": "본안",
    "평가서본안원문": "본안",
    "본안보고서": "본안",
    "본안보고서원문": "본안",
    "평가서원문": "본안",
    "보고서원문": "본안",
    "본협의": "본안",
    "본협의평가서": "본안",
    "본협의원문": "본안",
    "검토서본안": "본안",
    "기평본안": "본안",
    "기후변화본안": "본안",
    "보완": "보완",
    "보완원문": "보완",
    "보완평가서": "보완",
    "보완보고서": "보완",
    "보완서": "보완",
    "보완서원문": "보완",
    "재보완": "재보완",
    "재보완원문": "재보완",
    "재보완평가서": "재보완",
    "재보완서": "재보완",
    "재협의": "재협의",
    "재협의평가서": "재협의",
    "재협의본안": "재협의",
    "재협의초안": "재협의",
    "재협의보완": "재협의",
    "재협의원문": "재협의",
    "변경협의": "변경본안",
    "변경협의원문": "변경본안",
    "변경협의초안": "변경초안",
    "변경초안": "변경초안",
    "협의의견": "협의의견",
    "협의내용": "협의의견",
    "협의의견서": "협의의견",
    "사후환경영향조사": "사후환경영향조사",
    "사후환경영향조사서": "사후환경영향조사",
    "사후환경영향조사원문": "사후환경영향조사",
    "사전환경성검토": "사전환경성검토서",
    "사전환경성검토서": "사전환경성검토서",
    "사전환경성검토원문": "사전환경성검토서",
    "약식평가": "약식평가서",
    "약식평가서": "약식평가서",
    "약식평가원문": "약식평가서",
}


@lru_cache(maxsize=4096)
def canonicalize_original_document_stage(raw_value: str) -> str:
    """EIASS 원문정보에서 허용되는 평가서 단계명만 정규화한다.

    작성자정보·초안공람·결정내용공개·주민의견수렴 같은 페이지 섹션명은
    빈 문자열을 반환하므로 원문 문서 목록에 들어오지 않는다.
    """
    value = decode_filename_text(raw_value)
    if not value:
        return ""
    value = normalize_space(value)
    value = re.sub(r"^[■●▪▶◆\s]+", "", value)
    value = value.replace("원문정보", "").strip()
    # EIASS 접근성 텍스트는 "본안 평가서 표 - ..." 또는
    # "협의의견(변경1차) 표"처럼 표 설명을 단계명 뒤에 붙인다.
    value = re.sub(r"\s*(?:평가서|보고서|협의의견)?\s*표(?:\s*-.*)?$", "", value).strip()
    value = re.sub(r"^[\[【({（〈《]+|[\]】)}）〉》]+$", "", value).strip()
    compact = re.sub(r"[\s_\-·ㆍ]+", "", value)
    compact = compact.replace("(", "").replace(")", "").replace("（", "").replace("）", "")

    if compact in _ORIGINAL_STAGE_SIMPLE:
        return _ORIGINAL_STAGE_SIMPLE[compact]

    match = re.fullmatch(r"보완(?:평가서|보고서|서|원문)?(\d+)차?", compact)
    if match:
        return f"보완 {int(match.group(1))}차"
    match = re.fullmatch(r"(\d+)차보완(?:평가서|보고서|서|원문)?", compact)
    if match:
        return f"보완 {int(match.group(1))}차"

    match = re.fullmatch(r"재보완(?:평가서|보고서|서|원문)?(\d+)차?", compact)
    if match:
        return f"재보완 {int(match.group(1))}차"
    match = re.fullmatch(r"(\d+)차재보완(?:평가서|보고서|서|원문)?", compact)
    if match:
        return f"재보완 {int(match.group(1))}차"

    match = re.fullmatch(r"(?:변경협의|변경)(?:평가서|보고서|원문)?(?:본안)?(\d+)차?", compact)
    if match:
        return f"변경본안 {int(match.group(1))}차"
    match = re.fullmatch(r"(\d+)차(?:변경협의|변경)(?:평가서|보고서|원문)?(?:본안)?", compact)
    if match:
        return f"변경본안 {int(match.group(1))}차"
    if compact in {"변경협의본안", "변경본안"}:
        return "변경본안"

    match = re.fullmatch(r"(?:변경협의|변경)(?:평가서|보고서|서|원문)?보완(\d+)차?", compact)
    if match:
        return f"변경보완 {int(match.group(1))}차"
    match = re.fullmatch(r"(\d+)차(?:변경협의|변경)(?:평가서|보고서|서|원문)?보완", compact)
    if match:
        return f"변경보완 {int(match.group(1))}차"
    if compact in {"변경협의보완", "변경보완"}:
        return "변경보완"

    match = re.fullmatch(r"협의의견변경(\d+)차?", compact)
    if match:
        return f"협의의견(변경 {int(match.group(1))}차)"
    match = re.fullmatch(r"(\d+)차(?:변경협의|변경)협의의견", compact)
    if match:
        return f"협의의견(변경 {int(match.group(1))}차)"

    # 원문 섹션의 하위 행명은 평가 단계가 아니다. 외부 분류로 노출하지 않는다.
    if compact in {"평가서", "보고서", "검토서", "보완의견", "검토의견", "첨부문서"}:
        return ""
    return ""


@lru_cache(maxsize=4096)
def detect_original_document_stage(title: str) -> str:
    """파일명 맨 앞에 명시된 평가 단계만 엄격하게 감지한다."""
    title = decode_filename_text(title)
    if not title:
        return DOC_FILTER_NONE
    working = normalize_space(title)

    # 사업코드 형태의 대괄호 접두사는 제거하되 [초안] 같은 단계 표시는 보존한다.
    code_prefix = re.match(r"^\s*\[([A-Z0-9_-]{4,30})\]\s*", working, flags=re.I)
    if code_prefix and not canonicalize_original_document_stage(code_prefix.group(1)):
        working = working[code_prefix.end():].strip()

    bracket = re.match(r"^\s*[\(（\[【{〈《]\s*([^\)）\]】}〉》]{1,40})\s*[\)）\]】}〉》]", working)
    if bracket:
        inner = bracket.group(1).strip()
        compact_inner = re.sub(r"[\s_\-·ㆍ]+", "", inner)
        if compact_inner in {"평가서", "보고서"}:
            return "본안"
        if compact_inner in {"보완", "보완서"}:
            return "보완"
        stage = canonicalize_original_document_stage(inner)
        if stage:
            return stage

    # 파일명 앞부분만 검사한다. 본문 중 '주민의견수렴', '보완요청' 등은 단계가 아니다.
    prefix = re.split(r"[.:：/\\]", working, maxsplit=1)[0][:60]
    candidates = [
        r"^(초안(?:\s*원문|\s*평가서|\s*보고서)?|본안(?:\s*원문|\s*평가서|\s*보고서)?|평가서\s*원문|보고서\s*원문)(?=$|[\s_\-.(（])",
        r"^(보완\s*\(?\s*\d+\s*차?\s*\)?|(?:\d+\s*차\s*)?보완(?:서|\s*원문)?)(?=$|[\s_\-.(（])",
        r"^(재보완(?:\s*\(?\s*\d+\s*차?\s*\)?)?|(?:\d+\s*차\s*)?재보완(?:서|\s*원문)?)(?=$|[\s_\-.(（])",
        r"^((?:변경협의|변경)\s*(?:본안|보완|초안)?\s*\d*\s*차?|(?:\d+\s*차\s*)(?:변경협의|변경)\s*(?:본안|보완)?)(?=$|[\s_\-.(（])",
        r"^(재협의(?:\s*(?:본안|초안|보완|평가서|원문))?)(?=$|[\s_\-.(（])",
        r"^(협의의견(?:\s*\(\s*변경\s*\d+\s*차?\s*\))?)(?=$|[\s_\-.(（])",
    ]
    for pattern in candidates:
        match = re.match(pattern, prefix)
        if match:
            stage = canonicalize_original_document_stage(match.group(1))
            if stage:
                return stage
    return DOC_FILTER_NONE


def classify_original_attachment(attachment: Attachment) -> str:
    """원문 목록 표시용 분류. 임의의 페이지 섹션명은 절대 노출하지 않는다."""
    stage = detect_original_document_stage(attachment.title)
    if stage != DOC_FILTER_NONE:
        return stage
    stage = canonicalize_original_document_stage(attachment.category)
    return stage or DOC_FILTER_NONE


def original_document_stage_sort_key(value: str) -> Tuple[int, int, str]:
    base_order = {
        "초안": 0, "본안": 10, "보완": 19, "재보완": 30,
        "변경초안": 38, "변경본안": 40, "변경보완": 50,
        "재협의": 55,
        "사후환경영향조사": 60, "사전환경성검토서": 70, "약식평가서": 80,
        "협의의견": 90,
    }
    if value == DOC_FILTER_NONE:
        return (999, 0, value)
    number = 0
    match = re.search(r"(\d+)차", value)
    if match:
        number = int(match.group(1))
    if value.startswith("보완 "):
        return (20, number, value)
    if value.startswith("재보완 "):
        return (30, number, value)
    if value.startswith("변경본안"):
        return (40, number, value)
    if value.startswith("변경보완"):
        return (50, number, value)
    if value.startswith("협의의견(변경"):
        return (91, number, value)
    return (base_order.get(value, 500), number, value)


def build_document_download_name(attachment: Attachment, content_disposition: str, header: bytes, content_type: str) -> str:
    content_name = decode_filename_text(parse_content_disposition_filename(content_disposition))
    title_name = decode_filename_text(attachment.title)
    candidates = [title_name, content_name, f"FILE_SEQ_{attachment.seq}"]
    suggested_name = ""
    for candidate in candidates:
        candidate = normalize_space(candidate)
        if candidate and not is_unhelpful_filename(candidate):
            suggested_name = candidate
            break
    if not suggested_name: suggested_name = f"FILE_SEQ_{attachment.seq}"
    suggested_name = decode_filename_text(suggested_name)
    suggested_name = re.sub(r"_?FILESEQ_?\d+", "", suggested_name, flags=re.I).strip(" ._-")
    actual_ext = guess_extension_from_content(header, content_type, suggested_name) or attachment.ext_guess or Path(content_name).suffix or Path(title_name).suffix or ".bin"
    suffix = Path(suggested_name).suffix.lower()
    if not suffix: suggested_name = f"{suggested_name}{actual_ext}"
    elif actual_ext == ".pdf" and suffix != ".pdf": suggested_name = f"{Path(suggested_name).stem}.pdf"
    return sanitize_filename(suggested_name, max_length=180)

def open_folder_path(path: str | Path) -> None:
    folder = Path(path)
    try:
        if not folder.exists(): return
        if sys.platform.startswith("win"): os.startfile(str(folder))
        elif sys.platform == "darwin": subprocess.Popen(["open", str(folder)])
        else: subprocess.Popen(["xdg-open", str(folder)])
    except Exception as exc: LOGGER.warning("폴더 열기 실패: %s", exc)

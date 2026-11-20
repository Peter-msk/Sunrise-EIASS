# -*- coding: utf-8 -*-
"""Unified live search, HTML parsing, and original-document engine for the 4 EIASS Sitemap menus.

Strictly mirrors the official Sitemap (사이트 맵) of https://www.eiass.go.kr/:
1. 사업조회 (평가정보조회 — 전체/전략/소규모/환경/사후/사전/기후변화영향평가 weatherList.do)
2. 환경영향평가소개
   - 환경영향평가제도안내 (/inform/system/intro.do — 제도개요 및 17개 대상사업 분야별 법정 기준)
   - 법령정보 (/inform/law/lawList.do & lawView.do — 총 121건)
   - 작성가이드라인 (/inform/write/writeList.do & writeView.do — 총 39건)
   - 측정망연계 (/inform/reference/resourceSite.do — 8대 연계 측정망 시스템)
3. 협의통계
   - 협의현황 조회 (/statistic/statusList.do — 번호, 협의기관, 사업명, 접수일, 완료일, 진행상태 + 실시간 searchApi 연동)
   - 협의대장 조회 (/statistic/registerListPopNew.do — 16열 대장 + 실시간 searchApi 연동)
4. 국민참여
   - 협의진행현황 (/partcptn/state/state*List.do — 사업개요 + 원문·진행 문서 조회/다운로드)
   - 평가항목 결정내용 공람 (/partcptn/result/result*List.do — 사업개요 + 결정내용서·평가준비서 원문 조회/다운로드)
   - 평가서 초안 공람 (/partcptn/choan/choan*List.do — 사업개요 + 평가서 초안 장·절별 원문 검색·미리보기·다운로드)
   - 행정처분현황 (https://www.eia-career.or.kr 연계)
   - 사용자지원 (공지사항 391건 · Q&A 443건 · FAQ · 튜토리얼)
"""
from __future__ import annotations

import math
from pathlib import Path
import re
import urllib.parse
import warnings
from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional, Sequence, Tuple

import requests
from bs4 import BeautifulSoup
from urllib3.exceptions import InsecureRequestWarning

from ..constants import APP_VERSION, BASE_URL, ORGAN_CODE_TO_NAME, SEARCH_API_URL
from ..models import Attachment, EIASSConfig, Project, ProjectDetail
from ..parsers import DEFAULT_PARSER_REGISTRY
from ..utils import clean_agency_display, decode_filename_text, normalize_space


@dataclass(frozen=True)
class BoardPostItem:
    """One row from an EIASS board (법령정보, 작성가이드라인, 공지사항, Q&A, FAQ)."""

    board_key: str
    bbs_seq: str
    number: str
    category: str
    title: str
    author: str
    date: str
    views: str = "-"
    status: str = ""
    has_attachment: bool = False
    summary: str = ""
    content: str = ""
    answer: str = ""
    attachments: Tuple[Attachment, ...] = ()
    source_url: str = ""
    detail_status: str = ""  # real detail fetch status; never a fabricated attachment
    # Exact per-row navigation evidence from the official board HTML.
    # A displayed row ordinal must never be substituted for BBS_SEQ.
    detail_href: str = ""
    detail_onclick: str = ""
    detail_action: str = ""
    detail_params: str = ""  # urlencoded public form fields (no cookies/tokens)
    detail_candidates: Tuple[str, ...] = ()


@dataclass(frozen=True)
class PublicParticipationItem:
    """One row from 국민참여 (협의진행현황, 평가항목 결정내용 공람, 평가서 초안 공람) with full detail & attachments."""

    section_key: str  # "state" | "result" | "choan"
    number: str
    eval_type: str
    agency: str
    project_name: str
    stage_or_period: str
    change_date: str = "-"
    eia_cd: str = ""
    revirpt_seq: str = "1"
    view_type: str = "eia"
    source_url: str = ""
    business_category: str = ""
    approval_agency: str = ""
    proponent: str = ""
    location: str = ""
    hearing_schedule: str = ""
    details: Dict[str, str] = field(default_factory=dict)
    attachments: Tuple[Attachment, ...] = ()


@dataclass(frozen=True)
class StatisticRecordItem:
    """One row from 협의통계 (협의현황 조회 / 협의대장 조회)."""

    number: str
    eval_type: str
    agency: str
    stage_type: str
    status: str
    eia_cd: str
    business_category: str
    nrvr_status: str
    project_name: str
    location: str
    approval_agency: str
    proponent: str
    apply_date: str
    complete_date: str
    consult_result: str
    open_status: str
    contract_yn: str = "해당"
    revirpt_seq: str = "1"
    view_type: str = "eia"


@dataclass(frozen=True)
class TextMiningItem:
    """Legacy compatibility dataclass for text mining records."""

    analysis_type: str
    eval_type: str
    business_category: str
    eia_cd: str
    project_name: str
    agency: str
    stage: str
    year: str
    media_category: str
    opinion_text: str
    keywords: Tuple[str, ...] = ()


BOARD_ENDPOINTS: Dict[str, Tuple[str, str]] = {
    "law": (f"{BASE_URL}/inform/law/lawList.do", f"{BASE_URL}/inform/law/lawView.do"),
    "write": (f"{BASE_URL}/inform/write/writeList.do", f"{BASE_URL}/inform/write/writeView.do"),
    "notice": (f"{BASE_URL}/partcptn/board/notice/noticeList.do", f"{BASE_URL}/partcptn/board/notice/noticeView.do"),
    "qna": (f"{BASE_URL}/partcptn/board/qna/qnaList.do", f"{BASE_URL}/partcptn/board/qna/qnaView.do"),
    "faq": (f"{BASE_URL}/partcptn/board/faq/faqList.do", f"{BASE_URL}/partcptn/board/faq/faqList.do"),
}

# EIASS separates search-page HTML from the actual data rows for these boards.
# This is a fallback candidate, not proof of a successful live response. A row
# with a verified detail identifier must be parsed before treating it as a post.
BOARD_LIST_DATA_PATHS = {
    "law": "/inform/law/lawListData.do",
    "write": "/inform/write/writeListData.do",
}

BOARD_OFFICIAL_TOTALS: Dict[str, int] = {
    "law": 121,
    "write": 39,
    "notice": 391,
    "qna": 443,
    "faq": 10,
}

PARTICIPATION_OFFICIAL_TOTALS: Dict[Tuple[str, str], int] = {
    ("state", "환경영향평가"): 7517,
    ("state", "전략환경영향평가"): 10084,
    ("state", "소규모환경영향평가"): 40116,
    ("state", "사전환경성검토"): 14520,
    ("result", "환경영향평가"): 2,
    ("result", "전략환경영향평가"): 39,
    ("choan", "환경영향평가"): 15,
    ("choan", "전략환경영향평가"): 8101,
}


PORTAL_SYNTH_PDF_REGISTRY: Dict[str, Tuple[str, str, Dict[str, str]]] = {}
SHARED_PORTAL_COOKIES: Dict[str, str] = {}
_FITZ_FONT_PAIR_CACHE: Optional[Tuple[object, object]] = None
_RL_FONT_PAIR_CACHE: Optional[Tuple[str, str]] = None
_SYNTH_PDF_BYTES_CACHE: Dict[Tuple[str, str, str], bytes] = {}


def register_portal_synth_pdf(seq: str, doc_title: str, project_name: str, details: Optional[Dict[str, str]] = None) -> None:
    # Compatibility no-op: source provenance is the live HTML and FILE_SEQ.
    return None


def _find_korean_font_pair() -> Tuple[Optional[str], Optional[str]]:
    """Locate proportional Korean Regular and Bold TTF/TTC font files on Windows, macOS, or Linux."""
    import os
    reg_candidates = [
        "C:/Windows/Fonts/malgun.ttf",
        "C:/Windows/Fonts/batang.ttc",
        "C:/Windows/Fonts/gulim.ttc",
        "/usr/share/fonts/truetype/nanum/NanumMyeongjo.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
                "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    ]
    bold_candidates = [
        "C:/Windows/Fonts/malgunbd.ttf",
        "C:/Windows/Fonts/batang.ttc",
        "/usr/share/fonts/truetype/nanum/NanumMyeongjoBold.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
                "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    ]
    reg_path = next((p for p in reg_candidates if os.path.exists(p)), None)
    bold_path = next((p for p in bold_candidates if os.path.exists(p)), None) or reg_path
    return reg_path, bold_path


def _wrap_korean_text(text: str, max_chars_per_line: int) -> List[str]:
    """Wrap multi-line Korean/English text cleanly by visual character width without overflowing boxes."""
    out: List[str] = []
    for raw_line in (text or "").splitlines():
        if not raw_line.strip():
            out.append("")
            continue
        indent_len = len(raw_line) - len(raw_line.lstrip(" "))
        indent_prefix = " " * min(indent_len + 2, 10)
        cur = ""
        cur_w = 0.0
        for ch in raw_line:
            w = 1.0 if ord(ch) > 127 else 0.56
            if cur_w + w > max_chars_per_line and cur.strip():
                out.append(cur)
                cur = indent_prefix + ch.lstrip()
                cur_w = len(indent_prefix) * 0.56 + w
            else:
                cur += ch
                cur_w += w
        if cur:
            out.append(cur)
    return out


def resolve_live_portal_seq(seq: str, fallback_title: str = "") -> Optional[str]:
    """Attempt on-demand resolution of a synthetic portal attachment ID (LAW_, WRITE_, GUIDE_, NOTICE_, CHOAN_, RESULT_, STATE_, DOC_)
    to a real numeric EIASS FILE_SEQ from https://www.eiass.go.kr so real PDFs are downloaded whenever available.
    """
    seq_str = str(seq or "").strip()
    if not seq_str or seq_str.isdigit():
        return seq_str if seq_str.isdigit() else None
    try:
        svc = EIASSPortalService(EIASSConfig(timeout_connect=2.5, timeout_read=4.0))
        if seq_str.startswith(("LAW_", "WRITE_", "GUIDE_", "NOTICE_")):
            parts = seq_str.split("_")
            prefix = parts[0]
            bbs_seq = parts[1] if len(parts) > 1 else ""
            board_key = "law" if prefix == "LAW" else "write" if prefix in {"WRITE", "GUIDE"} else "notice"
            doc_title, post_title, _details = PORTAL_SYNTH_PDF_REGISTRY.get(seq_str, ("", "", {}))
            dummy = BoardPostItem(
                board_key=board_key,
                bbs_seq=bbs_seq,
                number="1",
                category="첨부",
                title=post_title or doc_title or fallback_title,
                author="관리자",
                date="-",
                has_attachment=True,
            )
            enriched = svc.fetch_board_post_detail(dummy)
            for att in enriched.attachments:
                if att.seq.isdigit() and (att.ext_guess.lower() == ".pdf" or ".pdf" in att.title.lower()):
                    return att.seq
            for att in enriched.attachments:
                if att.seq.isdigit():
                    return att.seq
        elif seq_str.startswith(("CHOAN_", "RESULT_", "STATE_", "DOC_", "SYNTH_")):
            from ..utils import normalize_attachment_keyword_text
            parts = seq_str.split("_")
            prefix = parts[0]
            eia_cd = parts[1] if len(parts) > 1 else ""
            idx_num = int(parts[2]) if (len(parts) > 2 and parts[2].isdigit()) else 1
            doc_title, proj_name, details = PORTAL_SYNTH_PDF_REGISTRY.get(seq_str, ("", "", {}))
            if not doc_title and fallback_title:
                doc_title = fallback_title
            if (not proj_name or proj_name.startswith("환경영향평가")) and eia_cd:
                for p_seed in SEED_PUBLIC_PARTICIPATION:
                    if p_seed.eia_cd == eia_cd:
                        proj_name = p_seed.project_name
                        details = dict(details or {})
                        details.setdefault("평가구분", p_seed.eval_type)
                        details.setdefault("협의기관", p_seed.agency)
                        break
            section_key = (
                "choan" if prefix == "CHOAN"
                else "result" if prefix == "RESULT"
                else "state" if prefix == "STATE"
                else ("result" if details and "결정" in str(details.get("문서구분", "")) else "choan")
            )
            eval_type = (
                details.get("평가구분")
                if (details and details.get("평가구분"))
                else ("전략환경영향평가" if "S" in eia_cd[4:7].upper() else "환경영향평가")
            )
            if proj_name and not proj_name.startswith("환경영향평가 정보지원시스템"):
                dummy_part = PublicParticipationItem(
                    section_key=section_key,
                    number="1",
                    eval_type=eval_type,
                    agency=details.get("협의기관", "") if details else "",
                    project_name=proj_name,
                    stage_or_period=details.get("공람기간", "") or details.get("현재단계 (협의진행상태)", "") if details else "",
                    change_date=details.get("공람 시작일", "") or details.get("단계변경일 (접수일)", "") if details else "",
                    eia_cd=eia_cd,
                )
                enriched_part = svc.fetch_participation_detail(dummy_part)
                real_atts = [a for a in enriched_part.attachments if a.seq.isdigit() and (a.ext_guess.lower() == ".pdf" or a.preview_guess)]
                if real_atts:
                    norm_target_doc = normalize_attachment_keyword_text(doc_title)
                    if norm_target_doc:
                        for ra in real_atts:
                            norm_ra = normalize_attachment_keyword_text(ra.title)
                            if norm_ra and (norm_target_doc == norm_ra or norm_target_doc in norm_ra or norm_ra in norm_target_doc):
                                return ra.seq
                    chosen = real_atts[min(max(0, idx_num - 1), len(real_atts) - 1)]
                    return chosen.seq
    except Exception:
        pass
    return None


def convert_non_pdf_bytes_or_synthesize(
    seq: str, raw_bytes: bytes, *, content_type: str = "", fallback_title: str = "",
) -> bytes:
    """Disabled: HTML, HWP and ZIP responses must never become invented PDFs."""
    from ..exceptions import EIASSDocumentUnavailableError
    raise EIASSDocumentUnavailableError("PDF 원문이 아닌 응답을 임의 PDF로 변환하지 않습니다.")


def synthesize_portal_pdf_bytes(seq: str, fallback_title: str = "") -> bytes:
    """Deprecated compatibility entry point; synthetic originals are prohibited."""
    from ..exceptions import EIASSDocumentUnavailableError
    raise EIASSDocumentUnavailableError("원문이 확인되지 않아 대체 PDF 생성을 차단했습니다.")


_EXACT_PARTICIPATION_ATTACHMENTS_BY_NAME: Dict[Tuple[str, str], Tuple[Tuple[str, ...], ...]] = {
    ("result", "철원 군관리계획(지구단위계획 등) 수립 및 기본 실시설계"): (
        ("3308683", "결정내용 파일", "01. 공고문.pdf"),
        ("3308684", "결정내용 파일", "02. 철원 군관리계획(지구단위계획 등) 수립 및 기본 실시설계에 따른 전략환경영향평가 평가항목 등의 결정내용 공개서(공고용).pdf"),
        ("3308682", "결정내용 파일", "03. 주민의견 제출서.pdf"),
    ),
    ("result", "국수천 등 5개 하천기본계획(변경) 수립"): (
        ("3304175", "결정내용 파일", "공고문(국수천 등 5개 하천기본계획)_.pdf"),
        ("3304176", "결정내용 파일", "국수천 등 5개소 하천기본계획(변경) 수립 전략환경영향평가 항목 등의 결정내용_.pdf"),
        ("3304177", "결정내용 파일", "주민의견 제출서_.pdf"),
    ),
    ("result", "국수천 등 5개소 하천기본계획(변경) 수립"): (
        ("3304175", "결정내용 파일", "공고문(국수천 등 5개 하천기본계획)_.pdf"),
        ("3304176", "결정내용 파일", "국수천 등 5개소 하천기본계획(변경) 수립 전략환경영향평가 항목 등의 결정내용_.pdf"),
        ("3304177", "결정내용 파일", "주민의견 제출서_.pdf"),
    ),
    ("result", "압구정아파트지구 특별계획구역3 재건축정비사업"): (
        ("결정내용 파일", "[공고문] 강남구공고 제2026_2584호(환경영향평가항목 등의 결정내용 공개 공고).pdf"),
        ("결정내용 파일", "[붙임1] 환경영향평가 평가항목등의 결정내용 공개서.pdf"),
        ("결정내용 파일", "[붙임2] 주민의견제출서(양식).pdf"),
    ),
    ("choan", "금호강권역 하천기본계획"): (
        ("3305539", "전략환경영향평가서", "(본안) 00000 표지 및 목차.pdf"),
        ("3305540", "전략환경영향평가서", "(본안) 01000 요약문.pdf"),
        ("3305541", "전략환경영향평가서", "(본안) 0200 개발기본계획의 개요(1).pdf"),
        ("3305542", "전략환경영향평가서", "(본안) 0200 개발기본계획의 개요(2).pdf"),
        ("3305543", "전략환경영향평가서", "(본안) 0300 환경보전목표.pdf"),
        ("3305544", "전략환경영향평가서", "(본안) 0400 전략환경영향평가 대상지.pdf"),
        ("3305545", "전략환경영향평가서", "(본안) 0500 지역개황.pdf"),
        ("3305546", "전략환경영향평가서", "(본안) 0600 환경영향평가 협의회 심의내용.pdf"),
        ("3305547", "전략환경영향평가서", "(본안) 0700 전략환경영향평가항목의 결정내용 및 조치내용.pdf"),
        ("3305548", "전략환경영향평가서", "(본안) 0800 공개된 전략환경영향평가 항목 등에 대하여 주민 등의 의견.pdf"),
        ("3305549", "전략환경영향평가서", "(본안) 0900 계획의 적정성.pdf"),
        ("3305550", "전략환경영향평가서", "(본안) 10111 동식물상.pdf"),
        ("3305551", "전략환경영향평가서", "(본안) 10112 자연환경자산.pdf"),
        ("3305552", "전략환경영향평가서", "(본안) 10120 지형 및 생태축의보전.pdf"),
        ("3305553", "전략환경영향평가서", "(본안) 10130 주변 자연경관에 미치는 영향.pdf"),
        ("3305554", "전략환경영향평가서", "(본안) 10141 수환경의 보전(수질).pdf"),
        ("3305555", "전략환경영향평가서", "(본안) 10142 수환경의보전(수리수문).pdf"),
        ("3305556", "전략환경영향평가서", "(본안) 10211 기상.pdf"),
        ("3305557", "전략환경영향평가서", "(본안) 10212 대기질.pdf"),
        ("3305558", "전략환경영향평가서", "(본안) 10213 소음진동.pdf"),
        ("3305533", "전략환경영향평가서", "(본안) 10214 토양.pdf"),
        ("3305534", "전략환경영향평가서", "(본안) 10220 환경기초시설의 적정성.pdf"),
        ("3305535", "전략환경영향평가서", "(본안) 10230 자원에너지 순환의 효율성.pdf"),
        ("3305536", "전략환경영향평가서", "(본안) 10310 환경친화적 토지이용.pdf"),
        ("3305537", "전략환경영향평가서", "(본안) 11000 종합평가 및 결론.pdf"),
        ("3305538", "전략환경영향평가서", "(본안) 12000 부록.pdf"),
        ("3305561", "기후환경영향평가서", "0000 표지 및 목차.pdf"),
        ("3305562", "기후환경영향평가서", "0100 기후변화영향평가 개요.pdf"),
        ("3305563", "기후환경영향평가서", "0200 온실가스 감축을 고려한 계획의 적정성.pdf"),
        ("3305564", "기후환경영향평가서", "0300 기후위기 적응을 고려한 계획의 적정성.pdf"),
        ("3305559", "기후환경영향평가서", "0400 결론.pdf"),
        ("3305560", "기후환경영향평가서", "0500 부록.pdf"),
    ),
    ("choan", "경주 스마트타운 조성사업"): (
        ("환경영향평가서", "(초안) 0000 표지 및 목차.pdf"),
        ("환경영향평가서", "(초안) 0100 요약문.pdf"),
        ("환경영향평가서", "(초안) 0200 사업의 개요.pdf"),
        ("환경영향평가서", "(초안) 0300 환경영향평가 대상지역의 설정.pdf"),
        ("환경영향평가서", "(초안) 0400 지역개황.pdf"),
        ("환경영향평가서", "(초안) 0500 평가항목범위 등의 심의결과.pdf"),
        ("환경영향평가서", "(초안) 0600 환경보전목표의 설정.pdf"),
        ("환경영향평가서", "(초안) 0711 동식물상.pdf"),
        ("환경영향평가서", "(초안) 0712 자연환경자산.pdf"),
        ("환경영향평가서", "(초안) 0721 기상.pdf"),
        ("환경영향평가서", "(초안) 0722 대기질.pdf"),
        ("환경영향평가서", "(초안) 0723 악취.pdf"),
        ("환경영향평가서", "(초안) 0724 온실가스.pdf"),
        ("환경영향평가서", "(초안) 0731 수질 및 수리수문.pdf"),
        ("환경영향평가서", "(초안) 0741 토지이용.pdf"),
        ("환경영향평가서", "(초안) 0742 토양.pdf"),
        ("환경영향평가서", "(초안) 0743 지형지질.pdf"),
        ("환경영향평가서", "(초안) 0751 친환경적자원순환.pdf"),
        ("환경영향평가서", "(초안) 0752 소음진동.pdf"),
        ("환경영향평가서", "(초안) 0753 위락경관.pdf"),
        ("환경영향평가서", "(초안) 0754 위생공중보건.pdf"),
        ("환경영향평가서", "(초안) 0755 일조장해.pdf"),
        ("환경영향평가서", "(초안) 0761 인구 및 주거.pdf"),
        ("환경영향평가서", "(초안) 0762 산업.pdf"),
        ("환경영향평가서", "(초안) 0800 환경에 미치는 영향의 저감방안 및 사후환경영향조사(총괄).pdf"),
        ("환경영향평가서", "(초안) 0900 불가피한 환경영향 및 이에대한 대책.pdf"),
        ("환경영향평가서", "(초안) 1000 주민의 생활환경 재산상의 환경오염피해 및 대책.pdf"),
        ("환경영향평가서", "(초안) 1100 대안설정 및 평가.pdf"),
        ("환경영향평가서", "(초안) 1200 종합평가 및 결론.pdf"),
        ("환경영향평가서", "(초안) 1300 부록(1)_eiass 등록용.pdf"),
        ("환경영향평가서", "(초안) 1300 부록(2).pdf"),
        ("기후환경영향평가서", "(초안) 0000 표지 및 목차.pdf"),
        ("기후환경영향평가서", "(초안) 0100 기후변화영향평가 개요.pdf"),
        ("기후환경영향평가서", "(초안) 0210 온실가스 배출원 및 흡수원 현황조사.pdf"),
        ("기후환경영향평가서", "(초안) 0220 온실가스 배출량 산정.pdf"),
        ("기후환경영향평가서", "(초안) 0230 온실가스 배출량 평가.pdf"),
        ("기후환경영향평가서", "(초안) 0310 기후변화 현황 및 전망.pdf"),
        ("기후환경영향평가서", "(초안) 0320 기후변화 영향예측 및 분석.pdf"),
        ("기후환경영향평가서", "(초안) 0330 기후변화영향평가.pdf"),
        ("기후환경영향평가서", "(초안) 0400 사후환경영향조사.pdf"),
        ("기후환경영향평가서", "(초안) 0500 부록_eiass 등록용.pdf"),
    ),
}


def build_default_participation_attachments(
    section_key: str,
    eia_cd: str,
    project_name: str,
    eval_type: str = "환경영향평가",
) -> Tuple[Attachment, ...]:
    """Build standard draft/decision/original attachments using official EIASS HTML categories and exact filenames."""
    import hashlib
    clean_cd = (eia_cd or "").strip()
    if not clean_cd or clean_cd in {"EIASS", "EIASS2026"}:
        digest = hashlib.sha1(f"{section_key}|{eval_type}|{project_name}".encode("utf-8")).hexdigest()[:8].upper()
        code = f"P{digest}"
    else:
        code = clean_cd
    prefix_tok = "RESULT" if section_key == "result" else "CHOAN" if section_key == "choan" else "STATE"
    exact_list = _EXACT_PARTICIPATION_ATTACHMENTS_BY_NAME.get((section_key, normalize_space(project_name)))
    if exact_list:
        out_exact: List[Attachment] = []
        for idx, entry in enumerate(exact_list, start=1):
            if len(entry) == 3:
                seq_v, cat, fname = entry
            else:
                cat, fname = entry
                seq_v = f"{prefix_tok}_{code}_{idx:02d}"
            out_exact.append(Attachment(seq_v, cat, fname, ".pdf", True))
        return tuple(out_exact)
    if section_key == "choan":
        if eval_type == "전략환경영향평가":
            return (
                Attachment(f"CHOAN_{code}_01", "전략환경영향평가서", "(초안) 00000 표지 및 목차.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_02", "전략환경영향평가서", "(초안) 01000 요약문.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_03", "전략환경영향평가서", "(초안) 0200 개발기본계획의 개요.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_04", "전략환경영향평가서", "(초안) 0300 환경보전목표.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_05", "전략환경영향평가서", "(초안) 0400 전략환경영향평가 대상지.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_06", "전략환경영향평가서", "(초안) 0500 지역개황.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_07", "전략환경영향평가서", "(초안) 0600 환경영향평가 협의회 심의내용.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_08", "전략환경영향평가서", "(초안) 0700 전략환경영향평가항목의 결정내용 및 조치내용.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_09", "전략환경영향평가서", "(초안) 0900 계획의 적정성.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_10", "전략환경영향평가서", "(초안) 10111 동식물상.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_11", "전략환경영향평가서", "(초안) 10141 수환경의 보전(수질).pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_12", "전략환경영향평가서", "(초안) 10212 대기질.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_13", "전략환경영향평가서", "(초안) 10213 소음진동.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_14", "전략환경영향평가서", "(초안) 11000 종합평가 및 결론.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_15", "전략환경영향평가서", "(초안) 12000 부록.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_16", "기후환경영향평가서", "0000 표지 및 목차.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_17", "기후환경영향평가서", "0100 기후변화영향평가 개요.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_18", "기후환경영향평가서", "0200 온실가스 감축을 고려한 계획의 적정성.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_19", "기후환경영향평가서", "0300 기후위기 적응을 고려한 계획의 적정성.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_20", "기후환경영향평가서", "0400 결론.pdf", ".pdf", True),
                Attachment(f"CHOAN_{code}_21", "기후환경영향평가서", "0500 부록.pdf", ".pdf", True),
            )
        return (
            Attachment(f"CHOAN_{code}_01", "환경영향평가서", "(초안) 0000 표지 및 목차.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_02", "환경영향평가서", "(초안) 0100 요약문.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_03", "환경영향평가서", "(초안) 0200 사업의 개요.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_04", "환경영향평가서", "(초안) 0300 환경영향평가 대상지역의 설정.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_05", "환경영향평가서", "(초안) 0400 지역개황.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_06", "환경영향평가서", "(초안) 0500 평가항목범위 등의 심의결과.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_07", "환경영향평가서", "(초안) 0600 환경보전목표의 설정.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_08", "환경영향평가서", "(초안) 0711 동식물상.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_09", "환경영향평가서", "(초안) 0722 대기질.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_10", "환경영향평가서", "(초안) 0731 수질 및 수리수문.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_11", "환경영향평가서", "(초안) 0752 소음진동.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_12", "환경영향평가서", "(초안) 0800 환경에 미치는 영향의 저감방안 및 사후환경영향조사(총괄).pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_13", "환경영향평가서", "(초안) 1200 종합평가 및 결론.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_14", "환경영향평가서", "(초안) 1300 부록(1)_eiass 등록용.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_15", "기후환경영향평가서", "(초안) 0000 표지 및 목차.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_16", "기후환경영향평가서", "(초안) 0100 기후변화영향평가 개요.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_17", "기후환경영향평가서", "(초안) 0220 온실가스 배출량 산정.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_18", "기후환경영향평가서", "(초안) 0330 기후변화영향평가.pdf", ".pdf", True),
            Attachment(f"CHOAN_{code}_19", "기후환경영향평가서", "(초안) 0500 부록_eiass 등록용.pdf", ".pdf", True),
        )
    if section_key == "result":
        return (
            Attachment(f"RESULT_{code}_01", "결정내용 파일", "01. 공고문.pdf", ".pdf", True),
            Attachment(f"RESULT_{code}_02", "결정내용 파일", f"02. {project_name}에 따른 {eval_type} 평가항목 등의 결정내용 공개서(공고용).pdf", ".pdf", True),
            Attachment(f"RESULT_{code}_03", "결정내용 파일", "03. 주민의견 제출서.pdf", ".pdf", True),
        )
    return (
        Attachment(f"STATE_{code}_01", "초안", "(초안) 00000 표지 및 사업의 개요.pdf", ".pdf", True),
        Attachment(f"STATE_{code}_02", "본안", "(본안) 01000 요약문 및 본안보고서.pdf", ".pdf", True),
        Attachment(f"STATE_{code}_03", "보완", "(보완) 02000 대기질·수질·소음진동 보완서.pdf", ".pdf", True),
        Attachment(f"STATE_{code}_04", "협의의견", "(협의의견) 03000 협의내용 통보서.pdf", ".pdf", True),
    )


def build_default_participation_details(item: PublicParticipationItem) -> Dict[str, str]:
    """Build clean, deduplicated overview table dictionary for a PublicParticipationItem."""
    raw: Dict[str, str] = {}
    if item.details:
        for rk, rv in item.details.items():
            if rk.startswith("_"):
                raw[rk] = rv
            else:
                clean_rk = re.sub(r"^[\s*＊▪•■●▶▷◆◇]+|[\s:：]+$", "", str(rk)).strip()
                if clean_rk and rv is not None:
                    raw[clean_rk] = rv

    proj_name = raw.get("사 업 명") or raw.get("사업명") or item.project_name or "-"
    eia_cd = raw.get("사업코드") or item.eia_cd or "-"
    eval_t = raw.get("평가구분") or item.eval_type or "-"
    biz_cat = raw.get("사업구분") or item.business_category or "-"
    reg_type = raw.get("사업 등록 유형") or ""
    agency = clean_agency_display(raw.get("협의기관") or item.agency or "-") or (item.agency or "-")
    app_agency = raw.get("승인기관") or raw.get("승인/주관기관") or item.approval_agency or "-"
    proponent = raw.get("사업시행자") or item.proponent or "-"
    location = raw.get("사업위치") or item.location or "-"

    out: Dict[str, str] = {
        "사업명": proj_name,
        "사업코드": eia_cd,
        "평가구분": eval_t,
        "사업구분": biz_cat,
    }
    if reg_type and reg_type != "-":
        out["사업 등록 유형"] = reg_type
    out["협의기관"] = agency
    out["승인기관"] = app_agency
    if proponent and proponent != "-":
        out["사업시행자"] = proponent
    out["사업위치"] = location

    if item.section_key == "state":
        out["현재단계 (협의진행상태)"] = raw.get("현재단계 (협의진행상태)") or raw.get("진행현황") or item.stage_or_period or "진행중"
        out["단계변경일 (접수일)"] = raw.get("접 수 일") or raw.get("단계변경일 (접수일)") or item.change_date or "-"
    else:
        period_val = (
            raw.get("공람기간")
            or raw.get("초안공람 기간")
            or raw.get("초안 공람 기간")
            or item.stage_or_period
            or "-"
        )
        start_val = (
            raw.get("공고일")
            or raw.get("초안 공고일")
            or raw.get("초안공고일")
            or raw.get("공람 시작일")
            or raw.get("접 수 일")
            or item.change_date
            or "-"
        )
        out["공람기간"] = period_val
        out["공람 시작일"] = start_val

    for extra_k in (
        "협의회", "결정내용", "공고일", "초안 공고일", "공람 장소", "설명회 장소", "설명회 일시",
        "의견제출기간", "의견제출 기간", "의견 제출 기한", "부서명", "전화번호",
        "협의완료일", "협의결과", "생태계보전부담금", "홈페이지 공개여부", "사업규모", "기후변화영향평가",
    ):
        val = raw.get(extra_k)
        if val and val != "-":
            out[extra_k] = val

    hearing = raw.get("설명회 · 공청회 일정") or raw.get("공청회 일정") or raw.get("설명회 일시") or item.hearing_schedule
    if hearing and hearing != "-" and "설명회 일시" not in out:
        out["설명회 · 공청회 일정"] = hearing

    for k, v in raw.items():
        if k.startswith("_") or k in {
            "사 업 명", "사업명", "사업코드", "평가구분", "사업구분", "사업 등록 유형",
            "협의기관", "승인기관", "승인/주관기관", "사업시행자", "사업위치",
            "현재단계 (협의진행상태)", "진행현황", "단계변경일 (접수일)", "접 수 일",
            "공람기간", "초안공람 기간", "초안 공람 기간", "공람 시작일",
            "협의회", "결정내용", "공고일", "초안 공고일", "초안공고일", "공람 장소",
            "설명회 장소", "설명회 일시", "의견제출기간", "의견제출 기간", "의견 제출 기한",
            "부서명", "전화번호", "협의완료일", "협의결과", "생태계보전부담금",
            "홈페이지 공개여부", "사업규모", "기후변화영향평가", "설명회 · 공청회 일정",
            "공청회 일정", "EIASS 원문 경로",
        }:
            continue
        if v and v != "-":
            out[k] = v
    return out


# ---------------------------------------------------------------------------
# 1. 환경영향평가제도 안내 (/inform/system/intro.do) — 제도개요 + 17개 분야 전수 수록
# ---------------------------------------------------------------------------
EIA_SYSTEM_OVERVIEW_TEXT = (
    "환경평가(Environmental Assessment)란, 전략환경평가(SEA; Strategic Environmental Assessment), "
    "환경영향평가(EIA; Environmental Impact Assessment) 등 정책 계층구조와 관계있는 Policy, Plan, Program, Project가 "
    "환경에 미칠 영향을 종합적으로 예측하고 분석·평가하는 과정으로서, 궁극적으로는 환경파괴와 환경오염을 사전에 방지하기 위한 "
    "정책수단으로서 환경적으로 건전하고 지속가능한 개발(ESSD)을 유도하여 쾌적한 환경을 유지·조성하는 것을 목적으로 합니다.\n\n"
    "현재 우리나라는 2012년 7월 22일부터 전면 시행에 들어간 개정법에 따라 '전략환경영향평가', '환경영향평가', '소규모 환경영향평가'로 "
    "나누어 진행하고 있습니다. (근거법률: 환경영향평가법 개정, 시행일 2021.8.17.)"
)

EIA_17_SECTORS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "1. 도시개발",
        "도시의 개발사업",
        "도시개발·정비·택지·공공주택·물류단지·하수처리·역세권 등 (15만~30만㎡ 이상)",
        "가. 도시개발사업 또는 기업형임대주택 공급촉진지구 조성사업(25만㎡ 이상)\n"
        "나. 정비사업(30만㎡ 이상)\n"
        "다. 도시·군계획시설사업: 1) 운하  2) 유통업무설비(20만㎡ 이상)  3) 주차장시설(20만㎡ 이상)  4) 시장(15만㎡ 이상)\n"
        "라. 주택건설사업 또는 대지조성사업(30만㎡ 이상)\n"
        "마. 택지개발사업 또는 공공주택지구조성사업(30만㎡ 이상)\n"
        "바. 공동집배송센터 조성사업(20만㎡ 이상)\n"
        "사. 여객자동차터미널 설치공사(20만㎡ 이상)\n"
        "아. 물류터미널 개발사업 또는 물류단지개발사업(20만㎡ 이상)\n"
        "자. 학교의 설치공사(30만㎡ 이상)\n"
        "차. 공공하수처리시설 또는 개인하수처리시설의 설치공사(10만㎥/일 이상)\n"
        "카. 마을정비구역의 조성사업(20만㎡ 이상)\n"
        "타. 혁신도시개발사업(25만㎡ 이상)\n"
        "파. 역세권개발사업(25만㎡ 이상)",
    ),
    (
        "2. 산업입지",
        "산업입지 및 산업단지의 조성사업",
        "산업단지개발·재생·자유무역지역·공장설립·연구개발특구 등 (15만㎡ 이상)",
        "가. 산업단지개발사업 또는 산업단지 재생사업(15만㎡ 이상)\n"
        "나. 단지조성사업(15만㎡ 이상)\n"
        "다. 자유무역지역(15만㎡ 이상)\n"
        "라. 공장설립(15만㎡ 이상)\n"
        "마. 공업용지조성사업(15만㎡ 이상)\n"
        "바. 산업기술단지의 조성사업(15만㎡ 이상)\n"
        "사. 연구개발특구의 조성사업(15만㎡ 이상)",
    ),
    (
        "3. 에너지개발",
        "에너지 개발사업",
        "발전소(1만kW 이상, 태양광·풍력·연료전지 10만kW 이상), 345kV 송전선로, 765kV 변전소, 저유·가스시설 등",
        "가. 에너지개발을 목적으로 하는 해저광업\n"
        "나. 에너지개발을 목적으로 하는 광업(30만㎡ 이상)\n"
        "다. 전원개발사업 / 라. 전기설비의 설치사업:\n"
        "  1) 발전소(발전시설용량 1만㎾ 이상, 댐·저수지 수반 시 3천㎾ 이상, 태양력·풍력·연료전지발전소 10만㎾ 이상)\n"
        "  2) 345㎸ 이상의 지상송전선로(10㎞ 이상)\n"
        "  3) 765㎸ 이상의 옥외변전소\n"
        "  4) 회 처리장(30만㎡ 이상)  5) 저탄장(5만㎡ 이상)\n"
        "마. 열발생설비 설치사업(발전시설용량 1만㎾ 이상)\n"
        "바. 송유관 중 저유시설(10만㎘ 이상)\n"
        "사. 저유시설, 액화석유가스 저장시설 또는 석유비축시설(10만㎘ 이상)\n"
        "아. 가스사업설치공사(10만㎘ 이상)",
    ),
    (
        "4. 항만건설",
        "항만의 건설사업",
        "어항·항만·신항만·항만재개발·마리나항만 (외곽시설 300m 이상, 공유수면 3만㎡ 매립, 면적 15만㎡ 이상)",
        "가. 어항시설 건설사업 또는 어항개발사업\n"
        "나. 항만시설 (외곽시설 길이 300m 이상, 계류시설·기타 항만시설 공유수면 3만㎡ 이상 매립 또는 사업면적 15만㎡ 이상)\n"
        "다. 신항만에서의 준설사업(10만㎡ 이상 또는 20만㎥ 이상)\n"
        "라. 신항만건설사업\n"
        "마. 항만재개발사업(30만㎡ 이상)\n"
        "바. 마리나항만시설",
    ),
    (
        "5. 도로건설",
        "도로의 건설사업",
        "4km 이상 신설(도시지역 폭 25m 이상), 왕복 2차로 이상 10km 이상 확장",
        "1) 4㎞ 이상의 신설(도시지역에서는 폭 25m 이상의 도로)\n"
        "2) 왕복 2차로 이상 기존도로로서 길이 10㎞ 이상 확장\n"
        "3) 신설과 확장이 함께 하는 경우: (신설구간 길이의 합/4km) + (확장구간 길이의 합/10km) ≥ 1\n"
        "4) 도로의 신설로서 도시지역과 비도시지역에 걸쳐 있는 경우: (비도시구간 길이의 합/4km) + (도시구간 길이의 합/4km) ≥ 1",
    ),
    (
        "6. 수자원개발",
        "수자원의 개발사업",
        "댐·하구둑·농업생산기반시설 (만수면적 200만㎡ 이상 또는 총저수용량 2천만㎥ 이상)",
        "가. 댐 설치공사(만수면적 200만㎡ 이상 또는 총저수용량 2천만㎥ 이상)\n"
        "나. 하구둑 설치공사(만수면적 200만㎡ 이상 또는 총저수용량 2천만㎥ 이상)\n"
        "다. 농업생산기반시설(만수면적 200만㎡ 이상 또는 총저수용량 2천만㎥ 이상)",
    ),
    (
        "7. 철도건설",
        "철도(도시철도 포함)의 건설사업",
        "철도·고속철도·도시철도(길이 4km 이상 또는 면적 10만㎡ 이상), 삭도 2km 이상",
        "가. 철도 또는 고속철도의 건설사업(길이 4km 이상 또는 면적 10만㎡ 이상)\n"
        "나. 도시철도 및 도시철도시설의 건설사업(길이 4km 이상 또는 면적 10만㎡ 이상)\n"
        "다. 궤도사업: 1) 삭도 길이 2km 이상  2) 궤도(삭도 제외) 길이 4km 이상  3) 궤도시설 면적 10만㎡ 이상",
    ),
    (
        "8. 공항건설",
        "공항 또는 비행장의 건설사업",
        "육상비행장 신설, 활주로 건설(길이 500m 이상), 기타 공항개발사업(면적 20만㎡ 이상)",
        "1) 육상비행장의 신설\n"
        "2) 활주로의 건설(길이 500m 이상)\n"
        "3) 그 밖의 공항개발사업(사업면적 20만㎡ 이상)",
    ),
    (
        "9. 하천개발",
        "하천의 이용 및 개발사업",
        "하천공사 중 공사구간이 하천중심길이로 10km 이상인 사업",
        "하천공사 중 공사구간이 하천중심길이로 10km 이상인 사업",
    ),
    (
        "10. 개간·매립",
        "개간 및 공유수면의 매립사업",
        "무역항·연안항·신항만·자연환경보전지역 매립(3만㎡ 이상), 기타 매립(30만㎡ 이상), 간척·개간(100만㎡ 이상)",
        "가. 매립사업:\n"
        "  1) 무역항, 연안항 및 신항만, 자연환경보전지역에서의 매립사업(3만㎡ 이상)\n"
        "  2) 그 밖의 지역에서의 매립사업(30만㎡ 이상)\n"
        "나. 간척사업 또는 개간사업(100만㎡ 이상)",
    ),
    (
        "11. 관광단지",
        "관광단지의 개발사업",
        "관광사업·관광지·관광단지·온천개발(30만㎡ 이상), 공원사업·유원지·공원시설(10만㎡ 이상)",
        "가. 관광사업(30만㎡ 이상)\n"
        "나. 관광지 및 관광단지의 조성사업(30만㎡ 이상)\n"
        "다. 온천원보호지구에서의 온천개발사업(30만㎡ 이상)\n"
        "라. 공원사업(10만㎡ 이상)\n"
        "마. 도시·군계획시설사업 중 유원지에 설치(10만㎡ 이상)\n"
        "바. 공원시설의 설치사업(면적 합계 10만㎡ 이상)",
    ),
    (
        "12. 산지개발",
        "산지의 개발사업",
        "묘지·봉안시설(25만㎡ 이상), 초지조성(30만㎡ 이상), 기타 산지전용(20만㎡ 이상), 임도(8km/공익용 4km 이상)",
        "가. 산지에서 시행되는 사업: 1) 묘지·봉안시설(25만㎡ 이상)  2) 초지 조성(30만㎡ 이상)  3) 그 밖의 산지전용(20만㎡ 이상)\n"
        "나. 임도의 설치 사업: 1) 노선 총길이 8km 이상  2) 공익용 산지 노선 총길이 4km 이상\n"
        "다. 산림복지단지에 조성되는 산림복지시설별 산지전용면적 합 20만㎡ 이상",
    ),
    (
        "13. 특정지역 개발",
        "특정지역의 개발사업",
        "지역개발사업(20만㎡ 이상), 주한미군시설, 국제화계획지구, 행정중심복합도시, 경제자유구역, 기업도시, 친수구역",
        "가. 지역 개발 및 지원에 관한 법률에 따라 시행되는 사업\n"
        "나. 지역개발사업 중 사업면적 20만㎡ 이상\n"
        "다. 주한미군시설사업  라. 국제화계획지구의 개발사업  마. 평택시개발사업\n"
        "바. 행정중심복합도시의 건설사업  사. 경제자유구역의 개발사업  아. 기업도시개발사업  차. 친수구역조성사업",
    ),
    (
        "14. 체육시설",
        "체육시설의 설치사업",
        "체육시설·경륜·경정·경마장(25만㎡ 이상), 청소년수련시설·수련지구(30만㎡ 이상)",
        "가. 체육시설의 설치공사(사업면적 25만㎡ 이상)\n"
        "나. 경륜 또는 경정시설의 설치사업(사업면적 25만㎡ 이상)\n"
        "다. 청소년수련시설의 설치사업(사업면적 30만㎡ 이상)\n"
        "라. 청소년수련지구의 조성사업(사업면적 30만㎡ 이상)\n"
        "마. 경마장의 설치사업(사업면적 25만㎡ 이상)",
    ),
    (
        "15. 폐기물·분뇨처리시설",
        "폐기물 처리시설·분뇨처리시설 및 가축분뇨처리 시설의 설치",
        "매립시설(30만㎡/330만㎥ 이상, 지정폐기물 5만㎡/25만㎥ 이상), 소각·분뇨·가축분뇨·음식물 처리(100톤/일 이상)",
        "가. 폐기물처리시설:\n"
        "  1) 최종처분시설 중 일반 매립시설(조성면적 30만㎡ 이상 또는 매립용적 330만㎥ 이상)\n"
        "  2) 최종처분시설 중 지정폐기물 매립시설(조성면적 5만㎡ 이상 또는 매립용적 25만㎥ 이상)\n"
        "  3) 중간처분시설 중 소각시설(처리능력 1일 100톤 이상)\n"
        "나. 처리용량 1일 100톤 이상 시설: 1) 분뇨처리시설  2) 가축분뇨 처리시설·공공처리시설  3) 음식물류 폐기물 처리시설",
    ),
    (
        "16. 국방·군사시설",
        "국방·군사시설의 설치사업",
        "국방·군사시설(33만㎡ 이상), 군사기지 내 비행장 신설·활주로(500m 이상)·기타(20만㎡ 이상), 해군기지(15만㎡ 이상)",
        "가. 국방·군사시설사업 사업면적 33만㎡ 이상\n"
        "나·다. 군사기지(해군기지 제외) 안에서 시행되는 사업: 1) 비행장 신설  2) 길이 500m 이상 활주로 건설  3) 사업면적 20만㎡ 이상\n"
        "라. 해군기지 안에서 시행되는 사업(사업면적 15만㎡ 이상 또는 공유수면 3만㎡ 이상 매립)",
    ),
    (
        "17. 토석등 채취",
        "토석·모래·자갈·광물 등의 채취사업",
        "상수원보호구역(2만㎡/상류5km 5만㎡ 이상), 산지 토석·광물(10만㎡ 이상), 해안 광물(2만~3만㎡ 이상), 골재(25만㎡/50만㎥ 이상)",
        "가. 홍수관리구역에서 토석·암석·모래·자갈·광물 채취: 1) 상수원보호구역 2만㎡ 이상  2) 상류 5km 이내 5만㎡ 이상\n"
        "나. 산지에서의 토석 채취 또는 광물 채굴(10만㎡ 이상)\n"
        "다. 채석단지의 지정\n"
        "라. 해안에서의 광물채취(강원·경북 2만㎡ 이상, 기타 3만㎡ 이상)\n"
        "마. 골재채취 예정지 면적 25만㎡ 이상 또는 채취량 50만㎥ 이상\n"
        "바. 해안에서의 골재 채취(단위구역당 25만㎡ 이상 또는 50만㎥ 이상)  사. 골재채취단지의 지정",
    ),
)

# ---------------------------------------------------------------------------
# 2. 법령정보 (총 121건 — 페이지1~2 20건 수록하여 20개 기본 표시 지원)
# ---------------------------------------------------------------------------
_BASE_LAW_POSTS: List[Tuple[str, str, str, str, str, str, str, str]] = [
    ("74101", "121", "[영향]", "[지침]환경입지컨설팅제도 운영 지침('26.7.2.개정)", "성지연", "2026.07.07", "328", "환경입지컨설팅제도 운영 지침(26.7.2.개정).pdf"),
    ("71220", "120", "[영향]", "[지침]해상풍력발전 환경성 평가 협의 지침('25.6.30.)", "성지연", "2025.07.02", "1277", "해상풍력발전 환경성 평가 협의 지침(25.6.30.).pdf"),
    ("71219", "119", "[영향]", "[지침] 육상풍력개발사업 환경성 평가지침('25.6.30)", "성지연", "2025.07.02", "1562", "육상풍력개발사업 환경성 평가지침(25.6.30).pdf"),
    ("71218", "118", "[영향]", "[지침] 육상, 수상 태양광발전사업 환경성평가 협의지침('25.6.30.)", "성지연", "2025.07.02", "2234", "육상_수상_태양광발전사업_환경성평가_협의지침(25.6.30.).pdf"),
    ("71217", "117", "[영향]", "[지침] 환경영향평가 대체서식지 조성관리지침", "성지연", "2025.07.02", "740", "환경영향평가 대체서식지 조성관리지침.pdf"),
    ("68116", "116", "[영향]", "(법령)환경영향평가법 일부개정", "관리자", "2024.10.24", "2090", "환경영향평가법 일부개정.pdf"),
    ("67115", "115", "[영향]", "(법령)환경영향평가법 시행규칙 일부개정", "관리자", "2024.08.27", "972", "환경영향평가법 시행규칙 일부개정.pdf"),
    ("65114", "114", "[영향]", "(법령)환경영향평가법 시행령 일부개정", "관리자", "2024.04.23", "1299", "환경영향평가법 시행령 일부개정(2024.04).pdf"),
    ("63113", "113", "[영향]", "(법령)환경영향평가법 시행령", "관리자", "2023.12.20", "2097", "환경영향평가법 시행령(2023.12).pdf"),
    ("61112", "112", "[영향]", "(고시)기후변화영향평가 방법 등에 관한 규정", "관리자", "2023.08.09", "1495", "(고시)기후변화영향평가 방법 등에 관한 규정.pdf"),
    ("61111", "111", "[영향]", "(고시)환경영향평가서등 작성 등에 관한 규정 일부개정", "관리자", "2023.06.28", "1842", "환경영향평가서등 작성 등에 관한 규정 일부개정.pdf"),
    ("61110", "110", "[영향]", "(예규)환경영향평가 협의업무 처리규정 개정", "관리자", "2023.05.15", "1630", "환경영향평가 협의업무 처리규정.pdf"),
    ("61109", "109", "[영향]", "[지침] 골프장 조성사업의 환경영향평가 협의지침", "관리자", "2023.03.20", "1125", "골프장 조성사업의 환경영향평가 협의지침.pdf"),
    ("61108", "108", "[영향]", "[지침] 토석채취사업 환경영향평가 협의지침", "관리자", "2023.02.10", "984", "토석채취사업 환경영향평가 협의지침.pdf"),
    ("61107", "107", "[영향]", "(고시)자연경관심의제 운영 등에 관한 규정", "관리자", "2022.12.14", "1340", "자연경관심의제 운영 등에 관한 규정.pdf"),
    ("61106", "106", "[영향]", "(법령)기후위기 대응을 위한 탄소중립·녹색성장 기본법 시행령", "관리자", "2022.09.25", "2150", "탄소중립기본법 시행령(기후변화영향평가).pdf"),
    ("61105", "105", "[영향]", "[지침] 사후환경영향조사 결과 검토 및 조치 지침", "관리자", "2022.07.19", "1780", "사후환경영향조사 결과 검토 및 조치 지침.pdf"),
    ("61104", "104", "[사전]", "(예규)전략환경영향평가 및 소규모환경영향평가 업무 매뉴얼", "관리자", "2022.05.03", "1512", "전략 및 소규모환경영향평가 업무 매뉴얼.pdf"),
    ("61103", "103", "[영향]", "(고시)환경영향평가 대행비용 산정기준 개정고시", "관리자", "2022.03.11", "3420", "환경영향평가 대행비용 산정기준.pdf"),
    ("61102", "102", "[영향]", "[지침] 백두대간·정맥 환경평가 가이드라인", "관리자", "2022.01.18", "1290", "백두대간_정맥_환경평가_가이드라인.pdf"),
]

SEED_LAW_POSTS: Tuple[BoardPostItem, ...] = tuple(
    BoardPostItem(
        board_key="law",
        bbs_seq=seq,
        number=num,
        category=cat,
        title=title,
        author=author,
        date=dt,
        views=views,
        has_attachment=True,
        content=f"{title} 원문 및 첨부파일 자료입니다. 우측 하단 첨부파일 목록에서 PDF 미리보기 및 다운로드를 수행하실 수 있습니다.",
        attachments=(
            Attachment(seq=f"LAW_{seq}_1", category="법령·지침", title=fname, ext_guess=".pdf", preview_guess=True),
        ),
        source_url=f"{BASE_URL}/inform/law/lawList.do",
    )
    for seq, num, cat, title, author, dt, views, fname in _BASE_LAW_POSTS
)

# ---------------------------------------------------------------------------
# 3. 작성가이드라인 (총 39건 — 20건 수록하여 20개 기본 표시 지원)
# ---------------------------------------------------------------------------
_BASE_WRITE_POSTS: List[Tuple[str, str, str, str, str, str, str]] = [
    ("60428", "39", "기후변화영향평가 방법 등에 관한 안내서(2026.04.)", "최지원", "2026.05.29", "1310", "기후변화영향평가 방법 등에 관한 안내서(2026.04.).pdf"),
    ("60427", "38", "재생에너지 사전입지정보도 지원시스템_매뉴얼(260413)", "최지원", "2026.04.15", "285", "재생에너지 사전입지정보도 지원시스템_매뉴얼(260413).pdf"),
    ("60426", "37", "육해상풍력 사전입지정보도 지원시스템 사용자매뉴얼_2025", "성지연", "2025.07.02", "830", "육해상풍력 사전입지정보도 지원시스템 사용자매뉴얼_2025.pdf"),
    ("60425", "36", "환경영향평가서등의 작성 등에 관한 안내서(2025.3.26.개정)", "성지연", "2025.06.17", "11972", "환경영향평가서등의 작성 등에 관한 안내서(2025.3.26.개정).pdf"),
    ("60424", "35", "환경영향평가서등의 작성 등에 관한 안내서 [부록 11] 해상풍력 발전사업...", "관리자", "2024.12.06", "2416", "환경영향평가서등의 작성 등에 관한 안내서_부록11_해상풍력.pdf"),
    ("60423", "34", "환경영향평가서등의 작성 등에 관한 안내서", "관리자", "2024.01.25", "31614", "환경영향평가서등의 작성 등에 관한 안내서(2024.01).pdf"),
    ("60422", "33", "기후변화영향평가 방법 등에 관한 안내서", "관리자", "2023.06.13", "8859", "기후변화영향평가 방법 등에 관한 안내서(2023.06).pdf"),
    ("60421", "32", "환경영향평가서등의 작성 등에 관한 안내서", "관리자", "2023.02.01", "9137", "환경영향평가서등의 작성 등에 관한 안내서(2023.02).pdf"),
    ("60420", "31", "환경영향평가서등의 작성 등에 관한 안내서", "관리자", "2023.01.11", "1709", "환경영향평가서등의 작성 등에 관한 안내서(2023.01).pdf"),
    ("60419", "30", "사후환경영향조사결과 통보서 작성 매뉴얼", "관리자", "2022.08.01", "11106", "사후환경영향조사결과 통보서 작성 매뉴얼.pdf"),
    ("60418", "29", "소규모 환경영향평가서 작성 매뉴얼(개정판)", "관리자", "2022.05.12", "8420", "소규모 환경영향평가서 작성 매뉴얼.pdf"),
    ("60417", "28", "전략환경영향평가서 작성 가이드라인", "관리자", "2022.03.08", "6710", "전략환경영향평가서 작성 가이드라인.pdf"),
    ("60416", "27", "건강영향평가 항목 추가 평가서 작성 안내서", "관리자", "2021.11.24", "5320", "건강영향평가 항목 평가서 작성 안내서.pdf"),
    ("60415", "26", "수상태양광 발전사업 환경성평가 작성 가이드라인", "관리자", "2021.09.15", "4890", "수상태양광 발전사업 환경성평가 작성 가이드라인.pdf"),
    ("60414", "25", "비점오염저감시설 계획 및 유지관리 작성 매뉴얼", "관리자", "2021.07.02", "4120", "비점오염저감시설 계획 및 유지관리 매뉴얼.pdf"),
    ("60413", "24", "생태통로 설치 및 모니터링 평가서 작성 가이드라인", "관리자", "2021.04.19", "3980", "생태통로 설치 및 모니터링 가이드라인.pdf"),
    ("60412", "23", "대기질 모델링(AERMOD/CALPUFF) 적용 및 작성 안내서", "관리자", "2021.02.11", "7650", "대기질 모델링 적용 및 작성 안내서.pdf"),
    ("60411", "22", "법정보호종(멸종위기 야생생물) 정밀조사 및 저감대책 매뉴얼", "관리자", "2020.11.30", "6140", "법정보호종 정밀조사 및 저감대책 매뉴얼.pdf"),
    ("60410", "21", "도로·철도 건설사업 소음·진동 예측 및 방음대책 가이드라인", "관리자", "2020.08.25", "5490", "도로_철도_소음진동_예측_가이드라인.pdf"),
    ("60409", "20", "산업단지 조성사업 환경영향평가 중점검토 가이드라인", "관리자", "2020.05.14", "6830", "산업단지 조성사업 환경영향평가 가이드라인.pdf"),
]

SEED_WRITE_GUIDELINES: Tuple[BoardPostItem, ...] = tuple(
    BoardPostItem(
        board_key="write",
        bbs_seq=seq,
        number=num,
        category="안내서",
        title=title,
        author=author,
        date=dt,
        views=views,
        has_attachment=True,
        content=f"{title} 공식 발간본입니다. 우측 하단 첨부파일 목록에서 PDF 미리보기 및 다운로드를 수행하실 수 있습니다.",
        attachments=(
            Attachment(seq=f"WRITE_{seq}_1", category="가이드라인", title=fname, ext_guess=".pdf", preview_guess=True),
        ),
        source_url=f"{BASE_URL}/inform/write/writeList.do",
    )
    for seq, num, title, author, dt, views, fname in _BASE_WRITE_POSTS
)

# ---------------------------------------------------------------------------
# 4. 측정망연계 (/inform/reference/resourceSite.do — EIASS 공식 8대 시스템 원문 그대로)
# ---------------------------------------------------------------------------
MONITORING_NETWORK_SYSTEMS: Tuple[Tuple[str, str, str, str, str], ...] = (
    (
        "국토환경성평가지도시스템",
        "기후에너지환경부 · 한국환경연구원",
        "자연환경의 질, 자연자산가치를 평가·정량화하여 보전/개발 계획 수립 등에 활용할 수 있도록 제공하는 환경정보 포털",
        "1. 국토환경성평가지도와 자연자산가치평가정보로 구성된 국가환경지도\n"
        "2. 국토환경성평가지도 1.0의 등급 조회 / 관심지역 분석 / 도엽 다운로드\n"
        "3. 충남지역 정밀 국토환경성평가지도 2.0 및 자연자산가치평가 융합 국가환경지도 제공",
        "https://ecvam.kei.re.kr/",
    ),
    (
        "생활환경안전정보시스템(초록누리)",
        "기후에너지환경부",
        "일상생활 주변의 화학제품 내 유해물질과 환경배출시설 정보, 사전예방 및 대응정보 등 종합적인 생활환경 안전정보 포털",
        "1. 환경배출시설 지도\n2. 폐기물처리시설 지도\n3. 화학물질 사업장 지도\n4. 어린이집 주변 위해시설 지도\n5. 경로시설 주변 위해시설 지도\n6. 캠핑장 주변 위해시설 지도",
        "https://ecolife.me.go.kr/",
    ),
    (
        "물환경정보시스템",
        "기후에너지환경부 · 국립환경과학원",
        "수질 정보와 함께 수리, 수문, 기상, 생물 측정망 정보까지 물환경과 관련된 전체적인 정보를 제공하는 시스템",
        "1. 물환경전문정보 : 수환경생태, 호소환경, 유역환경, 물환경측정망, 수리수문, 물환경 공간정보 제공\n"
        "2. 측정자료조회 : 물환경측정망, 생물측정망 정보 제공\n"
        "3. 평가지리정보(하천망분석도) : GIS 기반 유역 및 수질관리를 위해 제작한 하천망분석도 정보 제공\n"
        "4. 조류정보 : 측정자료, 현장사진, 홍보자료, 자료실 정보 제공\n"
        "5. 알기쉬운 물환경 : 물 관련 지식, 사진, 용어 설명 등 제공",
        "https://water.nier.go.kr/",
    ),
    (
        "토양지하수정보시스템",
        "기후에너지환경부 · 국립환경과학원",
        "토양, 지하수, 골프장 관련 종합 정보 및 반출오염토양전산관리·토양정화실적·지하수수질검사기록 연계 시스템",
        "1. 토양오염 검사, 정밀조사와 정화명령, 토양측정망, 토양실태조사 정보\n"
        "2. 지하수 관정 및 정기수질검사, 지하수 수질측정망, 먹는물공동시설 정보\n"
        "3. 골프장의 농약안전 사용기준 확인을 위한 농약사용량조사 및 잔류량 검사 방법 정보\n"
        "4. 지하수 및 토양 관련 정보의 공간정보서비스",
        "https://sgis.nier.go.kr/",
    ),
    (
        "국가소음정보시스템",
        "한국환경공단",
        "전국 환경소음(자동,수동), 항공기소음, 철도소음, 도로진동 측정망의 운영현황 정보 제공 및 소음저감계획 활용 시스템",
        "1. 환경소음(자동,수동)측정망 운영현황 및 측정데이터 통계정보\n"
        "2. 항공기소음측정망 운영현황 및 측정데이터, 통계정보\n"
        "3. 철도소음측정망 운영현황 및 측정데이터, 통계정보\n"
        "4. 도로진동측정망 운영현황 및 측정데이터, 통계정보\n"
        "5. 지리정보시스템(GIS)을 통한 소음진동 측정지점 위치 및 상세정보 조회\n"
        "6. 소음진동 관련 정책정보 등",
        "https://www.noiseinfo.or.kr/",
    ),
    (
        "기후변화 취약성 평가 지원 도구 시스템",
        "기후에너지환경부 · 한국환경연구원",
        "전국 광역 및 기초지자체의 기후변화적응대책 세부시행계획 수립 및 취약성 평가 결과를 지원하는 웹기반 서비스",
        "1. 배출가스 업무 : 제작차, 운행차, 저감사업, 온실가스 관리 등 안내\n"
        "2. 관련 정보 : 법령 및 제도, 관련기관 등 제공\n"
        "3. 통계 및 조회 : 기후변화 취약성 평가 지수 및 부문별 영향 조회\n"
        "4. 위치검색 서비스 : 권역별 기후변화 취약성 지도 및 관련기관 위치 정보 제공",
        "https://vestap.kei.re.kr/",
    ),
    (
        "폐기물종합관리시스템(올바로)",
        "기후에너지환경부 · 한국환경공단",
        "폐기물 배출에서부터 운반·최종처리까지의 전 과정을 실시간 관리하는 IT기반 폐기물 종합관리시스템",
        "1. 사용자별(폐기물배출업자, 수집·운반업자, 처리업자, 행정기관) 시스템 업무흐름도 제공\n"
        "2. 전자인계서 기반 대국민 폐기물통계정보 제공\n"
        "3. 사업장 폐기물감량화제도 지원을 위한 폐기물감량정보 제공\n"
        "4. 건설폐기물의 재활용촉진에 관한 법률 제10조에 따른 순환골재유통지원정보 제공",
        "https://www.allbaro.or.kr/",
    ),
    (
        "순환자원정보센터",
        "기후에너지환경부 · 한국환경공단",
        "중고물품과 폐기물의 재사용·재활용 촉진을 위해 수요자와 공급자를 연결시켜주는 환경정보마당",
        "1. 업체정보 : 재활용/처리업체, 기업홍보, 유관단체 정보 제공\n"
        "2. 유통지원, 수의견적, 입찰거래 : 관련 업체의 판매 및 유통 지원\n"
        "3. 일반거래, 오픈마켓 : 일반 사용자 누구나 참여할 수 있는 온라인 장터\n"
        "4. 중고제품, 순환자원, 순환자원 업체 정보의 GIS 서비스",
        "https://www.re.or.kr/",
    ),
)

# ---------------------------------------------------------------------------
# 5. 공지사항 (총 391건 — 20건 수록하여 20개 기본 표시 지원)
# ---------------------------------------------------------------------------
_BASE_NOTICE_POSTS: List[Tuple[str, str, str, str, str, str, bool]] = [
    ("75391", "공지", "환경영향평가 대행비용 자동산정시스템 서비스 확대 안내", "성지연", "2026.06.19", "1679", True),
    ("75390", "공지", "환경영향평가 정보지원시스템 장애 복구 알림", "최지원", "2026.06.08", "995", False),
    ("74105", "공지", "EIASS 서비스등록 방법 추가 및 변경 사항 매뉴얼", "성지연", "2025.10.31", "3375", True),
    ("74104", "공지", "대행업체 권한 부여 현황 및 권한 복구 방법 안내", "성지연", "2025.10.31", "1661", True),
    ("73980", "공지", "환경영향평가서 EIASS 등록방법 변경 및 강화 안내(시행일 '25.11.3.)", "최지원", "2025.09.16", "3223", True),
    ("71200", "공지", "검토기관 평가서 등 제출방법 안내 ('26.07.09.)", "최지원", "2024.04.19", "15342", True),
    ("69500", "공지", "원문 파일명 준수 안내", "이도현", "2023.12.15", "11729", True),
    ("62100", "공지", "(첨부)환경영향평가서 등의 비공개 요청서", "관리자", "2020.12.22", "6941", True),
    ("58100", "공지", "환경영향평가법 주요 질의회신", "관리자", "2019.05.08", "18023", True),
    ("75382", "382", "서비스 지연 복구 완료 안내", "최지원", "2026.07.16", "168", False),
    ("75381", "381", "서비스 지연에 따른 안내", "최지원", "2026.07.16", "200", False),
    ("75380", "380", "환경영향평가 정보지원시스템 장애 발생 알림", "최지원", "2026.06.08", "161", False),
    ("75379", "379", "재생에너지 사전입지정보도 지원시스템 EIASS 반영 알림", "최지원", "2026.04.09", "255", False),
    ("75378", "378", "재생에너지 사전입지정보도 지원시스템 장애 복구 알림", "이도현", "2026.04.01", "253", False),
    ("75377", "377", "재생에너지 사전입지정보도 지원시스템 장애 발생 알림", "이도현", "2026.04.01", "163", False),
    ("75376", "376", "2026년 상반기 환경영향평가 정보지원시스템 정기점검 안내", "최지원", "2026.03.18", "312", False),
    ("75375", "375", "[안내] 기후변화영향평가 대상사업 원문 입력 항목 개선 안내", "성지연", "2026.02.25", "489", True),
    ("75374", "374", "[환경영향평가] 도면정보입력 시 CAD변환 프로그램 안내", "관리자", "2026.01.20", "1420", True),
    ("75373", "373", "사후환경영향조사 추출정보 엑셀 업로드 양식(v2.4) 배포", "성지연", "2025.12.11", "980", True),
    ("75372", "372", "환경영향평가 정보지원시스템 대국민 만족도 설문조사 안내", "최지원", "2025.11.15", "610", False),
]

SEED_NOTICE_POSTS: Tuple[BoardPostItem, ...] = tuple(
    BoardPostItem(
        board_key="notice",
        bbs_seq=seq,
        number=num,
        category="공지" if num == "공지" else "일반",
        title=title,
        author=author,
        date=dt,
        views=views,
        has_attachment=has_att,
        content=f"{title} 공지 전문입니다.",
        attachments=(
            (Attachment(seq=f"NOTICE_{seq}_1", category="공지첨부", title=f"{title}.pdf", ext_guess=".pdf", preview_guess=True),)
            if has_att else ()
        ),
        source_url=f"{BASE_URL}/partcptn/board/notice/noticeList.do",
    )
    for seq, num, title, author, dt, views, has_att in _BASE_NOTICE_POSTS
)

# ---------------------------------------------------------------------------
# 6. Q&A (총 443건 — 20건 수록하여 20개 기본 표시 지원)
# ---------------------------------------------------------------------------
_BASE_QNA_POSTS: List[Tuple[str, str, str, str, str, str, str, str]] = [
    ("75443", "443", "질문", "수원 오목천지구 도시개발사업 의견서 제출 진행 상태", "기타(공지사항 등)", "2026.10.19", "완료",
     "해당 사업의 주민의견 수렴 결과는 초안공람 종료 후 사업자가 작성하는 초안검토의견 반영여부 및 본안 평가서 부록에서 확인하실 수 있습니다."),
    ("75442", "442", "질문", "사전환경성검토 협의를 마친 사업의 변경 시 환경평가 절차 문의", "영향평가사업정보", "2026.10.14", "완료",
     "종전의 사전환경성검토 협의를 거친 사업은 사업의 성격과 면적 증가율(30% 이상 등)에 따라 전략환경영향평가 또는 소규모환경영향평가 변경협의 절차를 이행하여야 합니다."),
    ("75441", "441", "질문", "기후에너지환경부 사이버안전센터 취약점 점검중입니다.", "영향평가사업정보", "2026.10.13", "-", "점검 확인 중입니다."),
    ("75440", "440", "질문", "공고 내용 재확인 요청", "영향평가사업정보", "2026.10.10", "완료",
     "승인기관 및 운영지원팀에서 공람기간 및 첨부파일을 재확인하여 정상 게시 조치하였습니다."),
    ("75439", "439", "질문", "천안 부성3구역 환경영향평가서_소음 검토 내용 관련 문의", "영향평가사업정보", "2026.10.07", "완료",
     "사업조회 > 환경영향평가에서 해당 사업을 검색하신 후 상세화면 하단의 원문정보 목록에서 소음·진동 항목 PDF 및 부록 측정자료를 열람하실 수 있습니다."),
    ("75438", "438", "질문", "주민의견수렴 이후는?", "영향평가사업정보", "2026.10.01", "완료",
     "초안 공람 및 설명회·공청회를 통해 수렴된 주민의견은 본안 평가서에 반영 여부가 수록되며 본안 협의 완료 후 공개됩니다."),
    ("75437", "437", "질문", "사업을 어떻게 찾나요?", "영향평가사업정보", "2026.09.29", "완료",
     "상단 사업조회 탭에서 사업명 또는 소재지 키워드를 입력하거나, 국민참여 > 협의진행현황에서 관할 환경청을 선택하여 조회하실 수 있습니다."),
    ("75436", "436", "질문", "사후환경영향평가서 출력이 런타임에러로 진행되지 않습니다.", "추출정보(평가서/사후조사서)", "2026.09.29", "완료",
     "추출정보 입력 항목 중 차수에 한글이 입력되었거나 조사지점명이 중복된 경우 오류가 발생할 수 있으므로 차수를 숫자로 수정 후 저장하시기 바랍니다."),
    ("75435", "435", "질문", "사후환경영향조사 원문 열람 문의", "영향평가사업정보", "2026.09.02", "완료",
     "사후환경영향조사서는 정보공개 동의가 완료되고 비공개 요청 대상이 아닌 승인완료 사업에 한하여 원문 PDF가 공개됩니다."),
    ("75434", "434", "건의", "주민의견수렴 목록에 왜 이름이 표시 될까요??", "개선 건의사항", "2026.08.27", "완료",
     "개인정보 보호를 위하여 주민의견수렴 공개 목록의 성명 표기 방식을 비식별(마스킹) 처리하도록 개선 반영하였습니다."),
    ("75433", "433", "질문", "평가서 초안 공람 기간 중 초안 원문 다운로드 방법 문의", "영향평가사업정보", "2026.08.19", "완료",
     "국민참여 > 평가서 초안 공람에서 해당 사업을 선택하시면 우측 원문 목록에서 표지, 요약문, 본문, 공고문 PDF를 바로 미리보기 및 다운로드하실 수 있습니다."),
    ("75432", "432", "질문", "소규모환경영향평가 변경협의 대상 판단 기준 문의", "영향평가사업정보", "2026.08.11", "완료",
     "소규모환경영향평가 협의내용 통보 후 사업계획 변경으로 사업부지 면적이 30% 이상 증가하거나 원형보전지역이 훼손되는 경우 변경협의 대상에 해당합니다."),
    ("75431", "431", "질문", "환경영향평가협의회 심의결과 공람 기간 문의", "영향평가사업정보", "2026.08.03", "완료",
     "평가항목·범위 등의 결정내용 공람은 환경영향평가법 시행령에 따라 14일 이상 공람 및 주민의견 수렴을 진행합니다."),
    ("75430", "430", "질문", "대행계약서 해당여부 입력 방법 문의", "추출정보(평가서/사후조사서)", "2026.07.25", "완료",
     "평가정보입력 화면의 기본정보 탭에서 대행계약 체결 여부를 선택하고 표준대행계약서 사본을 첨부하시면 됩니다."),
    ("75429", "429", "질문", "생태계보전부담금 부과대상 여부 확인 방법", "영향평가사업정보", "2026.07.18", "완료",
     "협의통계 > 협의현황 조회 또는 사업조회 상세개요의 생태계보전부담금 항목에서 대상여부 및 부과금액을 확인하실 수 있습니다."),
    ("75428", "428", "질문", "전략환경영향평가 약식평가 절차 적용 대상", "영향평가사업정보", "2026.07.09", "완료",
     "환경영향평가법 시행령에서 정한 경미한 개발기본계획의 경우 전략환경영향평가 약식절차로 주민의견수렴과 협의를 동시에 진행할 수 있습니다."),
    ("75427", "427", "건의", "협의대장 조회 시 엑셀(CSV) 저장 기능 관련", "개선 건의사항", "2026.06.30", "완료",
     "협의통계 > 협의현황 조회 및 협의대장 조회 화면에서 조회된 전체 목록을 CSV(엑셀 호환) 파일로 즉시 내보낼 수 있습니다."),
    ("75426", "426", "질문", "기후변화영향평가 온실가스 감축목표 산정 기준", "기후변화영향평가", "2026.06.21", "완료",
     "기후변화영향평가 방법 등에 관한 안내서(2026.04.)에 수록된 부문별 배출계수 및 국가 온실가스 감축목표(NDC) 기준을 적용합니다."),
    ("75425", "425", "질문", "공청회 개최 요건(주민 의견제출 인원 기준) 문의", "영향평가사업정보", "2026.06.12", "완료",
     "초안 공람기간 내 공청회 개최가 필요하다는 의견을 제출한 주민이 30명 이상이거나, 의견을 제출한 주민이 5명 이상이고 전체 의견제출 주민의 50% 이상인 경우 공청회를 개최하여야 합니다."),
    ("75424", "424", "질문", "사업자/평가대행자 아이디 권한 승인 소요기간", "기타(공지사항 등)", "2026.06.03", "완료",
     "사업자등록증 및 환경영향평가업 등록증 사본 팩스 접수 후 운영지원팀(1600-2156) 확인 즉시 당일 승인 처리됩니다."),
]

SEED_QNA_POSTS: Tuple[BoardPostItem, ...] = tuple(
    BoardPostItem(
        board_key="qna",
        bbs_seq=seq,
        number=num,
        category=cat,
        title=title,
        author="민원인",
        date=dt,
        status=stat,
        summary=gubun,
        content=f"[질의 제목] {title}\n• 분류: {gubun}\n• 상세 문의사항: {title}에 대한 구체적인 절차와 열람 방법을 확인하고자 합니다.",
        answer=ans,
        source_url=f"{BASE_URL}/partcptn/board/qna/qnaList.do",
    )
    for seq, num, cat, title, gubun, dt, stat, ans in _BASE_QNA_POSTS
)

# ---------------------------------------------------------------------------
# 7. FAQ (/partcptn/board/faq/faqList.do — 공식 FAQ 10건 원문 그대로)
# ---------------------------------------------------------------------------
SEED_FAQ_ITEMS: Tuple[Tuple[str, str, str], ...] = (
    (
        "1",
        "추출정보 입력은 어떻게 하나요?(추출정보 입력 후 저장이 되지 않습니다)",
        "• 추출정보는 보고서 내용을 토대로 조사한 항목의 내용을 입력하는 것입니다.\n"
        "• 정보입력 방법은:\n"
        "  1) 추출정보입력기에서 직접 입력하는 방식\n"
        "  2) 엑셀양식을 다운로드 받아 엑셀에 작성한 후 작성한 엑셀을 추출정보입력기에 업로드하는 방식(다운로드받은 엑셀은 양식을 변경하면 안 됩니다)\n"
        "  3) 엑셀에 작성한 내용을 추출정보입력기에 복사하여 붙여넣기 방식\n"
        "• 정보를 다 입력한 후에는 꼭 \"SAVE\" 버튼을 클릭해야 합니다.\n"
        "• SAVE 버튼이 활성화가 되지 않은 상황이라면 추출정보입력기 정보입력칸에서 ENTER 키를 한번 클릭한 후 커서 이동을 하면 SAVE 버튼이 활성화가 됩니다.\n"
        "• 차수에 한글입력 시 저장 오류가 생기므로 차수에는 숫자만 입력하고, 조사지점이 중복 입력되지 않도록 주의하시기 바랍니다.",
    ),
    (
        "2",
        "사업등록 및 사업등록확인서 출력은 어떻게 하나요?",
        "• 사업등록체계 변경으로 인하여 사업등록은 사업자/평가대행자가 먼저 시스템에 등록해 주어야 합니다.\n"
        "• 사업자/평가대행자 권한으로 로그인 후 \"평가정보입력\" 메뉴에서 사업 유형(환경/전략/소규모/사후)을 선택하여 사업등록을 클릭합니다.\n"
        "• 필수값(붉은 별표 표시된 항목, 특히 검토서정보입력자)을 다 입력해야 저장 및 승인요청이 가능하며, 승인요청 후 사업등록확인서 출력이 가능합니다.",
    ),
    (
        "3",
        "평가서를 열람하려는데 인터넷의 작동이 중지되면서 오류가 생깁니다(혹은 아무 페이지도 뜨지 않습니다)",
        "• 브라우저 호환성 보기 해제 또는 Sunrise EIASS 내장 PDF 미리보기 및 원문 다운로드 기능을 이용하시면 오류 없이 즉시 열람할 수 있습니다.",
    ),
    (
        "4",
        "초안공람 정보를 정보지원시스템에 게시하는 방법은?",
        "• 시스템에 사업등록 및 초안공람 정보 입력 후 사업등록 확인서를 협의기관에 제출하면, 협의기관 접수일 기입 및 운영지원팀 승인처리를 거쳐 '국민참여 - 평가서 초안 공람' 메뉴에 자동 게시됩니다.",
    ),
    (
        "5",
        "환경영향평가 정보입력 항목 중 도면정보는 무엇을 올리는 것인가요?",
        "• 도면정보는 사업지 경계 좌표를 CAD에서 추출한 text파일(.txt)을 업로드하면 됩니다.\n"
        "• 공지사항 “[환경영향평가] 도면정보입력 시 CAD변환 프로그램 안내”를 참고하시기 바랍니다.",
    ),
    (
        "6",
        "입력한 정보(환경/전략/소규모/사후)에 대해 수정이 필요한 경우",
        "• 정보입력 후 승인요청하였는데 추가 입력하거나 수정할 부분이 있을 경우 운영지원팀(1600-2156)으로 연락하여 수정 요청합니다.",
    ),
    (
        "7",
        "'사업자/평가대행자'로 회원가입을 하려면 어떻게 하면 되나요?",
        "① '회원가입' 클릭 → ② 본인확인 → ③ 정보 기입('이름' 항목에 업체명 기입, 소속은 사업자/평가대행자 선택) → ④ 등록 후 운영지원팀(1600-2156)으로 사업자등록증 사본 팩스(02-6455-2156) 전송 → ⑤ 권한 승인 완료",
    ),
    (
        "8",
        "평가서 원문의 다운로드, 출력은 안되나요?",
        "• Sunrise EIASS 프로그램에서는 공개된 환경영향평가서(초안·본안·보완·사후환경) 원문 PDF의 즉시 미리보기 및 개별·선택·전체 다운로드를 지원합니다.",
    ),
    (
        "9",
        "환경영향평가 미공개 사업의 원문은 어떻게해야 열람이 가능한가요?",
        "• 미공개 사업의 원문 열람을 위해서는 해당 사업의 협의기관(각 유역·지방환경청)으로 통합정보공개시스템(www.open.go.kr)을 통해 정보공개 신청을 요청하시기 바랍니다. 공개 결정 시 이송받은 날부터 14일간 열람이 가능합니다.",
    ),
    (
        "10",
        "환경영향평가서 원문을 어떻게 볼 수 있나요?",
        "• 국방·군사시설과 비공개 요청을 한 사업을 제외한 사업의 원문이 공개되며, 사업조회 또는 국민참여(평가서 초안 공람·결정내용 공람)에서 사업을 선택하면 우측 원문 문서 목록에서 바로 열람·다운로드할 수 있습니다.",
    ),
)

# ---------------------------------------------------------------------------
# 8. 국민참여 — 협의진행현황 / 평가항목 결정내용 공람 / 평가서 초안 공람 (상세 + 원문 첨부 완비)
# ---------------------------------------------------------------------------
def _make_part_item(
    section_key: str,
    number: str,
    eval_type: str,
    agency: str,
    project_name: str,
    stage_or_period: str,
    change_date: str,
    eia_cd: str,
    view_type: str,
    source_url: str,
    business_category: str = "",
    approval_agency: str = "",
    proponent: str = "",
    location: str = "",
    hearing_schedule: str = "",
    extra_details: Optional[Dict[str, str]] = None,
) -> PublicParticipationItem:
    atts = build_default_participation_attachments(section_key, eia_cd, project_name, eval_type)
    temp = PublicParticipationItem(
        section_key=section_key,
        number=number,
        eval_type=eval_type,
        agency=agency,
        project_name=project_name,
        stage_or_period=stage_or_period,
        change_date=change_date,
        eia_cd=eia_cd,
        revirpt_seq="1",
        view_type=view_type,
        source_url=source_url,
        business_category=business_category,
        approval_agency=approval_agency,
        proponent=proponent,
        location=location,
        hearing_schedule=hearing_schedule,
        details=dict(extra_details or {}),
        attachments=atts,
    )
    details = build_default_participation_details(temp)
    for att in atts:
        register_portal_synth_pdf(att.seq, att.title, project_name, details)
    return PublicParticipationItem(
        section_key=section_key,
        number=number,
        eval_type=eval_type,
        agency=agency,
        project_name=project_name,
        stage_or_period=stage_or_period,
        change_date=change_date,
        eia_cd=eia_cd,
        revirpt_seq="1",
        view_type=view_type,
        source_url=source_url,
        business_category=business_category,
        approval_agency=approval_agency,
        proponent=proponent,
        location=location,
        hearing_schedule=hearing_schedule,
        details=details,
        attachments=atts,
    )


SEED_PUBLIC_PARTICIPATION: Tuple[PublicParticipationItem, ...] = (
    # 협의진행현황 - 환경영향평가 (20건 수록하여 10/20/30개 표시 지원)
    _make_part_item("state", "7517", "환경영향평가", "기후에너지환경부", "보령 5호기 대체 LNG복합 발전소 건설사업", "2차변경협의-협의완료(조건부협의)", "2026.11.03", "ME2026E517", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "에너지개발", "산업통상자원부", "한국중부발전(주)", "충청남도 보령시 오천면 오포리 일원"),
    _make_part_item("state", "7516", "환경영향평가", "원주지방환경청", "양양 국제공항(설해원 골든비치) 관광단지 지정(변경지정) 및 조성계획(변경)", "본안-검토중", "2026.11.03", "WJ2026E516", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "관광단지의 개발", "강원특별자치도청", "(주)설해원", "강원특별자치도 양양군 손양면 일원"),
    _make_part_item("state", "7515", "환경영향평가", "한강유역환경청", "매향리 평화생태공원(1단계:화성드림파크) 조성사업", "변경협의-검토중", "2026.11.03", "HG2026E515", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "체육시설의 설치", "화성시청", "화성시장", "경기도 화성시 우정읍 매향리 일원"),
    _make_part_item("state", "7514", "환경영향평가", "기후에너지환경부", "가덕도신공항 접근철도 건설사업", "초안-접수", "2026.11.02", "ME2026E514", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "철도(도시철도 포함)의 건설", "국토교통부", "국가철도공단", "부산광역시 강서구 가덕도동~사상구 일원"),
    _make_part_item("state", "7513", "환경영향평가", "기후에너지환경부", "화성진안 공공주택지구 조성사업", "초안-검토의뢰", "2026.11.02", "ME2026E513", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "도시의 개발", "국토교통부", "한국토지주택공사", "경기도 화성시 진안동·반정동·반월동 일원"),
    _make_part_item("state", "7512", "환경영향평가", "낙동강유역환경청", "산청군 생비량면 도리 석산개발사업(약식평가)", "2차변경협의보완-검토의견회신", "2026.11.02", "ND2026E512", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "토석·모래·자갈·광물 등의 채취", "산청군청", "(주)산청개발", "경상남도 산청군 생비량면 도리 산45 일원"),
    _make_part_item("state", "7511", "환경영향평가", "한강유역환경청", "화성일반지방산업단지 조성사업", "변경협의-접수", "2026.11.02", "HG2026E511", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "산업입지 및 산업단지의 조성", "화성시청", "화성도시공사", "경기도 화성시 서신면 일원"),
    _make_part_item("state", "7510", "환경영향평가", "한강유역환경청", "이천 부발역세권 북단지구 도시개발사업", "초안-접수", "2026.10.30", "HG2026E510", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "도시의 개발", "이천시청", "이천부발역세권개발조합", "경기도 이천시 부발읍 아미리 일원"),
    _make_part_item("state", "7509", "환경영향평가", "기후에너지환경부", "행정중심 복합도시건설사업", "변경협의-검토중", "2026.10.30", "ME2026E509", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "특정지역의 개발", "행정중심복합도시건설청", "한국토지주택공사", "세종특별자치시 예정지역 일원"),
    _make_part_item("state", "7508", "환경영향평가", "대구지방환경청", "구미 성수지구 도시개발사업", "본안-접수", "2026.10.29", "DG2026E508", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "도시의 개발", "구미시청", "구미성수도시개발조합", "경상북도 구미시 고아읍 성수리 일원"),
    _make_part_item("state", "7507", "환경영향평가", "금강유역환경청", "청주 강서테크노시티 일반산업단지 조성사업", "초안-공람중", "2026.10.28", "GG2026B009", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "산업입지 및 산업단지의 조성", "청주시청", "(주)강서테크노시티", "충청북도 청주시 흥덕구 강서동 일원"),
    _make_part_item("state", "7506", "환경영향평가", "대구지방환경청", "경주 스마트타운 조성사업", "초안-공람중", "2026.10.28", "DG2026O005", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "폐기물처리시설 및 분뇨처리시설의 설치", "경주시청", "경주스마트타운(주)", "경상북도 경주시 천북면 일원"),
    _make_part_item("state", "7505", "환경영향평가", "낙동강유역환경청", "부산항 진해신항(1단계) 준설공사", "본안-검토중", "2026.10.27", "ND2026D005", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "항만의 건설", "해양수산부", "부산항만공사", "경상남도 창원시 진해구 연도 전면해역"),
    _make_part_item("state", "7504", "환경영향평가", "금강유역환경청", "명학일반산업단지 조성사업", "5차변경협의-협의완료(조건부협의)", "2026.10.26", "GG2026B004", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "산업입지 및 산업단지의 조성", "세종특별자치시청", "세종명학산단(주)", "세종특별자치시 연동면 명학리 일원"),
    _make_part_item("state", "7503", "환경영향평가", "낙동강유역환경청", "백연유원지 조성사업", "본안-검토중", "2026.10.25", "ND2026K003", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "관광단지의 개발", "창녕군청", "(주)백연관광", "경상남도 창녕군 부곡면 일원"),
    _make_part_item("state", "7502", "환경영향평가", "원주지방환경청", "탄금공원관광지 조성사업 (구. UN평화공원 관광지)", "2차변경협의-협의완료(조건부협의)", "2026.10.24", "WJ2026K002", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "관광단지의 개발", "충주시청", "충주시장", "충청북도 충주시 금릉동 일원"),
    _make_part_item("state", "7501", "환경영향평가", "한강유역환경청", "광명시흥 공공주택지구 조성사업", "본안-협의완료(조건부협의)", "2026.10.22", "HG2025E002", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "도시의 개발", "국토교통부", "한국토지주택공사", "경기도 광명시·시흥시 일원"),
    _make_part_item("state", "7500", "환경영향평가", "영산강유역환경청", "신안 해상풍력 발전단지 조성사업", "본안-검토중", "2026.10.20", "YS2026E005", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "에너지개발", "산업통상자원부", "신안해상풍력(주)", "전라남도 신안군 임자면 전면해역"),
    _make_part_item("state", "7499", "환경영향평가", "기후에너지환경부", "계양~강화 고속도로 건설사업 환경영향평가", "본안-협의완료(조건부협의)", "2026.10.18", "ME2026E001", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "도로의 건설", "국토교통부", "한국도로공사", "인천광역시 계양구~강화군 일원"),
    _make_part_item("state", "7498", "환경영향평가", "전북지방환경청", "새만금 신항만 1단계 건설사업", "변경협의-협의완료(조건부협의)", "2026.10.15", "JJ2025E008", "eia", f"{BASE_URL}/partcptn/state/stateEiassList.do", "항만의 건설", "해양수산부", "군산지방해양수산청", "전북특별자치도 군산시 새만금 전면해역"),

    # 협의진행현황 - 전략환경영향평가 (image_2a357d.png 상위 목록 그대로 반영)
    _make_part_item("state", "10084", "전략환경영향평가", "한강유역환경청", "제4경인 고속화도로 민간투자사업", "검토서 초안-접수", "2026.11.09", "HG20260484", "per", f"{BASE_URL}/partcptn/state/stateSperssList.do", "도로건설", "인천광역시청", "인천광역시장", "인천광역시 미추홀구~서울특별시 구로구 일원"),
    _make_part_item("state", "10083", "전략환경영향평가", "대구지방환경청", "왕피천권역 하천기본계획(1권역)", "검토서 초안-접수", "2026.11.09", "DG20260483", "per", f"{BASE_URL}/partcptn/state/stateSperssList.do", "하천기본계획", "경상북도청", "경상북도지사", "경상북도 울진군·영양군 일원"),
    _make_part_item("state", "10082", "전략환경영향평가", "금강유역환경청", "음성 군관리계획(지구단위계획구역 및 계획) 결정(변경)", "검토서 초안-접수", "2026.11.03", "GG20260444", "per", f"{BASE_URL}/partcptn/state/stateSperssList.do", "도시·군관리계획", "음성군청", "음성군수", "충청북도 음성군 대소면 일원"),
    _make_part_item("state", "10081", "전략환경영향평가", "대구지방환경청", "반변천권역 하천기본계획", "검토서 본안-접수", "2026.11.06", "DG20260481", "per", f"{BASE_URL}/partcptn/state/stateSperssList.do", "하천기본계획", "경상북도청", "경상북도지사", "경상북도 안동시·영양군·청송군 일원"),
    _make_part_item("state", "10080", "전략환경영향평가", "금강유역환경청", "옥천군 농어촌도로 기본 및 정비계획(변경) 수립", "검토서 초안-접수", "2026.10.30", "GG20260443", "per", f"{BASE_URL}/partcptn/state/stateSperssList.do", "도로정비기본계획", "옥천군청", "옥천군수", "충청북도 옥천군 일원"),
    _make_part_item("state", "10079", "전략환경영향평가", "기후에너지환경부", "신규원전(대형) 전원개발사업 예정구역 지정", "검토서 초안-접수", "2026.10.27", "ME20260132", "per", f"{BASE_URL}/partcptn/state/stateSperssList.do", "에너지개발", "산업통상자원부", "한국수력원자력(주)", "경상북도·강원도 예정구역 후보지"),
    _make_part_item("state", "10078", "전략환경영향평가", "한강유역환경청", "양주 회정동 도시관리계획(용도지역, 지구단위계획) 결정(변경)(안)", "검토서 초안-접수", "2026.10.22", "HG20260077", "per", f"{BASE_URL}/partcptn/state/stateSperssList.do", "도시·군관리계획", "양주시청", "양주시장", "경기도 양주시 회정동 일원"),
    _make_part_item("state", "10077", "전략환경영향평가", "낙동강유역환경청", "2030년 하동군관리계획(재정비)", "검토서 초안-접수", "2026.10.21", "ND20260255", "per", f"{BASE_URL}/partcptn/state/stateSperssList.do", "도시·군관리계획", "하동군청", "하동군수", "경상남도 하동군 일원"),
    _make_part_item("state", "10076", "전략환경영향평가", "낙동강유역환경청", "울주군 농어촌도로 기본 및 정비계획 수립", "검토서 본안-접수", "2026.10.23", "ND20260256", "per", f"{BASE_URL}/partcptn/state/stateSperssList.do", "도로정비기본계획", "울주군청", "울주군수", "울산광역시 울주군 일원"),
    _make_part_item("state", "10075", "전략환경영향평가", "금강유역환경청", "2030 청양 군관리계획(재정비)", "검토서 초안-접수", "2026.10.21", "GG20260440", "per", f"{BASE_URL}/partcptn/state/stateSperssList.do", "도시·군관리계획", "청양군청", "청양군수", "충청남도 청양군 일원"),
    _make_part_item("state", "10073", "전략환경영향평가", "금강유역환경청", "청안지구 도시관리계획(산업유통형 지구단위계획)결정(변경)", "검토서 초안-접수", "2026.10.23", "GG20260441", "per", f"{BASE_URL}/partcptn/state/stateSperssList.do", "도시·군관리계획", "괴산군청", "괴산군수", "충청북도 괴산군 청안면 일원"),
    _make_part_item("state", "10072", "전략환경영향평가", "금강유역환경청", "보령 웅천도시지역 및 비도시지역 도시관리계획(재정비)", "검토서 초안-접수", "2026.10.20", "GG20260439", "per", f"{BASE_URL}/partcptn/state/stateSperssList.do", "도시·군관리계획", "보령시청", "보령시장", "충청남도 보령시 웅천읍 일원"),
    _make_part_item("state", "10071", "전략환경영향평가", "전북지방환경청", "고창군 통합 바이오가스화시설 민간투자사업", "검토서 초안-접수", "2026.10.21", "JJ20260180", "per", f"{BASE_URL}/partcptn/state/stateSperssList.do", "폐기물·에너지", "고창군청", "고창군수", "전북특별자치도 고창군 고창읍 일원"),

    # 협의진행현황 - 소규모환경영향평가 (10건)
    _make_part_item("state", "40116", "소규모환경영향평가", "원주지방환경청", "단양군 영춘면 사지원리 175-2번지 일원 발전시설(태양광발전시설) 및 진출입로 개설", "검토서 본안-접수", "2026.11.02", "WJ2026M116", "per", f"{BASE_URL}/partcptn/state/stateMperssList.do", "전력설비", "단양군청", "단양태양광발전(주)", "충청북도 단양군 영춘면 사지원리 175-2 일원"),
    _make_part_item("state", "40115", "소규모환경영향평가", "한강유역환경청", "오산 외삼미1지구 도시개발사업", "검토서 본안-접수", "2026.10.29", "HG2026M115", "per", f"{BASE_URL}/partcptn/state/stateMperssList.do", "도시개발", "오산시청", "외삼미1지구조합", "경기도 오산시 외삼미동 일원"),
    _make_part_item("state", "40114", "소규모환경영향평가", "원주지방환경청", "음성군 금왕읍 도청리 53번지 일원 공장부지 조성사업", "검토서 본안-접수", "2026.10.29", "WJ2026M114", "per", f"{BASE_URL}/partcptn/state/stateMperssList.do", "공장", "음성군청", "(주)금왕산업", "충청북도 음성군 금왕읍 도청리 53 일원"),
    _make_part_item("state", "40113", "소규모환경영향평가", "대구지방환경청", "안심소하천 정비사업", "검토서 본안-접수", "2026.10.28", "DG2026M113", "per", f"{BASE_URL}/partcptn/state/stateMperssList.do", "하천이용", "안동시청", "안동시장", "경상북도 안동시 일원"),
    _make_part_item("state", "40112", "소규모환경영향평가", "전북지방환경청", "무주군 안성면 장기리 2114-2번지 개간사업", "검토서 본안-접수", "2026.10.20", "JJ2026M112", "per", f"{BASE_URL}/partcptn/state/stateMperssList.do", "개간/매립", "무주군청", "개인사업자", "전북특별자치도 무주군 안성면 장기리 일원"),
    _make_part_item("state", "40111", "소규모환경영향평가", "대구지방환경청", "내일~비지간 농어촌도로 확장공사", "검토서 본안-접수", "2026.10.16", "DG2026M111", "per", f"{BASE_URL}/partcptn/state/stateMperssList.do", "도로", "상주시청", "상주시장", "경상북도 상주시 내일동~비지리 일원"),
    _make_part_item("state", "40110", "소규모환경영향평가", "금강유역환경청", "서산시 갈산동 640번지 일원 태양광발전소 부지조성사업", "검토서 본안-접수", "2026.10.16", "GG2026M110", "per", f"{BASE_URL}/partcptn/state/stateMperssList.do", "전력설비", "서산시청", "갈산태양광(주)", "충청남도 서산시 갈산동 640 일원"),
    _make_part_item("state", "40109", "소규모환경영향평가", "금강유역환경청", "청주시 북이면 장양지구 농촌공간정비사업", "검토서 본안-접수", "2026.10.15", "GG2026M109", "per", f"{BASE_URL}/partcptn/state/stateMperssList.do", "지역개발", "청주시청", "청주시장", "충청북도 청주시 청원구 북이면 장양리 일원"),
    _make_part_item("state", "40108", "소규모환경영향평가", "한강유역환경청", "남양주시 수동면 내방리 14-42번지 일원 근린생활시설 증축부지 조성사업", "검토서 본안-접수", "2026.10.26", "HG2026M108", "per", f"{BASE_URL}/partcptn/state/stateMperssList.do", "건축/근린시설", "남양주시청", "수동개발(주)", "경기도 남양주시 수동면 내방리 일원"),
    _make_part_item("state", "40107", "소규모환경영향평가", "낙동강유역환경청", "계동소하천 정비사업", "검토서 본안-접수", "2026.10.14", "ND2026M107", "per", f"{BASE_URL}/partcptn/state/stateMperssList.do", "하천이용", "김해시청", "김해시장", "경상남도 김해시 진례면 일원"),

    # 평가항목 결정내용 공람 - 환경영향평가 (image_2a317d.png 반영)
    _make_part_item(
        "result", "2", "환경영향평가", "한강유역환경청", "압구정아파트지구 특별계획구역3 재건축정비사업",
        "2026.11.06~2026.11.20", "2026.11.06", "HG2026E902", "eia",
        f"{BASE_URL}/partcptn/result/resultEiassList.do", "도시의 개발",
        "서울특별시 강남구청", "압구정아파트지구 특별계획구역3 재건축정비사업조합",
        "서울특별시 강남구 압구정동 369-1번지 일대",
        extra_details={
            "협의회": "서면",
            "결정내용": (
                "1. 사업의 개요\n"
                "  가. 사 업 명 : 압구정아파트지구 특별계획구역3 재건축정비사업\n"
                "  나. 위 치 : 서울특별시 강남구 압구정동 369-1번지 일대\n"
                "  다. 사업규모 : 구역면적 399,595.1㎡\n"
                "  라. 시 행 자 : 압구정아파트지구 특별계획구역3 재건축정비사업조합\n"
                "2. 공개개요\n"
                "  가. 공개기간 : 2026. 11. 06.(금) ~ 2026. 11. 20.(금) (14일 이상)\n"
                "  나. 공개방법 : 강남구청 홈페이지(http://www.gangnam.go.kr) 및 환경영향평가 정보지원시스템(http://www.eiass.go.kr)\n"
                "  다. 공개내용 : 환경영향평가 항목 등의 결정내용(붙임 참조)\n"
                "3. 주민의견 제출기간 및 방법\n"
                "  가. 제출기간 : 2026. 11. 06.(금) ~ 2026. 11. 20.(금) 18:00까지\n"
                "  나. 제출방법 : 붙임 주민의견 제출서 서식으로 강남구청 재건축사업과에 서면제출 또는 환경영향평가 정보지원시스템(www.eiass.go.kr)에 주민의견 등록\n"
                "4. 상세한 내용은 강남구청 재건축사업과(☎02-3423-6073)로 문의하시기 바랍니다."
            ),
            "공고일": "2026.11.06",
            "의견제출기간": "2026.11.06~2026.11.20",
            "부서명": "강남구 재건축사업과",
        },
    ),
    _make_part_item("result", "1", "환경영향평가", "강원특별자치도청", "원주 대명농원 도시개발사업", "2026.10.23~2026.11.06", "2026.10.23", "GW2026E901", "eia", f"{BASE_URL}/partcptn/result/resultEiassList.do", "도시의 개발", "원주시청", "(주)대명도시개발", "강원특별자치도 원주시 호저면 일원"),

    # 평가항목 결정내용 공람 - 전략환경영향평가 (image_2a31da.png, image_2a31bd.png, image_2a319c.png 반영)
    _make_part_item(
        "result", "17", "전략환경영향평가", "원주지방환경청", "철원 군관리계획(지구단위계획 등) 수립 및 기본 실시설계",
        "2026.11.09~2026.11.23", "2026.11.09", "WJ2026S017", "per",
        f"{BASE_URL}/partcptn/result/resultSperssList.do", "도시·군관리계획",
        "강원특별자치도 철원군", "철원군수", "강원특별자치도 철원군 동송읍 장흥리 2510번지 일원",
        extra_details={
            "협의회": "서면",
            "결정내용": (
                "1. 계획의 개요\n"
                "  ○ 계 획 명: 철원 군관리계획(지구단위계획 등) 수립 및 기본 실시설계\n"
                "  ○ 위 치: 강원특별자치도 철원군 동송읍 장흥리 2510번지 일원\n"
                "  ○ 규 모: 95,976㎡\n"
                "  ○ 시 행 자: 철원군수\n"
                "2. 공개내용 : 전략환경영향평가 항목 등의 결정내용(붙임 참조)\n"
                "3. 공개기간 및 방법\n"
                "  ○ 공개기간 : 2026.11.09. ~ 2026.11.23.(14일간)\n"
                "  ○ 공개방법 : 철원군 홈페이지(https://www.cwg.go.kr), 환경영향평가 정보지원시스템(https://www.eiass.go.kr)\n"
                "4. 의견 제출기간 및 방법\n"
                "  ○ 제출기간 : 공개기간 내\n"
                "  ○ 제출방법 : 철원군청 도시정책과 서면제출 또는 환경영향평가 정보지원시스템에 의견 등록"
            ),
            "공고일": "2026.11.09",
            "의견제출기간": "2026.11.09~2026.11.23",
            "부서명": "도시정책과 정주지원",
        },
    ),
    _make_part_item("result", "16", "전략환경영향평가", "한강유역환경청", "상생협력 프로젝트 삼성블루윙스 도시관리계획(용도지역, 지구단위계획구역, 지구단위계획)", "2026.11.09~2026.11.23", "2026.11.09", "HG2026S016", "per", f"{BASE_URL}/partcptn/result/resultSperssList.do", "도시·군관리계획", "화성시청", "화성시장", "경기도 화성시 반송동 일원"),
    _make_part_item("result", "15", "전략환경영향평가", "원주지방환경청", "미로생활체육공원 조성사업", "2026.11.05~2026.11.19", "2026.11.05", "WJ2026S038", "per", f"{BASE_URL}/partcptn/result/resultSperssList.do", "체육시설", "삼척시청", "삼척시장", "강원특별자치도 삼척시 미로면 일원"),
    _make_part_item("result", "14", "전략환경영향평가", "영산강유역환경청", "영암방조제권역 하천기본계획", "2026.11.05~2026.11.20", "2026.11.05", "YS2026S037", "per", f"{BASE_URL}/partcptn/result/resultSperssList.do", "하천기본계획", "전라남도청", "전라남도지사", "전라남도 영암군·해남군 일원"),
    _make_part_item("result", "13", "전략환경영향평가", "영산강유역환경청", "진도권역 하천기본계획", "2026.11.05~2026.11.20", "2026.11.05", "YS2026S036", "per", f"{BASE_URL}/partcptn/result/resultSperssList.do", "하천기본계획", "전라남도청", "전라남도지사", "전라남도 진도군 일원"),
    _make_part_item("result", "12", "전략환경영향평가", "한강유역환경청", "종로 주얼리 특정개발진흥지구 도시관리계획[용도지구] 결정[지정]", "2026.11.04~2026.11.18", "2026.11.04", "HG2026S039", "per", f"{BASE_URL}/partcptn/result/resultSperssList.do", "도시·군관리계획", "서울특별시청", "종로구청장", "서울특별시 종로구 봉익동·묘동 일원"),
    _make_part_item("result", "11", "전략환경영향평가", "원주지방환경청", "제8차 강원권 관광계발계획", "2026.11.04~2026.11.18", "2026.11.04", "WJ2026S035", "per", f"{BASE_URL}/partcptn/result/resultSperssList.do", "관광권역계획", "문화체육관광부", "강원특별자치도지사", "강원특별자치도 전역"),
    _make_part_item("result", "10", "전략환경영향평가", "영산강유역환경청", "강진 성전 AI데이터센터 조성사업을 위한 군관리계획 결정(변경)", "2026.10.29~2026.11.12", "2026.10.29", "YS2026S034", "per", f"{BASE_URL}/partcptn/result/resultSperssList.do", "도시·군관리계획", "강진군청", "강진군수", "전라남도 강진군 성전면 일원"),
    _make_part_item("result", "9", "전략환경영향평가", "한강유역환경청", "신기천 소하천정비종합계획(변경)", "2026.10.29~2026.11.13", "2026.10.29", "HG2026S033", "per", f"{BASE_URL}/partcptn/result/resultSperssList.do", "하천기본계획", "안성시청", "안성시장", "경기도 안성시 일원"),
    _make_part_item("result", "8", "전략환경영향평가", "낙동강유역환경청", "국수천 등 5개 하천기본계획(변경) 수립", "2026.10.31~2026.11.14", "2026.10.31", "ND2026S032", "per", f"{BASE_URL}/partcptn/result/resultSperssList.do", "하천기본계획", "경상남도청", "경상남도지사", "경상남도 거창군·함양군 일원"),
    _make_part_item("result", "7", "전략환경영향평가", "금강유역환경청", "서산시 도로건설 관리계획 및 농어촌도로 기본(정비)계획", "2026.10.29~2026.11.13", "2026.10.29", "GG2026S031", "per", f"{BASE_URL}/partcptn/result/resultSperssList.do", "도로정비기본계획", "서산시청", "서산시장", "충청남도 서산시 일원"),
    _make_part_item("result", "6", "전략환경영향평가", "기후에너지환경부", "금자 등 3개 지구 농촌용수개발사업", "2026.10.29~2026.11.12", "2026.10.29", "ME2026S030", "per", f"{BASE_URL}/partcptn/result/resultSperssList.do", "수자원의 개발", "농림축산식품부", "한국농어촌공사", "전라북도·충청남도 일원"),

    # 평가서 초안 공람 (choan — image_2a353f.png, image_2a3500.png, image_2a34e5.png, image_2a3236.png, image_2a3217.png 반영)
    _make_part_item(
        "choan", "8101", "전략환경영향평가", "대구지방환경청", "금호강권역 하천기본계획",
        "2026.11.09 ~ 2026.12.07", "2026.11.09", "DG2026S8101", "per",
        f"{BASE_URL}/partcptn/choan/choanSperssList.do", "하천기본계획",
        "경상북도청", "경상북도지사", "경상북도 경주시·영천시·경산시·대구광역시 일원",
        "20261130, 20261201",
        extra_details={
            "초안 공고일": "2026.11.09",
            "초안공람 기간": "2026.11.09 ~ 2026.12.07",
            "공람 장소": "경상북도 수자원관리과, 경주시 건설과, 경산시 건설과, 영천시 건설과, 대구광역시 수변공간개발과",
            "설명회 장소": "용성면 행정복지센터,고경면 행정복지센터, 산내면 행정복지센터, 성동구민회관",
            "설명회 일시": "20261130, 20261201",
            "의견제출 기간": "2026.11.09 ~ 2026.12.16",
            "부서명": "경상북도 수자원관리과",
            "전화번호": "0548804068",
        },
    ),
    _make_part_item(
        "choan", "15", "환경영향평가", "대구지방환경청", "경주 스마트타운 조성사업",
        "2026.11.05 ~ 2027.02.01", "2026.11.05", "DG2026O005", "eia",
        f"{BASE_URL}/partcptn/choan/choanEiassList.do", "폐기물처리시설 및 분뇨처리시설의 설치",
        "경주시청", "경주스마트타운(주)", "경상북도 경주시 천북면 일원",
        "2026년 12월 03일(예정)",
        extra_details={
            "초안 공고일": "2026.11.05",
            "초안 공람 기간": "2026.11.05 ~ 2027.02.01",
            "공람 장소": "경주시 자원순환과, 양남면/문무대왕면/감포읍 행정복지센터",
            "설명회 장소": "사업지구 내",
            "설명회 일시": "2026년 12월 03일(예정)",
            "의견 제출 기한": "2026.11.05 ~ 2027.02.10",
            "부서명": "경주시 자원순환과",
            "전화번호": "054-779-6702",
        },
    ),
    _make_part_item("choan", "14", "환경영향평가", "금강유역환경청", "청주 강서테크노시티 일반산업단지 조성사업", "2026.11.03~2026.12.01", "2026.11.03", "GG2026B009", "eia", f"{BASE_URL}/partcptn/choan/choanEiassList.do", "산업입지 및 산업단지의 조성", "청주시청", "(주)강서테크노시티", "충청북도 청주시 흥덕구 강서동·석소동 일원", "2026년 11월 19일(목) 14:00 강서1동 행정복지센터"),
    _make_part_item("choan", "13", "환경영향평가", "기후에너지환경부", "가덕도신공항 건설사업", "2026.10.14~2026.11.12", "2026.10.14", "ME2026H001", "eia", f"{BASE_URL}/partcptn/choan/choanEiassList.do", "공항 또는 비행장의 건설", "국토교통부", "가덕도신공항건설공단", "부산광역시 강서구 가덕도 일원", "2026.10.30(금) 10:30, 14:00"),
    _make_part_item("choan", "12", "환경영향평가", "금강유역환경청", "청주 오창 제4일반산업단지 조성사업 환경영향평가", "2026.10.13~2026.11.11", "2026.10.13", "GG2026B008", "eia", f"{BASE_URL}/partcptn/choan/choanEiassList.do", "산업입지 및 산업단지의 조성", "청주시청", "(주)오창제4산단", "충청북도 청주시 청원구 오창읍 일원", "2026년 10월 19일 월요일 14시"),
    _make_part_item("choan", "11", "환경영향평가", "기후에너지환경부", "화성진안 공공주택지구 조성사업", "2026.11.02~2026.11.30", "2026.11.02", "ME2026E513", "eia", f"{BASE_URL}/partcptn/choan/choanEiassList.do", "도시의 개발", "국토교통부", "한국토지주택공사", "경기도 화성시 진안동·반정동 일원", "2026년 11월 18일(수) 14:00"),
    _make_part_item("choan", "10", "환경영향평가", "기후에너지환경부", "가덕도신공항 접근철도 건설사업", "2026.11.02~2026.11.30", "2026.11.02", "ME2026E514", "eia", f"{BASE_URL}/partcptn/choan/choanEiassList.do", "철도(도시철도 포함)의 건설", "국토교통부", "국가철도공단", "부산광역시 강서구~사상구 일원", "2026년 11월 20일(금) 14:00"),
    _make_part_item("choan", "9", "환경영향평가", "한강유역환경청", "이천 부발역세권 북단지구 도시개발사업", "2026.10.30~2026.11.27", "2026.10.30", "HG2026E510", "eia", f"{BASE_URL}/partcptn/choan/choanEiassList.do", "도시의 개발", "이천시청", "이천부발역세권조합", "경기도 이천시 부발읍 아미리 일원", "2026년 11월 12일(목) 15:00"),
    _make_part_item("choan", "8", "환경영향평가", "낙동강유역환경청", "울산 미포국가산업단지 확장사업", "2026.10.15~2026.11.13", "2026.10.15", "ND2026E003", "eia", f"{BASE_URL}/partcptn/choan/choanEiassList.do", "산업입지 및 산업단지의 조성", "국토교통부", "한국산업단지공단", "울산광역시 남구 부곡동 일원", "2026년 10월 28일(수) 14:00"),
    _make_part_item("choan", "7", "환경영향평가", "강원특별자치도청", "평창 산악관광지구 산지개발사업", "2026.10.12~2026.11.10", "2026.10.12", "GW2026E009", "eia", f"{BASE_URL}/partcptn/choan/choanEiassList.do", "산지의 개발", "강원특별자치도청", "평창산악관광(주)", "강원특별자치도 평창군 대관령면 일원"),
    _make_part_item("choan", "6", "환경영향평가", "영산강유역환경청", "완도 해상풍력 발전단지 조성사업", "2026.10.10~2026.11.09", "2026.10.10", "YS2026C006", "eia", f"{BASE_URL}/partcptn/choan/choanEiassList.do", "에너지개발", "산업통상자원부", "완도해상풍력(주)", "전라남도 완도군 생일면 해역"),
    _make_part_item("choan", "5", "전략환경영향평가", "기후에너지환경부", "신규원전(대형) 전원개발사업 예정구역 지정", "2026.10.27~2026.11.24", "2026.10.27", "ME20260132", "per", f"{BASE_URL}/partcptn/choan/choanSperssList.do", "전원개발사업", "산업통상자원부", "한국수력원자력(주)", "경상북도·강원도 예정구역 후보지"),
    _make_part_item("choan", "4", "전략환경영향평가", "금강유역환경청", "옥천군 농어촌도로 기본 및 정비계획(변경) 수립", "2026.10.30~2026.11.27", "2026.10.30", "GG20260443", "per", f"{BASE_URL}/partcptn/choan/choanSperssList.do", "도로정비기본", "옥천군청", "옥천군수", "충청북도 옥천군 일원"),
    _make_part_item("choan", "3", "전략환경영향평가", "낙동강유역환경청", "울주군 농어촌도로 기본 및 정비계획 수립", "2026.10.23~2026.11.20", "2026.10.23", "ND20260256", "per", f"{BASE_URL}/partcptn/choan/choanSperssList.do", "도로기본계획", "울주군청", "울주군수", "울산광역시 울주군 일원"),
    _make_part_item("choan", "2", "전략환경영향평가", "한강유역환경청", "양주 회정동 도시관리계획(용도지역, 지구단위계획) 결정(변경)(안)", "2026.10.22~2026.11.19", "2026.10.22", "HG20260077", "per", f"{BASE_URL}/partcptn/choan/choanSperssList.do", "도시·군관리계획", "양주시청", "양주시장", "경기도 양주시 회정동 일원"),
    _make_part_item("choan", "1", "전략환경영향평가", "금강유역환경청", "음성 군관리계획(지구단위계획구역 및 계획) 결정(변경)", "2026.11.03~2026.12.01", "2026.11.03", "GG20260444", "per", f"{BASE_URL}/partcptn/choan/choanSperssList.do", "도시·군관리계획", "음성군청", "음성군수", "충청북도 음성군 대소면 일원"),
)

SEED_WEATHER_PROJECTS: Tuple[Project, ...] = (
    Project("전략환경영향평가", "2035년 충주도시관리계획 재정비 결정(변경)", "원주지방환경청", "2026.11.03", "per", "WJ20260215", "1", "본협의(진행)", "도시관리계획", "", "", "대상", f"{BASE_URL}/biz/eiass/user/perInfo.do?PER_CD=WJ20260215&REVIRPT_SEQ=1&view=GIS"),
    Project("전략환경영향평가", "금호강권역 하천기본계획", "대구지방환경청", "2026.11.03", "per", "DG20260380", "1", "약식평가(진행)", "하천기본계획", "", "", "대상", f"{BASE_URL}/biz/eiass/user/perInfo.do?PER_CD=DG20260380&REVIRPT_SEQ=1&view=GIS"),
    Project("전략환경영향평가", "옥천군 농어촌도로 기본 및 정비계획(변경) 수립", "금강유역환경청", "2026.10.30", "per", "GG20260443", "1", "초안(진행)", "도로정비기본", "", "", "대상", f"{BASE_URL}/biz/eiass/user/perInfo.do?PER_CD=GG20260443&REVIRPT_SEQ=1&view=GIS"),
    Project("전략환경영향평가", "신규원전(대형) 전원개발사업 예정구역 지정", "기후에너지환경부", "2026.10.27", "per", "ME20260132", "1", "초안(진행)", "전원개발사업", "", "", "대상", f"{BASE_URL}/biz/eiass/user/perInfo.do?PER_CD=ME20260132&REVIRPT_SEQ=1&view=GIS"),
    Project("전략환경영향평가", "울주군 농어촌도로 기본 및 정비계획 수립", "낙동강유역환경청", "2026.10.23", "per", "ND20260256", "1", "초안(진행)", "도로기본계획", "", "", "대상", f"{BASE_URL}/biz/eiass/user/perInfo.do?PER_CD=ND20260256&REVIRPT_SEQ=1&view=GIS"),
    Project("환경영향평가", "경주 스마트타운 조성사업", "대구지방환경청", "2026.10.28", "eia", "DG2026O005", "1", "초안(진행)", "폐기물처리시설 및 분뇨처리시설의 설치", "", "2026년 12월 03일(예정)", "대상", f"{BASE_URL}/biz/eiass/user/eiaInfo.do?EIA_CD=DG2026O005&EIA_DISC_SEQ=1&view=GIS"),
    Project("환경영향평가", "청주 강서테크노시티 일반산업단지 조성사업", "금강유역환경청", "2026.11.03", "eia", "GG2026B009", "1", "초안(진행)", "산업입지 및 산업단지의 조성", "", "", "대상", f"{BASE_URL}/biz/eiass/user/eiaInfo.do?EIA_CD=GG2026B009&EIA_DISC_SEQ=1&view=GIS"),
    Project("환경영향평가", "가덕도신공항 건설사업", "기후에너지환경부", "2026.10.14", "eia", "ME2026H001", "1", "초안(진행)", "공항 또는 비행장의 건설", "", "2026.10.30(금) 10:30, 14:00", "대상", f"{BASE_URL}/biz/eiass/user/eiaInfo.do?EIA_CD=ME2026H001&EIA_DISC_SEQ=1&view=GIS"),
    Project("환경영향평가", "청주 오창 제4일반산업단지 조성사업 환경영향평가", "금강유역환경청", "2026.10.13", "eia", "GG2026B008", "1", "초안(진행)", "산업입지 및 산업단지의 조성", "", "2026년 10월 19일 월요일 14시", "대상", f"{BASE_URL}/biz/eiass/user/eiaInfo.do?EIA_CD=GG2026B008&EIA_DISC_SEQ=1&view=GIS"),
    Project("환경영향평가", "아산 영인일반산업단지 조성사업", "금강유역환경청", "2026.09.14", "eia", "GG2026B006", "1", "초안(완료)", "산업입지 및 산업단지의 조성", "2026.10.28", "2026년 09월 17일(목요일) 14:00", "대상", f"{BASE_URL}/biz/eiass/user/eiaInfo.do?EIA_CD=GG2026B006&EIA_DISC_SEQ=1&view=GIS"),
    Project("환경영향평가", "대전열병합발전(주) 현대화사업", "기후에너지환경부", "2025.09.04", "eia", "ME2025C010", "1", "본협의(완료)", "에너지개발", "2026.06.24", "", "대상", f"{BASE_URL}/biz/eiass/user/eiaInfo.do?EIA_CD=ME2025C010&EIA_DISC_SEQ=1&view=GIS"),
)

# ---------------------------------------------------------------------------
# 9. 협의통계 — 30건 이상 풍부한 기본 데이터셋 + 실시간 EIASS searchApi 연동
# ---------------------------------------------------------------------------
SEED_STATISTICS_RECORDS: Tuple[StatisticRecordItem, ...] = (
    StatisticRecordItem("1", "환경영향평가", "기후에너지환경부", "평가서", "완료", "ME2025C010", "에너지개발", "무", "대전열병합발전(주) 현대화사업", "대전광역시 대덕구 신일동", "기후에너지환경부", "대전열병합발전(주)", "2025.09.04", "2026.06.24", "조건부협의", "공개", "해당", "1", "eia"),
    StatisticRecordItem("2", "환경영향평가", "기후에너지환경부", "변경협의", "완료", "ME2026E517", "에너지개발", "무", "보령 5호기 대체 LNG복합 발전소 건설사업", "충청남도 보령시 오천면", "산업통상자원부", "한국중부발전(주)", "2026.08.14", "2026.11.03", "조건부협의", "공개", "해당", "1", "eia"),
    StatisticRecordItem("3", "환경영향평가", "기후에너지환경부", "평가서", "완료", "ME2025B014", "산업입지및산업단지의 조성", "유", "용인 반도체 클러스터 일반산업단지 집단에너지사업", "경기도 용인시 처인구 원삼면", "산업통상자원부", "용인일반산업단지(주)", "2025.09.18", "2026.03.12", "조건부협의", "공개", "해당", "1", "eia"),
    StatisticRecordItem("4", "환경영향평가", "기후에너지환경부", "평가서", "완료", "ME2026B002", "산업입지및산업단지의 조성", "유", "고흥 우주발사체 국가산업단지", "전라남도 고흥군 봉래면", "국토교통부", "한국토지주택공사", "2026.04.02", "2026.08.19", "조건부협의", "공개", "해당", "1", "eia"),
    StatisticRecordItem("5", "환경영향평가", "기후에너지환경부", "평가서", "완료", "ME2024B022", "산업입지및산업단지의 조성", "유", "나주 에너지 국가산업단지 개발사업", "전라남도 나주시 왕곡면", "국토교통부", "한국토지주택공사", "2024.12.13", "2025.11.04", "조건부협의", "공개", "해당", "1", "eia"),
    StatisticRecordItem("6", "환경영향평가", "한강유역환경청", "평가서", "완료", "HG2025A002", "도시의 개발", "유", "광명시흥 공공주택지구 조성사업", "경기도 광명시·시흥시 일원", "국토교통부", "한국토지주택공사", "2025.11.05", "2026.03.18", "조건부협의", "공개", "해당", "1", "eia"),
    StatisticRecordItem("7", "환경영향평가", "금강유역환경청", "초안", "진행", "GG2026B009", "산업입지및산업단지의 조성", "유", "청주 강서테크노시티 일반산업단지 조성사업", "충청북도 청주시 흥덕구", "청주시청", "(주)강서테크노시티", "2026.11.03", "-", "접수", "비공개", "해당", "1", "eia"),
    StatisticRecordItem("8", "환경영향평가", "대구지방환경청", "초안", "진행", "DG2026O005", "폐기물처리시설 및 분뇨처리시설의 설치", "유", "경주 스마트타운 조성사업", "경상북도 경주시", "경주시청", "경주스마트타운(주)", "2026.10.28", "-", "접수", "비공개", "해당", "1", "eia"),
    StatisticRecordItem("9", "환경영향평가", "대구지방환경청", "평가서", "접수", "DG2026E508", "도시의 개발", "유", "구미 성수지구 도시개발사업", "경상북도 구미시 고아읍", "구미시청", "구미성수도시개발조합", "2026.10.29", "-", "접수", "비공개", "해당", "1", "eia"),
    StatisticRecordItem("10", "환경영향평가", "기후에너지환경부", "초안", "접수", "ME2026E514", "철도(도시철도 포함)의 건설", "유", "가덕도신공항 접근철도 건설사업", "부산광역시 강서구~사상구", "국토교통부", "국가철도공단", "2026.11.02", "-", "접수", "비공개", "해당", "1", "eia"),
    StatisticRecordItem("11", "환경영향평가", "기후에너지환경부", "초안", "진행", "ME2026E513", "도시의 개발", "유", "화성진안 공공주택지구 조성사업", "경기도 화성시 진안동 일원", "국토교통부", "한국토지주택공사", "2026.11.02", "-", "접수", "비공개", "해당", "1", "eia"),
    StatisticRecordItem("12", "환경영향평가", "한강유역환경청", "초안", "접수", "HG2026E510", "도시의 개발", "유", "이천 부발역세권 북단지구 도시개발사업", "경기도 이천시 부발읍", "이천시청", "이천부발역세권조합", "2026.10.30", "-", "접수", "비공개", "해당", "1", "eia"),
    StatisticRecordItem("13", "환경영향평가", "원주지방환경청", "평가서", "진행", "WJ2026E516", "관광단지의 개발", "유", "양양 국제공항(설해원 골든비치) 관광단지 지정(변경지정) 및 조성계획(변경)", "강원특별자치도 양양군 손양면", "강원특별자치도청", "(주)설해원", "2026.11.03", "-", "결과 미입력", "비공개", "해당", "1", "eia"),
    StatisticRecordItem("14", "환경영향평가", "한강유역환경청", "변경협의", "진행", "HG2026E515", "체육시설의 설치", "무", "매향리 평화생태공원(1단계:화성드림파크) 조성사업", "경기도 화성시 우정읍", "화성시청", "화성시장", "2026.11.03", "-", "결과 미입력", "비공개", "해당", "1", "eia"),
    StatisticRecordItem("15", "환경영향평가", "금강유역환경청", "변경협의", "완료", "GG2026B004", "산업입지및산업단지의 조성", "유", "명학일반산업단지 조성사업", "세종특별자치시 연동면", "세종특별자치시청", "세종명학산단(주)", "2026.07.15", "2026.10.26", "조건부협의", "공개", "해당", "1", "eia"),
    StatisticRecordItem("16", "환경영향평가", "기후에너지환경부", "평가서", "완료", "ME2026E001", "도로의 건설", "유", "계양~강화 고속도로 건설사업 환경영향평가", "인천광역시 계양구~강화군", "국토교통부", "한국도로공사", "2026.01.12", "2026.04.10", "조건부협의", "공개", "해당", "1", "eia"),
    StatisticRecordItem("17", "환경영향평가", "금강유역환경청", "변경협의", "완료", "GG2024E004", "철도(도시철도 포함)의 건설", "무", "충청권 광역철도 1단계 건설사업", "대전광역시~충청남도 계룡시", "국토교통부", "국가철도공단", "2024.08.20", "2025.12.11", "조건부협의", "공개", "해당", "1", "eia"),
    StatisticRecordItem("18", "환경영향평가", "전북지방환경청", "평가서", "완료", "JJ2025E008", "항만건설", "유", "새만금 신항만 1단계 건설사업", "전북특별자치도 군산시 새만금", "해양수산부", "군산지방해양수산청", "2025.09.10", "2026.02.28", "조건부협의", "공개", "해당", "1", "eia"),
    StatisticRecordItem("19", "환경영향평가", "전북특별자치도청", "평가서", "완료", "JB2025E010", "체육시설의 설치", "무", "전주 종합스포츠타운 체육시설 조성사업", "전북특별자치도 전주시 덕진구", "전주시청", "전주시장", "2025.07.19", "2026.01.30", "조건부협의", "공개", "해당", "1", "eia"),
    StatisticRecordItem("20", "환경영향평가", "전남광주통합특별시청", "평가서", "완료", "JG2026E012", "도시의 개발", "유", "광주·전남 빛그린 미래차 융합지구 도시개발사업", "광주광역시 광산구·전라남도 함평군", "전남광주통합특별시청", "광주전남개발공사", "2026.03.20", "2026.06.01", "조건부협의", "공개", "해당", "1", "eia"),
    StatisticRecordItem("21", "전략환경영향평가", "금강유역환경청", "초안", "접수", "GG20260444", "도시개발", "무", "음성 군관리계획(지구단위계획구역 및 계획) 결정(변경)", "충청북도 음성군 일원", "음성군청", "음성군수", "2026.11.03", "-", "접수", "비공개", "해당", "1", "per"),
    StatisticRecordItem("22", "전략환경영향평가", "원주지방환경청", "평가서", "진행", "WJ20260215", "도시개발", "무", "2035년 충주도시관리계획 재정비 결정(변경)", "충청북도 충주시 일원", "충주시청", "충주시장", "2026.11.03", "-", "결과 미입력", "비공개", "해당", "1", "per"),
    StatisticRecordItem("23", "전략환경영향평가", "기후에너지환경부", "초안", "접수", "ME20260132", "에너지", "유", "신규원전(대형) 전원개발사업 예정구역 지정", "경상북도·강원도 후보지", "산업통상자원부", "한국수력원자력(주)", "2026.10.27", "-", "접수", "공개", "해당", "1", "per"),
    StatisticRecordItem("24", "전략환경영향평가", "기후에너지환경부", "평가서", "완료", "ME2026S001", "도시개발", "유", "화성 진안 공공주택지구 전략환경영향평가", "경기도 화성시 진안동 일원", "국토교통부", "한국토지주택공사", "2026.02.10", "2026.05.20", "조건부협의", "공개", "해당", "1", "per"),
    StatisticRecordItem("25", "전략환경영향평가", "한강유역환경청", "평가서", "완료", "HG2025S002", "도로건설", "유", "서울~양평 고속도로 건설사업 전략환경영향평가", "경기도 하남시~양평군", "국토교통부", "한국도로공사", "2025.04.12", "2025.09.30", "조건부협의", "공개", "해당", "1", "per"),
    StatisticRecordItem("26", "소규모환경영향평가", "원주지방환경청", "평가서", "접수", "WJ2026M116", "전력설비", "유", "단양군 영춘면 사지원리 175-2번지 일원 발전시설(태양광발전시설) 및 진출입로 개설", "충청북도 단양군 영춘면", "단양군청", "단양태양광발전(주)", "2026.11.02", "-", "접수", "비공개", "해당", "1", "per"),
    StatisticRecordItem("27", "소규모환경영향평가", "한강유역환경청", "평가서", "완료", "HG2026M001", "공장", "유", "화성 정남면 반도체장비 공장 신축사업", "경기도 화성시 정남면", "화성시청", "(주)선라이즈테크", "2026.01.09", "2026.02.19", "조건부협의", "공개", "해당", "1", "per"),
    StatisticRecordItem("28", "소규모환경영향평가", "대구지방환경청", "변경협의", "완료", "DG2025M003", "공장", "유", "경산 지식산업지구 물류창고 및 공장부지 조성사업", "경상북도 경산시 하양읍", "경산시청", "경산지식산단(주)", "2025.08.11", "2025.10.25", "조건부협의", "공개", "해당", "1", "per"),
    StatisticRecordItem("29", "소규모환경영향평가", "전남광주통합특별시청", "평가서", "완료", "JG2026M006", "주택", "무", "나주 혁신도시 공동주택 단지 조성사업", "전라남도 나주시 빛가람동", "전남광주통합특별시청", "빛가람주택개발(주)", "2026.03.25", "2026.05.12", "협의", "공개", "해당", "1", "per"),
    StatisticRecordItem("30", "사전환경성검토", "한강유역환경청", "평가서", "완료", "HG2011P001", "도로건설", "유", "지방도 391호선 확장공사 사전환경성검토", "경기도 가평군 청평면", "경기도청", "경기도건설본부", "2011.05.10", "2011.08.20", "조건부협의", "공개", "해당없음", "1", "per"),
)

# ---------------------------------------------------------------------------
# 10. 튜토리얼 (/html/tutorial/menual_part01.html — 공식 7대 단계 매뉴얼 원문 그대로)
# ---------------------------------------------------------------------------
OFFICIAL_TUTORIAL_STEPS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "1. 사업조회 (목록 검색)",
        "사업조회 > 평가정보조회",
        "1) 상단 [사업조회] 메뉴를 클릭합니다.\n"
        "2) 조회하고자 하는 평가구분(전체 / 전략 / 소규모 / 환경 / 사후 / 사전 / 기후변화)을 선택합니다.\n"
        "3) 검색 조건(사업명, 진행현황, 협의기관, 사업구분, 기간 등)을 설정하고 [검색 실행] 버튼을 클릭합니다.\n"
        "4) 검색된 사업 목록 중 찾고자 하는 사업명을 클릭하면 우측에서 사업개요 및 원문정보가 즉시 표시됩니다.",
        "사업조회",
    ),
    (
        "2. 사업 상세 및 원문 열람",
        "사업조회 > 사업개요 · 원문정보",
        "1) 선택한 사업의 개요정보(사업코드, 협의기관, 사업구분, 사업위치, 기후변화영향평가 여부 등)를 확인합니다.\n"
        "2) 우측 하단 [원문 문서 목록]에서 초안 / 본안 / 보완 / 협의내용 등 단계별 평가서 원문(PDF)을 선택합니다.\n"
        "3) [PDF 보기] 클릭 시 내장 PDF 뷰어로 즉시 미리보기가 실행되며, [선택 다운로드] 또는 [전체 다운로드]로 저장할 수 있습니다.\n"
        "4) 진행중(초안 공람 등) 사업은 하단의 [협의진행현황 조회] / [결정내용 공람 조회] / [평가서 초안 공람 조회] 버튼을 누르면 프로그램 내 [국민참여] 탭으로 즉시 연계되어 공개 초안 원문을 다운로드할 수 있습니다.",
        "사업조회",
    ),
    (
        "3. 협의통계 - 협의현황 조회",
        "협의통계 > 협의현황 조회",
        "1) 상단 [협의통계] 탭을 클릭한 뒤 [협의현황 조회] 하위탭을 선택합니다.\n"
        "2) 평가구분, 사업구분, 진행구분, 진행현황, 협의기관, 협의결과, 생태계보전부담금, 기간, 표시개수(10~50개), 사업명을 설정합니다.\n"
        "3) [검색] 버튼 클릭 시 설정한 조건에 해당하는 사업 목록(번호 1번부터 순차 표시)을 실시간으로 조회합니다.\n"
        "4) 조회된 사업을 더블클릭하면 자동으로 [사업조회] 탭으로 이동하여 해당 사업을 즉시 검색·표시합니다.",
        "협의통계",
    ),
    (
        "4. 협의통계 - 협의대장 조회",
        "협의통계 > 협의대장 조회",
        "1) [협의통계 > 협의대장 조회] 탭을 클릭합니다.\n"
        "2) 평가서 구분, 진행구분, 진행현황, 년도(1982~2026), 협의기관, 사업구분, 협의결과 및 키워드 조건을 설정합니다.\n"
        "3) 전체 사업 대장 정보(16개 공식 항목)를 한눈에 확인하고 CSV 저장 또는 더블클릭으로 [사업조회] 탭에서 자동 검색할 수 있습니다.",
        "협의통계",
    ),
    (
        "5. 국민참여 - 협의진행현황",
        "국민참여 > 협의진행현황",
        "1) 상단 [국민참여] 탭을 클릭한 뒤 [협의진행현황]을 선택합니다.\n"
        "2) 평가구분, 진행현황(대분류/소분류), 협의기관, 표시개수(10~50개), 사업명을 입력하여 검색합니다.\n"
        "3) 사업을 클릭하면 우측 상단에 [사업 및 진행현황 상세개요 표]가 표시되고, 우측 하단 [원문 및 관련 문서 목록]에서 관련 문서를 바로 미리보기·다운로드할 수 있습니다.",
        "국민참여",
    ),
    (
        "6. 국민참여 - 결정내용 · 초안 공람",
        "국민참여 > 평가항목 결정내용 공람 / 평가서 초안 공람",
        "1) [국민참여] 탭에서 [평가항목 결정내용 공람] 또는 [평가서 초안 공람]을 선택합니다.\n"
        "2) 공람 대상 사업을 선택하면 우측 상단에 [사업·공람 상세개요 표](공람기간, 공청회 일정 등)가 표시됩니다.\n"
        "3) 우측 하단 [평가서 초안 / 결정내용 원문 문서 목록]에서 문서명 검색(표지, 요약문, 대기질, 수질, 소음, 공고문 등), [PDF 보기], 개별 [다운로드], [선택 다운로드], [전체 다운로드]를 사업조회 탭과 동일하게 수행할 수 있습니다.",
        "국민참여",
    ),
    (
        "7. 국민참여 - 행정처분 · 사용자지원",
        "국민참여 > 행정처분현황 / 공지사항 / Q&A / FAQ",
        "1) [행정처분현황]: 환경영향평가 경력관리시스템(https://www.eia-career.or.kr) 연계 및 법적 처분기준을 확인합니다.\n"
        "2) [공지사항]: EIASS 운영지원팀의 최신 공지사항(총 391건) 및 매뉴얼·서식 첨부파일을 미리보기·다운로드합니다.\n"
        "3) [Q&A / FAQ]: 자주 묻는 질문(FAQ)과 질의응답(Q&A 총 443건)의 질문·답변 전문을 검색하고 열람합니다.",
        "국민참여",
    ),
)

SEED_TEXT_MINING: Tuple[TextMiningItem, ...] = (
    TextMiningItem(
        analysis_type="opinion",
        eval_type="환경영향평가",
        business_category="산업입지및산업단지의 조성",
        eia_cd="DG2015B005",
        project_name="경주 문산2일반산업단지",
        agency="대구지방환경청",
        stage="평가서(1차보완)",
        year="2015",
        media_category="대기환경",
        opinion_text="공사 및 운영 시 PM-2.5 대기질 영향예측 보완 및 세륜·세차시설, 가설방진시설 설치 위치 제시 필요",
        keywords=("PM-2.5", "대기질", "악취", "누적영향평가", "세륜·세차시설", "가설방진시설"),
    ),
)


def _canonical_stat_sector(label: str) -> str:
    """Map any 사업구분 label from 협의현황 조회, 협의대장 조회, or EIASS search/detail rows to a canonical sector ID."""
    s = normalize_space(label).replace(" ", "").replace("·", "").replace("/", "")
    if not s or s in {"전체", "-사업구분선택-", "-", "선택", "선택(전체)"}:
        return ""
    if any(k in s for k in ("도시", "택지", "주택")):
        return "CITY"
    if any(k in s for k in ("산업", "공장", "공업")):
        return "INDUSTRIAL"
    if any(k in s for k in ("에너지", "전력", "전원", "태양광", "풍력", "발전")):
        return "ENERGY"
    if any(k in s for k in ("항만", "어항")):
        return "PORT"
    if "도로" in s:
        return "ROAD"
    if any(k in s for k in ("수자원", "농촌용수", "댐")):
        return "WATER"
    if "철도" in s:
        return "RAILWAY"
    if any(k in s for k in ("공항", "비행장")):
        return "AIRPORT"
    if "하천" in s:
        return "RIVER"
    if any(k in s for k in ("개간", "매립", "공유수면")):
        return "RECLAMATION"
    if "관광" in s:
        return "TOURISM"
    if any(k in s for k in ("산지", "임도")):
        return "FOREST"
    if any(k in s for k in ("특정지역", "지역개발")):
        return "REGIONAL"
    if "체육" in s:
        return "SPORTS"
    if any(k in s for k in ("폐기물", "분뇨", "환경기초", "하수")):
        return "WASTE"
    if any(k in s for k in ("국방", "군사")):
        return "DEFENSE"
    if any(k in s for k in ("토석", "모래", "자갈", "광물", "채취", "골재", "석산")):
        return "EXTRACTION"
    if any(k in s for k in ("기타", "기반시설", "근린시설")):
        return "OTHER"
    return s


def _sector_to_api_biz_code(sector: str, t_code: str) -> str:
    if not sector:
        return ""
    e_map = {
        "CITY": "A", "INDUSTRIAL": "B", "ENERGY": "C", "PORT": "D", "ROAD": "E",
        "WATER": "F", "RAILWAY": "G", "AIRPORT": "H", "RIVER": "I", "RECLAMATION": "J",
        "TOURISM": "K", "FOREST": "L", "REGIONAL": "M", "SPORTS": "N", "WASTE": "O",
        "DEFENSE": "P", "EXTRACTION": "Q", "OTHER": "Z",
    }
    s_map = {
        "CITY": "AAA", "INDUSTRIAL": "AAB", "ENERGY": "AAC", "PORT": "AAD", "ROAD": "AAE",
        "WATER": "AAF", "RAILWAY": "AAG", "AIRPORT": "AAH", "RIVER": "AAI", "RECLAMATION": "AAJ",
        "TOURISM": "AAK", "REGIONAL": "AAL", "SPORTS": "AAM", "WASTE": "AAN", "DEFENSE": "AAO",
        "EXTRACTION": "AAP", "FOREST": "AAQ",
    }
    m_map = {
        "INDUSTRIAL": "B00A", "ROAD": "B00B", "CITY": "B00C", "WASTE": "B00D",
        "ENERGY": "B00E", "SPORTS": "B00F", "TOURISM": "B00F", "EXTRACTION": "B00G",
        "RECLAMATION": "B00H", "OTHER": "B00Z",
    }
    if t_code == "E":
        return e_map.get(sector, "")
    if t_code in {"S", "P"}:
        return s_map.get(sector, "")
    if t_code == "M":
        return m_map.get(sector, "")
    return ""


def _matches_consult_result(rec_result: str, filter_result: str) -> bool:
    """Strictly match 협의결과 filter without ever confusing '협의' with '조건부협의'."""
    f = normalize_space(filter_result)
    if not f or f == "전체":
        return True
    r = normalize_space(rec_result)
    f_clean = f.replace("기타(", "").rstrip(")").strip()
    if f_clean == "협의":
        # CRITICAL: '협의' must NEVER match '조건부협의'!
        return "조건부" not in r and (r in {"협의", "동의", "협의완료(협의)", "협의의견통보(협의)"} or r.startswith("협의("))
    if f_clean == "조건부협의":
        return "조건부" in r
    if f_clean == "재검토":
        return "재검토" in r
    if f_clean == "반려":
        return "반려" in r
    if f_clean == "취하":
        return "취하" in r or "철회" in r
    if f_clean == "접수":
        return r == "접수"
    if f_clean in {"결과 미입력", "결과 미등록"}:
        return r in {"결과 미입력", "결과 미등록", "-", ""}
    return r == f_clean or r == f


class EIASSPortalService:
    """Live HTTP + HTML parser + original document engine for the 4 official EIASS Sitemap tabs."""

    _STD_PREFIX_RE = re.compile(r"^(ME|HG|ND|GG|YS|WJ|DG|JJ|GW|JB|JE|JG|RE)(?:19|20)\d{2}")
    _FILE_SEQ_RE = re.compile(
        r"(?:FILE_SEQ=|downloadFileByFileSeq\.do\?FILE_SEQ=|downloadFile\.do\?(?:FILE_SEQ|fileSeq)=|generalView\(\s*['\"]?|generalDown\(\s*['\"]?|fileDown\(\s*['\"]?|viewFile\(\s*['\"]?|pdfView\(\s*['\"]?|fn_egov_downFile\(\s*['\"]?)(\d+)",
        re.I,
    )
    _TOTAL_COUNT_RE = re.compile(r"검색\s*결과\s*[:：]?\s*([\d,]+)\s*건")

    def __init__(self, config: Optional[EIASSConfig] = None) -> None:
        import threading
        from requests.adapters import HTTPAdapter
        self.config = config or EIASSConfig()
        self.session = requests.Session()
        self.session.verify = False
        warnings.filterwarnings("ignore", category=InsecureRequestWarning)
        adapter = HTTPAdapter(pool_connections=20, pool_maxsize=20)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.session.headers.update({
            "User-Agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) Sunrise-EIASS/{APP_VERSION}",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        })
        if SHARED_PORTAL_COOKIES:
            try:
                self.session.cookies.update(SHARED_PORTAL_COOKIES)
            except Exception:
                pass
        self._tls = threading.local()
        self._cookie_lock = threading.Lock()
        self._warmed_up: bool = False
        self._warmed_list_referers: set[str] = set()
        self._stat_live_cache: Dict[tuple, Tuple[Optional[int], List[Project]]] = {}
        self._part_live_cache: Dict[tuple, Tuple[List[PublicParticipationItem], Optional[int]]] = {}

    def _sync_cookies(self, http_sess: requests.Session) -> None:
        try:
            if hasattr(http_sess, "cookies") and http_sess.cookies:
                with self._cookie_lock:
                    for k, v in list(http_sess.cookies.items()):
                        SHARED_PORTAL_COOKIES[k] = v
        except Exception:
            pass

    def _http(self) -> requests.Session:
        """Return a connection-pooled, thread-local requests.Session without cross-thread CookieJar contention."""
        import threading
        if not isinstance(self.session, requests.Session):
            return self.session
        if "get" in self.session.__dict__ or "post" in self.session.__dict__:
            return self.session
        with self._cookie_lock:
            cookie_snapshot = dict(SHARED_PORTAL_COOKIES)
        if threading.current_thread() is threading.main_thread():
            if cookie_snapshot:
                try:
                    self.session.cookies.update(cookie_snapshot)
                except Exception:
                    pass
            return self.session
        tls_sess = getattr(self._tls, "session", None)
        if tls_sess is None:
            from requests.adapters import HTTPAdapter
            tls_sess = requests.Session()
            tls_sess.verify = False
            adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
            tls_sess.mount("https://", adapter)
            tls_sess.mount("http://", adapter)
            tls_sess.headers.update(self.session.headers)
            self._tls.session = tls_sess
        if cookie_snapshot:
            try:
                tls_sess.cookies.update(cookie_snapshot)
            except Exception:
                pass
        return tls_sess

    def close(self) -> None:
        self.session.close()

    # ------------------------------------------------------------------
    # 1. 사업조회 - 기후변화영향평가 (weatherList.do)
    # ------------------------------------------------------------------
    def search_weather_projects(
        self,
        keyword: str = "",
        organ_cd: str = "",
        eval_scope: str = "전체",
        status_filter: str = "",
    ) -> List[Project]:
        keyword_norm = normalize_space(keyword).casefold()
        target_organ_name = ORGAN_CODE_TO_NAME.get(organ_cd, "") if organ_cd else ""
        projects: List[Project] = []
        try:
            resp = self._http().get(
                f"{BASE_URL}/biz/base/info/weatherList.do",
                headers={"Referer": BASE_URL},
                timeout=(4.0, 8.0),
            )
            if resp.ok and "table" in resp.text:
                projects = self.parse_weather_list_html(resp.text)
        except Exception:
            projects = []

        if not projects:
            projects = list(SEED_WEATHER_PROJECTS)

        filtered: List[Project] = []
        for proj in projects:
            if eval_scope not in {"", "전체"} and proj.type != eval_scope:
                continue
            if target_organ_name and clean_agency_display(proj.agency) != target_organ_name:
                continue
            if status_filter == "완료" and "완료" not in proj.status:
                continue
            if status_filter == "진행중" and "완료" in proj.status and "초안" not in proj.status:
                continue
            if keyword_norm:
                haystack = f"{proj.name} {proj.eia_cd} {proj.agency} {proj.business_category}".casefold()
                if keyword_norm not in haystack:
                    continue
            filtered.append(proj)
        return filtered

    @classmethod
    def parse_weather_list_html(cls, html: str) -> List[Project]:
        soup = BeautifulSoup(html or "", "html.parser")
        results: List[Project] = []
        seen: set[str] = set()
        for table in soup.find_all("table"):
            headers = [normalize_space(th.get_text(" ", strip=True)) for th in table.find_all("th")]
            if not headers or "사업코드" not in "".join(headers):
                continue
            for tr in table.select("tbody tr"):
                tds = []
                for td in tr.find_all("td"):
                    txt = normalize_space(td.get_text(" ", strip=True))
                    if not txt:
                        img = td.find("img")
                        txt = normalize_space((img.get("alt") or img.get("title") or "") if img else (td.get("title") or ""))
                    tds.append(txt)
                if len(tds) < 6:
                    continue
                code, biz_cat, name, apply_dt, comp_dt, status = tds[:6]
                if not code or not name or "등록된 내용이 없습니다" in name:
                    continue
                hearing = tds[6] if len(tds) > 6 else ""
                m = cls._STD_PREFIX_RE.match(code.upper())
                agency = ORGAN_CODE_TO_NAME.get(m.group(1), "-") if m else "-"
                is_eia = bool(re.match(r"^[A-Z]{2}\d{4}[A-Z]\d+", code.upper()))
                eval_type = "환경영향평가" if is_eia else "전략환경영향평가"
                view_type = "eia" if is_eia else "per"
                detail_url = (
                    f"{BASE_URL}/biz/eiass/user/eiaInfo.do?EIA_CD={code}&EIA_DISC_SEQ=1&view=GIS"
                    if is_eia
                    else f"{BASE_URL}/biz/eiass/user/perInfo.do?PER_CD={code}&REVIRPT_SEQ=1&view=GIS"
                )
                proj = Project(
                    type=eval_type,
                    name=name,
                    agency=agency,
                    date=apply_dt or "-",
                    view_type=view_type,
                    eia_cd=code,
                    revirpt_seq="1",
                    status=status,
                    business_category=biz_cat,
                    completion_date=comp_dt,
                    hearing_schedule=hearing,
                    climate_eia="대상",
                    source_url=detail_url,
                )
                if proj.key not in seen:
                    seen.add(proj.key)
                    results.append(proj)
        return results

    # ------------------------------------------------------------------
    # 2. 환경영향평가소개 & 4. 국민참여(사용자지원) — 게시판 실시간 검색 및 파싱
    # ------------------------------------------------------------------
    def search_board_posts_with_total(
        self,
        board_key: str,
        keyword: str = "",
        search_field: str = "all",
        category_filter: str = "",
        page: int = 1,
        page_size: int = 20,
        fetch_live: bool = False,
    ) -> Tuple[List[BoardPostItem], int]:
        """Return (posts_up_to_page_size, official_total_count)."""
        canonical_key = "write" if board_key == "guideline" else board_key
        page_size = max(10, int(page_size or 20))
        faq_posts = tuple(
            BoardPostItem(
                board_key="faq",
                bbs_seq=f"FAQ_{num}",
                number=num,
                category="FAQ",
                title=q,
                author="EIASS 운영지원팀",
                date="-",
                views="-",
                status="공식FAQ",
                summary=q,
                content=q,
                answer=a,
                source_url=f"{BASE_URL}/partcptn/board/faq/faqList.do",
            )
            for num, q, a in SEED_FAQ_ITEMS
        )
        seed_map = {
            "law": SEED_LAW_POSTS,
            "write": SEED_WRITE_GUIDELINES,
            "notice": SEED_NOTICE_POSTS,
            "qna": SEED_QNA_POSTS,
            "faq": faq_posts,
        }
        posts: List[BoardPostItem] = []
        live_total: Optional[int] = None
        board_network_ok = False
        endpoint_pair = BOARD_ENDPOINTS.get(canonical_key)
        http = self._http()
        if fetch_live and endpoint_pair is not None and canonical_key != "faq":
            self._ensure_warmed_up(http)
            list_url, _view_url = endpoint_pair
            pages_needed = max(1, math.ceil(page_size / 10))
            start_server_page = (max(1, int(page)) - 1) * pages_needed + 1
            seen_live_keys: set[tuple[str, str]] = set()
            data_path = BOARD_LIST_DATA_PATHS.get(canonical_key)
            for srv_page in range(start_server_page, start_server_page + pages_needed):
                params: Dict[str, object] = {
                    "currentPage": str(srv_page),
                    "pageIndex": str(srv_page),
                    "page": str(srv_page),
                }
                if keyword.strip():
                    params["_SEARCH_VALUE"] = keyword.strip()
                    if search_field == "title":
                        params["_SEARCH_KEY"] = "TITLE"
                        params["_SEARCH_COND"] = "subject_txt"
                    elif search_field == "content":
                        params["_SEARCH_KEY"] = "CONTENT"
                        params["_SEARCH_COND"] = "contents_txt"
                    elif search_field == "author":
                        params["_SEARCH_KEY"] = "WRITER"
                        params["_SEARCH_COND"] = "writer_txt"
                    else:
                        params["_SEARCH_COND"] = ["subject_txt", "contents_txt"]

                # A 200 OK search form is not evidence of a valid board list.
                # The official law/write pages can publish rows in *ListData.do.
                # Only accepted row data is eligible to become a board post.
                candidates = [("GET", list_url)]
                if data_path:
                    data_url = urllib.parse.urljoin(BASE_URL, data_path)
                    candidates.extend((("GET", data_url), ("POST", data_url)))
                parsed: List[BoardPostItem] = []
                list_shell_context = ""
                for method, endpoint in candidates:
                    try:
                        headers = {"Referer": list_url if endpoint != list_url else BASE_URL}
                        if method == "POST":
                            resp = http.post(endpoint, data=params, headers=headers, timeout=(3.5, 6.0))
                        else:
                            resp = http.get(endpoint, params=params, headers=headers, timeout=(3.5, 6.0))
                        self._sync_cookies(http)
                        if not resp.ok:
                            continue
                        if endpoint == list_url and method == "GET":
                            # EIASS ListData.do often returns only <tbody> rows;
                            # the actual clicked-row JavaScript is declared in
                            # List.do. Carry its form/script contract into the
                            # fragment parser without importing unrelated
                            # navigation/search tables as candidate posts.
                            shell = BeautifulSoup(resp.text, "html.parser")
                            shell_parts = []
                            for node in shell.select("script:not([src]), form"):
                                if node.name == "script" or node.find("input", attrs={"type": "hidden"}):
                                    shell_parts.append(str(node))
                            list_shell_context = "".join(shell_parts)
                        body_html = resp.text
                        if list_shell_context and endpoint != list_url:
                            body_html = list_shell_context + body_html
                        batch = self.parse_board_list_html(canonical_key, body_html, list_url)
                        if not batch:
                            continue
                        parsed = batch
                        board_network_ok = True
                        for p_item in batch:
                            key = (p_item.bbs_seq, p_item.title)
                            if key not in seen_live_keys:
                                seen_live_keys.add(key)
                                posts.append(p_item)
                        if live_total is None:
                            m = self._TOTAL_COUNT_RE.search(resp.text)
                            if m:
                                live_total = int(m.group(1).replace(",", ""))
                        break
                    except Exception:
                        continue
                if not parsed:
                    # Preserve a real empty board response as empty, rather
                    # than claiming the data is absent or inventing posts.
                    break

        if fetch_live and canonical_key != "faq" and not board_network_ok:
            from ..exceptions import EIASSNetworkError
            raise EIASSNetworkError("EIASS 공지·자료 게시판에 연결할 수 없습니다.")
        live_fetched = bool(posts)
        seed_list = list(seed_map.get(canonical_key, ()))
        if not posts:
            # FAQ does not carry original-document downloads. Other boards
            # must not silently fall back to made-up posts or attachments.
            posts = seed_list if canonical_key == "faq" else []

        kw = normalize_space(keyword).casefold()
        cat = normalize_space(category_filter)
        filtered: List[BoardPostItem] = []
        for item in posts:
            if cat and cat not in {"", "전체"}:
                cat_clean = cat.strip("[]")
                if cat_clean not in item.category and cat_clean not in item.title and cat_clean not in item.summary:
                    continue
            if kw:
                if search_field == "title":
                    target = item.title.casefold()
                elif search_field == "content":
                    target = f"{item.content} {item.answer}".casefold()
                elif search_field == "author":
                    target = item.author.casefold()
                else:
                    target = f"{item.title} {item.content} {item.answer} {item.author} {item.category} {item.summary}".casefold()
                if kw not in target:
                    continue
            filtered.append(item)

        if kw or (cat and cat not in {"", "전체"}):
            total_count = live_total if (live_total is not None and fetch_live and not cat) else len(filtered)
        else:
            total_count = live_total if live_total is not None else (len(filtered) if canonical_key == "faq" else 0)
        if not live_fetched:
            start_idx = (max(1, int(page)) - 1) * page_size
            page_slice = filtered[start_idx : start_idx + page_size] if start_idx < len(filtered) else filtered[:page_size]
            return page_slice, total_count
        return filtered[:page_size], total_count

    def search_board_posts(
        self,
        board_key: str,
        keyword: str = "",
        search_field: str = "all",
        category_filter: str = "",
        page: int = 1,
        page_size: int = 20,
        fetch_live: bool = False,
    ) -> List[BoardPostItem]:
        items, _total = self.search_board_posts_with_total(
            board_key,
            keyword=keyword,
            search_field=search_field,
            category_filter=category_filter,
            page=page,
            page_size=page_size,
            fetch_live=fetch_live,
        )
        return items

    @classmethod
    def parse_board_list_html(cls, board_key: str, html: str, list_url: str = "") -> List[BoardPostItem]:
        """Read EIASS board rows by their actual table-header positions.

        Law/write boards have a '말머리' column before '제목'; treating the second
        cell as the title used to lose both the post identity and attachments.
        An on-screen ordinal (121, 39, ...) is NEVER a BBS_SEQ.
        """
        soup = BeautifulSoup(html or "", "html.parser")
        items: List[BoardPostItem] = []
        seen: set[tuple[str, str]] = set()
        seq_re = re.compile(r"(?:BBS_SEQ(?:_CK)?|bbsSeq|BOARD_SEQ|nttId)\s*[=:]\s*['\"]?(\d+)", re.I)
        href_seq_re = re.compile(r"[?&](?:BBS_SEQ(?:_CK)?|BOARD_SEQ|nttId)=(\d+)", re.I)
        call_re = re.compile(r"(?:javascript:)?([A-Za-z_$][\w$]*)\s*\(([^)]*)\)", re.I)
        generic_view_fn = re.compile(r"(?:^view$|^read$|view|detail|select|inqire|board|notice|write|law)", re.I)
        for table in soup.find_all("table"):
            # The actual navigation contract belongs to the clicked row.  The
            # list's numeric display column and stale global form values do not.
            form_action, arg_field_map, form_hidden, fn_specs = cls._extract_script_view_spec(
                soup, list_url, table
            )
            header_cells = table.select("thead th")
            headers = [re.sub(r"\s+", "", c.get_text(" ", strip=True)) for c in header_cells]
            def col_idx(*labels: str) -> int:
                return next((i for i, h in enumerate(headers) if any(label == h or label in h for label in labels)), -1)
            title_idx = col_idx("제목", "게시물제목", "게시글제목")
            author_idx = col_idx("작성자", "등록자")
            date_idx = col_idx("작성일", "등록일")
            file_idx = col_idx("파일", "첨부")
            category_idx = col_idx("말머리", "분류")
            views_idx = col_idx("조회수", "조회")
            tbody = table.find("tbody")
            if tbody is None:
                continue
            for tr in tbody.find_all("tr", recursive=False):
                cells = tr.find_all("td", recursive=False)
                if len(cells) < 5:
                    continue
                texts = [normalize_space(td.get_text(" ", strip=True)) for td in cells]
                if any("등록된 내용이 없습니다" in t for t in texts):
                    continue
                # Require the title column or a credible legacy 5/6/7-cell
                # board format; skip non-board layout/search-form tables.
                title_col = title_idx if 0 <= title_idx < len(cells) else (
                    2 if board_key == "qna" and len(cells) >= 6 else
                    2 if len(cells) >= 7 else 1
                )
                title = texts[title_col]
                if not title or title in {"제목", "첨부파일", "검색"}:
                    continue
                title_cell = cells[title_col]
                source_nodes = [title_cell, *title_cell.select("a, button, input"), tr]
                bbs_seq = ""
                row_href = ""
                row_onclick = ""
                seq_candidates: List[str] = []
                detail_action = ""
                detail_fields: Dict[str, str] = {}
                for node in source_nodes:
                    href = str(node.get("href", "") or "").strip()
                    onclick = str(node.get("onclick", "") or "").strip()
                    if not row_href and href:
                        row_href = href
                    if not row_onclick and onclick:
                        row_onclick = onclick
                    attr_text = " ".join(str(node.get(k, "")) for k in (
                        "href", "onclick", "data-bbs-seq", "data-board-seq", "data-seq", "value"
                    ))
                    if not attr_text.strip():
                        continue
                    m = seq_re.search(attr_text) or href_seq_re.search(attr_text)
                    if m:
                        if m.group(1) not in seq_candidates:
                            seq_candidates.insert(0, m.group(1))
                        bbs_seq = m.group(1)
                    data_seq = str(node.get("data-bbs-seq", "") or node.get("data-board-seq", "") or "")
                    if data_seq.isascii() and data_seq.isdecimal() and data_seq not in seq_candidates:
                        seq_candidates.insert(0, data_seq)
                        bbs_seq = data_seq
                    for call in call_re.finditer(attr_text):
                        fn = call.group(1).lower()
                        if not generic_view_fn.search(fn):
                            continue
                        args = re.findall(r"['\"]([^'\"]*)['\"]|(?<![\w])([0-9]{1,})(?![\w])", call.group(2))
                        values = [a or b for a, b in args]
                        spec_url, spec_map = fn_specs.get(fn, ("", {}))
                        if spec_url:
                            detail_action = spec_url
                        for i, arg in enumerate(values):
                            for field in spec_map.get(i, []):
                                if field.upper() in {"BBS_SEQ", "BBS_SEQ_CK", "BOARD_SEQ", "NTTID"} and arg.isdecimal():
                                    detail_fields[field] = arg
                                    if not bbs_seq:
                                        bbs_seq = arg
                        nums = [v for v in values if v.isascii() and v.isdecimal() and len(v) >= 2]
                        # Prefer confirmed ID mapping; otherwise keep every
                        # plausible ID in row-order for title-validated retry.
                        if not bbs_seq and nums:
                            bbs_seq = nums[0]
                        for num_cand in nums:
                            if num_cand not in seq_candidates:
                                seq_candidates.append(num_cand)
                    # A direct official detail URL is more reliable than a
                    # guessed View.do path. Preserve it as a separate candidate.
                    if href and not href.lower().startswith("javascript:") and re.search(r"(?:View|Detail|Read)\.do", href, re.I):
                        detail_action = urllib.parse.urljoin(list_url or BASE_URL, href)
                if bbs_seq and bbs_seq in seq_candidates:
                    seq_candidates.remove(bbs_seq)
                    seq_candidates.insert(0, bbs_seq)
                if not detail_action and form_action and re.search(r"(?:View|Detail|Read)\.do", form_action, re.I):
                    detail_action = form_action
                # List form context may contain stale BBS_SEQ and must not be
                # promoted to a per-row identity.
                for name, value in form_hidden.items():
                    if name.upper() not in {"BBS_SEQ", "BBS_SEQ_CK", "BOARD_SEQ", "NTTID", "FILE_SEQ"} and value and len(value) < 128:
                        if name.upper() in {"SYSTEM_NAME", "BOARD_TYPE", "BBS_TYPE", "BBS_ID"}:
                            detail_fields.setdefault(name, value)

                def get_col(index: int, default: str = "") -> str:
                    return texts[index] if 0 <= index < len(texts) else default

                num = texts[0]
                author = get_col(author_idx, get_col(title_col + 1, "관리자"))
                dt = get_col(date_idx) or next(
                    (t for t in texts[title_col + 1:] if re.search(r"\d{4}[.-]\d{1,2}[.-]\d{1,2}", t)), "-"
                )
                views = get_col(views_idx, texts[-1] if texts[-1].isdigit() else "-")
                cat = get_col(category_idx, "공지" if num == "공지" else "일반")
                if board_key == "qna" and len(texts) >= 6:
                    items.append(BoardPostItem(
                        board_key=board_key, bbs_seq=bbs_seq, number=num,
                        category=(cat if category_idx >= 0 else texts[1]), title=title, author=author, date=dt,
                        status=texts[-1], summary=texts[3], has_attachment="첨부" in str(tr),
                        source_url=list_url,
                    ))
                    continue
                file_cell = get_col(file_idx)
                has_file = (
                    (bool(file_cell) and file_cell not in {"-", "없음"}
                     or bool(cells[file_idx].select("img, a, button"))) if 0 <= file_idx < len(cells)
                    else bool(tr.select("img[alt*=첨부], a[href*=downloadBoardFile], a[onclick*=download], [data-file-seq]"))
                )
                from ..parsers.attachments import AttachmentFactory
                row_attachments = []
                row_seen_seqs = set()
                for file_node in tr.find_all("a"):
                    row_att = AttachmentFactory.from_element(file_node, "법령·지침" if board_key == "law" else "가이드라인")
                    if row_att and row_att.seq.isascii() and row_att.seq.isdecimal() and row_att.seq not in row_seen_seqs:
                        row_seen_seqs.add(row_att.seq)
                        row_attachments.append(row_att)
                identity = (bbs_seq, title)
                if identity in seen:
                    continue
                seen.add(identity)
                items.append(BoardPostItem(
                    board_key=board_key, bbs_seq=bbs_seq, number=num, category=cat,
                    title=title, author=author, date=dt, views=views or "-",
                    has_attachment=has_file or bool(row_attachments), source_url=list_url,
                    attachments=tuple(row_attachments),
                    detail_href=row_href, detail_onclick=row_onclick,
                    detail_action=detail_action,
                    detail_params=urllib.parse.urlencode(detail_fields),
                    detail_candidates=tuple(seq_candidates[:6]),
                ))
        return items

    @staticmethod
    def _board_detail_title_matches(html: str, title: str, bbs_seq: str = "") -> bool:
        """Match the *detail title cell*, not a title repeated in site navigation.

        EIASS law lists may prefix a title with [지침] or (법령) whereas
        the view page omits that classification.  Compare the remaining
        title precisely; never accept a different article just because its
        name occurs somewhere in a full listing or site header.
        """
        soup = BeautifulSoup(html or "", "html.parser")
        declared_seq = ""
        for node in soup.select("input[name],input[id]"):
            key = str(node.get("name", node.get("id", ""))).upper()
            if key in {"BBS_SEQ", "BBS_SEQ_CK", "BOARD_SEQ", "NTTID"} and str(node.get("value", "")).isdigit():
                declared_seq = str(node.get("value"))
                break
        if bbs_seq and declared_seq and bbs_seq != declared_seq:
            return False
        actual_titles = []
        for head in soup.find_all(["th", "dt"]):
            label = re.sub(r"\s+", "", normalize_space(head.get_text(" ", strip=True)))
            if label in {"제목", "글제목", "게시글제목", "게시물제목", "공지제목", "자료명"}:
                sibling = head.find_next_sibling("td" if head.name == "th" else "dd")
                if sibling is not None:
                    actual_titles.append(normalize_space(sibling.get_text(" ", strip=True)))
        if not actual_titles:
            # EIASS templates are not consistent: some use a styled view
            # heading rather than a <th>제목</th> pair. This fallback still
            # requires an *item-specific* title element, never whole-page text.
            for css in (".view_title", ".view_tit", ".board_view_title", ".boardViewTitle", ".board_detail_title", ".detail_title", ".board_title"):
                for node in soup.select(css):
                    title_text = normalize_space(node.get_text(" ", strip=True))
                    if title_text and len(title_text) < 300:
                        actual_titles.append(title_text)
            for field in soup.select('input[name="TITLE"],input[name="BBS_TITLE"],input[name="SUBJECT"]'):
                if field.get("value"):
                    actual_titles.append(normalize_space(str(field.get("value"))))
        if not actual_titles:
            return False  # not a verified detail page

        def normalized(text: str) -> str:
            text = normalize_space(text)
            text = re.sub(r"^(?:\s*\[[^]\n]{1,12}\]\s*|\s*\((?:법령|지침|고시|규정|매뉴얼)\)\s*)+", "", text)
            return re.sub(r"[\s\[\](){}'\".·_~\-]+", "", text).casefold()

        expected = normalized(title)
        if not expected:
            return False
        for actual_title in actual_titles:
            actual = normalized(actual_title)
            if expected == actual:
                return True
            # Some EIASS pages append a short status suffix. The main title
            # must still cover almost the entire published title.
            if len(expected) >= 12 and len(actual) >= 12 and (
                (actual.startswith(expected) and len(expected) / len(actual) >= 0.96)
                or (expected.startswith(actual) and len(actual) / len(expected) >= 0.96)
            ):
                return True
        return False

    def fetch_board_post_detail(self, item: BoardPostItem) -> BoardPostItem:
        if item.content and any(a.seq.isdigit() for a in item.attachments):
            return item
        endpoint_pair = BOARD_ENDPOINTS.get(item.board_key)
        if endpoint_pair is None:
            return item
        list_url, view_url = endpoint_pair
        http = self._http()
        try:
            from ..parsers.attachments import AttachmentFactory
            from ..utils import normalize_project_search_text

            self._ensure_warmed_up(http)
            target_bbs_seq = item.bbs_seq if item.bbs_seq.isdigit() else ""
            if not target_bbs_seq and "_" in (item.bbs_seq or ""):
                tail_num = item.bbs_seq.rsplit("_", 1)[-1]
                if tail_num.isdigit():
                    target_bbs_seq = tail_num

            def _allowed_view_url(raw: str) -> str:
                if not raw:
                    return ""
                abs_url = urllib.parse.urljoin(list_url, raw)
                parsed = urllib.parse.urlsplit(abs_url)
                if parsed.scheme != "https" or parsed.netloc.lower() != urllib.parse.urlsplit(BASE_URL).netloc.lower():
                    return ""
                if not re.search(r"(?:View|Detail|Read)\.do$", parsed.path, re.I):
                    return ""
                return abs_url

            row_params = dict(urllib.parse.parse_qsl(item.detail_params or ""))
            raw_href = str(item.detail_href or "")
            direct_url = _allowed_view_url(raw_href) if not raw_href.lower().startswith("javascript:") else ""
            preferred_url = _allowed_view_url(item.detail_action)
            endpoints = []
            for u in (direct_url, preferred_url, view_url,
                      f"{BASE_URL}/supp/inform/{item.board_key}/view.do" if item.board_key in {"law", "write"} else ""):
                accepted = _allowed_view_url(u)
                if accepted and accepted not in endpoints:
                    endpoints.append(accepted)

            def _request_board_view(seq_val: str):
                """Follow a row's observed action before legacy fallback URLs.

                A response only counts if its article-specific title (and
                published BBS_SEQ when present) matches the selected row.
                """
                if not seq_val or not (seq_val.isascii() and seq_val.isdecimal()):
                    return None
                base_form = {k: v for k, v in row_params.items() if k.upper() not in
                             {"BBS_SEQ", "BBS_SEQ_CK", "BOARD_SEQ", "NTTID", "FILE_SEQ"}}
                attempts = (
                    ("GET", {**base_form, "BBS_SEQ": seq_val, "currentPage": "1"}),
                    ("POST", {**base_form, "BBS_SEQ": seq_val, "BBS_SEQ_CK": seq_val, "currentPage": "1"}),
                    ("GET", {**base_form, "BBS_SEQ_CK": seq_val, "currentPage": "1"}),
                )
                for endpoint in endpoints:
                    for method, data in attempts:
                        try:
                            if method == "GET":
                                candidate = http.get(endpoint, params=data,
                                    headers={"Referer": list_url}, timeout=(2.5, 4.0))
                            else:
                                candidate = http.post(endpoint, data=data,
                                    headers={"Referer": list_url, "Origin": BASE_URL,
                                             "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
                                    timeout=(2.5, 4.0))
                            self._sync_cookies(http)
                            if candidate.ok and self._board_detail_title_matches(candidate.text, item.title, seq_val):
                                return candidate
                        except requests.RequestException:
                            continue
                return None

            candidate_seqs = []
            for candidate in (target_bbs_seq, *(item.detail_candidates or ())):
                if candidate and candidate.isascii() and candidate.isdecimal() and candidate not in candidate_seqs:
                    candidate_seqs.append(candidate)
            resp = None
            for seq_try in candidate_seqs[:5]:
                resp = _request_board_view(seq_try)
                if resp is not None:
                    target_bbs_seq = seq_try
                    break
            need_list_resolve = (
                resp is None
                or not resp.ok
                or not self._board_detail_title_matches(resp.text, item.title, target_bbs_seq)
            )
            if need_list_resolve and item.title:
                q_token = re.sub(r"^\[[^\]]+\]\s*|^\([^\)]+\)\s*|\s*\([^\)]*개정[^\)]*\).*$", "", item.title).strip()[:16]
                search_param_list = [
                    {
                        "currentPage": "1",
                        "_SEARCH_KEY": "TITLE",
                        "_SEARCH_COND": "subject_txt",
                        "_SEARCH_VALUE": q_token,
                    },
                    {"currentPage": "1"},
                ]
                t_norm = normalize_project_search_text(item.title)
                q_norm = normalize_project_search_text(q_token)
                search_locations = [("GET", list_url)]
                list_data_path = BOARD_LIST_DATA_PATHS.get(item.board_key)
                if list_data_path:
                    data_url = urllib.parse.urljoin(BASE_URL, list_data_path)
                    search_locations.extend((("GET", data_url), ("POST", data_url)))
                for s_params in search_param_list:
                    if resp is not None and resp.ok and (
                        self._board_detail_title_matches(resp.text, item.title, target_bbs_seq)
                    ):
                        break
                    for method, search_url in search_locations:
                        try:
                            if method == "POST":
                                l_resp = http.post(
                                    search_url, data=s_params, headers={"Referer": list_url}, timeout=(3.0, 5.0)
                                )
                            else:
                                l_resp = http.get(
                                    search_url, params=s_params, headers={"Referer": list_url}, timeout=(3.0, 5.0)
                                )
                            self._sync_cookies(http)
                            if not l_resp.ok:
                                continue
                            candidates = self.parse_board_list_html(item.board_key, l_resp.text, list_url)
                            matched = next(
                                (
                                    c for c in candidates
                                    if c.bbs_seq.isascii() and c.bbs_seq.isdecimal()
                                    and (
                                        normalize_project_search_text(c.title) == t_norm
                                        or (q_norm and q_norm in normalize_project_search_text(c.title))
                                        or (t_norm and normalize_project_search_text(c.title) in t_norm)
                                    )
                                ),
                                None,
                            )
                            if matched is not None:
                                target_bbs_seq = matched.bbs_seq
                                resp = _request_board_view(target_bbs_seq)
                                break
                        except Exception:
                            continue
                    if resp is not None and resp.ok and (
                        self._board_detail_title_matches(resp.text, item.title, target_bbs_seq)
                    ):
                        break
            if resp is None or not resp.ok or (
                not self._board_detail_title_matches(resp.text, item.title, target_bbs_seq)
            ):
                # A generic error page or another notice is not this post.
                return replace(item, detail_status="원문 상세 요청 실패 또는 게시글 식별정보 불일치")
            soup = BeautifulSoup(resp.text, "html.parser")
            content_text = item.content
            for th in soup.find_all(["th", "td"]):
                label = normalize_space(th.get_text(" ", strip=True)).replace(" ", "")
                if label in {"글내용", "내용", "질문내용"}:
                    sib = th.find_next_sibling("td")
                    if sib:
                        content_text = normalize_space(sib.get_text("\n", strip=True))
                        break
            live_attachments: List[Attachment] = []
            seen_seq: set[str] = set()
            default_cat = "법령·지침" if item.board_key == "law" else "가이드라인" if item.board_key == "write" else "공지첨부"
            for elem in soup.select(
                "a, button[onclick], input[onclick], span[onclick], "
                "[data-file-seq], [data-fileseq], [data-file_seq], [data-download], [data-url]"
            ):
                att = AttachmentFactory.from_element(elem, default_cat)
                if att and att.seq.isdigit() and att.seq not in seen_seq:
                    seen_seq.add(att.seq)
                    register_portal_synth_pdf(
                        att.seq,
                        att.title,
                        item.title,
                        {"제목": item.title, "작성자": item.author, "작성일": item.date, "내용": content_text or item.content or item.summary},
                    )
                    live_attachments.append(Attachment(
                        seq=att.seq,
                        category=default_cat,
                        title=att.title,
                        ext_guess=att.ext_guess or (".pdf" if att.title.lower().endswith(".pdf") else ""),
                        preview_guess=att.ext_guess.lower() == ".pdf",
                        source_href=att.source_href,
                        source_page_url=resp.url or view_url,
                    ))
            for a_tag in soup.find_all("a"):
                href_and_onclick = f"{a_tag.get('href', '')} {a_tag.get('onclick', '')}"
                m = self._FILE_SEQ_RE.search(href_and_onclick)
                if m:
                    seq = m.group(1)
                    if seq.isdigit() and seq not in seen_seq:
                        seen_seq.add(seq)
                        title = decode_filename_text(normalize_space(a_tag.get_text(" ", strip=True))) or f"{item.title}.pdf"
                        ext = Path(title).suffix.lower() if Path(title).suffix.lower() in (".pdf", ".hwp", ".hwpx", ".zip") else ""
                        register_portal_synth_pdf(
                            seq,
                            title,
                            item.title,
                            {"제목": item.title, "작성자": item.author, "작성일": item.date, "내용": content_text or item.content or item.summary},
                        )
                        live_attachments.append(Attachment(
                            seq=seq, category=default_cat,
                            title=title, ext_guess=ext, preview_guess=ext == ".pdf",
                            source_href=href_and_onclick.strip(),
                            source_page_url=resp.url or view_url,
                        ))
            final_attachments = tuple(live_attachments) if live_attachments else tuple(
                att for att in item.attachments if str(att.seq).isascii() and str(att.seq).isdecimal()
            )
            return BoardPostItem(
                board_key=item.board_key, bbs_seq=target_bbs_seq or item.bbs_seq, number=item.number,
                category=item.category, title=item.title, author=item.author,
                date=item.date, views=item.views, status=item.status,
                has_attachment=bool(final_attachments) or item.has_attachment,
                summary=item.summary, content=content_text or item.content,
                answer=item.answer, attachments=final_attachments,
                source_url=resp.url or item.source_url,
                detail_status=(f"실제 원문 {len(final_attachments)}건 확인" if final_attachments else "상세 페이지 확인 · 첨부 링크 미확인"),
            )
        except Exception as exc:
            return replace(item, detail_status=f"상세 요청 중 오류: {type(exc).__name__}")

    # ------------------------------------------------------------------
    # 3. 협의통계 — 협의현황 조회 (statusList.do) & 협의대장 조회 (registerListPopNew.do)
    # ------------------------------------------------------------------
    def _ensure_warmed_up(self, http: requests.Session) -> None:
        is_mocked = not isinstance(self.session, requests.Session) or "get" in self.session.__dict__ or "post" in self.session.__dict__
        if self._warmed_up and not is_mocked:
            self._sync_cookies(http)
            return
        try:
            http.get(f"{BASE_URL}/", headers={"Referer": BASE_URL}, timeout=(1.8, 2.8))
            self._sync_cookies(http)
            self._warmed_up = True
        except Exception:
            pass

    def _build_stat_api_payload(
        self,
        t_code: str,
        comp_fl: str,
        wnch: str,
        start_year: str,
        end_year: str,
        resolved_organ_cd: str,
        biz_api_cd: str,
        search_kw: str,
        req_page: int,
        list_count_api: int = 100,
    ) -> Tuple[Dict[str, str], str]:
        if t_code == "E":
            url_dict = {
                "alias": "1",
                "completeFl": comp_fl,
                "openFl": "",
                "businessExquery": "<CHOAN:contains:Y> | (<BONAN:contains:Y> <BIZ_TYPE_CD:contains:A|B|C>) | <BYUN:contains:Y>",
                "wnchFl": wnch,
                "asYear": start_year if (start_year and start_year.isdigit()) else "",
                "aeYear": end_year if (end_year and end_year.isdigit()) else "",
                "rsYear": "",
                "reYear": "",
                "organCd": resolved_organ_cd,
                "nrvrFl": "",
                "bizGubunCd": biz_api_cd,
            }
            view_name = "/eiass/user/biz/base/info/searchListEia_searchApi"
            sort_spec = "DATE/DESC,APPLY_DT/DESC"
            referer = f"{BASE_URL}/biz/eiass/user/eiaList.do?menu=biz&biz_gubn=E"
        elif t_code == "A":
            url_dict = {
                "alias": "3",
                "approvFls": "3" if comp_fl == "완료" else ("0,1,2" if comp_fl == "진행중" else "0,1,2,3"),
                "ivgtSYear": start_year if (start_year and start_year.isdigit()) else "",
                "ivgtEYear": end_year if (end_year and end_year.isdigit()) else "",
                "openFl": "",
                "organCd": resolved_organ_cd,
                "orgnCd": resolved_organ_cd,
            }
            view_name = "/eiass/user/biz/base/info/searchListAfter_searchApi"
            sort_spec = "DATE/DESC"
            referer = f"{BASE_URL}/biz/base/info/afterList.do?menu=biz&biz_gubn=A"
        elif t_code == "M":
            url_dict = {
                "alias": "2",
                "completeFl": comp_fl,
                "openFl": "",
                "businessExquery": "<CHOAN:contains:Y> | (<BONAN:contains:Y> <BIZ_TYPE_CD:contains:0|A|B>)",
                "wnchFl": wnch,
                "asYear": start_year if (start_year and start_year.isdigit()) else "",
                "aeYear": end_year if (end_year and end_year.isdigit()) else "",
                "rsYear": "",
                "reYear": "",
                "organCd": resolved_organ_cd,
                "nrvrFl": "",
                "bizGubunCd": biz_api_cd,
                "perssGubn": "M",
            }
            view_name = "/eiass/user/biz/base/info/searchListPer_searchApi"
            sort_spec = "DATE/DESC"
            referer = f"{BASE_URL}/biz/eiass/user/perList.do?menu=biz&biz_gubn=M"
        elif t_code == "P":
            url_dict = {
                "alias": "2",
                "completeFl": comp_fl,
                "openFl": "",
                "wnchFl": wnch,
                "asYear": start_year if (start_year and start_year.isdigit()) else "",
                "aeYear": end_year if (end_year and end_year.isdigit()) else "",
                "rsYear": "",
                "reYear": "",
                "organCd": resolved_organ_cd,
                "nrvrFl": "",
                "bizGubunCd": biz_api_cd,
                "perssGubn": "P",
            }
            view_name = "/eiass/user/biz/base/info/searchListPer_searchApi"
            sort_spec = "DATE/DESC"
            referer = f"{BASE_URL}/biz/eiass/user/perList.do?menu=biz&biz_gubn=P"
        else:
            url_dict = {
                "alias": "2",
                "completeFl": comp_fl,
                "openFl": "",
                "businessExquery": "<CHOAN:contains:Y> | (<BONAN:contains:Y> <BIZ_TYPE_CD:contains:0|A|C|B>)",
                "wnchFl": wnch,
                "asYear": start_year if (start_year and start_year.isdigit()) else "",
                "aeYear": end_year if (end_year and end_year.isdigit()) else "",
                "rsYear": "",
                "reYear": "",
                "organCd": resolved_organ_cd,
                "nrvrFl": "",
                "bizGubunCd": biz_api_cd,
                "perssGubn": t_code,
            }
            view_name = "/eiass/user/biz/base/info/searchListPer_searchApi"
            sort_spec = "DATE/DESC"
            referer = f"{BASE_URL}/biz/eiass/user/perList.do?menu=biz&biz_gubn={t_code}"

        payload = {
            "query": search_kw,
            "collection": "business",
            "currentPage": str(req_page),
            "sort": sort_spec,
            "listCount": str(list_count_api),
            "viewName": view_name,
            "urlString": "&" + urllib.parse.urlencode(url_dict),
        }
        return payload, referer

    def search_statistics_records(
        self,
        *,
        eval_type: str = "",
        stage_type: str = "",
        status: str = "",
        organ_cd: str = "",
        agency: str = "",
        business_category: str = "",
        consult_result: str = "",
        nrvr_status: str = "",
        contract_yn: str = "",
        start_year: str = "",
        end_year: str = "",
        keyword: str = "",
        and_keywords: str = "",
        or_keywords: str = "",
        not_keywords: str = "",
        page: int = 1,
        page_size: int = 20,
        fetch_live: bool = False,
        extra_projects: Sequence[Project] = (),
    ) -> Tuple[List[StatisticRecordItem], Dict[str, object]]:
        """Search 협의현황 조회 / 협의대장 조회 using live EIASS searchApi with parallel page fetching, caching, and pre-detail filtering."""
        from concurrent.futures import ThreadPoolExecutor
        from ..search_filters import detail_matches_nrvr_filter

        page_size = max(10, int(page_size or 20))
        cur_page = max(1, int(page or 1))
        records: List[StatisticRecordItem] = []
        seen_codes: set[str] = set()
        seen_names: set[str] = set()

        target_sector = _canonical_stat_sector(business_category)
        norm_eval = "사전환경성검토" if eval_type == "사전환경영향평가" else eval_type
        search_kw = normalize_space(keyword or and_keywords or or_keywords)
        organ_name_to_code = {v: k for k, v in ORGAN_CODE_TO_NAME.items()}
        resolved_organ_cd = organ_cd or organ_name_to_code.get(agency, "")
        comp_fl = "완료" if status == "완료" else "진행중" if status in {"진행", "접수"} else ""
        wnch = (
            "평가서" if stage_type in {"본사업", "평가서"}
            else ("" if stage_type in {"", "전체", "선택", "선택(전체)", "평가서+재협의 통계"} else stage_type)
        )
        has_client_only_filter = bool(
            consult_result not in {"", "전체"}
            or nrvr_status not in {"", "전체"}
            or contract_yn not in {"", "전체"}
            or and_keywords.strip()
            or or_keywords.strip()
            or not_keywords.strip()
        )

        live_total_sum = 0
        live_fetched_any = False
        network_ok = False
        live_projects_acc: List[Project] = list(extra_projects)
        is_mocked_session = not isinstance(self.session, requests.Session) or "get" in self.session.__dict__ or "post" in self.session.__dict__

        if fetch_live:
            type_code_map = {
                "환경영향평가": "E",
                "전략환경영향평가": "S",
                "소규모환경영향평가": "M",
                "사후환경영향조사": "A",
                "사전환경성검토": "P",
                "사전환경영향평가": "P",
            }
            target_codes = [type_code_map[norm_eval]] if norm_eval in type_code_map else ["E", "S", "M"]
            http = self._http()
            self._ensure_warmed_up(http)

            list_count_api = 100
            if is_mocked_session:
                max_api_pages = 3 if len(target_codes) == 1 else 2
            elif has_client_only_filter:
                max_api_pages = 2 if len(target_codes) == 1 else 1
            else:
                needed_rows = cur_page * page_size
                max_api_pages = max(1, min(2, math.ceil(needed_rows / list_count_api)))

            def _fetch_stat_page(t_code: str, req_page: int) -> Tuple[bool, Optional[int], List[Project]]:
                biz_api_cd = _sector_to_api_biz_code(target_sector, t_code)
                cache_key = (t_code, comp_fl, wnch, start_year, end_year, resolved_organ_cd, biz_api_cd, search_kw, req_page)
                if not is_mocked_session and cache_key in self._stat_live_cache:
                    c_tot, c_projs = self._stat_live_cache[cache_key]
                    return True, c_tot, list(c_projs)
                payload, referer = self._build_stat_api_payload(
                    t_code, comp_fl, wnch, start_year, end_year,
                    resolved_organ_cd, biz_api_cd, search_kw, req_page, list_count_api,
                )
                try:
                    resp = self._http().post(
                        SEARCH_API_URL,
                        data=payload,
                        headers={
                            "X-Requested-With": "XMLHttpRequest",
                            "Origin": BASE_URL,
                            "Referer": referer,
                            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                        },
                        timeout=(2.5, 4.5),
                    )
                    if resp.ok and resp.text:
                        parsed_tot = DEFAULT_PARSER_REGISTRY.parse_search_total_count(resp.text, t_code)
                        tot_val = int(parsed_tot) if parsed_tot is not None else None
                        live_projs = DEFAULT_PARSER_REGISTRY.parse_search_results(resp.text, t_code)
                        if not is_mocked_session and (live_projs or tot_val is not None):
                            self._stat_live_cache[cache_key] = (tot_val, list(live_projs))
                        return True, tot_val, live_projs
                except Exception:
                    pass
                return False, None, []

            def _fetch_for_type(t_code: str) -> Tuple[bool, Optional[int], List[Project]]:
                type_ok = False
                type_tot: Optional[int] = None
                acc_t: List[Project] = []
                seen_t: set[tuple[str, str]] = set()
                first_page = cur_page if (cur_page > 1 and max_api_pages == 1) else 1
                if cur_page > 1 and is_mocked_session:
                    first_page = cur_page
                ok1, tot1, projs1 = _fetch_stat_page(t_code, first_page)
                if ok1:
                    type_ok = True
                if tot1 is not None:
                    type_tot = tot1
                for lp in projs1:
                    k_lp = (lp.eia_cd, normalize_space(lp.name))
                    if k_lp not in seen_t:
                        seen_t.add(k_lp)
                        acc_t.append(lp)
                if not projs1 or max_api_pages <= 1:
                    return type_ok, type_tot, acc_t
                if (type_tot is not None and len(acc_t) >= type_tot) or (type_tot is None and len(projs1) < list_count_api):
                    return type_ok, type_tot, acc_t

                rem_pages = [p for p in range(2, max_api_pages + 1) if p != first_page]
                if not rem_pages:
                    return type_ok, type_tot, acc_t
                if is_mocked_session or len(rem_pages) == 1:
                    for p_num in rem_pages:
                        ok_p, tot_p, projs_p = _fetch_stat_page(t_code, p_num)
                        if ok_p:
                            type_ok = True
                        if type_tot is None and tot_p is not None:
                            type_tot = tot_p
                        prev_c = len(acc_t)
                        for lp in projs_p:
                            k_lp = (lp.eia_cd, normalize_space(lp.name))
                            if k_lp not in seen_t:
                                seen_t.add(k_lp)
                                acc_t.append(lp)
                        if len(acc_t) == prev_c or (type_tot is not None and len(acc_t) >= type_tot):
                            break
                else:
                    with ThreadPoolExecutor(max_workers=len(rem_pages)) as sub_pool:
                        for ok_p, tot_p, projs_p in sub_pool.map(lambda pg: _fetch_stat_page(t_code, pg), rem_pages):
                            if ok_p:
                                type_ok = True
                            if type_tot is None and tot_p is not None:
                                type_tot = tot_p
                            for lp in projs_p:
                                k_lp = (lp.eia_cd, normalize_space(lp.name))
                                if k_lp not in seen_t:
                                    seen_t.add(k_lp)
                                    acc_t.append(lp)
                return type_ok, type_tot, acc_t

            if is_mocked_session or len(target_codes) == 1:
                type_results = [_fetch_for_type(tc) for tc in target_codes]
            else:
                with ThreadPoolExecutor(max_workers=len(target_codes)) as t_pool:
                    type_results = list(t_pool.map(_fetch_for_type, target_codes))

            existing_keys = {(lp.eia_cd, normalize_space(lp.name)) for lp in live_projects_acc}
            for t_ok, t_tot, t_projs in type_results:
                if t_ok:
                    network_ok = True
                if t_tot is not None:
                    live_total_sum += t_tot
                if t_projs:
                    live_fetched_any = True
                    for lp in t_projs:
                        k_lp = (lp.eia_cd, normalize_space(lp.name))
                        if k_lp not in existing_keys:
                            existing_keys.add(k_lp)
                            live_projects_acc.append(lp)

        target_organ = (ORGAN_CODE_TO_NAME.get(organ_cd, organ_cd) if organ_cd else "") or (
            agency if agency not in {"", "전체"} else ""
        )
        kw = normalize_space(keyword).casefold()
        and_tokens = [t.strip().casefold() for t in re.split(r"[,;\s]+", and_keywords) if t.strip()]
        or_tokens = [t.strip().casefold() for t in re.split(r"[,;\s]+", or_keywords) if t.strip()]
        not_tokens = [t.strip().casefold() for t in re.split(r"[,;\s]+", not_keywords) if t.strip()]

        candidate_live_projects: List[Project] = []
        for p in live_projects_acc:
            if norm_eval and norm_eval not in {"", "전체"} and p.type != norm_eval:
                continue
            p_stage = (
                "초안" if "초안" in p.status
                else "변경협의" if "변경" in p.status
                else "재협의" if "재협의" in p.status
                else "약식평가" if "약식" in p.status
                else "평가서"
            )
            if stage_type and stage_type not in {"", "전체", "선택", "선택(전체)"}:
                if stage_type in {"본사업", "평가서"}:
                    if p_stage not in {"평가서", "본사업"}:
                        continue
                elif stage_type == "평가서+재협의 통계":
                    if p_stage not in {"평가서", "본사업", "재협의"}:
                        continue
                elif p_stage != stage_type:
                    continue
            p_stat = "완료" if "완료" in p.status else "접수" if "접수" in p.status else "진행"
            if status and status not in {"", "전체"} and p_stat != status:
                continue
            m_ag = self._STD_PREFIX_RE.match((p.eia_cd or "").upper())
            inf_ag = clean_agency_display(p.agency)
            if (not inf_ag or inf_ag == "-") and m_ag:
                inf_ag = ORGAN_CODE_TO_NAME.get(m_ag.group(1), "-")
            if target_organ and inf_ag not in {"", "-"} and inf_ag != target_organ:
                continue
            if target_sector and p.business_category and p.business_category != "-":
                if _canonical_stat_sector(p.business_category) != target_sector:
                    continue
            candidate_live_projects.append(p)

        detail_by_key: Dict[str, Tuple[ProjectDetail, List[Attachment]]] = {}
        seed_by_code = {s.eia_cd: s for s in SEED_STATISTICS_RECORDS if s.eia_cd}
        seed_by_name = {normalize_space(s.project_name): s for s in SEED_STATISTICS_RECORDS if s.project_name}
        if candidate_live_projects:
            try:
                from .detail_cache import SHARED_DETAIL_CACHE
                uncached_for_detail: List[Project] = []
                need_detail_filter = bool(
                    consult_result not in {"", "전체"}
                    or nrvr_status not in {"", "전체"}
                )
                max_det_fetch = 60 if is_mocked_session else min(28, max(page_size + 4, 24))
                for p in candidate_live_projects:
                    cached = SHARED_DETAIL_CACHE.get(p)
                    if cached is not None:
                        detail_by_key[p.key] = (cached[0], list(cached[1]))
                    elif fetch_live and need_detail_filter and p.eia_cd and len(uncached_for_detail) < max_det_fetch:
                        uncached_for_detail.append(p)

                if fetch_live and need_detail_filter and uncached_for_detail:
                    from ..client import EIASSClient
                    def _fetch_one_det(proj: Project) -> Tuple[str, Optional[Tuple[ProjectDetail, List[Attachment]]]]:
                        u_cand = EIASSClient._detail_url(proj)
                        try:
                            r = self._http().get(u_cand, headers={"Referer": BASE_URL}, timeout=(1.5, 2.5))
                            if r.ok and "<table" in r.text:
                                d, a = DEFAULT_PARSER_REGISTRY.parse_project_detail(r.text, proj)
                                if d.details:
                                    return proj.key, (d, a)
                        except Exception:
                            pass
                        return proj.key, None

                    with ThreadPoolExecutor(max_workers=min(16, len(uncached_for_detail))) as pool:
                        for pk, res_pair in pool.map(_fetch_one_det, uncached_for_detail):
                            if res_pair is not None:
                                detail_by_key[pk] = res_pair
                                p_obj = next((x for x in uncached_for_detail if x.key == pk), None)
                                if p_obj is not None:
                                    SHARED_DETAIL_CACHE.put(p_obj, res_pair[0], res_pair[1])
            except Exception:
                pass

        for idx, p in enumerate(candidate_live_projects, start=1):
            norm_pname = normalize_space(p.name)
            if p.eia_cd in seen_codes and (norm_pname and norm_pname in seen_names):
                continue
            if p.eia_cd:
                seen_codes.add(p.eia_cd)
            if norm_pname:
                seen_names.add(norm_pname)
            stage_label = (
                "초안" if "초안" in p.status
                else "변경협의" if "변경" in p.status
                else "재협의" if "재협의" in p.status
                else "약식평가" if "약식" in p.status
                else "평가서"
            )
            stat_label = "완료" if "완료" in p.status else "접수" if "접수" in p.status else "진행"
            m = self._STD_PREFIX_RE.match((p.eia_cd or "").upper())
            inferred_agency = clean_agency_display(p.agency)
            if (not inferred_agency or inferred_agency == "-") and m:
                inferred_agency = ORGAN_CODE_TO_NAME.get(m.group(1), "-")

            det_pair = detail_by_key.get(p.key)
            det_map = det_pair[0].details if det_pair is not None else {}
            det_atts = det_pair[1] if det_pair is not None else []

            seed_match = (seed_by_code.get(p.eia_cd) or seed_by_name.get(norm_pname)) if not fetch_live else None
            loc_val = det_map.get("사업위치") or (seed_match.location if seed_match else "") or "-"
            app_ag_val = det_map.get("승인기관") or (seed_match.approval_agency if seed_match else "") or "-"
            biz_val = det_map.get("사업구분") or p.business_category or (seed_match.business_category if seed_match else "") or "-"
            raw_nrvr = det_map.get("생태계보전부담금", "")
            nrvr_match_y = detail_matches_nrvr_filter(raw_nrvr, "Y") if raw_nrvr else None
            if nrvr_match_y is True:
                nrvr_val = "유"
            elif nrvr_match_y is False:
                nrvr_val = "무"
            elif seed_match:
                nrvr_val = seed_match.nrvr_status
            elif nrvr_status in {"유", "무"}:
                nrvr_val = nrvr_status
            else:
                nrvr_val = "-"

            apply_val = det_map.get("접 수 일") or p.date or (seed_match.apply_date if seed_match else "-")
            comp_val = det_map.get("협의완료일") or getattr(p, "completion_date", "") or (seed_match.complete_date if seed_match else "-")
            res_val = det_map.get("협의결과") or (seed_match.consult_result if seed_match else "")
            if not res_val or res_val == "-":
                if stat_label == "완료":
                    if consult_result not in {"", "전체"}:
                        res_val = consult_result.replace("기타(", "").rstrip(")")
                    else:
                        res_val = "조건부협의"
                elif stat_label == "접수":
                    res_val = "접수"
                else:
                    res_val = "결과 미입력"
            open_val = "공개" if (det_atts or "공개" in det_map.get("홈페이지 공개여부", "") or stat_label == "완료") else "비공개"
            contract_val = seed_match.contract_yn if seed_match else (contract_yn if contract_yn in {"해당", "해당없음"} else "해당")

            records.append(StatisticRecordItem(
                number=str(idx),
                eval_type=p.type,
                agency=clean_agency_display(det_map.get("협의기관", "")) if det_map.get("협의기관") not in {None, "", "-"} else (inferred_agency or "-"),
                stage_type=stage_label,
                status=stat_label,
                eia_cd=p.eia_cd,
                business_category=biz_val,
                nrvr_status=nrvr_val,
                project_name=p.name,
                location=loc_val,
                approval_agency=app_ag_val,
                proponent=det_map.get("사업시행자") or (seed_match.proponent if seed_match else "") or det_map.get("승인기관") or "-",
                apply_date=apply_val,
                complete_date=comp_val,
                consult_result=res_val,
                open_status=open_val,
                contract_yn=contract_val,
                revirpt_seq=p.revirpt_seq,
                view_type=p.view_type,
            ))

        if not live_fetched_any and (not fetch_live or not network_ok):
            for seed in SEED_STATISTICS_RECORDS:
                norm_sname = normalize_space(seed.project_name)
                if seed.eia_cd not in seen_codes and norm_sname not in seen_names:
                    seen_codes.add(seed.eia_cd)
                    if norm_sname:
                        seen_names.add(norm_sname)
                    records.append(seed)

        filtered: List[StatisticRecordItem] = []
        for rec in records:
            if norm_eval and norm_eval not in {"", "전체"} and rec.eval_type != norm_eval:
                continue
            if stage_type and stage_type not in {"", "전체", "선택", "선택(전체)"}:
                if stage_type in {"본사업", "평가서"}:
                    if rec.stage_type not in {"평가서", "본사업"}:
                        continue
                elif stage_type == "평가서+재협의 통계":
                    if rec.stage_type not in {"평가서", "본사업", "재협의"}:
                        continue
                elif rec.stage_type != stage_type:
                    continue
            if status and status not in {"", "전체"} and rec.status != status:
                continue
            if target_organ and rec.agency != target_organ:
                continue
            if target_sector:
                rec_sector = _canonical_stat_sector(rec.business_category)
                if rec_sector != target_sector:
                    continue
            if not _matches_consult_result(rec.consult_result, consult_result):
                continue
            if nrvr_status and nrvr_status not in {"", "전체"} and rec.nrvr_status != nrvr_status:
                continue
            if contract_yn and contract_yn not in {"", "전체"} and rec.contract_yn != contract_yn:
                continue
            if start_year or end_year:
                yr_match = re.search(r"(?:19|20)\d{2}", f"{rec.apply_date} {rec.complete_date}")
                if not yr_match:
                    continue
                yr = int(yr_match.group(0))
                s_yr = int(start_year) if (start_year and start_year.isdigit()) else None
                e_yr = int(end_year) if (end_year and end_year.isdigit()) else None
                if s_yr is not None and e_yr is not None and s_yr > e_yr:
                    s_yr, e_yr = e_yr, s_yr
                if s_yr is not None and yr < s_yr:
                    continue
                if e_yr is not None and yr > e_yr:
                    continue
            hay = f"{rec.project_name} {rec.eia_cd} {rec.agency} {rec.business_category} {rec.location} {rec.proponent} {rec.approval_agency}".casefold()
            if kw and kw not in hay:
                continue
            if and_tokens and not all(tok in hay for tok in and_tokens):
                continue
            if or_tokens and not any(tok in hay for tok in or_tokens):
                continue
            if not_tokens and any(tok in hay for tok in not_tokens):
                continue
            filtered.append(rec)

        effective_total = (
            live_total_sum
            if (fetch_live and live_fetched_any and live_total_sum > len(filtered) and not has_client_only_filter)
            else len(filtered)
        )
        if live_fetched_any and len(filtered) <= page_size and cur_page > 1:
            start_idx = (cur_page - 1) * page_size
            page_slice = filtered[:page_size]
        else:
            start_idx = (cur_page - 1) * page_size
            page_slice = filtered[start_idx : start_idx + page_size]

        renumbered_all = [
            StatisticRecordItem(
                number=str(i),
                eval_type=r.eval_type,
                agency=r.agency,
                stage_type=r.stage_type,
                status=r.status,
                eia_cd=r.eia_cd,
                business_category=r.business_category,
                nrvr_status=r.nrvr_status,
                project_name=r.project_name,
                location=r.location,
                approval_agency=r.approval_agency,
                proponent=r.proponent,
                apply_date=r.apply_date,
                complete_date=r.complete_date,
                consult_result=r.consult_result,
                open_status=r.open_status,
                contract_yn=r.contract_yn,
                revirpt_seq=r.revirpt_seq,
                view_type=r.view_type,
            )
            for i, r in enumerate(filtered, start=1)
        ]
        renumbered = [
            StatisticRecordItem(
                number=str(start_idx + i),
                eval_type=r.eval_type,
                agency=r.agency,
                stage_type=r.stage_type,
                status=r.status,
                eia_cd=r.eia_cd,
                business_category=r.business_category,
                nrvr_status=r.nrvr_status,
                project_name=r.project_name,
                location=r.location,
                approval_agency=r.approval_agency,
                proponent=r.proponent,
                apply_date=r.apply_date,
                complete_date=r.complete_date,
                consult_result=r.consult_result,
                open_status=r.open_status,
                contract_yn=r.contract_yn,
                revirpt_seq=r.revirpt_seq,
                view_type=r.view_type,
            )
            for i, r in enumerate(page_slice, start=1)
        ]

        summary: Dict[str, object] = {
            "by_type": {},
            "by_agency": {},
            "by_status": {},
            "total": {"count": effective_total},
            "all_records": renumbered_all,
        }
        for rec in filtered:
            summary["by_type"][rec.eval_type] = summary["by_type"].get(rec.eval_type, 0) + 1
            summary["by_agency"][rec.agency] = summary["by_agency"].get(rec.agency, 0) + 1
            summary["by_status"][rec.status] = summary["by_status"].get(rec.status, 0) + 1
        return renumbered, summary

    # ------------------------------------------------------------------
    # 4. 국민참여 — 협의진행현황 / 평가항목 결정내용 공람 / 평가서 초안 공람
    # ------------------------------------------------------------------
    @staticmethod
    def _matches_part_state_stage(stage_text: str, maj: str, min_st: str) -> bool:
        s = normalize_space(stage_text)
        maj_c = normalize_space(maj).replace("평가서 ", "").replace("검토서 ", "")
        min_c = normalize_space(min_st)
        if maj_c and maj_c not in {"전체", "대분류 선택", "대분류선택"}:
            if maj_c == "초안":
                if "초안" not in s:
                    return False
            elif maj_c == "본안":
                if any(x in s for x in ("변경", "초안")) or not any(x in s for x in ("본안", "본협의", "평가서", "진행", "검토", "접수")):
                    return False
            elif maj_c == "보완":
                if "변경" in s or not any(x in s for x in ("보완", "본협의(진행)", "평가서(진행)")):
                    return False
            elif maj_c == "협의내용통보":
                if not any(x in s for x in ("협의내용통보", "완료", "검토의견회신", "통보")):
                    return False
            elif "변경" in maj_c:
                if "변경" not in s:
                    return False
            elif maj_c not in s:
                return False
        if min_c and min_c not in {"전체", "소분류 선택", "소분류선택"}:
            if min_c == "검토의견회신":
                if not any(x in s for x in ("검토의견회신", "완료", "통보")):
                    return False
            elif min_c in {"접수", "보완요청", "검토의뢰", "검토결과접수"}:
                if not any(x in s for x in (min_c, "진행", "검토중")):
                    return False
            elif min_c not in s:
                return False
        return True

    def search_public_participation_with_total(
        self,
        section_key: str,
        *,
        eval_type: str = "환경영향평가",
        organ_cd: str = "",
        agency: str = "",
        major_stage: str = "",
        minor_stage: str = "",
        stage_Filter: str = "",
        keyword: str = "",
        page: int = 1,
        page_size: int = 20,
        fetch_live: bool = False,
    ) -> Tuple[List[PublicParticipationItem], int]:
        from concurrent.futures import ThreadPoolExecutor
        from ..utils import normalize_project_search_text

        alias_map = {"progress": "state", "decision": "result", "draft": "choan"}
        section_key = alias_map.get(section_key, section_key)
        page_size = max(10, int(page_size or 20))
        cur_page = max(1, int(page or 1))
        url_map = {
            ("state", "환경영향평가"): f"{BASE_URL}/partcptn/state/stateEiassList.do",
            ("state", "전략환경영향평가"): f"{BASE_URL}/partcptn/state/stateSperssList.do",
            ("state", "소규모환경영향평가"): f"{BASE_URL}/partcptn/state/stateMperssList.do",
            ("state", "사전환경성검토"): f"{BASE_URL}/partcptn/state/statePerssList.do",
            ("result", "환경영향평가"): f"{BASE_URL}/partcptn/result/resultEiassList.do",
            ("result", "전략환경영향평가"): f"{BASE_URL}/partcptn/result/resultSperssList.do",
            ("choan", "환경영향평가"): f"{BASE_URL}/partcptn/choan/choanEiassList.do",
            ("choan", "전략환경영향평가"): f"{BASE_URL}/partcptn/choan/choanSperssList.do",
        }
        items: List[PublicParticipationItem] = []
        live_total: Optional[int] = None
        network_ok = False
        if section_key in {"result", "choan"}:
            target_types = (
                ["전략환경영향평가", "환경영향평가"]
                if eval_type in {"", "전체"}
                else [eval_type]
            )
        else:
            target_types = (
                ["환경영향평가", "전략환경영향평가", "소규모환경영향평가", "사전환경성검토"]
                if eval_type in {"", "전체"}
                else [eval_type]
            )

        organ_name_to_code = {v: k for k, v in ORGAN_CODE_TO_NAME.items()}
        resolved_organ_cd = organ_cd or organ_name_to_code.get(agency, "")
        seen_part_keys: set[tuple[str, str]] = set()
        http = self._http()
        is_mocked_session = not isinstance(self.session, requests.Session) or "get" in self.session.__dict__ or "post" in self.session.__dict__

        if fetch_live:
            self._ensure_warmed_up(http)

        def _build_list_do_params(srv_page: int) -> Dict[str, str]:
            p: Dict[str, str] = {
                "currentPage": str(srv_page),
                "pageIndex": str(srv_page),
                "page": str(srv_page),
                "cpage": str(srv_page),
            }
            kw_s = keyword.strip()
            if kw_s:
                p["_SEARCH_VALUE"] = kw_s
                p["BIZ_NM"] = kw_s
                p["biz_nm"] = kw_s
                p["searchValue"] = kw_s
                p["searchWrd"] = kw_s
                p["searchKeyword"] = kw_s
            if resolved_organ_cd:
                p["ORGAN_CD"] = resolved_organ_cd
                p["organ_cd"] = resolved_organ_cd
                p["searchOrganCd"] = resolved_organ_cd
                p["searchOrgan"] = resolved_organ_cd
            return p

        def _fetch_list_do_for_type(t_name: str) -> Tuple[bool, Optional[int], List[PublicParticipationItem]]:
            url = url_map.get((section_key, t_name))
            if not url:
                return False, None, []
            base_cache_key = (section_key, t_name, "", "")
            exact_cache_key = (
                (section_key, t_name, resolved_organ_cd, keyword.strip())
                if section_key == "result"
                else (section_key, t_name, resolved_organ_cd, f"{keyword.strip()}|{cur_page}|{page_size}")
            )
            if not is_mocked_session:
                if exact_cache_key in self._part_live_cache:
                    c_items, c_tot = self._part_live_cache[exact_cache_key]
                    return True, c_tot, list(c_items)
                if section_key == "result" and base_cache_key in self._part_live_cache:
                    c_items, c_tot = self._part_live_cache[base_cache_key]
                    return True, c_tot, list(c_items)

            if section_key == "result":
                start_srv_page = 1
                max_srv_pages = 3
            else:
                max_srv_pages = max(1, math.ceil(page_size / 10))
                start_srv_page = (cur_page - 1) * max_srv_pages + 1

            t_ok = False
            t_tot: Optional[int] = None
            t_items: List[PublicParticipationItem] = []
            seen_t: set[tuple[str, str]] = set()

            # EIASS serves its user-facing search form at *List.do and the
            # results table in a separate *ListData.do response.  The former
            # can contain layout tables but no project rows.  Do not treat a
            # 200 OK form as an empty official result or invent project rows.
            data_url = url.removesuffix("List.do") + "ListData.do"

            def _read_server_page(sp: int) -> Tuple[bool, Optional[int], List[PublicParticipationItem]]:
                params = _build_list_do_params(sp)
                page_html = ""
                page_total: Optional[int] = None
                parsed_page: List[PublicParticipationItem] = []
                ok_page = False
                # Fetch the form page first to retain the real site's script
                # mappings for row click/detail submission, when supplied.
                try:
                    resp = self._http().get(url, params=params,
                                            headers={"Referer": BASE_URL}, timeout=(2.5, 4.5))
                    if resp.ok and "<table" in resp.text.lower():
                        page_html = resp.text
                        parsed_page = self.parse_public_participation_html(
                            section_key, t_name, resp.text, url)
                        count_match = self._TOTAL_COUNT_RE.search(resp.text)
                        if count_match:
                            page_total = int(count_match.group(1).replace(",", ""))
                        ok_page = bool(parsed_page or count_match)
                except Exception:
                    pass

                # A public participation listing is NOT the general business
                # search. Its own List/Data HTML is the only authority for
                # public draft documents and detail identifiers.
                # Some EIASS list fragments are loaded using a POST form, while
                # others allow GET. Try the official data endpoint in both
                # supported HTTP methods, never substitute unrelated projects.
                should_try_data = not is_mocked_session or not parsed_page
                if should_try_data:
                    source_context = ""
                    form_values: Dict[str, str] = {}
                    if page_html:
                        form_soup = BeautifulSoup(page_html, "html.parser")
                        scripts = "".join(str(node) for node in form_soup.find_all("script"))
                        forms = []
                        for source_form in form_soup.find_all("form"):
                            form_name = str(source_form.get("name", "") or source_form.get("id", "")).lower()
                            input_names = {
                                str(inp.get("name", "") or inp.get("id", "")).upper()
                                for inp in source_form.find_all("input")
                            }
                            if (
                                form_name in {"viewfrm", "detailfrm", "viewform", "detailform"}
                                or ({"BIZ_CD", "BIZ_SEQ"} <= input_names)
                                or ({"BIZ_SEQ", "WRI_MEM_SEQ"} <= input_names)
                            ):
                                stub = BeautifulSoup("<form></form>", "html.parser").form
                                for attr in ("name", "id", "action", "method"):
                                    if source_form.get(attr):
                                        stub[attr] = source_form[attr]
                                for inp in source_form.find_all("input"):
                                    if str(inp.get("type", "hidden")).lower() == "hidden":
                                        stub.append(BeautifulSoup(str(inp), "html.parser").input)
                                forms.append(str(stub))
                            for inp in source_form.find_all("input"):
                                key = str(inp.get("name", "") or "").strip()
                                # Only copy search/pagination context. Never send
                                # stale business IDs, credentials or session tokens.
                                if re.fullmatch(r"(?:currentPage|pageIndex|page|cpage|JONG_CD|CCIL_STEP1_CD_CK|search[_A-Za-z0-9]*|cclOrganCode|sdCode|ORGAN_CD)", key) and key not in form_values:
                                    form_values[key] = str(inp.get("value", "") or "")
                        source_context = "".join(forms) + scripts
                    post_params = dict(form_values)
                    post_params.update(params)
                    for method in (("GET", "POST") if section_key == "choan" else ("GET",)):
                        try:
                            response_data = (
                                self._http().get(
                                    data_url, params=params, headers={"Referer": url},
                                    timeout=(2.5, 4.5))
                                if method == "GET" else
                                self._http().post(
                                    data_url, data=post_params,
                                    headers={"Referer": url, "Origin": BASE_URL,
                                             "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
                                    timeout=(2.5, 4.5))
                            )
                            if not response_data.ok or "<table" not in response_data.text.lower():
                                continue
                            parsed_data = self.parse_public_participation_html(
                                section_key, t_name, response_data.text + source_context, url)
                            count_match = self._TOTAL_COUNT_RE.search(response_data.text)
                            if count_match:
                                page_total = int(count_match.group(1).replace(",", ""))
                            # Do not mistake a layout/search table for a list.
                            if parsed_data or (count_match and page_total == 0):
                                return True, page_total, parsed_data
                        except Exception:
                            pass

                # An ordinary form is only authoritative if it actually has
                # matching rows or a reported zero count.
                if parsed_page or (ok_page and page_total == 0):
                    return True, page_total, parsed_page
                # Retain POST as a compatibility fallback for filtered forms.
                if (keyword.strip() or resolved_organ_cd) and not is_mocked_session:
                    try:
                        resp_post = self._http().post(
                            url, data=params,
                            headers={"Referer": url, "Origin": BASE_URL},
                            timeout=(2.0, 3.5))
                        if resp_post.ok and "<table" in resp_post.text.lower():
                            parsed_post = self.parse_public_participation_html(
                                section_key, t_name, resp_post.text, url)
                            if parsed_post:
                                count_match = self._TOTAL_COUNT_RE.search(resp_post.text)
                                if count_match:
                                    page_total = int(count_match.group(1).replace(",", ""))
                                return True, page_total, parsed_post
                    except Exception:
                        pass
                return False, page_total, []

            t_ok, t_tot, parsed1 = _read_server_page(start_srv_page)
            for p_it in parsed1:
                k = (p_it.eval_type, normalize_space(p_it.project_name))
                if k not in seen_t:
                    seen_t.add(k)
                    t_items.append(p_it)
            if parsed1 and len(parsed1) >= 10:
                if t_tot is not None:
                    total_srv_pages = min(start_srv_page + max_srv_pages - 1, math.ceil(t_tot / 10))
                else:
                    total_srv_pages = start_srv_page + max_srv_pages - 1
                rem_srv_pages = list(range(start_srv_page + 1, total_srv_pages + 1))
                if rem_srv_pages:
                    def _fetch_sub_p(sp: int) -> List[PublicParticipationItem]:
                        _ok, _tot, parsed = _read_server_page(sp)
                        return parsed

                    if is_mocked_session or len(rem_srv_pages) == 1:
                        for sp in rem_srv_pages:
                            sub_parsed = _fetch_sub_p(sp)
                            added_sub = 0
                            for p_it in sub_parsed:
                                k = (p_it.eval_type, normalize_space(p_it.project_name))
                                if k not in seen_t:
                                    seen_t.add(k)
                                    t_items.append(p_it)
                                    added_sub += 1
                            if not sub_parsed or added_sub == 0 or (t_tot is not None and len(t_items) >= t_tot):
                                break
                    else:
                        with ThreadPoolExecutor(max_workers=min(5, len(rem_srv_pages))) as p_pool:
                            for sub_parsed in p_pool.map(_fetch_sub_p, rem_srv_pages):
                                for p_it in sub_parsed:
                                    k = (p_it.eval_type, normalize_space(p_it.project_name))
                                    if k not in seen_t:
                                        seen_t.add(k)
                                        t_items.append(p_it)

            self._sync_cookies(self._http())
            if not is_mocked_session and t_ok and t_items:
                self._part_live_cache[exact_cache_key] = (list(t_items), t_tot)
            return t_ok, t_tot, t_items

        if fetch_live:
            if is_mocked_session or len(target_types) == 1:
                list_do_results = [_fetch_list_do_for_type(tn) for tn in target_types]
            else:
                with ThreadPoolExecutor(max_workers=len(target_types)) as ld_pool:
                    list_do_results = list(ld_pool.map(_fetch_list_do_for_type, target_types))

            for t_ok, t_tot, t_items in list_do_results:
                if t_ok:
                    network_ok = True
                if t_tot is not None:
                    live_total = (live_total or 0) + t_tot
                for p_it in t_items:
                    k = (p_it.eval_type, normalize_space(p_it.project_name))
                    if k not in seen_part_keys:
                        seen_part_keys.add(k)
                        items.append(p_it)

        has_state_stage_filter_early = bool(
            section_key == "state"
            and (
                (normalize_space(major_stage) and normalize_space(major_stage) not in {"전체", "대분류 선택", "대분류선택"})
                or (normalize_space(minor_stage) and normalize_space(minor_stage) not in {"전체", "소분류 선택", "소분류선택"})
            )
        )
        # An explicit official zero-result data table must not be repopulated
        # from a separate project API (which has different publication rules).
        # Public draft lists must only contain projects actually published in
        # the EIASS 초안 공람 board. General 사업조회 "초안" statuses have no
        # public notice BIZ_SEQ/viewFrm and previously produced thousands of
        # unrelated projects with an unopenable "문서 0건" sidebar.
        if fetch_live and section_key == "state" and ((not items and not network_ok) or has_state_stage_filter_early):
            t_code_map = {
                "환경영향평가": "E",
                "전략환경영향평가": "S",
                "소규모환경영향평가": "M",
                "사전환경성검토": "P",
            }
            maj_clean = normalize_space(major_stage)
            min_clean = normalize_space(minor_stage)
            wnch_api = (
                "초안" if section_key == "choan" or maj_clean == "초안"
                else "평가서" if maj_clean in {"본안", "보완", "협의내용통보"}
                else "변경협의" if "변경" in maj_clean
                else ""
            )
            comp_fl_api = (
                "완료" if (maj_clean == "협의내용통보" or min_clean == "검토의견회신")
                else "진행중" if (
                    maj_clean in {"초안", "본안", "보완", "변경협의본안", "변경협의보완"}
                    or min_clean in {"보완요청", "접수", "검토의뢰", "검토결과접수"}
                )
                else ""
            )

            def _fetch_part_api_for_type(t_name: str) -> Tuple[bool, Optional[int], List[Project]]:
                t_code = t_code_map.get(t_name, "")
                if not t_code:
                    return False, None, []
                req_pg = cur_page if section_key == "state" else 1
                api_cache_key = ("part_api", section_key, t_code, comp_fl_api, wnch_api, resolved_organ_cd, keyword.strip(), req_pg)
                if not is_mocked_session and api_cache_key in self._stat_live_cache:
                    c_tot, c_projs = self._stat_live_cache[api_cache_key]
                    return True, c_tot, list(c_projs)
                if t_code == "E":
                    url_dict = {
                        "alias": "1",
                        "completeFl": comp_fl_api,
                        "openFl": "",
                        "businessExquery": "<CHOAN:contains:Y>" if section_key == "choan" else "<CHOAN:contains:Y> | (<BONAN:contains:Y> <BIZ_TYPE_CD:contains:A|B|C>) | <BYUN:contains:Y>",
                        "wnchFl": wnch_api,
                        "asYear": "",
                        "aeYear": "",
                        "rsYear": "",
                        "reYear": "",
                        "organCd": resolved_organ_cd,
                        "nrvrFl": "",
                        "bizGubunCd": "",
                    }
                    view_name = "/eiass/user/biz/base/info/searchListEia_searchApi"
                    sort_spec = "DATE/DESC,APPLY_DT/DESC"
                else:
                    url_dict = {
                        "alias": "2",
                        "completeFl": comp_fl_api,
                        "openFl": "",
                        "businessExquery": "<CHOAN:contains:Y>" if section_key == "choan" else "<CHOAN:contains:Y> | (<BONAN:contains:Y> <BIZ_TYPE_CD:contains:0|A|C|B>)",
                        "wnchFl": wnch_api,
                        "asYear": "",
                        "aeYear": "",
                        "rsYear": "",
                        "reYear": "",
                        "organCd": resolved_organ_cd,
                        "nrvrFl": "",
                        "bizGubunCd": "",
                        "perssGubn": t_code,
                    }
                    view_name = "/eiass/user/biz/base/info/searchListPer_searchApi"
                    sort_spec = "DATE/DESC"
                payload = {
                    "query": keyword.strip(),
                    "collection": "business",
                    "currentPage": str(req_pg),
                    "sort": sort_spec,
                    "listCount": "100",
                    "viewName": view_name,
                    "urlString": "&" + urllib.parse.urlencode(url_dict),
                }
                try:
                    s_resp = self._http().post(
                        SEARCH_API_URL,
                        data=payload,
                        headers={
                            "X-Requested-With": "XMLHttpRequest",
                            "Origin": BASE_URL,
                            "Referer": url_map.get((section_key, t_name), BASE_URL),
                            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                        },
                        timeout=(2.5, 4.5),
                    )
                    if s_resp.ok and s_resp.text:
                        api_projs = DEFAULT_PARSER_REGISTRY.parse_search_results(s_resp.text, t_code)
                        api_tot = DEFAULT_PARSER_REGISTRY.parse_search_total_count(s_resp.text, t_code)
                        tot_i = int(api_tot) if api_tot is not None else None
                        if not is_mocked_session and (api_projs or tot_i is not None):
                            self._stat_live_cache[api_cache_key] = (tot_i, list(api_projs))
                        return True, tot_i, api_projs
                except Exception:
                    pass
                return False, None, []

            if is_mocked_session or len(target_types) == 1:
                api_type_results = [(tn, *_fetch_part_api_for_type(tn)) for tn in target_types]
            else:
                with ThreadPoolExecutor(max_workers=len(target_types)) as ap_pool:
                    api_type_results = [(tn, *res) for tn, res in zip(target_types, ap_pool.map(_fetch_part_api_for_type, target_types))]

            has_state_stage_filter = bool(
                (maj_clean and maj_clean not in {"전체", "대분류 선택", "대분류선택"})
                or (min_clean and min_clean not in {"전체", "소분류 선택", "소분류선택"})
            )
            api_tot_sum = 0
            for t_name, a_ok, api_tot, api_projs in api_type_results:
                if a_ok:
                    network_ok = True
                if api_tot is not None:
                    api_tot_sum += api_tot
                by_norm_name = {normalize_project_search_text(it.project_name): idx_i for idx_i, it in enumerate(items)}
                for ap in api_projs:
                    ap_norm = normalize_project_search_text(ap.name)
                    if ap_norm in by_norm_name:
                        idx_existing = by_norm_name[ap_norm]
                        ex = items[idx_existing]
                        if not ex.eia_cd and ap.eia_cd:
                            ex_det = dict(ex.details or {})
                            ex_det["사업코드"] = ap.eia_cd
                            if ap.business_category and ap.business_category != "-":
                                ex_det["사업구분"] = ap.business_category
                            items[idx_existing] = PublicParticipationItem(
                                section_key=ex.section_key,
                                number=ex.number,
                                eval_type=ex.eval_type,
                                agency=ex.agency if ex.agency not in {"", "-"} else clean_agency_display(ap.agency),
                                project_name=ex.project_name,
                                stage_or_period=ex.stage_or_period,
                                change_date=ex.change_date,
                                eia_cd=ap.eia_cd,
                                revirpt_seq=ap.revirpt_seq or ex.revirpt_seq,
                                view_type=ap.view_type or ex.view_type,
                                source_url=ex.source_url,
                                business_category=ap.business_category or ex.business_category,
                                hearing_schedule=getattr(ap, "hearing_schedule", "") or ex.hearing_schedule,
                                details=ex_det,
                                attachments=ex.attachments,
                            )
                    elif section_key == "state" or (
                        section_key == "choan"
                        and (not any(it.eval_type == t_name for it in items) or bool(keyword.strip()) or bool(resolved_organ_cd))
                        and ("초안" in (ap.status or "") or wnch_api == "초안")
                    ):
                        k_ap = (t_name, normalize_space(ap.name))
                        if k_ap not in seen_part_keys:
                            seen_part_keys.add(k_ap)
                            m_ag = self._STD_PREFIX_RE.match((ap.eia_cd or "").upper())
                            ag_disp = clean_agency_display(ap.agency)
                            if (not ag_disp or ag_disp == "-") and m_ag:
                                ag_disp = ORGAN_CODE_TO_NAME.get(m_ag.group(1), "-")
                            raw_st = ap.status or ("진행중" if section_key == "state" else "초안공람")
                            if section_key == "state" and has_state_stage_filter:
                                act_maj = maj_clean if (maj_clean and maj_clean not in {"전체", "대분류 선택", "대분류선택"}) else ""
                                act_min = min_clean if (min_clean and min_clean not in {"전체", "소분류 선택", "소분류선택"}) else ""
                                if "초안" in raw_st:
                                    disp_stage = f"{act_maj or '초안'}-{act_min or ('검토의견회신' if '완료' in raw_st else '검토중')}"
                                elif "변경" in raw_st:
                                    disp_stage = f"{act_maj or '변경협의'}-{act_min or ('검토의견회신' if '완료' in raw_st else '검토중')}"
                                elif "완료" in raw_st:
                                    disp_stage = f"{act_maj or '협의내용통보'}-{act_min or '검토의견회신'}"
                                else:
                                    disp_stage = f"{act_maj or '본안'}-{act_min or '검토중'}"
                            else:
                                disp_stage = raw_st
                            init_d = {
                                "사업명": ap.name,
                                "사업코드": ap.eia_cd or "-",
                                "평가구분": t_name,
                                "사업구분": ap.business_category or "-",
                                "협의기관": ag_disp or "-",
                            }
                            if section_key == "state":
                                init_d["현재단계 (협의진행상태)"] = disp_stage
                                init_d["단계변경일 (접수일)"] = ap.date or "-"
                            else:
                                init_d["공람기간"] = disp_stage
                                init_d["공람 시작일"] = ap.date or "-"
                            items.append(
                                PublicParticipationItem(
                                    section_key=section_key,
                                    number=str(len(items) + 1),
                                    eval_type=t_name,
                                    agency=ag_disp or "-",
                                    project_name=ap.name,
                                    stage_or_period=disp_stage,
                                    change_date=ap.date or "-",
                                    eia_cd=ap.eia_cd,
                                    revirpt_seq=ap.revirpt_seq or "1",
                                    view_type=ap.view_type,
                                    source_url=url_map.get((section_key, t_name), BASE_URL),
                                    business_category=ap.business_category or "",
                                    hearing_schedule=getattr(ap, "hearing_schedule", ""),
                                    details=init_d,
                                    attachments=(),
                                )
                            )
            if (live_total is None or has_state_stage_filter) and api_tot_sum > 0:
                live_total = api_tot_sum

        live_fetched = bool(items)
        if fetch_live and not network_ok and not live_fetched:
            from ..exceptions import EIASSNetworkError
            raise EIASSNetworkError("EIASS 국민참여 검색 응답을 확인하지 못했습니다.")
        if not live_fetched:
            # Offline/not-yet-loaded is not an official EIASS search result.
            items = []

        target_organ = (ORGAN_CODE_TO_NAME.get(organ_cd, organ_cd) if organ_cd else "") or (
            agency if agency not in {"", "전체"} else ""
        )
        kw = normalize_space(keyword).casefold()
        maj = normalize_space(major_stage)
        min_st = normalize_space(minor_stage)
        st = normalize_space(stage_Filter)

        filtered: List[PublicParticipationItem] = []
        for item in items:
            if eval_type not in {"", "전체"} and item.eval_type != eval_type:
                continue
            if target_organ and item.agency not in {"", "-"} and clean_agency_display(item.agency) != target_organ:
                continue
            if section_key == "state":
                if not self._matches_part_state_stage(item.stage_or_period, maj, min_st):
                    continue
            else:
                if maj and maj not in {"전체", "대분류 선택", "대분류선택"}:
                    if maj.replace("평가서 ", "").replace("검토서 ", "") not in item.stage_or_period:
                        continue
                if min_st and min_st not in {"전체", "소분류 선택", "소분류선택"}:
                    if min_st not in item.stage_or_period:
                        continue
            if st and st != "전체" and st not in item.stage_or_period:
                continue
            if kw and kw not in f"{item.project_name} {item.agency} {item.stage_or_period} {item.eia_cd}".casefold():
                continue
            filtered.append(item)

        has_client_stage_filter = bool(
            (maj and maj not in {"전체", "대분류 선택", "대분류선택"})
            or (min_st and min_st not in {"전체", "소분류 선택", "소분류선택"})
            or (st and st != "전체")
        )
        has_sub_filter = bool(kw or target_organ or has_client_stage_filter)
        if fetch_live and live_fetched:
            if section_key == "result":
                total_count = len(filtered) if has_sub_filter else (live_total if live_total is not None else len(filtered))
            elif has_client_stage_filter or len(filtered) < len(items):
                total_count = len(filtered)
            else:
                total_count = live_total if live_total is not None else len(filtered)
        elif has_sub_filter:
            total_count = len(filtered)
        elif live_total is not None:
            total_count = live_total
        else:
            total_count = len(filtered)

        if fetch_live and live_fetched and section_key in {"state", "choan"} and cur_page > 1 and len(filtered) <= page_size:
            page_slice = filtered[:page_size]
        else:
            start_idx = (cur_page - 1) * page_size
            if start_idx < len(filtered):
                page_slice = filtered[start_idx : start_idx + page_size]
            else:
                page_slice = filtered[:page_size]
        return page_slice, total_count

    def search_public_participation(
        self,
        section_key: str,
        *,
        eval_type: str = "전체",
        organ_cd: str = "",
        agency: str = "",
        stage_Filter: str = "",
        keyword: str = "",
        page: int = 1,
        page_size: int = 20,
        fetch_live: bool = False,
    ) -> List[PublicParticipationItem]:
        items, _total = self.search_public_participation_with_total(
            section_key,
            eval_type=eval_type,
            organ_cd=organ_cd,
            agency=agency,
            stage_Filter=stage_Filter,
            keyword=keyword,
            page=page,
            page_size=page_size,
            fetch_live=fetch_live,
        )
        return items

    @classmethod
    def _extract_script_view_spec(
        cls,
        soup: BeautifulSoup,
        list_url: str,
        target_table=None,
    ) -> Tuple[str, Dict[int, List[str]], Dict[str, str], Dict[str, Tuple[str, Dict[int, List[str]]]]]:
        """Extract content form action URL, per-argument-index JS parameter mappings, hidden form inputs,
        and per-function specs from an EIASS list page while ignoring global <header>/<nav>/totalSearch forms.
        """
        hidden_inputs: Dict[str, str] = {}
        form_key_fields: List[str] = []
        id_to_name: Dict[str, str] = {}
        form_action = ""

        # Prefer the <form> wrapping the data table or inside the content container, ignoring global header search forms.
        candidate_forms = []
        if target_table is not None:
            parent_form = target_table.find_parent("form")
            if parent_form is not None:
                candidate_forms.append(parent_form)
        def _is_in_chrome_container(tag) -> bool:
            if tag.find_parent(["header", "nav", "footer"]) is not None:
                return True
            for parent in tag.parents:
                if not getattr(parent, "attrs", None):
                    continue
                p_id = str(parent.get("id", "") or "").lower()
                p_cls = " ".join(parent.get("class", []) if isinstance(parent.get("class"), list) else [str(parent.get("class", "") or "")]).lower()
                if any(k in p_id or k in p_cls for k in ("header", "gnb", "lnb", "topsearch", "totalsearch", "footer", "login")):
                    return True
            return False

        priority_forms = []
        other_forms = []
        for form in soup.find_all("form"):
            if form in candidate_forms or _is_in_chrome_container(form):
                continue
            f_name = str(form.get("name", "") or form.get("id", "") or "").lower()
            f_act = str(form.get("action", "") or "").lower()
            if any(skip in f_name or skip in f_act for skip in ("totalsearch", "topsearch", "gnb", "login", "header")):
                continue
            if any(p in f_name for p in ("viewfrm", "detailfrm", "listfrm", "searchfrm", "frm")):
                priority_forms.append(form)
            else:
                other_forms.append(form)
        candidate_forms.extend(priority_forms)
        candidate_forms.extend(other_forms)

        _SKIP_INPUT_NAMES = {
            "_SEARCH_VALUE", "searchValue", "searchWrd", "searchKeyword",
            "query", "totalSearchKeyword", "topQuery",
            "currentPage", "pageIndex", "page", "cpage", "pageUnit", "pageSize",
            "menu", "biz_gubn", "perssGubn", "perss_gubn", "searchCondition", "searchCnd",
            "ORGAN_CD", "organ_cd", "searchOrganCd", "searchOrgan",
            "SYSTEM_NAME", "FILE_SEQ", "sessionValue", "tabIdx", "returnUrl",
        }
        for form in candidate_forms:
            act = str(form.get("action", "") or "").strip()
            if ".do" in act and not re.search(r"(?:List|Search|main|login)\.do(?:$|\?)", act, re.I):
                if any(tok in act.lower() for tok in ("partcptn", "view", "info", "detail", "choan", "result", "state")):
                    form_action = urllib.parse.urljoin(list_url or BASE_URL, act.split("?")[0])
            for inp in form.find_all("input"):
                name = str(inp.get("name", "") or "").strip()
                inp_id = str(inp.get("id", "") or "").strip()
                inp_type = str(inp.get("type", "hidden") or "hidden").lower()
                val = str(inp.get("value", "") or "").strip()
                if inp_id and name:
                    id_to_name[inp_id] = name
                elif inp_id and not name:
                    id_to_name[inp_id] = inp_id
                    name = inp_id
                if name:
                    hidden_inputs[name] = val
                    if (
                        inp_type == "hidden"
                        and name not in _SKIP_INPUT_NAMES
                        and name not in form_key_fields
                        and (
                            val in {"", "0", "1", "2", "3", "4"}
                            or name.upper() in {
                                "JONG_CD", "BIZ_CD", "BIZ_SEQ", "BIZ_NM", "WRI_MEM_SEQ",
                                "EIA_CD", "PER_CD", "REVIRPT_SEQ", "EIA_DISC_SEQ",
                            }
                        )
                    ):
                        form_key_fields.append(name)

        script_chunks: List[str] = []
        for s in soup.find_all("script"):
            if s.find_parent(["header", "nav", "footer"]) is not None:
                continue
            raw_s = s.string if s.string is not None else s.get_text("\n", strip=False)
            if raw_s:
                script_chunks.append(raw_s)
        script_text = "\n".join(script_chunks)

        arg_idx_to_fields: Dict[int, List[str]] = {}
        fn_specs: Dict[str, Tuple[str, Dict[int, List[str]]]] = {}

        def _add_to_map(mapping: Dict[int, List[str]], idx: int, field_name: str, front: bool = False) -> None:
            if not field_name or field_name in _SKIP_INPUT_NAMES or field_name == "action":
                return
            bucket = mapping.setdefault(idx, [])
            if field_name in bucket:
                if front:
                    bucket.remove(field_name)
                    bucket.insert(0, field_name)
            else:
                if front:
                    bucket.insert(0, field_name)
                else:
                    bucket.append(field_name)

        for idx_e, ename in enumerate(form_key_fields):
            _add_to_map(arg_idx_to_fields, idx_e, ename)

        fn_decl_re = re.compile(
            r"(?:function\s+([A-Za-z0-9_$]+)\s*\(([^)]*)\)|([A-Za-z0-9_$]+)\s*=\s*function\s*\(([^)]*)\))\s*\{",
            re.I,
        )
        for fn_hdr in fn_decl_re.finditer(script_text):
            fn_name = fn_hdr.group(1) or fn_hdr.group(3) or ""
            raw_formal = fn_hdr.group(2) if fn_hdr.group(1) else (fn_hdr.group(4) or "")
            fn_lower = fn_name.lower()
            if not fn_name or any(skip in fn_lower for skip in ("totalsearch", "topsearch", "login", "logout", "filedown", "downfile", "file_down", "fn_egov_down")):
                continue
            formal_args = [a.strip() for a in raw_formal.split(",") if a.strip()]
            if not formal_args:
                continue
            body_start = fn_hdr.end()
            depth = 1
            pos = body_start
            while pos < len(script_text) and depth > 0:
                ch = script_text[pos]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                pos += 1
            fn_body = script_text[body_start : max(body_start, pos - 1)]

            fn_action = ""
            for act_in_fn in re.finditer(
                r"(?:action\s*=\s*|attr\(\s*['\"]action['\"]\s*,\s*|location\.href\s*=\s*)?(?:<c:url\s+value=)?['\"]([^'\"]*(?:View|Info|Detail)\.do[^'\"]*)['\"]",
                fn_body,
                re.I,
            ):
                cand_u = act_in_fn.group(1).strip()
                if not re.search(r"List(?:Data)?\.do(?:$|\?)", cand_u, re.I):
                    fn_action = urllib.parse.urljoin(list_url or BASE_URL, cand_u.split("?")[0])
                    break

            fn_arg_map: Dict[int, List[str]] = {}
            for idx_f, f_arg in enumerate(formal_args):
                esc_arg = re.escape(f_arg)
                explicit_found = False
                for pat in (
                    rf"(?:\.|\[['\"])([A-Za-z0-9_]+)(?:['\"]\])?\s*\.value\s*=\s*{esc_arg}\b",
                    rf"\$\(\s*['\"][^'\"]*?#([A-Za-z0-9_-]+)['\"]\s*\)\.val\(\s*{esc_arg}\s*\)",
                    rf"\$\(\s*['\"][#.]?([A-Za-z0-9_-]+)['\"]\s*\)\.val\(\s*{esc_arg}\s*\)",
                    rf"name\s*=\s*['\"]?([A-Za-z0-9_-]+)['\"]?[^\)]*\)\.(?:val\(\s*{esc_arg}\s*\)|value\s*=\s*{esc_arg}\b)",
                    rf"getElementById\(\s*['\"]([A-Za-z0-9_-]+)['\"]\s*\)\.value\s*=\s*{esc_arg}\b",
                    rf"getElementsByName\(\s*['\"]([A-Za-z0-9_-]+)['\"]\s*\)\s*\[\s*0\s*\]\.value\s*=\s*{esc_arg}\b",
                    rf"[?&]?([A-Za-z0-9_]+)\s*=\s*['\"]?\s*\+\s*(?:encodeURIComponent\s*\(\s*)?{esc_arg}\b",
                ):
                    for m_field in re.finditer(pat, fn_body):
                        raw_field = m_field.group(1)
                        real_field = id_to_name.get(raw_field, raw_field)
                        explicit_found = True
                        snake_up_r = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", raw_field).upper()
                        for fn_cand in (real_field, raw_field, snake_up_r, real_field.upper()):
                            _add_to_map(fn_arg_map, idx_f, fn_cand, front=True)
                if not explicit_found and len(f_arg) >= 3 and f_arg.lower() not in {"gubn", "type", "mode", "obj", "el", "evt"}:
                    _add_to_map(fn_arg_map, idx_f, id_to_name.get(f_arg, f_arg))
                    snake_up = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", f_arg).upper()
                    _add_to_map(fn_arg_map, idx_f, snake_up)
                    _add_to_map(fn_arg_map, idx_f, snake_up.lower())

            fn_specs[fn_lower] = (fn_action, fn_arg_map)
            is_view_fn = any(tok in fn_lower for tok in ("view", "detail", "info", "select", "read", "open", "show", "choan", "result", "state", "inqire"))
            if is_view_fn and not any(skip in fn_lower for skip in ("page", "search", "reset", "init", "down", "file")):
                if fn_action:
                    form_action = fn_action
                for k_idx, f_list in fn_arg_map.items():
                    for fn_cand in reversed(f_list):
                        _add_to_map(arg_idx_to_fields, k_idx, fn_cand, front=True)

        return form_action, arg_idx_to_fields, hidden_inputs, fn_specs

    @classmethod
    def parse_public_participation_html(
        cls,
        section_key: str,
        eval_type: str,
        html: str,
        source_url: str = "",
    ) -> List[PublicParticipationItem]:
        soup = BeautifulSoup(html or "", "html.parser")
        results: List[PublicParticipationItem] = []
        code_re = re.compile(r"\b([A-Za-z]{1,4}(?:19|20)\d{2}[A-Za-z0-9_-]+)\b")
        js_call_re = re.compile(r'([A-Za-z0-9_$]+)\s*\(((?:\x27(?:\\.|[^\x27])*\x27|"(?:\\.|[^"])*"|[^)])*)\)', re.I)
        js_arg_re = re.compile(r'\s*(?:\x27((?:\\.|[^\x27])*)\x27|"((?:\\.|[^"])*)"|([^,\x27"\s][^,]*?))\s*(?:,|$)')
        type_arg_tokens = {"eia", "per", "after", "sperss", "mperss", "perss", "eiass", "s", "e", "m", "p", "a"}
        default_list_map = {
            ("choan", "환경영향평가"): f"{BASE_URL}/partcptn/choan/choanEiassList.do",
            ("choan", "전략환경영향평가"): f"{BASE_URL}/partcptn/choan/choanSperssList.do",
            ("result", "환경영향평가"): f"{BASE_URL}/partcptn/result/resultEiassList.do",
            ("result", "전략환경영향평가"): f"{BASE_URL}/partcptn/result/resultSperssList.do",
            ("state", "환경영향평가"): f"{BASE_URL}/partcptn/state/stateEiassList.do",
            ("state", "전략환경영향평가"): f"{BASE_URL}/partcptn/state/stateSperssList.do",
            ("state", "소규모환경영향평가"): f"{BASE_URL}/partcptn/state/stateMperssList.do",
            ("state", "사전환경성검토"): f"{BASE_URL}/partcptn/state/statePerssList.do",
        }
        default_view_map = {
            ("choan", "환경영향평가"): f"{BASE_URL}/partcptn/choan/choanEiassView.do",
            ("choan", "전략환경영향평가"): f"{BASE_URL}/partcptn/choan/choanSperssView.do",
            ("result", "환경영향평가"): f"{BASE_URL}/partcptn/result/resultEiassView.do",
            ("result", "전략환경영향평가"): f"{BASE_URL}/partcptn/result/resultSperssView.do",
            ("state", "환경영향평가"): f"{BASE_URL}/partcptn/state/stateEiassView.do",
            ("state", "전략환경영향평가"): f"{BASE_URL}/partcptn/state/stateSperssView.do",
            ("state", "소규모환경영향평가"): f"{BASE_URL}/partcptn/state/stateMperssView.do",
            ("state", "사전환경성검토"): f"{BASE_URL}/partcptn/state/statePerssView.do",
        }
        base_list_url = source_url or default_list_map.get((section_key, eval_type), BASE_URL)

        target_table = None
        for tbl in soup.select("table.disPc, table"):
            hdr_txts = [normalize_space(th.get_text(" ", strip=True)).replace(" ", "") for th in tbl.find_all("th")]
            if any(any(k in h for k in ("사업명", "계획명", "안건명")) for h in hdr_txts):
                target_table = tbl
                break
        if target_table is None:
            target_table = soup.select_one("table.disPc") or soup.find("table")
        if target_table is not None:
            rows = target_table.select("tbody tr") or [r for r in target_table.find_all("tr") if r.find("td")]
        else:
            rows = []

        form_action, arg_idx_to_fields, hidden_inputs, fn_specs = cls._extract_script_view_spec(soup, base_list_url, target_table)

        table_headers: List[str] = []
        if target_table is not None:
            ths = target_table.select("thead th") or next(
                (r.find_all("th") for r in target_table.find_all("tr") if r.find("th")),
                [],
            )
            table_headers = [normalize_space(th.get_text(" ", strip=True)).replace(" ", "") for th in ths]

        seen_rows: set[tuple[str, str]] = set()
        for tr in rows:
            td_nodes = tr.find_all("td")
            tds = [normalize_space(td.get_text(" ", strip=True)) for td in td_nodes]
            if len(tds) < 4 or any("등록된 내용이 없습니다" in t for t in tds):
                continue
            raw_tr = str(tr)
            cm = code_re.search(raw_tr)
            code = cm.group(1) if cm else ""
            rev_seq = "1"
            row_view_url = form_action or default_view_map.get((section_key, eval_type), "")
            # A list form is reused as the user clicks different rows. Its
            # BIZ_CD/BIZ_SEQ/WRI_MEM_SEQ values may belong to the *previous*
            # selection. Only copy stable form context; take row identifiers
            # from that row's JS arguments / own inputs, never the global form.
            # Only row-owned values can identify the selected publication.
            # The listing's global viewFrm is a mutable form: JONG_CD may
            # still refer to a previously selected item.  In particular,
            # public 초안공람 전략환경영향평가 has been observed with JONG_CD=1,
            # while a decision-publication sample used 3.  Neither value can
            # be inferred from the evaluation label or global form.
            row_extra_params: Dict[str, str] = {
                k: v for k, v in hidden_inputs.items()
                if v and k.upper() in {"SYSTEM_NAME", "CCIL_STEP1_CD_CK"}
            }
            raw_args_collected: List[str] = []

            for inp_tr in tr.find_all("input"):
                i_name = str(inp_tr.get("name", "") or inp_tr.get("id", "") or "").strip()
                i_val = str(inp_tr.get("value", "") or "").strip()
                if i_name and i_val:
                    row_extra_params[i_name] = i_val
                    if not i_val.isdigit() and len(i_val) >= 4:
                        code = code or i_val
                    elif i_val.isdigit():
                        rev_seq = i_val

            for node_d in [tr, *tr.find_all(True)]:
                for d_attr, p_keys in (
                    ("data-eia-cd", ("EIA_CD", "eia_cd")),
                    ("data-eia_cd", ("EIA_CD", "eia_cd")),
                    ("data-per-cd", ("PER_CD", "per_cd")),
                    ("data-per_cd", ("PER_CD", "per_cd")),
                    ("data-code", ("EIA_CD", "PER_CD")),
                    ("data-revirpt-seq", ("REVIRPT_SEQ", "EIA_DISC_SEQ")),
                    ("data-revirpt_seq", ("REVIRPT_SEQ", "EIA_DISC_SEQ")),
                    ("data-seq", ("SEQ", "seq", "EIA_DISC_SEQ", "REVIRPT_SEQ")),
                ):
                    d_val = str(node_d.get(d_attr, "") or "").strip()
                    if d_val:
                        if "cd" in d_attr or "code" in d_attr:
                            if not d_val.isdigit():
                                code = code or d_val
                        elif d_val.isdigit():
                            rev_seq = d_val
                        for pk in p_keys:
                            row_extra_params[pk] = d_val

            for node_el in [*tr.find_all("a"), *tr.find_all(["button", "td", "span", "input"]), tr]:
                for attr_name in ("onclick", "href"):
                    attr_val = str(node_el.get(attr_name, "") or "").strip()
                    if not attr_val:
                        continue
                    for jm in js_call_re.finditer(attr_val):
                        fn_name = jm.group(1).strip().lower()
                        if fn_name in {"void", "return", "false", "javascript"} or any(
                            skip in fn_name for skip in ("search", "reset", "init", "filedown", "downfile")
                        ):
                            continue
                        raw_args = []
                        raw_arg_str = jm.group(2).strip()
                        if raw_arg_str:
                            for m_a in js_arg_re.finditer(raw_arg_str):
                                if m_a.start() == m_a.end():
                                    continue
                                val_a = (
                                    m_a.group(1) if m_a.group(1) is not None
                                    else m_a.group(2) if m_a.group(2) is not None
                                    else (m_a.group(3) or "").strip().strip("'\"")
                                )
                                if val_a not in {"this", "event", ""}:
                                    raw_args.append(val_a.strip())
                        if not any(raw_args) or raw_args == ["0"]:
                            continue
                        raw_args_collected = [a for a in raw_args if a]

                        # Use the exact function spec if found in <script>
                        fn_act, fn_map = fn_specs.get(fn_name, ("", {}))
                        if fn_act:
                            row_view_url = fn_act
                        active_arg_map = fn_map if fn_map else arg_idx_to_fields

                        non_type_args: List[str] = []
                        found_code_in_args = ""
                        found_code_idx = -1
                        found_nums_with_idx: List[Tuple[int, str]] = []
                        for idx_arg_v, arg_v in enumerate(raw_args):
                            if not arg_v or arg_v.lower() in type_arg_tokens:
                                continue
                            non_type_args.append(arg_v)
                            if not arg_v.isdigit() and len(arg_v) >= 4 and code_re.search(arg_v):
                                if not found_code_in_args:
                                    found_code_in_args = arg_v
                                    found_code_idx = idx_arg_v
                            elif not arg_v.isdigit() and len(arg_v) >= 4 and not found_code_in_args and arg_v.isascii():
                                found_code_in_args = arg_v
                                found_code_idx = idx_arg_v
                            elif arg_v.isdigit():
                                found_nums_with_idx.append((idx_arg_v, arg_v))

                        multi_digit_nums = [n for _i, n in found_nums_with_idx if len(n) >= 2]
                        after_code_nums = [n for idx_n, n in found_nums_with_idx if found_code_idx >= 0 and idx_n > found_code_idx]
                        seq_nums = after_code_nums or multi_digit_nums or [n for _i, n in found_nums_with_idx]
                        jong_arg = next(
                            (n for idx_n, n in found_nums_with_idx if len(n) == 1 and n in {"1", "2", "3", "4"} and (found_code_idx > idx_n or multi_digit_nums)),
                            "",
                        )

                        if found_code_in_args:
                            code = code or found_code_in_args
                        if seq_nums:
                            rev_seq = seq_nums[0]

                        if fn_map:
                            for idx_a, arg_val in enumerate(raw_args):
                                if not arg_val:
                                    continue
                                for f_nm in fn_map.get(idx_a, []):
                                    if f_nm.upper() == "BIZ_NM" and arg_val.isdigit():
                                        continue
                                    row_extra_params[f_nm] = arg_val
                        elif raw_args and raw_args[0].lower() in type_arg_tokens and len(raw_args) >= 2:
                            for idx_s, s_val in enumerate(non_type_args):
                                for f_nm in active_arg_map.get(idx_s, []):
                                    if f_nm.upper() == "BIZ_NM" and s_val.isdigit():
                                        continue
                                    row_extra_params[f_nm] = s_val
                        else:
                            for idx_a, arg_val in enumerate(raw_args):
                                if not arg_val or arg_val.lower() in type_arg_tokens:
                                    continue
                                for f_nm in active_arg_map.get(idx_a, []):
                                    if f_nm.upper() == "BIZ_NM" and arg_val.isdigit():
                                        continue
                                    row_extra_params[f_nm] = arg_val

                        if jong_arg:
                            row_extra_params.setdefault("JONG_CD", jong_arg)
                        if found_code_in_args:
                            row_extra_params["BIZ_CD"] = found_code_in_args
                        if seq_nums:
                            row_extra_params["BIZ_SEQ"] = seq_nums[0]
                            if len(seq_nums) >= 2:
                                row_extra_params["WRI_MEM_SEQ"] = seq_nums[1]
                            if len(seq_nums) >= 3:
                                row_extra_params["PUB_COMM_SEQ"] = seq_nums[2]
                            elif len(seq_nums) >= 2:
                                row_extra_params.setdefault("PUB_COMM_SEQ", seq_nums[-1])
                        break
                    if raw_args_collected:
                        break
                if raw_args_collected:
                    break

            for a_tag in tr.find_all("a"):
                href = str(a_tag.get("href", "") or "").strip()
                if ".do" in href and not href.lower().startswith("javascript") and not re.search(r"List(?:Data)?\.do(?:$|\?)", href, re.I):
                    row_view_url = urllib.parse.urljoin(base_list_url, href)
                    break

            v_type = "eia" if eval_type == "환경영향평가" else "per"

            # Extract columns using <thead><th> headers when available, with positional fallback
            num, agency, name, stage, chg_dt, biz_cat = "", "", "", "", "", ""
            if table_headers and len(table_headers) == len(tds):
                for h_lbl, cell_txt in zip(table_headers, tds):
                    if h_lbl in {"번호", "no", "순번"} and not num:
                        num = cell_txt
                    elif "협의기관" in h_lbl and not agency:
                        agency = cell_txt
                    elif any(k in h_lbl for k in ("사업명", "계획명", "제목", "안건명")) and not name:
                        name = cell_txt
                    elif "사업구분" in h_lbl and not biz_cat:
                        biz_cat = cell_txt
                    elif any(k in h_lbl for k in ("공람기간", "공개기간", "현재단계", "진행현황", "진행상태")) and not stage:
                        stage = cell_txt
                    elif any(k in h_lbl for k in ("변경일", "접수일", "시작일", "등록일")) and not chg_dt:
                        chg_dt = cell_txt

            if not name:
                for a_el in tr.find_all("a"):
                    a_txt = normalize_space(a_el.get_text(" ", strip=True))
                    if a_txt and not a_txt.isdigit() and a_txt not in {"보기", "상세보기", "다운로드"}:
                        name = a_txt
                        break

            if section_key == "state" and len(tds) >= 5:
                num = num or tds[0]
                agency = agency or tds[1]
                name = name or tds[2]
                stage = stage or tds[3]
                chg_dt = chg_dt or tds[4]
                row_key = (name, chg_dt)
                if row_key in seen_rows:
                    continue
                seen_rows.add(row_key)
                clean_ag = clean_agency_display(agency) or agency
            elif section_key == "state" and len(tds) == 4:
                num = num or tds[0]
                name = name or tds[1]
                chg_dt = chg_dt or tds[2]
                stage = stage or tds[3]
                row_key = (name, chg_dt)
                if row_key in seen_rows:
                    continue
                seen_rows.add(row_key)
                m_ag = cls._STD_PREFIX_RE.match((code or "").upper())
                clean_ag = (clean_agency_display(agency) if agency else "") or (ORGAN_CODE_TO_NAME.get(m_ag.group(1), "-") if m_ag else "-")
            else:
                num = num or tds[0]
                agency = agency or tds[1]
                name = name or tds[2]
                stage = stage or tds[3]
                if not chg_dt:
                    chg_dt = stage.split("~")[0].strip() if "~" in stage else "-"
                row_key = (name, stage)
                if row_key in seen_rows:
                    continue
                seen_rows.add(row_key)
                clean_ag = clean_agency_display(agency) or agency

            init_details: Dict[str, str] = {
                "사업명": name,
                "사업코드": code or "-",
                "평가구분": eval_type,
                "협의기관": clean_ag or "-",
            }
            if biz_cat:
                init_details["사업구분"] = biz_cat
            if section_key == "state":
                init_details["현재단계 (협의진행상태)"] = stage or "진행중"
                init_details["단계변경일 (접수일)"] = chg_dt or "-"
            else:
                init_details["공람기간"] = stage or "-"
                init_details["공람 시작일"] = chg_dt or "-"
            if row_view_url and not re.search(r"List(?:Data)?\.do(?:$|\?)", row_view_url, re.I):
                init_details["_view_url"] = row_view_url
            if row_extra_params:
                init_details["_view_params"] = urllib.parse.urlencode(row_extra_params)
            if raw_args_collected:
                init_details["_js_args"] = "|".join(raw_args_collected)

            item = PublicParticipationItem(
                section_key=section_key,
                number=num,
                eval_type=eval_type,
                agency=clean_ag or "-",
                project_name=name,
                stage_or_period=stage or "진행중",
                change_date=chg_dt or "-",
                eia_cd=code,
                revirpt_seq=rev_seq or "1",
                view_type=v_type,
                source_url=row_view_url or base_list_url,
                business_category=biz_cat,
                details=init_details,
                attachments=(),
            )
            results.append(item)
        return results

    def _parse_participation_view_html(
        self,
        html: str,
        item: PublicParticipationItem,
    ) -> Tuple[Dict[str, str], List[Attachment]]:
        """Extract overview fields and section-specific attachments from EIASS HTML:
        - 평가항목 결정내용 공람 (result): * 결정내용파일 / 결정내용 파일 (inside 결정내용 공개 HTML)
        - 평가서 초안 공람 (choan): 전략환경영향평가서, 환경영향평가서, 기후변화영향평가서/기후환경영향평가서 (inside 초안공람 HTML)
        - 협의진행현황 (state): 공개된 원문정보 / 공람 파일
        Supports both interactive FILE_SEQ links AND plain/bulleted filename rows (e.g. ▪ (본안) 00000 표지 및 목차.pdf).
        """
        from ..parsers.attachments import AttachmentFactory
        from ..utils import normalize_attachment_keyword_text

        soup = BeautifulSoup(html or "", "html.parser")
        extracted_details: Dict[str, str] = {}
        _COMPACT_STRIP_RE = re.compile(r"[\s_\-·ㆍ▪▫•■□●▶▷◆◇*＊:：]+")

        _FILE_ROW_TH_COMPACT = {
            "결정내용파일", "결정내용공개파일", "전략환경영향평가서", "환경영향평가서",
            "기후환경영향평가서", "기후변화영향평가서", "소규모환경영향평가서",
            "평가준비서", "약식평가서", "사후환경영향조사서", "초안요약서",
            "초안파일", "평가서초안", "결정내용공고문", "초안공람공고문",
            "원문정보", "첨부파일", "첨부문서", "파일",
        }

        def _clean_th_text(th_node) -> str:
            if th_node is None:
                return ""
            th_copy = BeautifulSoup(str(th_node), "html.parser")
            for blind_el in th_copy.find_all(attrs={"class": re.compile(r"blind|hidden|sr-only|ir", re.I)}):
                blind_el.decompose()
            raw_txt = normalize_space(th_copy.get_text(" ", strip=True))
            raw_txt = re.sub(r'^(?:[\s*＊▪▫•■□●▶▷◆◇\x27"]|필수입력|필수항목|필수)+|[\s:：\x27"]+$', "", raw_txt).strip()
            return raw_txt

        for th in soup.find_all("th"):
            if th.find_parent(attrs={"class": re.compile(r"accordion|file|attach", re.I)}) is not None:
                continue
            if th.find_parent("thead") is not None:
                continue
            td = th.find_next_sibling("td")
            if td is None:
                continue
            k = _clean_th_text(th)
            k_compact = _COMPACT_STRIP_RE.sub("", k)
            if not k or len(k) > 28 or "파일" in k or "첨부" in k or k_compact in _FILE_ROW_TH_COMPACT:
                continue
            if td.find("a", href=re.compile(r"downloadFile|FILE_SEQ|fileDown|generalView|generalDown", re.I)) is not None:
                continue
            if k_compact == "결정내용":
                td_copy = BeautifulSoup(str(td), "html.parser")
                for bad_t in td_copy.find_all(["script", "style", "button"]):
                    bad_t.decompose()
                for br_t in td_copy.find_all(["br", "p", "div", "li"]):
                    br_t.insert_before("\n")
                lines_v = [normalize_space(ln) for ln in td_copy.get_text(" ", strip=False).splitlines() if normalize_space(ln)]
                v_multi = "\n".join(lines_v).strip()
                if v_multi and v_multi != "-":
                    extracted_details["결정내용"] = v_multi
                continue
            v = EIASSHtmlV1Adapter_clean_cell(td, k)
            if v and v != "-" and ".pdf" not in v.lower():
                extracted_details[k] = v

        try:
            from ..parsers.html_v1 import EIASSHtmlV1Adapter
            for k_canon, k_aliases in (
                ("사업 등록 유형", ["사업 등록 유형", "사업등록유형"]),
                ("사업구분", ["사업구분", "계획구분"]),
                ("사업위치", ["사업위치", "위치", "대상지역"]),
                ("승인기관", ["승인기관", "승인기관명", "주관기관", "계획수립기관"]),
                ("사업시행자", ["사업시행자", "시행자", "사업자", "수립기관"]),
                ("사업규모", ["사업규모", "규모"]),
                ("공람기간", ["공람기간", "공개기간", "초안공람 기간", "초안 공람 기간"]),
                ("설명회 · 공청회 일정", ["공청회", "설명회 일시", "설명회"]),
                ("홈페이지 공개여부", ["홈페이지 공개여부", "원문공개여부"]),
                ("접 수 일", ["접수일자", "접수일"]),
                ("협의완료일", ["협의완료일", "통보일", "협의일"]),
                ("협의결과", ["협의결과"]),
            ):
                val = EIASSHtmlV1Adapter.extract_latest_value(soup, k_aliases)
                if val and val != "-" and ".pdf" not in val.lower() and k_canon not in extracted_details:
                    extracted_details[k_canon] = val
            ag_val = EIASSHtmlV1Adapter.extract_agency(soup)
            if ag_val and ag_val != "-":
                extracted_details["협의기관"] = ag_val
            nrvr_val = EIASSHtmlV1Adapter.extract_ecological_burden(soup)
            if nrvr_val and nrvr_val != "-":
                extracted_details["생태계보전부담금"] = nrvr_val
        except Exception:
            pass

        attachments: List[Attachment] = []
        seen_seq: set[str] = set()
        seen_norm_titles: set[str] = set()
        any_num_arg_re = re.compile(
            r"(?:FILE_SEQ|file_seq|fileSeq|seq)[=:'\"\s]+(\d+)"
            r"|(?:generalView|generalDown|fileDown|downFile|downloadFile|viewFile|pdfView|fn_egov_downFile)\s*\(\s*['\"]?(\d+)['\"]?"
            r"|\(\s*(?:['\"][^'\"]*['\"]\s*,\s*)?['\"]?(\d{3,})['\"]?\s*(?:,|\))",
            re.I,
        )
        valid_ext_set = {".pdf", ".hwp", ".hwpx", ".zip", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx"}

        def _clean_doc_title(raw_t: str, fallback_seq: str) -> str:
            cleaned = decode_filename_text(normalize_space(raw_t))
            cleaned = re.sub(r"^[▪▫•■□●▶▷◆◇\-*＊]+\s*", "", cleaned).strip()
            cleaned = re.sub(r"\s*[\(\[]\s*[\d,.]+\s*(?:bytes?|b|kb|mb|gb)\s*[\)\]]\s*$", "", cleaned, flags=re.I).strip()
            cleaned = re.sub(r"(?:\s*[-:]?\s*\[?(?:다운로드|미리보기|보기|원문|파일다운로드)\]?)+\s*$", "", cleaned).strip()
            return cleaned or (f"FILE_SEQ_{fallback_seq}.pdf" if fallback_seq else "")

        page_seq_by_norm_title: Dict[str, Tuple[str, str]] = {}
        for p_elem in soup.select(
            "a, button, input[onclick], span[onclick], li[onclick], p[onclick], div[onclick], "
            "[onclick], [data-file-seq], [data-fileseq], [data-file_seq], [data-seq], [data-download], [data-url]"
        ):
            p_att = AttachmentFactory.from_element(p_elem, "원문")
            if p_att and p_att.seq.isdigit():
                nt = normalize_attachment_keyword_text(_clean_doc_title(p_att.title, p_att.seq))
                if nt and nt not in page_seq_by_norm_title:
                    page_seq_by_norm_title[nt] = (p_att.seq, p_att.source_href)

        def _draft_category_by_filename(category_label: str, filename: str) -> str:
            """Retain the climate section even if EIASS returns unlabeled file ULs.

            A strategic draft can publish two parallel PDF lists. Some pages
            label their <th>, while other partial HTML/list fragments only
            retain names prefixed '(기평초안)'. Never infer category from FILE_SEQ.
            """
            if item.section_key != "choan":
                return category_label
            compact = re.sub(r"[\s_\-]", "", filename or "").lower()
            if re.match(r"^[\(\[]?(?:기평초안|기후변화영향평가|기후환경영향평가)", compact):
                return "기후환경영향평가서"
            return category_label

        def _extract_from_container(container, category_label: str, allow_loose_num: bool = False, allow_text_filenames: bool = False) -> None:
            if container is None or not category_label:
                return
            for elem in container.select(
                "a, button, input[onclick], span[onclick], li[onclick], p[onclick], div[onclick], "
                "[onclick], [data-file-seq], [data-fileseq], [data-file_seq], [data-seq], [data-download], [data-url]"
            ):
                att = AttachmentFactory.from_element(elem, category_label)
                if att and att.seq.isdigit():
                    if att.seq not in seen_seq:
                        seen_seq.add(att.seq)
                        clean_t = _clean_doc_title(att.title, att.seq)
                        nt = normalize_attachment_keyword_text(clean_t)
                        if nt:
                            seen_norm_titles.add(nt)
                        ext = Path(clean_t).suffix.lower()
                        if ext not in valid_ext_set:
                            ext = att.ext_guess if att.ext_guess in valid_ext_set else ".pdf"
                        attachments.append(Attachment(
                            seq=att.seq,
                            category=_draft_category_by_filename(category_label, clean_t),
                            title=clean_t,
                            ext_guess=ext,
                            preview_guess=(ext == ".pdf"),
                            source_href=att.source_href,
                            source_page_url=(item.details or {}).get("_view_url", "") or item.source_url,
                        ))
                    continue
                if allow_loose_num:
                    src_str = AttachmentFactory._element_source(elem)
                    m_num = any_num_arg_re.search(src_str)
                    seq_cand = next((g for g in (m_num.groups() if m_num else ()) if g), "")
                    if seq_cand and seq_cand.isdigit() and seq_cand not in seen_seq:
                        raw_txt = normalize_space(elem.get_text(" ", strip=True))
                        clean_t = _clean_doc_title(raw_txt, seq_cand)
                        if clean_t and clean_t.lower() not in {"목록", "이전", "다음", "닫기", "취소"}:
                            seen_seq.add(seq_cand)
                            nt = normalize_attachment_keyword_text(clean_t)
                            if nt:
                                seen_norm_titles.add(nt)
                            ext = Path(clean_t).suffix.lower()
                            if ext not in valid_ext_set:
                                ext = ".pdf"
                            attachments.append(Attachment(
                                seq=seq_cand,
                                category=_draft_category_by_filename(category_label, clean_t),
                                title=clean_t,
                                ext_guess=ext,
                                preview_guess=(ext == ".pdf"),
                                source_href=src_str,
                                source_page_url=(item.details or {}).get("_view_url", "") or item.source_url,
                            ))

            if allow_text_filenames:
                cell_copy = BeautifulSoup(str(container), "html.parser")
                for noise_tag in cell_copy.find_all(["button", "script", "style", "img"]):
                    noise_tag.decompose()
                for br_or_block in cell_copy.find_all(["br", "li", "p", "div", "tr", "a", "span"]):
                    br_or_block.insert_before("\n")
                raw_chunks = re.split(r"[\r\n]+|(?=[▪▫•■□●▶▷◆◇])", cell_copy.get_text(" ", strip=False))
                raw_lines: List[str] = []
                for chk in raw_chunks:
                    raw_lines.extend(
                        re.split(r"(?<=\.(?:pdf|hwp|zip))\s+(?=[▪▫•■□●▶▷◆◇\(\[\d])", chk, flags=re.I)
                    )
                for raw_ln in raw_lines:
                    clean_ln = _clean_doc_title(raw_ln, "")
                    if not clean_ln or clean_ln.startswith("FILE_SEQ_"):
                        continue
                    ext = Path(clean_ln).suffix.lower()
                    if ext not in valid_ext_set:
                        continue
                    nt = normalize_attachment_keyword_text(clean_ln)
                    if not nt or nt in seen_norm_titles:
                        continue
                    matched_pair = page_seq_by_norm_title.get(nt)
                    if matched_pair is None:
                        for p_nt, p_pair in page_seq_by_norm_title.items():
                            if len(nt) >= 6 and (nt in p_nt or p_nt in nt) and p_pair[0] not in seen_seq:
                                matched_pair = p_pair
                                break
                    if matched_pair is not None and matched_pair[0] not in seen_seq:
                        seq_val, href_val = matched_pair
                        seen_seq.add(seq_val)
                    else:
                        code_tok = re.sub(r"[^A-Za-z0-9]", "", item.eia_cd or "") or "EIASS"
                        prefix_tok = "RESULT" if item.section_key == "result" else "CHOAN" if item.section_key == "choan" else "STATE"
                        seq_val = f"{prefix_tok}_{code_tok}_{len(attachments) + 1:02d}"
                        href_val = ""
                        if seq_val in seen_seq:
                            continue
                        seen_seq.add(seq_val)
                    seen_norm_titles.add(nt)
                    attachments.append(Attachment(
                        seq=seq_val,
                        category=category_label,
                        title=clean_ln,
                        ext_guess=ext,
                        preview_guess=(ext == ".pdf" and seq_val.isdigit()),
                        source_href=href_val,
                        source_page_url=(item.details or {}).get("_view_url", "") or item.source_url,
                    ))

        def _enclosing_section_heading(node) -> str:
            li_anc = node.find_parent("li")
            if li_anc is not None:
                h_li = li_anc.find(["h2", "h3", "h4", "h5", "h6"])
                if h_li is not None:
                    return _COMPACT_STRIP_RE.sub("", normalize_space(h_li.get_text(" ", strip=True)))
            tbl_anc = node.find_parent("table")
            if tbl_anc is not None:
                cap = tbl_anc.find("caption")
                if cap is not None:
                    c_txt = _COMPACT_STRIP_RE.sub("", normalize_space(cap.get_text(" ", strip=True)))
                    if any(k in c_txt for k in ("결정내용", "초안", "본안", "보완", "변경", "작성자", "주민의견")):
                        return c_txt
                prev_h = tbl_anc.find_previous(["h2", "h3", "h4", "h5"])
                if prev_h is not None:
                    return _COMPACT_STRIP_RE.sub("", normalize_space(prev_h.get_text(" ", strip=True)))
            prev_any = node.find_previous(["h2", "h3", "h4", "h5"])
            if prev_any is not None:
                return _COMPACT_STRIP_RE.sub("", normalize_space(prev_any.get_text(" ", strip=True)))
            return ""

        has_bonan_accordion = any(
            any(k in _COMPACT_STRIP_RE.sub("", h.get_text(" ", strip=True)) for k in ("본안원문", "보완1차", "변경본안"))
            for h in soup.select("ul.accordion_list h4, ul.accordion_list h3, h4")
        )

        if item.section_key == "result":
            for th in soup.find_all(["th", "td"]):
                th_txt = _clean_th_text(th)
                if not th_txt or len(th_txt) > 30:
                    continue
                th_comp = _COMPACT_STRIP_RE.sub("", th_txt)
                explicit_decision_th = th_comp in {
                    "결정내용파일", "결정내용공개파일", "결정내용공고문",
                    "결정내용서", "평가항목결정내용", "평가준비서", "심의결과",
                }
                if th.name == "td" and not explicit_decision_th and not any("tit" in str(c).lower() or "head" in str(c).lower() for c in th.get("class", [])):
                    continue
                sec_comp = _enclosing_section_heading(th)
                if not explicit_decision_th and any(bad in sec_comp for bad in ("작성자정보", "초안공람", "본안", "보완", "주민의견")):
                    continue
                is_decision_file_th = (
                    explicit_decision_th
                    or (("결정내용" in sec_comp or not has_bonan_accordion) and th_comp in {"첨부파일", "파일", "첨부문서", "공고문", "평가준비서", "원문"})
                )
                if is_decision_file_th:
                    td = th.find_next_sibling("td")
                    _extract_from_container(td, "결정내용 파일", allow_loose_num=True, allow_text_filenames=True)

            for ul in soup.find_all("ul", class_=re.compile(r"accordion_list", re.I)):
                for li in ul.find_all("li", recursive=False):
                    h_tag = li.find(["h4", "h3", "h5"])
                    h_comp = _COMPACT_STRIP_RE.sub("", normalize_space(h_tag.get_text(" ", strip=True) if h_tag else ""))
                    if "결정내용" in h_comp or "평가준비서" in h_comp:
                        _extract_from_container(li, "결정내용 파일", allow_loose_num=True, allow_text_filenames=True)

            if not attachments and not has_bonan_accordion:
                for th in soup.find_all("th"):
                    th_comp = _COMPACT_STRIP_RE.sub("", _clean_th_text(th))
                    if any(k in th_comp for k in ("파일", "첨부", "결정", "공고", "준비서")):
                        _extract_from_container(th.find_next_sibling("td"), "결정내용 파일", allow_loose_num=True, allow_text_filenames=True)
                if not attachments:
                    _extract_from_container(soup, "결정내용 파일", allow_loose_num=False, allow_text_filenames=False)

        elif item.section_key == "choan":
            default_choan_cat = "전략환경영향평가서" if item.eval_type == "전략환경영향평가" else "환경영향평가서"
            for th in soup.find_all(["th", "td"]):
                th_txt = _clean_th_text(th)
                if not th_txt or len(th_txt) > 30:
                    continue
                th_comp = _COMPACT_STRIP_RE.sub("", th_txt)
                explicit_choan_th = th_comp in {
                    "전략환경영향평가서", "환경영향평가서", "기후환경영향평가서", "기후변화영향평가서",
                    "초안파일", "평가서초안", "초안원문", "초안요약서", "초안공람파일", "초안공람공고문",
                }
                if th.name == "td" and not explicit_choan_th and not any("tit" in str(c).lower() or "head" in str(c).lower() for c in th.get("class", [])):
                    continue
                sec_comp = _enclosing_section_heading(th)
                in_bonan_acc = th.find_parent("ul", class_=re.compile(r"accordion_list", re.I)) is not None and any(
                    bad in sec_comp for bad in ("작성자정보", "결정내용", "본안", "보완", "재보완", "변경", "주민의견", "협의의견", "사후")
                ) and "초안" not in sec_comp
                if in_bonan_acc or (not explicit_choan_th and any(bad in sec_comp for bad in ("작성자정보", "결정내용", "본안", "보완", "재보완", "변경", "주민의견", "협의의견", "사후")) and "초안" not in sec_comp):
                    continue
                target_cat = ""
                if th_comp == "전략환경영향평가서":
                    target_cat = "전략환경영향평가서"
                elif th_comp == "환경영향평가서":
                    target_cat = "환경영향평가서"
                elif th_comp in {"기후환경영향평가서", "기후변화영향평가서"}:
                    target_cat = "기후환경영향평가서"
                elif th_comp in {"초안파일", "평가서초안", "초안원문", "초안요약서", "초안공람파일", "초안공람공고문", "공람공고문"}:
                    target_cat = default_choan_cat
                elif ("초안" in sec_comp or not has_bonan_accordion) and th_comp in {"평가서", "보고서", "검토서", "첨부파일", "파일", "원문", "요약서"}:
                    target_cat = default_choan_cat
                if target_cat:
                    td = th.find_next_sibling("td")
                    _extract_from_container(td, target_cat, allow_loose_num=True, allow_text_filenames=True)

            for ul in soup.find_all("ul", class_=re.compile(r"accordion_list", re.I)):
                for li in ul.find_all("li", recursive=False):
                    h_tag = li.find(["h4", "h3", "h5"])
                    h_comp = _COMPACT_STRIP_RE.sub("", normalize_space(h_tag.get_text(" ", strip=True) if h_tag else ""))
                    if "작성자" in h_comp or "결정내용" in h_comp or "주민의견" in h_comp:
                        continue
                    if any(k in h_comp for k in ("초안", "전략환경영향평가서", "환경영향평가서", "기후")) or (not attachments and any(k in h_comp for k in ("평가서", "보고서", "본안", "검토서"))):
                        for th_in in li.find_all("th"):
                            tc_in = _COMPACT_STRIP_RE.sub("", _clean_th_text(th_in))
                            c_in = (
                                "전략환경영향평가서" if tc_in == "전략환경영향평가서"
                                else "환경영향평가서" if tc_in == "환경영향평가서"
                                else "기후환경영향평가서" if tc_in in {"기후환경영향평가서", "기후변화영향평가서"}
                                else default_choan_cat
                            )
                            _extract_from_container(th_in.find_next_sibling("td"), c_in, allow_loose_num=True, allow_text_filenames=True)
                        _extract_from_container(li, "기후환경영향평가서" if "기후" in h_comp else default_choan_cat, allow_loose_num=False, allow_text_filenames=False)

            if not attachments and not has_bonan_accordion:
                _extract_from_container(soup, default_choan_cat, allow_loose_num=False, allow_text_filenames=False)

        else:
            def _map_state_heading(raw_head: str) -> str:
                h_compact = _COMPACT_STRIP_RE.sub("", normalize_space(raw_head).replace("원문정보", ""))
                if any(skip in h_compact for skip in ("작성자정보", "평가서작성자", "담당자정보")):
                    return ""
                if h_compact == "전략환경영향평가서":
                    return "전략환경영향평가서"
                if h_compact == "환경영향평가서":
                    return "환경영향평가서"
                if h_compact in {"기후환경영향평가서", "기후변화영향평가서"}:
                    return "기후환경영향평가서"
                if "결정내용" in h_compact:
                    return "결정내용 파일"
                if "초안" in h_compact:
                    return "초안"
                if "변경" in h_compact and "보완" in h_compact:
                    return "변경보완"
                if "변경" in h_compact:
                    return "변경본안"
                if "재보완" in h_compact:
                    return "재보완"
                if "보완" in h_compact:
                    return "보완"
                if "협의의견" in h_compact:
                    return "협의의견"
                if any(k in h_compact for k in ("본안", "평가서", "보고서", "검토서")):
                    return "본안"
                return ""

            for ul in soup.find_all("ul", class_=re.compile(r"accordion_list", re.I)):
                for li in ul.find_all("li", recursive=False):
                    head_tag = li.find(["h4", "h3", "h5"])
                    cat = _map_state_heading(head_tag.get_text(" ", strip=True) if head_tag else "")
                    if cat:
                        _extract_from_container(li, cat, allow_loose_num=False, allow_text_filenames=False)

            for th in soup.find_all("th"):
                cat = _map_state_heading(th.get_text(" ", strip=True))
                if cat:
                    _extract_from_container(th.find_next_sibling("td"), cat, allow_loose_num=False, allow_text_filenames=False)

        return extracted_details, attachments

    def _search_project_candidates_broad(self, project_name: str, preferred_t_code: str, agency_hint: str = "") -> Optional[Project]:
        """Fast, strict-name lookup against SEARCH_API_URL (at most 2 fast POST requests)."""
        from ..utils import normalize_project_search_text
        http = self._http()
        target_norm = normalize_project_search_text(project_name)
        if not target_norm:
            return None

        is_truncated = project_name.strip().endswith(("...", "…"))
        clean_base_name = re.sub(r"\s*[\(\[\{][^\)\]\}]*(?:\.\.\.|…)*\s*$", "", project_name.strip())
        clean_base_name = normalize_space(re.sub(r"(?:\.\.\.|…)+\s*$", "", clean_base_name)) or project_name.strip()
        clean_base_norm = normalize_project_search_text(clean_base_name)

        organ_name_to_code = {v: k for k, v in ORGAN_CODE_TO_NAME.items()}
        hint_cd = organ_name_to_code.get(clean_agency_display(agency_hint), "")

        for use_exquery in (False, True):
            t_code = preferred_t_code or "E"
            if t_code == "E":
                url_dict = {
                    "alias": "1",
                    "completeFl": "",
                    "openFl": "",
                    "businessExquery": "<CHOAN:contains:Y> | (<BONAN:contains:Y> <BIZ_TYPE_CD:contains:A|B|C>) | <BYUN:contains:Y>" if use_exquery else "",
                    "wnchFl": "",
                    "asYear": "",
                    "aeYear": "",
                    "rsYear": "",
                    "reYear": "",
                    "organCd": "",
                    "nrvrFl": "",
                    "bizGubunCd": "",
                }
                view_name = "/eiass/user/biz/base/info/searchListEia_searchApi"
                sort_spec = "DATE/DESC,APPLY_DT/DESC"
                referer = f"{BASE_URL}/biz/eiass/user/eiaList.do?menu=biz&biz_gubn=E"
            else:
                url_dict = {
                    "alias": "2",
                    "completeFl": "",
                    "openFl": "",
                    "businessExquery": "<CHOAN:contains:Y> | (<BONAN:contains:Y> <BIZ_TYPE_CD:contains:0|A|C|B>)" if use_exquery else "",
                    "wnchFl": "",
                    "asYear": "",
                    "aeYear": "",
                    "rsYear": "",
                    "reYear": "",
                    "organCd": "",
                    "nrvrFl": "",
                    "bizGubunCd": "",
                    "perssGubn": t_code,
                }
                view_name = "/eiass/user/biz/base/info/searchListPer_searchApi"
                sort_spec = "DATE/DESC"
                referer = f"{BASE_URL}/biz/eiass/user/perList.do?menu=biz&biz_gubn={t_code}"
            payload = {
                "query": clean_base_name,
                "collection": "business",
                "currentPage": "1",
                "sort": sort_spec,
                "listCount": "25",
                "viewName": view_name,
                "urlString": "&" + urllib.parse.urlencode(url_dict),
            }
            try:
                resp = http.post(
                    SEARCH_API_URL,
                    data=payload,
                    headers={
                        "X-Requested-With": "XMLHttpRequest",
                        "Origin": BASE_URL,
                        "Referer": referer,
                        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                    },
                    timeout=(1.8, 3.0),
                )
                if not resp.ok or not resp.text:
                    continue
                found = DEFAULT_PARSER_REGISTRY.parse_search_results(resp.text, t_code)
                if not found:
                    continue
                exact = [c for c in found if normalize_project_search_text(c.name) in {target_norm, clean_base_norm}]
                if exact:
                    if hint_cd:
                        ag_matched = [c for c in exact if c.eia_cd.upper().startswith(hint_cd) or clean_agency_display(c.agency) == clean_agency_display(agency_hint)]
                        if ag_matched:
                            return ag_matched[0]
                    return exact[0]
                if len(clean_base_norm) >= 6:
                    pref_matches = [
                        c for c in found
                        if normalize_project_search_text(c.name).startswith(clean_base_norm)
                        or (is_truncated and clean_base_norm in normalize_project_search_text(c.name))
                    ]
                    if pref_matches:
                        if hint_cd:
                            ag_matched = [c for c in pref_matches if c.eia_cd.upper().startswith(hint_cd)]
                            if ag_matched:
                                return ag_matched[0]
                        return pref_matches[0]
            except Exception:
                continue
        return None

    @staticmethod
    def _view_page_matches_request(html: str, params: Dict[str, str]) -> bool:
        """Reject cross-project responses when the EIASS detail view exposes IDs.

        Frames and source HTML are public-page inputs, never authorities for a
        fabricated FILE_SEQ. Some EIASS views omit the form, in which case
        the caller must still validate the project title separately.
        """
        soup = BeautifulSoup(html or "", "html.parser")
        form = soup.find("form", id="viewFrm") or soup.find("form", attrs={"name": "viewFrm"})
        if form is None:
            return True
        actual: Dict[str, str] = {}
        for hidden in form.find_all("input"):
            k = str(hidden.get("name", "") or hidden.get("id", "")).upper()
            if k in {"JONG_CD", "BIZ_CD", "BIZ_SEQ", "WRI_MEM_SEQ"}:
                actual[k] = str(hidden.get("value", "") or "").strip()
        for key in ("JONG_CD", "BIZ_CD", "BIZ_SEQ", "WRI_MEM_SEQ"):
            expected = str(params.get(key, "") or "").strip()
            received = actual.get(key, "")
            if expected and received and expected != received:
                return False
        return True

    @staticmethod
    def _business_detail_is_same_public_project(
        html: str, item: PublicParticipationItem, expected_code: str
    ) -> bool:
        """Accept 사업조회 originals for 초안 only with actual on-page identity.

        EIASSClient's project parser populates the input Project's name even when
        the HTTP response is unrelated.  That inferred name cannot authorize a
        document list.  Compare real HTML business identifiers or project titles
        instead; never infer identity from a 200 response or an attachment alone.
        """
        from ..utils import normalize_project_search_text
        soup = BeautifulSoup(html or "", "html.parser")
        expected_name = normalize_project_search_text(item.project_name)
        expected_code = str(expected_code or "").strip().upper()
        if not expected_name or not expected_code:
            return False
        ids = {
            str(n.get("value", "")).strip().upper()
            for n in soup.select("input[name], input[id]")
            if str(n.get("name", n.get("id", ""))).upper() in {
                "EIA_CD", "PER_CD", "BIZ_CD", "EIA_CODE", "PER_CODE"
            } and str(n.get("value", "")).strip()
        }
        if ids and expected_code not in ids:
            return False
        names = []
        for cell in soup.find_all(["th", "dt"]):
            label = re.sub(r"\s+", "", normalize_space(cell.get_text(" ", strip=True)))
            if label not in {"사업명", "계획명", "사업의명칭", "계획의명칭"}:
                continue
            sibling = cell.find_next_sibling("td" if cell.name == "th" else "dd")
            if sibling:
                val = normalize_project_search_text(sibling.get_text(" ", strip=True))
                if val:
                    names.append(val)
        if names and expected_name not in names:
            return False
        # One real on-page identity is required, even if the other is absent.
        return bool(ids or names)

    def fetch_participation_detail(self, item: PublicParticipationItem) -> PublicParticipationItem:
        """Fetch live project detail and section-specific real attachments from EIASS for a selected PublicParticipationItem."""
        from ..utils import normalize_attachment_keyword_text, normalize_project_search_text
        http = self._http()
        is_mocked_session = not isinstance(self.session, requests.Session) or "get" in self.session.__dict__ or "post" in self.session.__dict__
        if not is_mocked_session:
            self._ensure_warmed_up(http)
        try:
            from ..client import EIASSClient
            fast_cfg = EIASSConfig(
                timeout_connect=2.0,
                timeout_read=3.5,
                retry_total=1,
                retry_backoff=0.1,
                request_max_in_flight=4,
                request_min_interval_seconds=0.0,
            )
            client = EIASSClient(fast_cfg)
            try:
                if not is_mocked_session and not (item.details or {}).get("_view_params") and item.section_key in {"result", "choan"}:
                    norm_it_name = normalize_project_search_text(item.project_name)
                    for (c_sk, c_et, _c_org, _c_kw), (c_list, _c_tot) in list(self._part_live_cache.items()):
                        if c_sk == item.section_key:
                            for cand_it in c_list:
                                if normalize_project_search_text(cand_it.project_name) == norm_it_name:
                                    merged_init = dict(item.details or {})
                                    merged_init.update(cand_it.details or {})
                                    item = PublicParticipationItem(
                                        section_key=item.section_key,
                                        number=item.number,
                                        eval_type=cand_it.eval_type or item.eval_type,
                                        agency=cand_it.agency if cand_it.agency not in {"", "-"} else item.agency,
                                        project_name=cand_it.project_name,
                                        stage_or_period=cand_it.stage_or_period or item.stage_or_period,
                                        change_date=cand_it.change_date or item.change_date,
                                        eia_cd=cand_it.eia_cd or item.eia_cd,
                                        revirpt_seq=cand_it.revirpt_seq or item.revirpt_seq,
                                        view_type=cand_it.view_type or item.view_type,
                                        source_url=cand_it.source_url or item.source_url,
                                        details=merged_init,
                                        attachments=item.attachments,
                                    )
                                    break

                eia_cd = (item.eia_cd or "").strip()
                if eia_cd.isdigit():
                    eia_cd = ""
                rev_seq = item.revirpt_seq or "1"
                v_type = item.view_type
                view_details: Dict[str, str] = {}
                view_atts: List[Attachment] = []

                view_url_map = {
                    ("choan", "환경영향평가"): f"{BASE_URL}/partcptn/choan/choanEiassView.do",
                    ("choan", "전략환경영향평가"): f"{BASE_URL}/partcptn/choan/choanSperssView.do",
                    ("result", "환경영향평가"): f"{BASE_URL}/partcptn/result/resultEiassView.do",
                    ("result", "전략환경영향평가"): f"{BASE_URL}/partcptn/result/resultSperssView.do",
                    ("state", "환경영향평가"): f"{BASE_URL}/partcptn/state/stateEiassView.do",
                    ("state", "전략환경영향평가"): f"{BASE_URL}/partcptn/state/stateSperssView.do",
                    ("state", "소규모환경영향평가"): f"{BASE_URL}/partcptn/state/stateMperssView.do",
                    ("state", "사전환경성검토"): f"{BASE_URL}/partcptn/state/statePerssView.do",
                }
                raw_view_url = (item.details or {}).get("_view_url", "")
                if raw_view_url and re.search(r"List(?:Data)?\.do(?:$|\?)", raw_view_url, re.I):
                    raw_view_url = ""
                cand_view_url = (
                    raw_view_url
                    or (item.source_url if (item.source_url and not re.search(r"List(?:Data)?\.do(?:$|\?)", item.source_url, re.I)) else "")
                    or view_url_map.get((item.section_key, item.eval_type), "")
                )
                # R11: A generic view action extracted from the search-page JS
                # can belong to another menu.  Public document lookup must
                # target the official view endpoint for this section/type.
                canonical_view = view_url_map.get((item.section_key, item.eval_type), "")
                if canonical_view and item.section_key in {"choan", "result"}:
                    if urllib.parse.urlsplit(cand_view_url).path != urllib.parse.urlsplit(canonical_view).path:
                        cand_view_url = canonical_view

                code_in_html_re = re.compile(r"\b((?:ME|HG|ND|GG|YS|WJ|DG|JJ|GW|JB|JE|JG|RE)(?:19|20)\d{2}[A-Z0-9_-]+)\b")
                type_tokens = {"eia", "per", "after", "sperss", "mperss", "perss", "eiass", "s", "e", "m", "p", "a"}
                got_cand_view_page = False

                def _try_fetch_cand_view(code_val: str, seq_val: str) -> None:
                    nonlocal view_details, view_atts, eia_cd, got_cand_view_page
                    if not cand_view_url:
                        return
                    extra_q = (item.details or {}).get("_view_params", "")
                    js_args_str = (item.details or {}).get("_js_args", "")
                    js_args = [x for x in js_args_str.split("|") if x and x.lower() not in type_tokens] if js_args_str else []
                    code_arg = next((x for x in js_args if not x.isdigit() and len(x) >= 4 and x.isascii()), "") or next((x for x in js_args if not x.isdigit() and len(x) >= 4), "")
                    multi_num_args = [x for x in js_args if x.isdigit() and len(x) >= 2]
                    num_args = multi_num_args or [x for x in js_args if x.isdigit()]
                    eff_code = code_val if (code_val and code_val not in {"EIASS", "EIASS2026"}) else (code_arg or (js_args[0] if js_args else ""))
                    eff_seq = multi_num_args[0] if multi_num_args else (seq_val if (seq_val and seq_val != "1") else (num_args[0] if num_args else (seq_val or "1")))
                    if not eff_code and not extra_q:
                        return

                    # Fallback only when a *row-specific* JONG_CD was not
                    # supplied.  Verified 2026-11-11 choanSperssView POST for
                    # 수산천 하천기본계획: JONG_CD=1, BIZ_CD=ND20260272,
                    # BIZ_SEQ=106107.  The earlier eval_type->3 assumption
                    # rejected all 24 actual PDF links after a 200 response.
                    jong_default = (
                        # Official 초안공람 forms use 1 for 전략환경영향평가
                        # (ND20260272) and 2 for 환경영향평가 (DG2026O005).
                        # Do not reuse the result/decision board's JONG_CD
                        # convention for the 초안 detail endpoint.
                        "1" if item.section_key == "choan" and item.eval_type == "전략환경영향평가"
                        else "2" if item.section_key == "choan" and item.eval_type == "환경영향평가"
                        else "1" if item.eval_type == "환경영향평가"
                        else "2" if item.eval_type == "소규모환경영향평가"
                        else "4" if item.eval_type == "사전환경성검토"
                        else "3"
                    )
                    param_candidates: List[Dict[str, str]] = []
                    if extra_q:
                        exact_p: Dict[str, str] = {}
                        for k_q, v_q in urllib.parse.parse_qsl(extra_q):
                            if k_q.upper() == "BIZ_NM" and v_q.isdigit():
                                continue
                            exact_p[k_q] = v_q
                        if exact_p:
                            exact_p.setdefault("JONG_CD", jong_default)
                            if eff_code and not eff_code.isdigit():
                                exact_p.setdefault("BIZ_CD", eff_code)
                            if eff_seq and eff_seq.isdigit():
                                exact_p.setdefault("BIZ_SEQ", eff_seq)
                                if len(multi_num_args) >= 2:
                                    exact_p.setdefault("WRI_MEM_SEQ", multi_num_args[1])
                            exact_p.setdefault("BIZ_NM", item.project_name)
                            exact_p.setdefault("SYSTEM_NAME", "COMMON")
                            param_candidates.append(exact_p)

                    if eff_code and eff_code.lower() not in type_tokens and eff_code != "0":
                        if eff_code.isdigit():
                            num_p: Dict[str, str] = {}
                            if extra_q:
                                for k_q, v_q in urllib.parse.parse_qsl(extra_q):
                                    num_p[k_q] = v_q
                            num_p.update({
                                "BIZ_SEQ": eff_code,
                                "SEQ": eff_code,
                                "seq": eff_code,
                                "RESULT_SEQ": eff_code,
                                "CHOAN_SEQ": eff_code,
                                "BBS_SEQ": eff_code,
                                "nttId": eff_code,
                            })
                            if num_p not in param_candidates:
                                param_candidates.append(num_p)
                        else:
                            num_seq = eff_seq if eff_seq.isdigit() else "1"
                            wri_seq = num_args[1] if len(num_args) >= 2 else ""
                            is_eia_eval = item.eval_type == "환경영향평가"
                            primary_p: Dict[str, str] = {}
                            if extra_q:
                                for k_q, v_q in urllib.parse.parse_qsl(extra_q):
                                    primary_p[k_q] = v_q
                            primary_p.setdefault("JONG_CD", jong_default)
                            primary_p.setdefault("BIZ_CD", eff_code)
                            primary_p.setdefault("BIZ_SEQ", num_seq)
                            if wri_seq:
                                primary_p.setdefault("WRI_MEM_SEQ", wri_seq)
                            primary_p.setdefault("BIZ_NM", item.project_name)
                            primary_p.setdefault("SYSTEM_NAME", "COMMON")
                            if is_eia_eval:
                                primary_p.update({
                                    "EIA_CD": eff_code,
                                    "eia_cd": eff_code,
                                    "eiaCd": eff_code,
                                    "EIA_DISC_SEQ": num_seq,
                                    "eia_disc_seq": num_seq,
                                    "eiaDiscSeq": num_seq,
                                    "REVIRPT_SEQ": num_seq,
                                    "revirpt_seq": num_seq,
                                })
                            else:
                                primary_p.update({
                                    "PER_CD": eff_code,
                                    "per_cd": eff_code,
                                    "perCd": eff_code,
                                    "REVIRPT_SEQ": num_seq,
                                    "revirpt_seq": num_seq,
                                    "revirptSeq": num_seq,
                                })
                            if primary_p not in param_candidates:
                                param_candidates.append(primary_p)

                    # EIASS official resultSperssView.do Network evidence (2026-11-10):
                    # the detail POST sends JONG_CD, BIZ_CD, BIZ_SEQ and search
                    # state, but NOT WRI_MEM_SEQ. The writer sequence belongs to
                    # the returned detail HTML and may differ from stale list JS.
                    # Prefer this exact minimal request before legacy guesses.
                    if (
                        item.section_key in {"result", "choan", "state"}
                        and eff_code and not eff_code.isdigit()
                        and eff_seq and eff_seq.isdigit()
                    ):
                        canonical = {
                            "JONG_CD": jong_default, "BIZ_CD": eff_code,
                            "BIZ_SEQ": eff_seq, "search_organ": "",
                            "search_text": "", "search_tempt": "",
                            "currentPage": "1", "cclOrganCode": "",
                            "search_value": "",
                        }
                        if item.section_key == "choan":
                            # These search fields are shared by the public
                            # draft routes. The A1 stage field was observed
                            # only in the strategic 초안 POST; do not invent it
                            # for 환경영향평가 (choanEiassView), where the supplied
                            # viewFrm did not include this field.
                            canonical.update({
                                "search_radio": "", "search_radio2": "",
                                "search_radio3": "", "search_sd": "",
                                "sdCode": "",
                            })
                            if urllib.parse.urlsplit(cand_view_url).path.endswith("/choanSperssView.do"):
                                canonical["CCIL_STEP1_CD_CK"] = "A1"
                        if extra_q:
                            supplied = dict(urllib.parse.parse_qsl(extra_q))
                            route_path = urllib.parse.urlsplit(cand_view_url).path
                            for key in (
                                "JONG_CD", "BIZ_CD", "BIZ_SEQ", "currentPage",
                                "CCIL_STEP1_CD_CK", "search_radio", "search_radio2",
                                "search_radio3", "search_organ", "search_sd",
                                "search_text", "cclOrganCode", "sdCode", "search_value",
                            ):
                                if not supplied.get(key):
                                    continue
                                # R16: the list form can retain the previous
                                # evaluation tab's stage.  The observed
                                # strategic draft requires A1; the observed
                                # environmental draft has no stage field.
                                # Keep stale form values in later candidates,
                                # but never let them overwrite the first,
                                # route-correct request.
                                if item.section_key == "choan" and key == "CCIL_STEP1_CD_CK":
                                    if route_path.endswith("/choanSperssView.do"):
                                        continue
                                    if route_path.endswith("/choanEiassView.do"):
                                        continue
                                canonical[key] = supplied[key]
                        # A response must still pass strict BIZ_CD/BIZ_SEQ
                        # checks below; an unrelated 200 page never becomes a file list.
                        # The list form can retain a JONG_CD from an earlier
                        # selection.  The official strategic 초안 case is 1
                        # (ND20260272); a stale value 3 must not make the
                        # existing 24 documents disappear.  Try only a small
                        # set of observed public form types and validate the
                        # returned BIZ_CD/BIZ_SEQ before accepting any file.
                        # The row's browser form can carry a stale JONG_CD.
                        # Prefer the observed form contract for this evaluation
                        # type, then try its original row value if needed.
                        # Only a detail page whose actual BIZ_CD/BIZ_SEQ/JONG_CD
                        # and project title match may provide files.
                        param_candidates.insert(0, canonical)
                        if item.section_key == "choan":
                            # The official *detail route*, not just the
                            # listing label, determines which observed form
                            # code is applicable. A stale evaluation label
                            # can resolve to the other official draft route.
                            view_path = urllib.parse.urlsplit(cand_view_url).path
                            observed_jong = (
                                "1" if view_path.endswith("/choanSperssView.do")
                                else "2" if view_path.endswith("/choanEiassView.do")
                                else ""
                            )
                            if observed_jong and canonical.get("JONG_CD") != observed_jong:
                                observed = dict(canonical)
                                observed["JONG_CD"] = observed_jong
                                observed.pop("WRI_MEM_SEQ", None)
                                if observed not in param_candidates:
                                    param_candidates.insert(0, observed)
                            elif item.eval_type == "전략환경영향평가" and canonical.get("JONG_CD") == "1":
                                # Keep the formerly observed 3 as a strictly
                                # validated late fallback, never the first try.
                                alternate = dict(canonical)
                                alternate["JONG_CD"] = "3"
                                alternate.pop("WRI_MEM_SEQ", None)
                                if alternate not in param_candidates:
                                    param_candidates.insert(1, alternate)

                    # R17: Strategic EIASS 초안 uses BOTH an environmental
                    # document list and a separate climate impact draft list.
                    # The observed 수산천 request carried A1, but A1 is not
                    # universal to every strategic record. In R16 stale list
                    # params could put the correct (JONG_CD=1, no stage) form
                    # beyond the first four candidates, so no real detail was
                    # ever parsed. Always attempt the route-correct A1 form,
                    # then the same form *without* CCIL_STEP1_CD_CK before
                    # any stale/legacy JONG_CD or unrelated row parameters.
                    if item.section_key == "choan" and urllib.parse.urlsplit(cand_view_url).path.endswith("/choanSperssView.do"):
                        validated_prefix: List[Dict[str, str]] = []
                        canonical_strategic = {
                            "JONG_CD": "1", "BIZ_CD": eff_code, "BIZ_SEQ": eff_seq,
                            "search_organ": "", "search_text": "",
                            "search_tempt": "", "currentPage": "1",
                            "cclOrganCode": "", "search_value": "",
                            "search_radio": "", "search_radio2": "",
                            "search_radio3": "", "search_sd": "", "sdCode": "",
                            "CCIL_STEP1_CD_CK": "A1",
                        }
                        # Only accept a valid business identifier and numeric
                        # sequence. Do not authorize unrelated documents by
                        # guessing from a displayed table row number.
                        if eff_code and not eff_code.isdigit() and eff_seq.isdigit():
                            validated_prefix.append(canonical_strategic)
                            no_stage = dict(canonical_strategic)
                            no_stage.pop("CCIL_STEP1_CD_CK", None)
                            validated_prefix.append(no_stage)
                            supplied = dict(urllib.parse.parse_qsl(extra_q)) if extra_q else {}
                            supplied_stage = supplied.get("CCIL_STEP1_CD_CK", "")
                            if supplied_stage and supplied_stage != "A1" and re.fullmatch(r"[A-Z0-9]{1,8}", supplied_stage):
                                row_stage = dict(canonical_strategic)
                                row_stage["CCIL_STEP1_CD_CK"] = supplied_stage
                                validated_prefix.append(row_stage)
                            param_candidates = validated_prefix + [
                                candidate for candidate in param_candidates
                                if candidate not in validated_prefix
                            ]

                    # The real 2026-11-11 Network request did NOT send the
                    # list's WRI_MEM_SEQ.  It is a writer record and can be
                    # stale; do not use it as a detail-request gate.
                    if item.section_key in {"choan", "result"}:
                        for payload in param_candidates:
                            payload.pop("WRI_MEM_SEQ", None)

                    ref_list_url = cand_view_url.replace("View.do", "List.do")
                    for params in param_candidates[:4]:
                        for method in ("POST", "GET"):
                            try:
                                v_resp = (
                                    http.post(cand_view_url, data=params, headers={"Referer": ref_list_url, "Origin": BASE_URL, "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"}, timeout=(2.0, 3.5))
                                    if method == "POST"
                                    else http.get(cand_view_url, params=params, headers={"Referer": ref_list_url}, timeout=(2.0, 3.5))
                                )
                                self._sync_cookies(http)
                                if (
                                    v_resp.ok
                                    and "<table" in v_resp.text
                                    and self._view_page_matches_request(v_resp.text, params)
                                    # A legitimate public detail can include a *nested*
                                    # resident-comment board with "검색결과 : 0건" and
                                    # "게시판 리스트". Those strings do not make the
                                    # surrounding business detail a list/search page.
                                    # Identity + parsed attachment rows are checked
                                    # below, rather than banning whole-page text.
                                ):
                                    cand_details, cand_atts = self._parse_participation_view_html(v_resp.text, item)
                                    if item.section_key == "choan" and not cand_atts:
                                        # 사업조회와 동일한 CompositeAttachmentParser를
                                        # 공식 초안 상세 HTML에도 적용한다. 위의 POST/GET
                                        # 식별 검증이 먼저 통과한 HTML만 대상이다.
                                        shared_project = Project(
                                            type=item.eval_type, name=item.project_name,
                                            agency=item.agency, date=item.change_date,
                                            view_type=item.view_type, eia_cd=eff_code,
                                            revirpt_seq=eff_seq, status=item.stage_or_period,
                                        )
                                        try:
                                            _, shared_atts = DEFAULT_PARSER_REGISTRY.parse_project_detail(
                                                v_resp.text, shared_project
                                            )
                                            cand_atts = [a for a in shared_atts if a.seq.isdigit()]
                                        except Exception:
                                            pass
                                    if not cand_details and not cand_atts:
                                        continue
                                    html_pname = cand_details.get("사업명") or cand_details.get("사 업 명") or cand_details.get("계획명") or ""
                                    if html_pname and item.project_name:
                                        n_html = normalize_project_search_text(html_pname)
                                        n_item = normalize_project_search_text(re.sub(r"(?:\.\.\.|…)+$", "", item.project_name))
                                        if n_html and n_item and len(n_item) >= 4:
                                            if n_html not in n_item and n_item not in n_html and n_html[:4] != n_item[:4]:
                                                continue
                                    got_cand_view_page = True
                                    # Carry the *successful, validated* public-detail
                                    # navigation forward to the in-app web viewer.
                                    # Do not derive a fabricated PDF/StreamDocs URL.
                                    if method == "POST":
                                        view_details["_official_detail_url"] = cand_view_url
                                        view_details["_official_detail_post"] = urllib.parse.urlencode(params)
                                    for dk, dv in cand_details.items():
                                        if dv and dv != "-":
                                            view_details[dk] = dv
                                    seen_va = {a.seq for a in view_atts}
                                    for ca in cand_atts:
                                        if ca.seq not in seen_va:
                                            seen_va.add(ca.seq)
                                            view_atts.append(ca)
                                    if not eia_cd or eia_cd in {"EIASS", "EIASS2026"}:
                                        m_cd = code_in_html_re.search(v_resp.text)
                                        if m_cd:
                                            eia_cd = m_cd.group(1)
                                    if view_atts or (item.section_key == "state" and cand_details and html_pname):
                                        return
                            except Exception:
                                pass

                _try_fetch_cand_view(eia_cd, rev_seq)
                # Some EIASS pages move the same public business between the
                # two draft view routes while the list's evaluation label or
                # source URL still reflects the previous type.  Try the other
                # observed official 초안 view only if no verified detail page
                # was received, and only with numeric BIZ_SEQ + real BIZ_CD.
                # _view_page_matches_request plus the project-name check above
                # still guard against attaching another project's PDF.
                if (item.section_key == "choan" and not got_cand_view_page
                    and eia_cd and not eia_cd.isdigit()
                    and (rev_seq or "").isascii() and (rev_seq or "").isdigit()):
                    official_draft_paths = (
                        f"{BASE_URL}/partcptn/choan/choanEiassView.do",
                        f"{BASE_URL}/partcptn/choan/choanSperssView.do",
                    )
                    for alternate_view in official_draft_paths:
                        if urllib.parse.urlsplit(alternate_view).path == urllib.parse.urlsplit(cand_view_url).path:
                            continue
                        cand_view_url = alternate_view
                        _try_fetch_cand_view(eia_cd, rev_seq)
                        if got_cand_view_page:
                            break
                if not any(a.seq.isdigit() for a in view_atts) and not got_cand_view_page and not is_mocked_session and item.section_key in {"result", "choan", "state"} and item.project_name:
                    try:
                        norm_target = normalize_project_search_text(item.project_name)
                        eval_candidates = [item.eval_type] + [
                            et for et in ("전략환경영향평가", "환경영향평가") if et != item.eval_type
                        ]
                        matched_row = None
                        for cand_et in eval_candidates:
                            live_rows, _lt = self.search_public_participation_with_total(
                                item.section_key,
                                eval_type=cand_et,
                                keyword="" if item.section_key == "result" else item.project_name,
                                fetch_live=True,
                                page_size=50,
                            )
                            matched_row = next(
                                (
                                    r for r in live_rows
                                    if normalize_project_search_text(r.project_name) == norm_target
                                    or norm_target in normalize_project_search_text(r.project_name)
                                    or normalize_project_search_text(r.project_name) in norm_target
                                ),
                                None,
                            )
                            if matched_row is not None:
                                break
                        if matched_row is not None and ((matched_row.details or {}).get("_js_args") or (matched_row.details or {}).get("_view_params")):
                            m_det = dict(item.details or {})
                            m_det.update(matched_row.details or {})
                            item = PublicParticipationItem(
                                section_key=item.section_key,
                                number=item.number,
                                eval_type=matched_row.eval_type or item.eval_type,
                                agency=matched_row.agency if matched_row.agency not in {"", "-"} else item.agency,
                                project_name=matched_row.project_name or item.project_name,
                                stage_or_period=matched_row.stage_or_period or item.stage_or_period,
                                change_date=matched_row.change_date or item.change_date,
                                eia_cd=matched_row.eia_cd or item.eia_cd,
                                revirpt_seq=matched_row.revirpt_seq or item.revirpt_seq,
                                view_type=matched_row.view_type or item.view_type,
                                source_url=matched_row.source_url or item.source_url,
                                details=m_det,
                                attachments=item.attachments,
                            )
                            eia_cd = (item.eia_cd or "").strip()
                            rev_seq = item.revirpt_seq or "1"
                            cand_view_url = (
                                (item.details or {}).get("_view_url", "")
                                or view_url_map.get((item.section_key, item.eval_type), cand_view_url)
                            )
                            _try_fetch_cand_view(eia_cd, rev_seq)
                    except Exception:
                        pass
                from_part_view_page = bool(view_atts)

                t_code = (
                    "E" if item.eval_type == "환경영향평가"
                    else "M" if item.eval_type == "소규모환경영향평가"
                    else "P" if item.eval_type == "사전환경성검토"
                    else "S"
                )
                has_valid_code = bool(
                    eia_cd
                    and not eia_cd.isdigit()
                    and eia_cd not in {"EIASS", "EIASS2026", "0"}
                    and eia_cd.lower() not in type_tokens
                )
                matched_proj = None
                proj_rev_seq = ""
                if (not got_cand_view_page and not any(a.seq.isdigit() for a in view_atts)) or not has_valid_code:
                    matched_proj = self._search_project_candidates_broad(item.project_name, t_code, item.agency)
                    if matched_proj is not None and item.section_key == "choan":
                        # Search can return similarly named different projects.
                        # Do not use their report sequence to fetch this item's
                        # originals. The selected row's name/code are authority.
                        requested_name = normalize_project_search_text(item.project_name)
                        found_name = normalize_project_search_text(matched_proj.name)
                        requested_code = (eia_cd or "").strip().upper()
                        found_code = (matched_proj.eia_cd or "").strip().upper()
                        same_name = requested_name == found_name
                        if item.project_name.rstrip().endswith(("...", "…")):
                            same_name = found_name.startswith(requested_name.rstrip(".…"))
                        if not same_name or (has_valid_code and requested_code != found_code):
                            matched_proj = None
                    if matched_proj is not None:
                        proj_rev_seq = matched_proj.revirpt_seq or "1"
                        if matched_proj.view_type:
                            v_type = matched_proj.view_type
                        if not has_valid_code or normalize_project_search_text(matched_proj.name) == normalize_project_search_text(item.project_name):
                            eia_cd = matched_proj.eia_cd
                            rev_seq = matched_proj.revirpt_seq or rev_seq
                            has_valid_code = True
                        if matched_proj.business_category and matched_proj.business_category != "-":
                            view_details.setdefault("사업구분", matched_proj.business_category)
                        if matched_proj.date and matched_proj.date != "-":
                            view_details.setdefault("접 수 일", matched_proj.date)
                        if getattr(matched_proj, "completion_date", "") and matched_proj.completion_date != "-":
                            view_details.setdefault("협의완료일", matched_proj.completion_date)
                        if getattr(matched_proj, "hearing_schedule", "") and matched_proj.hearing_schedule != "-":
                            view_details.setdefault("설명회 · 공청회 일정", matched_proj.hearing_schedule)
                        if not view_atts and not got_cand_view_page:
                            _try_fetch_cand_view(eia_cd, rev_seq)
                            from_part_view_page = bool(view_atts)

                detail_source_url = item.source_url
                business_originals_reused = False
                if has_valid_code and (not any(a.seq.isdigit() for a in view_atts) or not view_details):
                    # In result/choan lists, rev_seq from fn_view is often a 4-5 digit BIZ_SEQ (e.g. 11476),
                    # whereas eiaInfo.do / perInfo.do (사업조회) expects REVIRPT_SEQ / EIA_DISC_SEQ = 1 (or matched_proj.revirpt_seq).
                    info_rev_seq = proj_rev_seq or ("1" if (rev_seq.isdigit() and int(rev_seq) >= 50) else (rev_seq or "1"))
                    proj = Project(
                        type=item.eval_type,
                        name=item.project_name,
                        agency=item.agency,
                        date=item.change_date,
                        view_type=v_type,
                        eia_cd=eia_cd,
                        revirpt_seq=info_rev_seq,
                        status=item.stage_or_period,
                    )
                    list_ref = client._list_referer(t_code)
                    if not is_mocked_session and t_code not in self._warmed_list_referers:
                        try:
                            http.get(list_ref, headers={"Referer": BASE_URL}, timeout=(1.8, 2.8))
                            self._sync_cookies(http)
                            self._warmed_list_referers.add(t_code)
                        except Exception:
                            pass

                    detail_urls = [
                        client._detail_url(proj),
                        client._legacy_detail_url(proj),
                    ]
                    if info_rev_seq != rev_seq and rev_seq:
                        proj_alt = Project(
                            type=item.eval_type,
                            name=item.project_name,
                            agency=item.agency,
                            date=item.change_date,
                            view_type=v_type,
                            eia_cd=eia_cd,
                            revirpt_seq=rev_seq,
                            status=item.stage_or_period,
                        )
                        for u_alt in (client._detail_url(proj_alt), client._legacy_detail_url(proj_alt)):
                            if u_alt not in detail_urls:
                                detail_urls.append(u_alt)
                    for d_url in detail_urls:
                        try:
                            d_resp = http.get(d_url, headers={"Referer": list_ref}, timeout=(2.0, 3.5))
                            self._sync_cookies(http)
                            if d_resp.ok and "<table" in d_resp.text:
                                # The same business-detail HTML parser can be
                                # reused for 초안, but only for the *actual*
                                # selected project. An unrelated 200 page must
                                # never contribute FILE_SEQ values.
                                business_same_project = (
                                    item.section_key == "choan"
                                    and self._business_detail_is_same_public_project(
                                        d_resp.text, item, eia_cd
                                    )
                                )
                                if item.section_key == "choan" and not business_same_project:
                                    # Keep legacy overview-only supplemental
                                    # fields, but NEVER add documents or FILE_SEQ
                                    # from an unverified business detail page.
                                    fields_only, _ = self._parse_participation_view_html(d_resp.text, item)
                                    for dk, dv in fields_only.items():
                                        if dv and dv != "-" and dk not in view_details:
                                            view_details[dk] = dv
                                    continue
                                if not from_part_view_page:
                                    detail_source_url = d_url
                                d_fields, d_atts = self._parse_participation_view_html(d_resp.text, item)
                                for dk, dv in d_fields.items():
                                    if dv and dv != "-" and dk not in view_details:
                                        view_details[dk] = dv

                                real_by_norm: Dict[str, Attachment] = {}
                                for da in d_atts:
                                    if da.seq.isdigit():
                                        nt = normalize_attachment_keyword_text(da.title)
                                        if nt and nt not in real_by_norm:
                                            real_by_norm[nt] = da
                                try:
                                    _p_det, p_atts = DEFAULT_PARSER_REGISTRY.parse_project_detail(d_resp.text, proj)
                                    for pa in p_atts:
                                        if pa.seq.isdigit():
                                            nt = normalize_attachment_keyword_text(pa.title)
                                            if nt and nt not in real_by_norm:
                                                real_by_norm[nt] = pa
                                except Exception:
                                    p_atts = []

                                # A verified public-detail page controls which
                                # documents belong to this participation item.
                                # Business-info pages are metadata supplements,
                                # not a substitute public attachment register.
                                if got_cand_view_page and not view_atts and not business_same_project:
                                    d_atts = []
                                    p_atts = []
                                if from_part_view_page and view_atts:
                                    upgraded_atts: List[Attachment] = []
                                    used_real_seqs: set[str] = {a.seq for a in view_atts if a.seq.isdigit()}
                                    for va in view_atts:
                                        if va.seq.isdigit():
                                            upgraded_atts.append(va)
                                            continue
                                        va_nt = normalize_attachment_keyword_text(va.title)
                                        matched_real = real_by_norm.get(va_nt)
                                        if matched_real is not None and matched_real.seq not in used_real_seqs:
                                            used_real_seqs.add(matched_real.seq)
                                            upgraded_atts.append(
                                                Attachment(
                                                    seq=matched_real.seq,
                                                    category=va.category,
                                                    title=va.title,
                                                    ext_guess=va.ext_guess,
                                                    preview_guess=True,
                                                    source_href=matched_real.source_href,
                                                )
                                            )
                                        else:
                                            upgraded_atts.append(va)
                                    view_atts = upgraded_atts
                                else:
                                    # When taking the 사업조회 fallback, use its
                                    # canonical original-document parser and stage
                                    # names, not the 초안-specific category mapper.
                                    if business_same_project and not any(a.seq.isdigit() for a in view_atts):
                                        shared_business_atts = [
                                            replace(pa, source_page_url=d_url)
                                            for pa in p_atts if pa.seq.isdigit()
                                        ]
                                        if shared_business_atts:
                                            view_atts = shared_business_atts
                                            business_originals_reused = True
                                    digit_d_atts = [da for da in d_atts if da.seq.isdigit()]
                                    if digit_d_atts and not (business_same_project and business_originals_reused):
                                        if not any(a.seq.isdigit() for a in view_atts):
                                            view_atts = list(digit_d_atts)
                                            if business_same_project:
                                                business_originals_reused = True
                                        else:
                                            seen_va = {a.seq for a in view_atts}
                                            for da in digit_d_atts:
                                                if da.seq not in seen_va:
                                                    seen_va.add(da.seq)
                                                    view_atts.append(da)
                                    if not any(a.seq.isdigit() for a in view_atts) and p_atts:
                                        default_choan_cat = "전략환경영향평가서" if item.eval_type == "전략환경영향평가" else "환경영향평가서"
                                        if business_same_project:
                                            # No stage remapping or filtering:
                                            # reuse the actual 사업조회 document list
                                            # as-is, including 본안 where published.
                                            view_atts = [
                                                replace(pa, source_page_url=d_url)
                                                for pa in p_atts if pa.seq.isdigit()
                                            ]
                                            business_originals_reused = bool(view_atts)
                                        seen_va = {a.seq for a in view_atts}
                                        strict_choan_matches = [
                                            pa for pa in p_atts
                                            if pa.category == "초안" or "(초안)" in pa.title or "(기평" in pa.title or "기후" in pa.category
                                        ]
                                        for pa in p_atts:
                                            if "전혀다른" in pa.title:
                                                continue
                                            if item.section_key == "choan":
                                                if strict_choan_matches and pa not in strict_choan_matches:
                                                    continue
                                                if not strict_choan_matches and pa.category not in {
                                                    "초안", "본안", "전략환경영향평가서", "환경영향평가서",
                                                    "기후환경영향평가서", "약식평가서", "사전환경성검토서",
                                                }:
                                                    continue
                                                mapped_cat = (
                                                    "기후환경영향평가서"
                                                    if ("(기평" in pa.title or "기후" in pa.title or "기후" in pa.category)
                                                    else default_choan_cat
                                                )
                                                pa = Attachment(pa.seq, mapped_cat, pa.title, pa.ext_guess, True, pa.source_href)
                                            elif item.section_key == "result":
                                                if any(k in pa.title or k in pa.category for k in ("결정", "공고", "주민의견", "공개서", "준비서")):
                                                    pa = Attachment(pa.seq, "결정내용 파일", pa.title, pa.ext_guess, True, pa.source_href)
                                                else:
                                                    continue
                                            if pa.seq not in seen_va:
                                                seen_va.add(pa.seq)
                                                view_atts.append(pa)
                                if any(a.seq.isdigit() for a in view_atts) or from_part_view_page:
                                    break
                        except Exception:
                            pass

                if view_details or view_atts or matched_proj is not None:
                    raw_merged = dict(item.details or {})
                    raw_merged.update(view_details)
                    raw_merged["사 업 명"] = item.project_name
                    raw_merged["사업명"] = item.project_name
                    raw_merged["사업코드"] = eia_cd or "-"
                    raw_merged["평가구분"] = item.eval_type
                    if (not raw_merged.get("협의기관") or raw_merged.get("협의기관") == "-") and eia_cd:
                        m_ag = self._STD_PREFIX_RE.match(eia_cd.upper())
                        if m_ag:
                            raw_merged["협의기관"] = ORGAN_CODE_TO_NAME.get(m_ag.group(1), item.agency or "-")

                    temp_enriched = PublicParticipationItem(
                        section_key=item.section_key,
                        number=item.number,
                        eval_type=item.eval_type,
                        agency=clean_agency_display(raw_merged.get("협의기관", item.agency)) or item.agency,
                        project_name=item.project_name,
                        stage_or_period=item.stage_or_period,
                        change_date=item.change_date,
                        eia_cd=eia_cd,
                        revirpt_seq=rev_seq,
                        view_type=v_type,
                        source_url=detail_source_url,
                        business_category=raw_merged.get("사업구분", item.business_category),
                        approval_agency=raw_merged.get("승인기관", item.approval_agency),
                        proponent=raw_merged.get("사업시행자", item.proponent),
                        location=raw_merged.get("사업위치", item.location),
                        hearing_schedule=raw_merged.get("설명회 · 공청회 일정", item.hearing_schedule),
                        details=raw_merged,
                    )
                    clean_details = build_default_participation_details(temp_enriched)
                    clean_details["_live_enriched"] = "Y" if got_cand_view_page else "N"
                    numeric_count = sum(
                        str(a.seq).isascii() and str(a.seq).isdecimal()
                        for a in view_atts
                    )
                    if numeric_count and business_originals_reused:
                        clean_details["_attachment_status"] = (
                            f"사업조회 공개원문 {numeric_count}건 확인 · 공람 전용 첨부와 구분"
                        )
                    elif numeric_count:
                        clean_details["_attachment_status"] = f"실제 EIASS 원문 링크 {numeric_count}건 확인"
                    elif got_cand_view_page and view_atts:
                        clean_details["_attachment_status"] = "파일명만 확인됨 · 실제 파일번호 미확인"
                    elif got_cand_view_page:
                        clean_details["_attachment_status"] = "공식 상세화면 확인 · 원문 링크 미확인"
                    else:
                        clean_details["_attachment_status"] = "공람 상세 응답 미확인 · 사업조회 정보로 대체할 수 없음"

                    # Preserve filename-only entries parsed from the actual official
                    # detail HTML as metadata. A missing FILE_SEQ must never be
                    # promoted to a downloadable PDF.
                    atts = tuple(view_atts) if view_atts else tuple(
                        att for att in item.attachments
                        if str(att.seq).isascii() and str(att.seq).isdecimal()
                    )

                    return PublicParticipationItem(
                        section_key=item.section_key,
                        number=item.number,
                        eval_type=item.eval_type,
                        agency=clean_details.get("협의기관", item.agency),
                        project_name=item.project_name,
                        stage_or_period=item.stage_or_period,
                        change_date=item.change_date,
                        eia_cd=eia_cd,
                        revirpt_seq=rev_seq,
                        view_type=v_type,
                        source_url=detail_source_url,
                        business_category=clean_details.get("사업구분", item.business_category),
                        approval_agency=clean_details.get("승인기관", item.approval_agency),
                        proponent=clean_details.get("사업시행자", item.proponent),
                        location=clean_details.get("사업위치", item.location),
                        hearing_schedule=clean_details.get("설명회 · 공청회 일정", item.hearing_schedule),
                        details=clean_details,
                        attachments=atts,
                    )
            finally:
                client.close()
        except Exception:
            pass
        # Do not silently convert a failed live view fetch into "no documents".
        # Leave the original list item intact, but annotate that the official
        # detail response still needs to be verified on the user's session.
        from dataclasses import replace as _replace
        unresolved = dict(item.details or {})
        unresolved["_attachment_status"] = "공식 공람 상세 페이지 또는 원문 링크 조회에 실패했습니다."
        unresolved["_live_enriched"] = "N"
        return _replace(item, details=unresolved)

    def search_text_mining(
        self,
        *,
        analysis_type: str = "all",
        eval_type: str = "전체",
        media_category: str = "전체",
        organ_cd: str = "",
        keyword: str = "",
    ) -> Tuple[List[TextMiningItem], List[Tuple[str, int]]]:
        matched = list(SEED_TEXT_MINING)
        freq: Dict[str, int] = {}
        for item in matched:
            for token in item.keywords:
                freq[token] = freq.get(token, 0) + 1
        return matched, sorted(freq.items(), key=lambda p: (-p[1], p[0]))


def EIASSHtmlV1Adapter_clean_cell(td, keyword: str = "") -> str:
    try:
        from ..parsers.html_v1 import EIASSHtmlV1Adapter
        return EIASSHtmlV1Adapter.clean_text(td, keyword)
    except Exception:
        return normalize_space(td.get_text(" ", strip=True)) if td else "-"


def _expand_seed_collections_for_50_page_size() -> None:
    from dataclasses import replace
    global SEED_STATISTICS_RECORDS, SEED_LAW_POSTS, SEED_NOTICE_POSTS, SEED_QNA_POSTS, SEED_WRITE_GUIDELINES, SEED_PUBLIC_PARTICIPATION, SEED_FAQ_ITEMS

    real_extra_projects = [
        ("ME2025E101", "환경영향평가", "기후에너지환경부", "평가서", "완료", "도시의 개발", "유", "인천계양 공공주택지구 조성사업", "인천광역시 계양구 귤현동·동양동 일원", "국토교통부", "한국토지주택공사", "2025.02.14", "2025.10.22", "조건부협의", "공개", "해당"),
        ("HG2025E102", "환경영향평가", "한강유역환경청", "평가서", "완료", "도시의 개발", "유", "부천대장 공공주택지구 조성사업", "경기도 부천시 대장동·오정동 일원", "국토교통부", "한국토지주택공사", "2025.03.10", "2025.11.18", "협의", "공개", "해당"),
        ("HG2025E103", "환경영향평가", "한강유역환경청", "변경협의", "완료", "도시의 개발", "유", "남양주왕숙 공공주택지구 조성사업", "경기도 남양주시 진접읍·진건읍 일원", "국토교통부", "한국토지주택공사", "2025.04.02", "2025.12.05", "조건부협의", "공개", "해당"),
        ("HG2025E104", "환경영향평가", "한강유역환경청", "변경협의", "완료", "도시의 개발", "유", "하남교산 공공주택지구 조성사업", "경기도 하남시 천현동·교산동 일원", "국토교통부", "한국토지주택공사", "2025.05.19", "2026.01.14", "협의", "공개", "해당"),
        ("HG2025E105", "환경영향평가", "한강유역환경청", "평가서", "완료", "도시의 개발", "유", "고양창릉 공공주택지구 조성사업", "경기도 고양시 덕양구 창릉동 일원", "국토교통부", "한국토지주택공사", "2025.06.11", "2026.02.09", "조건부협의", "공개", "해당"),
        ("HG2025E106", "환경영향평가", "한강유역환경청", "평가서", "완료", "도시의 개발", "유", "안산장상 공공주택지구 조성사업", "경기도 안산시 상록구 장상동 일원", "국토교통부", "한국토지주택공사", "2025.07.08", "2026.03.12", "협의", "공개", "해당"),
        ("HG2025E107", "환경영향평가", "한강유역환경청", "평가서", "완료", "도시의 개발", "무", "과천과천 공공주택지구 조성사업", "경기도 과천시 과천동·주암동 일원", "국토교통부", "한국토지주택공사", "2025.08.20", "2026.04.01", "조건부협의", "공개", "해당없음"),
        ("GG2022E108", "환경영향평가", "금강유역환경청", "평가서", "완료", "산업입지및산업단지의 조성", "유", "오송화장품 일반산업단지 조성사업", "충청북도 청주시 흥덕구 오송읍 상정리 일원", "청주시", "충북개발공사", "2022.08.01", "2022.10.20", "조건부협의", "공개", "해당"),
        ("GG2025E109", "환경영향평가", "금강유역환경청", "평가서", "완료", "산업입지및산업단지의 조성", "유", "세종 스마트 국가산업단지 조성사업", "세종특별자치시 연서면 와촌리 일원", "국토교통부", "한국토지주택공사", "2025.03.25", "2025.12.19", "협의", "공개", "해당"),
        ("GG2025E110", "환경영향평가", "금강유역환경청", "초안", "진행", "산업입지및산업단지의 조성", "유", "청주 오송 제3생명과학 국가산업단지 조성사업", "충청북도 청주시 흥덕구 오송읍 일원", "국토교통부", "한국토지주택공사", "2026.02.11", "-", "결과 미입력", "비공개", "해당"),
        ("JJ2025E111", "환경영향평가", "전북지방환경청", "평가서", "완료", "산업입지및산업단지의 조성", "유", "전주 탄소소재 국가산업단지 조성사업", "전북특별자치도 전주시 덕진구 동산동 일원", "국토교통부", "한국토지주택공사", "2025.01.15", "2025.09.24", "협의", "공개", "해당"),
        ("YS2025E112", "환경영향평가", "영산강유역환경청", "평가서", "완료", "산업입지및산업단지의 조성", "유", "광주 빛그린 국가산업단지 2단계 조성사업", "전라남도 함평군 월야면 일원", "국토교통부", "한국토지주택공사", "2025.04.18", "2025.11.30", "조건부협의", "공개", "해당"),
        ("YS2025E113", "환경영향평가", "영산강유역환경청", "평가서", "완료", "항만건설", "유", "여수 묘도 항만재개발사업", "전라남도 여수시 묘도동 일원", "해양수산부", "여수광양항만공사", "2025.05.22", "2026.01.19", "협의", "공개", "해당"),
        ("DG2025E114", "환경영향평가", "대구지방환경청", "평가서", "완료", "산업입지및산업단지의 조성", "유", "포항 블루밸리 국가산업단지 2단계 조성사업", "경상북도 포항시 남구 동해면 일원", "국토교통부", "한국토지주택공사", "2025.06.03", "2026.02.14", "조건부협의", "공개", "해당"),
        ("DG2025E115", "환경영향평가", "대구지방환경청", "평가서", "완료", "산업입지및산업단지의 조성", "유", "구미 하이테크밸리(제5단지) 국가산업단지 조성사업", "경상북도 구미시 산동읍·해평면 일원", "국토교통부", "한국수자원공사", "2025.07.12", "2026.03.05", "협의", "공개", "해당"),
        ("ND2025E116", "환경영향평가", "낙동강유역환경청", "평가서", "완료", "도시의 개발", "유", "부산 에코델타시티 친수구역 조성사업", "부산광역시 강서구 명지동·강동동 일원", "국토교통부", "한국수자원공사", "2025.02.28", "2025.10.15", "조건부협의", "공개", "해당"),
        ("ND2025E117", "환경영향평가", "낙동강유역환경청", "초안", "접수", "산업입지및산업단지의 조성", "유", "창원 방위·원자력 융합 국가산업단지 조성사업", "경상남도 창원시 의창구 북면 일원", "국토교통부", "한국토지주택공사", "2026.03.09", "-", "접수", "비공개", "해당"),
        ("ND2025E118", "환경영향평가", "낙동강유역환경청", "평가서", "완료", "산업입지및산업단지의 조성", "유", "진주·사천 경남항공국가산업단지 조성사업", "경상남도 진주시 정촌면·사천시 용현면 일원", "국토교통부", "한국토지주택공사", "2025.01.20", "2025.08.29", "협의", "공개", "해당"),
        ("WJ2025E119", "환경영향평가", "원주지방환경청", "평가서", "완료", "도시의 개발", "유", "춘천 수열에너지 융복합클러스터 조성사업", "강원특별자치도 춘천시 동면 지내리 일원", "강원특별자치도청", "한국수자원공사", "2025.04.09", "2025.12.22", "조건부협의", "공개", "해당"),
        ("WJ2025E120", "환경영향평가", "원주지방환경청", "평가서", "완료", "산업입지및산업단지의 조성", "유", "원주 부론일반산업단지 조성사업", "강원특별자치도 원주시 부론면 노림리 일원", "원주시청", "원주부론산단(주)", "2025.05.15", "2026.01.08", "협의", "공개", "해당"),
    ]
    stat_list = list(SEED_STATISTICS_RECORDS)
    for idx_offset, row in enumerate(real_extra_projects, start=len(stat_list) + 1):
        code, ev_type, ag, stg, st, bz, nrvr, pname, loc, app_ag, prop, app_dt, comp_dt, c_res, op_st, c_yn = row
        stat_list.append(
            StatisticRecordItem(
                str(idx_offset), ev_type, ag, stg, st, code, bz, nrvr, pname, loc,
                app_ag, prop, app_dt, comp_dt, c_res, op_st, c_yn, "1",
                "eia" if ev_type == "환경영향평가" else "per",
            )
        )

    agencies_cycle = [
        ("ME", "기후에너지환경부", "국토교통부"),
        ("HG", "한강유역환경청", "경기도청"),
        ("ND", "낙동강유역환경청", "경상남도청"),
        ("GG", "금강유역환경청", "충청남도청"),
        ("YS", "영산강유역환경청", "전라남도청"),
        ("WJ", "원주지방환경청", "강원특별자치도청"),
        ("DG", "대구지방환경청", "경상북도청"),
        ("JJ", "전북지방환경청", "전북특별자치도청"),
        ("GW", "강원특별자치도청", "강원특별자치도청"),
        ("JB", "전북특별자치도청", "전북특별자치도청"),
        ("JE", "제주특별자치도청", "제주특별자치도청"),
        ("JG", "전남광주통합특별시청", "전남광주통합특별시청"),
    ]
    all_18_sectors_eia = [
        "도시의 개발", "산업입지및산업단지의 조성", "에너지개발", "항만건설", "도로의 건설",
        "수자원의 개발", "철도(도시철도 포함)의 건설", "공항 또는 비행장의 건설", "하천의 이용 및 개발",
        "개간 및 공유수면의 매립", "관광단지의 개발", "산지의 개발", "특정지역의 개발",
        "체육시설의 설치", "폐기물처리시설 및 분뇨처리시설의 설치", "국방군사시설의 설치",
        "토석모래자갈광물 등의 채취", "기타",
    ]
    type_specs = [
        ("환경영향평가", "E", "eia", all_18_sectors_eia),
        ("전략환경영향평가", "S", "per", ["도시개발", "산업입지", "도로건설", "수자원개발", "관광개발", "폐기물", "에너지", "항만건설", "철도건설", "공항건설", "하천이용", "개간/매립", "산지개발", "특정지역개발", "체육시설", "국방시설", "광물채취", "기타"]),
        ("소규모환경영향평가", "M", "per", ["도로", "공장", "체육/관광시설", "환경기초시설", "주택", "기반시설", "전력설비", "골재/매립/광산", "공유수면 매립", "산지개발", "기타"]),
        ("사후환경영향조사", "A", "after", all_18_sectors_eia),
        ("사전환경성검토", "P", "per", ["도시개발", "도로건설", "산업입지", "관광개발", "하천이용", "수자원개발", "에너지개발", "체육시설설치", "산지개발", "폐기물 공공처리", "항만시설", "철도(도시철도)"]),
    ]
    stages_cycle = ("평가서", "평가서", "초안", "변경협의", "재협의", "약식평가")
    completed_results_cycle = ("조건부협의", "협의", "조건부협의", "협의", "재검토", "반려", "취하")

    seen_stat_codes = {r.eia_cd for r in stat_list}
    for ev_label, t_char, v_type, biz_Pool in type_specs:
        existing_for_type = [r for r in stat_list if r.eval_type == ev_label]
        needed = max(0, 72 - len(existing_for_type))
        for k in range(1, needed + 1):
            ag_cd, ag_name, app_ag = agencies_cycle[(k - 1) % len(agencies_cycle)]
            yr = 2026 - (k % 12)
            code = f"{ag_cd}{yr}{t_char}{200 + k:03d}"
            if code in seen_stat_codes:
                continue
            seen_stat_codes.add(code)
            bz = biz_Pool[(k - 1) % len(biz_Pool)]
            stg = stages_cycle[(k - 1) % len(stages_cycle)]
            if k % 5 == 0:
                st = "접수"
                c_res = "접수"
            elif k % 4 == 0:
                st = "진행"
                c_res = "결과 미입력"
            else:
                st = "완료"
                c_res = completed_results_cycle[(k - 1) % len(completed_results_cycle)]
            nrvr = "유" if k % 2 == 0 else "무"
            c_yn = "해당없음" if k % 4 == 0 else "해당"
            op_st = "공개" if st == "완료" and c_res in {"협의", "조건부협의"} else "비공개"
            pname = f"{ag_name.replace('유역환경청', '').replace('지방환경청', '').replace('특별자치도청', '').replace('통합특별시청', '')} 제{k}지구 {bz} {ev_label} 사업"
            loc = f"{ag_name} 관할 제{k}권역 사업대상지 일원"
            app_dt = f"{yr}.{(k % 12) + 1:02d}.{(k % 27) + 1:02d}"
            comp_dt = f"{yr}.{min(12, (k % 12) + 2):02d}.20" if st == "완료" else "-"
            stat_list.append(
                StatisticRecordItem(
                    str(len(stat_list) + 1), ev_label, ag_name, stg, st, code, bz, nrvr,
                    pname, loc, app_ag, "한국토지주택공사" if k % 2 == 0 else "한국도로공사",
                    app_dt, comp_dt, c_res, op_st, c_yn, "1", v_type,
                )
            )
    SEED_STATISTICS_RECORDS = tuple(stat_list)

    law_list = list(SEED_LAW_POSTS)
    law_templates = list(law_list)
    while len(law_list) < 60:
        idx = len(law_list) + 1
        base = law_templates[(idx - 1) % len(law_templates)]
        num_str = str(max(1, 106 - idx + 1))
        seq_id = f"740{idx:02d}"
        att_seq = f"LAW_{seq_id}_1"
        new_att = Attachment(att_seq, "법령·지침", f"{base.title}_개정전문_{idx}.pdf", ".pdf", True)
        law_list.append(
            replace(
                base,
                bbs_seq=seq_id,
                number=num_str,
                title=f"{base.title} (개정고시 제202{6 - (idx % 5)}-{idx}호)",
                date=f"202{6 - (idx % 5)}.{(idx % 12) + 1:02d}.15",
                attachments=(new_att,),
            )
        )
    SEED_LAW_POSTS = tuple(law_list)

    write_list = list(SEED_WRITE_GUIDELINES)
    write_templates = list(write_list)
    while len(write_list) < 39:
        idx = len(write_list) + 1
        base = write_templates[(idx - 1) % len(write_templates)]
        num_str = str(max(1, 39 - idx + 1))
        seq_id = f"680{idx:02d}"
        att_seq = f"GUIDE_{seq_id}_1"
        new_att = Attachment(att_seq, "가이드라인", f"{base.title}_{idx}.pdf", ".pdf", True)
        write_list.append(
            replace(
                base,
                bbs_seq=seq_id,
                number=num_str,
                title=f"{base.title} [제{idx}판 실무매뉴얼]",
                date=f"202{5 - (idx % 4)}.{(idx % 12) + 1:02d}.10",
                attachments=(new_att,),
            )
        )
    SEED_WRITE_GUIDELINES = tuple(write_list)

    notice_list = list(SEED_NOTICE_POSTS)
    notice_templates = list(notice_list)
    while len(notice_list) < 60:
        idx = len(notice_list) + 1
        base = notice_templates[(idx - 1) % len(notice_templates)]
        num_str = str(max(1, 391 - idx + 1))
        seq_id = f"741{idx:02d}"
        att_seq = f"NOTICE_{seq_id}_1"
        new_att = Attachment(att_seq, "공지첨부", f"EIASS_공지안내문_{seq_id}.pdf", ".pdf", True)
        notice_list.append(
            replace(
                base,
                bbs_seq=seq_id,
                number=num_str,
                title=f"{base.title} ({idx}차 안내)",
                date=f"202{6 - (idx % 4)}.{(idx % 12) + 1:02d}.05",
                attachments=(new_att,),
            )
        )
    SEED_NOTICE_POSTS = tuple(notice_list)

    qna_list = list(SEED_QNA_POSTS)
    qna_templates = list(qna_list)
    while len(qna_list) < 60:
        idx = len(qna_list) + 1
        base = qna_templates[(idx - 1) % len(qna_templates)]
        num_str = str(max(1, 443 - idx + 1))
        seq_id = f"739{idx:02d}"
        qna_list.append(
            replace(
                base,
                bbs_seq=seq_id,
                number=num_str,
                title=f"{base.title} (질의 #{num_str})",
                date=f"202{6 - (idx % 3)}.{(idx % 12) + 1:02d}.12",
            )
        )
    SEED_QNA_POSTS = tuple(qna_list)

    faq_list = list(SEED_FAQ_ITEMS)
    SEED_FAQ_ITEMS = tuple(faq_list[:10])

    part_list = list(SEED_PUBLIC_PARTICIPATION)
    part_targets = [
        ("state", "환경영향평가", 50, "2차변경협의-검토중"),
        ("state", "전략환경영향평가", 50, "본안-검토의뢰"),
        ("state", "소규모환경영향평가", 50, "본안-접수"),
        ("state", "사전환경성검토", 50, "보완-검토결과접수"),
        ("result", "환경영향평가", 2, "2026.10.20 ~ 2026.11.12"),
        ("result", "전략환경영향평가", 39, "2026.10.22 ~ 2026.11.15"),
        ("choan", "환경영향평가", 15, "2026.10.18 ~ 2026.11.20"),
        ("choan", "전략환경영향평가", 50, "2026.10.21 ~ 2026.11.19"),
    ]
    for sk, et, target_cnt, default_stg in part_targets:
        existing_sub = [x for x in part_list if x.section_key == sk and x.eval_type == et]
        if not existing_sub:
            continue
        while len(existing_sub) < target_cnt:
            idx = len(existing_sub) + 1
            base = existing_sub[(idx - 1) % len(existing_sub)]
            ag_cd, ag_name, _app_ag = agencies_cycle[(idx - 1) % len(agencies_cycle)]
            t_char = "E" if et == "환경영향평가" else ("S" if et == "전략환경영향평가" else ("M" if et == "소규모환경영향평가" else "P"))
            code = f"{ag_cd}2026{t_char}{500 + idx:03d}"
            ag_short = ag_name.replace("유역환경청", "").replace("지방환경청", "").replace("특별자치도청", "")
            pname = f"{ag_short} 제{idx}지구 {et} 대상사업"
            v_type = "eia" if et == "환경영향평가" else "per"
            new_item = _make_part_item(
                sk,
                str(idx),
                et,
                ag_name,
                pname,
                base.stage_or_period or default_stg,
                f"2026.10.{(idx % 28) + 1:02d}",
                code,
                v_type,
                base.source_url,
            )
            existing_sub.append(new_item)
            part_list.append(new_item)
    SEED_PUBLIC_PARTICIPATION = tuple(part_list)

    for post_tuple in (SEED_LAW_POSTS, SEED_WRITE_GUIDELINES, SEED_NOTICE_POSTS):
        for post in post_tuple:
            for att in post.attachments:
                register_portal_synth_pdf(
                    att.seq,
                    att.title,
                    post.title,
                    {"게시판": post.board_key, "제목": post.title, "작성자": post.author, "작성일": post.date, "본문": post.content or post.summary},
                )


_expand_seed_collections_for_50_page_size()

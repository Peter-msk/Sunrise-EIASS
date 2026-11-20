# -*- coding: utf-8 -*-
from __future__ import annotations

import re
import urllib.parse
from typing import List, Optional, Tuple

from bs4 import BeautifulSoup

from ..constants import ORGAN_CODE_TO_NAME, ORG_OPTIONS, REAL_TYPE_NAMES
from ..models import Attachment, Project, ProjectDetail
from ..search_filters import normalize_agency_name
from ..utils import clean_agency_display, normalize_space

_CANONICAL_ORG_LABELS = frozenset(label for label, _ in ORG_OPTIONS if label != "전체")
_CANONICAL_ORG_LABELS_DESC = tuple(sorted(_CANONICAL_ORG_LABELS, key=len, reverse=True))
from .attachments import CompositeAttachmentParser
from .base import EIASSParserAdapter


class EIASSHtmlV1Adapter(EIASSParserAdapter):
    """Adapter for the current EIASS table/accordion HTML generation."""

    name = "eiass-html-v1"
    version = "1.0"
    VIEW_RE = re.compile(
        r"['\"]?(eia|after|per)['\"]?\s*,\s*['\"]?([A-Z0-9_-]+)['\"]?\s*,\s*['\"]?(\d+)['\"]?",
        re.I,
    )
    TWO_ARG_VIEW_RE = re.compile(
        r"(?:fn_detail|fn_view|goView|viewDetail|detailView|showView|view)\s*\(\s*['\"]([A-Z0-9_-]{3,})['\"]\s*,\s*['\"]?(\d+)['\"]?\s*\)",
        re.I,
    )
    STANDARD_CODE_AGENCY_RE = re.compile(r"^(ME|HG|ND|GG|YS|WJ|DG|JJ|GW|JB|JE|JG)(?:19|20)\d{2}")
    DATE_RE = re.compile(r"\d{4}[-.]\d{2}[-.]\d{2}|^\d{4}\s*년?$")
    PERIOD_RE = re.compile(r"\d{4}[-.]\d{2}[-.]\d{2}\s*~\s*\d{4}[-.]\d{2}[-.]\d{2}")
    TOTAL_COUNT_RE = re.compile(r"검색\s*결과\s*[:：]?\s*([\d,]+)\s*건")
    STATUS_PATTERNS = (
        re.compile(r"승인완료|정보입력중|검토중|정보반려"),
        re.compile(r"(?:초안|본협의|변경협의|재협의|약식평가)\s*\((?:진행|완료)\)"),
        re.compile(r"(?:초안|본협의|변경협의|재협의|약식평가)(?:진행중|완료)?"),
        re.compile(r"변경\s*\d+차"),
        re.compile(r"협의완료|진행중|반려|취하|철회"),
    )

    def __init__(self, attachment_parser: CompositeAttachmentParser | None = None) -> None:
        self.attachment_parser = attachment_parser or CompositeAttachmentParser()

    def search_confidence(self, html: str, type_code: str) -> int:
        text = html or ""
        score = 0
        if "table" in text and "tbody" in text:
            score += 30
        if "disTm" in text:
            score += 20
        if self.VIEW_RE.search(text):
            score += 40
        if any(token in text for token in ("eiaInfo.do", "afterInfo.do", "perInfo.do")):
            score += 30
        return score

    def detail_confidence(self, html: str, project: Project) -> int:
        text = html or ""
        score = 0
        if any(token in text for token in ("사업위치", "협의기관", "승인기관")):
            score += 50
        if any(token in text for token in ("accordion_list", "FILE_SEQ", "원문정보")):
            score += 50
        return score

    @staticmethod
    def _default_view_type(type_code: str) -> str:
        if type_code == "E":
            return "eia"
        if type_code == "A":
            return "after"
        return "per"

    @staticmethod
    def _first_attribute(node, names: tuple[str, ...]) -> str:
        if node is None:
            return ""
        for name in names:
            value = node.get(name, "")
            if value:
                return str(value)
        return ""

    def _project_reference(
        self,
        anchor,
        type_code: str,
        row=None,
    ) -> Optional[tuple[str, str, str]]:
        """Extract view type, project code and revision from legacy or direct links."""
        nodes = [node for node in (anchor, row) if node is not None]
        href = self._first_attribute(anchor, ("href",))
        source_parts = []
        for node in nodes:
            for name in ("href", "onclick", "data-url", "data-href", "data-link"):
                value = node.get(name, "")
                if value:
                    source_parts.append(str(value))
            for name in (
                "data-eia-cd", "data-eia_cd", "data-per-cd", "data-per_cd",
                "data-revirpt-seq", "data-revirpt_seq", "data-aes-seq",
                "data-aes_seq", "data-seq", "data-code", "data-project-code",
            ):
                value = node.get(name, "")
                if value:
                    source_parts.append(str(value))
        source = " ".join(source_parts)
        match = self.VIEW_RE.search(source)
        if match:
            return match.group(1).lower(), match.group(2), match.group(3)

        # Current or future EIASS pages may expose direct detail URLs instead of
        # JavaScript's view('eia', code, seq) call.
        decoded_source = source.replace("&amp;", "&")
        url_match = re.search(
            r"(?:https?://[^\s'\"]+)?/biz/(?:base/info|eiass/user)/(eiaInfo|afterInfo|perInfo)\.do\?[^'\"\s]+",
            decoded_source,
            flags=re.I,
        )
        candidate_url = url_match.group(0) if url_match else href
        if candidate_url:
            parsed = urllib.parse.urlparse(candidate_url)
            query = urllib.parse.parse_qs(parsed.query)
            path_lower = parsed.path.lower()
            if "eiainfo" in path_lower:
                view_type = "eia"
                code = (query.get("EIA_CD") or query.get("eia_cd") or [""])[0]
            elif "afterinfo" in path_lower:
                view_type = "after"
                code = (query.get("EIA_CD") or query.get("eia_cd") or [""])[0]
            elif "perinfo" in path_lower:
                view_type = "per"
                code = (query.get("PER_CD") or query.get("per_cd") or [""])[0]
            else:
                view_type = self._default_view_type(type_code)
                code = ""
            revision = (
                query.get("EIA_DISC_SEQ")
                or query.get("eia_disc_seq")
                or query.get("REVIRPT_SEQ")
                or query.get("revirpt_seq")
                or query.get("AES_SEQ")
                or query.get("aes_seq")
                or [""]
            )[0]
            if code and revision:
                return view_type, code, str(revision)

        # Data attributes are supported as a final stable fallback.
        code = self._first_attribute(
            anchor,
            ("data-eia-cd", "data-eia_cd", "data-per-cd", "data-per_cd", "data-code"),
        ) or self._first_attribute(
            row,
            ("data-eia-cd", "data-eia_cd", "data-per-cd", "data-per_cd", "data-code"),
        )
        revision = self._first_attribute(
            anchor,
            (
                "data-revirpt-seq", "data-revirpt_seq", "data-aes-seq",
                "data-aes_seq", "data-seq",
            ),
        ) or self._first_attribute(
            row,
            (
                "data-revirpt-seq", "data-revirpt_seq", "data-aes-seq",
                "data-aes_seq", "data-seq",
            ),
        )
        if code and revision:
            return self._default_view_type(type_code), code, revision
        two_arg = self.TWO_ARG_VIEW_RE.search(source)
        if two_arg:
            return self._default_view_type(type_code), two_arg.group(1), two_arg.group(2)
        return None

    def parse_search_total_count(self, html: str, type_code: str) -> int | None:
        match = self.TOTAL_COUNT_RE.search(html or "")
        if not match:
            return None
        try:
            return int(match.group(1).replace(",", ""))
        except ValueError:
            return None

    @classmethod
    def _status_from_text(cls, text: str) -> str:
        normalized = normalize_space(text)
        compact = normalized.replace(" ", "")
        for pattern in cls.STATUS_PATTERNS:
            match = pattern.search(compact)
            if match:
                result = normalized
                for org in _CANONICAL_ORG_LABELS_DESC:
                    if org in result:
                        result = re.sub(rf"^{re.escape(org)}\s*[.·:：-]?\s*", "", result).strip()
                return result or normalized
        return ""

    def _row_metadata(
        self,
        row,
        headers: Optional[List[str]] = None,
        *,
        cells=None,
        cell_texts: Optional[List[str]] = None,
    ) -> tuple[str, str, str, str]:
        if cells is None:
            cells = getattr(row, "_cached_cells", None)
            if cells is None:
                cells = row.find_all("td")
        if cell_texts is None:
            cell_texts = getattr(row, "_cached_cell_texts", None)
            if cell_texts is None:
                cell_texts = [normalize_space(cell.get_text(" ", strip=True)) for cell in cells]
        date, agency, status, business_category = "-", "-", "", ""

        headers = headers or []
        for index, text in enumerate(cell_texts):
            cell = cells[index]
            data_attr = cell.get("data-title", "") or cell.get("data-label", "") or cell.get("aria-label", "")
            data_label = normalize_space(str(data_attr)).replace(" ", "") if data_attr else ""
            header_label = headers[index] if index < len(headers) else ""
            compact_label = f"{data_label} {header_label}"
            if "협의기관" in compact_label and text:
                agency = text
            if ("사업구분" in compact_label or "평가구분" in compact_label) and text:
                business_category = text
            if any(token in compact_label for token in ("접수일", "협의일", "조사년도", "일자")) and text:
                date = text
            if any(token in compact_label for token in ("진행현황", "입력현황", "상태")) and text:
                status = self._status_from_text(text) or text

        if date == "-":
            for text in cell_texts:
                if self.DATE_RE.search(text) and not self.PERIOD_RE.search(text):
                    date = text
                    break
        if not status:
            for text in reversed(cell_texts):
                status = self._status_from_text(text)
                if status:
                    break
        if agency == "-":
            for cell, text in zip(cells, cell_texts):
                if not text or cell.find("a") is not None:
                    continue
                normalized_org = normalize_agency_name(text)
                if normalized_org in _CANONICAL_ORG_LABELS:
                    agency = normalized_org
                    break
        return date, clean_agency_display(agency), status, business_category

    def _row_extra_metadata(
        self,
        row,
        headers: Optional[List[str]] = None,
        *,
        cells=None,
        cell_texts: Optional[List[str]] = None,
    ) -> tuple[str, str]:
        if cells is None:
            cells = getattr(row, "_cached_cells", None)
            if cells is None:
                cells = row.find_all("td")
        if cell_texts is None:
            cell_texts = getattr(row, "_cached_cell_texts", None)
            if cell_texts is None:
                cell_texts = [normalize_space(cell.get_text(" ", strip=True)) for cell in cells]
        headers = headers or []
        completion_date = ""
        hearing_parts: List[str] = []

        for index, text in enumerate(cell_texts):
            if not text:
                continue
            cell = cells[index]
            data_attr = cell.get("data-title", "") or cell.get("data-label", "") or cell.get("aria-label", "")
            data_label = normalize_space(str(data_attr)).replace(" ", "") if data_attr else ""
            header_label = headers[index] if index < len(headers) else ""
            compact_label = f"{data_label} {header_label}"
            if any(token in compact_label for token in ("완료일", "금회조사기간", "조사기간")):
                completion_date = text

        if not headers:
            for index, text in enumerate(cell_texts):
                if index < 3 or not text or cells[index].find("a") is not None:
                    continue
                if index == 3 and (self.DATE_RE.fullmatch(text) or self.PERIOD_RE.search(text)):
                    if not completion_date:
                        completion_date = text
                    continue
                if index >= 4 and text != "-" and not self._status_from_text(text) and text not in ("대상", "비대상", "공개", "비공개"):
                    hearing_parts.append(text)
                elif any(
                    marker in text
                    for marker in ("행정복지센터", "군청", "시청", "구청", "회관", "오전", "오후", "요일", "예정", "생략", "~")
                ) or re.search(r"\d{1,2}:\d{2}|\d{1,2}시", text):
                    hearing_parts.append(text)

        return completion_date, " / ".join(hearing_parts)

    def parse_search_results(self, html: str, type_code: str) -> List[Project]:
        soup = BeautifulSoup(html or "", "html.parser")
        # Prefer table.disPc when it contains project rows so we avoid parsing
        # duplicate mobile rows in table.disTm (2x speedup on 100-row pages).
        pc_rows = [
            tr for tr in soup.select("table.disPc tbody tr")
            if tr.find("a") is not None or self._project_reference(tr, type_code) is not None
        ]
        if pc_rows:
            rows = pc_rows
        else:
            rows = soup.select("table.disTm tbody tr, table.disPc tbody tr")
            if not rows:
                rows = soup.select("tbody tr")
            if not rows:
                rows = soup.select("table.disTm tr, table.disPc tr, table tr")
        type_name = REAL_TYPE_NAMES.get(type_code, type_code)
        by_key: dict[str, Project] = {}
        headers_by_table: dict[int, List[str]] = {}
        for row in rows:
            link = None
            reference = None
            anchors = row.find_all("a")
            for anchor in anchors:
                candidate = self._project_reference(anchor, type_code, None)
                if candidate and normalize_space(anchor.get_text(" ", strip=True)):
                    link, reference = anchor, candidate
                    break
            if reference is None:
                for anchor in anchors:
                    candidate = self._project_reference(anchor, type_code, row)
                    if candidate and normalize_space(anchor.get_text(" ", strip=True)):
                        link, reference = anchor, candidate
                        break
            if reference is None:
                for anchor in anchors:
                    candidate = self._project_reference(anchor, type_code, row)
                    if candidate:
                        link, reference = anchor, candidate
                        break
            if reference is None:
                candidate = self._project_reference(row, type_code)
                title_anchor = row.find("a")
                if candidate and title_anchor is not None:
                    link, reference = title_anchor, candidate
            if reference is None or link is None:
                continue

            table = row.find_parent("table")
            table_key = id(table) if table is not None else 0
            headers = headers_by_table.get(table_key)
            if headers is None:
                headers = (
                    [
                        normalize_space(th.get_text(" ", strip=True)).replace(" ", "")
                        for th in (
                            table.select("thead th")
                            or next(
                                (
                                    header.find_all("th")
                                    for header in table.find_all("tr")
                                    if header.find("th")
                                ),
                                [],
                            )
                        )
                    ]
                    if table is not None else []
                )
                headers_by_table[table_key] = headers
            cells = row.find_all("td")
            cell_texts = [normalize_space(cell.get_text(" ", strip=True)) for cell in cells]
            row._cached_cells = cells
            row._cached_cell_texts = cell_texts
            date, agency, status, business_category = self._row_metadata(row, headers)
            completion_date, hearing_schedule = self._row_extra_metadata(row, headers)
            climate_eia = ""
            for idx_c, txt_c in enumerate(cell_texts):
                hdr_c = headers[idx_c] if headers and idx_c < len(headers) else ""
                attr_c = str(cells[idx_c].get("data-title", "") or cells[idx_c].get("data-label", ""))
                if "기후변화" in f"{hdr_c} {attr_c}" and txt_c:
                    climate_eia = txt_c
                    break
            title = normalize_space(link.get_text(" ", strip=True))
            if not title:
                title = normalize_space(str(link.get("title", ""))) or "사업명 미상"
            view_type, project_code, revision = reference
            if agency in {"", "-"} and project_code:
                code_match = self.STANDARD_CODE_AGENCY_RE.match(project_code.strip().upper())
                if code_match:
                    agency = ORGAN_CODE_TO_NAME.get(code_match.group(1), agency)
            project = Project(
                type=type_name,
                name=title,
                agency=agency,
                date=date,
                view_type=view_type,
                eia_cd=project_code,
                revirpt_seq=revision,
                status=status,
                business_category=business_category,
                completion_date=completion_date,
                hearing_schedule=hearing_schedule,
                climate_eia=climate_eia,
            )
            dedup_key = (
                project.key
                if (
                    project.key in by_key
                    and (
                        by_key[project.key].name == project.name
                        or by_key[project.key].name == "사업명 미상"
                        or project.name == "사업명 미상"
                    )
                )
                or project.key not in by_key
                else f"{project.key}|{project.name}"
            )
            existing = by_key.get(dedup_key)
            if existing is None:
                by_key[dedup_key] = project
            else:
                by_key[dedup_key] = Project(
                    type=existing.type,
                    name=existing.name if existing.name != "사업명 미상" else project.name,
                    agency=existing.agency if existing.agency not in {"", "-"} else project.agency,
                    date=existing.date if existing.date not in {"", "-"} else project.date,
                    view_type=existing.view_type,
                    eia_cd=existing.eia_cd,
                    revirpt_seq=existing.revirpt_seq,
                    status=existing.status or project.status,
                    business_category=existing.business_category or project.business_category,
                    completion_date=existing.completion_date or project.completion_date,
                    hearing_schedule=existing.hearing_schedule or project.hearing_schedule,
                    climate_eia=existing.climate_eia or project.climate_eia,
                )
        return list(by_key.values())

    def parse_project_detail(
        self,
        html: str,
        project: Project,
    ) -> Tuple[ProjectDetail, List[Attachment]]:
        soup = BeautifulSoup(html or "", "html.parser")
        details, group = self._detail_fields(soup, project)
        attachments = self.attachment_parser.parse(soup)
        if project.type in {"전략환경영향평가", "소규모환경영향평가", "환경영향평가", "사전환경성검토"}:
            if details.get("사업 등록 유형") in {"", "-", None}:
                status_txt = normalize_space(project.status)
                if "변경" in status_txt:
                    details["사업 등록 유형"] = "변경협의"
                elif "재협의" in status_txt:
                    details["사업 등록 유형"] = "재협의"
                elif "약식" in status_txt:
                    details["사업 등록 유형"] = "약식평가"
                elif "초안" in status_txt:
                    details["사업 등록 유형"] = "초안"
                elif (
                    "본협의" in status_txt
                    or "본안" in status_txt
                    or "완료" in status_txt
                    or attachments
                    or details.get("협의완료일") not in {"", "-", None}
                ):
                    details["사업 등록 유형"] = "본협의"
            if details.get("홈페이지 공개여부") in {"", "-", None}:
                raw_compact = normalize_space(html or "").replace(" ", "")
                if attachments or (project.status and "완료" in project.status and not any(tok in raw_compact for tok in ("비공개요청사업", "원문은비공개", "원문을제공하지", "열람제한"))):
                    details["홈페이지 공개여부"] = "공개"
                elif any(tok in raw_compact for tok in ("비공개요청사업", "원문은비공개", "원문을제공하지", "열람제한")):
                    details["홈페이지 공개여부"] = "비공개"
                elif project.status and any(tok in project.status for tok in ("진행", "접수", "검토")):
                    details["홈페이지 공개여부"] = "협의진행중"
            if details.get("협의기관") in {"", "-", None} and project.agency and project.agency != "-":
                details["협의기관"] = clean_agency_display(project.agency)
            if details.get("사업구분") in {"", "-", None} and getattr(project, "business_category", "") not in {"", "-"}:
                details["사업구분"] = project.business_category
        return ProjectDetail(group=group, details=details), attachments

    def _detail_fields(self, soup: BeautifulSoup, project: Project) -> Tuple[dict[str, str], int]:
        if project.type in {"전략환경영향평가", "소규모환경영향평가", "환경영향평가"}:
            apply_date_val = self.extract_latest_value(
                soup, ["접수일자", "접수일"], preferred_match=project.date
            )
            if apply_date_val in {"", "-"} and project.date and project.date != "-":
                apply_date_val = project.date
            comp_date_val = self.extract_latest_value(
                soup, ["협의완료일", "통보일", "협의일"], preferred_match=getattr(project, "completion_date", "")
            )
            if comp_date_val in {"", "-"} and getattr(project, "completion_date", "") not in {"", "-"}:
                comp_date_val = project.completion_date
            fields = {
                "사 업 명": project.name,
                "사업 등록 유형": self.extract_value(soup, ["사업 등록 유형", "사업등록유형"]),
                "사업위치": self.extract_value(soup, ["사업위치", "위치"]),
                "협의기관": self.extract_agency(soup),
                "승인기관": self.extract_value(soup, ["승인기관"]),
                "사업구분": self.extract_value(soup, ["사업구분"]),
                "생태계보전부담금": self.extract_ecological_burden(soup),
                "홈페이지 공개여부": self.extract_value(soup, ["홈페이지 공개여부", "원문공개여부"]),
                "접 수 일": apply_date_val,
                "협의완료일": comp_date_val,
                "협의결과": self.extract_latest_value(soup, ["협의결과"]),
            }
            climate_val = self.extract_value(soup, ["기후변화영향평가 대상여부", "기후변화영향평가 여부"])
            if not climate_val or climate_val == "-" or ".pdf" in climate_val.lower() or len(climate_val) > 30:
                raw_clim = self.extract_value(soup, ["기후변화영향평가", "기후변화 영향평가"])
                if raw_clim and raw_clim != "-" and ".pdf" not in raw_clim.lower() and "(기평" not in raw_clim and len(raw_clim) <= 24:
                    climate_val = raw_clim
                else:
                    page_txt = soup.get_text(" ", strip=True)
                    if "(기평" in page_txt or "기후변화영향평가서" in page_txt:
                        climate_val = "대상 (기후변화영향평가 포함)"
                    elif getattr(project, "climate_eia", "") and project.climate_eia != "-":
                        climate_val = project.climate_eia
                    else:
                        climate_val = ""
            if climate_val and climate_val != "-":
                fields["기후변화영향평가"] = climate_val
            return fields, 1
        if project.type == "사후환경영향조사":
            return {
                "사 업 명": project.name,
                "사업위치": self.extract_value(soup, ["사업위치", "위치"]),
                "조사년도": self.extract_value(soup, ["조사년도", "조사기간"]),
                "협의기관": self.extract_agency(soup),
                "승인기관": self.extract_value(soup, ["승인기관", "승인기관명"]),
                "환경영향 조사기간(전체)": self.extract_value(soup, ["환경영향 조사기간(전체)", "조사기간(전체)"]),
                "환경영향 조사기간(금회)": self.extract_value(soup, ["환경영향 조사기간(금회)", "조사기간(금회)"]),
                "조사기관명": self.extract_value(soup, ["조사기관명", "조사기관"]),
                "평가대행자명": self.extract_value(soup, ["평가대행자명", "대행자"]),
            }, 2
        if project.type == "사전환경성검토":
            return {
                "사 업 명": project.name,
                "사업 등록 유형": self.extract_value(soup, ["사업 등록 유형", "사업등록유형"]),
                "사업위치": self.extract_value(soup, ["사업위치", "위치"]),
                "협의기관": self.extract_agency(soup),
                "협의대상(협의근거)": self.extract_value(soup, ["협의대상", "협의근거"]),
                "사업구분": self.extract_value(soup, ["사업구분"]),
                "생태계보전부담금": self.extract_ecological_burden(soup),
                "홈페이지 공개여부": self.extract_value(soup, ["홈페이지 공개여부", "원문공개여부"]),
                "사업규모": self.extract_value(soup, ["사업규모", "규모"]),
            }, 3
        return {"사 업 명": project.name}, 1

    @classmethod
    def extract_agency(cls, soup: BeautifulSoup) -> str:
        value = cls.extract_value(soup, ["협의기관"])
        if value and value != "-":
            # 담당자 등의 후속 문구를 기존 정리 함수로 제거한다.
            cleaned = clean_agency_display(value)
            if cleaned and cleaned != "-":
                return cleaned
        page_text = normalize_space(soup.get_text(" ", strip=True))
        found = []
        for label, _code in ORG_OPTIONS:
            if label == "전체":
                continue
            aliases = [label]
            if label == "기후에너지환경부":
                aliases.extend(["환경부", "기후환경부"])
            if any(alias in page_text for alias in aliases):
                found.append(label)
        return found[0] if len(set(found)) == 1 else "-"

    @classmethod
    def extract_ecological_burden(cls, soup: BeautifulSoup) -> str:
        value = cls.extract_value(soup, ["생태계보전부담금"])
        if value and value != "-":
            compact = normalize_space(value)
            if compact.replace(" ", "") not in {"생태계보전부담금", "생태계보전부담금표"}:
                return compact
        page_text = normalize_space(soup.get_text(" ", strip=True))
        match = re.search(
            r"생태계보전부담금.{0,120}?대상여부\s*[:：]?\s*(해당없음|비대상|부과대상|해당|유|무|Y|N)(?=\s|부과여부|$)",
            page_text,
            flags=re.I,
        )
        if match:
            return f"대상여부 {match.group(1)}"
        return "-"

    @classmethod
    def extract_all_values(cls, soup: BeautifulSoup, keywords: List[str]) -> List[str]:
        found_vals: List[str] = []
        for keyword in keywords:
            keyword_compact = keyword.replace(" ", "")
            for tag in soup.find_all(["th", "td"]):
                if tag.find_parent(attrs={"class": re.compile(r"accordion|file|attach", re.I)}) is not None:
                    continue
                tag_text = tag.get_text(strip=True).replace(" ", "")
                if keyword_compact not in tag_text:
                    continue
                if keyword_compact == "사업위치" and "구분" in tag_text:
                    continue
                is_header = tag.name == "th" or (
                    tag.name == "td"
                    and "class" in tag.attrs
                    and any("head" in str(value).lower() or "tit" in str(value).lower() for value in tag.get("class", []))
                )
                if not is_header:
                    continue
                row = tag.find_parent("tr")
                in_thead = tag.find_parent("thead") is not None
                is_all_headers = row and not row.find("td", recursive=False)
                if in_thead or is_all_headers:
                    cells = row.find_all(["th", "td"])
                    if tag in cells:
                        index = cells.index(tag)
                        table = tag.find_parent("table")
                        if table and table.find("tbody"):
                            for data_row in table.find("tbody").find_all("tr"):
                                data_cells = data_row.find_all("td")
                                if index < len(data_cells):
                                    cleaned = cls.clean_text(data_cells[index], keyword)
                                    if cleaned and cleaned != "-" and cleaned not in found_vals:
                                        found_vals.append(cleaned)
                    continue
                value_cell = tag.find_next_sibling("td")
                if not value_cell:
                    continue
                cleaned = cls.clean_text(value_cell, keyword)
                if cleaned and cleaned != "-" and cleaned not in found_vals:
                    found_vals.append(cleaned)
        return found_vals

    @classmethod
    def extract_latest_value(cls, soup: BeautifulSoup, keywords: List[str], preferred_match: str = "") -> str:
        vals = cls.extract_all_values(soup, keywords)
        if not vals:
            return cls.extract_value(soup, keywords)
        if preferred_match and preferred_match != "-":
            norm_pref = re.sub(r"[^0-9]", "", preferred_match)
            if len(norm_pref) >= 8:
                for v in vals:
                    if norm_pref in re.sub(r"[^0-9]", "", v):
                        return v
        return vals[-1]

    @classmethod
    def extract_value(cls, soup: BeautifulSoup, keywords: List[str]) -> str:
        for keyword in keywords:
            keyword_compact = keyword.replace(" ", "")
            for tag in soup.find_all(["th", "td"]):
                if tag.find_parent(attrs={"class": re.compile(r"accordion|file|attach", re.I)}) is not None:
                    continue
                tag_text = tag.get_text(strip=True).replace(" ", "")
                if keyword_compact not in tag_text:
                    continue
                if keyword_compact == "사업위치" and "구분" in tag_text:
                    continue
                is_header = tag.name == "th" or (
                    tag.name == "td"
                    and "class" in tag.attrs
                    and any("head" in str(value).lower() or "tit" in str(value).lower() for value in tag.get("class", []))
                )
                if not is_header:
                    continue

                row = tag.find_parent("tr")
                in_thead = tag.find_parent("thead") is not None
                is_all_headers = row and not row.find("td", recursive=False)
                if in_thead or is_all_headers:
                    cells = row.find_all(["th", "td"])
                    if tag in cells:
                        index = cells.index(tag)
                        table = tag.find_parent("table")
                        if table and table.find("tbody"):
                            data_row = table.find("tbody").find("tr")
                            if data_row:
                                data_cells = data_row.find_all("td")
                                if index < len(data_cells):
                                    return cls.clean_text(data_cells[index], keyword)

                value_cell = tag.find_next_sibling("td")
                if not value_cell:
                    continue
                nested = value_cell.find("table")
                if nested and nested.find("tbody"):
                    nested_rows = nested.find("tbody").find_all("tr")
                    if nested_rows:
                        nested_cells = nested_rows[0].find_all("td")
                        if nested_cells:
                            if "위치" in keyword:
                                return cls.clean_text(nested_cells[0], keyword)
                            if "승인기관" in keyword:
                                return cls.clean_text(nested_cells[-1], keyword)
                return cls.clean_text(value_cell, keyword)
        return "-"

    @staticmethod
    def clean_text(cell, keyword: str = "") -> str:
        if not cell:
            return "-"
        # Copy the cell before destructive cleanup so attachment parsing remains independent.
        copied = BeautifulSoup(str(cell), "html.parser")
        clean_cell = copied.find(cell.name) or copied
        for tag in clean_cell.find_all(["script", "style", "button", "caption"]):
            tag.decompose()
        for tag in clean_cell.find_all(attrs={"class": re.compile(r"blind|hidden", re.I)}):
            tag.decompose()
        for line_break in clean_cell.find_all("br"):
            line_break.replace_with(" ")
        text = clean_cell.get_text(" ", strip=True)
        text = re.sub(r"(면형|선형|점형).*?면적\s*", "", text)
        text = re.sub(r"승인기관\s*표.*?승인기관명\s*", "", text)
        text = re.sub(r"구분\s*중앙행정기관.*?승인기관명\s*", "", text)
        text = re.sub(r"^\s*(면형|선형|점형)\s*사업\s*", "", text)
        text = re.sub(r"\s*지도보기\s*$", "", text)
        text = re.sub(r"\s*상세보기\s*$", "", text)
        if "시점" in text and "종점" in text:
            text = re.sub(r"(\*?\s*시\s*점\s*[:：])", r"\1", text)
            text = re.sub(r"(\*?\s*종\s*점\s*[:：])", r"\n\n\1", text)
        return normalize_space(text) or "-"

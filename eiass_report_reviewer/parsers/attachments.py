# -*- coding: utf-8 -*-
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, List, Optional, Set

from bs4 import BeautifulSoup
from bs4.element import Tag

from ..models import Attachment
from ..utils import canonicalize_original_document_stage, decode_filename_text, is_unhelpful_filename, normalize_space


class FileSequenceParser:
    """Extract EIASS FILE_SEQ values from old and current markup variants."""

    PATTERNS = [
        re.compile(r"FILE_SEQ\s*[=:]\s*['\"]?(\d+)['\"]?", re.I),
        re.compile(r"file_seq\s*[=:]\s*['\"]?(\d+)['\"]?", re.I),
        re.compile(r"fileSeq\s*[=:]\s*['\"]?(\d+)['\"]?", re.I),
        re.compile(r"(?:downloadFile(?:ByFileSeq)?|fileDown|FileDown|generalView|generalDown)\.do\?[^'\"\s>]*(?:FILE_SEQ|fileSeq|file_seq|seq)=(\d+)", re.I),
        re.compile(r"generalView\s*\(\s*['\"]?(\d+)['\"]?", re.I),
        re.compile(r"generalDown\s*\(\s*['\"]?(\d+)['\"]?", re.I),
        re.compile(r"viewFile\s*\(\s*['\"]?(\d+)['\"]?", re.I),
        re.compile(r"pdfView\s*\(\s*['\"]?(\d+)['\"]?", re.I),
        re.compile(r"fn_egov_downFile\s*\(\s*['\"]?(\d+)['\"]?", re.I),
        re.compile(r"(?:[a-zA-Z0-9_]*)(?:generalview|generaldown|commonview|commondown|down|download|filedown|downfile|fdown|getfile|atchfile|fn_file|fileview|viewfile|pdfview|openfile|showfile|preview|viewer|docview|streamview|synap|openpdf)\w*\s*\(\s*['\"]?(\d+)['\"]?", re.I),
        re.compile(r"(?:[a-zA-Z0-9_]*)(?:generalview|generaldown|commonview|commondown|down|download|filedown|downfile|fdown|getfile|atchfile|fn_file|fileview|viewfile|pdfview|openfile|showfile|preview|viewer|docview|streamview|synap|openpdf)\w*\s*\(\s*['\"][^'\"0-9][^'\"]*['\"]\s*,\s*['\"]?(\d+)['\"]?", re.I),
        re.compile(r"(?:[a-zA-Z0-9_]*)(?:generalview|generaldown|commonview|commondown|down|download|filedown|downfile|fdown|getfile|atchfile|fn_file|fileview|viewfile|pdfview|openfile|showfile|preview|viewer|docview|streamview|synap|openpdf)\w*\s*\(\s*['\"][^'\"0-9][^'\"]*['\"]\s*,\s*['\"][^'\"]*['\"]\s*,\s*['\"]?(\d+)['\"]?", re.I),
        re.compile(r"(?:fn[_-]?)?(?:file[_-]?)?(?:down|download|filedown|generalview|generaldown)\w*\s*\(\s*['\"]?(\d+)['\"]?", re.I),
        re.compile(r"(?:open|show|view|general)\w*(?:file|pdf|doc|viewer|view)\w*\s*\(\s*['\"]?(\d+)['\"]?", re.I),
    ]

    @classmethod
    def parse_all(cls, source: str, link_text: str = "") -> List[str]:
        source = source or ""
        link_text = link_text or ""
        values: List[str] = []
        for pattern in cls.PATTERNS:
            for match in pattern.finditer(source):
                value = match.group(1)
                if value not in values:
                    values.append(value)
        return values

    @classmethod
    def parse(cls, source: str, link_text: str = "") -> Optional[str]:
        values = cls.parse_all(source, link_text)
        return values[0] if values else None


class AttachmentFactory:
    EXTENSION_RE = re.compile(r"\b(pdf|hwp|hwpx|zip|docx?|xlsx?|pptx?)\b", flags=re.I)
    SIZE_RE = re.compile(r"^\s*[\d,.]+\s*(?:bytes?|kb|mb|gb)\s*$", re.I)
    DATE_RE = re.compile(r"^\s*\d{4}[-./]\d{1,2}[-./]\d{1,2}\s*$")
    GENERIC_LABELS = {
        "다운로드", "원문", "보기", "열기", "파일", "첨부", "첨부문서", "미리보기",
        "download", "view", "open", "file", "pdf",
    }

    @classmethod
    def _element_source(cls, element: Tag) -> str:
        attrs = (
            "href", "onclick", "data-file-seq", "data-fileseq", "data-file_seq", "data-seq",
            "data-download", "data-url", "data-href", "data-file-name", "data-filename",
            "data-name", "value",
        )
        return " ".join(str(element.get(name, "")) for name in attrs if element.get(name, ""))

    @classmethod
    def _candidate_title(cls, value: str) -> str:
        value = decode_filename_text(normalize_space(value))
        if not value:
            return ""
        value = re.sub(r"^[▪•■●▶▷◆◇\-*]+\s*", "", value).strip()
        value = re.sub(r"\s*[\(\[]\s*[\d,.]+\s*(?:bytes?|b|kb|mb|gb)\s*[\)\]]\s*$", "", value, flags=re.I).strip()
        value = re.sub(r"(?:\s*[-:]?\s*\[?(?:다운로드|미리보기|보기|원문|파일다운로드)\]?)+\s*$", "", value).strip()
        if not value:
            return ""
        compact = value.casefold().strip(" .:-")
        if compact in cls.GENERIC_LABELS or cls.SIZE_RE.match(value) or cls.DATE_RE.match(value):
            return ""
        return value

    @classmethod
    def _title_from_context(cls, element: Tag, seq: str) -> str:
        candidates: List[str] = []

        element_text = cls._candidate_title(element.get_text(" ", strip=True))
        if element_text:
            candidates.append(element_text)
        else:
            # Inspect preceding or following sibling text on the same line (between <br> boundaries)
            sib_parts: List[str] = []
            for sib in element.previous_siblings:
                sib_name = getattr(sib, "name", None)
                if sib_name in {"br", "a", "button", "hr", "table", "tr", "li", "p", "div"}:
                    break
                sib_txt = sib.get_text(" ", strip=True) if hasattr(sib, "get_text") else str(sib).strip()
                if sib_txt:
                    sib_parts.append(sib_txt)
            if sib_parts:
                line_cand = cls._candidate_title(" ".join(reversed(sib_parts)))
                if line_cand:
                    candidates.append(line_cand)
            else:
                next_parts: List[str] = []
                for sib in element.next_siblings:
                    sib_name = getattr(sib, "name", None)
                    if sib_name in {"br", "a", "button", "hr", "table", "tr", "li", "p", "div"}:
                        break
                    sib_txt = sib.get_text(" ", strip=True) if hasattr(sib, "get_text") else str(sib).strip()
                    if sib_txt:
                        next_parts.append(sib_txt)
                if next_parts:
                    next_cand = cls._candidate_title(" ".join(next_parts))
                    if next_cand:
                        candidates.append(next_cand)

        src_raw = cls._element_source(element)
        for m_arg_fn in re.finditer(r"['\"]([^'\"]+\.(?:pdf|hwp|hwpx|zip|docx?|xlsx?|pptx?))['\"]", src_raw, flags=re.I):
            cand_arg = cls._candidate_title(m_arg_fn.group(1))
            if cand_arg:
                candidates.append(cand_arg)

        for attr in (
            "download", "title", "aria-label", "data-file-name", "data-filename",
            "data-name", "value",
        ):
            candidate = cls._candidate_title(str(element.get(attr, "")))
            if candidate:
                candidates.append(candidate)

        image = element.find("img")
        if image:
            for attr in ("alt", "title"):
                candidate = cls._candidate_title(str(image.get(attr, "")))
                if candidate:
                    candidates.append(candidate)

        row = element.find_parent("tr")
        if row:
            for cell in row.find_all("td", recursive=False):
                if len(cell.find_all(["a", "button"])) > 1:
                    continue
                candidate = cls._candidate_title(cell.get_text(" ", strip=True))
                if candidate:
                    candidates.append(candidate)

        container = element.find_parent(["li", "div", "p"])
        if container and len(container.find_all(["a", "button"])) <= 2:
            for node in container.find_all(["span", "strong", "em", "p"], recursive=True):
                candidate = cls._candidate_title(node.get_text(" ", strip=True))
                if candidate:
                    candidates.append(candidate)

        # Prefer a candidate that looks like a real filename, then the longest useful text.
        for candidate in candidates:
            if Path(candidate).suffix.lower() in {
                ".pdf", ".hwp", ".hwpx", ".zip", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
            }:
                return candidate
        useful = [candidate for candidate in candidates if not is_unhelpful_filename(candidate)]
        if useful:
            return max(useful, key=len)
        return f"FILE_SEQ_{seq}"

    @classmethod
    def from_element(cls, element: Tag, category: str = "첨부문서") -> Optional[Attachment]:
        source = cls._element_source(element)
        direct_sequence = str(
            element.get("data-file-seq", "")
            or element.get("data-fileseq", "")
            or element.get("data-file_seq", "")
            or element.get("data-seq", "")
        ).strip()
        element_text = normalize_space(element.get_text(" ", strip=True))
        seq = direct_sequence if direct_sequence.isdigit() else FileSequenceParser.parse(source, element_text)
        if not seq:
            return None

        title = cls._title_from_context(element, seq)
        ext_guess = Path(title).suffix.lower()
        if not ext_guess:
            match = cls.EXTENSION_RE.search(title)
            if match:
                ext_guess = f".{match.group(1).lower()}"
        preview_guess = ext_guess == ".pdf"
        canonical_category = canonicalize_original_document_stage(category)
        return Attachment(
            seq=seq,
            category=canonical_category or category or "첨부문서",
            title=title,
            ext_guess=ext_guess,
            preview_guess=preview_guess,
            source_href=source,
        )

    # Backward-compatible name used by older tests/imports.
    from_link = from_element


class AccordionAttachmentParser:
    def parse(self, soup: BeautifulSoup, seen: Set[str]) -> List[Attachment]:
        attachments: List[Attachment] = []
        accordion_lists = soup.find_all("ul", class_=re.compile(r"accordion_list"))
        for unordered_list in accordion_lists:
            for list_item in unordered_list.find_all("li", recursive=False):
                raw_category = self._category(list_item)
                compact_category = re.sub(r"[\s_\-·ㆍ]+", "", raw_category)
                # EIASS accordion headings use the short labels '평가서', '보고서' and
                # '보완'. In this structural context they are document stages,
                # unlike generic table-row labels with the same text.
                if compact_category in {"평가서", "보고서", "본안보고서", "평가서원문", "보고서원문"}:
                    category = "본안"
                elif compact_category in {"보완", "보완서", "보완보고서", "보완원문"}:
                    category = "보완"
                elif compact_category in {"초안", "초안서", "초안보고서", "초안원문"}:
                    category = "초안"
                else:
                    category = canonicalize_original_document_stage(raw_category)
                # 작성자정보·초안공람·결정내용공개·주민의견수렴은 원문 평가서가 아니다.
                if not category:
                    continue
                content = list_item.find("div", class_="accordion_cont") or list_item
                for element in content.select(
                    "a, button[onclick], input[onclick], span[onclick], "
                    "[data-file-seq], [data-fileseq], [data-file_seq], [data-download], [data-url]"
                ):
                    attachment = AttachmentFactory.from_element(element, category)
                    if not attachment or attachment.seq in seen:
                        continue
                    seen.add(attachment.seq)
                    attachments.append(attachment)
        return attachments

    @staticmethod
    def _category(list_item: Tag) -> str:
        head = (
            list_item.find(["h4", "h3", "h5"], class_=re.compile(r"title|tit", re.I))
            or list_item.find(["h4", "h3", "h5"])
        )
        if not head:
            return "첨부문서"
        text = re.sub(r"^[■\s]+", "", head.get_text(" ", strip=True))
        text = text.replace("원문정보", "").strip()
        return text or "첨부문서"


class GenericElementAttachmentParser:
    """Legacy original-document parser with strict stage scoping."""

    SELECTOR = (
        "a, button[onclick], input[onclick], span[onclick], "
        "[data-file-seq], [data-fileseq], [data-file_seq], [data-download], [data-url]"
    )
    SECTION_BOUNDARIES = (
        "평가서작성자정보", "작성자정보", "협의진행현황", "초안공람",
        "결정내용공개", "주민의견수렴", "주민의견수렴결과", "상세정보",
    )

    def parse(self, soup: BeautifulSoup, seen: Set[str]) -> List[Attachment]:
        attachments: List[Attachment] = []
        for element in soup.select(self.SELECTOR):
            category = self._find_category(element)
            if not category:
                continue
            attachment = AttachmentFactory.from_element(element, category)
            if not attachment or attachment.seq in seen:
                continue
            seen.add(attachment.seq)
            attachments.append(attachment)
        return attachments

    @classmethod
    def _find_category(cls, element: Tag) -> str:
        # Nearest structural heading wins.
        for ancestor in element.parents:
            if not isinstance(ancestor, Tag):
                continue
            if ancestor.name not in {"li", "section", "article", "div"}:
                continue
            headings = ancestor.find_all(["h2", "h3", "h4", "h5", "h6"], recursive=False)
            for heading in reversed(headings):
                stage = canonicalize_original_document_stage(heading.get_text(" ", strip=True))
                if stage:
                    return stage
            if ancestor.name in {"section", "article"}:
                break

        row = element.find_parent("tr")
        row_th_compact = ""
        if row:
            for cell in row.find_all(["th", "td"], recursive=False):
                if element is cell or element in cell.descendants:
                    continue
                c_txt = re.sub(r"^[\s*＊▪▫•■□●▶▷◆◇\"\']+|[\s:：\"\']+$", "", normalize_space(cell.get_text(" ", strip=True)))
                c_comp = re.sub(r"[\s_\-·ㆍ]+", "", c_txt)
                if c_comp:
                    row_th_compact = c_comp
                    break
        choan_report_ths = {
            "전략환경영향평가서", "환경영향평가서", "기후변화영향평가서", "기후환경영향평가서",
            "초안파일", "평가서초안", "초안원문", "초안요약서", "초안공람파일",
        }

        for heading in element.find_all_previous(["h2", "h3", "h4", "h5", "h6"], limit=16):
            text = normalize_space(heading.get_text(" ", strip=True))
            stage = canonicalize_original_document_stage(text)
            if stage:
                return stage
            compact = text.replace(" ", "")
            if "초안공람" in compact and row_th_compact in choan_report_ths:
                return "초안"
            if any(boundary in compact for boundary in cls.SECTION_BOUNDARIES):
                return ""
            if compact in {"평가서", "보고서", "평가서원문", "보고서원문"}:
                return "본안"
            if compact in {"보완", "보완서", "보완원문"}:
                return "보완"

        if row:
            table = row.find_parent("table")
            if table:
                caption = table.find("caption")
                if caption:
                    cap_txt = caption.get_text(" ", strip=True)
                    stage = canonicalize_original_document_stage(cap_txt)
                    if stage:
                        return stage
                    if "초안공람" in cap_txt.replace(" ", "") and row_th_compact in choan_report_ths:
                        return "초안"
                previous_heading = table.find_previous(["h2", "h3", "h4", "h5", "h6"])
                if previous_heading:
                    prev_txt = normalize_space(previous_heading.get_text(" ", strip=True))
                    prev_compact = prev_txt.replace(" ", "")
                    if "초안공람" in prev_compact and row_th_compact in choan_report_ths:
                        return "초안"
                    if any(boundary in prev_compact for boundary in cls.SECTION_BOUNDARIES):
                        return ""
                    stage = canonicalize_original_document_stage(prev_txt)
                    if stage:
                        return stage
            for cell in row.find_all(["th", "td"], recursive=False):
                if element is cell or element in cell.descendants:
                    continue
                cell_txt = normalize_space(cell.get_text(" ", strip=True))
                stage = canonicalize_original_document_stage(cell_txt)
                if stage:
                    return stage
                cell_compact = re.sub(r"[\s_\-·ㆍ*＊\"\']+", "", cell_txt)
                if cell_compact in choan_report_ths:
                    return "초안"
                if cell_compact in {"평가서", "보고서"}:
                    return "본안"
                if cell_compact in {"보완", "보완서"}:
                    return "보완"
        return ""


# Backward-compatible class name.
GenericLinkAttachmentParser = GenericElementAttachmentParser


class RowMarkerAttachmentParser:
    """Recover files whose sequence is stored only in a row-level script or markup."""

    def parse(self, soup: BeautifulSoup, seen: Set[str]) -> List[Attachment]:
        attachments: List[Attachment] = []
        for container in soup.find_all(["tr", "li"]):
            source = str(container)
            compact = source.casefold()
            if not any(token in compact for token in ("file_seq", "fileseq", "download", "filedown", "generalview", "generaldown", "원문", "첨부")):
                continue
            seqs = FileSequenceParser.parse_all(source, container.get_text(" ", strip=True))
            if not seqs:
                continue
            title = self._container_title(container)
            category = canonicalize_original_document_stage(self._container_category(container))
            if not category:
                continue
            for seq in seqs:
                if seq in seen:
                    continue
                seen.add(seq)
                ext_guess = Path(title).suffix.lower()
                attachments.append(
                    Attachment(
                        seq=seq,
                        category=category,
                        title=title or f"FILE_SEQ_{seq}",
                        ext_guess=ext_guess,
                        preview_guess=ext_guess == ".pdf",
                        source_href=source,
                    )
                )
        return attachments

    @staticmethod
    def _container_title(container: Tag) -> str:
        candidates: List[str] = []
        for cell in container.find_all(["th", "td"], recursive=False):
            candidate = AttachmentFactory._candidate_title(cell.get_text(" ", strip=True))
            if candidate:
                candidates.append(candidate)
        if not candidates:
            candidate = AttachmentFactory._candidate_title(container.get_text(" ", strip=True))
            if candidate:
                candidates.append(candidate)
        for candidate in candidates:
            if Path(candidate).suffix:
                return candidate
        return max(candidates, key=len) if candidates else ""

    @staticmethod
    def _container_category(container: Tag) -> str:
        for head in container.find_all_previous(["h2", "h3", "h4", "h5", "h6"], limit=12):
            text = normalize_space(head.get_text(" ", strip=True)).replace("원문정보", "").strip()
            stage = canonicalize_original_document_stage(text)
            if stage:
                return stage
            compact = text.replace(" ", "")
            if any(token in compact for token in ("주민의견수렴", "결정내용공개", "초안공람", "작성자정보")):
                return ""
        return ""



class CompositeAttachmentParser:
    """Run stable/specific strategies first, then broad fallbacks."""

    def __init__(self, strategies: Optional[Iterable[object]] = None) -> None:
        self.strategies = list(strategies or [
            AccordionAttachmentParser(),
            GenericElementAttachmentParser(),
            RowMarkerAttachmentParser(),
        ])

    def parse(self, soup: BeautifulSoup) -> List[Attachment]:
        seen: Set[str] = set()
        attachments: List[Attachment] = []
        for strategy in self.strategies:
            attachments.extend(strategy.parse(soup, seen))
        return [
            attachment for attachment in attachments
            if canonicalize_original_document_stage(attachment.category)
        ]

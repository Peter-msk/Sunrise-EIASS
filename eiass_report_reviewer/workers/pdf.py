# -*- coding: utf-8 -*-
from __future__ import annotations

import io
import re
import unicodedata
from pathlib import Path
from typing import List, Optional

try:
    import pymupdf as fitz
except ImportError:
    fitz = None

try:
    from PyQt5.QtCore import pyqtSignal
except ImportError:
    class _StubBoundSignal:
        def __init__(self):
            self._slots = []
        def connect(self, slot):
            self._slots.append(slot)
        def emit(self, *args):
            for slot in list(self._slots):
                slot(*args)
    class pyqtSignal:
        def __init__(self, *args, **kwargs):
            self._name = ""
        def __set_name__(self, owner, name):
            self._name = f"_sig_{name}"
        def __get__(self, instance, owner=None):
            if instance is None:
                return self
            sig = getattr(instance, self._name, None)
            if sig is None:
                sig = _StubBoundSignal()
                setattr(instance, self._name, sig)
            return sig

from ..client import EIASSClient
from ..exceptions import EIASSDownloadError
from ..models import Attachment, EIASSConfig
from .base import CancellableWorker


def _search_term_variants(search_term: str) -> list[str]:
    """Return NFC/NFD/NFKC variants for reliable Korean and fullwidth PDF text search."""
    term = (search_term or "").strip()
    if not term:
        return []
    variants: list[str] = []
    for form in ("NFC", "NFKC", "NFD", "NFKD"):
        normalized = unicodedata.normalize(form, term).strip()
        if normalized and normalized not in variants:
            variants.append(normalized)
    if term not in variants:
        variants.insert(0, term)
    return variants


def _search_page_rects(page, search_term: str) -> list:
    """Find highlight rectangles on a page across Unicode normalization variants."""
    variants = _search_term_variants(search_term)
    if not variants:
        return []
    rects: list = []
    seen_coords: set[tuple[int, int, int, int]] = set()
    for variant in variants:
        try:
            found = page.search_for(variant) or []
        except Exception:
            found = []
        for rect in found:
            key = (
                int(round(float(getattr(rect, "x0", 0.0)) * 2)),
                int(round(float(getattr(rect, "y0", 0.0)) * 2)),
                int(round(float(getattr(rect, "x1", 0.0)) * 2)),
                int(round(float(getattr(rect, "y1", 0.0)) * 2)),
            )
            if key not in seen_coords:
                seen_coords.add(key)
                rects.append(rect)
        if rects:
            break
    return rects


def _count_text_hits(raw_text: str, search_term: str) -> int:
    if not raw_text or not search_term:
        return 0
    norm_query = unicodedata.normalize("NFKC", search_term).casefold().strip()
    if not norm_query:
        return 0
    norm_text = unicodedata.normalize("NFKC", raw_text).casefold()
    count = norm_text.count(norm_query)
    if count == 0:
        compact_query = re.sub(r"\s+", "", norm_query)
        if compact_query and len(compact_query) >= 2:
            compact_text = re.sub(r"\s+", "", norm_text)
            count = compact_text.count(compact_query)
    return count


class PreviewWorker(CancellableWorker):
    """Download and render one PDF page or one fixed two-page spread."""

    # seq, png, temp_path, current_page, total_pages, current_spread_search_hits
    finished_ok = pyqtSignal(str, bytes, str, int, int, int)
    failed = pyqtSignal(str, str)

    def __init__(
        self,
        attachment: Attachment,
        config: EIASSConfig,
        target_width: int,
        target_height: int,
        page_num: int = 0,
        cached_path: Optional[str] = None,
        fit_mode: str = "page",
        zoom_percent: int = 100,
        rotation: int = 0,
        search_term: str = "",
        spread_pages: int = 1,
    ):
        super().__init__()
        self.attachment = attachment
        self.config = config
        self.target_width = max(250, int(target_width))
        self.target_height = max(250, int(target_height))
        self.page_num = max(0, int(page_num))
        self.cached_path = cached_path
        self.fit_mode = fit_mode if fit_mode in {"page", "width", "zoom"} else "page"
        self.zoom_percent = max(20, min(600, int(zoom_percent)))
        self.rotation = int(rotation) % 360
        self.search_term = search_term.strip()
        self.spread_pages = 2 if int(spread_pages) == 2 else 1

    @staticmethod
    def spread_page_numbers(page_num: int, total_pages: int, spread_pages: int) -> list[int]:
        """Return fixed spread pages: 1-2, 3-4, 5-6; never 1-2, 2-3."""
        if total_pages <= 0:
            return []
        safe_page = max(0, min(int(page_num), total_pages - 1))
        if int(spread_pages) != 2:
            return [safe_page]
        spread_start = safe_page - (safe_page % 2)
        pages = [spread_start]
        if spread_start + 1 < total_pages:
            pages.append(spread_start + 1)
        return pages

    def _scale_for_pages(self, pages) -> float:
        dimensions: list[tuple[float, float]] = []
        for page in pages:
            width = max(float(page.rect.width), 1.0)
            height = max(float(page.rect.height), 1.0)
            if self.rotation in {90, 270}:
                width, height = height, width
            dimensions.append((width, height))

        gap = 14.0 if len(dimensions) > 1 else 0.0
        combined_width = sum(width for width, _ in dimensions) + gap
        combined_height = max(height for _, height in dimensions)

        if self.fit_mode == "zoom":
            return self.zoom_percent / 100.0
        if self.fit_mode == "width":
            return max(0.1, self.target_width / combined_width)
        return max(
            0.1,
            min(
                self.target_width / combined_width,
                self.target_height / combined_height,
            ),
        )

    @staticmethod
    def _combine_pixmaps(pixmaps) -> bytes:
        """Combine one or two rendered pages without requiring Qt GUI classes."""
        if not pixmaps:
            return b""
        try:
            from PIL import Image

            if len(pixmaps) == 1:
                pix = pixmaps[0]
                if pix.n == 3 and hasattr(pix, "samples"):
                    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    buf = io.BytesIO()
                    img.save(buf, format="PNG", compress_level=1)
                    return buf.getvalue()
                return pix.tobytes("png")

            gap = 14
            combined_width = sum(pixmap.width for pixmap in pixmaps) + gap * (len(pixmaps) - 1)
            combined_height = max(pixmap.height for pixmap in pixmaps)
            canvas_img = Image.new("RGB", (combined_width, combined_height), (255, 255, 255))
            x = 0
            for pixmap in pixmaps:
                y = max(0, (combined_height - pixmap.height) // 2)
                page_img = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                canvas_img.paste(page_img, (x, y))
                x += pixmap.width + gap
            buf = io.BytesIO()
            canvas_img.save(buf, format="PNG", compress_level=1)
            return buf.getvalue()
        except Exception:
            if len(pixmaps) == 1:
                return pixmaps[0].tobytes("png")
            gap = 14
            combined_width = sum(pixmap.width for pixmap in pixmaps) + gap * (len(pixmaps) - 1)
            combined_height = max(pixmap.height for pixmap in pixmaps)
            output = fitz.open()
            try:
                canvas = output.new_page(width=combined_width, height=combined_height)
                x = 0
                for pixmap in pixmaps:
                    y = max(0, (combined_height - pixmap.height) // 2)
                    rect = fitz.Rect(x, y, x + pixmap.width, y + pixmap.height)
                    canvas.insert_image(rect, stream=pixmap.tobytes("png"))
                    x += pixmap.width + gap
                return canvas.get_pixmap(matrix=fitz.Matrix(1, 1), alpha=False).tobytes("png")
            finally:
                output.close()

    def _render_with_pypdfium2(self, temp_path: str) -> tuple[bytes, int, int, int]:
        import pypdfium2 as pdfium
        from PIL import Image

        pdf = pdfium.PdfDocument(str(temp_path))
        try:
            total_pages = len(pdf)
            if total_pages <= 0:
                raise EIASSDownloadError("PDF 페이지가 없습니다.")
            page_numbers = self.spread_page_numbers(self.page_num, total_pages, self.spread_pages)
            safe_page = page_numbers[0]
            pil_images = []
            spread_hits = 0
            for pno in page_numbers:
                page = pdf[pno]
                w, h = page.get_size()
                scale = max(0.2, min(self.target_width / max(w, 1.0), self.target_height / max(h, 1.0)))
                if self.fit_mode == "zoom":
                    scale = self.zoom_percent / 100.0
                elif self.fit_mode == "width":
                    scale = max(0.2, self.target_width / max(w, 1.0))
                bitmap = page.render(scale=scale, rotation=self.rotation)
                pil_images.append(bitmap.to_pil().convert("RGB"))
                if self.search_term:
                    try:
                        textpage = page.get_textpage()
                        spread_hits += _count_text_hits(textpage.get_text_range(), self.search_term)
                    except Exception:
                        pass
            if len(pil_images) == 1:
                buf = io.BytesIO()
                pil_images[0].save(buf, format="PNG", compress_level=1)
                return buf.getvalue(), safe_page, total_pages, spread_hits
            gap = 14
            cw = sum(im.width for im in pil_images) + gap * (len(pil_images) - 1)
            ch = max(im.height for im in pil_images)
            canvas_img = Image.new("RGB", (cw, ch), (255, 255, 255))
            x = 0
            for im in pil_images:
                canvas_img.paste(im, (x, max(0, (ch - im.height) // 2)))
                x += im.width + gap
            buf = io.BytesIO()
            canvas_img.save(buf, format="PNG", compress_level=1)
            return buf.getvalue(), safe_page, total_pages, spread_hits
        finally:
            pdf.close()

    def run(self) -> None:
        temp_path = self.cached_path
        client = None
        owns_temp = False
        try:
            if not temp_path or not Path(temp_path).exists():
                fast_config = EIASSConfig(
                    timeout_connect=self.config.timeout_connect,
                    timeout_read=self.config.timeout_read,
                    retry_total=self.config.retry_total,
                    retry_backoff=self.config.retry_backoff,
                    request_max_in_flight=max(4, int(self.config.request_max_in_flight)),
                    request_min_interval_seconds=0.0,
                    max_preview_bytes=self.config.max_preview_bytes,
                )
                client = EIASSClient(fast_config)
                self._active_client = client
                if self.is_cancelled():
                    return
                try:
                    temp_path, header, _content_type, _content_disposition = client.download_seq_to_temp(
                        self.attachment.seq,
                        max_bytes=self.config.max_preview_bytes,
                        source_href=getattr(self.attachment, "source_href", "") or "",
                        source_page_url=getattr(self.attachment, "source_page_url", "") or "",
                        fallback_title=getattr(self.attachment, "title", "") or "",
                    )
                except TypeError:
                    temp_path, header, _content_type, _content_disposition = client.download_seq_to_temp(
                        self.attachment.seq,
                        max_bytes=self.config.max_preview_bytes,
                    )
                owns_temp = True
                if not header.startswith(b"%PDF"):
                    raise EIASSDownloadError("PDF 미리보기를 지원하지 않는 파일입니다.")

            if self.is_cancelled():
                return

            if fitz is None:
                png_bytes, safe_page, total_pages, spread_hits = self._render_with_pypdfium2(str(temp_path))
                if not self.is_cancelled():
                    self.finished_ok.emit(
                        self.attachment.seq,
                        png_bytes,
                        str(temp_path),
                        safe_page,
                        total_pages,
                        spread_hits,
                    )
                return

            document = fitz.open(str(temp_path))
            try:
                total_pages = document.page_count
                if total_pages <= 0:
                    raise EIASSDownloadError("PDF 페이지가 없습니다.")

                page_numbers = self.spread_page_numbers(
                    self.page_num,
                    total_pages,
                    self.spread_pages,
                )
                safe_page = page_numbers[0]
                pages = [document.load_page(page_number) for page_number in page_numbers]
                spread_hits = 0

                for page in pages:
                    hits = _search_page_rects(page, self.search_term) if self.search_term else []
                    spread_hits += len(hits)
                    for rect in hits:
                        annotation = page.add_highlight_annot(rect)
                        if annotation is not None:
                            annotation.update()

                scale = self._scale_for_pages(pages)
                matrix = fitz.Matrix(scale, scale).prerotate(self.rotation)
                pixmaps = [
                    page.get_pixmap(matrix=matrix, alpha=False, annots=True)
                    for page in pages
                ]
                png_bytes = self._combine_pixmaps(pixmaps)
                if self.is_cancelled():
                    return

                self.finished_ok.emit(
                    self.attachment.seq,
                    png_bytes,
                    str(temp_path),
                    safe_page,
                    total_pages,
                    spread_hits,
                )
            finally:
                document.close()
        except Exception as exc:
            if not self.is_cancelled():
                self.failed.emit(self.attachment.seq, str(exc))
            if temp_path and temp_path != self.cached_path:
                try:
                    Path(temp_path).unlink(missing_ok=True)
                except Exception:
                    pass
        finally:
            if self.is_cancelled() and owns_temp and temp_path:
                try:
                    Path(temp_path).unlink(missing_ok=True)
                except Exception:
                    pass
            self._active_client = None
            if client:
                client.close()


class PDFTextSearchWorker(CancellableWorker):
    finished_ok = pyqtSignal(str, object, int)
    failed = pyqtSignal(str, str)

    def __init__(self, seq: str, pdf_path: str, search_term: str):
        super().__init__()
        self.seq = seq
        self.pdf_path = str(pdf_path)
        self.search_term = search_term.strip()

    def run(self) -> None:
        try:
            if not self.search_term:
                self.finished_ok.emit(self.seq, [], 0)
                return
            pages: List[int] = []
            total_hits = 0
            if fitz is not None:
                document = fitz.open(self.pdf_path)
                try:
                    for page_no in range(document.page_count):
                        if self.is_cancelled():
                            return
                        page = document.load_page(page_no)
                        hits = _search_page_rects(page, self.search_term)
                        if hits:
                            pages.append(page_no)
                            total_hits += len(hits)
                            continue
                        if hasattr(page, "get_text"):
                            count = _count_text_hits(page.get_text("text") or "", self.search_term)
                            if count > 0:
                                pages.append(page_no)
                                total_hits += count
                finally:
                    document.close()
            else:
                try:
                    import pypdfium2 as pdfium
                    pdf = pdfium.PdfDocument(self.pdf_path)
                    try:
                        for page_no in range(len(pdf)):
                            if self.is_cancelled():
                                return
                            textpage = pdf[page_no].get_textpage()
                            count = _count_text_hits(textpage.get_text_range() or "", self.search_term)
                            if count > 0:
                                pages.append(page_no)
                                total_hits += count
                    finally:
                        pdf.close()
                except Exception:
                    from pypdf import PdfReader
                    reader = PdfReader(self.pdf_path)
                    for page_no, page in enumerate(reader.pages):
                        if self.is_cancelled():
                            return
                        count = _count_text_hits(page.extract_text() or "", self.search_term)
                        if count > 0:
                            pages.append(page_no)
                            total_hits += count
            if not self.is_cancelled():
                self.finished_ok.emit(self.seq, pages, total_hits)
        except Exception as exc:
            if not self.is_cancelled():
                self.failed.emit(self.seq, str(exc))

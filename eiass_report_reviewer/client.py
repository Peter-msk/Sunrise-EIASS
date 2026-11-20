# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import re
import tempfile
import threading
import time
import urllib.parse
import warnings
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter
from requests.exceptions import RequestException, SSLError, Timeout
from urllib3.exceptions import InsecureRequestWarning
from urllib3.util.retry import Retry

from .constants import (
    APP_VERSION, BASE_URL, DOWNLOAD_URL_TEMPLATE, ORGAN_CODE_TO_NAME, PUBLIC_DECISION_URLS,
    PUBLIC_DRAFT_URLS, PUBLIC_PROGRESS_URLS, REAL_TYPE_NAMES, SEARCH_API_URL, TYPE_MAPPING,
)
from .exceptions import EIASSDownloadError, EIASSNetworkError
from .html_guard import validate_detail_html, validate_search_html
from .logging_config import LOGGER
from .models import Attachment, EIASSConfig, Project, ProjectDetail, SearchOptions
from .parsers import DEFAULT_PARSER_REGISTRY, ParserAdapterRegistry
from .services.request_gate import get_eiass_request_gate
from .services.detail_cache import SHARED_DETAIL_CACHE
from .progress_status import (
    detail_project_status_filter_result, detail_project_status_text, detail_status_text,
    project_status_filter_result, server_request_options_for_status_filter,
    status_filter_is_active,
)
from .search_filters import (
    approv_fls_from_complete_fl, detail_matches_business_filter, list_matches_business_filter,
    detail_matches_climate_eia_filter, detail_matches_nrvr_filter,
    detail_matches_open_fl_filter, normalize_complete_fl_for_api,
    normalize_project_status, project_agency_filter_result,
    project_matches_wnch_filter, project_matches_year_range,
)
from .utils import (
    api_search_keywords, clean_agency_display, looks_like_html, normalize_project_search_text,
    decode_filename_text, normalize_space, parse_content_disposition_filename,
    project_name_matches_keyword,
)

class EIASSClient:
    def __init__(
        self,
        config: EIASSConfig,
        parser_registry: Optional[ParserAdapterRegistry] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ):
        self.config = config
        self.parser_registry = parser_registry or DEFAULT_PARSER_REGISTRY
        self._cancel_check = cancel_check
        self.session = requests.Session()
        self._warmed_up = False
        self._detail_warmed_types: set[str] = set()
        # One search can touch the same detail page more than once (scope check,
        # agency check, business-category check). Keep a bounded per-client cache so
        # those validation stages share one network response instead of creating an
        # N+1 duplicate-request chain.
        self._search_detail_cache: "OrderedDict[str, Tuple[ProjectDetail, List[Attachment]]]" = OrderedDict()
        self._search_detail_cache_lock = threading.RLock()
        self._validation_clients_lock = threading.RLock()
        self._active_validation_clients: set = set()
        self._request_gate = get_eiass_request_gate(
            config.request_max_in_flight,
            config.request_min_interval_seconds,
        )
        self._closed = False
        self._request_metrics: Dict[str, int] = {
            "http_requests": 0,
            "search_requests": 0,
            "detail_requests": 0,
            "warmup_requests": 0,
            "search_detail_cache_hits": 0,
            "search_detail_cache_misses": 0,
            "detail_validation_batches": 0,
            "detail_validation_parallel_requests": 0,
            "detail_validation_failures": 0,
            "detail_validation_elapsed_ms": 0,
            "request_gate_waits": 0,
            "request_gate_wait_elapsed_ms": 0,
            "business_list_values_used": 0,
            "business_detail_validations": 0,
            "business_unresolved_rejected": 0,
            "agency_server_filter_trusted": 0,
            "agency_detail_validations": 0,
            "agency_unresolved_rejected": 0,
            "http_429": 0,
            "http_5xx": 0,
            "network_failures": 0,
            "status_explicit_mismatch_rejected": 0,
            "status_detail_validations": 0,
            "status_detail_mismatch_rejected": 0,
            "status_unresolved_rejected": 0,
        }
        self._search_page_metrics: List[Dict[str, object]] = []
        # EIASS 호환 운영정책: 이 서비스의 TLS 인증서 검증은 사용하지 않는다.
        # 호출부가 다른 값을 전달해도 _request()에서 동일한 정책으로 고정한다.
        self.session.verify = False
        warnings.filterwarnings("ignore", category=InsecureRequestWarning)
        retry = Retry(
            total=config.retry_total,
            connect=config.retry_total,
            read=config.retry_total,
            status=config.retry_total,
            backoff_factor=config.retry_backoff,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset(["GET", "POST"]),
            raise_on_status=False,
            respect_retry_after_header=True,
        )
        pool_size = max(1, int(config.request_max_in_flight))
        adapter = HTTPAdapter(
            max_retries=retry,
            pool_connections=pool_size,
            pool_maxsize=pool_size,
        )
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.default_headers = {
            "User-Agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) Sunrise-EIASS/{APP_VERSION}",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }

    def _check_cancelled(self) -> None:
        if self._cancel_check is not None and self._cancel_check():
            raise RuntimeError("작업이 취소되었습니다.")

    def close(self) -> None:
        with self._validation_clients_lock:
            self._closed = True
            clients = list(self._active_validation_clients)
            self._active_validation_clients.clear()
        for client in clients:
            try:
                client.close()
            except Exception:
                pass
        self.session.close()

    def metrics_snapshot(self) -> Dict[str, int]:
        return dict(self._request_metrics)

    def diagnostics_snapshot(self) -> Dict[str, object]:
        """검색 진단용 페이지 타이밍을 반환한다. 사용자 데이터는 포함하지 않는다."""
        return {"page_timings": [dict(item) for item in self._search_page_metrics]}

    def _register_validation_client(self, client: "EIASSClient") -> None:
        """Track short-lived detail clients so cancellation can close them."""
        with self._validation_clients_lock:
            if self._closed:
                close_now = True
            else:
                self._active_validation_clients.add(client)
                close_now = False
        if close_now:
            client.close()

    def _unregister_validation_client(self, client: "EIASSClient") -> None:
        with self._validation_clients_lock:
            self._active_validation_clients.discard(client)

    def _cached_search_detail(
        self, project: Project
    ) -> Optional[Tuple[ProjectDetail, List[Attachment]]]:
        with self._search_detail_cache_lock:
            cached = self._search_detail_cache.pop(project.key, None)
            if cached is not None:
                c_det, _c_atts = cached
                c_name = c_det.details.get("사 업 명") or c_det.details.get("사업명") or ""
                if c_name and project.name and c_name != project.name:
                    cached = None
            if cached is None and self._shared_detail_cache_enabled():
                shared = SHARED_DETAIL_CACHE.get(
                    project,
                    ttl_seconds=self.config.search_detail_cache_ttl_seconds,
                )
                if shared is None:
                    return None
                self._search_detail_cache[project.key] = shared
                self._request_metrics["search_detail_cache_hits"] += 1
                return shared[0], list(shared[1])
            if cached is None:
                return None
            self._search_detail_cache[project.key] = cached
            self._request_metrics["search_detail_cache_hits"] += 1
            detail, attachments = cached
            return detail, list(attachments)

    def _store_search_detail(
        self,
        project: Project,
        detail: ProjectDetail,
        attachments: List[Attachment],
    ) -> None:
        with self._search_detail_cache_lock:
            self._search_detail_cache[project.key] = (detail, list(attachments))
            max_entries = max(1, int(self.config.search_detail_cache_entries))
            while len(self._search_detail_cache) > max_entries:
                self._search_detail_cache.popitem(last=False)
        if self._shared_detail_cache_enabled():
            SHARED_DETAIL_CACHE.put(
                project,
                detail,
                attachments,
                max_entries=self.config.search_detail_cache_entries,
            )

    def _shared_detail_cache_enabled(self) -> bool:
        return (
            self.parser_registry is DEFAULT_PARSER_REGISTRY
            and getattr(self.get_project_detail, "__func__", None)
            is EIASSClient.get_project_detail
        )

    def _search_detail(self, project: Project) -> Tuple[ProjectDetail, List[Attachment]]:
        cached = self._cached_search_detail(project)
        if cached is not None:
            detail, attachments = cached
            return detail, attachments

        self._request_metrics["search_detail_cache_misses"] += 1
        detail, attachments = self.get_project_detail(project)
        self._store_search_detail(project, detail, attachments)
        return detail, list(attachments)

    @staticmethod
    def _resolved_type_code(project: Project, type_code: str = "") -> str:
        return type_code or (
            "A" if project.view_type == "after" else
            "E" if project.view_type == "eia" else
            "P" if project.type == "사전환경성검토" else
            "M" if project.type == "소규모환경영향평가" else "S"
        )

    def _detail_required_for_project(
        self,
        project: Project,
        keyword: str,
        options: SearchOptions,
        *,
        type_code: str = "",
        trust_server_agency_filter: bool = False,
    ) -> bool:
        """Return whether this row needs a detail request for the active filters.

        A list row is treated as authoritative only for fields it actually exposes.
        A known mismatch is rejected by the normal local filter; only an unknown
        value is queued for detail validation.  The legacy trust flag is retained
        for adapter compatibility but never bypasses validation: EIASS has returned
        mixed기관 rows even when an organ condition was present in the request.
        """
        scope = options.search_scope or "all_fields"
        normalized_keyword = normalize_space(keyword)
        keyword_needs_detail = False
        if scope != "project_name" and normalized_keyword:
            if options.search_mode == "all_words":
                terms = [
                    normalize_project_search_text(token)
                    for token in re.split(r"[,;\s]+", normalized_keyword)
                    if normalize_project_search_text(token)
                ]
                name_text = normalize_project_search_text(project.name)
                if terms and not all(term in name_text for term in terms):
                    keyword_needs_detail = True
            elif options.search_mode == "exact":
                target = normalize_project_search_text(normalized_keyword)
                if not target or normalize_project_search_text(project.name) != target:
                    keyword_needs_detail = True
            elif options.search_mode == "regex":
                try:
                    pattern = re.compile(normalized_keyword, flags=re.I)
                except re.error:
                    return False
                if pattern.search(project.name or "") is None:
                    keyword_needs_detail = True

        resolved_type_code = self._resolved_type_code(project, type_code)
        status_match = project_status_filter_result(project.status, resolved_type_code, options)
        if status_match is False:
            return False
        if status_match is None:
            return True

        if options.organ_cd:
            agency_match = project_agency_filter_result(project.agency, options.organ_cd)
            if agency_match is False:
                return False
            if agency_match is None:
                return True

        if options.biz_gubun_cd:
            business_match = list_matches_business_filter(
                project.business_category, project.type, options.biz_gubun_cd
            )
            if business_match is False:
                return False
            if business_match is None:
                return True

        if options.nrvr_fl:
            return True

        if options.open_fl:
            return True

        if options.wnch_fl:
            wnch_match = project_matches_wnch_filter(
                project.status, resolved_type_code, options.wnch_fl
            )
            if wnch_match is False:
                return False
            if wnch_match is None:
                return True

        if options.climate_eia_fl:
            if resolved_type_code in {"S", "E"} and project.climate_eia in {"대상", "비대상", "해당", "해당없음", "Y", "N"}:
                climate_match = detail_matches_climate_eia_filter(
                    project.climate_eia, options.climate_eia_fl
                )
                if climate_match is False:
                    return False
            else:
                return True

        if options.start_year or options.end_year:
            target_date = (
                project.completion_date
                if options.period_basis in {"completion", "consult"} and resolved_type_code != "A"
                else project.date
            )
            period_match = project_matches_year_range(
                target_date, options.start_year, options.end_year
            )
            if period_match is False:
                return False
            if period_match is None:
                return True
        return keyword_needs_detail

    @staticmethod
    def _metric_delta(after: Dict[str, int], before: Dict[str, int]) -> Dict[str, int]:
        return {
            key: max(0, int(value) - int(before.get(key, 0)))
            for key, value in after.items()
        }

    def _fetch_detail_for_validation(
        self,
        project: Project,
        validation_client: Optional["EIASSClient"] = None,
    ) -> Tuple[
        Optional[Tuple[ProjectDetail, List[Attachment]]],
        Dict[str, int],
        Optional[Exception],
    ]:
        """Fetch one detail page in an isolated requests.Session.

        requests.Session is not shared across validation threads.  Child clients
        inherit the parser and cancellation policy, while their metrics are merged
        only after the future completes.
        """
        owns_client = validation_client is None
        client = validation_client
        if client is None:
            client = EIASSClient(
                self.config,
                parser_registry=self.parser_registry,
                cancel_check=self._cancel_check,
            )
            self._register_validation_client(client)
        before_metrics = client.metrics_snapshot()
        try:
            self._check_cancelled()
            detail, attachments = client.get_project_detail(project)
            return (
                (detail, list(attachments)),
                self._metric_delta(client.metrics_snapshot(), before_metrics),
                None,
            )
        except Exception as exc:
            return None, self._metric_delta(client.metrics_snapshot(), before_metrics), exc
        finally:
            if owns_client:
                self._unregister_validation_client(client)
                client.close()

    def _merge_validation_metrics(self, metrics: Dict[str, int]) -> None:
        for key, value in metrics.items():
            self._request_metrics[key] = self._request_metrics.get(key, 0) + int(value)

    def _prefetch_search_details(
        self,
        projects: List[Project],
        keyword: str,
        options: SearchOptions,
        *,
        type_code: str,
        trust_server_agency_filter: bool,
        progress: Optional[Callable[[str], None]] = None,
    ) -> Tuple[
        Dict[str, Optional[ProjectDetail]],
        set[str],
    ]:
        """Batch detail validation for one search page with bounded concurrency."""
        prefetched: Dict[str, Optional[ProjectDetail]] = {}
        prefetched_keys: set[str] = set()
        pending: List[Project] = []
        pending_keys: set[str] = set()

        for project in projects:
            if project.key in pending_keys:
                continue
            if not self._detail_required_for_project(
                project,
                keyword,
                options,
                type_code=type_code,
                trust_server_agency_filter=trust_server_agency_filter,
            ):
                continue
            cached = self._cached_search_detail(project)
            if cached is not None:
                prefetched[project.key] = cached[0]
                prefetched_keys.add(project.key)
                continue
            pending.append(project)
            pending_keys.add(project.key)

        if not pending:
            return prefetched, prefetched_keys

        self._request_metrics["search_detail_cache_misses"] += len(pending)
        self._request_metrics["detail_validation_batches"] += 1
        max_workers = min(max(1, int(self.config.search_detail_workers)), len(pending))
        custom_search_detail = (
            getattr(self._search_detail, "__func__", None) is not EIASSClient._search_detail
            or getattr(self.get_project_detail, "__func__", None) is not EIASSClient.get_project_detail
        )
        if custom_search_detail:
            # Preserve injected/legacy detail resolvers.  Besides test doubles,
            # older adapters may intentionally override the cache/retry contract.
            # Their own resolver remains the source of truth and is invoked serially.
            max_workers = 1
        if max_workers > 1:
            self._request_metrics["detail_validation_parallel_requests"] += len(pending)
        if progress:
            type_name = REAL_TYPE_NAMES.get(type_code, type_code)
            progress(
                f"{type_name} 상세조건 일괄 확인 중... "
                f"{len(pending):,}건 / 동시 {max_workers}개"
            )
        started = time.monotonic()

        def consume(project: Project, result) -> None:
            detail_result, metrics, error = result
            self._merge_validation_metrics(metrics)
            prefetched[project.key] = detail_result[0] if detail_result is not None else None
            prefetched_keys.add(project.key)
            if error is not None:
                self._request_metrics["detail_validation_failures"] += 1
                LOGGER.warning("상세조건 병렬 검증 실패: %s / %s", project.name, error)
                return
            if detail_result is not None:
                detail, attachments = detail_result
                self._store_search_detail(project, detail, attachments)

        try:
            if max_workers == 1:
                for project in pending:
                    self._check_cancelled()
                    # A one-item batch does not need another Session.  Keeping it
                    # on the owning client also preserves the fast/patchable path
                    # used by callers that provide a custom detail adapter.
                    try:
                        if custom_search_detail:
                            detail, attachments = self._search_detail(project)
                        else:
                            detail, attachments = self.get_project_detail(project)
                        consume(project, ((detail, list(attachments)), {}, None))
                    except Exception as exc:
                        consume(project, (None, {}, exc))
            else:
                validation_clients: List[EIASSClient] = []
                validation_clients_lock = threading.Lock()
                validation_local = threading.local()

                def initialize_validation_client() -> None:
                    client = EIASSClient(
                        self.config,
                        parser_registry=self.parser_registry,
                        cancel_check=self._cancel_check,
                    )
                    self._register_validation_client(client)
                    with validation_clients_lock:
                        validation_clients.append(client)
                    validation_local.client = client

                def fetch_with_reused_client(project: Project):
                    return self._fetch_detail_for_validation(
                        project,
                        getattr(validation_local, "client", None),
                    )

                try:
                    with ThreadPoolExecutor(
                        max_workers=max_workers,
                        thread_name_prefix="eiass-detail-verify",
                        initializer=initialize_validation_client,
                    ) as executor:
                        future_map = {
                            executor.submit(fetch_with_reused_client, project): project
                            for project in pending
                        }
                        for future in as_completed(future_map):
                            self._check_cancelled()
                            project = future_map[future]
                            consume(project, future.result())
                finally:
                    for client in validation_clients:
                        self._unregister_validation_client(client)
                        client.close()
        finally:
            self._request_metrics["detail_validation_elapsed_ms"] += int(
                round((time.monotonic() - started) * 1000)
            )
        self._check_cancelled()
        return prefetched, prefetched_keys

    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        self._request_metrics["http_requests"] += 1
        if url == SEARCH_API_URL:
            self._request_metrics["search_requests"] += 1
        elif any(marker in url for marker in ("eiaInfo.do", "afterInfo.do", "perInfo.do")):
            self._request_metrics["detail_requests"] += 1
        elif url.rstrip("/") == BASE_URL.rstrip("/"):
            self._request_metrics["warmup_requests"] += 1
        headers = dict(self.default_headers)
        headers.update(kwargs.pop("headers", {}) or {})
        kwargs.setdefault("timeout", self.config.timeout)
        # EIASS 활성 경로는 TLS 인증서 검증을 하지 않는다. 호출부의 값과
        # 무관하게 고정해 검색·상세·파일명 probe·미리보기 정책을 일치시킨다.
        kwargs["verify"] = False
        self._check_cancelled()
        wait_ms = self._request_gate.acquire(self._check_cancelled)
        if wait_ms > 0:
            self._request_metrics["request_gate_waits"] += 1
            self._request_metrics["request_gate_wait_elapsed_ms"] += wait_ms
        try:
            response = self.session.request(method, url, headers=headers, **kwargs)
            if response.status_code == 429:
                self._request_metrics["http_429"] += 1
            elif response.status_code >= 500:
                self._request_metrics["http_5xx"] += 1
            response.raise_for_status()
            return response
        except Timeout as exc:
            self._request_metrics["network_failures"] += 1
            raise EIASSNetworkError("서버 응답 시간 초과.") from exc
        except SSLError as exc:
            self._request_metrics["network_failures"] += 1
            raise EIASSNetworkError(
                "EIASS TLS 연결에 실패했습니다. 네트워크·서버 연결 설정을 확인해 주세요."
            ) from exc
        except RequestException as exc:
            self._request_metrics["network_failures"] += 1
            raise EIASSNetworkError(f"요청 실패: {exc}") from exc
        finally:
            self._request_gate.release()

    def warmup(self) -> None:
        if self._warmed_up:
            return
        self._request("GET", f"{BASE_URL}/", headers={"Referer": BASE_URL})
        self._warmed_up = True

    def search_projects(
        self,
        keyword: str,
        type_filter: str = "전체",
        options: Optional[SearchOptions] = None,
        progress: Optional[Callable[[str], None]] = None,
        batch_callback: Optional[Callable[[List[Project]], None]] = None,
    ) -> List[Project]:
        keyword = normalize_space(keyword)
        type_filter = normalize_space(type_filter) or "전체"
        options = options or SearchOptions()
        server_keywords = api_search_keywords(keyword, options.search_mode)

        if progress:
            progress("EIASS 접속 준비 중..." if keyword else "사업명 없이 선택 조건으로 EIASS 조회 준비 중...")
        self._check_cancelled()
        self.warmup()

        target_types = TYPE_MAPPING.get(type_filter, TYPE_MAPPING["전체"])
        results: List[Project] = []
        seen: set[str] = set()

        for type_code in target_types:
            type_name = REAL_TYPE_NAMES[type_code]
            raw_seen_for_type: set[str] = set()
            accepted_for_type = 0
            stop_type = False
            for query_index, server_keyword in enumerate(server_keywords, start=1):
                previous_page_signature: Optional[Tuple[str, ...]] = None
                request_options = server_request_options_for_status_filter(type_code, options)
                detailed_condition_active = bool(
                    options.organ_cd
                    or options.biz_gubun_cd
                    or options.nrvr_fl
                    or options.open_fl
                    or options.wnch_fl
                    or options.climate_eia_fl
                    or status_filter_is_active(type_code, options)
                )
                # The common path (project-name/all-fields contains or
                # any-words, with no agency/business/status/period filter) is
                # already decided by the list response.  Calling the detail
                # prefetch helper on every page in that path used to perform
                # the same candidate scan repeatedly and made the search feel
                # slower even when it issued no detail request.  Keep the
                # conservative flag explicit so exact/regex/AND, period and
                # all detailed filters continue to validate against EIASS.
                detail_validation_required = bool(
                    detailed_condition_active
                    or options.start_year
                    or options.end_year
                    or (
                        options.search_scope != "project_name"
                        and keyword
                        and options.search_mode in {"all_words", "exact", "regex"}
                    )
                )
                heavy_detail_filter = bool(options.nrvr_fl or options.climate_eia_fl)
                list_count = (
                    min(self.config.page_size, max(50, self.config.detailed_filter_page_size))
                    if heavy_detail_filter
                    else (
                        min(self.config.page_size, max(1, self.config.detailed_filter_page_size))
                        if detailed_condition_active and self.config.detailed_filter_page_size != 25
                        else self.config.page_size
                    )
                )
                # ``max_pages`` is a user-visible hard cap.  The old multiplier
                # expanded one selected page into up to four EIASS requests when
                # an agency/status/business filter used its smaller listCount.
                # That made "1 page" look like several pages and amplified the
                # detail validation bottleneck.
                page_limit = max(1, int(self.config.max_pages))
                for page in range(1, page_limit + 1):
                    self._check_cancelled()
                    page_started = time.monotonic()
                    list_request_seconds = 0.0
                    if progress:
                        query_suffix = f" · 검색어 {query_index}/{len(server_keywords)}" if len(server_keywords) > 1 else ""
                        progress(f"{type_name} EIASS 목록 {page}페이지 조회 중{query_suffix}... / 현재 {len(results):,}건")
                    payload = self._build_search_payload(
                        server_keyword,
                        type_code,
                        page,
                        request_options,
                        list_count=list_count,
                    )
                    LOGGER.debug(
                        "EIASS searchApi request: type=%s page=%s query=%r urlString=%s",
                        type_code, page, server_keyword, payload.get("urlString", ""),
                    )
                    headers = {
                        "X-Requested-With": "XMLHttpRequest",
                        "Origin": BASE_URL,
                        "Referer": self._list_referer(type_code),
                        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                    }
                    request_started = time.monotonic()
                    response = self._request("POST", SEARCH_API_URL, data=payload, headers=headers)
                    list_request_seconds += time.monotonic() - request_started
                    page_projects = self.parser_registry.parse_search_results(response.text, type_code)
                    total_count = self.parser_registry.parse_search_total_count(response.text, type_code)

                    if (
                        not page_projects
                        and page == 1
                        and server_keyword
                        and type_code in {"E", "S", "M"}
                        and "businessExquery=" in payload.get("urlString", "")
                        and self.parser_registry is DEFAULT_PARSER_REGISTRY
                    ):
                        try:
                            broad_payload = dict(payload)
                            broad_Payload_url = re.sub(r"businessExquery=[^&]*", "businessExquery=", broad_payload.get("urlString", ""))
                            broad_payload["urlString"] = broad_Payload_url
                            broad_resp = self._request("POST", SEARCH_API_URL, data=broad_payload, headers=headers)
                            broad_projs = self.parser_registry.parse_search_results(broad_resp.text, type_code)
                            if broad_projs:
                                response = broad_resp
                                page_projects = broad_projs
                                total_count = self.parser_registry.parse_search_total_count(broad_resp.text, type_code)
                        except Exception:
                            pass

                    validate_search_html(response.text, len(page_projects), type_code, page)
                    if not page_projects:
                        break

                    page_signature = tuple(sorted(project.key for project in page_projects))
                    if page_signature == previous_page_signature:
                        LOGGER.warning("EIASS 검색 페이지 반복 감지로 중단: type=%s page=%s", type_code, page)
                        break
                    previous_page_signature = page_signature
                    raw_seen_for_type.update(project.key for project in page_projects)

                    trust_server_agency_filter = bool(
                        options.organ_cd and request_options.organ_cd
                    )
                    validation_projects = [
                        project for project in page_projects if project.key not in seen
                    ]
                    if detail_validation_required:
                        prefetched_details, prefetched_keys = self._prefetch_search_details(
                            validation_projects,
                            keyword,
                            options,
                            type_code=type_code,
                            trust_server_agency_filter=trust_server_agency_filter,
                            progress=progress,
                        )
                    else:
                        prefetched_details, prefetched_keys = {}, set()
                    accepted_batch: List[Project] = []
                    for project in page_projects:
                        self._check_cancelled()
                        if project.key in seen:
                            continue
                        detail = prefetched_details.get(project.key)
                        detail_prefetched = project.key in prefetched_keys
                        if not self._project_matches_search_scope(
                            project,
                            keyword,
                            options,
                            progress,
                            detail=detail,
                            detail_prefetched=detail_prefetched,
                        ):
                            continue
                        filtered_project = self._apply_local_search_filters(
                            project,
                            options,
                            progress,
                            type_code=type_code,
                            trust_server_agency_filter=trust_server_agency_filter,
                            detail=detail,
                            detail_prefetched=detail_prefetched,
                        )
                        if filtered_project is None:
                            continue
                        seen.add(filtered_project.key)
                        results.append(filtered_project)
                        accepted_batch.append(filtered_project)
                        accepted_for_type += 1
                        if accepted_for_type >= self.config.max_results_per_type:
                            stop_type = True
                            break
                    if accepted_batch and batch_callback is not None:
                        batch_callback(list(accepted_batch))
                    self._search_page_metrics.append({
                        "type": type_name,
                        "query_index": query_index,
                        "page": page,
                        "candidate_count": len(page_projects),
                        "accepted_count": len(accepted_batch),
                        "list_request_seconds": round(list_request_seconds, 3),
                        "page_elapsed_seconds": round(time.monotonic() - page_started, 3),
                        "request_gate_waits": self._request_metrics["request_gate_waits"],
                        "detail_validation_batches": self._request_metrics["detail_validation_batches"],
                        "detail_validation_elapsed_ms": self._request_metrics["detail_validation_elapsed_ms"],
                        "detail_cache_hits": self._request_metrics["search_detail_cache_hits"],
                    })
                    if stop_type:
                        if progress:
                            progress(f"{type_name} 안전 상한 {self.config.max_results_per_type:,}건에 도달하여 조회를 중단합니다.")
                        break
                    if total_count is not None and len(raw_seen_for_type) >= total_count:
                        break
                    if self.config.request_delay_seconds > 0:
                        time.sleep(self.config.request_delay_seconds)
                if stop_type:
                    break
        return results

    @staticmethod
    def _list_referer(type_code: str) -> str:
        if type_code == "E":
            return f"{BASE_URL}/biz/eiass/user/eiaList.do?menu=biz&biz_gubn=E"
        if type_code == "A":
            return f"{BASE_URL}/biz/base/info/afterList.do?menu=biz&biz_gubn=A"
        if type_code in {"S", "M", "P"}:
            return f"{BASE_URL}/biz/eiass/user/perList.do?menu=biz&biz_gubn={type_code}"
        return f"{BASE_URL}/biz/eiass/user/perList.do"

    _STANDARD_EIA_CD_PREFIX_RE = re.compile(r"^(ME|HG|ND|GG|YS|WJ|DG|JJ|GW|JB|JE|JG)(?:19|20)\d{2}")

    def _enrich_after_project_agency(self, project: Project, progress: Optional[Callable[[str], None]] = None) -> Project:
        """사후환경영향조사 검색목록에 협의기관이 내려오지 않는 경우 상세화면에서 보강한다.

        EIASS 사후환경영향조사 검색목록은 목록 HTML의 해당 칸이 '-'로 내려오는 경우가 있어,
        표준 사업코드 접두사(예: HG2022..., ME2018...)가 있으면 O(1)로 즉시 보강하고,
        비표준 코드인 경우 afterInfo 상세 HTML의 '협의기관' 값을 1회 조회하여 반영한다.
        """
        if project.type != "사후환경영향조사":
            return project
        if project.agency and project.agency not in {"-", "정보입력중", "검토중", "정보반려", "승인완료"}:
            return project
        code_text = (project.eia_cd or "").strip().upper()
        prefix_match = self._STANDARD_EIA_CD_PREFIX_RE.match(code_text)
        if prefix_match:
            inferred_agency = ORGAN_CODE_TO_NAME.get(prefix_match.group(1), "")
            if inferred_agency:
                return replace(project, agency=inferred_agency)
        try:
            if progress:
                progress(f"사후환경영향조사 협의기관 확인 중... {project.name}")
            detail, _attachments = self._search_detail(project)
            agency = clean_agency_display(detail.details.get("협의기관", ""))
            survey_year = normalize_space(detail.details.get("조사년도", ""))
            new_date = project.date
            if (not new_date or new_date == "-") and survey_year and survey_year != "-":
                new_date = survey_year
            if agency and agency != "-":
                return replace(project, agency=agency, date=new_date)
        except Exception as exc:
            LOGGER.warning("사후환경영향조사 협의기관 보강 실패: %s / %s", project.name, exc)
        return project

    def _enrich_project_agency(
        self,
        project: Project,
        progress: Optional[Callable[[str], None]] = None,
    ) -> Tuple[Project, Optional[ProjectDetail]]:
        """목록에 협의기관이 비어 있을 때 상세화면에서 보강한다."""
        agency = clean_agency_display(project.agency)
        if agency and agency not in {"-", "정보입력중", "검토중", "정보반려", "승인완료"}:
            return project, None
        try:
            if progress:
                progress(f"협의기관 조건 확인 중... {project.name}")
            detail, _attachments = self._search_detail(project)
            detail_agency = clean_agency_display(detail.details.get("협의기관", ""))
            survey_year = normalize_space(detail.details.get("조사년도", ""))
            new_date = project.date
            if (not new_date or new_date == "-") and survey_year and survey_year != "-":
                new_date = survey_year
            if detail_agency and detail_agency != "-":
                return replace(project, agency=detail_agency, date=new_date), detail
            return project, detail
        except Exception as exc:
            LOGGER.warning("협의기관 상세 검증 실패: %s / %s", project.name, exc)
            return project, None

    def _project_matches_search_scope(
        self,
        project: Project,
        keyword: str,
        options: SearchOptions,
        progress: Optional[Callable[[str], None]] = None,
        *,
        detail: Optional[ProjectDetail] = None,
        detail_prefetched: bool = False,
    ) -> bool:
        """서버 통합검색과 사업명 전용검색의 후처리 범위를 분리한다."""
        scope = options.search_scope or "all_fields"
        if scope == "project_name":
            return project_name_matches_keyword(
                project.name,
                keyword,
                mode=options.search_mode,
                exclude_keywords=options.exclude_keywords,
            )

        # 제외어는 목록에서 즉시 확인 가능한 사업명에 우선 적용한다.
        if not project_name_matches_keyword(
            project.name, "", mode="contains", exclude_keywords=options.exclude_keywords
        ):
            return False
        if not normalize_space(keyword):
            return True
        if options.search_mode in {"contains", "any_words"}:
            # EIASS 통합색인이 사업명·주소·코드·시행자·대행자·담당자를 검색하므로
            # 서버가 반환한 후보를 신뢰하고 불필요한 N+1 상세 요청을 피한다.
            return True

        if options.search_mode == "all_words":
            terms = [
                normalize_project_search_text(token)
                for token in re.split(r"[,;\s]+", normalize_space(keyword))
                if normalize_project_search_text(token)
            ]
            name_text = normalize_project_search_text(project.name)
            if terms and all(term in name_text for term in terms):
                return True
            if not terms:
                return False
            try:
                if detail is None and not detail_prefetched:
                    if progress:
                        progress(f"통합항목 AND 조건 확인 중... {project.name}")
                    detail, _attachments = self._search_detail(project)
                if detail is None:
                    return False
                detail_text = normalize_project_search_text(
                    " ".join([project.name, *detail.details.values()])
                )
                return all(term in detail_text for term in terms)
            except Exception as exc:
                LOGGER.warning("통합항목 AND 상세 검증 실패: %s / %s", project.name, exc)
                return False

        if options.search_mode in {"exact", "regex"}:
            # 정확히 일치·정규식은 서버 후보를 상세 필드까지 확인하여
            # '통합항목' 선택과 실제 판정 범위가 어긋나지 않도록 한다.
            values = [project.name]
            try:
                if detail is None and not detail_prefetched:
                    if progress:
                        progress(f"통합항목 {options.search_mode} 조건 확인 중... {project.name}")
                    detail, _attachments = self._search_detail(project)
                if detail is not None:
                    values.extend(str(value) for value in detail.details.values())
            except Exception as exc:
                LOGGER.warning("통합항목 정밀 검증 실패: %s / %s", project.name, exc)
            if options.search_mode == "exact":
                target = normalize_project_search_text(keyword)
                return bool(target) and any(
                    normalize_project_search_text(value) == target for value in values
                )
            try:
                pattern = re.compile(keyword, flags=re.I)
            except re.error:
                return False
            return any(pattern.search(value or "") is not None for value in values)
        return True

    def _apply_local_search_filters(
        self,
        project: Project,
        options: SearchOptions,
        progress: Optional[Callable[[str], None]] = None,
        *,
        type_code: str = "",
        trust_server_agency_filter: bool = False,
        detail: Optional[ProjectDetail] = None,
        detail_prefetched: bool = False,
    ) -> Optional[Project]:
        """서버가 상세검색 조건을 무시하거나 혼합 반환해도 결과 정확도를 보장한다."""
        candidate = project
        resolved_type_code = self._resolved_type_code(project, type_code)

        status_match = project_status_filter_result(candidate.status, resolved_type_code, options)
        if status_match is False:
            self._request_metrics["status_explicit_mismatch_rejected"] += 1
            return None
        if status_match is None:
            # An active server-side completeFl/approvFls condition is only a
            # candidate reducer.  Unknown list-row states are always confirmed
            # from the detail page so mixed EIASS responses cannot leak through.
            self._request_metrics["status_detail_validations"] += 1
            try:
                if detail is None and not detail_prefetched:
                    if progress:
                        progress(f"진행현황 조건 확인 중... {candidate.name}")
                    detail, _attachments = self._search_detail(candidate)
                if detail is None:
                    self._request_metrics["status_unresolved_rejected"] += 1
                    return None
            except Exception as exc:
                LOGGER.warning("진행현황 상세 검증 실패로 제외: %s / %s", candidate.name, exc)
                self._request_metrics["status_unresolved_rejected"] += 1
                return None
            detail_status = detail_status_text(detail, resolved_type_code)
            resolved_status = detail_project_status_text(detail, resolved_type_code)
            detail_match = detail_project_status_filter_result(detail, resolved_type_code, options)
            if detail_match is False:
                self._request_metrics["status_detail_mismatch_rejected"] += 1
                return None
            if detail_match is not True:
                self._request_metrics["status_unresolved_rejected"] += 1
                return None
            if resolved_status and normalize_project_status(candidate.status) not in {"완료", "진행중"}:
                candidate = replace(candidate, status=resolved_status)
            elif detail_status and not candidate.status:
                candidate = replace(candidate, status=detail_status)

        if options.organ_cd:
            agency_match = project_agency_filter_result(candidate.agency, options.organ_cd)
            if agency_match is False:
                self._request_metrics["agency_explicit_mismatch_rejected"] = (
                    self._request_metrics.get("agency_explicit_mismatch_rejected", 0) + 1
                )
                return None
            if agency_match is None:
                # 기관 조건은 서버 응답을 후보 축소용으로만 사용한다. 목록과
                # 상세 모두 기관을 확인할 수 없는 행을 통과시키면 한강유역환경청
                # 검색에 다른 기관이 섞이므로, 항상 상세 검증 후 fail-closed 한다.
                self._request_metrics["agency_detail_validations"] += 1
                if detail is None and not detail_prefetched:
                    candidate, detail = self._enrich_project_agency(candidate, progress)
                elif detail is not None:
                    detail_agency = clean_agency_display(detail.details.get("협의기관", ""))
                    survey_year = normalize_space(detail.details.get("조사년도", ""))
                    new_date = candidate.date
                    if (not new_date or new_date == "-") and survey_year and survey_year != "-":
                        new_date = survey_year
                    if detail_agency and detail_agency != "-":
                        candidate = replace(candidate, agency=detail_agency, date=new_date)
                agency_match = project_agency_filter_result(candidate.agency, options.organ_cd)
                if agency_match is False:
                    self._request_metrics["agency_explicit_mismatch_rejected"] = (
                        self._request_metrics.get("agency_explicit_mismatch_rejected", 0) + 1
                    )
                    return None
                if agency_match is not True:
                    self._request_metrics["agency_unresolved_rejected"] += 1
                    return None

        if options.biz_gubun_cd:
            list_business_match = list_matches_business_filter(
                candidate.business_category, candidate.type, options.biz_gubun_cd
            )
            if list_business_match is False:
                return None
            if list_business_match is True:
                self._request_metrics["business_list_values_used"] += 1
            elif detail is None and not detail_prefetched:
                self._request_metrics["business_detail_validations"] += 1
                try:
                    if progress:
                        progress(f"상세 검색조건 확인 중... {candidate.name}")
                    detail, _attachments = self._search_detail(candidate)
                except Exception as exc:
                    LOGGER.warning("상세 검색조건 검증 실패: %s / %s", candidate.name, exc)
                    self._request_metrics["business_unresolved_rejected"] += 1
                    return None

            if list_business_match is not True and detail is not None:
                if list_business_match is None and detail_prefetched:
                    self._request_metrics["business_detail_validations"] += 1
                biz_value = detail.details.get("사업구분", "")
                biz_match = detail_matches_business_filter(
                    biz_value, candidate.type, options.biz_gubun_cd
                )
                if biz_match is not True:
                    if biz_match is False:
                        self._request_metrics["business_explicit_mismatch_rejected"] = (
                            self._request_metrics.get("business_explicit_mismatch_rejected", 0) + 1
                        )
                    else:
                        self._request_metrics["business_unresolved_rejected"] += 1
                    return None
            elif list_business_match is None:
                # The row was prefetched but its detail request failed or did not
                # expose 사업구분. A server-side condition is not sufficient proof.
                self._request_metrics["business_unresolved_rejected"] += 1
                return None

        if options.nrvr_fl:
            if detail is None and not detail_prefetched:
                try:
                    if progress:
                        progress(f"생태계보전부담금 조건 확인 중... {candidate.name}")
                    detail, _attachments = self._search_detail(candidate)
                except Exception as exc:
                    LOGGER.warning("생태계보전부담금 상세 검증 실패: %s / %s", candidate.name, exc)
                    return None
            if detail is None:
                return None
            nrvr_value = (
                detail.details.get("생태계보전부담금", "")
                or detail.details.get("생태계보전협력금", "")
                or detail.details.get("생태계보전부담금 부과여부", "")
            )
            if detail_matches_nrvr_filter(nrvr_value, options.nrvr_fl) is not True:
                return None

        if options.open_fl:
            if detail is None and not detail_prefetched:
                try:
                    if progress:
                        progress(f"공개여부 조건 확인 중... {candidate.name}")
                    detail, _attachments = self._search_detail(candidate)
                except Exception as exc:
                    LOGGER.warning("공개여부 상세 검증 실패: %s / %s", candidate.name, exc)
                    return None
            if detail is None:
                return None
            open_value = (
                detail.details.get("홈페이지 공개여부", "")
                or detail.details.get("공개여부", "")
                or detail.details.get("원문공개여부", "")
                or detail.availability_message
            )
            if detail_matches_open_fl_filter(open_value, options.open_fl) is False:
                return None

        if options.wnch_fl:
            wnch_match = project_matches_wnch_filter(
                candidate.status, resolved_type_code, options.wnch_fl
            )
            if wnch_match is False:
                return None
            if wnch_match is None:
                if detail is None and not detail_prefetched:
                    try:
                        if progress:
                            progress(f"평가단계 조건 확인 중... {candidate.name}")
                        detail, _attachments = self._search_detail(candidate)
                    except Exception as exc:
                        LOGGER.warning("평가단계 상세 검증 실패: %s / %s", candidate.name, exc)
                        return None
                if detail is None:
                    return None
                if detail_matches_wnch_filter(detail, candidate.status, options.wnch_fl) is False:
                    return None

        if options.climate_eia_fl or options.climate_fl:
            active_climate = options.climate_eia_fl or options.climate_fl
            if resolved_type_code not in {"S", "E"}:
                return None
            climate_val = candidate.climate_eia
            if not climate_val or climate_val == "-":
                if detail is None and not detail_prefetched:
                    try:
                        if progress:
                            progress(f"기후변화영향평가 조건 확인 중... {candidate.name}")
                        detail, _attachments = self._search_detail(candidate)
                    except Exception as exc:
                        LOGGER.warning("기후변화영향평가 상세 검증 실패: %s / %s", candidate.name, exc)
                        return None
                if detail is not None:
                    climate_val = (
                        detail.details.get("기후변화영향평가", "")
                        or detail.details.get("기후변화영향평가 대상여부", "")
                    )
            if detail_matches_climate_eia_filter(climate_val, active_climate) is not True:
                return None

        if options.start_year or options.end_year:
            use_completion = options.period_basis in {"completion", "consult"} and resolved_type_code != "A"
            target_date = candidate.completion_date if use_completion else candidate.date
            period_match = project_matches_year_range(
                target_date, options.start_year, options.end_year
            )
            if period_match is False:
                return None
            if period_match is None:
                if detail is None and not detail_prefetched:
                    try:
                        if progress:
                            progress(f"기간 조건 확인 중... {candidate.name}")
                        detail, _attachments = self._search_detail(candidate)
                    except Exception as exc:
                        LOGGER.warning("기간 상세 검증 실패: %s / %s", candidate.name, exc)
                        detail = None
                if detail is not None:
                    if use_completion:
                        date_keys = ("협의완료일", "협의일자", "완료일", "회신일", "통보일")
                    elif candidate.type == "사후환경영향조사":
                        date_keys = ("조사년도", "조사 연도")
                    else:
                        date_keys = ("접수일", "접수일자", "접수년도", "접수 일자")
                    detail_date = next(
                        (detail.details.get(key, "") for key in date_keys if detail.details.get(key, "")),
                        "",
                    )
                    detail_match = project_matches_year_range(
                        detail_date, options.start_year, options.end_year
                    )
                    if detail_match is False:
                        return None
                    if use_completion and detail_match is not True:
                        return None
                elif use_completion:
                    return None
                # 목록·상세 모두 연도를 제공하지 않으면 서버의 공식 연도조건을 신뢰한다.
        return candidate

    def _build_search_payload(
        self,
        keyword: str,
        type_code: str,
        page: int,
        options: Optional[SearchOptions] = None,
        *,
        list_count: Optional[int] = None,
    ) -> Dict[str, str]:
        options = options or SearchOptions()
        payload: Dict[str, str] = {
            "query": keyword,
            "collection": "business",
            "currentPage": str(page),
            "sort": "DATE/DESC",
            "listCount": str(list_count or self.config.page_size),
        }

        complete_fl = normalize_complete_fl_for_api(options.complete_fl)
        approv_fls = options.approv_fls or approv_fls_from_complete_fl(complete_fl)
        organ_cd = options.organ_cd or ""
        # 생태계보전부담금 searchApi 조건은 현행 응답 계약을 재현 검증할 수 없어 사용하지 않는다.
        nrvr_fl = ""
        biz_gubun_cd = options.biz_gubun_cd or ""
        open_fl = options.open_fl or ""
        wnch_fl = options.wnch_fl or ""
        use_completion = options.period_basis in {"completion", "consult"} and type_code != "A"
        as_year = "" if use_completion else (options.start_year or "")
        ae_year = "" if use_completion else (options.end_year or "")
        rs_year = (options.start_year or "") if use_completion else ""
        re_year = (options.end_year or "") if use_completion else ""

        if type_code == "S":
            url_dict = {
                "alias": "2",
                "completeFl": complete_fl,
                "openFl": open_fl,
                "businessExquery": "<CHOAN:contains:Y> | (<BONAN:contains:Y> <BIZ_TYPE_CD:contains:0|A|C|B>)",
                "wnchFl": wnch_fl,
                "asYear": as_year,
                "aeYear": ae_year,
                "rsYear": rs_year,
                "reYear": re_year,
                "organCd": organ_cd,
                "nrvrFl": nrvr_fl,
                "bizGubunCd": biz_gubun_cd,
                "perssGubn": "S",
            }
            payload["viewName"] = "/eiass/user/biz/base/info/searchListPer_searchApi"
        elif type_code == "M":
            url_dict = {
                "alias": "2",
                "completeFl": complete_fl,
                "openFl": open_fl,
                "businessExquery": "<CHOAN:contains:Y> | (<BONAN:contains:Y> <BIZ_TYPE_CD:contains:0|A|B>)",
                "wnchFl": wnch_fl,
                "asYear": as_year,
                "aeYear": ae_year,
                "rsYear": rs_year,
                "reYear": re_year,
                "organCd": organ_cd,
                "nrvrFl": nrvr_fl,
                "bizGubunCd": biz_gubun_cd,
                "perssGubn": "M",
            }
            payload["viewName"] = "/eiass/user/biz/base/info/searchListPer_searchApi"
        elif type_code == "E":
            url_dict = {
                "alias": "1",
                "completeFl": complete_fl,
                "openFl": open_fl,
                "businessExquery": "<CHOAN:contains:Y> | (<BONAN:contains:Y> <BIZ_TYPE_CD:contains:A|B|C>) | <BYUN:contains:Y>",
                "wnchFl": wnch_fl,
                "asYear": as_year,
                "aeYear": ae_year,
                "rsYear": rs_year,
                "reYear": re_year,
                "organCd": organ_cd,
                "nrvrFl": nrvr_fl,
                "bizGubunCd": biz_gubun_cd,
            }
            payload["viewName"] = "/eiass/user/biz/base/info/searchListEia_searchApi"
            payload["sort"] = "DATE/DESC,APPLY_DT/DESC"
        elif type_code == "A":
            url_dict = {
                "alias": "3",
                "approvFls": approv_fls,
                "ivgtSYear": options.start_year or "",
                "ivgtEYear": options.end_year or "",
                "openFl": open_fl,
                "organCd": organ_cd,
                "orgnCd": organ_cd,
            }
            payload["viewName"] = "/eiass/user/biz/base/info/searchListAfter_searchApi"
        elif type_code == "P":
            url_dict = {
                "alias": "2",
                "completeFl": complete_fl,
                "openFl": open_fl,
                "wnchFl": wnch_fl,
                "asYear": as_year,
                "aeYear": ae_year,
                "rsYear": rs_year,
                "reYear": re_year,
                "organCd": organ_cd,
                "nrvrFl": nrvr_fl,
                "bizGubunCd": biz_gubun_cd,
                "perssGubn": "P",
            }
            payload["viewName"] = "/eiass/user/biz/base/info/searchListPer_searchApi"
        else:
            url_dict = {"alias": "2", "completeFl": complete_fl, "openFl": open_fl}

        payload["urlString"] = "&" + urllib.parse.urlencode(url_dict)
        return payload

    @staticmethod
    def _is_in_progress(project: Project) -> bool:
        compact = normalize_space(project.status).replace(" ", "")
        if any(marker in compact for marker in ("협의완료", "승인완료", "완료")):
            return False
        return any(
            marker in compact
            for marker in (
                "진행중", "(진행)", "진행", "정보입력중", "검토중",
                "정보반려", "접수", "검토의뢰",
            )
        )

    @staticmethod
    def _meaningful_detail_count(detail: ProjectDetail) -> int:
        return sum(
            1
            for key, value in detail.details.items()
            if "사업명" not in key.replace(" ", "") and value and value != "-"
        )

    def _fetch_detail_response(
        self,
        project: Project,
        *,
        legacy: bool = False,
    ) -> Tuple[requests.Response, str]:
        """Fetch a project detail page using the current EIASS route first.

        The after-environment list/detail contract is served from
        ``/biz/base/info/...``. Other current detail pages use
        ``/biz/eiass/user/...``; the alternate route remains a compatibility
        fallback for older installations and project-specific exceptions.
        """
        referer = self._list_referer(
            "A" if project.view_type == "after" else "E" if project.view_type == "eia" else
            "P" if project.type == "사전환경성검토" else
            "M" if project.type == "소규모환경영향평가" else "S"
        )
        if project.view_type == "after":
            url = (
                f"{BASE_URL}/biz/eiass/user/afterInfo.do"
                if legacy else
                f"{BASE_URL}/biz/base/info/afterInfo.do"
            )
            payload = {"EIA_CD": project.eia_cd, "AES_SEQ": project.revirpt_seq}
            headers = {
                "Referer": referer,
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "Origin": BASE_URL,
            }
            return self._request("POST", url, data=payload, headers=headers), url
        url = self._legacy_detail_url(project) if legacy else self._detail_url(project)
        return self._request("GET", url, headers={"Referer": referer}), url

    def _warmup_detail_context(self, project: Project) -> None:
        type_code = (
            "A" if project.view_type == "after" else
            "E" if project.view_type == "eia" else
            "P" if project.type == "사전환경성검토" else
            "M" if project.type == "소규모환경영향평가" else "S"
        )
        if type_code in self._detail_warmed_types:
            return
        # Some in-progress detail pages depend on list-page cookies/referer context.
        # Normal completed projects keep the fast direct path; this request is only
        # made once per type after a weak/empty first detail response.
        self._request("GET", self._list_referer(type_code), headers={"Referer": BASE_URL})
        self._detail_warmed_types.add(type_code)

    def _detail_response_needs_retry(
        self,
        detail: ProjectDetail,
        attachments: List[Attachment],
        html: str,
    ) -> bool:
        """Retry only when the first response is weak or attachment parsing looks incomplete.

        EIASS explicitly keeps originals of in-progress projects private. Retrying every
        ongoing project added two network round trips without producing documents.
        """
        if attachments:
            return False
        compact = normalize_space(html).replace(" ", "")
        explicit_restriction = any(
            token in compact
            for token in (
                "평가진행중인사업", "원문은비공개", "비공개요청사업",
                "원문을제공하지", "열람및인쇄만",
            )
        )
        if explicit_restriction and self._meaningful_detail_count(detail) > 0:
            return False
        attachment_markers = any(
            token.casefold() in html.casefold()
            for token in (
                "FILE_SEQ", "fileSeq", "downloadFileByFileSeq",
                "data-file-seq", "data-fileseq", "fileDown(",
                "downloadFile(", "viewFile(", "원문정보",
            )
        )
        return self._meaningful_detail_count(detail) == 0 or attachment_markers

    def _should_try_legacy_detail(
        self,
        project: Project,
        detail: ProjectDetail,
        attachments: List[Attachment],
        html: str,
    ) -> bool:
        """Use the old detail route only when a completed project is unexpectedly empty."""
        if attachments or self._is_in_progress(project):
            return False
        compact = normalize_space(html).replace(" ", "").casefold()
        explicit_restriction = any(
            token.casefold() in compact
            for token in (
                "비공개요청사업", "원문은비공개", "원문을제공하지",
                "로그인이필요", "열람및인쇄만", "반려", "철회",
            )
        )
        return not explicit_restriction

    @staticmethod
    def _detail_candidate_is_better(
        candidate_detail: ProjectDetail,
        candidate_attachments: List[Attachment],
        current_detail: ProjectDetail,
        current_attachments: List[Attachment],
    ) -> bool:
        if len(candidate_attachments) != len(current_attachments):
            return len(candidate_attachments) > len(current_attachments)
        candidate_count = EIASSClient._meaningful_detail_count(candidate_detail)
        current_count = EIASSClient._meaningful_detail_count(current_detail)
        return candidate_count > current_count

    def _decorate_detail_availability(
        self,
        project: Project,
        detail: ProjectDetail,
        attachments: List[Attachment],
        source_url: str,
        html: str,
    ) -> ProjectDetail:
        # Published documents need no availability decoration. Preserve the parsed
        # object to keep the fast completed-project path allocation-free.
        if attachments:
            return detail
        details = dict(detail.details)
        if project.status:
            details.setdefault("진행현황", project.status)

        public_links: Dict[str, str] = {}
        availability = ""
        if not attachments:
            lowered = normalize_space(html).replace(" ", "")
            ongoing_restriction = "평가진행중인사업" in lowered
            if self._is_in_progress(project) or ongoing_restriction:
                availability = (
                    "진행중 사업은 일반 사업조회 상세화면에 평가서 원문이 아직 공개되지 않을 수 있습니다. "
                    "아래 버튼으로 프로그램 내 [국민참여] 탭(협의진행현황 · 결정내용 공람 · 평가서 초안 공람)으로 "
                    "이동하여 진행현황 및 초안·결정내용 원문을 바로 조회·다운로드할 수 있습니다."
                )
                progress_url = PUBLIC_PROGRESS_URLS.get(project.type)
                decision_url = PUBLIC_DECISION_URLS.get(project.type)
                draft_url = PUBLIC_DRAFT_URLS.get(project.type)
                if progress_url:
                    public_links["협의진행현황"] = progress_url
                if decision_url:
                    public_links["결정내용 공개"] = decision_url
                if draft_url:
                    public_links["평가서 초안 공람"] = draft_url
            else:
                if any(token in lowered for token in ("비공개", "원문을제공하지", "로그인", "열람및인쇄만")):
                    availability = "EIASS에서 이 사업의 원문을 비공개·열람 제한 상태로 제공하고 있습니다."
                else:
                    availability = "이 사업 상세화면에 등록된 원문 문서가 없습니다."
        return replace(
            detail,
            details=details,
            availability_message=availability,
            public_links=public_links,
            source_url=source_url,
        )

    def get_project_detail(self, project: Project) -> Tuple[ProjectDetail, List[Attachment]]:
        if self.parser_registry is DEFAULT_PARSER_REGISTRY:
            cached = SHARED_DETAIL_CACHE.get(
                project,
                ttl_seconds=self.config.search_detail_cache_ttl_seconds,
            )
            if cached is not None:
                self._request_metrics["search_detail_cache_hits"] += 1
                return cached
        # 1) 현행 EIASS 상세주소를 우선 사용한다. 주소 개편 또는 프로젝트별 예외가
        # 있으면 구형 주소로 자동 후퇴한다.
        used_legacy = False
        try:
            response, source_url = self._fetch_detail_response(project)
        except Exception as current_error:
            LOGGER.warning(
                "현행 상세주소 조회 실패, 구형 주소로 재시도: %s / %s",
                project.name, current_error,
            )
            response, source_url = self._fetch_detail_response(project, legacy=True)
            used_legacy = True

        detail, attachments = self.parser_registry.parse_project_detail(response.text, project)

        # 2) 쿠키·Referer 문맥이 부족하거나 첨부 마커를 놓친 약한 응답은 동일 주소에서
        # 한 번만 재시도한다. 명시적인 비공개/진행중 응답은 정상 상태이므로 반복하지 않는다.
        if self._detail_response_needs_retry(detail, attachments, response.text):
            try:
                self._warmup_detail_context(project)
                retry_response, retry_url = self._fetch_detail_response(project, legacy=used_legacy)
                retry_detail, retry_attachments = self.parser_registry.parse_project_detail(
                    retry_response.text, project
                )
                if self._detail_candidate_is_better(
                    retry_detail, retry_attachments, detail, attachments
                ):
                    response, source_url = retry_response, retry_url
                    detail, attachments = retry_detail, retry_attachments
            except Exception as exc:
                LOGGER.debug("사업 상세 문맥 재시도 실패: %s / %s", project.name, exc)

        # 3) 완료사업인데 현행 주소에서 원문이 비어 있으면 구형 상세주소를 한 번 비교한다.
        # 실제 원문 미등록·비공개 사업은 최종 안내문으로 구분한다.
        if not used_legacy and self._should_try_legacy_detail(
            project, detail, attachments, response.text
        ):
            try:
                legacy_response, legacy_url = self._fetch_detail_response(project, legacy=True)
                legacy_detail, legacy_attachments = self.parser_registry.parse_project_detail(
                    legacy_response.text, project
                )
                if self._detail_candidate_is_better(
                    legacy_detail, legacy_attachments, detail, attachments
                ):
                    response, source_url = legacy_response, legacy_url
                    detail, attachments = legacy_detail, legacy_attachments
            except Exception as exc:
                LOGGER.debug("완료사업 구형 상세주소 보조조회 실패: %s / %s", project.name, exc)

        diagnostic_values = [
            value for key, value in detail.details.items()
            if "사업명" not in key.replace(" ", "")
        ]
        validate_detail_html(response.text, project.key, diagnostic_values, len(attachments))
        detail = self._decorate_detail_availability(
            project, detail, attachments, source_url, response.text
        )
        self._store_search_detail(project, detail, attachments)
        return detail, list(attachments)

    @staticmethod
    def _detail_url(project: Project) -> str:
        code = urllib.parse.quote(project.eia_cd)
        sequence = urllib.parse.quote(project.revirpt_seq)
        if project.view_type == "eia":
            return (
                f"{BASE_URL}/biz/eiass/user/eiaInfo.do?"
                f"EIA_CD={code}&EIA_DISC_SEQ={sequence}&view=GIS"
            )
        if project.view_type == "after":
            return (
                f"{BASE_URL}/biz/base/info/afterInfo.do?"
                f"EIA_CD={code}&AES_SEQ={sequence}&view=GIS"
            )
        return (
            f"{BASE_URL}/biz/eiass/user/perInfo.do?"
            f"PER_CD={code}&REVIRPT_SEQ={sequence}&view=GIS"
        )

    @staticmethod
    def _legacy_detail_url(project: Project) -> str:
        code = urllib.parse.quote(project.eia_cd)
        sequence = urllib.parse.quote(project.revirpt_seq)
        if project.view_type == "eia":
            return (
                f"{BASE_URL}/biz/base/info/eiaInfo.do?"
                f"EIA_CD={code}&REVIRPT_SEQ={sequence}"
            )
        if project.view_type == "after":
            return (
                f"{BASE_URL}/biz/eiass/user/afterInfo.do?"
                f"EIA_CD={code}&AES_SEQ={sequence}&view=GIS"
            )
        return (
            f"{BASE_URL}/biz/base/info/perInfo.do?"
            f"PER_CD={code}&REVIRPT_SEQ={sequence}"
        )

    def probe_attachment_filename(self, attachment: Attachment) -> str:
        """Resolve the authoritative remote filename without downloading the full body.

        Current EIASS markup occasionally hides the filename behind a generic link label.
        A streamed GET exposes ``Content-Disposition`` immediately; the response is then
        closed before its body is consumed. This method is used only when the HTML title is
        not filename-like, keeping normal batch scans fast.
        """
        url = DOWNLOAD_URL_TEMPLATE.format(seq=urllib.parse.quote(str(attachment.seq)))
        response = None
        try:
            response = self._request(
                "GET",
                url,
                stream=True,
                headers={"Referer": BASE_URL},
            )
            content_type = (response.headers.get("Content-Type", "") or "").lower()
            if "text/html" in content_type:
                return ""
            return decode_filename_text(
                parse_content_disposition_filename(
                    response.headers.get("Content-Disposition", "")
                )
            )
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass

    @staticmethod
    def _safe_official_referer(value: str) -> str:
        """Use a source page ONLY when it is genuinely on official EIASS HTTPS."""
        try:
            parsed = urllib.parse.urlsplit(str(value or ""))
            if (
                parsed.scheme.lower() == "https"
                and parsed.hostname in {"www.eiass.go.kr", "eiass.go.kr"}
                and (parsed.port is None or parsed.port == 443)
                and parsed.username is None
            ):
                return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))
        except (ValueError, TypeError):
            pass
        return ""

    _STREAMDOCS_ID_RE = re.compile(
        r"(?:streamdocsId=|\"streamdocsId\"\s*:\s*\"|sdId\s*[=:]\s*['\"])([A-Za-z0-9_\-~.%]+)",
        re.I,
    )

    def _fetch_streamdocs_pdf_bytes(
        self,
        seq: str,
        fallback_title: str = "",
        initial_html: str = "",
        source_href: str = "",
        source_page_url: str = "",
        allow_image_assembly: bool = False,
    ) -> Optional[bytes]:
        """Resolve ePapyrus StreamDocs PDF bytes from /common/pdf/view.do (generalView) when direct download returns HTML."""
        import io
        import json

        seq_s = str(seq or "").strip()
        if not seq_s:
            return None
        try:
            from .services.eiass_portal_service import SHARED_PORTAL_COOKIES
            if SHARED_PORTAL_COOKIES and hasattr(self.session, "cookies"):
                self.session.cookies.update(SHARED_PORTAL_COOKIES)
        except Exception:
            pass

        eff_title = normalize_space(fallback_title)
        if not eff_title and source_href:
            m_fn = re.search(r"generalView\s*\(\s*['\"][^'\"]+['\"]\s*,\s*['\"]([^'\"]+)['\"]", source_href, re.I)
            if m_fn:
                eff_title = normalize_space(m_fn.group(1))
        safe_fn = eff_title or f"{seq_s}.pdf"
        official_ref = self._safe_official_referer(source_page_url) or f"{BASE_URL}/partcptn/result/resultSperssView.do"

        sd_ids: List[str] = []
        if initial_html:
            for m_sd in self._STREAMDOCS_ID_RE.finditer(initial_html):
                cand_id = urllib.parse.unquote(m_sd.group(1).strip())
                if cand_id and cand_id not in sd_ids:
                    sd_ids.append(cand_id)

        q_seq = urllib.parse.quote(seq_s)
        q_fn = urllib.parse.quote(safe_fn)
        view_endpoints = (
            ("POST", f"{BASE_URL}/common/pdf/view.do", {
                "data": {
                    "FILE_SEQ": seq_s,
                    "fileSeq": seq_s,
                    "seq": seq_s,
                    "FILE_NM": safe_fn,
                    "fileName": safe_fn,
                    "SYSTEM_NAME": "COMMON",
                    "PA": "1",
                },
                "headers": {
                    "Referer": official_ref,
                    "Origin": BASE_URL,
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                },
            }),
            ("POST", f"{BASE_URL}/common/pdf/view.do", {
                "data": {
                    "FILE_SEQ": seq_s,
                    "fileSeq": seq_s,
                    "FILE_NM": safe_fn,
                    "fileName": safe_fn,
                    "SYSTEM_NAME": "COMMON",
                },
                "headers": {
                    "Referer": official_ref,
                    "Origin": BASE_URL,
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                },
            }),
            ("GET", f"{BASE_URL}/common/pdf/view.do?FILE_SEQ={q_seq}&FILE_NM={q_fn}&SYSTEM_NAME=COMMON", {
                "headers": {"Referer": official_ref},
            }),
            ("GET", f"{BASE_URL}/common/pdf/view.do?fileSeq={q_seq}&fileName={q_fn}&SYSTEM_NAME=COMMON", {
                "headers": {"Referer": official_ref},
            }),
            ("POST", f"{BASE_URL}/common/file/generalView.do", {
                "data": {
                    "FILE_SEQ": seq_s,
                    "fileSeq": seq_s,
                    "FILE_NM": safe_fn,
                    "fileName": safe_fn,
                    "SYSTEM_NAME": "COMMON",
                },
                "headers": {
                    "Referer": official_ref,
                    "Origin": BASE_URL,
                },
            }),
        )

        if not sd_ids:
            for v_method, v_url, v_kw in view_endpoints:
                try:
                    v_resp = self._request(v_method, v_url, **v_kw)
                    raw_v = getattr(v_resp, "content", b"") or (
                        v_resp.text.encode("utf-8", errors="ignore") if hasattr(v_resp, "text") else b""
                    )
                    pdf_pos = raw_v.find(b"%PDF-")
                    if 0 <= pdf_pos <= 256:
                        return raw_v[pdf_pos:]
                    txt_v = getattr(v_resp, "text", "") or raw_v.decode("utf-8", errors="ignore")
                    for m_sd in self._STREAMDOCS_ID_RE.finditer(txt_v):
                        cand_id = urllib.parse.unquote(m_sd.group(1).strip())
                        if cand_id and cand_id not in sd_ids:
                            sd_ids.append(cand_id)
                    if sd_ids:
                        break
                except Exception:
                    continue

        def _extract_page_count(meta_obj: object) -> int:
            if not isinstance(meta_obj, dict):
                return 0
            for k in ("pageCount", "totalPages", "numPages", "page_count", "totalPage", "length"):
                val = meta_obj.get(k)
                if isinstance(val, int) and val > 0:
                    return val
                if isinstance(val, str) and val.isdigit() and int(val) > 0:
                    return int(val)
            if isinstance(meta_obj.get("pages"), list) and len(meta_obj["pages"]) > 0:
                return len(meta_obj["pages"])
            for sub_k in ("document", "data", "info", "result", "pdf"):
                sub_v = meta_obj.get(sub_k)
                if isinstance(sub_v, dict):
                    nested_cnt = _extract_page_count(sub_v)
                    if nested_cnt > 0:
                        return nested_cnt
            return 0

        def _assemble_pages_to_pdf(page_payloads: List[bytes]) -> Optional[bytes]:
            if not page_payloads:
                return None
            # Path A: PyMuPDF (fitz) — insert single-page PDFs or PNG/JPEG streams directly (NEVER call fitz.Pixmap(raw_bytes))
            try:
                try:
                    import pymupdf as fitz  # type: ignore
                except ImportError:
                    import fitz  # type: ignore
                pdf_doc = fitz.open()
                added = 0
                for p_bytes in page_payloads:
                    if p_bytes.startswith(b"%PDF"):
                        sub_doc = fitz.open(stream=p_bytes, filetype="pdf")
                        pdf_doc.insert_pdf(sub_doc)
                        sub_doc.close()
                        added += 1
                    else:
                        w_pt, h_pt = 595.0, 842.0
                        try:
                            from PIL import Image
                            with Image.open(io.BytesIO(p_bytes)) as im_chk:
                                iw, ih = im_chk.size
                                if iw > 0 and ih > 0:
                                    w_pt = 595.0
                                    h_pt = max(400.0, round(595.0 * (ih / float(iw)), 1))
                        except Exception:
                            pass
                        page = pdf_doc.new_page(width=w_pt, height=h_pt)
                        page.insert_image(page.rect, stream=p_bytes)
                        added += 1
                if added > 0:
                    out_b = pdf_doc.tobytes() if hasattr(pdf_doc, "tobytes") else pdf_doc.write()
                    pdf_doc.close()
                    if out_b and out_b.startswith(b"%PDF"):
                        return out_b
                pdf_doc.close()
            except Exception:
                pass

            # Path B: Pillow multi-page PDF writer fallback
            try:
                from PIL import Image
                pil_pages = []
                for p_bytes in page_payloads:
                    if not p_bytes.startswith(b"%PDF"):
                        im = Image.open(io.BytesIO(p_bytes)).convert("RGB")
                        pil_pages.append(im)
                if pil_pages:
                    buf = io.BytesIO()
                    pil_pages[0].save(
                        buf,
                        format="PDF",
                        save_all=True,
                        append_images=pil_pages[1:],
                        resolution=150.0,
                    )
                    out_b = buf.getvalue()
                    if out_b.startswith(b"%PDF"):
                        return out_b
            except Exception:
                pass
            return None

        for sd_id in sd_ids:
            q_id = urllib.parse.quote(sd_id, safe="-_~.")
            viewer_url = f"{BASE_URL}/streamdocs/view/sd;streamdocsId={q_id}"
            try:
                self._request("GET", viewer_url, headers={"Referer": f"{BASE_URL}/common/pdf/view.do"})
            except Exception:
                pass

            stream_urls = (
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}/stream",
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}/contents",
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}/original",
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}/pdf",
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}/download",
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}/file",
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}",
                f"{BASE_URL}/streamdocs/v3/documents/{q_id}/stream",
                f"{BASE_URL}/streamdocs/v2/documents/{q_id}/stream",
                f"{BASE_URL}/streamdocs/v2/documents/{q_id}",
                f"{BASE_URL}/streamdocs/documents/{q_id}",
            )
            doc_meta_json = None
            for s_url in stream_urls:
                try:
                    s_resp = self._request(
                        "GET",
                        s_url,
                        stream=True,
                        headers={"Referer": viewer_url, "Accept": "application/pdf,application/octet-stream,application/json,*/*"},
                    )
                    try:
                        chunks: List[bytes] = []
                        if hasattr(s_resp, "iter_content"):
                            for chk in s_resp.iter_content(chunk_size=262144):
                                if chk:
                                    chunks.append(chk)
                        elif hasattr(s_resp, "content") and isinstance(s_resp.content, (bytes, bytearray)):
                            chunks.append(bytes(s_resp.content))
                        body = b"".join(chunks)
                        pdf_pos = body.find(b"%PDF-")
                        if 0 <= pdf_pos <= 256:
                            return body[pdf_pos:]
                        if doc_meta_json is None and body.lstrip().startswith(b"{"):
                            try:
                                parsed_j = json.loads(body.decode("utf-8", errors="ignore"))
                                if isinstance(parsed_j, dict):
                                    doc_meta_json = parsed_j
                            except Exception:
                                pass
                    finally:
                        if hasattr(s_resp, "close"):
                            s_resp.close()
                except Exception:
                    continue

            # Only server-provided PDF bytes qualify as an EIASS original.
            # Page-image reconstruction is disabled for original downloads.
            if not allow_image_assembly:
                continue
            page_cnt = _extract_page_count(doc_meta_json) if isinstance(doc_meta_json, dict) else 0
            max_pages_to_fetch = min(page_cnt, 50) if page_cnt > 0 else 30

            url_templates = (
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}/pages/{{p}}/stream",
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}/pages/{{p}}/image",
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}/pages/{{p}}/image?resolution=150",
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}/pages/{{p}}/image?dpi=150",
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}/pages/{{p}}/image?width=1240",
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}/pages/{{p}}/image?scale=2.0",
                f"{BASE_URL}/streamdocs/v4/documents/{q_id}/pages/{{p}}/render?dpi=150",
            )

            def _is_valid_page_payload(raw_b: bytes) -> bool:
                if not raw_b or len(raw_b) <= 200:
                    return False
                st = raw_b.lstrip()
                if st.startswith((b"<", b"{", b"[")):
                    return False
                return True

            winning_tpl: Optional[str] = None
            start_idx = 0
            first_payload: Optional[bytes] = None
            for cand_start in (0, 1):
                for tpl in url_templates:
                    try:
                        ir = self._request("GET", tpl.format(p=cand_start), headers={"Referer": viewer_url})
                        ic = getattr(ir, "content", b"")
                        if _is_valid_page_payload(ic):
                            winning_tpl = tpl
                            start_idx = cand_start
                            first_payload = bytes(ic)
                            break
                    except Exception:
                        continue
                if winning_tpl is not None:
                    break

            if winning_tpl is not None and first_payload is not None:
                page_payloads: List[bytes] = [first_payload]
                for p_offset in range(1, max_pages_to_fetch):
                    p_idx = start_idx + p_offset
                    got_page: Optional[bytes] = None
                    try:
                        ir = self._request("GET", winning_tpl.format(p=p_idx), headers={"Referer": viewer_url})
                        ic = getattr(ir, "content", b"")
                        if _is_valid_page_payload(ic):
                            got_page = bytes(ic)
                    except Exception:
                        got_page = None
                    if got_page is None:
                        break
                    page_payloads.append(got_page)

                assembled = _assemble_pages_to_pdf(page_payloads)
                if assembled and assembled.startswith(b"%PDF"):
                    return assembled

        return None

    def download_seq_to_temp(
        self,
        seq: str,
        max_bytes: Optional[int] = None,
        *,
        source_href: str = "",
        source_page_url: str = "",
        fallback_title: str = "",
    ) -> Tuple[Path, bytes, str, str]:
        """Download only a real EIASS PDF, never an inferred or synthesized document.

        The temporary file is removed on every unsuccessful attempt. Real
        StreamDocs PDF responses are allowed, but page images are not
        reconstructed into an allegedly original PDF.
        """
        seq_str = str(seq or "").strip()
        if not seq_str.isdecimal() or not seq_str.isascii():
            raise EIASSDownloadError("EIASS 원본 첨부파일번호(FILE_SEQ)가 확인되지 않았습니다.")
        from .services.eiass_portal_service import SHARED_PORTAL_COOKIES
        from .services.download.integrity import FileIntegrityVerifier
        if SHARED_PORTAL_COOKIES and hasattr(self.session, "cookies"):
            try:
                self.session.cookies.update(SHARED_PORTAL_COOKIES)
            except Exception:
                pass
        url = DOWNLOAD_URL_TEMPLATE.format(seq=urllib.parse.quote(seq_str))
        official_ref = self._safe_official_referer(source_page_url) or f"{BASE_URL}/biz/eiass/user/eiaInfo.do"
        cap = int(max_bytes) if isinstance(max_bytes, (int, float)) and max_bytes > 0 else None
        # Board attachments use a different official endpoint from business
        # files. Reuse the *exact link* present in the verified notice HTML,
        # never the old /common/file/fileDown.do guess (which returns 404).
        board_url = ""
        try:
            parsed_board = urllib.parse.urlsplit(urllib.parse.urljoin(BASE_URL, source_href or ""))
            board_query = urllib.parse.parse_qs(parsed_board.query)
            if (
                parsed_board.scheme == "https"
                and parsed_board.hostname == urllib.parse.urlsplit(BASE_URL).hostname
                and parsed_board.path == "/common/file/downloadBoardFile.do"
                and board_query.get("FILE_SEQ") == [seq_str]
                and board_query.get("SYSTEM_NAME") == ["COMMON"]
            ):
                board_url = urllib.parse.urlunsplit(parsed_board)
        except (ValueError, TypeError):
            pass
        attempts = (("GET", board_url, {"headers": {"Referer": official_ref}}),) if board_url else (
            ("GET", url, {"headers": {"Referer": official_ref}}),
            ("GET", f"{url}&SYSTEM_NAME=COMMON", {"headers": {"Referer": official_ref}}),
            ("POST", f"{BASE_URL}/common/file/downloadFileByFileSeq.do", {"data": {"FILE_SEQ": seq_str, "SYSTEM_NAME": "COMMON"}, "headers": {"Referer": official_ref, "Origin": BASE_URL}}),
            # /common/file/fileDown.do returns 404 on the official page sampled
            # by the user; do not treat it as a valid or proven API endpoint.
        )
        last_problem = "EIASS 서버에서 원본 PDF를 받지 못했습니다."
        first_html = ""
        for idx, (method, endpoint, kwargs) in enumerate(attempts):
            temp_path = None
            response = None
            validated = False
            try:
                if idx:
                    try:
                        self.warmup()
                    except Exception:
                        pass
                response = self._request(method, endpoint, stream=True, **kwargs)
                content_type = str(response.headers.get("Content-Type", ""))
                content_disposition = str(response.headers.get("Content-Disposition", ""))
                fd, temp_name = tempfile.mkstemp(prefix=f"eiass_{seq_str}_", suffix=".bin")
                os.close(fd)
                temp_path = Path(temp_name)
                observed = 0
                hdr = bytearray()
                with temp_path.open("wb") as out:
                    for chunk in response.iter_content(chunk_size=262144):
                        if not chunk:
                            continue
                        observed += len(chunk)
                        if cap is not None and observed > cap:
                            raise EIASSDownloadError("원문 PDF 최대 다운로드 용량을 초과했습니다.")
                        if len(hdr) < 64:
                            hdr.extend(chunk[:64-len(hdr)])
                        out.write(chunk)
                head = bytes(hdr)
                if observed == 0:
                    last_problem = "EIASS 서버에서 빈 파일을 반환했습니다."
                elif looks_like_html(head, content_type):
                    last_problem = "EIASS 서버가 PDF 대신 HTML 안내·접근 제한 화면을 반환했습니다."
                    if not first_html:
                        first_html = temp_path.read_bytes()[:32768].decode("utf-8", errors="ignore")
                elif head.startswith(b"%PDF-"):
                    candidate = Attachment(seq=seq_str, category="원문", title=fallback_title or f"{seq_str}.pdf", ext_guess=".pdf", preview_guess=True)
                    FileIntegrityVerifier().verify(temp_path, head, content_type, candidate)
                    validated = True
                    return temp_path, head, content_type or "application/pdf", content_disposition
                else:
                    last_problem = "서버가 PDF 원문이 아닌 다른 파일 형식을 반환했습니다."
            except EIASSDownloadError as exc:
                last_problem = str(exc)
                if "최대 다운로드" in last_problem:
                    raise
            except Exception as exc:
                last_problem = f"EIASS 원문 요청 실패: {exc}"
            finally:
                if response is not None:
                    try:
                        response.close()
                    except Exception:
                        pass
                if temp_path is not None and not validated:
                    temp_path.unlink(missing_ok=True)
        if first_html or "generalview" in (source_href or "").lower():
            try:
                pdf_bytes = self._fetch_streamdocs_pdf_bytes(
                    seq_str, fallback_title=fallback_title, initial_html=first_html,
                    source_href=source_href, source_page_url=official_ref, allow_image_assembly=False,
                )
                if pdf_bytes and pdf_bytes.startswith(b"%PDF-"):
                    if cap is not None and len(pdf_bytes) > cap:
                        raise EIASSDownloadError("원문 PDF 최대 다운로드 용량을 초과했습니다.")
                    fd, temp_name = tempfile.mkstemp(prefix=f"eiass_{seq_str}_", suffix=".pdf")
                    os.close(fd)
                    temp_path = Path(temp_name)
                    try:
                        temp_path.write_bytes(pdf_bytes)
                        candidate = Attachment(seq=seq_str, category="원문", title=fallback_title or f"{seq_str}.pdf", ext_guess=".pdf", preview_guess=True)
                        FileIntegrityVerifier().verify(temp_path, pdf_bytes[:64], "application/pdf", candidate)
                        return temp_path, pdf_bytes[:64], "application/pdf", ""
                    except Exception:
                        temp_path.unlink(missing_ok=True)
                        raise
            except Exception as exc:
                last_problem = f"{last_problem} StreamDocs 원본 PDF 확인 실패: {exc}"
        raise EIASSDownloadError(last_problem)

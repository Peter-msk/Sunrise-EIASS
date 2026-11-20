# -*- coding: utf-8 -*-
from __future__ import annotations

import threading
import time
from dataclasses import replace
from pathlib import Path
from datetime import datetime
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from typing import Dict, List, Tuple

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
from ..services.detail_cache import SHARED_DETAIL_CACHE
from ..services.search_provider import BusinessSearchProvider
from ..constants import APP_VERSION, REAL_TYPE_NAMES, TYPE_MAPPING
from ..exceptions import EIASSNetworkError
from ..logging_config import LOGGER
from ..search_filters import (
    build_search_plan, criteria_from_search_options, project_agency_filter_result,
    request_options_for_plan,
)
from ..models import Attachment, EIASSConfig, Project, SearchOptions, SearchPlanItem
from ..utils import (
    attachment_has_reliable_filename, attachment_title_contains_keyword,
    clean_agency_display, decode_filename_text,
)
from .base import CancellableWorker


class SearchWorker(CancellableWorker):
    progress = pyqtSignal(str)
    partial_results = pyqtSignal(object)
    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()
    partial_failure = pyqtSignal(str)
    diagnostics_ready = pyqtSignal(object)

    def __init__(self, keyword: str, type_filter: str, search_options: SearchOptions, config: EIASSConfig):
        super().__init__()
        self.keyword = keyword
        self.type_filter = type_filter
        self.search_options = search_options
        self.config = config
        self.criteria = criteria_from_search_options(keyword, type_filter, search_options)
        self.search_plan = build_search_plan(self.criteria)
        self._plan_by_type_label = {
            REAL_TYPE_NAMES[item.evaluation_type]: item
            for item in self.search_plan
        }
        self._clients_lock = threading.RLock()
        self._active_clients: List[EIASSClient] = []
        self._partial_lock = threading.RLock()
        self._partial_by_type: Dict[str, List[Project]] = {}
        self._partial_keys_by_type: Dict[str, set[str]] = {}
        self._progress_lock = threading.RLock()
        self._last_progress_at = 0.0
        self._last_progress_message = ""
        self._metrics_by_type: Dict[str, Dict[str, int]] = {}
        self._page_metrics_by_type: Dict[str, list[dict[str, object]]] = {}
        self._worker_metrics: Dict[str, int] = {
            "agency_explicit_mismatch_rejected": 0,
            "agency_parallel_detail_validations": 0,
            "agency_detail_mismatch_rejected": 0,
            "agency_unresolved_rejected": 0,
            "search_plan_skipped": 0,
            "search_concurrency_reductions": 0,
        }
        self._agency_validation_lock = threading.RLock()
        self._agency_validation_cache: Dict[str, Project | None] = {}
        self.failed_types: List[str] = []
        self.retried_types: List[str] = []
        self.result_count = 0

    def request_cancel(self) -> None:
        super().request_cancel()
        with self._clients_lock:
            clients = list(self._active_clients)
        for client in clients:
            try:
                client.close()
            except Exception:
                pass

    def _emit_progress(self, message: str, *, force: bool = False) -> None:
        """Avoid flooding the Qt event queue during per-project detail validation."""
        now = time.monotonic()
        with self._progress_lock:
            important = any(token in message for token in ("재시도", "실패", "중단", "안전 상한"))
            interval = max(0.0, float(self.config.search_progress_interval_seconds))
            if not (force or important) and now - self._last_progress_at < interval:
                self._last_progress_message = message
                return
            self._last_progress_at = now
            self._last_progress_message = message
        self.progress.emit(message)

    @staticmethod
    def _merge_projects(*groups: List[Project]) -> List[Project]:
        merged: List[Project] = []
        seen: set[str] = set()
        for group in groups:
            for project in group:
                if project.key in seen:
                    continue
                seen.add(project.key)
                merged.append(project)
        return merged

    def _record_partial(self, type_label: str, batch: List[Project]) -> None:
        if not batch or self.is_cancelled():
            return
        with self._partial_lock:
            bucket = self._partial_by_type.setdefault(type_label, [])
            seen = self._partial_keys_by_type.setdefault(type_label, set())
            new_batch = [project for project in batch if project.key not in seen]
            if not new_batch:
                return
            for project in new_batch:
                seen.add(project.key)
                bucket.append(project)
        self.partial_results.emit(new_batch)

    def _partial_snapshot(self, type_label: str) -> List[Project]:
        with self._partial_lock:
            return list(self._partial_by_type.get(type_label, []))

    @staticmethod
    def _is_retryable(exc: Exception) -> bool:
        # requests/urllib3 already retry transient statuses per request. A whole-type
        # retry is useful only for a network/session failure, not for deterministic
        # regex, parser, or HTML-contract errors that would repeat all completed pages.
        return isinstance(exc, EIASSNetworkError)

    def _accumulate_metrics(self, type_label: str, metrics: Dict[str, int]) -> None:
        with self._clients_lock:
            target = self._metrics_by_type.setdefault(type_label, {})
            for key, value in metrics.items():
                target[key] = target.get(key, 0) + int(value)


    def _resolve_unknown_project_agency(self, project: Project) -> Project | None:
        """Resolve one list row's agency through its detail page.

        A dedicated client is used because requests.Session is not shared across
        validation threads.  Unknown or failed validations are rejected when an
        agency filter is active so an unrelated agency can never leak into the UI.
        """
        cached = SHARED_DETAIL_CACHE.get(
            project,
            ttl_seconds=self.config.search_detail_cache_ttl_seconds,
        )
        if cached is not None:
            detail, _attachments = cached
            agency = clean_agency_display(detail.details.get("협의기관", ""))
            match = project_agency_filter_result(agency, self.search_options.organ_cd)
            if match is True:
                return replace(project, agency=agency) if agency and agency != "-" else project
            if match is False:
                with self._agency_validation_lock:
                    self._worker_metrics["agency_detail_mismatch_rejected"] += 1
            else:
                with self._agency_validation_lock:
                    self._worker_metrics["agency_unresolved_rejected"] += 1
            return None
        client = EIASSClient(self.config, cancel_check=self.is_cancelled)
        with self._clients_lock:
            self._active_clients.append(client)
        try:
            if self.is_cancelled():
                return None
            detail, _attachments = client.get_project_detail(project)
            agency = clean_agency_display(detail.details.get("협의기관", ""))
            match = project_agency_filter_result(agency, self.search_options.organ_cd)
            if match is True:
                return replace(project, agency=agency) if agency and agency != "-" else project
            if match is False:
                with self._agency_validation_lock:
                    self._worker_metrics["agency_detail_mismatch_rejected"] += 1
            else:
                with self._agency_validation_lock:
                    self._worker_metrics["agency_unresolved_rejected"] += 1
            return None
        except Exception as exc:
            LOGGER.warning("협의기관 병렬 상세 검증 실패로 제외: %s / %s", project.name, exc)
            with self._agency_validation_lock:
                self._worker_metrics["agency_unresolved_rejected"] += 1
            return None
        finally:
            with self._clients_lock:
                try:
                    self._active_clients.remove(client)
                except ValueError:
                    pass
            client.close()

    def _filter_projects_for_selected_agency(
        self, type_label: str, projects: List[Project]
    ) -> List[Project]:
        """Apply a strict agency filter without restoring the serial N+1 bottleneck.

        Explicit list agencies are compared locally.  Only rows whose agency is
        absent are resolved from detail pages, using a bounded parallel pool.
        Results are cached because the same rows arrive through both partial and
        final search signals.
        """
        organ_cd = self.search_options.organ_cd
        if not organ_cd or not projects:
            return list(projects)

        accepted_by_key: Dict[str, Project] = {}
        unresolved: List[Project] = []
        for project in projects:
            match = project_agency_filter_result(project.agency, organ_cd)
            if match is True:
                accepted_by_key[project.key] = project
                continue
            if match is False:
                with self._agency_validation_lock:
                    self._worker_metrics["agency_explicit_mismatch_rejected"] += 1
                continue
            with self._agency_validation_lock:
                if project.key in self._agency_validation_cache:
                    cached = self._agency_validation_cache[project.key]
                else:
                    cached = ...
            if cached is ...:
                unresolved.append(project)
            elif cached is not None:
                accepted_by_key[project.key] = cached

        if unresolved and not self.is_cancelled():
            max_workers = min(
                max(1, int(self.config.search_detail_workers)),
                max(1, int(self.config.request_max_in_flight)),
                len(unresolved),
            )
            self._emit_progress(
                f"{type_label} 협의기관 정확도 확인 중... {len(unresolved):,}건 / 동시 {max_workers}개",
                force=True,
            )
            with self._agency_validation_lock:
                self._worker_metrics["agency_parallel_detail_validations"] += len(unresolved)
            with ThreadPoolExecutor(
                max_workers=max_workers, thread_name_prefix="eiass-agency-verify"
            ) as executor:
                future_map = {
                    executor.submit(self._resolve_unknown_project_agency, project): project
                    for project in unresolved
                }
                for future in as_completed(future_map):
                    project = future_map[future]
                    if self.is_cancelled():
                        for pending in future_map:
                            pending.cancel()
                        break
                    try:
                        resolved = future.result()
                    except Exception as exc:
                        LOGGER.warning("협의기관 검증 작업 실패로 제외: %s / %s", project.name, exc)
                        resolved = None
                    with self._agency_validation_lock:
                        self._agency_validation_cache[project.key] = resolved
                    if resolved is not None:
                        accepted_by_key[project.key] = resolved

        return [accepted_by_key[p.key] for p in projects if p.key in accepted_by_key]

    def _search_one_type(
        self, type_label: str, plan: SearchPlanItem | None = None
    ) -> List[Project]:
        plan = plan or self._plan_by_type_label.get(type_label)
        if plan is not None and not plan.enabled:
            return []
        request_options = (
            request_options_for_plan(self.search_options, plan)
            if plan is not None
            else self.search_options
        )
        provider = BusinessSearchProvider(self.config, cancel_check=self.is_cancelled)
        client = provider.client
        with self._clients_lock:
            self._active_clients.append(client)
        try:
            def progress(message: str) -> None:
                if self.is_cancelled():
                    raise RuntimeError("작업이 취소되었습니다.")
                self._emit_progress(message)

            def record_verified_batch(batch: List[Project]) -> None:
                # BusinessSearchProvider의 EIASSClient가 검색 단계에서 이미
                # 협의기관·사업구분·진행현황을 함께 판정한다. 여기서 다시 기관
                # 상세를 조회하면 동일 사업마다 두 번째 검증 체인이 생기므로
                # 수신된 정확한 batch를 그대로 기록한다.
                self._record_partial(type_label, batch)

            results = provider.search(
                self.keyword,
                type_label,
                request_options,
                progress,
                batch_callback=record_verified_batch,
            )
            self._page_metrics_by_type.setdefault(type_label, []).extend(
                client.diagnostics_snapshot().get("page_timings", [])
            )
            return self._merge_projects(self._partial_snapshot(type_label), results)
        finally:
            self._accumulate_metrics(type_label, client.metrics_snapshot())
            with self._clients_lock:
                try:
                    self._active_clients.remove(client)
                except ValueError:
                    pass
            client.close()

    def _should_reduce_concurrency(self, type_label: str) -> bool:
        """Use observed failures/latency to lower future plan submissions."""
        metrics = self._metrics_by_type.get(type_label, {})
        if any(metrics.get(key, 0) for key in ("http_429", "http_5xx", "network_failures")):
            return True
        page_timings = self._page_metrics_by_type.get(type_label, [])
        threshold = max(1.0, float(self.config.search_latency_reduce_seconds))
        return any(float(page.get("list_request_seconds", 0.0) or 0.0) >= threshold for page in page_timings)

    def _search_all_types_parallel(self) -> List[Project]:
        enabled_plan = [item for item in self.search_plan if item.enabled]
        skipped_plan = [item for item in self.search_plan if not item.enabled]
        type_labels = [REAL_TYPE_NAMES[item.evaluation_type] for item in enabled_plan]
        if skipped_plan:
            self._worker_metrics["search_plan_skipped"] += len(skipped_plan)
            skipped_names = ", ".join(REAL_TYPE_NAMES[item.evaluation_type] for item in skipped_plan)
            self.partial_failure.emit(
                f"사업유형 미지원 평가구분 제외: {skipped_names}. 지원되는 평가구분 결과만 조회합니다."
            )
        if not type_labels:
            return []

        # Start conservatively.  New work is submitted only after a completed
        # type is observed; a 429/5xx/network failure or latency spike lowers
        # the remaining submission budget to one.
        initial_concurrency = min(
            max(1, int(self.config.search_initial_concurrency)), len(type_labels)
        )
        concurrency_limit = initial_concurrency
        by_type: Dict[str, List[Project]] = {}
        errors: List[Tuple[str, Exception]] = []
        pending_labels = list(type_labels)
        with ThreadPoolExecutor(
            max_workers=initial_concurrency, thread_name_prefix="eiass-search"
        ) as executor:
            future_map = {}

            def submit_available() -> None:
                while pending_labels and len(future_map) < concurrency_limit and not self.is_cancelled():
                    label = pending_labels.pop(0)
                    future_map[executor.submit(self._search_one_type, label)] = label

            submit_available()
            while future_map:
                completed, _pending = wait(
                    list(future_map), return_when=FIRST_COMPLETED
                )
                for future in completed:
                    label = future_map.pop(future)
                    if self.is_cancelled():
                        for pending in future_map:
                            pending.cancel()
                        break
                    reduce_for_error = False
                    try:
                        by_type[label] = future.result()
                    except Exception as exc:
                        # Keep already received pages. Older code discarded them from the
                        # final result and then repeated the whole type from page 1.
                        by_type[label] = self._partial_snapshot(label)
                        errors.append((label, exc))
                        reduce_for_error = True
                        LOGGER.warning("EIASS 평가유형 병렬검색 실패: %s / %s", label, exc)
                    if (reduce_for_error or self._should_reduce_concurrency(label)) and concurrency_limit > 1:
                        concurrency_limit = 1
                        self._worker_metrics["search_concurrency_reductions"] += 1
                        self._emit_progress(
                            "EIASS 응답 지연·오류 감지로 신규 평가구분 검색을 동시 1개로 낮춥니다.",
                            force=True,
                        )
                if self.is_cancelled():
                    break
                submit_available()

        # 일시적 네트워크 오류만 실패 평가유형별 1회 순차 재시도한다.
        final_errors: List[Tuple[str, Exception]] = []
        for label, first_error in errors:
            if self.is_cancelled():
                break
            if not self._is_retryable(first_error):
                final_errors.append((label, first_error))
                continue
            self.retried_types.append(label)
            self._emit_progress(f"{label} 네트워크 실패 항목 1회 재시도 중...", force=True)
            try:
                retry_results = self._search_one_type(label)
                by_type[label] = self._merge_projects(by_type.get(label, []), retry_results)
            except Exception as exc:
                by_type[label] = self._merge_projects(by_type.get(label, []), self._partial_snapshot(label))
                final_errors.append((label, exc))
                LOGGER.warning("EIASS 평가유형 재시도 실패: %s / %s", label, exc)
        errors = final_errors
        self.failed_types = [label for label, _error in errors]

        ordered: List[Project] = []
        seen: set[str] = set()
        for label in type_labels:
            for project in by_type.get(label, []):
                if project.key in seen:
                    continue
                seen.add(project.key)
                ordered.append(project)
        if errors and not ordered and not self.is_cancelled():
            details = "; ".join(f"{label}: {error}" for label, error in errors)
            raise RuntimeError(details)
        if errors and ordered:
            message = f"일부 평가유형 최종 실패 {len(errors)}건 · 수신된 결과 {len(ordered):,}건은 유지합니다."
            self._emit_progress(message, force=True)
            self.partial_failure.emit(message)
        return ordered

    def _search_single_type(self) -> List[Project]:
        plan = next((item for item in self.search_plan if item.enabled), None)
        skipped = [item for item in self.search_plan if not item.enabled]
        if plan is None:
            if skipped:
                self._worker_metrics["search_plan_skipped"] += len(skipped)
                self.partial_failure.emit(
                    f"{REAL_TYPE_NAMES[skipped[0].evaluation_type]}: {skipped[0].skip_reason}"
                )
            return []
        type_label = REAL_TYPE_NAMES[plan.evaluation_type]
        try:
            return self._search_one_type(type_label)
        except Exception as first_error:
            if self.is_cancelled():
                raise
            partial = self._partial_snapshot(type_label)
            if self._is_retryable(first_error):
                self.retried_types.append(type_label)
                self._emit_progress(f"{type_label} 네트워크 실패 항목 1회 재시도 중...", force=True)
                try:
                    retry_results = self._search_one_type(type_label)
                    return self._merge_projects(partial, retry_results)
                except Exception as retry_error:
                    first_error = retry_error
                    partial = self._merge_projects(partial, self._partial_snapshot(type_label))
            if partial:
                self.failed_types = [type_label]
                message = (
                    f"{type_label} 검색이 일부 실패했지만 수신된 결과 "
                    f"{len(partial):,}건은 유지합니다."
                )
                self.partial_failure.emit(message)
                self._emit_progress(message, force=True)
                return partial
            raise first_error

    def _aggregated_metrics(self) -> Dict[str, int]:
        totals: Dict[str, int] = {}
        for metrics in self._metrics_by_type.values():
            for key, value in metrics.items():
                totals[key] = totals.get(key, 0) + int(value)
        with self._agency_validation_lock:
            worker_metrics = dict(self._worker_metrics)
        for key, value in worker_metrics.items():
            totals[key] = totals.get(key, 0) + int(value)
        return totals

    def run(self) -> None:
        started_at = datetime.now()
        started_monotonic = time.monotonic()
        error_message = ""
        results: List[Project] = []
        try:
            enabled_count = sum(1 for item in self.search_plan if item.enabled)
            results = (
                self._search_all_types_parallel()
                if self.type_filter == "전체" or enabled_count > 1
                else self._search_single_type()
            )
            self.result_count = len(results)
            if not self.is_cancelled():
                self.finished_ok.emit(results)
        except Exception as exc:
            error_message = str(exc)
            if not self.is_cancelled():
                self.failed_types = self.failed_types or [self.type_filter]
                self.failed.emit(error_message)
        finally:
            if self.is_cancelled():
                self.cancelled.emit()
            finished_at = datetime.now()
            with self._partial_lock:
                partial_counts = {
                    label: len(items) for label, items in self._partial_by_type.items()
                }
            self.diagnostics_ready.emit({
                "app_version": APP_VERSION,
                "started_at": started_at.isoformat(timespec="seconds"),
                "finished_at": finished_at.isoformat(timespec="seconds"),
                "elapsed_seconds": round(time.monotonic() - started_monotonic, 3),
                "keyword": self.keyword,
                "type_filter": self.type_filter,
                "search_scope": self.search_options.search_scope,
                "search_mode": self.search_options.search_mode,
                "complete_fl": self.search_options.complete_fl,
                "approv_fls": self.search_options.approv_fls,
                "start_year": self.search_options.start_year,
                "end_year": self.search_options.end_year,
                "result_count": len(results),
                "retried_types": list(dict.fromkeys(self.retried_types)),
                "failed_types": list(dict.fromkeys(self.failed_types)),
                "cancelled": self.is_cancelled(),
                "partial_counts_by_type": partial_counts,
                "network_metrics": self._aggregated_metrics(),
                "page_timings": [
                    page
                    for type_code in TYPE_MAPPING.get(self.type_filter, TYPE_MAPPING["전체"])
                    for page in self._page_metrics_by_type.get(REAL_TYPE_NAMES[type_code], [])
                ],
                "error": error_message,
            })


class DetailWorker(CancellableWorker):
    """Legacy-compatible single detail worker.

    The main UI now uses services.detail.DetailFetchService for connection reuse,
    while this class remains for existing imports/tests and batch utilities.
    """

    finished_ok = pyqtSignal(object, object, object)
    failed = pyqtSignal(object, str)

    def __init__(self, project: Project, config: EIASSConfig):
        super().__init__()
        self.project = project
        self.config = config

    def run(self) -> None:
        client = EIASSClient(self.config)
        self._active_client = client
        try:
            detail, attachments = client.get_project_detail(self.project)
            if not self.is_cancelled():
                self.finished_ok.emit(self.project, detail, attachments)
        except Exception as exc:
            if not self.is_cancelled():
                self.failed.emit(self.project, str(exc))
        finally:
            self._active_client = None
            client.close()


class BatchGatherWorker(CancellableWorker):
    progress = pyqtSignal(int, int, str)
    finished_gathering = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, projects: List[Project], keywords: List[str], config: EIASSConfig, detail_cache=None):
        super().__init__()
        self.projects = projects
        self.keywords = keywords
        self.config = config
        self.detail_cache = detail_cache or {}
        self.scan_failures: List[Tuple[Project, str]] = []
        self.scanned_attachment_count = 0
        self.remote_filename_probe_count = 0
        self.remote_filename_probe_failures = 0
        self._scan_local = threading.local()
        self._scan_clients_lock = threading.RLock()
        self._scan_clients: List[EIASSClient] = []

    def request_cancel(self) -> None:
        super().request_cancel()
        with self._scan_clients_lock:
            clients = list(self._scan_clients)
        for client in clients:
            try:
                client.close()
            except Exception:
                pass

    def _client_for_scan_thread(self) -> EIASSClient:
        client = getattr(self._scan_local, "client", None)
        if client is not None:
            return client
        client = EIASSClient(self.config, cancel_check=self.is_cancelled)
        self._scan_local.client = client
        with self._scan_clients_lock:
            self._scan_clients.append(client)
        return client

    def _resolve_remote_filename(
        self, attachment: Attachment
    ) -> Attachment:
        """Replace a generic HTML title with the remote Content-Disposition filename."""
        client = self._client_for_scan_thread()
        self.remote_filename_probe_count += 1
        try:
            remote_name = client.probe_attachment_filename(attachment)
        except Exception as exc:
            self.remote_filename_probe_failures += 1
            LOGGER.debug("Batch filename probe failed for FILE_SEQ %s: %s", attachment.seq, exc)
            return attachment
        remote_name = decode_filename_text(remote_name)
        if not remote_name:
            return attachment
        suffix = Path(remote_name).suffix.lower()
        return replace(
            attachment,
            title=remote_name,
            ext_guess=suffix or attachment.ext_guess,
            preview_guess=(suffix == ".pdf" or attachment.preview_guess),
        )

    def _scan_one(
        self,
        index: int,
        project: Project,
        cached_details: Dict[str, object],
    ) -> Tuple[int, Project, List[Tuple[Project, Attachment, str]], str, int]:
        if self.is_cancelled():
            return index, project, [], "작업이 취소되었습니다.", 0
        try:
            cached = cached_details.get(project.key)
            attachments: List[Attachment] = []
            if cached is not None:
                _detail, cached_attachments = cached
                attachments = list(cached_attachments or [])
            # An empty cached response may be a transient weak-detail response. It must
            # not suppress a fresh scan, otherwise the batch feature finds zero files.
            if not attachments:
                client = self._client_for_scan_thread()
                _detail, attachments = client.get_project_detail(project)
                attachments = list(attachments or [])

            gathered: List[Tuple[Project, Attachment, str]] = []
            matched_sequences: set[str] = set()
            for original in attachments:
                if original.seq in matched_sequences:
                    continue
                attachment = original
                matching_keyword = next(
                    (keyword for keyword in self.keywords
                     if attachment_title_contains_keyword(attachment, keyword)),
                    None,
                )
                # Generic labels such as '보기', '다운로드' or FILE_SEQ_123 do not
                # contain the actual filename. Resolve those headers before deciding.
                if matching_keyword is None and not attachment_has_reliable_filename(attachment):
                    attachment = self._resolve_remote_filename(attachment)
                    matching_keyword = next(
                        (keyword for keyword in self.keywords
                         if attachment_title_contains_keyword(attachment, keyword)),
                        None,
                    )
                if matching_keyword is not None:
                    gathered.append((project, attachment, matching_keyword))
                    matched_sequences.add(attachment.seq)
            return index, project, gathered, "", len(attachments)
        except Exception as exc:
            return index, project, [], str(exc), 0

    def run(self) -> None:
        total = len(self.projects)
        if total == 0:
            self.finished_gathering.emit([])
            return

        gathered_by_index: Dict[int, List[Tuple[Project, Attachment, str]]] = {}
        cached_details: Dict[str, object] = {}
        try:
            # Snapshot cache references once. The previous implementation called the
            # shared LRU mapping from every scan iteration and then waited 150 ms even
            # for cache hits, adding 15 seconds per 100 projects before network time.
            for project in self.projects:
                cached = self.detail_cache.get(project.key)
                if cached is None:
                    cached = SHARED_DETAIL_CACHE.get(
                        project,
                        ttl_seconds=self.config.search_detail_cache_ttl_seconds,
                    )
                if cached is not None:
                    cached_details[project.key] = cached

            max_workers = min(max(1, int(self.config.batch_scan_workers)), total)
            self.progress.emit(0, total, f"상세문서 스캔 준비 중... 동시 작업 {max_workers}개")
            with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="eiass-batch-scan") as executor:
                future_map = {
                    executor.submit(self._scan_one, index, project, cached_details): (index, project)
                    for index, project in enumerate(self.projects)
                }
                completed = 0
                for future in as_completed(future_map):
                    if self.is_cancelled():
                        for pending in future_map:
                            pending.cancel()
                        break
                    index, project = future_map[future]
                    try:
                        scan_result = future.result()
                        if len(scan_result) == 4:  # compatibility with legacy tests/adapters
                            result_index, selected, matches, error = scan_result
                            scanned_count = 0
                        else:
                            result_index, selected, matches, error, scanned_count = scan_result
                    except Exception as exc:
                        result_index, selected, matches, error, scanned_count = index, project, [], str(exc), 0
                    self.scanned_attachment_count += scanned_count
                    if error and error != "작업이 취소되었습니다.":
                        self.scan_failures.append((selected, error))
                        LOGGER.warning("Batch scan failed for %s: %s", selected.name, error)
                    if matches:
                        gathered_by_index[result_index] = matches
                    completed += 1
                    self.progress.emit(
                        completed,
                        total,
                        f"[{completed}/{total}] {selected.name} 스캔 완료 · 원문 {scanned_count}건 / 일치 {len(matches)}건",
                    )

            if self.is_cancelled():
                return
            gathered: List[Tuple[Project, Attachment, str]] = []
            for index in range(total):
                gathered.extend(gathered_by_index.get(index, []))
            failure_suffix = (
                f" · 상세조회 실패 {len(self.scan_failures)}개 사업"
                if self.scan_failures else ""
            )
            self.progress.emit(
                total,
                total,
                f"스캔 완료. 원문 {self.scanned_attachment_count}건 확인 / "
                f"파일명 일치 {len(gathered)}건{failure_suffix}.",
            )
            self.finished_gathering.emit(gathered)
        except Exception as exc:
            if not self.is_cancelled():
                self.failed.emit(str(exc))
        finally:
            with self._scan_clients_lock:
                clients = list(self._scan_clients)
                self._scan_clients.clear()
            for client in clients:
                try:
                    client.close()
                except Exception:
                    pass



class ReviewPackageGatherWorker(CancellableWorker):
    """Resolve all attachments for checked projects before package creation."""

    progress = pyqtSignal(int, int, str)
    finished_gathering = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, projects: List[Project], config: EIASSConfig, detail_cache=None):
        super().__init__()
        self.projects = list(projects)
        self.config = config
        self.detail_cache = detail_cache or {}
        self.scan_failures: List[Tuple[Project, str]] = []
        self._local = threading.local()
        self._clients_lock = threading.RLock()
        self._clients: List[EIASSClient] = []

    def request_cancel(self) -> None:
        super().request_cancel()
        with self._clients_lock:
            clients = list(self._clients)
        for client in clients:
            try:
                client.close()
            except Exception:
                pass

    def _client_for_thread(self) -> EIASSClient:
        client = getattr(self._local, "client", None)
        if client is None:
            client = EIASSClient(self.config, cancel_check=self.is_cancelled)
            self._local.client = client
            with self._clients_lock:
                self._clients.append(client)
        return client

    def _resolve_one(self, index: int, project: Project, cached_details: Dict[str, object]):
        if self.is_cancelled():
            return index, project, None, [], "작업이 취소되었습니다."
        try:
            cached = cached_details.get(project.key)
            if cached is not None:
                detail, attachments = cached
                if attachments:
                    return index, project, detail, list(attachments), ""
            detail, attachments = self._client_for_thread().get_project_detail(project)
            return index, project, detail, list(attachments or []), ""
        except Exception as exc:
            return index, project, None, [], str(exc)

    def run(self) -> None:
        total = len(self.projects)
        if not total:
            self.finished_gathering.emit([])
            return
        cached_details: Dict[str, object] = {}
        for project in self.projects:
            cached = self.detail_cache.get(project.key)
            if cached is None:
                cached = SHARED_DETAIL_CACHE.get(
                    project,
                    ttl_seconds=self.config.search_detail_cache_ttl_seconds,
                )
            if cached is not None:
                cached_details[project.key] = cached
        resolved_by_index: Dict[int, Tuple[Project, object, List[Attachment]]] = {}
        try:
            max_workers = min(max(1, int(self.config.batch_scan_workers)), total)
            with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="eiass-review-package") as executor:
                future_map = {
                    executor.submit(self._resolve_one, index, project, cached_details): (index, project)
                    for index, project in enumerate(self.projects)
                }
                completed = 0
                for future in as_completed(future_map):
                    if self.is_cancelled():
                        for pending in future_map:
                            pending.cancel()
                        return
                    index, project = future_map[future]
                    try:
                        result_index, selected, detail, attachments, error = future.result()
                    except Exception as exc:
                        result_index, selected, detail, attachments, error = index, project, None, [], str(exc)
                    if error:
                        self.scan_failures.append((selected, error))
                    elif detail is not None:
                        resolved_by_index[result_index] = (selected, detail, attachments)
                    completed += 1
                    self.progress.emit(
                        completed, total,
                        f"[{completed}/{total}] {selected.name} 원문 {len(attachments)}건 확인",
                    )
            resolved = [resolved_by_index[index] for index in range(total) if index in resolved_by_index]
            self.finished_gathering.emit(resolved)
        except Exception as exc:
            if not self.is_cancelled():
                self.failed.emit(str(exc))
        finally:
            with self._clients_lock:
                clients = list(self._clients)
                self._clients.clear()
            for client in clients:
                try:
                    client.close()
                except Exception:
                    pass

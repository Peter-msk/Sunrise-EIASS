# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

@dataclass(frozen=True)
class EIASSConfig:
    timeout_connect: float = 5.0
    timeout_read: float = 60.0
    retry_total: int = 3
    retry_backoff: float = 0.7
    # A user-selected page is one actual EIASS list page.  Keep the default
    # conservative so an empty or broad condition cannot turn into a long
    # background crawl.
    max_pages: int = 5
    page_size: int = 100
    detailed_filter_page_size: int = 25
    max_results_per_type: int = 10_000
    request_delay_seconds: float = 0.05
    # EIASS 전체 클라이언트가 공유하는 보수적 요청 제어값이다. 서버의
    # 허용량을 추정하거나 탐지를 피하기 위한 값이 아니라, 동시 요청 폭주와
    # 재시도 겹침을 막기 위한 고정 운영정책이다.
    request_max_in_flight: int = 4
    request_min_interval_seconds: float = 0.12
    search_detail_cache_entries: int = 512
    search_detail_cache_ttl_seconds: float = 1800.0
    # 상세조건 검증용 로컬 워커 폭. 전체 EIASS 요청 게이트가 별도로
    # 4개까지 조절하므로 유형별 검색이 겹쳐도 서버 요청은 4개를 넘지 않는다.
    search_detail_workers: int = 4
    search_progress_interval_seconds: float = 0.12
    # Type-level SearchPlan execution starts conservatively and can reduce to
    # one after EIASS overload/latency signals.  This scope is search-only and
    # does not retune download or other product executors.
    search_initial_concurrency: int = 2
    search_latency_reduce_seconds: float = 8.0
    batch_scan_workers: int = 2
    download_concurrency: int = 2
    download_connector_limit: int = 4
    download_chunk_size: int = 256 * 1024
    download_retry_total: int = 4
    download_retry_backoff: float = 1.0
    max_preview_bytes: int = 150 * 1024 * 1024
    @property
    def timeout(self) -> Tuple[float, float]:
        return (self.timeout_connect, self.timeout_read)

@dataclass(frozen=True)
class SearchOptions:
    complete_fl: str = ""
    approv_fls: str = "0,1,2,3"
    organ_cd: str = ""
    nrvr_fl: str = ""
    # UI and presets keep the Sunrise canonical business type.  EIASS-specific
    # ``biz_gubun_cd`` is resolved only for one evaluation-type request.
    business_type_id: str = ""
    biz_gubun_cd: str = ""
    search_mode: str = "contains"
    search_scope: str = "all_fields"
    exclude_keywords: str = ""
    start_year: str = ""
    end_year: str = ""
    open_fl: str = ""
    wnch_fl: str = ""
    climate_fl: str = ""
    climate_eia_fl: str = ""
    period_basis: str = ""

    def __post_init__(self) -> None:
        c_val = self.climate_eia_fl or self.climate_fl
        if c_val:
            object.__setattr__(self, "climate_fl", c_val)
            object.__setattr__(self, "climate_eia_fl", c_val)


@dataclass(frozen=True)
class SearchCriteria:
    """User-level search contract, independent from EIASS request parameter names."""

    keyword: str = ""
    evaluation_types: Tuple[str, ...] = ()
    agency_id: Optional[str] = None
    business_type_id: Optional[str] = None
    status_id: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    open_fl: Optional[str] = None
    wnch_fl: Optional[str] = None
    climate_fl: Optional[str] = None
    period_basis: Optional[str] = None


@dataclass(frozen=True)
class SearchPlanItem:
    """One concrete EIASS request scope derived from ``SearchCriteria``."""

    evaluation_type: str
    keyword: str = ""
    agency_code: Optional[str] = None
    business_type_code: Optional[str] = None
    enabled: bool = True
    skip_reason: Optional[str] = None
    climate_fl: Optional[str] = None

@dataclass(frozen=True)
class Project:
    type: str
    name: str
    agency: str
    date: str
    view_type: str
    eia_cd: str
    revirpt_seq: str
    status: str = ""
    # 검색목록에 표시되는 사업구분을 보존한다.  EIASS 목록에 값이 없을
    # 때만 상세 페이지 검증으로 내려가도록 하여 불필요한 N+1 요청을 줄인다.
    business_category: str = ""
    completion_date: str = ""
    hearing_schedule: str = ""
    climate_eia: str = ""
    source_url: str = ""
    @property
    def key(self) -> str:
        return f"{self.type}|{self.view_type}|{self.eia_cd}|{self.revirpt_seq}"

@dataclass(frozen=True)
class ProjectDetail:
    group: int = 1
    details: Dict[str, str] = field(default_factory=dict)
    availability_message: str = ""
    public_links: Dict[str, str] = field(default_factory=dict)
    source_url: str = ""

@dataclass(frozen=True)
class Attachment:
    seq: str
    category: str
    title: str
    ext_guess: str = ""
    preview_guess: bool = False
    source_href: str = ""
    # The actual EIASS HTML page where this attachment link was observed.
    # This is NOT an original-PDF download URL. Only use as HTTP Referer.
    source_page_url: str = ""
    # Public-detail route captured from the official EIASS list.  This is a
    # web *view* action, never a PDF download endpoint.
    official_view_action: str = ""
    official_view_form: str = ""

@dataclass(frozen=True)
class DownloadResult:
    seq: str
    title: str
    ok: bool
    file_path: str = ""
    size_bytes: int = 0
    content_type: str = ""
    sha256: str = ""
    integrity_status: str = ""
    error: str = ""
    skipped: bool = False
    existing_file: bool = False

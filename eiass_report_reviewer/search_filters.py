# -*- coding: utf-8 -*-
from __future__ import annotations

import re
import unicodedata
from dataclasses import replace
from functools import lru_cache
from typing import Dict, List, Tuple

from .constants import (
    BIZ_OPTIONS_EIA, BIZ_OPTIONS_PER, BIZ_OPTIONS_SMALL,
    ORG_OPTIONS, TYPE_MAPPING, WNCH_OPTIONS_GENERAL, WNCH_OPTIONS_SMALL,
)
from .models import ProjectDetail, SearchCriteria, SearchOptions, SearchPlanItem
from .utils import clean_agency_display, normalize_space


_BUSINESS_TYPE_DEFINITIONS: Tuple[Tuple[str, str, Dict[str, str]], ...] = (
    ("CITY_DEVELOPMENT", "도시개발", {"S": "AAA", "E": "A", "P": "AAA"}),
    ("INDUSTRIAL_COMPLEX", "산업입지", {"S": "AAB", "E": "B", "P": "AAB"}),
    ("ENERGY", "에너지", {"S": "AAC", "E": "C", "P": "AAC"}),
    ("PORT", "항만건설", {"S": "AAD", "E": "D", "P": "AAD"}),
    ("ROAD", "도로", {"S": "AAE", "M": "B00B", "E": "E", "P": "AAE"}),
    ("WATER_RESOURCES", "수자원개발", {"S": "AAF", "E": "F", "P": "AAF"}),
    ("RAILWAY", "철도", {"S": "AAG", "E": "G", "P": "AAG"}),
    ("AIRPORT", "공항건설", {"S": "AAH", "E": "H", "P": "AAH"}),
    ("RIVER", "하천이용", {"S": "AAI", "E": "I", "P": "AAI"}),
    ("RECLAMATION", "매립", {"S": "AAJ", "E": "J", "P": "AAJ"}),
    ("TOURISM", "관광개발", {"S": "AAK", "E": "K", "P": "AAK"}),
    ("REGIONAL_DEVELOPMENT", "지역개발", {"S": "AAL", "E": "M", "P": "AAL"}),
    ("SPORTS", "체육시설", {"S": "AAM", "E": "N", "P": "AAM"}),
    ("WASTE", "폐기물", {"S": "AAN", "E": "O", "P": "AAN"}),
    ("DEFENSE", "국방시설", {"S": "AAO", "E": "P", "P": "AAO"}),
    ("EXTRACTION", "채취", {"S": "AAP", "E": "Q", "P": "AAP"}),
    ("FOREST_DEVELOPMENT", "산지개발", {"S": "AAQ", "E": "L", "P": "AAQ"}),
    ("FACTORY", "공장", {"M": "B00A"}),
    ("HOUSING", "주택", {"M": "B00C"}),
    ("ENVIRONMENTAL_INFRA", "환경기초시설", {"M": "B00D"}),
    ("POWER_FACILITY", "전력설비", {"M": "B00E"}),
    ("SPORTS_TOURISM", "체육/관광시설", {"M": "B00F"}),
    ("AGGREGATE_RECLAMATION_MINE", "골재/매립/광산", {"M": "B00G"}),
    ("PUBLIC_WATERS_RECLAMATION", "공유수면 매립", {"M": "B00H"}),
    ("INFRASTRUCTURE", "기반시설", {"M": "B00I"}),
    ("OTHER", "기타", {"S": "", "M": "B00Z", "E": "Z", "P": ""}),
)
BUSINESS_TYPE_API_CODES: Dict[str, Dict[str, str]] = {
    business_type_id: dict(codes)
    for business_type_id, _label, codes in _BUSINESS_TYPE_DEFINITIONS
}
BUSINESS_TYPE_LABELS: Dict[str, str] = {
    business_type_id: label
    for business_type_id, label, _codes in _BUSINESS_TYPE_DEFINITIONS
}

_LIST_BUSINESS_CATEGORY_ALIASES: Dict[str, Dict[str, str]] = {
    "E": {
        "도시의개발": "A",
        "도시개발": "A",
        "산업입지및": "B",
        "산업입지및산": "B",
        "산업입지및산업단지의조성": "B",
        "에너지개발": "C",
        "항만건설": "D",
        "항만의건설": "D",
        "도로의건설": "E",
        "도로건설": "E",
        "수자원의개": "F",
        "수자원의개발": "F",
        "철도(도시철": "G",
        "철도의건설": "G",
        "공항또는": "H",
        "공항또는비행": "H",
        "하천의이용": "I",
        "하천의이용및": "I",
        "개간및공": "J",
        "개간및공유수": "J",
        "관광단지의": "K",
        "산지의개발": "L",
        "특정지역의": "M",
        "체육시설의": "N",
        "폐기물처리시": "O",
        "국방군사시": "P",
        "국방군사시설": "P",
        "국방군사시설의설치": "P",
        "토석모래": "Q",
        "토석모래자갈": "Q",
        "토석모래자갈광물등의채취": "Q",
    },
    "M": {
        "체육/관광시": "B00F",
        "골재/매립/광": "B00G",
        "공유수면매립": "B00H",
    },
    "S": {
        "도시관리계획": "AAA",
        "도시기본계획": "AAA",
        "택지개발예정": "AAA",
        "공업지역기본": "AAB",
        "도로정비기본": "AAE",
        "도로건설관리": "AAE",
        "하천기본계획": "AAI",
        "소하천정비종": "AAI",
        "유역하수도정": "AAN",
        "하수도정비기": "AAN",
        "가축분뇨관리": "AAN",
        "폐기물처리기": "AAN",
    },
    "P": {
        "도시관리계획": "AAA",
        "도시기본계획": "AAA",
        "하천기본계획": "AAI",
        "도로정비기본": "AAE",
        "도로": "AAE",
        "철도": "AAG",
        "공항": "AAH",
        "항만": "AAD",
        "하천": "AAI",
        "수자원": "AAF",
        "공장": "B00A",
        "주택": "B00C",
        "환경기초시설": "B00D",
        "전력설비": "B00E",
        "체육/관광시설": "B00F",
        "체육/관광시": "B00F",
        "골재/매립/광산": "B00G",
        "골재/매립/광": "B00G",
        "공유수면매립": "B00H",
        "공유수면매": "B00H",
        "기반시설": "B00I",
    },
}


@lru_cache(maxsize=128)
def evaluation_type_codes(type_filter: str) -> Tuple[str, ...]:
    """Return the actual EIASS evaluation types, never a synthetic 'all' request."""
    return tuple(TYPE_MAPPING.get(normalize_space(type_filter) or "전체", TYPE_MAPPING["전체"]))


@lru_cache(maxsize=512)
def resolve_business_type_code(business_type_id: str, evaluation_type: str) -> str | None:
    if not business_type_id:
        return ""
    code = BUSINESS_TYPE_API_CODES.get(business_type_id, {}).get(evaluation_type)
    return code or None


@lru_cache(maxsize=512)
def canonical_business_type_from_api_code(type_filter: str, api_code: str) -> str:
    api_code = normalize_space(api_code)
    type_code = primary_type_code(type_filter)
    if not api_code or not type_code:
        return ""
    for business_type_id, codes in BUSINESS_TYPE_API_CODES.items():
        if codes.get(type_code) == api_code:
            return business_type_id
    return ""


def canonical_business_options_for_type_filter(type_filter: str) -> List[Tuple[str, str]]:
    target_codes = evaluation_type_codes(type_filter)
    options: List[Tuple[str, str]] = [("전체", "")]
    for business_type_id, label, codes in _BUSINESS_TYPE_DEFINITIONS:
        if any(codes.get(type_code) for type_code in target_codes):
            options.append((label, business_type_id))
    return options


def business_type_label(business_type_id: str) -> str:
    return BUSINESS_TYPE_LABELS.get(business_type_id, "전체")


def wnch_options_for_type_filter(type_filter: str) -> List[Tuple[str, str]]:
    code = primary_type_code(type_filter)
    if code == "A":
        return [("전체", "")]
    if code == "M":
        return list(WNCH_OPTIONS_SMALL)
    return list(WNCH_OPTIONS_GENERAL)


@lru_cache(maxsize=256)
def normalize_open_fl_for_api(open_fl: str) -> str:
    token = normalize_space(open_fl).upper()
    if token in {"Y", "공개", "원문공개"}:
        return "Y"
    if token in {"N", "비공개", "원문비공개"}:
        return "N"
    return ""


@lru_cache(maxsize=256)
def normalize_wnch_fl_for_api(wnch_fl: str, type_code: str = "") -> str:
    token = normalize_space(wnch_fl)
    alias_map = {
        "평가서(본안)": "평가서",
        "본안": "평가서",
        "본협의": "평가서",
        "본사업": "평가서",
        "1": "초안",
        "2": "평가서",
        "3": "재협의",
        "4": "변경협의",
        "5": "약식평가",
    }
    token = alias_map.get(token, token)
    if type_code == "A":
        return ""
    if type_code == "M" and token == "약식평가":
        return ""
    allowed = {"초안", "평가서", "재협의", "약식평가", "변경협의"}
    return token if token in allowed else ""


@lru_cache(maxsize=256)
def normalize_climate_fl_for_api(climate_fl: str, type_code: str = "") -> str:
    if type_code and type_code not in {"S", "E"}:
        return ""
    token = normalize_space(climate_fl).upper()
    if token in {"Y", "유", "대상", "해당", "대상(포함)"}:
        return "Y"
    if token in {"N", "무", "비대상", "해당없음"}:
        return "N"
    return ""


@lru_cache(maxsize=256)
def normalize_period_basis(period_basis: str, type_code: str = "") -> str:
    if type_code == "A":
        return "apply"
    token = normalize_space(period_basis).lower()
    if token in {"consult", "completion", "협의년도", "협의완료년도", "협의일", "완료일", "협의년도 기준"}:
        return "consult"
    return "apply"


def criteria_from_search_options(
    keyword: str,
    type_filter: str,
    options: SearchOptions,
) -> SearchCriteria:
    business_type_id = options.business_type_id or canonical_business_type_from_api_code(
        type_filter, options.biz_gubun_cd
    )
    type_codes = evaluation_type_codes(type_filter)
    status_id = options.approv_fls if type_codes == ("A",) else options.complete_fl
    climate_fl = normalize_climate_fl_for_api(options.climate_fl or options.climate_eia_fl)
    if normalize_space(type_filter) == "기후변화영향평가" and not climate_fl:
        climate_fl = "Y"
    return SearchCriteria(
        keyword=normalize_space(keyword),
        evaluation_types=type_codes,
        agency_id=options.organ_cd or None,
        business_type_id=business_type_id or None,
        status_id=status_id or None,
        start_date=options.start_year or None,
        end_date=options.end_year or None,
        open_fl=normalize_open_fl_for_api(options.open_fl) or None,
        wnch_fl=normalize_wnch_fl_for_api(options.wnch_fl) or None,
        climate_fl=climate_fl or None,
        period_basis=normalize_period_basis(options.period_basis) if options.period_basis else None,
    )


def build_search_plan(criteria: SearchCriteria) -> Tuple[SearchPlanItem, ...]:
    target_types = criteria.evaluation_types or tuple(TYPE_MAPPING["전체"])
    plan: List[SearchPlanItem] = []
    for type_code in target_types:
        if criteria.climate_fl in {"Y", "N"} and type_code not in {"S", "E"}:
            plan.append(SearchPlanItem(
                evaluation_type=type_code,
                keyword=criteria.keyword,
                agency_code=criteria.agency_id,
                enabled=False,
                skip_reason="기후변화영향평가 조건은 전략환경영향평가·환경영향평가에서만 지원됩니다.",
            ))
            continue
        if criteria.wnch_fl and type_code == "A":
            plan.append(SearchPlanItem(
                evaluation_type=type_code,
                keyword=criteria.keyword,
                agency_code=criteria.agency_id,
                enabled=False,
                skip_reason="평가단계(진행구분) 조건은 사후환경영향조사에서 지원되지 않습니다.",
            ))
            continue
        if criteria.wnch_fl == "약식평가" and type_code == "M":
            plan.append(SearchPlanItem(
                evaluation_type=type_code,
                keyword=criteria.keyword,
                agency_code=criteria.agency_id,
                enabled=False,
                skip_reason="약식평가 진행구분은 소규모환경영향평가에서 지원되지 않습니다.",
            ))
            continue
        business_type_code = resolve_business_type_code(
            criteria.business_type_id or "", type_code
        )
        if criteria.business_type_id and business_type_code is None:
            plan.append(SearchPlanItem(
                evaluation_type=type_code,
                keyword=criteria.keyword,
                agency_code=criteria.agency_id,
                enabled=False,
                skip_reason="선택한 사업유형은 이 평가구분에서 지원되지 않습니다.",
            ))
            continue
        plan.append(SearchPlanItem(
            evaluation_type=type_code,
            keyword=criteria.keyword,
            agency_code=criteria.agency_id,
            business_type_code=business_type_code,
            climate_fl=criteria.climate_fl,
        ))
    return tuple(plan)


def request_options_for_plan(options: SearchOptions, plan: SearchPlanItem) -> SearchOptions:
    norm_climate = normalize_climate_fl_for_api(
        options.climate_fl or options.climate_eia_fl or (plan.climate_fl or ""),
        plan.evaluation_type,
    )
    return replace(
        options,
        organ_cd=plan.agency_code or "",
        business_type_id=options.business_type_id,
        biz_gubun_cd=plan.business_type_code or "",
        open_fl=normalize_open_fl_for_api(options.open_fl),
        wnch_fl=normalize_wnch_fl_for_api(options.wnch_fl, plan.evaluation_type),
        climate_fl=norm_climate,
        climate_eia_fl=norm_climate,
        period_basis=normalize_period_basis(options.period_basis, plan.evaluation_type) if options.period_basis else "",
    )


@lru_cache(maxsize=128)
def primary_type_code(type_filter: str) -> str:
    codes = TYPE_MAPPING.get(normalize_space(type_filter) or "전체", [])
    return codes[0] if len(codes) == 1 else ""


def business_options_for_type_filter(type_filter: str) -> List[Tuple[str, str]]:
    code = primary_type_code(type_filter)
    if code in {"S", "P"}:
        return BIZ_OPTIONS_PER
    if code == "M":
        return BIZ_OPTIONS_SMALL
    if code == "E":
        return BIZ_OPTIONS_EIA
    return [("전체", "")]


def label_for_code(options: List[Tuple[str, str]], code: str) -> str:
    for label, value in options:
        if value == code:
            return label
    return "전체"


@lru_cache(maxsize=256)
def normalize_complete_fl_for_api(complete_fl: str) -> str:
    complete_fl = normalize_space(complete_fl)
    if complete_fl in {"Y", "완료"}:
        return "완료"
    if complete_fl in {"N", "진행중"}:
        return "진행중"
    return ""


@lru_cache(maxsize=256)
def approv_fls_from_complete_fl(complete_fl: str) -> str:
    normalized = normalize_complete_fl_for_api(complete_fl)
    if normalized == "완료":
        return "3"
    if normalized == "진행중":
        return "0,1,2"
    return "0,1,2,3"


_CHANGE_STAGE_RE = re.compile(r"변경\d+차")


@lru_cache(maxsize=4096)
def normalize_project_status(status: str) -> str:
    compact = normalize_space(status).replace(" ", "")
    if not compact or compact == "-":
        return ""
    if compact in {"완료", "협의완료"}:
        return ""
    completion_marker = "완료" in compact and "미완료" not in compact
    main_stage = any(marker in compact for marker in ("본협의", "본안", "평가서")) and "초안" not in compact
    change_stage = (
        "변경협의" in compact
        or bool(_CHANGE_STAGE_RE.search(compact))
        or compact.startswith("변경")
    )
    if completion_marker and (main_stage or change_stage):
        return "완료"
    return "진행중"


_AGENCY_ALIASES = {
    "환경부": "기후에너지환경부",
    "기후환경부": "기후에너지환경부",
    "전남광주통합특별시": "전남광주통합특별시청",
    "광주전남통합특별시청": "전남광주통합특별시청",
}
_AGENCY_LABELS = tuple(
    sorted(
        {label for label, code in ORG_OPTIONS if code} | set(_AGENCY_ALIASES),
        key=len,
        reverse=True,
    )
)
_AGENCY_STAGE_WORDS = (
    "변경협의본안", "변경협의보완", "변경협의초안", "변경협의", "본협의",
    "재협의", "약식평가", "초안", "평가서", "본안", "보완", "재보완",
    "정보입력중", "검토중", "정보반려", "승인완료", "협의완료",
    "진행중", "진행", "완료", "반려", "취하", "철회",
)
_MIDDLE_DOT_RE = re.compile(r"[·ㆍ]")
_AGENCY_NOISE_RE = re.compile(r"[().\[\]{}:：,;/|·\-_=~]+")


@lru_cache(maxsize=8192)
def _compact_text(value: str) -> str:
    return unicodedata.normalize("NFKC", normalize_space(value)).replace(" ", "")


@lru_cache(maxsize=8192)
def _compact_category_text(value: str) -> str:
    return _MIDDLE_DOT_RE.sub("", _compact_text(value))


for _t_code, _t_opts in (
    ("E", BIZ_OPTIONS_EIA),
    ("M", BIZ_OPTIONS_SMALL),
    ("S", BIZ_OPTIONS_PER),
    ("P", BIZ_OPTIONS_PER),
):
    _bucket = _LIST_BUSINESS_CATEGORY_ALIASES.setdefault(_t_code, {})
    for _lbl, _cd in _t_opts:
        if not _cd:
            continue
        for _var in (_lbl, _lbl[:6], _lbl.replace(" ", "")[:6], _lbl.replace("·", "ㆍ")[:6]):
            _key = _compact_category_text(_var)
            if _key and _key not in _bucket:
                _bucket[_key] = _cd

_EXTRA_PER_ALIASES = {
    "도시의개발": "AAA", "도시개발사업": "AAA", "군관리계획": "AAA", "도시군관리계획": "AAA", "지구단위계획": "AAA",
    "산업입지및산업단지의조성": "AAB", "산업입지및": "AAB", "산업단지": "AAB", "산업입지": "AAB", "일반산업단지": "AAB", "농공단지": "AAB",
    "에너지개발": "AAC", "에너지": "AAC", "전원개발": "AAC",
    "항만의건설": "AAD", "항만건설": "AAD", "항만시설": "AAD",
    "도로의건설": "AAE", "도로건설": "AAE", "도로": "AAE",
    "수자원의개발": "AAF", "수자원개발": "AAF",
    "철도(도시철도포함)의건설": "AAG", "철도의건설": "AAG", "철도건설": "AAG", "철도": "AAG",
    "공항또는비행장의건설": "AAH", "공항건설": "AAH", "공항": "AAH",
    "하천의이용및개발": "AAI", "하천이용": "AAI", "하천개발": "AAI",
    "개간및공유수면의매립": "AAJ", "공유수면매립": "AAJ", "개간매립": "AAJ", "매립": "AAJ",
    "관광단지의개발": "AAK", "관광단지개발": "AAK", "관광개발": "AAK",
    "특정지역의개발": "AAL", "특정지역개발": "AAL", "지역개발": "AAL",
    "체육시설의설치": "AAM", "체육시설설치": "AAM", "체육시설": "AAM",
    "폐기물처리시설및분뇨처리시설의설치": "AAN", "폐기물처리시설": "AAN", "폐기물": "AAN",
    "국방군사시설의설치": "AAO", "국방군사시설": "AAO", "국방시설": "AAO",
    "토석모래자갈광물등의채취": "AAP", "광물채취": "AAP", "채취": "AAP",
    "산지의개발": "AAQ", "산지개발": "AAQ",
}
for _tc in ("S", "P"):
    _b = _LIST_BUSINESS_CATEGORY_ALIASES.setdefault(_tc, {})
    for _k, _v in _EXTRA_PER_ALIASES.items():
        _b.setdefault(_compact_category_text(_k), _v)
for _k_e, _v_e in (
    ("산업단지", "B"), ("산업입지", "B"), ("에너지", "C"), ("도로", "E"),
    ("수자원개발", "F"), ("철도건설", "G"), ("철도", "G"), ("공항건설", "H"),
    ("하천이용", "I"), ("하천개발", "I"), ("공유수면매립", "J"), ("매립", "J"),
    ("관광개발", "K"), ("산지개발", "L"), ("지역개발", "M"), ("체육시설", "N"),
    ("폐기물", "O"), ("폐기물처리시설", "O"), ("국방시설", "P"), ("채취", "Q"),
):
    _LIST_BUSINESS_CATEGORY_ALIASES["E"].setdefault(_compact_category_text(_k_e), _v_e)



@lru_cache(maxsize=4096)
def _agency_suffix_is_metadata(value: str) -> bool:
    compact = _compact_text(value)
    if not compact:
        return True
    for word in _AGENCY_STAGE_WORDS:
        compact = compact.replace(word, "")
    compact = _CHANGE_STAGE_RE.sub("", compact)
    compact = _AGENCY_NOISE_RE.sub("", compact)
    return not compact


@lru_cache(maxsize=8192)
def normalize_agency_name(value: str) -> str:
    text = unicodedata.normalize("NFKC", normalize_space(value))
    if not text:
        return ""
    compact = text.replace(" ", "")
    found = []
    for label in _AGENCY_LABELS:
        canonical = _AGENCY_ALIASES.get(label, label)
        if label in compact and canonical not in found:
            found.append(canonical)
    if len(found) > 1:
        return "__ambiguous_agency__"
    if len(found) == 1:
        label = found[0]
        remainder = compact.replace(label, "")
        for alias, canonical in _AGENCY_ALIASES.items():
            if canonical == label:
                remainder = remainder.replace(alias, "")
        if _agency_suffix_is_metadata(remainder):
            return label
        return compact
    if _agency_suffix_is_metadata(compact):
        return ""
    return _compact_text(clean_agency_display(text))


@lru_cache(maxsize=8192)
def project_agency_filter_result(project_agency: str, organ_cd: str) -> bool | None:
    if not organ_cd:
        return True
    expected = label_for_code(ORG_OPTIONS, organ_cd)
    if expected == "전체":
        return True
    actual = normalize_agency_name(project_agency)
    if not actual or actual == "-":
        return None
    expected_normalized = normalize_agency_name(expected)
    if actual == expected_normalized:
        return True
    return False


def project_matches_agency_filter(project_agency: str, organ_cd: str) -> bool:
    return project_agency_filter_result(project_agency, organ_cd) is not False


@lru_cache(maxsize=4096)
def detail_matches_nrvr_filter(value: str, nrvr_fl: str) -> bool | None:
    if not nrvr_fl:
        return True
    normalized = normalize_space(value)
    compact = normalized.replace(" ", "")
    if not compact or compact == "-":
        return None

    explicit = re.search(
        r"대상여부\s*[:：]?\s*(해당없음|비대상|부과대상|해당|유|무|Y|N)(?=\s|부과여부|$)",
        normalized,
        flags=re.I,
    )
    if explicit:
        token = explicit.group(1).upper()
        actual = "N" if token in {"해당없음", "비대상", "무", "N"} else "Y"
        return actual == nrvr_fl

    compact = compact.replace("생태계보전부담금", "")
    compact = compact.replace("대상여부", "").replace("부과여부", "")
    compact = compact.strip("-:/|,()[]")
    if not compact:
        return None

    negative_markers = ("해당없음", "비대상", "미부과", "부과없음", "아니오", "무")
    positive_markers = ("부과대상", "대상부과", "해당", "대상", "부과", "예", "유")
    if any(marker in compact for marker in negative_markers):
        actual = "N"
    elif any(marker in compact for marker in positive_markers):
        actual = "Y"
    else:
        return None
    return actual == nrvr_fl


@lru_cache(maxsize=8192)
def detail_matches_business_filter(value: str, type_filter: str, biz_gubun_cd: str) -> bool | None:
    if not biz_gubun_cd:
        return True
    actual = normalize_space(value)
    if not actual or actual == "-":
        return None
    options = business_options_for_type_filter(type_filter)
    expected = label_for_code(options, biz_gubun_cd)
    if expected == "전체":
        return True
    actual_compact = _compact_category_text(actual)
    expected_compact = _compact_category_text(expected)
    if actual_compact == expected_compact:
        return True
    type_code = primary_type_code(type_filter)
    alias_code = _LIST_BUSINESS_CATEGORY_ALIASES.get(type_code, {}).get(actual_compact)
    if alias_code is not None:
        return alias_code == biz_gubun_cd
    return False


@lru_cache(maxsize=8192)
def list_matches_business_filter(value: str, type_filter: str, biz_gubun_cd: str) -> bool | None:
    direct = detail_matches_business_filter(value, type_filter, biz_gubun_cd)
    if direct is True or direct is None:
        return direct
    type_code = primary_type_code(type_filter)
    actual_compact = _compact_category_text(value)
    known_top_labels = {
        _compact_category_text(label)
        for label, code in business_options_for_type_filter(type_filter)
        if code
    }
    alias_map = _LIST_BUSINESS_CATEGORY_ALIASES.get(type_code, {})
    if actual_compact in known_top_labels or actual_compact in alias_map:
        return False
    if type_code in {"S", "P"}:
        return None
    return False


@lru_cache(maxsize=4096)
def project_matches_wnch_filter(status: str, type_code_or_wnch: str, wnch_fl: str | None = None) -> bool | None:
    actual_wnch = type_code_or_wnch if wnch_fl is None else wnch_fl
    raw_wnch = normalize_space(actual_wnch)
    if not raw_wnch:
        return True
    compact = _compact_text(status)
    if not compact or compact in {"-", "완료", "진행중", "협의완료"}:
        return None
    if raw_wnch in {"1", "초안"}:
        return "초안" in compact and "변경협의" not in compact
    if raw_wnch in {"2", "평가서", "본안"}:
        return (
            any(token in compact for token in ("본협의", "본안", "평가서"))
            and "초안" not in compact
            and "변경" not in compact
            and "재협의" not in compact
            and "약식" not in compact
        )
    if raw_wnch in {"3", "재협의"}:
        return "재협의" in compact
    if raw_wnch in {"4", "변경협의"}:
        return "변경협의" in compact or bool(_CHANGE_STAGE_RE.search(compact)) or compact.startswith("변경")
    if raw_wnch in {"5", "약식평가"}:
        return "약식" in compact
    normalized = normalize_wnch_fl_for_api(raw_wnch)
    if normalized == "초안":
        return "초안" in compact and "변경협의" not in compact
    if normalized == "평가서":
        return (
            any(token in compact for token in ("본협의", "본안", "평가서"))
            and "초안" not in compact
            and "변경" not in compact
            and "재협의" not in compact
            and "약식" not in compact
        )
    if normalized == "재협의":
        return "재협의" in compact
    if normalized == "약식평가":
        return "약식" in compact
    if normalized == "변경협의":
        return "변경협의" in compact or bool(_CHANGE_STAGE_RE.search(compact)) or compact.startswith("변경")
    return None


def detail_matches_wnch_filter(detail: ProjectDetail, list_status: str, wnch_fl: str) -> bool | None:
    normalized = normalize_wnch_fl_for_api(wnch_fl)
    if not normalized:
        return True
    candidates = (
        detail.details.get("사업 등록 유형", ""),
        detail.details.get("사업등록유형", ""),
        detail.details.get("진행구분", ""),
        detail.details.get("진행현황", ""),
        list_status,
    )
    for candidate in candidates:
        result = project_matches_wnch_filter(candidate, normalized)
        if result is not None:
            return result
    return None


@lru_cache(maxsize=4096)
def detail_matches_open_fl_filter(value: str, open_fl: str) -> bool | None:
    normalized = normalize_open_fl_for_api(open_fl)
    if not normalized:
        return True
    compact = _compact_text(value)
    if not compact or compact == "-":
        return None
    if "비공개" in compact or compact in {"N", "무", "미공개"}:
        actual = "N"
    elif "공개" in compact or compact in {"Y", "유"}:
        actual = "Y"
    else:
        return None
    return actual == normalized


@lru_cache(maxsize=4096)
def detail_matches_climate_eia_filter(value: str, climate_fl: str) -> bool | None:
    normalized = normalize_climate_fl_for_api(climate_fl)
    if not normalized:
        return True
    compact = _compact_text(value)
    if not compact or compact == "-":
        return None
    if any(token in compact for token in ("해당없음", "비대상", "무", "N", "미해당")):
        actual = "N"
    elif any(token in compact for token in ("해당", "대상", "유", "Y")):
        actual = "Y"
    else:
        return None
    return actual == normalized


def detail_matches_climate_filter(detail: ProjectDetail, climate_fl: str) -> bool | None:
    raw = (
        detail.details.get("기후변화영향평가", "")
        or detail.details.get("기후변화영향평가 대상여부", "")
    )
    return detail_matches_climate_eia_filter(raw, climate_fl)


_YEAR_RE = re.compile(r"(?:19|20)\d{2}")


@lru_cache(maxsize=1024)
def year_range_bounds(value: str, *, start: bool) -> int | None:
    text = normalize_space(value)
    if not text:
        return None
    if text == "82~1999":
        return 1982 if start else 1999
    match = _YEAR_RE.search(text)
    return int(match.group(0)) if match else None


@lru_cache(maxsize=4096)
def extract_project_year(value: str) -> int | None:
    text = normalize_space(value)
    if not text:
        return None
    match = _YEAR_RE.search(text)
    return int(match.group(0)) if match else None


@lru_cache(maxsize=8192)
def project_matches_year_range(value: str, start_year: str, end_year: str) -> bool | None:
    if not start_year and not end_year:
        return True
    actual = extract_project_year(value)
    if actual is None:
        return None
    lower = year_range_bounds(start_year, start=True)
    upper = year_range_bounds(end_year, start=False)
    if lower is not None and upper is not None and lower > upper:
        lower, upper = upper, lower
    if lower is not None and actual < lower:
        return False
    if upper is not None and actual > upper:
        return False
    return True

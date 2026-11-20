# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Tuple

from .storage_paths import LOCAL_DATA_ROOT

APP_NAME = "Sunrise EIASS"
APP_TITLE = APP_NAME
APP_VERSION = "4.7.0"
RELEASE_CODE = "AUTHENTIC_PDF_ORIGINALS_4_7_0"
APP_ID = "SUNRISE-EIASS-WIN-DESKTOP"
APP_PUBLISHER = "Sunrise Group"
PACKAGE_KIND = "onefile"
# Keep the historical compatibility name in the public manifest so legacy
# v4.5.3+ clients can consume the v4.6.1 release.  The actual user-delivered
# onefile artifact uses the fixed, space-free name below.
OFFICIAL_EXE_NAME = "Sunrise EIASS.exe"
OFFICIAL_RELEASE_EXE_NAME = "Sunrise.EIASS.exe"
GITHUB_REPOSITORY_URL = "https://github.com/Peter-msk/Sunrise-EIASS"
GITHUB_RAW_BASE_URL = "https://raw.githubusercontent.com/Peter-msk/Sunrise-EIASS/main"
UPDATE_MANIFEST_URL = f"{GITHUB_RAW_BASE_URL}/latest.json"
NOTICE_URL = f"{GITHUB_RAW_BASE_URL}/notice.txt"
RELEASE_PAGE_URL = "https://github.com/Peter-msk/Sunrise-EIASS/releases/latest"
UPDATE_ALLOWED_HOSTS = (
    "peter-msk.github.io",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
    "githubusercontent.com",
    "raw.githubusercontent.com",
)
BASE_URL = "https://www.eiass.go.kr"
SEARCH_API_URL = f"{BASE_URL}/searchApi/search.do"
DOWNLOAD_URL_TEMPLATE = f"{BASE_URL}/common/file/downloadFileByFileSeq.do?FILE_SEQ={{seq}}"
DEFAULT_DOWNLOAD_DIR = Path.home() / "Downloads"
APP_DATA_DIR = LOCAL_DATA_ROOT
LOG_FILE = APP_DATA_DIR / "sunrise_eiass.log"
CRASH_FILE = APP_DATA_DIR / "last_crash.txt"
UPDATE_STAGING_DIR = APP_DATA_DIR / "updates"
DIAGNOSTIC_BUNDLE_DIR = APP_DATA_DIR / "diagnostics"
DOWNLOAD_INDEX_DB = APP_DATA_DIR / "download_index.sqlite3"
PROJECT_LIBRARY_FILE = APP_DATA_DIR / "project_library.json"
RECENT_PROJECTS_FILE = APP_DATA_DIR / "recent_projects.json"

SEARCH_TYPE_OPTIONS: List[str] = [
    "전체",
    "전략환경영향평가",
    "환경영향평가",
    "소규모환경영향평가",
    "사후환경영향조사",
    "사전환경성검토서",
    "기후변화영향평가",
]
TYPE_MAPPING: Dict[str, List[str]] = {
    "전체": ["S", "M", "E", "A", "P"],
    "전략환경영향평가": ["S"],
    "소규모환경영향평가": ["M"],
    "환경영향평가": ["E"],
    "사후환경영향조사": ["A"],
    "사전환경성검토": ["P"],
    "사전환경성검토서": ["P"],
    "기후변화영향평가": ["S", "E"],
}

SEARCH_MODE_OPTIONS: List[Tuple[str, str]] = [
    ("전체 문자열 포함", "contains"),
    ("정확히 일치", "exact"),
    ("모든 단어 포함", "all_words"),
    ("하나 이상의 단어 포함", "any_words"),
    ("정규식", "regex"),
]
SEARCH_SCOPE_OPTIONS: List[Tuple[str, str]] = [
    ("통합항목", "all_fields"),
    ("사업명만", "project_name"),
]
RESULT_PAGE_SIZE = 50
HTML_DIAGNOSTIC_DIR = APP_DATA_DIR / "html_diagnostics"

REAL_TYPE_NAMES: Dict[str, str] = {
    "S": "전략환경영향평가", "M": "소규모환경영향평가", "E": "환경영향평가",
    "A": "사후환경영향조사", "P": "사전환경성검토",
}


PUBLIC_PROGRESS_URLS: Dict[str, str] = {
    "전략환경영향평가": f"{BASE_URL}/partcptn/state/stateSperssList.do",
    "소규모환경영향평가": f"{BASE_URL}/partcptn/state/stateMperssList.do",
    "환경영향평가": f"{BASE_URL}/partcptn/state/stateEiassList.do",
    "사전환경성검토": f"{BASE_URL}/partcptn/state/statePerssList.do",
}
PUBLIC_DRAFT_URLS: Dict[str, str] = {
    "전략환경영향평가": f"{BASE_URL}/partcptn/choan/choanSperssList.do",
    "환경영향평가": f"{BASE_URL}/partcptn/choan/choanEiassList.do",
}
PUBLIC_DECISION_URLS: Dict[str, str] = {
    "전략환경영향평가": f"{BASE_URL}/partcptn/result/resultSperssList.do",
    "환경영향평가": f"{BASE_URL}/partcptn/result/resultEiassList.do",
}
EIASS_EXTERNAL_SERVICE_URLS: Dict[str, Tuple[str, str]] = {
    "system_intro": ("환경영향평가제도안내", f"{BASE_URL}/inform/system/intro.do"),
    "law_info": ("환경영향평가 법령정보", f"{BASE_URL}/inform/law/lawList.do"),
    "write_guide": ("평가서 작성가이드라인", f"{BASE_URL}/inform/write/writeList.do"),
    "monitoring_network": ("측정망연계", f"{BASE_URL}/inform/reference/resourceSite.do"),
    "statistics_status": ("협의현황 조회", f"{BASE_URL}/statistic/statusList.do"),
    "statistics_register": ("협의대장 조회", f"{BASE_URL}/statistic/registerListPopNew.do"),
    "part_state": ("국민참여 협의진행현황", f"{BASE_URL}/partcptn/state/stateEiassList.do"),
    "part_result": ("평가항목 결정내용 공람", f"{BASE_URL}/partcptn/result/resultEiassList.do"),
    "part_choan": ("평가서 초안 공람", f"{BASE_URL}/partcptn/choan/choanEiassList.do"),
    "notice_board": ("사용자지원 공지사항", f"{BASE_URL}/partcptn/board/notice/noticeList.do"),
    "qna_board": ("사용자지원 Q&A", f"{BASE_URL}/partcptn/board/qna/qnaList.do"),
    "faq_board": ("사용자지원 FAQ", f"{BASE_URL}/partcptn/board/faq/faqList.do"),
    "tutorial": ("사용자지원 튜토리얼", f"{BASE_URL}/html/tutorial/menual_part01.html"),
    "eiagis": ("EIAGIS 지리정보", "https://eiagis.eiass.go.kr/"),
}

STATUS_OPTIONS_GENERAL: List[Tuple[str, str]] = [("전체", ""), ("완료", "완료"), ("진행중", "진행중")]
STATUS_OPTIONS_AFTER: List[Tuple[str, str]] = [("전체", "0,1,2,3"), ("승인완료", "3"), ("정보입력중", "0"), ("검토중", "1"), ("정보반려", "2")]
ORG_OPTIONS: List[Tuple[str, str]] = [
    ("전체", ""), ("기후에너지환경부", "ME"), ("한강유역환경청", "HG"),
    ("낙동강유역환경청", "ND"), ("금강유역환경청", "GG"), ("영산강유역환경청", "YS"),
    ("원주지방환경청", "WJ"), ("대구지방환경청", "DG"), ("전북지방환경청", "JJ"),
    ("강원특별자치도청", "GW"), ("전북특별자치도청", "JB"), ("제주특별자치도청", "JE"),
    ("전남광주통합특별시청", "JG"),
]
NRVR_OPTIONS: List[Tuple[str, str]] = [("전체", ""), ("유", "Y"), ("무", "N")]
OPEN_FL_OPTIONS: List[Tuple[str, str]] = [("전체", ""), ("공개", "Y"), ("비공개", "N")]
WNCH_OPTIONS_GENERAL: List[Tuple[str, str]] = [
    ("전체", ""), ("초안", "초안"), ("평가서(본안)", "평가서"),
    ("재협의", "재협의"), ("약식평가", "약식평가"), ("변경협의", "변경협의"),
]
WNCH_OPTIONS_SMALL: List[Tuple[str, str]] = [
    ("전체", ""), ("초안", "초안"), ("평가서(본안)", "평가서"),
    ("재협의", "재협의"), ("변경협의", "변경협의"),
]
CLIMATE_EIA_OPTIONS: List[Tuple[str, str]] = [("전체", ""), ("대상(포함)", "Y"), ("비대상", "N")]
PERIOD_BASIS_OPTIONS: List[Tuple[str, str]] = [("접수년도 기준", "apply"), ("협의년도 기준", "consult")]
BIZ_OPTIONS_PER: List[Tuple[str, str]] = [
    ("전체", ""), ("도시개발", "AAA"), ("산업입지", "AAB"), ("에너지", "AAC"),
    ("항만건설", "AAD"), ("도로건설", "AAE"), ("수자원개발", "AAF"),
    ("철도건설", "AAG"), ("공항건설", "AAH"), ("하천이용", "AAI"),
    ("매립", "AAJ"), ("관광개발", "AAK"), ("지역개발", "AAL"),
    ("체육시설", "AAM"), ("폐기물", "AAN"), ("국방시설", "AAO"),
    ("채취", "AAP"), ("산지개발", "AAQ"),
]
BIZ_OPTIONS_SMALL: List[Tuple[str, str]] = [
    ("전체", ""), ("공장", "B00A"), ("도로", "B00B"), ("주택", "B00C"),
    ("환경기초시설", "B00D"), ("전력설비", "B00E"), ("체육/관광시설", "B00F"),
    ("골재/매립/광산", "B00G"), ("공유수면 매립", "B00H"), ("기반시설", "B00I"),
    ("기타", "B00Z"),
]
BIZ_OPTIONS_EIA: List[Tuple[str, str]] = [
    ("전체", ""), ("도시의 개발", "A"), ("산업입지 및 산업단지의 조성", "B"),
    ("에너지개발", "C"), ("항만건설", "D"), ("도로의 건설", "E"),
    ("수자원의 개발", "F"), ("철도(도시철도 포함)의 건설", "G"),
    ("공항 또는 비행장의 건설", "H"), ("하천의 이용 및 개발", "I"),
    ("개간 및 공유수면의 매립", "J"), ("관광단지의 개발", "K"),
    ("산지의 개발", "L"), ("특정지역의 개발", "M"), ("체육시설의 설치", "N"),
    ("폐기물처리시설 및 분뇨처리시설의 설치", "O"), ("국방·군사시설의 설치", "P"),
    ("토석·모래·자갈·광물 등의 채취", "Q"), ("기타", "Z"),
]
TAB_NAMES = ["전략환경영향평가", "소규모환경영향평가", "환경영향평가", "사후환경영향조사", "사전환경성검토"]
DOC_FILTER_ALL = "전체 문서"
DOC_FILTER_NONE = "머리말 없음"
DOC_HEADWORD_ORDER: List[str] = [
    "초안", "본안", "보완", "재보완",
    "변경협의본안", "변경협의보완",
    "보완 1차", "보완 2차",
]
DOC_STATIC_HEADWORDS: Dict[str, str] = {
    "초안": "초안", "본안": "본안", "보완": "보완", "재보완": "재보완",
    "변경협의본안": "변경협의본안", "변경협의보완": "변경협의보완",
    "변경협의초안": "변경협의초안",
}
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10)),
}

ORGAN_CODE_TO_NAME = {code: label for label, code in ORG_OPTIONS if code}

WNCH_OPTIONS_EIA = WNCH_OPTIONS_GENERAL
WNCH_OPTIONS_PER = WNCH_OPTIONS_SMALL

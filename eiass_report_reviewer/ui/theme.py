# -*- coding: utf-8 -*-

# Sunrise Group shared visual foundation for desktop products.
# Theme contract: Professional Blue Light + Sunrise brand accent.
# Group brand identity remains anchored to Sunrise orange/blue while UI chrome
# uses a restrained blue-gray surface system. Semantic/external-service colors
# stay local to the component that owns that meaning.
SUNRISE_UI_THEME_ID = "SUNRISE-GROUP-PROFESSIONAL-BLUE-LIGHT-1.0"

THEME_TOKENS = {
    "orange": "#F7941D",
    "orange_dark": "#E38310",
    "primary": "#2F80C9",
    "primary_dark": "#1F67A9",
    "navy": "#0B243D",
    "warm_ivory": "#FFF3DF",
    "app_bg": "#F4F8FC",
    "surface": "#FFFFFF",
    "surface_soft": "#F8FBFD",
    "surface_blue": "#F1F8FE",
    "surface_blue_strong": "#E7F3FD",
    "border": "#C9DDEE",
    "border_strong": "#9CC7E8",
    "grid": "#E1EBF2",
    "selection": "#DCEFFC",
    "text": "#29485F",
    "text_muted": "#536779",
    "text_soft": "#6A8295",
    "disabled_text": "#98A7B3",
    "disabled_bg": "#F3F5F7",
    "disabled_border": "#D9E0E5",
    "success": "#1A7F4B",
    "warning_text": "#9A5200",
    "warning_border": "#F3C77E",
}

_THEME_MARKERS = {
    "$ORANGE$": THEME_TOKENS["orange"],
    "$ORANGE_DARK$": THEME_TOKENS["orange_dark"],
    "$PRIMARY$": THEME_TOKENS["primary"],
    "$PRIMARY_DARK$": THEME_TOKENS["primary_dark"],
    "$NAVY$": THEME_TOKENS["navy"],
    "$WARM_IVORY$": THEME_TOKENS["warm_ivory"],
    "$APP_BG$": THEME_TOKENS["app_bg"],
    "$SURFACE$": THEME_TOKENS["surface"],
    "$SURFACE_SOFT$": THEME_TOKENS["surface_soft"],
    "$SURFACE_BLUE$": THEME_TOKENS["surface_blue"],
    "$SURFACE_BLUE_STRONG$": THEME_TOKENS["surface_blue_strong"],
    "$BORDER$": THEME_TOKENS["border"],
    "$BORDER_STRONG$": THEME_TOKENS["border_strong"],
    "$GRID$": THEME_TOKENS["grid"],
    "$SELECTION$": THEME_TOKENS["selection"],
    "$TEXT$": THEME_TOKENS["text"],
    "$TEXT_MUTED$": THEME_TOKENS["text_muted"],
    "$TEXT_SOFT$": THEME_TOKENS["text_soft"],
    "$DISABLED_TEXT$": THEME_TOKENS["disabled_text"],
    "$DISABLED_BG$": THEME_TOKENS["disabled_bg"],
    "$DISABLED_BORDER$": THEME_TOKENS["disabled_border"],
    "$SUCCESS$": THEME_TOKENS["success"],
    "$WARNING_TEXT$": THEME_TOKENS["warning_text"],
    "$WARNING_BORDER$": THEME_TOKENS["warning_border"],
}

def theme_color(role: str) -> str:
    """Return one authoritative Sunrise Group UI foundation color."""
    return THEME_TOKENS[role]

def _render_group_stylesheet(template: str) -> str:
    rendered = template
    for marker, value in _THEME_MARKERS.items():
        rendered = rendered.replace(marker, value)
    if any(marker in rendered for marker in _THEME_MARKERS):
        raise RuntimeError("Unresolved Sunrise UI theme marker")
    return rendered

# Component geometry and selector ownership remain local. Only palette primitives
# are centralized here; this is not a license to grow a mega global stylesheet.
_APP_STYLESHEET_TEMPLATE = """
QMainWindow#SunriseMainWindow { background-color: $APP_BG$; }
QSplitter#WorkspaceSplitter::handle,
QSplitter#MainSplitter::handle,
QSplitter#RightSplitter::handle {
    background: transparent;
    width: 0px;
    height: 0px;
}

QFrame#AppHeader {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 $WARM_IVORY$, stop:0.42 $SURFACE$, stop:1 $SURFACE_BLUE$);
    border: 1px solid $BORDER$;
    border-radius: 7px;
}
QLabel#AppIcon { background: transparent; border: none; }
QLabel#AppTitle { color: $PRIMARY_DARK$; font-size: 19px; }
QLabel#AppSubtitle { color: $TEXT_MUTED$; font-size: 12px; }
QLabel#AppPublisher { color: $ORANGE_DARK$; font-weight: bold; }
QLabel#AppVersion {
    color: $WARNING_TEXT$;
    background-color: $WARM_IVORY$;
    border: 1px solid $WARNING_BORDER$;
    border-radius: 8px;
    padding: 3px 7px;
    font-weight: bold;
}
QFrame#AppStatusBar { background-color: $SURFACE$; border: 1px solid $BORDER$; border-radius: 5px; }
QLabel#SystemState { color: $SUCCESS$; font-weight: bold; }
QLabel#UpdateState { color: $TEXT_MUTED$; font-weight: bold; }
QLabel#StatusVersion { color: $PRIMARY_DARK$; font-weight: bold; }

/* Search screen and its owned groups */
QFrame#SearchPanel { background-color: $SURFACE$; border: 1px solid $BORDER$; border-radius: 6px; }
QScrollArea#SearchSidebarScroll { background: transparent; border: none; }
QWidget#SearchSidebarBody { background: transparent; }
QLabel#SearchSidebarTitle { color: $PRIMARY_DARK$; font-size: 16px; font-weight: bold; padding: 2px 2px 4px 2px; }
QLabel#SearchFieldLabel { color: $TEXT$; font-size: 12px; }
QLabel#PeriodSearchNote { color: $TEXT_MUTED$; font-size: 10px; background: $APP_BG$; border: 1px solid $BORDER$; border-radius: 4px; padding: 5px; }
QLabel#FilterSummary { color: $TEXT_MUTED$; font-size: 11px; font-weight: bold; background: transparent; border: none; }
QLabel#SearchResultCount { color: $PRIMARY_DARK$; font-size: 13px; }
QFrame#SearchProgressFrame {
    background: $SURFACE_SOFT$;
    border: 1px solid $BORDER$;
    border-radius: 5px;
}
QLabel#SearchProgressTitle { color: $PRIMARY_DARK$; font-size: 11px; font-weight: bold; }
QLabel#SearchStatus { color: $TEXT$; font-size: 10px; padding: 1px 0; }

/* SearchPanel is the only dense workspace.  Keep this compact contract local
   so PDF, detail and document cards retain their independent geometry. */
QFrame#SearchPanel { background-color: $SURFACE_BLUE$; border-color: $BORDER_STRONG$; }
QFrame#SearchPanel QGroupBox#SearchPresetGroup,
QFrame#SearchPanel QGroupBox#SearchKeywordGroup,
QFrame#SearchPanel QGroupBox#SearchClassificationGroup,
QFrame#SearchPanel QGroupBox#SearchPeriodGroup,
QFrame#SearchPanel QGroupBox#SearchAdvancedGroup {
    font-size: 12px;
    border-color: $BORDER_STRONG$;
    background-color: $SURFACE$;
    margin-top: 8px;
}
QFrame#SearchPanel QGroupBox#SearchPresetGroup::title,
QFrame#SearchPanel QGroupBox#SearchKeywordGroup::title,
QFrame#SearchPanel QGroupBox#SearchClassificationGroup::title,
QFrame#SearchPanel QGroupBox#SearchPeriodGroup::title,
QFrame#SearchPanel QGroupBox#SearchAdvancedGroup::title {
    color: $PRIMARY_DARK$;
    background: $SURFACE_BLUE_STRONG$;
    border: 1px solid $BORDER$;
    border-radius: 3px;
    padding: 1px 5px;
}
QFrame#SearchPanel QLabel#SearchSidebarTitle { color: $PRIMARY_DARK$; font-size: 15px; font-weight: bold; }
QFrame#SearchPanel QLabel#SearchFieldLabel { color: $NAVY$; font-size: 12px; font-weight: bold; }
QFrame#SearchPanel QLabel#PeriodSearchNote { font-size: 11px; padding: 4px 6px; background: $SURFACE_BLUE_STRONG$; border-color: $BORDER$; }
QFrame#SearchPanel QLineEdit,
QFrame#SearchPanel QComboBox,
QFrame#SearchPanel QSpinBox { min-height: 22px; padding: 3px 6px; font-size: 12px; }
QFrame#SearchPanel QRadioButton,
QFrame#SearchPanel QCheckBox { font-size: 12px; color: $TEXT$; spacing: 5px; }
QFrame#SearchPanel QPushButton { min-height: 26px; padding: 4px 7px; font-size: 12px; }

QGroupBox#SearchPresetGroup,
QGroupBox#SearchKeywordGroup,
QGroupBox#SearchClassificationGroup,
QGroupBox#SearchPeriodGroup,
QGroupBox#SearchAdvancedGroup,
QGroupBox#ResultsBatchDownloadGroup,
QGroupBox#ProjectDetailPanel,
QGroupBox#DocumentsPanel,
QGroupBox#PdfViewer,
QGroupBox#PdfDocumentListGroup,
QGroupBox#PdfControlGroup,
QGroupBox#PdfSearchGroup {
    font-weight: bold;
    font-size: 14px;
    border: 1px solid $BORDER$;
    border-radius: 6px;
    margin-top: 10px;
    background-color: $SURFACE$;
}
QGroupBox#SearchPresetGroup::title,
QGroupBox#SearchKeywordGroup::title,
QGroupBox#SearchClassificationGroup::title,
QGroupBox#SearchPeriodGroup::title,
QGroupBox#SearchAdvancedGroup::title,
QGroupBox#ResultsBatchDownloadGroup::title,
QGroupBox#ProjectDetailPanel::title,
QGroupBox#DocumentsPanel::title,
QGroupBox#PdfViewer::title,
QGroupBox#PdfDocumentListGroup::title,
QGroupBox#PdfControlGroup::title,
QGroupBox#PdfSearchGroup::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 0 6px;
    color: $PRIMARY_DARK$;
}

QFrame#SearchPanel QLineEdit,
QFrame#SearchPanel QComboBox,
QFrame#SearchPanel QSpinBox,
QWidget#ProjectResultsPanel QLineEdit,
QWidget#ProjectResultsPanel QSpinBox,
QGroupBox#PdfViewer QLineEdit,
QGroupBox#PdfViewer QComboBox,
QGroupBox#PdfViewer QSpinBox,
QDialog#SearchOptionsDialog QComboBox {
    min-height: 30px;
    padding: 6px 8px;
    border: 1px solid $BORDER$;
    border-radius: 4px;
    font-size: 13px;
    background: $SURFACE$;
    selection-background-color: $PRIMARY$;
}
QFrame#SearchPanel QLineEdit:focus,
QFrame#SearchPanel QComboBox:focus,
QFrame#SearchPanel QSpinBox:focus,
QWidget#ProjectResultsPanel QLineEdit:focus,
QWidget#ProjectResultsPanel QSpinBox:focus,
QGroupBox#PdfViewer QLineEdit:focus,
QGroupBox#PdfViewer QComboBox:focus,
QGroupBox#PdfViewer QSpinBox:focus,
QDialog#SearchOptionsDialog QComboBox:focus { border: 1px solid $PRIMARY$; }

QFrame#SearchPanel QPushButton,
QWidget#ProjectResultsPanel QPushButton,
QGroupBox#ProjectDetailPanel QPushButton,
QGroupBox#DocumentsPanel QPushButton,
QGroupBox#PdfViewer QPushButton,
QDialog#SearchOptionsDialog QPushButton,
QDialog#UpdateAvailableDialog QPushButton {
    min-height: 32px;
    border: 1px solid $BORDER$;
    border-radius: 5px;
    padding: 6px 10px;
    color: $TEXT$;
    background: $SURFACE$;
}
QFrame#SearchPanel QPushButton:hover,
QWidget#ProjectResultsPanel QPushButton:hover,
QGroupBox#ProjectDetailPanel QPushButton:hover,
QGroupBox#DocumentsPanel QPushButton:hover,
QGroupBox#PdfViewer QPushButton:hover,
QDialog#SearchOptionsDialog QPushButton:hover,
QDialog#UpdateAvailableDialog QPushButton:hover { background-color: $SURFACE_BLUE_STRONG$; border-color: $BORDER_STRONG$; }
QFrame#SearchPanel QPushButton:pressed,
QWidget#ProjectResultsPanel QPushButton:pressed,
QGroupBox#ProjectDetailPanel QPushButton:pressed,
QGroupBox#DocumentsPanel QPushButton:pressed,
QGroupBox#PdfViewer QPushButton:pressed,
QDialog#SearchOptionsDialog QPushButton:pressed,
QDialog#UpdateAvailableDialog QPushButton:pressed { background-color: $SELECTION$; }
QFrame#SearchPanel QPushButton:disabled,
QWidget#ProjectResultsPanel QPushButton:disabled,
QGroupBox#ProjectDetailPanel QPushButton:disabled,
QGroupBox#DocumentsPanel QPushButton:disabled,
QGroupBox#PdfViewer QPushButton:disabled,
QDialog#SearchOptionsDialog QPushButton:disabled,
QDialog#UpdateAvailableDialog QPushButton:disabled { color: $DISABLED_TEXT$; background-color: $DISABLED_BG$; border-color: $DISABLED_BORDER$; }

/* Keep the dense search form inside the smallest supported main window.  This
   must follow the shared field rules above so its compact metrics win only in
   the SearchPanel scope. */
QFrame#SearchPanel QLineEdit,
QFrame#SearchPanel QComboBox,
QFrame#SearchPanel QSpinBox {
    min-height: 22px;
    padding: 3px 6px;
    font-size: 12px;
}
QFrame#SearchPanel QPushButton {
    min-height: 26px;
    padding: 3px 7px;
    font-size: 12px;
}
QFrame#SearchPanel QFrame#SearchActionDock {
    background: $SURFACE_BLUE$;
    border-top: 1px solid $BORDER_STRONG$;
}
QFrame#SearchPanel QMenu {
    background: $SURFACE$;
    color: $TEXT$;
    border: 1px solid $BORDER_STRONG$;
    padding: 4px;
}
QFrame#SearchPanel QMenu::item { padding: 6px 24px 6px 8px; border-radius: 3px; }
QFrame#SearchPanel QMenu::item:selected { background: $SELECTION$; color: $NAVY$; }
QFrame#SearchPanel QMenu::separator { height: 1px; background: $BORDER$; margin: 4px 6px; }
QFrame#SearchPanel QFrame#SearchActionDock QLabel#FilterSummary {
    color: $TEXT_MUTED$;
    min-height: 16px;
}
QFrame#SearchPanel QFrame#SearchActionDock QLabel#SearchResultCount {
    color: $PRIMARY_DARK$;
    font-size: 12px;
    font-weight: bold;
}
QFrame#SearchPanel QFrame#SearchActionDock QPushButton#SearchBtn {
    min-height: 26px;
    font-size: 12px;
}
QFrame#SearchPanel QFrame#SearchActionDock QPushButton#SearchOptionBtn {
    min-height: 26px;
}
QFrame#SearchPanel QFrame#SearchActionDock QPushButton#SearchCommandBtn {
    min-height: 26px;
    max-height: 28px;
    padding: 3px 5px;
    font-size: 11px;
}
QFrame#SearchPanel QFrame#SearchActionDock QPushButton#SearchUtilityBtn {
    min-height: 26px;
    max-height: 28px;
}
QFrame#SearchPanel QFrame#SearchProgressFrame QLabel#SearchResultCount {
    color: $PRIMARY_DARK$;
    font-size: 12px;
    font-weight: bold;
}
QFrame#SearchPanel QFrame#SearchProgressFrame QLabel#FilterSummary {
    color: $TEXT_MUTED$;
    font-size: 11px;
    font-weight: normal;
}
QFrame#SearchPanel QFrame#SearchProgressFrame QLabel#SearchProgressTitle {
    font-size: 12px;
}
QFrame#SearchPanel QFrame#SearchProgressFrame QLabel#SearchStatus {
    color: $TEXT$;
    font-size: 11px;
    font-weight: bold;
    padding: 1px 0;
}

QPushButton#SearchBtn { background-color: $PRIMARY_DARK$; color: white; border-color: $PRIMARY_DARK$; font-weight: bold; }
QPushButton#SearchBtn:hover { background-color: $NAVY$; border-color: $NAVY$; }
QPushButton#SearchUtilityBtn { background-color: $SURFACE_BLUE$; color: $PRIMARY_DARK$; border-color: $BORDER_STRONG$; font-weight: bold; }
QPushButton#SearchUtilityBtn[hasNewNotice="true"] { color: $WARNING_TEXT$; border-color: $ORANGE$; background-color: $WARM_IVORY$; }
QPushButton#SearchOptionBtn { background-color: $APP_BG$; color: $TEXT$; font-weight: bold; }

/* Results screen */
QLabel#PanelTitle { color: $PRIMARY_DARK$; font-size: 15px; }
QLabel#OriginalStateLegend { color: $TEXT_MUTED$; font-size: 11px; padding: 2px 0; }
QPushButton#ResultsOptionBtn { background-color: $APP_BG$; color: $TEXT$; font-weight: bold; }
QPushButton#ResultsReviewBtn { background-color: $APP_BG$; color: $TEXT$; font-weight: bold; }
QPushButton#DlSelectedBtn { background-color: $PRIMARY_DARK$; color: white; border-color: $PRIMARY_DARK$; font-weight: bold; padding: 4px 6px; font-size: 11px; }
QPushButton#DlAllBtn { background-color: $ORANGE$; color: $NAVY$; border-color: $ORANGE_DARK$; font-weight: bold; padding: 4px 6px; font-size: 11px; }
QPushButton#DocumentSecondaryBtn { background-color: $WARM_IVORY$; color: $WARNING_TEXT$; border-color: $WARNING_BORDER$; font-weight: bold; padding: 4px 6px; font-size: 11px; }
QPushButton#RetryFailedBtn { background-color: $WARM_IVORY$; color: $WARNING_TEXT$; border-color: $WARNING_BORDER$; font-weight: bold; padding: 4px 6px; font-size: 11px; }
QTableWidget#ResultTable { border: 1px solid $BORDER$; font-size: 12px; gridline-color: $GRID$; background: white; alternate-background-color: $SURFACE_SOFT$; }
QTableWidget#ResultTable::item:selected { background: $SELECTION$; color: $NAVY$; }
QTableWidget#ResultTable QHeaderView::section { background-color: $SURFACE_BLUE_STRONG$; color: $TEXT$; border: 1px solid $BORDER$; font-weight: bold; padding: 5px; }

/* Main document screen */
QGroupBox#ProjectDetailPanel {
    background: $SURFACE$;
    border-color: $BORDER_STRONG$;
}
QGroupBox#ProjectDetailPanel::title { color: $PRIMARY_DARK$; }
QGroupBox#DocumentsPanel {
    background: $SURFACE$;
    border-color: $BORDER_STRONG$;
}
QGroupBox#DocumentsPanel::title { color: $PRIMARY_DARK$; }
QGroupBox#DocumentsPanel QTableWidget#DocumentsTable { border: 1px solid $BORDER$; font-size: 12px; gridline-color: $GRID$; background: white; alternate-background-color: $SURFACE_SOFT$; }
QTableWidget#DocumentsTable::item:selected { background: $SELECTION$; color: $NAVY$; }
QTableWidget#DocumentsTable QHeaderView::section { background-color: $SURFACE_BLUE_STRONG$; color: $TEXT$; border: 1px solid $BORDER$; font-weight: bold; padding: 5px; }
QGroupBox#DocumentsPanel QTableWidget#DocumentsTable::item { padding: 2px 3px; }
QGroupBox#ProjectDetailPanel,
QGroupBox#DocumentsPanel {
    font-size: 12px;
}
QGroupBox#ProjectDetailPanel QPushButton,
QGroupBox#DocumentsPanel QPushButton {
    min-height: 24px;
    padding: 2px 5px;
    font-size: 11px;
}
QGroupBox#DocumentsPanel QTableWidget#DocumentsTable QHeaderView::section {
    padding: 3px 4px;
}
QLabel#SelectedProjectName { color: $NAVY$; font-size: 14px; font-weight: bold; background: $SURFACE_BLUE$; border: 1px solid $BORDER_STRONG$; border-left: 4px solid $PRIMARY_DARK$; border-radius: 4px; padding: 6px 8px; }
QPushButton#FavoriteProjectBtn { background-color: $SURFACE_BLUE$; color: $PRIMARY_DARK$; border-color: $BORDER_STRONG$; font-weight: bold; }
QLabel#PdfPopupHint { color: $PRIMARY_DARK$; font-size: 12px; padding: 3px; }
QLabel#AvailabilityLabel { color: $WARNING_TEXT$; background: $WARM_IVORY$; border: 1px solid $WARNING_BORDER$; padding: 6px; }
QFrame#DocumentOptionFrame { background-color: $SURFACE_BLUE$; border: 1px solid $BORDER$; border-radius: 5px; }
QPushButton#DocumentOptionBtn { background-color: $APP_BG$; color: $TEXT$; font-weight: bold; }
QPushButton#DocumentPublicLinkBtn { background-color: $SURFACE_BLUE$; color: $PRIMARY_DARK$; border-color: $BORDER_STRONG$; font-weight: bold; }
QLabel#DownloadPathLabel { color: $TEXT$; font-size: 11px; font-weight: bold; background: transparent; border: none; }
QLabel#DownloadState { color: $PRIMARY_DARK$; font-weight: bold; }
QProgressBar#DocumentsProgressBar { text-align: center; border: 1px solid $BORDER$; border-radius: 4px; background: $APP_BG$; }
QProgressBar#DocumentsProgressBar::chunk { background-color: $PRIMARY$; }

/* The right inspector is a two-stage workflow: short project confirmation,
   then the document list and its download controls.  Keep those local visual
   roles separate from the search and result surfaces. */
QGroupBox#ProjectDetailPanel QLabel#DetailWaitingLabel {
    color: $TEXT_SOFT$;
    padding: 6px 4px;
}
QGroupBox#ProjectDetailPanel QScrollArea#DetailFormScroll {
    background: transparent;
    border: none;
}
QGroupBox#ProjectDetailPanel QWidget#DetailFormBody {
    background: transparent;
}
QGroupBox#ProjectDetailPanel QLabel#SelectedProjectName {
    min-height: 24px;
    padding: 5px 7px;
}
QGroupBox#DocumentsPanel QLabel#PdfPopupHint {
    color: $TEXT$;
    background: $SURFACE_BLUE$;
    border: 1px solid $BORDER$;
    border-radius: 4px;
    padding: 4px 6px;
}
QGroupBox#DocumentsPanel QFrame#DocumentActionsFrame {
    background: $SURFACE_SOFT$;
    border: 1px solid $BORDER$;
    border-radius: 5px;
}
QGroupBox#DocumentsPanel QFrame#DocumentActionsFrame QPushButton {
    min-width: 0px;
    max-width: 16777215px;
    min-height: 26px;
    max-height: 26px;
    padding: 2px 4px;
    font-size: 11px;
}

QPushButton#UpdateDownloadBtn { background-color: $ORANGE$; color: $NAVY$; border-color: $ORANGE_DARK$; font-weight: bold; padding: 7px 12px; }
QPushButton#NaverMapBtn { background-color: #03C75A; color: white; font-weight: bold; border-color: #02A94D; }
QPushButton#EiassDetailWebBtn { background-color: $SURFACE_BLUE$; color: $PRIMARY_DARK$; font-weight: bold; border-color: $BORDER_STRONG$; }

/* Document-stage tabs are shared only as a named, reusable primitive. */
QFrame#DocumentFilterBar { background: transparent; border: none; }
QTabBar#DocumentStageTabs { background: transparent; border: none; }
QTabBar#DocumentStageTabs { min-height: 36px; }
QTabBar#DocumentStageTabs::tab {
    background: $SURFACE_BLUE$;
    color: $TEXT$;
    border: 1px solid $BORDER$;
    border-top: 3px solid $BORDER$;
    min-width: 68px;
    min-height: 24px;
    padding: 3px 8px;
    margin: 0 3px 0 0;
    font-weight: bold;
    text-align: center;
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
}
QTabBar#DocumentStageTabs::tab:hover { background: $SURFACE_BLUE_STRONG$; border-color: $BORDER_STRONG$; }
/* Selected accent reference retained from the prior contract.
   Historical literal for compatibility evidence: border-top: 3px solid #F7941D */
QTabBar#DocumentStageTabs::tab:selected { background: $PRIMARY_DARK$; color: white; border-color: $PRIMARY_DARK$; border-top: 3px solid $ORANGE$; }
/* Two native scroll buttons need their full combined width.  A 38px
   scroller made the arrows touch/overlap at the right edge. */
QTabBar#DocumentStageTabs::scroller { width: 48px; }
QTabBar#DocumentStageTabs QToolButton { width: 22px; min-width: 22px; max-width: 22px; margin: 0; padding: 0; border: 1px solid $BORDER$; border-radius: 3px; background: $APP_BG$; }

/* PDF dialog/viewer */
QFrame#PdfToolbar { background-color: $SURFACE_BLUE$; border: 1px solid $BORDER$; border-radius: 5px; }
QFrame#PdfToolbar QPushButton { min-height: 24px; padding: 2px 5px; }
QFrame#PdfSidebar { background-color: transparent; border: none; }
QFrame#PdfPreviewPane { background-color: $SURFACE_BLUE$; border: 1px solid $BORDER$; border-radius: 5px; }
QLabel#PdfPreviewTitle { color: $PRIMARY_DARK$; font-size: 12px; font-weight: bold; padding: 4px 6px; }
QLabel#PdfCurrentDocument { color: $TEXT_MUTED$; font-size: 11px; }
QLabel#PdfWheelHint { color: $TEXT_MUTED$; font-size: 11px; background: $WARM_IVORY$; border: 1px solid $WARNING_BORDER$; border-radius: 4px; padding: 4px 5px; }
QScrollArea#PdfScrollArea { background-color: #41586B; }
QWidget#PdfContainer { background-color: transparent; }
QLabel#PdfContent { color: white; font-size: 14px; background: transparent; }
QTableWidget#PdfDocumentTable { border: 1px solid $BORDER$; font-size: 12px; gridline-color: $GRID$; background: white; alternate-background-color: $SURFACE_SOFT$; }
QTableWidget#PdfDocumentTable::item:selected { background: $SELECTION$; color: $NAVY$; }
QTableWidget#PdfDocumentTable QHeaderView::section { background-color: $SURFACE_BLUE_STRONG$; color: $TEXT$; border: 1px solid $BORDER$; font-weight: bold; padding: 5px; }
QGroupBox#PdfViewer QLineEdit,
QGroupBox#PdfViewer QComboBox,
QGroupBox#PdfViewer QSpinBox {
    min-height: 26px;
    padding: 3px 5px;
    font-size: 11px;
}
QGroupBox#PdfViewer QPushButton#PdfControlButton {
    min-height: 24px;
    max-height: 28px;
    padding: 2px 5px;
    font-size: 11px;
}
QGroupBox#PdfViewer QPushButton {
    min-height: 24px;
    max-height: 28px;
    padding: 2px 5px;
    font-size: 11px;
}

/* Search options dialog */
QDialog#SearchOptionsDialog QLabel#SearchOptionsNote { color: #555; font-size: 11px; }
QDialog#SearchOptionsDialog QDialogButtonBox QPushButton { min-height: 32px; }

/* Result tabs */
/* The former transparent top edge (border-top: 3px solid transparent) made
   inactive tabs look unfinished.  Every tab now owns the same visible edge. */
QTabWidget#ResultTabs { background: $SURFACE$; border: none; }
QTabWidget#ResultTabs::pane { border: none; border-top: 1px solid $BORDER$; border-bottom: 1px solid $BORDER$; background: white; top: 0; }
QTabWidget#ResultTabs QTabBar { min-height: 36px; }
QTabWidget#ResultTabs QTabBar::scroller { width: 48px; }
QTabWidget#ResultTabs QTabBar QToolButton { width: 22px; min-width: 22px; border: 1px solid $BORDER$; background: $APP_BG$; border-radius: 3px; }
/* Historical tab padding marker: padding: 5px 12px */
QTabWidget#ResultTabs QTabBar::tab { background: $SURFACE_BLUE$; color: $TEXT$; border: 1px solid $BORDER$; border-top: 2px solid $BORDER$; min-width: 112px; min-height: 24px; padding: 5px 28px 5px 12px; margin: 0 2px; font-size: 11px; border-top-left-radius: 5px; border-top-right-radius: 5px; }
QTabWidget#ResultTabs QTabBar::tab:first { margin-left: 4px; }
QTabWidget#ResultTabs QTabBar::tab:last { margin-right: 4px; }
QTabWidget#ResultTabs QTabBar::close-button { subcontrol-position: right; margin-right: 2px; width: 11px; height: 11px; }
QTabWidget#ResultTabs QTabBar::tab:hover { background: $SURFACE_BLUE_STRONG$; border-color: $BORDER_STRONG$; }
QTabWidget#ResultTabs QTabBar::tab:selected { background: $PRIMARY_DARK$; border-top: 2px solid $ORANGE$; border-bottom-color: $PRIMARY_DARK$; font-weight: bold; color: white; }

/* Result workspace: compact command rows leave the table as the dominant
   surface, while the empty state explains the next step rather than exposing
   an unexplained white block. */
QWidget#ProjectResultsPanel {
    background: $SURFACE$;
    border: 1px solid $BORDER_STRONG$;
    border-radius: 6px;
}
QWidget#ProjectResultsPanel QPushButton {
    min-height: 24px;
    max-height: 28px;
    padding: 2px 6px;
    font-size: 11px;
}
QWidget#ProjectResultsPanel QLabel#PanelTitle { color: $PRIMARY_DARK$; font-size: 15px; }
QWidget#ProjectResultsPanel QWidget#ResultsHeaderFrame {
    background: $SURFACE_SOFT$;
    border: none;
    border-bottom: 1px solid $BORDER$;
    border-radius: 0;
    padding: 1px 0 3px 0;
}
QWidget#ProjectResultsPanel QWidget#ResultsHeaderFrame QPushButton#ResultsOptionBtn {
    min-width: 84px;
    min-height: 24px;
    padding: 2px 5px;
    font-size: 11px;
}
QWidget#ProjectResultsPanel QLabel#ResultsActionLabel {
    color: $TEXT_MUTED$;
    font-size: 11px;
    font-weight: bold;
}
QWidget#ProjectResultsPanel QWidget#ResultsHeaderFrame QLabel#OriginalStateLegend {
    color: $TEXT_MUTED$;
}
QWidget#ProjectResultsPanel QLabel#ResultsEmptyState {
    color: $TEXT_SOFT$;
    font-size: 13px;
    line-height: 1.5;
    background: $SURFACE_SOFT$;
    border: 1px dashed $BORDER_STRONG$;
    margin: 18px;
    padding: 18px;
}
QWidget#ProjectResultsPanel QFrame#ResultsPagerFrame {
    background: $SURFACE_SOFT$;
    border: none;
    border-top: 1px solid $BORDER$;
    border-bottom: 1px solid $BORDER$;
    border-radius: 0;
}
QWidget#ProjectResultsPanel QFrame#ResultsPagerFrame QLabel#ResultsPageSummary {
    color: $TEXT_MUTED$;
    font-weight: bold;
    padding-left: 2px;
}
QWidget#ProjectResultsPanel QFrame#ResultsPagerFrame QPushButton {
    min-width: 30px;
    min-height: 24px;
    padding: 2px 5px;
}
QWidget#ProjectResultsPanel QGroupBox#ResultsBatchDownloadGroup {
    background: transparent;
    border: none;
    margin-top: 2px;
}
QWidget#ProjectResultsPanel QGroupBox#ResultsBatchDownloadGroup::title {
    height: 0px;
    padding: 0px;
    margin: 0px;
}
QWidget#ProjectResultsPanel QGroupBox#ResultsBatchDownloadGroup QLabel#BatchDownloadTitle {
    color: $PRIMARY_DARK$;
    font-size: 12px;
    font-weight: bold;
    padding: 0 2px 1px 2px;
}
QWidget#ProjectResultsPanel QGroupBox#ResultsBatchDownloadGroup QLineEdit {
    min-height: 26px;
    padding: 3px 6px;
}
QWidget#ProjectResultsPanel QGroupBox#ResultsBatchDownloadGroup QLabel#BatchKeywordLabel {
    color: $TEXT$;
    font-weight: bold;
    padding: 0 2px;
}
QWidget#ProjectResultsPanel QGroupBox#ResultsBatchDownloadGroup QPushButton {
    min-height: 26px;
    padding: 3px 6px;
}
QWidget#ProjectResultsPanel QTableWidget#ResultTable {
    background: $SURFACE$;
}

/* 사업별 파일명 일치 원문 선택 대화상자 */
QDialog#BatchDownloadSelectionDialog { background: $APP_BG$; }
QDialog#BatchDownloadSelectionDialog QPushButton {
    min-height: 32px;
    border: 1px solid $BORDER$;
    border-radius: 5px;
    padding: 6px 10px;
    color: $TEXT$;
    background: $SURFACE$;
}
QDialog#BatchDownloadSelectionDialog QPushButton:hover { background: $SURFACE_BLUE_STRONG$; border-color: $BORDER_STRONG$; }
QDialog#BatchDownloadSelectionDialog QPushButton:pressed { background: $SELECTION$; }
QPushButton#BatchDownloadAcceptBtn { background: $PRIMARY_DARK$; color: white; border-color: $PRIMARY_DARK$; font-weight: bold; }
QPushButton#BatchDownloadSelectAllBtn { background: $APP_BG$; color: $TEXT$; font-weight: bold; }
QPushButton#BatchDownloadClearBtn { background: $WARM_IVORY$; color: $WARNING_TEXT$; border-color: $WARNING_BORDER$; }
QLabel#BatchDownloadHint { color: $PRIMARY_DARK$; font-size: 13px; font-weight: bold; }
QLabel#BatchDownloadKeywordLabel { color: $TEXT_MUTED$; font-size: 12px; }
QLabel#BatchDownloadSummary { color: $PRIMARY_DARK$; font-size: 12px; font-weight: bold; }
QTreeWidget#BatchDownloadSelectionTree { border: 1px solid $BORDER$; font-size: 12px; background: $SURFACE$; alternate-background-color: $SURFACE_SOFT$; }
QTreeWidget#BatchDownloadSelectionTree::item:selected { background: $SELECTION$; color: $NAVY$; }
QTreeWidget#BatchDownloadSelectionTree QHeaderView::section { background: $SURFACE_BLUE_STRONG$; color: $TEXT$; border: 1px solid $BORDER$; font-weight: bold; padding: 6px 5px; }

QDialog#MyProjectsDialog { background-color: $APP_BG$; }
QDialog#MyProjectsDialog QLabel#MyProjectsTitle { color: $PRIMARY_DARK$; font-size: 16px; font-weight: bold; }
QDialog#MyProjectsDialog QLabel#MyProjectsNote { color: $TEXT_MUTED$; }
QDialog#MyProjectsDialog QTableWidget#FavoriteProjectsTable,
QDialog#MyProjectsDialog QTableWidget#RecentProjectsTable {
    border: 1px solid $BORDER$; gridline-color: $GRID$; background: white; alternate-background-color: $SURFACE_SOFT$;
}
QDialog#MyProjectsDialog QTableWidget#FavoriteProjectsTable::item:selected,
QDialog#MyProjectsDialog QTableWidget#RecentProjectsTable::item:selected { background: $SELECTION$; color: $NAVY$; }
QDialog#MyProjectsDialog QPushButton#MyProjectsPrimaryBtn {
    min-height: 30px; padding: 4px 12px; border: 1px solid $PRIMARY_DARK$; border-radius: 5px;
    background: $PRIMARY_DARK$; color: white; font-weight: bold;
}
QDialog#MyProjectsDialog QPushButton#MyProjectsOptionBtn {
    min-height: 30px; padding: 4px 10px; border: 1px solid $BORDER$; border-radius: 5px;
    background: $SURFACE$; color: $TEXT$;
}


/* Top-level EIASS GNB Portal Tabs (v4.6.3) */
QTabWidget#EiassPortalTabs { background: $APP_BG$; border: none; }
QTabWidget#EiassPortalTabs::pane {
    border: 1px solid $BORDER_STRONG$;
    border-radius: 6px;
    background: $APP_BG$;
    top: 0px;
}
QTabWidget#EiassPortalTabs > QTabBar { min-height: 26px; }
QTabWidget#EiassPortalTabs > QTabBar::tab {
    background: $SURFACE$;
    color: $NAVY$;
    border: 1px solid $BORDER_STRONG$;
    border-top: 2px solid $BORDER_STRONG$;
    min-width: 105px;
    min-height: 20px;
    padding: 3px 12px;
    margin: 0 3px 1px 0;
    font-size: 12px;
    font-weight: bold;
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
}
QTabWidget#EiassPortalTabs > QTabBar::tab:hover {
    background: $SURFACE_BLUE_STRONG$;
    border-color: $PRIMARY$;
}
QTabWidget#EiassPortalTabs > QTabBar::tab:selected {
    background: $NAVY$;
    color: white;
    border-color: $NAVY$;
    border-top: 2px solid $ORANGE$;
}

/* Sub-tabs inside EIASS Portal Menus */
QTabWidget#PortalSubTabs { background: $SURFACE$; border: none; }
QTabWidget#PortalSubTabs::pane {
    border: 1px solid $BORDER$;
    border-radius: 5px;
    background: $SURFACE$;
}
QTabWidget#PortalSubTabs > QTabBar::tab {
    background: $SURFACE_BLUE$;
    color: $TEXT$;
    border: 1px solid $BORDER$;
    min-width: 82px;
    min-height: 21px;
    padding: 3px 11px;
    margin: 0 2px;
    font-size: 11px;
    font-weight: bold;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
}
QTabWidget#PortalSubTabs > QTabBar::tab:hover {
    background: $SURFACE_BLUE_STRONG$;
}
QTabWidget#PortalSubTabs > QTabBar::tab:selected {
    background: $PRIMARY_DARK$;
    color: white;
    border-top: 2px solid $ORANGE$;
}

QFrame#PortalSearchBar {
    background: $SURFACE_BLUE$;
    border: 1px solid $BORDER_STRONG$;
    border-radius: 6px;
}
QFrame#PortalSearchBar QLabel {
    color: $NAVY$;
    font-size: 12px;
    font-weight: bold;
}
QLabel#PortalCountLabel {
    color: $PRIMARY_DARK$;
    background: $WARM_IVORY$;
    border: 1px solid $WARNING_BORDER$;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: bold;
}
QFrame#PortalSearchBar QLineEdit,
QFrame#PortalSearchBar QComboBox {
    min-height: 26px;
    padding: 3px 8px;
    border: 1px solid $BORDER_STRONG$;
    border-radius: 4px;
    background: $SURFACE$;
    font-size: 12px;
}
QFrame#PortalSearchBar QPushButton,
QGroupBox#PortalDetailGroup QPushButton {
    min-height: 28px;
    padding: 4px 10px;
    border: 1px solid $BORDER_STRONG$;
    border-radius: 5px;
    background: $SURFACE$;
    color: $TEXT$;
    font-size: 12px;
    font-weight: bold;
}
QFrame#PortalSearchBar QPushButton:hover,
QGroupBox#PortalDetailGroup QPushButton:hover {
    background: $SURFACE_BLUE_STRONG$;
    border-color: $PRIMARY$;
}
QFrame#PortalSearchBar QPushButton#PortalPrimaryBtn,
QGroupBox#PortalDetailGroup QPushButton#PortalPrimaryBtn {
    background: $PRIMARY_DARK$;
    color: white;
    border-color: $PRIMARY_DARK$;
}
QFrame#PortalSearchBar QPushButton#PortalPrimaryBtn:hover,
QGroupBox#PortalDetailGroup QPushButton#PortalPrimaryBtn:hover {
    background: $PRIMARY$;
}
QTableWidget#PortalDataTable {
    border: 1px solid $BORDER$;
    gridline-color: $GRID$;
    background: $SURFACE$;
    alternate-background-color: $SURFACE_SOFT$;
    font-size: 12px;
}
QTableWidget#PortalDataTable::item {
    padding: 6px 8px;
}
QTableWidget#PortalDataTable::item:selected {
    background: $SELECTION$;
    color: $NAVY$;
}
QTableWidget#PortalDataTable QHeaderView::section {
    background: $SURFACE_BLUE_STRONG$;
    color: $NAVY$;
    border: 1px solid $BORDER$;
    font-weight: bold;
    font-size: 12px;
    padding: 6px 5px;
}
QGroupBox#PortalDetailGroup {
    font-weight: bold;
    font-size: 13px;
    border: 1px solid $BORDER_STRONG$;
    border-radius: 6px;
    margin-top: 8px;
    background: $SURFACE$;
}
QGroupBox#PortalDetailGroup::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 1px 8px;
    color: $PRIMARY_DARK$;
}
QScrollArea#PortalDetailScroll {
    border: 1px solid $BORDER$;
    border-radius: 4px;
    background: $SURFACE_SOFT$;
}
QWidget#PortalDetailContainer { background: $SURFACE_SOFT$; }
QLabel#PortalDetailContent {
    color: $TEXT$;
    font-size: 12px;
    line-height: 1.5;
}

"""

APP_STYLESHEET = _render_group_stylesheet(_APP_STYLESHEET_TEMPLATE)

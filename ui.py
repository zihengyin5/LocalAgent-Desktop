from design import FONTS, RADIUS, SPACE, THEME, TYPE
from i18n import EXTRA, SEND_HINT, SETUP, WORDS  # noqa: F401  (re-export)

STYLE = """
QWidget {color:%(text)s; font-family:%(fonts)s; font-size:%(body)dpx;}
QMainWindow,QWidget#workspace,QLabel,QCheckBox,QSplitter {background:transparent;}
QDialog,QMessageBox,QMenu,QComboBox QAbstractItemView,QToolTip {
    background:%(surface)s;color:%(text)s;selection-background-color:%(selected)s;selection-color:%(text)s;}
QDialog#glassPanel,QWidget#glassBackdrop {background:transparent;}
QToolTip {padding:5px;border:1px solid %(border)s;}
QSlider::groove:horizontal {height:6px;border-radius:3px;background:%(field)s;border:1px solid %(edge)s;}
QSlider::sub-page:horizontal {border-radius:3px;background:rgba(129,230,207,120);}
QSlider::handle:horizontal {width:20px;height:20px;margin:-8px 0;border-radius:10px;
    background:%(accent)s;border:1px solid %(rim)s;}
QSlider::handle:horizontal:hover {background:%(accent_hover)s;}
QSlider:focus {border:1px solid %(accent)s;border-radius:%(item_radius)dpx;}
QMenu::item:selected {background:%(selected)s;}
QWidget#sidebar,QFrame#composer,QFrame#usage,QTextBrowser {
    background:%(sheet)s;border:1px solid %(edge)s;border-top-color:%(rim)s;border-radius:%(sheet_radius)dpx;}
QFrame#usage {background:%(control)s;border-radius:%(card)dpx;}
QFrame#composer {background:%(panel)s;}
QTextBrowser {padding:%(md)dpx %(xl)dpx;font-size:%(reading)dpx;}
QTextBrowser,QPlainTextEdit,QLineEdit {selection-color:%(text)s;selection-background-color:%(selection)s;placeholder-text-color:%(muted)s;}
QPlainTextEdit,QLineEdit {background:%(field)s;border:1px solid %(edge)s;
    border-radius:%(control_radius)dpx;padding:%(sm)dpx %(md)dpx;}
QPlainTextEdit#draft {background:transparent;border-color:transparent;font-size:%(reading)dpx;}
QLineEdit#historyFilter {padding:2px 8px;font-size:%(label)dpx;}
QPushButton,QComboBox {background:%(control)s;border:1px solid %(edge)s;
    border-top-color:%(rim)s;border-radius:%(control_radius)dpx;min-height:34px;padding:0 %(md)dpx;}
QComboBox {padding:0 30px 0 12px;selection-background-color:%(selected)s;selection-color:%(text)s;}
QComboBox::down-arrow {image:none;}
QComboBox QLineEdit {background:transparent; border:0;padding:0;}
QComboBox::drop-down {width:30px;border:none;background:transparent;}
QPushButton:enabled:hover,QComboBox:enabled:hover {background:%(hover)s;border-color:%(border_strong)s;}
QPushButton:enabled:pressed {background:%(pressed)s;}
QListWidget {background:transparent;border:1px solid transparent;border-radius:%(control_radius)dpx;outline:none;}
QListWidget#steps::indicator {width:14px;height:14px;border-radius:4px;border:1px solid %(border_strong)s;background:%(field)s;}
QListWidget#steps::indicator:checked {background:%(accent)s;border:2px solid %(ink)s;}
QDialog QListWidget,QListWidget#steps {background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 %(list_top)s,stop:1 %(list_bottom)s);border-color:%(edge)s;border-top-color:%(rim)s;border-radius:%(card)dpx;padding:5px;}
QListWidget#catalogList::item {padding:0;margin:0;background:transparent;border:0;}
QListWidget#catalogList::item:selected,QListWidget#catalogList::item:hover {background:transparent;color:%(text)s;}
QComboBox QAbstractItemView {border:1px solid %(border)s;border-radius:%(control_radius)dpx;padding:5px;outline:none;}
QComboBox QAbstractItemView::item {min-height:30px;padding:%(xs)dpx 9px;border-radius:%(item_radius)dpx;}
QComboBox QAbstractItemView::item:selected {background:%(selected)s;color:%(text)s;}
QComboBox QAbstractItemView::item:hover:!selected {background:%(hover)s;}
QListWidget::item {padding:%(sm)dpx 6px;border-radius:%(item_radius)dpx;margin-bottom:2px;}
QListWidget::item:selected {background:%(selected)s;color:%(text)s;}
QListWidget::item:hover:!selected {background:%(hover)s;}
QPushButton#newChat {background:rgba(115,236,205,32);color:%(accent_hover)s;border-color:rgba(142,234,206,80);font-weight:600;}
QPushButton#newChat:hover {background:rgba(115,236,205,58);}
QPushButton#nav,QPushButton#copy {background:transparent;border-color:transparent;text-align:left;}
QPushButton#nav:hover,QPushButton#copy:hover {background:%(hover)s;}
QPushButton#copy {font-size:%(label)dpx;min-height:26px;color:%(muted)s;}
QPushButton#compactBtn {padding:0 9px;font-size:%(label)dpx;}
QPushButton#primary {background:%(accent)s;color:%(ink)s;font-weight:bold;padding:0 20px;min-height:36px;}
QPushButton#primary:enabled:hover {background:%(accent_hover)s;}
QPushButton#primary:enabled:pressed {background:%(accent_pressed)s;}
QPushButton:disabled,QPushButton#primary:disabled {color:%(disabled_text)s;background:%(control)s;}
QPushButton[danger="true"]:enabled {color:%(danger)s;}
QPushButton[danger="true"]:enabled:hover {background:%(danger_bg)s;border-color:%(danger_border)s;}
QLabel#brand {font-size:%(brand)dpx;font-weight:700;}
QLabel#sectionTitle {font-size:%(label)dpx;color:%(muted)s;font-weight:600;padding:8px 7px 0;}
QLabel#panelTitle {font-size:%(heading)dpx;font-weight:600;}
QLabel#notice {color:%(muted)s;}
QLabel#notice[level="error"] {color:%(error)s;font-weight:600;}
QLabel#notice[level="warning"] {color:%(warning)s;}
QLabel#status {font-size:%(label)dpx;color:%(muted)s;padding:3px 8px;}
QLabel#status[level="busy"] {color:%(busy)s;}
QLabel#status[level="success"] {color:%(success)s;}
QLabel#status[level="warning"] {color:%(warning)s;}
QLabel#status[level="error"] {color:%(error)s;}
QCheckBox {spacing:6px;font-size:%(label)dpx;border:1px solid transparent;padding:3px;border-radius:%(item_radius)dpx;}
QCheckBox:disabled {color:%(disabled_text)s;}
QCheckBox::indicator {width:28px;height:16px;border:none;background:transparent;}
QSplitter::handle {background:transparent;width:4px;}
QLabel#metric {font-size:%(reading)dpx;font-weight:600;}
QLabel#unit {font-size:%(small)dpx;color:%(muted)s;font-weight:600;}
QLabel#connected,QLabel#offline {background:%(field)s;border-radius:%(control_radius)dpx;padding:%(sm)dpx;font-size:%(label)dpx;}
QLabel#connected {color:%(success)s;font-weight:600;}
QLabel#offline {color:%(warning)s;}
QProgressBar {background:%(pressed)s;border:0;border-radius:5px;min-height:18px;font-size:%(label)dpx;text-align:center;color:%(text)s;}
QProgressBar::chunk {background:#28665e;border-radius:5px;}
QProgressBar#planBar {min-height:4px;border-radius:2px;}
QProgressBar#planBar::chunk {background:%(accent)s;border-radius:2px;}
QPushButton#suggest {color:%(accent_hover)s;background:%(sheet)s;padding:0 12px;font-size:%(label)dpx;border-radius:%(card)dpx;min-height:58px;}
QPushButton#suggest:enabled:hover {background:%(hover)s;}
QPushButton#suggest:disabled {color:%(warning)s;}
QScrollBar:vertical {width:8px;background:transparent;margin:4px 1px;}
QScrollBar:horizontal {height:8px;background:transparent;margin:1px 4px;}
QScrollBar::handle {background:%(scroll_handle)s;border-radius:4px;min-height:34px;min-width:34px;}
QScrollBar::handle:pressed {background:%(accent)s;}
QScrollBar::handle:hover {background:%(muted)s;}
QScrollBar::add-line,QScrollBar::sub-line {height:0;width:0;}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent;}
QPushButton:focus,QComboBox:focus,QPlainTextEdit:focus,QLineEdit:focus,QListWidget:focus,
QCheckBox:focus,QTextBrowser:focus,QPushButton#nav:focus,QPushButton#copy:focus,QPlainTextEdit#draft:focus,
QPushButton#suggest:focus,QPushButton#newChat:focus {border:1px solid %(accent)s;}
QPushButton#primary:focus {border:2px solid %(text)s;}
""" % dict(THEME, **TYPE, **SPACE, fonts=FONTS, sheet_radius=RADIUS["sheet"],
           card=RADIUS["card"], control_radius=RADIUS["control"],
           item_radius=RADIUS["item"])

COMPACT_STYLE = """
QComboBox {padding:0 20px 0 8px;}
QPushButton,QPushButton#compactBtn,QPushButton#primary {padding:0 6px;}
QPushButton#suggest {padding:0 6px;font-size:%(small)dpx;}
QLabel#metric {font-size:%(label)dpx;}
QCheckBox {spacing:3px;padding:1px;}
""" % TYPE

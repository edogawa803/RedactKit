BG_ROOT = "#0B0D12"
BG_SIDEBAR = "#0E1118"
BG_CARD = "#131720"
BG_CARD_ALT = "#171C27"
BG_INPUT = "#0D1017"
BORDER = "#222838"
BORDER_SOFT = "#1B2130"
ACCENT = "#4D6BFE"
ACCENT_HOVER = "#6482FF"
ACCENT_PRESSED = "#3B57D9"
ACCENT_SOFT = "rgba(77, 107, 254, 0.15)"
TEXT = "#E8ECF4"
TEXT_SEC = "#98A2B8"
TEXT_MUTED = "#646E85"
SUCCESS = "#3BA776"
WARN = "#D29922"
DANGER = "#E5534B"

QSS = f"""
* {{
    font-family: "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
    color: {TEXT};
    outline: none;
}}
QMainWindow, QWidget#rootWidget {{
    background-color: {BG_ROOT};
}}
QWidget#sidebar {{
    background-color: {BG_SIDEBAR};
    border-right: 1px solid {BORDER_SOFT};
}}
QLabel#brandTitle {{
    font-size: 18px;
    font-weight: 700;
    color: {TEXT};
}}
QLabel#brandSub {{
    font-family: "Cascadia Code", "JetBrains Mono", Consolas, monospace;
    font-size: 10px;
    color: {TEXT_MUTED};
    letter-spacing: 2px;
}}
QLabel#pageTitle {{
    font-size: 22px;
    font-weight: 700;
    color: {TEXT};
}}
QLabel#pageSub {{
    font-size: 12px;
    color: {TEXT_SEC};
}}
QLabel#cardTitle {{
    font-size: 14px;
    font-weight: 600;
    color: {TEXT};
}}
QLabel#mutedLabel {{
    color: {TEXT_SEC};
    font-size: 12px;
}}
QLabel#monoLabel {{
    font-family: "Cascadia Code", "JetBrains Mono", Consolas, monospace;
    color: {TEXT_SEC};
}}
QPushButton#navBtn {{
    text-align: left;
    padding: 10px 16px;
    border: none;
    border-radius: 8px;
    background: transparent;
    color: {TEXT_SEC};
    font-size: 13px;
    margin: 2px 10px;
}}
QPushButton#navBtn:hover {{
    background-color: rgba(255, 255, 255, 0.04);
    color: {TEXT};
}}
QPushButton#navBtn:checked {{
    background-color: {ACCENT_SOFT};
    color: #8FA4FF;
    font-weight: 600;
}}
QFrame#card {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER_SOFT};
    border-radius: 10px;
}}
QFrame#statCard {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER_SOFT};
    border-radius: 10px;
}}
QLabel#statNum {{
    font-family: "Cascadia Code", "JetBrains Mono", Consolas, monospace;
    font-size: 26px;
    font-weight: 700;
    color: {TEXT};
}}
QPushButton {{
    background-color: #1A2030;
    border: 1px solid #2B3347;
    border-radius: 7px;
    padding: 7px 14px;
    color: {TEXT};
}}
QPushButton:hover {{
    background-color: #222A3E;
    border-color: #3A4563;
}}
QPushButton:pressed {{
    background-color: #151B28;
}}
QPushButton:disabled {{
    background-color: #151924;
    color: {TEXT_MUTED};
    border-color: #1E2433;
}}
QPushButton#primaryBtn {{
    background-color: {ACCENT};
    border: 1px solid {ACCENT};
    color: #FFFFFF;
    font-weight: 600;
    padding: 9px 22px;
    border-radius: 8px;
}}
QPushButton#primaryBtn:hover {{
    background-color: {ACCENT_HOVER};
    border-color: {ACCENT_HOVER};
}}
QPushButton#primaryBtn:pressed {{
    background-color: {ACCENT_PRESSED};
}}
QPushButton#primaryBtn:disabled {{
    background-color: #263059;
    border-color: #263059;
    color: #9AA9E8;
}}
QPushButton#dangerBtn {{
    background-color: rgba(229, 83, 75, 0.14);
    border: 1px solid rgba(229, 83, 75, 0.45);
    color: #FF8079;
    font-weight: 600;
    padding: 9px 22px;
    border-radius: 8px;
}}
QPushButton#ghostBtn {{
    background-color: transparent;
    border: 1px solid {BORDER};
    color: {TEXT_SEC};
}}
QPushButton#ghostBtn:hover {{
    color: {TEXT};
    background-color: #191F2C;
}}
QLineEdit, QComboBox, QPlainTextEdit, QTextEdit {{
    background-color: {BG_INPUT};
    border: 1px solid #283044;
    border-radius: 7px;
    padding: 6px 10px;
    selection-background-color: {ACCENT};
    selection-color: #FFFFFF;
}}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: {ACCENT};
}}
QComboBox {{
    padding: 6px 12px;
    min-height: 20px;
}}
QComboBox::drop-down {{
    border: none;
    width: 24px;
}}
QComboBox QAbstractItemView {{
    background-color: #171C28;
    border: 1px solid #2C354A;
    selection-background-color: {ACCENT};
    selection-color: #FFFFFF;
    outline: none;
}}
QTableWidget {{
    background-color: {BG_CARD};
    alternate-background-color: {BG_CARD};
    border: 1px solid {BORDER_SOFT};
    border-radius: 10px;
    gridline-color: transparent;
    selection-background-color: rgba(77, 107, 254, 0.18);
    selection-color: #FFFFFF;
}}
QTableWidget::item {{
    padding: 6px 10px;
    border-bottom: 1px solid #1A202D;
}}
QHeaderView::section {{
    background-color: #161B26;
    color: {TEXT_SEC};
    font-weight: 500;
    border: none;
    border-bottom: 1px solid {BORDER};
    padding: 9px 10px;
}}
QTableCornerButton::section {{
    background-color: #161B26;
    border: none;
    border-bottom: 1px solid {BORDER};
}}
QTreeWidget {{
    background-color: {BG_INPUT};
    border: 1px solid #232B3D;
    border-radius: 8px;
    outline: none;
}}
QTreeWidget::item {{
    padding: 5px 4px;
}}
QTreeWidget::item:selected {{
    background-color: {ACCENT_SOFT};
}}
QCheckBox {{
    spacing: 8px;
    background: transparent;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1.5px solid #3A4560;
    background-color: {BG_INPUT};
}}
QCheckBox::indicator:hover {{
    border-color: {ACCENT};
}}
QCheckBox::indicator:checked {{
    background-color: {ACCENT};
    border-color: {ACCENT};
    image: url(__CHECK_ICON__);
}}
QCheckBox::indicator:indeterminate {{
    background-color: {ACCENT};
    border-color: {ACCENT};
    image: url(__DASH_ICON__);
}}
QTreeView::indicator:indeterminate {{
    background-color: {ACCENT};
    border-color: {ACCENT};
    image: url(__DASH_ICON__);
}}
QTreeView::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1.5px solid #3A4560;
    background-color: #0D1017;
}}
QTreeView::indicator:checked {{
    background-color: {ACCENT};
    border-color: {ACCENT};
    image: url(__CHECK_ICON__);
}}
QRadioButton {{
    spacing: 8px;
    background: transparent;
    color: {TEXT};
}}
QRadioButton::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 8px;
    border: 1.5px solid #3A4560;
    background-color: {BG_INPUT};
}}
QRadioButton::indicator:checked {{
    background-color: {ACCENT};
    border: 4px solid #202838;
}}
QProgressBar {{
    background-color: #171D2A;
    border: none;
    border-radius: 4px;
    height: 8px;
    text-align: center;
    font-size: 10px;
    color: transparent;
}}
QProgressBar::chunk {{
    background-color: {ACCENT};
    border-radius: 4px;
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #2B344A;
    border-radius: 4px;
    min-height: 32px;
}}
QScrollBar::handle:vertical:hover {{
    background: #3D4968;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: #2B344A;
    border-radius: 4px;
    min-width: 32px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
QTabWidget::pane {{
    border: 1px solid {BORDER_SOFT};
    border-radius: 8px;
    background-color: {BG_INPUT};
    top: -1px;
}}
QTabBar::tab {{
    background: transparent;
    color: {TEXT_SEC};
    padding: 8px 18px;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    margin-right: 4px;
}}
QTabBar::tab:selected {{
    background-color: {BG_INPUT};
    color: #8FA4FF;
    font-weight: 600;
    border: 1px solid {BORDER_SOFT};
    border-bottom-color: {BG_INPUT};
}}
QTabBar::tab:hover:!selected {{
    color: {TEXT};
    background-color: rgba(255,255,255,0.03);
}}
QToolTip {{
    background-color: #1C2333;
    color: {TEXT};
    border: 1px solid #35405A;
    padding: 5px 8px;
    border-radius: 5px;
}}
QMenu {{
    background-color: #161B26;
    border: 1px solid #2E374D;
    border-radius: 8px;
    padding: 6px;
    color: {TEXT};
}}
QMenu::item {{
    background-color: transparent;
    color: {TEXT};
    padding: 8px 26px 8px 20px;
    border-radius: 5px;
    font-size: 13px;
}}
QMenu::item:selected {{
    background-color: {ACCENT};
    color: #FFFFFF;
}}
QMenu::item:disabled {{
    color: #59647A;
}}
QMenu::separator {{
    height: 1px;
    background-color: #283044;
    margin: 5px 8px;
}}
QMenu::right-arrow {{
    width: 12px;
    height: 12px;
}}
QDialog, QMessageBox {{
    background-color: #12161F;
    color: {TEXT};
}}
QDialog QLabel, QMessageBox QLabel {{
    background-color: transparent;
    color: {TEXT};
}}
QDialog QPushButton, QMessageBox QPushButton {{
    background-color: #1E2536;
    color: {TEXT};
    border: 1px solid #34405C;
    border-radius: 6px;
    padding: 7px 20px;
    min-width: 72px;
}}
QDialog QPushButton:hover, QMessageBox QPushButton:hover {{
    background-color: {ACCENT};
    border-color: {ACCENT};
    color: #FFFFFF;
}}
QDialog QPushButton:default {{
    background-color: {ACCENT};
    border-color: {ACCENT};
    color: #FFFFFF;
}}
QListView, QListWidget {{
    background-color: {BG_INPUT};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 7px;
    outline: none;
}}
QListView::item, QListWidget::item {{
    padding: 8px 10px;
    color: {TEXT};
}}
QListView::item:selected, QListWidget::item:selected {{
    background-color: rgba(77, 107, 254, 0.22);
    color: #FFFFFF;
}}
QListView::item:hover, QListWidget::item:hover {{
    background-color: #1B2232;
}}
QSpinBox {{
    background-color: {BG_INPUT};
    border: 1px solid #283044;
    border-radius: 6px;
    padding: 5px 8px;
    color: {TEXT};
}}
QTextBrowser {{
    background-color: {BG_INPUT};
    color: {TEXT};
    border: 1px solid #232B3D;
    border-radius: 8px;
    padding: 8px;
}}
"""

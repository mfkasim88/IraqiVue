"""Colour palette + Qt style sheet (pure text, no Qt import)."""

C = dict(
    bg0="#0a0f15",      # deepest (menu bar, status bar, inputs)
    bg1="#0f151d",      # window
    bg2="#141b25",      # panels / toolbars
    bg3="#1b2431",      # raised / hover
    line="#232e3d",     # hairlines
    line2="#2d3b4f",    # control borders
    text="#dde5f0",
    muted="#8795a8",
    accent="#19c8ff",   # same cyan as the logo
    accent_dim="#0f6f90",
    accent_bg="#0f3447",
    accent_text="#031a24",
)


def build_stylesheet():
    return """
* { font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; font-size: 9pt; }
QMainWindow, QDialog, QMessageBox, QInputDialog, QProgressDialog { background: %(bg1)s; color: %(text)s; }
QWidget { color: %(text)s; }
QLabel { background: transparent; }

QMenuBar { background: %(bg0)s; border-bottom: 1px solid %(line)s; padding: 1px 4px; font-size: 8pt; }
QMenuBar::item { background: transparent; padding: 3px 8px; border-radius: 4px; margin: 0px 0px; }
QMenuBar::item:selected { background: %(bg3)s; }
QMenuBar::item:pressed { background: %(accent_bg)s; }

QMenu { background: %(bg2)s; border: 1px solid %(line2)s; border-radius: 6px; padding: 2px; font-size: 8pt; }
QMenu::item { padding: 3px 14px 3px 20px; border-radius: 4px; margin: 0px 1px; }
QMenu::item:selected { background: %(accent_bg)s; color: #ffffff; }
QMenu::item:disabled { color: #566274; }
QMenu::separator { height: 1px; background: %(line)s; margin: 3px 6px; }
QMenu::indicator { width: 10px; height: 10px; left: 5px; border-radius: 3px; border: 1px solid %(line2)s; background: %(bg0)s; }
QMenu::indicator:checked { background: %(accent)s; border-color: %(accent)s; }

QToolBar { background: %(bg2)s; border: none; border-bottom: 1px solid %(line)s; spacing: 0px; padding: 1px 3px; font-size: 7pt; }
QToolBar::separator { background: %(line2)s; width: 1px; margin: 4px 2px; }
QToolButton { background: transparent; border: 1px solid transparent; border-radius: 5px; padding: 1px 2px; color: #b4c0d0; }
QToolButton:hover { background: %(bg3)s; border-color: %(line2)s; color: #ffffff; }
QToolButton:pressed { background: %(accent_bg)s; }
QToolButton:checked { background: %(accent_bg)s; border: 1px solid %(accent)s; color: #ffffff; }
QToolButton::menu-indicator { subcontrol-position: right bottom; subcontrol-origin: padding; right: 3px; bottom: 3px; }

QDockWidget { color: %(text)s; font-weight: 600; }
QDockWidget::title { background: %(bg2)s; padding: 9px 12px; border-bottom: 1px solid %(line)s; text-align: left; }
QDockWidget::close-button, QDockWidget::float-button { background: transparent; border-radius: 5px; padding: 1px; }
QDockWidget::close-button:hover, QDockWidget::float-button:hover { background: %(bg3)s; }

QTreeView, QTreeWidget, QListView { background: %(bg1)s; border: none; outline: 0; alternate-background-color: %(bg2)s; }
QTreeView::item { padding: 5px 3px; border-radius: 7px; margin: 1px 4px; }
QTreeView::item:hover { background: %(bg3)s; }
QTreeView::item:selected { background: %(accent_bg)s; color: #ffffff; border: 1px solid %(accent_dim)s; }
QHeaderView::section { background: %(bg2)s; color: %(muted)s; border: none; border-bottom: 1px solid %(line)s; padding: 6px 8px; }

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox { background: %(bg0)s; border: 1px solid %(line2)s; border-radius: 8px;
    padding: 5px 9px; min-height: 18px; selection-background-color: %(accent)s; selection-color: %(accent_text)s; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border: 1px solid %(accent)s; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView { background: %(bg2)s; border: 1px solid %(line2)s; border-radius: 8px; padding: 4px;
    selection-background-color: %(accent_bg)s; selection-color: #ffffff; outline: 0; }

QPushButton { background: %(bg3)s; border: 1px solid %(line2)s; border-radius: 9px; padding: 7px 18px; color: %(text)s; }
QPushButton:hover { border-color: %(accent)s; background: #212d3d; }
QPushButton:pressed { background: %(accent_bg)s; }
QPushButton:default { background: %(accent)s; border: 1px solid %(accent)s; color: %(accent_text)s; font-weight: 700; }
QPushButton:default:hover { background: #4bd5ff; }
QPushButton:disabled { color: #566274; background: %(bg2)s; border-color: %(line)s; }

QCheckBox, QRadioButton { spacing: 8px; background: transparent; }
QCheckBox::indicator { width: 16px; height: 16px; border-radius: 5px; border: 1px solid #3a4d68; background: %(bg0)s; }
QCheckBox::indicator:hover { border-color: %(accent)s; }
QCheckBox::indicator:checked { background: %(accent)s; border-color: %(accent)s; }

QRadioButton::indicator { width: 16px; height: 16px; border-radius: 9px; border: 1px solid #3a4d68; background: %(bg0)s; }
QRadioButton::indicator:hover { border-color: %(accent)s; }
QRadioButton::indicator:checked { background: %(accent)s; border-color: %(accent)s; }

QProgressBar { background: %(bg0)s; border: 1px solid %(line2)s; border-radius: 7px; text-align: center; min-height: 16px; color: %(text)s; }
QProgressBar::chunk { background: %(accent)s; border-radius: 6px; }

QScrollBar:vertical { background: transparent; width: 11px; margin: 2px; }
QScrollBar::handle:vertical { background: %(line2)s; border-radius: 4px; min-height: 32px; }
QScrollBar::handle:vertical:hover { background: #41577a; }
QScrollBar:horizontal { background: transparent; height: 11px; margin: 2px; }
QScrollBar::handle:horizontal { background: %(line2)s; border-radius: 4px; min-width: 32px; }
QScrollBar::handle:horizontal:hover { background: #41577a; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0px; height: 0px; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QStatusBar { background: %(bg0)s; color: %(muted)s; border-top: 1px solid %(line)s; }
QStatusBar::item { border: none; }
QToolTip { background: %(bg2)s; color: #f0f5fb; border: 1px solid %(line2)s; border-radius: 6px; padding: 5px 8px; }
QMainWindow::separator { background: %(line)s; width: 1px; height: 1px; }
QGroupBox { border: 1px solid %(line2)s; border-radius: 10px; margin-top: 12px; padding: 12px 10px 8px 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; color: %(muted)s; }
""" % C

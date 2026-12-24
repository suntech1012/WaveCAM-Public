"""Application bootstrap. Optional path arguments open files on startup."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from .branding import APP_NAME
from .main_window import create_window
from .ui_icons import make_app_icon


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv if argv is None else argv)
    app = QApplication(arguments[:1])
    app.setApplicationName("ClearCAM")
    app.setApplicationDisplayName(APP_NAME)
    app.setWindowIcon(make_app_icon())
    app.setOrganizationName("ClearCAM")
    window = create_window()
    targets = [Path(arg) for arg in arguments[1:] if Path(arg).exists()]
    if targets:
        window.open_paths(targets)
    window.show()
    return app.exec()

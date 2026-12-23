"""Application entry point for AVELIN CODE."""
from __future__ import annotations

import logging
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from avelin import __app_name__
from avelin.app.config import ASSETS_DIR
from avelin.app.logging_setup import setup_logging
from avelin.services import Services
from avelin.ui.main_window import MainWindow

log = logging.getLogger(__name__)


def main() -> int:
    setup_logging()
    log.info("Starting %s", __app_name__)

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName(__app_name__)
    app.setOrganizationName("AvelinCode")
    ico_path = ASSETS_DIR / "avelin_icon.ico"
    if ico_path.exists():
        app.setWindowIcon(QIcon(str(ico_path)))

    services = Services()
    window = MainWindow(services)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

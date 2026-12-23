"""Application entry point for AVELIN CODE."""
from __future__ import annotations

import logging
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from avelin import __app_name__
from avelin.app.config import ASSETS_DIR
from avelin.app.logging_setup import setup_logging
from avelin.services import Services
from avelin.ui.main_window import MainWindow
from avelin.ui.splash import WelcomeSplashScreen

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

    holder: dict[str, object] = {}

    def _show_main() -> None:
        win = holder.get("window")
        if win is not None:
            win.show()  # type: ignore[attr-defined]
            win.raise_()  # type: ignore[attr-defined]
            win.activateWindow()  # type: ignore[attr-defined]

    splash = WelcomeSplashScreen(duration_ms=20000, on_finished=_show_main)
    splash.show()
    app.processEvents()

    def _init_app() -> None:
        services = Services()
        window = MainWindow(services)
        holder["services"] = services
        holder["window"] = window

    QTimer.singleShot(60, _init_app)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

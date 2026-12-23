"""Shared QWebEngineView + QWebChannel helpers."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView

from avelin.app.config import WEB_DIR


class ExternalLinkPage(QWebEnginePage):
    def acceptNavigationRequest(self, url: QUrl, nav_type, isMainFrame: bool) -> bool:
        if url.scheme() in ("http", "https"):
            QDesktopServices.openUrl(url)
            return False
        if (
            url.scheme() == "file"
            and nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked
        ):
            QDesktopServices.openUrl(url)
            return False
        return super().acceptNavigationRequest(url, nav_type, isMainFrame)


def create_web_view(html_name: str, bridge: QObject, parent=None, bg_color: str = "#141414") -> tuple[QWebEngineView, QWebChannel]:
    view = QWebEngineView(parent)
    page = ExternalLinkPage(view)
    page.setBackgroundColor(QColor(bg_color))
    view.setPage(page)
    channel = QWebChannel(page)
    channel.registerObject("bridge", bridge)
    page.setWebChannel(channel)
    html_path = Path(WEB_DIR) / html_name
    view.load(QUrl.fromLocalFile(str(html_path)))
    return view, channel

"""20-second 3-act Animated Welcome Screen for AVELIN CODE with Get Started button.

Timeline:
  Act 1 (0.0s - 5.0s)  : Live typing "WELCOME AVELIN CODE" + subtitle
  Act 2 (5.0s - 10.0s) : Animated glowing geometric "A" logo with shimmer sweep
  Act 3 (10.0s - 18.5s): Colorful HTML code typing live in a mini editor window
  Act 4 (18.5s - 20.0s): Glowing "Get Started ->" button appears for user click
"""
from __future__ import annotations

import math
import time
from typing import Callable, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QPushButton, QWidget

from avelin import __app_name__, __version__

_WELCOME_TEXT = "WELCOME AVELIN CODE"

# Colorful HTML syntax-highlighted lines typed live in Act 3
_HTML_LINES: list[list[tuple[str, str]]] = [
    [("<!", "#94a3b8"), ("DOCTYPE ", "#f472b6"), ("html", "#38bdf8"), (">", "#94a3b8")],
    [("<", "#94a3b8"), ("html", "#f472b6"), (" lang", "#facc15"), ("=", "#94a3b8"), ('"id"', "#4ade80"), (">", "#94a3b8")],
    [("  <", "#94a3b8"), ("head", "#f472b6"), ("><", "#94a3b8"), ("title", "#f472b6"), (">", "#94a3b8"), ("AVELIN CODE", "#38bdf8"), ("</", "#94a3b8"), ("title", "#f472b6"), ("></", "#94a3b8"), ("head", "#f472b6"), (">", "#94a3b8")],
    [("  <", "#94a3b8"), ("body", "#f472b6"), (" class", "#facc15"), ("=", "#94a3b8"), ('"dark-ide"', "#4ade80"), (">", "#94a3b8")],
    [("    <", "#94a3b8"), ("section", "#f472b6"), (" class", "#facc15"), ("=", "#94a3b8"), ('"hero"', "#4ade80"), (">", "#94a3b8")],
    [("      <", "#94a3b8"), ("h1", "#f472b6"), (">", "#94a3b8"), ("Build Anything with AI", "#f8fafc"), ("</", "#94a3b8"), ("h1", "#f472b6"), (">", "#94a3b8")],
    [("    </", "#94a3b8"), ("section", "#f472b6"), (">", "#94a3b8")],
    [("  </", "#94a3b8"), ("body", "#f472b6"), (">", "#94a3b8")],
]

_TOTAL_HTML_CHARS = sum(sum(len(seg) for seg, _ in line) for line in _HTML_LINES)


class WelcomeSplashScreen(QWidget):
    """Frameless dark animated Welcome screen (20s sequence + Get Started button)."""

    def __init__(self, duration_ms: int = 20000, on_finished: Optional[Callable[[], None]] = None):
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(720, 520)
        self._duration_ms = max(4000, duration_ms)
        self._on_finished = on_finished
        self._t0 = time.perf_counter()
        self._done = False
        self._elapsed_override: Optional[float] = None  # used only for automated visual tests

        # Center on primary screen
        screen = self.screen()
        if screen:
            geo = screen.availableGeometry()
            self.move(
                geo.x() + (geo.width() - self.width()) // 2,
                geo.y() + (geo.height() - self.height()) // 2,
            )

        # Subtle Skip button in top-right corner
        self.btn_skip = QPushButton("Skip  ×", self)
        self.btn_skip.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_skip.setGeometry(624, 18, 76, 28)
        self.btn_skip.setStyleSheet(
            "QPushButton { background: rgba(30,41,59,180); color: #94a3b8; border: 1px solid #334155;"
            " border-radius: 8px; font-size: 11px; font-weight: 600; }"
            "QPushButton:hover { color: #f8fafc; border-color: #38bdf8; }"
        )
        self.btn_skip.clicked.connect(self.finish_now)

        # Prominent "Get Started ->" button (revealed at the end of the 20s animation)
        self.btn_start = QPushButton("Get Started  →", self)
        self.btn_start.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_start.setGeometry(250, 444, 220, 44)
        self.btn_start.setStyleSheet(
            "QPushButton {"
            "  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563eb, stop:0.5 #3b82f6, stop:1 #06b6d4);"
            "  color: #ffffff; border: 1px solid #60a5fa; border-radius: 12px;"
            "  font-size: 14px; font-weight: 700; letter-spacing: 0.5px;"
            "}"
            "QPushButton:hover {"
            "  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3b82f6, stop:1 #22d3ee);"
            "}"
        )
        self.btn_start.hide()
        self.btn_start.clicked.connect(self.finish_now)

        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60fps
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _elapsed(self) -> float:
        if self._elapsed_override is not None:
            return self._elapsed_override
        return time.perf_counter() - self._t0

    def finish_now(self) -> None:
        if self._done:
            return
        self._done = True
        self._timer.stop()
        self.close()
        if self._on_finished:
            self._on_finished()

    def _tick(self) -> None:
        t = self._elapsed()
        total_s = self._duration_ms / 1000.0
        # Reveal "Get Started ->" button once HTML code finishes typing (~18.5s in 20s mode)
        btn_reveal_s = total_s * 0.90
        if t >= btn_reveal_s and not self.btn_start.isVisible():
            self.btn_start.show()
            self.btn_start.raise_()
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        t = self._elapsed()
        total_s = self._duration_ms / 1000.0
        # Scale act boundaries proportionally to duration_ms (default 20s: 0-5s, 5-10s, 10-18.5s, 18.5-20s)
        s = total_s / 20.0
        t_act2 = 5.0 * s
        t_act3 = 10.0 * s
        t_act4 = 18.5 * s
        progress = min(1.0, t / total_s)

        w, h = float(self.width()), float(self.height())

        # 1. Dark rounded card background + aurora glow + dot grid
        card = QPainterPath()
        card.addRoundedRect(QRectF(6, 6, w - 12, h - 12), 22, 22)
        bg_grad = QLinearGradient(0, 0, w, h)
        bg_grad.setColorAt(0.0, QColor("#090D1A"))
        bg_grad.setColorAt(0.55, QColor("#0F172A"))
        bg_grad.setColorAt(1.0, QColor("#14102E"))
        p.fillPath(card, bg_grad)

        pulse = 0.5 + 0.5 * math.sin(t * 2.8)
        aurora = QRadialGradient(QPointF(w * 0.5, 130), 230 + 30 * pulse)
        aurora.setColorAt(0.0, QColor(56, 189, 248, int(42 + 28 * pulse)))
        aurora.setColorAt(0.5, QColor(99, 102, 241, int(22 + 14 * pulse)))
        aurora.setColorAt(1.0, QColor(15, 23, 42, 0))
        p.save()
        p.setClipPath(card)
        p.fillRect(QRectF(0, 0, w, h), aurora)
        p.setPen(QPen(QColor(148, 163, 184, 18), 1.2))
        for gx in range(26, int(w) - 18, 28):
            for gy in range(26, int(h) - 18, 28):
                p.drawPoint(gx, gy)
        p.restore()

        border_grad = QLinearGradient(0, 0, w, h)
        border_grad.setColorAt(0.0, QColor("#38BDF8"))
        border_grad.setColorAt(0.5, QColor("#6366F1"))
        border_grad.setColorAt(1.0, QColor("#22D3EE"))
        p.setPen(QPen(border_grad, 1.6))
        p.drawPath(card)

        # -----------------------------------------------------------------
        # ACT 1 (0s - 5s): Typing "WELCOME AVELIN CODE"
        # -----------------------------------------------------------------
        type_frac = min(1.0, max(0.0, (t - 0.3 * s) / (3.4 * s)))
        n_chars = int(round(type_frac * len(_WELCOME_TEXT)))
        shown_title = _WELCOME_TEXT[:n_chars]

        title_font = QFont("Segoe UI", 24, QFont.Weight.Bold)
        title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.8)
        p.setFont(title_font)
        fm_title = p.fontMetrics()
        tw = fm_title.horizontalAdvance(shown_title)
        tx = (w - tw) / 2.0
        ty = 64.0

        p.setPen(QColor("#F8FAFC"))
        p.drawText(QPointF(tx, ty), shown_title)

        # Blinking typing cursor during Act 1
        if t < t_act2 and (n_chars < len(_WELCOME_TEXT) or int(t * 3.5) % 2 == 0):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#38BDF8"))
            p.drawRect(QRectF(tx + tw + 4, ty - 22, 4, 26))

        # Subtitle fades in at end of Act 1
        sub_alpha = int(255 * min(1.0, max(0.0, (t - 3.6 * s) / (1.0 * s))))
        if sub_alpha > 0:
            p.setFont(QFont("Segoe UI", 10))
            p.setPen(QColor(148, 163, 184, sub_alpha))
            p.drawText(
                QRectF(0, 74, w, 22),
                Qt.AlignmentFlag.AlignCenter,
                f"Universal AI Coding Agent  •  v{__version__}",
            )

        # -----------------------------------------------------------------
        # ACT 2 (5s - 10s): Animated Logo AVELIN CODE
        # -----------------------------------------------------------------
        if t >= t_act2:
            act2_p = min(1.0, (t - t_act2) / (1.4 * s))
            # Smooth ease-out cubic
            ease = 1.0 - (1.0 - act2_p) ** 3
            logo_sz = 84.0 * (0.45 + 0.55 * ease)
            lx = (w - logo_sz) / 2.0
            ly = 108.0 + (84.0 - logo_sz) / 2.0
            p.save()
            p.setOpacity(min(1.0, act2_p * 1.3))
            self._draw_animated_logo(p, lx, ly, logo_sz, t - t_act2, pulse)
            p.restore()

        # -----------------------------------------------------------------
        # ACT 3 (10s - 18.5s): Colorful HTML Code Typing Live
        # -----------------------------------------------------------------
        if t >= t_act3:
            card_alpha = min(1.0, (t - t_act3) / (0.8 * s))
            p.save()
            p.setOpacity(card_alpha)
            html_elapsed = max(0.0, t - (t_act3 + 0.5 * s))
            html_dur = max(0.5, t_act4 - (t_act3 + 0.5 * s))
            self._draw_html_code_card(p, 42, 208, w - 84, 212, html_elapsed, html_dur, t)
            p.restore()

        # -----------------------------------------------------------------
        # Bottom Progress Bar (visible until Get Started button appears)
        # -----------------------------------------------------------------
        if not self.btn_start.isVisible():
            if t < t_act2:
                status = "Act 1/3 — Welcome to AVELIN CODE…"
            elif t < t_act3:
                status = "Act 2/3 — Initializing AVELIN CODE Engine…"
            else:
                status = "Act 3/3 — Live HTML Coding Preview…"

            p.setFont(QFont("Segoe UI", 9))
            p.setPen(QColor("#94A3B8"))
            p.drawText(QRectF(44, 444, w - 160, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, status)
            p.setPen(QColor("#38BDF8"))
            p.drawText(
                QRectF(w - 110, 444, 66, 20),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{int(progress * 100)}%",
            )

            bar_bg = QPainterPath()
            bar_bg.addRoundedRect(QRectF(44, 470, w - 88, 6), 3, 3)
            p.fillPath(bar_bg, QColor("#1E293B"))

            fill_w = max(10.0, (w - 88) * progress)
            bar_fg = QPainterPath()
            bar_fg.addRoundedRect(QRectF(44, 470, fill_w, 6), 3, 3)
            bar_grad = QLinearGradient(44, 0, 44 + fill_w, 0)
            bar_grad.setColorAt(0.0, QColor("#38BDF8"))
            bar_grad.setColorAt(0.55, QColor("#3B82F6"))
            bar_grad.setColorAt(1.0, QColor("#A855F7"))
            p.fillPath(bar_fg, bar_grad)

    def _draw_animated_logo(self, p: QPainter, x: float, y: float, sz: float, t: float, pulse: float) -> None:
        p.save()
        p.translate(x, y)
        s = sz / 256.0
        p.scale(s, s)

        badge = QPainterPath()
        badge.addRoundedRect(QRectF(8, 8, 240, 240), 54, 54)
        bg = QLinearGradient(0, 0, 256, 256)
        bg.setColorAt(0.0, QColor("#0F172A"))
        bg.setColorAt(1.0, QColor("#1E1B4B"))
        p.fillPath(badge, bg)
        p.setPen(QPen(QColor(59, 130, 246, int(130 + 100 * pulse)), 6))
        p.drawPath(badge)

        a_path = QPainterPath()
        a_path.setFillRule(Qt.FillRule.OddEvenFill)
        a_path.moveTo(128, 42)
        a_path.lineTo(206, 206)
        a_path.lineTo(172, 206)
        a_path.lineTo(154, 166)
        a_path.lineTo(102, 166)
        a_path.lineTo(84, 206)
        a_path.lineTo(50, 206)
        a_path.closeSubpath()
        a_path.moveTo(128, 96)
        a_path.lineTo(112, 138)
        a_path.lineTo(144, 138)
        a_path.closeSubpath()

        a_grad = QLinearGradient(50, 42, 206, 206)
        a_grad.setColorAt(0.0, QColor("#38BDF8"))
        a_grad.setColorAt(0.5, QColor("#3B82F6"))
        a_grad.setColorAt(1.0, QColor("#8B5CF6"))
        p.fillPath(a_path, a_grad)

        bar = QPainterPath()
        bar.moveTo(88, 154)
        bar.lineTo(174, 136)
        bar.lineTo(168, 154)
        bar.lineTo(82, 172)
        bar.closeSubpath()
        c_grad = QLinearGradient(82, 154, 174, 154)
        c_grad.setColorAt(0.0, QColor("#22D3EE"))
        c_grad.setColorAt(1.0, QColor("#60A5FA"))
        p.fillPath(bar, c_grad)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(224, 242, 254, int(185 + 70 * pulse)))
        p.drawEllipse(QPointF(128, 42), 6 + 2.5 * pulse, 6 + 2.5 * pulse)

        sweep = ((t * 1.1) % 1.9) * 320.0 - 80.0
        p.setClipPath(badge)
        shimmer = QLinearGradient(sweep - 45, 0, sweep + 45, 256)
        shimmer.setColorAt(0.0, QColor(255, 255, 255, 0))
        shimmer.setColorAt(0.5, QColor(255, 255, 255, 65))
        shimmer.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(QRectF(0, 0, 256, 256), shimmer)
        p.restore()

    def _draw_html_code_card(
        self, p: QPainter, x: float, y: float, w: float, h: float,
        html_elapsed: float, html_dur: float, t: float
    ) -> None:
        box = QPainterPath()
        box.addRoundedRect(QRectF(x, y, w, h), 14, 14)
        p.fillPath(box, QColor(9, 13, 24, 240))
        p.setPen(QPen(QColor("#1E293B"), 1.2))
        p.drawPath(box)

        for idx, col in enumerate(("#EF4444", "#EAB308", "#22C55E")):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(col))
            p.drawEllipse(QPointF(x + 18 + idx * 14, y + 15), 4.2, 4.2)

        p.setFont(QFont("Cascadia Code", 8))
        p.setPen(QColor("#94A3B8"))
        p.drawText(QRectF(x + 66, y + 5, 240, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "index.html  •  HTML5 Live")

        p.setPen(QPen(QColor("#1E293B"), 1.0))
        p.drawLine(QPointF(x + 1, y + 29), QPointF(x + w - 1, y + 29))

        code_font = QFont("Cascadia Code", 9)
        p.setFont(code_font)
        fm = p.fontMetrics()

        chars_to_show = int(min(_TOTAL_HTML_CHARS, (html_elapsed / html_dur) * _TOTAL_HTML_CHARS))
        remaining = chars_to_show
        cursor_x = x + 42
        cursor_y = y + 50

        for row_idx, tokens in enumerate(_HTML_LINES):
            ly = y + 50 + row_idx * 21
            p.setPen(QColor("#475569"))
            p.drawText(QPointF(x + 14, ly), f"{row_idx + 1:02d}")

            cx = x + 42
            if remaining <= 0:
                continue
            for seg_text, hex_col in tokens:
                if remaining <= 0:
                    break
                piece = seg_text[:remaining]
                remaining -= len(piece)
                p.setPen(QColor(hex_col))
                p.drawText(QPointF(cx, ly), piece)
                cx += fm.horizontalAdvance(piece)
            cursor_x, cursor_y = cx, ly

        if int(t * 4) % 2 == 0 or chars_to_show < _TOTAL_HTML_CHARS:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#38BDF8"))
            p.drawRect(QRectF(cursor_x + 2, cursor_y - 11, 6, 13))

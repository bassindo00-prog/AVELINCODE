"""Animated Welcome Splash Screen for AVELIN CODE (60fps native QPainter, instant startup)."""
from __future__ import annotations

import math
import time
from typing import Callable, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from avelin import __app_name__, __version__

# Syntax-highlighted code lines typed live on the Welcome screen
_CODE_LINES: list[list[tuple[str, str]]] = [
    [("import ", "#c084fc"), ("{ ", "#94a3b8"), ("AvelinAgent", "#38bdf8"), (" } ", "#94a3b8"), ("from ", "#c084fc"), ('"@avelin/core"', "#4ade80"), (";", "#94a3b8")],
    [("const ", "#c084fc"), ("agent ", "#e2e8f0"), ("= ", "#94a3b8"), ("await ", "#c084fc"), ("AvelinAgent", "#38bdf8"), (".boot(", "#e2e8f0"), ('"windows"', "#4ade80"), (");", "#e2e8f0")],
    [("await ", "#c084fc"), ("agent", "#e2e8f0"), (".connect(", "#94a3b8"), ('"vps-llm"', "#4ade80"), (", { models: ", "#94a3b8"), ("368", "#facc15"), (", stream: ", "#94a3b8"), ("true", "#38bdf8"), (" });", "#94a3b8")],
    [("await ", "#c084fc"), ("agent", "#e2e8f0"), (".mountTerminal(", "#94a3b8"), ('"ConPTY"', "#4ade80"), (");", "#94a3b8")],
    [("agent", "#e2e8f0"), (".ready(); ", "#38bdf8"), ("// Welcome to AVELIN CODE", "#64748b")],
]

_TOTAL_CODE_CHARS = sum(sum(len(seg) for seg, _ in line) for line in _CODE_LINES)


class WelcomeSplashScreen(QWidget):
    """Frameless dark animated welcome screen with glowing 'A' logo and live typing code."""

    def __init__(self, duration_ms: int = 2800, on_finished: Optional[Callable[[], None]] = None):
        super().__init__(
            None,
            Qt.WindowType.SplashScreen
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(620, 410)
        self._duration_ms = max(1200, duration_ms)
        self._on_finished = on_finished
        self._t0 = time.perf_counter()
        self._done = False
        self._progress = 0.0
        self._status = "Initializing AVELIN CODE…"

        # Center on primary screen
        screen = self.screen()
        if screen:
            geo = screen.availableGeometry()
            self.move(
                geo.x() + (geo.width() - self.width()) // 2,
                geo.y() + (geo.height() - self.height()) // 2,
            )

        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60fps
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_status(self, text: str) -> None:
        self._status = text

    def finish_now(self) -> None:
        if self._done:
            return
        self._done = True
        self._timer.stop()
        self.close()
        if self._on_finished:
            self._on_finished()

    def mousePressEvent(self, event) -> None:
        # Allow clicking the splash screen to skip immediately once app is ready
        if (time.perf_counter() - self._t0) > 0.6:
            self.finish_now()

    def _tick(self) -> None:
        elapsed_ms = (time.perf_counter() - self._t0) * 1000.0
        self._progress = min(1.0, elapsed_ms / self._duration_ms)

        if self._progress < 0.28:
            self._status = "Initializing workspace & SQLite engine…"
        elif self._progress < 0.58:
            self._status = "Connecting AI providers (368+ models)…"
        elif self._progress < 0.85:
            self._status = "Mounting Windows ConPTY terminal & Monaco…"
        else:
            self._status = "Welcome to AVELIN CODE — Ready!"

        # Smooth fade-out in the final 320ms
        fade_start = self._duration_ms - 320
        if elapsed_ms >= fade_start:
            alpha = max(0.0, 1.0 - (elapsed_ms - fade_start) / 320.0)
            self.setWindowOpacity(alpha)

        self.update()
        if elapsed_ms >= self._duration_ms:
            self.finish_now()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        t = time.perf_counter() - self._t0
        w, h = float(self.width()), float(self.height())

        # 1. Rounded dark card background
        card = QPainterPath()
        card.addRoundedRect(QRectF(6, 6, w - 12, h - 12), 20, 20)
        bg_grad = QLinearGradient(0, 0, w, h)
        bg_grad.setColorAt(0.0, QColor("#0B1020"))
        bg_grad.setColorAt(0.55, QColor("#0F172A"))
        bg_grad.setColorAt(1.0, QColor("#13112B"))
        p.fillPath(card, bg_grad)

        # Ambient breathing aurora glow behind logo
        pulse = 0.5 + 0.5 * math.sin(t * 3.2)
        aurora = QRadialGradient(QPointF(w * 0.5, 96), 190 + 25 * pulse)
        aurora.setColorAt(0.0, QColor(56, 189, 248, int(48 + 26 * pulse)))
        aurora.setColorAt(0.45, QColor(99, 102, 241, int(24 + 14 * pulse)))
        aurora.setColorAt(1.0, QColor(15, 23, 42, 0))
        p.save()
        p.setClipPath(card)
        p.fillRect(QRectF(0, 0, w, h), aurora)

        # Subtle dot grid background
        p.setPen(QPen(QColor(148, 163, 184, 18), 1.2))
        for gx in range(24, int(w) - 16, 28):
            for gy in range(24, int(h) - 16, 28):
                p.drawPoint(gx, gy)
        p.restore()

        # Glowing outer card border
        border_grad = QLinearGradient(0, 0, w, h)
        border_grad.setColorAt(0.0, QColor("#38BDF8"))
        border_grad.setColorAt(0.5, QColor("#6366F1"))
        border_grad.setColorAt(1.0, QColor("#22D3EE"))
        p.setPen(QPen(border_grad, 1.5))
        p.drawPath(card)

        # 2. Animated geometric "A" logo (scale-in + breathing glow + shimmer sweep)
        logo_scale = min(1.0, 0.72 + 0.28 * min(1.0, t / 0.45))
        logo_size = 76.0 * logo_scale
        lx = (w - logo_size) / 2.0
        ly = 34.0 + (76.0 - logo_size) / 2.0
        self._draw_animated_logo(p, lx, ly, logo_size, t, pulse)

        # 3. Brand title & Welcome subtitle
        title_alpha = int(255 * min(1.0, max(0.0, (t - 0.15) / 0.4)))
        title_font = QFont("Segoe UI", 21, QFont.Weight.Bold)
        title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.2)
        p.setFont(title_font)
        p.setPen(QColor(248, 250, 252, title_alpha))
        p.drawText(QRectF(0, 120, w, 34), Qt.AlignmentFlag.AlignCenter, f"WELCOME TO {__app_name__}")

        sub_font = QFont("Segoe UI", 10)
        p.setFont(sub_font)
        p.setPen(QColor(148, 163, 184, title_alpha))
        p.drawText(
            QRectF(0, 154, w, 22),
            Qt.AlignmentFlag.AlignCenter,
            f"Universal AI Coding Agent  •  v{__version__}",
        )

        # 4. Animated Live Code Card
        self._draw_code_card(p, 34, 192, w - 68, 152, t)

        # 5. Bottom status & neon progress bar
        p.setFont(QFont("Segoe UI", 9))
        p.setPen(QColor("#94A3B8"))
        p.drawText(QRectF(36, 356, w - 120, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._status)
        p.setPen(QColor("#38BDF8"))
        p.drawText(
            QRectF(w - 100, 356, 64, 20),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"{int(self._progress * 100)}%",
        )

        bar_rect = QRectF(36, 381, w - 72, 5)
        bar_bg = QPainterPath()
        bar_bg.addRoundedRect(bar_rect, 2.5, 2.5)
        p.fillPath(bar_bg, QColor("#1E293B"))

        fill_w = max(8.0, (w - 72) * self._progress)
        bar_fg = QPainterPath()
        bar_fg.addRoundedRect(QRectF(36, 381, fill_w, 5), 2.5, 2.5)
        bar_grad = QLinearGradient(36, 0, 36 + fill_w, 0)
        bar_grad.setColorAt(0.0, QColor("#38BDF8"))
        bar_grad.setColorAt(0.6, QColor("#3B82F6"))
        bar_grad.setColorAt(1.0, QColor("#A855F7"))
        p.fillPath(bar_fg, bar_grad)

    def _draw_animated_logo(self, p: QPainter, x: float, y: float, sz: float, t: float, pulse: float) -> None:
        p.save()
        p.translate(x, y)
        s = sz / 256.0
        p.scale(s, s)

        # Outer rounded badge
        badge = QPainterPath()
        badge.addRoundedRect(QRectF(8, 8, 240, 240), 54, 54)
        bg = QLinearGradient(0, 0, 256, 256)
        bg.setColorAt(0.0, QColor("#0F172A"))
        bg.setColorAt(1.0, QColor("#1E1B4B"))
        p.fillPath(badge, bg)
        p.setPen(QPen(QColor(59, 130, 246, int(120 + 95 * pulse)), 6))
        p.drawPath(badge)

        # Geometric "A"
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

        # Cyan crossbar slash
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

        # Apex spark dot
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(224, 242, 254, int(180 + 75 * pulse)))
        p.drawEllipse(QPointF(128, 42), 6 + 2 * pulse, 6 + 2 * pulse)

        # Shimmer light sweep across logo
        sweep = ((t * 1.15) % 1.8) * 320.0 - 80.0
        p.setClipPath(badge)
        shimmer = QLinearGradient(sweep - 45, 0, sweep + 45, 256)
        shimmer.setColorAt(0.0, QColor(255, 255, 255, 0))
        shimmer.setColorAt(0.5, QColor(255, 255, 255, 55))
        shimmer.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(QRectF(0, 0, 256, 256), shimmer)
        p.restore()

    def _draw_code_card(self, p: QPainter, x: float, y: float, w: float, h: float, t: float) -> None:
        box = QPainterPath()
        box.addRoundedRect(QRectF(x, y, w, h), 12, 12)
        p.fillPath(box, QColor(9, 13, 24, 235))
        p.setPen(QPen(QColor("#1E293B"), 1.0))
        p.drawPath(box)

        # Mini editor title bar (3 macOS-style dots + filename)
        for idx, col in enumerate(("#EF4444", "#EAB308", "#22C55E")):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(col))
            p.drawEllipse(QPointF(x + 16 + idx * 14, y + 14), 4.0, 4.0)

        p.setFont(QFont("Cascadia Code", 8))
        p.setPen(QColor("#64748B"))
        p.drawText(QRectF(x + 62, y + 5, 220, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "avelin_boot.ts  •  live")

        p.setPen(QPen(QColor("#1E293B"), 1.0))
        p.drawLine(QPointF(x + 1, y + 27), QPointF(x + w - 1, y + 27))

        # Live typing animation across the 5 code lines
        code_font = QFont("Cascadia Code", 9)
        p.setFont(code_font)
        fm = p.fontMetrics()

        chars_to_show = int(min(_TOTAL_CODE_CHARS, max(0.0, (t - 0.15) / 1.9) * _TOTAL_CODE_CHARS))
        remaining = chars_to_show
        cursor_x = x + 38
        cursor_y = y + 48

        for row_idx, tokens in enumerate(_CODE_LINES):
            ly = y + 48 + row_idx * 22
            # Line number
            p.setPen(QColor("#475569"))
            p.drawText(QPointF(x + 12, ly), f"{row_idx + 1:02d}")

            cx = x + 38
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

        # Blinking neon typing cursor
        if int(t * 4) % 2 == 0 or chars_to_show < _TOTAL_CODE_CHARS:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#38BDF8"))
            p.drawRect(QRectF(cursor_x + 2, cursor_y - 11, 6, 13))

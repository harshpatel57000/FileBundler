# PROJECT: TRACCY (Selected File)
**Included Files:** 4

## FILE STRUCTURE
```text
TRACCY/
├── core/
│   ├── conversation.py
│   └── conversation_controller.py
├── voice/
│   └── voice_engine.py
└── main.py
```

## CODE

### `core/conversation.py`
```py
import re


class ConversationContext:
    """
    Tracks active subjects/entities and conversational intent across turns
    (similar to a Spring @SessionScope bean for dialogue state).
    """

    TECH_PATTERNS = [
        r"\b(flutter(?:\s+app(?:lication)?)?)\b",
        r"\b(spring\s*boot(?:\s+(?:api|backend|server|app))?)\b",
        r"\b(mysql|postgresql|sqlite|database|db)\b",
        r"\b(rest\s*api|api|endpoint|backend|frontend)\b",
        r"\b(jwt|authentication|security|token)\b",
        r"\b(aws|ec2|docker|ubuntu|linux)\b",
        r"\b(python|java|dart|pyside6|ollama|traccy)\b",
    ]

    PRONOUNS = {"it", "that", "this", "they", "them", "there"}

    EXPLICIT_PLAN_TRIGGERS = (
        "create a plan",
        "make a plan",
        "step-by-step plan",
        "build a complete",
        "generate project",
        "scaffold project",
    )

    def __init__(self):
        self.active_entities: list[str] = []
        self.last_language: str = "en"
        self.turn_count: int = 0

    def reset(self):
        self.active_entities.clear()
        self.turn_count = 0

    def update_from_user_turn(self, text: str, detected_lang: str = "en") -> str:
        """
        Extracts subjects from user speech and appends subtle reference hints
        when pronouns ('it', 'that', 'this') appear in follow-up questions.
        """
        self.turn_count += 1
        if detected_lang:
            self.last_language = detected_lang

        lower = text.lower()
        for pattern in self.TECH_PATTERNS:
            for match in re.findall(pattern, lower):
                clean = match.strip()
                if clean and clean not in self.active_entities:
                    self.active_entities.append(clean)
                    if len(self.active_entities) > 4:
                        self.active_entities.pop(0)

        words = set(re.findall(r"\b[a-z]+\b", lower))
        has_pronoun = bool(words & self.PRONOUNS)

        if has_pronoun and self.active_entities:
            context_hint = ", ".join(self.active_entities[-2:])
            return f"{text}\n[Context Note: User's 'it/that/this' likely refers to: {context_hint}]"

        return text

    def should_trigger_formal_plan(self, text: str) -> bool:
        """
        Prevents casual chat ('can you change this UI?') from being hijacked
        by the heavy project-scaffolding planner.
        """
        lower = text.lower().strip()
        return any(trigger in lower for trigger in self.EXPLICIT_PLAN_TRIGGERS)
```

### `core/conversation_controller.py`
```py
from dataclasses import dataclass
from enum import Enum, auto
from threading import RLock
from typing import Optional

from PySide6.QtCore import QObject, Signal


class ConversationState(Enum):
    IDLE = auto()
    LISTENING = auto()
    THINKING = auto()
    SPEAKING = auto()
    INTERRUPTED = auto()


@dataclass
class ConversationTurn:
    turn_id: int
    user_text: str
    language: str
    cancelled: bool = False
    ai_finished: bool = False
    playback_started: bool = False
    playback_finished: bool = False
    completed: bool = False
    response_text: str = ""


class ConversationController(QObject):

    state_changed = Signal(str)
    turn_started = Signal(int, str)
    turn_cancelled = Signal(int)
    response_completed = Signal(int, str)

    def __init__(self, parent=None):
        super().__init__(parent)

        self._lock = RLock()
        self._next_turn_id = 1
        self._current_turn: Optional[ConversationTurn] = None

        self._state = ConversationState.IDLE

        self._last_answer = ""
        self._last_language = "en"

    # --------------------------------------------------
    # STATE MANAGEMENT
    # --------------------------------------------------

    @property
    def state(self):
        with self._lock:
            return self._state

    def _set_state(self, new_state: ConversationState):
        with self._lock:
            if self._state == new_state:
                return

            self._state = new_state

        self.state_changed.emit(new_state.name)

    # --------------------------------------------------
    # START A NEW TURN
    # --------------------------------------------------

    def start_turn(self, user_text: str, language: str = "en") -> int:

        old_id = None

        with self._lock:
            old_turn = self._current_turn

            if old_turn is not None and not old_turn.cancelled:
                old_turn.cancelled = True
                old_id = old_turn.turn_id

            turn_id = self._next_turn_id
            self._next_turn_id += 1

            self._current_turn = ConversationTurn(
                turn_id=turn_id,
                user_text=user_text,
                language=language,
            )

        if old_id is not None:
            self.turn_cancelled.emit(old_id)

        self._set_state(ConversationState.THINKING)
        self.turn_started.emit(turn_id, user_text)

        return turn_id

    # --------------------------------------------------
    # TURN VALIDATION
    # --------------------------------------------------

    def is_current_turn(self, turn_id: int) -> bool:
        with self._lock:
            turn = self._current_turn

            return (
                turn is not None
                and turn.turn_id == turn_id
                and not turn.cancelled
                and not turn.completed
            )

    def get_current_turn_id(self):
        with self._lock:
            turn = self._current_turn

            if turn is None or turn.cancelled or turn.completed:
                return None

            return turn.turn_id

    # --------------------------------------------------
    # AI GENERATION
    # --------------------------------------------------

    def append_response(self, turn_id: int, text: str):

        with self._lock:
            turn = self._current_turn

            if (
                turn is None
                or turn.turn_id != turn_id
                or turn.cancelled
                or turn.ai_finished
                or turn.completed
            ):
                return False

            turn.response_text += text

        return True

    def mark_ai_finished(self, turn_id: int):

        with self._lock:
            turn = self._current_turn

            if (
                turn is None
                or turn.turn_id != turn_id
                or turn.cancelled
                or turn.completed
                or turn.ai_finished
            ):
                return False

            turn.ai_finished = True

            self._last_answer = turn.response_text
            self._last_language = turn.language

        self._check_completion(turn_id)

        return True

    # --------------------------------------------------
    # PLAYBACK
    # --------------------------------------------------

    def mark_playback_started(self, turn_id: int):

        with self._lock:
            turn = self._current_turn

            if (
                turn is None
                or turn.turn_id != turn_id
                or turn.cancelled
                or turn.completed
                or turn.playback_finished
            ):
                return False

            turn.playback_started = True

        self._set_state(ConversationState.SPEAKING)

        return True

    def mark_playback_finished(self, turn_id: int):

        with self._lock:
            turn = self._current_turn

            if (
                turn is None
                or turn.turn_id != turn_id
                or turn.cancelled
                or turn.completed
                or turn.playback_finished
            ):
                return False

            turn.playback_finished = True

        self._check_completion(turn_id)

        return True

    # --------------------------------------------------
    # EXACTLY-ONCE COMPLETION
    # --------------------------------------------------

    def _check_completion(self, turn_id: int):

        response = None

        with self._lock:
            turn = self._current_turn

            if (
                turn is None
                or turn.turn_id != turn_id
                or turn.cancelled
                or turn.completed
            ):
                return

            if not (
                turn.ai_finished
                and turn.playback_finished
            ):
                return

            turn.completed = True
            response = turn.response_text

        self._set_state(ConversationState.LISTENING)

        self.response_completed.emit(
            turn_id,
            response,
        )

    # --------------------------------------------------
    # INTERRUPT / CANCEL
    # --------------------------------------------------

    def cancel_current_turn(self):

        with self._lock:
            turn = self._current_turn

            if turn is None or turn.cancelled or turn.completed:
                return None

            turn.cancelled = True
            turn_id = turn.turn_id

        self._set_state(ConversationState.INTERRUPTED)
        self.turn_cancelled.emit(turn_id)

        return turn_id

    # --------------------------------------------------
    # LAST ANSWER
    # --------------------------------------------------

    def get_last_answer(self):

        with self._lock:
            if not self._last_answer:
                return None

            return {
                "text": self._last_answer,
                "language": self._last_language,
            }

    # --------------------------------------------------
    # RESET
    # --------------------------------------------------

    def reset(self):

        self.cancel_current_turn()

        with self._lock:
            self._current_turn = None

        self._set_state(ConversationState.IDLE)
```

### `main.py`
```py
import json
import math
import os
import re
import sys
import traceback
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QRadialGradient, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from core.brain import TraccyBrain
from core.conversation_controller import ConversationController
from core.permissions import PermissionManager
from core.planner import CollaborativePlanner
from memory.db import TraccyMemory
from tools.api_tester import run_comprehensive_api_audit
from tools.code_scanner import read_code_file
from tools.workspace_control import WorkspaceController
from voice.voice_engine import VoiceEngine


# ==============================================================================
# BACKGROUND WORKERS (SEPARATE COMPLETION SIGNALS FROM QThread.finished)
# ==============================================================================
class AIWorker(QThread):
    token_received = Signal(str)
    sentence_ready = Signal(str, str)
    reply_finished = Signal(str, bool)

    def __init__(
        self,
        brain: TraccyBrain,
        prompt: str,
        is_plan: bool = False,
        max_tokens: int = 220,
        detected_lang: str = "en",
        stateless: bool = False,
        save_to_memory: bool = True,
        turn_id: int | None = None,
        controller: ConversationController | None = None,
    ):
        super().__init__()
        self.brain = brain
        self.prompt = prompt
        self.is_plan = is_plan
        self.max_tokens = max_tokens
        self.detected_lang = detected_lang
        self.stateless = stateless
        self.save_to_memory = save_to_memory
        self.turn_id = turn_id
        self.controller = controller
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def _is_stale(self) -> bool:
        if self._cancelled:
            return True
        if self.controller is not None and self.turn_id is not None:
            return not self.controller.is_current_turn(self.turn_id)
        return False

    def run(self):
        collected = []
        sentence_buf = ""
        try:
            for token in self.brain.ask_stream(
                self.prompt,
                stateless=self.stateless,
                save_to_memory=self.save_to_memory,
                max_tokens=self.max_tokens,
                detected_lang=self.detected_lang,
            ):
                if self._is_stale():
                    return
                collected.append(token)
                if self.controller is not None and self.turn_id is not None:
                    self.controller.append_response(self.turn_id, token)
                self.token_received.emit(token)

                sentence_buf += token
                parts = re.split(r"(?<=[.!?।])\s+", sentence_buf)
                if len(parts) > 1:
                    for complete in parts[:-1]:
                        if complete.strip() and not self._is_stale():
                            self.sentence_ready.emit(complete.strip(), self.detected_lang)
                    sentence_buf = parts[-1]
        except Exception as e:
            err = f"[AI ERROR]: {str(e)}"
            collected.append(err)
            if not self._is_stale():
                self.token_received.emit(err)

        if not self._is_stale():
            if sentence_buf.strip():
                self.sentence_ready.emit(sentence_buf.strip(), self.detected_lang)
            full_reply = "".join(collected)
            self.reply_finished.emit(full_reply, self.is_plan)


class AuditWorker(QThread):
    audit_finished = Signal(dict)

    def __init__(self, method: str, url: str, token: str, body: str, runs: int):
        super().__init__()
        self.method = method
        self.url = url
        self.token = token
        self.body = body
        self.runs = runs

    def run(self):
        result = run_comprehensive_api_audit(
            self.method, self.url, self.token, self.body, self.runs
        )
        self.audit_finished.emit(result)


# ==============================================================================
# UPGRADED HOLOGRAPHIC TOUCH & BUTTON SNAP OVERLAY
# ==============================================================================
class RippleEffectOverlay(QWidget):
    """
    Clean Iron Man / TRACCY holographic interaction overlay:
    - Screen touch: dual expanding cyan-white plasma waves + 6 radial energy sparks
    - Button click: 4-corner tactical lock-on brackets snapping inward + glowing pulse ring
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.effects: list[dict] = []

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._animate)

    def spawn_ripple(self, pos: QPointF, is_button: bool = False):
        self.effects.append({
            "x": pos.x(),
            "y": pos.y(),
            "progress": 0.0,
            "rot": 0.0,
            "is_btn": is_button,
        })
        if not self.timer.isActive():
            self.timer.start(16)
        self.update()

    def _animate(self):
        alive = []
        for ef in self.effects:
            ef["progress"] += 0.045 if ef["is_btn"] else 0.038
            ef["rot"] = (ef["rot"] + 6.0) % 360.0
            if ef["progress"] < 1.0:
                alive.append(ef)
        self.effects = alive
        if not self.effects:
            self.timer.stop()
        self.update()

    def paintEvent(self, event):
        if not self.effects:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        for ef in self.effects:
            x, y = ef["x"], ef["y"]
            p = ef["progress"]
            ease = 1.0 - (1.0 - p) ** 3
            alpha = int(255 * (1.0 - p))

            if ef["is_btn"]:
                bracket_dist = 36.0 - (16.0 * ease)
                b_len = 8.0
                c_amber = QColor(245, 158, 11, alpha)
                c_white = QColor(248, 250, 252, int(alpha * 0.9))

                ring_r = 10.0 + 34.0 * ease
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(c_amber, 1.8))
                painter.drawEllipse(QPointF(x, y), ring_r, ring_r)

                arc_r = 14.0 + 16.0 * ease
                painter.setPen(QPen(c_white, 2.0))
                arc_rect = QRectF(x - arc_r, y - arc_r, arc_r * 2.0, arc_r * 2.0)
                for k in range(2):
                    painter.drawArc(arc_rect, int((ef["rot"] + k * 180) * 16), 70 * 16)

                painter.setPen(QPen(c_white, 2.0))
                for sx in (-1, 1):
                    for sy in (-1, 1):
                        cx_b = x + sx * bracket_dist
                        cy_b = y + sy * bracket_dist
                        painter.drawLine(QPointF(cx_b, cy_b), QPointF(cx_b - sx * b_len, cy_b))
                        painter.drawLine(QPointF(cx_b, cy_b), QPointF(cx_b, cy_b - sy * b_len))
            else:
                r1 = 6.0 + 54.0 * ease
                r2 = 4.0 + 32.0 * ease

                grad = QRadialGradient(QPointF(x, y), r1)
                grad.setColorAt(0.0, QColor(56, 189, 248, int(alpha * 0.35)))
                grad.setColorAt(0.65, QColor(56, 189, 248, int(alpha * 0.08)))
                grad.setColorAt(1.0, QColor(0, 0, 0, 0))
                painter.setBrush(grad)
                painter.setPen(Qt.NoPen)
                painter.drawEllipse(QPointF(x, y), r1, r1)

                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(56, 189, 248, alpha), 1.8))
                painter.drawEllipse(QPointF(x, y), r1, r1)

                painter.setPen(QPen(QColor(248, 250, 252, int(alpha * 0.85)), 1.3))
                painter.drawEllipse(QPointF(x, y), r2, r2)

                spark_r = 8.0 + 46.0 * ease
                painter.setPen(QPen(QColor(224, 242, 254, alpha), 2.0))
                for i in range(6):
                    ang = math.radians(i * 60.0 + ef["rot"] * 0.5)
                    px1 = x + (spark_r - 4.0) * math.cos(ang)
                    py1 = y + (spark_r - 4.0) * math.sin(ang)
                    px2 = x + spark_r * math.cos(ang)
                    py2 = y + spark_r * math.sin(ang)
                    painter.drawLine(QPointF(px1, py1), QPointF(px2, py2))


# ==============================================================================
# CLICK-TO-EXPAND BOX INSPECTOR & API REQUEST DIALOG
# ==============================================================================
class BoxDetailDialog(QDialog):
    def __init__(self, code: str, title: str, badge: str, full_text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"TRACCY INSPECTOR // {code} — {title}")
        self.resize(820, 560)
        self.setStyleSheet(
            """
            QDialog {
                background-color: #080B0E;
                color: #F8FAFC;
                border: 1px solid #38BDF8;
                font-family: 'Consolas', monospace;
            }
            QTextEdit {
                background-color: #0D1117;
                color: #F1F5F9;
                border: 1px solid #1E293B;
                padding: 16px;
                font-family: 'Consolas', monospace;
                font-size: 14px;
            }
            QPushButton {
                background-color: #131922;
                color: #38BDF8;
                border: 1px solid #334155;
                padding: 8px 18px;
                font-weight: bold;
                font-size: 12px;
            }
            QPushButton:hover {
                border-color: #00E5FF;
            }
            """
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        hdr = QHBoxLayout()
        lbl = QLabel(f"<span style='color:#D97706;'>{code}</span>  <b>{title}</b>")
        lbl.setStyleSheet("font-size: 16px;")
        bdg = QLabel(f"▪ {badge}")
        bdg.setStyleSheet("color: #38BDF8; border: 1px solid #26303D; padding: 3px 10px; font-size: 11px;")
        hdr.addWidget(lbl)
        hdr.addStretch()
        hdr.addWidget(bdg)
        layout.addLayout(hdr)

        self.viewer = QTextEdit()
        self.viewer.setReadOnly(True)
        self.viewer.setPlainText(full_text)
        layout.addWidget(self.viewer)

        btn_row = QHBoxLayout()
        copy_btn = QPushButton("📋 Copy Details")
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self.viewer.toPlainText()))
        close_btn = QPushButton("✕ Close")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(copy_btn)
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)


class ApiRequestInputDialog(QDialog):
    def __init__(self, method: str, url: str, runs: int, token: str, body: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("TRACCY // API REQUEST INPUT")
        self.resize(650, 430)
        self.setStyleSheet(
            """
            QDialog {
                background-color: #080B0E;
                color: #F8FAFC;
                border: 1px solid #D97706;
                font-family: 'Consolas', monospace;
            }
            QLabel {
                color: #94A3B8;
                font-size: 11px;
                font-weight: bold;
            }
            QLineEdit, QTextEdit, QComboBox, QSpinBox {
                background-color: #0D1117;
                color: #F8FAFC;
                border: 1px solid #26303D;
                padding: 8px;
                font-family: 'Consolas', monospace;
                font-size: 12px;
            }
            QPushButton#RunBtn {
                background-color: #14532D;
                color: #BBF7D0;
                border: 1px solid #22C55E;
                padding: 9px 18px;
                font-weight: bold;
            }
            QPushButton#CancelBtn {
                background-color: #131922;
                color: #CBD5E1;
                border: 1px solid #334155;
                padding: 9px 16px;
            }
            """
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)

        title = QLabel("TRACCY // CONFIGURE ENDPOINT AUDIT")
        title.setStyleSheet("color: #00E5FF; font-size: 14px;")
        layout.addWidget(title)

        top_row = QHBoxLayout()
        self.method_combo = QComboBox()
        self.method_combo.addItems(["GET", "POST", "PUT", "PATCH", "DELETE"])
        self.method_combo.setCurrentText(method)
        self.method_combo.setFixedWidth(95)

        self.url_edit = QLineEdit(url)
        self.url_edit.setPlaceholderText("https://api.example.com/v1/resource")

        self.runs_spin = QSpinBox()
        self.runs_spin.setRange(1, 30)
        self.runs_spin.setValue(runs)
        self.runs_spin.setPrefix("Runs: ")
        self.runs_spin.setFixedWidth(95)

        top_row.addWidget(self.method_combo)
        top_row.addWidget(self.url_edit, stretch=1)
        top_row.addWidget(self.runs_spin)
        layout.addLayout(top_row)

        layout.addWidget(QLabel("AUTHORIZATION (OPTIONAL BEARER JWT TOKEN)"))
        self.token_edit = QLineEdit(token)
        self.token_edit.setPlaceholderText("eyJhbGciOiJIUzI1NiIsInR5cCI6...")
        layout.addWidget(self.token_edit)

        layout.addWidget(QLabel("REQUEST JSON BODY (FOR POST / PUT / PATCH)"))
        self.body_edit = QTextEdit()
        self.body_edit.setPlainText(body)
        self.body_edit.setPlaceholderText('{\n  "crop": "Paddy",\n  "amount": 1500\n}')
        layout.addWidget(self.body_edit)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setObjectName("CancelBtn")
        cancel_btn.clicked.connect(self.reject)

        run_btn = QPushButton("⚡ Execute Full API Audit")
        run_btn.setObjectName("RunBtn")
        run_btn.clicked.connect(self.accept)

        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(run_btn)
        layout.addLayout(btn_row)

    def get_values(self) -> tuple[str, str, int, str, str]:
        return (
            self.method_combo.currentText(),
            self.url_edit.text().strip(),
            self.runs_spin.value(),
            self.token_edit.text().strip(),
            self.body_edit.toPlainText().strip(),
        )


# ==============================================================================
# 100% EXACT ARC REACTOR CORE
# ==============================================================================
class ExactArcReactorWidget(QWidget):
    def __init__(
        self,
        top_label: str = "CORE OUTPUT",
        center_val: str = "TRACCY",
        sub_text: str = "AI/OS · STBL 99.4%",
        size: int = 400,
        parent=None,
    ):
        super().__init__(parent)
        self.setMinimumSize(size, size)
        self.angle = 0.0
        self.top_label = top_label
        self.center_value = center_val
        self.sub_label = sub_text
        self.state = "listening"
        self.voice_energy = 0

        self.font_orbit = QFont("Consolas", 7)
        self.font_label = QFont("Consolas", 9)
        self.font_value = QFont("Consolas", 29)
        self.font_value.setBold(True)
        self.font_sub = QFont("Consolas", 8)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(30)

    def set_readout(self, top_label: str, center_val: str, sub_text: str, state: str = "nominal"):
        self.top_label = top_label
        self.center_value = center_val
        self.sub_label = sub_text
        self.state = state
        self.update()

    def set_state(self, state: str):
        self.state = state
        self.update()

    def set_voice_energy(self, level: int):
        self.voice_energy = max(0, min(100, level))

    def _tick(self):
        speed = 1.4 if self.state in ("scanning", "speaking") else 0.35
        self.angle = (self.angle + speed) % 360.0
        self.update()

    def _draw_curved_text(
        self,
        painter: QPainter,
        cx: float,
        cy: float,
        radius: float,
        text: str,
        start_deg: float,
        step_deg: float,
    ):
        painter.setFont(self.font_orbit)
        painter.setPen(QColor("#7C8796"))
        for idx, ch in enumerate(text):
            deg = start_deg + idx * step_deg
            rad = math.radians(deg)
            x = cx + radius * math.cos(rad)
            y = cy + radius * math.sin(rad)
            painter.save()
            painter.translate(x, y)
            painter.rotate(deg + 90.0)
            painter.drawText(-6, -6, 12, 12, Qt.AlignCenter, ch)
            painter.restore()

    def _build_annular_path(
        self,
        cx: float,
        cy: float,
        r_outer: float,
        r_inner: float,
        start_deg: float,
        span_deg: float,
    ) -> QPainterPath:
        outer_rect = QRectF(cx - r_outer, cy - r_outer, r_outer * 2.0, r_outer * 2.0)
        inner_rect = QRectF(cx - r_inner, cy - r_inner, r_inner * 2.0, r_inner * 2.0)

        a_start_rad = math.radians(start_deg)
        p_start_outer = QPointF(
            cx + r_outer * math.cos(a_start_rad),
            cy - r_outer * math.sin(a_start_rad),
        )

        path = QPainterPath()
        path.moveTo(p_start_outer)
        path.arcTo(outer_rect, start_deg, span_deg)
        path.arcTo(inner_rect, start_deg + span_deg, -span_deg)
        path.closeSubpath()
        return path

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        pulse = (self.voice_energy / 100.0) * 4.5
        max_r = min(w, h) / 2.0 - 10.0 + pulse

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor("#232B36"), 1.2))
        painter.drawEllipse(QPointF(cx, cy), max_r, max_r)

        orbit_text = "COIL CORE // 10 SEGMENT TOROID // OUTPUT 3.21 GJ/S // CONTAINMENT 99.4% //"
        self._draw_curved_text(painter, cx, cy, max_r - 9.0, orbit_text, -155.0, 1.68)

        tick_outer = max_r - 18.0
        tick_inner = max_r - 27.0
        for i in range(180):
            ang = math.radians(i * 2.0)
            painter.setPen(QPen(QColor("#4B5563") if i % 5 == 0 else QColor("#2D3642"), 1.1))
            painter.drawLine(
                QPointF(cx + tick_outer * math.cos(ang), cy + tick_outer * math.sin(ang)),
                QPointF(cx + tick_inner * math.cos(ang), cy + tick_inner * math.sin(ang)),
            )

        ring_above_wedges = tick_inner - 5.0
        painter.setPen(QPen(QColor("#2E3744"), 1.2))
        painter.drawEllipse(QPointF(cx, cy), ring_above_wedges, ring_above_wedges)

        wedge_r_outer = ring_above_wedges - 6.0
        wedge_r_inner = wedge_r_outer - 23.0
        active_pair = {4, 9}

        for i in range(10):
            start_deg = (i * 36.0) + self.angle + 5.0
            seg_path = self._build_annular_path(
                cx, cy, wedge_r_outer, wedge_r_inner, start_deg, 26.0
            )

            if i in active_pair:
                bloom_color = QColor("#FFFFFF")
                if self.state == "scanning":
                    bloom_color = QColor("#FDE68A")
                elif self.state == "warning":
                    bloom_color = QColor("#FCA5A5")

                for glow_w, glow_alpha in ((10.0, 28), (5.0, 65)):
                    g_pen = QPen(
                        QColor(bloom_color.red(), bloom_color.green(), bloom_color.blue(), glow_alpha),
                        glow_w,
                    )
                    painter.setPen(g_pen)
                    painter.setBrush(Qt.NoBrush)
                    painter.drawPath(seg_path)

                painter.setBrush(QColor("#FFFFFF"))
                painter.setPen(QPen(QColor("#FFFFFF"), 1.0))
                painter.drawPath(seg_path)
            else:
                painter.setBrush(QColor("#687382"))
                painter.setPen(QPen(QColor("#475569"), 0.8))
                painter.drawPath(seg_path)

        inner_track_r = wedge_r_inner - 10.0
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor("#2E3744"), 1.2))
        painter.drawEllipse(QPointF(cx, cy), inner_track_r, inner_track_r)

        arc_pen = QPen(QColor("#E2E8F0"), 2.4)
        arc_pen.setCapStyle(Qt.RoundCap)
        painter.setPen(arc_pen)
        track_rect = QRectF(
            cx - inner_track_r, cy - inner_track_r, inner_track_r * 2.0, inner_track_r * 2.0
        )
        for offset in (25.0, 155.0, 275.0):
            painter.drawArc(track_rect, int((offset - self.angle * 0.6) * 16), 48 * 16)

        dash_r = inner_track_r - 11.0
        dash_pen = QPen(QColor("#CBD5E1"), 3.2)
        dash_pen.setCapStyle(Qt.FlatCap)
        painter.setPen(dash_pen)
        dash_rect = QRectF(cx - dash_r, cy - dash_r, dash_r * 2.0, dash_r * 2.0)
        for d in range(16):
            d_start = (d * 22.5) + self.angle * 0.4 + 3.0
            painter.drawArc(dash_rect, int(d_start * 16), 15 * 16)

        bevel_outer_r = dash_r - 8.0
        bevel_inner_r = bevel_outer_r - 14.0

        bevel_grad = QRadialGradient(QPointF(cx, cy), bevel_outer_r)
        bevel_grad.setColorAt(0.72, QColor("#090C10"))
        bevel_grad.setColorAt(0.84, QColor("#334155"))
        bevel_grad.setColorAt(0.93, QColor("#94A3B8"))
        bevel_grad.setColorAt(0.98, QColor("#E2E8F0"))
        bevel_grad.setColorAt(1.00, QColor("#475569"))

        painter.setBrush(bevel_grad)
        painter.setPen(QPen(QColor("#CBD5E1"), 1.4))
        painter.drawEllipse(QPointF(cx, cy), bevel_outer_r, bevel_outer_r)

        painter.setBrush(QColor("#07090C"))
        painter.setPen(QPen(QColor("#1E293B"), 1.2))
        painter.drawEllipse(QPointF(cx, cy), bevel_inner_r, bevel_inner_r)

        painter.setPen(QColor("#94A3B8"))
        painter.setFont(self.font_label)
        painter.drawText(QRectF(cx - 95, cy - 42, 190, 18), Qt.AlignCenter, self.top_label)

        painter.setPen(QColor("#FFFFFF"))
        painter.setFont(self.font_value)
        painter.drawText(QRectF(cx - 105, cy - 22, 210, 42), Qt.AlignCenter, self.center_value)

        painter.setPen(QColor("#94A3B8"))
        painter.setFont(self.font_sub)
        painter.drawText(QRectF(cx - 95, cy + 24, 190, 18), Qt.AlignCenter, self.sub_label)


# ==============================================================================
# TACTICAL HUD BACKGROUND CANVAS
# ==============================================================================
class TacticalHudBackground(QWidget):
    def __init__(self, core_widget: QWidget, parent=None):
        super().__init__(parent)
        self.core_widget = core_widget
        self.tag_font = QFont("Consolas", 8)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        w, h = self.width(), self.height()
        painter.fillRect(self.rect(), QColor("#07090C"))

        grid_pen = QPen(QColor("#0E131A"), 1)
        painter.setPen(grid_pen)
        step = 48
        for x in range(0, w, step):
            painter.drawLine(x, 0, x, h)
        for y in range(0, h, step):
            painter.drawLine(0, y, w, y)

        if not self.core_widget or not self.core_widget.isVisible():
            return

        c = self.core_widget.mapTo(self, self.core_widget.rect().center())
        cx, cy = float(c.x()), float(c.y())
        core_r = min(self.core_widget.width(), self.core_widget.height()) / 2.0

        leader_pen = QPen(QColor("#334155"), 1.2)
        painter.setFont(self.tag_font)

        p1_start = QPointF(cx - core_r * 0.72, cy - core_r * 0.65)
        p1_knee = QPointF(cx - core_r * 1.05, cy - core_r * 0.85)
        p1_end = QPointF(max(24.0, cx - core_r * 1.55), cy - core_r * 0.85)
        painter.setPen(leader_pen)
        painter.drawLine(p1_start, p1_knee)
        painter.drawLine(p1_knee, p1_end)
        painter.setBrush(QColor("#E2E8F0"))
        painter.drawRect(QRectF(p1_knee.x() - 2.5, p1_knee.y() - 2.5, 5.0, 5.0))
        painter.setPen(QColor("#475569"))
        painter.drawText(QRectF(p1_end.x(), p1_end.y() - 16, 120, 14), Qt.AlignLeft, "AZ 315 / TRC")

        p2_start = QPointF(cx - core_r * 0.88, cy + core_r * 0.15)
        p2_knee = QPointF(cx - core_r * 1.12, cy + core_r * 0.22)
        p2_end = QPointF(max(24.0, cx - core_r * 1.55), cy + core_r * 0.22)
        painter.setPen(leader_pen)
        painter.drawLine(p2_start, p2_knee)
        painter.drawLine(p2_knee, p2_end)
        painter.setBrush(QColor("#E2E8F0"))
        painter.drawRect(QRectF(p2_knee.x() - 2.5, p2_knee.y() - 2.5, 5.0, 5.0))
        painter.setPen(QColor("#475569"))
        painter.drawText(QRectF(p2_end.x(), p2_end.y() - 16, 120, 14), Qt.AlignLeft, "AZ 278 / LOG")

        p3_start = QPointF(cx + core_r * 0.72, cy - core_r * 0.65)
        p3_knee = QPointF(cx + core_r * 1.05, cy - core_r * 0.85)
        p3_end = QPointF(min(w - 24.0, cx + core_r * 1.55), cy - core_r * 0.85)
        painter.setPen(leader_pen)
        painter.drawLine(p3_start, p3_knee)
        painter.drawLine(p3_knee, p3_end)
        painter.setBrush(QColor("#E2E8F0"))
        painter.drawRect(QRectF(p3_knee.x() - 2.5, p3_knee.y() - 2.5, 5.0, 5.0))
        painter.setPen(QColor("#475569"))
        painter.drawText(QRectF(p3_end.x() - 120, p3_end.y() - 16, 120, 14), Qt.AlignRight, "DBG / AZ 045")

        p4_start = QPointF(cx + core_r * 0.88, cy + core_r * 0.15)
        p4_knee = QPointF(cx + core_r * 1.12, cy + core_r * 0.22)
        p4_end = QPointF(min(w - 24.0, cx + core_r * 1.55), cy + core_r * 0.22)
        painter.setPen(leader_pen)
        painter.drawLine(p4_start, p4_knee)
        painter.drawLine(p4_knee, p4_end)
        painter.setBrush(QColor("#E2E8F0"))
        painter.drawRect(QRectF(p4_knee.x() - 2.5, p4_knee.y() - 2.5, 5.0, 5.0))
        painter.setPen(QColor("#475569"))
        painter.drawText(QRectF(p4_end.x() - 120, p4_end.y() - 16, 120, 14), Qt.AlignRight, "API / AZ 098")

        painter.setBrush(Qt.NoBrush)
        b_pen = QPen(QColor("#26303D"), 2)
        painter.setPen(b_pen)
        m = 10
        bl = 18
        painter.drawLine(m, m, m + bl, m)
        painter.drawLine(m, m, m, m + bl)
        painter.drawLine(w - m, m, w - m - bl, m)
        painter.drawLine(w - m, m, w - m, m + bl)
        painter.drawLine(m, h - m, m + bl, h - m)
        painter.drawLine(m, h - m, m, h - m - bl)
        painter.drawLine(w - m, h - m, w - m - bl, h - m)
        painter.drawLine(w - m, h - m, w - m, h - m - bl)


class ClickableHudCard(QFrame):
    """Clickable tactical card — clicking anywhere opens BoxDetailDialog."""

    def __init__(self, code: str, title: str, badge_text: str = "NOMINAL", parent=None):
        super().__init__(parent)
        self.code = code
        self.title = title
        self.badge_text = badge_text
        self.full_detail_text = ""

        self.setObjectName("HudCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click to open large detail view")

        self.card_layout = QVBoxLayout(self)
        self.card_layout.setContentsMargins(10, 8, 10, 8)
        self.card_layout.setSpacing(5)

        header = QHBoxLayout()
        self.title_lbl = QLabel(
            f"<span style='color:#D97706;'>{code}</span>  <span style='color:#94A3B8;'>{title}</span>"
        )
        self.title_lbl.setStyleSheet("font-family: 'Consolas'; font-size: 10px; font-weight: bold;")

        self.badge_lbl = QLabel(f"▪ {badge_text}")
        self.badge_lbl.setStyleSheet(
            "background-color: #11161D; color: #94A3B8; border: 1px solid #26303D; "
            "padding: 1px 6px; font-family: 'Consolas'; font-size: 9px;"
        )

        expand_hint = QLabel("⤢")
        expand_hint.setStyleSheet("color: #64748B; font-size: 11px;")

        header.addWidget(self.title_lbl)
        header.addStretch()
        header.addWidget(self.badge_lbl)
        header.addWidget(expand_hint)
        self.card_layout.addLayout(header)

        self.body = QTextEdit()
        self.body.setReadOnly(True)
        self.body.setFrameStyle(QFrame.NoFrame)
        self.body.viewport().setCursor(Qt.PointingHandCursor)
        self.body.viewport().installEventFilter(self)
        self.body.setStyleSheet(
            "background: transparent; color: #CBD5E1; font-family: 'Consolas'; font-size: 10.5px; padding: 0px;"
        )
        self.card_layout.addWidget(self.body)

    def eventFilter(self, obj, event):
        if obj is self.body.viewport() and event.type() == event.Type.MouseButtonRelease:
            self.open_detail_modal()
            return True
        return super().eventFilter(obj, event)

    def mouseReleaseEvent(self, event):
        self.open_detail_modal()
        super().mouseReleaseEvent(event)

    def open_detail_modal(self):
        text = self.full_detail_text or self.body.toPlainText()
        dlg = BoxDetailDialog(self.code, self.title, self.badge_text, text, self.window())
        dlg.exec()

    def set_badge(self, text: str, color: str = "#94A3B8"):
        self.badge_text = text
        self.badge_lbl.setText(f"▪ {text}")
        self.badge_lbl.setStyleSheet(
            f"background-color: #11161D; color: {color}; border: 1px solid #26303D; "
            "padding: 1px 6px; font-family: 'Consolas'; font-size: 9px;"
        )

    def set_content(self, summary_text: str, full_text: str | None = None):
        self.body.setPlainText(summary_text)
        self.full_detail_text = full_text if full_text is not None else summary_text


# ==============================================================================
# PAGE 1: MAIN VOICE PANEL (CONVERSATION CONTROLLER + FULL-DUPLEX VOICE)
# ==============================================================================
class MainVoicePanelPage(QWidget):
    open_api_panel_requested = Signal()
    open_debug_panel_requested = Signal()

    def __init__(
        self,
        brain: TraccyBrain,
        planner: CollaborativePlanner,
        permissions: PermissionManager,
        workspace: WorkspaceController,
        memory: TraccyMemory,
        voice: VoiceEngine,
        parent=None,
    ):
        super().__init__(parent)

        self.brain = brain
        self.planner = planner
        self.permissions = permissions
        self.workspace = workspace
        self.memory = memory
        self.voice = voice

        self.conversation = ConversationController(self)

        self._active_turn_id: int | None = None
        self._last_complete_answer: str = ""
        self._last_complete_lang: str = "en"
        self._queued_sentences_for_turn = 0

        self._active_workers = []
        self.ai_worker = None

        self._last_user_goal = ""
        self._last_lang = "en"
        self._stream_started = False
        self._executing_approved_plan = False

        self.conversation.state_changed.connect(
            self._on_controller_state_changed
        )
        self.conversation.turn_cancelled.connect(
            self._on_turn_cancelled
        )

        self.voice.playback_finished.connect(
            self._on_voice_playback_finished
        )
        self.voice.playback_started.connect(
            self._on_voice_playback_started
        )

        self._build_ui()

    # ========================================================
    # WORKER MANAGEMENT
    # ========================================================

    def _register_worker(self, worker: QThread):
        self._active_workers.append(worker)

        worker.finished.connect(
            lambda *_, w=worker: self._cleanup_worker(w)
        )

    def _cleanup_worker(self, worker: QThread):
        if worker in self._active_workers:
            self._active_workers.remove(worker)

        if self.ai_worker is worker:
            self.ai_worker = None

        worker.deleteLater()

    def _cancel_ai(self):
        if self.ai_worker is not None:
            try:
                if self.ai_worker.isRunning():
                    self.ai_worker.cancel()
            except RuntimeError:
                pass

            self.ai_worker = None

    # ========================================================
    # TURN / PLAYBACK SIGNALS
    # ========================================================

    def _on_turn_cancelled(self, cancelled_id: int):
        self._cancel_ai()
        self._executing_approved_plan = False

        self.voice.interrupt_speech_only()

        if self._active_turn_id == cancelled_id:
            self._active_turn_id = None

    def _on_controller_state_changed(self, state_name: str):
        if state_name == "LISTENING":
            self.core.set_readout(
                "CORE OUTPUT",
                "TRACCY",
                "LISTENING · STBL 99.4%",
                "listening",
            )
            self.status_lbl.setText("Voice Engine: Listening...")

        elif state_name == "THINKING":
            self.core.set_readout(
                "CORE OUTPUT",
                "TRACCY",
                "THINKING · STBL 99.4%",
                "scanning",
            )
            self.status_lbl.setText("Voice Engine: Thinking...")

        elif state_name == "SPEAKING":
            self.core.set_readout(
                "CORE OUTPUT",
                "TRACCY",
                "SPEAKING · STBL 99.4%",
                "speaking",
            )
            self.status_lbl.setText("Voice Engine: Speaking...")

        elif state_name == "INTERRUPTED":
            self.core.set_readout(
                "CORE OUTPUT",
                "TRACCY",
                "LISTENING · STBL 99.4%",
                "listening",
            )
            self.status_lbl.setText("Interrupted — Listening...")

    def _on_voice_playback_started(self, response_id: int):
        if response_id != self._active_turn_id:
            return

        if not self.conversation.is_current_turn(response_id):
            return

        self.conversation.mark_playback_started(response_id)

    def _on_voice_playback_finished(self, response_id: int):
        # Ignore completion events belonging to an older response.
        if response_id != self._active_turn_id:
            return

        if not self.conversation.is_current_turn(response_id):
            return

        self.conversation.mark_playback_finished(response_id)

        self.core.set_readout(
            "CORE OUTPUT",
            "TRACCY",
            "LISTENING · STBL 99.4%",
            "listening",
        )

    # ========================================================
    # UI
    # ========================================================

    def _build_ui(self):
        self.core = ExactArcReactorWidget(
            top_label="CORE OUTPUT",
            center_val="TRACCY",
            sub_text="VOICE · STBL 99.4%",
            size=400,
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        bg_canvas = TacticalHudBackground(self.core)
        outer.addWidget(bg_canvas)

        root = QVBoxLayout(bg_canvas)
        root.setContentsMargins(28, 20, 24, 24)
        root.setSpacing(10)

        greet = QLabel("Good evening, Harsh.")
        greet.setAlignment(Qt.AlignCenter)
        greet.setStyleSheet(
            "color: #F8FAFC; font-family: 'Segoe UI'; "
            "font-size: 24px; font-weight: bold; background: transparent;"
        )

        self.status_lbl = QLabel(
            "All systems nominal. Hands-free voice active — speak anytime."
        )
        self.status_lbl.setAlignment(Qt.AlignCenter)
        self.status_lbl.setStyleSheet(
            "color: #94A3B8; font-family: 'Segoe UI'; "
            "font-size: 12px; background: transparent;"
        )

        self.heard_lbl = QLabel(
            'HEARD // "Say anything, or tap Debug Code / API Testing on the right..."'
        )
        self.heard_lbl.setAlignment(Qt.AlignCenter)
        self.heard_lbl.setStyleSheet(
            "color: #00E5FF; font-family: 'Consolas'; "
            "font-size: 11px; background: transparent;"
        )

        root.addWidget(greet)
        root.addWidget(self.status_lbl)
        root.addWidget(self.heard_lbl)

        mid_row = QHBoxLayout()
        mid_row.setSpacing(20)

        chat_frame = QFrame()
        chat_frame.setObjectName("HudCard")
        chat_frame.setMinimumWidth(330)
        chat_frame.setMaximumWidth(410)

        chat_layout = QVBoxLayout(chat_frame)
        chat_layout.setContentsMargins(12, 10, 12, 10)
        chat_layout.setSpacing(6)

        chat_hdr = QLabel(
            "<span style='color:#D97706;'>COM.01</span>  "
            "<span style='color:#94A3B8;'>TRACCY LIVE LOG</span>"
        )
        chat_hdr.setStyleSheet(
            "font-family: 'Consolas'; font-size: 10px; "
            "font-weight: bold; background: transparent;"
        )
        chat_layout.addWidget(chat_hdr)

        self.chat_log = QTextEdit()
        self.chat_log.setReadOnly(True)
        self.chat_log.setFrameStyle(QFrame.NoFrame)
        self.chat_log.setStyleSheet(
            "background: transparent; color: #E2E8F0; "
            "font-family: 'Consolas'; font-size: 11.5px;"
        )
        self.chat_log.setPlainText(
            "[TRACCY]: Online and listening. "
            "Say 'Stop' anytime to interrupt.\n"
        )
        chat_layout.addWidget(self.chat_log)

        mid_row.addWidget(chat_frame, stretch=3)
        mid_row.addWidget(
            self.core,
            stretch=5,
            alignment=Qt.AlignCenter,
        )

        right_col = QVBoxLayout()
        right_col.setSpacing(16)
        right_col.addStretch()

        self.btn_debug_panel = QPushButton(
            "D\nE\nB\nU\nG\n\nC\nO\nD\nE"
        )
        self.btn_debug_panel.setFixedSize(46, 180)
        self.btn_debug_panel.setCursor(Qt.PointingHandCursor)
        self.btn_debug_panel.setStyleSheet(
            """
            QPushButton {
                background-color: rgba(13, 17, 23, 220);
                color: #CBD5E1;
                border: 1px solid #26303D;
                border-radius: 6px;
                font-family: 'Consolas';
                font-size: 10px;
                font-weight: bold;
            }
            QPushButton:hover {
                border-color: #00E5FF;
                color: #00E5FF;
                background-color: rgba(14, 116, 144, 70);
            }
            """
        )
        self.btn_debug_panel.clicked.connect(
            self.open_debug_panel_requested.emit
        )

        self.btn_api_panel = QPushButton(
            "A\nP\nI\n\nT\nE\nS\nT\nI\nN\nG"
        )
        self.btn_api_panel.setFixedSize(46, 190)
        self.btn_api_panel.setCursor(Qt.PointingHandCursor)
        self.btn_api_panel.setStyleSheet(
            """
            QPushButton {
                background-color: rgba(13, 17, 23, 220);
                color: #CBD5E1;
                border: 1px solid #26303D;
                border-radius: 6px;
                font-family: 'Consolas';
                font-size: 10px;
                font-weight: bold;
            }
            QPushButton:hover {
                border-color: #D97706;
                color: #FBBF24;
                background-color: rgba(180, 83, 9, 70);
            }
            """
        )
        self.btn_api_panel.clicked.connect(
            self.open_api_panel_requested.emit
        )

        right_col.addWidget(self.btn_debug_panel)
        right_col.addWidget(self.btn_api_panel)
        right_col.addStretch()

        mid_row.addLayout(right_col, stretch=1)
        root.addLayout(mid_row, stretch=1)

    # ========================================================
    # VOICE STATUS
    # ========================================================

    def on_voice_status(self, text: str, color: str):
        self.status_lbl.setText(f"Voice Engine: {text}")
        self.status_lbl.setStyleSheet(
            f"color: {color}; font-family: 'Segoe UI'; "
            "font-size: 12px; font-weight: 600; "
            "background: transparent;"
        )

        if self.voice.speaking:
            self.core.set_readout(
                "CORE OUTPUT",
                "TRACCY",
                "SPEAKING · STBL 99.4%",
                "speaking",
            )
        elif self.voice.listening:
            self.core.set_readout(
                "CORE OUTPUT",
                "TRACCY",
                "LISTENING · STBL 99.4%",
                "listening",
            )

    def on_interim_speech(self, text: str):
        self.heard_lbl.setText(f'HEARD // "{text}"')

    # ========================================================
    # STOP / INTERRUPT
    # ========================================================

    def handle_stop(self):
        self.conversation.cancel_current_turn()
        self._cancel_ai()

        self._executing_approved_plan = False
        self.voice.interrupt_speech_only()

        self.core.set_readout(
            "CORE OUTPUT",
            "TRACCY",
            "LISTENING · STBL 99.4%",
            "listening",
        )
        self.status_lbl.setText("Interrupted — Listening...")

    # ========================================================
    # SYSTEM SPEECH WITH A MANAGED TURN
    # ========================================================

    def _speak_with_turn(self, text: str, lang: str):
        turn_id = self.conversation.start_turn(
            f"[SYSTEM] {text[:40]}",
            lang,
        )

        self._active_turn_id = turn_id
        self._queued_sentences_for_turn = 0

        self.conversation.append_response(turn_id, text)

        # Create the voice batch before queueing its sentences.
        self.voice.begin_response(turn_id)

        parts = re.split(
            r"(?<=[.!?।])\s+",
            text,
        )

        for part in parts:
            if part.strip():
                self._queued_sentences_for_turn += 1
                self.voice.speak_sentence(
                    part,
                    lang,
                    response_id=turn_id,
                )

        self.conversation.mark_ai_finished(turn_id)
        self.voice.finish_response(turn_id)

        if self._queued_sentences_for_turn == 0:
            self.conversation.mark_playback_finished(turn_id)

    # ========================================================
    # MAIN SPOKEN COMMAND ROUTER
    # ========================================================

    def process_spoken_command(
        self,
        text: str,
        detected_lang: str = "en",
    ):
        self._last_lang = detected_lang

        # Cancel the previous turn before starting another.
        self.conversation.cancel_current_turn()
        self._cancel_ai()
        self.voice.interrupt_speech_only()

        self.heard_lbl.setText(f'HEARD // "{text}"')
        self.chat_log.append(f"[YOU]: {text}")

        lower = text.lower().strip(" .!?,")

        if lower in {
            "stop",
            "stop it",
            "stop talking",
            "traccy stop",
            "stop traccy",
            "wait",
            "hold on",
            "ruko",
            "cancel",
        }:
            self.core.set_readout(
                "CORE OUTPUT",
                "TRACCY",
                "LISTENING · STBL 99.4%",
                "listening",
            )
            self.status_lbl.setText("Stopped — Listening...")
            return

        # REPEAT LAST COMPLETE ANSWER
        if lower in {
            "repeat",
            "repeat that",
            "say that again",
            "repeat your answer",
        }:
            saved = self.conversation.get_last_answer()

            answer_text = (
                saved["text"]
                if saved
                else self._last_complete_answer
            )
            answer_lang = (
                saved["language"]
                if saved
                else self._last_complete_lang
            )

            if answer_text:
                self.chat_log.append(
                    f"[TRACCY (REPEAT)]: {answer_text}\n"
                )
                self._speak_with_turn(
                    answer_text,
                    answer_lang,
                )
            else:
                self._speak_with_turn(
                    "There is no previous answer to repeat.",
                    detected_lang,
                )
            return

        # PANEL SHORTCUTS
        if any(
            phrase in lower
            for phrase in (
                "open api",
                "api testing",
                "test my api",
                "test api",
            )
        ):
            self._speak_with_turn(
                "Opening API Testing panel.",
                detected_lang,
            )
            self.open_api_panel_requested.emit()
            return

        if any(
            phrase in lower
            for phrase in (
                "debug code",
                "open debug",
                "scan code",
                "check my code",
            )
        ):
            self._speak_with_turn(
                "Opening Debug Code panel.",
                detected_lang,
            )
            self.open_debug_panel_requested.emit()
            return

        # MEMORY SHORTCUT
        if lower.startswith("remember "):
            fact = text[9:].strip()

            self.memory.save_project_fact(
                self.permissions.approved_project_dir,
                fact,
            )

            msg = f"Got it, I will remember that: {fact}"

            self.chat_log.append(f"[TRACCY]: {msg}\n")
            self._speak_with_turn(msg, detected_lang)
            return

        # OPEN WORKSPACE
        if lower in {
            "open vs code",
            "open vscode",
            "open workspace",
        }:
            _, msg = self.workspace.open_in_vscode()

            self.chat_log.append(f"[TRACCY]: {msg}\n")
            self._speak_with_turn(msg, detected_lang)
            return

        # PLAN APPROVAL
        if self.planner.status == "AWAITING_APPROVAL":
            if lower in {
                "approve",
                "approve plan",
                "yes",
                "execute",
                "go ahead",
            }:
                self._approve_active_plan()
                return

            if lower in {"reject", "cancel", "no"}:
                self.planner.reject_plan()
                self._speak_with_turn(
                    "Plan cancelled.",
                    detected_lang,
                )
                return

        # START A NEW AI TURN
        turn_id = self.conversation.start_turn(
            text,
            detected_lang,
        )

        self._active_turn_id = turn_id
        self._queued_sentences_for_turn = 0
        self._stream_started = False
        self._executing_approved_plan = False
        self._last_user_goal = text

        # Create response batch before the AI starts producing sentences.
        self.voice.begin_response(turn_id)

        is_plan_req = (
            self.brain.context.should_trigger_formal_plan(text)
        )

        prompt_to_send = (
            self.planner.build_planning_prompt(
                text,
                self.permissions.approved_project_dir,
            )
            if is_plan_req
            else text
        )

        self.ai_worker = AIWorker(
            self.brain,
            prompt_to_send,
            is_plan=is_plan_req,
            max_tokens=200,
            detected_lang=detected_lang,
            turn_id=turn_id,
            controller=self.conversation,
        )

        self._register_worker(self.ai_worker)

        self.ai_worker.token_received.connect(
            lambda tok, tid=turn_id:
            self._on_ai_token(tok, tid)
        )

        self.ai_worker.sentence_ready.connect(
            lambda sentence, lang, tid=turn_id:
            self._on_ai_sentence(sentence, lang, tid)
        )

        self.ai_worker.reply_finished.connect(
            lambda reply, plan, tid=turn_id:
            self._on_ai_reply(reply, plan, tid)
        )

        self.ai_worker.start()

    # ========================================================
    # APPROVED PLAN EXECUTION
    # ========================================================

    def _approve_active_plan(self):
        if self.planner.current_plan_id is not None:
            self.memory.update_plan_status(
                self.planner.current_plan_id,
                "APPROVED",
            )

        self.planner.approve_plan()
        self.permissions.active_plan_approved = True

        turn_id = self.conversation.start_turn(
            f"Execute plan: {self.planner.current_goal}",
            self._last_lang,
        )

        self._active_turn_id = turn_id
        self._queued_sentences_for_turn = 0
        self._stream_started = False
        self._executing_approved_plan = True

        self.voice.begin_response(turn_id)

        exec_prompt = (
            f'The user has APPROVED your plan for: '
            f'"{self.planner.current_goal}".\n'
            f"Approved workspace: "
            f"{self.permissions.approved_project_dir}\n"
            "Output every file using a fenced code block "
            "with its exact relative file path on the opening line, "
            "like:\n"
            "```python src/main.py\n"
            "# code here\n"
            "```"
        )

        self.ai_worker = AIWorker(
            self.brain,
            exec_prompt,
            is_plan=False,
            max_tokens=1400,
            detected_lang=self._last_lang,
            turn_id=turn_id,
            controller=self.conversation,
        )

        self._register_worker(self.ai_worker)

        self.ai_worker.token_received.connect(
            lambda tok, tid=turn_id:
            self._on_ai_token(tok, tid)
        )

        self.ai_worker.sentence_ready.connect(
            lambda sentence, lang, tid=turn_id:
            self._on_ai_sentence(sentence, lang, tid)
        )

        self.ai_worker.reply_finished.connect(
            lambda reply, plan, tid=turn_id:
            self._on_ai_reply(reply, plan, tid)
        )

        self.ai_worker.start()

    # ========================================================
    # AI STREAM HANDLERS
    # ========================================================

    def _on_ai_token(self, token: str, turn_id: int):
        if not self.conversation.is_current_turn(turn_id):
            return

        if not self._stream_started:
            self._stream_started = True
            self.chat_log.append("[TRACCY]: ")

        cursor = self.chat_log.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(token)

        self.chat_log.setTextCursor(cursor)
        self.chat_log.ensureCursorVisible()

    def _on_ai_sentence(
        self,
        sentence: str,
        lang: str,
        turn_id: int,
    ):
        if not self.conversation.is_current_turn(turn_id):
            return

        self._queued_sentences_for_turn += 1

        self.voice.speak_sentence(
            sentence,
            lang,
            response_id=turn_id,
        )

    def _on_ai_reply(
        self,
        reply: str,
        is_plan: bool,
        turn_id: int,
    ):
        if not self.conversation.is_current_turn(turn_id):
            return

        if reply.strip():
            self._last_complete_answer = reply.strip()
            self._last_complete_lang = self._last_lang

        self.conversation.mark_ai_finished(turn_id)

        # AI generation is over. The voice engine will emit the
        # matching playback_finished ID only after all queued
        # sentences have actually played.
        self.voice.finish_response(turn_id)

        if self._queued_sentences_for_turn == 0:
            self.conversation.mark_playback_finished(turn_id)

        self.core.set_readout(
            "CORE OUTPUT",
            "TRACCY",
            "LISTENING · STBL 99.4%",
            "listening",
        )

        if not self._stream_started:
            self.chat_log.append(f"[TRACCY]: {reply}")

        self.chat_log.append("")

        # EXECUTE APPROVED PLAN OUTPUT
        if self._executing_approved_plan:
            self._executing_approved_plan = False

            results = self.workspace.write_all_from_response(reply)

            if results:
                written = [
                    info
                    for ok, info in results
                    if ok
                ]

                if written:
                    self.workspace.open_in_vscode(written[0])

                    self._speak_with_turn(
                        "Files created and opened in VS Code.",
                        self._last_lang,
                    )

        # SAVE FORMAL PLAN
        if is_plan:
            plan_id = self.memory.save_plan(
                self._last_user_goal,
                reply,
                self.permissions.approved_project_dir,
            )

            self.planner.set_pending_plan(
                plan_id,
                self._last_user_goal,
                reply,
            )



# ==============================================================================
# PAGE 2: SEPARATE DEBUG CODE PANEL
# ==============================================================================
class DebugCodePanelPage(QWidget):
    back_to_main_requested = Signal()

    def __init__(self, brain: TraccyBrain, permissions: PermissionManager, voice: VoiceEngine, parent=None):
        super().__init__(parent)
        self.brain = brain
        self.permissions = permissions
        self.voice = voice
        self.selected_file_path = ""
        self.ai_worker = None
        self._active_workers = []

        self._build_ui()

    def _register_worker(self, w: QThread):
        self._active_workers.append(w)
        w.finished.connect(lambda *_, worker=w: self._cleanup_worker(worker))

    def _cleanup_worker(self, w: QThread):
        if w in self._active_workers:
            self._active_workers.remove(w)
        w.deleteLater()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 20)
        root.setSpacing(12)

        hdr_row = QHBoxLayout()
        title = QLabel("TRACCY // DEBUG CODE PANEL")
        title.setStyleSheet("color: #F8FAFC; font-family: 'Consolas'; font-size: 16px; font-weight: bold;")

        btn_back = QPushButton("← Back to Main Panel")
        btn_back.clicked.connect(self.back_to_main_requested.emit)

        hdr_row.addWidget(title)
        hdr_row.addStretch()
        hdr_row.addWidget(btn_back)
        root.addLayout(hdr_row)

        file_row = QHBoxLayout()
        file_row.setSpacing(10)

        self.file_name_box = QLineEdit()
        self.file_name_box.setReadOnly(True)
        self.file_name_box.setPlaceholderText("[ file name ] — Click Browse to select a source file to debug...")

        btn_browse = QPushButton("📂 Browse")
        btn_browse.setStyleSheet(
            "background-color: #131922; color: #00E5FF; border: 1px solid #00E5FF; "
            "padding: 7px 18px; font-family: 'Consolas'; font-weight: bold;"
        )
        btn_browse.clicked.connect(self._browse_and_debug_file)

        btn_rescan = QPushButton("🐞 Re-Debug")
        btn_rescan.clicked.connect(self._run_debug_analysis)

        file_row.addWidget(self.file_name_box, stretch=1)
        file_row.addWidget(btn_browse)
        file_row.addWidget(btn_rescan)
        root.addLayout(file_row)

        out_frame = QFrame()
        out_frame.setObjectName("HudCard")
        out_layout = QVBoxLayout(out_frame)
        out_layout.setContentsMargins(14, 12, 14, 12)

        self.status_badge = QLabel("▪ READY — SELECT A FILE TO INSPECT BUGS & FIXES")
        self.status_badge.setStyleSheet("color: #D97706; font-family: 'Consolas'; font-size: 11px; font-weight: bold;")
        out_layout.addWidget(self.status_badge)

        self.output_box = QTextEdit()
        self.output_box.setReadOnly(True)
        self.output_box.setFrameStyle(QFrame.NoFrame)
        self.output_box.setStyleSheet(
            "background: transparent; color: #F1F5F9; font-family: 'Consolas'; font-size: 13px;"
        )
        self.output_box.setPlainText(
            "=== TRACCY CODE DEBUGGER ===\n"
            "1. Click 'Browse' above to choose any .py, .java, .dart, .js, or .sql file.\n"
            "2. TRACCY will automatically inspect logic errors, null risks, security bugs, and output exact fixes."
        )
        out_layout.addWidget(self.output_box)
        root.addWidget(out_frame, stretch=1)

    def _browse_and_debug_file(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Source File to Debug",
            self.permissions.approved_project_dir,
            "Code Files (*.py *.java *.dart *.js *.ts *.sql *.xml *.yaml *.yml *.json);;All Files (*.*)",
        )
        if not file_path:
            return
        self.selected_file_path = file_path
        self.file_name_box.setText(file_path)
        self._run_debug_analysis()

    def _run_debug_analysis(self):
        if not self.selected_file_path or not os.path.isfile(self.selected_file_path):
            return

        code = read_code_file(self.selected_file_path, max_chars=9000)
        fname = os.path.basename(self.selected_file_path)
        self.status_badge.setText(f"▪ DEBUGGING {fname.upper()}...")
        self.status_badge.setStyleSheet("color: #F59E0B; font-family: 'Consolas'; font-size: 11px; font-weight: bold;")
        self.output_box.clear()

        prompt = (
            f"You are TRACCY's Senior Code Debugger. Analyze `{fname}` thoroughly:\n"
            "1. Critical Bugs, NullPointer / Edge-Case Risks, and Logic Errors\n"
            "2. Security & Performance Issues\n"
            "3. Exact Fixed Code with Explanation\n\n"
            f"SOURCE CODE:\n```\n{code}\n```"
        )
        if self.ai_worker and self.ai_worker.isRunning():
            self.ai_worker.cancel()

        self.ai_worker = AIWorker(
            self.brain, prompt, max_tokens=800, stateless=True, save_to_memory=False
        )
        self._register_worker(self.ai_worker)
        self.ai_worker.token_received.connect(self._on_token)
        self.ai_worker.reply_finished.connect(self._on_done)
        self.ai_worker.start()

    def _on_token(self, token: str):
        cursor = self.output_box.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(token)
        self.output_box.setTextCursor(cursor)
        self.output_box.ensureCursorVisible()

    def _on_done(self, full_reply: str, _):
        self.status_badge.setText("▪ DEBUG ANALYSIS COMPLETE")
        self.status_badge.setStyleSheet("color: #22C55E; font-family: 'Consolas'; font-size: 11px; font-weight: bold;")
        self.voice.speak("Code debugging complete. Results are on screen.")


# ==============================================================================
# PAGE 3: SEPARATE API TESTING PANEL
# ==============================================================================
class ApiTestingPanelPage(QWidget):
    back_to_main_requested = Signal()

    def __init__(self, brain: TraccyBrain, voice: VoiceEngine, parent=None):
        super().__init__(parent)
        self.brain = brain
        self.voice = voice

        self.req_method = "GET"
        self.req_url = "https://farmexpenseapp.duckdns.org/api/farm_expense"
        self.req_runs = 5
        self.req_token = ""
        self.req_body = ""

        self.audit_worker = None
        self.ai_worker = None
        self._active_workers = []

        self._build_ui()
        self._populate_initial_telemetry()

    def _register_worker(self, w: QThread):
        self._active_workers.append(w)
        w.finished.connect(lambda *_, worker=w: self._cleanup_worker(worker))

    def _cleanup_worker(self, w: QThread):
        if w in self._active_workers:
            self._active_workers.remove(w)
        w.deleteLater()

    def _build_ui(self):
        self.core = ExactArcReactorWidget(
            top_label="CORE OUTPUT",
            center_val="99.4",
            sub_text="HEALTH · STBL 99.4%",
            size=265,
        )

        self.card_health = ClickableHudCard("SYS.01", "BACKEND HEALTH & SPEED", "ONLINE")
        self.card_a = ClickableHudCard("API.02", "A. API OVERVIEW", "READY")
        self.card_b = ClickableHudCard("REQ.03", "B. REQUEST / RESPONSE", "IDLE")
        self.card_c = ClickableHudCard("TST.04", "C. FUNCTIONAL TESTING", "STANDBY")
        self.card_d = ClickableHudCard("PRF.05", "D. PERFORMANCE & LATENCY", "0 MS")
        self.card_e = ClickableHudCard("SEC.06", "E. SECURITY ANALYSIS", "EVIDENCE")
        self.card_f = ClickableHudCard("RCA.07", "F. ERROR & ROOT CAUSE", "NOMINAL")
        self.card_g = ClickableHudCard("DBM.08", "G. DATABASE ANALYSIS", "AUTHORIZED")
        self.card_h = ClickableHudCard("AI.09", "H. AI RECOMMENDATIONS", "ADVISOR")
        self.card_log = ClickableHudCard("COM.10", "AUDIT & VOICE LOG", "STANDBY")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        bg_canvas = TacticalHudBackground(self.core)
        outer.addWidget(bg_canvas)

        root = QVBoxLayout(bg_canvas)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        header_row = QHBoxLayout()
        greeting_col = QVBoxLayout()
        greeting_col.setSpacing(2)
        lbl_greet = QLabel("TRACCY // API TESTING PANEL")
        lbl_greet.setStyleSheet(
            "color: #F8FAFC; font-family: 'Consolas'; font-size: 16px; font-weight: bold; background: transparent;"
        )
        self.lbl_sub = QLabel(
            "Click any box to open large details. Click 'API Request Input' to configure & execute."
        )
        self.lbl_sub.setStyleSheet("color: #94A3B8; font-size: 11px; background: transparent;")
        greeting_col.addWidget(lbl_greet)
        greeting_col.addWidget(self.lbl_sub)

        btn_back = QPushButton("← Back to Main Panel")
        btn_back.clicked.connect(self.back_to_main_requested.emit)

        header_row.addLayout(greeting_col)
        header_row.addStretch()
        header_row.addWidget(btn_back)
        root.addLayout(header_row)

        top_grid = QGridLayout()
        top_grid.setSpacing(12)
        top_grid.addWidget(self.card_health, 0, 0)
        top_grid.addWidget(self.card_a, 0, 1)
        top_grid.addWidget(self.card_b, 0, 2)
        top_grid.addWidget(self.card_c, 0, 3)
        root.addLayout(top_grid, stretch=2)

        mid_row = QHBoxLayout()
        mid_row.setSpacing(14)
        mid_row.addWidget(self.card_d, stretch=3)

        center_col = QVBoxLayout()
        center_col.setSpacing(8)
        center_col.addStretch()
        center_col.addWidget(self.core, alignment=Qt.AlignCenter)

        btn_row = QHBoxLayout()
        self.btn_open_input = QPushButton("⚡ API REQUEST INPUT")
        self.btn_open_input.setStyleSheet(
            "background-color: #131922; color: #00E5FF; border: 1px solid #00E5FF; "
            "padding: 9px 18px; font-family: 'Consolas'; font-size: 11px; font-weight: bold;"
        )
        self.btn_open_input.clicked.connect(self._open_input_dialog)

        btn_quick_run = QPushButton("▶ RE-RUN")
        btn_quick_run.setStyleSheet(
            "background-color: #14532D; color: #BBF7D0; border: 1px solid #22C55E; "
            "padding: 9px 14px; font-family: 'Consolas'; font-size: 11px; font-weight: bold;"
        )
        btn_quick_run.clicked.connect(self._trigger_api_audit)

        btn_row.addStretch()
        btn_row.addWidget(self.btn_open_input)
        btn_row.addWidget(btn_quick_run)
        btn_row.addStretch()
        center_col.addLayout(btn_row)

        self.target_pill = QLabel(f"TARGET: {self.req_method} {self.req_url}")
        self.target_pill.setAlignment(Qt.AlignCenter)
        self.target_pill.setStyleSheet(
            "color: #64748B; font-family: 'Consolas'; font-size: 10px; background: transparent;"
        )
        center_col.addWidget(self.target_pill)
        center_col.addStretch()

        mid_row.addLayout(center_col, stretch=4)
        mid_row.addWidget(self.card_e, stretch=3)
        root.addLayout(mid_row, stretch=3)

        bot_grid = QGridLayout()
        bot_grid.setSpacing(12)
        bot_grid.addWidget(self.card_f, 0, 0)
        bot_grid.addWidget(self.card_g, 0, 1)
        bot_grid.addWidget(self.card_h, 0, 2)
        bot_grid.addWidget(self.card_log, 0, 3)
        root.addLayout(bot_grid, stretch=2)

    def _open_input_dialog(self):
        dlg = ApiRequestInputDialog(
            self.req_method, self.req_url, self.req_runs, self.req_token, self.req_body, self
        )
        if dlg.exec() == QDialog.Accepted:
            (
                self.req_method,
                self.req_url,
                self.req_runs,
                self.req_token,
                self.req_body,
            ) = dlg.get_values()
            self.target_pill.setText(f"TARGET: {self.req_method} {self.req_url}")
            self._trigger_api_audit()

    def _populate_initial_telemetry(self):
        self.card_health.set_content(
            "BACKEND STATUS : READY\nCORE LATENCY   : -- MS\nSTABILITY      : 99.4%\nTHROUGHPUT     : -- KB/S"
        )
        self.card_a.set_content(
            "DISCOVERED : 1 ENDPOINT\nTESTED     : 0\nPASSED     : 0  | FAILED: 0\nPASS RATE  : --%"
        )
        self.card_b.set_content(
            "METHOD : GET\nSTATUS : AWAITING REQUEST\nSIZE   : 0 BYTES\nTIME   : 0.0 MS"
        )
        self.card_c.set_content(
            "CASE   : HTTP 200 + JSON CHECK\nRESULT : PENDING\nREPRO  : curl -X GET <URL>"
        )
        self.card_d.set_content(
            "AVG : -- MS  | MIN: -- MS\nMAX : -- MS  | RPS: --\nP50 : -- MS  | P90: -- MS\nP95 : -- MS  | P99: -- MS"
        )
        self.card_e.set_content(
            "AUTH / AUTHZ : READY\nSEC HEADERS  : READY\nEXPOSURE     : EVIDENCE-BASED\nRATE-LIMIT   : READY"
        )
        self.card_f.set_content(
            "FAILED APIS : 0\nCOMPONENT   : NONE\nLAYER       : NOMINAL\nDIAGNOSIS   : SYSTEM HEALTHY"
        )
        self.card_g.set_content(
            "QUERY TIME  : -- MS\nSLOW SQL    : LOW\nINDEX USAGE : NOMINAL\nN+1 PATTERN : NONE DETECTED"
        )
        self.card_h.set_content(
            "TRACCY AI ADVISOR ONLINE.\nClick 'API Request Input' to audit your backend and generate optimizations."
        )
        self.card_log.set_content(
            "[SYS] TRACCY API Testing Panel online.\n[TIP] Click any box to expand full readable output."
        )

    def _trigger_api_audit(self):
        if not self.req_url:
            self._open_input_dialog()
            return
        self.core.set_state("scanning")
        self.lbl_sub.setText(f"Probing {self.req_method} {self.req_url} ({self.req_runs} runs)...")
        self.card_log.body.append(f"[PROBE] {self.req_method} {self.req_url}")

        self.audit_worker = AuditWorker(
            self.req_method, self.req_url, self.req_token, self.req_body, self.req_runs
        )
        self._register_worker(self.audit_worker)
        self.audit_worker.audit_finished.connect(self._on_audit_complete)
        self.audit_worker.start()

    def _on_audit_complete(self, data: dict):
        ov = data["overview"]
        rr = data["req_resp"]
        fn = data["functional"]
        pf = data["performance"]
        sec = data["security"]
        rca = data["rca"]
        db = data["database"]
        score = data["health_score"]

        self.core.set_readout(
            "CORE OUTPUT",
            f"{score:.1f}",
            f"{pf['avg_ms']:.0f}MS · STBL {score:.0f}%",
            "warning" if score < 75.0 else "nominal",
        )
        self.lbl_sub.setText(
            f"Audit complete: HTTP {rr['status_code']} | Avg {pf['avg_ms']}ms | Pass {ov['pass_rate']}% (Click any box to expand)"
        )

        health_state = "HEALTHY" if score >= 80 else ("DEGRADED" if score >= 50 else "CRITICAL")
        health_txt = (
            f"BACKEND HEALTH SCORE : {score} / 100 ({health_state})\n"
            f"AVERAGE SPEED        : {pf['avg_ms']} ms\n"
            f"THROUGHPUT           : {pf['throughput_kbps']} KB/s\n"
            f"REQUESTS / SEC       : {pf['rps']} RPS\n"
            f"ERROR RATE           : {pf['error_rate']}%"
        )
        self.card_health.set_badge(health_state, "#22C55E" if score >= 80 else "#EF4444")
        self.card_health.set_content(health_txt, health_txt)

        a_txt = (
            f"Total APIs Discovered : {ov['total_discovered']}\n"
            f"APIs Tested           : {ov['apis_tested']}\n"
            f"Successful APIs       : {ov['successful']}\n"
            f"Failed APIs           : {ov['failed']}\n"
            f"Untested APIs         : {ov['untested']}\n"
            f"Total Execution Time  : {ov['total_exec_ms']} ms\n"
            f"Overall Test Pass Rate: {ov['pass_rate']}%"
        )
        self.card_a.set_badge(f"{ov['pass_rate']}% PASS", "#22C55E" if ov["failed"] == 0 else "#F59E0B")
        self.card_a.set_content(a_txt, a_txt)

        b_summary = (
            f"{rr['method']} {rr['url']}\n"
            f"STATUS : {rr['status_code']} | SIZE: {rr['response_size_bytes']} B\n"
            f"TIME   : {rr['response_time_ms']} MS\n"
            f"BODY   : {rr['response_body_preview'][:160]}"
        )
        b_full = (
            f"HTTP Method     : {rr['method']}\n"
            f"Endpoint URL    : {rr['url']}\n"
            f"Response Status : {rr['status_code']}\n"
            f"Response Size   : {rr['response_size_bytes']} bytes\n"
            f"Response Time   : {rr['response_time_ms']} ms\n\n"
            f"--- REQUEST HEADERS ---\n{json.dumps(rr['request_headers'], indent=2)}\n\n"
            f"--- REQUEST BODY ---\n{rr['request_body']}\n\n"
            f"--- RESPONSE HEADERS ---\n{json.dumps(rr['response_headers'], indent=2)}\n\n"
            f"--- RESPONSE BODY ---\n{rr['response_body_preview']}"
        )
        self.card_b.set_badge(f"HTTP {rr['status_code']}", "#38BDF8" if 200 <= rr["status_code"] < 300 else "#EF4444")
        self.card_b.set_content(b_summary, b_full)

        c_txt = (
            f"Test Case Name     : {fn['test_case']}\n"
            f"Expected Result    : {fn['expected']}\n"
            f"Actual Result      : {fn['actual']}\n"
            f"Pass / Fail        : {fn['status']}\n"
            f"Error Details      : {fn['error_details'] or 'None'}\n"
            f"Reproducible Steps : {fn['reproducible_steps']}"
        )
        self.card_c.set_badge(fn["status"], "#22C55E" if fn["status"] == "PASS" else "#EF4444")
        self.card_c.set_content(c_txt, c_txt)

        bars = []
        for idx, lat in enumerate(pf["latencies"], 1):
            filled = min(12, max(1, int((lat / max(pf["max_ms"], 1.0)) * 12)))
            bars.append(f"RUN-{idx:02d} {'█' * filled}{'░' * (12 - filled)} {lat} ms")
        d_summary = (
            f"AVG: {pf['avg_ms']}ms | MIN: {pf['min_ms']}ms | MAX: {pf['max_ms']}ms\n"
            f"P50: {pf['p50_ms']}ms | P90: {pf['p90_ms']}ms | P95: {pf['p95_ms']}ms | P99: {pf['p99_ms']}ms\n"
            f"RPS: {pf['rps']} | THRU: {pf['throughput_kbps']} KB/s | ERR: {pf['error_rate']}%\n"
            + "\n".join(bars[:4])
        )
        d_full = (
            f"Average Response Time : {pf['avg_ms']} ms\n"
            f"Minimum Response Time : {pf['min_ms']} ms\n"
            f"Maximum Response Time : {pf['max_ms']} ms\n"
            f"P50 Latency           : {pf['p50_ms']} ms\n"
            f"P90 Latency           : {pf['p90_ms']} ms\n"
            f"P95 Latency           : {pf['p95_ms']} ms\n"
            f"P99 Latency           : {pf['p99_ms']} ms\n"
            f"Requests Per Second   : {pf['rps']} RPS\n"
            f"Throughput            : {pf['throughput_kbps']} KB/s\n"
            f"Error Rate            : {pf['error_rate']}%\n\n"
            f"--- PER-RUN LATENCY DISTRIBUTION ---\n" + "\n".join(bars)
        )
        self.card_d.set_badge(f"P95 {pf['p95_ms']}MS", "#38BDF8")
        self.card_d.set_content(d_summary, d_full)

        self.card_e.set_badge(f"{len(sec)} FINDINGS", "#F59E0B" if sec else "#22C55E")
        if sec:
            sec_full = "\n\n".join(
                f"• Finding    : {f['check']}\n"
                f"  Severity   : {f['severity']} | Confidence: {f['confidence']}\n"
                f"  Evidence   : {f['evidence']}"
                for f in sec
            )
            sec_short = "\n".join(f"[{f['severity']}/{f['confidence']}] {f['check']}" for f in sec[:4])
            self.card_e.set_content(sec_short, sec_full)
        else:
            msg = "No missing security headers or exposure findings detected with current evidence."
            self.card_e.set_content(msg, msg)

        f_txt = (
            f"What Happened         : {rca['what']}\n"
            f"Why It Happened       : {rca['why']}\n"
            f"Responsible Component : {rca['component']}\n"
            f"System Layer          : {rca['layer']}\n"
            f"How Developers Fix It : {rca['fix']}"
        )
        self.card_f.set_badge(rca["layer"].upper(), "#22C55E" if fn["status"] == "PASS" else "#EF4444")
        self.card_f.set_content(f_txt, f_txt)

        g_txt = (
            f"Estimated DB Query Time : {db['estimated_db_budget_ms']} ms\n"
            f"Slow SQL Risk           : {db['slow_query_risk']}\n"
            f"Index Usage Assessment  : {db['index_hint']}\n"
            f"N+1 Query Pattern Check : {db['n_plus_one_hint']}\n"
            f"DB Connection Errors    : {db['connection_errors']}"
        )
        self.card_g.set_badge(db["slow_query_risk"], "#38BDF8")
        self.card_g.set_content(g_txt, g_txt)

        self.card_h.set_badge("GENERATING", "#F59E0B")
        self.card_h.set_content("TRACCY AI is generating optimization suggestions & test cases...")

        ai_prompt = (
            "You are TRACCY's Backend & API Optimization AI. Based on this real API audit:\n"
            f"- Endpoint: {rr['method']} {rr['url']} (Status {rr['status_code']})\n"
            f"- Latency: Avg {pf['avg_ms']}ms, P95 {pf['p95_ms']}ms, RPS {pf['rps']}\n"
            f"- Security Findings: {json.dumps(sec)}\n"
            f"- Root Cause: {rca['what']} ({rca['layer']})\n\n"
            "Provide structured recommendations covering:\n"
            "1. API & Backend Code Improvements\n"
            "2. Security & Database Optimization Suggestions\n"
            "3. Automatically Generated Edge-Case Test Cases"
        )
        self.ai_worker = AIWorker(
            self.brain, ai_prompt, max_tokens=340, stateless=True, save_to_memory=False
        )
        self._register_worker(self.ai_worker)
        self.ai_worker.token_received.connect(self._on_ai_rec_token)
        self.ai_worker.reply_finished.connect(self._on_ai_rec_done)
        self.ai_worker.start()

    def _on_ai_rec_token(self, token: str):
        if self.card_h.body.toPlainText().startswith("TRACCY AI is generating"):
            self.card_h.body.clear()
        cursor = self.card_h.body.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(token)
        self.card_h.body.setTextCursor(cursor)
        self.card_h.full_detail_text = self.card_h.body.toPlainText()

    def _on_ai_rec_done(self, full_reply: str, _):
        self.card_h.set_badge("READY", "#22C55E")
        self.card_h.full_detail_text = full_reply
        self.card_log.body.append(f"[AUDIT DONE] HTTP {self.card_b.badge_text} | {self.card_d.badge_text}")
        self.card_log.full_detail_text = self.card_log.body.toPlainText()


# ==============================================================================
# MAIN WINDOW CONTROLLER (GLOBAL RIPPLE OVERLAY + 3 SEPARATE PANELS)
# ==============================================================================
class TraccyDashboard(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("TRACCY // Autonomous AI Engineering OS")
        self.resize(1380, 840)

        self.memory = TraccyMemory()
        saved_dir = self.memory.get_setting("project_dir", os.getcwd())
        self.project_dir = saved_dir if os.path.isdir(saved_dir) else os.getcwd()

        self.brain = TraccyBrain(memory=self.memory, active_project_dir=self.project_dir)
        self.planner = CollaborativePlanner()
        self.permissions = PermissionManager(approved_project_dir=self.project_dir)
        self.workspace = WorkspaceController(self.permissions)
        self.voice = VoiceEngine(self)

        self._apply_theme()

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.main_panel = MainVoicePanelPage(
            self.brain, self.planner, self.permissions, self.workspace, self.memory, self.voice
        )
        self.debug_panel = DebugCodePanelPage(self.brain, self.permissions, self.voice)
        self.api_panel = ApiTestingPanelPage(self.brain, self.voice)

        self.stack.addWidget(self.main_panel)   # Index 0: Main Voice Panel
        self.stack.addWidget(self.debug_panel)  # Index 1: Debug Code Panel
        self.stack.addWidget(self.api_panel)    # Index 2: API Testing Panel

        # Global Holographic Touch & Button Snap Overlay
        self.ripple_overlay = RippleEffectOverlay(self)
        self.ripple_overlay.resize(self.size())
        self.ripple_overlay.raise_()
        QApplication.instance().installEventFilter(self)

        # Panel Switching Signals
        self.main_panel.open_debug_panel_requested.connect(lambda: self.stack.setCurrentIndex(1))
        self.main_panel.open_api_panel_requested.connect(lambda: self.stack.setCurrentIndex(2))
        self.debug_panel.back_to_main_requested.connect(lambda: self.stack.setCurrentIndex(0))
        self.api_panel.back_to_main_requested.connect(lambda: self.stack.setCurrentIndex(0))

        # Voice Signals
        self.voice.heard_text.connect(self._route_voice_command)
        self.voice.interim_text.connect(self.main_panel.on_interim_speech)
        self.voice.status_changed.connect(self.main_panel.on_voice_status)
        self.voice.stop_triggered.connect(self.main_panel.handle_stop)
        self.voice.mic_level.connect(self._route_mic_level)

        QTimer.singleShot(300, self.voice.start_listening)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "ripple_overlay"):
            self.ripple_overlay.resize(self.size())
            self.ripple_overlay.raise_()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.MouseButtonPress, QEvent.TouchBegin):
            global_pt = None
            if hasattr(event, "globalPosition"):
                global_pt = event.globalPosition().toPoint()
            elif event.type() == QEvent.TouchBegin and event.points():
                global_pt = event.points()[0].globalPosition().toPoint()

            if global_pt is not None:
                local_pos = self.mapFromGlobal(global_pt)
                if self.rect().contains(local_pos):
                    is_btn = isinstance(obj, QPushButton) or (
                        hasattr(obj, "parent") and isinstance(obj.parent(), QPushButton)
                    )
                    self.ripple_overlay.spawn_ripple(QPointF(local_pos), is_button=is_btn)
                    self.ripple_overlay.raise_()
        return super().eventFilter(obj, event)

    def _route_mic_level(self, level: int):
        self.main_panel.core.set_voice_energy(level)
        self.api_panel.core.set_voice_energy(level)

    def _route_voice_command(self, text: str, lang: str):
        lower = text.lower().strip(" .!?,")
        if any(p in lower for p in ("main panel", "back to main", "home screen", "go back")):
            self.main_panel.conversation.cancel_current_turn()
            self.main_panel._cancel_ai()
            self.voice.interrupt_speech_only()
            self.stack.setCurrentIndex(0)
            self.main_panel._speak_with_turn("Back to main panel.", lang)
            return

        if self.stack.currentIndex() == 2 and any(p in lower for p in ("run audit", "re-run", "execute", "test api")):
            self.api_panel._trigger_api_audit()
            return

        self.main_panel.process_spoken_command(text, lang)

    def closeEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        self.voice.stop_all()
        self.main_panel._cancel_ai()
        for w in (
            list(self.main_panel._active_workers)
            + list(self.debug_panel._active_workers)
            + list(self.api_panel._active_workers)
        ):
            if w.isRunning():
                w.quit()
                w.wait(1200)
        event.accept()

    def _apply_theme(self):
        self.setStyleSheet(
            """
            QMainWindow, QWidget {
                background-color: #07090C;
                color: #CBD5E1;
                font-family: 'Consolas', 'Segoe UI', monospace;
                font-size: 11px;
            }
            QFrame#HudCard {
                background-color: rgba(13, 17, 23, 225);
                border: 1px solid #1E2631;
                border-radius: 3px;
            }
            QFrame#HudCard:hover {
                border: 1px solid #38BDF8;
            }
            QPushButton {
                background-color: #131922;
                color: #E2E8F0;
                border: 1px solid #2A3544;
                padding: 6px 14px;
                font-family: 'Consolas';
                font-weight: bold;
                font-size: 11px;
            }
            QPushButton:hover {
                border-color: #D97706;
                color: #FBBF24;
            }
            QLineEdit, QTextEdit {
                background-color: #0D1117;
                color: #F8FAFC;
                border: 1px solid #1E2631;
                padding: 8px;
                font-family: 'Consolas';
                font-size: 12px;
            }
            """
        )


def main():
    app = QApplication(sys.argv)
    try:
        window = TraccyDashboard()
        window.show()
        sys.exit(app.exec())
    except Exception:
        traceback.print_exc()
        input("Press Enter to exit...")


if __name__ == "__main__":
    main()
```

### `voice/voice_engine.py`
```py

from collections import deque
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import wave

import numpy as np
import sounddevice as sd

from PySide6.QtCore import QObject, Signal


# ============================================================
# AUDIO CONFIGURATION
# ============================================================

SAMPLE_RATE = 16000
BLOCK_SIZE = 160

SILENCE_AFTER_SPEECH = 0.85
MAX_UTTERANCE_SECONDS = 14.0
PRE_BUFFER_BLOCKS = 12
MIN_SPEECH_SECONDS = 0.30

AEC_FILTER_LENGTH = 512
AEC_LEARNING_RATE = 0.30
AEC_REFERENCE_DELAY_BLOCKS = 3

STOP_PHRASES = {
    "stop", "stop it", "stop talking",
    "traccy stop", "stop traccy",
    "wait", "hold on", "ruko",
    "bas", "quiet", "shut up", "cancel",
}


# ============================================================
# NLMS ACOUSTIC ECHO CANCELLER
# ============================================================

class NLMSEchoCanceller:

    def __init__(
        self,
        filter_length=AEC_FILTER_LENGTH,
        learning_rate=AEC_LEARNING_RATE,
    ):
        self.filter_length = filter_length
        self.learning_rate = learning_rate
        self.weights = np.zeros(filter_length, dtype=np.float32)
        self.history = np.zeros(filter_length, dtype=np.float32)
        self.position = 0
        self.epsilon = 1e-7

    def reset(self):
        self.weights.fill(0)
        self.history.fill(0)
        self.position = 0

    def process(self, near, far):
        near = np.asarray(near, dtype=np.float32).reshape(-1)
        far = np.asarray(far, dtype=np.float32).reshape(-1)

        if len(near) != len(far):
            return near.copy()

        output = np.empty_like(near)

        far_energy = float(np.mean(far * far))
        near_energy = float(np.mean(near * near))

        adapt = far_energy > 1e-7
        double_talk = near_energy > far_energy * 4.0 + 0.002

        offsets = np.arange(self.filter_length)

        for i in range(len(near)):
            self.history[self.position] = far[i]

            indices = (
                self.position - offsets
            ) % self.filter_length

            reference = self.history[indices]

            estimated_echo = float(
                np.dot(self.weights, reference)
            )

            error = float(near[i]) - estimated_echo
            output[i] = error

            if adapt and not double_talk:
                energy = float(np.dot(reference, reference))

                self.weights += (
                    self.learning_rate
                    * error
                    * reference
                    / (energy + self.epsilon)
                )

            self.position = (
                self.position + 1
            ) % self.filter_length

        return np.clip(output, -1.0, 1.0)


# ============================================================
# VOICE ENGINE
# ============================================================

class VoiceEngine(QObject):

    heard_text = Signal(str, str)
    interim_text = Signal(str)
    status_changed = Signal(str, str)
    mic_level = Signal(int)
    stop_triggered = Signal()

    # Emits the ID of the response whose audio has completed.
    playback_finished = Signal(int)

    # Emits the ID when playback of a response actually begins.
    playback_started = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)

        self.listening = False
        self.speaking = False
        self.ptt_active = False
        self.preferred_language = "en"

        self._stop_flag = threading.Event()

        self._speech_proc = None
        self._speech_proc_lock = threading.Lock()

        self._speech_queue = queue.Queue()

        self._audio_stream = None
        self._audio_frames = queue.Queue(maxsize=250)

        self._playback_frames = deque()
        self._playback_lock = threading.Lock()
        self._playback_done = threading.Event()
        self._playback_done.set()

        self._far_delay_blocks = deque(
            [
                np.zeros(BLOCK_SIZE, dtype=np.float32)
                for _ in range(AEC_REFERENCE_DELAY_BLOCKS)
            ],
            maxlen=AEC_REFERENCE_DELAY_BLOCKS,
        )

        self._aec = NLMSEchoCanceller()

        self.noise_floor = 0.003
        self.speech_threshold = 0.012

        self._hp_prev_x = 0.0
        self._hp_prev_y = 0.0

        self._whisper_model = None
        self._kokoro = None
        self._piper_gu = None
        self._models_lock = threading.Lock()

        self._generation_lock = threading.Lock()
        self._speech_generation = 0

        # Response batch tracking.
        self._response_lock = threading.RLock()
        self._responses = {}
        self._standalone_id = 0

        self._listen_thread = None
        self._closed = False

        threading.Thread(
            target=self._warmup_models,
            daemon=True,
        ).start()

        threading.Thread(
            target=self._speech_queue_loop,
            daemon=True,
        ).start()

    # ========================================================
    # MODEL LOADING
    # ========================================================

    def _warmup_models(self):
        with self._models_lock:
            try:
                from faster_whisper import WhisperModel

                self._whisper_model = WhisperModel(
                    "small",
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=4,
                )

                print("[VOICE]: faster-whisper loaded.")

            except Exception as e:
                print(f"[STT INFO]: faster-whisper unavailable: {e}")

            kokoro_model = os.path.join(
                "models", "tts", "kokoro-v1.0.onnx"
            )
            kokoro_voices = os.path.join(
                "models", "tts", "voices-v1.0.bin"
            )

            if (
                os.path.exists(kokoro_model)
                and os.path.exists(kokoro_voices)
            ):
                try:
                    from kokoro_onnx import Kokoro

                    self._kokoro = Kokoro(
                        kokoro_model,
                        kokoro_voices,
                    )

                    print("[VOICE]: Kokoro loaded.")

                except Exception as e:
                    print(f"[VOICE INFO]: Kokoro unavailable: {e}")

            piper_path = os.path.join(
                "models", "tts", "gu_IN-medium.onnx"
            )

            if os.path.exists(piper_path):
                try:
                    from piper.voice import PiperVoice

                    self._piper_gu = PiperVoice.load(piper_path)

                    print("[VOICE]: Gujarati Piper loaded.")

                except Exception as e:
                    print(f"[VOICE INFO]: Piper unavailable: {e}")

    # ========================================================
    # GENERATION CONTROL
    # ========================================================

    def _new_generation(self):
        with self._generation_lock:
            self._speech_generation += 1
            return self._speech_generation

    def _current_generation(self):
        with self._generation_lock:
            return self._speech_generation

    def _is_cancelled(self, generation):
        return (
            self._stop_flag.is_set()
            or generation != self._current_generation()
            or self._closed
        )

    def _clear_speech_queue(self):
        while True:
            try:
                self._speech_queue.get_nowait()
            except queue.Empty:
                break
            else:
                self._speech_queue.task_done()

    # ========================================================
    # RESPONSE BATCH MANAGEMENT
    # ========================================================

    def begin_response(self, response_id):
        """
        Start tracking one AI response.

        Call this before sending any sentences to speak_sentence().
        """
        with self._response_lock:
            self._responses[response_id] = {
                "generation": self._current_generation(),
                "pending": 0,
                "active": 0,
                "ai_finished": False,
                "had_sentences": False,
                "failed": False,
                "cancelled": False,
                "completed": False,
            }

    def finish_response(self, response_id):
        """
        Tell the voice engine that the AI has finished generating
        sentences for this response.
        """
        should_emit = False

        with self._response_lock:
            batch = self._responses.get(response_id)

            if batch is None:
                return

            batch["ai_finished"] = True
            should_emit = self._check_response_completion_locked(
                response_id,
                batch,
            )

        if should_emit:
            self.playback_finished.emit(response_id)

    def _check_response_completion_locked(
        self,
        response_id,
        batch,
    ):
        """
        Must be called while holding _response_lock.
        """
        if batch["completed"] or batch["cancelled"]:
            return False

        if batch["failed"]:
            return False

        if not batch["ai_finished"]:
            return False

        if batch["pending"] > 0 or batch["active"] > 0:
            return False

        if not batch["had_sentences"]:
            return False

        batch["completed"] = True
        self._responses.pop(response_id, None)

        return True

    def _finish_sentence(self, response_id, success, generation):
        should_emit = False

        with self._response_lock:
            batch = self._responses.get(response_id)

            if batch is None:
                return

            batch["active"] = max(0, batch["active"] - 1)

            if generation != self._current_generation():
                batch["cancelled"] = True

            elif not success:
                batch["failed"] = True

            if batch["active"] == 0 and batch["pending"] == 0:
                self.speaking = False

            should_emit = self._check_response_completion_locked(
                response_id,
                batch,
            )

        if should_emit:
            self.playback_finished.emit(response_id)

    # ========================================================
    # HIGH-PASS FILTER
    # ========================================================

    def _highpass_filter(self, audio):
        audio = np.asarray(
            audio,
            dtype=np.float32,
        ).reshape(-1)

        alpha = 0.93
        output = np.empty_like(audio)

        previous_x = self._hp_prev_x
        previous_y = self._hp_prev_y

        for i in range(len(audio)):
            current_x = float(audio[i])

            current_y = alpha * (
                previous_y + current_x - previous_x
            )

            output[i] = current_y
            previous_x = current_x
            previous_y = current_y

        self._hp_prev_x = previous_x
        self._hp_prev_y = previous_y

        return output

    def _compute_voice_rms(self, audio):
        filtered = self._highpass_filter(audio)

        rms = float(
            np.sqrt(np.mean(filtered * filtered) + 1e-12)
        )

        return rms, filtered

    # ========================================================
    # FULL-DUPLEX AUDIO CALLBACK
    # ========================================================

    def _audio_callback(
        self,
        indata,
        outdata,
        frames,
        time_info,
        status,
    ):
        outdata.fill(0)

        try:
            mic = np.asarray(
                indata[:, 0],
                dtype=np.float32,
            ).copy()

            speaker = np.zeros(
                frames,
                dtype=np.float32,
            )

            with self._playback_lock:
                if self._playback_frames:
                    frame = self._playback_frames.popleft()

                    count = min(len(frame), frames)
                    speaker[:count] = frame[:count]

                if not self._playback_frames:
                    self._playback_done.set()

            outdata[:, 0] = speaker

            if frames == BLOCK_SIZE:
                delayed_reference = self._far_delay_blocks[0].copy()
                self._far_delay_blocks.append(speaker.copy())
            else:
                delayed_reference = speaker.copy()

            if frames == BLOCK_SIZE:
                cleaned = self._aec.process(
                    mic,
                    delayed_reference,
                )
            else:
                cleaned = mic

            try:
                self._audio_frames.put_nowait(cleaned)

            except queue.Full:
                try:
                    self._audio_frames.get_nowait()
                except queue.Empty:
                    pass

                try:
                    self._audio_frames.put_nowait(cleaned)
                except queue.Full:
                    pass

        except Exception as e:
            outdata.fill(0)
            print(f"[AUDIO CALLBACK ERROR]: {e}")

    # ========================================================
    # AUDIO STREAM
    # ========================================================

    def _start_audio_stream(self):
        if self._audio_stream is not None:
            return

        self._aec.reset()
        self._far_delay_blocks.clear()

        for _ in range(AEC_REFERENCE_DELAY_BLOCKS):
            self._far_delay_blocks.append(
                np.zeros(BLOCK_SIZE, dtype=np.float32)
            )

        while True:
            try:
                self._audio_frames.get_nowait()
            except queue.Empty:
                break

        self._audio_stream = sd.Stream(
            samplerate=SAMPLE_RATE,
            blocksize=BLOCK_SIZE,
            channels=1,
            dtype="float32",
            callback=self._audio_callback,
        )

        self._audio_stream.start()

        print("[VOICE]: Full-duplex audio stream started.")

    def _stop_audio_stream(self):
        stream = self._audio_stream
        self._audio_stream = None

        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as e:
                print(f"[VOICE STREAM]: {e}")

    # ========================================================
    # RESAMPLING
    # ========================================================

    @staticmethod
    def _resample_audio(audio, source_rate):
        audio = np.asarray(
            audio,
            dtype=np.float32,
        ).reshape(-1)

        if source_rate == SAMPLE_RATE or len(audio) < 2:
            return audio

        target_length = max(
            1,
            int(len(audio) * SAMPLE_RATE / source_rate),
        )

        old_positions = np.arange(
            len(audio),
            dtype=np.float32,
        )

        new_positions = np.linspace(
            0,
            len(audio) - 1,
            target_length,
            dtype=np.float32,
        )

        return np.interp(
            new_positions,
            old_positions,
            audio,
        ).astype(np.float32)

    # ========================================================
    # AUDIO PLAYBACK
    # ========================================================

    def _play_audio(self, audio, sample_rate, generation):
        if self._is_cancelled(generation):
            return False

        if not self.listening:
            return False

        audio = self._resample_audio(audio, sample_rate)

        if len(audio) == 0:
            return False

        audio = np.clip(audio, -0.95, 0.95)

        frames = []

        for start in range(0, len(audio), BLOCK_SIZE):
            if self._is_cancelled(generation):
                return False

            frame = audio[start:start + BLOCK_SIZE]

            if len(frame) < BLOCK_SIZE:
                frame = np.pad(
                    frame,
                    (0, BLOCK_SIZE - len(frame)),
                )

            frames.append(frame.astype(np.float32))

        if self._is_cancelled(generation):
            return False

        with self._playback_lock:
            if self._is_cancelled(generation):
                return False

            self._playback_done.clear()
            self._playback_frames.extend(frames)

        while not self._is_cancelled(generation):
            if self._playback_done.wait(timeout=0.05):
                break

        if self._is_cancelled(generation):
            return False

        time.sleep(0.08)
        return True

    def _play_kokoro(self, text, generation):
        if self._kokoro is None:
            return False

        if self._is_cancelled(generation):
            return False

        samples, sample_rate = self._kokoro.create(
            text,
            voice="af_heart",
            speed=1.06,
            lang="en-us",
        )

        if self._is_cancelled(generation):
            return False

        return self._play_audio(
            samples,
            sample_rate,
            generation,
        )

    def _play_piper(self, voice_engine, text, generation):
        if self._is_cancelled(generation):
            return False

        chunks = []

        for chunk in voice_engine.synthesize_stream_raw(text):
            if self._is_cancelled(generation):
                return False

            chunks.append(
                np.frombuffer(chunk, dtype=np.int16)
            )

        if not chunks:
            return False

        audio = np.concatenate(chunks)
        audio_float = audio.astype(np.float32) / 32768.0

        return self._play_audio(
            audio_float,
            voice_engine.config.sample_rate,
            generation,
        )

    # ========================================================
    # WINDOWS SPEECH FALLBACK
    # ========================================================

    def _play_windows_fallback(self, text, generation):
        wav_path = None

        try:
            if self._is_cancelled(generation):
                return False

            with tempfile.NamedTemporaryFile(
                suffix=".wav",
                delete=False,
            ) as temp:
                wav_path = temp.name

            env = os.environ.copy()
            env["TRACCY_SPEECH"] = text
            env["TRACCY_WAV"] = wav_path

            ps_script = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object "
                "System.Speech.Synthesis.SpeechSynthesizer; "
                "$s.Rate = 2; "
                "$s.Volume = 100; "
                "$s.SetOutputToWaveFile($env:TRACCY_WAV); "
                "$s.Speak($env:TRACCY_SPEECH); "
                "$s.Dispose();"
            )

            proc = subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    ps_script,
                ],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=getattr(
                    subprocess,
                    "CREATE_NO_WINDOW",
                    0,
                ),
            )

            with self._speech_proc_lock:
                self._speech_proc = proc

            while proc.poll() is None:
                if self._is_cancelled(generation):
                    proc.kill()
                    return False

                time.sleep(0.03)

            _, error = proc.communicate()

            if proc.returncode != 0:
                raise RuntimeError(
                    error.decode(errors="replace")
                )

            if self._is_cancelled(generation):
                return False

            with wave.open(wav_path, "rb") as wav_file:
                channels = wav_file.getnchannels()
                sample_rate = wav_file.getframerate()
                sample_width = wav_file.getsampwidth()
                raw = wav_file.readframes(
                    wav_file.getnframes()
                )

            if sample_width != 2:
                raise RuntimeError(
                    f"Unsupported WAV sample width: {sample_width}"
                )

            audio = np.frombuffer(
                raw,
                dtype=np.int16,
            ).astype(np.float32) / 32768.0

            if channels > 1:
                audio = audio.reshape(
                    -1,
                    channels,
                ).mean(axis=1)

            return self._play_audio(
                audio,
                sample_rate,
                generation,
            )

        finally:
            with self._speech_proc_lock:
                self._speech_proc = None

            if wav_path and os.path.exists(wav_path):
                try:
                    os.remove(wav_path)
                except OSError:
                    pass

    # ========================================================
    # SPEECH QUEUE
    # ========================================================

    def _speech_queue_loop(self):
        while not self._closed:
            try:
                item = self._speech_queue.get(timeout=0.1)
            except queue.Empty:
                continue

            if item is None:
                self._speech_queue.task_done()
                break

            sentence, lang, generation, response_id = item

            success = False
            started = False

            try:
                if self._is_cancelled(generation):
                    continue

                if not self.listening:
                    continue

                with self._response_lock:
                    batch = self._responses.get(response_id)

                    if batch is None:
                        continue

                    if (
                        batch["cancelled"]
                        or batch["generation"] != generation
                    ):
                        continue

                    batch["pending"] = max(
                        0,
                        batch["pending"] - 1,
                    )
                    batch["active"] += 1

                self.speaking = True
                started = True

                self.playback_started.emit(response_id)

                self.status_changed.emit(
                    "Speaking... (You can interrupt me)",
                    "#00E5FF",
                )

                if (
                    lang == "gu"
                    and self._piper_gu is not None
                ):
                    success = self._play_piper(
                        self._piper_gu,
                        sentence,
                        generation,
                    )

                elif (
                    self._kokoro is not None
                    and lang != "gu"
                ):
                    success = self._play_kokoro(
                        sentence,
                        generation,
                    )

                else:
                    success = self._play_windows_fallback(
                        sentence,
                        generation,
                    )

            except Exception as e:
                print(f"[VOICE ERROR]: {e}")

                self.status_changed.emit(
                    f"Speaker Error: {e}",
                    "#EF4444",
                )

            finally:
                self._speech_queue.task_done()

                if started:
                    self._finish_sentence(
                        response_id,
                        success,
                        generation,
                    )

                if (
                    not self.speaking
                    and self.listening
                    and not self._stop_flag.is_set()
                ):
                    self.status_changed.emit(
                        "Listening...",
                        "#22C55E",
                    )

    # ========================================================
    # PUBLIC SPEAK METHODS
    # ========================================================

    def _clean_for_speech(self, text):
        text = re.sub(
            r"```[\s\S]*?```",
            " Code is ready on your screen. ",
            text,
        )

        text = re.sub(
            r"[#*`>_~\"'$;\\/{}\[\]]",
            " ",
            text,
        )

        text = re.sub(
            r"\s+",
            " ",
            text,
        ).strip()

        return text[:420]

    def speak_sentence(
        self,
        sentence,
        lang="en",
        response_id=None,
    ):
        clean = self._clean_for_speech(sentence)

        if not clean:
            return

        if self._stop_flag.is_set():
            return

        # Backward compatibility for callers that do not supply
        # a response ID. These are treated as standalone speech.
        if response_id is None:
            with self._response_lock:
                self._standalone_id -= 1
                response_id = self._standalone_id

            self.begin_response(response_id)

            self.speak_sentence(
                clean,
                lang,
                response_id=response_id,
            )

            self.finish_response(response_id)
            return

        with self._response_lock:
            batch = self._responses.get(response_id)

            if batch is None:
                return

            if (
                batch["ai_finished"]
                or batch["cancelled"]
                or batch["generation"] != self._current_generation()
            ):
                return

            batch["pending"] += 1
            batch["had_sentences"] = True

            generation = batch["generation"]

            self._speech_queue.put(
                (clean, lang, generation, response_id)
            )

    def speak(self, text, lang="en"):
        """
        Backward-compatible one-shot speech method.

        This method owns its response batch and interrupts
        previously queued speech.
        """
        self.interrupt_speech_only()
        self._stop_flag.clear()

        with self._response_lock:
            self._standalone_id -= 1
            response_id = self._standalone_id

        self.begin_response(response_id)

        parts = re.split(
            r"(?<=[.!?।])\s+",
            text,
        )

        for part in parts:
            if part.strip():
                self.speak_sentence(
                    part,
                    lang,
                    response_id=response_id,
                )

        self.finish_response(response_id)

    # ========================================================
    # INTERRUPTION
    # ========================================================

    def interrupt_speech_only(self):
        self._stop_flag.set()

        self._new_generation()

        self.speaking = False

        # Cancel every outstanding response batch.
        with self._response_lock:
            for batch in self._responses.values():
                batch["cancelled"] = True

            self._responses.clear()

        self._clear_speech_queue()

        with self._playback_lock:
            self._playback_frames.clear()
            self._playback_done.set()

        with self._speech_proc_lock:
            proc = self._speech_proc
            self._speech_proc = None

        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass

    def stop_all(self):
        self.listening = False
        self.ptt_active = False

        self.interrupt_speech_only()

        self._stop_audio_stream()

        self.mic_level.emit(0)

        self.status_changed.emit(
            "Tap Mic to Talk",
            "#94A3B8",
        )

    # ========================================================
    # LISTENING
    # ========================================================

    def start_listening(self):
        if self.listening:
            return

        self.listening = True
        self._closed = False
        self._stop_flag.clear()

        if (
            self._listen_thread is not None
            and self._listen_thread.is_alive()
        ):
            return

        self._listen_thread = threading.Thread(
            target=self._listen_loop,
            daemon=True,
        )

        self._listen_thread.start()

    def begin_push_to_talk(self):
        self.interrupt_speech_only()

        self._stop_flag.clear()
        self.ptt_active = True

        if not self.listening:
            self.start_listening()

        self.status_changed.emit(
            "Listening...",
            "#22C55E",
        )

    def end_push_to_talk(self):
        self.ptt_active = False

    # ========================================================
    # NOISE CALIBRATION
    # ========================================================

    def _calibrate_noise(self):
        levels = []

        for _ in range(50):
            if not self.listening:
                return

            try:
                frame = self._audio_frames.get(timeout=0.5)
            except queue.Empty:
                continue

            rms, _ = self._compute_voice_rms(frame)
            levels.append(rms)

        if levels:
            self.noise_floor = float(np.median(levels))

        self.speech_threshold = max(
            0.012,
            self.noise_floor * 2.5,
        )

        print(
            "[VOICE]: Noise floor:",
            round(self.noise_floor, 5),
            "Threshold:",
            round(self.speech_threshold, 5),
        )

    # ========================================================
    # UTTERANCE CAPTURE
    # ========================================================

    def _capture_utterance(self):
        pre_buffer = deque(maxlen=PRE_BUFFER_BLOCKS)

        chunks = []

        started = False
        voice_blocks = 0
        barge_in_blocks = 0

        start_time = 0.0
        last_voice_time = 0.0

        while self.listening:
            try:
                frame = self._audio_frames.get(timeout=0.5)
            except queue.Empty:
                continue

            rms, filtered = self._compute_voice_rms(frame)
            now = time.time()

            # BARGE-IN
            if self.speaking and not self.ptt_active:
                barge_threshold = max(
                    0.025,
                    self.speech_threshold * 1.8,
                )

                if rms >= barge_threshold:
                    barge_in_blocks += 1
                    pre_buffer.append(filtered)

                    if barge_in_blocks >= 3:
                        self.interrupt_speech_only()
                        self._stop_flag.clear()

                        self.stop_triggered.emit()

                        started = True
                        start_time = now
                        last_voice_time = now

                        chunks.extend(pre_buffer)
                        pre_buffer.clear()

                        voice_blocks = barge_in_blocks

                        self.status_changed.emit(
                            "Listening...",
                            "#22C55E",
                        )

                else:
                    barge_in_blocks = 0
                    pre_buffer.append(filtered)

                continue

            # DYNAMIC NOISE FLOOR
            if not started and not self.ptt_active:
                self.noise_floor = (
                    0.97 * self.noise_floor
                    + 0.03 * min(
                        rms,
                        self.noise_floor * 1.5,
                    )
                )

                self.speech_threshold = max(
                    0.012,
                    self.noise_floor * 2.5,
                )

            level = min(
                100,
                int(
                    rms / max(
                        self.speech_threshold * 3,
                        0.001,
                    ) * 100
                ),
            )

            self.mic_level.emit(level)

            # PUSH TO TALK
            if self.ptt_active:
                if not started:
                    started = True
                    start_time = now
                    chunks.extend(pre_buffer)
                    pre_buffer.clear()

                chunks.append(filtered)

                if rms >= self.speech_threshold:
                    voice_blocks += 1
                    last_voice_time = now

                if now - start_time >= MAX_UTTERANCE_SECONDS:
                    break

                continue

            # NORMAL VAD
            cutoff = (
                self.speech_threshold * 0.65
                if started
                else self.speech_threshold
            )

            if rms >= cutoff:
                if not started:
                    started = True
                    start_time = now

                    chunks.extend(pre_buffer)
                    pre_buffer.clear()

                    self.status_changed.emit(
                        "Hearing you...",
                        "#00E5FF",
                    )

                voice_blocks += 1
                last_voice_time = now
                chunks.append(filtered)

            else:
                if not started:
                    pre_buffer.append(filtered)
                else:
                    chunks.append(filtered)

            if started:
                if now - start_time >= MAX_UTTERANCE_SECONDS:
                    break

                if now - last_voice_time >= SILENCE_AFTER_SPEECH:
                    break

        self.mic_level.emit(0)

        if not chunks:
            return None

        if (
            voice_blocks * (BLOCK_SIZE / SAMPLE_RATE)
            < MIN_SPEECH_SECONDS
        ):
            return None

        audio = np.concatenate(chunks).astype(np.float32)

        peak = float(np.max(np.abs(audio)))

        if peak < 0.003:
            return None

        if peak > 0.95:
            audio = audio * (0.95 / peak)

        return audio

    # ========================================================
    # SPEECH TO TEXT
    # ========================================================

    def _transcribe_audio(self, audio):
        lang = self.preferred_language

        if self._whisper_model is not None:
            segments, _ = self._whisper_model.transcribe(
                audio,
                language=lang,
                beam_size=1,
                vad_filter=True,
                vad_parameters={
                    "threshold": 0.55,
                    "min_silence_duration_ms": 400,
                },
                no_speech_threshold=0.62,
                condition_on_previous_text=False,
            )

            valid_texts = []

            for segment in segments:
                if (
                    getattr(
                        segment,
                        "no_speech_prob",
                        0.0,
                    ) < 0.62
                ):
                    valid_texts.append(
                        segment.text.strip()
                    )

            return " ".join(valid_texts).strip(), lang

        import speech_recognition as sr

        pcm_bytes = (
            np.clip(audio, -1.0, 1.0) * 32767
        ).astype(np.int16).tobytes()

        audio_data = sr.AudioData(
            pcm_bytes,
            SAMPLE_RATE,
            2,
        )

        text = sr.Recognizer().recognize_google(
            audio_data,
            language="en-IN",
        ).strip()

        return text, lang

    # ========================================================
    # MAIN LISTEN LOOP
    # ========================================================

    def _listen_loop(self):
        try:
            self._start_audio_stream()
            self._calibrate_noise()

            while self.listening:
                if not self.speaking:
                    self.status_changed.emit(
                        "Listening...",
                        "#22C55E",
                    )

                audio = self._capture_utterance()

                if audio is None or not self.listening:
                    continue

                self.status_changed.emit(
                    "Thinking...",
                    "#F59E0B",
                )

                try:
                    text, lang = self._transcribe_audio(audio)

                except Exception as e:
                    self.status_changed.emit(
                        f"Mic Error: {e}",
                        "#EF4444",
                    )
                    continue

                if not text or len(text.strip()) < 2:
                    continue

                self.interim_text.emit(text)

                lower = re.sub(
                    r"[^\w\s]",
                    "",
                    text.lower(),
                ).strip()

                if (
                    lower in STOP_PHRASES
                    or lower.startswith("stop ")
                ):
                    self.interrupt_speech_only()
                    self._stop_flag.clear()

                    self.stop_triggered.emit()

                    self.status_changed.emit(
                        "Stopped — Listening...",
                        "#22C55E",
                    )

                    continue

                self.heard_text.emit(text, lang)

        except Exception as e:
            self.listening = False

            print(
                f"[VOICE ERROR]: Audio stream failed: {e}"
            )

            self.status_changed.emit(
                f"Mic Error: {e}",
                "#EF4444",
            )

        finally:
            self._stop_audio_stream()

            if not self.listening:
                self.mic_level.emit(0)
```

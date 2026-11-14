"""Thread-safe UI Bridge and Companion State for S.H.A.M.U. Native Desktop Interface."""

from enum import Enum
from typing import Any, Optional
from PySide6.QtCore import QObject, Signal


class CompanionState(str, Enum):
    """Visual states for S.H.A.M.U. companion interface."""
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    WAITING_APPROVAL = "waiting_approval"
    ERROR = "error"


class UIBridge(QObject):
    """Thread-safe signals for updating the GUI from worker threads."""
    user_message_sent = Signal(str)
    ptt_clicked = Signal()
    ptt_pressed = Signal()
    ptt_released = Signal()
    chunk_received = Signal(str)
    token_chunk = Signal(str)
    thought_chunk = Signal(str)
    status_updated = Signal(str)
    stream_finished = Signal()
    turn_finished = Signal()
    turn_reset = Signal()
    clear_partial = Signal()
    companion_state_changed = Signal(str)
    live_transcription = Signal(str)
    audio_level_changed = Signal(float)
    drawer_toggled = Signal()
    ui_suppression_changed = Signal(bool)

    # Security Approval signals
    approval_requested = Signal(object, object)
    approval_responded = Signal((object,), (object, object))
    modal_opened = Signal()
    modal_closed = Signal()

    # M3 Task Planning & Execution signals with multi-arg and single-arg overloads
    task_plan_created = Signal((str, str, int), (object,), (object, object, object))
    task_step_progress = Signal((str, str, str), (object,), (object, object, object))
    task_plan_completed = Signal((str, bool, str), (object,), (object, object, object))
    task_plan_approval_requested = Signal(object, object)
    task_plan_approved = Signal((str,), (object,))
    task_plan_rejected = Signal((str,), (object,))
    task_plan_report = Signal(object)

"""S.H.A.M.U. Desktop Experience Main Entry Point.

Initializes the transparent click-through HUD desktop companion,
connects the full Python intelligence backend, and runs the Qt event loop.
"""

from __future__ import annotations

import argparse
import ctypes
import logging
import os
import sys
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from shamu.config import ShamuConfig, get_config, setup_logging
from shamu.desktop.shell import ShamuDesktopShell

logger = logging.getLogger(__name__)


def create_parser() -> argparse.ArgumentParser:
    """Creates the desktop CLI parser."""
    parser = argparse.ArgumentParser(
        prog="python -m shamu.desktop",
        description="S.H.A.M.U. — Roamies-inspired JARVIS Desktop AI Companion for Windows 11",
    )
    parser.add_argument(
        "--model", "-m",
        type=str,
        default=None,
        help="Local Ollama model name (e.g. llama3.2:3b, qwen3.5:4b)",
    )
    parser.add_argument(
        "--ollama-url",
        type=str,
        default=None,
        help="Base URL for local Ollama instance (default: http://localhost:11434)",
    )
    parser.add_argument(
        "--debug", "-d",
        action="store_true",
        help="Enable debug logging",
    )
    return parser


def resolve_installed_ollama_model(ollama_url: str, preferred_model: str) -> str:
    """Checks Ollama for available models and returns the best match."""
    try:
        import urllib.request
        import json
        req = urllib.request.Request(f"{ollama_url.rstrip('/')}/api/tags", headers={"User-Agent": "SHAMU-Desktop"})
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            models = [m.get("name") for m in data.get("models", []) if m.get("name")]
            if preferred_model in models:
                return preferred_model
            for target in ["llama3.2:3b", "qwen3.5:4b", "llama3.2", "qwen2.5"]:
                for m in models:
                    if m == target or m.startswith(target):
                        logger.info("Auto-selected installed Ollama model: %s (preferred was %s)", m, preferred_model)
                        return m
            if models:
                logger.info("Using first available Ollama model: %s", models[0])
                return models[0]
    except Exception as e:
        logger.debug("Ollama model auto-detection skipped: %s", e)
    return preferred_model


def main(argv: list[str] | None = None) -> int:
    """Synchronous desktop entry point."""
    parser = create_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])

    # 1. High-DPI and Windows Display Settings (only if not already set by host/Qt)
    try:
        shcore = getattr(getattr(ctypes, "windll", None), "shcore", None)
        if shcore and hasattr(shcore, "GetProcessDpiAwareness") and hasattr(shcore, "SetProcessDpiAwareness"):
            awareness = ctypes.c_int()
            hr = shcore.GetProcessDpiAwareness(0, ctypes.byref(awareness))
            if hr == 0 and awareness.value == 0:
                shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass

    # 2. Centralized logging setup
    cfg = get_config()
    log_level = "DEBUG" if args.debug else "INFO"
    try:
        setup_logging(level=log_level)
    except Exception as e:
        print(f"[SHAMU] Warning: Centralized logging setup deferred: {e}", file=sys.stderr)

    logger.info("Initializing S.H.A.M.U. Desktop Companion...")

    if args.ollama_url:
        cfg.ollama_url = args.ollama_url

    # 3. Model selection & auto-detection
    if args.model:
        cfg.local_model = args.model
        logger.info("Local model explicitly set via CLI: %s", args.model)
    else:
        cfg.local_model = resolve_installed_ollama_model(cfg.ollama_url, cfg.local_model)
        logger.info("Active local model: %s", cfg.local_model)

    # 4. QApplication Lifecycle
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    app.setApplicationName("SHAMU Desktop Companion")
    app.setQuitOnLastWindowClosed(False)

    # Normalize default application font to prevent setPointSize <= 0 (-1) warnings
    try:
        from PySide6.QtGui import QFont
        app_font = app.font()
        if app_font.pointSize() <= 0:
            app_font.setPointSize(10)
        app_font.setFamily("Segoe UI")
        app.setFont(app_font)
    except Exception:
        pass

    try:
        shell = ShamuDesktopShell(
            config=cfg,
            model_name=args.model,
            qapp=app,
        )
        return shell.run()
    except Exception as e:
        logger.exception("Fatal error launching S.H.A.M.U. Desktop Shell: %s", e)
        # Display graphical error dialog so failure is visible
        try:
            msg_box = QMessageBox()
            msg_box.setIcon(QMessageBox.Critical)
            msg_box.setWindowTitle("S.H.A.M.U. Desktop Startup Error")
            msg_box.setText("Failed to start S.H.A.M.U. Desktop Companion.")
            msg_box.setInformativeText(str(e))
            msg_box.exec()
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())

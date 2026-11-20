"""Verification tests for Centralized Rotating Disk Logging (WP-2.2.1 / OBS-P1-01)."""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import pytest

from caelus.config import LoggingConfig, setup_logging, CaelusConfig


def test_logging_config_defaults_and_paths(tmp_path: Path):
    """Verify LoggingConfig default limits (10MB, 5 backups) and path resolution."""
    cfg = LoggingConfig(log_dir=str(tmp_path / "custom_logs"))
    assert cfg.max_bytes == 10 * 1024 * 1024
    assert cfg.backup_count == 5
    assert cfg.resolved_log_path == (tmp_path / "custom_logs" / "caelus.log").resolve()


def test_setup_logging_creates_rotating_file_handler(tmp_path: Path):
    """Verify setup_logging creates the directory and attaches RotatingFileHandler."""
    log_dir = tmp_path / "logs"
    cfg = LoggingConfig(log_dir=str(log_dir), max_bytes=1024, backup_count=3)

    logger = setup_logging(config=cfg)

    # Log a message
    test_msg = "Centralized logging initialization test entry."
    logging.getLogger("test_subsystem").info(test_msg)

    # Flush handlers
    for h in logging.getLogger().handlers:
        h.flush()

    log_file = log_dir / "caelus.log"
    assert log_file.is_file()

    content = log_file.read_text(encoding="utf-8")
    assert test_msg in content
    assert "[INFO]" in content
    assert "[test_subsystem]" in content


def test_setup_logging_avoids_duplicate_handlers(tmp_path: Path):
    """Verify repeated calls to setup_logging do not duplicate file handlers."""
    log_dir = tmp_path / "dup_logs"
    cfg = LoggingConfig(log_dir=str(log_dir))

    setup_logging(config=cfg)
    handler_count_1 = len([
        h for h in logging.getLogger().handlers
        if isinstance(h, RotatingFileHandler)
    ])

    setup_logging(config=cfg)
    handler_count_2 = len([
        h for h in logging.getLogger().handlers
        if isinstance(h, RotatingFileHandler)
    ])

    assert handler_count_1 == handler_count_2


def test_setup_logging_rotation_trigger(tmp_path: Path):
    """Verify RotatingFileHandler rotates when max_bytes threshold is exceeded."""
    log_dir = tmp_path / "rotate_logs"
    # Small max_bytes to trigger rotation quickly
    cfg = LoggingConfig(log_dir=str(log_dir), max_bytes=256, backup_count=3)

    setup_logging(config=cfg)
    test_logger = logging.getLogger("rotation_test")

    # Emit multiple messages exceeding 256 bytes
    for i in range(15):
        test_logger.info(f"Rotation payload message #{i:03d} to trigger rollover.")

    for h in logging.getLogger().handlers:
        h.flush()

    # Backup file caelus.log.1 should exist
    backup_file = log_dir / "caelus.log.1"
    assert (log_dir / "caelus.log").is_file()
    assert backup_file.is_file()

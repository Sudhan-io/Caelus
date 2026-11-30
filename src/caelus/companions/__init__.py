"""Companion personality and voice system for CAELUS."""

from caelus.companions.personality import (
    CompanionPersonality,
    COMPANIONS,
    get_companion,
    extract_interaction_trait,
    DEFAULT_COMPANION_ID,
)

__all__ = [
    "CompanionPersonality",
    "COMPANIONS",
    "get_companion",
    "extract_interaction_trait",
    "DEFAULT_COMPANION_ID",
]

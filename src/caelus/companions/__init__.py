"""Companion personality, voice, and functional specialist role systems for CAELUS."""

from caelus.companions.personality import (
    CompanionPersonality,
    COMPANIONS,
    get_companion,
    extract_interaction_trait,
    DEFAULT_COMPANION_ID,
)
from caelus.companions.roles import (
    ADVISOR_ROLE,
    ARCHITECT_ROLE,
    COMPANION_ROLE,
    DEFAULT_SPECIALIST_ROLE_ID,
    SCHOLAR_ROLE,
    SPECIALIST_ROLES,
    SpecialistRoleId,
    SpecialistRolePolicy,
    compose_system_prompt,
    get_specialist_role,
    list_specialist_roles,
    min_permission_tier,
    normalize_role_id,
    tier_rank,
)

__all__ = [
    "CompanionPersonality",
    "COMPANIONS",
    "get_companion",
    "extract_interaction_trait",
    "DEFAULT_COMPANION_ID",
    "SpecialistRoleId",
    "SpecialistRolePolicy",
    "SPECIALIST_ROLES",
    "SCHOLAR_ROLE",
    "ARCHITECT_ROLE",
    "ADVISOR_ROLE",
    "COMPANION_ROLE",
    "DEFAULT_SPECIALIST_ROLE_ID",
    "get_specialist_role",
    "normalize_role_id",
    "list_specialist_roles",
    "compose_system_prompt",
    "min_permission_tier",
    "tier_rank",
]

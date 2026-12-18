"""Role-based access control (RBAC) for plant-level data isolation."""

from dataclasses import dataclass
from typing import Dict, Set


class PermissionDeniedError(PermissionError):
    """Raised when a user attempts to access an unauthorized plant or action."""


@dataclass(frozen=True)
class UserContext:
    user_id: str
    role: str
    allowed_plants: Set[str]
    can_approve_actions: bool = False


USER_DIRECTORY: Dict[str, UserContext] = {
    "analyst_sg_01": UserContext(
        user_id="analyst_sg_01",
        role="plant_analyst",
        allowed_plants={"PLANT_A", "PLANT_B"},
        can_approve_actions=False,
    ),
    "lead_global_01": UserContext(
        user_id="lead_global_01",
        role="regional_lead",
        allowed_plants={"PLANT_A", "PLANT_B", "PLANT_C", "PLANT_D"},
        can_approve_actions=True,
    ),
}


def resolve_user(user_id: str) -> UserContext:
    """Resolve user identity from the directory; fail closed if unknown."""
    if not user_id or user_id not in USER_DIRECTORY:
        raise PermissionDeniedError(f"Unknown or unauthorized user: {user_id!r}")
    return USER_DIRECTORY[user_id]


def enforce_plant_access(user: UserContext, plant_id: str) -> None:
    """Ensure the user is authorized to query or mutate data for the given plant."""
    normalized = plant_id.strip().upper()
    if normalized not in user.allowed_plants:
        raise PermissionDeniedError(
            f"User {user.user_id!r} does not have access to plant {normalized!r}."
        )

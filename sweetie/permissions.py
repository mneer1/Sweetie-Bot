"""Who may press Approve / Reject."""
from __future__ import annotations

MAX_REVIEWER_ROLES = 10


def can_review(member, reviewer_role_ids) -> bool:
    """Administrators and members with Manage Server can always review.
    Everyone else needs one of the configured reviewer roles."""
    perms = getattr(member, "guild_permissions", None)
    if perms is None:
        return False
    if getattr(perms, "administrator", False) or getattr(perms, "manage_guild", False):
        return True
    if not reviewer_role_ids:
        return False
    return any(getattr(role, "id", None) in reviewer_role_ids for role in getattr(member, "roles", ()) or ())

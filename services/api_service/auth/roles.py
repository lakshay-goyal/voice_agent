"""
Roles and what they may do. Pure functions, so they are easy to unit test.

  owner  - everything, the only role that may create another owner
  admin  - everything except creating owners
  viewer - read only (GET requests)

API-key callers and the platform operator count as "admin" (they could already
change everything before user accounts existed, so nothing breaks).
"""

ROLE_OWNER = "owner"
ROLE_ADMIN = "admin"
ROLE_VIEWER = "viewer"

ALL_ROLES = (ROLE_OWNER, ROLE_ADMIN, ROLE_VIEWER)
WRITER_ROLES = (ROLE_OWNER, ROLE_ADMIN)
USER_MANAGER_ROLES = (ROLE_OWNER, ROLE_ADMIN)


def can_write(role: str) -> bool:
    """May this role call POST / PUT / PATCH / DELETE endpoints?"""
    return role in WRITER_ROLES


def can_manage_users(role: str) -> bool:
    """May this role list and create users?"""
    return role in USER_MANAGER_ROLES


def can_create_role(actor_role: str, new_role: str) -> bool:
    """Only an owner may hand out the owner role; owners and admins may create admins and viewers."""
    if new_role not in ALL_ROLES or not can_manage_users(actor_role):
        return False
    if new_role == ROLE_OWNER:
        return actor_role == ROLE_OWNER
    return True

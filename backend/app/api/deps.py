import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import DEV_PRINCIPAL, Principal, TokenValidationError, get_validator
from app.db.models import Project, ProjectMember, User
from app.db.session import get_db

bearer = HTTPBearer(auto_error=False)

DbSession = Annotated[AsyncSession, Depends(get_db)]

ROLE_RANK = {"viewer": 0, "editor": 1, "owner": 2}


async def get_principal(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Principal:
    if get_settings().auth_disabled:
        return DEV_PRINCIPAL
    if creds is None or creds.scheme.lower() != "bearer":
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Missing bearer token", headers={"WWW-Authenticate": "Bearer"}
        )
    try:
        return await get_validator().validate(creds.credentials)
    except TokenValidationError as exc:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Invalid token", headers={"WWW-Authenticate": "Bearer"}
        ) from exc


async def get_current_user(
    session: DbSession, principal: Annotated[Principal, Depends(get_principal)]
) -> User:
    """Just-in-time provisioning of the Entra identity into the users table."""
    user = await session.scalar(select(User).where(User.entra_oid == principal.oid))
    if user is None:
        user = User(
            entra_oid=principal.oid, email=principal.email, display_name=principal.name or principal.email
        )
        session.add(user)
        await session.commit()
    return user


@dataclass
class ProjectContext:
    project: Project
    user: User
    principal: Principal
    role: str


def project_access(min_role: str = "viewer"):  # type: ignore[no-untyped-def]
    async def _dep(
        project_id: uuid.UUID,
        session: DbSession,
        user: Annotated[User, Depends(get_current_user)],
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> ProjectContext:
        project = await session.get(Project, project_id)
        if project is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
        if principal.is_admin:
            return ProjectContext(project, user, principal, "owner")
        member = await session.get(ProjectMember, (project_id, user.id))
        if member is None:
            # 404, not 403: do not leak the existence of projects the caller cannot see.
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
        if ROLE_RANK[member.role] < ROLE_RANK[min_role] or (min_role != "viewer" and not principal.can_write):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires project role '{min_role}'")
        return ProjectContext(project, user, principal, member.role)

    return _dep


ProjectReader = Annotated[ProjectContext, Depends(project_access("viewer"))]
ProjectEditor = Annotated[ProjectContext, Depends(project_access("editor"))]
ProjectOwner = Annotated[ProjectContext, Depends(project_access("owner"))]

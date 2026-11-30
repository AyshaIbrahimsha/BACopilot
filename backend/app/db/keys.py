import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KeySequence

REQ_PREFIX = {
    "business": "BR",
    "functional": "FR",
    "non_functional": "NFR",
    "business_rule": "RUL",
    "dependency": "DEP",
    "assumption": "ASM",
    "constraint": "CON",
    "regulatory": "REG",
}


async def allocate_keys(session: AsyncSession, project_id: uuid.UUID, prefix: str, count: int) -> list[str]:
    """Reserve `count` sequential keys (e.g. FR-001..FR-005). Row lock serialises concurrent writers on Postgres."""
    if count <= 0:
        return []
    seq = await session.scalar(
        select(KeySequence)
        .where(KeySequence.project_id == project_id, KeySequence.prefix == prefix)
        .with_for_update()
    )
    if seq is None:
        seq = KeySequence(project_id=project_id, prefix=prefix, next_value=1)
        session.add(seq)
        await session.flush()
    start = seq.next_value
    seq.next_value = start + count
    width = max(3, len(str(start + count - 1)))
    return [f"{prefix}-{n:0{width}d}" for n in range(start, start + count)]

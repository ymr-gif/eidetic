"""Role override rows and promotion candidates. The caller owns the transaction."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.catalog import ModelCatalog, ModelRoleOverride


async def get_role_override(db: AsyncSession, role: str) -> ModelRoleOverride | None:
    return await db.get(ModelRoleOverride, role)


async def list_role_overrides(db: AsyncSession) -> list[ModelRoleOverride]:
    result = await db.execute(select(ModelRoleOverride))
    return list(result.scalars().all())


async def set_role_override(
    db: AsyncSession,
    role: str,
    *,
    model_id: str,
    pinned: bool,
    reason: str | None,
    base_model_id: str,
    promoted_at: datetime | None = None,
) -> ModelRoleOverride:
    """Create or overwrite the override for `role`. The caller decides `pinned`: True for an
    admin's choice, False for an automatic one."""
    row = await db.get(ModelRoleOverride, role)
    if row is None:
        row = ModelRoleOverride(role=role)
        db.add(row)
    row.model_id = model_id
    row.pinned = pinned
    row.reason = reason
    row.base_model_id = base_model_id
    row.promoted_at = promoted_at or datetime.now(timezone.utc)
    return row


async def clear_role_override(db: AsyncSession, role: str) -> bool:
    """Remove the override for `role`. False if there was none."""
    row = await db.get(ModelRoleOverride, role)
    if row is None:
        return False
    await db.delete(row)
    return True


async def list_promotion_candidates(
    db: AsyncSession,
    *,
    exclude_ids: set[str],
    max_ttfb_ms: int,
    max_stale_min: int,
) -> list[ModelCatalog]:
    """Enabled, live, recently seen, fast enough and good with tools; fastest first.
    Read from the database, not the cached snapshot. The caller fills `exclude_ids`."""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=max_stale_min)
    stmt = (
        select(ModelCatalog)
        .where(
            ModelCatalog.enabled.is_(True),
            ModelCatalog.status == "live",
            ModelCatalog.last_live_at.isnot(None),
            ModelCatalog.last_live_at >= cutoff,
            ModelCatalog.ttfb_ms.isnot(None),
            ModelCatalog.ttfb_ms <= max_ttfb_ms,
            ModelCatalog.tool_ok.is_(True),
        )
        .order_by(ModelCatalog.ttfb_ms.asc())
    )
    result = await db.execute(stmt)
    return [r for r in result.scalars().all() if r.id not in exclude_ids]


async def list_refresh_candidates(
    db: AsyncSession,
    *,
    exclude_ids: set[str],
    limit: int,
) -> list[ModelCatalog]:
    """Enabled models worth re-checking, fastest known first and never-timed last.
    No health filter on purpose: the re-check is what updates those fields."""
    stmt = (
        select(ModelCatalog)
        .where(ModelCatalog.enabled.is_(True))
        .order_by(ModelCatalog.ttfb_ms.asc())
    )
    result = await db.execute(stmt)
    rows = [r for r in result.scalars().all() if r.id not in exclude_ids]
    return rows[:limit]


async def diagnose_candidates(
    db: AsyncSession,
    *,
    exclude_ids: set[str],
    max_ttfb_ms: int,
    max_stale_min: int,
    limit: int = 5,
) -> list[tuple[str, str]]:
    """For the log: (id, first reason) for a few models that did not qualify, enabled
    ones first."""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=max_stale_min)
    stmt = select(ModelCatalog).order_by(ModelCatalog.enabled.desc(), ModelCatalog.ttfb_ms.asc())
    result = await db.execute(stmt)

    out: list[tuple[str, str]] = []
    for row in result.scalars().all():
        if len(out) >= limit:
            break
        if not row.enabled:
            reason = "disabled"
        elif row.id in exclude_ids:
            reason = "excluded"
        elif row.status != "live" or row.last_live_at is None or row.last_live_at < cutoff:
            reason = "stale"
        elif row.ttfb_ms is None:
            reason = f"no_ttfb:{row.ttfb_fail_reason}" if row.ttfb_fail_reason else "no_ttfb:never_probed"
        elif row.ttfb_ms > max_ttfb_ms:
            reason = "ttfb_too_high"
        elif not row.tool_ok:
            reason = "tool_ok_false"
        else:
            continue  # qualifies: nothing to report
        out.append((row.id, reason))
    return out

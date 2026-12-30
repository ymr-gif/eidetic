"""GET /api/models: what the model picker shows. The three role rows, then every other model
that answered its last check and that no admin hid. Any signed-in account; the admin side is
api/admin/models.py.
"""
from fastapi import APIRouter, Depends

import config
from auth.security import get_current_user
from llm.catalog import cache as catalog_cache
from llm.catalog import role_state
from llm.catalog.promotion import effective_role_model
from llm.catalog.public import check_summary, model_row
from models import User

router = APIRouter(prefix="/models", tags=["models"])


@router.get("")
async def list_models(current_user: User = Depends(get_current_user)):
    await catalog_cache.ensure_fresh()
    await role_state.ensure_fresh()

    rows = []
    for role, model_id in config.MODELS.items():  # always there, also when offline
        effective = effective_role_model(role)
        rows.append({**model_row(model_id, role), "effective": effective, "promoted": effective != model_id})
    roles = set(config.MODELS.values())
    rows += [model_row(m) for m in catalog_cache.available_ids() if m not in roles]
    return {"models": rows, "check": await check_summary()}

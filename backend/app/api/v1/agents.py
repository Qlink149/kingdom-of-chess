"""Calling agents available for outbound dials."""

from typing import Any, Dict, List

from fastapi import APIRouter

from ...core.config import settings
from ...services.vaanii import list_calling_agents

router = APIRouter()


@router.get("", response_model=List[Dict[str, Any]])
@router.get("/", response_model=List[Dict[str, Any]], include_in_schema=False)
async def list_agents():
    """Vaanii campaigns (or the legacy engine) for the dashboard pickers."""
    if not settings.calling_engine_ready:
        return []
    return await list_calling_agents()

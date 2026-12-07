import logging
import re
from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from ...core.config import settings
from ...core.database import get_db
from ...core.time_utils import serialize_datetime_utc
from ...services import class_reminders as svc

logger = logging.getLogger(__name__)
router = APIRouter()


def _serialize(value: Any) -> Any:
    if isinstance(value, datetime):
        return serialize_datetime_utc(value)
    if isinstance(value, list):
        return [_serialize(v) for v in value]
    if isinstance(value, dict):
        return {k: _serialize(v) for k, v in value.items()}
    return value


@router.get("/status")
async def reminder_status():
    return {
        "configured": settings.class_reminders_enabled,
        "campaign_id": settings.VAANII_REMINDER_CAMPAIGN_ID or None,
        "webhook_secret_set": bool(settings.KOC_REMINDER_WEBHOOK_SECRET),
        "webhook_path": "/api/webhooks/class-absentees",
    }


@router.get("/events")
async def list_events(limit: int = Query(30, ge=1, le=200), db=Depends(get_db)):
    events = (
        await db[svc.EVENTS]
        .find({}, {"_id": 0})
        .sort("received_at", -1)
        .limit(limit)
        .to_list(limit)
    )
    ids = [e["event_id"] for e in events]
    counts: Dict[str, Dict[str, int]] = {}
    if ids:
        pipeline = [
            {"$match": {"event_id": {"$in": ids}}},
            {"$group": {"_id": {"event_id": "$event_id", "status": "$status"}, "n": {"$sum": 1}}},
        ]
        async for row in db[svc.CALLS].aggregate(pipeline):
            key = row["_id"]
            counts.setdefault(key["event_id"], {})[key["status"]] = row["n"]
    for event in events:
        event["status_counts"] = counts.get(event["event_id"], {})
    return {"items": _serialize(events)}


def _calls_query(event_id: Optional[str], search: Optional[str]) -> Dict[str, Any]:
    query: Dict[str, Any] = {}
    if event_id:
        query["event_id"] = event_id
    text = (search or "").strip()
    if text:
        pattern = re.escape(text)
        digits = "".join(c for c in text if c.isdigit())
        clauses: list = [{"student_name": {"$regex": pattern, "$options": "i"}}]
        if digits:
            clauses.append({"phone_e164": {"$regex": re.escape(digits)}})
        query["$or"] = clauses
    return query


@router.get("/calls")
async def list_calls(
    event_id: Optional[str] = None,
    status: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    skip: int = Query(0, ge=0),
    db=Depends(get_db),
):
    base = _calls_query(event_id, search)
    query = dict(base)
    if status and status != "all":
        if status not in svc.ALL_STATUSES:
            raise HTTPException(status_code=400, detail="Unknown status")
        query["status"] = status

    total = await db[svc.CALLS].count_documents(query)
    rows = (
        await db[svc.CALLS]
        .find(query, {"_id": 0, "attempts.transcript": 0})
        .sort([("created_at", -1), ("index", 1)])
        .skip(skip)
        .limit(limit)
        .to_list(limit)
    )
    status_counts: Dict[str, int] = {}
    async for row in db[svc.CALLS].aggregate(
        [{"$match": base}, {"$group": {"_id": "$status", "n": {"$sum": 1}}}]
    ):
        status_counts[row["_id"]] = row["n"]
    return {
        "items": _serialize(rows),
        "total": total,
        "status_counts": status_counts,
        "has_more": skip + len(rows) < total,
    }


@router.get("/calls/{reminder_id}")
async def get_call(reminder_id: str, db=Depends(get_db)):
    row = await db[svc.CALLS].find_one({"id": reminder_id}, {"_id": 0})
    if not row:
        raise HTTPException(status_code=404, detail="Reminder not found")
    return _serialize(row)


@router.post("/sync")
async def sync_reminder_calls(db=Depends(get_db)):
    if not settings.class_reminders_enabled:
        raise HTTPException(status_code=400, detail="Reminder campaign is not configured")
    try:
        stats = await svc.sync_calls(db)
    except Exception as exc:
        logger.exception("Class reminder sync failed")
        raise HTTPException(status_code=502, detail="Could not fetch reminder calls from Vaanii") from exc
    return {"status": "ok", **stats}

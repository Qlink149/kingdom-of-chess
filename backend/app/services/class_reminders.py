"""Class reminder calls for students who have not joined their KOC class.

KOC posts a batch of absent students. Each student becomes a lead on the
reminder campaign in Vaanii. That campaign has auto-calling on, so Vaanii
dials the lead and retries on its own schedule. We never use calls/make here:
it takes the lead out of auto-calling, which would stop those retries.

Vaanii's post-call events for the reminder campaign land back here and are
stored as attempts on the student's reminder record.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set
from zoneinfo import ZoneInfo

import httpx
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..core.config import settings
from ..core.time_utils import utc_now
from .vaanii import (
    _error_message,
    _request,
    call_to_internal,
    coerce_vaanii_call,
    find_lead_by_phone,
    list_calls_page,
)

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")

EVENTS = "class_reminder_events"
CALLS = "class_reminder_calls"

STATUS_PENDING = "pending"
STATUS_SCHEDULED = "scheduled"
STATUS_CALLING = "calling"
STATUS_ANSWERED = "answered"
STATUS_NOT_ANSWERED = "not_answered"
STATUS_FAILED = "failed"
STATUS_REJECTED = "rejected"
STATUS_SKIPPED = "skipped"

ALL_STATUSES = [
    STATUS_PENDING,
    STATUS_SCHEDULED,
    STATUS_CALLING,
    STATUS_ANSWERED,
    STATUS_NOT_ANSWERED,
    STATUS_FAILED,
    STATUS_REJECTED,
    STATUS_SKIPPED,
]

_DIAL_CONCURRENCY = 4
_RETRYABLE_STATUS = {429, 502, 503}
_MAX_ENQUEUE_TRIES = 3
_RECOVERY_WINDOW = timedelta(minutes=30)
_LEAD_ID_IN_MESSAGE = re.compile(r"lead_id=\s*`?([0-9a-fA-F-]{36})")

_background_tasks: Set[asyncio.Task] = set()


async def ensure_indexes(db) -> None:
    await db[EVENTS].create_index("event_id", unique=True)
    await db[EVENTS].create_index([("received_at", -1)])
    await db[CALLS].create_index("id", unique=True)
    await db[CALLS].create_index("event_id")
    await db[CALLS].create_index("vaanii_lead_id")
    await db[CALLS].create_index("phone_e164")
    await db[CALLS].create_index([("created_at", -1)])
    await db[CALLS].create_index([("status", 1), ("created_at", -1)])


def normalize_phone(raw: Any) -> str:
    """Return E.164, or "" when the number cannot be dialed."""
    text = str(raw or "").strip()
    digits = "".join(c for c in text if c.isdigit())
    if text.startswith("00"):
        digits = digits[2:]
        text = "+" + digits
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10:
        digits = "91" + digits
    elif not (text.startswith("+") or (len(digits) == 12 and digits.startswith("91"))):
        return ""
    if digits.startswith("91"):
        local = digits[2:]
        if len(local) != 10 or local[0] not in "6789":
            return ""
    elif not 8 <= len(digits) <= 15:
        return ""
    return "+" + digits


def parse_class_time(raw: Any) -> Optional[datetime]:
    """ISO 8601. A value without an offset is read as IST."""
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=IST)
    return parsed


def class_time_label(value: datetime) -> str:
    return value.astimezone(IST).strftime("%I:%M %p").lstrip("0")


def _clean_name(value: Any) -> str:
    return " ".join(str(value or "").split())[:80]


def _build_student_rows(event_id: str, students: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    now = utc_now()
    rows: List[Dict[str, Any]] = []
    first_seen: Dict[str, str] = {}
    for index, student in enumerate(students):
        first_name = _clean_name(student.get("first_name"))
        last_name = _clean_name(student.get("last_name"))
        raw_phone = str(student.get("phone") or "").strip()
        phone = normalize_phone(raw_phone)
        class_time = parse_class_time(student.get("class_time"))
        full_name = " ".join(p for p in (first_name, last_name) if p)

        row: Dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "event_id": event_id,
            "index": index,
            "first_name": first_name,
            "last_name": last_name,
            "student_name": full_name,
            "phone": raw_phone,
            "phone_e164": phone,
            "class_time_raw": str(student.get("class_time") or "").strip(),
            "status": STATUS_PENDING,
            "error": "",
            "attempts": [],
            "attempts_count": 0,
            "created_at": now,
            "updated_at": now,
        }
        if class_time:
            row["class_time"] = class_time
            row["class_time_label"] = class_time_label(class_time)

        if not first_name:
            row["status"], row["error"] = STATUS_REJECTED, "first_name is empty"
        elif not phone:
            row["status"], row["error"] = STATUS_REJECTED, "phone is not a valid mobile number"
        elif not class_time:
            row["status"], row["error"] = STATUS_REJECTED, "class_time is not ISO 8601"
        elif phone in first_seen:
            row["status"] = STATUS_SKIPPED
            row["error"] = f"Same number as {first_seen[phone]} in this batch"
        else:
            first_seen[phone] = full_name
        rows.append(row)
    return rows


async def accept_event(db, event_id: str, students: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Store the batch and start dialing in the background. Safe to call twice with one event_id."""
    now = utc_now()
    event_doc = {
        "id": str(uuid.uuid4()),
        "event_id": event_id,
        "received_at": now,
        "student_count": len(students),
        "campaign_id": settings.VAANII_REMINDER_CAMPAIGN_ID,
    }
    try:
        await db[EVENTS].insert_one(dict(event_doc))
    except DuplicateKeyError:
        logger.info("Class reminder event already received | event_id=%s", event_id)
        return {"status": "duplicate", "event_id": event_id}

    rows = _build_student_rows(event_id, students)
    if rows:
        await db[CALLS].insert_many([dict(r) for r in rows])
    rejected = [
        {"index": r["index"], "phone": r["phone"], "reason": r["error"]}
        for r in rows
        if r["status"] in {STATUS_REJECTED, STATUS_SKIPPED}
    ]
    queued = sum(1 for r in rows if r["status"] == STATUS_PENDING)
    logger.info(
        "Class reminder event accepted | event_id=%s | students=%s | queued=%s | rejected=%s",
        event_id,
        len(rows),
        queued,
        len(rejected),
    )
    _start_background(process_pending(db, event_id=event_id))
    return {
        "status": "accepted",
        "event_id": event_id,
        "received": len(rows),
        "queued": queued,
        "rejected": rejected,
    }


def _start_background(coro) -> None:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def recover_pending(db) -> None:
    """Re-send students left pending by a restart during a recent batch."""
    if not settings.class_reminders_enabled:
        return
    since = utc_now() - _RECOVERY_WINDOW
    count = await db[CALLS].count_documents({"status": STATUS_PENDING, "created_at": {"$gte": since}})
    if count:
        logger.info("Resuming %s pending class reminder(s)", count)
        _start_background(process_pending(db, since=since))


async def process_pending(
    db,
    *,
    event_id: Optional[str] = None,
    since: Optional[datetime] = None,
) -> None:
    query: Dict[str, Any] = {"status": STATUS_PENDING}
    if event_id:
        query["event_id"] = event_id
    if since:
        query["created_at"] = {"$gte": since}
    rows = await db[CALLS].find(query, {"_id": 0}).sort("index", 1).to_list(1000)
    if not rows:
        return
    sem = asyncio.Semaphore(_DIAL_CONCURRENCY)

    async with httpx.AsyncClient(timeout=30.0) as client:

        async def one(row: Dict[str, Any]) -> None:
            async with sem:
                try:
                    await _enqueue_student(db, client, row)
                except Exception as exc:
                    logger.exception("Class reminder enqueue crashed | id=%s", row.get("id"))
                    await _set_status(db, row["id"], STATUS_FAILED, str(exc) or "Could not reach Vaanii")

        await asyncio.gather(*[one(row) for row in rows])


def _lead_payload(row: Dict[str, Any], campaign_id: str) -> Dict[str, Any]:
    return {
        "campaign_id": campaign_id,
        "first_name": row["first_name"],
        "phone_e164": row["phone_e164"],
        "custom_fields": _custom_fields(row),
    }


def _custom_fields(row: Dict[str, Any]) -> Dict[str, Any]:
    fields = {
        # The reminder agent's script reads {{Student_Name}}; Vaanii variables are case-sensitive.
        "Student_Name": row.get("student_name") or row["first_name"],
        "class_time": row.get("class_time_label") or "",
        "koc_reminder_id": row["id"],
        "koc_event_id": row["event_id"],
    }
    if row.get("last_name"):
        fields["last_name"] = row["last_name"]
    if row.get("class_time"):
        fields["class_time_iso"] = row["class_time"].astimezone(IST).isoformat()
    return fields


async def _enqueue_student(db, client: httpx.AsyncClient, row: Dict[str, Any]) -> None:
    if not settings.class_reminders_enabled:
        await _set_status(db, row["id"], STATUS_FAILED, "Reminder campaign is not configured")
        return
    campaign_id = settings.VAANII_REMINDER_CAMPAIGN_ID
    payload = _lead_payload(row, campaign_id)

    response = await _request(client, "POST", "/api/v1/leads/create", json_body=payload)
    for attempt in range(1, _MAX_ENQUEUE_TRIES):
        if response.status_code not in _RETRYABLE_STATUS:
            break
        await asyncio.sleep(2 * attempt)
        response = await _request(client, "POST", "/api/v1/leads/create", json_body=payload)

    if response.status_code < 300:
        body = response.json() if response.content else {}
        await _mark_scheduled(db, row["id"], body, note="")
        return

    message = _error_message(response)
    if response.status_code == 400 and "already exists" in message.lower():
        await _reuse_active_lead(db, client, row, campaign_id, payload, message)
        return

    logger.warning(
        "Vaanii rejected class reminder lead | id=%s | status=%s | %s",
        row["id"],
        response.status_code,
        message,
    )
    await _set_status(db, row["id"], STATUS_FAILED, message or f"Vaanii returned {response.status_code}")


async def _reuse_active_lead(
    db,
    client: httpx.AsyncClient,
    row: Dict[str, Any],
    campaign_id: str,
    payload: Dict[str, Any],
    message: str,
) -> None:
    """The number already has an active lead on the reminder campaign. Refresh its details."""
    match = _LEAD_ID_IN_MESSAGE.search(message)
    lead_id = match.group(1) if match else ""
    if not lead_id:
        found = await find_lead_by_phone(client, campaign_id, row["phone_e164"])
        lead_id = str((found or {}).get("id") or "")
    if not lead_id:
        await _set_status(db, row["id"], STATUS_FAILED, message)
        return
    update = await _request(
        client,
        "PUT",
        f"/api/v1/leads/{lead_id}",
        json_body={"first_name": payload["first_name"], "custom_fields": payload["custom_fields"]},
    )
    if update.status_code >= 300:
        await _set_status(db, row["id"], STATUS_FAILED, _error_message(update) or message)
        return
    body = update.json() if update.content else {"id": lead_id}
    body.setdefault("id", lead_id)
    await _mark_scheduled(
        db,
        row["id"],
        body,
        note="This number already had an active reminder lead; its details were updated",
    )


async def _mark_scheduled(db, row_id: str, lead: Dict[str, Any], *, note: str) -> None:
    await db[CALLS].update_one(
        {"id": row_id},
        {
            "$set": {
                "status": STATUS_SCHEDULED,
                "error": "",
                "note": note,
                "vaanii_lead_id": str(lead.get("id") or ""),
                "vaanii_lead_status": str(lead.get("status") or ""),
                "next_scheduled_call": str(lead.get("next_scheduled_call") or ""),
                "updated_at": utc_now(),
            }
        },
    )


async def _set_status(db, row_id: str, status: str, error: str = "") -> None:
    await db[CALLS].update_one(
        {"id": row_id},
        {"$set": {"status": status, "error": error[:400], "updated_at": utc_now()}},
    )


def _status_from_attempt(attempt: Dict[str, Any]) -> str:
    status = attempt.get("status")
    if status == "completed":
        return STATUS_ANSWERED
    if status == "no-answer":
        return STATUS_NOT_ANSWERED
    if status == "failed":
        return STATUS_FAILED
    return STATUS_CALLING


def _attempt_from_call(call: Dict[str, Any]) -> Dict[str, Any]:
    internal = call_to_internal(call)
    summary = str(call.get("summary") or "").strip() or str(
        (internal.get("extracted_data") or {}).get("call_summary") or ""
    )
    try:
        attempt_number = int(call.get("call_attempt_number") or 0)
    except (TypeError, ValueError):
        attempt_number = 0
    return {
        "call_id": internal["id"],
        "attempt_number": attempt_number,
        "status": internal.get("status") or "",
        "outcome": str(call.get("outcome") or "").strip(),
        "duration": internal.get("duration") or 0,
        "summary": summary,
        "transcript": internal.get("transcript") or "",
        "recording_url": internal.get("recording_url") or "",
        "call_source": internal.get("call_source") or "",
        "created_at": internal.get("created_at") or utc_now(),
        "updated_at": utc_now(),
    }


async def is_reminder_call(db, payload: Dict[str, Any]) -> bool:
    if not settings.class_reminders_enabled:
        return False
    call = coerce_vaanii_call(payload)
    campaign_id = str(call.get("campaign_id") or "").strip()
    if campaign_id:
        return campaign_id == settings.VAANII_REMINDER_CAMPAIGN_ID
    lead_id = str(call.get("lead_id") or "").strip()
    return bool(lead_id) and bool(await db[CALLS].find_one({"vaanii_lead_id": lead_id}, {"_id": 1}))


async def _find_row_for_call(db, call_id: str, vaanii_lead_id: str, phone: str) -> Optional[Dict[str, Any]]:
    row = await db[CALLS].find_one({"attempts.call_id": call_id}, {"_id": 0, "id": 1})
    if row:
        return row
    if vaanii_lead_id:
        query: Dict[str, Any] = {"vaanii_lead_id": vaanii_lead_id}
    elif phone:
        query = {"phone_e164": phone, "status": {"$nin": [STATUS_REJECTED, STATUS_SKIPPED]}}
    else:
        return None
    return await db[CALLS].find_one(query, {"_id": 0, "id": 1}, sort=[("created_at", -1)])


async def record_call(db, payload: Dict[str, Any], *, warn_unmatched: bool = True) -> Optional[Dict[str, Any]]:
    """Store one Vaanii call from the reminder campaign as an attempt. Returns the updated row."""
    call = coerce_vaanii_call(payload)
    call_id = str(call.get("id") or "").strip()
    if not call_id:
        return None
    vaanii_lead_id = str(call.get("lead_id") or "").strip()
    phone = normalize_phone(call.get("lead_number"))
    row = await _find_row_for_call(db, call_id, vaanii_lead_id, phone)
    if not row:
        if warn_unmatched:
            logger.warning(
                "Reminder call has no matching student | call_id=%s | lead_id=%s", call_id, vaanii_lead_id
            )
        return None

    attempt = _attempt_from_call(call)
    replaced = await db[CALLS].update_one(
        {"id": row["id"], "attempts.call_id": call_id},
        {"$set": {"attempts.$": attempt}},
    )
    if not replaced.matched_count:
        await db[CALLS].update_one({"id": row["id"]}, {"$push": {"attempts": attempt}})

    doc = await db[CALLS].find_one({"id": row["id"]}, {"_id": 0, "attempts": 1})
    attempts = sorted(
        (doc or {}).get("attempts") or [],
        key=lambda a: (a.get("attempt_number") or 0, a.get("created_at") or utc_now()),
    )
    latest = attempts[-1] if attempts else attempt
    patch: Dict[str, Any] = {
        "status": _status_from_attempt(latest),
        "attempts_count": len(attempts),
        "last_call_at": latest.get("created_at"),
        "last_call_id": latest.get("call_id"),
        "error": "",
        "updated_at": utc_now(),
    }
    if vaanii_lead_id:
        patch["vaanii_lead_id"] = vaanii_lead_id
    return await db[CALLS].find_one_and_update(
        {"id": row["id"]},
        {"$set": patch},
        projection={"_id": 0},
        return_document=ReturnDocument.AFTER,
    )


async def sync_calls(db) -> Dict[str, int]:
    """Pull recent calls on the reminder campaign, for when a webhook was missed."""
    if not settings.class_reminders_enabled:
        raise RuntimeError("class_reminders_not_configured")
    stats = {"fetched": 0, "matched": 0}
    max_pages = max(1, int(settings.VAANII_SYNC_MAX_PAGES or 5))
    async with httpx.AsyncClient(timeout=40.0) as client:
        page, total_pages = 1, 1
        while page <= total_pages and page <= max_pages:
            body = await list_calls_page(
                client,
                campaign_id=settings.VAANII_REMINDER_CAMPAIGN_ID,
                page=page,
                per_page=100,
            )
            calls = body.get("calls") if isinstance(body.get("calls"), list) else []
            try:
                total_pages = int(body.get("total_pages") or 1)
            except (TypeError, ValueError):
                total_pages = 1
            if not calls:
                break
            stats["fetched"] += len(calls)
            for call in calls:
                if isinstance(call, dict) and await record_call(db, call, warn_unmatched=False):
                    stats["matched"] += 1
            page += 1
    return stats

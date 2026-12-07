"""Vaanii Voice AI client.

Docs: https://www.vaanii.ai/docs
Base URL: https://api.vaanii.ai
Auth: X-API-Key

Outbound dials create a lead, then POST /api/v1/calls/make.
Recordings, transcripts, and outcomes are read back from
GET /api/v1/calls/history and GET /api/v1/calls/{call_id}.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ..core.config import settings
from ..core.time_utils import utc_now
from .bolna_push import (
    display_name_for_lead,
    e164_phone,
    extract_bolna_error_message,
    record_outbound_call_placeholder,
    ten_digit_phone,
)

logger = logging.getLogger(__name__)

_ATTENDING_INTEREST = {
    "interested",
    "high",
    "hot",
    "yes",
    "attending",
    "demo booked",
    "booked",
    "qualified",
    "positive",
}
_NOT_ATTENDING_INTEREST = {
    "not interested",
    "not_interested",
    "low",
    "no",
    "not attending",
    "cold",
    "dnc",
    "negative",
    "uninterested",
}


def vaanii_base_url() -> str:
    return (settings.VAANII_BASE_URL or "https://api.vaanii.ai").rstrip("/")


def vaanii_headers() -> Dict[str, str]:
    return {
        "X-API-Key": settings.VAANII_API_KEY,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def configured_campaigns() -> List[Dict[str, str]]:
    """Campaigns this workspace can dial and sync.

    VAANII_CAMPAIGN_ID is the default. VAANII_CAMPAIGNS adds more as
    ``uuid|Display Name`` pairs separated by commas.
    """
    rows: List[Dict[str, str]] = []
    seen = set()

    def add(campaign_id: str, name: str) -> None:
        cid = (campaign_id or "").strip()
        if not cid or cid in seen:
            return
        seen.add(cid)
        rows.append(
            {
                "id": cid,
                "name": (name or "").strip() or "Kingdom of Chess",
                "status": "active",
                "provider": "vaanii",
            }
        )

    add(settings.VAANII_CAMPAIGN_ID, settings.VAANII_CAMPAIGN_NAME or settings.BRAND_NAME)
    raw = os.environ.get("VAANII_CAMPAIGNS", "") or settings.VAANII_CAMPAIGNS
    for part in str(raw or "").replace("\n", ",").split(","):
        piece = part.strip()
        if not piece:
            continue
        if "|" in piece:
            cid, name = piece.split("|", 1)
            add(cid, name)
        else:
            add(piece, settings.BRAND_NAME)
    return rows


def is_allowed_campaign_id(campaign_id: str) -> bool:
    cid = (campaign_id or "").strip()
    return bool(cid) and cid in {row["id"] for row in configured_campaigns()}


def display_name_for_campaign(campaign_id: str) -> str:
    cid = (campaign_id or "").strip()
    for row in configured_campaigns():
        if row["id"] == cid:
            return row["name"]
    return cid


def resolve_campaign_id(agent_id: Optional[str] = None) -> str:
    requested = (agent_id or "").strip()
    if requested and is_allowed_campaign_id(requested):
        return requested
    return (settings.VAANII_CAMPAIGN_ID or "").strip()


def _first_name(lead: Dict[str, Any]) -> str:
    name = display_name_for_lead(lead)
    token = (name.split() or ["Parent"])[0].strip()
    if token.lower() in {"unknown", "test", "parent"} and name.lower().startswith("test"):
        return "Parent"
    if not token or token.lower() == "unknown":
        return "Parent"
    return token[:80]


def _custom_fields(lead: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    local_id = str(lead.get("id") or "").strip()
    if local_id:
        out["crm_lead_id"] = local_id
    for key in (
        "project",
        "city",
        "child_name",
        "child_age",
        "course",
        "email",
        "source",
        "notes",
        "program",
    ):
        val = lead.get(key)
        if val in (None, ""):
            continue
        if isinstance(val, (str, int, float, bool)):
            out[key] = val
        else:
            out[key] = str(val)[:200]
    return out


def _error_message(response: Optional[httpx.Response]) -> str:
    message = extract_bolna_error_message(response)
    if message:
        return message
    if response is None:
        return ""
    try:
        body = response.json()
    except Exception:
        return (response.text or "").strip()[:300]
    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, list) and detail:
            first = detail[0]
            if isinstance(first, dict) and first.get("msg"):
                return str(first["msg"])[:400]
            return str(first)[:400]
        if isinstance(detail, str):
            return detail[:400]
    return (response.text or "").strip()[:300]


def _unwrap_call(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    for key in ("call", "data", "result"):
        inner = payload.get(key)
        if isinstance(inner, dict) and (
            inner.get("id") or inner.get("call_id") or inner.get("audio_url") or inner.get("lead_number")
        ):
            return inner
    return payload


def parse_vaanii_datetime(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


_FINISHED_EVENTS = {
    "call.completed",
    "call.ended",
    "call.analysed",
    "call.analyzed",
}
_FAILED_EVENTS = {"call.failed", "call.no_answer"}


def lifecycle_status(call: Dict[str, Any]) -> str:
    event = str(call.get("event") or "").strip().lower()
    status = str(call.get("status") or "").strip().lower().replace("_", "-")
    outcome = str(call.get("outcome") or "").strip().lower()
    if outcome == "no_answer" or event == "call.no_answer":
        return "no-answer"
    if outcome == "failed" or status == "failed" or event == "call.failed":
        return "failed"
    if event in _FINISHED_EVENTS or status == "completed" or outcome == "answered":
        return "completed"
    if status in {"in-progress"} or event in {"call.started", "call.ringing", "call.answered"}:
        return "in-progress"
    if status in {"pending", "ready", "queued"}:
        return "queued"
    return status or "queued"


_CALL_OUTCOME_LABELS = {
    "follow_up": "Follow Up",
    "callback_requested": "Callback Requested",
    "not_interested": "Not Interested",
    "no_meaningful_engagement": "No Engagement",
    "successful": "Demo Booked",
    "interested": "Interested",
    "no_answer": "No Answer",
    "failed": "Failed",
    "unclear": "Unclear",
}


def _insights(call: Dict[str, Any]) -> Dict[str, Any]:
    insights = call.get("ai_insights") if isinstance(call.get("ai_insights"), dict) else {}
    if insights:
        return insights
    analysis = call.get("ai_analysis") if isinstance(call.get("ai_analysis"), dict) else {}
    return analysis


def disposition_from_call(call: Dict[str, Any]) -> str:
    insights = _insights(call)
    custom = insights.get("custom_extraction_fields") if isinstance(insights.get("custom_extraction_fields"), dict) else {}
    demo = str(custom.get("demo_class") or "").strip()
    if demo and demo.lower() not in {"none", "null"}:
        return "Demo Booked"

    outcome_label = str(insights.get("call_outcome") or "").strip().lower()
    if outcome_label in _CALL_OUTCOME_LABELS:
        return _CALL_OUTCOME_LABELS[outcome_label]

    level = str((insights or {}).get("interest_level") or "").strip().lower()
    if level in _ATTENDING_INTEREST or level == "interested":
        return "Interested"
    if level in _NOT_ATTENDING_INTEREST or level in {"not_interested", "not interested"}:
        return "Not Interested"
    if level == "unclear":
        return "Unclear"

    extracted = call.get("extracted_data") or call.get("extractions") or call.get("extraction")
    if extracted:
        from ..utils.bolna_disposition import extract_bolna_disposition

        label = extract_bolna_disposition(extracted)
        if label and label not in {"Attending", "Not Attending"}:
            return label

    outcome = str(call.get("outcome") or "").strip().lower()
    if outcome == "no_answer":
        return "No Answer"
    if outcome == "failed":
        return "Failed"
    return ""


def call_to_internal(call: Dict[str, Any], *, local_lead_id: str = "") -> Dict[str, Any]:
    """Map a Vaanii Call Object onto the dashboard call_history shape."""
    raw = coerce_vaanii_call(call)
    call_id = str(raw.get("id") or raw.get("call_id") or "").strip()
    phone = str(raw.get("lead_number") or raw.get("phone_e164") or raw.get("phone_number") or "").strip()
    digits = "".join(c for c in phone if c.isdigit())[-10:]
    insights = _insights(raw)
    summary = str(raw.get("summary") or (insights or {}).get("summary") or "").strip()
    transcript = raw.get("transcript") or ""
    if transcript is None:
        transcript = ""
    recording = str(raw.get("audio_url") or raw.get("recording_url") or "").strip()
    if recording.lower() == "null":
        recording = ""
    audio_path = ""
    if recording and not recording.startswith(("http://", "https://")) and call_id:
        audio_path = recording
        recording = f"/api/call-history/audio/{call_id}"
    campaign_id = str(raw.get("campaign_id") or "").strip()
    vaanii_lead_id = str(raw.get("lead_id") or "").strip()
    try:
        duration = int(raw.get("duration_seconds") or raw.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0
    status = lifecycle_status(raw)
    disposition = disposition_from_call(raw)
    extracted: Dict[str, Any] = {}
    if summary:
        extracted["call_summary"] = summary
    if insights:
        extracted["ai_insights"] = insights
    name = str(raw.get("lead_name") or "").strip()
    created = parse_vaanii_datetime(raw.get("created_at"))
    doc: Dict[str, Any] = {
        "id": call_id,
        "call_sid": call_id,
        "customer_name": name,
        "phone": phone,
        "mobile_digits": digits,
        "status": status,
        "futwork_status": status,
        "duration": duration,
        "agent_id": campaign_id,
        "campaign_id": campaign_id,
        "campaign": display_name_for_campaign(campaign_id),
        "direction": str(raw.get("direction") or "outbound").strip() or "outbound",
        "provider": "vaanii",
        "call_source": str(raw.get("call_source") or "").strip(),
        "vaanii_lead_id": vaanii_lead_id,
        "hangup_by": "bot",
    }
    if local_lead_id:
        doc["lead_id"] = local_lead_id
    if recording:
        doc["recording_url"] = recording
    if audio_path:
        doc["vaanii_audio_path"] = audio_path
    if transcript:
        doc["transcript"] = transcript
    if disposition:
        doc["disposition"] = disposition
    if extracted:
        doc["extracted_data"] = extracted
    if created:
        doc["created_at"] = created
    return doc


def coerce_vaanii_call(payload: Any) -> Dict[str, Any]:
    """Turn a Call Object or a Vaanii event envelope into one call dict.

    Event payloads use call_id, phone_number, recording_url, and ai_analysis.
    Finished events often still say status=in_progress; the event name is the
    lifecycle.
    """
    if not isinstance(payload, dict):
        return {}
    event = str(payload.get("event") or "").strip().lower()
    call = _unwrap_call(payload)
    if call is not payload and not event:
        return call
    shaped = dict(call or payload)
    if event:
        shaped["event"] = event
    if not shaped.get("id"):
        shaped["id"] = str(shaped.get("call_id") or "").strip()
    if not shaped.get("lead_number"):
        shaped["lead_number"] = str(shaped.get("phone_number") or shaped.get("phone_e164") or "").strip()
    if not shaped.get("audio_url") and shaped.get("recording_url"):
        shaped["audio_url"] = shaped.get("recording_url")
    if not isinstance(shaped.get("ai_insights"), dict) and isinstance(shaped.get("ai_analysis"), dict):
        shaped["ai_insights"] = shaped["ai_analysis"]
    return shaped


def merge_vaanii_event(event: Dict[str, Any], fetched: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Keep event-only fields when a fetched Call Object is still behind the webhook."""
    base = coerce_vaanii_call(fetched) if isinstance(fetched, dict) else {}
    incoming = coerce_vaanii_call(event)
    if not base:
        return incoming
    merged = dict(base)
    event_name = str(incoming.get("event") or "").strip().lower()
    if event_name:
        merged["event"] = event_name
    for key in (
        "id",
        "lead_id",
        "campaign_id",
        "lead_name",
        "lead_number",
        "phone_number",
        "transcript",
        "audio_url",
        "recording_url",
        "duration_seconds",
        "ai_insights",
        "ai_analysis",
        "summary",
    ):
        if incoming.get(key) and not merged.get(key):
            merged[key] = incoming[key]
    if event_name in _FINISHED_EVENTS | _FAILED_EVENTS:
        merged["event"] = event_name
        merged["status"] = lifecycle_status(merged)
    return merged


def normalize_vaanii_payload(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Map a Vaanii post-call webhook (a Call Object, or a wrapper) onto the ingest schema."""
    call = coerce_vaanii_call(raw)
    internal = call_to_internal(call)
    extracted = internal.get("extracted_data")
    return {
        "callSid": internal.get("id") or "",
        "leadId": str(call.get("lead_id") or "").strip(),
        "campaignId": internal.get("campaign_id") or settings.VAANII_CAMPAIGN_ID,
        "agentId": internal.get("agent_id") or "",
        "status": internal.get("status") or "",
        "transcript": internal.get("transcript") or "",
        "disposition": internal.get("disposition") or "",
        "extractedData": extracted,
        "telephonyData": {
            "duration": internal.get("duration") or 0,
            "recordingUrl": internal.get("recording_url") or "",
            "toNumber": internal.get("phone") or "",
            "fromNumber": "",
            "provider": "vaanii",
            "providerCallId": internal.get("id") or "",
        },
        "contextDetails": {
            "recipientPhoneNumber": internal.get("phone") or "",
            "recipientData": {
                "customer_name": internal.get("customer_name") or "",
                "lead_id": str(
                    ((call.get("custom_fields") or {}) if isinstance(call.get("custom_fields"), dict) else {}).get(
                        "crm_lead_id"
                    )
                    or ""
                ).strip(),
            },
        },
    }


async def _request(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Dict[str, Any]] = None,
) -> httpx.Response:
    url = f"{vaanii_base_url()}{path}"
    response = await client.request(
        method,
        url,
        headers=vaanii_headers(),
        params=params,
        json=json_body,
    )
    return response


async def get_call(client: httpx.AsyncClient, call_id: str) -> Optional[Dict[str, Any]]:
    cid = (call_id or "").strip()
    if not cid:
        return None
    response = await _request(client, "GET", f"/api/v1/calls/{cid}")
    if response.status_code == 404:
        return None
    response.raise_for_status()
    body = response.json()
    return body if isinstance(body, dict) else None


async def list_calls_page(
    client: httpx.AsyncClient,
    *,
    campaign_id: str,
    page: int,
    per_page: int = 100,
    lead_id: str = "",
) -> Dict[str, Any]:
    params: Dict[str, Any] = {
        "campaign_id": campaign_id,
        "page": page,
        "per_page": per_page,
    }
    if lead_id:
        params["lead_id"] = lead_id
    response = await _request(client, "GET", "/api/v1/calls/history", params=params)
    response.raise_for_status()
    body = response.json()
    return body if isinstance(body, dict) else {"calls": []}


async def find_lead_by_phone(
    client: httpx.AsyncClient,
    campaign_id: str,
    phone_e164: str,
) -> Optional[Dict[str, Any]]:
    digits = "".join(c for c in phone_e164 if c.isdigit())
    needle = digits[-10:] if len(digits) >= 10 else digits
    if not needle:
        return None
    response = await _request(
        client,
        "GET",
        "/api/v1/leads/list",
        params={
            "campaign_id": campaign_id,
            "search": needle,
            "page": 1,
            "per_page": 20,
        },
    )
    if response.status_code >= 400:
        return None
    body = response.json()
    leads = body.get("leads") if isinstance(body, dict) else None
    if not isinstance(leads, list):
        return None
    for lead in leads:
        if not isinstance(lead, dict):
            continue
        got = "".join(c for c in str(lead.get("phone_e164") or "") if c.isdigit())
        if got.endswith(needle):
            return lead
    return None


def _scheduled_at_iso(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    for fmt in ("%d-%m-%Y %H:%M", "%d-%m-%Y %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            parsed = datetime.strptime(text, fmt).replace(tzinfo=ZoneInfo("Asia/Kolkata"))
            return parsed.isoformat()
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    return parsed.isoformat()


async def create_lead(
    client: httpx.AsyncClient,
    *,
    campaign_id: str,
    lead: Dict[str, Any],
    phone_e164: str,
) -> Dict[str, Any]:
    payload = {
        "campaign_id": campaign_id,
        "first_name": _first_name(lead),
        "phone_e164": phone_e164,
        "country_code": str(lead.get("country_code") or "IN").strip() or "IN",
        "custom_fields": _custom_fields(lead),
    }
    scheduled_at = _scheduled_at_iso(lead.get("schedule_call_time"))
    if scheduled_at:
        payload["schedule_mode"] = "scheduled"
        payload["scheduled_at"] = scheduled_at
    response = await _request(client, "POST", "/api/v1/leads/create", json_body=payload)
    if response.status_code == 400:
        message = _error_message(response).lower()
        if "already exists" in message or "duplicate" in message:
            found = await find_lead_by_phone(client, campaign_id, phone_e164)
            if found:
                return found
        raise httpx.HTTPStatusError(message or "create lead failed", request=response.request, response=response)
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict) or not body.get("id"):
        raise ValueError("Vaanii did not return a lead id")
    return body


async def ensure_vaanii_lead(
    client: httpx.AsyncClient,
    lead: Dict[str, Any],
    campaign_id: str,
    phone_e164: str,
) -> str:
    stored = str(lead.get("vaanii_lead_id") or lead.get("futwork_lead_id") or "").strip()
    stored_campaign = str(lead.get("vaanii_campaign_id") or "").strip()
    if stored and (not stored_campaign or stored_campaign == campaign_id):
        return stored
    found = await find_lead_by_phone(client, campaign_id, phone_e164)
    if found and found.get("id"):
        return str(found["id"])
    created = await create_lead(client, campaign_id=campaign_id, lead=lead, phone_e164=phone_e164)
    return str(created.get("id") or "")


async def make_call(client: httpx.AsyncClient, vaanii_lead_id: str) -> Dict[str, Any]:
    response = await _request(
        client,
        "POST",
        "/api/v1/calls/make",
        json_body={"lead_id": vaanii_lead_id},
    )
    if response.status_code >= 400:
        raise httpx.HTTPStatusError(
            _error_message(response) or "make call failed",
            request=response.request,
            response=response,
        )
    body = response.json()
    return body if isinstance(body, dict) else {}


async def post_one_lead_to_vaanii(
    http_client: httpx.AsyncClient,
    db,
    lead: Dict[str, Any],
    *,
    campaign_id: Optional[str] = None,
    agent_id: Optional[str] = None,
) -> Tuple[bool, Optional[str], str]:
    """Create the Vaanii lead if needed, dial it, and record a live call row.

    Returns (success, call_id or None, error message).
    """
    from .lead_service import LeadService

    ls = LeadService(db)
    phone10 = ten_digit_phone(lead)
    recipient = e164_phone(lead)
    if len(phone10) != 10 or not recipient:
        return False, None, "Invalid phone number"

    remote_campaign = resolve_campaign_id(agent_id)
    if not remote_campaign:
        return False, None, "No Vaanii campaign configured"

    try:
        vaanii_lead_id = await ensure_vaanii_lead(http_client, lead, remote_campaign, recipient)
        if not vaanii_lead_id:
            return False, None, "Vaanii did not return a lead id"
        await db.leads.update_one(
            {"mobile_digits": phone10},
            {
                "$set": {
                    "vaanii_lead_id": vaanii_lead_id,
                    "vaanii_campaign_id": remote_campaign,
                    "updated_at": utc_now(),
                }
            },
        )
        if _scheduled_at_iso(lead.get("schedule_call_time")):
            await ls.apply_lead_futwork_sync(
                mobile_digits=phone10,
                status="pushed",
                futwork_lead_id=vaanii_lead_id,
                campaign_id=campaign_id,
            )
            return True, None, ""
        body = await make_call(http_client, vaanii_lead_id)
        call_id = str(body.get("call_id") or body.get("id") or "").strip()
        await ls.apply_lead_futwork_sync(
            mobile_digits=phone10,
            status="pushed",
            futwork_lead_id=vaanii_lead_id,
            campaign_id=campaign_id,
        )
        await db.leads.update_one(
            {"mobile_digits": phone10},
            {
                "$set": {
                    "vaanii_lead_id": vaanii_lead_id,
                    "vaanii_campaign_id": remote_campaign,
                    "updated_at": utc_now(),
                }
            },
        )
        if call_id:
            await record_outbound_call_placeholder(
                db,
                lead,
                execution_id=call_id,
                agent_id=remote_campaign,
                campaign_id=campaign_id or remote_campaign,
            )
            await db.call_history.update_one(
                {"id": call_id},
                {
                    "$set": {
                        "provider": "vaanii",
                        "vaanii_lead_id": vaanii_lead_id,
                        "agent_id": remote_campaign,
                        "campaign": display_name_for_campaign(remote_campaign),
                    }
                },
            )
        return True, call_id or None, ""
    except httpx.HTTPStatusError as exc:
        err = _error_message(exc.response) or "Vaanii rejected the call"
        logger.error("Vaanii dial failed for %s: %s", phone10, err)
        await ls.apply_lead_futwork_sync(
            mobile_digits=phone10,
            status="failed",
            campaign_id=campaign_id,
        )
        return False, None, err
    except Exception as exc:
        logger.exception("Vaanii dial failed for %s", phone10)
        await ls.apply_lead_futwork_sync(
            mobile_digits=phone10,
            status="failed",
            campaign_id=campaign_id,
        )
        return False, None, str(exc) or "Could not reach Vaanii"


async def _match_local_lead(db, *, vaanii_lead_id: str, mobile_digits: str) -> Optional[Dict[str, Any]]:
    clauses: List[Dict[str, Any]] = []
    if vaanii_lead_id:
        clauses.append({"vaanii_lead_id": vaanii_lead_id})
        clauses.append({"futwork_lead_id": vaanii_lead_id})
    if len(mobile_digits) == 10:
        clauses.append({"mobile_digits": mobile_digits})
    if not clauses:
        return None
    query: Dict[str, Any] = clauses[0] if len(clauses) == 1 else {"$or": clauses}
    return await db.leads.find_one(
        query,
        {
            "_id": 0,
            "id": 1,
            "full_name": 1,
            "disposition": 1,
            "upload_batch_id": 1,
            "upload_batch_name": 1,
        },
    )


async def upsert_call_history(db, call: Dict[str, Any]) -> Dict[str, Any]:
    """Write one Vaanii call into call_history. Refreshes recording URLs."""
    from ..utils.bolna_disposition import call_match_quality

    internal = call_to_internal(call)
    call_id = str(internal.get("id") or "").strip()
    if not call_id:
        return {}
    existing = await db.call_history.find_one(
        {"id": call_id},
        {"_id": 0, "disposition": 1, "lead_id": 1, "customer_name": 1, "recording_url": 1, "transcript": 1},
    )
    local = await _match_local_lead(
        db,
        vaanii_lead_id=str(internal.get("vaanii_lead_id") or ""),
        mobile_digits=str(internal.get("mobile_digits") or ""),
    )
    if local and local.get("id"):
        internal["lead_id"] = str(local["id"])
        if local.get("upload_batch_id"):
            internal["upload_batch_id"] = local.get("upload_batch_id")
        if local.get("upload_batch_name"):
            internal["upload_batch_name"] = local.get("upload_batch_name")
        local_name = str(local.get("full_name") or "").strip()
        if local_name and local_name.lower() not in {"unknown", "test call"}:
            internal["customer_name"] = local_name
    elif existing and existing.get("lead_id"):
        internal["lead_id"] = existing["lead_id"]

    if existing and existing.get("disposition") and internal.get("disposition"):
        # Keep a disposition someone set in the dashboard.
        if str(existing.get("disposition")).strip() not in {
            "",
            "No Answer",
            "Failed",
            "Attending",
            "Not Attending",
        }:
            internal["disposition"] = existing.get("disposition")
    elif existing and existing.get("disposition") and not internal.get("disposition"):
        internal["disposition"] = existing.get("disposition")

    created = internal.pop("created_at", None)
    internal["listen_quality"] = call_match_quality(internal)
    internal["updated_at"] = utc_now()
    insert_doc = {"created_at": created or utc_now()}
    await db.call_history.update_one(
        {"id": call_id},
        {"$set": internal, "$setOnInsert": insert_doc},
        upsert=True,
    )

    lead_id = str(internal.get("lead_id") or "").strip()
    if lead_id:
        lead_set: Dict[str, Any] = {"updated_at": utc_now()}
        if internal.get("vaanii_lead_id"):
            lead_set["vaanii_lead_id"] = internal["vaanii_lead_id"]
            lead_set["futwork_lead_id"] = internal["vaanii_lead_id"]
        if internal.get("recording_url"):
            lead_set["last_recording_url"] = internal["recording_url"]
        if internal.get("transcript"):
            lead_set["transcript"] = internal["transcript"]
        if internal.get("duration"):
            lead_set["last_call_duration"] = internal["duration"]
        if internal.get("disposition") and not (local or {}).get("disposition"):
            lead_set["disposition"] = internal["disposition"]
        if internal.get("status") in {"completed", "no-answer", "failed"}:
            lead_set["last_call_status"] = internal["status"]
            lead_set["last_call_status_raw"] = internal["status"]
            lead_set["futwork_sync_status"] = "pushed"
        await db.leads.update_one({"id": lead_id}, {"$set": lead_set})
    return internal


async def refresh_call(db, call_id: str) -> Optional[Dict[str, Any]]:
    """Fetch one call from Vaanii (recording + transcript) and store it."""
    if not settings.vaanii_enabled:
        return None
    async with httpx.AsyncClient(timeout=30.0) as client:
        call = await get_call(client, call_id)
    if not call:
        return None
    return await upsert_call_history(db, call)


async def sync_calls(db, *, campaign_id: str = "") -> Dict[str, int]:
    """Pull call history for configured campaigns, including recordings and transcripts."""
    if not settings.vaanii_enabled:
        raise RuntimeError("vaanii_not_configured")

    targets = [campaign_id] if campaign_id and is_allowed_campaign_id(campaign_id) else [
        row["id"] for row in configured_campaigns()
    ]
    max_pages = max(1, int(settings.VAANII_SYNC_MAX_PAGES or 5))
    details_left = max(0, int(settings.VAANII_SYNC_DETAIL_LIMIT or 40))
    stats = {
        "campaigns": 0,
        "fetched": 0,
        "upserted": 0,
        "with_recording": 0,
        "with_transcript": 0,
        "details_fetched": 0,
    }

    async with httpx.AsyncClient(timeout=40.0) as client:
        for cid in targets:
            stats["campaigns"] += 1
            page = 1
            total_pages = 1
            while page <= total_pages and page <= max_pages:
                body = await list_calls_page(client, campaign_id=cid, page=page, per_page=100)
                calls = body.get("calls") if isinstance(body.get("calls"), list) else []
                try:
                    total_pages = int(body.get("total_pages") or 1)
                except (TypeError, ValueError):
                    total_pages = 1
                stats["fetched"] += len(calls)
                ids = [str(c.get("id") or "") for c in calls if isinstance(c, dict) and c.get("id")]
                existing: Dict[str, Dict[str, Any]] = {}
                if ids:
                    cursor = db.call_history.find(
                        {"id": {"$in": ids}},
                        {"_id": 0, "id": 1, "recording_url": 1, "transcript": 1},
                    )
                    async for row in cursor:
                        existing[str(row.get("id"))] = row

                need_detail: List[Dict[str, Any]] = []
                ready: List[Dict[str, Any]] = []
                for call in calls:
                    if not isinstance(call, dict) or not call.get("id"):
                        continue
                    prev = existing.get(str(call.get("id"))) or {}
                    has_recording = bool(str(call.get("audio_url") or "").strip()) and str(call.get("audio_url")) != "null"
                    has_transcript = bool(str(call.get("transcript") or "").strip())
                    stored_ok = bool(prev.get("recording_url")) and bool(prev.get("transcript"))
                    status = str(call.get("status") or "").lower()
                    if (
                        details_left > 0
                        and len(need_detail) < details_left
                        and not stored_ok
                        and status in {"completed", ""}
                        and (not has_recording or not has_transcript)
                    ):
                        need_detail.append(call)
                    else:
                        ready.append(call)

                if need_detail:
                    sem = asyncio.Semaphore(8)

                    async def _one(item: Dict[str, Any]) -> Dict[str, Any]:
                        async with sem:
                            try:
                                full = await get_call(client, str(item.get("id") or ""))
                                if full:
                                    stats["details_fetched"] += 1
                                    return full
                            except Exception:
                                logger.exception("Vaanii get call failed | id=%s", item.get("id"))
                            return item

                    detailed = await asyncio.gather(*[_one(item) for item in need_detail])
                    ready.extend(detailed)
                    details_left = max(0, details_left - len(need_detail))

                for call in ready:
                    saved = await upsert_call_history(db, call)
                    if saved:
                        stats["upserted"] += 1
                        if saved.get("recording_url"):
                            stats["with_recording"] += 1
                        if saved.get("transcript"):
                            stats["with_transcript"] += 1
                if not calls:
                    break
                page += 1
    return stats


async def register_webhook(webhook_url: str) -> None:
    """Point each configured campaign at this app's post-call webhook."""
    url = (webhook_url or "").strip()
    if not url or not settings.vaanii_enabled:
        return
    campaign_ids = [row["id"] for row in configured_campaigns()]
    if settings.class_reminders_enabled:
        campaign_ids.append(settings.VAANII_REMINDER_CAMPAIGN_ID)
    async with httpx.AsyncClient(timeout=20.0) as client:
        for campaign_id in campaign_ids:
            response = await _request(
                client,
                "PATCH",
                f"/api/v1/campaigns/{campaign_id}/webhook",
                json_body={"webhook_url": url},
            )
            if response.status_code >= 400:
                logger.warning(
                    "Could not set Vaanii webhook | campaign=%s | status=%s | body=%s",
                    campaign_id,
                    response.status_code,
                    response.text[:300],
                )
            else:
                logger.info("Vaanii webhook set | campaign=%s | url=%s", campaign_id, url)


async def open_call_audio(call_id: str) -> Tuple[str, Any]:
    """Stream a Vaanii recording. audio_url is a private storage path, not a public file."""
    cid = (call_id or "").strip()
    if not cid or not settings.vaanii_enabled:
        raise RuntimeError("vaanii_audio_unavailable")
    client = httpx.AsyncClient(timeout=None, follow_redirects=True)
    try:
        response = await client.send(
            client.build_request(
                "GET",
                f"{vaanii_base_url()}/api/v1/calls/{cid}/audio",
                headers=vaanii_headers(),
            ),
            stream=True,
        )
    except Exception:
        await client.aclose()
        raise
    if response.status_code >= 400:
        await response.aclose()
        await client.aclose()
        raise RuntimeError(f"vaanii_audio_{response.status_code}")
    media = response.headers.get("content-type") or "audio/wav"

    async def chunks():
        try:
            async for chunk in response.aiter_bytes(64 * 1024):
                yield chunk
        finally:
            await response.aclose()
            await client.aclose()

    return media, chunks()


async def list_calling_agents() -> List[Dict[str, str]]:
    """Agent picker rows. Vaanii campaigns when that provider is configured."""
    if settings.vaanii_enabled:
        return configured_campaigns()
    from .bolna_agents import list_bolna_agents

    return await list_bolna_agents()

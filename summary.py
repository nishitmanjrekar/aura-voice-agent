import json
import re

from agent import MODEL_NAME, client

VALID_STATUSES = {"RESOLVED", "UNRESOLVED", "ESCALATED"}


def _fallback_summary(transcript: list, reason: str = "Summary unavailable.") -> dict:
    joined = " ".join(m.get("text", "") for m in (transcript or []))
    match = re.search(r"\bORD-\d+\b", joined, re.IGNORECASE)
    first_user = next((m.get("text", "").strip() for m in (transcript or []) if m.get("speaker") == "Customer"), "")
    return {
        "customer_intent": first_user[:120] if first_user else "Unknown",
        "order_id": match.group(0).upper() if match else None,
        "resolution_status": "UNRESOLVED",
        "call_summary": reason,
    }


def generate_call_summary(transcript: list) -> dict:
    if not transcript:
        return _fallback_summary(transcript, "No conversation turns recorded.")
    prompt = (
        "Summarise this electronics support conversation as JSON with keys customer_intent, "
        "order_id, resolution_status (RESOLVED, UNRESOLVED or ESCALATED), call_summary.\n"
        + json.dumps(transcript)
    )
    try:
        response = client().models.generate_content(
            model=MODEL_NAME, contents=prompt, config={"response_mime_type": "application/json"}
        )
        raw = json.loads(response.text)
        if not isinstance(raw, dict):
            return _fallback_summary(transcript)
        base = _fallback_summary(transcript)
        status = str(raw.get("resolution_status", "")).strip().upper()
        return {
            "customer_intent": str(raw.get("customer_intent") or base["customer_intent"]).strip(),
            "order_id": raw.get("order_id") if raw.get("order_id") not in ("", "None", "null") else base["order_id"],
            "resolution_status": status if status in VALID_STATUSES else "UNRESOLVED",
            "call_summary": str(raw.get("call_summary") or base["call_summary"]).strip(),
        }
    except Exception:
        return _fallback_summary(transcript)

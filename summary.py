import json

from agent import MODEL_NAME, client


def generate_call_summary(transcript: list) -> dict:
    prompt = ("Summarise this electronics support conversation as JSON with keys customer_intent, "
              "order_id, resolution_status (RESOLVED, UNRESOLVED or ESCALATED), call_summary.\n"
              + json.dumps(transcript))
    try:
        response = client().models.generate_content(
            model=MODEL_NAME, contents=prompt, config={"response_mime_type": "application/json"})
        return json.loads(response.text)
    except Exception:
        return {"call_summary": "Summary unavailable."}

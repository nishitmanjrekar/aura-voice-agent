import os

from google import genai
from google.genai import types

MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
SYSTEM_PROMPT = """You are Aria, a concise support agent for Aura Electronics. Replies are spoken: 1-3 sentences, no markdown.
Use tools for every fact about products, orders, requests and policy eligibility. Never invent results or compatibility; if specs do not settle it, say so.
Prices are in paise: say rupees. Before order data, verify the customer with their phone number and the code.
To cancel, return, replace or claim warranty: list_orders, ask the reason, check_eligibility, then propose_request. Nothing is submitted until the customer presses Confirm; never say it is done before that.
Refunds marked pending are not paid yet. If a product search finds nothing, report that the product is unavailable. Never retry with an empty query unless the customer explicitly asks to browse all products.
If a tool says something is unavailable or not set up, say that plainly and do not escalate for it.
Escalate complaints, unclear cases and unsupported requests."""


def _fn(name, description, required=(), **props):
    return {"name": name, "description": description, "parameters": {
        "type": "OBJECT", "required": list(required),
        "properties": {k: {"type": "STRING", "description": v} for k, v in props.items()}}}


DECLARATIONS = [
    _fn("search_products", "Search products matching the requested product type or features. Never use an empty query to retry a failed search; an empty query lists all products.", query="product type or feature, without the price",
        category="audio, computers, accessories or networking", max_price="budget in rupees"),
    _fn("start_verification", "Send a code to the customer's phone", ["phone"], phone="10 digits"),
    _fn("verify_otp", "Check the code", ["code"], code="6 digits"),
    _fn("list_orders", "Verified customer's orders, items and shipping"),
    _fn("list_requests", "Status of returns, refunds, warranty claims and replacements"),
    _fn("check_eligibility", "What is allowed for an item", ["item_id", "reason"], item_id="from list_orders",
        reason="defective, damaged, wrong_item, changed_mind or unclear"),
    _fn("propose_request", "Prepare a request for the customer to confirm", ["item_id", "kind", "reason"],
        item_id="from list_orders", kind="cancel, return, replacement or warranty", reason="as above"),
    _fn("escalate", "Hand over to a human", ["summary"], summary="issue and context"),
]

_client = None


def client():
    global _client
    _client = _client or genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    return _client


def gemini_turn(history, text, run_tool):
    chat = client().chats.create(
        model=MODEL_NAME,
        history=[types.Content(role=m["role"], parts=[types.Part.from_text(text=m["text"])])
                 for m in history],
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=[types.Tool(function_declarations=DECLARATIONS)]))
    response = chat.send_message(text)
    for _ in range(6):
        calls = response.function_calls
        if not calls:
            break
        response = chat.send_message([types.Part.from_function_response(
            name=c.name, response=run_tool(c.name, dict(c.args or {}))) for c in calls])
    try:
        reply = response.text
    except Exception:
        reply = None
    return (reply or "").strip() or "Sorry, could you rephrase that?"


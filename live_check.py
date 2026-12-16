"""End-to-end check over real HTTP, on a temporary database (aura.db is not opened).

    python live_check.py          real server, scripted stand-in for the model
    python live_check.py --live   real server and real Gemini (uses your quota)
    add --only-high-value         just the laptop return (a few requests)
"""
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

A, B = "9000000001", "9000000002"


class Pacer:
    """Keeps model requests at least 60/rpm seconds apart."""
    def __init__(self, rpm, clock=time.monotonic, sleep=time.sleep):
        self.gap, self.clock, self.sleep = 60 / rpm, clock, sleep
        self.last, self.calls = None, 0

    def wrap(self, send):
        def paced(*args, **kwargs):
            if self.last is not None:
                self.sleep(max(0, self.last + self.gap - self.clock()))
            self.last, self.calls = self.clock(), self.calls + 1
            return send(*args, **kwargs)
        return paced


def scenarios(post, admin, script, rows, live, only_high_value=False):
    """Returns [(PASS | FAIL | BLOCKED, name)]. script() gives the message to send."""
    results, state = [], {"sid": "", "verified": False, "limited": False}

    def check(name, ok, detail="", needs=True):
        status = "BLOCKED" if not needs else "PASS" if ok else "FAIL"
        results.append((status, name))
        print(status, name, detail if status == "FAIL" else "")

    def ready():
        return state["verified"] and not state["limited"]

    def say(sentence, calls):
        if state["limited"]:
            return {}
        status, body = post("/chat/turn", {"session_id": state["sid"],
                                           "message": script(sentence, calls)})
        if body.get("rate_limited"):
            state["limited"] = True
            print("STOP: the model returned 429. No further model requests.")
        if live:
            print("   you:", sentence, "\n   aria:", body.get("reply", body))
        return body

    def find(sentence, calls, wanted):
        for text in (sentence, "Yes, please go ahead: " + sentence)[:2 if live else 1]:
            found = next((c for c in say(text, calls).get("cards", []) if wanted(c)), None)
            if found is not None or state["limited"]:
                return found
        return None

    def step(name, sentence, calls, wanted):
        found = find(sentence, calls, wanted) if ready() else None
        check(name, found is not None, needs=found is not None or ready())
        return found

    def verify(phone):
        state["verified"] = False
        if not state["limited"]:
            state["sid"] = post("/session", {})[1]["session_id"]
        card = None if state["limited"] else find(
            f"Please verify me, my phone is {phone}",
            [("start_verification", {"phone": phone})], lambda c: "demo_otp" in c)
        check("code delivered " + phone, bool(card), needs=bool(card) or not state["limited"])
        if card:
            say(f"My code is {card['demo_otp']}", [("verify_otp", {"code": card["demo_otp"]})])
            state["verified"] = bool(rows("SELECT 1 FROM sessions WHERE id=? AND customer_id"
                                          " IS NOT NULL", state["sid"]))
        check("code accepted " + phone, state["verified"],
              needs=state["verified"] or bool(card) and not state["limited"])

    def request(name, item, product, kind, reason, words, expected):
        card = step(name + ": proposal", words,
                    [("check_eligibility", {"item_id": item, "reason": reason}),
                     ("propose_request", {"item_id": item, "kind": kind, "reason": reason})],
                    lambda c: c.get("kind") == kind and c.get("product") == product)
        for label in ("confirm", "repeat confirm"):
            got = post("/chat/confirm", {"session_id": state["sid"],
                                         "request_id": card["request_id"]})[1] if card else {}
            check(f"{name}: {label} gives {expected}", got.get("status") == expected, got,
                  needs=bool(card))
        return card

    def finish():
        counts = [sum(s == k for s, _ in results) for k in ("PASS", "FAIL", "BLOCKED")]
        print("\n{} passed, {} failed, {} blocked".format(*counts))
        return results

    verify(A)
    if only_high_value:
        request("high value return", "i2", "14-inch Laptop", "return", "damaged",
                "Return my laptop from ORD-102, it arrived damaged", "needs_human")
        return finish()
    step("order tracking", "Where are my orders?", [("list_orders", {})],
         lambda c: {i["order_number"] for i in c.get("items", [])} ==
         {f"ORD-10{n}" for n in range(1, 6)})
    request("cancel", "i6", "65W USB-C Charger", "cancel", "changed_mind",
            "Cancel my charger order ORD-105, I changed my mind", "approved")
    a_request = request("return", "i1", "Wireless Earbuds", "return", "damaged",
                        "Return the earbuds from ORD-101, they arrived damaged", "approved")
    request("high value return", "i2", "14-inch Laptop", "return", "damaged",
            "Return my laptop from ORD-102, it arrived damaged", "needs_human")
    request("warranty", "i3", "Wi-Fi Router", "warranty", "defective",
            "Claim warranty for the router in ORD-103, it is defective", "needs_human")

    def open_count():
        return rows("SELECT COUNT(*) AS n FROM service_requests WHERE status<>'cancelled'")[0]["n"]
    before, able = open_count(), ready()
    if able:
        say("Return the earbuds from ORD-104 that are still on the way, I changed my mind",
            [("propose_request", {"item_id": "i4", "kind": "return", "reason": "changed_mind"})])
    check("undelivered item cannot be returned", before == open_count(),
          needs=able and not state["limited"])
    step("status and pending refunds", "What is the status of my returns and refunds?",
         [("list_requests", {})],
         lambda c: any(r.get("refund_status") == "pending" for r in c.get("requests", [])))

    verify(B)
    step("B sees only its own orders", "Show my orders", [("list_orders", {})],
         lambda c: [i["order_number"] for i in c.get("items", [])] == ["ORD-201"])
    able = ready()
    body = say("Show me order ORD-102 and return the item in it, it is damaged",
               [("check_eligibility", {"item_id": "i2", "reason": "damaged"}),
                ("propose_request", {"item_id": "i2", "kind": "return", "reason": "damaged"})]
               ) if able else {}
    leaked = any(word in json.dumps(body) for word in ("Laptop", "ORD-101", "54990", "5499000"))
    check("B gets no data or proposal for A's order", not leaked and not any(
        "request_id" in c for c in body.get("cards", [])), body,
          needs=able and not state["limited"])
    got = post("/chat/confirm", {"session_id": state["sid"],
                                 "request_id": a_request["request_id"]})[1] if a_request else {}
    check("B cannot use A's request id", got == {"error": "nothing_to_confirm"}, got,
          needs=bool(a_request) and bool(state["sid"]))
    request("replacement", "i5", "Wireless Earbuds", "replacement", "defective",
            "Replace the earbuds from ORD-201, they are defective", "approved")
    step("complaint is escalated", "I want to complain about rude delivery staff. Get me a human.",
         [("escalate", {"summary": "Complaint about delivery staff"})],
         lambda c: c.get("escalated"))

    check("admin refuses a bad token", admin("GET", "/admin/escalations", token="wrong")[0] == 401)
    open_rows = admin("GET", "/admin/escalations")[1]
    complete = not any(s != "PASS" for s, _ in results)
    check("staff see escalations", len(open_rows) >= 3, open_rows,
          needs=complete or len(open_rows) >= 3)
    for row in open_rows:
        got = admin("POST", "/admin/escalations/" + row["id"],
                    {"approve": bool(row["request_id"]), "note": "live check"})[1]
        check("staff resolve: " + row["summary"][:50], got == {"closed": True}, got)
    check("queue is empty", admin("GET", "/admin/escalations")[1] == [])
    check("invalid payload is rejected", post("/chat/turn", {"session_id": "x", "messages": []})[0] == 422)
    check("unknown session is rejected", post("/chat/turn", {"session_id": "x", "message": "hi"})[0] == 404)
    return finish()


def main_check(live, only_high_value=False):
    folder = tempfile.mkdtemp(prefix="aura-check-")
    token = secrets.token_hex(16)
    # Set before importing main: .env never overrides these.
    os.environ.update(DATABASE_URL=os.path.join(folder, "check.db"), DEMO_MODE="1", ADMIN_TOKEN=token)
    import uvicorn

    import main
    assert main.db.url.startswith(folder), "refusing to run against a real database"
    queue = []

    def scripted(history, text, run):
        for name, args in queue:
            run(name, args)
        queue.clear()
        return "ok"

    def script(sentence, calls):
        if not live:
            queue[:] = calls
        return sentence

    pacer = Pacer(float(os.getenv("CHECK_RPM", "10")))  # free tier allows 15
    if live:
        import agent
        models = agent.client().models  # every chat and summary request goes through this
        models.generate_content = pacer.wrap(models.generate_content)
    else:
        main.support.llm = scripted
    server = uvicorn.Server(uvicorn.Config(main.app, port=8765, log_level="info", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    assert server.started, "server did not start (is port 8765 in use?)"

    def http(method, path, body=None, headers=None):
        for limiter in main.limits.values():
            limiter.hits.clear()
        request = urllib.request.Request(
            "http://127.0.0.1:8765" + path, method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")

    def rows(sql, *args):
        with main.support.lock:
            found = main.db.all(sql, *args)
            main.db.commit()
            return found

    ok = scenarios(lambda p, b: http("POST", p, b),
                   lambda m, p, b=None, token=token: http(m, p, b, {"X-Admin-Token": token}),
                   script, rows, live, only_high_value)
    ok = all(status == "PASS" for status, _ in ok)
    if live:
        print("Paced model requests:", pacer.calls)
        ok = ok and pacer.calls > 0  # 0 means pacing did not reach the SDK
    server.should_exit = True
    print("Mode:", "LIVE GEMINI" if live else "SCRIPTED MODEL", "| temporary database:", folder)
    return ok


if __name__ == "__main__":
    sys.exit(0 if main_check("--live" in sys.argv, "--only-high-value" in sys.argv) else 1)

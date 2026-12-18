# Aura Voice Agent

**Live Demo:** [https://aura-voice-agent-47wz.onrender.com/](https://aura-voice-agent-47wz.onrender.com/)  
**Staff Operations Desk:** [https://aura-voice-agent-47wz.onrender.com/admin](https://aura-voice-agent-47wz.onrender.com/admin)

AI-powered e-commerce customer support and operations platform built with **Python**, **FastAPI**, **Google Gemini API**, **SQLite / PostgreSQL**, and vanilla **HTML/CSS/JavaScript** with **Web Speech API** voice support.

## Try the Live Demo

- **Product Search & Compare:** Ask Aria for products (e.g., *"Show laptops under Rs 60,000"*) or browse the **Catalog & Compare** tab.
- **Order Tracking & Returns (Demo Accounts):** Use demo mobile number `9000000001` (Asha Rao, 5 orders) or `9000000002` (Ravi Shah, 1 order). Because `DEMO_MODE=1` is enabled on the public demo, the 6-digit OTP appears on screen.
- **Voice Mode:** Click **Start call** in Chrome or Edge to speak directly with Aria.
- *Note: Free-tier Render instances spin down after 15 minutes of inactivity, so the first load may take 30-60 seconds.*

## Overview

**Aura Voice Agent** connects two role-separated web applications over a single policy-enforced backend:

1. **Customer Application (`/`) - Aria**
   - Conversational shopping and support assistant via text or browser voice (`SpeechRecognition` + `speechSynthesis`).
   - Database-grounded product search, category/budget filtering, and side-by-side comparison (`GET /products`).
   - Mobile OTP verification with salted SHA-256 hashing, expiry, attempt lockouts, and strict per-customer data isolation.
   - Order tracking, cancellation, return/refund proposals, warranty claims, and two-step human confirmation (`POST /chat/confirm`).

2. **Staff Operations Desk (`/admin`)**
   - Role-based access control (`admin`, `manager`, `agent`) via constant-time token verification (`X-Admin-Token`).
   - Six operational modules: **Overview & Analytics**, **Escalations**, **Returns & Refunds**, **Orders**, **Customers**, and **Audit Logs**.
   - Human approval workflow for high-value requests (Rs 20,000 and above), warranty claims, and pending refund payouts.

## Architecture

```mermaid
flowchart LR
    U["Customer Web / Voice UI"] -->|"HTTP + JSON"| API["FastAPI Backend"]
    S["Staff Operations Desk"] -->|"X-Admin-Token"| API
    API --> AUTH["OTP Verification & RBAC"]
    API --> ORCH["Gemini Tool Orchestrator"]
    ORCH <-->|"Controlled Function Calls"| TOOLS["Order & Policy Tools"]
    TOOLS <--> DB[("SQLite / PostgreSQL")]
    API --> AUDIT["Audit Log"]
```

## AI Engineering & Security Controls

- **Zero Hallucinated Catalog or Order Data:** Aria retrieves all products, prices, stock, and order statuses from SQLite/PostgreSQL via declared backend tools.
- **Two-Step Execution Safety:** `confirm_request` is excluded from Gemini's `MODEL_TOOLS`. The model can only propose a request; state changes commit only when the customer explicitly clicks **Confirm Request**.
- **Deterministic Policy Engine (`store/policy.py`):** Evaluates IST calendar-day return windows, warranty periods, and high-value escalation thresholds outside the LLM.
- **Session & Auth Hardening:** 30-minute session TTL with stale session pruning, 3-attempt OTP lockouts, replay prevention, per-IP sliding-window rate limits (`TRUST_PROXY`-aware), failed admin login lockouts, and HTTP security headers (`CSP`, `X-Frame-Options`, `nosniff`, `Referrer-Policy`).

## Local Setup (Windows PowerShell)

```powershell
# 1. Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment variables (never commit .env)
Copy-Item .env.example .env
# Edit .env and set GEMINI_API_KEY, DEMO_MODE=1, and ADMIN_TOKEN (at least 16 characters)

# 4. Run the server
uvicorn main:app --reload --env-file .env
```

- **Customer UI:** `http://127.0.0.1:8000`
- **Staff Operations Desk:** `http://127.0.0.1:8000/admin`
- **Health Check:** `http://127.0.0.1:8000/health`

## Running Automated Tests

```powershell
# Python unit & integration test suites
python -m unittest discover -s tests -v

# End-to-end HTTP workflow verification (isolated temp SQLite DB)
python live_check.py

# Browser voice & card rendering checks (Node.js)
node tests/voice_test.js
```

## Free-Tier Cloud Deployment (Rs 0 / No Credit Card)

1. **PostgreSQL Database (Neon Free Tier)**
   - Create a free project on [Neon](https://neon.com) (no credit card required).
   - Copy the `postgresql://...?sslmode=require` connection string.

2. **Web Service (Render Free Tier)**
   - Push this repository to GitHub (`.env` and `aura.db` are excluded via `.gitignore`).
   - Create a new **Web Service** on [Render](https://render.com) using Python 3 (`pip install -r requirements.txt` and `uvicorn main:app --host 0.0.0.0 --port $PORT`).
   - Set environment variables in Render: `GEMINI_API_KEY`, `GEMINI_MODEL`, `DATABASE_URL` (your Neon URL), `ADMIN_TOKEN` (16+ chars), `DEMO_MODE=1`, and `TRUST_PROXY=1`.
   - On startup, `prepare()` automatically creates the PostgreSQL schema and seeds demo products/orders when `DEMO_MODE=1`.

## Known Limitations

- **Demo OTP Delivery:** No paid SMS gateway is wired in; `DEMO_MODE=1` displays the 6-digit verification code on screen for demonstration purposes.
- **Browser Voice Support:** Voice recognition uses the browser Web Speech API (`SpeechRecognition`), which works best in Chromium-based browsers (Chrome, Edge) over HTTPS or `localhost`.
- **Free-Tier Cold Starts:** Render free web services spin down after 15 minutes of inactivity and Neon free compute scales to zero after 5 minutes of inactivity.

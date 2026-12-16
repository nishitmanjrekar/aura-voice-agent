# Aura Electronics v6

Voice and text customer support for a demo electronics store: FastAPI, Gemini, SQLite (PostgreSQL supported in code).

## Setup (Windows PowerShell)
Needs Python 3.12 or 3.13. Run from the extracted folder.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

## Configure `.env`
Never commit or share this file.

| Variable | Value |
|---|---|
| GEMINI_API_KEY | your own key from Google AI Studio |
| GEMINI_MODEL | keep the default unless you need another |
| DATABASE_URL | `aura.db`, or a `postgresql://` URL |
| DEMO_MODE | `1` for local demo data and on-screen codes; `0` anywhere public |
| ADMIN_TOKEN | random, 16+ characters; empty disables the staff API |

Generate a token: `[guid]::NewGuid().ToString('N')`

A variable already set in your shell overrides `.env`.

## Run
```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app
```
Open http://127.0.0.1:8000 in Chrome or Edge; staff page: http://127.0.0.1:8000/admin. Demo phones: 9000000001 and 9000000002.

## Test
```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
.\.venv\Scripts\python.exe live_check.py
node tests\voice_test.js   # optional, needs Node.js
```
`live_check.py` uses a temporary database and no Gemini quota. It needs port 8765 free. `--live --only-high-value` spends a few real Gemini requests.

## Test results
Run by the maintainer on Windows, on the v6 code before release packaging:
- Unit tests 44/44; scripted HTTP workflows 34/34.
- Live Gemini high-value laptop return 5/5, 8 requests, no 429.

The release then changed the `agent.py` search wording, the build label and this README. Those results have not been repeated on the packaged files.

## Behaviour
Customers verify by code. Requests need the Confirm button and are rechecked on the server. Items or orders of ₹20,000 or more, warranty claims and out-of-stock replacements go to staff. Refunds are only recorded as `pending`; no money moves.

## API
`POST /session`, `/chat/turn`, `/chat/confirm`, `/chat/end`; `GET /health`; `GET /admin/escalations` and `POST /admin/escalations/{id}` with header `X-Admin-Token`.

## Data and deployment
Migrations run at startup; back up the database first. The `Dockerfile` runs one worker. Set the variables above in your host, use PostgreSQL and HTTPS, and keep DEMO_MODE=0. `TEST_DATABASE_URL` runs the store tests against a disposable PostgreSQL database (it drops and recreates schema `aura_test`).

## Known limitations
- Not production ready. No SMS provider, so customers cannot verify outside demo mode. No payment gateway.
- PostgreSQL and Docker are untested. Live Gemini is verified only for the laptop return; voice and the staff page have no recorded browser test.
- One server process: locks and rate limits are per process. Behind a proxy, users may share an IP limit.
- One shared staff token. No pickup or replacement shipment tracking.
- The free Gemini tier can hit 429; the app asks the customer to wait.
- If Gemini escalates without checking eligibility first, no return request is created.
- Codes are reused within one chat only; three wrong guesses lock that chat. Saying "yes" does not confirm.

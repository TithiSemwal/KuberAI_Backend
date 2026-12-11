# Kuber.AI — Digital Gold Backend

A FastAPI backend for **Simplify Money** that lets users check digital gold prices, buy gold, set up recurring SIPs, and view their portfolio through a conversational `/chat` endpoint and standard REST APIs.

## Features

- **Conversational Routing:** Uses Google Gemini (with structured Pydantic outputs) to understand user intent while keeping all financial math and database updates in deterministic Python code.
- **Exact Financial Math:** Uses `Decimal` (`ROUND_HALF_UP`) so rupee amounts (`0.01`) and gold grams (`0.0001`) never suffer from floating-point rounding errors.
- **Safety & Reliability:** Includes pre-LLM prompt-injection checks, duplicate-order protection (idempotency), and `HTTP 503` protection if gold price feeds become stale (> 5 minutes).
- **Audit Logging:** Logs every request with a `correlation_id` to `./logs/user_journeys.jsonl`.

## Quick Start

### 1. Setup & Install
```bash
git clone <your-repo-url>
cd kuber-gold-backend
cp .env.example .env   # Add your GEMINI_API_KEY (optional; falls back to local parser if omitted)

python -m venv .venv
source .venv/bin/activate        # Windows Git Bash (use .venv\Scripts\activate on PowerShell)
pip install -r requirements.txt
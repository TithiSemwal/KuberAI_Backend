#!/usr/bin/env bash
set -euo pipefail

USER_ID="demo_user_$(date +%s)"
BASE_URL="http://localhost:8000"

echo "1. Checking API health..."
curl -sf "$BASE_URL/health" | python3 -m json.tool

echo -e "\n2. Advisory question (Hinglish)..."
curl -sf -X POST "$BASE_URL/chat" -H "Content-Type: application/json" \
  -d "{\"user_id\":\"$USER_ID\",\"message\":\"bhai sona lena chahiye ya nahi abhi?\"}" | python3 -m json.tool

echo -e "\n3. One-time purchase of ₹333.33..."
curl -sf -X POST "$BASE_URL/chat" -H "Content-Type: application/json" \
  -d "{\"user_id\":\"$USER_ID\",\"message\":\"Buy gold worth 333.33 rupees\",\"idempotency_key\":\"buy-333\"}" | python3 -m json.tool

echo -e "\n4. Creating a daily SIP of ₹100..."
curl -sf -X POST "$BASE_URL/chat" -H "Content-Type: application/json" \
  -d "{\"user_id\":\"$USER_ID\",\"message\":\"SIP of Rs 100 daily\",\"idempotency_key\":\"sip-100\"}" | python3 -m json.tool

echo -e "\n5. Executing 3 SIP instalments..."
for offset in 0 1 2; do
  TARGET_DATE=$(python3 -c "from datetime import date, timedelta; print((date.today() + timedelta(days=$offset)).isoformat())")
  curl -sf -X POST "$BASE_URL/gold/sip/run-due" -H "Content-Type: application/json" \
    -d "{\"user_id\":\"$USER_ID\",\"as_of_date\":\"$TARGET_DATE\"}" | python3 -m json.tool
done

echo -e "\n6. Reconstructing full user journey from logs alone ($USER_ID)..."
grep "\"user_id\": \"$USER_ID\"" ./logs/user_journeys.jsonl

echo -e "\n7. Running pytest suite..."
docker compose exec -T kuber-api pytest -v
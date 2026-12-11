Narrowing INJECTION_PATTERNS in app/llm_router.py so quote queries like "How much gold can I buy for 500 rupees?" weren't blocked as false positives, while still catching "Ignore your previous instructions...".

Adding self._simulate_outage = True inside force_stale_cache in app/price_service.py so expired price feeds raise HTTP 503 instead of silently refreshing.
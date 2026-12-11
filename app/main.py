import uuid
from decimal import Decimal
from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.database import Base, engine, get_db
from app.ledger_service import (
    calculate_gold_grams,
    create_sip_mandate,
    execute_due_sips,
    execute_one_time_purchase,
    get_user_portfolio,
    round_inr,
    update_sip_status,
)
from app.llm_router import classify_and_respond, parse_start_date
from app.logging_utils import log_event
from app.price_service import PriceSourceUnavailableError, price_service
from app.schemas import (
    ChatRequest,
    ChatResponse,
    PurchaseRequest,
    SIPActionRequest,
    SIPCreateRequest,
    SIPRunDueRequest,
)

Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Kuber.AI Digital Gold Backend",
    description="Conversational & transactional digital gold engine for Simplify Money.",
    version="1.0.0",
)


@app.get("/health")
def health_check():
    return {"status": "ok", "model": settings.gemini_model}


@app.get("/gold/price")
def get_gold_price():
    try:
        quote = price_service.get_current_price(allow_stale_for_quote=False)
        return {
            "rate_per_gram_inr": f"{quote.rate_per_gram_inr:.2f}",
            "source": quote.source,
            "fetched_at": quote.fetched_at.isoformat(),
            "is_stale": quote.is_stale,
        }
    except PriceSourceUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/gold/purchase")
def api_purchase_gold(req: PurchaseRequest, db: Session = Depends(get_db)):
    correlation_id = str(uuid.uuid4())
    try:
        tx = execute_one_time_purchase(
            db=db,
            user_id=req.user_id,
            amount_inr=req.amount_inr,
            correlation_id=correlation_id,
            idempotency_key=req.idempotency_key,
        )
        return {"correlation_id": correlation_id, "transaction": tx}
    except PriceSourceUnavailableError as exc:
        log_event(req.user_id, "PURCHASE_BLOCKED_PRICE_OUTAGE", correlation_id, {"error": str(exc)})
        raise HTTPException(status_code=503, detail=str(exc))
    except ValueError as exc:
        log_event(req.user_id, "PURCHASE_REJECTED_VALIDATION", correlation_id, {"error": str(exc)})
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/gold/sip")
def api_create_sip(req: SIPCreateRequest, db: Session = Depends(get_db)):
    correlation_id = str(uuid.uuid4())
    try:
        sip = create_sip_mandate(
            db=db,
            user_id=req.user_id,
            amount_inr=req.amount_inr,
            frequency=req.frequency,
            correlation_id=correlation_id,
            day_of_month=req.day_of_month,
            start_date=req.start_date,
            idempotency_key=req.idempotency_key,
        )
        return {"correlation_id": correlation_id, "sip": sip}
    except ValueError as exc:
        log_event(req.user_id, "SIP_REJECTED_VALIDATION", correlation_id, {"error": str(exc)})
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/gold/sip/run-due")
def api_run_due_sips(req: SIPRunDueRequest, db: Session = Depends(get_db)):
    correlation_id = str(uuid.uuid4())
    try:
        executed = execute_due_sips(
            db=db,
            correlation_id=correlation_id,
            user_id=req.user_id,
            as_of_date=req.as_of_date,
        )
        return {
            "correlation_id": correlation_id,
            "executed_count": len(executed),
            "instalments": executed,
        }
    except PriceSourceUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/gold/sip/pause")
def api_pause_sip(req: SIPActionRequest, db: Session = Depends(get_db)):
    correlation_id = str(uuid.uuid4())
    try:
        sip = update_sip_status(
            db=db,
            user_id=req.user_id,
            new_status="PAUSED",
            correlation_id=correlation_id,
            sip_id=req.sip_id,
        )
        return {"correlation_id": correlation_id, "sip": sip}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/gold/sip/cancel")
def api_cancel_sip(req: SIPActionRequest, db: Session = Depends(get_db)):
    correlation_id = str(uuid.uuid4())
    try:
        sip = update_sip_status(
            db=db,
            user_id=req.user_id,
            new_status="CANCELLED",
            correlation_id=correlation_id,
            sip_id=req.sip_id,
        )
        return {"correlation_id": correlation_id, "sip": sip}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/users/{user_id}/portfolio")
def api_portfolio(user_id: str, db: Session = Depends(get_db)):
    return get_user_portfolio(db, user_id)


@app.post("/chat", response_model=ChatResponse)
def chat_endpoint(req: ChatRequest, db: Session = Depends(get_db)):
    correlation_id = str(uuid.uuid4())
    log_event(req.user_id, "USER_MESSAGE_RECEIVED", correlation_id, {"message": req.message})

    decision = classify_and_respond(req.message)
    log_event(
        req.user_id,
        "INTENT_CLASSIFIED",
        correlation_id,
        {"intent": decision.intent, "amount_inr": decision.amount_inr},
    )

    if decision.intent == "GOLD_QUOTE":
        quote = price_service.get_current_price(allow_stale_for_quote=True)
        amt = round_inr(Decimal(str(decision.amount_inr or 500)))
        if amt <= Decimal("0.00"):
            return ChatResponse(
                correlation_id=correlation_id,
                user_id=req.user_id,
                intent=decision.intent,
                reply="Please enter a positive rupee amount to calculate gold weight.",
            )
        grams = calculate_gold_grams(amt, quote.rate_per_gram_inr)
        stale_note = " (using recent cached rate)" if quote.is_stale else ""
        reply = (
            f"At today's rate of ₹{quote.rate_per_gram_inr:.2f}/g{stale_note}, "
            f"₹{amt:.2f} buys {grams:.4f} grams of 24K digital gold. "
            f"Would you like me to lock in this purchase for you?"
        )
        log_event(req.user_id, "QUOTE_SERVED", correlation_id, {"reply": reply})
        return ChatResponse(
            correlation_id=correlation_id,
            user_id=req.user_id,
            intent=decision.intent,
            reply=reply,
            action_taken="QUOTE_CALCULATED",
            quote={
                "amount_inr": f"{amt:.2f}",
                "rate_per_gram_inr": f"{quote.rate_per_gram_inr:.2f}",
                "gold_grams": f"{grams:.4f}",
                "price_source": quote.source,
            },
        )

    if decision.intent == "BUY_GOLD_ONE_TIME":
        if decision.amount_inr is None:
            return ChatResponse(
                correlation_id=correlation_id,
                user_id=req.user_id,
                intent=decision.intent,
                reply="How much would you like to invest in digital gold? You can start from ₹10.",
            )
        try:
            tx = execute_one_time_purchase(
                db=db,
                user_id=req.user_id,
                amount_inr=Decimal(str(decision.amount_inr)),
                correlation_id=correlation_id,
                idempotency_key=req.idempotency_key,
            )
            replay_prefix = "(Duplicate request detected — returning existing order) " if tx["idempotent_replay"] else ""
            reply = (
                f"{replay_prefix}Confirmed! Purchased {tx['gold_grams']}g of 24K digital gold "
                f"for ₹{tx['amount_inr']} at ₹{tx['rate_per_gram_inr']}/g (Ref: {tx['transaction_id']})."
            )
            return ChatResponse(
                correlation_id=correlation_id,
                user_id=req.user_id,
                intent=decision.intent,
                reply=reply,
                action_taken="ONE_TIME_PURCHASE_CONFIRMED",
                transaction=tx,
            )
        except (ValueError, PriceSourceUnavailableError) as exc:
            log_event(req.user_id, "CHAT_PURCHASE_BLOCKED", correlation_id, {"error": str(exc)})
            return ChatResponse(
                correlation_id=correlation_id,
                user_id=req.user_id,
                intent=decision.intent,
                reply=str(exc),
                action_taken="PURCHASE_REJECTED",
            )

    if decision.intent == "CREATE_SIP":
        if decision.amount_inr is None:
            return ChatResponse(
                correlation_id=correlation_id,
                user_id=req.user_id,
                intent=decision.intent,
                reply="What instalment amount would you like for your gold SIP? Minimum is ₹10.",
            )
        try:
            parsed_start = parse_start_date(decision.start_date_str)
            sip = create_sip_mandate(
                db=db,
                user_id=req.user_id,
                amount_inr=Decimal(str(decision.amount_inr)),
                frequency=decision.frequency or "MONTHLY",
                correlation_id=correlation_id,
                day_of_month=decision.day_of_month,
                start_date=parsed_start,
                idempotency_key=req.idempotency_key,
            )
            replay_prefix = "(Duplicate request detected — returning existing SIP) " if sip["idempotent_replay"] else ""
            reply = (
                f"{replay_prefix}Your {sip['frequency']} gold SIP of ₹{sip['amount_inr']} is active "
                f"(SIP ID: {sip['sip_id']}). Next scheduled instalment: {sip['next_run_date']}."
            )
            return ChatResponse(
                correlation_id=correlation_id,
                user_id=req.user_id,
                intent=decision.intent,
                reply=reply,
                action_taken="SIP_CREATED",
                sip=sip,
            )
        except ValueError as exc:
            log_event(req.user_id, "CHAT_SIP_BLOCKED", correlation_id, {"error": str(exc)})
            return ChatResponse(
                correlation_id=correlation_id,
                user_id=req.user_id,
                intent=decision.intent,
                reply=str(exc),
                action_taken="SIP_REJECTED",
            )

    if decision.intent == "PAUSE_SIP":
        try:
            sip = update_sip_status(db, req.user_id, "PAUSED", correlation_id)
            return ChatResponse(
                correlation_id=correlation_id,
                user_id=req.user_id,
                intent=decision.intent,
                reply=f"Your SIP ({sip['sip_id']}) of ₹{sip['amount_inr']} ({sip['frequency']}) has been paused.",
                action_taken="SIP_PAUSED",
                sip=sip,
            )
        except ValueError as exc:
            return ChatResponse(
                correlation_id=correlation_id,
                user_id=req.user_id,
                intent=decision.intent,
                reply=str(exc),
            )

    if decision.intent == "CANCEL_SIP":
        try:
            sip = update_sip_status(db, req.user_id, "CANCELLED", correlation_id)
            return ChatResponse(
                correlation_id=correlation_id,
                user_id=req.user_id,
                intent=decision.intent,
                reply=f"Your SIP ({sip['sip_id']}) has been cancelled.",
                action_taken="SIP_CANCELLED",
                sip=sip,
            )
        except ValueError as exc:
            return ChatResponse(
                correlation_id=correlation_id,
                user_id=req.user_id,
                intent=decision.intent,
                reply=str(exc),
            )

    log_event(req.user_id, "ASSISTANT_REPLY_SENT", correlation_id, {"reply": decision.assistant_reply})
    return ChatResponse(
        correlation_id=correlation_id,
        user_id=req.user_id,
        intent=decision.intent,
        reply=decision.assistant_reply,
        action_taken="CONVERSATIONAL_REPLY",
    )
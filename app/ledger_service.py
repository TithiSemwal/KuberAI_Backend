import calendar
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.logging_utils import log_event
from app.models import IdempotencyRecord, LedgerEntry, SIPMandate, User
from app.price_service import price_service


INR_QUANT = Decimal("0.01")
GOLD_QUANT = Decimal("0.0001")


def round_inr(val: Decimal) -> Decimal:
    return Decimal(str(val)).quantize(INR_QUANT, rounding=ROUND_HALF_UP)


def calculate_gold_grams(amount_inr: Decimal, rate_per_gram_inr: Decimal) -> Decimal:
    if rate_per_gram_inr <= Decimal("0"):
        raise ValueError("Gold rate must be positive.")
    raw_grams = Decimal(str(amount_inr)) / Decimal(str(rate_per_gram_inr))
    return raw_grams.quantize(GOLD_QUANT, rounding=ROUND_HALF_UP)


def validate_amount(amount_inr: Decimal) -> Decimal:
    clean_amount = round_inr(amount_inr)
    if clean_amount <= Decimal("0.00"):
        raise ValueError("Purchase amount must be greater than ₹0.00.")
    if clean_amount < settings.min_purchase_inr:
        raise ValueError(
            f"Minimum digital gold order is ₹{settings.min_purchase_inr:.2f}."
        )
    if clean_amount > settings.max_purchase_inr:
        raise ValueError(
            f"Single order limit is ₹{settings.max_purchase_inr:,.2f}. "
            "Please split larger investments or complete enhanced KYC."
        )
    return clean_amount


def get_or_create_user(db: Session, user_id: str) -> User:
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        user = User(id=user_id)
        db.add(user)
        db.commit()
        db.refresh(user)
    return user


def _compute_next_date(
    current_date: date, frequency: str, anchor_day: Optional[int] = None
) -> date:
    if frequency == "DAILY":
        return current_date + timedelta(days=1)
    if frequency == "WEEKLY":
        return current_date + timedelta(days=7)
    if frequency == "MONTHLY":
        year = current_date.year + (1 if current_date.month == 12 else 0)
        month = 1 if current_date.month == 12 else current_date.month + 1
        target_day = anchor_day or current_date.day
        max_day = calendar.monthrange(year, month)[1]
        return date(year, month, min(target_day, max_day))
    raise ValueError(f"Unsupported SIP frequency: {frequency}")


def resolve_initial_sip_date(
    start_date: Optional[date], day_of_month: Optional[int], frequency: str
) -> tuple[date, Optional[int]]:
    today = date.today()
    if start_date and start_date < today:
        raise ValueError(
            f"SIP start date ({start_date.isoformat()}) cannot be in the past."
        )

    if frequency == "MONTHLY" and day_of_month is not None:
        anchor = day_of_month
        max_this_month = calendar.monthrange(today.year, today.month)[1]
        candidate = date(today.year, today.month, min(anchor, max_this_month))
        if candidate < today:
            candidate = _compute_next_date(candidate, "MONTHLY", anchor_day=anchor)
        return candidate, anchor

    effective_start = start_date or today
    anchor = effective_start.day if frequency == "MONTHLY" else None
    return effective_start, anchor


def _fingerprint(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def check_idempotency(
    db: Session,
    user_id: str,
    endpoint: str,
    idempotency_key: Optional[str],
    payload: dict,
) -> Optional[dict]:
    """
    Checks explicit Idempotency-Key first; if omitted, uses a deterministic
    60-second duplicate-submission guard on identical user + endpoint + payload.
    """
    fp = _fingerprint(payload)
    effective_key = idempotency_key or f"auto:{fp[:24]}"

    existing = (
        db.query(IdempotencyRecord)
        .filter(
            IdempotencyRecord.user_id == user_id,
            IdempotencyRecord.endpoint == endpoint,
            IdempotencyRecord.idempotency_key == effective_key,
        )
        .first()
    )
    if not existing:
        return None

    if idempotency_key and existing.request_fingerprint != fp:
        raise ValueError(
            "Idempotency key conflict: this key was already used with different parameters."
        )

    if not idempotency_key:
        age = (
            datetime.now(timezone.utc)
            - existing.created_at.replace(tzinfo=timezone.utc)
        ).total_seconds()
        if age > 60:
            db.delete(existing)
            db.commit()
            return None

    cached = json.loads(existing.response_json)
    cached["idempotent_replay"] = True
    return cached


def save_idempotency(
    db: Session,
    user_id: str,
    endpoint: str,
    idempotency_key: Optional[str],
    payload: dict,
    response_data: dict,
) -> None:
    fp = _fingerprint(payload)
    effective_key = idempotency_key or f"auto:{fp[:24]}"
    rec = IdempotencyRecord(
        user_id=user_id,
        idempotency_key=effective_key,
        endpoint=endpoint,
        request_fingerprint=fp,
        response_json=json.dumps(response_data, default=str),
    )
    db.add(rec)
    db.commit()


def execute_one_time_purchase(
    db: Session,
    user_id: str,
    amount_inr: Decimal,
    correlation_id: str,
    idempotency_key: Optional[str] = None,
) -> dict:
    clean_amount = validate_amount(amount_inr)
    get_or_create_user(db, user_id)

    payload_sig = {"user_id": user_id, "amount_inr": f"{clean_amount:.2f}"}
    replay = check_idempotency(db, user_id, "ONE_TIME_PURCHASE", idempotency_key, payload_sig)
    if replay:
        log_event(
            user_id,
            "PURCHASE_IDEMPOTENT_REPLAY",
            correlation_id,
            {"transaction_id": replay["transaction_id"], "amount_inr": f"{clean_amount:.2f}"},
        )
        return replay

    quote = price_service.get_current_price(allow_stale_for_quote=False)
    grams = calculate_gold_grams(clean_amount, quote.rate_per_gram_inr)

    entry = LedgerEntry(
        user_id=user_id,
        tx_type="ONE_TIME",
        amount_inr=clean_amount,
        rate_per_gram_inr=quote.rate_per_gram_inr,
        gold_grams=grams,
        status="CONFIRMED",
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)

    result = {
        "transaction_id": entry.id,
        "user_id": user_id,
        "tx_type": entry.tx_type,
        "amount_inr": f"{entry.amount_inr:.2f}",
        "rate_per_gram_inr": f"{entry.rate_per_gram_inr:.2f}",
        "gold_grams": f"{entry.gold_grams:.4f}",
        "price_source": quote.source,
        "status": entry.status,
        "created_at": entry.created_at.isoformat(),
        "idempotent_replay": False,
    }
    save_idempotency(db, user_id, "ONE_TIME_PURCHASE", idempotency_key, payload_sig, result)
    log_event(user_id, "PURCHASE_CONFIRMED", correlation_id, result)
    return result


def create_sip_mandate(
    db: Session,
    user_id: str,
    amount_inr: Decimal,
    frequency: str,
    correlation_id: str,
    day_of_month: Optional[int] = None,
    start_date: Optional[date] = None,
    idempotency_key: Optional[str] = None,
) -> dict:
    clean_amount = validate_amount(amount_inr)
    get_or_create_user(db, user_id)
    first_run_date, anchor_day = resolve_initial_sip_date(start_date, day_of_month, frequency)

    payload_sig = {
        "user_id": user_id,
        "amount_inr": f"{clean_amount:.2f}",
        "frequency": frequency,
        "day_of_month": day_of_month,
        "start_date": first_run_date.isoformat(),
    }
    replay = check_idempotency(db, user_id, "CREATE_SIP", idempotency_key, payload_sig)
    if replay:
        log_event(
            user_id,
            "SIP_IDEMPOTENT_REPLAY",
            correlation_id,
            {"sip_id": replay["sip_id"]},
        )
        return replay

    sip = SIPMandate(
        user_id=user_id,
        amount_inr=clean_amount,
        frequency=frequency,
        anchor_day=anchor_day,
        start_date=first_run_date,
        next_run_date=first_run_date,
        status="ACTIVE",
    )
    db.add(sip)
    db.commit()
    db.refresh(sip)

    result = {
        "sip_id": sip.id,
        "user_id": user_id,
        "amount_inr": f"{sip.amount_inr:.2f}",
        "frequency": sip.frequency,
        "anchor_day": sip.anchor_day,
        "start_date": sip.start_date.isoformat(),
        "next_run_date": sip.next_run_date.isoformat(),
        "status": sip.status,
        "instalments_executed": sip.instalments_executed,
        "idempotent_replay": False,
    }
    save_idempotency(db, user_id, "CREATE_SIP", idempotency_key, payload_sig, result)
    log_event(user_id, "SIP_CREATED", correlation_id, result)
    return result


def execute_due_sips(
    db: Session,
    correlation_id: str,
    user_id: Optional[str] = None,
    as_of_date: Optional[date] = None,
) -> list[dict]:
    run_date = as_of_date or date.today()
    query = db.query(SIPMandate).filter(
        SIPMandate.status == "ACTIVE",
        SIPMandate.next_run_date <= run_date,
    )
    if user_id:
        query = query.filter(SIPMandate.user_id == user_id)

    due_sips = query.all()
    if not due_sips:
        return []

    quote = price_service.get_current_price(allow_stale_for_quote=False)
    executed_records: list[dict] = []

    for sip in due_sips:
        next_instalment_num = sip.instalments_executed + 1
        already_exists = (
            db.query(LedgerEntry)
            .filter(
                LedgerEntry.sip_id == sip.id,
                LedgerEntry.instalment_number == next_instalment_num,
            )
            .first()
        )
        if already_exists:
            continue

        grams = calculate_gold_grams(sip.amount_inr, quote.rate_per_gram_inr)
        entry = LedgerEntry(
            user_id=sip.user_id,
            tx_type="SIP_INSTALMENT",
            sip_id=sip.id,
            instalment_number=next_instalment_num,
            amount_inr=sip.amount_inr,
            rate_per_gram_inr=quote.rate_per_gram_inr,
            gold_grams=grams,
            status="CONFIRMED",
        )
        sip.instalments_executed = next_instalment_num
        sip.next_run_date = _compute_next_date(
            sip.next_run_date, sip.frequency, sip.anchor_day
        )
        db.add(entry)
        db.commit()
        db.refresh(entry)

        tx_info = {
            "transaction_id": entry.id,
            "sip_id": sip.id,
            "user_id": sip.user_id,
            "instalment_number": entry.instalment_number,
            "amount_inr": f"{entry.amount_inr:.2f}",
            "rate_per_gram_inr": f"{entry.rate_per_gram_inr:.2f}",
            "gold_grams": f"{entry.gold_grams:.4f}",
            "next_run_date": sip.next_run_date.isoformat(),
        }
        executed_records.append(tx_info)
        log_event(sip.user_id, "SIP_INSTALMENT_EXECUTED", correlation_id, tx_info)

    return executed_records


def update_sip_status(
    db: Session,
    user_id: str,
    new_status: str,
    correlation_id: str,
    sip_id: Optional[str] = None,
) -> dict:
    query = db.query(SIPMandate).filter(SIPMandate.user_id == user_id)
    if sip_id:
        query = query.filter(SIPMandate.id == sip_id)
    else:
        target_filter = "ACTIVE" if new_status == "PAUSED" else "CANCELLED"
        if new_status == "CANCELLED":
            query = query.filter(SIPMandate.status.in_(["ACTIVE", "PAUSED"]))
        else:
            query = query.filter(SIPMandate.status == target_filter)

    sip = query.order_by(SIPMandate.created_at.desc()).first()
    if not sip:
        raise ValueError("No eligible SIP mandate found to update.")
    if sip.status == "CANCELLED":
        raise ValueError("A cancelled SIP cannot be modified.")

    sip.status = new_status
    db.commit()
    db.refresh(sip)

    info = {
        "sip_id": sip.id,
        "user_id": user_id,
        "status": sip.status,
        "amount_inr": f"{sip.amount_inr:.2f}",
        "frequency": sip.frequency,
        "next_run_date": sip.next_run_date.isoformat(),
    }
    log_event(user_id, f"SIP_{new_status}", correlation_id, info)
    return info


def get_user_portfolio(db: Session, user_id: str) -> dict:
    entries = (
        db.query(LedgerEntry)
        .filter(LedgerEntry.user_id == user_id, LedgerEntry.status == "CONFIRMED")
        .order_by(LedgerEntry.created_at.asc())
        .all()
    )
    sips = (
        db.query(SIPMandate)
        .filter(SIPMandate.user_id == user_id)
        .order_by(SIPMandate.created_at.asc())
        .all()
    )
    total_inr = sum((e.amount_inr for e in entries), Decimal("0.00"))
    total_grams = sum((e.gold_grams for e in entries), Decimal("0.0000"))

    return {
        "user_id": user_id,
        "total_invested_inr": f"{round_inr(total_inr):.2f}",
        "total_gold_grams": f"{total_grams.quantize(GOLD_QUANT, rounding=ROUND_HALF_UP):.4f}",
        "transactions": [
            {
                "transaction_id": e.id,
                "tx_type": e.tx_type,
                "sip_id": e.sip_id,
                "instalment_number": e.instalment_number,
                "amount_inr": f"{e.amount_inr:.2f}",
                "rate_per_gram_inr": f"{e.rate_per_gram_inr:.2f}",
                "gold_grams": f"{e.gold_grams:.4f}",
                "created_at": e.created_at.isoformat(),
            }
            for e in entries
        ],
        "sips": [
            {
                "sip_id": s.id,
                "amount_inr": f"{s.amount_inr:.2f}",
                "frequency": s.frequency,
                "anchor_day": s.anchor_day,
                "start_date": s.start_date.isoformat(),
                "next_run_date": s.next_run_date.isoformat(),
                "instalments_executed": s.instalments_executed,
                "status": s.status,
            }
            for s in sips
        ],
    }
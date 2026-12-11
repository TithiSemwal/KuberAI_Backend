from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Optional
from pydantic import BaseModel, Field


# --- Gemini Structured Output Schema ---
class LLMIntentDecision(BaseModel):
    intent: Literal[
        "GOLD_EDUCATION",
        "GOLD_QUOTE",
        "BUY_GOLD_ONE_TIME",
        "CREATE_SIP",
        "PAUSE_SIP",
        "CANCEL_SIP",
        "PORTFOLIO_STATUS",
        "OUT_OF_SCOPE",
        "PROMPT_INJECTION",
    ] = Field(description="Classified user intent.")
    amount_inr: Optional[float] = Field(
        default=None,
        description="Extracted INR amount if the user specified a rupee value.",
    )
    frequency: Optional[Literal["DAILY", "WEEKLY", "MONTHLY"]] = Field(
        default=None,
        description="SIP frequency if creating a SIP.",
    )
    day_of_month: Optional[int] = Field(
        default=None,
        description="Day of month (1-31) if user asked for a specific monthly date.",
    )
    start_date_str: Optional[str] = Field(
        default=None,
        description="ISO date YYYY-MM-DD or relative token like 'yesterday' or 'today' if stated.",
    )
    assistant_reply: str = Field(
        description=(
            "Helpful, concise, natural reply in the user's language (English or Hinglish). "
            "Include a soft, non-pushy nudge toward starting small with digital gold (from ₹10) "
            "when answering gold/investment questions."
        )
    )


# --- API Request / Response Models ---
class ChatRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=64)
    message: str = Field(..., min_length=1, max_length=2000)
    idempotency_key: Optional[str] = Field(default=None, max_length=128)


class ChatResponse(BaseModel):
    correlation_id: str
    user_id: str
    intent: str
    reply: str
    action_taken: Optional[str] = None
    transaction: Optional[dict] = None
    sip: Optional[dict] = None
    quote: Optional[dict] = None


class PurchaseRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=64)
    amount_inr: Decimal
    idempotency_key: Optional[str] = Field(default=None, max_length=128)


class SIPCreateRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=64)
    amount_inr: Decimal
    frequency: Literal["DAILY", "WEEKLY", "MONTHLY"]
    day_of_month: Optional[int] = Field(default=None, ge=1, le=31)
    start_date: Optional[date] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=128)


class SIPActionRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=64)
    sip_id: Optional[str] = None


class SIPRunDueRequest(BaseModel):
    user_id: Optional[str] = None
    as_of_date: Optional[date] = None
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from app.config import settings


class PriceSourceUnavailableError(Exception):
    """Raised when the live price source fails and cached price is stale or unavailable."""


@dataclass
class PriceQuote:
    rate_per_gram_inr: Decimal
    source: str  # LIVE | CACHED_FALLBACK
    fetched_at: datetime
    is_stale: bool


class GoldPriceService:
    """
    Simulated resilient price provider.
    Supports deliberate failure injection so tests and reviewers can verify
    graceful degradation when the upstream price feed is unreachable.
    """

    def __init__(self) -> None:
        self._base_rate = settings.gold_price_per_gram_inr.quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        self._last_known_rate: Decimal = self._base_rate
        self._last_fetched_at: datetime = datetime.now(timezone.utc)
        self._simulate_outage: bool = False

    def set_outage(self, down: bool) -> None:
        self._simulate_outage = down

    def set_rate(self, rate: Decimal) -> None:
        self._last_known_rate = rate.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self._last_fetched_at = datetime.now(timezone.utc)
        self._simulate_outage = False

    def force_stale_cache(self, age_seconds: int) -> None:
        self._last_fetched_at = datetime.fromtimestamp(
            datetime.now(timezone.utc).timestamp() - age_seconds,
            tz=timezone.utc,
        )
        self._simulate_outage = True

    def get_current_price(self, allow_stale_for_quote: bool = False) -> PriceQuote:
        now = datetime.now(timezone.utc)
        if not self._simulate_outage:
            self._last_fetched_at = now
            return PriceQuote(
                rate_per_gram_inr=self._last_known_rate,
                source="LIVE",
                fetched_at=now,
                is_stale=False,
            )

        age_seconds = (now - self._last_fetched_at).total_seconds()
        is_stale = age_seconds > settings.price_max_stale_seconds

        if not is_stale or allow_stale_for_quote:
            return PriceQuote(
                rate_per_gram_inr=self._last_known_rate,
                source="CACHED_FALLBACK",
                fetched_at=self._last_fetched_at,
                is_stale=is_stale,
            )

        raise PriceSourceUnavailableError(
            "Live gold price feed is unreachable and cached price exceeds the 5-minute staleness window. "
            "Order execution is paused to protect you from stale pricing."
        )


price_service = GoldPriceService()
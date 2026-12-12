import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from enum import IntEnum

from common.schemas import Tier
from gateway.telemetry.metrics import CIRCUIT_STATE
from gateway.upstream import TierUnavailable

logger = logging.getLogger(__name__)


class CircuitState(IntEnum):
    CLOSED = 0
    HALF_OPEN = 1
    OPEN = 2


class CircuitBreaker:
    def __init__(self, tier: Tier, failure_threshold: int, reset_s: float) -> None:
        self.tier = tier
        self.failure_threshold = failure_threshold
        self.reset_s = reset_s
        self.failures = 0
        self.opened_at = 0.0
        self._probe_in_flight = False
        self._set(CircuitState.CLOSED)

    def _set(self, state: CircuitState) -> None:
        self.state = state
        CIRCUIT_STATE.labels(tier=self.tier.value).set(int(state))

    def allow(self) -> bool:
        if self.state is CircuitState.OPEN:
            if time.monotonic() - self.opened_at < self.reset_s:
                return False
            self._set(CircuitState.HALF_OPEN)
        if self.state is CircuitState.HALF_OPEN:
            if self._probe_in_flight:
                return False
            self._probe_in_flight = True
        return True

    def record_success(self) -> None:
        self._probe_in_flight = False
        self.failures = 0
        if self.state is not CircuitState.CLOSED:
            logger.info("circuit closed", extra={"tier": self.tier.value})
        self._set(CircuitState.CLOSED)

    def record_failure(self) -> None:
        self._probe_in_flight = False
        self.failures += 1
        if self.state is CircuitState.HALF_OPEN or self.failures >= self.failure_threshold:
            if self.state is not CircuitState.OPEN:
                logger.warning("circuit opened", extra={"tier": self.tier.value})
            self.opened_at = time.monotonic()
            self._set(CircuitState.OPEN)


async def call_tier[T](
    tier: Tier,
    breaker: CircuitBreaker,
    op: Callable[[], Awaitable[T]],
    wait_timeout_s: float = 0.0,
) -> T:
    """Call one tier, optionally retrying with backoff. Never switches to another tier."""
    deadline = time.monotonic() + wait_timeout_s
    delay = 0.25
    while True:
        error: TierUnavailable
        if breaker.allow():
            try:
                result = await op()
            except TierUnavailable as exc:
                breaker.record_failure()
                error = exc
            else:
                breaker.record_success()
                return result
        else:
            error = TierUnavailable(tier, "circuit_open")
        if time.monotonic() + delay > deadline:
            raise error
        await asyncio.sleep(delay)
        delay = min(delay * 2, 2.0)

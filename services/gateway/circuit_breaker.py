import time
from dataclasses import dataclass
from shared.config import get_settings


@dataclass
class BreakerState:
    state: str = "CLOSED"  # CLOSED | OPEN | HALF_OPEN
    consecutive_failures: int = 0
    opened_at: float = 0.0
    total_failures: int = 0
    total_successes: int = 0


class CircuitBreakerRegistry:
    def __init__(self):
        self._breakers: dict[str, BreakerState] = {}

    def _get(self, provider: str) -> BreakerState:
        if provider not in self._breakers:
            self._breakers[provider] = BreakerState()
        return self._breakers[provider]

    def allow_request(self, provider: str) -> bool:
        settings = get_settings()
        b = self._get(provider)
        if b.state == "CLOSED":
            return True
        if b.state == "OPEN":
            elapsed = time.time() - b.opened_at
            if elapsed >= settings.circuit_breaker_cooldown_s:
                b.state = "HALF_OPEN"
                return True
            return False
        # HALF_OPEN allows probe
        return True

    def record_success(self, provider: str) -> None:
        b = self._get(provider)
        b.consecutive_failures = 0
        b.total_successes += 1
        b.state = "CLOSED"

    def record_failure(self, provider: str) -> None:
        settings = get_settings()
        b = self._get(provider)
        b.consecutive_failures += 1
        b.total_failures += 1
        if b.state == "HALF_OPEN" or b.consecutive_failures >= settings.circuit_breaker_failure_threshold:
            b.state = "OPEN"
            b.opened_at = time.time()

    def reset(self, provider: str | None = None) -> None:
        if provider:
            self._breakers.pop(provider, None)
        else:
            self._breakers.clear()

    def snapshot(self, providers: list[str]) -> list[dict]:
        settings = get_settings()
        now = time.time()
        out = []
        for p in providers:
            b = self._get(p)
            cooldown_remaining = 0.0
            if b.state == "OPEN":
                cooldown_remaining = max(0.0, round(settings.circuit_breaker_cooldown_s - (now - b.opened_at), 1))
            out.append({
                "provider": p,
                "state": b.state,
                "consecutive_failures": b.consecutive_failures,
                "total_failures": b.total_failures,
                "total_successes": b.total_successes,
                "cooldown_remaining_s": cooldown_remaining,
            })
        return out


_registry: CircuitBreakerRegistry | None = None


def get_circuit_breaker_registry() -> CircuitBreakerRegistry:
    global _registry
    if _registry is None:
        _registry = CircuitBreakerRegistry()
    return _registry

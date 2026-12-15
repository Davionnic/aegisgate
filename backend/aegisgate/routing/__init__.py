"""Resilience, circuit breaker, smart routing, and failover execution engine."""

from aegisgate.routing.circuit_breaker import CircuitBreakerRegistry, CircuitStats
from aegisgate.routing.executor import FailoverExecutor
from aegisgate.routing.selector import SmartRouter

__all__ = [
    "CircuitBreakerRegistry",
    "CircuitStats",
    "FailoverExecutor",
    "SmartRouter",
]

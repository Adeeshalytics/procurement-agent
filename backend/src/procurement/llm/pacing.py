"""Request pacing and retries, to stay inside free-tier rate limits."""

import logging
import queue
import random
import threading
import time
from collections.abc import Callable

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


class Pacer:
    """Spaces requests at least 60/rpm seconds apart."""

    def __init__(self, requests_per_minute: int, clock=time.monotonic, sleep=time.sleep):
        self.interval = 60.0 / max(1, requests_per_minute)
        self._clock, self._sleep = clock, sleep
        self._next = 0.0

    def wait(self) -> None:
        now = self._clock()
        if now < self._next:
            self._sleep(self._next - now)
            now = self._next
        self._next = now + self.interval


def status_of(exc: BaseException) -> int | None:
    for attr in ("status_code", "code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
    return None


class DeadlineExceeded(TimeoutError):
    """A call ran past its hard wall-clock deadline (for example, a stalled connection)."""


def call_with_deadline[R](fn: Callable[[], R], seconds: float) -> R:
    """Run fn, giving up after `seconds` even if the HTTP client's own timeout never fires.

    fn runs in a daemon thread, which is left behind if it stalls: it cannot be cancelled,
    but it no longer blocks the caller or keeps the process alive.
    """
    box: queue.Queue = queue.Queue(maxsize=1)

    def target():
        try:
            box.put((True, fn()))
        except BaseException as exc:  # noqa: BLE001 - re-raised in the caller
            box.put((False, exc))

    threading.Thread(target=target, daemon=True, name="llm-call").start()
    try:
        ok, value = box.get(timeout=seconds)
    except queue.Empty:
        raise DeadlineExceeded(f"no response within {seconds:.0f}s") from None
    if ok:
        return value
    raise value


def is_retryable(exc: BaseException) -> bool:
    status = status_of(exc)
    if status is not None:
        return status in RETRYABLE_STATUS
    name = type(exc).__name__
    return name in {
        "APIConnectionError",
        "APITimeoutError",
        "ConnectError",
        "DeadlineExceeded",
        "ReadTimeout",
        "TimeoutException",
    }


def with_retries[R](
    fn: Callable[[], R],
    *,
    attempts: int,
    pacer: Pacer,
    what: str,
    sleep=time.sleep,
    base_delay: float = 8.0,
    deadline: float | None = None,
) -> R:
    """Call fn, pacing every attempt and backing off on rate limits and server errors.

    Only the exception type and status code are logged, never request contents or keys.
    """
    for attempt in range(1, attempts + 1):
        pacer.wait()
        try:
            return fn() if deadline is None else call_with_deadline(fn, deadline)
        except Exception as exc:  # noqa: BLE001 - provider SDKs raise many types
            if attempt == attempts or not is_retryable(exc):
                raise
            delay = base_delay * 2 ** (attempt - 1) * (1 + random.random() / 4)
            log.warning(
                "%s: %s (status %s); retry %d in %.0fs",
                what,
                type(exc).__name__,
                status_of(exc),
                attempt,
                delay,
            )
            sleep(delay)
    raise AssertionError("unreachable")

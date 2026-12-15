"""Model layer: pacing, retries, cache, schema handling and key safety. No network."""

import logging
import threading
import time

import pytest
from pydantic import BaseModel, SecretStr

from procurement.config import Settings
from procurement.llm import get_llm
from procurement.llm.base import LLMError, inline_json_schema
from procurement.llm.cache import DiskCache
from procurement.llm.pacing import DeadlineExceeded, Pacer, call_with_deadline, with_retries


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class StatusError(Exception):
    def __init__(self, status_code):
        super().__init__(f"status {status_code}")
        self.status_code = status_code


def test_pacer_spaces_requests():
    clock = FakeClock()
    pacer = Pacer(10, clock=clock, sleep=clock.sleep)
    for _ in range(3):
        pacer.wait()
    assert clock.slept == [6.0, 6.0]


def test_retries_on_rate_limit_but_not_on_bad_request(caplog):
    clock = FakeClock()
    pacer = Pacer(600, clock=clock, sleep=clock.sleep)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise StatusError(429)
        return "ok"

    with caplog.at_level(logging.WARNING):
        assert with_retries(flaky, attempts=5, pacer=pacer, what="t", sleep=clock.sleep, base_delay=1) == "ok"
    assert len(calls) == 3

    def bad():
        raise StatusError(400)

    with pytest.raises(StatusError):
        with_retries(bad, attempts=5, pacer=pacer, what="t", sleep=clock.sleep)

    def always_limited():
        raise StatusError(429)

    with pytest.raises(StatusError):
        with_retries(always_limited, attempts=3, pacer=pacer, what="t", sleep=clock.sleep, base_delay=1)


def test_a_stalled_call_hits_the_deadline_and_is_retried():
    # A call that never returns (a stalled connection) must not hang the run: the eval
    # baseline once waited 7 hours on one model call whose HTTP timeout never fired.
    clock = FakeClock()
    pacer = Pacer(600, clock=clock, sleep=clock.sleep)
    release = threading.Event()
    calls = []

    def stalls_once():
        calls.append(1)
        if len(calls) == 1:
            release.wait(5)  # stands in for a call that hangs
            return "too late"
        return "ok"

    started = time.monotonic()
    out = with_retries(
        stalls_once, attempts=3, pacer=pacer, what="t", sleep=clock.sleep, base_delay=1, deadline=0.2
    )
    release.set()
    assert out == "ok"
    assert len(calls) == 2
    assert time.monotonic() - started < 2

    def always_stalls():
        release.clear()
        release.wait(5)

    with pytest.raises(DeadlineExceeded):
        with_retries(always_stalls, attempts=2, pacer=pacer, what="t", sleep=clock.sleep, deadline=0.1)
    release.set()


def test_deadline_passes_results_and_errors_through():
    assert call_with_deadline(lambda: 7, 1) == 7

    def bad():
        raise StatusError(400)

    with pytest.raises(StatusError):
        call_with_deadline(bad, 1)


def test_disk_cache_roundtrip_and_disable(tmp_path):
    cache = DiskCache(tmp_path)
    key = DiskCache.key(op="generate", prompt="x")
    assert cache.get(key) is None
    cache.put(key, {"text": "{}"})
    assert cache.get(key) == {"text": "{}"}
    off = DiskCache(tmp_path, enabled=False)
    assert off.get(key) is None
    assert DiskCache.key(a=1, b=2) == DiskCache.key(b=2, a=1)


def test_schema_is_inlined_for_the_provider():
    class Inner(BaseModel):
        name: str

    class Outer(BaseModel):
        items: list[Inner]

    schema = inline_json_schema(Outer)
    assert "$ref" not in str(schema) and "$defs" not in schema
    assert schema["properties"]["items"]["items"]["properties"]["name"]["type"] == "string"


def test_gemini_client_needs_a_key():
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        get_llm(Settings(_env_file=None, gemini_api_key=SecretStr("")))


def test_key_is_never_shown_in_settings_repr():
    settings = Settings(_env_file=None, gemini_api_key=SecretStr("secret-value-123"))
    assert "secret-value-123" not in repr(settings)
    assert "secret-value-123" not in str(settings.model_dump())


def test_fake_provider_is_selectable():
    llm = get_llm(Settings(_env_file=None, llm_provider="fake"))
    vectors = llm.embed(["bid validity period", "bid validity"], kind="document")
    assert len(vectors) == 2 and len(vectors[0]) == 768

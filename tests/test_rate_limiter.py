"""Tests for the per-person limit in a sliding window of time."""

from datetime import timedelta

import pytest

from dimasagent.bot import rate_limiter
from dimasagent.bot.rate_limiter import RateLimiter


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> dict[str, float]:
    """A clock the test moves by hand."""
    fake_clock = {"now": 1000.0}
    monkeypatch.setattr(rate_limiter.time, "monotonic", lambda: fake_clock["now"])
    return fake_clock


def test_events_over_the_limit_are_refused(clock: dict[str, float]) -> None:
    """Two per minute: the third one in the same minute is refused."""
    limiter = RateLimiter(2, timedelta(minutes=1))

    assert [limiter.allow(111) for _ in range(3)] == [True, True, False]


def test_the_window_slides(clock: dict[str, float]) -> None:
    """Once the first event is a minute old, there is room again."""
    limiter = RateLimiter(2, timedelta(minutes=1))
    limiter.allow(111)
    clock["now"] += 30
    limiter.allow(111)

    clock["now"] += 31

    assert limiter.allow(111) is True


def test_refused_events_do_not_count(clock: dict[str, float]) -> None:
    """Insisting while refused does not push the person's turn further away."""
    limiter = RateLimiter(1, timedelta(minutes=1))
    limiter.allow(111)
    for _ in range(5):
        limiter.allow(111)

    clock["now"] += 61

    assert limiter.allow(111) is True


def test_each_person_has_their_own_count(clock: dict[str, float]) -> None:
    """One person's messages never block another's."""
    limiter = RateLimiter(1, timedelta(minutes=1))
    limiter.allow(111)

    assert limiter.allow(222) is True

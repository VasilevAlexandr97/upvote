import pytest

from upvote.delay import RandomDelay


def test_random_delay_sleeps_for_generated_interval() -> None:
    pauses: list[float] = []
    delay = RandomDelay(1, 3, rng=lambda low, high: 2.5, sleep_for=pauses.append)

    delay.wait()

    assert pauses == [2.5]


def test_random_delay_sleep_alias_waits() -> None:
    pauses: list[float] = []
    delay = RandomDelay(0.5, 1.5, rng=lambda low, high: 1.25, sleep_for=pauses.append)

    delay.sleep()

    assert pauses == [1.25]


@pytest.mark.parametrize(("min_seconds", "max_seconds"), [(-1, 2), (2, 1)])
def test_random_delay_rejects_invalid_range(
    min_seconds: float, max_seconds: float
) -> None:
    with pytest.raises(ValueError, match="Invalid delay range"):
        RandomDelay(min_seconds, max_seconds)

from collections.abc import Callable
from random import uniform
from time import sleep


class RandomDelay:
    """Human-like pause between browser actions."""

    def __init__(
        self,
        min_seconds: float = 0.5,
        max_seconds: float = 2.0,
        *,
        rng: Callable[[float, float], float] = uniform,
        sleep_for: Callable[[float], None] = sleep,
    ) -> None:
        if min_seconds < 0 or max_seconds < min_seconds:
            raise ValueError("Invalid delay range.")

        self.min_seconds = min_seconds
        self.max_seconds = max_seconds
        self._rng = rng
        self._sleep_for = sleep_for

    def wait(self) -> None:
        self._sleep_for(self._rng(self.min_seconds, self.max_seconds))

    def sleep(self) -> None:
        """Alias for :meth:`wait`."""
        self.wait()

"""Cap how many times each person can do something in a sliding window of time.

Used for messages (each one costs an LLM call) and for tickets. The window
slides: "10 per minute" means at most 10 in any 60 seconds, not per clock minute.
"""

import time
from collections import deque
from datetime import timedelta


class RateLimiter:
    """Counts each person's recent events and refuses the ones over the limit."""

    def __init__(self, max_events: int, window: timedelta) -> None:
        """Allow at most max_events per person in any period as long as the window."""
        self.max_events = max_events
        self.window_seconds = window.total_seconds()
        self.event_times_by_person: dict[int, deque[float]] = {}

    def allow(self, person_id: int) -> bool:
        """Record a new event of this person and tell whether it is within the limit; refused events are not recorded."""
        now = time.monotonic()
        event_times = self.event_times_by_person.setdefault(person_id, deque())
        while event_times and now - event_times[0] >= self.window_seconds:
            event_times.popleft()
        if len(event_times) >= self.max_events:
            return False
        event_times.append(now)
        return True

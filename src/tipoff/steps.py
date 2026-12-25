"""A record of what a check does. The page shows it while it's happening, and afterwards."""

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from tipoff.models import Problem


class Steps:
    def __init__(self, save: Callable[[list[dict]], None] = lambda steps: None):
        self.all: list[dict] = []
        self._save = save
        self._lock = threading.Lock()  # sources are asked at the same time

    @contextmanager
    def step(self, about: str, says: str, who: str = "") -> Iterator[dict]:
        """Do one step inside `with`, and set its "says" to what came out. A problem is noted and goes on."""
        step = {"about": about, "who": who, "says": says, "state": "doing"}
        with self._lock:
            self.all.append(step)
            self._save(self.all)
        after = {"state": "problem", "says": "Something went wrong inside Tipoff."}
        try:
            yield step
            after = {"state": "done"}
        except Problem as problem:
            after["says"] = str(problem)
            raise
        finally:
            with self._lock:
                step.update(after)
                self._save(self.all)

"""A cancellation signal scoped to one desktop operation."""

from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event, Lock


class Cancelled(Exception):
    pass


current = ContextVar("studio_cancellation", default=None)


class Cancellation:
    def __init__(self):
        self.event = Event()
        self.lock = Lock()

    @property
    def requested(self):
        return self.event.is_set()

    def request(self):
        with self.lock:
            self.event.set()

    def check(self):
        if self.requested:
            raise Cancelled("사용자 중단")

    @contextmanager
    def scope(self):
        marker = current.set(self)
        try:
            yield
        finally:
            current.reset(marker)


def check():
    signal = current.get()
    if signal:
        signal.check()


@contextmanager
def commit():
    signal = current.get()
    if not signal:
        yield
        return
    with signal.lock:
        signal.check()
        yield

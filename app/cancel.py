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
        self.interrupts = set()

    @property
    def requested(self):
        return self.event.is_set()

    def request(self):
        with self.lock:
            self.event.set()
            callbacks = tuple(self.interrupts)
        for callback in callbacks:
            try:
                callback()
            except OSError:
                pass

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

    @contextmanager
    def interrupt(self, callback):
        with self.lock:
            self.check()
            self.interrupts.add(callback)
        try:
            yield
        finally:
            with self.lock:
                self.interrupts.discard(callback)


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

"""Calls confined to one thread of their own.

Some vendor libraries must be called from one thread only, with one call at a
time (libximc of the Standa stage controllers: its device handles are not safe
across threads). The daemon calls an instrument from its lane and from a
running measurement, so such an instrument hands every library call to its
Confined: they run in its thread in the order they come, and each caller gets
its result or its error as if it had made the call itself.
"""

import queue
import threading
from typing import Any, Callable, Optional

from thzdaq_instruments.errors import InstrumentConnectionError, InstrumentTimeoutError

TIMEOUT = 10.0  # s a call may take before its caller gives up on it


class _Call:
    def __init__(self, fn: Callable[..., Any], args: tuple):
        self.fn = fn
        self.args = args
        self.done = threading.Event()
        self.result: Any = None
        self.error: Optional[BaseException] = None


class Confined:
    """One thread that makes every call given to it, in order."""

    def __init__(self, name: str, timeout: float = TIMEOUT):
        self.name = name
        self.timeout = timeout
        self._queue: "queue.Queue[Optional[_Call]]" = queue.Queue()
        self._lock = threading.Lock()
        self._closed = False
        self._thread = threading.Thread(target=self._loop, name=name, daemon=True)
        self._thread.start()

    def __repr__(self):
        return f"Confined({self.name!r})"

    @property
    def thread(self) -> threading.Thread:
        return self._thread

    def call(
        self, fn: Callable[..., Any], *args: Any, timeout: Optional[float] = None
    ) -> Any:
        """fn(*args) in the thread: its result, or its error raised here. A
        call that does not end in the timeout raises InstrumentTimeoutError;
        it goes on in the thread, and the calls after it wait for it."""
        if threading.current_thread() is self._thread:
            return fn(*args)  # a call made by a call: it is in the thread already
        call = _Call(fn, args)
        with self._lock:
            if self._closed:
                raise InstrumentConnectionError(f"{self.name}: closed")
            self._queue.put(call)
        wait = self.timeout if timeout is None else timeout
        if not call.done.wait(wait):
            raise InstrumentTimeoutError(f"{self.name}: no answer in {wait:g} s")
        if call.error is not None:
            raise call.error
        return call.result

    def close(self, timeout: Optional[float] = None) -> None:
        """End the thread once the calls given before have been made; a call
        after it fails. Waits for the thread at most the timeout."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._queue.put(None)
        if threading.current_thread() is not self._thread:
            self._thread.join(self.timeout if timeout is None else timeout)

    def _loop(self) -> None:
        while True:
            call = self._queue.get()
            if call is None:
                return
            try:
                call.result = call.fn(*call.args)
            except Exception as e:  # handed to the caller, raised there
                call.error = e
            finally:
                call.done.set()
            del call

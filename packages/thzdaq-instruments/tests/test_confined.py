import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from thzdaq_instruments.errors import InstrumentConnectionError, InstrumentTimeoutError
from thzdaq_instruments.transport.confined import Confined


@pytest.fixture
def confined():
    calls = Confined("test library")
    yield calls
    calls.close()


def test_calls_from_many_threads_run_in_its_one_thread(confined):
    seen = []

    def note(index):
        seen.append((index, threading.get_ident()))
        return index * 2

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda i: confined.call(note, i), range(50)))
    assert results == [i * 2 for i in range(50)]
    assert {ident for _, ident in seen} == {confined.thread.ident}
    assert confined.thread.ident != threading.get_ident()


def test_calls_run_in_the_order_given(confined):
    seen = []
    for index in range(20):
        confined.call(seen.append, index)
    assert seen == list(range(20))


def test_an_error_is_raised_in_the_caller(confined):
    def fail():
        raise ValueError("refused")

    with pytest.raises(ValueError, match="refused"):
        confined.call(fail)
    assert confined.call(lambda: 3) == 3  # it goes on


def test_a_call_made_by_a_call_runs_at_once(confined):
    assert confined.call(lambda: confined.call(lambda: 5)) == 5


def test_a_call_that_hangs_times_out_and_the_next_waits_for_it(confined):
    release = threading.Event()
    with pytest.raises(InstrumentTimeoutError):
        confined.call(release.wait, timeout=0.01)
    release.set()
    assert confined.call(lambda: "after") == "after"


def test_close_makes_the_calls_given_and_refuses_later_ones():
    confined = Confined("closing")
    seen = []
    confined.call(seen.append, 1)
    confined.close()
    assert seen == [1]
    assert not confined.thread.is_alive()
    with pytest.raises(InstrumentConnectionError):
        confined.call(seen.append, 2)
    confined.close()  # once is enough

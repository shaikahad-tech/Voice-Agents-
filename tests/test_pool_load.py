import multiprocessing
import os

from bench.pool_load import usage


def test_a_worker_that_died_does_not_stop_the_measurement():
    gone = multiprocessing.get_context("spawn").Process(target=int)
    gone.start()
    gone.join()
    cpu = {}
    assert usage([os.getpid(), gone.pid, None], cpu) > 1
    assert list(cpu) == [os.getpid()]

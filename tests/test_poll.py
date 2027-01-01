import pytest

from ipx.errors import ApiError, IpxError
from ipx.http import MAX_POLL_FAILURES, poll


def run(*results):
    feed = iter(results)

    def fn():
        item = next(feed)
        if isinstance(item, Exception):
            raise item
        return item

    return poll(fn, done=lambda r: r == "done", interval=0)


def test_blips_do_not_abandon_the_job():
    drop, busy, down = IpxError("connection lost"), ApiError(429, "slow"), ApiError(502, "bad gateway")
    assert run(drop, busy, down, "pending", *[drop] * (MAX_POLL_FAILURES - 1), "done") == "done"


def test_lasting_outage_is_reported():
    with pytest.raises(IpxError, match="lost"):
        run(*[IpxError("connection lost")] * MAX_POLL_FAILURES)


@pytest.mark.parametrize("status", [401, 402, 404])
def test_permanent_answers_are_not_retried(status):
    with pytest.raises(ApiError):
        run(ApiError(status, "no"), "done")

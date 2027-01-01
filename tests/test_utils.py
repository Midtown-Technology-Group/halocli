from __future__ import annotations

from itertools import product

import pytest

from halocli.errors import HaloCLIError, classify_error, diagnose_permission_failure
from halocli.utils import coerce_batch_response, list_all, normalize_halo_result


class DotDictLike(dict):
    pass


class ObjectPage:
    def __init__(self) -> None:
        self.clients = [{"id": 1}, {"id": 2}]
        self.record_count = 3


class StatusError(Exception):
    def __init__(self, status_code: int, text: str = "", retry_after: str | None = None) -> None:
        self.status_code = status_code
        self.text = text
        self.retry_after = retry_after
        super().__init__(f"HTTP {status_code}: {text}")


def test_normalize_halo_result_recurses_dicts_lists_and_objects() -> None:
    payload = DotDictLike({"ticket": DotDictLike({"id": 7}), "items": [DotDictLike({"id": 8})]})

    assert normalize_halo_result(payload) == {"ticket": {"id": 7}, "items": [{"id": 8}]}


@pytest.mark.asyncio
async def test_list_all_clamps_page_size_and_respects_max_records() -> None:
    calls: list[dict] = []

    async def fetch(**kwargs):
        calls.append(kwargs)
        if kwargs["page_no"] == 1:
            return ObjectPage()
        return {"clients": [{"id": 3}], "record_count": 3}

    rows = await list_all(fetch, page_size=500, max_records=2)

    assert rows == [{"id": 1}, {"id": 2}]
    assert calls[0]["page_size"] == 100


@pytest.mark.asyncio
@pytest.mark.parametrize("size", range(1, 6))
async def test_cursor_matches_distinct_feed_prefixes(size: int) -> None:
    """Exhaust short descending feeds, independently marking each original row."""
    ids = range(size, 0, -1)
    limits = [None, *range(1, size + 2)]
    for copies, width in product(product((1, 2), repeat=size), range(1, 5)):
        stream = [{"id": i, "copy": j} for i, count in zip(ids, copies) for j in range(count)]
        for limit, budget, total in product(limits, (1, 2, None), (size, None)):
            pages: list[list[dict]] = []

            async def fetch(*, count, older_than_id=None):
                assert count == width
                assert budget is None or len(pages) < budget
                if pages:
                    assert len(pages[-1]) == width
                    assert older_than_id == pages[-1][-1]["id"]
                    assert limit is None or size - older_than_id + 1 < limit
                else:
                    assert older_than_id is None
                eligible = [r for r in stream if older_than_id is None or r["id"] < older_than_id]
                pages.append(eligible[:count])
                return {"feed": pages[-1], "record_count": total}

            stats: dict = {}
            actual = await list_all(
                fetch,
                cursor_paging=True,
                page_size=width,
                max_records=limit,
                max_pages=budget,
                stats=stats,
            )
            # The exclusive cursor always exposes the original before any copy.
            originals = [r for page in pages for r in page if r["copy"] == 0]
            expected = originals[:limit]
            full = len(pages[-1]) == width
            case = (copies, width, limit, budget, total)
            assert actual == expected, case
            assert stats["returned"] == len(expected), case
            assert not full or len(expected) == limit or len(pages) == budget, case
            truncated = len(expected) < size or (total is None and full)
            assert stats["truncated"] is truncated, case


def test_coerce_batch_response_extracts_named_list() -> None:
    assert coerce_batch_response({"tickets": [{"id": 10}], "record_count": 1}) == [{"id": 10}]


@pytest.mark.parametrize(
    ("status_code", "category"),
    [
        (400, "validation"),
        (401, "auth"),
        (403, "permission"),
        (404, "not_found"),
        (429, "rate_limit"),
        (500, "server"),
    ],
)
def test_classify_error_maps_status_codes(status_code: int, category: str) -> None:
    err = classify_error(StatusError(status_code, "body", retry_after="9"), endpoint="/api/Client")

    assert isinstance(err, HaloCLIError)
    assert err.category == category
    if status_code == 429:
        assert err.retry_after == 9


def test_permission_diagnostic_mentions_feature_access_for_client_403() -> None:
    err = classify_error(StatusError(403, "Forbidden"), endpoint="/api/Client")

    assert "feature-access" in diagnose_permission_failure(err)


def test_timeout_exceptions_classify_even_without_a_message() -> None:
    """Timeouts can reach us with an empty message, and that must not matter.

    Live evidence: a 30s profile timeout against a multi-megabyte report
    rendered as {"category": "unknown", "error": ""} because text matching on
    str(exc) never sees the word "timeout". (httpx.ReadTimeout itself cannot be
    constructed without a message — the empty shape arrives from httpcore,
    mapped through httpx.)
    """

    class ReadTimeout(Exception):
        pass  # name matches httpx.ReadTimeout; message deliberately empty

    builtin = classify_error(TimeoutError())
    named = classify_error(ReadTimeout())
    control = classify_error(RuntimeError(""))

    assert builtin.category == "timeout"
    assert named.category == "timeout"
    assert "ReadTimeout" in str(named), named
    # A message-less non-timeout still classifies as unknown, not timeout...
    assert control.category == "unknown"
    # ...but its message is never empty: it falls back to the exception type.
    assert str(control)


def test_timeout_message_keeps_exception_detail() -> None:
    err = classify_error(TimeoutError("connect timeout"), endpoint="/api/Report/1")

    assert err.category == "timeout"
    assert "connect timeout" in str(err)
    assert "(timeout)" not in str(err)  # no HTTP status: none is claimed

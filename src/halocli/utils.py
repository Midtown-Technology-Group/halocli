from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Awaitable, Callable


MAX_PAGE_SIZE = 100

# Default record ceiling for `halocli <resource> list`. Halo's /Tickets alone holds
# 137k records (~18 min of paging at 0.8s/page), so an unbounded default would make
# a bare `list` invocation appear to hang. Operators opt into the full fetch with --all.
DEFAULT_LIST_LIMIT = 500


@dataclass
class PageResult:
    items: list[dict]
    list_key: str | None
    record_count: int | None


def normalize_halo_result(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {key: normalize_halo_result(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [normalize_halo_result(item) for item in value]
    if hasattr(value, "__dict__"):
        return {
            key: normalize_halo_result(item)
            for key, item in vars(value).items()
            if not key.startswith("_")
        }
    return value


def clamp_page_size(page_size: int) -> int:
    return max(1, min(int(page_size), MAX_PAGE_SIZE))


def parse_page_result(result: Any, *, list_key: str | None = None) -> PageResult:
    data = normalize_halo_result(result)
    if isinstance(data, list):
        return PageResult(items=data, list_key=None, record_count=None)
    if not isinstance(data, dict):
        return PageResult(items=[], list_key=None, record_count=0)

    raw_items, detected_key = _first_list(data, list_key)
    items = [normalize_halo_result(item) for item in (raw_items or [])]
    # A page length is not a collection total. Unknown totals require a
    # short/empty page or an explicit caller ceiling to stop the walk.
    record_count = data.get("record_count")
    if isinstance(record_count, bool) or (
        isinstance(record_count, float)
        and (not math.isfinite(record_count) or not record_count.is_integer())
    ):
        record_count = None
    try:
        record_count = int(record_count) if record_count is not None else None
    except (TypeError, ValueError, OverflowError):
        record_count = None
    if record_count is not None and record_count < 0:
        record_count = None
    return PageResult(items=items, list_key=detected_key, record_count=record_count)


def coerce_batch_response(result: Any) -> list[dict]:
    page = parse_page_result(result)
    if page.items:
        return page.items
    data = normalize_halo_result(result)
    if isinstance(data, dict) and data:
        return [data]
    return []


async def list_all(
    fetch: Callable[..., Awaitable[Any]],
    *,
    page_size: int = MAX_PAGE_SIZE,
    max_pages: int | None = None,
    max_records: int | None = None,
    list_key: str | None = None,
    stats: dict[str, Any] | None = None,
    cursor_paging: bool = False,
    **params: Any,
) -> list[dict]:
    """Fetch pages until exhausted or a limit is hit.

    ``stats`` (optional, caller-owned) is populated with ``record_count`` (what
    Halo reports as the total), ``returned`` and ``truncated``. Truncation is
    reported rather than implied: a caller that stopped at a limit must be able
    to tell "these are all the records" from "these are the first N".

    ``paging_ignored`` (set only when it happens) reports that Halo repeated a
    page instead of advancing — some endpoints ignore ``page_no``/``pageinate``
    entirely (issue #24: /CRMNote answers every page with page 1). The repeated
    page is never appended. Unless the caller already pinned ``count``, one
    bounded recovery follows the documented workaround: a single fetch whose
    ``count`` cannot exceed the caller's record or page budget. If that also
    repeats, the first page stands and the result is honestly truncated.

    ``cursor_paging=True`` switches to window-cursor walking for streams like
    /Feed where page numbers do not exist at all (see ``_list_cursor``).
    """
    if cursor_paging:
        return await _list_cursor(
            fetch,
            page_size=page_size,
            max_pages=max_pages,
            max_records=max_records,
            list_key=list_key,
            stats=stats,
            **params,
        )
    rows: list[dict] = []
    safe_page_size = clamp_page_size(page_size)
    page_no = 1
    record_count: int | None = None
    stopped_at_limit = False
    paging_ignored = False
    prev_signature: str | None = None
    count_pinned = "count" in params
    while True:
        if max_pages is not None and page_no > max_pages:
            stopped_at_limit = True
            break
        page = parse_page_result(
            await fetch(pageinate=True, page_no=page_no, page_size=safe_page_size, **params),
            list_key=list_key,
        )
        if page.record_count is not None:
            record_count = page.record_count
        if not page.items:
            break
        signature = _page_signature(page.items)
        if prev_signature is not None and signature == prev_signature:
            # The server handed back the previous page verbatim: paging params
            # are ignored here. Never append the duplicate (issue #24).
            paging_ignored = True
            recovery_count = record_count
            if recovery_count is not None and max_records is not None:
                recovery_count = min(recovery_count, max_records)
            if recovery_count is not None and max_pages is not None:
                remaining_pages = max(0, max_pages - page_no)
                recovery_count = min(
                    recovery_count,
                    len(rows) + remaining_pages * safe_page_size,
                )
            if not count_pinned and recovery_count is not None and recovery_count > len(rows):
                # One bounded recovery attempt: fetch everything as a single
                # page, up to the caller's original resource limits.
                retry = parse_page_result(
                    await fetch(
                        pageinate=True,
                        page_no=1,
                        page_size=safe_page_size,
                        count=recovery_count,
                        **params,
                    ),
                    list_key=list_key,
                )
                if len(retry.items) > len(rows):
                    rows = retry.items[:recovery_count]
                    if retry.record_count is not None:
                        record_count = retry.record_count
                    if max_records is not None and len(rows) > max_records:
                        rows = rows[:max_records]
                        stopped_at_limit = True
            break
        prev_signature = signature
        for index, item in enumerate(page.items):
            rows.append(item)
            if max_records is not None and len(rows) >= max_records:
                # An entirely consumed short page proves exhaustion even
                # when its final row lands exactly on the caller ceiling.
                stopped_at_limit = (
                    record_count is not None
                    or index < len(page.items) - 1
                    or len(page.items) >= safe_page_size
                )
                break
        if stopped_at_limit:
            break
        if record_count is not None:
            if len(rows) >= record_count:
                break
        elif len(page.items) < safe_page_size:
            break
        page_no += 1
    if stats is not None:
        stats["record_count"] = record_count
        stats["returned"] = len(rows)
        # Truncated covers three honest stops: a caller limit with more to
        # fetch, a page that came back empty while Halo's total is unmet, and
        # a paging-ignored endpoint whose first page is all that exists.
        # Hitting max_records exactly at the total is a full read.
        stats["truncated"] = (record_count is None and (stopped_at_limit or paging_ignored)) or (
            record_count is not None and len(rows) < record_count
        )
        if paging_ignored:
            stats["paging_ignored"] = True
    return rows


async def _list_cursor(
    fetch: Callable[..., Awaitable[Any]],
    *,
    page_size: int,
    max_pages: int | None,
    max_records: int | None,
    list_key: str | None,
    stats: dict[str, Any] | None,
    **params: Any,
) -> list[dict]:
    """Walk a window cursor (``count`` + ``older_than_id``), not page numbers.

    /Feed evidence (mirror_evidence.json -> feed_cursor_proof): ``count``
    sets the window (``page_size`` is ignored), ``older_than_id`` returns a
    strictly-older DISJOINT window (boundary exclusive), the pageinate trio
    is ignored entirely, and ``count`` has no small cap (500 honored).

    Termination is guaranteed four independent ways — short window (drained),
    a cursor that stops decreasing (server ignored the param), a window whose
    ids are all already seen (stall), and the caller's max_records/max_pages —
    so the non-terminating client-cursor walk Servosity avoided
    (msp-skills #264/#273) cannot occur here. Overlapping rows at a boundary
    are dropped by the seen-set, never duplicated (their #264 symptom).
    """
    # An explicit --param count sets the wire window and the drain threshold.
    window = int(params.pop("count", clamp_page_size(page_size)))
    if window < 1:
        raise ValueError("Feed count must be positive")
    if max_records is not None and max_records < 1:
        raise ValueError("Feed --max-records must be positive")
    rows: list[dict] = []
    record_count: int | None = None
    stopped_at_limit = False
    cursor: int | None = None
    stalled = False
    seen: set[str | None] = set()
    page_no = 0
    while True:
        page_no += 1
        if max_pages is not None and page_no > max_pages:
            stopped_at_limit = True
            break
        fetch_params: dict[str, Any] = {"count": window, **params}
        if cursor is not None:
            fetch_params["older_than_id"] = cursor
        page = parse_page_result(await fetch(**fetch_params), list_key=list_key)
        if page.record_count is not None:
            record_count = page.record_count
        fresh = _fresh_cursor_items(page.items, seen)
        # Check before slicing or stopping: a stale total must not hide a discarded row.
        if record_count is not None and len(rows) + len(fresh) > record_count:
            record_count = None
        if not fresh:
            stalled = bool(page.items)  # repeats mean no progress, empty means drained
            break
        rows.extend(fresh)
        if max_records is not None and len(rows) >= max_records:
            stopped_at_limit = len(rows) > max_records or len(page.items) >= window
            del rows[max_records:]
            break
        if len(page.items) < window:
            break  # drained: last window came back short
        next_cursor = _min_int_id(fresh)
        if next_cursor is None or (cursor is not None and next_cursor >= cursor):
            stalled = True
            break  # ids unusable or cursor not advancing: honest stop
        cursor = next_cursor
    if stats is not None:
        stats["record_count"] = record_count
        stats["returned"] = len(rows)
        stats["truncated"] = (
            stalled
            or (record_count is None and stopped_at_limit)
            or (record_count is not None and len(rows) < record_count)
        )
    return rows


def _fresh_cursor_items(items: list[dict], seen: set[str | None]) -> list[dict]:
    """Keep the first occurrence of each ID, including repeats within a window."""
    fresh = []
    window_ids: set[str | None] = set()
    for item in items:
        raw = item.get("id")
        key = str(raw) if raw is not None else None
        # Preserve ID-less rows together in their first window. They cannot
        # establish progress if a later window repeats them.
        if key in seen or (key is not None and key in window_ids):
            continue
        window_ids.add(key)
        fresh.append(item)
    seen.update(window_ids)
    return fresh


def _min_int_id(items: list[dict]) -> int | None:
    ids: list[int] = []
    for item in items:
        raw = item.get("id")
        if raw is None:
            continue
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    return min(ids) if ids else None


def _page_signature(items: list[dict]) -> str:
    """Stable identity for a page: identical pages mean paging was ignored."""
    return json.dumps(items, sort_keys=True, default=str)


def _first_list(data: dict[str, Any], list_key: str | None) -> tuple[list | None, str | None]:
    if list_key and isinstance(data.get(list_key), list):
        return data[list_key], list_key
    for key, value in data.items():
        if key != "columns" and isinstance(value, list):
            return value, key
    return None, None

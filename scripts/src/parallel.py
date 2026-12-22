"""Run independent jobs on a thread pool and get results back in input order.

    results = ordered_map(fn, items, workers=8)   # == [fn(x) for x in items]

Order never depends on which thread finished first, so merged output is the
same as a sequential run. An exception in one job is re-raised (after the
others finish) unless `on_error` turns it into a result.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Iterable, TypeVar

T = TypeVar("T")


def _guard(error: BaseException) -> bool:
    """A refused model call (no-model switch, unpriced model) always stops the stage: never
    turned into a per-item result by on_error."""
    return any(c.__name__ == "ModelBlocked" for c in type(error).__mro__)

R = TypeVar("R")


def ordered_map(fn: Callable[[T], R], items: Iterable[T], workers: int = 4,
                on_error: Callable[[T, BaseException], R] | None = None) -> list[R]:
    items = list(items)
    if workers <= 1 or len(items) <= 1:
        out = []
        for x in items:
            try:
                out.append(fn(x))
            except Exception as error:  # noqa: BLE001
                if on_error is None or _guard(error):
                    raise
                out.append(on_error(x, error))
        return out
    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as pool:
        futures = [pool.submit(fn, x) for x in items]
        out, first = [], None
        for x, f in zip(items, futures):
            try:
                out.append(f.result())
            except Exception as error:  # noqa: BLE001
                if on_error is None or _guard(error):
                    first = first or error
                    out.append(None)
                else:
                    out.append(on_error(x, error))
        if first is not None:
            raise first
        return out

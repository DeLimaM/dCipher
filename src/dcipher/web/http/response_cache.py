"""Memory of the responses already computed."""

import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from .response import REVALIDATED, Response

MAX_CACHED_RESPONSE_BYTES = 128_000_000


class ResponseCache:
    """Responses already computed, the least recently served removed first.

    A finished trip no longer changes: its answer is worth keeping. Keys contain the file version and the statuses, so a
    recomputed trip (`redecode --overwrite`) or a lifted badge never finds its old
    response there.
    """

    def __init__(self, max_bytes: int = MAX_CACHED_RESPONSE_BYTES) -> None:
        self.max_bytes = max_bytes
        self.size = 0
        self._entries: OrderedDict[tuple[Any, ...], Response] = OrderedDict()
        self._lock = threading.Lock()

    def fetch(self, key: tuple[Any, ...], compute: Callable[[], Response]) -> Response:
        """The response stored under `key`, computed by `compute` if missing; only its compressed body is kept."""
        with self._lock:
            found = self._entries.get(key)
            if found is not None:
                self._entries.move_to_end(key)
                return found
        # Outside the lock: other requests do not wait for it.
        response = compute()
        if response.gz is not None:
            response.body = b""
        response.headers.update(REVALIDATED)
        with self._lock:
            previous = self._entries.pop(key, None)
            self.size -= previous.size() if previous else 0
            self._entries[key] = response
            self.size += response.size()
            while self.size > self.max_bytes:
                _, oldest = self._entries.popitem(last=False)
                self.size -= oldest.size()
        return response

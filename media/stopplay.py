import threading
from collections.abc import Iterator
from contextlib import contextmanager


def mute_chunk(chunk: bytes, first: int, interval: tuple[int, int]) -> bytes:
    """把 chunk（覆盖原文件坐标 [first, first+len(chunk))）与受限区间的实际字节交集归零。"""
    lo, hi = interval
    start = max(first, lo)
    end = min(first + len(chunk) - 1, hi)
    if start > end:
        return chunk
    head = start - first
    tail = end - first + 1
    return chunk[:head] + b'\x00' * (tail - head) + chunk[tail:]


@contextmanager
def mute_write(chunk: bytes, first: int, interval: tuple[int, int]) -> Iterator[bytes]:
    """止放播放地址的写出端：所报区间一律静音。"""
    yield mute_chunk(chunk, first, interval)


class StopRegistry:
    """登记本进程内可止放单的已受理区间与在途原声写出。

    区间在服务启动时从工作区库读回，受理时更新；在途写出只存在于本进程，
    正常重开后不再有待核写出。
    """

    def __init__(self):
        self._lock = threading.RLock()
        self._intervals: dict[int, tuple[int, int]] = {}
        self._inflight: dict[int, list[tuple[int, int]]] = {}

    def locked(self):
        """受理止放时把库更新与区间登记并成一步，与写出端互斥。"""
        return self._lock

    def set_interval(self, review_id: int, first: int, last: int) -> None:
        with self._lock:
            self._intervals[review_id] = (first, last)

    def inflight_intersects(self, review_id: int, first: int, last: int) -> bool:
        with self._lock:
            return any(start <= last and first <= end
                       for start, end in self._inflight.get(review_id, ()))

    @contextmanager
    def write_guard(self, review_id: int, chunk: bytes, first: int) -> Iterator[bytes]:
        """原乙地址的写出端：受理前登记在途区间，受理后按实际交集静音。"""
        last = first + len(chunk) - 1
        token = None
        with self._lock:
            interval = self._intervals.get(review_id)
            if interval is None:
                self._inflight.setdefault(review_id, []).append((first, last))
                token = (first, last)
                prepared = chunk
            else:
                prepared = mute_chunk(chunk, first, interval)
        try:
            yield prepared
        finally:
            if token is not None:
                with self._lock:
                    entries = self._inflight.get(review_id)
                    if entries is not None and token in entries:
                        entries.remove(token)
                        if not entries:
                            self._inflight.pop(review_id, None)

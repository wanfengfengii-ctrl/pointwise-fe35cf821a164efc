import re
from dataclasses import dataclass


class InvalidRange(ValueError):
    def __init__(self, total: int):
        super().__init__('字节范围无效或超出原稿总长')
        self.total = total


@dataclass(frozen=True)
class ByteSpan:
    first: int
    last: int
    total: int
    partial: bool

    @property
    def length(self) -> int:
        return self.last - self.first + 1

    @property
    def content_range(self) -> str:
        return f'bytes {self.first}-{self.last}/{self.total}'


def _bounded_number(text: str, bound: int) -> int:
    digits = text.lstrip('0') or '0'
    if len(digits) > len(str(bound)):
        return bound
    return min(int(digits), bound)


def resolve_byte_range(header: str | None, total: int) -> ByteSpan:
    if total <= 0:
        raise InvalidRange(total)
    if header is None:
        return ByteSpan(0, total - 1, total, False)

    match = re.fullmatch(r'bytes=([0-9]*)-([0-9]*)', header.strip(), flags=re.IGNORECASE)
    if match is None:
        raise InvalidRange(total)
    first_text, last_text = match.groups()
    if not first_text:
        suffix = _bounded_number(last_text, total)
        if suffix == 0:
            raise InvalidRange(total)
        return ByteSpan(total - suffix, total - 1, total, True)

    first = _bounded_number(first_text, total)
    last = _bounded_number(last_text, total - 1) if last_text else total - 1
    if first >= total or last < first:
        raise InvalidRange(total)
    return ByteSpan(first, last, total, True)

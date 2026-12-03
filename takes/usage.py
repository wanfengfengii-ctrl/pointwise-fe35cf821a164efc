import sqlite3
from dataclasses import dataclass

from edition.layout import is_current_take
from media.delivery import has_incomplete_delivery
from review.session import has_open_selection


@dataclass(frozen=True)
class TakeUsage:
    current: bool
    open_review: bool
    incomplete_delivery: bool


def inspect_take_usage(db: sqlite3.Connection, take_id: int) -> TakeUsage:
    return TakeUsage(
        current=is_current_take(db, take_id),
        open_review=has_open_selection(db, take_id),
        incomplete_delivery=has_incomplete_delivery(db, take_id),
    )

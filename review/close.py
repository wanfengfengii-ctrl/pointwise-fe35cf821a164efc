import sqlite3
from dataclasses import dataclass, replace

from edition.workspace import write_transaction
from review.session import ReviewSession, get_review


@dataclass(frozen=True)
class CloseResult:
    review: ReviewSession
    changed: bool


def close_review(db: sqlite3.Connection, review_id: int) -> CloseResult:
    with write_transaction(db):
        review = get_review(db, review_id)
        if review.closed:
            return CloseResult(review, False)
        db.execute('UPDATE reviews SET closed = 1 WHERE id = ?', (review_id,))
        return CloseResult(replace(review, closed=True), True)

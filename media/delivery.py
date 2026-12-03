import sqlite3
from dataclasses import dataclass

from media.ranges import ByteSpan
from media.resolve import MediaSource


@dataclass(frozen=True)
class Delivery:
    id: int
    source: MediaSource
    span: ByteSpan


def record_acceptance(db: sqlite3.Connection, source: MediaSource, span: ByteSpan) -> Delivery:
    if source.file_size != span.total:
        raise ValueError('媒体来源与所承诺区间的总长不一致')
    result = db.execute(
        '''INSERT INTO deliveries(review_id, lane, take_id, first_byte, last_byte, file_size, state)
           VALUES (?, ?, ?, ?, ?, ?, 'accepted')''',
        (source.review_id, source.lane, source.take_id, span.first, span.last, span.total),
    )
    return Delivery(result.lastrowid, source, span)


def record_completion(db: sqlite3.Connection, delivery_id: int, *, written: bool) -> None:
    state = 'complete' if written else 'aborted'
    db.execute(
        "UPDATE deliveries SET state = ? WHERE id = ? AND state = 'accepted'",
        (state, delivery_id),
    )


def has_incomplete_delivery(db: sqlite3.Connection, take_id: int) -> bool:
    return db.execute(
        "SELECT 1 FROM deliveries WHERE take_id = ? AND state = 'accepted' LIMIT 1",
        (take_id,),
    ).fetchone() is not None

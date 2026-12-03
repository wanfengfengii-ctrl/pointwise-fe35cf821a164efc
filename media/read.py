import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler

from edition.workspace import write_transaction
from media.delivery import Delivery, record_acceptance, record_completion
from media.ranges import resolve_byte_range
from media.resolve import resolve_media_source
from media.response import MediaResponse, prepare_response, write_response
from takes.assets import read_asset


@dataclass(frozen=True)
class ReadOutcome:
    delivery: Delivery
    response: MediaResponse


def accept_read(db: sqlite3.Connection, review_id: int, lane: str, range_header: str | None) -> ReadOutcome:
    with write_transaction(db):
        source = resolve_media_source(db, review_id, lane)
        span = resolve_byte_range(range_header, source.file_size)
        delivery = record_acceptance(db, source, span)
        outcome = ReadOutcome(delivery, prepare_response(span))
    return outcome


def serve_read(db: sqlite3.Connection, handler: BaseHTTPRequestHandler, review_id: int, lane: str,
               range_header: str | None, *, before_body: Callable[[Delivery], None] | None = None) -> ReadOutcome:
    outcome = accept_read(db, review_id, lane, range_header)
    delivery = outcome.delivery
    span = delivery.span
    written = False
    try:
        notify = None
        if before_body is not None:
            def notify():
                before_body(delivery)

        with closing(read_asset(db, delivery.source.take_id, span.first, span.length)) as chunks:
            write_response(handler, outcome.response, chunks, before_body=notify)
        written = True
    finally:
        with write_transaction(db):
            record_completion(db, delivery.id, written=written)
    return outcome

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler

from edition.workspace import write_transaction
from media.delivery import Delivery, record_acceptance, record_completion
from media.ranges import resolve_byte_range
from media.resolve import resolve_stoppable_source, resolve_stopped_source
from media.response import MediaResponse, prepare_response, write_response
from media.stopplay import StopRegistry, mute_write
from takes.assets import read_asset


@dataclass(frozen=True)
class StopRead:
    mode: str  # 'register'：原乙地址受理前登记在途写出；'mute'：止放地址一律静音
    interval: tuple[int, int] | None


@dataclass(frozen=True)
class ReadOutcome:
    delivery: Delivery
    response: MediaResponse
    stop: StopRead | None = None


def accept_read(db: sqlite3.Connection, review_id: int, lane: str, range_header: str | None,
                *, stopped: bool = False) -> ReadOutcome:
    with write_transaction(db):
        if stopped:
            source, interval = resolve_stopped_source(db, review_id)
            stop = StopRead('mute', interval)
        else:
            source, registering = resolve_stoppable_source(db, review_id, lane)
            stop = StopRead('register', None) if registering else None
        span = resolve_byte_range(range_header, source.file_size)
        delivery = record_acceptance(db, source, span)
        outcome = ReadOutcome(delivery, prepare_response(span), stop)
    return outcome


def serve_read(db: sqlite3.Connection, handler: BaseHTTPRequestHandler, review_id: int, lane: str,
               range_header: str | None, *, before_body: Callable[[Delivery], None] | None = None,
               stopped: bool = False, registry: StopRegistry | None = None) -> ReadOutcome:
    outcome = accept_read(db, review_id, lane, range_header, stopped=stopped)
    delivery = outcome.delivery
    span = delivery.span
    guard = None
    if outcome.stop is not None:
        if outcome.stop.mode == 'mute':
            interval = outcome.stop.interval

            def guard(chunk, first, _interval=interval):
                return mute_write(chunk, first, _interval)
        else:
            if registry is None:
                raise RuntimeError('可止放单缺少止放登记器')

            def guard(chunk, first, _registry=registry, _review_id=review_id):
                return _registry.write_guard(_review_id, chunk, first)
    written = False
    try:
        notify = None
        if before_body is not None:
            def notify():
                before_body(delivery)

        with closing(read_asset(db, delivery.source.take_id, span.first, span.length)) as chunks:
            write_response(handler, outcome.response, chunks, before_body=notify, guard=guard)
        written = True
    finally:
        with write_transaction(db):
            record_completion(db, delivery.id, written=written)
    return outcome

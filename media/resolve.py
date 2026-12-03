import sqlite3
from dataclasses import dataclass

from edition.revisions import LANES
from review.session import ReviewUnavailable, get_review
from review.stop import get_stop_order
from takes.assets import asset_available
from takes.catalog import get_take


class MediaUnavailable(LookupError):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class MediaSource:
    review_id: int
    lane: str
    take_id: int
    file_size: int


def resolve_media_source(db: sqlite3.Connection, review_id: int, lane: str) -> MediaSource:
    if lane not in LANES:
        raise MediaUnavailable('没有该对听栏位', 404)
    try:
        review = get_review(db, review_id)
    except ReviewUnavailable as error:
        raise MediaUnavailable(str(error), error.status) from error
    if review.closed:
        raise MediaUnavailable('对听单已结束', 410)
    take = get_take(db, review.selection(lane).take_id)
    if take is None or not asset_available(db, take.id):
        raise MediaUnavailable('这张单的录音无法读取', 404)
    return MediaSource(review.id, lane, take.id, take.file_size)


def resolve_stoppable_source(db: sqlite3.Connection, review_id: int, lane: str) -> tuple[MediaSource, bool]:
    """原播放地址。可止放单的乙栏在受理后拒绝新取段，受理前登记在途写出。"""
    source = resolve_media_source(db, review_id, lane)
    if lane != 'B':
        return source, False
    order = get_stop_order(db, review_id)
    if order is None:
        return source, False
    if order.applied:
        raise MediaUnavailable('原乙地址已止放，请改用止放播放地址', 410)
    return source, True


def resolve_stopped_source(db: sqlite3.Connection, review_id: int) -> tuple[MediaSource, tuple[int, int]]:
    """止放播放地址：受理前不存在，受理后待核或已止放均可播，关单后失效。"""
    try:
        review = get_review(db, review_id)
    except ReviewUnavailable as error:
        raise MediaUnavailable(str(error), error.status) from error
    order = get_stop_order(db, review_id)
    if order is None or not order.applied:
        raise MediaUnavailable('没有该止放播放地址', 404)
    if review.closed:
        raise MediaUnavailable('对听单已结束', 410)
    take = get_take(db, review.selection('B').take_id)
    if take is None or not asset_available(db, take.id):
        raise MediaUnavailable('这张单的录音无法读取', 404)
    return MediaSource(review.id, 'B', take.id, take.file_size), order.byte_interval()

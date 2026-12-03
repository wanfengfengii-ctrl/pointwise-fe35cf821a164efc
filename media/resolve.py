import sqlite3
from dataclasses import dataclass

from edition.revisions import LANES
from review.session import ReviewUnavailable, get_review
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

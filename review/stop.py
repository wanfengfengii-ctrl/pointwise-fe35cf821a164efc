import sqlite3
from dataclasses import dataclass, replace

from edition.workspace import read_transaction, write_transaction
from review.forms import InvalidReviewForm
from review.session import ReviewSession, ReviewUnavailable, get_review, insert_review
from takes.assets import asset_available, read_asset
from takes.catalog import TakeRecord, get_take
from takes.wav import inspect_wav


FRAME_WIDTH = 2  # 可止放乙稿限单声道 16 位整数 PCM，每帧 2 字节


@dataclass(frozen=True)
class StopOrder:
    review_id: int
    data_offset: int
    frames: int
    start: int | None
    end: int | None

    @property
    def applied(self) -> bool:
        return self.start is not None

    def byte_interval(self) -> tuple[int, int]:
        """零基半开帧区间对应的含末端原文件字节区间。"""
        if not self.applied:
            raise ValueError('该单尚未受理止放区间')
        first = self.data_offset + self.start * FRAME_WIDTH
        return first, self.data_offset + self.end * FRAME_WIDTH - 1


@dataclass(frozen=True)
class StopView:
    review_id: int
    revision: str
    start: int | None
    end: int | None
    status: str
    player: str | None

    def as_json(self) -> dict:
        return {'review': self.review_id, 'revision': self.revision, 'start': self.start,
                'end': self.end, 'status': self.status, 'player': self.player}


def get_stop_order(db: sqlite3.Connection, review_id: int) -> StopOrder | None:
    row = db.execute(
        'SELECT data_offset, frames, start_frame, end_frame FROM stop_orders WHERE review_id = ?',
        (review_id,),
    ).fetchone()
    if row is None:
        return None
    return StopOrder(review_id, row['data_offset'], row['frames'], row['start_frame'], row['end_frame'])


def applied_stop_intervals(db: sqlite3.Connection) -> list[tuple[int, int, int]]:
    """读出全部已受理区间（单号、首字节、末字节），供服务启动时重建登记器。"""
    rows = db.execute(
        'SELECT review_id, data_offset, start_frame, end_frame FROM stop_orders '
        'WHERE start_frame IS NOT NULL',
    ).fetchall()
    return [(row['review_id'], row['data_offset'] + row['start_frame'] * FRAME_WIDTH,
             row['data_offset'] + row['end_frame'] * FRAME_WIDTH - 1) for row in rows]


def _locate_data_offset(db: sqlite3.Connection, take: TakeRecord) -> int:
    if not asset_available(db, take.id):
        raise ReviewUnavailable('乙稿录音无法读取，无法开可止放单', status=409)
    content = b''.join(read_asset(db, take.id, 0, take.file_size))
    return inspect_wav(content).data_offset


def open_stop_review(db: sqlite3.Connection, item: str) -> ReviewSession:
    """开可止放单：甲乙照常冻结，乙稿限单声道 16 位整数 PCM/WAV。"""
    with write_transaction(db):
        session = insert_review(db, item)
        take = get_take(db, session.selection('B').take_id)
        if take is None or take.pcm.channels != 1 or take.pcm.sample_bits != 16:
            raise ReviewUnavailable('乙稿不符合单声道 16 位整数 PCM/WAV，无法开可止放单', status=409)
        data_offset = _locate_data_offset(db, take)
        db.execute(
            'INSERT INTO stop_orders(review_id, data_offset, frames) VALUES (?, ?, ?)',
            (session.id, data_offset, take.frames),
        )
    return session


def _view(registry, order: StopOrder, revision: str, closed: bool) -> StopView:
    if not order.applied:
        player = None if closed else f'/media/{order.review_id}/B'
        return StopView(order.review_id, revision, None, None, 'ready', player)
    first, last = order.byte_interval()
    status = 'pending' if registry.inflight_intersects(order.review_id, first, last) else 'stopped'
    player = None if closed else f'/media/{order.review_id}/B/stopped'
    return StopView(order.review_id, revision, order.start, order.end, status, player)


def stop_view(db: sqlite3.Connection, registry, review_id: int) -> StopView:
    with read_transaction(db):
        review = get_review(db, review_id)
        order = get_stop_order(db, review_id)
        if order is None:
            raise ReviewUnavailable('该对听单没有止放查询结果')
        revision = review.selection('B').revision.mark
        closed = review.closed
    return _view(registry, order, revision, closed)


def stop_view_if_stoppable(db: sqlite3.Connection, registry, review_id: int) -> StopView | None:
    with read_transaction(db):
        if get_stop_order(db, review_id) is None:
            return None
    return stop_view(db, registry, review_id)


def apply_stop(db: sqlite3.Connection, registry, review_id: int, start: int, end: int) -> StopView:
    """受理一次止放。库更新与进程内区间登记在登记器锁内并成一步。"""
    with registry.locked():
        with write_transaction(db):
            review = get_review(db, review_id)
            order = get_stop_order(db, review_id)
            if order is None:
                raise ReviewUnavailable('该对听单不能申请止放', status=409)
            if not 0 <= start < end <= order.frames:
                raise InvalidReviewForm('止放帧区间须满足 0 <= 起帧 < 止帧 <= 原乙帧数')
            if order.applied:
                if (order.start, order.end) != (start, end):
                    raise ReviewUnavailable('该单已受理其他止放区间', status=409)
            elif review.closed:
                raise ReviewUnavailable('对听单已结束，无法申请止放', status=409)
            else:
                db.execute(
                    'UPDATE stop_orders SET start_frame = ?, end_frame = ? WHERE review_id = ?',
                    (start, end, review_id),
                )
                order = replace(order, start=start, end=end)
            revision = review.selection('B').revision.mark
            closed = review.closed
        first, last = order.byte_interval()
        registry.set_interval(review_id, first, last)
        status = 'pending' if registry.inflight_intersects(review_id, first, last) else 'stopped'
        player = None if closed else f'/media/{review_id}/B/stopped'
        return StopView(review_id, revision, start, end, status, player)

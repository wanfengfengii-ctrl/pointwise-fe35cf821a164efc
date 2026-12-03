import sqlite3
from dataclasses import dataclass

from edition.layout import get_current_layout
from edition.revisions import LANES, Revision, get_revision
from edition.workspace import read_transaction, write_transaction


class ReviewUnavailable(LookupError):
    def __init__(self, message: str, *, status: int = 404):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class SessionSelection:
    lane: str
    revision: Revision

    @property
    def take_id(self) -> int:
        return self.revision.take_id


@dataclass(frozen=True)
class ReviewSession:
    id: int
    item: str
    closed: bool
    selections: tuple[SessionSelection, ...]

    def selection(self, lane: str) -> SessionSelection:
        for selection in self.selections:
            if selection.lane == lane:
                return selection
        raise ReviewUnavailable('对听单没有这个栏位')


def insert_review(db: sqlite3.Connection, item: str) -> ReviewSession:
    """在开单事务内按当前配对冻结甲乙两稿。"""
    pair = get_current_layout(db, item)
    if pair.a is None or pair.b is None:
        raise ReviewUnavailable('条目尚未备齐甲乙两稿，无法开单', status=409)
    review_id = db.execute('INSERT INTO reviews(item) VALUES (?)', (item,)).lastrowid
    selections = (SessionSelection('A', pair.a), SessionSelection('B', pair.b))
    db.executemany(
        'INSERT INTO review_selections(review_id, item, lane, revision_id) VALUES (?, ?, ?, ?)',
        [(review_id, item, selection.lane, selection.revision.id) for selection in selections],
    )
    return ReviewSession(review_id, item, False, selections)


def open_review(db: sqlite3.Connection, item: str) -> ReviewSession:
    with write_transaction(db):
        return insert_review(db, item)


def get_review(db: sqlite3.Connection, review_id: int) -> ReviewSession:
    with read_transaction(db):
        row = db.execute('SELECT item, closed FROM reviews WHERE id = ?', (review_id,)).fetchone()
        if row is None:
            raise ReviewUnavailable('未找到该对听单')
        rows = db.execute(
            'SELECT lane, revision_id FROM review_selections WHERE review_id = ? ORDER BY lane',
            (review_id,),
        )
        selections = []
        for selection in rows:
            revision = get_revision(db, selection['revision_id'])
            if revision is None:
                raise RuntimeError('对听单的修订记录丢失')
            selections.append(SessionSelection(selection['lane'], revision))
        if tuple(selection.lane for selection in selections) != LANES:
            raise RuntimeError('对听单的两栏记录不完整')
        return ReviewSession(review_id, row['item'], bool(row['closed']), tuple(selections))


def has_open_selection(db: sqlite3.Connection, take_id: int) -> bool:
    return db.execute(
        '''SELECT 1 FROM review_selections AS selection
           JOIN reviews AS review ON review.id = selection.review_id
           JOIN revisions AS revision ON revision.id = selection.revision_id
           WHERE revision.take_id = ? AND review.closed = 0 LIMIT 1''',
        (take_id,),
    ).fetchone() is not None

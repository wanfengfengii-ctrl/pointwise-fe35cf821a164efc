import sqlite3
from dataclasses import dataclass


LANES = ('A', 'B')


@dataclass(frozen=True)
class Revision:
    id: int
    item: str
    lane: str
    number: int
    take_id: int
    reason: str

    @property
    def mark(self) -> str:
        return f'{self.lane}{self.number}'

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> 'Revision':
        return cls(row['id'], row['item'], row['lane'], row['number'], row['take_id'], row['reason'])


def append_revision(db: sqlite3.Connection, item: str, lane: str, take_id: int, reason: str) -> Revision:
    number = db.execute(
        'SELECT COALESCE(MAX(number), 0) + 1 FROM revisions WHERE item = ? AND lane = ?',
        (item, lane),
    ).fetchone()[0]
    result = db.execute(
        'INSERT INTO revisions(item, lane, number, take_id, reason) VALUES (?, ?, ?, ?, ?)',
        (item, lane, number, take_id, reason),
    )
    return Revision(result.lastrowid, item, lane, number, take_id, reason)


def get_revision(db: sqlite3.Connection, revision_id: int) -> Revision | None:
    row = db.execute('SELECT * FROM revisions WHERE id = ?', (revision_id,)).fetchone()
    return None if row is None else Revision.from_row(row)

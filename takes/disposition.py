import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class Disposition:
    take_id: int
    state: str


def get_disposition(db: sqlite3.Connection, take_id: int) -> Disposition | None:
    row = db.execute('SELECT state FROM dispositions WHERE take_id = ?', (take_id,)).fetchone()
    return None if row is None else Disposition(take_id, row['state'])


def record_pending(db: sqlite3.Connection, take_id: int) -> Disposition:
    db.execute(
        "INSERT INTO dispositions(take_id, state) VALUES (?, 'pending') ON CONFLICT(take_id) DO NOTHING",
        (take_id,),
    )
    return get_disposition(db, take_id)


def record_reclaimed(db: sqlite3.Connection, take_id: int) -> Disposition:
    db.execute(
        '''INSERT INTO dispositions(take_id, state) VALUES (?, 'reclaimed')
           ON CONFLICT(take_id) DO UPDATE SET state = excluded.state''',
        (take_id,),
    )
    return Disposition(take_id, 'reclaimed')

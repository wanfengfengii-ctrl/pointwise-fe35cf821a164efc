import sqlite3
from dataclasses import dataclass

from edition.revisions import Revision


@dataclass(frozen=True)
class CurrentLayout:
    item: str
    a: Revision | None
    b: Revision | None


def get_current_layout(db: sqlite3.Connection, item: str) -> CurrentLayout:
    rows = db.execute(
        '''SELECT r.* FROM current_layout AS layout
           JOIN revisions AS r ON r.id = layout.revision_id WHERE layout.item = ?''',
        (item,),
    )
    revisions = {row['lane']: Revision.from_row(row) for row in rows}
    return CurrentLayout(item, revisions.get('A'), revisions.get('B'))


def set_current_revision(db: sqlite3.Connection, revision: Revision) -> None:
    db.execute(
        '''INSERT INTO current_layout(item, lane, revision_id) VALUES (?, ?, ?)
           ON CONFLICT(item, lane) DO UPDATE SET revision_id = excluded.revision_id''',
        (revision.item, revision.lane, revision.id),
    )


def is_current_take(db: sqlite3.Connection, take_id: int) -> bool:
    return db.execute(
        '''SELECT 1 FROM current_layout AS layout JOIN revisions AS r ON r.id = layout.revision_id
           WHERE r.take_id = ? LIMIT 1''',
        (take_id,),
    ).fetchone() is not None


def list_items(db: sqlite3.Connection) -> tuple[str, ...]:
    rows = db.execute('SELECT DISTINCT item FROM current_layout ORDER BY item')
    return tuple(row['item'] for row in rows)

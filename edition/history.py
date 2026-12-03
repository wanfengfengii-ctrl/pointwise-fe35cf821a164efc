import sqlite3

from edition.revisions import LANES, Revision


def list_revision_history(db: sqlite3.Connection, item: str, lane: str) -> tuple[Revision, ...]:
    if lane not in LANES:
        raise ValueError('栏位必须为 A 或 B')
    rows = db.execute(
        'SELECT * FROM revisions WHERE item = ? AND lane = ? ORDER BY number',
        (item, lane),
    )
    return tuple(Revision.from_row(row) for row in rows)

import sqlite3
from contextlib import contextmanager
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS takes (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    channels INTEGER NOT NULL CHECK (channels > 0),
    sample_rate INTEGER NOT NULL CHECK (sample_rate > 0),
    sample_bits INTEGER NOT NULL,
    frames INTEGER NOT NULL CHECK (frames > 0),
    file_size INTEGER NOT NULL CHECK (file_size > 0)
);
CREATE TABLE IF NOT EXISTS assets (
    take_id INTEGER PRIMARY KEY REFERENCES takes(id),
    wav BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS revisions (
    id INTEGER PRIMARY KEY,
    item TEXT NOT NULL,
    lane TEXT NOT NULL CHECK (lane IN ('A', 'B')),
    number INTEGER NOT NULL CHECK (number > 0),
    take_id INTEGER NOT NULL REFERENCES takes(id),
    reason TEXT NOT NULL,
    UNIQUE (item, lane, number),
    UNIQUE (item, lane, id)
);
CREATE TABLE IF NOT EXISTS current_layout (
    item TEXT NOT NULL,
    lane TEXT NOT NULL CHECK (lane IN ('A', 'B')),
    revision_id INTEGER NOT NULL,
    PRIMARY KEY (item, lane),
    FOREIGN KEY (item, lane, revision_id) REFERENCES revisions(item, lane, id)
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY,
    item TEXT NOT NULL,
    closed INTEGER NOT NULL DEFAULT 0 CHECK (closed IN (0, 1)),
    UNIQUE (id, item)
);
CREATE TABLE IF NOT EXISTS review_selections (
    review_id INTEGER NOT NULL,
    item TEXT NOT NULL,
    lane TEXT NOT NULL CHECK (lane IN ('A', 'B')),
    revision_id INTEGER NOT NULL,
    PRIMARY KEY (review_id, lane),
    FOREIGN KEY (review_id, item) REFERENCES reviews(id, item),
    FOREIGN KEY (item, lane, revision_id) REFERENCES revisions(item, lane, id)
);
CREATE INDEX IF NOT EXISTS review_selections_revision ON review_selections(revision_id);
CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY,
    review_id INTEGER NOT NULL,
    lane TEXT NOT NULL,
    take_id INTEGER NOT NULL REFERENCES takes(id),
    first_byte INTEGER NOT NULL CHECK (first_byte >= 0),
    last_byte INTEGER NOT NULL CHECK (last_byte >= first_byte),
    file_size INTEGER NOT NULL CHECK (file_size > last_byte),
    state TEXT NOT NULL CHECK (state IN ('accepted', 'complete', 'aborted')),
    FOREIGN KEY (review_id, lane) REFERENCES review_selections(review_id, lane)
);
CREATE INDEX IF NOT EXISTS active_deliveries ON deliveries(take_id) WHERE state = 'accepted';
CREATE TABLE IF NOT EXISTS stop_orders (
    review_id INTEGER PRIMARY KEY REFERENCES reviews(id),
    data_offset INTEGER NOT NULL CHECK (data_offset >= 0),
    frames INTEGER NOT NULL CHECK (frames > 0),
    start_frame INTEGER,
    end_frame INTEGER,
    CHECK ((start_frame IS NULL) = (end_frame IS NULL)),
    CHECK (start_frame IS NULL OR start_frame < end_frame)
);
CREATE TABLE IF NOT EXISTS dispositions (
    take_id INTEGER PRIMARY KEY REFERENCES takes(id),
    state TEXT NOT NULL CHECK (state IN ('pending', 'reclaimed'))
);
CREATE TABLE IF NOT EXISTS workspace_markers (
    name TEXT PRIMARY KEY
);
"""


def open_workspace(path: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


def initialize_workspace(db: sqlite3.Connection) -> None:
    if db.in_transaction:
        raise RuntimeError('Initialize the workspace before opening a transaction')
    db.execute('PRAGMA journal_mode = WAL').fetchone()
    try:
        db.executescript('BEGIN IMMEDIATE;\n' + SCHEMA + '\nCOMMIT;')
    except BaseException:
        db.rollback()
        raise


@contextmanager
def _transaction(db: sqlite3.Connection, begin: str):
    db.execute(begin)
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise


@contextmanager
def read_transaction(db: sqlite3.Connection):
    if db.in_transaction:
        yield db
    else:
        with _transaction(db, 'BEGIN'):
            yield db


@contextmanager
def write_transaction(db: sqlite3.Connection):
    if not db.in_transaction:
        with _transaction(db, 'BEGIN IMMEDIATE'):
            yield db
        return

    db.execute('SAVEPOINT workspace_write')
    try:
        yield db
    except BaseException:
        db.execute('ROLLBACK TO workspace_write')
        db.execute('RELEASE workspace_write')
        raise
    else:
        db.execute('RELEASE workspace_write')

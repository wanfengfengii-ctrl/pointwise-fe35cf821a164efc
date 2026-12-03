import sqlite3
from collections.abc import Generator


CHUNK_BYTES = 64 * 1024


def store_asset(db: sqlite3.Connection, take_id: int, wav: bytes) -> None:
    db.execute('INSERT INTO assets(take_id, wav) VALUES (?, ?)', (take_id, wav))


def asset_available(db: sqlite3.Connection, take_id: int) -> bool:
    return db.execute('SELECT 1 FROM assets WHERE take_id = ?', (take_id,)).fetchone() is not None


def read_asset(db: sqlite3.Connection, take_id: int, offset: int, count: int) -> Generator[bytes, None, None]:
    with db.blobopen('assets', 'wav', take_id, readonly=True) as source:
        if offset < 0 or count < 0 or offset + count > len(source):
            raise OSError('已受理的区间超出录音资产')
        source.seek(offset)
        while count:
            wanted = min(CHUNK_BYTES, count)
            data = source.read(wanted)
            if len(data) != wanted:
                raise OSError('录音原字节未能完整读取')
            count -= len(data)
            yield data


def remove_asset(db: sqlite3.Connection, take_id: int) -> None:
    deleted = db.execute('DELETE FROM assets WHERE take_id = ?', (take_id,))
    if deleted.rowcount != 1:
        raise LookupError('待清退稿件的资产已不存在')

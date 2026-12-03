import sqlite3
from dataclasses import dataclass

from takes.pcm import PcmFormat, PcmMeasure
from takes.wav import WavInfo


@dataclass(frozen=True)
class TakeRecord:
    id: int
    source: str
    pcm: PcmFormat
    frames: int
    file_size: int

    @property
    def measure(self) -> PcmMeasure:
        return PcmMeasure(self.frames, self.pcm.sample_rate)


def insert_take(db: sqlite3.Connection, source: str, info: WavInfo) -> TakeRecord:
    result = db.execute(
        '''INSERT INTO takes(source, channels, sample_rate, sample_bits, frames, file_size)
           VALUES (?, ?, ?, ?, ?, ?)''',
        (source, info.pcm.channels, info.pcm.sample_rate, info.pcm.sample_bits,
         info.measure.frames, info.file_size),
    )
    return TakeRecord(result.lastrowid, source, info.pcm, info.measure.frames, info.file_size)


def get_take(db: sqlite3.Connection, take_id: int) -> TakeRecord | None:
    row = db.execute('SELECT * FROM takes WHERE id = ?', (take_id,)).fetchone()
    if row is None:
        return None
    pcm = PcmFormat(row['channels'], row['sample_rate'], row['sample_bits'])
    return TakeRecord(row['id'], row['source'], pcm, row['frames'], row['file_size'])

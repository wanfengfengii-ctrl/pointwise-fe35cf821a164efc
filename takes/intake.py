import sqlite3
from dataclasses import dataclass

from edition.workspace import write_transaction
from takes.assets import store_asset
from takes.catalog import TakeRecord, insert_take
from takes.wav import inspect_wav


@dataclass(frozen=True)
class AdmissionResult:
    take: TakeRecord

    @property
    def take_id(self) -> int:
        return self.take.id


def admit_take(db: sqlite3.Connection, source: str, wav: bytes) -> AdmissionResult:
    source = source.strip()
    if not source or '\x00' in source:
        raise ValueError('请填写可识别的录音来源')
    info = inspect_wav(wav)
    with write_transaction(db):
        take = insert_take(db, source, info)
        store_asset(db, take.id, wav)
    return AdmissionResult(take)

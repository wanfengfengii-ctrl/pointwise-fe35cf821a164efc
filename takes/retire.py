import sqlite3
from dataclasses import dataclass

from edition.workspace import write_transaction
from takes.catalog import get_take
from takes.disposition import Disposition, get_disposition, record_pending
from takes.reclaim import reclaim_take
from takes.usage import TakeUsage, inspect_take_usage


class RetireRefused(ValueError):
    pass


@dataclass(frozen=True)
class RetireResult:
    disposition: Disposition
    usage: TakeUsage

    @property
    def state(self) -> str:
        return self.disposition.state


def retire_take(db: sqlite3.Connection, take_id: int) -> RetireResult:
    if not 0 < take_id <= 2**63 - 1:
        raise RetireRefused('稿件号无效')
    with write_transaction(db):
        if get_take(db, take_id) is None:
            raise RetireRefused('未找到该稿件')
        usage = inspect_take_usage(db, take_id)
        if usage.current:
            raise RetireRefused('稿件仍是当前稿，不能清退')
        earlier = get_disposition(db, take_id)
        if earlier is not None and earlier.state == 'reclaimed':
            return RetireResult(earlier, usage)
        if usage.open_review or usage.incomplete_delivery:
            return RetireResult(record_pending(db, take_id), usage)
        return RetireResult(reclaim_take(db, take_id), usage)

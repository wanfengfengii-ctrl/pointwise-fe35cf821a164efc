import sqlite3

from takes.assets import remove_asset
from takes.disposition import Disposition, get_disposition, record_reclaimed


def reclaim_take(db: sqlite3.Connection, take_id: int) -> Disposition:
    """Release a take after its eligibility has been checked in the same write transaction."""
    if not db.in_transaction:
        raise RuntimeError('清退需要沿用办理资格检查的事务')
    earlier = get_disposition(db, take_id)
    if earlier is not None and earlier.state == 'reclaimed':
        return earlier
    remove_asset(db, take_id)
    return record_reclaimed(db, take_id)

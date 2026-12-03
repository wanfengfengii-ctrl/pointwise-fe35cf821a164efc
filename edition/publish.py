import sqlite3
from dataclasses import dataclass

from edition.history import list_revision_history
from edition.layout import CurrentLayout, get_current_layout, set_current_revision
from edition.revisions import LANES, Revision, append_revision
from edition.workspace import write_transaction
from takes.assets import asset_available
from takes.catalog import get_take


class InvalidPublication(ValueError):
    pass


@dataclass(frozen=True)
class PublishResult:
    revision: Revision
    layout: CurrentLayout
    history: tuple[Revision, ...]


def publish_revision(db: sqlite3.Connection, item: str, lane: str, take_id: int, reason: str) -> PublishResult:
    item, reason = item.strip(), reason.strip()
    if not item or '\x00' in item or lane not in LANES:
        raise InvalidPublication('请填写条目号并选择 A 或 B 栏')
    if not reason:
        raise InvalidPublication('请填写发布理由')
    if not 0 < take_id <= 2**63 - 1:
        raise InvalidPublication('稿件号无效')
    with write_transaction(db):
        if get_take(db, take_id) is None or not asset_available(db, take_id):
            raise InvalidPublication('稿件未采纳或已清退')
        revision = append_revision(db, item, lane, take_id, reason)
        set_current_revision(db, revision)
        result = PublishResult(revision, get_current_layout(db, item), list_revision_history(db, item, lane))
    return result

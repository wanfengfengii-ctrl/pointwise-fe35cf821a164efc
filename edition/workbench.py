import argparse
import io
import json
import sqlite3
import struct
import wave
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from edition.history import list_revision_history
from edition.publish import publish_revision
from edition.revisions import LANES, Revision
from edition.workspace import initialize_workspace, open_workspace, write_transaction
from takes.catalog import get_take
from takes.intake import admit_take
from takes.retire import retire_take


DEMO_ITEM = 'bridge-01'
DEMO_MARKER = 'bridge-oral-history-demo-v1'


def sample_wav(frames: int, first_samples: tuple[int, ...], *, channels: int = 1, period: int = 64) -> bytes:
    """Build a deterministic small integer PCM recording for the sample workspace."""
    count = frames * channels
    if count < len(first_samples) or frames < 1 or channels < 1 or period < 2:
        raise ValueError('样例 PCM 参数无效')
    tail = ((index // channels % period - period // 2) * 48 for index in range(len(first_samples), count))
    samples = (*first_samples, *tail)
    pcm = struct.pack(f'={count}h', *samples)
    output = io.BytesIO()
    with wave.open(output, 'wb') as writer:
        writer.setparams((channels, 2, 8000, 0, 'NONE', 'not compressed'))
        writer.writeframes(pcm)
    return output.getvalue()


def initialize_demo(db: sqlite3.Connection) -> bool:
    with write_transaction(db):
        if db.execute('SELECT 1 FROM workspace_markers WHERE name = ?', (DEMO_MARKER,)).fetchone():
            return False
        takes = (
            ('A', '桥西访谈／原录 A', sample_wav(1600, (101, -101, 102, -102), channels=2)),
            ('B', '桥西访谈／初剪 B', sample_wav(4000, (1, 2), period=80)),
        )
        for lane, source, wav in takes:
            admitted = admit_take(db, source, wav)
            publish_revision(db, DEMO_ITEM, lane, admitted.take_id, '样例初次排稿')
        db.execute('INSERT INTO workspace_markers(name) VALUES (?)', (DEMO_MARKER,))
    return True


def _history_entry(db: sqlite3.Connection, revision: Revision) -> dict:
    take = get_take(db, revision.take_id)
    if take is None:
        raise RuntimeError('修订缺少原稿来源')
    return {**asdict(revision), 'mark': revision.mark, 'source': take.source}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='在口述史工作区采纳、排稿、核查和退稿')
    parser.add_argument('--db', required=True, type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('init-demo', help='首次登记固定样例')
    admit = commands.add_parser('admit', help='采纳一个 PCM/WAV 文件')
    admit.add_argument('source')
    admit.add_argument('wav', type=Path)
    publish = commands.add_parser('publish', help='发布指定栏位的新修订')
    publish.add_argument('item')
    publish.add_argument('lane', choices=LANES)
    publish.add_argument('take_id', type=int)
    publish.add_argument('--reason', required=True)
    history = commands.add_parser('history', help='读取栏位的修订历史')
    history.add_argument('item')
    history.add_argument('lane', choices=LANES)
    retire = commands.add_parser('retire', help='办理或复查一份退稿')
    retire.add_argument('take_id', type=int)
    return parser


def _execute(db: sqlite3.Connection, args: argparse.Namespace) -> dict:
    if args.command == 'init-demo':
        return {'item': DEMO_ITEM, 'created': initialize_demo(db)}
    if args.command == 'admit':
        take = admit_take(db, args.source, args.wav.read_bytes()).take
        return {**asdict(take), 'seconds': str(take.measure.seconds), 'display_seconds': take.measure.display_seconds()}
    if args.command == 'publish':
        result = publish_revision(db, args.item, args.lane, args.take_id, args.reason)
        marks = {lane: revision.mark if revision is not None else None
                 for lane, revision in (('A', result.layout.a), ('B', result.layout.b))}
        return {'revision': _history_entry(db, result.revision), 'current': marks,
                'history': [_history_entry(db, revision) for revision in result.history]}
    if args.command == 'history':
        return {'history': [_history_entry(db, rev) for rev in list_revision_history(db, args.item, args.lane)]}
    result = retire_take(db, args.take_id)
    return {'take_id': result.disposition.take_id, 'state': result.state, 'usage': asdict(result.usage)}


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        with closing(open_workspace(args.db)) as db:
            initialize_workspace(db)
            result = _execute(db, args)
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

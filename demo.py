import json
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from email.message import Message
from html.parser import HTMLParser
from http.client import HTTPConnection, parse_headers
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlencode

from edition.publish import publish_revision
from edition.workbench import DEMO_ITEM, initialize_demo, sample_wav
from edition.workspace import initialize_workspace, open_workspace
from review.web import serve
from takes.intake import admit_take
from takes.retire import retire_take


@dataclass(frozen=True)
class HttpResult:
    status: int
    headers: Message
    body: bytes


@dataclass
class LaneView:
    revision: str
    take_id: int
    player: str | None = None
    duration: str = ''


@dataclass
class ReviewPage:
    location: str
    id: int | None = None
    state: str | None = None
    lanes: dict[str, LaneView] = field(default_factory=dict)
    close_action: str | None = None
    close_fields: dict[str, str] = field(default_factory=dict)


class SheetParser(HTMLParser):
    def __init__(self, location: str):
        super().__init__()
        self.page = ReviewPage(location)
        self.lane = None
        self.in_time = False
        self.in_close = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'main' and 'data-review' in attrs:
            self.page.id = int(attrs['data-review'])
            self.page.state = attrs['data-state']
        elif tag == 'article' and 'data-lane' in attrs:
            self.lane = LaneView(attrs['data-revision'], int(attrs['data-take']))
            self.page.lanes[attrs['data-lane']] = self.lane
        elif tag == 'audio' and self.lane is not None:
            self.lane.player = attrs.get('src')
        elif tag == 'time' and self.lane is not None:
            self.in_time = True
        elif tag == 'form' and attrs.get('method', '').lower() == 'post':
            self.in_close = True
            self.page.close_action = attrs.get('action')
        elif tag == 'input' and self.in_close and attrs.get('type') == 'hidden':
            self.page.close_fields[attrs['name']] = attrs['value']

    def handle_endtag(self, tag):
        if tag == 'article':
            self.lane = None
        elif tag == 'time':
            self.in_time = False
        elif tag == 'form':
            self.in_close = False

    def handle_data(self, data):
        if self.in_time and self.lane is not None:
            self.lane.duration += data


class RoomClient:
    def __init__(self, host: str, port: int):
        self.host = host
        self.port = port

    def request(self, target: str, *, method: str = 'GET', range_value: str | None = None,
                fields: dict[str, str] | None = None) -> HttpResult:
        headers = {'Connection': 'close'}
        body = None
        if range_value is not None:
            headers['Range'] = range_value
        if fields is not None:
            body = urlencode(fields).encode('ascii')
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
        with closing(HTTPConnection(self.host, self.port, timeout=12)) as connection:
            connection.request(method, target, body=body, headers=headers)
            # The room uses HTTP/1.0. EOF also marks the end of request handling,
            # which includes the media transaction after the last body byte.
            with connection.sock.makefile('rb') as stream:
                status_line = stream.readline().split(maxsplit=2)
                if len(status_line) < 2 or not status_line[0].startswith(b'HTTP/'):
                    raise RuntimeError(f'未得到完整的 HTTP 状态行。请求地址 {target}')
                response_headers = parse_headers(stream)
                return HttpResult(int(status_line[1]), response_headers, stream.read())

    def page(self, location: str, response: HttpResult | None = None) -> ReviewPage:
        if response is None:
            response = self.request(location)
        if response.status != 200:
            raise RuntimeError(f'读取对听单失败，HTTP {response.status}')
        parser = SheetParser(location)
        parser.feed(response.body.decode('utf-8'))
        parser.close()
        if parser.page.id is None or set(parser.page.lanes) != {'A', 'B'}:
            raise RuntimeError('页面缺少对听单号或甲乙栏位')
        return parser.page

    def open_review(self, item: str) -> ReviewPage:
        response = self.request('/review?' + urlencode({'item': item}))
        if response.status != 303 or not response.headers.get('Location'):
            raise RuntimeError(f'开单失败，HTTP {response.status}')
        return self.page(response.headers['Location'])

    def finish(self, page: ReviewPage) -> ReviewPage:
        if page.close_action is None or not page.close_fields:
            raise RuntimeError('原页没有结束表单')
        response = self.request(page.close_action, method='POST', fields=page.close_fields)
        return self.page(page.location, response)


@contextmanager
def running_room(workspace: Path, *, before_body=None):
    with serve(workspace, port=0, before_body=before_body) as server:
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        worker.start()
        try:
            yield RoomClient(*server.server_address)
        finally:
            server.shutdown()
            worker.join()


def _observed_range(response: HttpResult) -> dict:
    return {'status': response.status, 'body_hex': response.body.hex(),
            'content_range': response.headers.get('Content-Range')}


def main() -> int:
    with TemporaryDirectory() as scratch:
        workspace = Path(scratch) / 'studio.sqlite'
        with closing(open_workspace(workspace)) as db:
            initialize_workspace(db)
            if not initialize_demo(db):
                raise RuntimeError('独立工作区未建立首轮样例')
            with running_room(workspace) as room:
                old = room.open_review(DEMO_ITEM)
                old_b = old.lanes['B']
                first_a = room.request(old.lanes['A'].player, range_value='bytes=44-47')
                if first_a.status != 206 or first_a.body.hex() != '65009bff':
                    raise RuntimeError('甲稿首听未返回样例的原始 PCM')
                replacement = admit_take(db, '桥西访谈／复剪 B', sample_wav(6000, (17, 18), period=100))
                publish_revision(db, DEMO_ITEM, 'B', replacement.take_id, '缩短开场停顿')
                pending = retire_take(db, old_b.take_id)
                new = room.open_review(DEMO_ITEM)
                new_b = new.lanes['B']
                old_read = room.request(old_b.player, range_value='bytes=44-47')
                new_read = room.request(new_b.player, range_value='bytes=44-47')
                closed = room.finish(old)
                refused = room.request(old_b.player, range_value='bytes=44-47')
                retired = retire_take(db, old_b.take_id)

    expected = {
        'old': {'status': 206, 'body_hex': '01000200', 'content_range': 'bytes 44-47/8044'},
        'new': {'status': 206, 'body_hex': '11001200', 'content_range': 'bytes 44-47/12044'},
    }
    actual = {'old': _observed_range(old_read), 'new': _observed_range(new_read)}
    downstream_expected = {
        'old_revision': 'B1', 'new_revision': 'B2', 'while_open': 'pending',
        'closed_page': 'closed', 'new_request_status': 410, 'after_close': 'reclaimed',
    }
    downstream_actual = {
        'old_revision': old_b.revision, 'new_revision': new_b.revision, 'while_open': pending.state,
        'closed_page': closed.state, 'new_request_status': refused.status, 'after_close': retired.state,
    }
    if actual != expected or downstream_actual != downstream_expected:
        raise RuntimeError(f'样例对听结果异常。字节结果 {actual!r}，业务状态 {downstream_actual!r}')
    evidence = {
        'case_id': 'v5.first_old_player',
        'input': {'item': DEMO_ITEM, 'range': 'bytes=44-47', 'old_frames': 4000, 'new_frames': 6000},
        'expected': expected, 'actual': actual,
        'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
        'code_paths': ['review/page.py', 'edition/publish.py', 'media/resolve.py', 'media/read.py', 'takes/retire.py'],
        'oracle': '两个样例各用 44 字节头和每帧 2 字节。头后首两帧分别是小端整数 1、2 与 17、18。',
    }
    print('POINTWISE_SCENARIO ' + json.dumps(evidence, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

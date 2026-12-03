import argparse
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from edition.layout import list_items
from edition.workspace import initialize_workspace, open_workspace, read_transaction
from media.delivery import Delivery
from media.ranges import InvalidRange
from media.read import serve_read
from media.resolve import MediaUnavailable
from media.stopplay import StopRegistry
from review.close import close_review
from review.forms import (InvalidReviewForm, parse_review_id, read_close_form, read_open_request,
                          read_stop_form, read_stop_query)
from review.page import render_index, render_review, render_review_unavailable
from review.session import ReviewUnavailable, get_review, open_review
from review.stop import (applied_stop_intervals, apply_stop, open_stop_review,
                         stop_view, stop_view_if_stoppable)


def make_handler(workspace: str | Path, *, before_body: Callable[[Delivery], None] | None = None):
    registry = StopRegistry()
    with closing(open_workspace(workspace)) as db:
        try:
            with read_transaction(db):
                applied = applied_stop_intervals(db)
        except sqlite3.OperationalError:
            applied = []  # 工作区尚未初始化时没有止放表
    for review_id, first, last in applied:
        registry.set_interval(review_id, first, last)

    class StudioHandler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.0'

        def _send(self, status: int, html: str = '', extra: tuple[tuple[str, str], ...] = ()) -> None:
            payload = html.encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            for name, value in extra:
                self.send_header(name, value)
            self.end_headers()
            if payload:
                self.wfile.write(payload)

        def _send_json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(body)

        def _error(self, status: int, message: str, extra: tuple[tuple[str, str], ...] = ()) -> None:
            self._send(status, render_review_unavailable(message), extra)

        def _route(self):
            try:
                target = urlsplit(self.path)
            except ValueError as error:
                raise InvalidReviewForm('请求地址无效') from error
            if target.scheme or target.netloc or target.fragment:
                raise InvalidReviewForm('请求地址无效')
            return target

        def _review(self, db, query: str) -> None:
            request = read_open_request(query)
            if request.item is not None:
                if request.stoppable:
                    review = open_stop_review(db, request.item)
                else:
                    review = open_review(db, request.item)
                location = '/review?' + urlencode({'review': review.id})
                self._send(303, extra=(('Location', location),))
                return
            with read_transaction(db):
                review = get_review(db, request.review_id)
                page = render_review(db, review, stop_view_if_stoppable(db, registry, review.id))
            self._send(200, page)

        def _stop_query(self, db, query: str) -> None:
            view = stop_view(db, registry, read_stop_query(query))
            self._send_json(200, view.as_json())

        def _media(self, db, path: str) -> None:
            parts = path.split('/')
            stopped = False
            if len(parts) == 4:
                lane = parts[3]
            elif len(parts) == 5 and parts[3] == 'B' and parts[4] == 'stopped':
                lane, stopped = 'B', True
            else:
                raise MediaUnavailable('没有该播放地址', 404)
            try:
                review_id = parse_review_id(parts[2])
            except InvalidReviewForm as error:
                raise MediaUnavailable('未找到该对听单', 404) from error
            values = self.headers.get_all('Range', [])
            range_header = ','.join(values) if values else None
            serve_read(db, self, review_id, lane, range_header,
                       before_body=before_body, stopped=stopped, registry=registry)

        def _get(self) -> None:
            target = self._route()
            with closing(open_workspace(workspace)) as db:
                if target.path == '/' and not target.query:
                    self._send(200, render_index(list_items(db)))
                elif target.path == '/review':
                    self._review(db, target.query)
                elif target.path == '/review/stop':
                    self._stop_query(db, target.query)
                elif target.path.startswith('/media/') and not target.query:
                    self._media(db, target.path)
                else:
                    self._error(404, '没有该工作区地址')

        def _read_form(self) -> bytes:
            if self.headers.get_content_type() != 'application/x-www-form-urlencoded':
                raise InvalidReviewForm('需要网页的表单')
            length = self.headers.get('Content-Length', '')
            if not length.isascii() or not length.isdecimal() or len(length) > 4:
                raise InvalidReviewForm('表单长度无效')
            size = int(length)
            if size > 1024:
                raise InvalidReviewForm('表单长度无效')
            body = self.rfile.read(size)
            if len(body) != size:
                raise InvalidReviewForm('表单不完整')
            return body

        def _post(self) -> None:
            target = self._route()
            if target.path not in ('/review/close', '/review/stop') or target.query:
                self._error(404, '没有该工作区地址')
                return
            form = self._read_form()
            with closing(open_workspace(workspace)) as db:
                if target.path == '/review/close':
                    review_id = read_close_form(form)
                    result = close_review(db, review_id)
                    page = render_review(db, result.review,
                                         stop_view_if_stoppable(db, registry, review_id))
                else:
                    request = read_stop_form(form)
                    view = apply_stop(db, registry, request.review_id, request.start, request.end)
                    with read_transaction(db):
                        page = render_review(db, get_review(db, request.review_id), view)
            self._send(200, page)

        def _dispatch(self, handle) -> None:
            try:
                try:
                    handle()
                except InvalidReviewForm as error:
                    self._error(400, str(error))
                except (ReviewUnavailable, MediaUnavailable) as error:
                    self._error(error.status, str(error))
                except InvalidRange as error:
                    self._error(416, str(error), (('Content-Range', f'bytes */{error.total}'),
                                                  ('Accept-Ranges', 'bytes')))
            except (ConnectionError, TimeoutError):
                self.close_connection = True

        def do_GET(self) -> None:
            self._dispatch(self._get)

        def do_POST(self) -> None:
            self._dispatch(self._post)

        def log_message(self, format, *args) -> None:
            pass

    return StudioHandler


def serve(workspace: str | Path, host: str = '127.0.0.1', port: int = 8000,
          *, before_body: Callable[[Delivery], None] | None = None) -> ThreadingHTTPServer:
    with closing(open_workspace(workspace)) as db:
        initialize_workspace(db)
    return ThreadingHTTPServer((host, port), make_handler(workspace, before_body=before_body))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='启动口述史网页对听室')
    parser.add_argument('--db', required=True, type=Path)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args(argv)
    with serve(args.db, args.host, args.port) as server:
        host, port = server.server_address
        print(f'桥西社区口述史对听室 http://{host}:{port}/', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

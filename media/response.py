from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler

from media.ranges import ByteSpan


@dataclass(frozen=True)
class MediaResponse:
    status: HTTPStatus
    span: ByteSpan
    headers: tuple[tuple[str, str], ...]


def prepare_response(span: ByteSpan) -> MediaResponse:
    headers = (
        ('Content-Type', 'audio/wav'),
        ('Accept-Ranges', 'bytes'),
        ('Content-Length', str(span.length)),
        ('Cache-Control', 'no-store'),
        ('Connection', 'close'),
    )
    status = HTTPStatus.OK
    if span.partial:
        status = HTTPStatus.PARTIAL_CONTENT
        headers += (('Content-Range', span.content_range),)
    return MediaResponse(status, span, headers)


def write_response(handler: BaseHTTPRequestHandler, response: MediaResponse, chunks: Iterable[bytes],
                   *, before_body: Callable[[], None] | None = None,
                   guard: Callable[[bytes, int], AbstractContextManager] | None = None) -> int:
    handler.send_response(response.status)
    for name, value in response.headers:
        handler.send_header(name, value)
    handler.end_headers()
    if before_body is not None:
        before_body()

    written = 0
    for chunk in chunks:
        if written + len(chunk) > response.span.length:
            raise OSError('录音资产超过已承诺的响应长度')
        offset = response.span.first + written
        context = guard(chunk, offset) if guard is not None else nullcontext(chunk)
        with context as prepared:
            if handler.wfile.write(prepared) != len(prepared):
                raise OSError('录音正文未能完整写出')
        written += len(chunk)
    if written != response.span.length:
        raise OSError('录音资产短于已承诺的响应长度')
    handler.wfile.flush()
    return written

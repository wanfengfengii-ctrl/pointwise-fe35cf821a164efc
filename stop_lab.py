import json
import struct
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread, local
from unittest.mock import patch

import media.read
from demo import HttpResult, RoomClient
from edition.publish import publish_revision
from edition.workbench import sample_wav
from edition.workspace import initialize_workspace, open_workspace
from review.web import make_handler
from takes.intake import admit_take

ITEM = "stop-lab"
SAMPLES = (11, 22, 33, 44, 55)


def fixture_wav():
    wav = sample_wav(len(SAMPLES), SAMPLES)
    before = struct.pack("<4sI", b"JUNK", 3) + b"tag\0"
    after = struct.pack("<4sI", b"JUNK", 2) + b"ok"
    payload = wav[8:36] + before + wav[36:] + after
    return b"RIFF" + struct.pack("<I", len(payload)) + payload


def seed(db):
    for lane in ("A", "B"):
        source = admit_take(db, f"校听样例原稿 {lane}", fixture_wav())
        publish_revision(db, ITEM, lane, source.take_id, "登记五帧对照")


class Gate:
    def __init__(self, phase, *, abort=False):
        if phase not in {"headers", "buffered", "writing"}:
            raise ValueError(phase)
        self.phase = phase
        self.abort = abort
        self.entered = Event()
        self.release = Event()
        self.payload = None

    def hold(self, payload):
        if self.entered.is_set():
            return
        self.payload = payload
        self.entered.set()
        if not self.release.wait(8):
            raise TimeoutError(f"夹具未放行 {self.phase}")
        if self.abort:
            raise ConnectionAbortedError("夹具中止响应")

    def wait(self):
        if not self.entered.wait(5):
            raise AssertionError(f"未到达 {self.phase} 观测点")


@contextmanager
def gated_room(workspace, gates):
    base_handler = make_handler(workspace)
    context = local()
    original_read = media.read.read_asset

    def pause(handler, phase, payload=None):
        name = handler.headers.get("X-Playback-Lab")
        gate = gates.get(name)
        if gate is not None and gate.phase == phase:
            gate.hold(payload)

    class Writer:
        def __init__(self, handler, output):
            self.handler = handler
            self.output = output
            self.body = False

        def write(self, data):
            if self.body:
                pause(self.handler, "writing", bytes(data))
            return self.output.write(data)

        def __getattr__(self, name):
            return getattr(self.output, name)

    class LabHandler(base_handler):
        def setup(self):
            super().setup()
            self.wfile = Writer(self, self.wfile)

        def do_GET(self):
            context.handler = self
            try:
                super().do_GET()
            finally:
                del context.handler

        def end_headers(self):
            super().end_headers()
            self.wfile.body = True
            if self.command == "GET":
                pause(self, "headers")

    def read_with_observer(*args, **kwargs):
        with closing(original_read(*args, **kwargs)) as chunks:
            for chunk in chunks:
                handler = getattr(context, "handler", None)
                if handler is not None:
                    pause(handler, "buffered", chunk)
                yield chunk

    with patch.object(media.read, "read_asset", read_with_observer):
        with ThreadingHTTPServer(("127.0.0.1", 0), LabHandler) as server:
            worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            worker.start()
            try:
                yield RoomClient(*server.server_address)
            finally:
                for gate in gates.values():
                    gate.release.set()
                server.shutdown()
                worker.join()


def gated_get(room, target, name, range_value):
    headers = {"X-Playback-Lab": name, "Range": range_value, "Connection": "close"}
    with closing(HTTPConnection(room.host, room.port, timeout=12)) as connection:
        connection.request("GET", target, headers=headers)
        with connection.getresponse() as response:
            return HttpResult(response.status, response.headers, response.read())


def check_range(response, first, expected):
    last = first + len(expected) - 1
    wanted = (206, f"bytes {first}-{last}/76", str(len(expected)), expected)
    actual = (response.status, response.headers.get("Content-Range"),
              response.headers.get("Content-Length"), response.body)
    if actual != wanted:
        raise AssertionError(f"原稿取段错误。预期 {wanted!r}，实得 {actual!r}")


def main():
    observations = {}
    gates = {phase: Gate(phase) for phase in ("headers", "buffered", "writing")}
    wav = fixture_wav()
    with TemporaryDirectory() as scratch:
        workspace = Path(scratch) / "lab.sqlite"
        with closing(open_workspace(workspace)) as db:
            initialize_workspace(db)
            seed(db)
        with gated_room(workspace, gates) as room, ThreadPoolExecutor(max_workers=1) as pool:
            target = room.open_review(ITEM).lanes["B"].player
            for phase, gate in gates.items():
                future = pool.submit(gated_get, room, target, phase, "bytes=56-65")
                try:
                    gate.wait()
                    if phase == "buffered" and gate.payload != wav[56:66]:
                        raise AssertionError("缓冲观测点未捕获原 PCM")
                    if phase == "writing" and not wav[56:66].startswith(gate.payload or b"!"):
                        raise AssertionError("写出观测点未捕获原 PCM")
                    check_range(room.request(target, range_value="bytes=62-62"), 62, wav[62:63])
                finally:
                    gate.release.set()
                response = future.result(timeout=12)
                check_range(response, 56, wav[56:66])
                observations[phase] = {"status": response.status,
                                       "range": response.headers["Content-Range"],
                                       "pcm": struct.unpack("<5h", response.body)}
    print("V1_PLAYBACK_LAB " + json.dumps(observations, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

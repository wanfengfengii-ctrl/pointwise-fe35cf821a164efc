import io
import json
import struct
import wave
from concurrent.futures import ThreadPoolExecutor
from html import escape
from urllib.parse import urlencode

from demo import running_room
from edition.publish import publish_revision
from edition.workbench import sample_wav
from stop_lab import ITEM, Gate, fixture_wav, gated_get, gated_room, seed
from takes.intake import admit_take
from tests import StudioCase


def pcm8_wav(frames: int) -> bytes:
    output = io.BytesIO()
    with wave.open(output, 'wb') as writer:
        writer.setparams((1, 1, 8000, 0, 'NONE', 'not compressed'))
        writer.writeframes(bytes(1 + index % 255 for index in range(frames)))
    return output.getvalue()


class StopCase(StudioCase):
    def setUp(self):
        super().setUp()
        seed(self.db)
        self.wav = fixture_wav()

    def stop_json(self, room, review_id):
        response = room.stop_query(review_id)
        self.assertEqual(response.status, 200, response.body)
        return json.loads(response.body.decode('utf-8'))


class StopOpenTests(StopCase):
    def test_index_offers_stoppable_open(self):
        room = self.room()
        html = room.request('/').body.decode('utf-8')
        self.assertIn(escape('/review?' + urlencode({'item': ITEM, 'stop': '1'})), html)

    def test_open_requires_pairing(self):
        source = admit_take(self.db, '仅有甲稿', fixture_wav())
        publish_revision(self.db, 'half-item', 'A', source.take_id, '先到一份')
        room = self.room()
        response = room.request('/review?' + urlencode({'item': 'half-item', 'stop': '1'}))
        self.assertEqual(response.status, 409)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM reviews').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM stop_orders').fetchone()[0], 0)

    def test_open_requires_mono_16bit(self):
        room = self.room()
        stereo = admit_take(self.db, '立体声乙稿', sample_wav(5, (1, 2, 3, 4), channels=2))
        publish_revision(self.db, ITEM, 'B', stereo.take_id, '换成立体声')
        response = room.request('/review?' + urlencode({'item': ITEM, 'stop': '1'}))
        self.assertEqual(response.status, 409)
        pcm8 = admit_take(self.db, '八位乙稿', pcm8_wav(5))
        publish_revision(self.db, ITEM, 'B', pcm8.take_id, '换成八位')
        response = room.request('/review?' + urlencode({'item': ITEM, 'stop': '1'}))
        self.assertEqual(response.status, 409)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM reviews').fetchone()[0], 0)
        page = room.open_review(ITEM)
        self.assertEqual(page.state, 'open')
        self.assertIsNone(page.stop)

    def test_stop_parameter_validation(self):
        room = self.room()
        for query in ({'item': ITEM, 'stop': '0'}, {'item': ITEM, 'stop': '2'},
                      {'item': ITEM, 'stop': ''}, {'item': ITEM, 'stop': '1', 'extra': '1'}):
            with self.subTest(query=query):
                response = room.request('/review?' + urlencode(query))
                self.assertEqual(response.status, 400)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM reviews').fetchone()[0], 0)


class StopFlowTests(StopCase):
    def test_form_flow_and_addresses(self):
        room = self.room()
        page = room.open_review(ITEM, stoppable=True)
        original = f'/media/{page.id}/B'
        stopped = f'/media/{page.id}/B/stopped'
        self.assertEqual(page.stop, {'revision': 'B1', 'status': 'ready', 'start': None, 'end': None})
        self.assertEqual(page.lanes['B'].player, original)
        self.assertEqual(self.stop_json(room, page.id),
                         {'review': page.id, 'revision': 'B1', 'start': None, 'end': None,
                          'status': 'ready', 'player': original})
        self.assertEqual(room.request(stopped).status, 404)

        applied = room.apply_stop(page, 1, 3)
        self.assertEqual(applied.stop, {'revision': 'B1', 'status': 'stopped', 'start': 1, 'end': 3})
        self.assertEqual(applied.lanes['B'].player, stopped)
        self.assertEqual(applied.close_action, '/review/close')
        raw = room.stop_query(page.id)
        self.assertEqual(
            raw.body.decode('utf-8'),
            f'{{"review":{page.id},"revision":"B1","start":1,"end":3,'
            f'"status":"stopped","player":"/media/{page.id}/B/stopped"}}')

        self.assertEqual(room.request(original, range_value='bytes=56-65').status, 410)
        self.assertEqual(room.request(original).status, 410)
        full = room.request(stopped)
        self.assertEqual(full.status, 200)
        self.assertEqual(full.headers.get('Content-Length'), '76')
        expected = bytearray(self.wav)
        expected[58:62] = b'\x00' * 4
        self.assertEqual(full.body, bytes(expected))
        muted = room.request(stopped, range_value='bytes=56-65')
        self.assertEqual(muted.headers.get('Content-Range'), 'bytes 56-65/76')
        self.assertEqual(struct.unpack('<5h', muted.body), (11, 0, 0, 44, 55))
        partial = room.request(stopped, range_value='bytes=59-62')
        self.assertEqual(partial.body, b'\x00\x00\x00' + self.wav[62:63])
        invalid = room.request(stopped, range_value='bytes=76-')
        self.assertEqual(invalid.status, 416)
        self.assertEqual(invalid.headers.get('Content-Range'), 'bytes */76')

        repost = room.apply_stop(applied, 1, 3)
        self.assertEqual(repost.stop['status'], 'stopped')
        changed = room.request('/review/stop', method='POST',
                               fields={'review': str(page.id), 'start': '1', 'end': '4'})
        self.assertEqual(changed.status, 409)
        self.assertEqual(self.stop_json(room, page.id)['end'], 3)

        closed = room.finish(applied)
        self.assertEqual(closed.state, 'closed')
        self.assertEqual(room.request(stopped).status, 410)
        self.assertEqual(room.request(original).status, 410)
        data = self.stop_json(room, page.id)
        self.assertEqual((data['status'], data['player']), ('stopped', None))
        repost = room.request('/review/stop', method='POST',
                              fields={'review': str(page.id), 'start': '1', 'end': '3'})
        self.assertEqual(repost.status, 200)
        self.assertEqual(self.stop_json(room, page.id)['status'], 'stopped')

    def test_form_errors(self):
        room = self.room()
        page = room.open_review(ITEM, stoppable=True)
        post = lambda fields: room.request('/review/stop', method='POST', fields=fields)
        for fields in ({'review': str(page.id), 'start': '3', 'end': '3'},
                       {'review': str(page.id), 'start': '4', 'end': '3'},
                       {'review': str(page.id), 'start': '0', 'end': '6'},
                       {'review': str(page.id), 'start': '0', 'end': '999999999999'},
                       {'review': str(page.id), 'start': '-1', 'end': '3'},
                       {'review': str(page.id), 'start': 'a', 'end': '3'},
                       {'review': str(page.id), 'start': '1'},
                       {'review': str(page.id), 'start': '1', 'end': '3', 'extra': '1'},
                       {'review': 'not-a-number', 'start': '1', 'end': '3'}):
            with self.subTest(fields=fields):
                self.assertEqual(post(fields).status, 400)
        self.assertEqual(post({'review': '9999', 'start': '1', 'end': '3'}).status, 404)
        self.assertEqual(room.request('/review/stop?review=9999').status, 404)
        self.assertEqual(room.request('/review/stop?review=abc').status, 400)
        self.assertEqual(room.request('/review/stop').status, 400)
        self.assertEqual(self.stop_json(room, page.id)['status'], 'ready')

    def test_normal_order_has_no_stop(self):
        room = self.room()
        page = room.open_review(ITEM)
        self.assertIsNone(page.stop)
        self.assertIsNone(page.stop_action)
        self.assertEqual(room.stop_query(page.id).status, 404)
        response = room.request('/review/stop', method='POST',
                                fields={'review': str(page.id), 'start': '1', 'end': '3'})
        self.assertEqual(response.status, 409)
        self.assertEqual(room.request(f'/media/{page.id}/B/stopped').status, 404)
        self.assert_audio(room.request(page.lanes['B'].player, range_value='bytes=56-65'),
                          self.wav[56:66], 'bytes 56-65/76')
        self.assertEqual(room.request(f'/media/{page.id}/A/stopped').status, 404)
        self.assertEqual(room.request(f'/media/{page.id}/B/other').status, 404)

    def test_closed_order_first_application_refused(self):
        room = self.room()
        page = room.open_review(ITEM, stoppable=True)
        room.finish(page)
        response = room.request('/review/stop', method='POST',
                                fields={'review': str(page.id), 'start': '1', 'end': '3'})
        self.assertEqual(response.status, 409)
        data = self.stop_json(room, page.id)
        self.assertEqual((data['status'], data['start'], data['player']), ('ready', None, None))

    def test_mute_spans_read_chunks(self):
        big = sample_wav(40000, (7, 8))
        take = admit_take(self.db, '长乙稿', big)
        publish_revision(self.db, ITEM, 'B', take.take_id, '换成长录音')
        room = self.room()
        page = room.open_review(ITEM, stoppable=True)
        room.apply_stop(page, 32700, 32800)
        full = room.request(f'/media/{page.id}/B/stopped')
        self.assertEqual(full.status, 200)
        first, last = 44 + 32700 * 2, 44 + 32800 * 2 - 1
        self.assertLess(first, 65536)
        self.assertGreater(last, 65536)
        expected = bytearray(big)
        expected[first:last + 1] = b'\x00' * (last - first + 1)
        self.assertEqual(full.body, bytes(expected))

    def test_restart_keeps_stop(self):
        with running_room(self.workspace) as room:
            page = room.open_review(ITEM, stoppable=True)
            room.apply_stop(page, 1, 3)
            self.assertEqual(self.stop_json(room, page.id)['status'], 'stopped')
            review_id = page.id
        with running_room(self.workspace) as reopened:
            data = self.stop_json(reopened, review_id)
            self.assertEqual(data, {'review': review_id, 'revision': 'B1', 'start': 1, 'end': 3,
                                    'status': 'stopped', 'player': f'/media/{review_id}/B/stopped'})
            muted = reopened.request(f'/media/{review_id}/B/stopped', range_value='bytes=56-65')
            self.assertEqual(struct.unpack('<5h', muted.body), (11, 0, 0, 44, 55))
            self.assertEqual(reopened.request(f'/media/{review_id}/B').status, 410)
            page = reopened.page(f'/review?review={review_id}')
            self.assertEqual(page.stop['status'], 'stopped')


class StopLabTests(StopCase):
    def test_headers_pause_mutes_on_release(self):
        gates = {'held': Gate('headers')}
        with gated_room(self.workspace, gates) as room, ThreadPoolExecutor(max_workers=1) as pool:
            page = room.open_review(ITEM, stoppable=True)
            original = f'/media/{page.id}/B'
            future = pool.submit(gated_get, room, original, 'held', 'bytes=56-65')
            try:
                gates['held'].wait()
                applied = room.apply_stop(page, 1, 3)
                self.assertEqual(applied.stop['status'], 'stopped')
                self.assertEqual(self.stop_json(room, page.id)['status'], 'stopped')
            finally:
                gates['held'].release.set()
            response = future.result(timeout=12)
            self.assertEqual(response.status, 206)
            self.assertEqual(response.headers.get('Content-Range'), 'bytes 56-65/76')
            self.assertEqual(response.headers.get('Content-Length'), '10')
            self.assertEqual(struct.unpack('<5h', response.body), (11, 0, 0, 44, 55))
            self.assertEqual(room.request(original, range_value='bytes=56-65').status, 410)
            muted = room.request(f'/media/{page.id}/B/stopped', range_value='bytes=56-65')
            self.assertEqual(struct.unpack('<5h', muted.body), (11, 0, 0, 44, 55))

    def test_buffered_pause_mutes_on_release(self):
        gates = {'held': Gate('buffered')}
        with gated_room(self.workspace, gates) as room, ThreadPoolExecutor(max_workers=1) as pool:
            page = room.open_review(ITEM, stoppable=True)
            future = pool.submit(gated_get, room, f'/media/{page.id}/B', 'held', 'bytes=56-65')
            try:
                gates['held'].wait()
                self.assertEqual(gates['held'].payload, self.wav[56:66])
                room.apply_stop(page, 1, 3)
                self.assertEqual(self.stop_json(room, page.id)['status'], 'stopped')
            finally:
                gates['held'].release.set()
            response = future.result(timeout=12)
            self.assertEqual(struct.unpack('<5h', response.body), (11, 0, 0, 44, 55))

    def test_writing_pause_keeps_pending_until_return(self):
        gates = {'restricted': Gate('writing'), 'buffered': Gate('buffered'),
                 'unrelated': Gate('writing')}
        with gated_room(self.workspace, gates) as room, ThreadPoolExecutor(max_workers=3) as pool:
            page = room.open_review(ITEM, stoppable=True)
            original = f'/media/{page.id}/B'
            stopped = f'/media/{page.id}/B/stopped'
            restricted = pool.submit(gated_get, room, original, 'restricted', 'bytes=58-58')
            gates['restricted'].wait()
            buffered = pool.submit(gated_get, room, original, 'buffered', 'bytes=56-65')
            gates['buffered'].wait()
            unrelated = pool.submit(gated_get, room, original, 'unrelated', 'bytes=62-62')
            gates['unrelated'].wait()
            try:
                applied = room.apply_stop(page, 1, 3)
                self.assertEqual(applied.stop['status'], 'pending')
                self.assertEqual(self.stop_json(room, page.id)['status'], 'pending')
                self.assertEqual(room.request(original, range_value='bytes=56-65').status, 410)
                zero = room.request(stopped, range_value='bytes=58-58')
                self.assertEqual((zero.status, zero.body), (206, b'\x00'))
                other = room.open_review(ITEM, stoppable=True)
                untouched = room.request(f'/media/{other.id}/B', range_value='bytes=56-65')
                self.assertEqual(struct.unpack('<5h', untouched.body), (11, 22, 33, 44, 55))
                lane_a = room.request(f'/media/{page.id}/A', range_value='bytes=56-65')
                self.assertEqual(lane_a.body, self.wav[56:66])

                gates['buffered'].release.set()
                held = buffered.result(timeout=12)
                self.assertEqual(struct.unpack('<5h', held.body), (11, 0, 0, 44, 55))
                self.assertEqual(self.stop_json(room, page.id)['status'], 'pending')

                gates['restricted'].release.set()
                sent = restricted.result(timeout=12)
                self.assertEqual(sent.body, self.wav[58:59])
                self.assertEqual(self.stop_json(room, page.id)['status'], 'stopped')
            finally:
                for gate in gates.values():
                    gate.release.set()
            finished = unrelated.result(timeout=12)
            self.assertEqual(finished.body, self.wav[62:63])
            self.assertEqual(self.stop_json(room, page.id)['status'], 'stopped')

    def test_aborted_restricted_write_settles_stop(self):
        gates = {'restricted': Gate('writing', abort=True)}
        with gated_room(self.workspace, gates) as room, ThreadPoolExecutor(max_workers=1) as pool:
            page = room.open_review(ITEM, stoppable=True)
            future = pool.submit(gated_get, room, f'/media/{page.id}/B', 'restricted', 'bytes=58-58')
            try:
                gates['restricted'].wait()
                room.apply_stop(page, 1, 3)
                self.assertEqual(self.stop_json(room, page.id)['status'], 'pending')
            finally:
                gates['restricted'].release.set()
            try:
                future.result(timeout=12)
            except Exception:
                pass  # 客户端看到正文中止
            self.assertEqual(self.stop_json(room, page.id)['status'], 'stopped')
            row = self.db.execute(
                "SELECT state FROM deliveries WHERE review_id = ? AND lane = 'B'", (page.id,),
            ).fetchone()
            self.assertEqual(row[0], 'aborted')

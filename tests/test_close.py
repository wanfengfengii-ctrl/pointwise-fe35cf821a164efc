from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock

from edition.history import list_revision_history
from edition.layout import get_current_layout
from edition.publish import InvalidPublication, publish_revision
from edition.workbench import DEMO_ITEM
from takes.assets import asset_available
from takes.catalog import get_take
from takes.disposition import get_disposition
from takes.retire import RetireRefused, retire_take
from tests import StudioCase


class CloseTests(StudioCase):
    def test_close_before_request(self):
        self.seed()
        room = self.room()
        page = room.open_review(DEMO_ITEM)
        lane = page.lanes['B']
        self.assertTrue(asset_available(self.db, lane.take_id))
        closed = room.finish(page)
        self.assertEqual((closed.id, closed.state), (page.id, 'closed'))
        self.assertEqual(closed.lanes['B'].revision, lane.revision)
        self.assertIsNone(closed.lanes['B'].player)
        self.assertEqual(room.page(page.location).state, 'closed')
        self.assertEqual(room.finish(page).state, 'closed')
        refused = room.request(lane.player, range_value='bytes=44-47')
        self.assertEqual(refused.status, 410)
        self.assertNotEqual(refused.headers.get('Content-Type'), 'audio/wav')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM deliveries').fetchone()[0], 0)

    def test_close_unknown_form(self):
        self.seed()
        room = self.room()
        page = room.open_review(DEMO_ITEM)
        response = room.request(page.close_action, method='POST', fields={'review': '9999'})
        self.assertEqual(response.status, 404)
        bad = room.request(page.close_action, method='POST', fields={'review': 'invalid'})
        self.assertEqual(bad.status, 400)
        self.assertEqual(room.page(page.location).state, 'open')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM reviews').fetchone()[0], 1)

    def test_close_during_delivery(self):
        self.seed()
        entered = Event()
        resume = Event()
        guard = Lock()
        first_delivery = []

        def pause_first(delivery):
            if delivery.source.lane != 'B':
                return
            with guard:
                if first_delivery:
                    return
                first_delivery.append(delivery.id)
            entered.set()
            if not resume.wait(10):
                raise TimeoutError('测试未释放已受理响应')

        room = self.room(before_body=pause_first)
        page = room.open_review(DEMO_ITEM)
        old_b = page.lanes['B']
        self.replace_b()
        self.assertEqual(retire_take(self.db, old_b.take_id).state, 'pending')
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(room.request, old_b.player, range_value='bytes=44-47')
            try:
                self.assertTrue(entered.wait(5), 'HTTP 交付未到达已受理暂停点')
                row = self.db.execute(
                    '''SELECT review_id, lane, take_id, first_byte, last_byte, file_size, state
                       FROM deliveries WHERE id = ?''', (first_delivery[0],),
                ).fetchone()
                self.assertEqual(tuple(row), (page.id, 'B', old_b.take_id, 44, 47, 8044, 'accepted'))
                self.assertEqual(room.finish(page).state, 'closed')
                refused = room.request(old_b.player, range_value='bytes=44-47')
                self.assertEqual(refused.status, 410)
                self.assertEqual(self.db.execute('SELECT COUNT(*) FROM deliveries').fetchone()[0], 1)
                retained = retire_take(self.db, old_b.take_id)
                self.assertEqual(retained.state, 'pending')
                self.assertFalse(retained.usage.open_review)
                self.assertTrue(retained.usage.incomplete_delivery)
                self.assertTrue(asset_available(self.db, old_b.take_id))
            finally:
                resume.set()
            response = future.result(timeout=8)

        self.assert_audio(response, bytes.fromhex('01000200'), 'bytes 44-47/8044')
        state = self.db.execute('SELECT state FROM deliveries WHERE id = ?', (first_delivery[0],)).fetchone()[0]
        self.assertEqual(state, 'complete')
        retired = retire_take(self.db, old_b.take_id)
        self.assertEqual(retired.state, 'reclaimed')
        self.assertFalse(retired.usage.incomplete_delivery)
        self.assertFalse(asset_available(self.db, old_b.take_id))
        self.assertEqual(get_disposition(self.db, old_b.take_id), retired.disposition)
        self.assertEqual(retire_take(self.db, old_b.take_id), retired)
        self.assertEqual(get_take(self.db, old_b.take_id).source, '桥西访谈／初剪 B')
        self.assertEqual(list_revision_history(self.db, DEMO_ITEM, 'B')[0].take_id, old_b.take_id)
        self.assertEqual(room.page(page.location).lanes['B'].revision, 'B1')
        with self.assertRaises(InvalidPublication):
            publish_revision(self.db, DEMO_ITEM, 'B', old_b.take_id, '已清退稿不能发布')

    def test_second_review_retains_take(self):
        self.seed()
        room = self.room()
        first = room.open_review(DEMO_ITEM)
        second = room.open_review(DEMO_ITEM)
        self.assertNotEqual(first.id, second.id)
        old_b = second.lanes['B']
        self.assertEqual(first.lanes['B'].take_id, old_b.take_id)
        self.replace_b()
        self.assertEqual(retire_take(self.db, old_b.take_id).state, 'pending')
        room.finish(first)
        retained = retire_take(self.db, old_b.take_id)
        self.assertEqual(retained.state, 'pending')
        self.assertTrue(retained.usage.open_review)
        self.assertFalse(retained.usage.incomplete_delivery)
        self.assert_audio(room.request(old_b.player, range_value='bytes=44-47'),
                          bytes.fromhex('01000200'), 'bytes 44-47/8044')
        room.finish(second)
        self.assertEqual(retire_take(self.db, old_b.take_id).state, 'reclaimed')
        self.assertFalse(asset_available(self.db, old_b.take_id))

    def test_refuse_current_take(self):
        self.seed()
        take_id = get_current_layout(self.db, DEMO_ITEM).b.take_id
        with self.assertRaisesRegex(RetireRefused, '仍是当前稿'):
            retire_take(self.db, take_id)
        self.assertTrue(asset_available(self.db, take_id))
        self.assertIsNone(get_disposition(self.db, take_id))

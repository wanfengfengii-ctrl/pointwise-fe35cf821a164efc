import struct

from edition.publish import publish_revision
from edition.workbench import DEMO_ITEM, sample_wav
from takes.assets import asset_available
from takes.intake import admit_take
from takes.retire import retire_take
from tests import StudioCase


class ListenTests(StudioCase):
    def test_seek(self):
        a = sample_wav(1600, (101, -101, 102, -102), channels=2)
        b = sample_wav(4000, (1, 2), period=80)
        self.seed()
        room = self.room()
        page = room.open_review(DEMO_ITEM)
        a_link = page.lanes['A'].player
        b_link = page.lanes['B'].player
        self.assertNotEqual(a_link, b_link)
        self.assert_audio(room.request(a_link, range_value='bytes=44-51'), a[44:52], 'bytes 44-51/6444')
        self.assert_audio(room.request(b_link, range_value='bytes=43-47'), b[43:48], 'bytes 43-47/8044')
        self.assert_audio(room.request(a_link, range_value='bytes=48-53'), a[48:54], 'bytes 48-53/6444')
        self.assert_audio(room.request(b_link), b)
        self.assert_audio(room.request(b_link, range_value='bytes=-3'), b[-3:], 'bytes 8041-8043/8044')
        rows = self.db.execute('SELECT lane, take_id, state FROM deliveries ORDER BY id').fetchall()
        self.assertEqual([tuple(row) for row in rows], [
            ('A', page.lanes['A'].take_id, 'complete'), ('B', page.lanes['B'].take_id, 'complete'),
            ('A', page.lanes['A'].take_id, 'complete'), ('B', page.lanes['B'].take_id, 'complete'),
            ('B', page.lanes['B'].take_id, 'complete'),
        ])

    def test_range_at_end(self):
        self.seed()
        room = self.room()
        page = room.open_review(DEMO_ITEM)
        link = page.lanes['B'].player
        b = sample_wav(4000, (1, 2), period=80)
        self.assert_audio(room.request(link, range_value='bytes=8043-8043'), b[-1:], 'bytes 8043-8043/8044')
        self.assert_audio(room.request(link, range_value='bytes=8043-'), b[-1:], 'bytes 8043-8043/8044')
        self.assert_audio(room.request(link, range_value='bytes=8043-9900'), b[-1:], 'bytes 8043-8043/8044')
        for value in ('bytes=8044-', 'bytes=5-4', 'bytes=-0', 'bytes=1-2,4-5', 'items=0-1'):
            with self.subTest(value=value):
                response = room.request(link, range_value=value)
                self.assertEqual(response.status, 416)
                self.assertEqual(response.headers.get('Content-Range'), 'bytes */8044')
                self.assertNotEqual(response.headers.get('Content-Type'), 'audio/wav')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM deliveries').fetchone()[0], 3)

    def test_first_seek_after_revision(self):
        self.seed()
        room = self.room()
        old = room.open_review(DEMO_ITEM)
        old_b = old.lanes['B']
        self.assert_audio(room.request(old.lanes['A'].player, range_value='bytes=44-47'),
                          bytes.fromhex('65009bff'), 'bytes 44-47/6444')
        replacement, _ = self.replace_b()
        pending = retire_take(self.db, old_b.take_id)
        self.assertEqual(pending.state, 'pending')
        self.assertTrue(pending.usage.open_review)
        self.assertFalse(pending.usage.incomplete_delivery)
        self.assertTrue(asset_available(self.db, old_b.take_id))
        new = room.open_review(DEMO_ITEM)
        self.assertEqual((old_b.revision, new.lanes['B'].revision), ('B1', 'B2'))
        self.assertEqual(new.lanes['B'].take_id, replacement.id)
        self.assert_audio(room.request(old_b.player, range_value='bytes=44-47'),
                          bytes.fromhex('01000200'), 'bytes 44-47/8044')
        self.assert_audio(room.request(new.lanes['B'].player, range_value='bytes=44-47'),
                          bytes.fromhex('11001200'), 'bytes 44-47/12044')
        refreshed = room.page(old.location)
        self.assertEqual(refreshed.id, old.id)
        self.assertEqual(refreshed.lanes, old.lanes)
        self.assertEqual(refreshed.close_action, old.close_action)
        self.assertEqual(refreshed.close_fields, old.close_fields)

    def test_equal_bytes_revision(self):
        self.seed()
        room = self.room()
        old = room.open_review(DEMO_ITEM)
        same_bytes = sample_wav(4000, (1, 2), period=80)
        duplicate = admit_take(self.db, '档案室另行交件', same_bytes).take
        publish_revision(self.db, DEMO_ITEM, 'B', duplicate.id, '同声另源')
        new = room.open_review(DEMO_ITEM)
        self.assertEqual((old.lanes['B'].revision, new.lanes['B'].revision), ('B1', 'B2'))
        self.assertNotEqual(old.lanes['B'].take_id, new.lanes['B'].take_id)
        for page in old, new:
            self.assert_audio(room.request(page.lanes['B'].player), same_bytes)
        rows = self.db.execute('SELECT review_id, take_id FROM deliveries ORDER BY id').fetchall()
        self.assertEqual([tuple(row) for row in rows], [(old.id, old.lanes['B'].take_id), (new.id, duplicate.id)])

    def test_ranges_include_ancillary_wav_blocks(self):
        wav = bytearray(sample_wav(4, (1, 2)))
        block = b'JUNK\x03\x00\x00\x00abc\x00'
        wav[12:12] = block
        struct.pack_into('<I', wav, 4, len(wav) - 8)
        self.seed()
        admitted = admit_take(self.db, '带附加块的乙稿', bytes(wav))
        publish_revision(self.db, DEMO_ITEM, 'B', admitted.take_id, '保留原文件布局')
        room = self.room()
        link = room.open_review(DEMO_ITEM).lanes['B'].player
        self.assert_audio(room.request(link, range_value='bytes=20-23'), b'abc\x00', 'bytes 20-23/64')
        self.assert_audio(room.request(link), bytes(wav))

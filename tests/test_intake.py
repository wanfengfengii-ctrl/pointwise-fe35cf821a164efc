import json
from contextlib import closing
from fractions import Fraction
from urllib.parse import urlencode

from edition.history import list_revision_history
from edition.layout import get_current_layout
from edition.publish import InvalidPublication, publish_revision
from edition.workbench import DEMO_ITEM, initialize_demo, sample_wav
from edition.workspace import initialize_workspace, open_workspace
from takes.catalog import get_take
from takes.intake import admit_take
from takes.wav import InvalidWav
from tests import StudioCase


class IntakeTests(StudioCase):
    def test_publish_pair(self):
        room = self.room()
        a = admit_take(self.db, '桥西访谈／原录 <A>', sample_wav(1600, (101, -101, 102, -102), channels=2)).take
        b = admit_take(self.db, '桥西访谈／初剪 B', sample_wav(4000, (1, 2), period=80)).take
        publish_revision(self.db, DEMO_ITEM, 'A', a.id, '初次排稿')
        published = publish_revision(self.db, DEMO_ITEM, 'B', b.id, '初次排稿')
        page = room.open_review(DEMO_ITEM)
        self.assertEqual((published.layout.a.mark, published.layout.b.mark), ('A1', 'B1'))
        self.assertEqual([revision.mark for revision in published.history], ['B1'])
        self.assertEqual((page.lanes['A'].revision, page.lanes['B'].revision), ('A1', 'B1'))
        self.assertEqual((page.lanes['A'].take_id, page.lanes['B'].take_id), (a.id, b.id))
        self.assertTrue(all(lane.player for lane in page.lanes.values()))
        self.assertEqual(page.lanes['B'].duration, '0.500 秒')
        html = room.request(page.location).body.decode('utf-8')
        self.assertIn('桥西访谈／原录 &lt;A&gt;', html)

        expected = {'frames': 1600, 'seconds': '1/5', 'wav_bytes': 6444}
        actual = {'frames': a.frames, 'seconds': str(a.measure.seconds), 'wav_bytes': a.file_size}
        downstream_expected = {'duration': '0.200 秒', 'revision': 'A1'}
        downstream_actual = {'duration': page.lanes['A'].duration, 'revision': page.lanes['A'].revision}
        self.assertEqual(actual, expected)
        self.assertEqual(downstream_actual, downstream_expected)
        print('POINTWISE_SCENARIO ' + json.dumps({
            'case_id': 'v1.stereo_duration',
            'input': {'channels': 2, 'bits': 16, 'rate': 8000, 'payload_bytes': 6400},
            'expected': expected, 'actual': actual,
            'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
            'code_paths': ['takes/pcm.py', 'takes/wav.py', 'takes/catalog.py', 'review/page.py'],
            'oracle': '每帧 2 × 2 字节，6400 ÷ 4 = 1600 帧，1600 ÷ 8000 = 1/5 秒。',
        }, ensure_ascii=False, sort_keys=True))

    def test_independent_sources(self):
        wav = sample_wav(4, (1, 2))
        first = admit_take(self.db, '采访者原件', wav).take
        second = admit_take(self.db, '档案室交件', wav).take
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(get_take(self.db, first.id).source, '采访者原件')
        self.assertEqual(get_take(self.db, second.id).source, '档案室交件')
        self.assertEqual(first.measure.seconds, Fraction(1, 2000))
        self.assertEqual(first.measure.display_seconds(), '0.001')

    def test_replace_one_lane(self):
        self.seed()
        before = get_current_layout(self.db, DEMO_ITEM)
        old_b_history = list_revision_history(self.db, DEMO_ITEM, 'B')
        replacement = admit_take(self.db, '甲稿勘误', sample_wav(1500, (31, 32))).take
        changed = publish_revision(self.db, DEMO_ITEM, 'A', replacement.id, '修正地名')
        self.assertEqual(changed.layout.b, before.b)
        self.assertEqual(list_revision_history(self.db, DEMO_ITEM, 'B'), old_b_history)
        self.assertEqual([(revision.mark, revision.reason) for revision in changed.history],
                         [('A1', '样例初次排稿'), ('A2', '修正地名')])
        page = self.room().open_review(DEMO_ITEM)
        self.assertEqual((page.lanes['A'].take_id, page.lanes['B'].take_id), (replacement.id, before.b.take_id))
        self.assertEqual((page.lanes['A'].revision, page.lanes['B'].revision), ('A2', 'B1'))

    def test_incomplete_pair(self):
        take_id = admit_take(self.db, '仅有甲稿', sample_wav(12, (1, 2))).take_id
        publish_revision(self.db, DEMO_ITEM, 'A', take_id, '先到一份')
        response = self.room().request('/review?' + urlencode({'item': DEMO_ITEM}))
        self.assertEqual(response.status, 409)
        self.assertIn('尚未备齐甲乙两稿', response.body.decode('utf-8'))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM reviews').fetchone()[0], 0)

    def _check_rejected_replacement(self, removed_bytes):
        self.seed()
        before = get_current_layout(self.db, DEMO_ITEM)
        count = self.db.execute('SELECT COUNT(*) FROM takes').fetchone()[0]
        wav = sample_wav(24, (1, 2))
        with self.assertRaises(InvalidWav):
            admit_take(self.db, '尾部缺失', wav[:-removed_bytes])
        with self.assertRaises(InvalidPublication):
            publish_revision(self.db, DEMO_ITEM, 'A', count + 1, '尝试发布未采纳稿')
        with self.assertRaises(InvalidPublication):
            publish_revision(self.db, DEMO_ITEM, 'C', before.a.take_id, '栏位输错')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM takes').fetchone()[0], count)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM assets').fetchone()[0], count)
        self.assertEqual(get_current_layout(self.db, DEMO_ITEM), before)
        self.assertEqual(list_revision_history(self.db, DEMO_ITEM, 'A'), (before.a,))
        page = self.room().open_review(DEMO_ITEM)
        self.assertEqual(page.lanes['A'].take_id, before.a.take_id)

    def test_reject_truncated_wav(self):
        self._check_rejected_replacement(1)

    def test_reject_whole_frame_truncation(self):
        self._check_rejected_replacement(2)

    def test_repeat_seed_after_edit(self):
        self.seed()
        replacement, published = self.replace_b()
        count = self.db.execute('SELECT COUNT(*) FROM takes').fetchone()[0]
        with closing(open_workspace(self.workspace)) as reopened:
            initialize_workspace(reopened)
            self.assertFalse(initialize_demo(reopened))
            self.assertEqual(reopened.execute('SELECT COUNT(*) FROM takes').fetchone()[0], count)
            self.assertEqual(get_current_layout(reopened, DEMO_ITEM), published.layout)
            self.assertEqual(list_revision_history(reopened, DEMO_ITEM, 'B'), published.history)
        page = self.room().open_review(DEMO_ITEM)
        self.assertEqual(page.lanes['B'].take_id, replacement.id)
        self.assertEqual(page.lanes['B'].revision, 'B2')

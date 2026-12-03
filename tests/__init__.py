import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from demo import running_room
from edition.publish import publish_revision
from edition.workbench import DEMO_ITEM, initialize_demo, sample_wav
from edition.workspace import initialize_workspace, open_workspace
from takes.intake import admit_take


class StudioCase(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        self.workspace = Path(scratch) / 'studio.sqlite'
        self.db = self.enterContext(closing(open_workspace(self.workspace)))
        initialize_workspace(self.db)

    def seed(self):
        self.assertTrue(initialize_demo(self.db))

    def room(self, *, before_body=None):
        return self.enterContext(running_room(self.workspace, before_body=before_body))

    def replace_b(self):
        wav = sample_wav(6000, (17, 18), period=100)
        take = admit_take(self.db, '桥西访谈／乙复剪', wav).take
        result = publish_revision(self.db, DEMO_ITEM, 'B', take.id, '收短停顿')
        return take, result

    def assert_audio(self, response, expected_body: bytes, content_range: str | None = None):
        self.assertEqual(response.status, 206 if content_range else 200)
        self.assertEqual(response.headers.get('Content-Type'), 'audio/wav')
        self.assertEqual(response.headers.get('Accept-Ranges'), 'bytes')
        self.assertEqual(response.headers.get('Content-Length'), str(len(expected_body)))
        self.assertEqual(response.headers.get('Content-Range'), content_range)
        self.assertEqual(response.body, expected_body)

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from worklist import WorkList, folder_images


class WorkListTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.files = [self.root / name / '같은 이름.PNG' for name in ('가', '나')]
        for path in self.files:
            path.parent.mkdir()
            path.touch()
        self.work = WorkList()

    def test_duplicate_paths_and_names(self):
        first, second = self.files
        alias = second.parent / '..' / '가' / first.name
        self.assertEqual(self.work.add([first, second, alias]), (2, 1))
        a, b = self.work.items.values()
        self.assertNotEqual(a.id, b.id)
        self.assertNotEqual(self.work.label(a), self.work.label(b))
        self.assertIn('가', self.work.label(a))
        a.checked = False
        self.assertEqual(self.work.add([first]), (0, 1))
        self.assertEqual(self.work.checked, [b])
        del self.work.items[a.id]
        self.assertEqual(self.work.checked, [b])
        self.assertEqual(self.work.label(b), second.name)
        self.work.items.clear()
        self.assertTrue(all(path.exists() for path in self.files))

    def test_folder_is_shallow_and_sorted(self):
        folder = self.files[0].parent
        for name in ('b.WeBP', 'a.jpg', 'bad.txt', 'output.gif'):
            (folder / name).touch()
        (folder / 'sub.png').mkdir()
        (folder / 'sub.png' / 'inner.png').touch()
        self.assertEqual([p.name for p in folder_images(folder)],
                         ['a.jpg', 'b.WeBP', '같은 이름.PNG'])

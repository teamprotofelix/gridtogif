from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from PIL import Image, ImageSequence

from batch import Settings, run_jobs, snapshot
from presets import Preset, load_presets, save_preset
from worklist import GridOverride, WorkList


class PresetTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.path = self.folder / '설정' / 'presets.json'
        self.settings = Settings(3, 3, 0, 0, 200, 0, 0, False, False, False, True, 'white')
        self.preset = Preset(self.settings, True)

    def test_restart_and_schema(self):
        self.assertEqual(load_presets(self.path), {})
        save_preset(self.path, '기본', self.preset)
        other = Preset(replace(self.settings, duration=90, reverse=True), False)
        save_preset(self.path, '빠르게', other)
        self.assertEqual(load_presets(self.path), {'기본': self.preset, '빠르게': other})
        data = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(data['version'], 1)
        self.assertNotIn(str(self.folder), str(data))
        save_preset(self.path, '기본', other)
        self.assertEqual(load_presets(self.path)['기본'], other)

    def test_damage_is_preserved(self):
        self.path.parent.mkdir()
        for data in (b'{', b'\xff', b'[]', b'{"version":2,"presets":{}}',
                     b'{"version":1,"presets":{"bad":null}}'):
            self.path.write_bytes(data)
            with self.assertRaises(ValueError):
                load_presets(self.path)
            with self.assertRaises(ValueError):
                save_preset(self.path, 'new', self.preset)
            self.assertEqual(self.path.read_bytes(), data)

    def test_validation(self):
        for change in [dict(rows=True), dict(gutter=-1), dict(duration=25), dict(limit=10),
                       dict(max_side=9000), dict(infinite=1), dict(background='invalid')]:
            with self.assertRaises(ValueError):
                save_preset(self.path, 'test', Preset(replace(self.settings, **change), True))
        self.assertFalse(self.path.exists())

    def test_failed_replace_keeps_previous_bytes(self):
        save_preset(self.path, '기본', self.preset)
        original = self.path.read_bytes()
        with patch('presets.os.replace', side_effect=PermissionError('read only')):
            with self.assertRaises(PermissionError):
                save_preset(self.path, 'new', self.preset)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    @unittest.skipIf(os.name == 'nt', 'POSIX permissions')
    def test_read_only_directory(self):
        self.path.parent.mkdir()
        self.path.parent.chmod(0o555)
        self.addCleanup(self.path.parent.chmod, 0o755)
        if os.access(self.path.parent, os.W_OK):
            self.skipTest('privileged account')
        with self.assertRaises(PermissionError):
            save_preset(self.path, '기본', self.preset)
        self.assertFalse(self.path.exists())

    def test_only_one_of_ten_changes(self):
        work = WorkList()
        paths = [self.folder / f'시트-{i}.png' for i in range(10)]
        for i, path in enumerate(paths):
            sheet = Image.new('RGB', (66, 66), 'white')
            for n in range(9):
                x, y = n % 3 * 22 + 2, n // 3 * 22 + 2
                sheet.paste((n*20, i, 55), (x, y, x+18, y+18))
            sheet.save(path)
        work.add(paths)
        items = list(work.items.values())

        def pixels():
            results = []
            def notify(update):
                if update.state == '실패':
                    self.fail(update.error)
                if update.result:
                    with Image.open(update.result) as gif:
                        results.append([(frame.size, frame.convert('RGB').tobytes())
                                        for frame in ImageSequence.Iterator(gif)])
            run_jobs(snapshot(items, self.settings, self.folder), notify, Event())
            self.assertEqual(len(results), 10)
            return results

        before = pixels()
        items[4].override = GridOverride(2, 4)
        after = pixels()
        self.assertEqual([i for i in range(10) if before[i] != after[i]], [4])
        self.assertEqual(len(after[4]), 9)
        for n, (size, data) in enumerate(after[4]):
            self.assertEqual(size, (18, 18))
            self.assertEqual(data, bytes([n*20, 4, 55]) * 324)
        previous = snapshot([items[4]], self.settings, self.folder)[0]
        items[4].job = previous
        items[4].override = None
        self.assertEqual(snapshot([items[4]])[0], previous)
        self.assertEqual(items[4].effective(self.settings), self.settings)

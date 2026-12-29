"""Tk integration tests run on Windows CI or a local display."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from PIL import Image


@unittest.skipUnless(sys.platform == 'win32' or os.environ.get('DISPLAY'), 'Tk display required')
class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        from app import App, tk
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.paths = []
        for name, color in [('A', 'red'), ('B', 'blue')]:
            path = self.folder / name / '같은 이름.png'
            path.parent.mkdir()
            Image.new('RGB', (30, 30), color).save(path)
            self.paths.append(path)
        self.root = tk.Tk()
        self.app = App(self.root)
        self.addCleanup(self.shutdown)
        self.root.update()

    def shutdown(self):
        self.app.cancel_timer()
        if self.app.refresh_job:
            self.root.after_cancel(self.app.refresh_job)
        self.root.after_cancel(self.app.poll_job)
        self.root.destroy()

    def test_checked_subset_and_single_dialog(self):
        app = self.app
        with patch('app.filedialog.askopenfilenames', return_value=self.paths[:1]):
            app.open_image()
        with patch('app.filedialog.askdirectory', return_value=self.paths[1].parent):
            app.open_folder()
        self.root.update()
        first, second = app.work.items.values()
        with patch('app.filedialog.askopenfilenames', return_value=()), \
             patch('app.filedialog.askdirectory', return_value=''):
            app.open_image()
            app.open_folder()
        self.assertEqual(list(app.work.items.values()), [first, second])
        app.check_all(False)
        self.assertTrue(app.save_btn.instate(['disabled']))
        x, y, w, h = app.tree.bbox(second.id, '#1')
        app.tree.event_generate('<Button-1>', x=x+w//2, y=y+h//2)
        self.root.update()
        self.assertEqual(app.current, first.id)
        self.assertEqual(app.work.checked, [second])
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.save_btn.invoke()
        deadline = time.monotonic() + 10
        while app.action['text'] != '닫기' and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertEqual(app.action['text'], '닫기')
        app.finish_batch()
        self.assertEqual(first.state, '대기')
        self.assertEqual(second.state, '완료')
        self.assertEqual(list(self.folder.glob('*.gif')), [second.result])
        with Image.open(second.result) as gif:
            self.assertEqual(gif.convert('RGB').getpixel((0, 0)), (0, 0, 255))
        app.remove()
        with patch('app.filedialog.asksaveasfilename', return_value='') as dialog:
            app.save()
            dialog.assert_called_once()
        app.clear()
        self.assertTrue(app.save_btn.instate(['disabled']))
        self.assertTrue(all(p.exists() for p in self.paths))

    def test_preview_selection_and_fields(self):
        app = self.app
        app.add_files(self.paths)
        first, second = app.work.items.values()
        app.tree.selection_set(second.id)
        app.tree.focus(second.id)
        self.root.update()
        self.assertEqual(app.path, second.path)
        self.assertEqual(app.work.checked, [first, second])
        app.toggle_check()
        self.assertEqual(app.work.checked, [first])
        app.vars['duration'].set('25')
        app.refresh()
        self.assertTrue(app.fields['duration'].instate(['invalid']))
        self.assertIn('프레임 시간', app.field_error['text'])
        app.vars['duration'].set('200')
        app.refresh()
        self.assertFalse(app.fields['duration'].instate(['invalid']))
        self.assertTrue(app.preview_frames, app.status["text"])
        app.step(-1)
        self.assertFalse(app.playing)
        self.assertEqual(app.index, 8)

    def test_core_actions_at_three_scales(self):
        app = self.app
        for percent in (100, 125, 150):
            self.root.tk.call('tk', 'scaling', percent / 75)
            self.root.geometry('850x610' if percent > 100 else '1120x760')
            self.root.update()
            for button in [*app.actions, app.options_btn, app.save_btn, app.play_btn]:
                self.assertTrue(button.winfo_ismapped(), button['text'])
                self.assertGreaterEqual(button.winfo_width(), button.winfo_reqwidth(), button['text'])

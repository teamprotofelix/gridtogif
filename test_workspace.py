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
        self.app.busy = False
        self.app.close()

    def wait_preview(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.root.update()
            if self.app.preview_frames and self.app.refresh_job is None:
                return
            time.sleep(.01)
        self.fail(self.app.status['text'])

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
        self.wait_preview()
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
        self.wait_preview()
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

    def test_timer_changes_preserve_frame_and_position(self):
        app = self.app
        app.add_files(self.paths)
        self.wait_preview()
        app.step(1)
        frames = app.preview_frames
        with patch.object(app.worker, 'submit', wraps=app.worker.submit) as submit:
            app.vars['duration'].set('340')
            app.vars['loop'].set('한 번만')
            app.refresh()
            submit.assert_not_called()
        self.assertEqual(app.index, 1)
        self.assertEqual(app.preview_duration, 340)
        self.assertIs(app.preview_frames, frames)
        app.reverse.set(True)
        app.refresh()
        deadline = time.monotonic() + 5
        while app.order[0] != 8 and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertIs(app.preview_frames[0], frames[8])

    def test_rapid_switch_and_resize_keeps_latest(self):
        app = self.app
        errors = []
        self.root.report_callback_exception = lambda *args: errors.append(args)
        app.add_files(self.paths)
        keys = list(app.work.items)
        for i in range(30):
            self.root.geometry(f'{1000+i*3}x720')
            app.tree.selection_set(keys[i % 2])
            self.root.update()
        self.wait_preview()
        self.assertEqual(errors, [])
        self.assertEqual(app.current, keys[1])
        self.assertEqual(app.preview_frames[0].getpixel((0, 0)), (0, 0, 255))

    def test_slow_first_file_cannot_replace_second(self):
        import threading
        from gif_grid import load_image
        app = self.app
        entered, release = threading.Event(), threading.Event()
        threads = []

        def delayed(path):
            threads.append(threading.get_ident())
            if path.samefile(self.paths[0]):
                entered.set()
                release.wait(5)
            return load_image(path)

        with patch('preview.load_image', delayed):
            app.add_files(self.paths)
            self.assertTrue(entered.wait(3))
            app.tree.selection_set(list(app.work.items)[1])
            self.root.update()
            release.set()
            self.wait_preview()
        self.assertNotIn(threading.get_ident(), threads)
        self.assertTrue(app.path.samefile(self.paths[1]))
        self.assertEqual(app.preview_frames[0].getpixel((0, 0)), (0, 0, 255))
        self.assertEqual(next(iter(app.work.items.values())).size, '—')

    def test_clear_during_render(self):
        import threading
        from preview import PreviewCache
        entered, release = threading.Event(), threading.Event()
        compute = PreviewCache.compute

        def slow(cache, request):
            entered.set()
            release.wait(5)
            return compute(cache, request)

        app = self.app
        with patch.object(PreviewCache, 'compute', slow):
            app.add_files(self.paths)
            self.assertTrue(entered.wait(3))
            app.clear()
            release.set()
            app.worker.close()
            app.worker.thread.join(3)
        self.assertFalse(app.worker.thread.is_alive())
        self.assertIsNone(app.worker.take())
        self.assertFalse(app.preview_frames)
        self.assertIsNone(app.image)

    def test_broken_file_stops_refreshing_and_recovers(self):
        app = self.app
        self.paths[0].write_bytes(b'invalid')
        app.add_files(self.paths)
        first, second = app.work.items.values()
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            self.root.update()
            if first.preview_error and not app.refresh_job and app.status['text'].startswith('미리보기 오류'):
                break
            time.sleep(.01)
        self.assertTrue(first.preview_error)
        self.assertIsNone(app.refresh_job)
        app.tree.selection_set(second.id)
        self.wait_preview()
        self.assertFalse(second.preview_error)
        self.assertEqual(app.image.getpixel((0, 0)), (0, 0, 255, 255))

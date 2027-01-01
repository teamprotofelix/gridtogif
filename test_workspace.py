"""Tk integration tests run on Windows CI or a local display."""
import gc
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
        # Finalize old Tk variables on the UI thread before starting workers.
        gc.collect()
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
        self.app = App(self.root, self.folder / 'presets.json')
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

    def test_automatic_preview_switch_and_changed_source(self):
        from test_measured import sheet
        app = self.app
        image, boxes = sheet((2, 4), (3,), (1, 2, 3, 4))
        image.save(self.paths[0])
        app.preset(1, 2)
        app.add_files(self.paths[:1])
        self.wait_preview()
        self.assertEqual(app.layout.boxes, boxes)
        self.assertIn('6프레임', app.status['text'])
        app.mode_buttons[1].invoke()
        self.wait_preview()
        self.assertEqual(len(app.order), 2)
        app.mode_buttons[0].invoke()
        self.wait_preview()
        self.assertEqual(app.layout.boxes, boxes)
        image.transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(self.paths[0])
        app.single_btn.invoke()
        self.wait_batch()
        self.assertEqual(app.work.items[app.current].state, '확인 필요')
        self.assertFalse(list(self.paths[0].parent.glob('*.gif')))
        self.wait_preview()
        self.assertNotEqual(app.layout.boxes, boxes)
        self.assertEqual(app.vars['cols'].get(), '2')

    def test_preview_decision_reaches_both_export_workers(self):
        from test_measured import sheet
        app = self.app
        image, boxes = sheet((2, 4), (3,), (1, 2, 3, 4))
        image.save(self.paths[0])
        app.add_files(self.paths[:1])
        self.wait_preview()
        with patch('batch.analyze', side_effect=AssertionError) as detect:
            app.single_btn.invoke()
            self.wait_batch()
            item = app.work.items[app.current]
            self.assertEqual(item.state, '완료')
            app.select_tab(1)
            self.wait_preview()
            with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
                app.save_btn.invoke()
                self.wait_batch()
            self.assertEqual(len(item.photo_paths), len(boxes))
            detect.assert_not_called()

    def test_auto_transfer_and_real_choice_dialog(self):
        from test_measured import sheet
        from tkinter import Toplevel
        app = self.app
        sheet((2,), (3,), (1, 2, 3, 4))[0].save(self.paths[0])
        app.tabs[1].invoke()
        app.add_files(self.paths[:1])
        self.wait_preview()
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.single_btn.invoke()
        self.wait_batch()
        item = app.work.items[app.current]
        self.assertEqual(len(item.photo_paths), 4)
        self.assertTrue(all(p.suffix == '.png' for p in item.photo_paths))
        app.transfer_btn.invoke()
        self.wait_batch()
        self.wait_sequence()
        self.assertEqual(app.sequence.paths, list(item.photo_paths))
        app.tabs[1].invoke()

        def cancel():
            for window in self.root.winfo_children() + app.sequence.winfo_children():
                if isinstance(window, Toplevel):
                    window.destroy()

        self.root.after(100, cancel)
        app.transfer_btn.invoke()
        self.assertFalse(app.composing)
        self.assertEqual(app.sequence.paths, list(item.photo_paths))

    def wait_sequence(self):
        deadline = time.monotonic()+5
        while time.monotonic() < deadline:
            self.root.update()
            if self.app.sequence.frames:
                return
            time.sleep(.01)
        self.fail(self.app.sequence.status['text'])

    def test_checked_manual_includes_auto_hold_and_review(self):
        from test_confidence import broken_sheet
        from worklist import GridOverride
        app = self.app
        for path, n in zip(self.paths, [10, 4]):
            broken_sheet(n).save(path)
        app.add_files(self.paths)
        app.preset(2, 2)
        self.wait_preview()
        first, second = app.work.items.values()
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.save_btn.invoke()
            self.wait_batch()
            self.assertEqual((first.state, second.state), ('보류', '확인 필요'))
            self.assertFalse(list(self.folder.glob('*.gif')))
            second.override = GridOverride(1, 1, 3, 2)
            app.mode_buttons[1].invoke()
            self.assertEqual(app.save_btn['text'], '체크 2장 일괄 저장…')
            with patch('batch.assess_unified', side_effect=AssertionError):
                app.save_btn.invoke()
                self.assertTrue(all(b.instate(['disabled']) for b in app.mode_buttons))
                self.wait_batch()
            for item, dims in [(first, (2, 2)), (second, (3, 2))]:
                self.assertEqual(item.state, '완료')
                self.assertFalse(item.job.automatic)
                self.assertEqual((item.job.settings.rows, item.job.settings.cols), dims)
            self.assertNotEqual(first.result, second.result)
            app.save_btn.invoke()
            self.wait_batch()
            self.assertEqual(len(list(self.folder.glob('*.gif'))), 4)

    def test_transfer_is_ordered_and_atomic(self):
        app = self.app
        app.tabs[1].invoke()
        app.add_files(self.paths)
        app.mode_buttons[1].invoke()
        app.preset(2, 2)
        app.vars['photo_format'].set('JPG')
        self.wait_preview()
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.save_btn.invoke()
            self.wait_batch()
        first, second = app.work.items.values()
        self.assertTrue(app.transfer_btn.winfo_ismapped())
        self.assertEqual(first.result, second.result)
        self.assertTrue(set(first.photo_paths).isdisjoint(second.photo_paths))
        extra = first.result / 'extra.jpg'
        Image.new('RGB', (4, 4)).save(extra)
        expected = [first.result / f'{first.path.stem}_{i:03d}.jpg' for i in range(1, 5)]
        self.assertEqual(list(first.photo_paths), expected)
        seq = app.sequence
        seq.add(self.paths)
        with patch('sequence_panel.choose_transfer', return_value=''):
            app.transfer_btn.invoke()
        self.assertFalse(app.composing)
        self.assertEqual(seq.paths, self.paths)
        with patch('sequence_panel.choose_transfer', return_value='append'):
            app.transfer_btn.invoke()
            self.wait_batch()
        self.assertTrue(app.composing)
        self.assertEqual(seq.paths, self.paths+expected)
        app.tabs[1].invoke()
        with patch('sequence_panel.choose_transfer', return_value='replace'):
            app.transfer_btn.invoke()
            self.wait_batch()
        self.assertEqual(seq.paths, expected)
        app.tabs[1].invoke()
        app.tree.selection_set(second.id)
        self.root.update()
        second.photo_paths[0].unlink()
        with patch('sequence_panel.choose_transfer', return_value='replace'), \
                patch('app.messagebox.showerror') as error:
            app.transfer_btn.invoke()
            self.wait_batch()
            error.assert_called_once()
            self.assertIn(str(second.photo_paths[0]), error.call_args.args[1])
        self.assertFalse(app.composing)
        self.assertEqual(seq.paths, expected)
        self.assertTrue(extra.exists())

    def test_pinned_canvas_survives_reorder_remove_and_save(self):
        app = self.app
        app.tabs[2].invoke()
        seq = app.sequence
        Image.new('RGB', (50, 80), 'green').save(self.paths[1])
        seq.add([self.paths[0], self.paths[1], self.paths[1]])
        self.wait_sequence()
        seq.pin.invoke()
        self.wait_sequence()
        self.assertTrue(seq.limit_input.instate(['disabled']))
        seq.reverse()
        self.wait_sequence()
        self.assertEqual(seq.preview_size, (30, 30))
        seq.remove()
        self.wait_sequence()
        dest = self.folder / 'fixed.gif'
        with patch('app.filedialog.asksaveasfilename', return_value=str(dest)), \
                patch('app.messagebox.showinfo'):
            seq.save_btn.invoke()
            self.wait_batch()
        with Image.open(dest) as gif:
            self.assertEqual((gif.size, gif.n_frames), ((30, 30), 2))
        self.assertTrue(seq.limit_input.instate(['disabled']))
        seq.pin.invoke()
        self.wait_sequence()
        self.assertEqual(seq.preview_size, (50, 80))
        seq.pin.invoke()
        with patch('app.messagebox.askyesno', return_value=True):
            seq.clear(True)
        self.assertIsNone(seq.fixed_size)
        self.assertFalse(seq.limit_input.instate(['disabled']))

    def test_thumbnail_resume_and_retry_only_target_rows(self):
        from thumbnails import Thumbnail
        from threading import Event
        self.app.tabs[3].invoke()
        panel = self.app.thumbnails
        self.root.geometry('850x610')
        bad = self.folder / 'broken.png'
        bad.write_bytes(b'not an image')
        last = self.folder / 'last.png'
        Image.new('RGB', (100, 50), 'orange').save(last)
        panel.add([self.paths[0], bad, self.paths[1], last])
        panel.limit.set('20')
        entered, release = Event(), Event()
        save = Thumbnail.save

        def pause(settings, source, *args, **kwargs):
            if source == self.paths[1]:
                entered.set()
                release.wait(5)
            return save(settings, source, *args, **kwargs)

        with patch.object(Thumbnail, 'save', pause), patch(
                'thumbnail_panel.filedialog.askdirectory', return_value=str(self.folder)):
            panel.save_btn.invoke()
            try:
                self.assertTrue(entered.wait(4))
                panel.stop_btn.invoke()
            finally:
                release.set()
            self.wait_batch()
        self.root.update()
        self.assertEqual([panel.tree.set(str(i), 'state') for i in range(4)],
                         ['완료', '실패', '완료', '미처리'])
        self.assertTrue(panel.resume_btn.winfo_ismapped())
        self.assertTrue(panel.retry_btn.winfo_ismapped())
        panel.tree.focus('1')
        with patch('thumbnail_panel.messagebox.showinfo') as dialog:
            from types import SimpleNamespace
            panel.show_result(SimpleNamespace(num='??'))
            self.assertIn(panel.results[bad].note, dialog.call_args.args[1])
        saved = [panel.results[path].output for path in self.paths]
        stamps = [(p.read_bytes(), p.stat().st_mtime_ns) for p in saved]
        extra = self.folder / 'new.png'
        Image.new('RGB', (40, 40)).save(extra)
        panel.add([extra])
        panel.limit.set('0')
        panel.format.set('JPG')
        with patch('thumbnail_panel.filedialog.askdirectory') as choose:
            panel.resume_btn.invoke()
            self.wait_batch()
            choose.assert_not_called()
        self.assertEqual(int(panel.bar['maximum']), 1)
        self.assertEqual(panel.results[bad].state, '실패')
        self.assertNotIn(extra, panel.results)
        with Image.open(panel.results[last].output) as im:
            self.assertEqual((im.format, im.size), ('PNG', (20, 10)))
        panel.tree.selection_set('0')
        panel.remove()
        self.assertEqual(panel.tree.set('0', 'state'), '실패')
        Image.new('RGB', (30, 30), 'blue').save(bad)
        with patch('thumbnail_panel.filedialog.askdirectory', return_value=''):
            panel.retry_btn.invoke()
        self.assertEqual(panel.results[bad].state, '실패')
        with patch('thumbnail_panel.filedialog.askdirectory', return_value=str(self.folder)):
            panel.retry_btn.invoke()
            self.wait_batch()
        self.assertEqual(panel.results[bad].state, '완료')
        self.assertEqual(panel.tree.set('0', 'output'), 'broken_thumbnail.png')
        self.assertEqual(stamps, [(p.read_bytes(), p.stat().st_mtime_ns) for p in saved])
        self.assertEqual(len(list(self.folder.glob('*_thumbnail*.png'))), 4)
        self.assertFalse(panel.recovery.winfo_manager())

    def test_thumbnail_write_error_retry_and_reset(self):
        self.app.tabs[3].invoke()
        panel = self.app.thumbnails
        panel.add(self.paths)
        destination = self.folder / 'other'
        destination.mkdir()
        from thumbnails import publish_new

        def deny_second(temp, target):
            if target.stem.endswith('_2'):
                raise PermissionError('권한 없음')
            publish_new(temp, target)

        with patch('thumbnails.publish_new', deny_second), patch(
                'thumbnail_panel.filedialog.askdirectory', return_value=str(self.folder)):
            panel.save()
            self.wait_batch()
        self.assertIn('권한 없음', panel.tree.set('1', 'output'))
        first = panel.results[self.paths[0]].output
        stamp = first.read_bytes(), first.stat().st_mtime_ns
        with patch('thumbnail_panel.filedialog.askdirectory', return_value=str(destination)):
            panel.retry_btn.invoke()
            self.wait_batch()
        self.assertEqual(stamp, (first.read_bytes(), first.stat().st_mtime_ns))
        self.assertEqual(panel.results[self.paths[1]].output.parent, destination)
        self.assertEqual(len(list(destination.iterdir())), 1)
        with patch('thumbnail_panel.messagebox.askyesno', return_value=True):
            panel.clear()
        self.assertFalse(panel.results)
        self.assertIsNone(panel.batch_settings)

    def test_thumbnail_tab_batch_and_isolation(self):
        app = self.app
        app.add_files(self.paths)
        app.sequence.add(self.paths)
        app.tabs[3].invoke()
        self.root.geometry('850x610')
        self.root.update()
        panel = app.thumbnails
        self.assertTrue(panel.winfo_ismapped())
        self.assertFalse(app.collage_panel.winfo_ismapped())
        self.assertFalse(app.sequence.winfo_ismapped())
        self.assertTrue(panel.save_btn.instate(['disabled']))
        with patch('app.filedialog.askdirectory', return_value=str(self.paths[0].parent)):
            panel.add_folder()
        with patch('app.filedialog.askopenfilenames', return_value=self.paths):
            panel.choose()
        self.assertEqual(panel.paths, self.paths)
        panel.limit.set('0')
        self.assertTrue(panel.save_btn.instate(['disabled']))
        panel.limit.set('20')
        panel.format.set('JPG')
        with patch('app.filedialog.askdirectory', return_value=''):
            panel.save_btn.invoke()
        self.assertFalse(app.busy)
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            panel.save_btn.invoke()
            self.assertTrue(all(tab.instate(['disabled']) for tab in app.tabs))
            self.wait_batch()
        self.assertIn('성공 2', panel.status['text'])
        self.assertEqual({p.name for p in self.folder.glob('*.jpg')},
                         {'같은 이름_thumbnail.jpg', '같은 이름_thumbnail_2.jpg'})
        for p in self.folder.glob('*.jpg'):
            with Image.open(p) as result:
                self.assertEqual(result.size, (20, 20))
        with patch('app.messagebox.askyesno', return_value=True):
            panel.clear()
            self.assertEqual(panel.limit.get(), '20')
            panel.add(self.paths)
            panel.clear(True)
        self.assertEqual(panel.limit.get(), '320')
        self.assertEqual(panel.format.get(), 'PNG')
        self.assertFalse(panel.paths)
        self.assertEqual(app.sequence.paths, self.paths)
        app.tabs[1].invoke()
        self.assertEqual(len(app.work.items), 2)
        self.assertEqual(app.settings().output, 'photos')

    def test_task_tabs_hide_irrelevant_settings(self):
        app = self.app
        if not app.options.winfo_manager():
            app.toggle_settings()
        app.add_files(self.paths[:1])
        self.wait_preview()
        app.vars['duration'].set('invalid')
        app.tabs[1].invoke()
        self.wait_preview()
        self.assertEqual(app.settings().output, 'photos')
        self.assertFalse(app.timing.winfo_ismapped())
        self.assertFalse(app.play_btn.winfo_ismapped())
        self.assertTrue(app.format_combo.winfo_ismapped())
        self.assertFalse(app.quality_spin.winfo_ismapped())
        self.assertIsNone(app.timer)
        app.vars['photo_format'].set('JPG')
        self.root.update()
        self.assertTrue(app.quality_spin.winfo_ismapped())
        app.vars['duration'].set('200')
        app.tabs[0].invoke()
        self.root.update()
        self.assertTrue(app.timing.winfo_ismapped())
        self.assertFalse(app.format_combo.winfo_ismapped())
        self.assertEqual(len(app.work.items), 1)

    def test_photo_list_multiselect_drag_keys_undo_and_export(self):
        app = self.app
        app.tabs[2].invoke()
        seq = app.sequence
        tree = seq.tree
        red, blue = self.paths
        green = self.folder / '가.png'
        yellow = self.folder / '나.png'
        Image.new('RGB', (40, 20), 'red').save(red)
        Image.new('RGB', (20, 40), 'blue').save(blue)
        Image.new('RGB', (30, 30), 'lime').save(green)
        Image.new('RGB', (60, 30), 'yellow').save(yellow)
        original = [red, blue, red, green, yellow]
        seq.add(original)
        self.wait_sequence()
        self.assertIn('A', tree.set('0', 'file'))
        self.assertIn('B', tree.set('1', 'file'))
        self.assertEqual(tree.set('3', 'file'), green.name)
        self.assertTrue(tree.item('0', 'image'))
        seq.pin.invoke()
        self.wait_sequence()
        tree.focus_force()
        self.root.update()

        def mouse(event, row, quarter=1):
            x, y, w, h = tree.bbox(str(row))
            tree.event_generate(event, x=x+20, y=y+h*quarter//4)
            self.root.update()

        mouse('<Control-ButtonPress-1>', 2)
        mouse('<Control-ButtonRelease-1>', 2)
        self.assertEqual(seq.selected(), (0, 2))
        mouse('<ButtonPress-1>', 0)
        mouse('<B1-Motion>', 3, 3)
        mouse('<ButtonRelease-1>', 3, 3)
        self.assertEqual(seq.paths, [blue, green, red, red, yellow])
        self.assertEqual(seq.selected(), (2, 3))
        tree.event_generate('<Control-Up>')
        self.root.update()
        self.assertEqual(seq.paths, [blue, red, red, green, yellow])
        tree.event_generate('<Control-Down>')
        self.root.update()
        self.assertEqual(seq.selected(), (2, 3))
        seq.remove()
        self.assertEqual(seq.paths, [blue, green, yellow])
        tree.event_generate('<Control-z>')
        self.root.update()
        self.assertEqual(seq.selected(), (2, 3))
        seq.sort_names()
        self.assertEqual(seq.paths, [green, blue, red, red, yellow])
        seq.undo()
        seq.reverse()
        seq.undo()
        self.wait_sequence()
        self.assertEqual(seq.paths, [blue, green, red, red, yellow])
        self.assertEqual(seq.preview_size, (40, 20))
        seq.toggle()
        tree.selection_set('0')
        self.root.update()
        self.assertIsNotNone(seq.timer)
        self.assertNotEqual(seq.display, seq.index)
        self.assertIn('▶', tree.set(str(seq.display), 'n'))
        seq.pause()
        dest = self.folder / 'edited.gif'
        with patch('app.filedialog.asksaveasfilename', return_value=str(dest)), \
                patch('app.messagebox.showinfo'):
            seq.save_btn.invoke()
            self.wait_batch()
        with Image.open(dest) as gif:
            self.assertEqual((gif.size, gif.n_frames), ((40, 20), 4))
            for i, (rgb, delay) in enumerate([((0, 0, 255), 200), ((0, 255, 0), 200),
                                              ((255, 0, 0), 400), ((255, 255, 0), 200)]):
                gif.seek(i)
                self.assertEqual(gif.convert('RGB').getpixel((20, 10)), rgb)
                self.assertEqual(gif.info['duration'], delay)

    def test_photo_list_boundaries_history_and_reset(self):
        seq = self.app.sequence
        self.app.tabs[2].invoke()
        seq.add(self.paths * 40)
        self.wait_sequence()
        self.assertLess(len(seq.icons), len(seq.paths))
        seq.tree.yview_moveto(1)
        self.root.update()
        self.assertIn(79, seq.icons)
        seq.tree.selection_set('0', '2')
        seq.move(-1)
        self.assertEqual(seq.selected(), (0, 1))
        seq.undo()
        self.assertEqual(seq.selected(), (0, 2))
        seq.select_all()
        seq.remove()
        self.assertFalse(seq.paths)
        seq.undo()
        self.assertEqual(seq.paths, self.paths * 40)
        with patch('app.messagebox.askyesno', return_value=True):
            seq.clear()
        seq.undo()
        self.assertFalse(seq.paths)
        self.assertFalse(seq.icons)
        self.assertFalse(seq.history)

    def test_sequence_timing_reuses_frames_and_changed_source_blocks_save(self):
        from sequence_panel import load_image
        self.app.tabs[2].invoke()
        seq = self.app.sequence
        files = [self.folder / f'{i}.png' for i in range(16)]
        for i, path in enumerate(files):
            Image.new('RGB', (32, 32), (i, 0, 0)).save(path)
        with patch('sequence_panel.load_image', wraps=load_image) as load:
            seq.add(files)
            self.wait_sequence()
            self.assertEqual(load.call_count, 16)
            load.reset_mock()
            frames = seq.frames
            seq.toggle()
            for duration in range(200, 1200, 10):
                seq.duration.set(str(duration))
                seq.repeat.set('한 번만' if duration % 20 else '무한 반복')
            self.assertIsNotNone(seq.timer)
            self.assertIs(seq.frames, frames)
            self.assertIn('19.04초', seq.status['text'])
            self.assertIn('한 번만', seq.status['text'])
            seq.duration.set('')
            self.assertIsNone(seq.timer)
            self.assertTrue(seq.save_btn.instate(['disabled']))
            seq.duration.set('200')
            self.assertTrue(seq.save_btn.instate(['!disabled']))
            seq.reverse()
            self.wait_sequence()
            self.assertIs(seq.frames[0], frames[-1])
            self.assertEqual(load.call_count, 0)
            Image.new('RGB', (10, 11), 'green').save(files[0])
            dest = self.folder / 'blocked.gif'
            with patch('app.filedialog.asksaveasfilename', return_value=str(dest)), \
                    patch('app.messagebox.showwarning') as warning:
                seq.save_btn.invoke()
                self.wait_batch()
                warning.assert_called_once()
                self.assertIn(files[0].name, warning.call_args.args[1])
            self.assertFalse(dest.exists())
            self.wait_sequence()
            self.assertEqual(load.call_count, 1)

    def test_sequence_superseded_decode_and_shutdown(self):
        from threading import Event
        from sequence_panel import load_image
        seq = self.app.sequence
        started, release = Event(), Event()

        def slow(path):
            started.set()
            release.wait(3)
            return load_image(path)

        with patch('sequence_panel.load_image', side_effect=slow):
            seq.add(self.paths)
            seq.after_cancel(seq.pending)
            seq.prepare()
            try:
                self.assertTrue(started.wait(2))
                seq.reverse()
            finally:
                release.set()
            self.wait_sequence()
            self.assertEqual(seq.frames[0].getpixel((0, 0)), (0, 0, 255))
            started.clear()
            release.clear()
            seq.bg.set('검정색')
            seq.after_cancel(seq.pending)
            seq.prepare()
            late = seq.future
            try:
                self.assertTrue(started.wait(2))
                seq.shutdown()
                self.assertTrue(seq.stop.is_set())
            finally:
                release.set()
            self.assertIsNone(late.result(timeout=3))
            self.assertIsNone(seq.future)

    def test_sequence_tab_export_and_isolation(self):
        app = self.app
        app.add_files(self.paths[:1])
        app.tabs[2].invoke()
        self.root.update()
        self.assertFalse(app.collage_panel.winfo_ismapped())
        seq = app.sequence
        seq.add(self.paths)
        seq.move(1)
        self.assertEqual(seq.paths, self.paths[::-1])
        seq.duration.set('300')
        deadline = time.monotonic()+5
        while not seq.frames and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertEqual(len(seq.frames), 2)
        seq.toggle()
        self.assertIsNotNone(seq.timer)
        dest = self.folder / 'sequence.gif'
        with patch('app.filedialog.asksaveasfilename', return_value=str(dest)), \
                patch('app.messagebox.showinfo'), patch('app.messagebox.showerror') as error:
            seq.save_btn.invoke()
            self.assertTrue(all(tab.instate(['disabled']) for tab in app.tabs))
            self.wait_batch()
            error.assert_not_called()
        with Image.open(dest) as gif:
            self.assertEqual(gif.n_frames, 2)
            self.assertEqual(gif.info['duration'], 300)
            self.assertEqual(gif.convert('RGB').getpixel((0, 0)), (0, 0, 255))
        app.tabs[0].invoke()
        self.root.update()
        self.assertEqual(len(app.work.items), 1)
        self.assertEqual(len(seq.paths), 2)
        self.assertFalse(seq.winfo_ismapped())

    def test_manual_followup_only_pending_and_restore(self):
        from test_confidence import broken_sheet
        app = self.app
        files = [self.folder / f'{i}.png' for i in range(6)]
        for path, length in zip(files, (0, 4, 10, 0, 0, 0)):
            broken_sheet(length).save(path)
        files[4].write_bytes(b'broken')
        app.add_files(files)
        self.wait_preview()
        items = list(app.work.items.values())
        app.toggle_check(key=items[-1].id)
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.save_btn.invoke()
            self.wait_batch()
        self.assertEqual([i.state for i in items], ['완료', '확인 필요', '보류', '완료', '실패', '대기'])
        saved = {i.result: (i.result.read_bytes(), i.result.stat().st_mtime_ns)
                 for i in items if i.result}
        app.pending_btn.invoke()
        self.assertEqual(app.work.checked, items[1:3])
        self.assertEqual(app.split_mode.get(), '자동 인식')
        app.check_all(False)
        app.restore_btn.invoke()
        self.assertEqual(app.work.checked, items[:-1])
        app.preset(2, 2)
        app.correct_btn.invoke()
        self.wait_preview()
        self.assertEqual(app.current, items[1].id)
        self.assertEqual(app.split_mode.get(), '수동 설정')
        self.assertIn('공통 설정', app.output_hint['text'])
        self.assertEqual(app.work.checked, items[1:3])
        with patch('app.filedialog.askdirectory', return_value=''):
            app.save_btn.invoke()
        self.assertFalse(app.busy)
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.save_btn.invoke()
            self.wait_batch()
        self.assertEqual((app.total, app.success), (2, 2))
        self.assertEqual(len(list(self.folder.glob('*.gif'))), 4)
        for path, data in saved.items():
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), data)
        self.assertFalse(app.pending_btn.winfo_manager())
        app.remove()
        app.add_files(self.paths[:1])
        added = list(app.work.items.values())[-1]
        app.toggle_check(key=added.id)
        app.restore_btn.invoke()
        self.assertEqual(app.work.checked, [items[0], *items[2:5]])
        self.assertFalse(added.checked)

    def test_default_mixed_auto_batch(self):
        from test_collage import collage
        from test_unified import scenes
        app = self.app
        scenes([(0, 0, 180, 180), (180, 0, 360, 180),
                (0, 180, 180, 360), (180, 180, 360, 360)]).save(self.paths[0])
        collage().save(self.paths[1])
        app.add_files(self.paths)
        self.wait_preview()
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.save_btn.invoke()
            self.wait_batch()
        first, second = app.work.items.values()
        self.assertIn('2행 × 2열', first.auto_note)
        self.assertIn('콜라주 4개 영역', second.auto_note)
        self.assertIsNone(first.job.collage)
        self.assertIsNone(second.job.collage)

    def test_manual_gif_after_auto_hold(self):
        app = self.app
        image = Image.new('RGB', (64, 64))
        image.putdata([(x*3, y*3, 90) for y in range(64) for x in range(64)])
        image.save(self.paths[0])
        app.add_files(self.paths[:1])
        self.wait_preview()
        app.single_btn.invoke()
        self.wait_batch()
        item = app.work.items[app.current]
        self.assertIn(item.state, ('보류', '확인 필요'))
        app.preset(2, 2)
        app.vars['outer'].set('2')
        app.vars['gutter'].set('4')
        self.wait_preview()
        dest = self.folder / 'manual.gif'
        with patch('app.filedialog.asksaveasfilename', return_value=str(dest)), \
                patch('app.messagebox.showinfo'), patch('app.messagebox.showerror'):
            app.mode_buttons[1].invoke()
            app.single_btn.invoke()
            self.wait_batch()
        self.assertEqual(item.state, '완료')
        with Image.open(dest) as gif:
            self.assertEqual((gif.n_frames, gif.size), (4, (28, 28)))

    def test_manual_photos_only_highlighted_pending_row(self):
        app = self.app
        app.add_files(self.paths)
        app.vars['output'].set('개별 사진')
        self.wait_preview()
        first, second = app.work.items.values()
        first.state = '확인 필요'
        first.checked = False
        app.update_controls()
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.mode_buttons[1].invoke()
            app.single_btn.invoke()
            self.wait_batch()
        self.assertEqual(len(first.photo_paths), 9)
        self.assertEqual(second.state, '대기')
        self.assertFalse(first.checked)

    def test_reset_scope_and_cancel(self):
        app = self.app
        app.add_files(self.paths)
        app.preset(2, 2)
        app.detection.set('콜라주')
        self.wait_preview()
        with patch.object(self.root, 'report_callback_exception') as errors, \
                patch('app.messagebox.askyesno', side_effect=[False, True, True]):
            app.new_project()
            self.assertEqual(len(app.work.items), 2)
            app.clear()
            self.assertFalse(app.work.items)
            self.assertIsNone(app.image)
            self.assertEqual(app.vars['rows'].get(), '2')
            self.assertEqual(app.detection.get(), '콜라주')
            app.add_files(self.paths)
            app.new_project()
        self.assertFalse(app.work.items)
        errors.assert_not_called()
        self.assertEqual(app.detection.get(), '자동 판단')
        self.assertEqual({k: v.get() for k, v in app.vars.items()}, app.defaults)
        self.assertTrue(all(p.exists() for p in self.paths))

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
            app.mode_buttons[1].invoke()
            app.save_btn.invoke()
        deadline = time.monotonic() + 10
        while app.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertFalse(app.busy)
        self.assertEqual(app.success, 1)
        self.assertEqual(first.state, '대기')
        self.assertEqual(second.state, '완료')
        self.assertEqual(list(self.folder.glob('*.gif')), [second.result])
        with Image.open(second.result) as gif:
            self.assertEqual(gif.convert('RGB').getpixel((0, 0)), (0, 0, 255))
        app.remove()
        self.wait_preview()
        with patch('app.filedialog.asksaveasfilename', return_value='') as dialog:
            app.save_selected()
            dialog.assert_called_once()
        with patch('app.messagebox.askyesno', return_value=True):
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

    def test_tab_keyboard_wrap_and_busy_lock(self):
        app = self.app
        self.root.focus_force()
        self.root.update()
        self.root.event_generate('<Control-Key-4>')
        self.root.update()
        self.assertTrue(app.thumbnails.winfo_ismapped())
        app.tabs[3].event_generate('<Right>')
        self.root.update()
        self.assertTrue(app.tabs[0].instate(['selected']))
        app.tabs[0].event_generate('<Left>')
        self.root.update()
        self.assertTrue(app.tabs[3].instate(['selected']))
        app.lock_sequence(True)
        self.root.event_generate('<Control-Key-2>')
        self.root.update()
        self.assertTrue(app.thumbnails.winfo_ismapped())
        app.lock_sequence(False)

    def test_core_actions_at_three_scales(self):
        app = self.app
        app.add_files(self.paths)
        for percent in (100, 125, 150):
            self.root.tk.call('tk', 'scaling', percent / 75)
            self.root.geometry('850x610' if percent > 100 else '1120x760')
            self.root.update()
            for button in [*app.actions, app.options_btn, app.preset_btn, app.adjust_btn, *app.mode_buttons,
                           app.single_btn, app.save_btn, app.play_btn, app.record_btn, *app.tabs,
                           app.detection_combo]:
                self.assertTrue(button.winfo_ismapped(), button['text'])
                self.assertGreaterEqual(button.winfo_width(), button.winfo_reqwidth(), button['text'])

    def test_compact_tab_titles_leave_room_for_recovery(self):
        app = self.app
        original = [tab['text'] for tab in app.tabs]
        self.root.geometry('850x610')
        self.root.update()
        self.assertEqual([tab['text'] for tab in app.tabs],
                         ['콜라주 → GIF', '콜라주 분할', '사진 → GIF', '썸네일'])
        self.assertGreaterEqual(app.record_btn.winfo_width(), app.record_btn.winfo_reqwidth())
        self.root.geometry('1120x760')
        self.root.update()
        self.assertEqual([tab['text'] for tab in app.tabs], original)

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
            with patch('app.messagebox.askyesno', return_value=True):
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

    def wait_batch(self):
        deadline = time.monotonic() + 10
        while self.app.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertFalse(self.app.busy)

    def test_snapshot_restore_all_tabs_and_resume_same_name(self):
        from batch import snapshot
        from thumbnails import Thumbnail, Result
        from worklist import GridOverride
        import recovery
        app = self.app
        app.add_files(self.paths)
        app.split_mode.set('수동 설정')
        app.vars['duration'].set('350')
        first, second = app.work.items.values()
        second.override = GridOverride(1, 0, 2, 2)
        second.checked = False
        second.job, = snapshot([second], app.settings(), self.folder)
        second.state = '미처리'
        app.start_batch(snapshot([first], app.settings(), self.folder))
        self.wait_batch()
        saved = first.result, first.result.read_bytes(), first.result.stat().st_mtime_ns
        app.sequence.add(self.paths[::-1] + self.paths[:1])
        app.sequence.fixed_size = (16, 20)
        app.thumbnails.add(self.paths)
        app.thumbnails.batch_settings = Thumbnail(18)
        app.thumbnails.results[self.paths[0]] = Result('미처리', self.folder)
        app.select_tab(3)
        self.assertFalse(app.record_path.exists())
        with patch('app.messagebox.askyesno', return_value=True):
            self.assertTrue(app.checkpoint())
            app.thumbnails.clear()
            app.sequence.clear()
            app.select_tab(0)
            app.clear(reset=True)
            app.restore_workspace()
        self.assertEqual(app.task.get(), '썸네일')
        self.assertEqual(app.thumbnails.paths, self.paths)
        self.assertEqual(app.sequence.paths, self.paths[::-1] + self.paths[:1])
        self.assertEqual(app.sequence.fixed_size, (16, 20))
        self.assertEqual(app.thumbnails.batch_settings.limit, 18)
        app.thumbnails.resume_btn.invoke()
        self.wait_batch()
        self.assertEqual(app.thumbnails.results[self.paths[0]].state, '완료')
        app.select_tab(0)
        self.assertEqual(app.split_mode.get(), '수동 설정')
        self.assertEqual(app.vars['duration'].get(), '350')
        a, b = app.work.items.values()
        self.assertFalse(b.checked)
        self.assertEqual(b.override, second.override)
        self.assertEqual([a.state, b.state], ['완료', '미처리'])
        app.resume_btn.invoke()
        self.wait_batch()
        self.assertEqual(b.state, '완료')
        self.assertEqual(len(list(self.folder.glob('*.gif'))), 2)
        self.assertEqual(saved, (a.result, a.result.read_bytes(), a.result.stat().st_mtime_ns))
        self.assertEqual([i.state for i in recovery.load(app.record_path).work.items.values()], ['완료']*2)
        with patch('app.messagebox.askyesno', return_value=True):
            app.delete_workspace()
        self.assertFalse(app.record_path.exists())
        self.assertFalse(app.recording.get())
        self.assertTrue(a.result.exists() and b.result.exists())

    def test_snapshot_changed_source_missing_photo_and_review(self):
        import recovery
        from batch import snapshot, pixel_digest
        from gif_grid import Collage, load_image
        from worklist import GridOverride
        app = self.app
        app.add_files(self.paths)
        a, b = app.work.items.values()
        a.override = GridOverride(0, 0, measured=Collage((30, 30), ((0, 0, 20, 30), (20, 0, 30, 30))))
        with load_image(a.path) as pixels:
            a.review_digest = pixel_digest(pixels)
        app.select_tab(1)
        app.start_batch(snapshot([b], app.settings(), self.folder))
        self.wait_batch()
        with patch('app.messagebox.askyesno', return_value=True):
            self.assertTrue(app.checkpoint())
        old, photos = recovery.load(app.record_path).work.items.values()
        self.assertEqual(old.override, a.override)
        self.assertEqual(old.review_digest, a.review_digest)
        self.assertEqual(photos.photo_paths, b.photo_paths)
        photos.photo_paths[1].unlink()
        Image.new('RGB', (32, 20)).save(a.path)
        changed, partial = recovery.load(app.record_path).work.items.values()
        self.assertEqual([changed.state, partial.state], ['확인 필요']*2)
        self.assertFalse(changed.checked or partial.checked or changed.review_digest or changed.override)
        self.assertFalse(partial.photo_paths)
        self.assertTrue(photos.photo_paths[0].exists())

    def test_snapshot_does_not_replace_live_or_disk_state_on_error(self):
        import recovery
        from batch import snapshot
        app = self.app
        app.add_files(self.paths)
        a, b = app.work.items.values()
        a.job, b.job = snapshot([a, b], app.settings(), self.folder, automatic=True, collage=None)
        a.state, b.state = '보류', '실패'
        app.last_pending[a.id] = a.job
        b.error = '쓰기 실패'
        with patch('app.messagebox.askyesno', return_value=True):
            self.assertTrue(app.checkpoint())
        original = app.record_path.read_bytes()
        doc = recovery.load(app.record_path)
        held, failed = doc.work.items.values()
        self.assertIs(doc.pending[held.id], held.job)
        self.assertEqual(failed.error, b.error)
        self.assertIsNone(held.job.collage)
        with patch('app.messagebox.showerror') as error, patch('recovery.os.fsync', side_effect=OSError(28, 'full')):
            self.assertFalse(app.checkpoint(automatic=True))
            error.assert_called_once()
        self.assertEqual(app.record_path.read_bytes(), original)
        self.assertFalse(list(self.folder.glob('*.tmp')))
        with patch('app.messagebox.askyesno', return_value=False):
            app.restore_workspace()
        self.assertIs(app.work.items[a.id], a)
        app.recording.set(False)
        app.record_path.write_bytes(original[:100])
        with patch('app.messagebox.showerror') as error:
            app.restore_workspace()
            error.assert_called_once()
        self.assertIs(app.work.items[b.id], b)

    def test_batch_stop_locks_list_and_resume_uses_snapshot(self):
        from threading import Event
        from batch import run_jobs
        app = self.app
        app.add_files(self.paths)
        started, release = Event(), Event()

        def pause(jobs, notify, stop, **kwargs):
            def forward(update):
                notify(update)
                if update.frame == 1:
                    started.set()
                    release.wait(5)
            run_jobs(jobs, forward, stop, **kwargs)

        with patch('app.filedialog.askdirectory', return_value=str(self.folder)), \
             patch('export_events.run_jobs', pause):
            app.mode_buttons[1].invoke()
            app.save_checked()
            self.assertTrue(started.wait(3))
            try:
                app.clear()
                app.remove()
                app.check_all(False)
                app.save_checked()
                self.assertEqual(len(app.work.checked), 2)
                self.assertTrue(app.save_btn.instate(['disabled']))
                app.vars['duration'].set('400')
                app.stop_btn.invoke()
            finally:
                release.set()
            self.wait_batch()
        first, second = app.work.items.values()
        self.assertEqual((first.state, second.state), ('완료', '미처리'))
        self.assertIn('중지', app.summary['text'])
        app.resume_btn.invoke()
        self.wait_batch()
        self.assertEqual(second.state, '완료')
        with Image.open(second.result) as gif:
            self.assertEqual(gif.info['duration'], 1800)
        self.assertEqual(len(list(self.folder.glob('*.gif'))), 2)
        self.assertTrue(app.save_btn.instate(['!disabled']))

    def test_retry_cancel_then_apply_current_settings(self):
        app = self.app
        self.paths[1].write_bytes(b'invalid')
        app.add_files(self.paths)
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.mode_buttons[1].invoke()
            app.save_checked()
            self.wait_batch()
        first, second = app.work.items.values()
        self.assertEqual((first.state, second.state), ('완료', '실패'))
        with patch('app.messagebox.askyesnocancel', return_value=None):
            app.retry_btn.invoke()
        self.assertFalse(app.busy)
        self.assertEqual(second.state, '실패')
        Image.new('RGB', (30, 30), 'blue').save(second.path)
        app.vars['duration'].set('400')
        with patch('app.messagebox.askyesnocancel', return_value=True):
            app.retry_btn.invoke()
            self.wait_batch()
        self.assertEqual(app.total, 1)
        self.assertEqual(second.state, '완료')
        self.assertEqual(len(list(self.folder.glob('*.gif'))), 2)
        with Image.open(second.result) as gif:
            self.assertEqual(gif.info['duration'], 3600)

    def test_worker_fault_keeps_remaining_jobs_recoverable(self):
        app = self.app
        app.add_files(self.paths)
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)), \
             patch('batch.process', side_effect=RuntimeError('worker fault')), \
             patch('app.messagebox.showerror') as warning:
            app.mode_buttons[1].invoke()
            app.save_checked()
            self.wait_batch()
            warning.assert_called_once()
        first, second = app.work.items.values()
        self.assertEqual((first.state, second.state), ('실패', '미처리'))
        self.assertIn('worker fault', first.error)
        self.assertIn('비정상 종료', app.summary['text'])
        self.assertFalse(app.retry_btn.instate(['disabled']))
        self.assertFalse(app.resume_btn.instate(['disabled']))

    def restart(self):
        from app import App, tk
        path = self.app.config_path
        self.app.close()
        self.root = tk.Tk()
        self.app = App(self.root, path)
        self.root.update()
        return self.app

    def test_preset_menu_after_restart(self):
        from worklist import GridOverride
        app = self.app
        app.add_files(self.paths)
        app.work.items[app.current].override = GridOverride(7, 8)
        app.preset(2, 3)
        app.vars['outer'].set('2')
        app.vars['gutter'].set('3')
        app.vars['direction'].set('세로 우선')
        app.vars['background'].set('검정색')
        app.vars['loop'].set('한 번만')
        app.trim.set(False)
        app.reverse.set(True)
        app.pingpong.set(True)
        expected = app.settings()
        with patch('app.simpledialog.askstring', return_value='테스트'):
            app.preset_menu.invoke(0)
        self.assertNotIn(self.paths[0].name, app.config_path.read_text(encoding='utf-8'))
        app = self.restart()
        self.assertFalse(app.work.items)
        self.assertEqual(app.preset_menu.entrycget(2, 'label'), '테스트')
        app.preset_menu.invoke(2)
        self.assertEqual(app.settings(), expected)
        self.assertEqual(app.vars['gutter'].get(), '3')
        self.assertFalse(app.trim.get())

    def test_corrupt_preset_startup_and_failed_save(self):
        path = self.app.config_path
        path.write_bytes(b'{')
        app = self.restart()
        self.assertFalse(app.presets)
        self.assertEqual(app.settings().rows, 3)
        with patch('app.simpledialog.askstring', return_value='새 설정'), \
             patch('app.messagebox.showerror') as error:
            app.save_current()
            error.assert_called_once()
        self.assertEqual(path.read_bytes(), b'{')
        self.assertFalse(app.presets)

    def test_file_adjustment_preview_export_and_restore(self):
        from worklist import GridOverride
        app = self.app
        app.add_files(self.paths)
        first, second = app.work.items.values()
        self.wait_preview()
        with patch('app.GridDialog') as dialog:
            dialog.return_value.restore = False
            dialog.return_value.result = GridOverride(1, 2)
            app.adjust_btn.invoke()
        app.vars['outer'].set('3')
        app.refresh()
        deadline = time.monotonic() + 5
        while app.layout.size != (8, 8) and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertEqual(app.layout.size, (8, 8))
        self.assertEqual(app.request.settings, first.effective(app.settings()))
        self.assertIn('[개별]', app.tree.set(first.id, 'file'))
        self.assertIsNone(second.override)
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.mode_buttons[1].invoke()
            app.save_checked()
            self.wait_batch()
        self.assertEqual(first.job.settings, app.request.settings)
        self.assertEqual(second.job.settings.outer, 3)
        with Image.open(first.result) as gif:
            self.assertEqual(gif.size, (8, 8))
        self.wait_preview()
        with patch('app.GridDialog') as dialog:
            dialog.return_value.restore = True
            app.adjust_btn.invoke()
        self.assertIsNone(first.override)
        self.assertNotIn('[개별]', app.tree.set(first.id, 'file'))
        self.assertEqual(app.request.settings.outer, 3)

    def test_single_export_uses_override_after_preset_change(self):
        from worklist import GridOverride
        app = self.app
        app.vars['outer'].set('1')
        app.trim.set(False)
        with patch('app.simpledialog.askstring', return_value='공통'):
            app.save_current()
        app.vars['outer'].set('0')
        app.add_files(self.paths[:1])
        item = app.work.items[app.current]
        item.override = GridOverride(2, 3)
        app.apply_preset('공통')
        self.wait_preview()
        self.assertEqual(app.request.settings.outer, 2)
        self.assertEqual(app.request.settings.gutter, 3)
        self.assertEqual(app.settings().gutter, 0)
        self.assertEqual(app.layout.size, (6, 6))
        dest = self.folder / 'output.gif'
        with patch('app.filedialog.asksaveasfilename', return_value=str(dest)), \
             patch('app.messagebox.showinfo') as success:
            app.save_selected()
            self.wait_batch()
            success.assert_called_once()
        with Image.open(dest) as gif:
            self.assertEqual(gif.size, app.layout.size)

    def test_inspection_draft_requires_approval(self):
        from app import GridDialog
        from worklist import GridOverride
        app = self.app
        sheet = Image.new('RGB', (1098, 858), 'white')
        for n in range(9):
            x, y = 5 + n % 3 * 364, 5 + n // 3 * 284
            sheet.paste((40+n*15, 80, 170), (x, y, x+360, y+280))
        sheet.save(self.paths[0])
        app.add_files(self.paths)
        self.wait_preview()
        first, second = app.work.items.values()

        def inspect(approve):
            observed = []
            errors = []
            deadline = time.monotonic() + 6

            def check(dialog):
                try:
                    if dialog.analysis_job is not None:
                        if time.monotonic() > deadline:
                            raise TimeoutError('guide analysis')
                        self.root.after(20, check, dialog)
                        return
                    observed.append(tuple(int(v.get()) for v in dialog.values))
                    self.assertEqual(observed[-1], (5, 4))
                    self.assertIsNone(first.override)
                    self.assertEqual(dialog.photo.width(), dialog.canvas.winfo_width())
                    before = dialog.origin
                    dialog.move_point(2)
                    self.assertNotEqual(before, dialog.origin)
                    dialog.mask.set(False)
                    dialog.redraw()
                    if approve:
                        dialog.ok()
                    else:
                        dialog.cancel()
                except Exception as exc:
                    errors.append(exc)
                    dialog.cancel()

            def start():
                dialog = next(w for w in self.root.winfo_children() if isinstance(w, GridDialog))
                dialog.suggest_btn.invoke()
                self.root.after(20, check, dialog)

            self.root.after(100, start)
            app.adjust_btn.invoke()
            if errors:
                raise errors[0]
            self.assertEqual(observed, [(5, 4)])

        inspect(False)
        self.assertIsNone(first.override)
        inspect(True)
        self.assertEqual(first.override, GridOverride(5, 4))
        self.assertIsNone(second.override)
        self.assertEqual(app.request.settings.outer, 5)
        self.assertEqual(app.request.settings.gutter, 4)

    def test_auto_grid_preview_and_mixed_batch(self):
        from app import GridDialog
        from worklist import GridOverride
        app = self.app
        sheet = Image.new('RGB', (86, 42), 'white')
        for n in range(8):
            x, y = n % 4 * 22, n // 4 * 22
            sheet.paste((40+n*15, 80, 170), (x, y, x+20, y+20))
        sheet.save(self.paths[0])
        app.add_files(self.paths)
        self.wait_preview()
        first, second = app.work.items.values()

        def inspect(approve):
            deadline = time.monotonic() + 5
            observed = []

            def finish(dialog):
                if dialog.analysis_job is not None and time.monotonic() < deadline:
                    self.root.after(20, finish, dialog)
                    return
                observed.append((first.override, dialog.dimensions))
                if approve:
                    dialog.ok()
                else:
                    dialog.cancel()

            def start():
                dialog = next(w for w in self.root.winfo_children() if isinstance(w, GridDialog))
                dialog.auto_btn.invoke()
                self.root.after(20, finish, dialog)

            self.root.after(80, start)
            app.adjust_btn.invoke()
            self.assertEqual(observed, [(None, (2, 4))])

        inspect(False)
        self.assertIsNone(first.override)
        inspect(True)
        self.assertEqual(first.override, GridOverride(0, 2, 2, 4))
        self.assertEqual((app.request.settings.rows, app.request.settings.cols), (2, 4))
        self.assertIsNone(second.override)
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.mode_buttons[1].invoke()
            app.save_checked()
            self.wait_batch()
        self.assertEqual(second.job.settings, app.settings())
        with Image.open(first.result) as gif:
            self.assertEqual((gif.size, gif.n_frames), ((20, 20), 8))

    def test_measured_auto_reopen_and_switch(self):
        from app import GridDialog
        from test_measured import sheet
        from batch import snapshot
        app = self.app
        image, boxes = sheet((2, 6), (5,), (1, 3, 4, 7))
        image.save(self.paths[0])
        app.add_files(self.paths)
        self.wait_preview()
        first, second = app.work.items.values()

        def inspect(scan, approve):
            observed = []
            deadline = time.monotonic() + 5

            def check(dialog):
                if dialog.analysis_job is not None and time.monotonic() < deadline:
                    self.root.after(20, check, dialog)
                    return
                try:
                    observed.append(dialog.draft()[1].boxes)
                    if not scan:
                        dialog.uniform_btn.invoke()
                        observed.append(dialog.draft()[0].measured)
                finally:
                    if approve:
                        dialog.ok()
                    else:
                        dialog.cancel()

            def start():
                dialog = next(w for w in self.root.winfo_children() if isinstance(w, GridDialog))
                if scan:
                    dialog.auto_btn.invoke()
                self.root.after(20, check, dialog)

            self.root.after(80, start)
            app.adjust_btn.invoke()
            self.assertEqual(observed, [boxes] if scan else [boxes, None])

        inspect(True, True)
        original = first.override
        self.assertEqual(app.request.settings.plan(image)[0].boxes, boxes)
        self.assertIsNone(second.override)
        inspect(False, False)
        self.assertEqual(first.override, original)
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.mode_buttons[1].invoke()
            app.save_checked()
            self.wait_batch()
        with Image.open(first.result) as gif:
            self.assertEqual((gif.size, gif.n_frames), ((48, 38), 6))
        self.wait_preview()
        inspect(False, True)
        self.assertIsNone(first.override.measured)
        self.assertEqual(snapshot([first])[0].settings.measured, original.measured)

    def test_confidence_gates_apply_and_keyboard(self):
        from app import GridDialog
        from guides import Confidence
        from test_confidence import broken_sheet
        from worklist import GridOverride

        app = self.app
        app.add_files(self.paths)
        self.wait_preview()
        first, second = app.work.items.values()

        def inspect(item, level):
            errors = []
            observed = []
            deadline = time.monotonic() + 5

            def finish(dialog):
                if dialog.analysis_job is not None and time.monotonic() < deadline:
                    self.root.after(20, finish, dialog)
                    return
                try:
                    observed.append(dialog.assessment.confidence)
                    self.assertIn(level.value, dialog.verdict['text'])
                    self.assertIsNone(item.override)
                    if level is Confidence.HOLD:
                        self.assertIsNone(dialog.dimensions)
                        self.assertTrue(dialog.apply_btn.instate(['disabled']))
                        dialog.ok()
                        self.assertIsNone(dialog.result)
                        dialog.values[0].set('1')
                        self.assertTrue(dialog.apply_btn.instate(['!disabled']))
                        self.assertIsNone(dialog.assessment)
                        dialog.cancel()
                    else:
                        with patch('app.messagebox.askyesno', return_value=False) as confirm:
                            dialog.ok()
                            confirm.assert_called_once()
                            self.assertIsNone(dialog.result)
                        dialog.values[1].set('2')
                        with patch('app.messagebox.askyesno', return_value=True) as confirm:
                            dialog.ok()
                            confirm.assert_called_once()
                except Exception as exc:
                    errors.append(exc)
                    if dialog.winfo_exists():
                        dialog.cancel()

            def start():
                dialog = next(w for w in self.root.winfo_children() if isinstance(w, GridDialog))
                dialog.auto_btn.invoke()
                self.root.after(20, finish, dialog)

            self.root.after(80, start)
            length = 4 if level is Confidence.REVIEW else 10
            dialog = GridDialog(self.root, item, app.settings(), broken_sheet(length))
            if errors:
                raise errors[0]
            self.assertEqual(observed, [level])
            return dialog.result

        self.assertEqual(inspect(first, Confidence.REVIEW), GridOverride(0, 2, 6, 2))
        self.assertIsNone(inspect(second, Confidence.HOLD))

    def test_auto_save_only_highlighted_file_and_no_overwrite(self):
        from test_measured import sheet
        from worklist import GridOverride
        app = self.app
        self.assertTrue(app.single_btn.instate(['disabled']))
        image, boxes = sheet((2, 6), (5,), (1, 3, 4, 7))
        for path in self.paths:
            image.save(path)
        app.add_files(self.paths)
        self.wait_preview()
        first, second = app.work.items.values()
        first.override = GridOverride(2, 1, 2, 2)
        first.checked = False
        original = first.path.read_bytes()
        existing = first.path.with_name('같은 이름_animated.gif')
        existing.write_bytes(b'keep')
        app.vars['rows'].set('')
        app.vars['duration'].set('130')
        app.vars['limit'].set('4')
        app.reverse.set(True)
        with patch('app.filedialog.asksaveasfilename') as choose_file,                 patch('app.filedialog.askdirectory') as choose_dir:
            app.single_btn.invoke()
            self.assertTrue(app.busy)
            self.assertTrue(app.single_btn.instate(['disabled']))
            app.auto_save()
            app.tree.selection_set(second.id)
            app.vars['duration'].set('400')
            self.wait_batch()
            choose_file.assert_not_called()
            choose_dir.assert_not_called()
        self.assertEqual(first.result, existing.with_name('같은 이름_animated_2.gif'))
        self.assertEqual(first.path.read_bytes(), original)
        self.assertEqual(existing.read_bytes(), b'keep')
        self.assertEqual(first.override, GridOverride(2, 1, 2, 2))
        self.assertEqual(app.folder, first.path.parent)
        self.assertFalse(first.checked)
        self.assertIsNone(second.result)
        self.assertEqual(len(list(self.folder.rglob('*.gif'))), 2)
        self.assertEqual(first.job.settings.plan(image)[0].boxes, boxes)
        with Image.open(first.result) as gif:
            self.assertEqual((gif.size, gif.n_frames), ((48, 38), 4))
            for i in range(4):
                gif.seek(i)
                self.assertEqual(gif.info['duration'], 130)
                self.assertEqual(gif.convert('RGB').getpixel((0, 0)), (70-i, 93, 150))

    def test_auto_save_holds_and_preserves_recovery(self):
        from batch import snapshot
        from test_confidence import broken_sheet
        app = self.app
        app.add_files(self.paths)
        self.wait_preview()
        item, other = app.work.items.values()
        item.job, = snapshot([item], app.settings(), self.folder)
        item.state = '미처리'
        previous = item.job
        for length, state in [(4, '확인 필요'), (10, '보류')]:
            broken_sheet(length).save(item.path)
            app.single_btn.invoke()
            self.wait_batch()
            self.assertIn(state, app.summary['text'])
            self.assertIn(state, item.auto_note)
            self.assertEqual(item.state, '미처리')
            self.assertIs(item.job, previous)
            self.assertTrue(app.resume_btn.instate(['!disabled']))
        self.assertFalse(list(self.folder.rglob('*.gif')))
        self.assertFalse(list(self.folder.rglob('*.tmp')))

    def test_auto_failure_unlocks_and_allows_retry(self):
        from test_confidence import broken_sheet
        app = self.app
        broken_sheet(0).save(self.paths[0])
        app.add_files(self.paths[:1])
        self.wait_preview()
        item = app.work.items[app.current]
        app.vars['limit'].set('13')
        app.single_btn.invoke()
        self.wait_batch()
        self.assertIn('프레임 수', item.auto_note)
        app.vars['limit'].set('0')
        with patch('batch.write_gif', side_effect=PermissionError('denied')):
            app.single_btn.invoke()
            self.wait_batch()
        self.assertIn('쓰기 실패', item.auto_note)
        self.assertFalse(list(self.folder.rglob('*.gif')))
        self.assertFalse(list(self.folder.rglob('*.tmp')))
        app.single_btn.invoke()
        self.wait_batch()
        self.assertTrue(item.result.exists())
        self.assertEqual(item.state, '완료')

    def test_checked_auto_batch_isolates_grids_and_skips_uncertain(self):
        from test_confidence import broken_sheet
        from test_measured import sheet
        from worklist import GridOverride
        app = self.app
        a, b = self.paths
        sheet((2, 6), (5,), (1, 3, 4, 7))[0].save(a)
        sheet((4,), (3, 5, 2), (0, 2, 3, 1), (36, 32))[0].save(b)
        review, held, bad, unchecked = [self.folder / f'{i}.png' for i in range(4)]
        broken_sheet(4).save(review)
        broken_sheet(10).save(held)
        bad.write_bytes(b'broken')
        broken_sheet(0).save(unchecked)
        app.add_files([a, review, bad, held, b, unchecked])
        self.wait_preview()
        first, uncertain, failed, skipped, last, excluded = app.work.items.values()
        first.override = GridOverride(3, 1, 2, 2)
        app.check_all(False)
        self.assertTrue(app.save_btn.instate(['disabled']))
        app.check_all(True)
        app.toggle_check(key=excluded.id)
        app.vars['rows'].set('')
        with patch('app.filedialog.askdirectory', return_value=''):
            app.save_btn.invoke()
        self.assertFalse(app.busy)
        self.assertTrue(all(item.state == '대기' for item in app.work.items.values()))
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)) as choose:
            app.save_btn.invoke()
            self.assertTrue(app.save_btn.instate(['disabled']))
            app.save_checked()
            self.wait_batch()
            choose.assert_called_once()
        self.assertEqual([item.state for item in app.work.items.values()],
                         ['완료', '확인 필요', '실패', '보류', '완료', '대기'])
        self.assertIn('5/5', app.summary['text'])
        self.assertIn('확인 필요 1', app.summary['text'])
        self.assertIn('보류 1', app.summary['text'])
        self.assertIn('읽기 실패', failed.error)
        self.assertIn('확인 필요', uncertain.auto_note)
        self.assertIn('보류', skipped.auto_note)
        self.assertEqual(first.override, GridOverride(3, 1, 2, 2))
        self.assertIsNone(excluded.job)
        self.assertEqual(len(list(self.folder.glob('*.gif'))), 2)
        for item, size, frames in [(first, (48, 38), 6), (last, (36, 32), 8)]:
            with Image.open(item.result) as gif:
                self.assertEqual((gif.size, gif.n_frames), (size, frames))
        self.assertNotEqual(first.result, last.result)
        broken_sheet(0).save(bad)
        app.vars['duration'].set('400')
        with patch('app.messagebox.askyesnocancel', return_value=True):
            app.retry_btn.invoke()
            self.wait_batch()
        self.assertEqual(app.total, 1)
        self.assertTrue(failed.job.automatic)
        with Image.open(failed.result) as gif:
            self.assertEqual((gif.n_frames, gif.info['duration']), (12, 400))
        app.vars['rows'].set('3')
        app.tree.selection_set(uncertain.id)
        self.root.update()
        self.wait_preview()
        self.assertTrue(app.save_btn.instate(['!disabled']))
        with patch('app.GridDialog') as dialog:
            dialog.return_value.restore = False
            dialog.return_value.result = GridOverride(0, 3, 6, 2)
            app.adjust_btn.invoke()
        self.assertEqual(uncertain.state, '대기')
        self.assertTrue(app.save_btn.instate(['!disabled']))
        self.assertEqual(skipped.state, '보류')

    def test_single_photo_save_and_output_preset(self):
        app = self.app
        app.add_files(self.paths[:1])
        self.wait_preview()
        self.assertTrue(app.format_combo.instate(['disabled']))
        app.vars['output'].set('개별 사진')
        self.assertTrue(app.format_combo.instate(['readonly']))
        self.assertTrue(app.quality_spin.instate(['disabled']))
        app.vars['photo_format'].set('JPG')
        self.assertTrue(app.quality_spin.instate(['!disabled']))
        app.vars['quality'].set('101')
        with self.assertRaises(ValueError):
            app.settings()
        app.vars['quality'].set('85')
        self.wait_preview()
        with patch('app.simpledialog.askstring', return_value='사진용'):
            app.save_current()
        with patch('app.filedialog.askdirectory', return_value=''):
            app.mode_buttons[1].invoke()
            app.single_btn.invoke()
        self.assertFalse(app.busy)
        self.assertIsNone(app.work.items[app.current].result)
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)),                 patch('app.filedialog.asksaveasfilename') as gif_dialog:
            app.mode_buttons[1].invoke()
            app.single_btn.invoke()
            self.wait_batch()
            gif_dialog.assert_not_called()
        item = app.work.items[app.current]
        self.assertEqual(app.folder, item.result)
        self.assertEqual(len(list(item.result.glob('*.jpg'))), 9)
        self.assertFalse(list(self.folder.rglob('*.gif')))
        app = self.restart()
        app.apply_preset('사진용')
        self.assertEqual(app.vars['output'].get(), '개별 사진')
        self.assertEqual(app.settings().photo_format, 'JPG')
        self.assertEqual(app.settings().quality, 85)

    def test_automatic_photos_and_held_photo_batch(self):
        from test_measured import sheet
        app = self.app
        image, boxes = sheet((2, 6), (5,), (1, 3, 4, 7))
        image.save(self.paths[0])
        app.add_files(self.paths)
        self.wait_preview()
        first, second = app.work.items.values()
        app.vars['output'].set('개별 사진')
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.single_btn.invoke()
        self.wait_batch()
        self.assertEqual(first.result, app.folder)
        self.assertFalse(list(first.result.glob('*.gif')))
        for n, box in enumerate(boxes, 1):
            with Image.open(first.result / f'{first.path.stem}_{n:03d}.png') as file:
                self.assertEqual(file.tobytes(), image.crop(box).tobytes())
        app.vars['output'].set('개별 사진')
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.save_btn.invoke()
            app.vars['output'].set('GIF')
            self.wait_batch()
        self.assertEqual(len(first.photo_paths), 6)
        self.assertFalse(list(first.result.glob('*.gif')))
        self.assertEqual(second.state, '보류')
        self.assertIsNone(second.result)

    def test_collage_requires_review_before_application(self):
        from app import GridDialog
        from test_collage import collage, BOXES
        app = self.app
        collage().save(self.paths[0])
        app.add_files(self.paths)
        self.wait_preview()
        first, second = app.work.items.values()
        observed = []

        def check(dialog):
            if dialog.analysis_job is not None and time.monotonic() < deadline:
                self.root.after(20, check, dialog)
                return
            try:
                observed.append(dialog.draft()[1].boxes)
                observed.append(dialog.validate())
                observed.append(first.override)
                dialog.ok()
            finally:
                if dialog.winfo_exists():
                    dialog.cancel()

        def start():
            dialog = next(w for w in self.root.winfo_children() if isinstance(w, GridDialog))
            dialog.collage_btn.invoke()
            self.root.after(20, check, dialog)

        deadline = time.monotonic() + 5
        with patch('app.messagebox.askyesno', side_effect=[False, True]) as confirm:
            self.root.after(80, start)
            app.adjust_btn.invoke()
            self.assertEqual(confirm.call_count, 2)
        self.assertEqual(observed, [BOXES, False, None])
        self.assertEqual(first.override.measured.boxes, BOXES)
        self.assertIsNone(second.override)
        self.assertEqual(app.request.settings.plan(collage())[0].boxes, BOXES)

    def test_manual_collage_edit_and_export(self):
        from app import GridDialog
        from collage_editor import CollageEditor
        from types import SimpleNamespace
        app = self.app
        app.add_files(self.paths[:1])
        self.wait_preview()
        item = app.work.items[app.current]
        observed = []

        def edit(dialog, cancel):
            editor = next(w for w in dialog.winfo_children() if isinstance(w, CollageEditor))
            try:
                if cancel:
                    editor.delete()
                    return

                def drag(a, b):
                    def event(x, y):
                        return SimpleNamespace(x=x*editor.sx, y=y*editor.sy)
                    editor.begin(event(*a))
                    editor.drag(event(*b))
                    editor.finish(event(*b))

                drag((1, 1), (12, 26))
                drag((12, 26), (13, 27))
                drag((7, 10), (8, 11))
                editor.select(None)
                drag((29, 29), (15, 1))
                observed.append(editor.commit((13, 1, 29, 29)))
                editor.delete()
                editor.undo()
                observed.append(editor.boxes.copy())
                editor.fields[2].set('15')
                editor.ok()
                observed.append((len(editor.fields), editor.photo))
            finally:
                if editor.winfo_exists():
                    editor.cancel()

        def start():
            dialog = next(w for w in self.root.winfo_children() if isinstance(w, GridDialog))
            try:
                for cancel in (False, True):
                    self.root.after(60, edit, dialog, cancel)
                    dialog.edit_btn.invoke()
                    observed.append(dialog.measured.boxes)
                dialog.ok()
            finally:
                if dialog.winfo_exists():
                    dialog.cancel()

        self.root.after(80, start)
        with patch('app.messagebox.askyesno', return_value=True):
            app.adjust_btn.invoke()
        expected = ((15, 1, 30, 29), (2, 2, 14, 28))
        self.assertEqual(observed, [False, [(2, 2, 14, 28), (15, 1, 29, 29)], (0, None), expected, expected])
        self.assertEqual(item.override.measured.boxes, expected)
        app.vars['output'].set('개별 사진')
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.save_selected()
            self.wait_batch()
        for n, box in enumerate(expected, 1):
            with Image.open(item.result / f'{item.path.stem}_{n:03d}.png') as photo:
                self.assertEqual(photo.size, (box[2]-box[0], box[3]-box[1]))

    def test_collage_auto_single_and_batch(self):
        from test_collage import collage, BOXES
        from worklist import GridOverride
        app = self.app
        collage().save(self.paths[0])
        app.add_files(self.paths)
        self.wait_preview()
        first, second = app.work.items.values()
        first.override = GridOverride(1, 2)
        self.assertEqual(app.detection.get(), '자동 판단')
        app.detection.set('콜라주')
        app.vars['output'].set('개별 사진')
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.single_btn.invoke()
        self.assertTrue(app.detection_combo.instate(['disabled']))
        self.wait_batch()
        self.assertEqual(len(first.photo_paths), len(BOXES))
        self.assertIn('콜라주 4개 영역', first.auto_note)
        self.assertEqual(first.override, GridOverride(1, 2))
        app.vars['output'].set('GIF')
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.save_btn.invoke()
            app.detection.set('일반 격자')
            self.wait_batch()
        with Image.open(first.result) as gif:
            self.assertEqual(gif.n_frames, 4)
        self.assertEqual(second.state, '보류')
        self.assertIn('영역 편집', second.auto_note)
        self.assertIsNone(second.result)

    def test_next_review_cycles_without_changing_checks(self):
        from batch import pixel_digest
        from worklist import GridOverride
        app = self.app
        other = self.folder / 'done.png'
        Image.new('RGB', (60, 60), 'green').save(other)
        app.add_files([self.paths[0], other, self.paths[1]])
        self.wait_preview()
        first, done, last = app.work.items.values()
        first.state = '확인 필요'
        done.state = '완료'
        last.checked = False
        last.state = '보류'
        app.update_controls()
        self.root.update()
        self.assertTrue(app.review_btn.winfo_ismapped())
        for item in (last, first):
            app.review_btn.invoke()
            self.wait_preview()
            self.assertEqual(app.current, item.id)
            self.assertEqual(app.work.checked, [first, done])
            with patch('app.GridDialog') as dialog:
                dialog.return_value.restore = False
                dialog.return_value.result = GridOverride(0, 1)
                dialog.return_value.review_digest = pixel_digest(app.image)
                app.adjust_current()
            self.wait_preview()
            self.assertEqual(item.state, '대기')
            self.assertEqual(item.review_digest, pixel_digest(app.image))
        self.root.update()
        self.assertFalse(app.review_btn.winfo_ismapped())
        self.assertTrue(app.list_title.winfo_ismapped())
        self.assertEqual(done.state, '완료')

    def inspect_pending(self, callback):
        from app import GridDialog
        errors = []
        deadline = time.monotonic() + 5

        def check():
            dialog = next(w for w in self.root.winfo_children() if isinstance(w, GridDialog))
            if dialog.analysis_job is not None and time.monotonic() < deadline:
                self.root.after(20, check)
                return
            try:
                self.assertIsNone(dialog.analysis_job)
                callback(dialog)
            except Exception as exc:
                errors.append(exc)
            finally:
                if dialog.winfo_exists():
                    dialog.cancel()

        self.root.after(90, check)
        self.app.adjust_btn.invoke()
        if errors:
            raise errors[0]

    def test_review_switches_between_two_and_three_panels(self):
        from gif_grid import Collage
        from guides import Assessment, Confidence
        from test_unified import scenes
        boxes = ((0, 0, 170, 360), (170, 0, 360, 152), (170, 152, 360, 360))
        image = scenes(boxes)
        image.save(self.paths[0])
        pair = Collage(image.size, (boxes[0], (170, 0, 360, 360)))
        conflict = Assessment(Confidence.REVIEW, '경계 확인', pair,
                              alternative=Collage(image.size, boxes))
        with patch('batch.assess_unified', return_value=conflict):
            self.app.add_files(self.paths[:1])
            self.wait_preview()
            self.app.single_btn.invoke()
            self.wait_batch()

        def compare(dialog):
            self.assertEqual(dialog.zoom, 3)
            self.assertIn('후보 A', dialog.note['text'])
            self.assertTrue(dialog.canvas.find_withtag('difference'))
            dialog.diff_btn.invoke()
            self.assertEqual(dialog.zoom, 1)
            dialog.diff_btn.invoke()
            dialog.move_point(1)
            origin = dialog.origin
            for expected in (boxes, pair.boxes, boxes):
                dialog.update_idletasks()
                self.assertTrue(dialog.compare_btn.winfo_ismapped(), (dialog.assessment, dialog.compare_btn.winfo_manager()))
                dialog.compare_btn.invoke()
                self.assertEqual(dialog.draft()[1].boxes, expected)
                self.assertEqual(dialog.origin, origin)
                self.assertIn('후보 B' if expected == boxes else '후보 A', dialog.note['text'])
            dialog.ok()

        with patch('app.assess_unified', return_value=conflict), patch(
                'app.messagebox.askyesno', return_value=True) as approve:
            self.inspect_pending(compare)
            approve.assert_called_once()
        self.assertEqual(self.app.work.items[self.app.current].override.measured.boxes, boxes)
        for output in ('GIF', '개별 사진'):
            self.app.vars['output'].set(output)
            self.wait_preview()
            self.assertEqual(self.app.layout.boxes, boxes)

    def test_single_collage_review_uses_fresh_source_and_original_mode(self):
        from guides import Confidence
        app = self.app
        app.add_files(self.paths[:1])
        self.wait_preview()
        item = app.work.items[app.current]
        # Replace the source without updating the manual preview.
        image = Image.new('RGB', (120, 80), 'white')
        boxes = ((0, 0, 53, 80), (55, 0, 120, 80))
        image.paste('blue', boxes[0])
        image.paste('red', boxes[1])
        image.save(item.path)
        app.detection.set('콜라주')
        app.single_btn.invoke()
        self.wait_batch()
        app.detection.set('일반 격자')
        self.assertEqual(item.state, '확인 필요')
        self.assertTrue(app.save_btn.instate(['!disabled']))

        def inspect(dialog):
            self.assertEqual(dialog.image.size, image.size)
            self.assertEqual(dialog.assessment.confidence, Confidence.REVIEW)
            self.assertEqual(dialog.draft()[1].boxes, boxes)
            dialog.ok()

        with patch('app.messagebox.askyesno', return_value=False):
            self.inspect_pending(inspect)
        self.assertIsNone(item.override)
        self.assertEqual(app.work.pending_reviews, [item.id])
        with patch('app.messagebox.askyesno', return_value=True):
            self.inspect_pending(inspect)
        self.wait_preview()
        self.assertEqual(item.state, '대기')
        self.assertEqual(app.layout.boxes, boxes)
        self.assertEqual(app.image.size, image.size)
        self.assertFalse(list(self.folder.rglob('*.gif')))

    def test_batch_review_advance_and_hold(self):
        from test_confidence import broken_sheet
        from guides import Confidence
        app = self.app
        broken_sheet(4).save(self.paths[0])
        app.add_files(self.paths)
        self.wait_preview()
        first, second = app.work.items.values()
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.save_btn.invoke()
            self.wait_batch()
        app.detection.set('콜라주')
        second.checked = False

        def approve(dialog):
            self.assertEqual(dialog.dimensions, (6, 2))
            self.assertEqual(dialog.assessment.confidence, Confidence.REVIEW)
            dialog.advance_var.set(True)
            dialog.ok()

        with patch('app.messagebox.askyesno', return_value=True):
            self.inspect_pending(approve)
        self.wait_preview()
        self.assertEqual(app.current, second.id)
        self.assertEqual(first.state, '대기')
        self.assertFalse(second.checked)

        def hold(dialog):
            self.assertEqual(dialog.assessment.confidence, Confidence.HOLD)
            self.assertFalse(dialog.validate())
            self.assertTrue(dialog.edit_btn.instate(['!disabled']))

        self.inspect_pending(hold)
        self.assertEqual(second.state, '보류')
        self.assertIsNone(second.override)

    def test_review_preserves_override_and_blocks_unreadable_source(self):
        from worklist import GridOverride
        app = self.app
        app.add_files(self.paths[:1])
        self.wait_preview()
        item = app.work.items[app.current]
        previous = item.override = GridOverride(1, 2)
        app.single_btn.invoke()
        self.wait_batch()
        self.inspect_pending(lambda d: self.assertEqual(d.draft()[0], previous))
        self.assertIs(item.override, previous)
        item.path.write_bytes(b'corrupt')

        def failed(dialog):
            self.assertIn('원본 검토 실패', dialog.note['text'])
            self.assertFalse(dialog.validate())
            self.assertTrue(dialog.edit_btn.instate(['disabled']))

        self.inspect_pending(failed)
        self.assertIs(item.override, previous)
        self.assertEqual(item.state, '보류')

    def test_save_only_reviewed_with_current_output(self):
        from test_confidence import broken_sheet
        app = self.app
        image = broken_sheet(4)
        image.save(self.paths[0])
        app.add_files(self.paths)
        self.wait_preview()
        first, untouched = app.work.items.values()
        app.single_btn.invoke()
        self.wait_batch()
        with patch('app.messagebox.askyesno', return_value=True):
            self.inspect_pending(lambda d: d.ok())
        self.wait_preview()
        self.assertTrue(app.reviewed_btn.winfo_ismapped())
        self.assertIn('검토 완료', app.tree.set(first.id, 'state'))
        app.toggle_check(key=first.id)
        self.assertTrue(app.reviewed_btn.instate(['disabled']))
        app.toggle_check(key=first.id)
        with patch('app.filedialog.askdirectory', return_value=''):
            app.reviewed_btn.invoke()
        self.assertEqual(first.state, '대기')
        app.vars['output'].set('개별 사진')
        app.preset(2, 2)
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.reviewed_btn.invoke()
            self.wait_batch()
        self.assertEqual(first.state, '완료')
        self.assertEqual(len(first.photo_paths), 12)
        self.assertFalse(list(first.result.glob('*.gif')))
        self.assertEqual(untouched.state, '대기')
        self.assertIsNone(untouched.job)
        self.assertFalse(app.reviewed_btn.winfo_ismapped())

    def test_reviewed_single_gif_rechecks_pixels_before_replacing(self):
        from test_confidence import broken_sheet
        app = self.app
        image = broken_sheet(4)
        image.save(self.paths[0])
        app.add_files(self.paths[:1])
        self.wait_preview()
        item = app.work.items[app.current]
        app.single_btn.invoke()
        self.wait_batch()
        with patch('app.messagebox.askyesno', return_value=True):
            self.inspect_pending(lambda d: d.ok())
        self.wait_preview()
        old = item.review_digest
        image.putpixel((5, 5), (0, 0, 0, 255))
        image.save(item.path)
        dest = self.folder / 'keep.gif'
        dest.write_bytes(b'keep')
        with patch('app.filedialog.asksaveasfilename', return_value=str(dest)), \
                patch('app.messagebox.askyesno', return_value=True), \
                patch('app.messagebox.showinfo'), patch('app.messagebox.showerror'):
            app.save_selected()
            self.wait_batch()
        self.assertEqual(item.state, '확인 필요')
        self.assertEqual(dest.read_bytes(), b'keep')
        with patch('app.messagebox.askyesno', return_value=True) as approval:
            self.inspect_pending(lambda d: d.ok())
            approval.assert_called_once()
        self.assertNotEqual(old, item.review_digest)
        self.assertEqual(item.state, '대기')

    def test_review_file_after_restart_preserves_checked_selection(self):
        from test_confidence import broken_sheet
        app = self.app
        broken_sheet(4).save(self.paths[0])
        app.add_files(self.paths)
        self.wait_preview()
        app.single_btn.invoke()
        self.wait_batch()
        with patch('app.messagebox.askyesno', return_value=True):
            self.inspect_pending(lambda d: d.ok())
        self.wait_preview()
        original = app.work.items[app.current]
        path = self.folder / 'review.gridreview.json'
        with patch('app.filedialog.asksaveasfilename', return_value=str(path)):
            app.export_reviews()
        self.assertTrue(path.exists())
        app = self.restart()
        app.add_files(self.paths)
        self.wait_preview()
        first, second = app.work.items.values()
        app.vars['output'].set('개별 사진')
        with patch('app.filedialog.askopenfilename', return_value=str(path)), \
                patch('app.messagebox.showinfo') as info:
            app.import_reviews()
            self.assertTrue(app.busy)
            self.wait_batch()
            self.assertIn('복원 1장', info.call_args.args[1])
        self.wait_preview()
        self.assertEqual(first.override, original.override)
        self.assertEqual(first.review_digest, original.review_digest)
        self.assertIsNone(second.override)
        self.assertEqual(app.work.checked, [first, second])
        self.assertEqual(app.vars['output'].get(), '개별 사진')
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.reviewed_btn.invoke()
            self.wait_batch()
        self.assertEqual(len(first.photo_paths), 12)
        self.assertIsNone(second.result)

    def test_review_import_skips_unchecked_and_existing_edits(self):
        from batch import pixel_digest
        from gif_grid import load_image
        from review_files import save_reviews
        from worklist import GridOverride, Item
        app = self.app
        third = self.folder / 'third.png'
        Image.new('RGB', (30, 30), 'yellow').save(third)
        paths = [*self.paths, third]
        records = []
        for source in paths:
            with load_image(source) as image:
                records.append(Item(source, override=GridOverride(1, 2, 2, 2),
                                    review_digest=pixel_digest(image)))
        path = self.folder / 'review.gridreview.json'
        save_reviews(path, records)
        app.add_files(paths)
        self.wait_preview()
        first, second, last = app.work.items.values()
        first.override = GridOverride(0, 1, 3, 3)
        second.checked = False
        with patch('app.filedialog.askopenfilename', return_value=str(path)), \
                patch('app.messagebox.showinfo'):
            app.import_reviews()
            self.wait_batch()
        self.assertEqual(first.override, GridOverride(0, 1, 3, 3))
        self.assertIsNone(first.review_digest)
        self.assertFalse(second.checked)
        self.assertIsNone(second.override)
        self.assertEqual(last.override, records[-1].override)
        self.assertEqual(last.review_digest, records[-1].review_digest)

    def test_series_skips_once_applies_next_and_preserves_checks(self):
        from app import GridDialog
        from test_confidence import broken_sheet
        app = self.app
        broken_sheet(4).save(self.paths[1])
        app.add_files(self.paths)
        self.wait_preview()
        with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
            app.save_btn.invoke()
            self.wait_batch()
        first, second = app.work.items.values()
        self.assertEqual(app.work.pending_reviews, [first.id, second.id])
        first.checked = False
        visited = []
        errors = []
        deadline = time.monotonic() + 10

        def step():
            dialog = next((w for w in self.root.winfo_children() if isinstance(w, GridDialog)), None)
            try:
                self.assertLess(time.monotonic(), deadline)
                if dialog is None or dialog.analysis_job is not None:
                    self.root.after(30, step)
                    return
                visited.append(dialog.item.id)
                self.assertEqual(dialog.sequence, (len(visited), 2))
                if len(visited) == 1:
                    self.assertFalse(dialog.validate())
                    dialog.skip_btn.invoke()
                    self.root.after(30, step)
                else:
                    dialog.apply_btn.invoke()
                    self.assertFalse(dialog.winfo_exists())
            except Exception as exc:
                errors.append(exc)
                if dialog and dialog.winfo_exists():
                    dialog.cancel()

        with patch('app.messagebox.askyesno', return_value=True):
            self.root.after(50, step)
            app.series_btn.invoke()
        if errors:
            raise errors[0]
        self.assertEqual(visited, [first.id, second.id])
        self.assertEqual(app.work.pending_reviews, [first.id])
        self.assertIsNone(first.override)
        self.assertIsNotNone(second.review_digest)
        self.assertEqual(app.work.checked, [second])
        self.assertFalse(list(self.folder.rglob('*.gif')))
        self.assertIn('건너뜀 1', app.notice['text'])

    def test_series_cancel_stops_at_selected_pending_file(self):
        app = self.app
        app.add_files(self.paths)
        self.wait_preview()
        first, second = app.work.items.values()
        first.state = second.state = '보류'
        app.update_controls()
        app.next_review()
        with patch('app.GridDialog') as dialog:
            dialog.return_value.result = None
            dialog.return_value.restore = False
            app.series_btn.invoke()
        dialog.assert_called_once()
        self.assertIs(dialog.call_args.args[1], second)
        self.assertEqual(app.work.pending_reviews, [first.id, second.id])

    def test_source_change_while_reviewing_cannot_be_approved(self):
        from test_confidence import broken_sheet
        app = self.app
        broken_sheet(4).save(self.paths[0])
        app.add_files(self.paths[:1])
        self.wait_preview()
        app.single_btn.invoke()
        self.wait_batch()
        item = app.work.items[app.current]

        def change(dialog):
            Image.new('RGB', (95, 63), 'blue').save(item.path)
            self.assertFalse(dialog.validate())
            self.assertIsNone(dialog.result)

        with patch('app.messagebox.askyesno', return_value=True), patch('app.messagebox.showwarning') as warn:
            self.inspect_pending(change)
            warn.assert_called_once()
        self.assertIsNone(item.override)
        self.assertEqual(app.work.pending_reviews, [item.id])

    def test_changed_approved_preview_returns_to_pending(self):
        from test_confidence import broken_sheet
        app = self.app
        broken_sheet(4).save(self.paths[0])
        app.add_files(self.paths[:1])
        self.wait_preview()
        app.single_btn.invoke()
        self.wait_batch()
        with patch('app.messagebox.askyesno', return_value=True):
            self.inspect_pending(lambda dialog: dialog.ok())
        self.wait_preview()
        item = app.work.items[app.current]
        deadline = time.monotonic()+5
        while '검토 완료' not in app.preview_hint and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertIn('검토 완료', app.preview_hint)
        Image.new('RGB', (122, 90), 'red').save(item.path)
        app.refresh()
        deadline = time.monotonic()+5
        while item.state == '대기' and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertEqual(item.state, '확인 필요')
        self.assertIsNotNone(item.job)
        self.assertFalse(app.reviewed_btn.winfo_ismapped())
        self.assertIn('검토 후 원본', item.auto_note)

    def test_approved_preview_matches_both_reviewed_exports(self):
        from batch import pixel_digest
        from gif_grid import Collage, load_image
        from worklist import GridOverride
        app = self.app
        boxes = ((0, 0, 45, 80), (49, 0, 120, 37), (49, 42, 120, 80))
        image = Image.new('RGB', (120, 80), 'white')
        for box, color in zip(boxes, ('red', 'blue', 'green')):
            image.paste(color, box)
        image.save(self.paths[0])
        app.add_files(self.paths[:1])
        self.wait_preview()
        item = app.work.items[app.current]
        item.override = GridOverride(0, 0, measured=Collage(image.size, boxes))
        item.review_digest = pixel_digest(image.convert('RGBA'))
        for output in ('GIF', '개별 사진'):
            item.state = '대기'
            app.vars['output'].set(output)
            app.preview_selected()
            self.wait_preview()
            self.assertEqual(app.layout.boxes, boxes)
            self.assertEqual(app.request.settings.output, 'gif' if output == 'GIF' else 'photos')
            with patch('app.filedialog.askdirectory', return_value=str(self.folder)):
                app.reviewed_btn.invoke()
                self.wait_batch()
            self.assertEqual(item.state, '완료')
            if output == 'GIF':
                with Image.open(item.result) as gif:
                    self.assertEqual(gif.n_frames, 3)
                    for i, box in enumerate(boxes):
                        gif.seek(i)
                        self.assertEqual(gif.convert('RGB').getpixel((gif.width//2, gif.height//2)),
                                         image.getpixel(box[:2]))
            else:
                self.assertEqual(len(item.photo_paths), 3)
                for path, box in zip(item.photo_paths, boxes):
                    with load_image(path) as tile:
                        self.assertEqual(tile.size, image.crop(box).size)
                        self.assertEqual(tile.convert('RGB').tobytes(), image.crop(box).tobytes())

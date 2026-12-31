#!/usr/bin/env python3
"""Headless smoke tests. No real desktop settings or daemons are modified."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'

# Qt reads these directories lazily. Set them before importing Nexora or Qt.
ISOLATED = tempfile.TemporaryDirectory(prefix='nexora-smoke-')
TEST_ROOT = Path(ISOLATED.name)
os.environ['XDG_CONFIG_HOME'] = str(TEST_ROOT / 'config')
os.environ['XDG_CACHE_HOME'] = str(TEST_ROOT / 'cache')
os.environ['XDG_RUNTIME_DIR'] = str(TEST_ROOT / 'runtime')
os.environ['DBUS_SESSION_BUS_ADDRESS'] = f'unix:path={TEST_ROOT}/no-session-bus'
for name in ('config', 'cache', 'runtime'):
    (TEST_ROOT / name).mkdir(mode=0o700)

from PyQt6 import QtCore, QtTest, QtWidgets
import nexora
import nexora_settings


class IslandSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.refresh_media = patch.object(nexora.Media, 'refresh', lambda self: None)
        self.refresh_quick = patch.object(nexora.QuickPanel, 'refresh', lambda self: None)
        self.notifications = patch.object(nexora, 'notify')
        self.refresh_media.start()
        self.refresh_quick.start()
        self.notify = self.notifications.start()
        self.addCleanup(self.refresh_media.stop)
        self.addCleanup(self.refresh_quick.stop)
        self.addCleanup(self.notifications.stop)
        self.window = nexora.Island('top')
        self.window.reduced_motion = False
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.tick.stop()
        self.window.power_tick.stop()
        self.window.animation.stop()
        self.window.fade.stop()
        self.window.quick.shutdown()
        self.window.outside_clicks.stop()
        self.window.close()
        self.window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def wait_animation(self):
        duration = max(self.window.animation.duration(), self.window.fade.duration())
        QtTest.QTest.qWait(duration + 100)

    def test_expansion_and_collapse_at_both_edges(self):
        for edge in ('top', 'bottom'):
            with self.subTest(edge=edge):
                self.window.set_edge(edge)
                self.window.toggle()
                self.wait_animation()
                self.assertEqual(self.window.geometry(), self.window.target_rect(True))
                self.assertTrue(self.window.stack.isVisible())
                self.window.toggle()
                self.wait_animation()
                self.assertEqual(self.window.geometry(), self.window.target_rect(False))
                self.assertFalse(self.window.stack.isVisible())
                self.assertFalse(self.window.content_effect.isEnabled())
                self.assertEqual(self.window.stack.currentIndex(), 0)

    def test_timer_tick_expiry_and_stop(self):
        self.window.start_timer(1)
        self.assertTrue(self.window.tick.isActive())
        self.assertGreater(self.window.seconds_remaining(), 0)
        self.window.deadline = time.monotonic() - 1
        self.window.update_timer()
        self.assertEqual(self.window.seconds_remaining(), 0)
        self.assertFalse(self.window.tick.isActive())
        self.assertTrue(self.window.completed)
        self.notify.assert_called_once()
        self.window.stop_timer()
        self.assertFalse(self.window.completed)
        self.assertEqual(self.window.progress.value(), 0)

    def test_core_pages_and_reduced_motion(self):
        self.window.reduced_motion = True
        for command, page in [('console', 1), ('quick', 2), ('search', 3), ('calendar', 4)]:
            with self.subTest(command=command):
                result = nexora.command(self.window, {'command': command})
                self.assertTrue(result['expanded'])
                self.assertEqual(self.window.stack.currentIndex(), page)
                self.assertEqual(self.window.geometry(), self.window.target_rect(True))
        nexora.command(self.window, {'command': 'open'})
        self.assertEqual(self.window.stack.currentIndex(), 0)
        with self.assertRaises(ValueError):
            nexora.command(self.window, {'command': 'timer', 'minutes': 0})

    def test_appearance_presets_roundtrip(self):
        file = TEST_ROOT / 'appearance.json'
        nexora_settings.save_appearance(file, nexora_settings.PRESETS['Performans'])
        self.assertEqual(nexora_settings.read_appearance(file), nexora_settings.PRESETS['Performans'])
        nexora_settings.save_appearance(file, {'iconSize': 100, 'magnification': 0.5, 'refraction': False})
        self.assertEqual(nexora_settings.read_appearance(file)['iconSize'], 56)
        self.assertEqual(nexora_settings.read_appearance(file)['magnification'], 1.0)

    def test_explicit_file_search(self):
        import threading
        root = TEST_ROOT / 'files'
        root.mkdir(exist_ok=True)
        (root / 'nexora-example.txt').write_text('fixture')
        (root / '.nexora-hidden.txt').write_text('fixture')
        search = nexora.FileSearch('nexora', 1, threading.Event(), [str(root)])
        received = []
        search.signals.results.connect(lambda generation, matches, limited: received.extend(matches))
        search.run()
        self.assertEqual([Path(path).name for path, _ in received], ['nexora-example.txt'])

    def test_calculator_does_not_run_code(self):
        search = self.window.search_panel
        self.assertEqual(search._calculate('5*6+2'), '32')
        self.assertEqual(search._calculate('(-5+9)/2'), '2.0')
        for expression in ('1/0', '__import__("os").getcwd()+1', '10**1000000', '9999999999999999*2'):
            with self.subTest(expression=expression):
                self.assertIsNone(search._calculate(expression))


class IpcSmokeTests(unittest.TestCase):
    def test_private_instance_lifecycle(self):
        # A private socket name ensures commands never reach the user's real island.
        name = f'nexora-test-{uuid.uuid4().hex}'
        launcher = [sys.executable, '-c',
                    f'import nexora; nexora.SERVER={name!r}; raise SystemExit(nexora.main())']
        process = subprocess.Popen([*launcher, 'show'], cwd=ROOT,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

        def command(*args):
            return subprocess.run([*launcher, *args], cwd=ROOT, capture_output=True, text=True, timeout=5)

        try:
            for _ in range(30):
                result = command('status')
                if result.returncode == 0:
                    break
                if process.poll() is not None:
                    self.fail(f'Private server quit: {process.communicate()}')
                time.sleep(0.05)
            else:
                self.fail('Private server did not start')
            self.assertEqual(json.loads(result.stdout)['version'], nexora.VERSION)
            self.assertEqual(command('timer', '--minutes', '1').returncode, 0)
            status = json.loads(command('status').stdout)
            self.assertGreater(status['timer_seconds'], 0)
            self.assertEqual(command('stop').returncode, 0)
            self.assertEqual(json.loads(command('status').stdout)['timer_seconds'], 0)
            self.assertEqual(command('quit').returncode, 0)
            stdout, stderr = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 0, f'{stdout}\n{stderr}')
            self.assertEqual(command('status').returncode, 1)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()


if __name__ == '__main__':
    unittest.main(verbosity=2)

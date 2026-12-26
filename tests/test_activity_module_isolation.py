"""用全新解释器检查咖啡测试替身的清理，不依赖测试发现顺序。"""
from pathlib import Path
import subprocess
import sys
import unittest


def _check_fixture():
    from types import ModuleType
    from src import tasks
    from tests.test_failure_messages import CoffeeRunTests

    class Probe(CoffeeRunTests):
        def runTest(self):
            # 模拟测试期间首次加载另一玩法。即使咖啡不再主动导入骑术也要覆盖这种情况。
            from src.daily_flow.modules import riding
            self.tracks = riding.riding_tracks

    keys = ('ok', 'ok.ui.qt.kit', 'src.tasks.BaseSPTask')

    def exercise():
        missing = object()
        previous = {key: sys.modules.get(key, missing) for key in keys}
        base = getattr(tasks, 'BaseSPTask', missing)
        case = Probe()
        case.debug()
        for key, original in previous.items():
            case.assertIs(sys.modules.get(key, missing), original)
        case.assertIs(getattr(tasks, 'BaseSPTask', missing), base)
        return case

    case = exercise()
    from src.daily_flow.modules.riding_tracks import DEFAULT
    from src.daily_flow.modules import riding_tracks
    case.assertIs(case.tracks, riding_tracks)
    case.assertIs(case.tracks.DEFAULT, DEFAULT)

    # 原来已经加载的模块和父包属性也必须还原。
    for name in keys:
        sys.modules[name] = ModuleType(name)
    tasks.BaseSPTask = sys.modules['src.tasks.BaseSPTask']
    exercise()


class ActivityModuleIsolationTests(unittest.TestCase):
    def test_coffee_fixture_preserves_track_identity(self):
        code = 'from tests.test_activity_module_isolation import _check_fixture; _check_fixture()'
        check = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', code],
                               cwd=Path(__file__).resolve().parents[1],
                               capture_output=True, encoding='utf-8', timeout=30)
        self.assertEqual(check.returncode, 0, check.stderr)

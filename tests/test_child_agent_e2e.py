"""在独立进程中运行 tests/child_agent_e2e.py，避免它替换的 win32、pynput 模块影响其他测试。"""
import importlib.util
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from pathlib import Path


class IsolatedAgentStartupTests(unittest.TestCase):
    def test_direct_script_can_import_launcher_in_isolated_python(self):
        # 模拟便携包按路径启动 agent。禁止靠当前目录、PYTHONPATH 或宿主预导入 src 成功。
        script = Path(__file__).resolve().parents[1] / 'src' / 'child_session_agent.py'
        with TemporaryDirectory() as folder:
            result = subprocess.run(
                [sys.executable, '-I', '-S', '-B', '-c',
                 "from pathlib import Path; import runpy, sys; script = Path(sys.argv[1]); "
                 "before = sys.path.copy(); ns = runpy.run_path(str(script)); "
                 "assert sys.path == before; "
                 "import launcher_readonly; "
                 "assert Path(launcher_readonly.__file__).resolve() == script.with_name('launcher_readonly.py'); "
                 "assert ns['_launcher_edition'] is launcher_readonly.launcher_edition; "
                 "assert ns['_launcher_edition']('SilverPalaceLauncherCN.exe') == 'cn'",
                 str(script)],
                cwd=folder, capture_output=True, timeout=20,
            )
        self.assertEqual(result.returncode, 0, result.stderr[-1000:])


@unittest.skipUnless(importlib.util.find_spec('ok') and importlib.util.find_spec('psutil'), '需要 ok-script 与 psutil')
class ChildAgentEndToEndTests(unittest.TestCase):
    def test_real_client_and_agent_code(self):
        result = subprocess.run([sys.executable, '-X', 'utf8', '-m', 'unittest', 'tests.child_agent_e2e'],
                                cwd=Path(__file__).resolve().parents[1], stdin=subprocess.DEVNULL,
                                capture_output=True, encoding='utf-8', errors='replace', timeout=240)
        self.assertEqual(result.returncode, 0, result.stderr[-6000:])


if __name__ == '__main__':
    unittest.main()

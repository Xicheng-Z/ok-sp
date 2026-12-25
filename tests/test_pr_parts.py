"""核对 Windows 检查的分组和汇总。"""
from fnmatch import fnmatch
from pathlib import Path
import re
from string import ascii_letters, digits
import unittest


TESTS = Path(__file__).resolve().parent
WORKFLOW = (TESTS.parent / '.github/workflows/pr-tests.yml').read_text(encoding='utf-8')


class PrPartsTests(unittest.TestCase):
    def test_each_file_runs_in_exactly_one_group(self):
        patterns = re.findall(r"^ +pattern: '([^']+)'$", WORKFLOW, re.M)
        self.assertEqual(len(patterns), 4)
        self.assertIn("python -m unittest discover -s tests -p '${{ matrix.pattern }}' -v", WORKFLOW)
        names = {path.name for path in TESTS.glob('test*.py')}
        # 包括短文件名、尚未出现的首字母和后缀。
        chars = ascii_letters + digits + '_中'
        names.update(f'test_{a}{b}.py' for a in chars for b in chars)
        names.update(f'test_{a}.py' for a in chars)
        names.update(('test_.py', 'test_monthly_card.py'))
        for name in names:
            self.assertEqual(sum(fnmatch(name, p) for p in patterns), 1, name)

    def test_shared_steps_run_once_and_other_groups_keep_running(self):
        self.assertIn('fail-fast: false', WORKFLOW)
        for step in ('Record tested versions', 'Check core logic without dependencies'):
            self.assertEqual(WORKFLOW.count(f'- name: {step}\n'), 1)
            self.assertIn(f'- name: {step}\n        if: matrix.part == 1\n', WORKFLOW)

    def test_required_check_needs_success_from_every_group(self):
        parts, check = WORKFLOW.split('\n  offline:\n')
        self.assertIn('name: Windows x64 / Python 3.12\n', check)
        self.assertIn('needs: parts\n', check)
        self.assertIn('if: always()\n', check)
        self.assertIn('test "${{ needs.parts.result }}" = success', check)
        self.assertIn('id: tests\n', parts)
        self.assertEqual(re.findall(r'- part: (\d+)', parts), ['1', '2', '3', '4'])
        for i in range(1, 5):
            self.assertIn("part%d: ${{ matrix.part == %d && steps.tests.outcome || '' }}" % (i, i), parts)
            self.assertIn('test "${{ needs.parts.outputs.part%d }}" = success' % i, check)


if __name__ == '__main__':
    unittest.main()

"""PR 复测判断（#119）：在临时目录合成提交历史，覆盖卡面列出的各类主线变化。"""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from tools import pr_recheck

ROOT = Path(__file__).resolve().parents[1]
GIT_ENV = {'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1',
           'GIT_AUTHOR_NAME': 'test', 'GIT_AUTHOR_EMAIL': 'test@example.invalid',
           'GIT_COMMITTER_NAME': 'test', 'GIT_COMMITTER_EMAIL': 'test@example.invalid',
           'GIT_AUTHOR_DATE': '2026-01-01T00:00:00Z', 'GIT_COMMITTER_DATE': '2026-01-01T00:00:00Z'}


def merge_tree_supported():
    if not shutil.which('git'):
        return False
    with TemporaryDirectory() as tmp:
        env = dict(os.environ, **GIT_ENV)
        subprocess.run(['git', 'init', '-q', tmp], env=env, check=True)
        result = subprocess.run(['git', '-C', tmp, 'merge-tree', '-h'], env=env, capture_output=True)
        return b'--write-tree' in result.stdout + result.stderr


def template_rows(count, start=0):
    return ''.join(f'{i:064x}  sp_auto_t{i}_1920x1080_0_0.png\n' for i in range(start, start + count))


@unittest.skipUnless(merge_tree_supported(), '需要 git 2.38 以上的 merge-tree --write-tree')
class RecheckTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, GIT_ENV)
        self.env.start()
        self.addCleanup(self.env.stop)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git('init', '-q', '-b', 'main')
        self.commit('基线', {
            'README.md': '说明\n',
            'docs/guide.md': '指南\n',
            'src/__init__.py': '',
            'src/core.py': 'def helper():\n    return 1\n',
            'src/other.py': 'VALUE = 1\n',
            'src/shared.py': 'a = 1\nb = 2\nc = 3\nd = 4\ne = 5\nf = 6\n',
            'assets/templates.sha256': template_rows(3),
            'tests/__init__.py': '',
        })
        self.base = self.rev('HEAD')

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args], check=True,
                              capture_output=True).stdout.decode().strip()

    def rev(self, name):
        return self.git('rev-parse', name)

    def commit(self, message, files, delete=()):
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8', newline='\n')
        for name in delete:
            (self.repo / name).unlink()
        self.git('add', '-A')
        self.git('commit', '-q', '-m', message)
        return self.rev('HEAD')

    def branch(self, name, files, start=None):
        self.git('checkout', '-q', '-b', name, start or self.base)
        head = self.commit(name, files)
        self.git('checkout', '-q', 'main')
        return head

    def on_main(self, files, delete=()):
        self.git('checkout', '-q', 'main')
        return self.commit('主线', files, delete)

    def judge(self, head, main='main', tested_head=None):
        return pr_recheck.classify(self.repo, self.base, main, head, tested_head)

    def test_main_unchanged_keeps_old_result(self):
        head = self.branch('pr', {'src/feature.py': 'X = 1\n'})
        result = self.judge(head, tested_head=head)
        self.assertEqual((result['verdict'], result['cases']), ('none', ['unchanged']))
        self.assertIsNone(result['merged_tree'])

    def test_docs_only_update_needs_no_retest(self):
        head = self.branch('pr', {'src/feature.py': 'from src.core import helper\n'})
        self.on_main({'README.md': '新说明\n', 'docs/guide.md': '新指南\n', 'tasks/1-x/TASK.md': '任务\n'})
        result = self.judge(head)
        self.assertEqual((result['verdict'], result['cases']), ('none', ['docs_only']))

    def test_same_doc_file_is_not_docs_only(self):
        head = self.branch('pr', {'README.md': '说明\n\n补充\n'})
        self.on_main({'README.md': '标题\n\n说明\n'})
        result = self.judge(head)
        self.assertEqual(result['verdict'], 'retest')
        self.assertIn('same_file', result['cases'])

    def test_same_file_without_conflict_needs_retest(self):
        head = self.branch('pr', {'src/shared.py': 'a = 10\nb = 2\nc = 3\nd = 4\ne = 5\nf = 6\n'})
        self.on_main({'src/shared.py': 'a = 1\nb = 2\nc = 3\nd = 4\ne = 5\nf = 60\n'})
        result = self.judge(head)
        self.assertEqual(result['verdict'], 'retest')
        self.assertIn('same_file', result['cases'])
        self.assertNotIn('conflict', result['cases'])
        self.assertTrue(result['merged_tree'])

    def test_real_merge_conflict(self):
        head = self.branch('pr', {'src/core.py': 'def helper():\n    return 2\n'})
        self.on_main({'src/core.py': 'def helper():\n    return 3\n'})
        result = self.judge(head)
        self.assertEqual(result['verdict'], 'conflict')
        self.assertIn('conflict', result['cases'])
        self.assertIn('src/core.py', result['reasons'][result['cases'].index('conflict')])

    def test_template_count_pattern_from_82_and_94(self):
        """#94 写死模板数量，#82 只加模板和清单：路径不相交、合并无冲突，但合并结果断言失败。"""
        check = ('from pathlib import Path\n'
                 'def test_count():\n'
                 '    rows = Path("assets/templates.sha256").read_text().splitlines()\n'
                 '    assert len(rows) == 3\n')
        head = self.branch('pr-94', {'src/connection_check.py': 'MANIFEST = "assets/templates.sha256"\n',
                                     'tests/test_connection_check.py': check})
        self.on_main({'assets/templates.sha256': template_rows(5),
                      'assets/templates/sp_auto_t3_1920x1080_0_0.png': 'png\n',
                      'src/combat.py': 'DODGE = True\n'})
        result = self.judge(head)
        self.assertFalse(set(result['main_changed']) & set(result['pr_changed']))
        self.assertNotIn('conflict', result['cases'])
        self.assertEqual(result['verdict'], 'retest')
        self.assertIn('manifest', result['cases'])
        # 两边各自的清单都是 3 行或与自身测试一致，实际合并结果是 5 行，旧绿灯不能代表它。
        rows = lambda rev: len(self.git('cat-file', 'blob', f'{rev}:assets/templates.sha256').splitlines())
        self.assertEqual(rows(head), 3)
        self.assertEqual(rows(result['merged_tree']), 5)

    def test_manifest_change_in_pr_against_new_main_tests(self):
        head = self.branch('pr-82', {'assets/templates.sha256': template_rows(4)})
        self.on_main({'tests/test_count.py': 'EXPECTED = 3\n'})
        result = self.judge(head)
        self.assertEqual(result['verdict'], 'retest')
        self.assertIn('manifest', result['cases'])

    def test_manifest_change_with_docs_only_pr_is_not_coupled(self):
        head = self.branch('pr', {'docs/guide.md': '更新\n'})
        self.on_main({'assets/templates.sha256': template_rows(4)})
        result = self.judge(head)
        self.assertNotIn('manifest', result['cases'])
        self.assertEqual(result['cases'], ['other_code'])

    def test_main_changes_module_imported_by_pr(self):
        head = self.branch('pr', {'src/feature.py': 'from src.core import helper\nVALUE = helper()\n'})
        self.on_main({'src/core.py': 'def helper(x):\n    return x\n'})
        result = self.judge(head)
        self.assertEqual(result['verdict'], 'retest')
        self.assertEqual(result['cases'], ['interface'])
        self.assertIn('src/feature.py', result['reasons'][0])

    def test_relative_and_package_imports(self):
        head = self.branch('pr', {'src/pkg/__init__.py': '', 'src/pkg/feature.py': 'from .. import core\n'})
        self.on_main({'src/core.py': 'def helper(x):\n    return x\n'})
        self.assertIn('interface', self.judge(head)['cases'])

    def test_new_main_test_imports_module_changed_by_pr(self):
        head = self.branch('pr', {'src/other.py': 'VALUE = 2\n'})
        self.on_main({'tests/test_other.py': 'from src import other\nassert other.VALUE == 1\n'})
        result = self.judge(head)
        self.assertIn('interface', result['cases'])
        self.assertIn('tests/test_other.py', result['reasons'][0])

    def test_disjoint_code_paths_still_need_retest(self):
        head = self.branch('pr', {'src/feature.py': 'X = 1\n'})
        self.on_main({'src/other.py': 'VALUE = 2\n'})
        result = self.judge(head)
        self.assertEqual((result['verdict'], result['cases']), ('retest', ['other_code']))
        self.assertIn('路径不相交不能证明兼容', result['reasons'][0])

    def test_pr_already_in_main(self):
        head = self.branch('pr', {'src/feature.py': 'X = 1\n'})
        self.git('merge', '-q', '--no-ff', '--no-edit', head)
        self.on_main({'src/other.py': 'VALUE = 2\n'})
        result = self.judge(head)
        self.assertEqual((result['verdict'], result['cases']), ('none', ['in_main']))

    def test_pr_head_moved_since_check(self):
        old = self.branch('pr', {'src/feature.py': 'X = 1\n'})
        self.git('checkout', '-q', 'pr')
        new = self.commit('PR 新提交', {'src/feature.py': 'X = 2\n'})
        self.git('checkout', '-q', 'main')
        result = self.judge(new, tested_head=old)
        self.assertEqual((result['verdict'], result['cases']), ('retest', ['head_changed']))

    def test_rewritten_main_is_not_unchanged(self):
        head = self.branch('pr', {'src/feature.py': 'X = 1\n'})
        self.git('checkout', '-q', '--orphan', 'rewritten')
        rewritten = self.commit('重写', {})
        # 无共同祖先时无法判断，应为未确认而非沿用旧结果。
        with self.assertRaises(pr_recheck.Unconfirmed):
            self.judge(head, main=rewritten)
        self.git('checkout', '-q', '-f', 'main')
        tested = self.commit('检查时的主线', {'src/other.py': 'VALUE = 2\n'})
        self.git('reset', '-q', '--hard', self.base)
        rewritten = self.commit('改写后的主线', {'src/other.py': 'VALUE = 3\n'})
        result = pr_recheck.classify(self.repo, tested, rewritten, head)
        self.assertEqual(result['verdict'], 'retest')
        self.assertIn('base_rewritten', result['cases'])

    def test_cli_exit_codes_and_unconfirmed(self):
        head = self.branch('pr', {'src/feature.py': 'X = 1\n'})
        run = lambda *args: pr_recheck.main(['--repo', str(self.repo), '--tested-base', self.base,
                                             '--head', head, *args])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(run('--main', 'main', '--json'), 0)
        self.assertEqual(json.loads(out.getvalue())['cases'], ['unchanged'])
        self.on_main({'src/other.py': 'VALUE = 2\n'})
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(run('--main', 'main'), 1)
        self.assertIn('Re-run jobs', out.getvalue())
        self.assertIn('merge --no-ff --no-edit', out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(run('--main', 'does-not-exist'), 2)
        self.assertIn('未确认', out.getvalue())

    def test_judgement_is_read_only(self):
        head = self.branch('pr', {'src/core.py': 'def helper():\n    return 2\n'})
        self.on_main({'src/core.py': 'def helper():\n    return 3\n'})
        refs = self.git('show-ref')
        status = self.git('status', '--porcelain')
        self.judge(head)
        self.assertEqual((self.git('show-ref'), self.git('status', '--porcelain')), (refs, status))


class WorkflowTests(unittest.TestCase):
    def test_pr_check_records_versions_with_read_only_permissions(self):
        text = (ROOT / '.github/workflows/pr-tests.yml').read_text(encoding='utf-8')
        self.assertIn('permissions:\n  contents: read\n', text)
        self.assertNotIn('pull_request_target', text)
        self.assertNotIn('secrets.', text)
        self.assertNotIn('write', text.split('permissions:')[1].split('\n\n')[0])
        for needle in ('github.event.pull_request.head.sha', 'github.event.pull_request.base.sha',
                       'git cat-file -p', 'GITHUB_STEP_SUMMARY', '未确认', 'tools/pr_recheck.py'):
            self.assertIn(needle, text)
        self.assertLess(text.index('Record tested versions'), text.index('Run offline tests'))


if __name__ == '__main__':
    unittest.main()

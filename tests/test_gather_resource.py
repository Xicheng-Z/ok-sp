"""隔离便携目录中的合成资料：不含真实游戏地图、坐标、点位或名字。"""
import csv
import json
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch

from src.daily_flow.modules import atlas_points, harvest_materials
from src.daily_flow.modules.exploration import pack
from tests.test_explore_map import write_pack
from tools import gather_resource as resources


def fixture(base, name='fixture_' + pack.SUPPORTED_VERSION):
    root = write_pack(base, name)

    def table(section, stem, fields, rows):
        folder = root / (section + '_测试') / '配置表'
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / (stem + '__aaaa_0.csv')).open('w', encoding='utf-8-sig', newline='') as out:
            writer = csv.writer(out)
            writer.writerow(fields.split())
            writer.writerows(rows)

    position = json.dumps(['FVector', 705, -567.5, 0])
    table('10','c_mapregioninfo_sp','Key TileIDList',[('region','[11]')])
    table('99','c_subregiondata','Key NameID',[('region','area-name')])
    table('10','c_maplandmark','Key MapID Position TextID',[('landmark','region',position,'landmark-name')])
    table('10','c_mapicontable','Key IconPath',[('8','fixture.icon')])
    table('13','p_functionalnpctable_main','Key MapID Type Position TemplateID NPCInfoID',
          [('port','region','106',position,'241406001','13')])
    table('13','c_functionalnpcinfo','Key TransmitID NameID IconID',[('13','port','port-name','8')])
    table('05','c_worlddungeonnpctable','Key TeleportPointID UnLockInfoID',[])
    table('02','c_horseracetrack','Key TeleportPointID TrackName',[])
    table('99','p_ductinstanceobject','Key TeleportPointID SubRegionID Location',[])
    table('20','p_collectiontable','Key UUID DropID LiquidValue',[('1','entry','["1"]','')])
    table('16','c_interactingobjectentrytable','Key InteractingActorTypeID StateLoaderTypeID',
          [('entry','actor','state')])
    table('16','c_interactingactortypetable','Key TargetActorPath',
          [('actor','/Synthetic/BP_InteractableActorCollectableNormal_Fixture01')])
    table('16','c_interactingobjecttypetable','Key StateLoaderPath',[('state','fixture.state')])
    table('99','p_droptable_system','Key SubDrops FixedDrop',[('1','','["41030001=1"]')])
    table('09','c_itemuitable','Key Name',[('41030001','material-name')])
    table('99','p_worldcollectobjtable','Key BlockID TemplateID PosX PosY PosZ',
          [('point','region','1','705','-567.5','0')])
    table('92','c_zh','Key TransInfo',[
        ('area-name','合成区'),('port-name','合成入口'),('landmark-name','合成标记'),('material-name','合成素材')])
    return root


class GatherResourceTests(TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name)
        self.source = fixture(self.base)
        self.store = self.base / 'portable' / 'data' / 'apps' / 'ok-sp' / 'working' / 'configs' / 'gather_resources'
        self.target = self.store / atlas_points.ROOT.name

    def install(self, **kw):
        return resources.install(self.source, self.store, local_only=True, **kw)

    def test_cli_reads_installed_catalog_without_original_directory(self):
        (self.source / 'private.txt').write_text('not imported')
        script = Path(__file__).resolve().parents[1] / 'tools' / 'map_resource.py'
        def call(*args):
            return subprocess.run([sys.executable, '-X', 'utf8', str(script), '--store', str(self.store), *args],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding='utf8', check=False)
        missing = call('gather-status')
        self.assertEqual(missing.returncode, 2, missing.stderr)
        result = call('import-gather', str(self.source), '--local-only')
        self.assertEqual(result.returncode, 0, result.stderr)
        parsed = json.loads(result.stdout)
        self.assertEqual((parsed['materials'], parsed['ports']), (1, 1))
        self.assertFalse(parsed['navigation_included'])
        self.assertNotIn(str(self.base), result.stdout + result.stderr)
        self.assertFalse((self.target / 'private.txt').exists())
        self.source.rename(self.source.with_name('offline'))
        result = call('gather-status')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)['catalog_ready'])
        self.assertIn('合成素材', harvest_materials.breakthrough_materials(self.target))
        self.assertEqual(len(atlas_points.selectable(self.target)), 1)

    def test_portable_layout_default_cli_does_not_use_source_checkout(self):
        # 实际发行流程也用包内 python.exe 执行测试，覆盖源码工作目录之外的缺省安装路径。
        repo = Path(__file__).resolve().parents[1]
        working = self.store.parents[1]
        files = ('tools/map_resource.py','tools/gather_resource.py','src/__init__.py',
                 'src/daily_flow/__init__.py','src/daily_flow/contracts.py','src/daily.py','src/daily_observation.py',
                 'src/daily_flow/modules/__init__.py','src/daily_flow/modules/atlas_points.py',
                 'src/daily_flow/modules/harvest_materials.py',
                 *('src/daily_flow/modules/exploration/'+name+'.py'
                   for name in ('__init__','geo','pack','resources','route')))
        for rel in files:
            target = working / rel
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(repo/rel,target)

        def run(*args):
            # -I 阻止由外部 PYTHONPATH/源码 checkout 补缺漏文件；使用 CLI 本身定位安装目录。
            return subprocess.run([sys.executable,'-I','-B','-X','utf8',
                                   'tools/map_resource.py',*args],cwd=working,
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding='utf8',check=False)
        result = run('import-gather',str(self.source),'--local-only')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue(self.target.is_dir())
        result = run('gather-status')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue(json.loads(result.stdout)['catalog_ready'])
        self.assertFalse(json.loads(result.stdout)['navigation_included'])

    def test_no_authorization_no_copy_and_no_config(self):
        with self.assertRaisesRegex(resources.GatherResourceError, 'local-only'):
            resources.install(self.source, self.store)
        self.assertFalse(self.store.exists())

    def test_missing_and_wrong_version_no_target(self):
        (self.source / '20_测试' / '配置表' / 'p_collectiontable__aaaa_0.csv').unlink()
        with self.assertRaises(resources.GatherResourceError):
            self.install()
        self.assertFalse(self.target.exists())
        wrong = fixture(self.base, 'fixture_20000101_000000')
        with self.assertRaises(resources.GatherResourceError) as caught:
            resources.install(wrong,self.store,local_only=True)
        self.assertEqual(caught.exception.code, 'version')

    def test_bad_png_or_csv_keeps_old_import(self):
        self.install()
        original = (self.target / '09_测试' / '配置表' / 'c_itemuitable__aaaa_0.csv').read_bytes()
        image = next((self.source / '10_地图与探索' / '图片').glob('*.png'))
        data = image.read_bytes()
        image.write_bytes(data[:24])  # 通过首部但无法解码
        with self.assertRaises(resources.GatherResourceError):
            self.install(replace=True)
        image.write_bytes(data)
        bad = self.source / '09_测试' / '配置表' / 'c_itemuitable__aaaa_0.csv'
        bad.write_text('bad,header\nwrong,data\n', encoding='utf8')
        with self.assertRaises(resources.GatherResourceError):
            self.install(replace=True)
        self.assertEqual((self.target / '09_测试' / '配置表' / bad.name).read_bytes(),original)
        self.assertTrue(resources.status(self.store)['catalog_ready'])

    def test_existing_requires_explicit_replace_and_commit_failure_restores(self):
        self.install()
        with self.assertRaises(resources.GatherResourceError) as caught:
            self.install()
        self.assertEqual(caught.exception.code,'exists')
        replace = resources.os.replace
        def fail_commit(src, dst):
            if Path(src).name == self.target.name and Path(dst) == self.target:
                raise OSError('private error')
            return replace(src, dst)
        with patch.object(resources.os,'replace',side_effect=fail_commit):
            with self.assertRaises(resources.GatherResourceError) as caught:
                self.install(replace=True)
        self.assertNotIn('private error',str(caught.exception))
        self.assertTrue(resources.status(self.store)['catalog_ready'])
        self.assertTrue(self.install(replace=True)['imported'])

    def test_symlink_outside_is_rejected(self):
        victim = self.source / '09_测试' / '配置表' / 'c_itemuitable__aaaa_0.csv'
        outside = self.base / 'outside.csv'
        victim.rename(outside)
        try:
            victim.symlink_to(outside)
        except OSError:
            self.skipTest('平台未允许创建合成符号链接')
        with self.assertRaises(resources.GatherResourceError) as caught:
            self.install()
        self.assertEqual(caught.exception.code,'unsafe')
        self.assertFalse(self.target.exists())
        self.assertTrue(outside.exists())

    def test_source_nested_in_installed_directory_does_not_replace_parent(self):
        self.install()
        nested = fixture(self.target, 'nested_' + pack.SUPPORTED_VERSION)
        with self.assertRaises(resources.GatherResourceError) as caught:
            resources.install(nested,self.store,local_only=True,replace=True)
        self.assertEqual(caught.exception.code,'unsafe')
        self.assertTrue(nested.exists())
        self.assertTrue(resources.status(self.store)['catalog_ready'])

    def test_installed_csv_replaced_with_link_is_not_read(self):
        self.install()
        victim = self.target / '09_测试' / '配置表' / 'c_itemuitable__aaaa_0.csv'
        outside = self.base / 'external.csv'
        victim.rename(outside)
        try:
            victim.symlink_to(outside)
        except OSError:
            self.skipTest('平台未允许创建合成符号链接')
        harvest_materials.materials.cache_clear()
        with self.assertRaises(ValueError):
            harvest_materials.materials(self.target)
        with self.assertRaises(resources.GatherResourceError):
            resources.status(self.store)

    def test_total_limit_and_duplicate_tables(self):
        with patch.object(resources,'TOTAL_LIMIT',1):
            with self.assertRaises(resources.GatherResourceError):
                self.install()
        bad = self.source / '09_测试' / '配置表' / 'c_itemuitable__bbbb_0.csv'
        bad.write_text('no',encoding='utf8')
        with self.assertRaises(resources.GatherResourceError):
            self.install()
        self.assertFalse(self.target.exists())

    def test_default_target_is_in_protected_configs(self):
        self.assertEqual(atlas_points.ROOT.relative_to(Path(__file__).resolve().parents[1]).parts,
                         ('configs','gather_resources','版本_' + pack.SUPPORTED_VERSION))

"""Worker simulation, local game replay and route regression. No game input."""
import json,time,unittest,tempfile,threading
from pathlib import Path
from unittest.mock import patch,MagicMock
import numpy as np
import cv2
import chest_run as cr
import chest_routes as nav
from atlas_store import Atlas,mark,progress,write_json
from silver_api import prepare,process
from client import Stop,ROOT
from vision import Page,Word

class ChestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from map_fetch import BASE
        if not (BASE/'data.js').exists():raise unittest.SkipTest('需要单独准备本地地图')
        cls.at=Atlas()
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=Path(tmp.name)
        for name,value in [('chest_run.DATA',self.store),('chest_run.STATE',self.store/'report.json'),
                ('atlas_store.DATA',self.store),('chest_routes.DATA',self.store),('chest_routes.WALLS',self.store/'wall.json')]:
            ctx=patch(name,value)
            ctx.start()
            self.addCleanup(ctx.stop)
        self.m=self.at.db['BC0410']
        self.f=cr.point(3547,623)
    def test_coverage(self):
        self.assertEqual(sum(cr.eligible(m) for m in self.at.db.values()),293)
        self.assertEqual(sum(m.kind=='宝箱' for m in self.at.db.values()),448)
        for m in self.at.db.values():
            if m.kind=='宝箱' and not cr.eligible(m):
                with self.assertRaises(ValueError):cr.validate(self.at,1,[m.id])
    def test_args(self):
        for n in (0,False,1.1,294,'3',-1):
            with self.assertRaises(ValueError):prepare(self.at,'ChestRun',{'count':n})
        for ids in ('BC0410',['BC0410','BC0410'],[{}],['SF0402'],['SK0402'],['../a']):
            with self.assertRaises(ValueError):prepare(self.at,'ChestRun',{'ids':ids})
        with patch('silver_api.launch') as launch:
            res=process(self.at,'ChestRun',{},threading.Event(),True,None)
            self.assertEqual(res['supported'],293)
            self.assertEqual(res['excluded'],155)
            with self.assertRaises(PermissionError):process(self.at,'ChestRun',{'commit':True},threading.Event(),False,None)
            launch.assert_not_called()
    def test_skip_opened(self):
        for state in ('已确认','操作待定','待核验'):
            self.assertFalse(cr.candidates(self.at,['BC0410'],{'BC0410':state},self.f))
        self.assertNotIn(self.m,cr.candidates(self.at,[],{},cr.point(1,2)))
    def test_map_gate(self):
        line=cr.route(cr.point(3322,689),self.at.db['FC0302'])
        self.assertIn(cr.point(3304,739),line)
        line=cr.route(cr.point(3610,835),self.at.db['BC0412'])
        self.assertIn(cr.point(3509,787),line)
    def test_detour(self):
        grid=np.ones((19,29))
        grid[:,15]=np.inf
        self.assertFalse(nav.trace(grid,(2,2),(22,2)))
        grid[12,15]=1
        path=nav.trace(grid,(2,2),(22,2))
        self.assertIn((15,12),path)
        self.assertFalse(nav.trace(np.array([[1,np.inf],[np.inf,1]]),(0,0),(1,1)))
    def test_real_terrain(self):
        f=cr.point(3442,745)
        m=self.at.db['BC0410']
        blocks=nav.remember_wall(f,m,m.id)
        self.assertTrue(nav.obstructed(f,[m],blocks))
        line=nav.plan(f,m,blocks)
        self.assertEqual(line[-1],m)
        self.assertFalse(nav.obstructed(f,line,blocks))
        self.assertFalse(nav.failed(time.time()+1801))
    def test_wall_reused(self):
        f=cr.point(3490,630)
        d={}
        with patch.object(cr,'follow',side_effect=cr.Collision(f,self.m,'墙')) as move,patch.object(nav,'plan',return_value=[self.m]) as plan:
            with self.assertRaises(cr.Blocked):cr.travel(MagicMock(),self.m,f,d)
            self.assertEqual(move.call_count,3)
            self.assertEqual(d['reroutes'],2)
            self.assertEqual(d['collisions'],3)
            self.assertEqual(len(nav.failed()),1)
            plan.reset_mock()
            with patch.object(cr,'follow',return_value=self.f):cr.travel(MagicMock(),self.m,f,d)
            plan.assert_called_once()
    def test_not_moving(self):
        c=MagicMock()
        with patch.object(cr,'position',return_value=cr.point(3510,640)),patch.object(cr,'step_over') as jump:
            with self.assertRaises(cr.Collision):
                cr.follow(c,self.m,cr.point(3510,640),{},[self.m])
            jump.assert_called_once()
            self.assertLessEqual(c.walk.call_count,9)
            self.assertGreater(len(set(a.args[0] for a in c.walk.call_args_list)),2)
            c.tap.assert_not_called()
    def test_cancel_never_skips(self):
        c=MagicMock()
        with patch.object(cr,'position',return_value=self.f),patch.object(cr,'exploring',return_value=True),patch.object(cr,'travel',side_effect=Stop('F9')) as travel:
            with self.assertRaisesRegex(Stop,'F9'):cr.collect(c,self.at,2,['BC0410','BC0412'],'ticket')
            travel.assert_called_once()
            self.assertFalse(progress())
            c.tap.assert_not_called()
    def test_skip_next(self):
        c=MagicMock()
        def verified(c,m,f,d):
            mark(m.id,'已确认')
            d['opened'].append(m.id)
        with patch.object(cr,'position',return_value=self.f),patch.object(cr,'exploring',return_value=True),patch.object(cr,'travel',side_effect=[cr.Blocked('卡住'),self.f]) as travel,patch.object(cr,'verify_chest',side_effect=verified):
            self.assertIn('1/1',cr.collect(c,self.at,1,['BC0410','BC0412'],'t'))
            self.assertEqual(progress(),{'BC0410':'受阻','BC0412':'已确认'})
            self.assertEqual(travel.call_count,2)
    def test_interrupted_f(self):
        c=MagicMock()
        c.tap.side_effect=Stop('F9')
        d=cr.resume_report(self.at,1,['BC0410'],'t')
        with patch.object(cr,'opening',return_value=True):
            with self.assertRaises(Stop):cr.verify_chest(c,self.m,self.f,d)
        self.assertEqual(progress()['BC0410'],'操作待定')
        resume=cr.resume_report(self.at,1,['BC0410'],'another')
        self.assertEqual(cr.budget(resume),0)
        self.assertEqual(progress()['BC0410'],'待核验')
        c.tap.assert_called_once_with('F')
    def test_refuse_without_icon(self):
        # A non-constant synthetic template suffices to reject an empty crop.
        rng=np.random.default_rng(123)
        np.savez(self.store/'chest_key.npz',key=rng.integers(0,256,(12,12,3),np.uint8))
        with patch('client.ROOT',self.store),patch.object(cr,'words',return_value=[Word('开启宝箱',207,154,.99)]):
            self.assertIsNone(cr.read_prompt(np.zeros((332,575,3),np.uint8),self.m,1))
    def test_real_prompt(self):
        src=ROOT/'dev/free_chest.npz'
        if not src.exists():self.skipTest('需要个人开发样本')
        with np.load(src,allow_pickle=False) as z:a=z['prompt']
        self.assertEqual(cr.read_prompt(a,self.m,1.6)[0],'开启宝箱')
        a[135:175,21:78]=0
        self.assertIsNone(cr.read_prompt(a,self.m,2.3))
    def test_conflicting_toasts(self):
        with patch.object(cr,'toast',side_effect=[{'晶体':5,'声望':10},{'晶体':10,'声望':10}]):
            self.assertFalse(cr.proof([None,None]))
    def test_real_rewards(self):
        path=ROOT/'探索存档/开箱凭据/FC0302.npz'
        if not path.is_file():self.skipTest('需要个人开箱样本')
        with np.load(path,allow_pickle=False) as z:strip=z['right']
        frames=np.zeros((len(strip),1080,1920,3),np.uint8)
        frames[:,263:808,1540:1917]=strip
        evidence=cr.proof(frames)
        self.assertEqual(evidence['晶体'],10)
        self.assertEqual(evidence['盎司'],2000)
        self.assertEqual(evidence['声望'],20)
    def test_no_repeat_on_stale_receipt(self):
        d=cr.resume_report(self.at,1,['BC0410'],'first')
        d['pending']=self.m.id
        write_json(cr.STATE,d)
        mark(self.m.id,'操作待定')
        folder=self.store/'开箱凭据'
        folder.mkdir()
        np.savez(folder/'BC0410.npz',ticket='previous')
        self.assertFalse(cr.replay(self.m,d))

    def test_chest_and_team_validators(self):
        prepare(self.at,'ChestRun',{'ids':['BC0410'],'count':1})
        prepare(self.at,'Team',{'levels':{'厄什栗':41},'core':'厄什栗'})
        with self.assertRaises(ValueError):
            prepare(self.at,'Team',{'levels':{'厄什栗':-1}})
    def test_resume_after_final_reward(self):
        d=cr.resume_report(self.at,1,[],'t')
        c=MagicMock()
        c.grab.return_value=np.zeros((1080,1920,3),np.uint8)
        with patch.object(cr,'opening',return_value=True),patch.object(cr,'record',side_effect=Stop('F9')):
            with self.assertRaises(Stop):cr.verify_chest(c,self.m,self.f,d)
        c.tap.assert_called_once_with('F')
        self.assertEqual(progress()[self.m.id],'操作待定')
        with patch.object(cr,'proof',return_value={'晶体':5,'盎司':1000}),patch.object(cr,'read_prompt',return_value=None),patch.object(cr,'travel') as move:
            result=cr.collect(c,self.at,1,[],'new_ticket')
            self.assertIn('1/1',result)
            move.assert_not_called()
        c.tap.assert_called_once_with('F')
        self.assertEqual(progress()[self.m.id],'已确认')
    def test_damaged_receipt(self):
        d=cr.resume_report(self.at,1,[],'t')
        d.update(pending=self.m.id,phase='核对奖励')
        write_json(cr.STATE,d)
        mark(self.m.id,'操作待定')
        folder=self.store/'开箱凭据'
        folder.mkdir()
        (folder/'BC0410.npz').write_bytes(b'PK\x03\x04broken')
        result=cr.resume_report(self.at,1,[],'new_ticket')
        self.assertEqual(result['uncertain'],[self.m.id])
        self.assertEqual(cr.budget(result),0)
        self.assertEqual(progress()[self.m.id],'待核验')
    def test_resume_uses_remaining_limit(self):
        d=cr.resume_report(self.at,2,[],'t')
        d.update(opened=['BC0410'],phase='寻路',target='BC0412')
        write_json(cr.STATE,d)
        mark(self.m.id,'已确认')
        res=cr.resume_report(self.at,2,[],'next')
        self.assertEqual(res['target'],'BC0412')
        self.assertEqual(cr.budget(res),1)
    def test_no_prompt_no_interaction(self):
        c=MagicMock()
        with patch.object(cr,'prompt',return_value=None):
            with self.assertRaises(cr.Blocked):
                cr.verify_chest(c,self.m,self.f,{'goal':1,'opened':[]})
        c.tap.assert_not_called()
        self.assertFalse(progress())

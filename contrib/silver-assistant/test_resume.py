import unittest as u,tempfile
from pathlib import Path
from unittest.mock import patch,MagicMock
from client import Stop
from ash_flow import Journal,choose,verify_result,gate,advance,path_to,RIVER,world_point,settlement
from resumable import recoverable,TaskReader
from vision import Word,Page
class Recovery(u.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path=Path(t.name)/'job.json'
        self.j=Journal(file=self.path)
    def test_reopen(self):
        self.j.before('trial',stock=(2,11,2))
        j=Journal(file=self.path)
        self.assertEqual(j.data['phase'],'verify_trial')
        with self.assertRaises(Stop):j.before('trial')
        with self.assertRaises(Stop):verify_result(j.data,40,40,(2,11,2))
        verify_result(j.data,40,40,(3,11,2))
        j.clear('inspect','ok')
        j.before('trial',stock=(3,11,2))
        j.clear('inspect','ok')
        with self.assertRaises(Stop):Journal(file=self.path).before('trial')
        self.assertEqual(j.data['energy'],60)
    def test_transient(self):
        for m in ('游戏处于前台','指针移动或实体鼠标按下','检测到前台或键盘焦点变化','后台没有新画面'):
            self.assertTrue(recoverable(Stop(m)))
        for m in ('F9 前台窗口','用户停止任务','按钮变化','恢复失败指针移动或实体鼠标按下','材料不足'):
            self.assertFalse(recoverable(Stop(m)))
    def test_terrace(self):
        line=path_to(world_point(3633,263),RIVER[-1],'wolf')
        self.assertIn((3685,222),line)
        self.assertIn((3712,257),line)
    def test_proof(self):
        for k,x,y,z in [('craft',40,40,(2,11,3)),('promote',40,50,None),('xp',41,50,None)]:
            self.j.before(k,stock=(2,11,2))
            with self.assertRaises(Stop):verify_result(self.j.data,40,40,(2,11,2))
            verify_result(self.j.data,x,y,z)
            self.j.clear('inspect','ok')
    def test_plan(self):
        d=self.j.data
        self.assertEqual(choose((2,11,2),d),'synthesis')
        self.assertEqual(choose((4,11,5),d),'promote')
        self.assertEqual(choose((2,11,5),d),'fluid')
        self.assertEqual(choose((4,9,5),d),'plant')
        d.update(craft_check=0)
        self.assertEqual(choose((4,11,2),d),'claw')
    def test_no_repeat(self):
        self.j.before('trial',stock=(2,11,2))
        with patch('ash_flow.gate') as g,patch('ash_flow.settlement',side_effect=Stop('未核实结算')) as s:
            with self.assertRaises(Stop):advance(MagicMock(),Journal(file=self.path))
            g.assert_not_called()
            s.assert_called_once()

    def test_exit_never_repeat(self):
        from ash_flow import exit_only
        q=Page([Word('历练成功',959,241),Word('退出历练',707,990),Word('再来一次',1215,990)])
        self.assertEqual(exit_only(q).point,(707,990))
        with self.assertRaises(Stop):exit_only(Page([q.items[0],q.items[2]]))
    def test_reward_resolution(self):
        from ash_flow import single_reward
        import numpy as np
        from client import ROOT
        path=ROOT/'dev/settle.npz'
        if not path.exists():self.skipTest('无实机页面')
        with np.load(path,allow_pickle=False) as f:a=f['screen']
        self.assertLess(abs(single_reward(a,1.0).x-1131),4)
        a[589:637,1287:1340]=a[456:504,1287:1340]
        with self.assertRaises(Stop):single_reward(a,1.6)

    def test_exact_experience(self):
        from ash_flow import xp_plan
        self.assertEqual(xp_plan((11,12,5,0),True),(10,6,0,0))
        self.assertEqual(xp_plan((26,12,3,0),False),(25,0,0,0))
        with self.assertRaises(Stop):xp_plan((11,12,5,0),False)
        with self.assertRaises(Stop):xp_plan((9,5,0,0),True)
    @patch('silver_api.roster',return_value={'厄什栗':1,'侦探':1})
    def test_book_whitelist(self,_roster):
        from silver_api import prepare
        prepare(None,'Train',dict(character='厄什栗',max_level=41,allow_blue=True))
        for params in (dict(character='侦探',max_level=41,allow_blue=True),
                       dict(character='厄什栗',max_level=41,allow_blue=1),
                       dict(character='厄什栗',max_level=41,allow_gold=True)):
            with self.assertRaises(ValueError):prepare(None,'Train',params)

    def test_expense_from_actual_preview(self):
        from ash_flow import xp_bill
        from vision import words
        from client import ROOT
        import numpy as np
        f=ROOT/'dev/xp_ready.npz'
        if not f.exists():self.skipTest('无实机页面')
        with np.load(f,allow_pickle=False) as data:
            a=np.zeros((1080,1920,3),np.uint8)
            a[:1048,1300:]=data['panel']
        p=Page(words(a,(1310,17,1909,1042),1.5))
        self.assertEqual(xp_bill(p,[10,6,0,0],True).s,'提升阅历')
        with self.assertRaises(Stop):xp_bill(p,[10,6,0,0],False)
        for key,bad in [('0/145','1/145'),('0/18','1/18'),('12,000','120,000'),('40>41','40>42'),('0/50000','2000/50000')]:
            q=Page([Word(bad,w.x,w.y,w.score) if w.s==key else w for w in p.items])
            with self.assertRaises(Stop):xp_bill(q,[10,6,0,0],True)
    def test_finished_replay(self):
        from ash_flow import run
        self.j.clear('done','厄什栗 41/50',level=41)
        before=self.path.read_bytes()
        reader=MagicMock()
        with patch('ash_flow.FILE',self.path):
            self.assertIn('已完成',run(reader,'厄什栗',41,allow_blue=True))
        self.assertFalse(reader.mock_calls)
        self.assertEqual(before,self.path.read_bytes())
    def test_sharing_violation(self):
        import os
        from atlas_store import write_json
        replace=os.replace
        def retry(src,dest):
            if move.call_count<3:raise PermissionError()
            return replace(src,dest)
        with patch('atlas_store.os.replace',side_effect=retry) as move:
            write_json(self.path,dict(step=2))
            self.assertEqual(move.call_count,3)
        self.assertEqual(len(list(self.path.parent.iterdir())),1)
    def test_tracked_down_only(self):
        from today_run import DailyRun
        from client import con
        r=object.__new__(TaskReader)
        r.guard_pointer=MagicMock()
        before=MagicMock()
        with patch.object(DailyRun,'post'):
            def attempt():
                r.post(con.WM_MOUSEMOVE,0,0)
                before.assert_not_called()
                r.post(con.WM_LBUTTONDOWN,0,0)
                r.post(con.WM_LBUTTONUP,0,0,True)
            r.tracked(before,attempt)
            before.assert_called_once()
            self.assertIsNone(r.on_commit)
            with self.assertRaises(Stop):r.tracked(before,MagicMock(side_effect=Stop('取消')))
            before.assert_called_once()
            self.assertIsNone(r.on_commit)

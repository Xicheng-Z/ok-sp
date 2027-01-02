"""Receipt and queue regressions using synthetic frames and a private journal."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock,Mock,patch

import atlas_job as job
import atlas_store as store
import chest_run as chest
import growth
import silver_api as api
from client import Stop

TICKET='a'*32
BOX='BOX01'
REWARD={'晶体':5,'盎司':100,'声望':10,'图标组合':1}

class ReceiptTests(TestCase):
    def proof(self,*observations):
        with patch.object(chest,'toast',side_effect=observations):
            return chest.proof(range(len(observations)))

    def test_same_layout_does_not_resolve_disagreement(self):
        conflict={**REWARD,'晶体':10,'盎司':200}
        self.assertIsNone(self.proof(REWARD,conflict))
        one={'图标组合':1,'声望':10}
        self.assertIsNone(self.proof(one,one))

    def test_later_conflict_vetoes_early_match(self):
        self.assertIsNone(self.proof(REWARD,REWARD,{}, {'盎司':200}))
        self.assertIsNone(self.proof(REWARD,REWARD,{'声望':False}))

    def test_only_agreed_quantities_survive(self):
        self.assertEqual(self.proof(REWARD,{},REWARD),{'晶体':5,'盎司':100,'声望':10})
        self.assertEqual(self.proof(REWARD,{'晶体':5,'声望':10}),{'晶体':5,'声望':10})

class TaskOutcomeTests(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.world=self.root/'world'
        for module in (job,api,store,growth):
            self.enterContext(patch.object(module,'DATA',self.root))
        for module in (job,api,store):
            self.enterContext(patch.object(module,'WORLD',self.world))
        self.enterContext(patch.object(chest,'DATA',self.world))
        self.enterContext(patch.object(api,'STATE',self.root/'summary.json'))
        self.enterContext(patch.object(api,'CANCEL',self.root/'stop.json'))
        self.enterContext(patch.object(chest,'STATE',self.world/'宝箱巡查.json'))
        self.box=SimpleNamespace(id=BOX,item='chest_white',walkable=True)
        self.enterContext(patch.object(api,'Atlas',return_value=SimpleNamespace(db={BOX:self.box})))
        self.enterContext(patch.object(api,'roster',return_value={'角色甲':1}))

    def run_pair(self,name,stage,params=None,*,ticket=TICKET,cancel=False):
        # Only the worker boundary is simulated. The real queue reads the
        # summary, chooses a terminal state and decides whether to advance.
        queue=api.Asst(control=True)
        first=queue.append_task(name,dict(params or {},commit=True))
        second=queue.append_task('Fight')  # Preview, never a second control task.
        handle=Mock()
        def launch(op,ident,args):
            if cancel:queue.stop()
            outcome=stage() if callable(stage) else stage
            store.write_json(api.STATE,dict(ticket=ticket,stage=outcome,result='回执'))
            return TICKET,handle
        with patch.object(api,'launch',side_effect=launch) as start,\
                patch.object(api.win32event,'WaitForSingleObject',return_value=api.win32event.WAIT_OBJECT_0):
            self.assertTrue(queue.start())
            self.assertTrue(queue.wait(3))
        start.assert_called_once()
        handle.Close.assert_called_once()
        return queue.result(first),queue.result(second)

    def test_unconfirmed_single_action_halts_queue(self):
        def report():
            store.mark(BOX,'待核验')
            return job.outcome('chest',BOX,TICKET)
        first,second=self.run_pair('Chest',report,{'id':BOX})
        self.assertEqual((first['state'],second['state']),('pending_review','cancelled'))
        self.assertFalse(first['result']['goal_met'])

    def test_stop_does_not_hide_unsettled_operation(self):
        first,second=self.run_pair('Chest','待核验',{'id':BOX},cancel=True)
        self.assertEqual((first['state'],second['state']),('pending_review','cancelled'))

    def test_partial_training_does_not_advance(self):
        stage=job.outcome('train','角色甲',TICKET,growth.GoalUnmet('已升至 2 级'))
        self.assertEqual(stage,'目标未达')
        first,second=self.run_pair('Train',stage,{'character':'角色甲','max_level':3})
        self.assertEqual((first['state'],second['state']),('incomplete','cancelled'))
        self.assertFalse(first['result']['goal_met'])
        store.write_json(self.root/'养成记录.json',dict(character='角色甲',pending={'kind':'xp'}))
        self.assertEqual(job.outcome('train','角色甲',TICKET,Stop('回执丢失')),'待核验')

    def test_chest_run_rechecks_report_and_ticket(self):
        for ticket,phase,pending,expected in [
                ('old','达到目标',None,'incomplete'),
                (TICKET,'本段结束',None,'incomplete'),
                (TICKET,'达到目标',BOX,'pending_review')]:
            with self.subTest(ticket=ticket,phase=phase,pending=pending):
                store.write_json(chest.STATE,dict(ticket=ticket,phase=phase,pending=pending))
                first,second=self.run_pair('ChestRun','结束')
                self.assertEqual((first['state'],second['state']),(expected,'cancelled'))
                self.assertFalse(first['result']['goal_met'])

    def test_unresolved_chest_takes_priority_over_worker_error(self):
        store.mark(BOX,'操作待定')
        self.assertEqual(job.outcome('liquid',BOX,TICKET,Stop('中断')),'待核验')
        report=dict(ticket=TICKET,goal=1,opened=[],pending=BOX)
        with patch.object(chest,'toast',side_effect=[REWARD,{**REWARD,'晶体':10,'盎司':200}]),\
                patch.object(chest,'read_prompt',return_value=None),self.assertRaises(Stop):
            chest.record(self.box,report,[MagicMock(),MagicMock()])
        self.assertEqual(store.progress()[BOX],'待核验')
        self.assertEqual(report['opened'],[])
        store.write_json(chest.STATE,dict(ticket='old',phase='待核验',uncertain=[BOX]))
        self.assertEqual(job.outcome('chests','-',TICKET,Stop('中断')),'待核验')

    def test_matching_success_runs_next_task(self):
        report=dict(ticket=TICKET,goal=1,opened=[],pending=BOX)
        store.mark(BOX,'操作待定')
        with patch.object(chest,'toast',return_value=REWARD),patch.object(chest,'read_prompt',return_value=None):
            chest.record(self.box,report,[MagicMock(),MagicMock()])
        self.assertEqual(store.progress()[BOX],'已确认')
        stage=job.outcome('chests','-',TICKET)
        first,second=self.run_pair('ChestRun',stage,{'count':1})
        self.assertEqual((first['state'],second['state']),('done','done'))
        self.assertTrue(first['result']['goal_met'])
        self.assertTrue(second['result']['preview'])

    def test_stale_summary_and_worker_failure_abort_queue(self):
        failure=job.outcome('fight','-',TICKET,RuntimeError('中断'))
        for ticket,stage in [('old','结束'),(TICKET,failure)]:
            first,second=self.run_pair('Fight',stage,ticket=ticket)
            self.assertEqual((first['state'],second['state']),('failed','cancelled'))

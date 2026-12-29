"""Exercise routes, in-game riddle lookup and dry-run permissions without sending inputs."""
import json,math,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
from atlas_store import Atlas,mark,progress,write_json,SIMPLE
from atlas_guide import details,explain,is_puzzle,terrain,pending_gate,bearings,sort_penalty
from client import Stop
from vision import Word
from silver_api import prepare,process
import chest_run as cr
import chest_routes as nav

class PuzzleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from map_fetch import BASE
        if not (BASE/'data.js').exists():raise unittest.SkipTest('需要单独准备本地地图')
        cls.at=Atlas()
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        for k,v in [('atlas_store.DATA',self.folder),('silver_api.DATA',self.folder),('chest_run.DATA',self.folder),
                ('chest_run.STATE',self.folder/'chests.json'),('chest_routes.WALLS',self.folder/'blocked.json'),
                ('chest_routes.DATA',self.folder)]:
            ctx=patch(k,v)
            ctx.start()
            self.addCleanup(ctx.stop)
        self.m=self.at.db['BC0414']
        self.c=MagicMock()
    def preview(self,k):
        return process(self.at,'Puzzle',{'id':k},threading.Event(),False,None)
    def test_coverage(self):
        data=[details(self.at,p,{}) for p in self.at.db.values() if is_puzzle(p)]
        self.assertEqual(len(data),230)
        self.assertEqual(sum(d['can_walk'] for d in data),205)
        self.assertEqual(sum(d['can_try_liquid'] for d in data),95)
        self.assertEqual(sum(bool(d['code']) for d in data),32)
        self.assertEqual(sum(d['method']=='撬锁提示' for d in data),11)
        self.assertFalse(any(d['auto_solve'] for d in data))
    def test_reference_vs_proximity(self):
        door=self.preview('EG1203')['puzzle']
        self.assertFalse(door['can_walk'])
        self.assertEqual(door['references'],['BC1214'])
        near=self.preview('EG0401')['puzzle']
        self.assertIn('FC0409',near['nearby_chests'])
        self.assertFalse(near['references'])
        self.assertIn('关联未确认',explain(self.at,self.at.db['FC0409'],{}))
    def test_code_never_guessed(self):
        with patch('silver_api.launch') as go,patch('urllib.request.urlopen') as network:
            self.assertEqual(self.preview('SF0607')['puzzle']['code'],'0004')
            self.assertIsNone(self.preview('SF0403')['puzzle']['code'])
            self.assertIsNone(self.preview('SF0208')['puzzle']['code'])
            self.assertTrue(self.preview('SF0607')['preview'])
            go.assert_not_called()
            network.assert_not_called()
    def test_validation(self):
        for value in ['BC0410','../SF0607',False,None,{},'ZZ0000']:
            with self.assertRaises(ValueError):self.preview(value)
        with self.assertRaises(ValueError):prepare(self.at,'Puzzle',dict(id='EG1203',commit=True))
        with self.assertRaises(ValueError):prepare(self.at,'Puzzle',dict(id='SF0607',solve=True))
        with self.assertRaises(PermissionError):process(self.at,'Puzzle',dict(id='SF0607',commit=True),threading.Event(),False,None)
        for state in ('已确认','操作待定','待核验'):
            mark('EG0401',state)
            res=self.preview('EG0401')['puzzle']
            self.assertFalse(res['can_walk'] or res['can_try_liquid'])
            with self.assertRaises(ValueError):prepare(self.at,'Puzzle',dict(id='EG0401',commit=True))
    def test_preview_reverse_stairs(self):
        write_json(self.folder/'上次定位.json',{'x':3287.26,'y':615.25,'at':1})
        with patch('silver_api.launch') as launch:
            line=self.preview('CL0401')['route']['waypoints']
            self.assertIn([3304,739],line)
            self.assertLess(line.index([3304,739]),line.index([3328,741]))
            self.assertEqual(line[-1],[3465,632])
            launch.assert_not_called()
        write_json(self.folder/'上次定位.json',{'x':0,'y':0})
        self.assertFalse(self.preview('CL0401')['route']['waypoints'])
    def test_no_cross_floor(self):
        h=terrain(self.at,self.at.db['EG1203'])
        self.assertEqual(h['similar_heights'],[])
        for p in self.at.db.values():
            if p.walkable and p.item in SIMPLE:
                h=terrain(self.at,p)
                self.assertTrue(all(self.at.db[i].floor==p.floor and abs(d)<=180 for i,d in h['similar_heights']))
    def test_entrance_from_west(self):
        m=self.m
        h=terrain(self.at,m)
        self.assertIn(['WG0402',-1],h['similar_heights'])
        self.assertIn(['MB0405',495],h['other_heights'])
        f=cr.point(3596,909)
        line,source=nav.alternate(f,m,[3623,910],bearings(self.at,m,h),[])
        self.assertEqual(source,'WG0402')
        self.assertEqual(line[-1],m)
        self.assertLess(min(p.x for p in line),m.x-30)
        self.assertEqual(nav.alternate(f,m,None,[],[]),([],''))
        self.assertEqual(nav.alternate(f,m,[3623,910],[],[{'x':m.x,'y':m.y}]),([],''))
    def test_avoid_gate(self):
        m=self.at.db['FC0409']
        h=terrain(self.at,m)
        self.assertEqual(pending_gate(h,{}),'EG0401')
        self.assertGreater(sort_penalty(self.at,m,{}),sort_penalty(self.at,m,{'EG0401':'已确认'}))
        with self.assertRaisesRegex(cr.Blocked,'EG0401'):
            cr.retry_entrance(self.c,self.at,m,cr.point(m.x,m.y),{'terrain':h})
        self.c.walk.assert_not_called()
    def test_alternative_bound(self):
        d={'terrain':terrain(self.at,self.m),'approach':[3623,910],'target_reroutes':1,'reroutes':1}
        f=cr.point(3596,909)
        with patch.object(cr,'exploring',return_value=True),patch.object(cr,'words',return_value=[]),patch.object(cr,'position',return_value=f),patch.object(cr,'follow',return_value=f) as move:
            cr.retry_entrance(self.c,self.at,self.m,f,d)
            self.assertEqual(d['reroutes'],2)
            self.assertEqual(d['alternate'],'WG0402')
            with self.assertRaises(cr.Blocked):cr.retry_entrance(self.c,self.at,self.m,f,d)
            move.assert_called_once()
        self.c.tap.assert_not_called()
    def test_alternative_refuses_dialog(self):
        d={'terrain':terrain(self.at,self.m),'approach':[3623,910]}
        f=cr.point(3596,909)
        with patch.object(cr,'exploring',return_value=True),patch.object(cr,'words',return_value=[Word('交谈',992,578)]):
            with self.assertRaises(cr.Blocked):cr.retry_entrance(self.c,self.at,self.m,f,d)
        self.c.walk.assert_not_called()
        self.c.tap.assert_not_called()
    def test_encounter_during_approach(self):
        with patch.object(cr,'exploring',return_value=False),patch.object(cr,'hud',return_value=True),patch.object(cr,'combat') as attack:
            with self.assertRaisesRegex(Stop,'遇敌'):cr.position(self.c,walk_only=True)
            attack.assert_not_called()
        self.c.tap.assert_not_called()
    def test_out_of_range(self):
        with patch.object(cr,'position',return_value=cr.point(30,81)):
            with self.assertRaisesRegex(Stop,'720'):cr.approach_puzzle(self.c,self.at,self.at.db['EG0401'],'walk')
        self.c.walk.assert_not_called()
        self.assertFalse(progress())
    def test_puzzle_resume(self):
        m=self.at.db['CL0401']
        f=cr.point(3287,615)
        with patch.object(cr,'position',return_value=f),patch.object(cr,'travel',side_effect=Stop('F9')):
            with self.assertRaisesRegex(Stop,'F9'):cr.approach_puzzle(self.c,self.at,m,'old')
        self.assertFalse(progress())
        d=json.loads((self.folder/'机关寻路.json').read_text('utf8'))
        self.assertEqual(d['phase'],'寻路')
        d['target_reroutes']=1
        write_json(self.folder/'机关寻路.json',d)
        with patch.object(cr,'position',return_value=f),patch.object(cr,'travel',return_value=cr.point(m.x,m.y)) as t:
            cr.approach_puzzle(self.c,self.at,m,'new')
            self.assertEqual(t.call_args.args[3]['target_reroutes'],1)
            self.assertEqual(t.call_args.args[3]['ticket'],'new')
    def test_rehearsal(self):
        # Use measured coordinates and camera orientation. Model a flat obstacle-free floor only.
        from atlas_cv import Fix
        m=self.at.db['CL0401']
        here=Fix(3287.26,615.25,-119.32,1.37,23,.34)
        def walk(key,seconds):
            nonlocal here
            i=['D','SD','S','SA','A','WA','W','WD'].index(key)
            a=i*math.pi/4+math.radians(here.angle)
            here=Fix(here.x+18*seconds*math.cos(a),here.y+18*seconds*math.sin(a),here.angle,1.37,23,.34)
        self.c.walk.side_effect=walk
        write_json(cr.STATE,{'pending':'example'})
        with patch.object(cr,'position',side_effect=lambda *a,**k:here):
            cr.approach_puzzle(self.c,self.at,m,'rehearsal')
        self.assertEqual(json.loads(cr.STATE.read_text('utf8')),{'pending':'example'})
        self.assertGreater(self.c.walk.call_count,5)
        self.c.tap.assert_not_called()
        self.c.button.assert_not_called()
        self.assertEqual(progress(),{'CL0401':'到附近'})
        self.assertLess(here.distance(m),6)

    def test_alternative_restart(self):
        f=cr.point(3596,909)
        r=dict(target=self.m.id,remaining_side=[[3564,908],[3552,926],[3580,900],[3593,910]])
        with patch.object(cr,'itinerary') as plan,patch.object(cr,'follow',return_value=f) as walk:
            cr.travel(self.c,self.m,f,r)
            plan.assert_not_called()
            self.assertEqual(walk.call_args.args[-1][0],cr.point(3564,908))
            self.assertFalse(cr.continuing_side(r,cr.point(3500,750),self.m,[]))
            self.assertFalse(cr.continuing_side(r,f,self.m,[dict(x=3564,y=908)]))
            self.assertFalse(cr.continuing_side(r,f,self.at.db['BC0412'],[]))
            r['remaining_side']=[[-50,900],[3593,910]]
            self.assertFalse(cr.continuing_side(r,f,self.m,[]))
    def test_puzzle_ui(self):
        import atlas_ui as ui
        r=ui.tk.Tk()
        r.withdraw()
        try:
            with patch('atlas_ui.messagebox.showinfo') as show,patch('atlas_ui.launch') as launch:
                a=ui.App(r)
                a.selected=self.at.db['SF0607']
                a.guide()
                self.assertIn('0004',show.call_args.args[1])
                launch.assert_not_called()
                a.selected=self.at.db['EG1203']
                with self.assertRaises(Stop):a.run('puzzle')
                a.selected=self.at.db['CL0401']
                a.path=[]
                with patch.object(a,'poll'):a.run('puzzle')
                launch.assert_called_once_with('puzzle','CL0401',[])
        finally:r.destroy()

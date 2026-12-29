"""Exercise routes, in-game riddle lookup and dry-run permissions without sending inputs."""
import json,math,threading
from test_map_fixture import MapCase
from unittest.mock import patch,MagicMock
from atlas_store import mark,progress,write_json,SIMPLE
from atlas_guide import details,explain,is_puzzle,terrain,pending_gate,bearings,sort_penalty
from client import Stop
from vision import Word
from silver_api import prepare,process
import chest_run as cr
import chest_routes as nav

class PuzzleTests(MapCase):
    def setUp(self):
        super().setUp()
        self.m=self.at.db['BX0103']
        self.c=MagicMock()
    def preview(self,k):
        return process(self.at,'Puzzle',{'id':k},threading.Event(),False,None)
    def test_coverage(self):
        data=[details(self.at,p,{}) for p in self.at.db.values() if is_puzzle(p)]
        self.assertEqual(len(data),7)
        self.assertEqual(sum(d['can_walk'] for d in data),6)
        self.assertEqual(sum(d['can_try_liquid'] for d in data),2)
        self.assertEqual(sum(bool(d['code']) for d in data),1)
        self.assertEqual(sum(d['method']=='撬锁提示' for d in data),1)
        self.assertFalse(any(d['auto_solve'] for d in data))
    def test_reference_vs_proximity(self):
        door=self.preview('GT0002')['puzzle']
        self.assertFalse(door['can_walk'])
        self.assertEqual(door['references'],['BX0201'])
        near=self.preview('GT0001')['puzzle']
        self.assertIn('BX0104',near['nearby_chests'])
        self.assertFalse(near['references'])
        self.assertIn('关联未确认',explain(self.at,self.at.db['BX0104'],{}))
    def test_code_never_guessed(self):
        with patch('silver_api.launch') as go,patch('urllib.request.urlopen') as network:
            self.assertEqual(self.preview('LK0001')['puzzle']['code'],'0027')
            self.assertIsNone(self.preview('LK0002')['puzzle']['code'])
            self.assertIsNone(self.preview('LK0003')['puzzle']['code'])
            self.assertTrue(self.preview('LK0001')['preview'])
            go.assert_not_called()
            network.assert_not_called()
    def test_validation(self):
        for value in ['BX0101','../LK0001',False,None,{},'ZZ0000']:
            with self.assertRaises(ValueError):self.preview(value)
        with self.assertRaises(ValueError):prepare(self.at,'Puzzle',dict(id='GT0002',commit=True))
        with self.assertRaises(ValueError):prepare(self.at,'Puzzle',dict(id='LK0001',solve=True))
        with self.assertRaises(PermissionError):process(self.at,'Puzzle',dict(id='LK0001',commit=True),threading.Event(),False,None)
        for state in ('已确认','操作待定','待核验'):
            mark('GT0001',state)
            res=self.preview('GT0001')['puzzle']
            self.assertFalse(res['can_walk'] or res['can_try_liquid'])
            with self.assertRaises(ValueError):prepare(self.at,'Puzzle',dict(id='GT0001',commit=True))
    def test_preview_reverse_stairs(self):
        write_json(self.world/'上次定位.json',{'x':3287.26,'y':615.25,'at':1})
        with patch('silver_api.launch') as launch:
            line=self.preview('CU0001')['route']['waypoints']
            self.assertIn([3304,739],line)
            self.assertLess(line.index([3304,739]),line.index([3328,741]))
            self.assertEqual(line[-1],[3456,640])
            launch.assert_not_called()
        write_json(self.world/'上次定位.json',{'x':0,'y':0})
        self.assertFalse(self.preview('CU0001')['route']['waypoints'])
    def test_no_cross_floor(self):
        h=terrain(self.at,self.at.db['GT0002'])
        self.assertEqual(h['similar_heights'],[])
        for p in self.at.db.values():
            if p.walkable and p.item in SIMPLE:
                h=terrain(self.at,p)
                self.assertTrue(all(self.at.db[i].floor==p.floor and abs(d)<=180 for i,d in h['similar_heights']))
    def test_entrance_from_west(self):
        m=self.m
        h=terrain(self.at,m)
        self.assertIn(['WH0101',-1],h['similar_heights'])
        self.assertIn(['UP0101',495],h['other_heights'])
        f=cr.point(403,349)
        line,source=nav.alternate(f,m,[431,350],bearings(self.at,m,h),[])
        self.assertEqual(source,'WH0101')
        self.assertEqual(line[-1],m)
        self.assertLess(min(p.x for p in line),m.x-30)
        self.assertEqual(nav.alternate(f,m,None,[],[]),([],''))
        self.assertEqual(nav.alternate(f,m,[431,350],[],[{'x':m.x,'y':m.y}]),([],''))
    def test_avoid_gate(self):
        m=self.at.db['BX0104']
        h=terrain(self.at,m)
        self.assertEqual(pending_gate(h,{}),'GT0001')
        self.assertGreater(sort_penalty(self.at,m,{}),sort_penalty(self.at,m,{'GT0001':'已确认'}))
        with self.assertRaisesRegex(cr.Blocked,'GT0001'):
            cr.retry_entrance(self.c,self.at,m,cr.point(m.x,m.y),{'terrain':h})
        self.c.walk.assert_not_called()
    def test_alternative_bound(self):
        d={'terrain':terrain(self.at,self.m),'approach':[431,350],'target_reroutes':1,'reroutes':1}
        f=cr.point(403,349)
        with patch.object(cr,'exploring',return_value=True),patch.object(cr,'words',return_value=[]),patch.object(cr,'position',return_value=f),patch.object(cr,'follow',return_value=f) as move:
            cr.retry_entrance(self.c,self.at,self.m,f,d)
            self.assertEqual(d['reroutes'],2)
            self.assertEqual(d['alternate'],'WH0101')
            with self.assertRaises(cr.Blocked):cr.retry_entrance(self.c,self.at,self.m,f,d)
            move.assert_called_once()
        self.c.tap.assert_not_called()
    def test_alternative_refuses_dialog(self):
        d={'terrain':terrain(self.at,self.m),'approach':[431,350]}
        f=cr.point(403,349)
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
        with patch.object(cr,'position',return_value=cr.point(1800,81)):
            with self.assertRaisesRegex(Stop,'720'):cr.approach_puzzle(self.c,self.at,self.at.db['GT0001'],'walk')
        self.c.walk.assert_not_called()
        self.assertFalse(progress())
    def test_puzzle_resume(self):
        m=self.at.db['CU0001']
        f=cr.point(3287,615)
        with patch.object(cr,'position',return_value=f),patch.object(cr,'travel',side_effect=Stop('F9')):
            with self.assertRaisesRegex(Stop,'F9'):cr.approach_puzzle(self.c,self.at,m,'old')
        self.assertFalse(progress())
        d=json.loads((self.world/'机关寻路.json').read_text('utf8'))
        self.assertEqual(d['phase'],'寻路')
        d['target_reroutes']=1
        write_json(self.world/'机关寻路.json',d)
        with patch.object(cr,'position',return_value=f),patch.object(cr,'travel',return_value=cr.point(m.x,m.y)) as t:
            cr.approach_puzzle(self.c,self.at,m,'new')
            self.assertEqual(t.call_args.args[3]['target_reroutes'],1)
            self.assertEqual(t.call_args.args[3]['ticket'],'new')
    def test_rehearsal(self):
        # Use measured coordinates and camera orientation. Model a flat obstacle-free floor only.
        from atlas_cv import Fix
        m=self.at.db['CU0001']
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
        self.assertEqual(progress(),{'CU0001':'到附近'})
        self.assertLess(here.distance(m),6)

    def test_alternative_restart(self):
        f=cr.point(403,349)
        r=dict(target=self.m.id,remaining_side=[[370,348],[353,366],[388,340],[400,350]])
        with patch.object(cr,'itinerary') as plan,patch.object(cr,'follow',return_value=f) as walk:
            cr.travel(self.c,self.m,f,r)
            plan.assert_not_called()
            self.assertEqual(walk.call_args.args[-1][0],cr.point(370,348))
            self.assertFalse(cr.continuing_side(r,cr.point(270,230),self.m,[]))
            self.assertFalse(cr.continuing_side(r,f,self.m,[dict(x=370,y=348)]))
            self.assertFalse(cr.continuing_side(r,f,self.at.db['BX0102'],[]))
            r['remaining_side']=[[-50,900],[400,350]]
            self.assertFalse(cr.continuing_side(r,f,self.m,[]))
    def test_puzzle_ui(self):
        self.prepare_ui()
        import atlas_ui as ui
        r=ui.tk.Tk()
        r.withdraw()
        try:
            with patch('atlas_ui.messagebox.showinfo') as show,patch('atlas_ui.launch') as launch:
                a=ui.App(r)
                a.selected=self.at.db['LK0001']
                a.guide()
                self.assertIn('0027',show.call_args.args[1])
                launch.assert_not_called()
                a.selected=self.at.db['GT0002']
                with self.assertRaises(Stop):a.run('puzzle')
                a.selected=self.at.db['CU0001']
                a.path=[]
                with patch.object(a,'poll'):a.run('puzzle')
                launch.assert_called_once_with('puzzle','CU0001',[])
        finally:r.destroy()

"""Synthetic two-floor map. No map download, game artwork or player progress."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import numpy as np
from atlas_store import Atlas,Point,NAMES

def sample_atlas(folder):
    with patch('atlas_store.REV','unconfigured'):
        at=Atlas()
    at.available=True
    at.layers={'surface':('地面',4096,1024,folder/'surface.png'),
               'indoor':('室内',360,240,folder/'room.png')}
    def add(key,item,x,y,z=100,*,floor='surface',note='',code='',uncertain=False):
        at.db[key]=Point(key,item,NAMES[item],'测试区',x,y,z,floor,note,code,uncertain,'',0,'')
    add('BX0101','chest_white',300,205)
    add('BX0102','chest_gold',420,205)
    add('BX0103','chest_white',400,350)
    add('WH0101','explore_wallgame',344,350,99)
    add('UP0101','landmark',431,365,595)
    add('BX0104','Chest_Medium',125,125)
    add('GT0001','explore_doorlock',114,114)
    add('GT0002','explore_grid',120,135,floor='indoor',note='参看 BX0201')
    add('BX0201','chest_white',132,130,floor='indoor')
    add('SK0001','chest_sky',85,165)
    add('LK0001','chest_safe',90,250,code='0027')
    add('LK0002','chest_safe',90,310,note='需要撬锁')
    add('LK0003','chest_safe',90,395)
    add('CU0001','explore_calibrate',3456,640)
    add('UN0001','chest_white',500,225,uncertain=True)
    return at

class MapCase(TestCase):
    def setUp(self):
        self.tmp=Path(self.enterContext(TemporaryDirectory()))
        self.world=self.tmp/'maps'/'synthetic'
        self.world.mkdir(parents=True)
        self.at=sample_atlas(self.world)
        for name in ('atlas_store.DATA','silver_api.DATA','party_plan.DATA','growth.DATA'):
            self.enterContext(patch(name,self.tmp))
        for name in ('atlas_store.WORLD','silver_api.WORLD','atlas_job.WORLD','atlas_walk.DATA',
                     'chest_run.DATA','chest_routes.DATA','atlas_media.WORLD','atlas_cv.DATA'):
            self.enterContext(patch(name,self.world))
        self.enterContext(patch('atlas_cv.BASE',self.world))
        self.enterContext(patch('chest_routes.WALLS',self.world/'blocked.json'))
        self.enterContext(patch('chest_run.STATE',self.world/'宝箱巡查.json'))
        self.enterContext(patch('silver_api.STATE',self.tmp/'summary.json'))
        self.enterContext(patch('silver_api.CANCEL',self.tmp/'cancel.json'))
        self.enterContext(patch('silver_api.Atlas',return_value=self.at))
        self.enterContext(patch('chest_routes.cost_grid',return_value=np.ones((512,768),np.float32)))

    def prepare_ui(self):
        from PIL import Image
        for _,w,h,path in self.at.layers.values():
            Image.new('L',(w,h),100).save(path)
        self.enterContext(patch('atlas_ui.Atlas',return_value=self.at))
        self.enterContext(patch('atlas_ui.WORLD',self.world))
        self.enterContext(patch('atlas_ui.DATA',self.tmp))

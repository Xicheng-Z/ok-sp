"""用已构建的三维地形回放位置、暂停和出口记录，不控制游戏。"""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

from src.daily_flow.modules.terrain_data import load_terrain
from src.daily_flow.modules.terrain_journey import Journey
from src.daily_flow.modules.terrain_network import Scene
from src.daily_flow.modules.terrain_walk import Body
from src.daily_flow.modules.world_recovery import Event


def replay(area, trip: dict):
    """输入世界 XYZ，返回逐帧的状态和短线。设施仅在本次明确指定时允许。"""
    target = area.resolve(trip['goal'])
    permitted = trip.get('permitted', [])
    if target is None or not isinstance(permitted, list) or not all(type(v) is str for v in permitted):
        raise ValueError('目标站位或设施许可无效')
    journey = Journey(area, target, deadline=trip['deadline'], permitted=set(permitted))
    for frame in trip['frames']:
        now = frame['now']
        if 'event' in frame:
            step = journey.interrupt(Event[frame['event']], now)
        else:
            scene = Scene(frame['scene'], frame['revision'])
            step = journey.observe(scene, frame.get('xyz'), frame['stamp'], now, exit_id=frame.get('exit_id'))
        yield {'now': now, **asdict(step)}
        if step.state in ('arrived', 'stop'):
            break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('terrain', type=Path)
    parser.add_argument('trip', type=Path)
    args = parser.parse_args()
    trip = json.loads(args.trip.read_text('utf-8-sig'))
    scene = Scene(trip['scene'], trip['revision'])
    area = load_terrain(json.loads(args.terrain.read_text('utf-8-sig')), scene, Body(42, 175, 18))
    for frame in replay(area, trip):
        print(json.dumps(frame, ensure_ascii=False, allow_nan=False))


if __name__ == '__main__':
    main()

"""比较起步短时位移模型。输入按时间排序的独立持键段，末尾整段留出，绝不跨段配对。"""
import argparse
import json
from math import hypot, isfinite
from pathlib import Path

import numpy as np


def intervals(runs: list[dict]) -> np.ndarray:
    """每帧为按下后秒数、沿键向位移米数、横向位移米数。换键、松手或失联时必须分段。"""
    rows = []
    for run in runs:
        points = run['samples']
        if not points or any(len(p) != 3 or not all(map(isfinite, p)) or p[0] < 0 for p in points):
            raise ValueError('无效的持键观测')
        speed = 4.
        for i, ((t, x, y), (end, u, v)) in enumerate(zip(points, points[1:])):
            if end <= t:
                raise ValueError('观测时间必须递增')
            if i:
                stamp, a, b = points[i-1]
                moved = hypot(x-a, y-b)
                if .01 <= t-stamp <= .25 and moved > .055:
                    speed = .6*speed+.4*min(10., max(1., moved/(t-stamp)))
            dt = end-t
            if .04 <= t <= .30 and .02 <= dt <= .09:
                rows.append((t, x, dt, u-x, v-y, speed))
    if not rows:
        raise ValueError('缺少有效起步区间')
    return np.array(rows).T


def features(data):
    # 只有起帧和预测时间范围可作为输入，终帧位移只在训练目标和误差评估中使用。
    t, x, dt = data[:3]
    return np.column_stack(((t+dt/2)*5.-1., x/t-.35, np.ones_like(t)))


def fit(data):
    """固定种子训练四个 tanh 隐层单元，输出预测区间平均速度。三厘米以外使用线性损失。"""
    inputs = features(data)
    dt, target = data[2:4]
    hidden = np.random.default_rng(137).normal(0., .3, (3, 4))
    output = np.full(4, .4)
    bias = .9
    for _ in range(1000):
        values = np.tanh(inputs @ hidden)
        error = (values @ output+bias)*dt-target
        grad = np.clip(error, -.03, .03)*dt*400/len(target)
        hidden -= .03*(inputs.T @ ((grad[:, None]*output)*(1-values*values))+.002*hidden)
        output -= .03*(values.T @ grad+.002*output)
        bias -= .03*grad.sum()
    return hidden, output, float(bias)


def compare(train: list[dict], test: list[dict]) -> dict:
    """评估条件为已知预测时长。输出二维位置误差，不能用于推断到站率。"""
    data = intervals(train)
    held = intervals(test)
    hidden, output, bias = fit(data)
    linear = np.linalg.lstsq(features(data)[:, [0, 2]]*data[2][:, None], data[3], rcond=None)[0]
    t, _, dt, along, side, initial = held
    inputs = features(held)
    predictions = {
        'previous': initial,
        'acceleration': 7.8*(t+dt/2-.075),
        'linear': inputs[:, [0, 2]] @ linear,
        'mlp': np.tanh(inputs @ hidden) @ output+bias,
    }
    metrics = {}
    for name, speed in predictions.items():
        errors = 100*np.hypot(np.maximum(0., speed)*dt-along, side)
        metrics[name] = dict(mean_cm=float(errors.mean()), p95_cm=float(np.percentile(errors, 95)),
                             max_cm=float(errors.max()))
    return dict(train_runs=len(train), test_runs=len(test), train_pairs=data.shape[1], test_pairs=held.shape[1],
                metrics=metrics, mlp=dict(hidden=hidden.tolist(), output=output.tolist(), bias=bias))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('traces', type=Path, help='JSON 数组，每段 samples 为 [秒数, 纵向米, 横向米] 序列')
    parser.add_argument('--holdout', type=int, required=True, help='末尾保留的完整持键段数')
    args = parser.parse_args()
    runs = json.loads(args.traces.read_text(encoding='utf8'))
    if not 0 < args.holdout < len(runs):
        parser.error('训练和验证至少各需一段')
    print(json.dumps(compare(runs[:-args.holdout], runs[-args.holdout:]), allow_nan=False))


if __name__ == '__main__':
    main()

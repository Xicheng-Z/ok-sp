"""窗口与离线截图共用 OK FeatureSet 及同帧状态判断。"""
from dataclasses import replace
from pathlib import Path

import cv2
from ok.feature.FeatureSet import FeatureSet, TemplateFormatError

from src.rewards import EXTRA
from src.mail import MAIL_REGIONS
from src.daily import CARD_MARKS, GIFT_MARKS, TITLES, Word, observe

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / 'assets' / 'templates'
LABELS = {**TITLES, **EXTRA, 'sp_points': '卡片 · 足迹', **{k: '卡片 · ' + v for k, v in CARD_MARKS.items()},
          **{k: '礼盒 · ' + v for k, v in GIFT_MARKS.items()}, 'sp_income_ready': '地产 · 当前可领取'}
REGIONS = {**dict.fromkeys(EXTRA, (0, 0, 1, 1)),
           **MAIL_REGIONS,
           **dict.fromkeys(TITLES, (0, 0, .24, .14)),
           **dict.fromkeys((*CARD_MARKS, 'sp_points'), (.245, .12, .895, .96)),
           **dict.fromkeys(GIFT_MARKS, (.12, .26, .22, .9)),
           'sp_income_ready': (0, .10, .30, .255)}


def offline_features():
    return FeatureSet(False, str(ROOT / 'assets/features.json'), 0, 0, template_folder=str(FOLDER))


def analyze(frame, features, read):
    height, width = frame.shape[:2]
    hits, marks, diagnostics = set(), [], []
    issue = ''
    try:
        if features and features.check_size(frame):
            for key, (x, y, right, bottom) in REGIONS.items():
                feature = features.get_feature_by_name(frame, key)
                if feature is None:
                    continue
                template = feature.mat
                if (template.shape[0] > (bottom-y)*height or template.shape[1] > (right-x)*width
                        or max(s[0] for s in cv2.meanStdDev(template)[1]) < 5):
                    raise ValueError('模板过大或缺乏纹理')
                found = features.find_feature(frame, key, threshold=.92, x=x, y=y, to_x=right,
                                              to_y=bottom, limit=1 if key in TITLES else 16)
                diagnostics.append(f'{LABELS[key]} · {len(found)} 处')
                for b in found:
                    if key in TITLES:
                        hits.add(TITLES[key])
                    else:
                        marks.append(Word(key, (b.x + b.width/2) / width, (b.y + b.height/2) / height))
                    diagnostics.append(f'  {b.confidence:.3f}   ({b.x}, {b.y})')
    except (TemplateFormatError, ValueError, OSError, cv2.error):
        hits.clear()
        marks.clear()
        issue = '本地模板无效，本帧仅使用 OCR。请检查裁图、文件名和尺寸。'
        diagnostics = [issue]
    boxes = list(read(frame) or ())
    from src.training import refine_target_prices
    boxes = refine_target_prices(frame, boxes, read)
    result = observe(boxes, width, height, hits, marks)
    if issue:
        result = replace(result, note=issue + result.note)
    return result, boxes, diagnostics

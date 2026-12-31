"""经典模式视觉光效预警 + 音画融合检测器。

在经典模式下，游戏不会在屏幕中央弹出「右键·化解 / Shift·闪避」文字提示，
而是通过敌人攻击瞬间的金光（可化解）/ 红光（不可化解需闪避）闪光特效和提示音给出预警。

本模块遵循纯视觉/音频分析边界，不发送任何输入：
1. VisualFlashDetector：在战斗交锋区检测短时突增的高亮金光核（化解）和鲜红光核（闪避），
   通过帧间基线抑制场景常驻光源和持续火焰，避免误触。
2. ClassicAlertDetector：把 SoundAlertListener（进程音频）与 VisualFlashDetector（画面光效）
   按策略融合，输出 (parry, dodge, source)。
"""
from __future__ import annotations

from dataclasses import dataclass
from time import monotonic

import cv2
import numpy as np

from src.daily_flow.sound_alert import SoundAlertListener

# 1920x1080 标准画面下的十字预警光束扫描区（避开顶部血条和底部技能/轮盘 HUD）
COMBAT_ROI = (0, 80, 1920, 760)

# 融合策略
STRATEGY_AUTO = 'auto'      # 十字光束视觉 + 进程音频融合（任一高置信触发）
STRATEGY_VISUAL = 'visual'  # 仅视觉十字光束预警
STRATEGY_SOUND = 'sound'    # 仅进程音频预警
STRATEGY_BOTH = 'both'      # 音画在时间窗内交叉确认才触发

STRATEGIES = (STRATEGY_AUTO, STRATEGY_VISUAL, STRATEGY_SOUND, STRATEGY_BOTH)


@dataclass(frozen=True)
class AlertReading:
    parry: bool = False
    dodge: bool = False
    source: str = ''
    gold_ratio: float = 0.0
    red_ratio: float = 0.0
    sound_score: float = 0.0


class VisualFlashDetector:
    """经典模式十字星芒预警光束检测器（实机 4K/1080p 录屏校准）。

    《白银之城》经典模式下，敌人可化解/需闪避攻击会放出横贯全屏的十字光束：
    - 化解（右键）：金色十字星芒（高亮金白水平贯通光束 + 垂直光束），普通刀光不具全宽水平贯通特征。
    - 闪避（Shift）：猩红十字星芒（高亮红水平贯通光束 + 垂直光束）。

    采用 1/4 下采样（480×170），同时检查水平最大覆盖率、垂直最大覆盖率
    及整区面积上限（排除整屏泛红/闪白的大招或过场滤镜）。
    """

    def __init__(
        self,
        *,
        roi: tuple[int, int, int, int] = COMBAT_ROI,
        gold_row_min: float = 0.36,
        gold_sharp_min: float = 0.26,
        gold_col_min: float = 0.28,
        red_row_min: float = 0.45,
        red_sharp_min: float = 0.30,
        red_col_min: float = 0.32,
        max_area_ratio: float = 0.22,
        cooldown: float = 0.55,
    ):
        self.roi = roi
        self.gold_row_min = gold_row_min
        self.gold_sharp_min = gold_sharp_min
        self.gold_col_min = gold_col_min
        self.red_row_min = red_row_min
        self.red_sharp_min = red_sharp_min
        self.red_col_min = red_col_min
        self.max_area_ratio = max_area_ratio
        self.cooldown = cooldown
        self.reset()

    def reset(self) -> None:
        self._last_fire = {'parry': -1e9, 'dodge': -1e9}

    @staticmethod
    def _beam_stats(mask: np.ndarray) -> tuple[float, float, float, float]:
        """计算 (最大水平行覆盖, 水平行锐利度 peak-bg, 最大垂直列覆盖, 总面积占比)。"""
        row_cov = cv2.reduce(mask, 1, cv2.REDUCE_SUM, dtype=cv2.CV_32S).ravel() / (255 * mask.shape[1])
        best_y = int(np.argmax(row_cov))
        peak = float(row_cov[best_y])
        bands = []
        if best_y - 14 >= 0:
            bands.append(row_cov[max(0, best_y - 20):best_y - 10])
        if best_y + 14 < row_cov.shape[0]:
            bands.append(row_cov[best_y + 10:min(row_cov.shape[0], best_y + 20)])
        bg = float(np.concatenate(bands).mean()) if bands else 0.0
        sharp = peak - bg
        col_peak = float(cv2.reduce(mask, 0, cv2.REDUCE_SUM, dtype=cv2.CV_32S).max()) / (255 * mask.shape[0])
        area = float(row_cov.mean())
        return peak, sharp, col_peak, area

    _gold_green = (np.arange(256) * 72 // 100).astype(np.uint8)

    def _extract_beam_metrics(self, sample: np.ndarray) -> tuple[float, float, float, float, float, float, float, float, bool]:
        b, g, r = cv2.split(sample)
        warmth = cv2.subtract(r, b)

        # 金色十字光束像素（实机校准：高亮金白核心，过滤普通橙红火焰）
        gold_mask = cv2.min(cv2.compare(g, 175, cv2.CMP_GE), cv2.compare(r, 210, cv2.CMP_GE))
        cv2.bitwise_and(gold_mask, cv2.compare(warmth, 30, cv2.CMP_GE), dst=gold_mask)
        cv2.bitwise_and(gold_mask, cv2.compare(g, cv2.LUT(r, self._gold_green), cv2.CMP_GE), dst=gold_mask)
        # 猩红十字光束像素（实机校准：高亮猩红水平光束）
        red_mask = cv2.min(cv2.compare(g, 150, cv2.CMP_LE), cv2.compare(r, 190, cv2.CMP_GE))
        cv2.bitwise_and(red_mask, cv2.compare(cv2.subtract(r, g), 80, cv2.CMP_GE), dst=red_mask)
        cv2.bitwise_and(red_mask, cv2.compare(warmth, 65, cv2.CMP_GE), dst=red_mask)

        gp, gs, gc, ga = self._beam_stats(gold_mask)
        rp, rs, rc, ra = self._beam_stats(red_mask)
        # 熔金边缘也能横贯画面，只比较峰值行里被判红的像素，避免背景干扰。
        orange = False
        if rp >= self.red_row_min:
            y = int(cv2.reduce(red_mask, 1, cv2.REDUCE_SUM, dtype=cv2.CV_32S).argmax())
            blue, green, _, _ = cv2.mean(sample[y:y+1], mask=red_mask[y:y+1])
            orange = green - blue > 40
        return gp, gs, gc, ga, rp, rs, rc, ra, orange

    @staticmethod
    def _red_arm(sample: np.ndarray) -> bool:
        # 红星横臂与熔金重叠时，竖臂仍偏粉，蓝通道比左右两侧亮。
        if sample.shape[1] <= 8:
            return False
        b, g, r = cv2.split(sample)
        ridge = cv2.subtract(b[:, 4:-4], cv2.max(b[:, :-8], b[:, 8:]))
        pink = cv2.compare(cv2.subtract(g, b), 40, cv2.CMP_LE)
        cv2.bitwise_and(pink, cv2.compare(cv2.subtract(r, g), 25, cv2.CMP_GE), dst=pink)
        cv2.bitwise_and(pink, cv2.inRange(sample, (80, 0, 190), (255, 255, 255)), dst=pink)
        arm = cv2.bitwise_and(pink[:, 4:-4], cv2.compare(ridge, 22, cv2.CMP_GE))
        return cv2.reduce(arm, 0, cv2.REDUCE_SUM, dtype=cv2.CV_32S).max() >= 255 * len(b) * .45

    @staticmethod
    def _paired_red(sample: np.ndarray) -> bool:
        """远处并排的两颗红星只有短光臂，分别找两处横竖红光的交点。"""
        red = cv2.extractChannel(sample, 2)
        rows = cv2.subtract(red[4:-4], cv2.max(red[:-8], red[8:]))
        cols = cv2.subtract(red[:, 4:-4], cv2.max(red[:, :-8], red[:, 8:]))
        score = cv2.min(cv2.blur(rows, (81, 1))[:, 4:-4], cv2.blur(cols, (1, 61))[4:-4])
        _, peak, _, (x, y) = cv2.minMaxLoc(score)
        if peak < 41:
            return False
        score[max(0, y-10):y+11, max(0, x-10):x+11] = 0
        _, second, _, (u, v) = cv2.minMaxLoc(score)
        if second < 36 or not 11 <= abs(x-u) <= 60 or abs(y-v) > 14:
            return False
        for i, j in ((x, y), (u, v)):
            b, g, r = sample[j:j+9, i:i+9].astype(np.int16).T
            if ((r >= 195) & (r-g >= 40) & (b >= g) & (b >= 95)).mean() < .18:
                return False
        return True

    @staticmethod
    def _local_cross(sample: np.ndarray) -> str:
        """远处的短星和熔金边上的星，整行亮度常被血条或火圈盖过。"""
        if sample.shape != (170, 480, 3):
            return ''
        blue = cv2.extractChannel(sample, 0)
        rows = cv2.subtract(blue[4:-4], cv2.max(blue[:-8], blue[8:]))
        cols = cv2.subtract(blue[:, 4:-4], cv2.max(blue[:, :-8], blue[:, 8:]))
        # 两条细光臂必须在同一点都明显亮于两侧，避开顶部血条和边缘反射。
        score = cv2.min(cv2.blur(rows, (101, 1))[:, 4:-4], cv2.blur(cols, (1, 71))[4:-4])
        _, peak, _, (x, y) = cv2.minMaxLoc(score[8:-4, 35:-35])
        if peak < 34:
            return ''
        x, y = x+39, y+12
        if cv2.mean(sample[y-4:y+5, x-4:x+5])[2] < 210:
            return ''
        # 技能演出、火环和立柱也会交叉，但常有一侧没有窄光臂。
        arms = (rows[y-4, max(0, x-65):x], rows[y-4, x:x+65],
                cols[max(0, y-45):y, x-4], cols[y:y+45, x-4])
        if any(np.count_nonzero(arm > 22) < 22 for arm in arms):
            return ''
        # 数字可能遮住中心，沿两臂分别核对颜色，不能只看一个亮点。
        def colors(line):
            b, g, r = line.astype(np.int16).T
            gold = (r > 195) & (g > 155) & (g-b > 12) & (b > 70) & (r >= g)
            pink = (r > 182) & (r-g > 32) & (b > g-10) & (b > 78)
            return gold.sum(), pink.sum()

        gh, rh = colors(sample[y, max(0, x-70):x+71])
        gv, rv = colors(sample[max(0, y-50):y+51, x])
        if gh >= 50 and gv >= 45 and rh + rv < 20:
            return 'parry'
        # 熔金上的红星横臂会发白，此时要求竖臂有更长的粉色光晕。
        if (rh >= 40 and rv >= 30 and gh + gv < 35) or (rv >= 55 and gv < 25 and peak >= 55):
            return 'dodge'
        return ''

    @staticmethod
    def _cross_kind(sample: np.ndarray) -> str:
        """淬火时背景本身就是红色。只在比两侧都亮的细线内比较颜色。"""
        if min(sample.shape[:2]) < 16:
            return ''
        gray = cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY)
        rows = cv2.subtract(gray[4:-4], cv2.max(gray[:-8], gray[8:]))
        y = int(cv2.reduce(rows, 1, cv2.REDUCE_SUM, dtype=cv2.CV_32S).argmax())
        ridge = rows[y] >= 22
        if rows[y].mean() < 24 or ridge.mean() < .30:
            return ''
        cols = cv2.subtract(gray[:, 4:-4], cv2.max(gray[:, :-8], gray[:, 8:]))
        x = int(cv2.reduce(cols, 0, cv2.REDUCE_SUM, dtype=cv2.CV_32S).argmax())
        if cols[:, x].mean() < 22 or (cols[:, x] >= 22).mean() < .23:
            return ''
        # 排除两条互不相交的刀光、场景立柱和演出白星。
        if gray[y+4, x+4] < 175:
            return ''
        # 淬火中红星的中心会过曝成金白色，窄线两侧仍保留连续的粉红光晕。
        halo = sample[y+2:y+7].astype(np.int16)
        blue, green, red = halo[:, :, 0], halo[:, :, 1], halo[:, :, 2]
        pink = (red > 195) & (red-green > 25) & (blue > green) & (blue > 80)
        if pink.mean(axis=1).max() >= .30:
            return 'dodge'
        b, g, r = sample[y+4, ridge].astype(np.int16).T
        red = ((r-g > 36) & (g-b < 12) & (r > 155)).mean()
        gold = ((g-b >= 12) & (r >= g) & (g >= 105) & (r-g < 80)).mean()
        # 地面火环扫过场景立柱也能形成十字，但竖臂是暗橙色，没有金白光芯。
        if gold >= .32 and gold > 2 * red and sample[cols[:, x] >= 22, x+4, 0].mean() >= 110:
            return 'parry'
        if red >= .32 and red > 2 * gold:
            return 'dodge'
        return ''

    @staticmethod
    def _floor_cross(sample):
        """金色地板上红绿通道接近饱和，蓝通道仍能分出十字的两条窄光臂。"""
        if sample.shape != (170, 480, 3):
            return ''
        floor = cv2.inRange(sample[96:], (0, 100, 210), (120, 211, 255))
        if cv2.countNonZero(floor) < floor.size * .55:
            return ''
        blue = cv2.extractChannel(sample, 0)
        rows = cv2.subtract(blue[4:-4], cv2.max(blue[:-8], blue[8:]))
        y = int(cv2.reduce(rows, 1, cv2.REDUCE_SUM, dtype=cv2.CV_32S).argmax())
        if rows[y].mean() < 40 or (rows[y] >= 22).mean() < .35:
            return ''
        cols = cv2.subtract(blue[:, 4:-4], cv2.max(blue[:, :-8], blue[:, 8:]))
        x = int(cv2.reduce(cols, 0, cv2.REDUCE_SUM, dtype=cv2.CV_32S).argmax())
        if cols[:, x].mean() < 40 or (cols[:, x] >= 22).mean() < .45:
            return ''
        # 伤害数字可能挡住交点。沿竖臂两侧看光晕，红星的白芯外仍是红色。
        x, y = x+4, y+4
        if sample[y-4:y+5, x-4:x+5, 2].max() < 230:
            return ''
        b, g, r = sample[:, [x-2, x+2]].mean(axis=(0, 1))
        if r-g > 95 and g-b < 32:
            return 'dodge'
        if g-b >= 35 and r >= g and g >= 135 and r-g < 80:
            return 'parry'
        return ''

    def observe(self, frame: np.ndarray, now: float | None = None) -> AlertReading:
        if frame is None or frame.ndim < 3 or frame.shape[0] < self.roi[3] or frame.shape[1] < self.roi[2]:
            return AlertReading()
        stamp = monotonic() if now is None else now
        left, top, right, bottom = self.roi
        # 隔点采样会跳过窄光束，两个判据共用同一张区域平均图。
        size = ((right-left+3)//4, (bottom-top+3)//4)
        crop = frame[top:bottom, left:right, :3]
        # 整倍数时两次半尺寸线性缩放分别平均 2×2，避开通用面积插值的开销。
        if crop.shape[:2] == (size[1]*4, size[0]*4):
            sample = cv2.resize(cv2.resize(crop, (size[0]*2, size[1]*2)), size)
        else:
            sample = cv2.resize(crop, size, interpolation=cv2.INTER_AREA)
        return self._observe_sample(sample, stamp)

    def observe_region(self, sample: np.ndarray, now: float) -> AlertReading:
        """直接读取标准战斗区的面积平均图，不拼整帧、不再缩放。"""
        if (self.roi != COMBAT_ROI or not isinstance(sample, np.ndarray)
                or sample.shape != (170, 480, 3) or sample.dtype != np.uint8):
            return AlertReading()
        return self._observe_sample(sample, now)

    def _observe_sample(self, sample: np.ndarray, stamp: float) -> AlertReading:
        gold_row, gold_sharp, gold_col, gold_area, red_row, red_sharp, red_col, red_area, orange = (
            self._extract_beam_metrics(sample)
        )

        gold_beam = (
            gold_row >= self.gold_row_min
            and gold_sharp >= self.gold_sharp_min
            and gold_col >= self.gold_col_min
            and gold_area <= self.max_area_ratio
            and gold_row >= red_row * 1.5
        )
        red_beam = (
            red_row >= self.red_row_min
            and red_sharp >= self.red_sharp_min
            and red_col >= self.red_col_min
            and red_area <= self.max_area_ratio
            and red_row >= gold_row * 1.5
        )

        if gold_beam or red_beam:
            # 火圈和演出也能铺满一行，但亮带上下两侧不会同时快速变暗。
            gray = cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY)
            if len(gray) > 16:
                ridge = cv2.subtract(gray[8:-8], cv2.max(gray[:-16], gray[16:]))
                if ridge.mean(axis=1).max() < 14:
                    gold_beam = red_beam = False
        if not (gold_beam or red_beam):
            cross = self._cross_kind(sample) or self._floor_cross(sample)
            if not cross and min(sample.shape[:2]) >= 81 and self._paired_red(sample):
                cross = 'dodge'
            gold_beam, red_beam = cross == 'parry', cross == 'dodge'
        elif red_beam and orange:
            red_beam = self._red_arm(sample)

        # 只补查有竖臂和尖峰的漏报。大片红底上看白芯的金色候选，避免逐帧重扫熔金。
        short_gold = gold_col >= .35 and gold_sharp >= .05
        short_red = red_col >= .35 and red_sharp >= .09 and red_area < .10
        if not (gold_beam or red_beam) and (short_gold or short_red):
            cross = self._local_cross(sample)
            gold_beam, red_beam = cross == 'parry', cross == 'dodge'

        parry = False
        dodge = False
        source = ''
        if gold_beam and stamp - self._last_fire['parry'] >= self.cooldown:
            self._last_fire['parry'] = stamp
            parry = True
            source = 'visual_gold_beam'
        elif red_beam and stamp - self._last_fire['dodge'] >= self.cooldown:
            self._last_fire['dodge'] = stamp
            dodge = True
            source = 'visual_red_beam'

        return AlertReading(
            parry=parry,
            dodge=dodge,
            source=source,
            gold_ratio=gold_row,
            red_ratio=red_row,
        )


class ClassicAlertDetector:
    """音画融合的经典模式化解/闪避预警检测器。"""

    def __init__(
        self,
        *,
        strategy: str = STRATEGY_AUTO,
        visual: VisualFlashDetector | None = None,
        sound: SoundAlertListener | None = None,
        cross_window: float = 0.22,
    ):
        if strategy not in STRATEGIES:
            raise ValueError(f'不支持的预警融合策略: {strategy}')
        self.strategy = strategy
        self.visual = visual or VisualFlashDetector()
        self.sound = sound or SoundAlertListener()
        self.cross_window = cross_window
        self._last_visual: tuple[str, float] | None = None
        self._last_emit: dict[str, float] = {'parry': -1e9, 'dodge': -1e9}

    def reset(self) -> None:
        self.sound.reset()
        self.visual.reset()
        self._last_visual = None
        self._last_emit = {'parry': -1e9, 'dodge': -1e9}
    def start(self, pid: int = 0) -> None:
        self.reset()
        if self.strategy != STRATEGY_VISUAL and pid > 0:
            self.sound.start(pid)

    def stop(self) -> None:
        self.sound.stop()
        self.reset()

    def _emit_once(self, kind: str, stamp: float, reading: AlertReading) -> AlertReading:
        if stamp - self._last_emit[kind] < self.visual.cooldown:
            return AlertReading(gold_ratio=reading.gold_ratio, red_ratio=reading.red_ratio)
        self._last_emit[kind] = stamp
        return reading

    def observe(self, frame: np.ndarray, now: float | None = None) -> AlertReading:
        stamp = monotonic() if now is None else now
        use_visual = self.strategy in (STRATEGY_AUTO, STRATEGY_VISUAL, STRATEGY_BOTH)
        use_sound = self.strategy in (STRATEGY_AUTO, STRATEGY_SOUND, STRATEGY_BOTH)

        vis = self.visual.observe(frame, stamp) if use_visual else AlertReading()
        if vis.parry:
            self._last_visual = ('parry', stamp)
        elif vis.dodge:
            self._last_visual = ('dodge', stamp)

        snd = self.sound.poll(stamp, max_age=self.cross_window, consume=self.strategy != STRATEGY_BOTH) if use_sound else None

        if self.strategy == STRATEGY_VISUAL:
            return vis

        if self.strategy == STRATEGY_SOUND:
            if snd is None:
                return AlertReading()
            return AlertReading(
                parry=snd.kind == 'parry',
                dodge=snd.kind == 'dodge',
                source=f'sound:{snd.template}',
                sound_score=snd.score,
            )

        if self.strategy == STRATEGY_BOTH:
            if snd is not None and self._last_visual is not None:
                v_kind, v_at = self._last_visual
                if (v_kind == snd.kind and 0 <= stamp - v_at <= self.cross_window
                        and abs(snd.at - v_at) <= self.cross_window):
                    self.sound.clear(snd)
                    self._last_visual = None
                    return AlertReading(
                        parry=snd.kind == 'parry',
                        dodge=snd.kind == 'dodge',
                        source=f'both:{snd.template}',
                        gold_ratio=vis.gold_ratio,
                        red_ratio=vis.red_ratio,
                        sound_score=snd.score,
                    )
            return AlertReading(gold_ratio=vis.gold_ratio, red_ratio=vis.red_ratio)

        # STRATEGY_AUTO：有音效命中或视觉十字光束即触发，同类型冷却内跨来源去重
        if snd is not None:
            return self._emit_once(
                snd.kind,
                stamp,
                AlertReading(
                    parry=snd.kind == 'parry',
                    dodge=snd.kind == 'dodge',
                    source=f'sound:{snd.template}',
                    gold_ratio=vis.gold_ratio,
                    red_ratio=vis.red_ratio,
                    sound_score=snd.score,
                ),
            )
        if vis.parry:
            return self._emit_once('parry', stamp, vis)
        if vis.dodge:
            return self._emit_once('dodge', stamp, vis)
        return vis

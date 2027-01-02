"""四套外观预设的名字、数值、字体族与圆角表，以及框架控件的样式。取颜色一律用 theme.color('名字')。"""
from dataclasses import dataclass

PLAIN, BLEND = '纯色', '渐变'
STYLES = ((PLAIN, '纯色'), (BLEND, '渐变'))
PRESETS = (('纯黑', PLAIN, True), ('纯白', PLAIN, False), ('夜色渐变', BLEND, True), ('晴空渐变', BLEND, False))

TEXT_FONTS = ('Segoe UI Variable Text', 'Segoe UI', 'Microsoft YaHei UI', 'PingFang SC')
TITLE_FONTS = ('Noto Serif SC', 'Source Han Serif SC', 'Microsoft YaHei UI')
TITLE = ', '.join(f'"{name}"' for name in TITLE_FONTS)
RADII = dict(panel=30, tile=24, card=26, pill=22, window=25, dialog=26, menu=22, inset=18,
             mobile_card=21, mobile_code=18, mobile_zoom=16)


@dataclass(frozen=True)
class ThemeSpec:
    label: str
    preset: str
    dark: bool
    tokens: dict[str, str]
    backdrop: str
    sky: tuple | None
    glass: dict[str, object]
    text_fonts: tuple[str, ...]
    title_fonts: tuple[str, ...]
    radii: dict[str, int]


_NIGHT = dict(
    text='#f5f2eb', text_secondary='#c5ccdc', text_tertiary='#adb5c8', text_disabled='#8f97aa',
    link='#f0cd90', success='#9fd9b4', warning='#f0cd90', danger='#ffb0a6', accent_fixed='#e6c283',
    pill='#fbf8f1', pill_end='#e9e4d8', ink='#15181f', go='#f6dfae', go_end='#e3bd7b', on_go='#221a0c',
    live='#f0cd90', live_soft='rgba(240,205,144,40)', ok_soft='rgba(159,217,180,40)', bad_soft='rgba(244,161,150,40)',
    badge_ok='#3f9d6b', badge_none='#7d8494',
    tile='rgba(255,255,255,33)', high='rgba(255,255,255,31)', hair='rgba(255,255,255,31)', edge='rgba(255,255,255,56)',
    track='rgba(255,255,255,31)', track_on='#e6c283', knob='#fdfbf6', well='rgba(255,255,255,13)',
    control='rgba(255,255,255,26)', control_hover='rgba(255,255,255,41)', control_pressed='rgba(255,255,255,18)',
    border='rgba(255,255,255,26)', border_strong='rgba(255,255,255,41)', separator='rgba(255,255,255,26)',
    switch_off='rgba(255,255,255,92)', scrim='rgba(0,0,0,150)', shade='rgba(0,0,0,90)', pick='rgba(255,255,255,36)')
_DAY = dict(
    text='#171a24', text_secondary='#3d445a', text_tertiary='#485067', text_disabled='#666e85',
    link='#3f48b4', success='#1d6943', warning='#8a4306', danger='#a93227', accent_fixed='#4f5dc4',
    pill='#23262f', pill_end='#14161c', ink='#ffffff', go='#5a68cf', go_end='#4553b6', on_go='#ffffff',
    live='#3f48b4', live_soft='rgba(79,93,196,33)', ok_soft='rgba(52,160,104,36)', bad_soft='rgba(214,84,70,31)',
    badge_ok='#3f9d6b', badge_none='#7d8494',
    tile='rgba(40,52,100,23)', high='rgba(255,255,255,219)', hair='rgba(52,62,112,33)', edge='rgba(52,62,112,56)',
    track='rgba(40,48,90,41)', track_on='#4f5dc4', knob='#ffffff', well='rgba(255,255,255,178)',
    control='rgba(255,255,255,219)', control_hover='#ffffff', control_pressed='rgba(226,230,243,230)',
    border='rgba(52,62,112,28)', border_strong='rgba(52,62,112,43)', separator='rgba(52,62,112,28)',
    switch_off='rgba(52,62,112,120)', scrim='rgba(40,48,86,92)', shade='rgba(60,70,130,46)', pick='rgba(40,52,100,20)')

# 渐变从上到下的颜色，和四团柔光 (横, 竖, 宽, 高, 颜色, 强度)，按 1200×800 的窗口写
_SKY_NIGHT = ([(0, '#050916'), (.30, '#0a1731'), (.56, '#12294e'), (.80, '#1f3e65'), (1, '#33577f')],
              [(960, 60, 450, 330, '#b9ccf4', .26), (70, 440, 400, 420, '#17809a', .24),
               (1080, 860, 560, 240, '#f3d2ac', .15), (560, 640, 440, 270, '#3f5fb4', .20)])
_SKY_DAY = ([(0, '#8db8ec'), (.30, '#b0cef3'), (.56, '#d3e2f6'), (.80, '#eef0f1'), (1, '#fbeedd')],
            [(960, 60, 470, 330, '#fffdf4', .90), (70, 440, 440, 430, '#7fb4ee', .45),
             (1000, 840, 620, 330, '#ffd3a0', .55), (520, 620, 430, 280, '#c3d4f8', .40)])


def _spec(label, preset_name, night, base, overrides, backdrop, sky, glass_spec):
    tokens = dict(base, **overrides)
    tokens.setdefault('control_base', tokens['high'])
    tokens.setdefault('chip_fill', tokens['control'])
    return ThemeSpec(label=label, preset=preset_name, dark=night, tokens=tokens, backdrop=backdrop, sky=sky,
                     glass=glass_spec, text_fonts=TEXT_FONTS, title_fonts=TITLE_FONTS, radii=dict(RADII))


# body 玻璃本身的颜色，tint 有多浓，lift 把背后提亮多少，lamp 顶上的微亮，glow/lit 勾上时的亮光，
# rim 边光颜色，edge 左上、右下、顶上、一圈各有多亮，shade 影子的颜色
SPECS = {
    (PLAIN, True): _spec(
        '纯黑', PLAIN, True, _NIGHT,
        dict(window='#000000', surface='#17181d', surface_alt='#22242b', menu='rgba(30,32,40,184)',
             veil='rgba(30,32,40,70)', preview_body='rgba(255,255,255,34)'),
        '#000000', None,
        dict(body=(.150, .160, .195), tint=2.2, lift=0, lamp=(1, .965, .91), glow=(.60, .70, 1), lit=.20,
             rim=(1, .985, .955), edge=(.52, .30, .045, .085), shade=(0, 0, 0), dark=1, gold=(.93, .68, .34))),
    (PLAIN, False): _spec(
        '纯白', PLAIN, False, _DAY,
        dict(window='#ffffff', surface='#f4f5fa', surface_alt='#fbfcff', menu='rgba(244,246,251,204)',
             control_base=_DAY['tile'], chip_fill=_DAY['tile'],
             veil='rgba(250,251,255,120)', preview_body='#e9ecf4'),
        '#ffffff', None,
        dict(body=(.905, .920, .955), tint=2.3, lift=0, lamp=(1, 1, 1), glow=(1, 1, 1), lit=.88,
             rim=(.74, .785, .885), edge=(.16, .62, .30, .40), shade=(.25, .30, .50), dark=.40, gold=(.36, .42, .86))),
    (BLEND, True): _spec(
        '夜色渐变', BLEND, True, _NIGHT,
        dict(window='#0a1731', surface='#17294a', surface_alt='#20365c',
             text_secondary='#d3d9e6', text_tertiary='#c3cad9', danger='#ffbab1',
             well='rgba(255,255,255,18)', control='rgba(255,255,255,20)', high='rgba(255,255,255,24)',
             menu='rgba(17,22,36,107)', veil='rgba(17,22,36,120)', preview_body='rgba(255,255,255,46)'),
        '#0a1731', _SKY_NIGHT,
        dict(body=(.075, .095, .19), tint=1, lift=.055, lamp=(1, .965, .91), glow=(.56, .71, 1), lit=.20,
             rim=(1, .985, .955), edge=(.80, .56, .105, .080), shade=(.004, .008, .03), dark=1, gold=(.93, .68, .34))),
    (BLEND, False): _spec(
        '晴空渐变', BLEND, False, _DAY,
        dict(window='#d3e2f6', surface='#eef4fd', surface_alt='#f7faff',
             tile='rgba(58,70,140,31)', high='rgba(255,255,255,128)', well='rgba(255,255,255,107)',
             control='rgba(255,255,255,140)', menu='rgba(248,250,255,117)', pick='rgba(255,255,255,150)',
             veil='rgba(250,252,255,140)', preview_body='rgba(255,255,255,150)'),
        '#d3e2f6', _SKY_DAY,
        dict(body=(.985, .99, 1), tint=.62, lift=0, lamp=(1, 1, 1), glow=(1, 1, 1), lit=.38,
             rim=(1, 1, 1), edge=(1, .95, .26, .30), shade=(.26, .29, .56), dark=.50, gold=(.36, .42, .86))),
}
TOKENS = {key: dict(item.tokens) for key, item in SPECS.items()}

STYLE = """
QWidget#kitTitleBar, QWidget#kitTitleBar[fused="true"], RunBar {{ background: transparent; border: none; }}
QLabel#brand {{ font-size: 15px; font-weight: 600; }}
QLabel#titleBadge {{ color: {text_secondary}; border: none; padding: 0; font-size: 12px; }}
ConnectionPill, ConnectionPill:hover, ConnectionPill[open="true"], Button#launch, Button#launch:hover, Button#live,
Button#live:hover {{ background: transparent; border: none; border-radius: 17px; }}
Button#launch QLabel#buttonText {{ font-size: 13px; font-weight: 600; }}
Button#live QLabel, Button#live QLabel[role="mono"], Button#live QLabel[role="strong"] {{
    color: {live}; font-size: 13px; font-weight: 600; font-family: {font};
}}

QLabel[role="display"] {{ font-family: {display_font}; font-weight: 900; font-size: 28px; }}
QLabel[role="display"][big="true"] {{ font-size: 32px; min-height: 44px; max-height: 44px; }}
QLabel[role="title"] {{ font-size: 19px; }}
QLabel[role="secondary"] {{ font-size: 13px; }}
QLabel[role="caption"] {{ font-size: 12px; }}
QLabel[role="subtitle"] {{ font-size: 14px; font-weight: 500; color: {text_secondary}; }}
QLabel[role="section"] {{ font-size: 12.5px; font-weight: 500; letter-spacing: 0; color: {text_secondary}; }}
QLabel[role="kbd"], QLabel[role="chip"] {{ background: {tile}; border: none; border-radius: 9px; padding: 1px 9px; }}
Pill {{ border-radius: 10px; padding: 2px 10px; }}

Card, Card[look="inset"] {{ background: {well}; border: 1px solid {hair}; border-radius: 24px; }}
Card Card, Card Card[look="inset"] {{ border-radius: 18px; }}
Card[plate="true"], QPlainTextEdit#logView[plate="true"] {{ background: transparent; border: 1px solid transparent; }}
Card[plate="true"] Card {{ background: {tile}; border: none; }}
SettingRow[first="false"] {{ border-top: 1px solid transparent; }}
OptionCard {{ border: 1px solid {hair}; border-radius: 18px; }}
QFrame#noticeBanner, QLabel#errorBanner {{ border-radius: 18px; }}
DialogPanel, Popover, QFrame#loadingPanel {{ background: {surface_alt}; border: 1px solid {edge}; border-radius: 26px; }}
Popover[glass="true"] {{ background: transparent; border-color: transparent; }}
Toast {{ background: {surface_alt}; border: 1px solid {edge}; border-radius: 20px; }}

Button {{ background: {control}; border: 1px solid {hair}; border-radius: 17px; }}
Button[short="true"] {{ border-radius: 14px; }}
Button:hover {{ background: {control_hover}; }}
Button:pressed {{ background: {control_pressed}; }}
Button:disabled {{ background: transparent; border-color: {hair}; }}
Button[variant="primary"] {{ border: none;
    background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {go},stop:1 {go_end}); }}
Button[variant="primary"]:hover {{ border: none; background: {go}; }}
Button[variant="primary"]:pressed {{ border: none; background: {go_end}; }}
Button[variant="primary"]:disabled {{ background: {tile}; border: none; }}
Button[variant="primary"] QLabel#buttonText {{ color: {on_go}; }}
Button[variant="primary"] QLabel#buttonText:disabled {{ color: {text_disabled}; }}
Button[variant="primary"] QLabel[role="kbd"] {{ color: {on_go}; }}
Button[variant="tonal"] {{ background: {live_soft}; border-color: transparent; }}
Button[variant="tonal"]:hover {{ background: {tile}; }}
Button[variant="subtle"] {{ background: transparent; border-color: transparent; }}
Button[variant="subtle"]:hover {{ background: {tile}; }}
Button[variant="danger"] {{ background: {bad_soft}; border-color: transparent; }}
Button[variant="danger"]:disabled {{ background: transparent; border-color: {hair}; }}
Button[variant="danger"] QLabel#buttonText:disabled {{ color: {text_disabled}; }}
Button:checked {{ background: {live_soft}; border-color: transparent; }}

TabStrip, TabStrip[look="pill"] {{ background: {tile}; border: none; border-radius: 18px; }}
TabStrip[look="underline"] {{ background: transparent; border: none; }}
QFrame#tabSeparator {{ background: transparent; }}
TabItem, TabItem:hover {{ background: transparent; border: none; border-radius: 15px; }}
TabItem QLabel#tabText {{ font-size: 13px; }}
TabStrip[look="pill"] TabItem QLabel#tabText[selected="true"] {{ color: {ink}; }}
TabStrip[look="pill"] TabItem QLabel#tabCount {{ background: transparent; border-radius: 8px; }}
TabStrip[look="pill"] TabItem QLabel#tabCount[selected="true"] {{ color: {ink}; background: transparent; }}

QComboBox, QLineEdit, QAbstractSpinBox, NumberBox, QTextEdit, QPlainTextEdit {{
    background: {control}; border: 1px solid {hair}; border-radius: 17px; selection-color: {on_go};
}}
QTextEdit, QPlainTextEdit {{ border-radius: 20px; padding: 10px 12px; }}
QLineEdit, QTextEdit, QPlainTextEdit {{ placeholder-text-color: {text_tertiary}; }}
QLineEdit, QAbstractSpinBox {{ padding-left: 14px; }}
QLineEdit:focus, QAbstractSpinBox:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QComboBox:on {{
    border-color: {track_on};
}}
NumberBox QAbstractSpinBox {{ border: none; background: transparent; }}
NumberBox Button#numberMinus, NumberBox Button#numberPlus {{ border: none; border-radius: 16px; background: transparent; }}
NumberBox Button#numberMinus:hover, NumberBox Button#numberPlus:hover {{ background: {tile}; }}
QComboBox {{ padding-left: 16px; }}
QComboBox:hover {{ background: {control_hover}; border-color: {edge}; }}
QComboBox QAbstractItemView, QListView#comboPopupList {{
    background: {surface_alt}; border: 1px solid {edge}; border-radius: 20px; padding: 5px;
    selection-background-color: {tile}; selection-color: {text};
}}
QComboBox QAbstractItemView::item {{ border-radius: 14px; padding: 0 12px; }}
QListView#comboPopupList {{ padding: 4px 0; }}
QListView#comboPopupList::item {{ border-radius: 14px; padding: 0 12px; margin: 1px 5px; min-height: 32px; }}
QListView#comboPopupList::item:hover {{ background: {tile}; }}
QListView#comboPopupList::item:selected {{ background: {tile}; font-weight: 600; }}

QCheckBox::indicator, QRadioButton::indicator {{ width: 18px; height: 18px; border: 1px solid {switch_off}; background: {control}; }}
QCheckBox::indicator {{ border-radius: 7px; }}
QCheckBox::indicator:checked {{ background: {track_on}; border-color: {track_on}; image: url("{check_ink}"); }}
QProgressBar {{ background: {track}; }}
QProgressBar::chunk {{ background: {track_on}; }}

QAbstractItemView {{ background: {well}; border: 1px solid {hair}; border-radius: 22px;
    selection-background-color: {tile}; alternate-background-color: transparent; }}
QHeaderView, QHeaderView::section {{ background: transparent; border: none; font-weight: 500; }}
QPlainTextEdit#logView, QListWidget#shotList {{ background: {well}; border: 1px solid {hair}; border-radius: 24px; }}
QPlainTextEdit#logView {{ padding: 14px 8px 14px 16px; }}
QListWidget#shotList {{ padding: 8px; }}
QListWidget#shotList::item, QListWidget#featureList::item {{ border-radius: 14px; padding: 6px 12px; }}
QListWidget#shotList::item:hover, QListWidget#featureList::item:hover {{ background: {tile}; }}
QListWidget#shotList::item:selected, QListWidget#featureList::item:selected {{ background: {tile}; color: {text}; }}
QListWidget#shotList[glide="true"]::item:selected {{ background: transparent; }}

QMenu {{ background: {surface_alt}; border: 1px solid {edge}; border-radius: 20px; padding: 6px; }}
QMenu::item {{ border-radius: 14px; padding: 9px 22px 9px 16px; }}
QMenu::item:selected {{ background: {tile}; }}
QToolTip {{ background: {surface_alt}; border: 1px solid {edge}; border-radius: 12px; padding: 6px 11px; }}

QScrollBar:vertical {{ width: 9px; margin: 6px 0; }}
QScrollBar:horizontal {{ height: 9px; margin: 0 6px; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background: transparent; border-radius: 2px; }}
QScrollBar[active="true"]::handle:vertical, QScrollBar[active="true"]::handle:horizontal,
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: {switch_off}; }}
"""

state = {'preset': PLAIN, 'saved': None}
_before = {}
_revision = 0


def revision() -> int:
    return _revision


def active() -> bool:
    return bool(_before)


def preset() -> str:
    return state['preset']


def is_dark() -> bool:
    from ok.ui.qt.kit import theme
    return theme.is_dark()


def current() -> tuple[str, bool]:
    return state['preset'], is_dark()


def spec(name: str | None = None, night: bool | None = None) -> ThemeSpec:
    chosen = state['preset'] if name is None else name
    dark = is_dark() if night is None else night
    return SPECS[chosen, dark]


def font_families(title: bool = False) -> tuple[str, ...]:
    item = spec()
    return item.title_fonts if title else item.text_fonts


def radius(kind: str, default: int | None = None) -> int:
    fallback = RADII[kind] if default is None else default
    return spec().radii.get(kind, fallback)


def parse_color(value: str):
    """解析 #rrggbb 或 rgba(r,g,b,a)（0..255 整数）为 QColor。"""
    from PySide6.QtGui import QColor
    if value.startswith('rgba(') and value.endswith(')'):
        r, g, b, a = (int(part) for part in value[5:-1].split(','))
        return QColor(r, g, b, a)
    return QColor(value)


def tables():
    from ok.ui.qt.kit.theme import DARK_TOKENS, LIGHT_TOKENS
    return (DARK_TOKENS, True), (LIGHT_TOKENS, False)


def fill():
    """把当前预设的两套（深、浅）颜色写进框架的颜色表。"""
    global _revision
    from ok.ui.qt.kit.icons import icon_file
    for table, night in tables():
        _before.setdefault(night, dict(table))
        item = SPECS[state['preset'], night]
        colors = item.tokens
        table.update(colors, sidebar=colors['window'])
        table['check_ink'] = icon_file('check', colors['on_go'], 2.8)
        table['display_font'] = ', '.join(f'"{name}"' for name in item.title_fonts)
    _revision += 1


def restore():
    """接不上时把框架的颜色表还原。"""
    global _revision
    for table, night in tables():
        if night in _before:
            table.clear()
            table.update(_before.pop(night))
    _revision += 1


def load():
    """读上次选的外观预设；configs/look.json 保留旧键 'background' 向后兼容。"""
    from ok.util.config import Config
    saved = Config('look', {'background': PLAIN})
    valid = {key for key, _ in STYLES}
    state['saved'] = saved
    state['preset'] = saved['background'] if saved['background'] in valid else PLAIN


def choose(name, night):
    """换成四套里的一套并保存。深浅存在框架自己的设置里，外观预设存在 configs/look.json 的 'background'。"""
    from ok.ui.qt.common.config import cfg
    from ok.ui.qt.kit import theme
    valid = {key for key, _ in STYLES}
    chosen = name if name in valid else PLAIN
    state['preset'] = chosen
    saved = state.get('saved')
    if saved is not None and saved['background'] != chosen:
        saved['background'] = chosen
    fill()
    mode, was = 'dark' if night else 'light', theme.mode
    held = vars(theme).get('_refresh')
    theme._refresh = lambda: None  # 框架一次换色会重刷三遍，攒到最后只刷一遍
    try:
        cfg.set_theme_mode(mode)
        if theme.mode.value != mode:  # 没有主窗口在听（例如测试）时直接设
            theme.set_theme(type(was)(mode))
    finally:
        del theme._refresh
        if held:
            theme._refresh = held
    theme._refresh()


def lazily(_):
    """换色时先刷看得见的；藏着的页面空下来一个一个刷，提前翻到就当场刷。"""
    from PySide6.QtCore import QEvent, QObject, QTimer
    from PySide6.QtWidgets import QApplication
    from shiboken6 import isValid

    from ok.ui.qt.kit import theme
    from src.look.motion import clock

    class Later(QObject):
        def __init__(self):
            super().__init__()
            self.wait, self.timer = [], QTimer(self, interval=60)
            self.timer.timeout.connect(self.step)

        def put(self, roots):
            for root in self.wait:
                if isValid(root):
                    root.removeEventFilter(self)
            self.wait = roots
            for root in roots:
                root.installEventFilter(self)
            self.timer.start() if roots else self.timer.stop()

        def do(self, root):
            self.wait = [w for w in self.wait if w is not root]
            if isValid(root):
                root.removeEventFilter(self)
                theme._apply(root)
            if not self.wait:
                self.timer.stop()

        def step(self):
            if self.wait and not clock.moving and QApplication.mouseButtons().value == 0:
                self.do(self.wait[0])

        def eventFilter(self, obj, event):
            if event.type() == QEvent.Show and any(w is obj for w in self.wait):
                self.do(obj)
            return False

    later = Later()

    def refresh():
        theme._roots = theme._live_roots()
        hidden = []
        for ref in theme._roots:
            root = ref()
            theme._apply(root) if root.isVisible() else hidden.append(root)
        theme.changed.emit()
        later.put(hidden)

    refresh.later = later
    return refresh

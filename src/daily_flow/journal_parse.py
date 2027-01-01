"""操作标识和开箱进度共用的字段约束。"""
import re

DAILY, COFFEE, VINE_SHOP = 'daily', 'coffee', 'vine_shop'
HOTEL_FREE = {'hotel_weekly': '每周报酬', 'hotel_points': '积分兑换'}

ID = re.compile(r'[A-Za-z0-9_.-]{1,32}')
LONG_DIGITS = re.compile(r'\d{6,}')

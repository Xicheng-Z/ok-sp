# 旅馆难度 II 两次都读成 III 时再窄读一次（#903）

- 目标：1080p 登记页选中 II、标题确是两条竖线，但两次 OCR 都读成「难度ⅡI」时，能继续登记，不再停在「等待页面稳定」。
- 范围：`src/daily_flow/modules/hotel_entry.py` 的 `_tier_title`，`tests/test_hotel_entry.py`。
- 不改：`title_matches`、`two_bars`、选中档和按钮校验、点击坐标、其他档位的补读。
- 验收：三竖线、档位冲突、窄读仍不准、按钮不明确时都不给动作。登记页和续订页共用同一处判断。
- 所需证据：报告人的登记页实机复测。本机没有原图。

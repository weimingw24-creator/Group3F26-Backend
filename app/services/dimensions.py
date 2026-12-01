"""评分规则提供者（Mock 版）。

对应 Azure Boards Task #66 `MockDimensionProvider - app/services/dimensions.py`，
对齐 C# `DriverAnalyticsNeon/Services/MockDimensionProvider.cs`：

  - 启动时读取 `app/data/mock-dimensions.json`（与前端/报告同一份规则）；
  - 解析成功即缓存，后续 `get_rule_set()` 直接返回同一对象；
  - 文件缺失、JSON 损坏或字段不全时，退化为 `SafetyRuleSet.default()`
    （内置 classroom-v1.0 三维三档），保证演示不中断；
  - `reload()` 可手动热加载，便于改规则后不重启服务。

规则集结构见 `app/models/dimension.py`（ScoreDimension / RiskCategory / SafetyRuleSet）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from app.models.dimension import SafetyRuleSet

_logger = logging.getLogger(__name__)

DEFAULT_RULES = Path(__file__).resolve().parent.parent / "data" / "mock-dimensions.json"


class MockDimensionProvider:
    """从 JSON 文件读取规则集；读不到就用内置默认规则。"""

    def __init__(self, json_path: str | Path | None = None) -> None:
        self._path = Path(json_path) if json_path else DEFAULT_RULES
        self._rule_set: SafetyRuleSet = SafetyRuleSet.default()
        self.rule_source = "default"
        self.load()

    # ---- 对外接口 ----

    def get_rule_set(self) -> SafetyRuleSet:
        """返回当前规则集（SessionEngine 在 start_session 时调用一次）。"""
        return self._rule_set

    def reload(self) -> SafetyRuleSet:
        """重新读文件，失败时保留上一次成功的规则集。"""
        self.load()
        return self._rule_set

    # ---- 内部 ----

    def load(self) -> None:
        try:
            text = self._path.read_text(encoding="utf-8-sig")
            rule_set = SafetyRuleSet.from_json(text)
        except FileNotFoundError:
            _logger.warning("Rule file %s not found; using default classroom-v1.0 rules.", self._path)
            self._rule_set = SafetyRuleSet.default()
            self.rule_source = "default"
            return
        except (OSError, ValueError, KeyError) as exc:
            _logger.warning("Failed to parse rule file %s (%s); using default rules.", self._path, exc)
            self._rule_set = SafetyRuleSet.default()
            self.rule_source = "default"
            return

        self._rule_set = rule_set
        self.rule_source = str(self._path)
        _logger.info(
            "Loaded rule set %s (%d dimensions) from %s.",
            rule_set.rule_version,
            len(rule_set.dimensions),
            self._path,
        )

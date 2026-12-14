# -*- coding: utf-8 -*-
"""数据校验器 load_event 的测试用例（第1讲配套）
运行方式：在数据包根目录执行  pytest tests/ -q
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from data_validator import load_event

DATA = Path(__file__).parent / "data"


def test_正常数据全部通过():
    df, issues = load_event(DATA / "event1_正常.csv")
    assert issues == []
    assert len(df) == 40                      # 40 个时段 = 10 天


def test_拦截缺测_空值与标记():
    df, issues = load_event(DATA / "event1_缺测.csv")
    kinds = [s for s in issues if s.startswith("缺测")]
    assert len(kinds) == 2                    # 1 处空值 + 1 处 -999 标记
    assert any("P_白沙" in s and "空值" in s for s in kinds)
    assert any("-999" in s for s in kinds)


def test_拦截负值():
    df, issues = load_event(DATA / "event1_负值.csv")
    neg = [s for s in issues if s.startswith("负值")]
    assert len(neg) == 1
    assert "P_龙潭" in neg[0] and "-2.5" in neg[0]


def test_拦截乱序_回退与间隔异常():
    df, issues = load_event(DATA / "event1_乱序.csv")
    dis = [s for s in issues if s.startswith("乱序")]
    assert any("时间回退" in s for s in dis)
    assert any("间隔" in s for s in dis)      # 跳过一段造成的 12 小时间隔


def test_严格模式抛异常():
    with pytest.raises(ValueError):
        load_event(DATA / "event1_缺测.csv", strict=True)

"""无界面自测：覆盖指标口径、导出回填、模板缺失降级。

运行：python selftest.py
"""
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from openpyxl import load_workbook

from core import exercises as ex_mod
from core import schedule
from core.config import Config
from core.db import Store
from core.exporter import export_day, export_range, week_bounds
from core.paths import DEFAULT_TEMPLATE

DAY = "2026-11-23"
fails = []


def check(name, got, want):
    ok = got == want
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: got={got!r} want={want!r}")
    if not ok:
        fails.append(name)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="deskmove_"))
    store = Store(tmp / "t.db")

    # --- 1. 指标口径 ---
    store.add_session("squat", sets=3, reps=10, day=DAY)
    store.add_session("wall_sit", seconds=30, day=DAY)
    store.add_session("wall_sit", seconds=45, day=DAY)
    store.add_session("core_brace", seconds=10, day=DAY)
    store.add_session("core_brace", seconds=10, day=DAY)
    store.add_session("calf_raise", reps=30, day=DAY)
    store.add_session("scap_retract", reps=20, day=DAY)
    store.set_self(DAY, score=4, note="右侧更僵")

    m = store.metrics(DAY)
    check("起身次数=条数", m["count"], 7)
    check("深蹲 sum(sets)", m["squat"], 3)
    check("静蹲 max(seconds)", m["wall_sit"], 45)
    check("核心 sum(seconds)", m["core"], 20)
    check("提踵 sum(reps)", m["calf"], 30)
    check("肩胛 sum(reps)", m["scap"], 20)
    # 3/4 达成：深蹲✓ 静蹲✓ 核心✗(20<50) 提踵✓
    check("完成率", round(store.completion(DAY), 4), 0.75)

    # --- 2. 回填模板 ---
    if DEFAULT_TEMPLATE.exists():
        out = tmp / "day.xlsx"
        res = export_day(store, date.fromisoformat(DAY), DEFAULT_TEMPLATE, out)
        check("导出成功", res["ok"], True)
        check("命中行号", res["row"], 2)
        ws = load_workbook(out)["每日打卡"]
        check("C2 起身", ws["C2"].value, 7)
        check("D2 深蹲", ws["D2"].value, 3)
        check("E2 静蹲", ws["E2"].value, 45)
        check("F2 核心", ws["F2"].value, 20)
        check("G2 提踵", ws["G2"].value, 30)
        check("H2 肩胛", ws["H2"].value, 20)
        check("I2 自评", ws["I2"].value, 4)
        check("K2 备注", ws["K2"].value, "右侧更僵")
        # 公式可能被存储为普通公式或单格数组公式，只校验文本未被清掉
        j2 = ws["J2"].value
        j2_text = getattr(j2, "text", j2)
        check("J2 公式保留", str(j2_text).startswith("=IF(COUNT"), True)

        # 编辑器回写可能多写一个等号，导出前必须归一化，否则 Excel 认不出
        dirty = tmp / "dirty.xlsx"
        wb_d = load_workbook(DEFAULT_TEMPLATE)
        wb_d["每日打卡"]["B2"] = "==IF(1=1,1,0)"
        wb_d.save(dirty)
        export_day(store, date.fromisoformat(DAY), dirty, tmp / "dirty_out.xlsx")
        got = load_workbook(tmp / "dirty_out.xlsx")["每日打卡"]["B2"].value
        check("脏公式归一化", got, "=IF(1=1,1,0)")

        # 越过模板区间应给出明确原因而不是写坏数据
        far = date(2027, 6, 1)
        res2 = export_day(store, far, DEFAULT_TEMPLATE, tmp / "far.xlsx")
        check("区间外拒绝", res2["ok"], False)

        # 区间导出
        res3 = export_range(store, date(2026, 11, 23), date(2026, 11, 29),
                            DEFAULT_TEMPLATE, tmp / "week.xlsx")
        check("区间导出天数", res3["filled"], 1)
        check("区间导出成功", res3["ok"], True)
    else:
        print("[SKIP] 未找到模板，跳过回填测试")

    # --- 3. 模板缺失降级 ---
    res4 = export_day(store, date.fromisoformat(DAY), tmp / "none.xlsx", tmp / "fallback.xlsx")
    check("缺模板仍导出", res4["ok"], True)
    check("缺模板提示", res4["reason"], "未找到模板，已生成新表")
    ws2 = load_workbook(tmp / "fallback.xlsx")["每日打卡"]
    check("降级表 A2 日期", ws2["A2"].value.strftime("%Y-%m-%d"), DAY)

    # --- 4. 周区间 ---
    mon, sun = week_bounds(date(2026, 11, 23))
    check("周一", mon.isoformat(), "2026-11-23")
    check("周日", sun.isoformat(), "2026-11-29")

    # --- 5. 拖动调整 ---
    D2 = "2026-11-24"
    store.add_session("squat", sets=3, reps=10, day=D2)
    r1 = store.adjust_metric("squat", 5, day=D2)
    check("sum 类拖到 5", store.metrics(D2)["squat"], 5)
    check("sum 类写增量", r1["delta"], 2)
    check("修正行不计起身", store.metrics(D2)["count"], 1)

    r2 = store.adjust_metric("squat", 4, day=D2)
    check("60 秒内合并", r2["merged"], True)
    check("合并后仍是两条", len(store.sessions(D2)), 2)

    store.adjust_metric("squat", 3, day=D2)          # 拖回原值：修正行应消失
    check("拖回原值不留空行", len(store.sessions(D2)), 1)
    check("拖回原值聚合正确", store.metrics(D2)["squat"], 3)

    store.add_session("wall_sit", seconds=60, day=D2)
    store.add_session("wall_sit", seconds=30, day=D2)
    store.adjust_metric("wall_sit", 20, day=D2)
    check("max 类被第二条卡住", store.metrics(D2)["wall_sit"], 30)
    check("max 类不新增记录", len(store.sessions(D2)), 3)

    solo = Store(tmp / "drag.db")
    solo.add_session("wall_sit", seconds=60, day=D2)
    solo.adjust_metric("wall_sit", 0, day=D2)
    check("单条静蹲拖到 0 即清空", len(solo.sessions(D2)), 0)
    solo.close()

    # --- 5b. 每个动作都能进今日目标 ---
    check("动作总数", len(ex_mod.EXERCISES), 18)
    check("新动作可作目标",
          (ex_mod.goal_label("upper_trap_stretch"), ex_mod.goal_step("upper_trap_stretch")),
          ("上斜方肌拉伸累计（秒）", 5))
    check("桌沿斜板(秒/步长5)",
          (ex_mod.goal_unit("desk_plank"), ex_mod.goal_step("desk_plank")), ("秒", 5))
    check("肩胛后缩按次", ex_mod.goal_unit("scap_retract"), "次")
    check("深蹲按组", ex_mod.goal_unit("squat"), "组")
    check("非报表动作有默认目标", ex_mod.default_target("desk_plank"), 20)

    store.add_session("desk_plank", seconds=20, day=D2)
    check("values 覆盖非指标动作", store.values(D2)["desk_plank"], 20)
    store.adjust_code("desk_plank", 40, day=D2)
    check("非指标动作可拖动", store.values(D2)["desk_plank"], 40)
    check("拖动不污染报表列", store.metrics(D2)["core"], 0)

    cfg2 = Config()
    check("默认今日目标 4 项", len(cfg2.goal_codes), 4)
    cfg2.set_goal("desk_plank", True)
    check("加入后 5 项", len(cfg2.goal_codes), 5)
    check("顺序按动作库",
          cfg2.goal_codes.index("desk_plank") < cfg2.goal_codes.index("calf_raise"), True)
    cfg2.set_goal("desk_plank", False)
    check("移出后 4 项", len(cfg2.goal_codes), 4)
    cfg2.goal_codes = ["squat"]
    check("至少保留一项", cfg2.set_goal("squat", False), False)
    check("指标换算到动作目标",
          cfg2.target_of_metric("core"), cfg2.target("core_brace"))

    # --- 6. 提醒时段 ---
    cfg = Config()

    def reason(dt, overtime=None):
        return schedule.state(dt, cfg, overtime)["reason"]

    WED, SAT = datetime(2026, 11, 25), datetime(2026, 11, 28)   # 周三 / 周六
    check("工作日 10:00 提醒", reason(WED.replace(hour=10)), "work")
    check("午休 12:30 不提醒", reason(WED.replace(hour=12, minute=30)), "lunch")
    check("午休结束即恢复", reason(WED.replace(hour=13, minute=31)), "work")
    check("上班前不提醒", reason(WED.replace(hour=8, minute=30)), "before")
    check("下班后不提醒", reason(WED.replace(hour=18, minute=30)), "off")
    check("周六默认不提醒", reason(SAT.replace(hour=10)), "weekend")
    check("周六加班放行", reason(SAT.replace(hour=10), "21:00"), "overtime")
    check("加班时段跳过午休", reason(WED.replace(hour=12, minute=30), "21:00"), "overtime")
    check("加班到点后失效", reason(WED.replace(hour=21, minute=30), "21:00"), "off")
    check("午休文案带恢复时间", "13:30" in schedule.state(
        WED.replace(hour=12, minute=30), cfg)["label"], True)

    cfg.weekdays_only = False
    check("关掉仅工作日：周六也提醒", reason(SAT.replace(hour=10)), "work")
    cfg.weekdays_only = True

    cfg.quiet_start = cfg.quiet_end = "12:00"
    check("午休两端相同=取消午休", reason(WED.replace(hour=12, minute=30)), "work")
    cfg.quiet_start, cfg.quiet_end = "12:00", "13:30"

    cfg.work_start = cfg.work_end = "09:00"
    check("上班两端相同=全天提醒", reason(WED.replace(hour=20)), "work")

    store.close()
    print()
    if fails:
        print(f"FAILED {len(fails)}: {', '.join(fails)}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())

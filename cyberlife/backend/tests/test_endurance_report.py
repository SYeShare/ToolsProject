"""Endurance report gates; synthetic samples do not count as a real 24h run."""
import json
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace

import pytest
from release_tools import endurance as e


def fixture(duration=e.DAY,interval=60,growth=0):
    start=datetime(2026,1,1,tzinfo=timezone.utc)
    rows=[]
    for sec in range(0,duration,interval):
        value=100000 if sec<duration-3600 else 100000+growth
        rows.append({"elapsed_sec":sec+0.1,"wall_utc":(start+timedelta(seconds=sec+.1)).isoformat(),"working_set_bytes":value})
    report={"measurement_started_utc":start.isoformat(),"measurement_finished_utc":(start+timedelta(seconds=duration)).isoformat(),"elapsed_sec":duration}
    return report,rows,SimpleNamespace(duration_sec=duration,interval_sec=interval)


def test_short_measurement_cannot_satisfy_day():
    report,rows,args=fixture(duration=60,interval=3)
    assert e.measurement_summary(report,rows,args)=="not_run_short_duration"
    assert report["memory"]["status"]=="not_measured"


def test_full_day_report_thresholds_and_coverage():
    report,rows,args=fixture(growth=20000)
    assert e.measurement_summary(report,rows,args)=="backend_measurement_completed_review_required"
    assert report["memory"]["growth_percent"]==20
    report,rows,args=fixture(growth=21000)
    assert e.measurement_summary(report,rows,args)=="measurement_incomplete_or_threshold_failed"
    assert report["memory"]["status"]=="above_20_percent"
    report,rows,args=fixture()
    rows=rows[:700]+rows[710:]
    assert e.measurement_summary(report,rows,args)=="measurement_incomplete_or_threshold_failed"
    assert report["max_sample_gap_sec"]>args.interval_sec*2+5
    report,rows,args=fixture()
    report["measurement_finished_utc"]=(datetime.fromisoformat(report["measurement_finished_utc"])+timedelta(hours=2)).isoformat()
    assert e.measurement_summary(report,rows,args)=="measurement_incomplete_or_threshold_failed"
    assert report["max_wall_monotonic_difference_sec"]==7200
    report,rows,args=fixture()
    for row in rows:row["working_set_bytes"]=None
    assert e.measurement_summary(report,rows,args)=="measurement_incomplete_or_threshold_failed"
    assert report["memory"]["status"]=="not_measured"


def test_bounded_parameters_and_failure_report(tmp_path,monkeypatch):
    assert e.arguments([]).duration_sec==86400
    for argv in (["--duration-sec","86401"],["--duration-sec","86400","--interval-sec","1"],["--media-every","1"],["--schedule-every","0"]):
        with pytest.raises(SystemExit):e.arguments(argv)
    tool_dir=tmp_path/"release_tools";tool_dir.mkdir()
    monkeypatch.setattr(e,"__file__",str(tool_dir/"endurance.py"))
    async def fail(*args):
        raise e.Failure("fixture_failure")
    monkeypatch.setattr(e,"exercise",fail)
    for _ in range(2):
        assert e.main(["--duration-sec","1","--interval-sec","1"])==1
    reports=list((tmp_path/"logs"/"endurance").glob("run-*/report.json"))
    assert len(reports)==2
    for path in reports:
        data=json.loads(path.read_text(encoding="utf-8"))
        assert data["status"]=="failed" and data["acceptance_24h"]=="not_completed"
        assert data["error"]=="fixture_failure" and data["samples"]==0

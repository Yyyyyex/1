"""C acceptance agent for B tasks and engineering-worker results."""
from __future__ import annotations
import argparse, json, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TASK_DIR = ROOT / ".abc_tasks"
RESULT_DIR = ROOT / ".abc_results"
REPORT_DIR = ROOT / ".abc_reports"

def now(): return datetime.now(timezone.utc).isoformat()
def load(path): return json.loads(path.read_text(encoding="utf-8"))
def save(path, value): path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")

def command_result(command, timeout):
    try:
        p = subprocess.run(command, cwd=ROOT, shell=True, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout)
        return {"command": command, "exit_code": p.returncode, "stdout": p.stdout[-8000:], "stderr": p.stderr[-8000:]}
    except Exception as exc:
        return {"command": command, "exit_code": -1, "error": repr(exc)}

def verify(task, result, timeout):
    checks = []
    for command in task.get("acceptance_tests", []): checks.append(command_result(command, timeout))
    regression = command_result(f"{sys.executable} -m unittest discover -s tests", timeout)
    checks.append(regression)
    failed = [x for x in checks if x.get("exit_code") != 0]
    report = {"task_id": task["task_id"], "status": "FAIL" if failed else "PASS", "severity": "major" if failed else "none", "summary": "验收失败" if failed else "验收通过", "checks": checks, "agent_result": result, "time": now()}
    if failed:
        report.update({"steps_to_reproduce": [x["command"] for x in failed], "expected": "所有验收命令和完整回归测试退出码为 0", "actual": [{"command": x["command"], "exit_code": x.get("exit_code"), "stderr": x.get("stderr", "")[-2000:]} for x in failed], "evidence": [str(RESULT_DIR / f"{task['task_id']}.json")], "suspected_area": task.get("files", []), "suggested_fix": "B 应根据失败日志重拆失败任务并重新派发", "regression_scope": "python -m unittest discover -s tests"})
    return report

def run(task_id=None, timeout=1800):
    REPORT_DIR.mkdir(exist_ok=True)
    paths = [TASK_DIR / f"{task_id}.json"] if task_id else sorted(TASK_DIR.glob("TASK-*.json"))
    reports = []
    for path in paths:
        if not path.exists(): continue
        task = load(path)
        if task.get("status") not in {"ready_for_test", "in_progress"}: continue
        result_path = RESULT_DIR / f"{task['task_id']}.json"
        if not result_path.exists(): continue
        result = load(result_path); report = verify(task, result, timeout); reports.append(report)
        save(REPORT_DIR / f"{task['task_id']}.json", report)
        task["status"] = "passed" if report["status"] == "PASS" else "needs_fix"
        task["acceptance_report"] = report
        save(path, task)
    return reports

def main():
    p = argparse.ArgumentParser(); p.add_argument("--task"); p.add_argument("--timeout", type=int, default=1800); args = p.parse_args()
    reports = run(args.task, args.timeout)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(reports, ensure_ascii=False, indent=2)); return 0 if all(x["status"] == "PASS" for x in reports) else 1

if __name__ == "__main__": raise SystemExit(main())

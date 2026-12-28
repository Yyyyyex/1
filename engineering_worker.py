"""Local engineering sub-agent executor.

Claims one B task, asks Codex CLI to implement it, runs acceptance tests, and
writes a result consumed by B/C. Use ``python engineering_worker.py --once``.
"""
from __future__ import annotations
import argparse, json, os, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TASK_DIR = ROOT / ".abc_tasks"
RESULT_DIR = ROOT / ".abc_results"

def timestamp(): return datetime.now(timezone.utc).isoformat()
def read(path): return json.loads(path.read_text(encoding="utf-8"))
def write(path, data): path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

def claim_task(task_id=None):
    TASK_DIR.mkdir(exist_ok=True)
    paths = [TASK_DIR / f"{task_id}.json"] if task_id else sorted(TASK_DIR.glob("TASK-*.json"))
    for path in paths:
        if not path.exists(): continue
        task = read(path)
        if task.get("status") not in {"assigned", "needs_fix"}: continue
        lock = path.with_suffix(".claimed")
        try: lock.open("x").close()
        except FileExistsError: continue
        task["status"] = "in_progress"; task["claimed_at"] = timestamp(); task["worker"] = os.getenv("COMPUTERNAME", "local")
        write(path, task); return path, task, lock
    return None, None, None

def run_worker(task_id=None, timeout=1800):
    path, task, lock = claim_task(task_id)
    if not task: return {"status": "IDLE", "message": "没有可领取的任务"}
    RESULT_DIR.mkdir(exist_ok=True)
    result = {"task_id": task["task_id"], "started_at": timestamp(), "status": "FAIL"}
    prompt = ("你是工程实现子代理。请在当前项目中完成下面任务。严格只修改 files 中的文件，" 
              "不要扩大需求。完成后运行 acceptance_tests。请直接修改代码并在最后简述变更。\n\n" +
              json.dumps(task, ensure_ascii=False, indent=2))
    try:
        cmd = ["codex", "-C", str(ROOT), "-s", "workspace-write", "-a", "never", "exec", "--ephemeral", prompt]
        agent = subprocess.run(cmd, cwd=ROOT, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout)
        result["agent_exit_code"] = agent.returncode
        result["agent_output"] = ((agent.stdout or "") + "\n" + (agent.stderr or ""))[-12000:]
        tests = task.get("acceptance_tests") or [f"{sys.executable} -m unittest discover -s tests"]
        test_logs = []
        test_ok = True
        for command in tests:
            p = subprocess.run(command, cwd=ROOT, shell=True, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout)
            test_logs.append({"command": command, "exit_code": p.returncode, "stdout": p.stdout[-6000:], "stderr": p.stderr[-6000:]})
            test_ok = test_ok and p.returncode == 0
        diff = subprocess.run(["git", "diff", "--", *task.get("files", [])], cwd=ROOT, text=True, encoding="utf-8", errors="replace", capture_output=True)
        result.update({"tests": test_logs, "diff": diff.stdout[-20000:], "status": "PASS" if agent.returncode == 0 and test_ok else "FAIL", "finished_at": timestamp()})
        task["status"] = "ready_for_test" if result["status"] == "PASS" else "test_failed"
        task["last_result"] = result
        write(path, task); write(RESULT_DIR / f"{task['task_id']}.json", result)
        return result
    except Exception as exc:
        result.update({"error": repr(exc), "finished_at": timestamp()})
        task["status"] = "test_failed"; task["last_result"] = result
        write(path, task); write(RESULT_DIR / f"{task['task_id']}.json", result)
        return result
    finally:
        lock.unlink(missing_ok=True)

def main():
    p = argparse.ArgumentParser(); p.add_argument("--task"); p.add_argument("--once", action="store_true"); p.add_argument("--timeout", type=int, default=1800)
    args = p.parse_args(); result = run_worker(args.task, args.timeout); sys.stdout.reconfigure(encoding="utf-8", errors="replace"); print(json.dumps(result, ensure_ascii=False, indent=2)); return 0

if __name__ == "__main__": raise SystemExit(main())

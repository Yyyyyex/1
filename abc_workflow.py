"""Runnable A-B-C engineering workflow for this project.

Usage examples:
  python abc_workflow.py add-feedback --source user --content "..."
  python abc_workflow.py digest
  python abc_workflow.py select ISSUE-001
  python abc_workflow.py plan
  python abc_workflow.py test
"""
from __future__ import annotations
import argparse, json, subprocess, sys, re, unicodedata
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STORE = ROOT / ".abc_workflow.json"

def now(): return datetime.now(timezone.utc).isoformat()
def load():
    if STORE.exists(): return json.loads(STORE.read_text(encoding="utf-8"))
    return {"feedback": [], "issues": [], "selected": [], "tasks": [], "history": []}
def save(s): STORE.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
def event(s, action, detail=None): s["history"].append({"time": now(), "action": action, "detail": detail or {}})

def add_feedback(args):
    s=load(); item={"id":f"FB-{len(s['feedback'])+1:03d}","source":args.source,"content":args.content,"severity":args.severity,"time":now()}
    s["feedback"].append(item); event(s,"feedback_collected",item); save(s); print(json.dumps(item,ensure_ascii=False,indent=2))

def digest(_):
    s=load(); issues=[]
    for i, f in enumerate(s["feedback"], 1):
        issues.append({"id":f"ISSUE-{i:03d}","title":f["content"][:60],"description":f["content"],"evidence":[f["id"]],"priority":f.get("severity") or "P2","status":"awaiting_selection"})
    s["issues"]=issues; s["selected"]=[]; event(s,"digest_ready",{"count":len(issues)}); save(s)
    print(json.dumps({"issues":issues,"status":"waiting_user_selection"},ensure_ascii=False,indent=2))

def select(args):
    s=load(); ids=set(args.issue_ids); known={x["id"] for x in s["issues"]}
    missing=ids-known
    if missing: raise SystemExit(f"未知问题: {', '.join(sorted(missing))}")
    s["selected"]=list(ids); event(s,"issues_selected",{"ids":list(ids)}); save(s); print("已选择: "+", ".join(sorted(ids)))

def analyze_files(text):
    text = unicodedata.normalize("NFKC", text or "")
    words = {w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,}", text)}
    aliases = {"翻译": ["translate.py", "tests"], "翻译器": ["translate.py"], "模型": ["translate.py", "config.py"], "缓存": ["translate.py", "history.py"], "气泡": ["trans_bubble.py", "dialogs.py"], "截图": ["capture.py"], "设置": ["config.py", "dialogs.py"]}
    hinted = set()
    for key, files in aliases.items():
        if key in text: hinted.update(files)
    ranked = []
    for path in ROOT.rglob("*.py"):
        if any(x in path.parts for x in {".git", "__pycache__", "build", "dist"}): continue
        content = ""
        for encoding in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                content = path.read_text(encoding=encoding).lower(); break
            except UnicodeDecodeError: continue
        score = sum(content.count(w) for w in words) + sum(3 for w in words if w in path.stem.lower())
        if path.name in hinted or ("tests" in hinted and "tests" in path.parts): score += 50
        if score: ranked.append((score, str(path.relative_to(ROOT))))
    return [n for _, n in sorted(ranked, reverse=True)[:8]]

def dispatch_tasks(s):
    out = ROOT / ".abc_tasks"; out.mkdir(exist_ok=True)
    for task in s["tasks"]:
        (out / f"{task['task_id']}.json").write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")

def plan(args):
    s=load()
    if not s["selected"]: raise SystemExit("请先执行 digest 和 select")
    s["tasks"]=[]
    for n, iid in enumerate(s["selected"],1):
        issue=next(x for x in s["issues"] if x["id"]==iid)
        files = analyze_files(issue["description"] + " " + issue["title"]) or ["README.md"]
        s["tasks"].append({"task_id":f"TASK-{n:03d}","issue_id":iid,"title":issue["title"],"description":issue["description"],"files":files,"dependencies":[],"acceptance_tests":["python -m unittest discover -s tests"],"assignee":f"engineering-helper-{n:03d}","status":"assigned","iterations":0,"implementation_steps":[f"分析并修改: {f}" for f in files]})
    if args.dispatch: dispatch_tasks(s)
    event(s,"tasks_decomposed",{"count":len(s["tasks"])}); save(s); print(json.dumps(s["tasks"],ensure_ascii=False,indent=2))

def test(_):
    s=load()
    if not s["tasks"]: raise SystemExit("请先执行 plan")
    cmd=[sys.executable,"-m","unittest","discover","-s","tests"]
    p=subprocess.run(cmd,cwd=ROOT,text=True,capture_output=True)
    result={"command":" ".join(cmd),"exit_code":p.returncode,"stdout":p.stdout[-4000:],"stderr":p.stderr[-4000:],"time":now()}
    passed=p.returncode==0
    for t in s["tasks"]:
        t["status"]="passed" if passed else "test_failed"; t["iterations"]+=1; t["last_test"]=result
    event(s,"test_passed" if passed else "test_failed",result); save(s)
    print(json.dumps({"status":"PASS" if passed else "FAIL","result":result},ensure_ascii=False,indent=2)); return 0 if passed else 1

def status(_): print(json.dumps(load(),ensure_ascii=False,indent=2))
def collect(_):
    s = load(); directory = ROOT / ".abc_results"; results = []
    if directory.exists():
        for path in sorted(directory.glob("TASK-*.json")):
            result = json.loads(path.read_text(encoding="utf-8")); results.append(result)
            for task in s["tasks"]:
                if task.get("task_id") == result.get("task_id"):
                    task["last_result"] = result
                    task["status"] = "ready_for_test" if result.get("status") == "PASS" else "test_failed"
            if not any(t.get("task_id") == result.get("task_id") for t in s["tasks"]):
                task_path = ROOT / ".abc_tasks" / f"{result.get('task_id')}.json"
                if task_path.exists():
                    task = json.loads(task_path.read_text(encoding="utf-8")); task["last_result"] = result
                    task["status"] = "ready_for_test" if result.get("status") == "PASS" else "test_failed"
                    s["tasks"].append(task)
    event(s, "results_collected", {"count": len(results)}); save(s); print(json.dumps(results, ensure_ascii=False, indent=2))
def main():
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest="cmd",required=True)
    a=sub.add_parser("add-feedback"); a.add_argument("--source",required=True); a.add_argument("--content",required=True); a.add_argument("--severity",default="P2",choices=["P0","P1","P2","P3"]); a.set_defaults(fn=add_feedback)
    for name,fn in [("digest",digest),("test",test),("status",status),("collect",collect)]: sub.add_parser(name).set_defaults(fn=fn)
    a=sub.add_parser("plan"); a.add_argument("--dispatch", action="store_true"); a.set_defaults(fn=plan)
    a=sub.add_parser("select"); a.add_argument("issue_ids",nargs="+",help="例如 ISSUE-001"); a.set_defaults(fn=select)
    args=p.parse_args(); sys.stdout.reconfigure(encoding="utf-8", errors="replace"); return args.fn(args) or 0
if __name__ == "__main__": raise SystemExit(main())

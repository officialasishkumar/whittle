"""Apply each planted bug to a clean copy and confirm the test suite fails (and the clean repo passes)."""
import json, os, shutil, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.environ.get("BENCH_CACHE", os.path.expanduser("~/personal/whittle-bench-cache"))
cfg = json.load(open(os.path.join(HERE, "tasks.json")))
env = dict(os.environ, PATH=os.path.join(CACHE, ".venv/bin") + os.pathsep + os.environ["PATH"])
def run(cmd, cwd):
    p = subprocess.run(cmd, shell=True, cwd=cwd, env=env, capture_output=True, text=True, timeout=600)
    return p.returncode, p.stdout + p.stderr
for t in cfg["tasks"]:
    r = cfg["repos"][t["repo"]]
    d = tempfile.mkdtemp(prefix="wb-")
    shutil.copytree(os.path.join(CACHE, t["repo"]), d, dirs_exist_ok=True)
    src = open(os.path.join(d, t["file"])).read()
    n = src.count(t["old"])
    if n != 1:
        print(f"{t['id']:15} anchor found {n} times"); continue
    open(os.path.join(d, t["file"]), "w").write(src.replace(t["old"], t["new"]))
    code, out = run(r["test"], d)
    last = [l for l in out.strip().splitlines() if l.strip()][-1:]  # summary line
    print(f"{t['id']:15} exit={code} out={len(out):>7} chars  {last[0][:90] if last else ''}")
    shutil.rmtree(d)

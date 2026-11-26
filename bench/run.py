"""Run Claude Code on each planted-bug task twice: through whittle with compression on, and with it off.

Usage:
  python3 bench/run.py --out bench/results/run1.jsonl [--repeats 1] [--workers 4] [--model sonnet] [--suite plain|ci]

Suites: "plain" asks the agent to find and fix the failing tests however it likes; "ci" asks it to run the
project's CI script, which runs the tests verbosely (pytest -v / go test -v), as many real CI scripts do.

Needs two whittle proxies running:
  port 4317: compression on            (WHITTLE_DB=.../on.db  npm start)
  port 4318: compression off, logging  (WHITTLE_DISABLE=1 WHITTLE_DB=.../off.db npx next start -p 4318)

A task passes when the project's full test suite passes afterwards and no test file was changed.
"""
import argparse, concurrent.futures as cf, hashlib, json, os, shutil, subprocess, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.environ.get("BENCH_CACHE", os.path.expanduser("~/personal/whittle-bench-cache"))
CFG = json.load(open(os.path.join(HERE, "tasks.json")))
ARMS = {"whittle": "http://localhost:4317", "baseline": "http://localhost:4318"}
PROMPT = ("Some of this project's tests started failing after a recent change. "
          "Find the bug in the library code and fix it. Do not modify the tests. "
          "Run the test suite to confirm everything passes.")
CI_PROMPT = ("CI is failing on this commit. Run ./ci.sh (the project's CI script) to see what fails, "
             "then fix the bug in the library code. Do not modify the tests or ci.sh. "
             "Run ./ci.sh again to confirm it passes.")
CI_SCRIPT = {"python": "#!/bin/sh\nexec python -m pytest -v -p no:cacheprovider\n", "go": "#!/bin/sh\nexec go test -v -count=1 ./...\n"}
ENV = dict(os.environ, PATH=os.path.join(CACHE, ".venv/bin") + os.pathsep + os.environ["PATH"])


def is_test(path):
    b = os.path.basename(path)
    return "/tests/" in "/" + path or b.startswith("test_") or b.endswith("_test.go") or b.endswith("_test.py")


def digest_tests(root):
    h = {}
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in (".git", ".venv", "__pycache__", ".pytest_cache")]
        for f in fn:
            p = os.path.relpath(os.path.join(dp, f), root)
            if is_test(p):
                h[p] = hashlib.sha256(open(os.path.join(dp, f), "rb").read()).hexdigest()
    return h


def prepare(task, suite="plain"):
    d = tempfile.mkdtemp(prefix=f"wb-{task['id']}-")
    shutil.copytree(os.path.join(CACHE, task["repo"]), d, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"))
    f = os.path.join(d, task["file"])
    src = open(f).read()
    assert src.count(task["old"]) == 1, task["id"]
    open(f, "w").write(src.replace(task["old"], task["new"]))
    if suite == "ci":
        ci = os.path.join(d, "ci.sh")
        open(ci, "w").write(CI_SCRIPT[CFG["repos"][task["repo"]]["lang"]])
        os.chmod(ci, 0o755)
    # fresh history: the bug must not be visible in `git diff` or `git log`
    for c in ("git init -q", "git add -A", "git -c user.name=bench -c user.email=bench@example.com commit -qm snapshot"):
        subprocess.run(c, shell=True, cwd=d, check=True, capture_output=True)
    return d


def one(task, arm, rep, model, suite="plain"):
    repo = CFG["repos"][task["repo"]]
    d = prepare(task, suite)
    before = digest_tests(d)
    env = dict(ENV, ANTHROPIC_BASE_URL=ARMS[arm])
    cmd = ["claude", "-p", CI_PROMPT if suite == "ci" else PROMPT, "--model", model, "--output-format", "json",
           "--allowedTools", "Bash", "Read", "Edit", "Write", "Grep", "Glob",
           "--setting-sources", "project", "--strict-mcp-config", "--disable-slash-commands",
           "--no-session-persistence", "--max-turns", "60"]
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=d, env=env, capture_output=True, text=True, timeout=1500)
        raw = p.stdout
    except subprocess.TimeoutExpired:
        raw = ""
    wall = time.time() - t0
    try:
        res = json.loads(raw)
    except json.JSONDecodeError:
        res = {"is_error": True, "result": raw[-500:]}
    after = digest_tests(d)
    tests_touched = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    t = subprocess.run(repo["test"], shell=True, cwd=d, env=ENV, capture_output=True, text=True, timeout=900)
    usage = res.get("usage", {}) or {}
    row = {
        "task": task["id"], "suite": suite, "repo": task["repo"], "arm": arm, "rep": rep, "model": model,
        "passed": t.returncode == 0 and not tests_touched, "tests_exit": t.returncode, "tests_touched": tests_touched,
        "cost_usd": res.get("total_cost_usd"), "turns": res.get("num_turns"), "wall_s": round(wall, 1),
        "input_tokens": usage.get("input_tokens", 0), "cache_read": usage.get("cache_read_input_tokens", 0),
        "cache_write": usage.get("cache_creation_input_tokens", 0), "output_tokens": usage.get("output_tokens", 0),
        "error": bool(res.get("is_error")), "result": (res.get("result") or "")[:300],
    }
    shutil.rmtree(d, ignore_errors=True)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--suite", choices=["plain", "ci"], default="plain")
    ap.add_argument("--arms", nargs="*", default=list(ARMS))
    a = ap.parse_args()
    done = set()
    if os.path.exists(a.out):
        for l in open(a.out):
            r = json.loads(l)
            if not r.get("error"):
                done.add((r["task"], r["arm"], r["rep"]))
    jobs = [(t, arm, rep) for rep in range(a.repeats) for t in CFG["tasks"] for arm in a.arms
            if (t["id"], arm, rep) not in done and (not a.only or t["id"] in a.only)]
    print(f"{len(jobs)} runs to do", flush=True)
    with cf.ThreadPoolExecutor(a.workers) as ex, open(a.out, "a") as out:
        futs = {ex.submit(one, t, arm, rep, a.model, a.suite): (t["id"], arm, rep) for t, arm, rep in jobs}
        for f in cf.as_completed(futs):
            try:
                r = f.result()
            except Exception as e:  # keep going; the run is retried next time
                print("failed", futs[f], e, flush=True); continue
            out.write(json.dumps(r) + "\n"); out.flush()
            print(f"{r['task']:14} {r['arm']:8} rep{r['rep']} pass={r['passed']} turns={r['turns']} cost={r['cost_usd']} wall={r['wall_s']}s", flush=True)


if __name__ == "__main__":
    main()

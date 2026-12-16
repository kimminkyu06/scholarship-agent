"""experiments.py의 실험을 실제 모델로 실행 (요금 발생 가능).

실행마다 프로젝트를 임시 폴더에 복사하고 그 안의 data/student_db.json만 바꾸므로 모든 실험이 같은 초기 상태에서 시작함.
원본 DB와 .env는 건드리지 않음(키는 환경 변수로만 넘김). 로그는 evidence/<폴더>/<ID>_<종류>_r<회차>__<실행ID>.jsonl 로 모음.
사용: python3 run_experiments.py round4                      제안 시스템·싱글 에이전트를 24개 입력으로 1회씩
      python3 run_experiments.py round4 --reps 3 --jobs 4    3회 반복, 4개씩 동시 실행
      python3 run_experiments.py round4 --only T03-1 T08 --variants multi
"""
import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dotenv import load_dotenv

from experiments import ALL_CASES, EXPERIMENTS
from summarize_results import judge, summarize

ROOT = Path(__file__).resolve().parent
TIMEOUT = 600  # 한 실행의 상한(초). 넘으면 MCP 서버까지 함께 종료하고 실패로 기록


def set_values(data, changes):
    for path, value in changes.items():
        *parents, last = path.split(".")
        target = data
        for key in parents:
            target = target[key]
        target[last] = value


def command(variant, test):
    if variant in ("single", "rag_only"):
        return ["baseline.py", "--mode", variant, "--message", test["message"]]
    extra = ["--no-style"] if variant == "multi_no_style" else []
    return ["project.py", "--decision", test["decision"], "--message", test["message"], *extra]


def run_one(test_id, variant, rep, out_dir):
    test = ALL_CASES[test_id]
    name = f"{test_id}_{variant}_r{rep}"
    with tempfile.TemporaryDirectory(prefix="hanbit_") as tmp:
        work = Path(tmp)
        for f in ROOT.glob("*.py"):
            shutil.copy(f, work)
        shutil.copytree(ROOT / "data", work / "data")
        db = work / "data/student_db.json"
        data = json.loads(db.read_text(encoding="utf-8"))
        set_values(data, test["db"])
        db.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        if test["broken"]:
            db.unlink()
        proc = subprocess.Popen([sys.executable, *command(variant, test)], cwd=work, env=os.environ, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            _, err = proc.communicate(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            _, err = proc.communicate()
        logs = list((work / "results").glob("*.jsonl")) if (work / "results").exists() else []
        if not logs:
            return f"{name}: 로그 없음. 오류 마지막 줄: {err.strip().splitlines()[-1:]}"
        target = out_dir / f"{name}__{logs[0].stem}.jsonl"
        shutil.copy(logs[0], target)
    s = summarize(target)
    ok, reasons = judge(test, s)
    return f"{'통과' if ok else '실패'} {name} {s['route'] or '-'}/{s['status']} {s['seconds']}초 {' / '.join(reasons)}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder")
    parser.add_argument("--only", nargs="+", choices=list(ALL_CASES), default=list(EXPERIMENTS))
    parser.add_argument("--variants", nargs="+", default=["multi", "single"],
                        choices=["multi", "single", "multi_no_style", "rag_only"])
    parser.add_argument("--reps", type=int, default=1)
    parser.add_argument("--first-rep", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    out_dir = ROOT / "evidence" / args.folder
    out_dir.mkdir(parents=True, exist_ok=True)
    # 시간대에 따른 응답 속도 차이가 한쪽에 몰리지 않게 종류를 번갈아 실행
    jobs = [(t, v, r) for r in range(args.first_rep, args.first_rep + args.reps) for t in args.only for v in args.variants]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for line in pool.map(lambda j: run_one(*j, out_dir), jobs):
            print(line, flush=True)

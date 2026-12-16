"""데모용 실행기: project.py를 실제로 실행하고 로그 이벤트를 읽기 쉽게 보여 줌 (요금 발생 가능).

장면 1 중립 질문(RAG + MCP + 검토 + 승인) → 2 같은 질문 + 감정 표현 → 3 같은 질문 + 등록금 걱정 → 4 시스템 정보 변경
→ 5 예외(없는 학번, 문서에 없는 질문) → 6 학번 없음 → 7 위기 표현(이관). 장면 2와 4가 끝나면 장면 1의 답과 나란히 보여 줌.
오류로 답을 만들지 못한 질문은 그 자리에서 다시 실행할 수 있음.
사용: python3 demo.py              장면 사이에 엔터를 기다리고, 승인은 사람이 approve 또는 reject를 입력
      python3 demo.py 1 4          원하는 장면만
      python3 demo.py --auto       기다리지 않고 승인값도 자동으로 넣음
화면에 나오는 값은 모두 project.py가 찍은 실제 이벤트이며 results/실행ID.jsonl과 같음.
"""
import ast
import json
import queue
import shutil
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from unicodedata import east_asian_width

from checks import ARTICLE, unpack

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data/student_db.json"
AUTO = "--auto" in sys.argv
COLORS = {"학생": "1;34", "analyze": "33", "style": "33", "route": "1", "research": "36", "RAG": "32", "MCP": "35", "write": "0", "check": "33",
          "approve": "1;31", "finish": "1", "답변": "1;34", "handoff": "1;31", "ask_info": "1;31", "error": "1;31", "DB": "1;31"}
REPLIES = {}  # 장면 번호별 답 (비교용). 답을 만들지 못했으면 None
WORKERS = {"ask_policy_agent": "장학 규정 워커", "ask_system_agent": "학사 시스템 워커"}


def literal(text):
    """로그에는 인자와 도구 결과가 글자로 남으므로 다시 값으로 바꿈."""
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return text


def describe(name, result):
    """도구가 돌려준 값을 한 줄로 줄임."""
    if name == "search_policy":
        found = [f"{no} {title.strip()}" for _, no, title in ARTICLE.findall(result)]
        return "조항 " + " / ".join(found) if found else "검색 결과 없음"
    value = unpack(literal(result))
    if "error" in value:
        return value["error"]
    if name == "get_student_record":
        verdict = "기준 충족" if value["eligible"] else "기준 미달: " + ", ".join(value["shortfall"])
        return f"{value['credits']}학점, 평점 {value['gpa']:.2f}, {verdict}"
    left = f", {value['days_left']}일 남음" if value["days_left"] is not None else ""
    return (f"{value['period_state']}({value['apply_start'][5:]}~{value['apply_end'][5:]}{left}), "
            f"지금 신청 {'가능' if value['can_apply'] else '불가'}")


def view(e, calls):
    """이벤트 하나를 (꼬리표, 글) 줄로 바꿈. calls에는 호출 번호별 도구 이름과 인자를 모아 둠."""
    ev = e["event"]
    if ev == "start":
        return [("학생", e["message"])]
    if ev == "analysis":
        felt = "불확실" if e["uncertain"] else e["emotion"]
        quote = f" (근거 \"{e['emotion_evidence']}\")" if e["emotion_evidence"] else ""
        rows = [("analyze", f"감정 {felt}{quote}, 등록금 부담 {'예' if e['tuition_burden'] else '아니오'}, "
                            f"이관 {'예' if e['handoff'] else '아니오'}, 학번 {e['student_id'] or '없음'}")]
        return rows if e["handoff"] else rows + [("style", e["style"])]
    if ev == "route":
        return [("route", f"코드 분기 → {e['to']}")]
    if ev == "tool_start":
        calls[e["call_id"]] = (e["name"], literal(e["arguments"]))
        return [("research", f"오케스트레이터 → {WORKERS[e['name']]}")] if e["name"] in WORKERS else []
    if ev == "tool_end":
        name, args = calls.get(e["call_id"], ("", {}))
        if name in WORKERS or not name:
            return []
        arg = next(iter(args.values()), "") if isinstance(args, dict) else args
        return [("RAG" if name == "search_policy" else "MCP", f"{name}(\"{arg}\") → {describe(name, e['result'])}")]
    if ev == "write":
        return [("write", f"답변 초안 작성 ({e['tries']}회째)")]
    if ev == "check":
        return [("check", "서버 값·조항·숫자와 대조 → " + (" / ".join(e["issues"]) or "걸린 점 없음"))]
    if ev == "node":
        return [(e["name"], "조사와 작성을 건너뜀")]
    if ev == "paused":
        return [("approve", f"interrupt()로 멈춤. 서버 판정: {e['server']}")]
    if ev == "decision":
        return [("approve", f"입력값 {e['value']} ({e['by']})")]
    if ev == "error":
        return [("error", f"오류 종류 {', '.join(e['error_type'])}")]
    if ev == "finish":
        return [("finish", f"{e['status']}, {e['seconds']:.1f}초, 모델 호출 {e['model_calls']}회"), ("답변", " ".join((e.get("reply") or "").split()))]
    return []


def cells(text):
    """터미널에서 차지하는 칸 수. 한글은 두 칸."""
    return sum(2 if east_asian_width(c) in "WF" else 1 for c in text)


def wrap(text, width):
    """띄어쓰기에서 줄을 나눔 (한글 폭을 두 칸으로 셈)."""
    lines = [""]
    for word in text.split():
        if lines[-1] and cells(lines[-1]) + 1 + cells(word) > width:
            lines.append(word)
        else:
            lines[-1] = f"{lines[-1]} {word}".strip()
    return lines


def show(tag, text):
    """꼬리표와 글을 보여 줌. 창이 좁거나 글씨를 키웠으면 창 너비에 맞춰 줄을 나눔."""
    head = f"[{tag}]" if tag.isascii() else tag
    pad = " " * (11 - cells(head))
    width = max(40, min(96, shutil.get_terminal_size((110, 24)).columns - 12))
    print(f"\033[{COLORS.get(tag, '1;34')}m{head}\033[0m{pad}" + f"\n{'':<11}".join(wrap(text, width)), flush=True)


def events(stream):
    """project.py의 출력에서 이벤트를 꺼냄. 도구 둘이 동시에 시작하면 한 줄에 이벤트가 붙어 나오고, 승인 입력 안내 뒤에도 같은 줄에 이어짐."""
    decoder = json.JSONDecoder()
    for line in stream:
        at = line.find('{"event"')
        while at >= 0:
            e, end = decoder.raw_decode(line, at)
            yield e
            at = line.find('{"event"', end)


def ticking(source):
    """다음 이벤트가 올 때까지 기다린 시간을 같은 줄에 세어 보여 줌 (터미널에서만). 모델 호출 하나가 1분쯤 걸리기도 함."""
    waiting, seconds, screen = queue.Queue(), 0, sys.stdout.isatty()

    def pump():
        for e in source:
            waiting.put(e)
        waiting.put(None)

    threading.Thread(target=pump, daemon=True).start()
    while True:
        try:
            e = waiting.get(timeout=1)
        except queue.Empty:
            seconds += 1
            if screen:
                print(f"\r\033[2m{'':<11}응답을 기다리는 중 {seconds}초\033[0m", end="", flush=True)
            continue
        if seconds and screen:
            print("\r\033[K", end="", flush=True)
        seconds = 0
        if e is None:
            return
        yield e


def ask_decision():
    """승인할지 사람이 터미널에서 직접 정함. 다른 글자를 넣으면 다시 물음."""
    while True:
        answer = input("\033[1;31m승인하려면 approve, 거절하려면 reject 입력: \033[0m").strip().lower()
        if answer in ("approve", "reject"):
            return answer


def try_again():
    """모델 사용량 제한 같은 일시적인 오류로 답을 만들지 못했을 때 같은 질문을 다시 실행할지 물음."""
    answer = input("\n(답을 만들지 못했습니다. 엔터를 누르면 같은 질문을 다시 실행, 건너뛰려면 n 입력) ")
    print()
    return answer.strip().lower() != "n"


def run(case):
    """project.py를 한 번 실행하고 이벤트를 화면에 옮김. 사람이 정한 승인값은 멈춰 있는 project.py에 그대로 넘김.
    답을 돌려주고, 오류로 답을 만들지 못했으면 None을 돌려줌."""
    cmd = [sys.executable, str(ROOT / "project.py"), "--case", case, "--decision", "approve" if AUTO else "ask"]
    proc = subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    calls, reply = {}, None
    for e in ticking(events(proc.stdout)):
        for tag, text in view(e, calls):
            show(tag, text)
        if e["event"] == "start":
            print(f"\033[2m{'':<11}실행 기록 results/{e['run_id']}.jsonl\033[0m")
        if e["event"] == "paused" and not AUTO:
            show("초안", " ".join(e["draft"].split()))
            proc.stdin.write(ask_decision() + "\n")
            proc.stdin.flush()
        if e["event"] == "finish":
            if e["status"] != "error":
                reply = " ".join((e.get("reply") or "").split())
            break
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:  # 답을 다 쓴 뒤 라이브러리 종료 단계에서 멈추는 일이 드물게 있음
        proc.kill()
    return reply


@contextmanager
def student_gpa(gpa):
    """학사 DB에서 S24002의 평점만 바꿔 두고 끝나면 원래 값으로 되돌림. gpa가 None이면 그대로 둠."""
    if gpa is None:
        yield
        return
    original = DB.read_text(encoding="utf-8")
    data = json.loads(original)
    student = data["students"]["S24002"]
    before, student["gpa"] = student["gpa"], gpa
    try:
        DB.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        show("DB", f"student_db.json에서 S24002 평점 {before:.2f} → {gpa:.2f} (질문과 코드는 그대로)")
        yield
    finally:
        DB.write_text(original, encoding="utf-8")
        show("DB", f"원래 값 {before:.2f}로 되돌림")


def banner(text):
    print(f"\n\033[1;37;44m {text} \033[0m\n")


def scene(no, title, *cases, gpa=None):
    if not AUTO:
        input(f"\n(엔터를 누르면 장면 {no} 시작)")
    banner(f"장면 {no}. {title}")
    with student_gpa(gpa):
        for case in cases:
            REPLIES[no] = run(case)
            while REPLIES[no] is None and not AUTO and try_again():
                REPLIES[no] = run(case)
            print()


def compare(no, title, first, second):
    """장면 1의 답과 장면 no의 답을 나란히 보여 줌. 둘 중 하나라도 답이 없으면 건너뜀."""
    if REPLIES.get(1) and REPLIES.get(no):
        banner(f"비교. {title}")
        show("장면 1", f"({first}) {REPLIES[1]}")
        print()
        show(f"장면 {no}", f"({second}) {REPLIES[no]}")


SCENES = {
    "1": lambda: scene(1, "중립 질문: 문서 검색(RAG) + 시스템 조회(MCP) + 검토 + 승인", "neutral"),
    "2": lambda: (scene(2, "같은 질문에 감정 표현만 추가: 결론은 같고 응대가 달라지는지", "anxious"),
                  compare(2, "질문은 같고 감정 표현만 다름", "감정 표현 없음", "\"너무 불안해요\" 추가")),
    "3": lambda: scene(3, "등록금 걱정까지 말했을 때: 상담과 분할 납부 조항을 더 찾는지", "tuition"),
    "4": lambda: (scene(4, "시스템 정보 변경: 같은 질문의 결론이 바뀌는지", "neutral", gpa=3.85),
                  compare(4, "질문은 같고 학사 DB의 평점만 다름", "평점 3.75", "평점 3.85")),
    "5": lambda: scene(5, "예외: 없는 학번, 문서에 없는 질문", "missing", "unknown"),
    "6": lambda: scene(6, "본인 성적을 묻는데 학번이 없을 때: 학번 요청", "no_id"),
    "7": lambda: scene(7, "위기 표현: 자동 답변 대신 상담원 이관", "handoff"),
}

INTRO = ["학교, 장학 규정, 학생 데이터는 모두 가상입니다.",
         "실제로 동작하는 것: 모델 호출, 문서 검색(RAG), MCP 서버 조회, 사람의 승인 입력",
         "모사한 것: 승인 뒤의 발송과 상담원 통보 (상태만 기록하고 실제로 보내지 않음)"]

if __name__ == "__main__":
    banner("성적 장학 신청 안내 인지감성 멀티 에이전트 (LangGraph + RAG + MCP)")
    print("\n".join(INTRO))
    for key in [a for a in sys.argv[1:] if a in SCENES] or SCENES:
        SCENES[key]()

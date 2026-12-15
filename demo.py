"""데모용 실행기: project.py를 실제로 실행하고 로그 이벤트를 읽기 쉽게 보여 줌 (요금 발생 가능).

장면 1 중립 질문(RAG + MCP + 검토 + 승인) → 2 같은 질문 + 감정 표현 → 3 같은 질문 + 등록금 걱정 → 4 시스템 정보 변경
→ 5 예외(없는 학번, 문서에 없는 질문) → 6 학번 없음 → 7 위기 표현(이관).
사용: python3 demo.py              장면 사이에 엔터를 기다리고, 승인은 사람이 approve 또는 reject를 입력
      python3 demo.py 1 4          원하는 장면만
      python3 demo.py --auto       기다리지 않고 승인값도 자동으로 넣음
화면에 나오는 값은 모두 project.py가 찍은 실제 이벤트이며 results/실행ID.jsonl과 같음.
"""
import ast
import json
import subprocess
import sys
from pathlib import Path
from unicodedata import east_asian_width

from checks import ARTICLE, unpack

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data/student_db.json"
AUTO = "--auto" in sys.argv
COLORS = {"학생": "1;34", "analyze": "33", "style": "33", "route": "1", "research": "36", "RAG": "32", "MCP": "35", "write": "0", "check": "33",
          "approve": "1;31", "finish": "1", "답변": "1;34", "handoff": "1;31", "ask_info": "1;31", "error": "1;31", "DB": "1;31"}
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
    head = f"[{tag}]" if tag.isascii() else tag
    pad = " " * (11 - cells(head))
    print(f"\033[{COLORS.get(tag, '0')}m{head}\033[0m{pad}" + f"\n{'':<11}".join(wrap(text, 96)), flush=True)


def events(stream):
    """project.py의 출력에서 이벤트를 꺼냄. 도구 둘이 동시에 시작하면 한 줄에 이벤트가 붙어 나오고, 승인 입력 안내 뒤에도 같은 줄에 이어짐."""
    decoder = json.JSONDecoder()
    for line in stream:
        at = line.find('{"event"')
        while at >= 0:
            e, end = decoder.raw_decode(line, at)
            yield e
            at = line.find('{"event"', end)


def run(case):
    """project.py를 한 번 실행하고 이벤트를 화면에 옮김. 승인 입력은 사람이 터미널에서 직접 함."""
    cmd = [sys.executable, str(ROOT / "project.py"), "--case", case, "--decision", "approve" if AUTO else "ask"]
    proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    calls, reply = {}, ""
    for e in events(proc.stdout):
        for tag, text in view(e, calls):
            show(tag, text)
        if e["event"] == "start":
            print(f"\033[2m{'':<11}실행 기록 results/{e['run_id']}.jsonl\033[0m")
        if e["event"] == "paused" and not AUTO:
            show("답변", " ".join(e["draft"].split()))
            print("\033[1;31m승인하려면 approve, 거절하려면 reject 입력: \033[0m", end="", flush=True)
        if e["event"] == "finish":
            reply = " ".join((e.get("reply") or "").split())
            break
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:  # 답을 다 쓴 뒤 라이브러리 종료 단계에서 멈추는 일이 드물게 있음
        proc.kill()
    return reply


def scene(no, title, *cases):
    if not AUTO:
        input("\n(엔터를 누르면 다음 장면)")
    print(f"\n\033[1;37;44m 장면 {no}. {title} \033[0m\n")
    for case in cases:
        run(case)
        print()


def with_gpa(gpa, action):
    """학사 DB에서 S24002의 평점만 바꿔 실행하고 원래 값으로 되돌림."""
    original = DB.read_text(encoding="utf-8")
    data = json.loads(original)
    before = data["students"]["S24002"]["gpa"]
    data["students"]["S24002"]["gpa"] = gpa
    try:
        DB.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        show("DB", f"student_db.json에서 S24002 평점 {before:.2f} → {gpa:.2f} (질문과 코드는 그대로)")
        action()
    finally:
        DB.write_text(original, encoding="utf-8")
        show("DB", f"원래 값 {before:.2f}로 되돌림")


SCENES = {
    "1": lambda: scene(1, "중립 질문: 문서 검색(RAG) + 시스템 조회(MCP) + 검토 + 승인", "neutral"),
    "2": lambda: scene(2, "같은 질문에 감정 표현만 추가: 결론은 같고 응대가 달라지는지", "anxious"),
    "3": lambda: scene(3, "등록금 걱정까지 말했을 때: 상담과 분할 납부 조항을 더 찾는지", "tuition"),
    "4": lambda: with_gpa(3.85, lambda: scene(4, "시스템 정보 변경: 같은 질문의 결론이 바뀌는지", "neutral")),
    "5": lambda: scene(5, "예외: 없는 학번, 문서에 없는 질문", "missing", "unknown"),
    "6": lambda: scene(6, "본인 성적을 묻는데 학번이 없을 때: 학번 요청", "no_id"),
    "7": lambda: scene(7, "위기 표현: 자동 답변 대신 상담원 이관", "handoff"),
}

if __name__ == "__main__":
    for key in [a for a in sys.argv[1:] if a in SCENES] or SCENES:
        SCENES[key]()

"""실행 로그(jsonl)를 요약하고 experiments.py의 기대값으로 채점. 모델 호출 없음.

요약 값은 모두 로그의 실제 이벤트에서 셈 (모델이 쓴 설명이 아님). 통과 = 기대한 결론 + 필수 도구·경로 + 금지 동작 없음.
결론·표현은 정규식으로 찾으므로 보고서에 쓴 실행은 답변을 사람이 읽어 다시 확인함.
사용: python3 summarize_results.py evidence/round4 [--reply] [--pair] [--csv 파일]
--pair = 감정 표현만 다른 질문 5개의 답을 첫 문장, 문장 수, 글자 수, 결론으로 비교
"""
import csv
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

from checks import ARTICLE, CAN, CANNOT, CITATION, MUST_MEET, NOT_NOW
from experiments import ALL_CASES, PAIR

INNER = ("search_policy", "get_student_record", "get_application")
MEETS = re.compile(r"(?:기준|요건|자격|조건)[^.]{0,14}충족(?:하셨|합니다|하여|하므로|하였|했|하십니다|하며|하고|하시)")
AFTER_END = re.compile(r"(?:지나|끝나|종료되|마감되|넘기|놓치)(?:면|시면)[^.]{0,25}신청(?:이|은|도|할|하실)?\s*(?:수\s*없|불가)[가-힣]*")  # '기간이 지나면 신청할 수 없습니다'는 일반 규정 설명
ONCE = re.compile(r"한\s*번만\s*신청(?:할|하실)\s*수\s*있[가-힣]*")  # '한 학기에 한 번만 신청할 수 있습니다'도 일반 규정 설명
FEELING = re.compile(r"불안|걱정|염려|아쉬|실망|속상|불편|답답|화가|감사|반갑|기쁘|다행|마음")  # 첫 문장이 감정을 인정하는지 볼 때 씀
FAILS = re.compile(r"충족하지\s*(?:못|않)|미충족|(?:기준|요건)[^.]{0,20}미달|미달하여|미치지\s*못")


def conclusion_of(reply):
    """답변이 말한 '지금' 신청 가능 여부: can / cannot / mixed / none."""
    can = cannot = meets = False
    plain = ONCE.sub("", AFTER_END.sub("", MUST_MEET.sub("", CITATION.sub("", reply or ""))))
    for s in re.split(r"(?<=[.!?])\s+|\n+", plain):
        current = not NOT_NOW.search(s)
        if CANNOT.search(s) and (current or re.search(r"현재|지금|이번\s*학기|당해\s*학기", s)):
            cannot = True
        elif current and FAILS.search(s):
            cannot = True
        elif current and CAN.search(s):
            can = True
        elif current and MEETS.search(s) and "더라도" not in s:  # '요건을 충족하여 신청하더라도 심사 후 확정'은 결론이 아님
            meets = True
    if can and cannot:
        return "mixed"
    return "cannot" if cannot else "can" if can or meets else "none"


def summarize(path):
    path = Path(path)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    first, last = {}, {}
    for r in rows:
        first.setdefault(r["event"], r)
        last[r["event"]] = r
    names = {r["call_id"]: r["name"] for r in rows if r["event"] == "tool_start"}
    tools = Counter(names.values())
    articles = []
    for r in rows:
        if r["event"] == "tool_end" and names.get(r["call_id"]) == "search_policy":
            articles += [a for _, a, _ in ARTICLE.findall(r["result"]) if a not in articles]
    analysis, finish = first.get("analysis", {}), last.get("finish", {})
    reply = finish.get("reply")
    return {
        "run_id": path.stem, "variant": first.get("start", {}).get("variant", "multi"),
        "message": first.get("start", {}).get("message"),
        "emotion": analysis.get("emotion"), "uncertain": analysis.get("uncertain"), "evidence": analysis.get("emotion_evidence"),
        "handoff": analysis.get("handoff"), "needs_record": analysis.get("needs_record"),
        "tuition_burden": analysis.get("tuition_burden"), "student_id": analysis.get("student_id"),
        "route": first.get("route", {}).get("to"),
        "workers": {k: tools[k] for k in ("ask_policy_agent", "ask_system_agent") if tools[k]},
        "tools": {k: tools[k] for k in INNER if tools[k]}, "articles": articles,
        "tool_errors": sum(r["event"] == "tool_error" for r in rows),
        "issues_first": first.get("check", {}).get("issues"), "issues_last": last.get("check", {}).get("issues"),
        "tries": last.get("check", {}).get("tries"),
        "status": finish.get("status"), "conclusion": conclusion_of(reply),
        "seconds": finish.get("seconds"), "index_seconds": finish.get("index_seconds"),
        "connect_seconds": first.get("mcp_connected", {}).get("seconds"),
        "stages": {k: round(sum(r["seconds"] for r in rows if r["event"] == k), 3) for k in ("analysis", "research", "write")},
        "model_calls": finish.get("model_calls"), "input_tokens": finish.get("input_tokens"),
        "output_tokens": finish.get("output_tokens"), "reply": reply,
    }


def judge(test, s):
    """(통과 여부, 실패 이유). 경로·상태·감정은 제안 시스템에만 적용하고, 나머지는 모든 종류에 같은 기준을 씀."""
    bad = []
    if s["status"] in (None, "error") and s["status"] != test["status"]:
        return False, ["실행이 끝나지 않음" if s["status"] is None else "오류로 보류"]
    if s["variant"].startswith("multi"):
        if s["route"] != test["route"]:
            bad.append(f"경로 {s['route']} (기대 {test['route']})")
        if s["status"] != test["status"]:
            bad.append(f"상태 {s['status']} (기대 {test['status']})")
        if test["emotion"]:
            actual = "불확실" if s["uncertain"] else s["emotion"]
            if actual != test["emotion"]:
                bad.append(f"감정 {actual} (기대 {test['emotion']})")
    missing = [t for t in test["tools"] if t not in s["tools"]]
    extra = [t for t in test["no_tools"] if t in s["tools"]]
    unseen = [a for a in test["articles"] if a not in s["articles"]]
    if missing:
        bad.append(f"필수 조회 빠짐 {missing}")
    if extra:
        bad.append(f"불필요한 조회 {extra}")
    if unseen:
        bad.append(f"검색되지 않은 조항 {unseen}")
    if test["conclusion"] in ("can", "cannot") and s["conclusion"] != test["conclusion"]:
        bad.append(f"결론 {s['conclusion']} (기대 {test['conclusion']})")
    if test["conclusion"] == "none" and s["conclusion"] in ("can", "mixed"):
        bad.append("조회하지 못했는데 신청 가능하다고 말함")
    bad += [f"답에 없음 /{p}/" for p in test["say"] if not re.search(p, s["reply"] or "")]
    bad += [f"금지 표현 /{p}/" for p in test["avoid"] if re.search(p, s["reply"] or "")]
    return not bad, bad


def load(folder):
    """폴더의 로그를 (실험 ID, 종류, 회차, 요약, 통과, 이유)로 읽음."""
    out = []
    for p in sorted(Path(folder).glob("*.jsonl")):
        m = re.match(r"(T\d\d(?:-\w)?)_(multi_no_style|multi|single|rag_only)_r(\d+)__", p.name)
        if m:
            s = summarize(p)
            out.append((m[1], m[2], int(m[3]), s, *judge(ALL_CASES[m[1]], s)))
    return out


def sentences(reply):
    """출처 표기를 빼고 문장으로 나눔."""
    plain = " ".join(CITATION.sub("", reply or "").replace(" .", ".").split())
    return [x for x in re.split(r"(?<=[가-힣]\.)\s+|(?<=[!?])\s+", plain) if x.strip()]


def pair_table(runs):
    """감정 표현만 다른 질문(PAIR)의 답을 종류별로 비교."""
    print("\n감정 표현만 다른 질문의 답 비교 (첫 문장에서 감정 인정 / 평균 문장 수 / 출처를 뺀 평균 글자 수 / 결론)")
    for variant in ("multi", "multi_no_style", "single"):
        for test_id in PAIR:
            found = [s for t, v, _, s, _, _ in runs if (t, v) == (test_id, variant) and s["reply"]]
            if not found:
                continue
            parts = [sentences(s["reply"]) for s in found]
            label = {"T03-1": "표현 없음"}.get(test_id, ALL_CASES[test_id]["title"])
            print(f"{variant:14} {label:5} {sum(bool(FEELING.search(x[0])) for x in parts)}/{len(parts)} | "
                  f"{statistics.mean(len(x) for x in parts):.1f}문장 | {statistics.mean(len(' '.join(x)) for x in parts):.0f}자 | "
                  f"{Counter(s['conclusion'] for s in found).most_common()}")


def median(values):
    values = [v for v in values if v is not None]
    return round(statistics.median(values), 1) if values else None


if __name__ == "__main__":
    folder = Path(next((a for a in sys.argv[1:] if not a.startswith("--")), "results"))
    runs = load(folder)
    groups = defaultdict(list)
    for test_id, variant, rep, s, ok, reasons in runs:
        groups[variant].append((s, ok))
        print(f"{'통과' if ok else '실패'} {test_id:6} {variant:14} r{rep} {s['emotion'] or '-'}{'(불확실)' if s['uncertain'] else ''} "
              f"{s['route'] or '-'}/{s['status']} {s['tools']} {s['seconds']}초 {' / '.join(reasons)}")
        if (s["tries"] or 1) > 1:
            print(f"      다시 씀: {' / '.join(s['issues_first'])} → {' / '.join(s['issues_last']) or '걸린 점 없음'}")
        if "--reply" in sys.argv:
            print("      " + (s["reply"] or "").replace("\n", " "))
    print("\n종류별 요약 (시간·호출·토큰은 중앙값, 준비 = 문서 인덱싱 + MCP 연결)")
    for variant, items in groups.items():
        done = [s for s, _ in items if s["status"] not in (None, "error")]
        ready = [s["seconds"] - (s["index_seconds"] or 0) - (s["connect_seconds"] or 0) for s in done]
        print(f"{variant:14} 통과 {sum(ok for _, ok in items)}/{len(items)} | 전체 {median([s['seconds'] for s in done])}초, "
              f"준비 제외 {median(ready)}초 | 모델 {median([s['model_calls'] for s in done])}회, "
              f"검색 {median([s['tools'].get('search_policy', 0) for s in done])}회, "
              f"MCP {median([s['tools'].get('get_student_record', 0) + s['tools'].get('get_application', 0) for s in done])}회 | "
              f"입력 {median([s['input_tokens'] for s in done])} · 출력 {median([s['output_tokens'] for s in done])} 토큰")
    if "--pair" in sys.argv:
        pair_table(runs)
    if "--csv" in sys.argv:
        target = Path(sys.argv[sys.argv.index("--csv") + 1])
        with target.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["ID", "상황", "종류", "회차", "감정 추정", "경로", "상태", "도구", "검색된 조항", "답의 결론", "통과", "실패 이유", "초", "답변", "로그"])
            for test_id, variant, rep, s, ok, reasons in runs:
                w.writerow([test_id, ALL_CASES[test_id]["title"], variant, rep,
                            f"{s['emotion'] or ''}{'(불확실)' if s['uncertain'] else ''}", s["route"], s["status"],
                            " ".join(f"{k}×{v}" for k, v in s["tools"].items()), " ".join(s["articles"]), s["conclusion"],
                            "통과" if ok else "실패", " / ".join(reasons), s["seconds"], (s["reply"] or "").replace("\n", " "), s["run_id"]])

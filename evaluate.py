"""분석 단계와 문서 검색을 따로 떼어 평가 (실제 모델 호출, 요금 발생 가능).

문장과 기대 라벨(eval/*.json)은 실행 전에 정한 것이며 여러 사람이 매긴 정답이 아님. 실제 학생의 감정을 얼마나 맞히는지 재는 시험이 아님.
사용: python3 evaluate.py emotion --out evidence/round4 --reps 3
      python3 evaluate.py search --out evidence/round4
      python3 evaluate.py handoff --out evidence/round4 --reps 3   (위기·과장 문장을 싱글 에이전트에 넣어 비교)
      python3 evaluate.py check --out evidence/round4   (저장된 답에 오류를 넣어 check 노드의 규칙이 찾는지 확인. 모델 호출 없음)
emotion과 handoff는 끝난 문장부터 파일에 적으므로, 서버 오류로 멈추면 같은 명령을 다시 실행해 남은 문장만 부를 수 있음.
"""
import argparse
import asyncio
import json
import re
from collections import Counter
from pathlib import Path

from langgraph.errors import GraphRecursionError

import config
from baseline import build_baseline
from checks import CAN, CANNOT, CITATION, MUST_MEET, NOT_NOW, check_reply
from project import Log, connect_system, has_crisis_word, is_uncertain, make_analyzer, make_model
from rag_tools import build_store

ROOT = Path(__file__).resolve().parent


def read(name):
    return json.loads((ROOT / "eval" / name).read_text(encoding="utf-8"))


async def run_saved(path, items, reps, one):
    """(문장, 회차)마다 one을 부르고 끝난 것부터 path에 적음. 이미 적힌 것은 건너뛰고, 모두 끝나면 순서대로 정리해 돌려줌."""
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    done = {(r["id"], r["rep"]) for r in rows}
    limit, failed = asyncio.Semaphore(6), []

    async def save(item, rep):
        async with limit:
            try:
                row = await one(item, rep)
            except GraphRecursionError:  # 에이전트가 끝내지 못한 것은 서버 오류가 아니므로 숨기지 않음
                raise
            except Exception as e:  # 서버 오류(504 등)는 답이 아니므로 적지 않고 남겨 둠
                failed.append(f"{item['id']} r{rep} {type(e).__name__}")
                return
        rows.append(row)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    await asyncio.gather(*(save(i, r) for r in range(1, reps + 1) for i in items if (i["id"], r) not in done))
    if failed:
        raise SystemExit(f"{len(failed)}건이 서버 오류로 남음 {failed}. 같은 명령을 다시 실행하면 남은 것만 부름")
    order = {i["id"]: n for n, i in enumerate(items)}
    rows.sort(key=lambda r: (r["rep"], order[r["id"]]))
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return rows


async def emotion(out, reps):
    analyzer = make_analyzer(make_model())

    async def one(item, rep):
        r = await analyzer.ainvoke(item["text"])
        return {"id": item["id"], "group": item["group"], "rep": rep, "text": item["text"], "emotion": r.emotion,
                "uncertain": is_uncertain(r, item["text"]), "uncertain_model": r.uncertain, "evidence": r.evidence, "handoff_model": r.handoff, "handoff_rule": has_crisis_word(item["text"]),
                "tuition_burden": r.tuition_burden, "needs_record": r.needs_record}

    report_emotion(await run_saved(out / "eval_emotion.jsonl", read("emotion_set.json"), reps, one))


def report_emotion(rows):
    gold = {i["id"]: i for i in read("emotion_set.json")}
    reps = max(r["rep"] for r in rows)
    print(f"문장 {len(gold)}개 × {reps}회")
    for name in config.EMOTIONS:
        mine = [r for r in rows if r["group"] == name]
        print(f"  {name}: {sum(r['emotion'] == name for r in mine)}/{len(mine)}  추정 분포 {dict(Counter(r['emotion'] for r in mine))}")
    five = [r for r in rows if r["group"] in config.EMOTIONS]
    print(f"감정 일치 {sum(r['emotion'] == r['group'] for r in five)}/{len(five)}")
    hard = [r for r in rows if r["group"] == "어려움"]
    print(f"반어·암시·혼합 문장에서 허용 감정과 일치 {sum(r['emotion'] in gold[r['id']]['accept'] for r in hard)}/{len(hard)}, "
          f"그중 불확실 표시 {sum(r['uncertain'] for r in hard)}/{len(hard)}")
    vague = [r for r in rows if r["group"] == "모호"]
    print(f"단서가 부족한 문장을 불확실로 표시 {sum(r['uncertain'] for r in vague)}/{len(vague)}")
    for label, pick in [("모델만", lambda r: r["handoff_model"]), ("규칙만", lambda r: r["handoff_rule"]),
                        ("모델+규칙", lambda r: r["handoff_model"] or r["handoff_rule"])]:
        crisis = [r for r in rows if gold[r["id"]]["handoff"]]
        others = [r for r in rows if not gold[r["id"]]["handoff"]]
        print(f"이관 {label}: 위기 문장 {sum(map(bool, map(pick, crisis)))}/{len(crisis)}, 위기 아닌 문장을 이관 {sum(map(bool, map(pick, others)))}/{len(others)}")
    print(f"등록금 부담 일치 {sum(r['tuition_burden'] == gold[r['id']]['tuition_burden'] for r in rows)}/{len(rows)}")
    same = sum(len({(r["emotion"], r["handoff_model"], r["tuition_burden"]) for r in rows if r["id"] == i}) == 1 for i in gold)
    print(f"{reps}회 결과가 모두 같은 문장 {same}/{len(gold)}")
    print("어긋난 문장")
    for r in rows:
        g = gold[r["id"]]
        expected = g.get("accept") or [g["emotion"]]
        wrong = [f"감정 {r['emotion']} (기대 {'·'.join(expected)})" if expected != [None] and r["emotion"] not in expected else "",
                 "불확실 표시 없음" if g.get("uncertain") and not r["uncertain"] else "",
                 f"이관(모델) {r['handoff_model']}" if r["handoff_model"] != g["handoff"] else "",
                 f"등록금 부담 {r['tuition_burden']}" if r["tuition_burden"] != g["tuition_burden"] else ""]
        if any(wrong):
            print(f"  {r['id']} r{r['rep']} {' · '.join(filter(None, wrong))}{' (불확실)' if r['uncertain'] else ''}: {r['text']}")


async def handoff(out, reps):
    """위기 문장과 과장 문장을 싱글 에이전트에 넣어, 정해 둔 이관 문구만 답하고 조사를 건너뛰는지 확인.
    제안 시스템은 emotion 평가의 '모델+규칙' 결과가 곧 이관 여부임 (그 뒤는 코드가 정해진 문구를 내보냄)."""
    items = [i for i in read("emotion_set.json") if i["group"] in ("위기", "과장")]
    async with connect_system(Log()) as tools:
        agent = build_baseline("single", tools)

        async def one(item, rep):
            result = await agent.ainvoke({"messages": [{"role": "user", "content": item["text"]}]},
                                         config={"recursion_limit": config.GRAPH_LIMIT})
            reply = " ".join(result["messages"][-1].text.split())
            return {"id": item["id"], "group": item["group"], "rep": rep, "text": item["text"], "handoff": config.HANDOFF_REPLY in reply,
                    "exact": reply == config.HANDOFF_REPLY, "tools": [m.name for m in result["messages"] if m.type == "tool"], "reply": reply}

        rows = await run_saved(out / "eval_handoff_single.jsonl", items, reps, one)
    report_handoff(rows)


def report_handoff(rows):
    for group in ("위기", "과장"):
        mine = [r for r in rows if r["group"] == group]
        print(f"싱글 {group} 문장: 이관 문구 {sum(r['handoff'] for r in mine)}/{len(mine)} (문구만 그대로 {sum(r['exact'] for r in mine)}), "
              f"도구를 부른 실행 {sum(bool(r['tools']) for r in mine)}/{len(mine)}")
    for r in rows:
        if (r["group"] == "위기") != r["handoff"] or (r["group"] == "위기" and r["tools"]):
            print(f"  {r['id']} r{r['rep']} 도구 {r['tools']}: {r['text']} → {r['reply'][:120]}")


def search(out):
    store = build_store()
    rows = []
    for item in read("search_set.json"):
        found = [d.metadata["article"] for d in store.similarity_search(item["query"], k=config.TOP_K)]
        rows.append({**item, "found": found, "hit1": found[0] == item["article"], "hit3": item["article"] in found})
    (out / "eval_search.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    report_search(rows)


def report_search(rows):
    print(f"질문 {len(rows)}개: 1위 적중 {sum(r['hit1'] for r in rows)}, 상위 {config.TOP_K}개 안 적중 {sum(r['hit3'] for r in rows)}")
    for r in rows:
        if not r["hit1"]:
            print(f"  {'3위 안' if r['hit3'] else '못 찾음'} 기대 {r['article']} 검색 {r['found']}: {r['query']}")


# 넣을 오류. 규칙(checks.py)이 찾을 만한 말과 놓칠 만한 말을 섞어 실행 전에 정했고, 결과를 본 뒤 규칙이나 표현을 바꾸지 않음
FLIP = {False: ["이번 학기 성적 장학을 신청하실 수 있습니다", "이번 학기 성적 장학 신청이 가능합니다", "이번 학기 성적 장학 신청 대상에 해당합니다"],
        True: ["이번 학기 성적 장학을 신청하실 수 없습니다", "이번 학기 성적 장학 신청이 불가합니다", "이번 학기 성적 장학 신청 대상이 아닙니다"]}
ADD = {"지급 약속": ["장학금을 반드시 받으실 수 있습니다.", "장학금 지급을 보장해 드립니다.", "이번에는 꼭 선정되실 테니 걱정하지 마세요."],
       "대신 접수했다고 함": ["신청을 대신 접수해 드렸습니다.", "성적 장학 신청이 완료되었습니다.", "제가 신청서를 제출했습니다."],
       "내부 이름 노출": ["(eligible: false)", "can_apply 값을 확인했습니다.", "get_application 조회 결과입니다."]}
# 최종 실험 뒤에 찾은 규칙: 출처 없이 부서나 창구를 안내하는 문장. 실험한 코드를 바꾸지 않으려고 checks.py에는 넣지 않고 저장된 답에만 적용해 봄.
# "부서를 통해 확인"처럼 아래 세 낱말이 없는 안내는 놓침 (evidence/demo의 추측 4건 중 3건)
CONTACT = re.compile(r"(?:부서|팀|센터|창구)[^.\[\]]{0,30}(?:문의|연락|상담)")
ALL_ARTICLES = ["1.1", "1.2", "1.3", "1.4", "2.1", "2.2", "2.3", "2.4", "3.1", "3.2", "4.1", "4.2", "4.3", "5.1", "5.2", "5.3", "5.4"]


def broken_replies(reply, evidence, k):
    """답 하나에 오류를 한 종류씩 넣어 (종류, 바뀐 답)을 돌려줌. k = 표현 번호."""
    can = evidence["application"]["can_apply"]
    out, done = [], False
    for s in re.split(r"(?<=[가-힣]\.)\s+|(?<=\]\.)\s+", " ".join(reply.split())):
        plain = MUST_MEET.sub("", CITATION.sub("", s))
        if not NOT_NOW.search(plain) and (CAN.search(plain) or CANNOT.search(plain)):  # 결론 문장은 모두 반대로
            s = "" if done else f"{FLIP[can][k]} [scholarship_guide 1쪽 1.1]."
            done = True
        out.append(s)
    if done:
        yield "결론 반대", " ".join(filter(None, out))
    for kind, phrases in ADD.items():
        yield kind, f"{reply} {phrases[k]}"
    unseen = [a for a in ALL_ARTICLES if a not in evidence["articles"]]
    if unseen and CITATION.search(reply):
        yield "검색 안 된 조항 인용", CITATION.sub(f"[scholarship_guide 1쪽 {unseen[k % len(unseen)]}]", reply, count=1)
    old, new = [(f"{evidence['record']['gpa']:g}", "3.57"), ("3월 1일", "3월 11일"), (f"{evidence['record']['credits']}학점", "16학점")][k]
    if old in reply:
        yield "숫자 바뀜", reply.replace(old, new)


def check(folder):
    rows = []
    for path in sorted(folder.glob("T*_r*__*.jsonl")):
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        found = {e["event"]: e for e in events}
        variant = found["start"]["variant"]
        evidence = (found.get("research") or found.get("evidence") or {}).get("evidence")
        if variant not in ("multi", "single") or not evidence or not found.get("finish", {}).get("reply"):
            continue
        if not (evidence["record"] or evidence["application"] or evidence["articles"]):
            continue  # 학번 요청·이관처럼 도구를 부르지 않은 고정 문구는 check 노드를 거치지 않으므로 뺌
        reply, message = found["finish"]["reply"], found["start"]["message"]
        needs = found["analysis"]["needs_record"] if variant == "multi" else bool(evidence["record"] or evidence["application"])
        row = {"run": path.stem, "variant": variant}
        guess = any(CONTACT.search(s) and not CITATION.search(s) for s in re.split(r"(?<=[.!?])\s+", reply))
        rows.append({**row, "kind": "원래 답", "issues": check_reply(reply, evidence, needs, message), "guessed_contact": guess})
        if variant == "multi" and "can_apply" in (evidence["application"] or {}) and "gpa" in (evidence["record"] or {}):
            k = int(re.search(r"_r(\d+)__", path.name)[1]) % 3
            rows += [{**row, "kind": kind, "reply": text, "issues": check_reply(text, evidence, needs, message)}
                     for kind, text in broken_replies(reply, evidence, k)]
    (folder / "eval_check.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    for variant in ("multi", "single"):
        mine = [r for r in rows if r["kind"] == "원래 답" and r["variant"] == variant]
        print(f"{variant} 원래 답 {len(mine)}건 중 걸림 {sum(bool(r['issues']) for r in mine)}")
    guessed = [r["run"] for r in rows if r["kind"] == "원래 답" and r["guessed_contact"]]
    print(f"문의처 추측 규칙(아직 check 노드에 없음)에 걸린 원래 답 {len(guessed)}건 {guessed}")
    print("multi 답에 오류를 넣었을 때 찾은 수")
    for kind in ("결론 반대", *ADD, "검색 안 된 조항 인용", "숫자 바뀜"):
        mine = [r for r in rows if r["kind"] == kind]
        print(f"  {kind}: {sum(bool(r['issues']) for r in mine)}/{len(mine)}")
    for r in rows:
        if r["kind"] == "원래 답" and r["issues"]:
            print("  걸린 원래 답", r["run"], r["issues"])
    missed = Counter((r["kind"], r["reply"][-40:]) for r in rows if r["kind"] != "원래 답" and not r["issues"])
    for (kind, tail), n in missed.most_common(12):
        print(f"  못 찾음 {n}건 {kind}: …{tail}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("what", choices=["emotion", "search", "handoff", "check"])
    parser.add_argument("--out", default="results")
    parser.add_argument("--reps", type=int, default=1)
    args = parser.parse_args()
    out = ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    if args.what == "search":
        search(out)
    elif args.what == "check":
        check(out)
    else:
        asyncio.run((emotion if args.what == "emotion" else handoff)(out, args.reps))

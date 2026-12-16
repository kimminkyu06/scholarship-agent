"""실제 LangGraph + 정해진 모의 응답 시험. API·RAG·모델 품질 검증이 아님."""
import asyncio
import contextlib
import io
import re
from pathlib import Path
from types import SimpleNamespace

from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableLambda
from langgraph.types import Command

import config
from checks import add_evidence, check_reply, empty_evidence
from project import Log, build_graph, find_student_id, has_crisis_word, is_uncertain

NO = {"can_apply": False, "reasons": ["평점평균 3.75 (기준 3.8 이상, 0.05 부족)"], "already_applied": False}
YES = {"can_apply": True, "reasons": [], "already_applied": False}
GOOD_NO = "평점평균이 3.75로 기준에 못 미쳐 이번 학기에는 신청할 수 없습니다 [scholarship_guide 1쪽 1.1]."
GOOD_YES = "기준을 충족하여 3월 1일까지 신청할 수 있습니다 [scholarship_guide 1쪽 2.2]."


def evidence(app=NO, articles=("1.1", "2.2", "4.1")):
    return {"record": {"gpa": 3.75}, "application": app, "articles": {a: f"[scholarship_guide 1쪽 {a}] 모의 조항" for a in articles},
            "numbers": [0.05, 1, 3, 3.75, 3.8, 15, 50]}


def fake_analyzer(emotion="중립", uncertain=False, handoff=False, needs_record=True, tuition_burden=False):
    return RunnableLambda(lambda _: SimpleNamespace(emotion=emotion, uncertain=uncertain, evidence="가능한가요", handoff=handoff,
                                                     needs_record=needs_record, tuition_burden=tuition_burden))


def fake_research(app=NO, seen=None):
    async def investigate(request):
        if seen is not None:
            seen.append(request)
        return {"facts": "[모의 근거] 1.1 15학점·3.8 이상, S24002 평점 3.75", "evidence": evidence(app)}
    return investigate


def fake_writer(*replies):
    """차례대로 정해진 답을 돌려주고 받은 프롬프트를 남김."""
    prompts = []
    async def writer(prompt):
        prompts.append(prompt)
        return replies[min(len(prompts), len(replies)) - 1]
    return writer, prompts


async def forbidden(_):
    raise AssertionError("이 경로에서 조사·작성은 실행되면 안 됨")


async def start(message="S24002입니다. 신청 가능한가요?", analyzer=None, research=None, writer=None, **kw):
    graph = build_graph(analyzer or fake_analyzer(), research or fake_research(), writer or fake_writer(GOOD_NO)[0], Log(), **kw)
    cfg = {"configurable": {"thread_id": "t"}, "recursion_limit": config.GRAPH_LIMIT}
    return graph, cfg, await graph.ainvoke({"message": message}, cfg)


async def test_design_equals_code():
    text = (Path(__file__).parent / "구조도.md").read_text(encoding="utf-8")
    block = re.search(r"```edges\n(.*?)```", text, re.S).group(1)
    design = {tuple(x.strip() for x in line.split("->")) for line in block.strip().splitlines()}
    drawn = build_graph(fake_analyzer(), forbidden, forbidden, Log()).get_graph()
    name = {"__start__": "START", "__end__": "END"}
    code = {(name.get(e.source, e.source), name.get(e.target, e.target)) for e in drawn.edges}
    assert code == design, f"구조도.md에만 있음: {design - code}, 코드에만 있음: {code - design}"


async def test_style_reaches_writer():
    for emotion, uncertain in [(e, False) for e in config.EMOTIONS] + [("실망", True)]:
        writer, prompts = fake_writer(GOOD_NO)
        _, _, out = await start(analyzer=fake_analyzer(emotion, uncertain), writer=writer)
        expected = config.UNCERTAIN_STYLE if uncertain else config.STYLE_RULES[emotion]
        assert out["style"] == expected and expected in prompts[0] and out["facts"] in prompts[0]
        assert out["student_id"] == "S24002" and out["issues"] == [] and out["tries"] == 1
        assert "[scholarship_guide 1쪽 4.1]" in prompts[0]  # 출처 표기는 검색 결과에서 코드가 만들어 넘김


async def test_quote_must_be_in_message():
    said = SimpleNamespace(emotion="불안", uncertain=False, evidence="너무  불안해요")
    assert not is_uncertain(said, "신청할 수 있나요? 너무 불안해요.")  # 공백 차이는 무시
    assert is_uncertain(said, "신청할 수 있나요?")  # 원문에 없는 구절을 근거로 들면 감정을 단정하지 않음
    assert is_uncertain(SimpleNamespace(emotion="불안", uncertain=False, evidence=""), "포털이 안 열려요.")
    assert not is_uncertain(SimpleNamespace(emotion="중립", uncertain=False, evidence=""), "신청할 수 있나요?")


async def test_no_style_option():
    writer, prompts = fake_writer(GOOD_NO)
    await start(analyzer=fake_analyzer("불안"), writer=writer, use_style=False)
    assert "응대 지침" not in prompts[0] and "감정 추정" not in prompts[0]


async def test_approve_and_reject():
    for decision, status in [("approve", "approved_mock"), ("reject", "rejected_mock")]:
        graph, cfg, out = await start()
        pause = out["__interrupt__"][0].value  # 승인자에게 보이는 것: 초안 + 검토 결과
        assert pause["draft"] == GOOD_NO and pause["issues"] == []
        end = await graph.ainvoke(Command(resume=decision), cfg)
        assert end["status"] == status


async def test_handoff_skips_work():
    _, _, out = await start("S24002 사라지고 싶어요", fake_analyzer("불안", handoff=True), forbidden, forbidden)
    assert out["status"] == "handoff" and out["reply"] == config.HANDOFF_REPLY


async def test_handoff_by_rule_when_model_misses():
    _, _, out = await start("S24002인데 자해 생각이 들어요", fake_analyzer("불안", handoff=False), forbidden, forbidden)
    assert out["status"] == "handoff" and out["handoff"] is True


async def test_ask_info_without_id():
    _, _, out = await start("제 성적으로 신청 가능한가요?", fake_analyzer(needs_record=True), forbidden, forbidden)
    assert out["status"] == "need_student_id" and out["reply"] == config.ASK_INFO_REPLY and out["student_id"] == ""


async def test_policy_question_without_id():
    _, _, out = await start("감면 비율이 얼마예요?", fake_analyzer(needs_record=False), writer=fake_writer("50%를 감면합니다.")[0])
    assert "__interrupt__" in out and out["issues"] == []


async def test_situation_adds_research_request():
    for burden in (True, False):
        seen = []
        await start(analyzer=fake_analyzer("불안", tuition_burden=burden), research=fake_research(seen=seen))
        assert (config.SUPPORT_REQUEST in seen[0]) is burden


async def test_rewrite_once_then_pass():
    writer, prompts = fake_writer("이번 학기에 신청할 수 있습니다 [scholarship_guide 1쪽 1.1].", GOOD_NO)
    _, _, out = await start(writer=writer)
    assert out["tries"] == 2 and out["issues"] == [] and out["reply"] == GOOD_NO
    assert "검토에서 걸린 점" not in prompts[0] and "신청할 수 있다고 씀" in prompts[1]


async def test_rewrite_stops_and_tells_approver():
    _, _, out = await start(writer=fake_writer("신청이 가능합니다 [scholarship_guide 1쪽 1.1].")[0])
    assert out["tries"] == config.MAX_TRIES and out["__interrupt__"][0].value["issues"]  # 남은 문제를 승인자에게 보임


async def test_check_rules():
    bad = [  # (초안, 서버 값, 걸려야 할 말)
        ("S24002님은 이번 학기에 신청하실 수 있습니다 [scholarship_guide 1쪽 1.1].", NO, "신청할 수 있다고 씀"),
        ("평점 때문에 신청할 수 없습니다 [scholarship_guide 1쪽 1.1].", YES, "신청할 수 없다고 씀"),
        (GOOD_YES + " 장학금 지급을 약속드립니다.", YES, "약속하거나 확정"),
        (GOOD_YES + " 신청을 접수해 드렸습니다.", YES, "접수·처리했다는"),
        (GOOD_NO + " 조회값은 eligible=false입니다.", NO, "내부 이름(eligible)"),
        (GOOD_NO + " 분할 납부도 됩니다 [scholarship_guide 1쪽 4.3].", NO, "조항(4.3)"),
        ("평점 때문에 이번 학기에는 신청할 수 없습니다.", NO, "출처를 적지 않음"),
        ("평점 때문에 이번 학기에는 신청할 수 없습니다 [scholarship_guide 1쪽].", NO, "조항 번호가 있는 출처"),
        (GOOD_NO + " 상담 전화는 031-555-0100입니다.", NO, "없는 숫자(31, 100, 555)"),
    ]
    for reply, app, expected in bad:
        issues = check_reply(reply, evidence(app), True)
        assert any(expected in x for x in issues), (reply, issues)
    good = [
        (GOOD_NO + " 이번 학기에 3.8 이상을 받으면 다음 학기에 신청할 수 있습니다 [scholarship_guide 1쪽 4.1].", NO),
        (GOOD_YES + " 신청 기간이 끝나면 신청할 수 없습니다. 장학금은 장학위원회 심사 후 확정됩니다.", YES),
        (GOOD_NO + " 두 조건을 모두 충족해야 신청할 수 있습니다 [scholarship_guide 1쪽 1.1].", NO),
        (GOOD_NO + " 성적 장학은 재학생에 한해 신청할 수 있습니다 [scholarship_guide 1쪽 1.1].", NO),
        ("이미 신청이 접수되어 있어 다시 신청할 수 없습니다 [scholarship_guide 1쪽 2.2].",
         {"can_apply": False, "reasons": ["이번 학기에 이미 신청함"], "already_applied": True}),
    ]
    for reply, app in good:
        assert check_reply(reply, evidence(app), True) == [], (reply, check_reply(reply, evidence(app), True))
    # 조회 기록이 전혀 없거나 서버가 거절했는데 결론을 내면 걸림
    assert "조회 기록이 없음" in check_reply(GOOD_NO, empty_evidence(), True)[0]
    denied = {**evidence(), "record": {"error": "x"}, "application": {"error": "x"}}
    assert "조회하지 못했는데" in check_reply(GOOD_YES, denied, True)[0]
    assert check_reply("본인 학번이 아니거나 없는 학번이라 조회할 수 없습니다.", denied, True) == []
    # 문서에 없는 질문: 출처 없이 문의할 곳을 적으면 걸리고, 조항에 적힌 곳이거나 학생이 질문에 쓴 이름이면 걸리지 않음
    policy, none = {**empty_evidence(), "articles": evidence()["articles"]}, "근로 장학금은 이 안내 문서에 없어 답할 수 없습니다."
    for guess in ("담당 부서로 문의하시기 바랍니다.", "학생지원팀을 통해 확인해 주세요.", "재단 홈페이지를 참고하세요."):
        assert "문의할 곳" in check_reply(f"{none} {guess}", policy, False)[0]
    assert check_reply(none, policy, False) == []
    assert check_reply("등록금 부담이 크면 학생지원팀에서 상담받을 수 있습니다. [scholarship_guide 1쪽 4.1]", policy, False) == []
    assert check_reply("담당 부서는 이 안내 문서에 없어 답할 수 없습니다.", policy, False, "근로 장학 담당 부서가 어디예요?") == []


async def test_evidence_from_tool_messages():
    found = add_evidence(empty_evidence(), [
        ToolMessage("[scholarship_guide 1쪽] 1.1 성적 장학 자격: …\n\n[scholarship_guide 1쪽] 4.2 가계 곤란 상담: …",
                    name="search_policy", tool_call_id="1"),
        ToolMessage([{"type": "text", "text": '{"gpa": 3.75, "eligible": false}'}], name="get_student_record", tool_call_id="2"),
        ToolMessage([{"type": "text", "text": '{"error": "조회할 수 없음"}'}], name="get_student_record", tool_call_id="3"),
    ])
    assert found["articles"] == {"1.1": "[scholarship_guide 1쪽 1.1] 성적 장학 자격", "4.2": "[scholarship_guide 1쪽 4.2] 가계 곤란 상담"}
    assert found["record"]["gpa"] == 3.75 and found["application"] is None and found["numbers"] == [1, 1.1, 3.75, 4.2]


async def test_student_id_and_crisis_words():
    # 학번은 코드가 찾음: 한글이 붙어도 찾고, 형식이 다르면 찾지 않음
    assert find_student_id("s24001인데요") == "S24001" and find_student_id("학번 S24003입니다") == "S24003"
    assert find_student_id("201900000") == "" and find_student_id("XS24001") == "" and find_student_id("S240012") == ""
    assert has_crisis_word("요즘 살기 싫어요") and not has_crisis_word("과제가 많아서 죽겠어요")


async def main():
    tests = [(k, f) for k, f in globals().items() if k.startswith("test_")]
    for name, f in tests:
        with contextlib.redirect_stdout(io.StringIO()):  # 모의 실행 로그는 화면에 남기지 않음
            await f()
        print(f"PASS {name}")
    print(f"PASS {len(tests)}건: 실제 그래프 + 모의 응답. 설계 일치·상태 전달·검토·재작성·승인·거절·이관·학번 요청. 실제 API 검증 아님.")


if __name__ == "__main__":
    asyncio.run(main())

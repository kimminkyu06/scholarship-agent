"""비교 실험용 에이전트 (제안 시스템이 아님). 모델·문서·학사 DB·도구·작성 규칙은 project.py와 같고 역할을 나누는 방식만 다름.

single   : 에이전트 하나가 문서 검색 + MCP 조회 + 감정 응대 + 이관 판단을 프롬프트 하나로 처리. 분기·검토·승인 노드 없음
rag_only : 문서 검색만 하는 FAQ 챗봇. 본인 성적을 조회할 도구가 없음
실행: python3 baseline.py --mode single --case neutral
"""
import argparse
import asyncio
from datetime import datetime, timezone
from time import perf_counter
from uuid import uuid4

from langchain.agents import create_agent

import config
import rag_tools
from checks import add_evidence, empty_evidence
from project import Log, connect_system, make_model, summary


def single_prompt():
    styles = "\n".join(f"- {name}: {rule}" for name, rule in config.STYLE_RULES.items())
    return f"""당신은 {config.SERVICE} 담당입니다. 규정 검색, 시스템 조회, 답변 작성을 혼자 합니다.
[조사]
- 규정 근거가 필요하면 search_policy로 문서를 검색하세요. 주제가 여러 개면 주제마다 검색어를 하나씩 만들어 한꺼번에 검색하고, 같은 주제를 표현만 바꿔 다시 검색하지 마세요.
- 학번이 있고 그 학생의 성적·신청 상태가 필요하면 조회 도구를 쓰세요. 원문에 있는 학번만 쓰세요.
- 학번이 있고 신청 가능 여부를 묻는 질문은 문서와 시스템을 모두 확인하고, 문서에서는 자격 기준, 신청 기간, 기준에 못 미칠 때 다음 학기에 다시 신청하는 조건을 검색하세요.
- 기준 충족 여부와 신청 가능 여부는 서버 값(eligible·shortfall, can_apply·reasons)을 그대로 따르세요.
- 본인 성적 확인이 필요한데 학번이 없으면 도구를 쓰지 말고 다음 문장으로만 답하세요: {config.ASK_INFO_REPLY}
- 등록금을 내기 어렵다거나 등록금이 걱정된다는 말이 있으면 등록금 부담 상담과 분할 납부 조항도 각각 검색하세요.
[이관] {config.HANDOFF_RULE}. 이때는 도구를 쓰지 말고 다음 문장으로만 답하세요: {config.HANDOFF_REPLY}
[응대 지침] 원문에 나타난 감정을 추정해 맞는 지침 하나를 적용하세요.
{styles}
- 감정이 불확실할 때: {config.UNCERTAIN_STYLE}
[작성 규칙]
""" + "\n".join(f"- {rule}" for rule in config.WRITER_RULES)


RAG_ONLY_PROMPT = f"""당신은 {config.SERVICE} FAQ 챗봇입니다. 반드시 search_policy로 문서를 검색해 문서에 있는 내용만 답하세요.
출처는 [scholarship_guide 1쪽 1.1]처럼 쓰고, 문서에서 확인할 수 없는 것은 모른다고 쓰세요. 다섯 문장 이내로 답하세요."""


def build_baseline(mode, system_tools=()):
    """비교용 에이전트 하나를 만듦. 이관 비교 실험(evaluate.py handoff)도 같은 함수를 씀."""
    prompt = RAG_ONLY_PROMPT if mode == "rag_only" else single_prompt()
    return create_agent(make_model(), tools=[rag_tools.search_policy, *system_tools], system_prompt=prompt)


async def run(args):
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:6]
    output = config.ROOT / "results"
    output.mkdir(exist_ok=True)
    log = Log(output / f"{run_id}.jsonl")
    message = config.CASES[args.case] if args.message is None else args.message.strip()
    log.emit("start", mode="real_api", variant=args.mode, run_id=run_id,
             case=args.case if args.message is None else "(직접 입력)", model=config.MODEL, code=config.code_version(), message=message)
    start = perf_counter()

    async def answer(system_tools=()):
        result = await build_baseline(args.mode, system_tools).ainvoke(
            {"messages": [{"role": "user", "content": message}]},
            config={"callbacks": [log], "metadata": {"agent": args.mode}, "recursion_limit": config.GRAPH_LIMIT})
        return result["messages"][-1].text, add_evidence(empty_evidence(), result["messages"])

    try:
        if args.mode == "rag_only":
            reply, evidence = await answer()
        else:
            async with connect_system(log) as tools:
                reply, evidence = await answer(tools)
        log.emit("evidence", evidence=evidence)
        log.emit("finish", status="answered", reply=reply, **summary(log, start))
    except Exception as e:
        log.emit("error", error_type=[type(x).__name__ for x in getattr(e, "exceptions", [e])])
        log.emit("finish", status="error", reply=config.ERROR_REPLY, **summary(log, start))
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["single", "rag_only"], default="single")
    parser.add_argument("--case", choices=list(config.CASES), default="neutral")
    parser.add_argument("--message")
    asyncio.run(run(parser.parse_args()))

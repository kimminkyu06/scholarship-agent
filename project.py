"""성적 장학 신청 안내 멀티 에이전트 (ch9_starter 기반, 8장 블록 C 흐름).

analyze → (handoff | ask_info | research) → write ⇄ check → approve.
- 판단은 모델, 결정은 코드: 감정·이관·본인 성적 확인 필요·등록금 부담은 모델이 추정하고, 학번 유무와 분기는 코드가 정함.
- research 노드 안은 오케스트레이터-워커: 장학 규정 워커(RAG) + 학사 시스템 워커(MCP).
- 감정은 응대 지침(style)만 바꾸고, 상황(등록금 부담)은 추가 조사 요청(support)만 바꿈. 신청 가능 여부는 서버 값으로 정해짐.
감정 분석은 추정임. 여기서는 상태 전달과 실행을 기록하며 정확성·사용자 효과를 보장하지 않음.
"""
import argparse
import asyncio
import json
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from time import perf_counter
from typing import Literal
from uuid import uuid4

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.mcp import MCPAdapter
from langchain.tools import tool
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.runnables import RunnableLambda
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import Field, create_model
from typing_extensions import TypedDict

import config
import rag_tools
from checks import add_evidence, check_reply, empty_evidence

READ_TOOLS = {"get_student_record", "get_application"}  # 에이전트에 주는 MCP 도구. 접수 도구(request_scholarship)는 제외


class State(TypedDict):
    message: str
    emotion: str
    uncertain: bool
    emotion_evidence: str
    handoff: bool
    needs_record: bool    # 추가: 본인 성적·신청 상태 확인이 필요한 질문인가 (모델 추정)
    tuition_burden: bool  # 추가: 등록금 부담을 말했는가 (모델 추정)
    student_id: str       # 추가: 원문에서 코드가 찾은 학번 (없으면 빈 문자열)
    style: str            # 감정 → 응대 지침
    support: str          # 추가: 상황 → 추가 조사 요청
    facts: str
    evidence: dict        # 추가: 워커가 실제로 받은 도구 결과 (검토 기준)
    reply: str
    tries: int            # 추가: 작성 횟수
    issues: list          # 추가: 검토에서 걸린 점
    status: str


class Log(AsyncCallbackHandler):
    """모델의 설명이 아닌 실행 이벤트 기록. 모의/실제 호출은 첫 이벤트로 구분."""
    def __init__(self, path=None):
        self.path = path
        self.events = []
        self.started = {}
        self.usage = {"model_calls": 0, "input_tokens": 0, "output_tokens": 0}

    def emit(self, event, **fields):
        row = {"event": event, **fields}
        self.events.append(row)
        print(json.dumps(row, ensure_ascii=False, default=str), flush=True)
        if self.path:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

    async def on_tool_start(self, serialized, input_str, *, run_id, **kwargs):
        self.started[str(run_id)] = perf_counter()
        self.emit("tool_start", call_id=str(run_id), name=(serialized or {}).get("name"), arguments=input_str)

    async def on_tool_end(self, output, *, run_id, **kwargs):
        started = self.started.pop(str(run_id), perf_counter())
        content = getattr(output, "content", output)
        self.emit("tool_end", call_id=str(run_id), seconds=round(perf_counter()-started, 3), result=str(content))

    async def on_tool_error(self, error, *, run_id, **kwargs):
        self.started.pop(str(run_id), None)
        # 오류 전체에 비밀정보가 포함될 수 있으므로 타입만 기록.
        self.emit("tool_error", call_id=str(run_id), error_type=type(error).__name__)

    async def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, **kwargs):
        self.started[str(run_id)] = (perf_counter(), (metadata or {}).get("agent", ""))

    async def on_llm_end(self, response, *, run_id, **kwargs):
        started, agent = self.started.pop(str(run_id), (perf_counter(), ""))
        message = getattr(response.generations[0][0], "message", None)
        usage = getattr(message, "usage_metadata", None) or {}
        row = {"input_tokens": usage.get("input_tokens", 0), "output_tokens": usage.get("output_tokens", 0)}
        self.usage["model_calls"] += 1
        for k, v in row.items():
            self.usage[k] += v
        self.emit("model_call", agent=agent, seconds=round(perf_counter()-started, 3), **row)


STUDENT_ID = re.compile(r"(?<![A-Za-z0-9])[Ss]\d{5}(?!\d)")  # 가상 학번 형식 S24001


def find_student_id(message):
    m = STUDENT_ID.search(message)
    return m.group(0).upper() if m else ""


def is_uncertain(analysis, message):
    """모델이 불확실하다고 했거나, 감정을 골랐는데 근거로 든 구절이 원문에 없으면 불확실로 처리 (공백 차이는 무시)."""
    quote, text = (re.sub(r"\s+", "", x) for x in (analysis.evidence, message))
    return analysis.uncertain or (analysis.emotion != config.NEUTRAL and (not quote or quote not in text))


def has_crisis_word(message):
    """모델 판단과 별개로 코드가 보는 위기 표현. 둘 중 하나라도 해당하면 이관."""
    return any(w in message for w in config.CRISIS_WORDS)


def build_graph(analyzer, investigate, writer, log, use_style=True):
    """분석·조사·작성을 인자로 받아 실제 모델 없이 흐름을 시험할 수 있음.
    use_style=False는 비교 실험용: 감정 추정값과 응대 지침을 작성 담당에게 주지 않음."""
    async def analyze(s):
        start = perf_counter()
        r = await analyzer.ainvoke(s["message"], config={"callbacks": [log], "metadata": {"agent": "분석"}})
        if r.emotion not in config.STYLE_RULES:
            raise ValueError("분석 감정에 대응하는 STYLE_RULES가 없음")
        rule, uncertain = has_crisis_word(s["message"]), is_uncertain(r, s["message"])
        values = dict(emotion=r.emotion, uncertain=uncertain, emotion_evidence=r.evidence,
                      handoff=r.handoff or rule, needs_record=r.needs_record, tuition_burden=r.tuition_burden,
                      student_id=find_student_id(s["message"]),
                      style=config.UNCERTAIN_STYLE if uncertain else config.STYLE_RULES[r.emotion],
                      support=config.SUPPORT_REQUEST if r.tuition_burden else "")
        log.emit("analysis", seconds=round(perf_counter()-start, 3), **values,
                 uncertain_by_model=r.uncertain, handoff_by={"model": r.handoff, "rule": rule})
        return {**values, "tries": 0, "issues": [], "evidence": empty_evidence()}

    async def handoff(s):
        log.emit("node", name="handoff")
        return {"status": "handoff", "reply": config.HANDOFF_REPLY}

    async def ask_info(s):
        # 추가 노드: 본인 성적 확인이 필요한데 학번이 없으면 조사하지 않고 학번을 먼저 요청 (학번을 지어내지 않게)
        log.emit("node", name="ask_info")
        return {"status": "need_student_id", "reply": config.ASK_INFO_REPLY}

    def route(s):
        # 분기는 코드가 정함: 이관 > 학번 요청 > 조사
        if s["handoff"]:
            to = "handoff"
        elif s["needs_record"] and not s["student_id"]:
            to = "ask_info"
        else:
            to = "research"
        log.emit("route", to=to)
        return to

    async def research(s):
        start = perf_counter()
        request = s["message"] + (f"\n\n{s['support']}" if s["support"] else "")
        out = await investigate(request)
        log.emit("research", seconds=round(perf_counter()-start, 3), **out)
        return out  # facts(오케스트레이터 보고) + evidence(실제 도구 결과)

    async def write(s):
        start = perf_counter()
        # 사실과 감성 지침을 별도 구획으로 전달. 프롬프트 지시만으로 규정 준수가 보장되지는 않음.
        prompt = f"[조사 근거: 규정·시스템 결과. 문서에는 응대 원칙도 포함됨]\n{s['facts']}"
        if use_style:
            prompt += (f"\n\n[응대 지침: 사실·자격을 바꾸는 근거가 아님]\n{s['style']}"
                       f"\n감정 추정={s['emotion']}, 불확실={s['uncertain']}")
        if s["evidence"]["articles"]:  # 출처 표기는 모델의 보고가 아니라 검색 결과에서 코드가 만듦 (보고를 모으다 조항 번호가 빠진 사례가 있었음)
            prompt += "\n\n[검색된 조항: 근거로 쓴 조항의 출처를 이 표기 그대로 붙임]\n- " + "\n- ".join(s["evidence"]["articles"].values())
        prompt += f"\n\n[사용자 원문]\n{s['message']}"
        if s["issues"]:
            prompt += (f"\n\n[이전 초안]\n{s['reply']}\n\n[검토에서 걸린 점: 이 부분을 고쳐 다시 작성]\n- "
                       + "\n- ".join(s["issues"]))
        reply = await writer(prompt)
        tries = s["tries"] + 1
        log.emit("write", seconds=round(perf_counter()-start, 3), tries=tries,
                 style=s["style"] if use_style else "(비교 실험: 주지 않음)", reply=reply)
        return {"reply": reply, "tries": tries}

    async def check(s):
        # 추가 노드: 초안을 서버 값·검색된 조항과 대조 (모델 호출 없음)
        issues = check_reply(s["reply"], s["evidence"], s["needs_record"], s["message"])
        log.emit("check", tries=s["tries"], issues=issues)
        return {"issues": issues}

    def route_check(s):
        # 걸린 점이 있으면 한 번만 다시 쓰고, 그래도 남으면 목록을 붙여 승인자에게 넘김
        to = "write" if s["issues"] and s["tries"] < config.MAX_TRIES else "approve"
        log.emit("route_check", to=to)
        return to

    async def approve(s):
        decision = interrupt({"draft": s["reply"], "issues": s["issues"], "evidence": s["evidence"],
                              "notice": "안내문 승인 모사. 실제 발송·장학 신청 접수는 없음"})
        if decision not in ("approve", "reject"):
            raise ValueError("승인값은 approve 또는 reject")
        log.emit("approval", decision=decision, issues=len(s["issues"]))
        return {"status": "approved_mock" if decision == "approve" else "rejected_mock"}

    b = StateGraph(State)
    for name, fn in [("analyze", analyze), ("handoff", handoff), ("ask_info", ask_info), ("research", research),
                     ("write", write), ("check", check), ("approve", approve)]:
        b.add_node(name, fn)
    b.add_edge(START, "analyze")
    b.add_conditional_edges("analyze", route, ["handoff", "ask_info", "research"])
    b.add_edge("handoff", END)
    b.add_edge("ask_info", END)
    b.add_edge("research", "write")
    b.add_edge("write", "check")
    b.add_conditional_edges("check", route_check, ["write", "approve"])
    b.add_edge("approve", END)
    return b.compile(checkpointer=InMemorySaver())  # 종료하면 소멸. 재개 시 중단 노드 처음부터 실행


def make_model():
    load_dotenv(config.ROOT / ".env")
    return ChatGoogleGenerativeAI(model=config.MODEL, temperature=0.0, timeout=config.MODEL_TIMEOUT,
                                  max_retries=config.MODEL_RETRIES)


def make_analyzer(model):
    """구조화 출력으로 감정·이관·상황을 추정. 감정 평가 실험(evaluate.py)도 같은 함수를 씀."""
    Analysis = create_model(
        "Analysis",
        emotion=(Literal[tuple(config.EMOTIONS)], Field(description="텍스트에 나타난 감정의 작업용 분류. 중립은 명확한 감정 표현이 관찰되지 않음")),
        uncertain=(bool, Field(description="문맥이 부족하거나 단서가 상충해 감정 추정이 불확실하면 true. 중립과 별개")),
        evidence=(str, Field(description="원문에서 짧게 인용한 감정 표현. 명확한 표현이 없으면 빈 문자열")),
        handoff=(bool, Field(description=config.HANDOFF_RULE + ". 감정 라벨과 별개로 판단")),
        needs_record=(bool, Field(description="답하려면 질문한 학생 본인의 이수 학점·평점·학적·신청 상태를 시스템에서 확인해야 하면 true. "
                                              "기준·기간·감면 비율 같은 규정만 묻는 질문은 false. 학번 포함 여부와 별개로 판단")),
        tuition_burden=(bool, Field(description=config.BURDEN_RULE)),
    )
    prompt = "표현된 감정, 이관 조건, 본인 성적 확인 필요 여부, 등록금 부담 언급을 구분해 분석하세요.\n\n"
    return RunnableLambda(lambda message: prompt + message) | model.with_structured_output(Analysis)


@asynccontextmanager
async def connect_system(log):
    """별도 MCP 서버에 연결하고 조회 도구만 골라 돌려줌."""
    start = perf_counter()
    async with MCPAdapter(config.ROOT / "mcp_server.py") as adapter:
        tools = [t for t in await adapter.list_tools() if t.name in READ_TOOLS]
        if {t.name for t in tools} != READ_TOOLS:
            raise ValueError("허용한 MCP 조회 도구가 없음. 서버 도구명과 허용 목록을 맞추세요.")
        log.emit("mcp_connected", tools=[t.name for t in tools], seconds=round(perf_counter()-start, 3))
        yield tools


@asynccontextmanager
async def create_runtime(log, use_style=True):
    model = make_model()
    async with connect_system(log) as system_tools:
        policy_agent = create_agent(model, tools=[rag_tools.search_policy], system_prompt=f"당신은 {config.POLICY_ROLE}입니다. 반드시 문서를 검색해 조항·출처를 보고하세요. 요청에 주제가 여러 개면 주제마다 검색어를 하나씩 만들어 한꺼번에 검색하고, 같은 주제를 표현만 바꿔 다시 검색하지 마세요. 조항마다 한 줄로 쓰고, 관련 근거가 없으면 없다고 쓰세요. 사용자 안내문은 쓰지 마세요.")
        system_agent = create_agent(model, tools=system_tools, system_prompt=f"당신은 {config.SYSTEM_ROLE}입니다. 도구로 조회한 값만 보고하세요. 원문에 있는 학번만 쓰고 학번을 지어내지 마세요. 서버가 오류를 돌려주면 오류 내용을 그대로 보고하세요. 기준 충족 여부와 신청 가능 여부는 서버 값(eligible·shortfall, can_apply·reasons)을 그대로 보고하세요. 장학 신청을 접수하지 마세요.")
        found = empty_evidence()  # 이번 실행에서 워커가 실제로 받은 도구 결과

        async def ask(agent, message, name):
            result = await agent.ainvoke({"messages": [{"role": "user", "content": message}]},
                                       config={"callbacks": [log], "metadata": {"agent": name},
                                               "recursion_limit": config.AGENT_LIMIT})
            add_evidence(found, result["messages"])
            return result["messages"][-1].text

        @tool
        async def ask_policy_agent(request: str) -> str:
            """문서 담당에게 규정 근거를 물어본다."""
            return await ask(policy_agent, request, "장학 규정 워커")

        @tool
        async def ask_system_agent(request: str) -> str:
            """학사 시스템 담당에게 학적·성적·장학 신청 상태를 물어본다. 원문 학번을 함께 넘긴다."""
            return await ask(system_agent, request, "학사 시스템 워커")

        ask_policy_agent.description = config.POLICY_WHEN
        ask_system_agent.description = config.SYSTEM_WHEN + ". 원문의 학번을 함께 전달한다."
        supervisor = create_agent(model, tools=[ask_policy_agent, ask_system_agent],
                                  system_prompt=f"당신은 {config.SERVICE} 조사 감독입니다. 필요한 담당에게만 물어보세요. 규정 판단은 문서 담당, 학생 본인의 현재 상태는 시스템 담당에게 확인하고 조항 번호와 조회값을 빠뜨리지 말고 보고하세요. 학번이 있고 신청 가능 여부를 묻는 질문은 두 담당 모두에게 확인하고, 문서 담당에게는 자격 기준, 신청 기간, 기준에 못 미칠 때 다음 학기에 다시 신청하는 조건을 물어보세요. 직접 추측하지 마세요. 답장을 작성하거나 접수·지급을 약속하지 마세요.")
        writer_agent = create_agent(model, tools=[], system_prompt=f"당신은 {config.SERVICE} 답변 담당입니다. 문서의 응대 예문은 그대로 복사할 의무가 없습니다. 관찰된 표현에만 근거해 응대 지침을 적용하고 사실·규정 조건은 바꾸지 마세요.\n" + "\n".join(config.WRITER_RULES))

        async def investigate(request):
            found.update(empty_evidence())
            facts = await ask(supervisor, request, "오케스트레이터")
            return {"facts": facts, "evidence": dict(found)}

        async def writer(prompt):
            return await ask(writer_agent, prompt, "작성")

        yield build_graph(make_analyzer(model), investigate, writer, log, use_style)


def server_verdict(evidence):
    """승인자에게 보일 서버 판정 한 줄. 모델이 쓴 말이 아니라 조회 도구가 돌려준 값."""
    app = evidence["application"] or {}
    if "can_apply" in app:
        return "신청 가능" if app["can_apply"] else "신청 불가 - " + ", ".join(app["reasons"])
    return app.get("error", "조회하지 않음")


def ask_person(pause):
    """사람이 초안과 근거를 보고 터미널에서 직접 정함. 승인해도 실제 발송은 없음."""
    server = server_verdict(pause["evidence"])
    print(f"\n[승인 대기] 안내문 초안\n{pause['draft']}\n[서버 판정] {server}\n[검색된 조항] {', '.join(pause['evidence']['articles']) or '없음'}"
          f"\n[검토 결과] {' / '.join(pause['issues']) or '걸린 규칙 없음'}")
    while True:
        try:
            answer = input("승인하려면 approve, 거절하려면 reject 를 입력: ").strip().lower()
        except EOFError:
            return "pause"  # 입력할 사람이 없으면 승인하지 않고 멈춤
        if answer in ("approve", "reject"):
            return answer


def summary(log, start):
    """실행 시간과 호출 수. 인덱싱·연결 준비 시간을 따로 적어 비교할 수 있게 함."""
    return {"seconds": round(perf_counter()-start, 3), "index_seconds": rag_tools.INDEX["seconds"], **log.usage}


async def run(args):
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:6]
    output = config.ROOT / "results"
    output.mkdir(exist_ok=True)
    log = Log(output / f"{run_id}.jsonl")
    message = config.CASES[args.case] if args.message is None else args.message.strip()
    log.emit("start", mode="real_api", variant="multi" if not args.no_style else "multi_no_style", run_id=run_id,
             case=args.case if args.message is None else "(직접 입력)", model=config.MODEL, code=config.code_version(), message=message)
    start = perf_counter()
    try:
        async with create_runtime(log, use_style=not args.no_style) as graph:
            cfg = {"configurable": {"thread_id": run_id}, "recursion_limit": config.GRAPH_LIMIT}
            out = await graph.ainvoke({"message": message}, cfg)
            if "__interrupt__" in out:
                pause = out["__interrupt__"][0].value
                log.emit("paused", draft=pause["draft"], server=server_verdict(pause["evidence"]), articles=list(pause["evidence"]["articles"]),
                         issues=pause["issues"], approval_target="안내문만, 실제 발송 없음")
                by_person = args.decision == "ask"
                decision = ask_person(pause) if by_person else args.decision
                if decision == "pause":
                    log.emit("finish", status="paused_memory_only", **summary(log, start))
                    return  # 프로세스 종료로 상태 소멸. 영구 대기 서비스가 아님
                log.emit("decision", value=decision, by="터미널 입력" if by_person else "실행 옵션")
                out = await graph.ainvoke(Command(resume=decision), cfg)
            log.emit("finish", status=out["status"], reply=out["reply"], **summary(log, start))
    except Exception as e:
        # MCP 서버·모델 오류. 확인하지 못한 내용을 추측해 답하지 않고 보류함. 오류 내용에 비밀정보가 있을 수 있어 타입만 기록
        names = [type(x).__name__ for x in getattr(e, "exceptions", [e])]
        log.emit("error", error_type=names)
        log.emit("finish", status="error", reply=config.ERROR_REPLY, **summary(log, start))
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=list(config.CASES), default="neutral")
    parser.add_argument("--message", help="가상 사용자 문장 직접 입력")
    parser.add_argument("--decision", choices=["approve", "reject", "pause", "ask"], default="approve",
                        help="ask = 사람이 초안을 보고 터미널에서 직접 입력. 나머지는 코드가 넣는 모사 값")
    parser.add_argument("--no-style", action="store_true", help="비교 실험용: 응대 지침을 작성 담당에게 주지 않음")
    args = parser.parse_args()
    if args.message is not None and not args.message.strip():
        parser.error("질문이 비어 있음")
    asyncio.run(run(args))

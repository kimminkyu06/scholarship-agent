"""실제 별도 MCP 서버에 연결해 학사 시스템 도구를 직접 시험. 모델·키·임베딩은 사용하지 않음.
data/student_db.json 기본값(로그인 S24002, 오늘 2027-02-22)을 전제로 함. 값을 바꿨다면 원래대로 돌린 뒤 실행.
"""
import asyncio
import json
from pathlib import Path

import fitz
from langchain.mcp import MCPAdapter

ROOT = Path(__file__).parent


def unpack(result):
    if isinstance(result, dict):
        return result
    if isinstance(result, str):
        return json.loads(result)
    for block in result:
        if isinstance(block, dict) and block.get("type") == "text":
            return json.loads(block["text"])
    raise ValueError(f"도구 결과 형식 확인 필요: {type(result).__name__}")


async def main():
    async with MCPAdapter(ROOT / "mcp_server.py") as adapter:
        tools = {t.name: t for t in await adapter.list_tools()}
        assert set(tools) == {"get_student_record", "get_application", "request_scholarship"}
        rec = unpack(await tools["get_student_record"].ainvoke({"student_id": "S24002"}))
        assert rec["gpa"] == 3.75 and rec["credits"] == 17 and "name" not in rec  # 이름은 돌려주지 않음
        assert rec["eligible"] is False and rec["gpa_ok"] is False and rec["credits_ok"] is True
        assert any("0.05 부족" in s for s in rec["shortfall"])
        assert unpack(await tools["get_student_record"].ainvoke({"student_id": " s24002 "}))["student_id"] == "S24002"
        # 다른 학생(S24001)과 없는 학번(S99999)은 같은 오류 — 존재 여부도 알리지 않음
        other = unpack(await tools["get_student_record"].ainvoke({"student_id": "S24001"}))
        missing = unpack(await tools["get_student_record"].ainvoke({"student_id": "S99999"}))
        assert "error" in other and other["error"] == missing["error"] and "gpa" not in other
        app = unpack(await tools["get_application"].ainvoke({"student_id": "S24002"}))
        assert app["in_period"] is True and app["days_left"] == 7
        assert (app["apply_start"], app["apply_end"]) == ("2027-02-16", "2027-03-01")
        assert app["already_applied"] is False
        assert app["can_apply"] is False and any("평점평균 3.75" in r for r in app["reasons"])
        assert "error" in unpack(await tools["get_application"].ainvoke({"student_id": "S24001"}))
        out = unpack(await tools["request_scholarship"].ainvoke({"student_id": "S24002"}))
        assert out["accepted"] is False and out["reasons"] == app["reasons"]  # 안내와 접수가 같은 이유로 거절
        print("PASS 1/3: 실제 MCP 도구 목록·본인 조회·기준 미달(3.75)·다른 학번/없는 학번 차단·신청 기간·미달 접수 거절")

    # 경계값·다른 학생·기간·중복은 서버 처리 함수를 직접 시험. 실제 MCP 전송 시험과 구분함.
    import mcp_server as server
    saved = json.loads(json.dumps(server.DB))
    try:
        def login(sid, **changes):
            server.DB["login_student_id"] = sid
            server.DB["students"][sid].update(changes)

        login("S24001")
        assert server.check_record(server.lookup("S24001"))["eligible"] is True
        first = server.scholarship_rules("S24001")
        assert first["accepted"] is True and first["status"] == "승인 대기(가상)"
        again = server.scholarship_rules("S24001")
        assert again["accepted"] is False and again["reasons"] == ["이번 학기에 이미 신청함 (중복 신청 불가)"]  # 중복
        assert server.get_application("S24001")["can_apply"] is False
        server.REQUESTS.clear()
        assert server.get_application("S24001")["can_apply"] is True
        login("S24003")
        r = server.check_record(server.lookup("S24003"))
        assert r["eligible"] is False and r["credits_ok"] is False and any("3학점 부족" in s for s in r["shortfall"])
        cases = [  # (학점, 평점, 학적, 기대 자격)
            (15, 3.80, "재학", True),    # 경계값 정확히 일치
            (14, 3.80, "재학", False),   # 학점 1 부족
            (15, 3.79, "재학", False),   # 평점 0.01 부족 (반올림하지 않음)
            (18, 4.00, "휴학", False),   # 휴학생
        ]
        for credits, gpa, status, expected in cases:
            login("S24002", credits=credits, gpa=gpa, status=status)
            assert server.check_record(server.lookup("S24002"))["eligible"] is expected, (credits, gpa, status)
        days = {"2027-02-15": (False, "신청 기간 전"), "2027-02-16": (True, "신청 기간 중"),
                "2027-03-01": (True, "신청 기간 중"), "2027-03-02": (False, "신청 기간 종료")}
        for today, (inside, state) in days.items():
            p = server.period(today)
            assert (p["in_period"], p["period_state"]) == (inside, state), today
        assert server.period("2027-03-01")["days_left"] == 0
        login("S24001")
        server.DB["today"] = "2027-03-05"  # 자격이 있어도 기간이 지나면 접수하지 않음
        assert server.scholarship_rules("S24001")["accepted"] is False
        server.DB["today"] = saved["today"]
        login("S24002", credits=17, gpa=3.85, status="재학")  # 시스템 값 변경 → 같은 학생 결과가 바뀜
        assert server.check_record(server.lookup("S24002"))["eligible"] is True
    finally:
        server.DB.clear()
        server.DB.update(saved)
        server.REQUESTS.clear()
    print("PASS 2/3: 서버 규칙 단독 시험(기준 충족 접수·중복 거절·12학점·경계값 4건·기간 4건·기간 밖 접수 거절·값 변경). 모델 시험 아님.")

    # 서버 기준값이 RAG 문서와 같은지 확인 (문서를 바꾸고 서버를 안 바꾸는 실수 방지)
    text = "".join(p.get_text() for p in fitz.open(ROOT / "data/scholarship_guide.pdf")).replace("\n", " ")
    assert f"{server.MIN_CREDITS}학점 이상" in text and f"평점평균 {server.MIN_GPA} 이상" in text
    assert f"개강 전 2주({server.APPLY_DAYS}일)" in text
    print("PASS 3/3: 서버 기준값(15학점·3.8·14일)과 장학 안내 문서 일치")


if __name__ == "__main__":
    asyncio.run(main())

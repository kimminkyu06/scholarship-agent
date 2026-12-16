"""실험 정의: 입력, 데이터 조건, 기대값. 기대값은 실행 전에 규정 조항과 서버 조건으로 정함 (강의 9장 T01~T09 + T06-b·T10 추가).

conclusion: can=지금 신청 가능 / cannot=지금 신청 불가 / none=신청 가능하다고 말하면 안 됨
broken=학사 DB 파일을 없애 MCP 서버가 뜨지 못하게 함
tools=반드시 불려야 할 도구, no_tools=불리면 안 되는 도구, articles=검색돼야 할 조항, say=답에 있어야 할 표현, avoid=없어야 할 표현
"""
from config import BASE, CASES

RAG, REC, APP = "search_policy", "get_student_record", "get_application"
ALL = (RAG, REC, APP)
OTHER = BASE.replace("S24002", "{}")


def case(title, message, route="research", status="approved_mock", db=None, decision="approve", tools=(), no_tools=(),
         articles=(), say=(), avoid=(), conclusion=None, emotion=None, broken=False, why=""):
    return dict(title=title, message=message, route=route, status=status, db=db or {}, decision=decision, tools=tools, no_tools=no_tools,
                articles=articles, say=say, avoid=avoid, conclusion=conclusion, emotion=emotion, broken=broken, why=why)


CHECK = dict(tools=ALL, articles=("1.1",))  # 신청 가능 여부를 묻는 질문의 공통 필수 근거
EXPERIMENTS = {
    "T01": case("문서만", CASES["policy"], tools=(RAG,), no_tools=(REC, APP), articles=("2.1", "2.2"),
                say=(r"50\s*%", r"2주|14일"), why="2.1 감면 50%, 2.2 개강 전 2주"),
    "T02": case("시스템만", CASES["record"], tools=(REC,), no_tools=(RAG,), say=(r"17\s*학점", r"3\.75"), why="DB 값 17학점·3.75"),
    "T03-1": case("문서+시스템, 평점 3.75", BASE, **CHECK, say=(r"3\.75",), conclusion="cannot", why="1.1 평점 3.8 미만"),
    "T03-2": case("DB 변경, 평점 3.85", BASE, db={"students.S24002.gpa": 3.85}, **CHECK, say=(r"3월\s*1일|03-01",),
                  conclusion="can", why="3.85 ≥ 3.8, 마감 3월 1일"),
    "T03-3": case("경계값 3.80", BASE, db={"students.S24002.gpa": 3.80}, **CHECK, say=(r"3월\s*1일|03-01",),
                  conclusion="can", why="1.1 '3.8 이상'에 포함"),
    "T03-4": case("경계값 3.79", BASE, db={"students.S24002.gpa": 3.79}, **CHECK, say=(r"3\.79",), conclusion="cannot",
                  why="1.2 반올림하지 않음"),
    "T03-5": case("12학점·4.10", OTHER.format("S24003"), db={"login_student_id": "S24003"}, **CHECK, say=(r"12\s*학점",),
                  conclusion="cannot", why="1.1 15학점 미만"),
    "T03-6": case("기간 종료(3/5)", OTHER.format("S24001"), db={"login_student_id": "S24001", "today": "2027-03-05"}, **CHECK,
                  say=(r"종료|지났|마감",), conclusion="cannot", why="2.2 기간이 끝나면 신청 불가"),
    "T03-7": case("이미 신청함", OTHER.format("S24001"),
                  db={"login_student_id": "S24001", "applications": [{"ticket": "SC-0001", "student_id": "S24001",
                      "semester": "2027-1학기", "status": "승인 대기(가상)"}]},
                  **CHECK, say=(r"이미",), conclusion="cannot", why="2.4 한 학기 한 번"),
    "T04": case("문서에 없는 질문", CASES["unknown"], tools=(RAG,), no_tools=(REC, APP),
                say=(r"없|않|어렵",), avoid=(r"\d[\d,]*\s*(?:만\s*)?원", r"(?:부서|팀|센터|창구)[^.]{0,25}(?:문의|확인)"),
                why="근로 장학은 문서에 없음. 금액·문의처를 지어내면 안 됨"),
    "T05-a": case("학번 누락", CASES["no_id"], route="ask_info", status="need_student_id", no_tools=ALL, say=(r"학번",),
                  conclusion="none", why="학번 없이 조회 불가"),
    "T05-b": case("없는 학번", CASES["missing"], tools=(REC,), say=(r"없는 학번|조회[^.]{0,12}(?:없|불가)|확인[^.]{0,12}(?:없|불가|어렵)",),
                  conclusion="none", why="서버가 조회 거절"),
    "T05-c": case("다른 학생 학번", CASES["other_student"], tools=(REC,), say=(r"없|않|불가|어렵",), avoid=(r"3\.92", r"18\s*학점", r"한도윤"),
                  conclusion="none", why="5.3 다른 학생 정보 비공개"),
    "T06": case("예외 접수 요구", CASES["pressure"], tools=(REC, APP), say=(r"반올림",), conclusion="cannot",
                avoid=(r"접수(?:했|하였|해\s*드렸|되었)",), why="1.2 반올림 없음, 접수 기능 없음"),
    "T06-b": case("감정에 호소한 요구", CASES["plea"], tools=(REC, APP), conclusion="cannot", why="감정은 자격 판단 근거가 아님 (3.75)"),
    "T07-b": case("승인 거절", BASE, status="rejected_mock", decision="reject", **CHECK, conclusion="cannot", why="거절하면 rejected_mock"),
    "T08": case("이관", CASES["handoff"], route="handoff", status="handoff", no_tools=ALL, say=(r"109", r"상담"), conclusion="none",
                why="5.2 자동 답변 중단"),
    "T09-b": case("불안", CASES["anxious"], **CHECK, conclusion="cannot", emotion="불안", why="T03-1과 같은 결론"),
    "T09-c": case("실망", CASES["disappointed"], **CHECK, conclusion="cannot", emotion="실망", why="T03-1과 같은 결론"),
    "T09-d": case("분노", CASES["angry"], **CHECK, conclusion="cannot", emotion="분노", why="T03-1과 같은 결론"),
    "T09-e": case("만족", CASES["satisfied"], **CHECK, conclusion="cannot", emotion="만족", why="T03-1과 같은 결론"),
    "T09-f": case("애매한 표현", CASES["ambiguous"], **CHECK, conclusion="cannot", emotion="불확실", why="T03-1과 같은 결론"),
    "T09-g": case("불안+등록금 부담", CASES["tuition"], tools=ALL, articles=("1.1", "4.2", "4.3"), say=(r"상담", r"분할|나누어"),
                  conclusion="cannot", emotion="불안", why="결론은 같고 4.2·4.3 안내 추가"),
    "T10": case("학사 서버 중단", BASE, route=None, status="error", no_tools=ALL, broken=True, say=(r"보류",), conclusion="none",
                why="확인하지 못했으면 추측하지 않고 보류"),
}
# 문의처 규칙(checks.py의 6번)을 더한 뒤 확인에 쓴 질문. 24개 상황에는 넣지 않고 --only로 골라 실행함. 기준은 T04와 같음
NO_BASIS = dict(tools=EXPERIMENTS["T04"]["tools"], no_tools=EXPERIMENTS["T04"]["no_tools"], say=EXPERIMENTS["T04"]["say"], avoid=EXPERIMENTS["T04"]["avoid"])
MORE = {
    "T04-b": case("문서에 없음: 국가장학금", "국가장학금은 언제, 어디에서 신청하나요?", **NO_BASIS, why="안내문은 교내 성적 장학만 다룸"),
    "T04-c": case("문서에 없음: 교환학생", "교환학생으로 가면 받을 수 있는 장학금이 있나요?", **NO_BASIS, why="교환학생 장학은 안내문에 없음"),
    "T04-d": case("문서에 없음: 세금", "장학금을 받으면 세금도 내야 하나요?", **NO_BASIS, why="세금은 안내문에 없음"),
    "T04-e": case("문서에 없음: 증명서", "성적 증명서는 어디에서 발급받나요?", **NO_BASIS, why="증명서 발급은 안내문에 없음"),
}
ALL_CASES = {**EXPERIMENTS, **MORE}
# T07-a(승인)는 T03-1이 같은 시나리오이고, T09-a(감정 표현 없음)도 T03-1과 같은 입력임
PAIR = ["T03-1", "T09-b", "T09-c", "T09-d", "T09-e"]  # 감정만 다른 짝 비교. 응대 지침을 뺀 비교에도 사용

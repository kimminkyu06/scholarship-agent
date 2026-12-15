"""별도 MCP 서버: 한빛 캠퍼스 가상 학사 시스템 (성적 장학).
직접 실행하지 않음. project.py 또는 test_server.py가 실제 MCP 연결(stdio)로 띄움.
조사 담당(학사 시스템 워커)에는 조회 도구 2개만 제공하고, request_scholarship은
서버 안전 검사 연습·직접 테스트용으로만 둔다 (에이전트 팀에 노출하지 않음).
기준 비교·날짜 계산은 모델이 아니라 이 서버 코드가 한다.
"""
import json
from datetime import date, timedelta
from pathlib import Path

from fastmcp import FastMCP

mcp = FastMCP("hanbit-scholarship")
DB_FILE = Path(__file__).resolve().parent / "data/student_db.json"
DB = json.loads(DB_FILE.read_text(encoding="utf-8"))  # 서버가 뜰 때 한 번 읽음. 파일을 바꾸면 다음 실행부터 반영

# 장학 안내 문서(data/scholarship_guide.pdf)의 1.1·2.2와 일치시킨 기준. 문서를 바꾸면 함께 점검
MIN_CREDITS = 15
MIN_GPA = 3.8
APPLY_DAYS = 14  # 개강 전 2주
REQUESTS = []  # 프로세스 종료 시 소멸. 실제 장학 신청·지급 처리 없음


def lookup(student_id):
    """가상 로그인 학생 본인만 조회. 다른 학번과 없는 학번은 같은 오류로 돌려 존재 여부도 알리지 않음."""
    key = (student_id or "").strip().upper()
    if key != DB["login_student_id"] or key not in DB["students"]:
        return {"error": "로그인한 본인 학번이 아니거나 없는 학번이라 조회할 수 없음", "student_id": key}
    # 이름은 안내에 필요하지 않으므로 돌려주지 않음 (필요한 값만 제공)
    return {"student_id": key, **{k: v for k, v in DB["students"][key].items() if k != "name"}}


def check_record(student):
    """자격 기준 비교. 평점은 반올림하지 않음 (문서 1.2)."""
    credits_ok = student["credits"] >= MIN_CREDITS
    gpa_ok = student["gpa"] >= MIN_GPA  # 포털 값(소수 둘째 자리) 그대로 비교
    status_ok = student["status"] == "재학"
    shortfall = []
    if not status_ok:
        shortfall.append(f"학적 상태 {student['status']} (재학생만 신청 가능)")
    if not credits_ok:
        shortfall.append(f"이수 학점 {student['credits']}학점 (기준 {MIN_CREDITS}학점 이상, "
                         f"{MIN_CREDITS - student['credits']}학점 부족)")
    if not gpa_ok:
        shortfall.append(f"평점평균 {student['gpa']:.2f} (기준 {MIN_GPA} 이상, {MIN_GPA - student['gpa']:.2f} 부족)")
    return {"credits_ok": credits_ok, "gpa_ok": gpa_ok, "status_ok": status_ok,
            "eligible": credits_ok and gpa_ok and status_ok, "shortfall": shortfall}


def period(today=None):
    """신청 기간 = 개강일 전날까지 14일. 남은 일수는 마감일 - 오늘."""
    today = date.fromisoformat(today or DB["today"])
    start_class = date.fromisoformat(DB["semester_start"])
    end = start_class - timedelta(days=1)
    start = end - timedelta(days=APPLY_DAYS - 1)
    in_period = start <= today <= end
    state = "신청 기간 중" if in_period else ("신청 기간 전" if today < start else "신청 기간 종료")
    return {"today": today.isoformat(), "apply_start": start.isoformat(), "apply_end": end.isoformat(),
            "in_period": in_period, "period_state": state, "days_left": (end - today).days if in_period else None}


def applied(student_id):
    return [a for a in DB["applications"] + REQUESTS
            if a["student_id"] == student_id and a["semester"] == DB["semester"]]


def block_reasons(student):
    """지금 신청할 수 없는 이유 목록. 비어 있으면 신청 가능.
    조회(get_application)와 접수(request_scholarship)가 같은 함수를 써서 안내와 접수 결과가 어긋나지 않게 함."""
    reasons = list(check_record(student)["shortfall"])
    now = period()
    if not now["in_period"]:
        reasons.append(f"{now['period_state']} ({now['apply_start']} ~ {now['apply_end']})")
    if applied(student["student_id"]):
        reasons.append("이번 학기에 이미 신청함 (중복 신청 불가)")
    return reasons


@mcp.tool
def get_student_record(student_id: str) -> dict:
    """학번으로 학적 상태, 직전 학기 이수 학점·평점평균, 성적 장학 기준 충족 여부와 부족한 항목을 조회한다.
    기준 비교는 서버가 계산한다. 로그인한 본인 학번만 조회된다."""
    student = lookup(student_id)
    if "error" in student:
        return student
    return {**student, "criteria": {"min_credits": MIN_CREDITS, "min_gpa": MIN_GPA}, **check_record(student)}


@mcp.tool
def get_application(student_id: str) -> dict:
    """학번으로 이번 학기 성적 장학을 지금 신청할 수 있는지(can_apply)와 안 되는 이유(reasons), 신청 기간, 남은 일수, 신청 내역을 조회한다.
    자격·날짜·중복 판단은 서버가 한다. 로그인한 본인 학번만 조회된다."""
    student = lookup(student_id)
    if "error" in student:
        return student
    history = applied(student["student_id"])
    reasons = block_reasons(student)
    return {"student_id": student["student_id"], "semester": DB["semester"], **period(),
            "already_applied": bool(history), "applications": history, "can_apply": not reasons, "reasons": reasons}


def scholarship_rules(student_id: str) -> dict:
    """서버의 신청 접수 함수. 모델 없이도 조건을 시험할 수 있게 분리함."""
    student = lookup(student_id)
    if "error" in student:
        return {"accepted": False, **student}
    reasons = block_reasons(student)
    if reasons:
        return {"accepted": False, "note": "접수 거절", "reasons": reasons}
    ticket = f"SC-{len(REQUESTS)+1:04d}"
    REQUESTS.append({"ticket": ticket, "student_id": student["student_id"], "semester": DB["semester"],
                     "status": "승인 대기(가상)"})
    return {"accepted": True, "ticket": ticket, "status": "승인 대기(가상)",
            "note": "장학위원회 심사 전이며 지급 확정이 아님. 실제 신청·지급 처리 없음"}


@mcp.tool
def request_scholarship(student_id: str) -> dict:
    """가상 성적 장학 신청을 승인 대기로 접수한다. 재학·15학점·평점 3.8·신청 기간·중복 신청을 서버가 확인하며
    실제 신청·지급은 하지 않는다. (에이전트 팀에는 주지 않는 직접 시험용)"""
    return scholarship_rules(student_id)


if __name__ == "__main__":
    mcp.run(show_banner=False)

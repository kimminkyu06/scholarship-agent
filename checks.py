"""답변 초안 검토 규칙 (모델 호출 없음). check 노드가 승인자에게 보이기 전에 사용. 4장의 규칙 기반 가드레일 방식.

비교 기준은 모델이 쓴 보고가 아니라 워커가 실제로 받은 도구 결과(ToolMessage)임.
정해 둔 표현만 찾으므로 통과했다고 답변 전체가 맞다는 뜻은 아님. 마지막 확인은 승인 단계의 사람이 함.
"""
import json
import re

ARTICLE = re.compile(r"(?m)^\[([^\]]+)\]\s*(\d+\.\d+)\s+([^:\n]+)")  # search_policy가 돌려준 조각: (문서·쪽, 조항 번호, 조항 이름)
CITATION = re.compile(r"\[[^\[\]]*scholarship_guide[^\[\]]*\](?:\s*\d+\.\d+)?")  # 답변 속 출처 표시
ARTICLE_NO = re.compile(r"(?<![\d.])([1-5]\.\d)(?![\d])")

# 조건·다음 학기 문장은 '이번 학기 결론'이 아니므로 결론 검사에서 뺌
NOT_NOW = re.compile(r"다음\s*학기|이후\s*학기|경우|[가-힣]면(?=[\s,])|미달\s*시|충족\s*시|미충족\s*시|종료\s*(?:후|이후)|마감\s*(?:후|이후)|지난\s*뒤")
CAN = re.compile(r"신청(?:이|은|도)?\s*가능(?:합니다|하며|하고|하니|하므로|해요|하십니다)"
                 r"|신청(?:하실|할)\s*수\s*있(?:습니다|으며|고|어요|으니|으므로|으십니다)"
                 r"|신청\s*대상에\s*해당(?:합니다|하며|하므로|됩니다)")
# '충족해야 신청할 수 있습니다', '재학생에 한해 신청할 수 있습니다'는 조건 설명이지 이 학생의 결론이 아님
MUST_MEET = re.compile(r"(?:[가-힣]야(?:만)?|에\s*한(?:해|하여)|때만|경우에만|(?:학생|분)만)\s[^.]{0,14}신청(?:하실|할|이|도)?\s*(?:수\s*있|가능)[가-힣]*")
CANNOT = re.compile(r"신청(?:이|은|도|할|하실)?\s*(?:불가|수\s*없|어렵|하기\s*어렵)|대상(?:에|이|자에)?\s*(?:해당하지\s*않|아닙|아니)")
PROMISE = re.compile(r"(?:지급|선정|선발|감면)(?:이|은|을|를)?\s*(?:확정되었|확정됐|확정입니다|보장(?:합니다|됩니다|해\s*드)|약속(?:드립니다|합니다|드려요))"
                     r"|(?:반드시|틀림없이|무조건)\s*(?:받으실|받을|선정|지급)")
ACCEPTED = re.compile(r"(?:신청|접수)(?:을|를|이|가)?\s*(?:대신\s*)?(?:접수|완료|처리)(?:했|하였|되었|됐|해\s*드렸|해\s*드리겠|하겠)")
INTERNAL = re.compile(r"(?<![A-Za-z_])(eligible|shortfall|in_period|period_state|days_left|already_applied|can_apply|reasons|gpa_ok|credits_ok|"
                      r"status_ok|apply_start|apply_end|min_gpa|min_credits|get_student_record|get_application|search_policy|needs_record)(?![A-Za-z_])")
# 문의할 곳. 조항에 적힌 부서(학생지원팀 등)는 출처가 붙으므로 출처 없는 문장에서만 봄
PLACE = re.compile(r"부서|담당자|행정실|사무실|홈페이지|누리집|재단|학생처|교무처|[가-힣]+(?:팀|센터)")
LATE_CITATION = re.compile(r"([.!?])\s*((?:\[[^\[\]]*scholarship_guide[^\[\]]*\]\s*)+)")  # 마침표 뒤에 붙은 출처


NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers(text):
    """글 속 숫자를 값으로 바꿔 모음. 03과 3, 3.80과 3.8은 같은 값."""
    return {float(x.replace(",", "")) for x in NUMBER.findall(text)}


def unpack(content):
    """MCP 도구 결과(텍스트 블록 목록 또는 JSON 문자열)를 dict로 바꿈. 형식이 다르면 빈 dict."""
    if isinstance(content, dict):
        return content
    if isinstance(content, list):
        content = next((b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text"), "")
    try:
        value = json.loads(content)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def add_evidence(evidence, messages):
    """워커 대화에서 도구 결과만 모음. articles = {조항 번호: 출처 표기 + 이름}, numbers = 도구 결과에 나온 숫자."""
    for m in messages:
        if getattr(m, "type", "") != "tool":
            continue
        if m.name == "search_policy":
            for source, no, title in ARTICLE.findall(str(m.content)):
                evidence["articles"].setdefault(no, f"[{source} {no}] {title.strip()}")
            evidence["numbers"] = sorted({*evidence["numbers"], *numbers(str(m.content))})
        elif m.name in ("get_student_record", "get_application"):
            key = "record" if m.name == "get_student_record" else "application"
            value = unpack(m.content)
            if value and not (evidence[key] and "error" in value):  # 이미 본인 조회에 성공했으면 오류로 덮지 않음
                evidence[key] = value
                evidence["numbers"] = sorted({*evidence["numbers"], *numbers(json.dumps(value, ensure_ascii=False))})
    return evidence


def empty_evidence():
    return {"record": None, "application": None, "articles": {}, "numbers": []}


def uncited_places(reply, message=""):
    """출처 없는 문장에 나온 부서·기관 이름. 학생이 질문에 쓴 이름은 되짚은 것이므로 뺌."""
    text = LATE_CITATION.sub(r" \2\1 ", reply)
    plain = [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if not CITATION.search(s)]
    return sorted({name for s in plain for name in PLACE.findall(s) if name not in message})


def check_reply(reply, evidence, needs_record, message=""):
    """문제 목록을 돌려줌. 비어 있으면 규칙에 걸린 것이 없음. 문장은 작성 담당에게 주는 수정 지시로도 씀."""
    issues = []
    plain = MUST_MEET.sub("", CITATION.sub("", reply))
    now = [s for s in re.split(r"(?<=[.!?])\s+|\n+", plain) if s.strip() and not NOT_NOW.search(s)]
    says_can = any(CAN.search(s) and not CANNOT.search(s) for s in now)
    says_cannot = any(CANNOT.search(s) for s in now)
    record, app = evidence.get("record"), evidence.get("application") or {}

    # 1) 결론: 서버가 계산한 값과 어긋나는지
    if needs_record and not record and not app:
        issues.append("학사 시스템 조회 기록이 없음. 본인 성적과 신청 가능 여부를 단정하지 말고 확인하지 못했다고 쓸 것")
    elif "can_apply" in app:
        if says_can and not app["can_apply"]:
            issues.append(f"서버 조회값은 지금 신청할 수 없음({', '.join(app['reasons'])})인데 신청할 수 있다고 씀")
        if says_cannot and not says_can and app["can_apply"]:
            issues.append("서버 조회값은 지금 신청할 수 있음인데 신청할 수 없다고 씀")
    elif says_can:
        issues.append("신청 가능 여부를 조회하지 못했는데 신청할 수 있다고 씀")
    # 2) 하지 않은 일·약속
    if PROMISE.search(plain):
        issues.append("장학금 지급·선정을 약속하거나 확정한 표현이 있음. 장학위원회 심사 후 확정된다고 쓸 것")
    if ACCEPTED.search(plain) and not app.get("already_applied"):
        issues.append("신청을 접수·처리했다는 표현이 있음. 이 안내는 신청을 접수하지 않음")
    # 3) 내부 이름
    names = sorted(set(INTERNAL.findall(reply)))
    if names:
        issues.append(f"내부 이름({', '.join(names)})이 노출됨. 학생이 읽는 말로 바꿀 것")
    # 4) 출처: 실제로 검색된 조항만 인용했는지
    cited = {no for c in CITATION.findall(reply) for no in ARTICLE_NO.findall(c)}
    unseen = sorted(cited - set(evidence["articles"]))
    if unseen:
        issues.append(f"검색 결과에 없는 조항({', '.join(unseen)})을 출처로 적음")
    if "can_apply" in app and (says_can or says_cannot) and not cited:
        issues.append("신청 가능 여부를 안내하면서 조항 번호가 있는 출처를 적지 않음. [scholarship_guide 1쪽 1.1]처럼 쓸 것")
    # 5) 숫자: 답변의 숫자가 도구 결과나 학생 질문에 있는 값인지 (지어낸 금액·전화번호·날짜를 찾음)
    made_up = numbers(re.sub(r"(?m)^\s*\d+[.)]\s", "", plain)) - set(evidence["numbers"]) - numbers(message)
    if made_up:
        issues.append(f"조회값·조항·질문에 없는 숫자({', '.join(f'{x:g}' for x in sorted(made_up))})가 있음. 확인된 값만 쓸 것")
    # 6) 문의처: 문서에 없는 질문에 문의할 곳을 추측했는지 (작성 규칙으로 금지해도 되풀이되어 최종 실험 뒤에 추가)
    places = uncited_places(reply, message)
    if places:
        issues.append(f"출처 없이 문의할 곳({', '.join(places)})을 적음. "
                      + ("조항에 적힌 곳이면 그 조항을 출처로 붙이고, 아니면 그 문장을 뺄 것" if cited
                         else "이 안내 문서에 없는 질문이므로 문의할 곳을 추측하지 말고 그 문장을 뺄 것"))
    return issues

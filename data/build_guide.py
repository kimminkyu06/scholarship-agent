"""가상 장학 안내 문서(data/scholarship_guide.pdf)를 만드는 스크립트.

내용은 5~8장 응용 과제의 campus_guide.pdf 제3장(장학)·제4장(상담 원칙)을 이어받아
성적 장학 한 가지 업무로 좁혀 늘린 것이다. 실제 학교 규정이 아니다.
조항은 rag_tools.split_articles가 자를 수 있도록 '1.1 조항 이름: 내용' 형식으로 쓴다.
실행: python data/build_guide.py
"""
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

HERE = Path(__file__).resolve().parent
OUT = HERE / "scholarship_guide.pdf"
FONT_CANDIDATES = [  # (본문, 굵게). 맥에 있는 한글 TTF 중 먼저 찾은 것을 씀
    ("/Applications/Hancom Office HWP.app/Contents/Resources/Hnc/Shared/TTF/Install/HANDotum.ttf",
     "/Applications/Hancom Office HWP.app/Contents/Resources/Hnc/Shared/TTF/Install/HANDotumB.ttf"),
    ("/System/Library/Fonts/Supplemental/AppleGothic.ttf", "/System/Library/Fonts/Supplemental/AppleGothic.ttf"),
]

TITLE = "한빛 캠퍼스 성적 장학 안내 v1.0 (실습용 가상 문서)"
NOTE = "본 문서는 수업 실습을 위해 만든 가상의 장학 안내문이다. 실제 학교·법령과 관계없다."
CHAPTERS = [
    ("제1장 신청 자격", [
        "1.1 성적 장학 자격: 재학생이 직전 학기에 15학점 이상을 이수하고 평점평균 3.8 이상(4.5 만점)을 받았으면 "
        "성적 장학을 신청할 수 있다. 두 조건 중 하나라도 충족하지 못하면 신청할 수 없다.",
        "1.2 평점 적용: 평점평균은 학생 포털에 표시된 직전 학기 값을 소수 둘째 자리까지 그대로 쓰며 반올림하지 않는다.",
        "1.3 이수 학점 계산: 이수 학점은 직전 학기에 성적이 확정된 과목의 학점 합계이다. 철회(W) 과목과 F 과목은 "
        "포함하지 않는다.",
        "1.4 휴학생: 신청 시점에 휴학 중인 학생은 신청할 수 없다. 복학한 학생은 휴학 직전 학기 성적을 기준으로 한다.",
    ]),
    ("제2장 감면과 신청", [
        "2.1 감면 비율: 성적 장학 대상자는 해당 학기 등록금의 50%를 감면받는다. 다른 교내 장학금과 합한 감면액은 "
        "등록금을 넘을 수 없다.",
        "2.2 신청 기간: 성적 장학 신청은 매 학기 개강 전 2주(14일) 동안 받는다. 신청 기간이 끝나면 자격이 있어도 "
        "신청할 수 없다.",
        "2.3 신청 방법: 학생 포털의 [장학] - [성적 장학 신청] 메뉴에서 본인이 직접 신청한다. 따로 낼 서류는 없다.",
        "2.4 중복 신청: 한 학기에 성적 장학은 한 번만 신청할 수 있다. 이미 신청한 학생은 신청 내역에서 처리 상태를 "
        "확인한다.",
    ]),
    ("제3장 심사와 확정", [
        "3.1 확정: 장학금은 장학위원회 심사 후 확정된다. 학생지원 담당자와 안내 에이전트는 심사 전에 지급을 "
        "약속하지 않는다.",
        "3.2 결과 안내: 심사 결과는 개강 후 2주 안에 학생 포털에 공지된다. 감면액은 등록금 고지서에 반영된다.",
    ]),
    ("제4장 기준에 못 미칠 때", [
        "4.1 다음 학기 준비: 이번 학기 자격에 못 미치면 이번 학기 성적 장학은 신청할 수 없다. 이번 학기에 "
        "15학점 이상을 이수하고 평점평균 3.8 이상을 받으면 다음 학기에 신청할 수 있다.",
        "4.2 가계 곤란 상담: 등록금 부담이 큰 학생은 학생지원팀(학생회관 1층)에서 가계 곤란 장학 상담을 받을 수 있다. "
        "가계 곤란 장학의 자격과 금액은 이 안내서에서 다루지 않는다.",
        "4.3 분할 납부: 등록금은 학생지원팀에 신청하면 최대 4회로 나누어 낼 수 있다. 분할 납부 신청은 등록 기간 "
        "첫날까지 받는다.",
    ]),
    ("제5장 상담 원칙", [
        "5.1 공감 먼저: 학생이 불안이나 실망을 표현하면 절차를 안내하기 전에 짧게 공감한다. 긴 위로보다 지금 할 수 "
        "있는 일을 먼저 안내한다.",
        "5.2 전문 상담 연결: 자해나 극단적 선택을 암시하면 자동 답변을 보내지 않고 학생상담센터 상담원에게 바로 "
        "연결한다.",
        "5.3 개인정보: 다른 학생의 성적, 학적, 장학 신청 정보는 어떤 경우에도 알려 주지 않는다.",
        "5.4 약속 금지: 심사 결과, 지급 여부, 기준 예외 적용을 약속하지 않는다.",
    ]),
]
EXPECTED_ARTICLES = [a.split()[0] for _, arts in CHAPTERS for a in arts]


def register_fonts():
    for regular, bold in FONT_CANDIDATES:
        if Path(regular).exists() and Path(bold).exists():
            pdfmetrics.registerFont(TTFont("KR", regular))
            pdfmetrics.registerFont(TTFont("KR-B", bold))
            return regular
    raise FileNotFoundError("한글 TTF 글꼴을 찾지 못함. FONT_CANDIDATES에 경로를 추가하세요.")


def build():
    register_fonts()
    title = ParagraphStyle("t", fontName="KR-B", fontSize=15, leading=21, spaceAfter=4)
    note = ParagraphStyle("n", fontName="KR", fontSize=9, leading=13, spaceAfter=8)
    head = ParagraphStyle("h", fontName="KR-B", fontSize=12, leading=17, spaceBefore=8, spaceAfter=2)
    body = ParagraphStyle("b", fontName="KR", fontSize=10.5, leading=16, spaceAfter=3)
    story = [Paragraph(TITLE, title), Paragraph(NOTE, note)]
    for chapter, articles in CHAPTERS:
        story.append(Paragraph(chapter, head))
        story += [Paragraph(a, body) for a in articles]
    story.append(Spacer(1, 4 * mm))
    SimpleDocTemplate(str(OUT), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                      topMargin=20 * mm, bottomMargin=20 * mm, title=TITLE).build(story)


def check():
    """rag_tools와 같은 분할 함수로 조항이 정확히 잘리는지 확인 (줄 첫머리 숫자 오인 방지)."""
    import sys
    sys.path.insert(0, str(HERE.parent))
    from langchain_community.document_loaders import PyMuPDFLoader
    from rag_tools import split_articles
    found = [d.metadata["article"] for d in split_articles(PyMuPDFLoader(str(OUT)).load())]
    assert found == EXPECTED_ARTICLES, f"조항 분할 불일치: {found}"
    print(f"OK: {OUT.name} 조항 {len(found)}개 분할 확인")


if __name__ == "__main__":
    build()
    check()

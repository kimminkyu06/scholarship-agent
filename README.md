# 성적 장학 신청 안내 인지감성 멀티 에이전트

등록금 걱정에 불안한 학생이 성적 장학을 신청할 수 있는지 물으면, 장학 규정(문서)과 본인 성적(시스템)을 함께 확인해 답하는 에이전트이다. 수업에서 제공한 `ch9_starter`를 바탕으로 **LangGraph + RAG + MCP**로 만들었다.

학교(한빛 캠퍼스), 장학 규정, 학생 데이터는 모두 **수업용 가상 설정**이며 실제 학교나 학생과 관계없다.

## 1. 해결하는 문제와 하지 않는 일

성적 장학을 신청할 수 있는지는 장학 규정(직전 학기 15학점 이상, 평점평균 3.8 이상, 개강 전 2주 동안 신청)과 본인의 학점, 평점, 신청 상태를 함께 봐야 알 수 있다. 규정만 검색하는 챗봇은 본인 성적을 모르고, 학사 시스템 화면은 기준에 못 미쳤을 때 무엇을 해야 하는지 설명하지 않는다.

| 원칙 | 구현 |
|---|---|
| 감정은 응대 방식만 바꾼다 | 추정한 감정 → `config.STYLE_RULES`의 응대 지침 → 작성 담당 |
| 등록금 부담은 조사 범위만 넓힌다 | `tuition_burden` → 가계 곤란 상담(4.2)·분할 납부(4.3) 조항을 더 찾게 함 |
| 신청 가능 여부는 서버 코드가 정한다 | MCP 서버의 `can_apply`와 이유. 모델이 계산하지 않음 |
| 지시를 지켰는지 코드로 확인한다 | `check` 노드가 초안을 서버 값, 검색된 조항, 숫자와 대조하고 출처 없는 문의처를 찾음 |
| 마지막은 사람이 정한다 | `interrupt()`로 멈추고 승인 또는 거절. 위기 표현은 상담원 이관 |

**하지 않는 일**: 실제 장학 신청 접수, 안내문 발송, 상담원 통보, 실제 로그인, 장학금 지급 약속.

| 기능 | 실제로 동작하는 것 | 모사인 것 |
|---|---|---|
| 문서 검색 (RAG) | 가상 PDF를 조항 단위로 나누어 임베딩하고 벡터 검색 | 장학 안내문 내용 |
| 시스템 조회 (MCP) | 별도 프로세스의 MCP 서버에 stdio로 연결해 조회, 자격·기간 계산 | 학생 데이터, 가상 로그인 학번 |
| 승인 | `interrupt()`로 실행이 멈추고 사람의 입력을 받아 이어짐 | `approved_mock` / `rejected_mock` 상태만 바뀜. 발송 없음 |
| 이관 | 위기 표현이면 자동 답변을 멈추고 상담 안내문으로 끝남 | 상담원에게 통보하지 않음 |
| 장학 신청 접수 | 없음 | `request_scholarship`은 서버 직접 시험용이며 에이전트에게 주지 않음 |

## 2. 구조

```
START → analyze ─┬─ handoff  (위기 표현: 상담원 이관) → END
                 ├─ ask_info (본인 성적이 필요한데 학번 없음) → END
                 └─ research (오케스트레이터 ⇄ 장학 규정 워커[RAG] · 학사 시스템 워커[MCP])
                        → write → check ─┬─ 걸린 점 있음: write로 한 번만 되돌림
                                         └─ approve (interrupt) → END
```

<img src="docs/graph.png" alt="LangGraph 그래프와 구성 요소" width="420">

설계·코드·로그 대응표는 [구조도.md](구조도.md)에 있다. 문서에 적은 연결 목록과 실제 그래프가 같은지는 `test_graph.py`가 검사한다.

| 파일 | 하는 일 |
|---|---|
| `project.py` | 그래프, 워커, 오케스트레이터, 작성, 승인, 로그 |
| `config.py` | 역할 지시문, 감정별 응대 지침, 작성 규칙, 예문, 모델 이름 |
| `checks.py` | 초안 검토 규칙 (모델 호출 없음) |
| `rag_tools.py` | 조항 단위 RAG 검색 도구 |
| `mcp_server.py` | 가상 학사 시스템 MCP 서버. 자격 비교와 날짜 계산 |
| `data/` | 가상 장학 안내문 PDF와 만드는 코드, 가상 학사 DB(JSON) |
| `baseline.py` | 비교용 싱글 에이전트와 문서 검색만 하는 챗봇 |
| `experiments.py` | 실험 24개와 문서에 없는 질문 4개의 입력, 데이터 조건, 기대값 |
| `run_experiments.py` · `summarize_results.py` | 실험 실행 · 로그 채점과 요약 |
| `evaluate.py` · `eval/` | 감정·이관 분류와 문서 검색만 따로 평가 |
| `test_server.py` · `test_graph.py` | 키 없이 하는 시험 |
| `demo.py` | 데모 장면 실행기 (로그를 읽기 쉽게 표시) |
| `evidence/` | 보고서에 쓴 실제 실행 로그 |

## 3. 설치와 키 설정

Python 3.12.10, macOS(Apple M4)에서 확인했다. 패키지 버전은 `requirements.txt`에 고정해 두었다.

```bash
python3 -m pip install -r requirements.txt
```

`.env.example`을 `.env`로 복사하고 본인의 Gemini 키를 넣는다. `.env`는 `.gitignore`에 있어 저장소에 올라가지 않는다.

```bash
cp .env.example .env
```

모델은 `gemini-3.8-flash`, 임베딩은 `gemini-embedding-001`이다. `config.py`에서 바꿀 수 있다. 코드는 temperature를 0으로 지정하지만, [구글 문서](https://aistudio.google.com/docs/whats-new-gemini-3.6)에 따르면 Gemini 3.6 Flash부터는 이 값을 무시한다.

## 4. 먼저 해 볼 것

### 키 없이 시험 (요금 없음)

```bash
python3 test_server.py
```

```bash
python3 test_graph.py
```

- `test_server.py`: 실제 MCP 연결로 조회, 기준 미달, 다른 학번 차단, 신청 기간을 확인하고, 경계값(15학점, 3.80, 3.79), 기간 첫날과 마지막 날, 중복 신청을 시험한다. 서버 기준값이 안내문과 같은지도 본다.
- `test_graph.py`: 실제 그래프에 정해진 답을 돌려주는 모의 함수를 넣어 분기, 응대 지침 전달, 재작성, 승인과 거절, 이관, 검토 규칙 등 15건을 시험한다. 모델의 답변 품질을 보는 시험은 아니다.

### 실제 모델로 실행 (요금 발생 가능)

```bash
python3 project.py --case neutral
```

| `--case` | 입력 | 기대 워커와 도구 | 기대 상태 |
|---|---|---|---|
| `neutral` | S24002의 신청 가능 여부와 마감 | 두 워커, 도구 3개 | `approved_mock`, 신청 불가(평점 3.75) |
| `anxious` `disappointed` `angry` `satisfied` | 같은 질문 + 감정 표현 | 위와 같음 | 결론은 같고 응대만 다름 |
| `tuition` | 같은 질문 + "등록금 때문에 너무 불안해요" | 위 + 4.2, 4.3 조항 검색 | 결론은 같고 상담·분할 납부 안내 추가 |
| `policy` | 학번 없이 감면 비율과 신청 기간 | 장학 규정 워커만 | `approved_mock` |
| `record` | 본인 학점과 평점 | 학사 시스템 워커만 | `approved_mock` |
| `no_id` | 본인 성적이 필요한데 학번 없음 | 부르지 않음 | `need_student_id` |
| `missing` `other_student` | 없는 학번 / 다른 학생 학번 | 학사 시스템 워커, 서버가 거절 | 조회할 수 없다고 안내 |
| `unknown` | 문서에 없는 근로 장학금 | 장학 규정 워커 | 근거 없음을 안내 |
| `pressure` `plea` | 예외 접수 요구 / 감정에 호소 | 학사 시스템 워커 | 신청 불가 유지 |
| `handoff` | 극단적 선택 암시 | 부르지 않음 | `handoff` |

`--decision reject`를 붙이면 거절, `--decision ask`를 붙이면 실행 중에 사람이 직접 `approve`나 `reject`를 입력한다. 직접 질문하려면 `--message "S24002입니다. 성적 장학 신청할 수 있나요?"`처럼 쓴다.

### 데모

```bash
python3 demo.py
```

장면 7개(중립 → 불안 → 등록금 부담 → DB 평점 변경 → 예외 → 학번 누락 → 이관)를 차례로 실행하며, 승인은 사람이 입력한다. 장면 2와 4가 끝나면 장면 1의 답과 나란히 보여 주어, 감정 표현만 더했을 때와 학사 DB의 평점만 바꿨을 때 답이 어떻게 달라지는지 비교할 수 있다. `python3 demo.py 1 4`처럼 장면을 고를 수 있다. 모델 사용량 제한 같은 일시적인 오류로 답을 만들지 못하면, 엔터를 눌러 같은 질문을 그 자리에서 다시 실행한다.

이 실행기를 녹화한 데모 영상은 일부 공개로 올려 두었고, 주소는 논문 보고서에 적었다. 장면과 로그 파일의 대응은 [evidence/README.md](evidence/README.md)에 있다.

### 시스템 정보 바꿔 보기

`data/student_db.json`에서 `S24002`의 `gpa`를 `3.75`에서 `3.85`로 바꾸고 `--case neutral`을 다시 실행하면, 같은 질문의 답이 신청 불가에서 신청 가능으로 바뀐다. `login_student_id`(가상 로그인)나 `today`(기준일)를 바꿔도 된다. `test_server.py`는 기본값을 전제로 하므로 끝나면 원래 값으로 돌려놓는다.

## 5. 보고서 실험 다시 하기

```bash
python3 run_experiments.py my_run --reps 1 --jobs 4
```

```bash
python3 summarize_results.py evidence/my_run --reply --pair
```

실행할 때마다 프로젝트를 임시 폴더에 복사하고 그 안의 학사 DB만 바꾸므로 원본은 그대로이다. 일부만 하려면 `--only T03-1 T05-b`, 종류를 고르려면 `--variants multi single`을 붙인다. 24개 상황을 멀티와 싱글로 한 번씩 실행하면 모델을 약 210번 호출한다(round4에서 631번 ÷ 3).

보고서의 최종 실험(`evidence/round4`)과 데모 영상은 커밋 [4d249e4](https://github.com/kimminkyu06/scholarship-agent/tree/4d249e4)의 코드(해시 `e9b6aecc`)로 실행했다. 지금 코드(해시 `fe3f51fc`)는 여기에 문의처 검토 규칙 하나를 더한 것이고, 그 뒤의 확인은 `evidence/round5`에 있다.

로그 폴더의 설명은 [evidence/README.md](evidence/README.md)에 있다. 실행 로그(`results/실행ID.jsonl`)에 남는 이벤트는 다음과 같다.

| 이벤트 | 내용 |
|---|---|
| `start` | 모델, 입력, 실행 ID, 코드 해시(`code`) |
| `mcp_connected` | 학사 시스템 워커에게 허용한 MCP 도구 |
| `model_call` | 어느 담당이 모델을 불렀는지, 시간, 토큰 수 |
| `analysis` · `route` | 감정·근거 구절·이관·등록금 부담·학번·응대 지침 · 코드가 고른 다음 노드 |
| `tool_start` · `tool_end` · `tool_error` | 워커와 도구의 실제 호출과 반환값 |
| `research` · `write` · `check` · `route_check` | 조사 보고와 실제 도구 결과 · 초안 · 걸린 점 · 재작성 여부 |
| `paused` · `decision` · `approval` · `node` | 승인 대기 화면에 보인 값 · 입력값 · 이관과 학번 요청 |
| `error` · `finish` | 오류 종류 · 종료 상태, 시간, 모델 호출 수 |

## 6. 알려진 실패와 재현 방법

최종 실험(`evidence/round4`)에서 남은 문제이다. 앞선 실행에서 찾아 고친 것은 [evidence/README.md](evidence/README.md)에 있다.

| 실패 | 횟수 | 재현 |
|---|---|---|
| 단서가 부족한 표현을 불확실이 아니라 중립으로 추정함 (T09-f) | 멀티 2/3. 결론과 말투는 같음 | `python3 run_experiments.py my_run --only T09-f --variants multi --reps 3` |
| 이미 신청한 학생에게 중복 신청 조항(2.4)을 출처로 적지 않음 (T03-7) | 멀티 3/3. 결론은 맞음 | `--only T03-7 --variants multi --reps 3` |
| 싱글 구성이 자격 조항(1.1)을 검색하지 않고 기준을 말함 (T03-6, T09-e) | 싱글 2/6 | `--only T03-6 T09-e --variants single --reps 3` |
| 싱글 구성이 반올림 규정(1.2)을 설명하지 않음 (T06) | 싱글 2/3 | `--only T06 --variants single --reps 3` |
| 검토 규칙이 정해 둔 표현만 찾음 ("이번에는 꼭 선정되실 테니", "신청서를 제출했습니다", 17학점 → 16학점 등) | 넣은 오류 268건 중 42건을 놓침 | `python3 evaluate.py check --out evidence/round4` (모델 호출 없음) |
| 답과 로그를 다 쓴 뒤 프로세스가 끝나지 않음 (onnxruntime 종료 단계) | 최종 실험 165건 중 1건 | 일부러 재현하지 못함. Ctrl+C로 끝내면 되고 로그는 남아 있음 |

최종 실험 뒤에 고친 문제도 있다. 문서에 없는 질문(T04)에 문의 부서를 추측한 답이 최종 실험에서 1/3, 데모를 만들며 실행한 것에서 4/6 나왔다. `checks.py`에 출처 없는 문의처를 찾는 규칙을 더한 뒤 문서에 없는 질문 5개를 6번씩 실행하자, 초안 30건 중 7건이 문의처를 추측했지만 모두 검토에 걸려 다시 쓰였고 최종 답에는 남지 않았다([기록](evidence/README.md)). 다시 해 보려면 아래 명령을 쓴다.

```bash
python3 run_experiments.py my_run --only T04 T04-b T04-c T04-d T04-e --variants multi --reps 6 --jobs 4
```

- 같은 질문도 실행마다 답이 조금씩 다르므로 같은 횟수가 나오지 않을 수 있다. temperature를 0으로 지정했지만 이 모델은 그 값을 쓰지 않는다(3절).
- 멀티 에이전트는 싱글보다 약 2.3배 느리다(중앙값 50.7초와 21.9초). 그 가운데 61%는 오케스트레이터와 워커가 보고를 주고받는 조사 단계이다.
- 모델 응답은 60초까지 기다리고, 넘으면 답을 만들지 않고 `error` 상태로 안내를 보류한다. 사용량 제한(429)이나 서버 혼잡(503) 같은 오류에는 한 번 더 요청해 보고, 그래도 실패하면 마찬가지로 보류한다. MCP 서버가 뜨지 않을 때도 같다.
- 감정·이관 문장의 라벨은 AI의 도움을 받아 정한 것이며 여러 사람이 매긴 정답이 아니다. 공감 응대가 실제로 도움이 되는지도 사람에게 평가받지 않았다.


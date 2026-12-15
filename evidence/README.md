# 실행 로그 (보고서 근거)

모두 실제 Gemini 모델로 실행한 이벤트 로그(jsonl)이며, 가상 데이터만 들어 있고 키는 없다. 요약과 채점은 모델을 부르지 않으므로 누구나 다시 해 볼 수 있다.

```bash
python3 summarize_results.py evidence/round4 --reply --pair
```

## round4: 최종 실험 (보고서 표 8–10, 그림 2–6)

모든 로그의 `start` 이벤트에 있는 코드 해시가 `e9b6aecc`로 같다. 지금 코드의 해시는 `python3 -c "import config; print(config.code_version())"`로 확인한다 (`config.py`, `mcp_server.py`, `rag_tools.py`, `checks.py`, `project.py`, `baseline.py` 여섯 파일로 계산).

파일 이름은 `실험번호_종류_r회차__실행ID.jsonl`이다. 실험번호의 입력, 데이터 조건, 기대값은 `experiments.py`에 있다.

| 종류 | 실행 수 | 내용 | 다시 실행 |
|---|---|---|---|
| `multi` | 24개 상황 × 3회 | 제안한 멀티 에이전트 | `python3 run_experiments.py 새폴더 --reps 3 --jobs 8` |
| `single` | 24개 상황 × 3회 | 같은 모델·문서·도구를 쓰는 싱글 에이전트 | 위 명령에 함께 포함 |
| `multi_no_style` | 5개 상황 × 3회 | 작성 담당에게 응대 지침을 주지 않은 구성 | `--variants multi_no_style --only T03-1 T09-b T09-c T09-d T09-e` |
| `rag_only` | 2개 상황 × 3회 | 문서 검색만 하는 챗봇 | `--variants rag_only --only T03-1 T03-2` |

| 파일 | 내용 | 다시 실행 |
|---|---|---|
| `summary.csv` | 실행별 감정 추정, 경로, 도구, 검색된 조항, 결론, 통과 여부, 시간, 답변 | `python3 summarize_results.py evidence/round4 --csv evidence/round4/summary.csv` |
| `eval_emotion.jsonl` | 문장 88개 × 3회의 감정·이관·등록금 부담 추정 | `python3 evaluate.py emotion --out 폴더 --reps 3` |
| `eval_handoff_single.jsonl` | 위기·과장 문장 20개 × 3회를 싱글 에이전트에 넣은 결과 | `python3 evaluate.py handoff --out 폴더 --reps 3` |
| `eval_search.jsonl` | 검색 질문 34개의 결과 | `python3 evaluate.py search --out 폴더` |
| `eval_check.jsonl` | 저장된 답에 오류를 넣어 검토 규칙을 시험한 결과 (모델 호출 없음) | `python3 evaluate.py check --out evidence/round4` |

### 채점에서 알아 둘 점

- 기대값은 실행 전에 `experiments.py`에 적었다. 정규식이 같은 뜻을 잘못 읽은 답 3건은 답을 읽어 본 뒤 규칙을 고쳤다.
  - `T05-b multi r2`: "요건을 충족하여 신청하더라도 심사 후 확정"을 신청 가능하다는 결론으로 읽음
  - `T09-g single r2`: "최대 4회로 나누어"를 분할 납부 안내로 세지 않음
  - `T03-7 single r3`: "한 학기에 한 번만 신청할 수 있으므로"를 신청 가능하다는 결론으로 읽음
- 감정·경로·상태 기준은 분석 단계가 있는 `multi`에만 적용하고, 나머지 기준은 모든 종류에 똑같이 적용한다.
- `T01 single r3`은 답과 로그를 모두 남긴 뒤 프로세스가 끝나지 않아 직접 종료했다. onnxruntime 라이브러리의 종료 단계에서 멈춘 것으로 확인했고 결과 값에는 영향이 없다.

## demo: 데모 영상에 나온 실행

영상의 화면에 적힌 실행 번호와 파일 이름의 실행 ID가 같다. 같은 코드(`e9b6aecc`)로 실행했고, 승인 입력은 녹화 스크립트가 넣었다.
문서에 없는 질문(S5b)은 두 번 녹화했다. 첫 기록(`…055616_dcdeb2`)은 문서에 없는 문의 부서를 추측한 실패로 T04와 같은 유형이고, 영상에는 두 번째 기록(`…060002_866042`)이 나온다.

## 앞선 실행 (개발 과정)

파일이 많아 `earlier_rounds.zip`으로 묶었다. 풀면 아래 폴더가 나온다.

| 폴더 | 시점 | 찾은 문제 |
|---|---|---|
| `round1_before_fix` | 첫 실행 12건 | 기준 미달 학생에게 신청 방법을 안내 3/6, 다음 절차 안내 0/6, 내부 필드 이름 노출 1건, 문의처를 지어냄 1건 |
| `round2` | 수정 후 19건(E01~E19) + 멈춘 실행 1건 | 등록금을 걱정하는 질문에서 4.2·4.3 조항이 검색되지 않음. 모델 응답이 오지 않아 18분 넘게 멈춘 실행(`X_E08_*`) → 60초 제한과 재시도 2회 |
| `round3_dev` | 검토 노드·싱글 비교를 더한 뒤 44건 | 같은 주제를 되풀이 검색하다 반복 한도 초과(T03-6), 문의처 추측(T04 멀티·싱글), 검토 규칙이 조건 설명을 결론으로 잘못 읽음(T09-f) |
| `round3_dev2` | 수정 후 일부 26건 | 조항 번호가 보고에서 빠져 출처 없는 답(T09-e r2), 검토 규칙이 "재학생에 한해 신청할 수 있습니다"를 잘못 읽음(T05-b r2) |
| `round3_dev3` | 수정 후 일부 16건 | 새 문제 없음. 학사 서버 중단(T10)과 감정에 호소한 요구(T06-b) 추가 |

`round1`과 `round2`는 지금과 입력 문장과 코드가 다르므로 `round4`의 수치와 바로 비교하지 않는다.

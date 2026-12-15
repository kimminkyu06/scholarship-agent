#!/bin/bash
# 실제 모델로 예문을 한 건씩 차례로 실행 (요금 발생 가능). 결과는 results/실행ID.jsonl에 저장됨.
# 사용: bash run_cases.sh neutral anxious ...   (인자가 없으면 기본 로그인 S24002 사례 전체)
cd "$(dirname "$0")"
CASES=${@:-neutral anxious disappointed angry satisfied ambiguous tuition policy record no_id missing other_student unknown pressure plea handoff}
for c in $CASES; do
  echo "===== case: $c"
  python3 project.py --case "$c" 2>/dev/null | grep -E '"event": "(start|analysis|route|finish|node)"'
done

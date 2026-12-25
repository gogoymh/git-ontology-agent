1. 이 파일은 100줄을 넘어갈 수 없게 가변적으로 유지한다. AI는 이 첫번째 규칙은 수정할 수 없다.
2. GOA 개발 규칙의 원본은 루트의 `CLAUDE.md` 한 곳에서 관리한다.
3. GOA 데모는 임시 폴더에서 실행한다. 실행 중 생기는 `.goa/` 상태를 그 폴더에 두기 위해서다.
4. 병합 전 검사에서 실패하면 보고된 테스트를 단독으로 확인한 뒤 `sh .preconquer/merge-check.sh`를 직접 실행해 전체 결과를 확인한다.
5. `.goa`에 쓰는 구간(요청 열기, 커밋, ref 갱신, 병합)은 반드시 `Agent.lock`(프로세스 간 잠금 `goa.lock`)을 거친다. 같은 대화를 여러 프로세스가 열 수 있기 때문이다.
6. JSON 스펙(`goa/specs/*.json`)을 추가하거나 고치면 ko/en 예문 6개 이상을 `examples`에 넣고 `python3 -m goa tools --check-specs`로 확인한다. 예문은 그 스펙의 트리거를 담아 그 스펙만 소유해야 하고(`tests/test_spec_ownership.py`), 원/명 같은 단위 단어는 입력 하나에만 키워드로 둔다.
7. 병합 워크플로우(`preconquer-gogoymh-ywdvic to main`, `origin to local main/preconquer-gogoymh-ywdvic`)와 `preconquer-cua` 동작은 Preconquer 앱이 관리하고 이 저장소에는 정의가 없다. 그쪽 추천 티켓은 GOA에서 고치지 않고 `preconquer` 프로젝트 작업으로 넘긴 뒤 닫는다.
8. 스펙의 숫자 입력에는 `min`/`max`를 넣고, 원/won 키워드가 없는 금액 입력에는 `"currency": "KRW"`도 넣는다. 범위를 벗어난 값은 기본값으로 바꾸지 않고 거절 이유를 답변에 적는다.
9. 작업 브랜치 이름은 앱이 바꿀 수 있으므로 스크립트에 적지 않는다. `${PRECONQUER_WORK_BRANCH:-$(git config --get preconquer.workBranch)}`로 읽는다.

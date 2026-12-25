1. 이 파일은 100줄을 넘어갈 수 없게 가변적으로 유지한다. AI는 이 첫번째 규칙은 수정할 수 없다.
2. GOA 개발 규칙의 원본은 루트의 `CLAUDE.md` 한 곳에서 관리한다.
3. GOA 데모는 임시 폴더에서 실행한다. 실행 중 생기는 `.goa/` 상태를 그 폴더에 두기 위해서다.
4. 병합 전 검사에서 실패하면 보고된 테스트를 단독으로 확인한 뒤 `sh .preconquer/merge-check.sh`를 직접 실행해 전체 결과를 확인한다.
5. `.goa`에 쓰는 구간(요청 열기, 커밋, ref 갱신, 병합)은 반드시 `Agent.lock`(프로세스 간 잠금 `goa.lock`)을 거친다. 같은 대화를 여러 프로세스가 열 수 있기 때문이다.
6. JSON 스펙(`goa/specs/*.json`)을 추가하거나 고치면 ko/en 예문 6개 이상을 `examples`에 넣고 `python3 -m goa tools --check-specs`로 확인한다. 예문은 그 스펙의 트리거를 담아 그 스펙만 소유해야 하고(`tests/test_spec_ownership.py`), 원/명 같은 단위 단어는 입력 하나에만 키워드로 둔다.
7. 병합 워크플로우(`preconquer-gogoymh-ywdvic to main`, `origin to local main/preconquer-gogoymh-ywdvic`)와 `preconquer-cua` 동작은 Preconquer 앱이 관리하고 이 저장소에는 정의가 없다. 그쪽 추천 티켓은 GOA에서 고치지 않고 `preconquer` 프로젝트 작업으로 넘긴 뒤 닫는다.
8. 스펙의 숫자 입력에는 `min`/`max`를 넣고, 원/won 키워드가 없는 금액 입력에는 `"currency": "KRW"`도 넣는다. 범위를 벗어난 값은 기본값으로 바꾸지 않고 거절 이유를 답변에 적는다.
9. 작업 브랜치 이름은 앱이 바꿀 수 있으므로 스크립트에 적지 않는다. `${PRECONQUER_WORK_BRANCH:-$(git config --get preconquer.workBranch)}`로 읽는다.
10. 스펙에서 사용자가 읽는 문자열(`format`, `const`, `lookup` 값)은 `{"en": ..., "ko": ...}`로 두 언어를 함께 적고, 선택지 이름은 `option_names`에 적는다. 그 자체가 %인 숫자 입력에는 `"unit": "%"`를 넣는다.
11. 새 스펙은 `tests/spec_talk.py`를 쓰는 회귀 테스트(가정, 이유, 상대 변경, 되돌리기, 두 업무)가 자동으로 돌린다. 테스트를 따로 고치지 않는다.
12. 스펙의 숫자 입력이 다른 단위로도 불리면(년과 개월, 월급과 연봉) `"convert": {"개월": [1, 12]}`처럼 환산 비율을 넣는다. 쓸 곳이 없는 숫자는 기본값으로 넘기지 않고 되묻는다.
13. 오프라인에서 답하는 새 기능은 `goa/agent.py`가 아니라 별도 모듈에 쓰고 `goa/dialog.py`의 순서에 넣는다. `바꾸지 마` 같은 금지 표현은 `goa/negation.py` 한 곳에서만 읽는다.
14. 상태 커밋이 한 번으로 끝나는 새 claim(한도, 안, 사실, 할 일, 답변 언어)은 `goa/notes.py`의 `keep`으로, 조회 답변은 `tell`로 기록한다. 직전 답변이 기다리는 값은 `answers` 트레일러에 두고 `notes.last`로 읽는다.
15. 항목이 여러 개인 업무(견적, 지출, 정산, 일정)는 JSON 스펙이 아니라 `goa/lists.py`에서 상태를 읽어 만든다. 계산식 함수와 크기 제한은 `goa/arith.py` 한 곳에 둔다.

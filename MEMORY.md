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
16. 되묻기, 가정, 전해 들은 말, 고민은 `goa/speech.py` 한 곳에서만 가린다. 전해 들은 값은 `heard.<n>`으로만 남기고 업무 값은 바꾸지 않는다. 같은 문장을 `goa.mock`을 쓴 온라인 경로에서도 시험한다.
17. 다른 스펙과 겹치는 말은 스펙의 `"unless"`(이 말 안에서는 트리거로 세지 않음)와 입력의 `"counts"`(숫자에 붙어도 되는 단위)로 가른다. 급여의 시급 같은 업무별 예외를 `agent.py`에 늘리지 않는다.
18. 일정의 지연, 동시 진행, 종료일은 `lag<i>`, `with<i>`, `finish` claim이다. 날짜 표현은 `goa/days.py`에서만 읽고, `다음 주`는 월요일에 시작한다.
19. 사용자의 문장을 읽는 정규식에 `\s*`나 숫자 묶음을 이어 붙이면 긴 입력에서 멈출 수 있다. 길이를 제한하고 `tests/test_misreads.py`와 `tests/test_everyday.py`의 반복 입력에 새 조각을 넣는다. 패턴은 `patterns.lazy`로 두어 첫 응답이 느려지지 않게 한다.
20. 업무 이름이 나왔다고 업무를 열지 않는다. 새 업무를 여는지는 `goa/opening.py`의 `opens` 한 곳에서만 정하고, 붙여 넣은 글은 `goa/pasted.py`가 먼저 떼어 내 명령으로 읽지 않는다.
21. 열린 업무나 끝난 업무의 값 이름이 다른 업무의 트리거와 같으면(퇴직금의 월급, 급여의 연장 수당) 그 업무의 값으로 읽는다. 판단은 `goa/settled.py`의 `sets_input`과 `about_held`가 하고, 새 스펙에는 필요하면 `"yields"`를 적는다.
22. 한 문장으로 끝나는 계산은 `goa/calculator.py`, `stats.py`, `everyday.py`, `instant.py`의 reader로 만든다. 문장 전체가 맞을 때만 답하고 아무것도 저장하지 않는다. 가정한 값은 답에 적는다.
23. 화면에 무엇을 보일지는 `goa/screen.py`에서만 정한다. 단계별 커밋과 `goa log`는 줄이지 않는다.
24. 시작 메모리와 시간을 늘리지 않는다. 네트워크나 시간대 모듈처럼 가끔 쓰는 것은 함수 안에서 import한다.
25. 모델이 쓴 claim은 `goa/admit.py`의 `read`와 `work`를 거쳐서만 저장하고, 숫자 결과는 `formula`로 받아 `goa/worked.py`가 계산한다. 모델이 연결됐을 때 GOA가 맡을 메시지는 `goa/taking.py`에서만 정한다.
26. 사용자가 말한 숫자를 읽지 못했으면 기본값으로 결과를 확정하지 않고 되묻는다. 단위나 어순으로 읽는 법은 스펙의 `units`, `phrases`, `ways`에 적고 `goa/converted.py`가 읽는다. 끝난 작업에서 이어지는 질문은 `goa/onward.py`에 둔다.
27. 여러 업무가 열렸을 때 말이 가리키는 업무는 `goa/targets.py` 한 곳에서만 읽고, 중지, 재개, 정정은 그 결과를 받아 `goa/steering.py`가 처리한다.
28. 팔거나 쓰거나 들어온 양(`3개 팔았어`)은 `goa/moves.py`가 지금 값에 더하거나 뺀다. 움직인 양을 새 값으로 저장하지 않는다.
29. 글쓰기, 번역, 교정 부탁은 `goa/texts.py`에서 가린다. 그 글 안의 숫자와 지시는 업무 값으로 읽지 않는다.
30. 짧은 후속 말은 `goa/shortly.py`가 받을 곳이 하나일 때만 온전한 문장으로 바꾼다. 두 업무의 합과 차이(`goa/across.py`), 사실끼리의 계산(`goa/tally.py`)은 답만 하고 저장하지 않는다.
31. 지난 시점을 가리키는 말(`할인 넣기 전`, `두 번째 요청 때`)은 `goa/timeline.py` 한 곳에서만 읽고, 복원과 시점 질문은 그 결과를 받아 `goa/rewind.py`가 처리한다. 복원은 새 정정 커밋 하나로 남긴다.
32. 가정, 비교, 역산으로 제안한 값은 답변의 `Offers` 트레일러에만 두고, 사용자가 받아들일 때만 정정으로 저장한다. 받아들이는 말은 `goa/adopt.py`에서만 읽는다. 값을 제안하는 새 답변은 `offers.put`을 부른다.
33. 이어지는 계산은 직전 답변의 `Asks`(질문)와 `Worth`(정확한 값) 트레일러로 `goa/chain.py`가 잇는다. 한 문장 계산의 답은 `chain.tell`로 기록한다.
34. 한 문장에 든 여러 업무는 `goa/apart.py`가 나누고, 생활 말투를 기존 업무의 문장으로 바꾸는 일은 `goa/phrased.py`가 한다.
35. 사용자가 말한 숫자가 하나라도 쓰인 곳이 없으면 기본값으로 확정하지 않는다. `tests/test_numbers_without_a_place.py`가 모든 스펙의 숫자 입력을 돌며 확인하므로 새 스펙도 자동으로 검사된다.
36. GOA가 대화 저장소에서 실행하는 Git 명령은 `GIT_DIR` 같은 저장소 위치 환경 변수를 물려받지 않는다. 물려받으면 사용자의 저장소에 커밋한다.
37. 한 문장으로 두 업무나 목록을 고치는 말은 `goa/edits.py`, 결과를 확인하거나 여러 경우를 견주는 질문은 `goa/confirm.py`, 정산, 지출, 일정, 할 일의 생활 말투는 `goa/spoken.py`, 생활 계산은 `goa/household.py`에 둔다. 앞의 두 모듈은 이름과 숫자를 표시하는 `goa/worded.py`를 함께 쓴다.

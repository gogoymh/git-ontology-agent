이 파일과 `Git Ontology Agent.html`은 원본 컨셉 기준이다. 사용자의 명시적 지시 없이는 AI가 두 파일을 수정하거나 삭제하지 않는다.

# 기획 의도와 원본 컨셉 (`Git Ontology Agent.html`)

Git Ontology Agent(GOA)의 기획 의도는 루트의 `Git Ontology Agent.html`(Design notes v2.1)에 정의되어 있다. 설계나 기능을 바꿀 때는 반드시 `Git Ontology Agent.html`과 대조해 원본 컨셉에서 벗어나지 않는지 확인한다.

핵심 명제:
- **Git**은 **누가, 언제, 무엇을 바꿨는지** 기록한다.
- **Ontology**는 **그 변화에 무엇이 의존하고 어떻게 병합할지** 추적한다.

## 네 가지 기둥과 불변식

1. **Git (Branches and merges)**
   - `main`은 사용자에게 확정된 대화 상태다.
   - 새 요청은 `main`의 기준 커밋(`Base`)에서 `req/<n>` 브랜치를 열어 처리한다.
   - 작업 중 들어온 후속 요청은 열린 브랜치를 갱신하거나(`k1`, `k2`), 독립된 질문이면 `main`에서 별도 `req/<n>` 브랜치를 열어 병렬로 처리한 뒤 먼저 병합한다(`k3`).
   - 취소된 요청은 `main`에 병합하지 않고 `cancelled/req/<n>` 아래에 이력만 보존한다(`k4`).
   - 중간 답변과 최종 답변은 `answers` 브랜치에 커밋하고, 작업 커밋 트레일러(`Request`, `Relation`, `Branch`, `Base`, `Invalidates`, `Decision-Model`)로 출처를 남긴다.

2. **Ontology (Typed claims, dependency graph, merge rules, status wording)**
   - 작업 상태는 자유 서술문이 아니라 `state.yaml`의 타입 있는 **Claim** 목록(`Request`, `Constraint`, `Assumption`, `Finding`, `Decision`, `Progress`)이며 각 Claim은 `from`(요청 출처), `depends_on`(의존 대상), `status`(현재 상태)를 가진다.
   - **부분 재계산**: Claim이 바뀌면 처음부터 다시 실행하지 않고 `depends_on` 그래프를 따라 영향받는 Claim만 `invalid`로 표시해 다시 계산한다.
   - **타입별 3-way 병합 규칙**: `Base`, `main`, `req/<n>`을 비교할 때 `Constraint`는 서로 다른 조건을 함께 유지하고, `Assumption`은 명시적 정정을 우선하며, `Decision`은 `invalid` 대비 재계산된 값을 택하고, `Finding`은 최신 확인값을 쓰며, `Progress`는 작업 브랜치 로컬에만 두고(`main` 병합 제외), `Request`는 ID별로 보존한다.
   - **상태별 답변 표현**: `confirmed`는 확정된 사실로, `in_progress`는 진행 중으로 말하고, `invalid`는 답변에서 빼며, `superseded`는 무엇이 몇 번째 요청에서 바뀌었는지 밝히고, `conflict`는 경쟁하는 두 값을 함께 보여 주고 선택을 묻는다.

3. **Decision Model (Routing and conflicts)**
   - 후속 요청 분류는 라벨 편향을 피하기 위해 중립 옵션 키(`k1` 보충, `k2` 정정, `k3` 독립, `k4` 취소, `k5` 진행 확인)를 가진 타입화된 `choice`로 판단한다.
   - 관계 판단 신뢰도가 기본 임계값(`0.8`, `policy.yaml`)보다 낮으면 추측하지 않고 사용자에게 되묻는다.
   - 타입 규칙으로 풀리지 않는 `Assumption`이나 `Decision` 충돌은 타입화된 예/아니오 질문(`noul`, 기본 임계값 `0.7`)으로 나중 요청이 의도를 바꿨는지 묻고, 임계값 미만이면 두 값을 모두 남겨 사용자에게 묻는다.

4. **LLM (Work and replies)**
   - 착수 알림은 LLM 호출 전에 즉시 보낸다.
   - 중간 답변은 해당 시점 브랜치에 커밋된 상태(독립 요청은 병합 결과)만으로 작성하며 아직 정해지지 않은 결과를 확정 사실처럼 말하지 않는다.
   - 최종 답변은 열린 요청이 모두 병합된 뒤 `Base`부터 병합 커밋까지의 변화와 `from` 출처를 바탕으로 작성한다.

## 범위 밖 (`Git Ontology Agent.html` §10 Scope)

- GOA는 **단일 에이전트와 Git 기반 대화 이력**만 다룬다.
- 다음 항목은 원본 컨셉 범위 밖이므로 사용자의 명시적 지시 없이는 구현하거나 정찰 티켓으로 제안하지 않는다:
  1. 세션 간 장기 기억 (long-term memory across sessions)
  2. 다중 에이전트 조율 (coordination across multiple agents)
  3. 외부 파일이나 데이터베이스 커넥터 (connectors to external files or databases)

# 개발 및 검증 규칙

- **런타임 무의존성**: `goa/` 패키지는 Python 3.9+ 표준 라이브러리만 사용한다(`pyproject.toml`의 `dependencies = []` 유지).
- **실행과 데모**: 오프라인 데모는 `python3 -m goa demo`, 모의 온라인 경로는 `python3 -m goa demo --mock`으로 확인한다. 루트에 `.goa/` 상태가 쌓이지 않도록 데모는 임시 폴더에서 실행한다.
- **테스트**: 모든 커밋 전에 `python3 -m unittest discover -s tests -t . -q`가 네트워크 없이 통과해야 한다. 사용자의 요청 없이는 실제 유료 API를 호출하지 않는다.
- **언어와 보안**: 로그는 `goa/log.py`를 통해 영어로 남긴다(`GOA_LOG=debug`). 커밋 메시지, PR, `README.md`는 영어로 작성한다. `.env` 값이나 비밀키를 절대 출력하거나 커밋하지 않는다.
- **원본 보존**: 사용자의 요청 없이는 `Git Ontology Agent.html`과 `docs/assets/candidates/`를 수정하거나 커밋하지 않는다.

<!-- preconquer:prd:start -->
## PRD 문서 참조

이 프로젝트에서 기획이나 구현 작업을 할 때는 아래 PRD 문서를 함께 읽고 기준을 따르세요.
- [git ontology agent 강화하기](docs/prd/git-ontology-agent-강화하기.md) (`docs/prd/git-ontology-agent-강화하기.md`)
<!-- preconquer:prd:end -->
## 유저 메모리

작업 전에는 루트의 `MEMORY.md`를 읽는다. 이후 작업에도 적용할 사용자 선호나 GOA 개발 관례를 확인하면 관련 항목을 갱신하고 Git에 커밋한다. 첫 줄은 그대로 두고 오래된 항목을 정리해 100줄 미만으로 유지한다.

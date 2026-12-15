"""Regression tests for PRE-3336: single final reply per request and turn-created mission tracking."""
import json
import os
import shutil
import tempfile
import unittest

from goa import Agent
from goa.llm import Offline
from goa.respond import Responder
from goa.skills import LLMSkill


class _FakeMissionLLM:
    """Fake LLM + fake MCP mission_create writer for testing multi-step and single-step HQ turns."""

    name = "fake-hq"
    offline = False
    reads = False

    def __init__(self, turn_missions_file: str, steps: int = 1):
        self.turn_missions_file = turn_missions_file
        self.steps = steps
        self.step_calls = 0
        self.step_prompts = []
        self.prose_calls = []

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        if schema is None:
            facts = json.loads(prompt)
            self.prose_calls.append((system, facts))
            kind = facts.get("kind", "")
            if kind == "start":
                return "요청하신 내용을 확인하고 작업을 준비하고 있습니다."
            if kind == "step":
                return "중간 진행 상황을 정리했습니다."
            if kind == "final":
                created = facts.get("created_missions") or []
                if created:
                    tickets = ", ".join(m.get("ticket", "") for m in created if m.get("ticket"))
                    return f"작업 {tickets}을 만들었습니다."
                return "요청을 마쳤습니다."
            return "확인했습니다."

        if "Return only the Constraint" in prompt:
            return json.dumps({"claims": []})

        self.step_calls += 1
        self.step_prompts.append((system, prompt))
        if self.step_calls == 1:
            # Simulate MCP mission_create writing the newly created mission to GOA_TURN_MISSIONS_FILE.
            with open(self.turn_missions_file, "a", encoding="utf-8") as f:
                f.write(
                    json.dumps(
                        {
                            "ticket": "PRE-3316",
                            "mission": 2960,
                            "title": "로딩 표시를 최신 말풍선에만 붙이기",
                            "project": "preconquer-dev",
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
            if self.steps == 1:
                return json.dumps(
                    {
                        "done": True,
                        "remaining": [],
                        "claims": [
                            {
                                "id": "mission.pre3316",
                                "type": "Decision",
                                "label": "작업 생성",
                                "value": "made PRE-3316 (mission:2960)",
                                "depends_on": [],
                                "evidence": "observed",
                            }
                        ],
                    },
                    ensure_ascii=False,
                )
            return json.dumps(
                {
                    "done": False,
                    "remaining": ["상태 확인"],
                    "claims": [
                        {
                            "id": "mission.pre3316",
                            "type": "Finding",
                            "label": "작업 생성",
                            "value": "made PRE-3316 (mission:2960)",
                            "depends_on": [],
                            "evidence": "observed",
                        }
                    ],
                },
                ensure_ascii=False,
            )

        return json.dumps(
            {
                "done": True,
                "remaining": [],
                "claims": [
                    {
                        "id": "mission.result",
                        "type": "Decision",
                        "label": "완료",
                        "value": "PRE-3316 생성 완료",
                        "depends_on": ["mission.pre3316"],
                        "evidence": "observed",
                    }
                ],
            },
            ensure_ascii=False,
        )

    def json(self, system, prompt, schema, max_tokens=1024):
        return json.loads(self.complete(system, prompt, schema, max_tokens))


class HqSingleReplyAndCreatedMissionsTest(unittest.TestCase):
    def setUp(self):
        self.dirs = []
        self._prev_env = os.environ.get("GOA_TURN_MISSIONS_FILE")

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("GOA_TURN_MISSIONS_FILE", None)
        else:
            os.environ["GOA_TURN_MISSIONS_FILE"] = self._prev_env
        for d in self.dirs:
            shutil.rmtree(d, ignore_errors=True)

    def _tmp(self) -> str:
        d = tempfile.mkdtemp(prefix="goa-pre3336-")
        self.dirs.append(d)
        return d

    def test_single_step_mission_create_emits_one_final_and_no_redundant_step_interim(self):
        repo = self._tmp()
        turn_file = os.path.join(self._tmp(), "turn-missions.jsonl")
        os.environ["GOA_TURN_MISSIONS_FILE"] = turn_file

        llm = _FakeMissionLLM(turn_file, steps=1)
        agent = Agent(repo, llm=llm, lang="ko", skills=[LLMSkill(llm, "ko")])

        start_answers = agent.submit("로딩 표시가 최신 말풍선에만 붙게 고쳐줘")
        rest_answers = agent.run()
        all_answers = start_answers + rest_answers

        finals = [a for a in all_answers if a.kind == "final"]
        interims = [a for a in all_answers if a.kind == "interim"]

        # Exactly one final answer, and only the start interim (no redundant step interim right before final).
        self.assertEqual(len(finals), 1, f"expected 1 final answer, got: {finals}")
        self.assertEqual(len(interims), 1, f"expected only start interim for 1-step completion, got: {interims}")
        self.assertIn("작업 PRE-3316을 만들었습니다.", finals[0].text)
        self.assertNotIn("이미 같은 내용", finals[0].text)

        # Final responder facts must include created_missions and previous_interims.
        final_system, final_facts = llm.prose_calls[-1]
        self.assertEqual(final_facts["kind"], "final")
        self.assertEqual([m["ticket"] for m in final_facts.get("created_missions") or []], ["PRE-3316"])
        self.assertEqual(final_facts.get("previous_interims"), [interims[0].text])
        self.assertIn("created_missions", final_system)
        self.assertIn("previous_interims", final_system)

    def test_multi_step_turn_tells_next_step_about_self_created_mission(self):
        repo = self._tmp()
        turn_file = os.path.join(self._tmp(), "turn-missions.jsonl")
        os.environ["GOA_TURN_MISSIONS_FILE"] = turn_file

        llm = _FakeMissionLLM(turn_file, steps=2)
        agent = Agent(repo, llm=llm, lang="ko", skills=[LLMSkill(llm, "ko")])

        start_answers = agent.submit("로딩 표시가 최신 말풍선에만 붙게 고쳐줘")
        rest_answers = agent.run()
        all_answers = start_answers + rest_answers

        finals = [a for a in all_answers if a.kind == "final"]
        self.assertEqual(len(finals), 1)
        self.assertIn("작업 PRE-3316을 만들었습니다.", finals[0].text)

        # Step 2's prompt must explicitly tell the worker LLM that PRE-3316 was created by THIS turn.
        self.assertGreaterEqual(len(llm.step_prompts), 2)
        _, step2_prompt = llm.step_prompts[1]
        self.assertIn("Missions created by YOU during this turn", step2_prompt)
        self.assertIn("PRE-3316", step2_prompt)

    def test_offline_template_states_created_mission_with_korean_josa(self):
        ko = Responder(Offline(), "ko")
        text_ko = ko.write(
            {
                "kind": "final",
                "plan": [],
                "lookup": False,
                "provenance": [],
                "conflicts": [],
                "noted": [],
                "created_missions": [{"ticket": "PRE-3316", "mission": 2960}],
            }
        )
        self.assertEqual(text_ko, "작업 PRE-3316을 만들었습니다.")

        en = Responder(Offline(), "en")
        text_en = en.write(
            {
                "kind": "final",
                "plan": [],
                "lookup": False,
                "provenance": [],
                "conflicts": [],
                "created_missions": [{"ticket": "PRE-3316", "mission": 2960}],
            }
        )
        self.assertEqual(text_en, "Created mission PRE-3316.")


if __name__ == "__main__":
    unittest.main()

"""Every spec beside work of another, and every value of merged work told from main."""
import unittest

from goa.specskill import spec_skills
from tests import test_settled_work
from tests.test_settled_work import opening, values


class EverySpec(test_settled_work.Base):
    def test_a_request_another_spec_owns_never_changes_the_open_work(self):
        skills = spec_skills("en")

        def grade(i):
            skill, problems = skills[i], []
            a = self.agent("en", skill.name)
            a.submit(opening(skill))
            before = values(a, "req/1")
            with a.repo.reading():   # as `submit` judges
                for other in skills:  # judged for every example, which writes nothing
                    for ex in other.spec["examples"] if other is not skill else ():
                        _, rel, conf, _ = a._judge(ex["text"], a.open_tasks())
                        if (rel, conf >= 0.8) != ("k3", True):
                            problems.append((ex["text"], rel, conf))
            other = skills[(i + 1) % len(skills)]  # and submitted for one of them
            a.submit(opening(other))
            if [t.skill.name for t in a.open_tasks()] != [skill.name, other.name]:
                problems.append(f"{other.name} was not opened")
            if values(a, "req/1") != before:
                problems.append(f"{other.name} overwrote the open work")
            return problems

        self.each(grade, range(len(skills)))

    def test_each_value_of_merged_work_is_told_from_main(self):
        def grade(skill):
            a = self.agent("ko", skill.name)
            a.submit(opening(skill))
            a.run()
            head, problems = a.repo.rev("main"), []
            for cid in skill.order:
                value = a.repo.read_state("main").get(cid).value
                said = self.say(a, skill.label(cid) + " 값이 얼마야?")
                number = isinstance(value, (int, float)) and format(value, ",") in said
                if not (str(value) in said or number) or "처리할 수 없" in said:
                    problems.append((cid, value, said))
            return problems + (["main moved"] if a.repo.rev("main") != head else [])

        self.each(grade, spec_skills("ko"))


if __name__ == "__main__":
    unittest.main()

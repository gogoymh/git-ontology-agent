import unittest

from goa.ontology import (ASSUMPTION, CONFLICT, CONSTRAINT, DECISION, FINDING, INVALID, PROGRESS, REQUEST,
                          SUPERSEDED, Claim, State, merge3)


def trip():
    return State([
        Claim("req.1", REQUEST, "plan a Busan trip", "req.1"),
        Claim("trip.city", ASSUMPTION, "Busan", "req.1"),
        Claim("plan.train", DECISION, "Tue 08:00 KTX", "req.1", depends_on=["trip.city"]),
        Claim("hotel.candidates", FINDING, "A, B, C", "req.1", depends_on=["trip.city", "constraint.*"]),
        Claim("plan.hotel", DECISION, "C", "req.1", depends_on=["hotel.candidates", "constraint.*"]),
        Claim("plan.total", DECISION, "600k", "req.1", depends_on=["plan.train", "plan.hotel"]),
    ])


class DependencyGraph(unittest.TestCase):
    def test_new_constraint_redoes_only_its_dependents(self):
        s = trip()
        s.put(Claim("constraint.budget", CONSTRAINT, "500k", "req.2"))
        self.assertEqual(s.invalidate(["constraint.budget"]), ["hotel.candidates", "plan.hotel", "plan.total"])
        self.assertEqual(s.get("plan.train").status, "confirmed")   # KTX does not depend on the budget

    def test_correction_retracts_and_invalidates_everything_downstream(self):
        s = trip()
        s.put(Claim("constraint.budget", CONSTRAINT, "500k", "req.1"))
        old, inv = s.correct(Claim("trip.city", ASSUMPTION, "Daegu", "req.2"))
        self.assertEqual(old.value, "Busan")
        self.assertEqual(set(inv), {"plan.train", "hotel.candidates", "plan.hotel", "plan.total"})
        self.assertEqual(s.get("constraint.budget").status, "confirmed")  # budget is city independent
        self.assertEqual(s.get("trip.city#req.1").status, SUPERSEDED)
        self.assertEqual((s.get("trip.city").prev, s.get("trip.city").corrects), ("Busan", "req.1"))

    def test_correcting_a_claim_inside_a_cycle_keeps_the_new_value(self):
        # c1 <-> c2 is a cycle. The correction to c1 is the user's word, so the walk that comes
        # back to c1 through c2 must not drop it from the answer as invalid.
        s = State([
            Claim("c1", ASSUMPTION, "1", "req.1", depends_on=["c2"]),
            Claim("c2", DECISION, "2", "req.1", depends_on=["c1"]),
            Claim("c3", DECISION, "3", "req.1", depends_on=["c2"]),
            Claim("indep", DECISION, "ok", "req.1"),
        ])
        old, inv = s.correct(Claim("c1", ASSUMPTION, "9", "req.2", depends_on=["c2"]))
        self.assertEqual(old.value, "1")
        self.assertEqual(inv, ["c2", "c3"])
        self.assertEqual((s.get("c1").value, s.get("c1").status), ("9", "confirmed"))
        self.assertEqual((s.get("c1").prev, s.get("c1").corrects), ("1", "req.1"))
        self.assertEqual(s.get("c1#req.1").status, SUPERSEDED)
        self.assertEqual([s.get(i).status for i in ("c2", "c3", "indep")], [INVALID, INVALID, "confirmed"])

    def test_correcting_several_claims_at_once_ignores_their_order(self):
        # One request corrects the city and the hotel. The hotel depends on the city through the
        # candidates, yet both are the user's word: neither may invalidate the other.
        def fixes():
            return {"trip.city": Claim("trip.city", ASSUMPTION, "Daegu", "req.2"),
                    "plan.hotel": Claim("plan.hotel", DECISION, "F", "req.2",
                                        depends_on=["hotel.candidates", "constraint.*"])}
        seen = []
        for order in (("trip.city", "plan.hotel"), ("plan.hotel", "trip.city")):
            s, new = trip(), fixes()
            olds, inv = s.correct_all([new[i] for i in order])
            self.assertEqual([o.value for o in olds], [{"trip.city": "Busan", "plan.hotel": "C"}[i] for i in order])
            self.assertEqual(inv, ["plan.train", "hotel.candidates", "plan.total"])
            self.assertEqual((s.get("trip.city").value, s.get("trip.city").status), ("Daegu", "confirmed"))
            self.assertEqual((s.get("plan.hotel").value, s.get("plan.hotel").status), ("F", "confirmed"))
            self.assertEqual((s.get("plan.hotel").prev, s.get("plan.hotel").corrects), ("C", "req.1"))
            self.assertEqual([s.get(i).status for i in ("trip.city#req.1", "plan.hotel#req.1")], [SUPERSEDED] * 2)
            seen.append((inv, {c.id: (c.value, c.status, c.prev, c.corrects) for c in s}))
        self.assertEqual(seen[0], seen[1])

    def test_correcting_two_directly_linked_claims_keeps_both(self):
        for order in ((0, 1), (1, 0)):
            s = State([Claim("a", ASSUMPTION, "1", "req.1"),
                       Claim("b", ASSUMPTION, "2", "req.1", depends_on=["a"]),
                       Claim("c", DECISION, "3", "req.1", depends_on=["b"])])
            new = [Claim("a", ASSUMPTION, "9", "req.2"), Claim("b", ASSUMPTION, "8", "req.2", depends_on=["a"])]
            _, inv = s.correct_all([new[i] for i in order])
            self.assertEqual(inv, ["c"])
            self.assertEqual([(s.get(i).value, s.get(i).status) for i in "abc"],
                             [("9", "confirmed"), ("8", "confirmed"), ("3", INVALID)])

    def test_yaml_round_trip(self):
        s = trip()
        self.assertEqual(State.from_yaml(s.to_yaml()).to_yaml(), s.to_yaml())
        self.assertTrue(s.to_yaml().splitlines()[1].startswith('- {"id": "req.1"'))

    def test_claim_to_dict_omits_empty_fields_and_copies_mutables(self):
        minimal = Claim("c.min", FINDING, value=None, from_="", depends_on=[], label="", at=0,
                        corrects="", prev=None, alternatives=[], noted=False, check="")
        self.assertEqual(minimal.to_dict(), {"id": "c.min", "type": FINDING, "status": "confirmed"})
        self.assertNotIn("value", Claim("c.e", FINDING, value=None).to_dict())
        for given in ("", [], 0, False):  # a value that was given is kept, however empty it looks
            stored = Claim("c.e", FINDING, value=given).to_dict()["value"]
            self.assertEqual((type(stored), stored), (type(given), given))
        self.assertEqual(Claim("c.dict", FINDING, value={}).to_dict()["value"], {})

        rich = Claim(
            "c.rich", DECISION,
            value={"nested": [1, 2]}, from_="req.2", status=CONFLICT,
            depends_on=["a", "b"], label="choice", at=3, corrects="req.1",
            prev=["old"], alternatives=[{"k": "v"}, ["x"]], noted=True, check="true",
        )
        d = rich.to_dict()
        self.assertEqual(list(d.keys()), [
            "id", "type", "value", "status", "depends_on", "label", "at",
            "corrects", "prev", "alternatives", "noted", "check", "from",
        ])
        self.assertEqual(d["from"], "req.2")
        # mutating the returned dict must not mutate the Claim
        d["value"]["nested"].append(99)
        d["depends_on"].append("c")
        d["prev"].append("mut")
        d["alternatives"][0]["k"] = "changed"
        d["alternatives"][1].append("y")
        self.assertEqual(rich.value, {"nested": [1, 2]})
        self.assertEqual(rich.depends_on, ["a", "b"])
        self.assertEqual(rich.prev, ["old"])
        self.assertEqual(rich.alternatives, [{"k": "v"}, ["x"]])
        self.assertEqual(Claim.from_dict(rich.to_dict()).to_dict(), rich.to_dict())

    def test_unicode_line_separators_and_strict_schema_guards(self):
        # 1. U+2028, U+2029, U+0085 round-trip cleanly via to_yaml() and from_yaml(strict=True)
        tricky_text = "line1\u2028line2\u2029line3\x85line4 and literal \\u2028"
        st = State([
            Claim("f.uni", FINDING, {"msg": tricky_text, "list": ["a\u2028b", "c\u2029d", "e\x85f"]},
                  "req.1", label="lbl\u2028x", prev="old\x85val", alternatives=["alt\u20291"]),
        ])
        yaml_out = st.to_yaml()
        self.assertNotIn("\u2028", yaml_out)
        self.assertNotIn("\u2029", yaml_out)
        self.assertNotIn("\x85", yaml_out)
        self.assertEqual(len(yaml_out.split("\n")), 3)  # header + 1 claim + trailing empty

        for strict_flag in (False, True):
            restored = State.from_yaml(yaml_out, strict=strict_flag)
            got = restored.get("f.uni")
            self.assertEqual(got.value["msg"], tricky_text)
            self.assertEqual(got.value["list"], ["a\u2028b", "c\u2029d", "e\x85f"])
            self.assertEqual(got.label, "lbl\u2028x")
            self.assertEqual(got.prev, "old\x85val")
            self.assertEqual(got.alternatives, ["alt\u20291"])

        # 2. Legacy already-committed YAML containing raw unescaped U+2028/U+2029/U+0085 and CRLF still parses
        legacy_yaml = (
            "# Git Ontology Agent state: one claim per line\r\n"
            '- {"id": "legacy.1", "type": "Finding", "value": "raw\u2028sep\u2029par\x85nel", "status": "confirmed"}\r\n'
        )
        for strict_flag in (False, True):
            leg = State.from_yaml(legacy_yaml, strict=strict_flag)
            self.assertEqual(leg.get("legacy.1").value, "raw\u2028sep\u2029par\x85nel")

        # 3. Strict schema guards reject `from_`, negative `at`, out-of-range `confidence`, and unknown `evidence`
        bad_records = [
            '- {"id": "x", "type": "Assumption", "status": "confirmed", "from_": "req.1"}\n',
            '- {"id": "x", "type": "Assumption", "status": "confirmed", "at": -1}\n',
            '- {"id": "x", "type": "Assumption", "status": "confirmed", "confidence": -0.01}\n',
            '- {"id": "x", "type": "Assumption", "status": "confirmed", "confidence": 1.01}\n',
            '- {"id": "x", "type": "Assumption", "status": "confirmed", "confidence": true}\n',
            '- {"id": "x", "type": "Assumption", "status": "confirmed", "evidence": "rumor"}\n',
        ]
        for rec in bad_records:
            with self.subTest(rec=rec.strip()):
                with self.assertRaises(ValueError):
                    State.from_yaml("# Git Ontology Agent state: one claim per line\n" + rec, strict=True)

        valid_rec = (
            "# Git Ontology Agent state: one claim per line\n"
            '- {"id": "x", "type": "Assumption", "status": "confirmed", "at": 0, '
            '"confidence": 1.0, "evidence": "verified", "from": "req.1"}\n'
        )
        ok_state = State.from_yaml(valid_rec, strict=True)
        self.assertEqual(ok_state.get("x").from_, "req.1")
        self.assertEqual(ok_state.get("x").evidence, "verified")


def three(cid, typ, base, ours, theirs, **kw):
    mk = lambda v, frm, at: State([Claim(cid, typ, v, frm, at=at, **kw)]) if v is not None else State()  # noqa
    return mk(base, "req.1", 1), mk(ours, "req.2", 2), mk(theirs, "req.3", 3)


class Text(unittest.TestCase):
    def test_states_of_one_text_share_nothing(self):
        text = State([Claim("trip.city", ASSUMPTION, "Busan", "req.1"), Claim("plan.total", DECISION, ["A", 3], "req.1", depends_on=["trip.city"])]).to_yaml()
        first = State.from_yaml(text)
        first.get("trip.city").value = "Daegu"
        first.get("plan.total").value.append(4)
        first.get("plan.total").depends_on.append("x")
        again = State.from_yaml(text)
        self.assertEqual((again.get("trip.city").value, again.get("plan.total").value, again.get("plan.total").depends_on), ("Busan", ["A", 3], ["trip.city"]))

    def test_a_claim_written_before_is_written_as_it_is_now(self):
        c = Claim("a.b", FINDING, 1, "req.1")
        for value, written in ((1, '"value": 1,'), (True, '"value": true,'), (1, '"value": 1,'), ("1", '"value": "1",')):
            c.value = value
            self.assertIn(written, State([c]).to_yaml())
        c.depends_on.append("a.c")
        self.assertIn('"depends_on": ["a.c"]', State([c]).to_yaml())


class MergeRules(unittest.TestCase):
    def test_one_side_change_wins_without_rules(self):
        b, _, t = three("x.v", DECISION, "a", "a", "b")
        o = b.copy()
        merged, conflicts = merge3(b, o, t)
        self.assertEqual((merged.get("x.v").value, conflicts), ("b", []))

    def test_constraints_stack(self):
        b, o, t = three("constraint.depart", CONSTRAINT, None, "morning", "before 9")
        merged, _ = merge3(b, o, t)
        self.assertEqual(merged.get("constraint.depart").value, ["morning", "before 9"])

    def test_assumption_correction_wins(self):
        b = State([Claim("trip.city", ASSUMPTION, "Busan", "req.1", at=1)])
        o = State([Claim("trip.city", ASSUMPTION, "Seoul", "req.2", at=5)])
        t = State([Claim("trip.city", ASSUMPTION, "Daegu", "req.3", at=2, corrects="req.1")])
        merged, conflicts = merge3(b, o, t)
        self.assertEqual(merged.get("trip.city").value, "Daegu")
        self.assertEqual(conflicts, [])

    def test_later_finding_wins(self):
        b, o, t = three("seat.ktx", FINDING, "?", "available", "sold out")
        self.assertEqual(merge3(b, o, t)[0].get("seat.ktx").value, "sold out")

    def test_progress_is_never_merged(self):
        b, o, t = three("progress.step", PROGRESS, None, None, "picking hotel")
        self.assertIsNone(merge3(b, o, t)[0].get("progress.step"))

    def test_requests_are_all_kept(self):
        b = State()
        o = State([Claim("req.3", REQUEST, "meeting?", "req.3")])
        t = State([Claim("req.1", REQUEST, "trip", "req.1"), Claim("req.2", REQUEST, "budget", "req.2")])
        self.assertEqual(sorted(c.id for c in merge3(b, o, t)[0]), ["req.1", "req.2", "req.3"])

    def test_independent_conflict_uses_noul_judge(self):
        b, o, t = three("plan.hotel", DECISION, "A", "B", "C")
        merged, conflicts = merge3(b, o, t, judge=lambda e, l: 0.9)
        self.assertEqual((merged.get("plan.hotel").value, conflicts[0].resolved), ("C", "theirs"))

    def test_unresolved_conflict_keeps_both_values_for_the_final_answer(self):
        b, o, t = three("plan.hotel", DECISION, "A", "B", "C")
        merged, conflicts = merge3(b, o, t, judge=lambda e, l: 0.3)
        c = merged.get("plan.hotel")
        self.assertEqual((c.status, c.alternatives, conflicts[0].resolved), (CONFLICT, ["B", "C"], ""))

    def test_invalid_decision_never_wins(self):
        b, o, t = three("plan.hotel", DECISION, "A", "B", "C")
        o.get("plan.hotel").status = INVALID
        self.assertEqual(merge3(b, o, t)[0].get("plan.hotel").value, "C")


if __name__ == "__main__":
    unittest.main()

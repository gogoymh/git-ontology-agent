"""Rows of a conversation and what its last answer must hold, shared by the GOA-34 test modules.

A row is (messages, needles, change): needles are regular expressions the last answer must match, and change is None when
that message must leave `main` and every value as they were, else the values it must lead to."""
import re

from tests.spec_talk import Talk


def check(case, rows, lang="ko"):
    for messages, needles, change in rows:
        with case.subTest(messages=messages):
            talk = Talk(case, *messages[:-1], lang=lang)
            head, before = talk.head(), talk.values()
            said = talk.say(messages[-1])
            for needle in needles:
                case.assertRegex(said, needle)
            case.assertNotRegex(said, r"처리할 수 없|can't handle")
            if change is None:
                case.assertEqual((talk.head(), talk.values()), (head, before))
            else:
                after = talk.values()
                case.assertEqual({k: after.get(k) for k in change}, change)


def number(n):
    """`n` as an answer writes it, and as no part of a longer number."""
    return rf"(?<![\d.,]){re.escape(format(n, ','))}(?![\d]|[.,]\d)"

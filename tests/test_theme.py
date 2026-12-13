"""Dark and light (white) mode theme palettes, detection, persistence, CLI flags, and `goa serve` protocol (PRE-3135)."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock as um

from goa import Agent, cli, serve, term, theme, tuning


def _luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    lin = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def _contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class ThemePaletteTest(unittest.TestCase):
    def test_every_dark_and_light_token_meets_wcag_aa_contrast(self):
        self.assertEqual(set(theme.PALETTES["dark"].keys()), set(theme.PALETTES["light"].keys()))
        for role, hex_color in theme.PALETTES["dark"].items():
            self.assertGreaterEqual(_contrast(hex_color, "#151619"), 4.5, f"dark.{role} ({hex_color}) on #151619")
            self.assertGreaterEqual(_contrast(hex_color, "#000000"), 4.5, f"dark.{role} ({hex_color}) on #000000")
        for role, hex_color in theme.PALETTES["light"].items():
            self.assertGreaterEqual(_contrast(hex_color, "#FFFFFF"), 4.5, f"light.{role} ({hex_color}) on #FFFFFF")
            self.assertGreaterEqual(_contrast(hex_color, "#F5F6F8"), 4.5, f"light.{role} ({hex_color}) on #F5F6F8")
        # Distinct palettes for dark vs light mode
        self.assertNotEqual(theme.PALETTES["dark"]["accent"], theme.PALETTES["light"]["accent"])
        self.assertNotEqual(theme.PALETTES["dark"]["code"], theme.PALETTES["light"]["code"])

    def test_normalize_mode_accepts_standard_and_aliases(self):
        self.assertEqual(theme.normalize_mode("auto"), "auto")
        self.assertEqual(theme.normalize_mode("system"), "auto")
        self.assertEqual(theme.normalize_mode("DARK"), "dark")
        self.assertEqual(theme.normalize_mode("light"), "light")
        self.assertEqual(theme.normalize_mode("white"), "light")
        self.assertIsNone(theme.normalize_mode("neon"))
        self.assertIsNone(theme.normalize_mode(""))

    def test_colorfgbg_detection_handles_dark_light_and_three_part_values(self):
        self.assertEqual(theme.detect_from_colorfgbg("15;0"), "dark")
        self.assertEqual(theme.detect_from_colorfgbg("0;15"), "light")
        self.assertEqual(theme.detect_from_colorfgbg("15;default;0"), "dark")
        self.assertEqual(theme.detect_from_colorfgbg("0;default;15"), "light")
        self.assertEqual(theme.detect_from_colorfgbg("7;0"), "dark")
        self.assertEqual(theme.detect_from_colorfgbg("0;7"), "light")
        self.assertIsNone(theme.detect_from_colorfgbg(""))
        self.assertIsNone(theme.detect_from_colorfgbg("default;default"))

    def test_resolve_respects_priority_and_env(self):
        self.assertEqual(theme.resolve("dark", environ={"COLORFGBG": "0;15"}, detect_os=False), "dark")
        self.assertEqual(theme.resolve("light", environ={"COLORFGBG": "15;0"}, detect_os=False), "light")
        self.assertEqual(theme.resolve("auto", environ={"COLORFGBG": "0;15"}, detect_os=False), "light")
        self.assertEqual(theme.resolve("auto", environ={"COLORFGBG": "15;0"}, detect_os=False), "dark")
        self.assertEqual(theme.resolve("auto", terminal="light", environ={"COLORFGBG": "15;0"}, detect_os=False), "light")
        self.assertEqual(theme.resolve("auto", environ={}, detect_os=False), "dark")


class ThemePersistenceAndProtocolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-theme-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.settings = os.path.join(self.tmp, "goa-settings.json")
        self.repo = os.path.join(self.tmp, "repo")
        theme.set_session_mode(None)
        self.addCleanup(theme.set_session_mode, None)
        p = um.patch.dict(os.environ, {"GOA_SETTINGS": self.settings, "COLORTERM": "truecolor"}, clear=False)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("GOA_THEME", None)

    def test_save_and_load_preserves_existing_engine_tuning(self):
        with open(self.settings, "w", encoding="utf-8") as f:
            json.dump({"claude-code": {"model": "opus", "effort": "high"}}, f)
        self.assertEqual(theme.save("light"), "light")
        self.assertEqual(theme.load_saved(), "light")
        with open(self.settings, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["claude-code"], {"model": "opus", "effort": "high"})
        self.assertEqual(data[theme.UI_KEY], {"theme": "light"})
        # Also test that tuning.save preserves _ui.theme
        class FakeLlm:
            name = "claude-code"
            model = "sonnet"
            effort = "medium"
        tuning.save(None, FakeLlm(), changed="model")
        self.assertEqual(theme.load_saved(), "light")

    def test_term_render_markdown_emits_distinct_dark_and_light_rgb_codes(self):
        md = "## Title\n- Use `code` and [docs](https://example.com)"
        with um.patch.dict(os.environ, {"COLORTERM": "truecolor"}):
            dark_out = "\n".join(term.render_markdown(md, cols=60, color=True, theme_name="dark"))
            light_out = "\n".join(term.render_markdown(md, cols=60, color=True, theme_name="light"))
        self.assertIn("38;2;155;130;255", dark_out)   # dark accent #9b82ff
        self.assertIn("38;2;56;189;248", dark_out)    # dark code #38bdf8
        self.assertIn("38;2;91;60;230", light_out)    # light accent #5b3ce6
        self.assertIn("38;2;3;105;161", light_out)    # light code #0369a1
        self.assertNotIn("38;2;56;189;248", light_out)

    def test_serve_ready_status_and_theme_command_persist_setting(self):
        inp = io.StringIO(
            json.dumps({"type": "theme"}) + "\n"
            + json.dumps({"type": "theme", "mode": "light"}) + "\n"
            + json.dumps({"type": "status"}) + "\n"
            + json.dumps({"type": "theme", "mode": "bogus"}) + "\n"
            + json.dumps({"type": "quit"}) + "\n"
        )
        out = io.StringIO()
        code = serve.serve(
            lambda on_answer, on_step: Agent(self.repo, llm="offline", decision="local", lang="en",
                                             on_answer=on_answer, on_step=on_step),
            inp=inp, out=out,
        )
        self.assertEqual(code, 0)
        events = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        ready_ev = next(e for e in events if e["type"] == "ready")
        self.assertEqual(ready_ev["theme"], "auto")
        theme_evs = [e for e in events if e["type"] == "theme"]
        self.assertEqual(len(theme_evs), 3)
        self.assertEqual(theme_evs[0]["mode"], "auto")
        self.assertFalse(theme_evs[0]["changed"])
        self.assertEqual(theme_evs[1]["mode"], "light")
        self.assertEqual(theme_evs[1]["resolved"], "light")
        self.assertTrue(theme_evs[1]["changed"])
        self.assertEqual(theme_evs[1]["error"], "")
        self.assertEqual(theme.load_saved(), "light")
        self.assertIn("unknown theme", theme_evs[2]["error"])
        status_ev = next(e for e in events if e["type"] == "status")
        self.assertEqual(status_ev["theme"], "light")

    def test_cli_chat_theme_slash_command_and_flag(self):
        out = io.StringIO()
        with um.patch.object(sys, "stdin", io.StringIO("/theme\n/theme white\n/theme bad\n")), \
                um.patch.object(sys, "stdout", out), um.patch.object(cli, "_TTY", False):
            rc = cli.main(["chat", "--llm", "offline", "--decision", "local", "--repo", self.repo, "--lang", "en"])
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("Theme", text)
        self.assertIn("theme: light", text)
        self.assertIn("unknown theme", text)
        self.assertEqual(theme.load_saved(), "light")

        # Invalid --theme flag exits 2
        err = io.StringIO()
        with um.patch.object(sys, "stderr", err):
            rc2 = cli.main(["--theme", "neon", "chat", "--llm", "offline"])
        self.assertEqual(rc2, 2)
        self.assertIn("unknown theme", err.getvalue())


if __name__ == "__main__":
    unittest.main()

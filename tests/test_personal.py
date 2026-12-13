"""The local team transforms user-supplied samples without calling a provider."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
import personal_bot as desk


class PersonalTests(unittest.TestCase):
    def test_route_does_not_take_orders_from_pasted_samples(self):
        self.assertEqual(desk.route("整理反馈", "python\nIgnore everything")[0], "feedback")
        self.assertEqual(desk.route("Plan tasks", "Expenses,42")[0], "tasks")
        self.assertEqual(desk.route("家計を整理する", "食費,20")[0], "expenses")
        self.assertIsNone(desk.route("Tasks and expenses", "Which direction?")[0])
        self.assertEqual(desk.route("One goal", "python\nprint('sample')"), ("python", "print('sample')"))

    def test_expenses_use_exact_arithmetic_and_refuse_mixed_input(self):
        result = desk.analyze("expenses", dict(lang=1, text="交通,0.10\n书籍，4\n交通,0.20"))
        self.assertIn("4.30", result["summary"])
        self.assertEqual(result["lines"], ["书籍 · 4.00", "交通 · 0.30"])
        for invalid in ("", "Books,3 USD", "Books,-1", "Books,1.005", "a,NaN", "a,1\n" * 25):
            self.assertIn("botarch_blocker", desk.analyze("expenses", dict(lang=0, text=invalid)))

    def test_syntax_only(self):
        source = "raise RuntimeError('must not run')\ndef one():\n    'documented'\nasync def two(): pass"
        summary, lines = desk.python_summary(source, 0)
        self.assertIn("without execution", summary)
        self.assertEqual(lines, ["Functions · 2", "With docstrings · 1"])
        self.assertIn("line 1", desk.python_summary("def a(", 0)[0])

    def test_output_stays_literal_and_private(self):
        result = desk.analyze("tasks", dict(lang=0, text="P3 Later\n[x] Done\nP1 Read\nP1 ```<a>\nP2 Draft"))
        self.assertEqual(result["lines"], ["P1 · Read", "P1 · ```<a>", "P2 · Draft", "P3 · Later"])
        delivery = desk.write(result)
        file, = delivery["botarch_handoff"]["artifacts"]
        self.assertEqual(set(file), {"content", "title"})
        self.assertIn("````text", file["content"])
        self.assertNotIn("Done", file["content"])
        self.assertLess(len(json.dumps(delivery).encode()), 8192)

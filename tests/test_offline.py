"""Tests that need no network: auth, formatting, and the as-reported statement join.

    python -m unittest discover tests
"""
import asyncio
import os
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SEC_EDGAR_USER_AGENT", "test test@example.com")
import server  # noqa: E402
import tools  # noqa: E402


def call(app, path, headers=None):
    """Drive the ASGI app once and return the status code."""
    out = {}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]

    scope = {"type": "http", "method": "POST", "path": path, "raw_path": path.encode(), "query_string": b"",
             "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]}
    asyncio.run(app(scope, receive, send))
    return out.get("status")


class Inner:
    """Stands in for the MCP app: records the path it was given and answers 200."""

    def __init__(self):
        self.paths = []

    async def __call__(self, scope, receive, send):
        self.paths.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.inner = Inner()
        self.app = server.Auth(self.inner, "k" * 32, "s" * 30)

    def test_health_is_open(self):
        self.assertEqual(call(self.app, "/health"), 200)

    def test_mcp_needs_the_key(self):
        self.assertEqual(call(self.app, "/mcp"), 401)
        self.assertEqual(call(self.app, "/mcp", {"Authorization": "Bearer nope"}), 401)
        self.assertEqual(call(self.app, "/mcp", {"Authorization": "k" * 32}), 401)   # the scheme is required
        self.assertEqual(call(self.app, "/mcp", {"Authorization": "Bearer " + "k" * 32}), 200)

    def test_secret_path_is_rewritten_to_mcp(self):
        self.assertEqual(call(self.app, "/" + "s" * 30 + "/mcp"), 200)
        self.assertEqual(self.inner.paths[-1], "/mcp")
        self.assertEqual(call(self.app, "/" + "s" * 29 + "/mcp"), 404)

    def test_nothing_else_is_served(self):
        self.assertEqual(call(self.app, "/", {"Authorization": "Bearer " + "k" * 32}), 404)
        self.assertEqual(call(self.app, "/docs"), 404)

    def test_refuses_to_start_without_auth(self):
        old = {k: os.environ.pop(k, None) for k in ("MCP_API_KEY", "MCP_PATH_SECRET", "ALLOW_NO_AUTH")}
        try:
            with self.assertRaises(SystemExit):
                server.http_app()
            os.environ["MCP_PATH_SECRET"] = "has/a/slash/and/is/long/enough"
            with self.assertRaises(SystemExit):
                server.http_app()
        finally:
            os.environ.pop("MCP_PATH_SECRET", None)
            for k, v in old.items():
                if v is not None:
                    os.environ[k] = v


class Formatting(unittest.TestCase):
    def test_money_in_millions_with_negatives_in_brackets(self):
        self.assertEqual(tools.money(67_589_000_000), "67,589.0")
        self.assertEqual(tools.money(-2_000_000), "(2.0)")
        self.assertEqual(tools.money(18.9, per_share=True), "18.90")
        self.assertEqual(tools.money(float("nan")), "")

    def test_table_escapes_pipes(self):
        self.assertIn("a \\| b", tools.md_table(["x"], [["a | b"]]))

    def test_window_says_how_to_continue(self):
        part, note = tools.window("x" * 100, 0, 40)
        self.assertEqual(len(part), 40)
        self.assertIn("offset=40", note)
        self.assertIn("end of section", tools.window("x" * 100, 80, 40)[1])


class FakeStatement:
    def __init__(self, df):
        self.df = df

    def to_dataframe(self):
        return self.df


def stmt(cols, rows):
    recs = []
    for concept, label, vals in rows:
        r = {"concept": concept, "label": label, "abstract": vals is None, "dimension": False, "level": 1}
        for c, v in zip(cols, vals or [None] * len(cols)):
            r[c] = v
        recs.append(r)
    return FakeStatement(pd.DataFrame(recs))


class AsReported(unittest.TestCase):
    def test_older_years_fill_in_and_the_newest_figure_wins(self):
        new = stmt(["2025-12-31 (FY)", "2024-12-31 (FY)"], [
            ("h", "Revenue section", None),
            ("us-gaap_Revenues", "Total sales", [300e6, 200e6]),
            ("us-gaap_CostOfRevenue", "Cost of goods sold", [150e6, 110e6])])
        old = stmt(["2024-12-31 (FY)", "2023-12-31 (FY)"], [
            ("us-gaap_Revenues", "Sales (old label)", [199e6, 100e6]),       # 2024 restated in the newer filing
            ("us-gaap_CostOfRevenue", "COGS", [109e6, 60e6])])
        md = tools._as_reported([new, old], 3)
        self.assertIn("| 2025-12-31 | 2024-12-31 | 2023-12-31 |", md.replace("USD millions | ", ""))
        self.assertIn("Total sales | 300.0 | 200.0 | 100.0 |", md)          # 200 (restated), not 199
        self.assertNotIn("old label", md)
        self.assertIn("**Revenue section**", md)


if __name__ == "__main__":
    unittest.main()

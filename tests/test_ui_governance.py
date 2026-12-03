"""Tests for the /governance page route + navigation convergence (2026-12-03).

Covers:
  - /governance serves governance.html for authenticated users
  - unauthenticated requests are denied (page NOT in _PUBLIC_PATHS)
  - developer (operation) pages remain reachable by direct URL after
    navigation convergence (no physical removal)
  - governance.html carries the collapsed developer-entry nav and the
    governance main nav; operation pages link back to /governance
"""

# @tests src/yuleosh/ui/routes/handler_helpers.py

from pathlib import Path
from unittest import mock

from yuleosh.ui.routes import handler_helpers as H

PAGES = Path(__file__).resolve().parent.parent / "src" / "yuleosh" / "ui" / "pages"


def _make_handler(path="/governance", authed=True):
    h = mock.MagicMock()
    h.path = path
    h.command = "GET"
    h.headers = {}
    h._check_auth = mock.MagicMock(return_value=authed)
    h._serve_page = mock.MagicMock()
    h._serve_file = mock.MagicMock()
    h._serve_static = mock.MagicMock()
    h._json_response = mock.MagicMock()
    return h


class TestGovernanceRoute:
    def test_serves_governance_page(self):
        h = _make_handler("/governance")
        H.handle_get(h)
        h._serve_page.assert_called_once_with("governance.html", {})

    def test_trailing_slash_normalized(self):
        h = _make_handler("/governance/")
        H.handle_get(h)
        h._serve_page.assert_called_once_with("governance.html", {})

    def test_unauthenticated_denied(self):
        h = _make_handler("/governance", authed=False)
        with mock.patch.object(H, "_send_auth_denied") as denied:
            H.handle_get(h)
        denied.assert_called_once()
        for call in h._serve_page.call_args_list:
            assert call.args[0] != "governance.html"

    def test_not_in_public_paths(self):
        from yuleosh.ui import server
        assert "/governance" not in server._PUBLIC_PATHS


class TestDeveloperPagesStillReachable:
    """导航收敛只折叠入口，不删除页面 — direct URLs keep working."""

    def test_demo(self):
        h = _make_handler("/demo")
        H.handle_get(h)
        h._serve_page.assert_called_once_with("demo.html", {})

    def test_pipeline_flow(self):
        h = _make_handler("/pipeline-flow")
        H.handle_get(h)
        assert h._serve_file.called
        assert "pipeline-flow.html" in str(h._serve_file.call_args)

    def test_pipeline_board(self):
        h = _make_handler("/pipeline-board")
        H.handle_get(h)
        assert h._serve_file.called
        assert "pipeline-board.html" in str(h._serve_file.call_args)

    def test_spec_studio(self):
        h = _make_handler("/spec-studio")
        H.handle_get(h)
        assert h._serve_file.called or h._serve_page.called


class TestNavigationContent:
    def test_governance_page_has_collapsed_developer_entry(self):
        html = (PAGES / "governance.html").read_text(encoding="utf-8")
        assert "<details>" in html
        assert "开发者入口" in html
        for path in ("/demo", "/pipeline-board", "/pipeline-flow", "/spec-studio"):
            assert f'href="{path}"' in html
        # 治理主导航
        assert 'href="/governance"' in html
        # 只读治理视图 — 无触发/重跑类操作按钮
        assert "重跑" not in html and "触发" not in html

    def test_operation_pages_link_back_to_governance(self):
        demo = (PAGES / "demo.html").read_text(encoding="utf-8")
        flow = (PAGES / "pipeline-flow.html").read_text(encoding="utf-8")
        assert 'href="/governance"' in demo
        assert 'href="/governance"' in flow

# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""v4: 召回离线评估 — 命中率、bank 隔离与 CLI 输出。"""
from __future__ import annotations

import json

import pytest

from yuleosh.memory.eval_recall import evaluate, main
from yuleosh.memory.store import MemoryStore


@pytest.fixture()
def ms(tmp_path, monkeypatch):
    db = tmp_path / "mem.db"
    monkeypatch.setenv("YULEOSH_MEMORY_DB", str(db))
    store = MemoryStore(db_path=str(db))
    store.remember("接口鉴权统一走 JWT 中间件", bank_id="project:p1",
                   entity="auth")
    store.remember("提交信息使用 Conventional Commits", bank_id="ws:1")
    store.remember("不相关的默认噪声：天气很好", bank_id="default")
    yield store
    store.close()


def test_evaluate_scoped_hit_and_excludes_noise(ms):
    qs = [
        {"query": "接口鉴权", "expect": ["JWT"]},
        {"query": "提交信息", "expect": ["Conventional"]},
    ]
    report = evaluate(qs, bank_ids=["project:p1", "ws:1"], store=ms)

    assert report["total"] == 2
    assert report["hits"] == 2
    assert report["hit_rate"] == 1.0
    assert report["avg_chars"] > 0
    for row in report["questions"]:
        # 限定 bank 时不得混入 default bank 的噪声
        assert all("天气" not in c for c in row["contents"])


def test_evaluate_miss(ms):
    qs = [{"query": "不存在的内容zzz", "expect": ["绝不可能命中"]}]
    report = evaluate(qs, bank_ids=["project:p1"], store=ms)

    assert report["hits"] == 0
    assert report["hit_rate"] == 0.0


def test_evaluate_empty_questions(ms):
    report = evaluate([], store=ms)
    assert report["total"] == 0
    assert report["hit_rate"] == 0.0


def test_main_cli_scoped_and_compare(ms, tmp_path, capsys):
    qf = tmp_path / "q.json"
    qf.write_text(json.dumps(
        [{"query": "接口鉴权", "expect": ["JWT"]}], ensure_ascii=False),
        encoding="utf-8")

    rc = main([str(qf), "--bank", "project:p1", "--compare"])
    out = capsys.readouterr().out

    assert rc == 0
    assert "命中率" in out
    assert "限定 bank" in out
    assert "全局" in out
    assert "✓" in out


def test_main_cli_json(ms, tmp_path, capsys):
    qf = tmp_path / "q.json"
    qf.write_text(json.dumps(
        [{"query": "接口鉴权", "expect": ["JWT"]}], ensure_ascii=False),
        encoding="utf-8")

    rc = main([str(qf), "--bank", "project:p1", "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert rc == 0
    assert payload["scoped"]["hits"] == 1

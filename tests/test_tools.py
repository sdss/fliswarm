#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# @Author: José Sánchez-Gallego (gallegoj@uw.edu)
# @Date: 2027-01-01
# @Filename: test_tools.py
# @License: BSD 3-clause (http://www.opensource.org/licenses/BSD-3-Clause)

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass

import pytest

from fliswarm.tools import FakeCommand, IDPool, select_nodes, subprocess_run_async

from .markers import bug


@dataclass(frozen=True)
class SimpleNode:
    name: str
    category: str | None
    enabled: bool = True


NODES = {
    "gfa1": SimpleNode(name="gfa1", category="gfa"),
    "gfa2": SimpleNode(name="gfa2", category="gfa"),
    "gfa3": SimpleNode(name="gfa3", category="gfa", enabled=False),
    "fvc": SimpleNode(name="fvc", category="fvc"),
}


@pytest.mark.parametrize(
    ("category", "names", "expected"),
    [
        (None, None, {"gfa1", "gfa2", "fvc"}),
        ("gfa", None, {"gfa1", "gfa2"}),
        ("fvc", None, {"fvc"}),
        ("bad", None, set()),
        (None, "gfa1", {"gfa1"}),
        (None, "gfa1, fvc", {"gfa1", "fvc"}),
        (None, ["gfa2", "fvc"], {"gfa2", "fvc"}),
        (None, "gfa3", set()),
        (None, "gfa", set()),
        ("fvc", "gfa1", {"gfa1", "fvc"}),
    ],
)
def test_select_nodes(
    category: str | None,
    names: str | list[str] | None,
    expected: set[str],
):
    selected = select_nodes(NODES, category=category, names=names)
    assert {node.name for node in selected} == expected


@bug("selecting a category fails if a node does not have one")
def test_select_nodes_without_category():
    nodes = {**NODES, "other": SimpleNode(name="other", category=None)}

    selected = select_nodes(nodes, category="fvc")
    assert {node.name for node in selected} == {"fvc"}


def test_id_pool():
    pool = IDPool()
    assert [pool.get(), pool.get(), pool.get()] == [1, 2, 3]

    # The returned IDs are used again, the lowest first.
    pool.put(3)
    pool.put(1)
    assert [pool.get(), pool.get(), pool.get()] == [1, 3, 4]


def test_fake_command():
    assert FakeCommand().warning(text="Nothing happens") is None


async def test_subprocess_run_shell(monkeypatch: pytest.MonkeyPatch):
    calls = []

    class Process:
        returncode = 3

        async def communicate(self):
            calls.append("communicate")

    async def create(*args: str, **kwargs: int):
        calls.append(args)
        return Process()

    monkeypatch.setattr(asyncio, "create_subprocess_shell", create)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)

    result = await subprocess_run_async("ls -l | wc", shell=True)
    assert result.returncode == 3

    await subprocess_run_async(sys.executable, "--version")
    assert calls == [
        ("ls -l | wc",),
        "communicate",
        (sys.executable, "--version"),
        "communicate",
    ]

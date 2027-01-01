#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# @Author: José Sánchez-Gallego (gallegoj@uw.edu)
# @Date: 2027-01-01
# @Filename: test_cli.py
# @License: BSD 3-clause (http://www.opensource.org/licenses/BSD-3-Clause)

from __future__ import annotations

import os

from typing import TYPE_CHECKING, Any

import pytest
import yaml
from click.testing import CliRunner

import fliswarm.__main__
from fliswarm.__main__ import fliswarm as fliswarm_cli

from .conftest import CONFIG_PATH
from .helpers import at_lco
from .simulation import SimulatedLoop


if TYPE_CHECKING:
    import pathlib


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Records the configuration with which the actor is started."""

    started: list[Any] = []

    class Actor:
        @classmethod
        def from_config(cls, config: Any):
            started.append(config)
            return cls()

        async def start(self):
            started.append("start")
            return self

        async def run_forever(self):
            started.append("run_forever")

    monkeypatch.setattr(fliswarm.__main__, "FLISwarmActor", Actor)

    loop = SimulatedLoop()
    monkeypatch.setattr("sdsstools.daemonizer.get_event_loop", lambda: loop)

    return started


def run(*args: str):
    return CliRunner().invoke(fliswarm_cli, args, obj={}, catch_exceptions=False)


@pytest.mark.parametrize("args", [["start", "--debug"], ["actor", "start", "--debug"]])
def test_start(started: list[Any], args: list[str]):
    """The command ``actor`` is optional."""

    result = run(*args)
    assert result.exit_code == 0

    config, *calls = started
    assert os.path.samefile(config, CONFIG_PATH)
    assert calls == ["start", "run_forever"]


def test_start_config(started: list[Any], tmp_path: pathlib.Path):
    path = tmp_path / "config.yaml"
    path.write_text("{}")

    assert run("-c", str(path), "start", "--debug").exit_code == 0
    assert started[0] == str(path)

    assert run("-c", "/bad/path.yaml", "start", "--debug").exit_code == 2


@at_lco
def test_start_nodes(started: list[Any]):
    """Changes only the nodes of the current observatory."""

    assert run("--nodes", "gfa1, fvc", "start", "--debug").exit_code == 0

    enabled = started[0]["enabled_nodes"]
    assert enabled["LCO"] == ["gfa1", "fvc"]
    assert len(enabled["APO"]) == 7


def test_start_no_observatory(started: list[Any], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("OBSERVATORY")

    with pytest.warns(UserWarning, match="Assuming APO"):
        run("start", "--debug")

    assert os.environ["OBSERVATORY"] == "APO"


def test_main(monkeypatch: pytest.MonkeyPatch):
    calls: list[Any] = []
    monkeypatch.setattr(
        fliswarm.__main__,
        "fliswarm",
        lambda **kwargs: calls.append(kwargs),
    )

    fliswarm.__main__.main()
    assert calls == [{"obj": {}}]


@pytest.mark.parametrize("site", ["APO", "LCO"], indirect=True)
def test_configuration(site: str):
    """Checks the configuration file that is part of the package."""

    with open(CONFIG_PATH) as file:
        config = yaml.safe_load(file)

    assert config["actor"]["name"] == "fliswarm"
    assert config["actor"]["port"] == 19996

    nodes = config["nodes"][site]
    assert set(config["enabled_nodes"][site]) <= set(nodes)
    for name, node in nodes.items():
        assert node["host"] == f"sdss-{name}"
        assert node["docker-client"] == f"tcp://sdss-{name}:2375"
        assert node["category"] == name.rstrip("123456")
        assert node["port"] == 19995

#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# @Author: José Sánchez-Gallego (gallegoj@uw.edu)
# @Date: 2020-11-04
# @Filename: conftest.py
# @License: BSD 3-clause (http://www.opensource.org/licenses/BSD-3-Clause)

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
from unittest.mock import AsyncMock

from typing import TYPE_CHECKING, Any

import pytest

from clu.testing import setup_test_actor
from sdsstools import read_yaml_file

import fliswarm
from fliswarm.actor import FLISwarmActor

from .simulation import SimulatedLoop, SimulatedObservatory


if TYPE_CHECKING:
    from .simulation import MockedActor


CONFIG_PATH = os.path.join(os.path.dirname(fliswarm.__file__), "etc/fliswarm.yaml")


def pytest_asyncio_loop_factories(config: pytest.Config, item: pytest.Item):
    """Runs all the tests in an event loop with simulated time."""

    return {"simulated": SimulatedLoop}


@pytest.fixture(params=["APO"])
def site(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """The observatory. Use ``at_lco`` or ``at_both`` to change it."""

    monkeypatch.setenv("OBSERVATORY", request.param)
    return request.param


@pytest.fixture
def config() -> dict[str, Any]:
    """The configuration file of the package, without Tron and the logs."""

    config = dict(read_yaml_file(CONFIG_PATH))
    config["actor"].update({"host": "127.0.0.1", "log_dir": False})
    config["actor"].pop("tron_host")

    return config


@pytest.fixture(autouse=True)
def observatory(
    config: dict[str, Any],
    site: str,
    monkeypatch: pytest.MonkeyPatch,
) -> SimulatedObservatory:
    """The simulated nodes. Blocks any other access to the network."""

    def not_allowed(*args: Any, **_: Any):
        raise AssertionError(f"The tests cannot do this: {args!r}")

    monkeypatch.setattr(socket.socket, "connect", not_allowed)
    monkeypatch.setattr(socket.socket, "bind", not_allowed)
    monkeypatch.setattr(subprocess, "Popen", not_allowed)

    simulation = SimulatedObservatory(config, site)

    monkeypatch.setattr("fliswarm.node.DockerClient", simulation.get_docker_client)
    monkeypatch.setattr("clu.device.open_connection", simulation.open_connection)
    monkeypatch.setattr(
        asyncio,
        "create_subprocess_shell",
        simulation.create_subprocess_shell,
    )
    monkeypatch.setattr(asyncio, "start_server", AsyncMock())

    return simulation


@pytest.fixture
async def new_actor(config: dict[str, Any], observatory: SimulatedObservatory):
    """An actor that has not been started."""

    actor = FLISwarmActor.from_config(config)
    actor.tron = observatory.tron

    yield actor

    await actor.timed_commands.stop()
    for device in actor.flicameras.values():
        await device.stop()


@pytest.fixture
async def actor(new_actor: FLISwarmActor, observatory: SimulatedObservatory):
    """A running actor, connected to all the cameras."""

    for node in observatory.nodes.values():
        node.docker.add_container(f"flicamera-{node.name}", volumes=["home", "data"])
        node.docker.add_volume("home", ":/home/sdss5")
        node.docker.add_volume("data", ":/data")

    # The status command would mix its replies with those from the tests.
    new_actor.timed_commands.clear()
    await new_actor.start()

    # setup_test_actor adds the methods and attributes of MockedActor.
    actor: MockedActor = await setup_test_actor(new_actor)  # ty: ignore[invalid-argument-type]

    observatory.shell.clear()
    observatory.tron.sent.clear()

    yield actor

#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# @Author: José Sánchez-Gallego (gallegoj@uw.edu)
# @Date: 2027-01-01
# @Filename: test_actor.py
# @License: BSD 3-clause (http://www.opensource.org/licenses/BSD-3-Clause)

from __future__ import annotations

import asyncio

from typing import TYPE_CHECKING, Any

import pytest

from fliswarm import __version__

from .helpers import at_both, at_lco
from .markers import bug


if TYPE_CHECKING:
    from fliswarm.actor import FLISwarmActor

    from .simulation import MockedActor, SimulatedObservatory


NAMES = ["gfa1", "gfa2", "gfa3", "gfa4", "gfa5", "gfa6", "fvc"]


@at_both
async def test_start(actor: MockedActor, site: str):
    assert actor.observatory == site
    assert actor.version == __version__

    assert list(actor.nodes) == NAMES
    assert list(actor.flicameras) == NAMES

    node = actor.nodes["fvc"]
    assert (node.addr, node.category) == ("sdss-fvc", "fvc")
    assert node.daemon_addr == "tcp://sdss-fvc:2375"
    assert actor.get_container_name(node) == "flicamera-fvc"

    assert await node.connected()
    assert all(device.is_connected() for device in actor.flicameras.values())


async def test_start_tron(new_actor: FLISwarmActor, observatory: SimulatedObservatory):
    """The arguments of ``start()`` are passed to CLU."""

    new_actor.timed_commands.clear()
    await new_actor.start(get_keys=False, start_nubs=False)

    assert observatory.tron.get_keys is False
    assert observatory.tron.sent == []


async def test_start_nubs(new_actor: FLISwarmActor, observatory: SimulatedObservatory):
    new_actor.timed_commands.clear()
    await new_actor.start()

    assert observatory.tron.get_keys is True
    assert observatory.tron.sent == ["hub startNubs fliswarm"]


async def test_start_without_containers(
    new_actor: FLISwarmActor,
    observatory: SimulatedObservatory,
):
    """Connects only to the cameras whose container is running."""

    observatory["gfa2"].docker.add_container("flicamera-gfa2")
    await new_actor.start()

    connected = [nn for nn, dd in new_actor.flicameras.items() if dd.is_connected()]
    assert connected == ["gfa2"]


async def test_start_camera_not_available(
    new_actor: FLISwarmActor,
    observatory: SimulatedObservatory,
    monkeypatch: pytest.MonkeyPatch,
):
    messages: list[Any] = []
    monkeypatch.setattr(new_actor, "write", lambda *a, **kw: messages.append((a, kw)))

    for name in ["gfa1", "gfa2"]:
        observatory[name].docker.add_container(f"flicamera-{name}")
    observatory["gfa1"].camera.accepts_connections = False

    new_actor.timed_commands.clear()
    await new_actor.start()

    text = "gfa1: failed to connect to the flicamera device."
    assert messages == [(("w",), {"text": text})]
    assert new_actor.flicameras["gfa2"].is_connected()


async def test_start_node_off(
    new_actor: FLISwarmActor,
    observatory: SimulatedObservatory,
):
    """A node that is off does not affect the others."""

    observatory["gfa1"].is_on = False
    await new_actor.start()

    assert new_actor.nodes["gfa1"].client is None
    assert new_actor.nodes["gfa2"].client is not None
    assert "gfa1" in new_actor.flicameras


@bug("the actor does not start if a node is on but its Docker daemon is not running")
@pytest.mark.parametrize("state", ["down", "hung"])
async def test_start_docker_not_available(
    new_actor: FLISwarmActor,
    observatory: SimulatedObservatory,
    state: str,
):
    observatory["gfa1"].docker.state = state
    await new_actor.start()

    assert new_actor.nodes["gfa2"].client is not None


@at_lco
async def test_enabled_nodes(config: dict[str, Any], new_actor: FLISwarmActor):
    """Only the enabled nodes for the observatory are used."""

    new_actor.config["enabled_nodes"] = {"APO": ["gfa1"], "LCO": ["gfa2", "fvc"]}
    await new_actor.start()

    assert list(new_actor.nodes) == ["gfa2", "fvc"]


async def test_timed_status(
    new_actor: FLISwarmActor,
    observatory: SimulatedObservatory,
    monkeypatch: pytest.MonkeyPatch,
):
    """The status is output when the actor starts and every five minutes."""

    monkeypatch.setattr("clu.command.time.time", asyncio.get_running_loop().time)
    enabled: list[Any] = []

    def write(*args: Any, **kwargs: Any):
        message = kwargs.get("message") or {}
        enabled.extend([kwargs] if "enabledNodes" in {**message, **kwargs} else [])

    monkeypatch.setattr(new_actor, "write", write)

    await new_actor.start()
    await asyncio.sleep(290)
    assert len(enabled) == 1

    await asyncio.sleep(20)
    assert len(enabled) == 2

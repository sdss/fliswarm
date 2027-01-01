#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# @Author: José Sánchez-Gallego (gallegoj@uw.edu)
# @Date: 2027-01-01
# @Filename: test_node.py
# @License: BSD 3-clause (http://www.opensource.org/licenses/BSD-3-Clause)

from __future__ import annotations

from unittest.mock import MagicMock

from typing import TYPE_CHECKING, Any

import pytest

from fliswarm.node import Node

from .helpers import at_both, at_lco
from .markers import bug
from .simulation import IMAGE


if TYPE_CHECKING:
    from .simulation import SimulatedNode, SimulatedObservatory


OPTS = {"type": "nfs", "device": ":/data"}


@pytest.fixture
def remote(observatory: SimulatedObservatory) -> SimulatedNode:
    """The simulated computer to which ``node`` connects."""

    return observatory["gfa1"]


@pytest.fixture
async def node(remote: SimulatedNode):
    node = Node("gfa1", "sdss-gfa1", category="gfa")
    await node.connect()

    yield node


@pytest.fixture
def command():
    """Records the messages of a command."""

    return MagicMock()


def texts(command: MagicMock, level: str) -> list[str]:
    calls = getattr(command, level).call_args_list
    return [call.kwargs["text"] for call in calls if "text" in call.kwargs]


async def test_connect(node: Node, observatory: SimulatedObservatory):
    assert node.daemon_addr == "tcp://sdss-gfa1:2375"
    assert observatory.docker_clients == [("tcp://sdss-gfa1:2375", {"timeout": 3})]
    assert await node.connected()


async def test_connect_off(remote: SimulatedNode):
    node = Node("gfa1", "sdss-gfa1", daemon_addr="tcp://sdss-gfa1:1234")
    assert node.daemon_addr == "tcp://sdss-gfa1:1234"

    remote.is_on = False
    with pytest.raises(ConnectionError, match="Node sdss-gfa1 is not responding."):
        await node.connect()

    assert node.client is None
    assert await node.connected() is False
    assert await node.client_alive() is False
    assert await node.is_container_running("flicamera-gfa1") is False


@pytest.mark.parametrize("state", ["down", "hung"])
async def test_connect_docker_not_available(remote: SimulatedNode, state: str):
    node = Node("gfa1", "sdss-gfa1")
    remote.docker.state = state

    with pytest.raises(ConnectionError, match="Docker daemon on node sdss-gfa1"):
        await node.connect()

    assert node.client is None


async def test_connected_disabled(node: Node):
    node.enabled = False
    assert await node.connected() is False


@pytest.mark.parametrize("state", ["down", "hung"])
async def test_client_alive(node: Node, remote: SimulatedNode, state: str):
    assert await node.client_alive() is True

    remote.docker.state = state
    assert await node.client_alive() is False
    assert await node.connected() is False


async def test_client_alive_bad_reply(node: Node):
    node.client = MagicMock()
    node.client.ping.return_value = False
    assert await node.client_alive() is False


@at_both
async def test_ping(
    node: Node,
    remote: SimulatedNode,
    observatory: SimulatedObservatory,
    site: str,
):
    """The option for the timeout is different at each observatory."""

    observatory.shell.clear()

    assert await node.ping() is True
    remote.is_on = False
    assert await node.ping(timeout=5) is False

    option = {"APO": "-W", "LCO": "-w"}[site]
    assert observatory.shell == [
        f"ping -c 1 {option} 2 sdss-gfa1",
        f"ping -c 1 {option} 5 sdss-gfa1",
    ]


async def test_ping_returncode(node: Node, monkeypatch: pytest.MonkeyPatch):
    """`ping` exits before the timeout, for example because of an unknown host."""

    async def run(*_: Any, **__: Any):
        return MagicMock(returncode=2)

    monkeypatch.setattr("fliswarm.node.subprocess_run_async", run)
    assert await node.ping() is False


async def test_is_container_running(node: Node, remote: SimulatedNode):
    assert await node.is_container_running("flicamera-gfa1") is False

    container = remote.docker.add_container("flicamera-gfa1")
    assert await node.is_container_running("flicamera-gfa1") is True
    assert await node.is_container_running("flicamera-gfa2") is False

    container.status = "exited"
    assert await node.is_container_running("flicamera-gfa1") is False


async def test_create_volume(node: Node, remote: SimulatedNode, command: MagicMock):
    assert await node.get_volume("data") is False

    volume = await node.create_volume("data", opts=OPTS, command=command)

    assert volume is await node.get_volume("data")
    assert volume.attrs == {"Driver": "local", "Options": OPTS}
    command.debug.assert_called_with(volume=["gfa1", "data", True, ":/data"])

    # It is not replaced if it already exists ...
    assert await node.create_volume("data", opts=OPTS, command=command) is volume
    assert texts(command, "debug")[-1] == "gfa1: volume data already exists."

    # ... unless force=True.
    new_volume = await node.create_volume("data", opts=OPTS, force=True)
    assert new_volume is not volume
    assert remote.docker.log == [
        "create volume data",
        "remove volume data",
        "create volume data",
    ]


async def test_run_container(node: Node, remote: SimulatedNode, command: MagicMock):
    remote.docker.add_volume("home", ":/home/sdss5")
    remote.docker.add_volume("data", ":/data")

    result = await node.run_container(
        "flicamera-gfa1",
        "sdss/flicamera:latest",
        volumes=["home", "data"],
        privileged=True,
        registry="sdss-hub:5000",
        envs={"ACTOR_NAME": "gfa1"},
        ports=[19995],
        user="2005:3005",
        command=command,
    )
    assert result is True

    assert remote.docker.log == [f"pull {IMAGE}", f"run flicamera-gfa1 from {IMAGE}"]
    assert texts(command, "info") == [f"gfa1: running flicamera-gfa1 from {IMAGE}."]

    attrs = remote.docker.containers[0].attrs
    mounts = [(mm["Source"], mm["Target"], mm["Type"]) for mm in attrs.pop("mounts")]
    assert mounts == [
        ("home", "/home/sdss5", "volume"),
        ("data", "/data", "volume"),
        ("/dev/bus/usb", "/dev/bus/usb", "bind"),
    ]
    assert attrs == {
        "tty": False,
        "detach": True,
        "remove": True,
        "environment": {"ACTOR_NAME": "gfa1"},
        "privileged": True,
        "mem_limit": "6G",
        "cpu_period": 10000,
        "cpu_quota": 35000,
        "stdin_open": False,
        "stdout": False,
        "network": "host",
        "devices": ["/dev/bus/usb:/dev/bus/usb"],
        "user": "2005:3005",
        "ports": None,
        "volumes": ["home", "data"],
    }


@pytest.mark.parametrize(
    ("ports", "expected"),
    [
        ([19995], {"19995/tcp": ("0.0.0.0", 19995)}),
        ({"2222/tcp": ("0.0.0.0", 3333)}, {"2222/tcp": ("0.0.0.0", 3333)}),
    ],
)
async def test_run_container_bridge(
    node: Node,
    remote: SimulatedNode,
    ports: Any,
    expected: dict[str, Any],
):
    """Without a registry, and with a network that needs the ports."""

    await node.run_container("test", "image:1.0", network="bridge", ports=ports)

    container = remote.docker.containers[0]
    assert container.image == "image:1.0"
    assert container.attrs["ports"] == expected
    assert container.attrs["user"] is None


async def test_run_container_already_running(
    node: Node,
    remote: SimulatedNode,
    command: MagicMock,
):
    container = remote.docker.add_container("flicamera-gfa1")

    image = "sdss/flicamera:latest"
    assert await node.run_container("flicamera-gfa1", image, command=command) is True
    assert remote.docker.containers == [container]
    assert texts(command, "debug") == ["gfa1: container already running."]

    await node.run_container("flicamera-gfa1", image, force=True)
    assert len(remote.docker.containers) == 1
    assert remote.docker.containers != [container]


@pytest.mark.parametrize("status", ["running", "exited"])
async def test_stop_container(node: Node, remote: SimulatedNode, status: str):
    """Removes the containers with that name, and keeps the others."""

    remote.docker.add_container("flicamera-gfa1").status = status
    other = remote.docker.add_container("other", image="other:latest")

    await node.stop_container("flicamera-gfa1", "sdss/flicamera:latest", force=True)
    assert remote.docker.containers == [other]


async def test_stop_container_ancestor(
    node: Node,
    remote: SimulatedNode,
    command: MagicMock,
):
    """With ``force=True``, removes any container that uses the same image."""

    image = "sdss/flicamera:latest"
    container = remote.docker.add_container("old-name", image=image)

    await node.stop_container("flicamera-gfa1", image, command=command)
    assert remote.docker.containers == [container]

    await node.stop_container("flicamera-gfa1", image, force=True, command=command)
    assert remote.docker.containers == []
    assert texts(command, "warning") == [
        f"gfa1: removing container (old-name, {container.short_id}) "
        "that uses image sdss/flicamera."
    ]


@bug("containers of the same image are not removed if the image is from a registry")
async def test_run_container_ancestor_registry(node: Node, remote: SimulatedNode):
    """Another container with the image would keep the camera in use."""

    remote.docker.add_container("old-name", image=IMAGE)

    await node.run_container(
        "flicamera-gfa1",
        "sdss/flicamera:latest",
        registry="sdss-hub:5000",
        force=True,
    )

    names = [container.name for container in remote.docker.containers]
    assert names == ["flicamera-gfa1"]


@bug("removing a container that is running is not reported")
async def test_stop_container_running(
    node: Node,
    remote: SimulatedNode,
    command: MagicMock,
):
    remote.docker.add_container("flicamera-gfa1")
    await node.stop_container("flicamera-gfa1", "image:latest", command=command)

    message = "gfa1: removing running container flicamera-gfa1."
    assert texts(command, "warning") == [message]
    command.debug.assert_called_once_with(container=["gfa1", "NA"])


@bug("the containers are removed in the event loop, which blocks the actor")
async def test_docker_does_not_block(node: Node, remote: SimulatedNode):
    remote.docker.add_container("flicamera-gfa1")
    remote.docker.add_container("old-name", image="image:latest")

    await node.stop_container("flicamera-gfa1", "image:latest", force=True)
    assert remote.docker.containers == []
    assert remote.docker.blocking == []


@at_lco
async def test_daemon_addr_lco(node: Node):
    assert await node.connected()

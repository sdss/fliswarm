#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# @Author: José Sánchez-Gallego (gallegoj@uw.edu)
# @Date: 2027-01-01
# @Filename: test_device.py
# @License: BSD 3-clause (http://www.opensource.org/licenses/BSD-3-Clause)

from __future__ import annotations

import asyncio

from typing import TYPE_CHECKING, Any

import pytest

from clu import Command, CommandStatus

from .helpers import get, get_codes


if TYPE_CHECKING:
    from fliswarm.device import FlicameraDevice

    from .simulation import MockedActor, SimulatedCamera, SimulatedObservatory


@pytest.fixture
def device(actor: MockedActor) -> FlicameraDevice:
    return actor.flicameras["gfa1"]


@pytest.fixture
def camera(observatory: SimulatedObservatory, device: FlicameraDevice):
    """The simulated camera to which ``device`` is connected."""

    return observatory["gfa1"].camera


@pytest.fixture
def parent(actor: MockedActor) -> Command:
    command = Command("talk", actor=actor, command_id=5)
    command.set_status(CommandStatus.RUNNING)
    actor.mock_replies.clear()

    return command


async def test_send_message(
    device: FlicameraDevice,
    camera: SimulatedCamera,
    parent: Command,
    actor: MockedActor,
):
    camera.replies["status"] = [
        (">", {"text": "started"}),
        ("d", {"temperature": -10.5}),
        ("i", {"status": ["a", 1, True]}),
        ("w", {"text": "careful"}),
        ("e", {"error": "an error"}),
        (":", {"text": "done"}),
    ]

    command = device.send_message(parent, "status")
    assert device.running_commands == {1: command}

    await command
    assert command.status.did_succeed
    assert camera.received == ["status"]

    # The name of the camera is added and the codes that could finish or fail the
    # parent are changed.
    replies = [
        (reply.flag, reply.command_id, dict(reply)) for reply in actor.mock_replies
    ]
    assert replies == [
        ("d", 5, {"text": "gfa1,started"}),
        ("d", 5, {"temperature": "gfa1,-10.5"}),
        ("i", 5, {"status": "gfa1,a,1,T"}),
        ("w", 5, {"text": "gfa1,careful"}),
        ("w", 5, {"error": 'gfa1,"an error"'}),
        ("i", 5, {"text": "gfa1,done"}),
    ]
    assert not parent.status.is_done

    # The ID can be used again.
    assert device.running_commands == {}
    assert device.send_message(parent, "status").command_id == 1


async def test_send_message_fails(
    device: FlicameraDevice,
    camera: SimulatedCamera,
    parent: Command,
    actor: MockedActor,
):
    camera.replies["expose"] = [(">", {}), ("f", {"error": "No camera"})]

    command = await device.send_message(parent, "expose 1")
    assert command.status.did_fail
    assert get_codes(actor, "error") == ["w"]
    assert device.running_commands == {}


async def test_send_message_concurrent(
    device: FlicameraDevice,
    camera: SimulatedCamera,
    parent: Command,
):
    """Each reply is assigned to its command."""

    camera.replies["expose"] = [(">", {})]

    expose = device.send_message(parent, "expose 1")
    status = device.send_message(parent, "status")
    assert (expose.command_id, status.command_id) == (1, 2)

    await status
    assert not expose.status.is_done
    assert device.running_commands == {1: expose}

    camera.send(":", {}, command_id=1)
    await expose
    assert expose.status.did_succeed


async def test_send_message_command_id(
    device: FlicameraDevice,
    parent: Command,
):
    command = device.send_message(parent, "status", command_id=100)
    assert device.running_commands == {100: command}


async def test_send_message_not_connected(device: FlicameraDevice, parent: Command):
    await device.stop()
    assert device.is_connected() is False

    with pytest.raises(OSError, match="Device is not connected"):
        device.send_message(parent, "status")


async def test_help(
    device: FlicameraDevice,
    camera: SimulatedCamera,
    parent: Command,
    actor: MockedActor,
):
    """Each line of the help is output separately, after the name of the camera."""

    camera.replies["help"] = [(":", {"help": ["Usage", "expose"]})]
    await device.send_message(parent, "help")

    assert get(actor, "help") == ["gfa1", "Usage", "expose"]


async def test_broadcast(
    device: FlicameraDevice,
    camera: SimulatedCamera,
    actor: MockedActor,
):
    """Messages that are not a reply to a command are sent to all the users."""

    camera.send("i", {"temperature": 1})
    camera.send("i", {})
    await asyncio.sleep(1)

    assert len(actor.mock_replies) == 1
    reply = actor.mock_replies[0]
    assert (reply.user_id, reply.command_id, reply.flag) == (0, 0, "i")
    assert reply["temperature"] == "gfa1,1"


@pytest.mark.parametrize("message", [{"data": {"a": 1}}, {"header": {}, "data": {}}])
async def test_message_without_header(
    device: FlicameraDevice,
    camera: SimulatedCamera,
    actor: MockedActor,
    message: dict[str, Any],
):
    camera.send_raw(message)
    await asyncio.sleep(1)

    assert len(actor.mock_replies) == 0


async def test_message_without_actor(device: FlicameraDevice, actor: MockedActor):
    device.fliswarm_actor = None  # ty: ignore[invalid-assignment]  # Checked by the code.
    await device.process_message("this is not even JSON")

    assert len(actor.mock_replies) == 0


async def test_restart(device: FlicameraDevice, camera: SimulatedCamera):
    await device.restart()

    assert device.is_connected()
    assert camera.n_connections == 2
    assert len(camera.connections) == 1


async def test_restart_connection_reset(
    device: FlicameraDevice,
    camera: SimulatedCamera,
    monkeypatch: pytest.MonkeyPatch,
):
    async def wait_closed():
        raise ConnectionResetError()

    monkeypatch.setattr(camera.connections[0], "wait_closed", wait_closed)

    await device.restart()
    assert device.is_connected()


async def test_restart_retries(device: FlicameraDevice, camera: SimulatedCamera):
    """Tries three times, every three seconds."""

    loop = asyncio.get_running_loop()
    camera.accepts_connections = False
    loop.call_later(5, setattr, camera, "accepts_connections", True)

    start = loop.time()
    await device.restart()

    assert device.is_connected()
    assert loop.time() - start == pytest.approx(6, abs=0.1)


async def test_restart_fails(device: FlicameraDevice, camera: SimulatedCamera):
    camera.accepts_connections = False

    with pytest.raises(ConnectionRefusedError):
        await device.restart()

    assert device.is_connected() is False


async def test_camera_disconnects(device: FlicameraDevice, camera: SimulatedCamera):
    camera.disconnect()
    await asyncio.sleep(1)

    assert device.is_connected() is False

    await device.restart()
    assert device.is_connected()


@pytest.mark.parametrize("method", ["stop", "restart"])
async def test_stop_running_commands(
    device: FlicameraDevice,
    camera: SimulatedCamera,
    parent: Command,
    actor: MockedActor,
    method: str,
):
    """The commands that are running fail when the connection is closed."""

    camera.replies["expose"] = [(">", {})]
    command = device.send_message(parent, "expose 1")
    await asyncio.sleep(1)

    await getattr(device, method)()
    await asyncio.wait_for(command, 1)

    assert command.status.did_fail
    assert not parent.status.is_done
    assert device.running_commands == {}
    assert get(actor, "error") == ['gfa1,"The camera disconnected before replying."']

    # The new connection works and the ID can be used again.
    if method == "restart":
        command = await device.send_message(parent, "status")
        assert command.status.did_succeed
        assert command.command_id == 1


async def test_listener_error(
    device: FlicameraDevice,
    camera: SimulatedCamera,
    parent: Command,
):
    """The connection fails, for example because the node was powered off."""

    camera.replies["expose"] = [(">", {})]
    command = device.send_message(parent, "expose 1")

    camera.connections[0].reader.set_exception(ConnectionResetError())
    await asyncio.wait_for(command, 1)

    assert command.status.did_fail
    assert device.is_connected() is False

    await device.restart()
    assert device.is_connected()


async def test_old_connection_ends(
    device: FlicameraDevice,
    camera: SimulatedCamera,
    parent: Command,
    monkeypatch: pytest.MonkeyPatch,
):
    """The end of a previous connection does not affect the commands in the new one."""

    async def wait_closed():
        raise ConnectionResetError()

    # Because of the error the listener is not cancelled.
    old = camera.connections[0]
    monkeypatch.setattr(old, "wait_closed", wait_closed)
    await device.restart()

    camera.replies["expose"] = [(">", {})]
    command = device.send_message(parent, "expose 1")

    old.reader.feed_eof()
    await asyncio.sleep(1)

    assert device.is_connected()
    assert device.running_commands == {1: command}

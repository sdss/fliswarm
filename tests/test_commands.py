#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# @Author: José Sánchez-Gallego (gallegoj@uw.edu)
# @Date: 2027-01-01
# @Filename: test_commands.py
# @License: BSD 3-clause (http://www.opensource.org/licenses/BSD-3-Clause)

from __future__ import annotations

import asyncio
import random

from typing import TYPE_CHECKING, Any

import pytest

from clu.testing import setup_test_actor

from .helpers import at_both, at_lco, get, get_codes, send
from .simulation import IMAGE


if TYPE_CHECKING:
    import pathlib

    from .simulation import MockedActor, SimulatedObservatory


NAMES = ["gfa1", "gfa2", "gfa3", "gfa4", "gfa5", "gfa6", "fvc"]
GFAS = NAMES[:-1]


@pytest.fixture
async def only_gfa1(actor: MockedActor):
    """Disables all the nodes except one, to have fewer replies."""

    for name, node in actor.nodes.items():
        node.enabled = name == "gfa1"


# status


async def test_status(
    actor: MockedActor,
    observatory: SimulatedObservatory,
    only_gfa1: None,
):
    command = await send(actor, "status")
    assert command.status.did_succeed

    container = observatory["gfa1"].docker.containers[0]
    replies = [(reply.flag, dict(reply)) for reply in actor.mock_replies]
    assert replies == [
        (">", {}),
        ("i", {"enabledNodes": "gfa1"}),
        ("i", {"node": "gfa1,sdss-gfa1,tcp://sdss-gfa1:2375,T,T"}),
        ("d", {"container": f"gfa1,{container.short_id}"}),
        ("d", {"volume": "gfa1,home,T,:/home/sdss5"}),
        ("d", {"volume": "gfa1,data,T,:/data"}),
        (":", {}),
    ]
    assert observatory.shell == ["ping -c 1 -W 0.6 sdss-gfa1"]


async def test_status_all(actor: MockedActor):
    await send(actor, "status")

    assert get(actor, "enabledNodes") == [",".join(NAMES)]
    assert [value.split(",")[0] for value in get(actor, "node")] == NAMES


async def test_status_node_off(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    """A node that is off does not affect the others."""

    observatory["gfa1"].is_on = False
    command = await send(actor, "status")
    assert command.status.did_succeed

    assert get(actor, "text") == ['"Node sdss-gfa1 is not pinging back."']
    nodes = get(actor, "node")
    assert nodes[0] == "gfa1,sdss-gfa1,tcp://sdss-gfa1:2375,F,F"
    assert all(node.endswith("T,T") for node in nodes[1:])

    # It recovers without having to reconnect.
    observatory["gfa1"].is_on = True
    actor.mock_replies.clear()
    await send(actor, "status")
    assert get(actor, "node")[0].endswith("T,T")


@pytest.mark.parametrize("state", ["down", "hung"])
async def test_status_docker_not_available(
    actor: MockedActor,
    observatory: SimulatedObservatory,
    only_gfa1: None,
    state: str,
):
    observatory["gfa1"].docker.state = state
    await send(actor, "status")

    assert get(actor, "text") == ['"Docker client on node sdss-gfa1 is not connected."']
    assert get(actor, "node") == ["gfa1,sdss-gfa1,tcp://sdss-gfa1:2375,T,F"]


async def test_status_no_client(actor: MockedActor, only_gfa1: None):
    """The computer is on, but it was off when the actor started."""

    actor.nodes["gfa1"].client = None
    await send(actor, "status")

    assert get(actor, "text") == ['"Docker client on node sdss-gfa1 is not connected."']
    assert get(actor, "node") == ["gfa1,sdss-gfa1,tcp://sdss-gfa1:2375,T,F"]


async def test_status_no_client_off(
    actor: MockedActor,
    observatory: SimulatedObservatory,
    only_gfa1: None,
):
    actor.nodes["gfa1"].client = None
    observatory["gfa1"].is_on = False
    command = await send(actor, "status")

    assert command.status.did_succeed
    assert get(actor, "text") == ['"Node sdss-gfa1 is not pinging back."']
    assert get(actor, "node") == ["gfa1,sdss-gfa1,tcp://sdss-gfa1:2375,F,F"]


@at_lco
async def test_status_ping_lco(
    actor: MockedActor,
    observatory: SimulatedObservatory,
    only_gfa1: None,
):
    """The timeout is 0.6 seconds, but `ping` may only accept integers at LCO."""

    await send(actor, "status")
    assert observatory.shell == ["ping -c 1 -w 1 sdss-gfa1"]

    observatory["gfa1"].is_on = False
    loop = asyncio.get_running_loop()
    start = loop.time()
    await send(actor, "status")
    assert loop.time() - start == pytest.approx(0.6, abs=0.1)


@pytest.mark.parametrize(
    ("n_containers", "text"),
    [
        (0, '"No containers running on sdss-gfa1."'),
        (
            2,
            '"Multiple containers with image sdss-hub:5000/sdss/flicamera '
            'running on node sdss-gfa1."',
        ),
    ],
)
async def test_status_containers(
    actor: MockedActor,
    observatory: SimulatedObservatory,
    only_gfa1: None,
    n_containers: int,
    text: str,
):
    docker = observatory["gfa1"].docker
    docker.containers = []
    for ii in range(n_containers):
        docker.add_container(f"container{ii}")

    await send(actor, "status")
    assert get(actor, "container") == ["gfa1,NA"]
    assert get(actor, "text") == [text]


async def test_status_without_registry(actor: MockedActor, only_gfa1: None):
    """Without a registry the image is from the Docker Hub."""

    actor.config["registry"] = None
    await send(actor, "status")

    assert get(actor, "container") == ["gfa1,NA"]


async def test_status_no_volumes(
    actor: MockedActor,
    observatory: SimulatedObservatory,
    only_gfa1: None,
):
    observatory["gfa1"].docker.volumes = []
    await send(actor, "status")

    assert get(actor, "volume") == ["gfa1,home,F,NA", "gfa1,data,F,NA"]


# enable and disable


async def test_disable_enable(actor: MockedActor):
    command = await send(actor, "disable gfa1 fvc")
    assert command.status.did_succeed
    assert [n.name for n in actor.nodes.values() if not n.enabled] == ["gfa1", "fvc"]

    await send(actor, "disable --all")
    assert not any(node.enabled for node in actor.nodes.values())

    await send(actor, "enable gfa1")
    assert [n.name for n in actor.nodes.values() if n.enabled] == ["gfa1"]

    await send(actor, "enable --all")
    assert all(node.enabled for node in actor.nodes.values())


async def test_enable_disable_bad_name(actor: MockedActor):
    """Unknown nodes do not fail the command, and do not prevent the others."""

    command = await send(actor, "disable bad gfa1")
    assert command.status.did_succeed
    assert get(actor, "text") == ['"Cannot find node bad."']
    assert actor.nodes["gfa1"].enabled is False

    actor.mock_replies.clear()
    command = await send(actor, "enable bad gfa1")
    assert command.status.did_succeed
    assert get(actor, "text") == ['"Node does not exist."']
    assert actor.nodes["gfa1"].enabled is True


@at_lco
async def test_enable_new_node(actor: MockedActor):
    """Nodes that are not in ``enabled_nodes`` can be enabled."""

    actor.nodes.pop("fvc")
    actor.flicameras.pop("fvc")

    command = await send(actor, "enable fvc")
    assert command.status.did_succeed

    node = actor.nodes["fvc"]
    assert node.enabled
    assert (node.addr, node.category) == ("sdss-fvc", "fvc")
    assert node.daemon_addr == "tcp://sdss-fvc:2375"


async def test_use_new_node(actor: MockedActor):
    """A node that was not in ``enabled_nodes`` can be used after enabling it."""

    del actor.nodes["fvc"], actor.flicameras["fvc"]
    await send(actor, "enable fvc")

    # It is not connected until the first reconnect.
    command = await send(actor, "talk -n fvc status")
    assert command.status.did_fail
    assert get(actor, "text") == ['"Failed connecting to fvc."']

    command = await send(actor, "reconnect -n fvc")
    assert command.status.did_succeed

    command = await send(actor, "talk -n fvc status")
    assert command.status.did_succeed


# reconnect


@at_both
async def test_reconnect(
    actor: MockedActor,
    observatory: SimulatedObservatory,
    site: str,
):
    command = await send(actor, "reconnect -c fvc")
    assert command.status.did_succeed

    docker = observatory["fvc"].docker
    assert docker.log == [
        "remove container flicamera-fvc",
        f"pull {IMAGE}",
        f"run flicamera-fvc from {IMAGE}",
    ]

    attrs = docker.containers[0].attrs
    assert attrs["environment"] == {"ACTOR_NAME": "fvc", "OBSERVATORY": site}
    assert attrs["privileged"] is True
    assert attrs["volumes"] == ["home", "data"]
    assert attrs["network"] == "host"
    assert attrs["user"] == {"APO": "2005:3005", "LCO": None}[site]

    assert observatory["fvc"].camera.n_connections == 2
    assert actor.flicameras["fvc"].is_connected()
    assert get(actor, "text")[-1] == '"fvc: reconnected to device on port 19995."'

    # The others do not change.
    assert observatory["gfa1"].docker.log == []
    assert observatory["gfa1"].camera.n_connections == 1


async def test_reconnect_uid(actor: MockedActor, observatory: SimulatedObservatory):
    """The GID is optional."""

    del actor.config["nodes"]["APO"]["gfa1"]["docker-gid"]
    await send(actor, "reconnect -n gfa1")

    assert observatory["gfa1"].docker.containers[0].attrs["user"] == "2005"


async def test_reconnect_force(actor: MockedActor, observatory: SimulatedObservatory):
    """With ``--force`` the volumes are created again, without the container."""

    await send(actor, "reconnect --names gfa1,gfa2 --force")

    for name in ["gfa1", "gfa2"]:
        assert observatory[name].docker.log == [
            f"remove container flicamera-{name}",
            "remove volume home",
            "create volume home",
            "remove volume data",
            "create volume data",
            f"pull {IMAGE}",
            f"run flicamera-{name} from {IMAGE}",
        ]

    data = observatory["gfa1"].docker.volumes[1]
    assert data.attrs["Options"] == actor.config["volumes"]["data"]["opts"]
    assert observatory["gfa3"].docker.log == []


async def test_reconnect_all(actor: MockedActor, observatory: SimulatedObservatory):
    """Without options it applies to all the enabled nodes."""

    actor.nodes["gfa3"].enabled = False
    await send(actor, "reconnect")

    changed = [name for name in NAMES if observatory[name].docker.log]
    assert changed == [name for name in NAMES if name != "gfa3"]


async def test_reconnect_slow(actor: MockedActor, observatory: SimulatedObservatory):
    """Removing the containers is slow, but it is done at the same time in all nodes.

    If it blocked the event loop the ping to the other nodes would time out, and they
    would be reported as not responding.

    """

    for name in NAMES:
        observatory[name].docker.removal_time = 10

    loop = asyncio.get_running_loop()
    start = loop.time()
    command = await send(actor, "reconnect --force")

    assert command.status.did_succeed
    assert all(device.is_connected() for device in actor.flicameras.values())
    assert loop.time() - start == pytest.approx(15, abs=1)


async def test_reconnect_docker_timeout(
    new_actor: Any,
    observatory: SimulatedObservatory,
):
    """The timeout is in the configuration file and affects only the slow node."""

    new_actor.config["docker_timeout"] = 20
    new_actor.timed_commands.clear()
    for name in ["gfa1", "gfa2"]:
        observatory[name].docker.add_container(f"flicamera-{name}")
    await new_actor.start()

    observatory["gfa1"].docker.removal_time = 21
    observatory["gfa2"].docker.removal_time = 19

    actor: MockedActor = await setup_test_actor(new_actor)
    command = await send(actor, "reconnect -n gfa1,gfa2")

    assert command.status.did_fail
    assert get(actor, "error")[0] == '"gfa1: failed to reconnect: Read timed out."'
    assert actor.flicameras["gfa2"].is_connected()


async def test_reconnect_recovers(
    new_actor: Any,
    observatory: SimulatedObservatory,
):
    """Connects to a node that was off when the actor started."""

    observatory["gfa1"].is_on = False
    new_actor.timed_commands.clear()
    await new_actor.start()
    observatory["gfa1"].is_on = True

    actor: MockedActor = await setup_test_actor(new_actor)
    command = await send(actor, "reconnect -n gfa1")

    assert command.status.did_succeed
    assert actor.flicameras["gfa1"].is_connected()
    assert len(observatory["gfa1"].docker.containers) == 1


async def test_reconnect_node_off(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    observatory["gfa1"].is_on = False
    command = await send(actor, "reconnect -n gfa1")

    assert command.status.did_fail
    assert get(actor, "text") == [
        '"Node gfa1 is not pinging back or the Docker daemon is not running. '
        'Try rebooting the computer."'
    ]
    assert get(actor, "error") == ['"Failed to reconnect one or more nodes."']


async def test_reconnect_ping_fails_later(
    actor: MockedActor,
    monkeypatch: pytest.MonkeyPatch,
):
    async def connected():
        return False

    monkeypatch.setattr(actor.nodes["gfa1"], "connected", connected)
    command = await send(actor, "reconnect -n gfa1")

    assert command.status.did_fail
    assert get(actor, "error") == ['"Failed to reconnect one or more nodes."']


async def test_reconnect_docker_not_available(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    observatory["gfa1"].docker.state = "down"
    command = await send(actor, "reconnect -n gfa1")

    assert command.status.did_fail
    assert "the Docker daemon is not running" in get(actor, "text")[0]


async def test_reconnect_one_fails(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    observatory["gfa1"].is_on = False
    command = await send(actor, "reconnect")
    assert command.status.did_fail

    disconnected = [nn for nn, dd in actor.flicameras.items() if not dd.is_connected()]
    assert disconnected == ["gfa1"]


async def test_reconnect_container_crashes(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    """It is reported and the command fails, but the others reconnect."""

    observatory["gfa1"].docker.containers_crash = True
    command = await send(actor, "reconnect -n gfa1,gfa2")

    assert command.status.did_fail
    assert get(actor, "error") == [
        '"gfa1: container is not running"',
        '"Failed to reconnect one or more nodes."',
    ]
    assert actor.flicameras["gfa1"].is_connected() is False
    assert actor.flicameras["gfa2"].is_connected()


async def test_reconnect_camera_not_available(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    # Two of them since the order of the nodes is not defined.
    for name in ["gfa1", "gfa2"]:
        observatory[name].camera.accepts_connections = False
    command = await send(actor, "reconnect")
    assert command.status.did_fail

    text = "failed to connect to device: Connection refused."
    for name in ["gfa1", "gfa2"]:
        assert f'"{name}: {text}"' in get(actor, "text")

    disconnected = [nn for nn, dd in actor.flicameras.items() if not dd.is_connected()]
    assert disconnected == ["gfa1", "gfa2"]


async def test_reconnect_docker_error(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    """An unexpected error in a node does not affect the others."""

    observatory["gfa1"].docker.add_container("other", volumes=["data"], image="other")
    command = await send(actor, "reconnect --force")

    assert command.status.did_fail
    assert get(actor, "error") == [
        '"gfa1: failed to reconnect: Volume data is in use."',
        '"Failed to reconnect one or more nodes."',
    ]

    disconnected = [nn for nn, dd in actor.flicameras.items() if not dd.is_connected()]
    assert disconnected == ["gfa1"]


async def test_reconnect_not_connected(
    actor: MockedActor,
    monkeypatch: pytest.MonkeyPatch,
):
    async def restart():
        pass

    monkeypatch.setattr(actor.flicameras["gfa1"], "restart", restart)
    command = await send(actor, "reconnect -n gfa1")

    assert command.status.did_fail
    assert get(actor, "text")[-1] == '"gfa1: failed to connect to device."'


@pytest.mark.parametrize("options", ["-n bad", "-c bad", "-n gfa1"])
async def test_reconnect_no_nodes(
    actor: MockedActor,
    observatory: SimulatedObservatory,
    options: str,
):
    """The command fails if the name is wrong or the node is disabled."""

    actor.nodes["gfa1"].enabled = False
    command = await send(actor, f"reconnect {options}")

    assert command.status.did_fail
    assert get(actor, "error") == ['"No enabled nodes match the selection."']
    assert all(observatory[name].docker.log == [] for name in NAMES)


# reboot


async def test_reboot_commands(actor: MockedActor, observatory: SimulatedObservatory):
    """Checks the commands. See below for the result."""

    client = actor.nodes["gfa1"].client
    assert client

    actor.invoke_mock_command("reboot -n gfa1")
    await asyncio.sleep(60)

    assert observatory.shell[0] == "ssh sdss@sdss-gfa1 sudo reboot"
    assert len([cmd for cmd in observatory.shell if "ssh" in cmd]) == 1
    assert getattr(client, "n_closed") == 1

    # Outputs the status after some time.
    assert get(actor, "enabledNodes") == [",".join(NAMES)]


async def test_reboot_all(actor: MockedActor, observatory: SimulatedObservatory):
    """Without options it applies to all the enabled nodes."""

    actor.nodes["fvc"].enabled = False
    actor.invoke_mock_command("reboot")
    await asyncio.sleep(60)

    hosts = {cmd.split()[1] for cmd in observatory.shell if "ssh" in cmd}
    assert hosts == {f"sdss@sdss-{name}" for name in GFAS}


async def test_reboot_connection_closed(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    """Normally the node closes the connection while rebooting."""

    observatory["gfa1"].ssh_returncode = 255
    actor.invoke_mock_command("reboot -n gfa1")
    await asyncio.sleep(60)

    assert get(actor, "text") == ['"Restarting sdss-gfa1."']
    assert get(actor, "error") == []


async def test_reboot_fails(actor: MockedActor, observatory: SimulatedObservatory):
    observatory["gfa1"].ssh_returncode = 1
    actor.invoke_mock_command("reboot -n gfa1")
    await asyncio.sleep(60)

    assert get(actor, "error") == ['"Failed rebooting sdss-gfa1."']


async def test_reboot_succeeds(actor: MockedActor, observatory: SimulatedObservatory):
    observatory["gfa1"].ssh_returncode = 0
    actor.invoke_mock_command("reboot -n gfa1")
    await asyncio.sleep(60)

    assert get(actor, "error") == []
    assert get(actor, "text") == ['"Restarting sdss-gfa1."']


@pytest.mark.parametrize("options", ["", "--hard"])
async def test_reboot_finishes(actor: MockedActor, options: str):
    command = await send(actor, f"reboot -n gfa1 {options}")
    assert command.status.did_succeed


async def test_reboot_command(actor: MockedActor, observatory: SimulatedObservatory):
    actor.config["reboot_command"] = "sudo shutdown -r now"
    actor.invoke_mock_command("reboot -n gfa1")
    await asyncio.sleep(60)

    assert observatory.shell[0] == "ssh sdss@sdss-gfa1 sudo shutdown -r now"


async def test_reboot_hard(actor: MockedActor, observatory: SimulatedObservatory):
    """Sends the commands in the configuration file to the actor for the power."""

    actor.config["power"] = {
        "actor": "power",
        "command": {"poweron": "on", "poweroff": "off"},
    }
    nodes = actor.config["nodes"]["APO"]
    nodes["gfa1"]["power"] = {"device": "computer1"}
    nodes["gfa2"]["power"] = {"actor": "other"}

    actor.nodes["gfa2"].client = None
    actor.invoke_mock_command("reboot --hard -n gfa1,gfa2")

    await asyncio.sleep(1)
    off = {"power off computer1", "other off gfa2"}
    assert set(observatory.tron.sent) == off

    await asyncio.sleep(60)
    on = {"power on computer1", "other on gfa2"}
    assert set(observatory.tron.sent[2:]) == on

    assert get(actor, "text")[:2] == [
        '"Powering off computers."',
        '"Powering on computers."',
    ]
    assert observatory.shell[0].startswith("ping")


@at_both
@pytest.mark.parametrize("name", NAMES)
async def test_reboot_hard_jaeger(
    actor: MockedActor,
    observatory: SimulatedObservatory,
    name: str,
):
    """Switches the computers. ``GFA<n>`` and ``FVC`` are the cameras in ``jaeger``."""

    command = await send(actor, f"reboot --hard -n {name}")
    assert command.status.did_succeed

    if name == "fvc":
        expected = ["jaeger fvc nuc off", "jaeger fvc nuc on"]
    else:
        nuc = name.replace("gfa", "nuc")
        expected = [f"jaeger power off {nuc}", f"jaeger power on {nuc}"]

    assert observatory.tron.sent == expected


async def test_reboot_hard_no_device(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    """Without a device ``jaeger power off`` would power off the whole FPS."""

    actor.config["nodes"]["APO"]["gfa2"]["power"]["device"] = None
    command = await send(actor, "reboot --hard -n gfa1,gfa2")

    assert command.status.did_fail
    assert get(actor, "error") == ['"gfa2: the power device is not defined."']
    assert observatory.tron.sent == []


async def test_reboot_hard_default_device(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    """By default the device is the name of the node."""

    del actor.config["nodes"]["APO"]["gfa1"]["power"]
    await send(actor, "reboot --hard -n gfa1")

    assert observatory.tron.sent == ["jaeger power off gfa1", "jaeger power on gfa1"]


async def test_reboot_hard_fails(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    """Powers on all the nodes, even if one failed, and only then fails."""

    observatory.tron.fail = ["jaeger power off nuc1"]
    command = await send(actor, "reboot --hard -n gfa1,gfa2")

    assert command.status.did_fail
    assert set(observatory.tron.sent[:2]) == {
        "jaeger power off nuc1",
        "jaeger power off nuc2",
    }
    assert set(observatory.tron.sent[2:]) == {
        "jaeger power on nuc1",
        "jaeger power on nuc2",
    }

    errors = get(actor, "error")
    assert errors[0] == '"Failed powering off gfa1."'
    assert errors[1].startswith('"Failed commanding power cycling.')
    assert len(errors) == 2


async def test_reboot_hard_power_on_fails(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    observatory.tron.fail = ["jaeger power on"]
    command = await send(actor, "reboot --hard -n gfa1")

    assert command.status.did_fail
    assert get(actor, "error")[0] == '"Failed powering on gfa1."'


# talk


async def test_talk(actor: MockedActor, observatory: SimulatedObservatory):
    command = await send(actor, "talk -n gfa1,gfa2 status --now -10")
    assert command.status.did_succeed

    for name in NAMES:
        expected = ["status --now -10"] if name in ["gfa1", "gfa2"] else []
        assert observatory[name].camera.received == expected


@at_both
async def test_talk_expose_fvc(actor: MockedActor, observatory: SimulatedObservatory):
    """This is how `jaeger` takes images. It needs the last value of ``filename``."""

    path = "/data/fcam/61000/fimg-fvc1n-0001.fits"
    data = {"filename": {"camera": "fvc", "filename": path}}
    observatory["fvc"].camera.replies["expose"] = [(">", {}), ("i", data), (":", {})]

    command = await send(actor, "talk -c fvc expose --stack 2 1.5")
    assert command.status.did_succeed
    assert observatory["fvc"].camera.received == ["expose --stack 2 1.5"]

    assert get(actor, "filename") == [f"fvc,fvc,{path}"]
    assert get(actor, "filename_bundle") == [path]


async def test_talk_expose_gfas(actor: MockedActor, observatory: SimulatedObservatory):
    """This is how `cherno` takes images. It needs ``filename_bundle``."""

    for name in GFAS:
        data = {"filename": {"camera": name, "filename": f"/data/{name}.fits"}}
        observatory[name].camera.replies["expose"] = [("i", data), (":", {})]

    await send(actor, f"talk -n {','.join(GFAS)} -- expose -n 1 15")

    assert observatory["gfa1"].camera.received == ["expose -n 1 15"]
    assert observatory["fvc"].camera.received == []

    (bundle,) = get(actor, "filename_bundle")
    assert sorted(bundle.split(",")) == [f"/data/{name}.fits" for name in GFAS]


async def test_talk_waits(actor: MockedActor, observatory: SimulatedObservatory):
    """The command finishes when all the cameras are done."""

    observatory["gfa1"].camera.replies["expose"] = [(">", {})]
    command = actor.invoke_mock_command("talk -n gfa1,gfa2 expose 100")

    await asyncio.sleep(100)
    assert not command.status.is_done

    observatory["gfa1"].camera.send(":", {}, command_id=1)
    await asyncio.sleep(1)
    assert command.status.did_succeed


async def test_talk_camera_fails(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    """If only some cameras fail `cherno` must continue guiding with the others."""

    replies = [(">", {}), ("f", {"error": "Exposure failed"})]
    for name in GFAS[:-1]:
        observatory[name].camera.replies["expose"] = replies
    data = {"filename": {"camera": "gfa6", "filename": "/data/gfa6.fits"}}
    observatory["gfa6"].camera.replies["expose"] = [("i", data), (":", {})]

    command = await send(actor, "talk -c gfa expose 1")
    assert command.status.did_succeed

    errors = [f'{name},"Exposure failed"' for name in GFAS[:-1]]
    assert sorted(get(actor, "error")) == errors
    assert set(get_codes(actor, "error")) == {"w"}
    assert get(actor, "filename_bundle") == ["/data/gfa6.fits"]


@pytest.mark.parametrize("names", ["fvc", "gfa1,gfa2"])
async def test_talk_all_fail(
    actor: MockedActor,
    observatory: SimulatedObservatory,
    names: str,
):
    """`jaeger` must know that the FVC exposure failed."""

    replies = [(">", {}), ("f", {"error": "Exposure failed"})]
    for name in names.split(","):
        observatory[name].camera.replies["expose"] = replies

    command = await send(actor, f"talk -n {names} expose 1")

    assert command.status.did_fail
    assert get(actor, "error")[-1] == '"The command did not succeed in any camera."'
    assert get_codes(actor, "error")[-1] == "f"


async def test_talk_no_cameras(actor: MockedActor):
    command = await send(actor, "talk -n bad status")
    assert command.status.did_fail


async def test_talk_not_connected(
    actor: MockedActor,
    observatory: SimulatedObservatory,
):
    """A camera that is not connected does not affect the others."""

    await actor.flicameras["gfa1"].stop()
    command = await send(actor, "talk -n gfa1,gfa2 status")

    assert command.status.did_succeed
    assert get(actor, "text") == ['"Failed connecting to gfa1."']
    assert observatory["gfa2"].camera.received == ["status"]


async def test_talk_exception(actor: MockedActor, observatory: SimulatedObservatory):
    """An error while waiting for a camera does not affect the others."""

    observatory["gfa1"].camera.replies["status"] = []
    command = actor.invoke_mock_command("talk -n gfa1,gfa2 status")
    await asyncio.sleep(1)

    actor.flicameras["gfa1"].running_commands[1].set_exception(ValueError("An error"))
    await asyncio.sleep(1)

    assert command.status.did_succeed
    assert get(actor, "error") == ['"Failed sending command to gfa1: An error"']


async def test_talk_disconnects(actor: MockedActor, observatory: SimulatedObservatory):
    observatory["gfa1"].camera.replies["expose"] = [(">", {})]

    loop = asyncio.get_running_loop()
    loop.call_later(10, observatory["gfa1"].camera.disconnect)

    data = {"filename": {"camera": "gfa2", "filename": "/data/gfa2.fits"}}
    observatory["gfa2"].camera.replies["expose"] = [("i", data), (":", {})]

    command = await send(actor, "talk -n gfa1,gfa2 expose 100")
    assert command.status.did_succeed
    assert get(actor, "error") == ['gfa1,"The camera disconnected before replying."']
    assert get(actor, "filename_bundle") == ["/data/gfa2.fits"]

    # It is known that the camera is not connected.
    actor.mock_replies.clear()
    command = await send(actor, "talk -n gfa1 status")
    assert command.status.did_fail
    assert get(actor, "text") == ['"Failed connecting to gfa1."']


# simulate


@pytest.fixture
def images(tmp_path: pathlib.Path):
    paths = [str(tmp_path / f"image{ii}.fits") for ii in range(20)]
    for path in paths:
        open(path, "w").close()

    return paths


@pytest.mark.parametrize("options", ["", "--random"])
async def test_simulate(
    actor: MockedActor,
    images: list[str],
    tmp_path: pathlib.Path,
    options: str,
):
    random.seed(42)
    command = actor.invoke_mock_command(f"simulate {options} --delay 10 {tmp_path}/*")
    await asyncio.sleep(25)

    # One image for each node at 0, 10, and 20 seconds.
    filenames = [value.split(",") for value in get(actor, "filename")]
    assert [value[0] for value in filenames] == NAMES * 3
    assert [value[1] for value in filenames] == NAMES * 3

    # The images are repeated after using all of them.
    output = [value[2] for value in filenames]
    assert sorted(output[:20]) == sorted(images)
    assert output[20] == output[0]

    stop = await send(actor, "simulate --stop")
    await asyncio.sleep(1)
    assert stop.status.did_succeed
    assert command.status.did_fail

    n_replies = len(actor.mock_replies)
    await asyncio.sleep(100)
    assert len(actor.mock_replies) == n_replies


@pytest.mark.parametrize(
    ("args", "error"),
    [
        ("", "A valid path pattern is required to start the simulation."),
        ("/bad/path/*.fits", "No images found."),
    ],
)
async def test_simulate_fails(actor: MockedActor, args: str, error: str):
    command = await send(actor, f"simulate {args}")

    assert command.status.did_fail
    assert get(actor, "error") == [f'"{error}"']

#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# @Author: José Sánchez-Gallego (gallegoj@uw.edu)
# @Date: 2021-05-17
# @Filename: commands.py
# @License: BSD 3-clause (http://www.opensource.org/licenses/BSD-3-Clause)

from __future__ import annotations

import asyncio
import glob as globlib
import itertools
import random as randomlib

from typing import TYPE_CHECKING, Any, Dict, List

import click

from clu.command import Command
from clu.parsers.click import command_parser

from .node import Node, get_full_image
from .tools import select_nodes


if TYPE_CHECKING:
    from fliswarm.actor import FLISwarmActor


@command_parser.command()
async def status(command: Command, nodes: Dict[str, Node]):
    """Outputs the status of the nodes and containers."""

    enabled_nodes = [node for node in nodes.values() if node.enabled]
    command.info(enabledNodes=[node.name for node in enabled_nodes])

    for node in enabled_nodes:
        await node.report_status(command)

    command.finish()


@command_parser.command()
@click.option(
    "--names",
    "-n",
    type=str,
    help="Comma-separated nodes to reconnect.",
)
@click.option(
    "--category",
    "-c",
    type=str,
    help="Category of nodes to reconnect (gfa, fvc).",
)
@click.option(
    "--force",
    "-f",
    is_flag=True,
    help="Recreates also the volumes. The containers are always recreated.",
)
async def reconnect(
    command: Command,
    nodes: Dict[str, Node],
    names: str,
    category: str,
    force: bool,
):
    """Recreates the Docker containers and reconnects the cameras."""

    assert command.actor
    config = command.actor.config

    async def reconnect_node(node: Node):
        """Reconnect sync. Will be run in an executor."""

        actor = command.actor
        assert actor

        node_config: dict[str, Any] = config["nodes"][actor.observatory][node.name]

        try:
            await node.connect()
            if not (await node.connected()):
                raise ConnectionError()
        except ConnectionError:
            command.warning(
                text=f"Node {node.name} is not pinging back or "
                "the Docker daemon is not running. Try "
                "rebooting the computer."
            )
            return False

        # Stop container first, because we cannot remove volumes that are
        # attached to running containers.
        await node.stop_container(
            config["container_name"] + f"-{node.name}",
            get_full_image(config["image"], config["registry"]),
            force=True,
            command=command,
        )

        for vname in config["volumes"]:
            vconfig = config["volumes"][vname]
            await node.create_volume(
                vname,
                driver=vconfig["driver"],
                opts=vconfig["opts"],
                force=force,
                command=command,
            )

        user: str | None = None
        if "docker-uid" in node_config:
            user = str(node_config["docker-uid"])
            if "docker-gid" in node_config:
                gid = node_config["docker-gid"]
                user += f":{gid}"

        return await node.run_container(
            actor.get_container_name(node),
            config["image"],
            volumes=list(config["volumes"]),
            privileged=True,
            registry=config["registry"],
            ports=[node_config["port"]],
            envs={"ACTOR_NAME": node.name, "OBSERVATORY": actor.observatory},
            user=user,
            force=True,
            command=command,
        )

    c_nodes = select_nodes(nodes, category, names)
    if len(c_nodes) == 0:
        return command.fail(error="No enabled nodes match the selection.")

    # Drop the device before doing anything with the containers, or we'll
    # get weird hangups.
    for node in c_nodes:
        node_name = node.name
        device = command.actor.flicameras[node_name]
        if device.is_connected():
            await device.stop()

    results = await asyncio.gather(
        *[reconnect_node(node) for node in c_nodes],
        return_exceptions=True,
    )

    # A node that fails must not prevent the others from reconnecting.
    reconnected: list[Node] = []
    for node, result in zip(c_nodes, results):
        if isinstance(result, BaseException):
            command.error(error=f"{node.name}: failed to reconnect: {result}")
        elif result:
            reconnected.append(node)

    failed = len(reconnected) < len(c_nodes)

    if len(reconnected) > 0:
        command.info(text="Waiting 5 seconds before reconnecting the devices ...")
        await asyncio.sleep(5)

    for node in reconnected:
        container_name = config["container_name"] + f"-{node.name}"
        if not (await node.is_container_running(container_name)):
            command.error(error=f"{node.name}: container is not running")
            failed = True
            continue

        device = command.actor.flicameras[node.name]
        try:
            await device.restart()
        except Exception as err:
            command.warning(text=f"{node.name}: failed to connect to device: {err}")
            failed = True
            continue

        if device.is_connected():
            port = device.port
            await node.report_status(command)
            command.debug(text=f"{node.name}: reconnected to device on port {port}.")
        else:
            command.warning(text=f"{node.name}: failed to connect to device.")
            failed = True

    if failed:
        return command.fail(error="Failed to reconnect one or more nodes.")

    command.finish()


def get_power_command(
    config: dict[str, Any],
    observatory: str,
    name: str,
    mode: str,
) -> tuple[str, str]:
    """Returns the actor and the command that power a node ``on`` or ``off``.

    Raises a `ValueError` if the node does not have a device and uses the default
    commands. Without a device ``jaeger power off`` powers off the whole FPS.

    """

    node_config = config["nodes"][observatory][name].get("power", {})
    power_config = {**config["power"], **node_config}

    power_command = power_config["command"]["power" + mode]
    device = power_config.get("device", name)

    if device:
        power_command = f"{power_command} {device}"
    elif "command" not in node_config:
        raise ValueError(f"{name}: the power device is not defined.")

    return power_config["actor"], power_command


@command_parser.command()
@click.option(
    "--names",
    "-n",
    type=str,
    help="Comma-separated nodes to reconnect.",
)
@click.option(
    "--category",
    "-c",
    type=str,
    help="Category of nodes to reconnect (gfa, fvc).",
)
@click.option(
    "--hard",
    "-f",
    is_flag=True,
    help="Reboots the NUC by power cycling it.",
)
async def reboot(
    command: Command[FLISwarmActor],
    nodes: Dict[str, Node],
    names: str,
    category: str,
    hard: bool,
):
    """Reboot the NUC computer(s)."""

    assert command.actor is not None

    config = command.actor.config

    observatory = command.actor.observatory

    c_nodes = list(select_nodes(nodes, category, names))

    power_cycling_failed = False

    if not hard:
        cmds = []
        reboot_command = config.get("reboot_command", "sudo reboot")
        for node in c_nodes:
            if node.client:
                node.client.close()

            user = config["nodes"][observatory][node.name]["user"]
            host = config["nodes"][observatory][node.name]["host"]
            cmds.append(
                await asyncio.create_subprocess_shell(
                    f"ssh {user}@{host} {reboot_command}",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            )
        await asyncio.gather(*[cmd.communicate() for cmd in cmds])
        for ii, cmd in enumerate(cmds):
            node = c_nodes[ii]
            # SSH returns 255 if the node closes the connection while rebooting.
            if cmd.returncode in [0, 255]:
                command.info(f"Restarting {node.addr}.")
            else:
                command.error(f"Failed rebooting {node.addr}.")
    else:
        # Check all the commands before changing anything.
        try:
            power_commands = {
                (node.name, mode): get_power_command(
                    config, observatory, node.name, mode
                )
                for node in c_nodes
                for mode in ["off", "on"]
            }
        except ValueError as err:
            return command.fail(error=str(err))

        async def execute(mode) -> bool:
            """Powers the nodes on or off. Returns `False` if any of them failed."""

            assert command.actor
            jobs = []
            for node in c_nodes:
                if mode == "off" and node.client:
                    node.client.close()
                jobs.append(
                    command.actor.send_command(*power_commands[(node.name, mode)])
                )
            command.info(f"Powering {mode} computers.")
            cmds = await asyncio.gather(*jobs)
            failed = [
                node.name for node, cmd in zip(c_nodes, cmds) if cmd.status.did_fail
            ]
            if len(failed) > 0:
                command.error(error=f"Failed powering {mode} {', '.join(failed)}.")

            return len(failed) == 0

        # Power on all the nodes even if some could not be powered off. Otherwise the
        # ones that were powered off would stay like that.
        off_succeeded = await execute("off")
        await asyncio.sleep(3)
        on_succeeded = await execute("on")

        power_cycling_failed = not (off_succeeded and on_succeeded)

    await asyncio.sleep(5)

    # Issue a status
    await (
        await Command(
            "status",
            actor=command.actor,
            commander_id=command.actor.name,
            parent=command,
        ).parse()
    )

    if power_cycling_failed:
        return command.fail(
            error="Failed commanding power cycling. "
            "You will need to fix this problem manually."
        )

    # The child command does not finish this one (see sdss/clu#77).
    command.finish()


@command_parser.command()
@click.argument("CAMERA-COMMAND", nargs=-1, type=str)
@click.option(
    "--names",
    "-n",
    type=str,
    help="Comma-separated cameras to command.",
)
@click.option(
    "--category",
    "-c",
    type=str,
    help="Category of cameras to talk to (gfa, fvc).",
)
async def talk(
    command: Command,
    nodes: Dict[str, Node],
    camera_command: str,
    names: str,
    category: str,
):
    """Sends a command to selected or all cameras.

    Fails only if the command does not succeed in any of the cameras.
    """

    assert command.actor

    camera_command = " ".join(camera_command)

    c_nodes = select_nodes(nodes, category, names)
    node_names = [node.name for node in c_nodes if node.enabled]

    flicameras = command.actor.flicameras

    connected_nodes = []
    for name in node_names:
        if flicameras[name].is_connected():
            connected_nodes.append(name)
            continue
        command.warning(text=f"Failed connecting to {name}.")

    dev_commands = []

    for name in connected_nodes:
        dev_commands.append(flicameras[name].send_message(command, camera_command))

    any_succeeded = False

    results = await asyncio.gather(*dev_commands, return_exceptions=True)
    for ii, result in enumerate(results):
        if isinstance(result, BaseException):
            command.error(f"Failed sending command to {connected_nodes[ii]}: {result}")
        elif result.status.did_succeed:
            any_succeeded = True

    # Check if the device commands returned "filename" keywords. If so,
    # bundle them in a single keyword list that indicates all the filenames
    # for exposures taken together.
    filenames = []
    for reply in command.replies:
        if "filename" in reply.message:
            filenames.append(reply.message["filename"][1]["filename"])

    if len(filenames) > 0:
        command.info(filename_bundle=filenames)

    # If only some of the cameras fail, the command must succeed. Otherwise cherno
    # would stop guiding instead of using the other cameras.
    if not any_succeeded:
        return command.fail(error="The command did not succeed in any camera.")

    command.finish()


@command_parser.command()
@click.argument("nodes_to_disable", metavar="NODES", nargs=-1, type=str)
@click.option("-a", "--all", is_flag=True, help="Disable all nodes.")
async def disable(
    command: Command,
    nodes: Dict[str, Node],
    nodes_to_disable: List[str],
    all: bool,
):
    """Disables one or multiple cameras/nodes."""

    if all is True:
        nodes_to_disable = list(nodes)

    for name in nodes_to_disable:
        if name not in nodes:
            command.warning(text=f"Cannot find node {name}.")
            continue
        nodes[name].enabled = False

    command.finish()


@command_parser.command()
@click.argument("nodes_to_enable", metavar="NODES", nargs=-1, type=str)
@click.option("-a", "--all", is_flag=True, help="Enable all nodes.")
async def enable(
    command: Command[FLISwarmActor],
    nodes: Dict[str, Node],
    nodes_to_enable: List[str],
    all: bool,
):
    """Enables one or multiple cameras."""

    if all is True:
        nodes_to_enable = list(nodes)

    for name in nodes_to_enable:
        if name not in nodes:
            # If the node is not in enabled_nodes it won't be in nodes. We add it.
            config_nodes = command.actor.config["nodes"][command.actor.observatory]
            if name not in config_nodes:
                command.warning("Node does not exist.")
                continue

            command.actor.add_node(name)

        nodes[name].enabled = True

    command.finish()


@command_parser.command(cancellable=True)
@click.argument("GLOB", type=str, required=False)
@click.option("--delay", type=float, default=5, help="Delay between outputting images.")
@click.option("--random", is_flag=True, help="Randomise images.")
async def simulate(
    command: Command,
    nodes: Dict[str, Node],
    glob: str,
    delay=5.0,
    random: bool = False,
):
    """Simulate images being written to disk."""

    # We make GLOB not required so that --stop doesn't need to specify a path,
    # but in this callback we want it defined.
    if glob is None:
        return command.fail(
            error="A valid path pattern is required to start the simulation."
        )

    images = globlib.glob(glob)
    if len(images) == 0:
        return command.fail(error="No images found.")

    sample = globlib.glob(glob)
    if random:
        randomlib.shuffle(sample)
    images_cycle = itertools.cycle(sample)

    while True:
        for node in nodes:
            command.info(filename=[node, node, next(images_cycle)])
        await asyncio.sleep(delay)

#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# @Author: José Sánchez-Gallego (gallegoj@uw.edu)
# @Date: 2020-10-30
# @Filename: actor.py
# @License: BSD 3-clause (http://www.opensource.org/licenses/BSD-3-Clause)

import os

from typing import TypeVar

from clu.legacy import LegacyActor

from . import __version__
from .commands import command_parser
from .device import FlicameraDevice
from .node import DEFAULT_DOCKER_TIMEOUT, Node


__all__ = ["FLISwarmActor"]


T = TypeVar("T", bound="FLISwarmActor")


class FLISwarmActor(LegacyActor):
    """FLISwarm actor."""

    parser = command_parser

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.version = __version__

        if self.model and self.model.schema:
            self.model.schema["additionalProperties"] = True

        self.observatory = os.environ["OBSERVATORY"]

        self.nodes = {}
        self.flicameras = {}

        self.timed_commands.add_command("status", delay=300)

    def add_node(self, name: str) -> Node:
        """Adds a node in the configuration and its device, without connecting them."""

        nconfig = self.config["nodes"][self.observatory][name]

        node = Node(
            name,
            nconfig["host"],
            daemon_addr=nconfig["docker-client"],
            category=nconfig.get("category", None),
            timeout=self.config.get("docker_timeout", DEFAULT_DOCKER_TIMEOUT),
        )

        self.nodes[name] = node
        self.flicameras[name] = FlicameraDevice(name, node.addr, nconfig["port"], self)

        return node

    async def connect_nodes(self):
        """Connects to the nodes."""

        self.nodes = {}
        self.flicameras = {}

        for name in self.config["enabled_nodes"][self.observatory]:
            self.add_node(name)

        for node in self.nodes.values():
            try:
                await node.connect()
            except ConnectionError:
                pass

    async def start(self: T, get_keys: bool = True, start_nubs: bool = True) -> T:
        """Starts the actor.

        Parameters
        ----------
        get_keys, start_nubs
            See `clu.legacy.actor.BaseLegacyActor.start`.
        """

        await self.connect_nodes()

        for node in self.nodes.values():
            if await node.is_container_running(self.get_container_name(node)):
                try:
                    await self.flicameras[node.name].start()
                except OSError:
                    self.write(
                        "w",
                        text=f"{node.name}: failed to connect to the flicamera device.",
                    )

        self.parser_args = [self.nodes]

        return await super().start(get_keys=get_keys, start_nubs=start_nubs)

    def get_container_name(self, node: Node):
        """Returns the name of the container for a node."""

        return self.config["container_name"] + f"-{node.name}"

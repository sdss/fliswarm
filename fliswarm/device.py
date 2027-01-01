#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# @Author: José Sánchez-Gallego (gallegoj@uw.edu)
# @Date: 2021-05-17
# @Filename: device.py
# @License: BSD 3-clause (http://www.opensource.org/licenses/BSD-3-Clause)

import asyncio
import json
from functools import partial

from typing import TYPE_CHECKING, Any, Dict, Optional

from clu import Command
from clu.device import Device
from clu.tools import CommandStatus

from .tools import IDPool


if TYPE_CHECKING:
    from .actor import FLISwarmActor


__all__ = ["FlicameraDevice"]


class FlicameraDevice(Device):
    """A device to handle the connection to a flicamera actor and camera."""

    def __init__(
        self,
        name: str,
        host: str,
        port: int,
        fliswarm_actor: "FLISwarmActor",
    ):
        self.name = name
        self.fliswarm_actor = fliswarm_actor
        self.id_pool = IDPool()

        self.running_commands: Dict[int, Command] = {}

        super().__init__(host, port)

    async def start(self):
        """Opens the connection and starts the listener."""

        # In case the previous connection did not close cleanly.
        self._fail_running_commands()

        await super().start()

        # The listener ends when the camera closes the connection or with stop().
        assert self.listener
        self.listener.add_done_callback(partial(self._on_disconnect, self._client))

        return self

    def _on_disconnect(self, client: Any, listener: asyncio.Task):
        """Closes our side of the connection and fails the running commands."""

        # Retrieve the exception, if any, or asyncio will complain.
        if not listener.cancelled():
            listener.exception()

        # Without this is_connected() would still be true.
        client.writer.close()

        # Ignore a previous connection if there is already a new one.
        if client is self._client:
            self._fail_running_commands()

    def _fail_running_commands(self):
        """Fails the commands that will not receive more replies."""

        for command_id, dev_command in list(self.running_commands.items()):
            self.running_commands.pop(command_id)
            self.id_pool.put(command_id)

            if not dev_command.status.is_done:
                error = [self.name, "The camera disconnected before replying."]
                dev_command.set_status(CommandStatus.FAILED, {"error": error})

    async def restart(self):
        """Restart the connection."""

        if self._client:
            try:
                await self.stop()
            except (ConnectionResetError, OSError):
                pass

        for ii in range(3):
            try:
                await self.start()
            except Exception:
                if ii == 2:
                    raise
                await asyncio.sleep(3)
            else:
                break

    def send_message(
        self,
        parent_command: Command,
        message: str,
        command_id: Optional[int] = None,
    ) -> Command:
        """Sends a message to the device."""

        if not self.is_connected():
            raise OSError("Device is not connected")

        command_id = command_id or self.id_pool.get()

        dev_command = Command(message, command_id=command_id, parent=parent_command)
        self.running_commands[command_id] = dev_command

        self.write(f"{command_id} {message}")

        return dev_command

    async def process_message(self, line: str):
        """Receives a message from flicamera and outputs it in fliswarm."""

        if self.fliswarm_actor is None:
            return

        message = json.loads(line)

        if "header" not in message or message["header"] == {}:
            return

        sender = message["header"]["sender"]
        command_id = message["header"]["command_id"]
        dev_command_message_code = message["header"]["message_code"]

        # We don't want to output running or done/failed message codes,
        # but we want to keep the original message code to update the status
        # of the device command.
        if dev_command_message_code == ">":
            message_code = "d"
        elif dev_command_message_code == ":":
            message_code = "i"
        elif dev_command_message_code in ["f", "e"]:
            message_code = "w"
        else:
            message_code = dev_command_message_code

        data = message["data"]
        for key in data:
            if not isinstance(data[key], list):
                data[key] = [data[key]]
            data[key] = [sender] + data[key]

        if command_id in self.running_commands:
            # If the message has keywords, output them but using the
            # modified message code.
            dev_command = self.running_commands[command_id]
            if len(data) > 0:
                if "help" in data:
                    for value in data["help"]:
                        dev_command.write(message_code, {"help": value}, validate=False)
                else:
                    dev_command.write(message_code, data, validate=False)

            # Update the device command with the real message code of the
            # received message. Do it with silent=True to avoid CLU
            # informing about the change in status.
            status = CommandStatus.code_to_status(dev_command_message_code)
            dev_command.set_status(status, silent=True)

            # If the command is done, return the command_id to the pool.
            if dev_command.status.is_done:
                self.running_commands.pop(command_id)
                self.id_pool.put(command_id)

        else:  # This should only happen for broadcasts.
            if len(data) > 0:
                self.fliswarm_actor.write(
                    message_code,
                    data,
                    broadcast=True,
                    validate=False,
                )

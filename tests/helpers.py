#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# @Author: José Sánchez-Gallego (gallegoj@uw.edu)
# @Date: 2027-01-01
# @Filename: helpers.py
# @License: BSD 3-clause (http://www.opensource.org/licenses/BSD-3-Clause)

from __future__ import annotations

import asyncio

from typing import TYPE_CHECKING

import pytest


if TYPE_CHECKING:
    from clu import Command

    from .simulation import MockedActor


at_lco = pytest.mark.parametrize("site", ["LCO"], indirect=True)
at_both = pytest.mark.parametrize("site", ["APO", "LCO"], indirect=True)


async def send(actor: MockedActor, command_string: str, timeout: float = 600):
    """Sends a command to the actor and waits until it is done.

    Fails if the command is not done after ``timeout`` (simulated) seconds.

    """

    command: Command = actor.invoke_mock_command(command_string, command_id=5)
    await asyncio.wait_for(asyncio.shield(command), timeout)

    return command


def get(actor: MockedActor, keyword: str) -> list[str]:
    """Returns the values of a keyword, in the order in which they were output."""

    return [reply[keyword] for reply in actor.mock_replies if keyword in reply]


def get_codes(actor: MockedActor, keyword: str) -> list[str]:
    """Returns the message codes with which a keyword was output."""

    return [reply.flag for reply in actor.mock_replies if keyword in reply]

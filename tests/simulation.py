#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# @Author: José Sánchez-Gallego (gallegoj@uw.edu)
# @Date: 2027-01-01
# @Filename: simulation.py
# @License: BSD 3-clause (http://www.opensource.org/licenses/BSD-3-Clause)

from __future__ import annotations

import asyncio
import json
import selectors
from types import SimpleNamespace

from typing import TYPE_CHECKING, Any

import requests
from docker.errors import APIError, DockerException, NotFound

from clu import Command
from clu.command import CommandStatus

from fliswarm.actor import FLISwarmActor


if TYPE_CHECKING:
    from collections.abc import Callable

    from docker.types import Mount

    from clu.testing import MockReplyList


IMAGE = "sdss-hub:5000/sdss/flicamera:latest"


class MockedActor(FLISwarmActor):
    """The type of the actor returned by ``setup_test_actor``. Only for annotations."""

    invoke_mock_command: Callable[..., Command]
    mock_replies: MockReplyList


class SimulatedSelector(selectors.DefaultSelector):
    """Advances the time, instead of waiting, when there is nothing else to do."""

    def __init__(self):
        super().__init__()
        self.now = 0.0

    def select(self, timeout: float | None = None):
        if timeout is None:
            # Nothing will ever happen. Fail instead of blocking the tests.
            raise RuntimeError("The event loop is waiting forever.")

        self.now += max(timeout, 0)

        return super().select(0)


class SimulatedLoop(asyncio.SelectorEventLoop):
    """An event loop in which waiting takes no real time."""

    _selector: SimulatedSelector

    def __init__(self):
        super().__init__(SimulatedSelector())

        #: Whether the code that is running was sent to an executor.
        self.in_executor = False

        #: Time that the function that is running takes.
        self.duration = 0.0

    def block(self, seconds: float):
        """Simulates that a blocking function takes some time."""

        if self.in_executor:
            self.duration += seconds
        else:
            self._selector.now += seconds

    def time(self):
        return self._selector.now

    def call_later(self, delay, callback, *args, context=None):
        # Rounding errors could prevent the time from advancing.
        return super().call_later(max(delay, 1e-4), callback, *args, context=context)

    def run_in_executor(self, executor, func, *args):
        """Runs the function now. The result arrives after `Delayed.delay` seconds."""

        future = self.create_future()
        delay = 0.0

        self.duration = 0.0
        self.in_executor = True
        try:
            result, error, delay = func(*args), None, self.duration
        except Delayed as delayed:
            result, error, delay = None, delayed.error, delayed.delay
        except Exception as err:
            result, error = None, err
        finally:
            self.in_executor = False

        def done():
            if future.cancelled():
                return
            if error:
                future.set_exception(error)
            else:
                future.set_result(result)

        self.call_later(delay, done)

        return future


class Delayed(Exception):
    """An error that a blocking function raises after some time."""

    def __init__(self, error: Exception, delay: float):
        self.error = error
        self.delay = delay


class SimulatedContainer:
    """A container. ``attrs`` are the arguments with which it was created."""

    def __init__(self, daemon: SimulatedDaemon, name: str, image: str, **attrs: Any):
        self.daemon = daemon
        self.name = name
        self.image = image
        self.attrs = attrs
        self.status = "running"

        daemon.n_containers += 1
        self.short_id = f"{daemon.host}-{daemon.n_containers}"

    def remove(self, v: bool = False, force: bool = False):
        self.daemon.check()

        if self.status == "running" and not force:
            raise APIError("Cannot remove a running container.")

        # If it takes too long the client gives up, but the daemon continues.
        loop = asyncio.get_running_loop()
        assert isinstance(loop, SimulatedLoop)

        timeout = self.daemon.timeout
        if self.daemon.removal_time > timeout:
            raise Delayed(requests.exceptions.ReadTimeout("Read timed out."), timeout)
        loop.block(self.daemon.removal_time)

        self.daemon.containers.remove(self)
        self.daemon.log.append(f"remove container {self.name}")


class SimulatedVolume:
    def __init__(self, daemon: SimulatedDaemon, name: str, driver: str, opts: dict):
        self.daemon = daemon
        self.name = name
        self.attrs = {"Driver": driver, "Options": dict(opts)}

    def remove(self, force: bool = False):
        self.daemon.check()

        # This happens also with force=True.
        for container in self.daemon.containers:
            if self.name in container.attrs["volumes"]:
                raise APIError(f"Volume {self.name} is in use.")

        self.daemon.volumes.remove(self)
        self.daemon.log.append(f"remove volume {self.name}")


class SimulatedDaemon:
    """The Docker daemon of a node."""

    def __init__(self, host: str):
        self.host = host

        #: ``up``, ``down``, or ``hung`` (accepts connections but does not reply).
        self.state = "up"

        #: Time, in seconds, that it takes to remove a container.
        self.removal_time = 0.0

        #: Timeout of the client that is connected.
        self.timeout: float = 3

        #: If `True`, the containers stop immediately after starting.
        self.containers_crash = False

        self.containers: list[SimulatedContainer] = []
        self.volumes: list[SimulatedVolume] = []
        self.n_containers = 0

        #: Changes made in the daemon, in order.
        self.log: list[str] = []

        #: Name of the operations that were run in the event loop.
        self.blocking: list[str] = []

    def check(self, operation: str = "remove"):
        """Called for each request. Fails if the daemon is not available."""

        loop = asyncio.get_running_loop()
        if isinstance(loop, SimulatedLoop) and not loop.in_executor:
            self.blocking.append(operation)

        if self.state == "down":
            raise requests.exceptions.ConnectionError("Connection refused.")
        elif self.state == "hung":
            raise Delayed(requests.exceptions.ReadTimeout("Read timed out."), 3)

    def add_container(self, name: str, image: str = IMAGE, **attrs: Any):
        """Adds a container that was not created by `fliswarm`."""

        attrs = {"volumes": [], **attrs}
        container = SimulatedContainer(self, name, image, **attrs)
        self.containers.append(container)

        return container

    def add_volume(self, name: str, device: str):
        """Adds a volume that was not created by `fliswarm`."""

        volume = SimulatedVolume(self, name, "local", {"device": device})
        self.volumes.append(volume)

        return volume


class SimulatedAPIClient:
    """The low-level client, which has the timeout of the requests."""

    def __init__(self, daemon: SimulatedDaemon):
        self.daemon = daemon

    @property
    def timeout(self):
        return self.daemon.timeout

    @timeout.setter
    def timeout(self, value: float):
        self.daemon.timeout = value


class SimulatedDockerClient:
    """Replaces ``docker.DockerClient``, with only what `fliswarm` uses."""

    def __init__(self, daemon: SimulatedDaemon):
        self.daemon = daemon
        self.n_closed = 0
        self.api = SimulatedAPIClient(daemon)

        # The real client requests the version of the API when it is created.
        try:
            daemon.check("connect")
        except requests.exceptions.ConnectionError as err:
            raise DockerException(f"Error while fetching server API version: {err}")
        except Delayed as delayed:
            error = DockerException("Error while fetching server API version.")
            raise Delayed(error, delayed.delay)

        self.containers = SimpleNamespace(
            list=self._list_containers,
            run=self._run_container,
        )
        self.volumes = SimpleNamespace(
            list=self._list_volumes,
            get=self._get_volume,
            create=self._create_volume,
        )
        self.images = SimpleNamespace(pull=self._pull)

    def ping(self):
        self.daemon.check("ping")
        return True

    def close(self):
        # The real client can be used after closing it. It creates new connections.
        self.n_closed += 1

    def _list_containers(self, all: bool = False, filters: dict[str, str] = {}):
        self.daemon.check("list containers")

        containers = self.daemon.containers
        if not all:
            containers = [cc for cc in containers if cc.status == "running"]

        if "status" in filters:
            containers = [cc for cc in containers if cc.status == filters["status"]]
        if "name" in filters:
            # Docker matches any part of the name.
            containers = [cc for cc in containers if filters["name"] in cc.name]
        if "ancestor" in filters:
            # Docker finds the image by its full name, which includes the registry.
            image = filters["ancestor"]
            if ":" not in image.split("/")[-1]:
                image += ":latest"
            containers = [cc for cc in containers if cc.image == image]

        return [*containers]

    def _run_container(self, image: str, name: str, **kwargs: Any):
        self.daemon.check("run container")

        if any(container.name == name for container in self.daemon.containers):
            raise APIError(f"The container name {name} is already in use.")

        mounts: list[Mount] = kwargs["mounts"]
        kwargs["volumes"] = [mm["Source"] for mm in mounts if mm["Type"] == "volume"]

        container = SimulatedContainer(self.daemon, name, image, **kwargs)
        self.daemon.log.append(f"run {name} from {image}")

        # The containers run with remove=True, so they disappear when they stop.
        if not self.daemon.containers_crash:
            self.daemon.containers.append(container)

        return container

    def _list_volumes(self):
        self.daemon.check("list volumes")
        return [*self.daemon.volumes]

    def _get_volume(self, name: str):
        self.daemon.check("get volume")
        for volume in self.daemon.volumes:
            if volume.name == name:
                return volume
        raise NotFound(f"No such volume {name}.")

    def _create_volume(self, name: str, driver: str, driver_opts: dict[str, str]):
        self.daemon.check("create volume")

        volume = SimulatedVolume(self.daemon, name, driver, driver_opts)
        self.daemon.volumes.append(volume)
        self.daemon.log.append(f"create volume {name}")

        return volume

    def _pull(self, image: str):
        self.daemon.check("pull")
        self.daemon.log.append(f"pull {image}")


class SimulatedCamera:
    """A `flicamera` actor, which uses the CLU JSON protocol."""

    def __init__(self, name: str):
        self.name = name

        #: If `False`, `flicamera` does not accept connections.
        self.accepts_connections = True

        #: The commands received.
        self.received: list[str] = []
        self.n_connections = 0

        #: Replies to the commands that start with the key, as ``(code, data)``.
        self.replies: dict[str, list[tuple[str, dict[str, Any]]]] = {}

        self.connections: list[SimulatedConnection] = []

    def connect(self):
        if not self.accepts_connections:
            raise ConnectionRefusedError("Connection refused.")

        self.n_connections += 1
        self.connections.append(SimulatedConnection(self))

        return self.connections[-1]

    def disconnect(self):
        """The camera closes the connections, for example because it crashed."""

        for connection in self.connections:
            connection.reader.feed_eof()
        self.connections = []

    def process(self, line: str):
        """Processes a command and replies to it."""

        command_id, command_string = line.split(" ", 1)
        self.received.append(command_string)

        replies: list[tuple[str, dict[str, Any]]] = [(">", {}), (":", {})]
        for prefix in self.replies:
            if command_string.startswith(prefix):
                replies = self.replies[prefix]

        for code, data in replies:
            self.send(code, data, command_id=int(command_id))

    def send(self, code: str, data: dict[str, Any], command_id: int = 0):
        """Sends a message to all the clients."""

        header = {"command_id": command_id, "message_code": code, "sender": self.name}
        self.send_raw({"header": header, "data": data})

    def send_raw(self, message: dict[str, Any]):
        for connection in self.connections:
            connection.reader.feed_data(json.dumps(message).encode() + b"\n")


class SimulatedConnection:
    """Replaces the connection returned by ``clu.device.open_connection``."""

    def __init__(self, camera: SimulatedCamera):
        self.camera = camera
        self.reader = asyncio.StreamReader()
        self.writer = self
        self.closed = False

    def write(self, data: bytes):
        # If the other side is closed the operating system discards the data.
        if self in self.camera.connections:
            for line in data.decode().splitlines():
                self.camera.process(line)

    def close(self):
        self.closed = True
        if self in self.camera.connections:
            self.camera.connections.remove(self)

    def is_closing(self):
        return self.closed

    async def wait_closed(self):
        pass


class SimulatedNode:
    """One of the computers, with its Docker daemon and its camera."""

    def __init__(self, name: str, host: str):
        self.name = name
        self.host = host

        #: Whether the computer replies to the ping.
        self.is_on = True

        #: The exit code of ``ssh <user>@<host> sudo reboot``.
        self.ssh_returncode = 0

        self.docker = SimulatedDaemon(host)
        self.camera = SimulatedCamera(name)


class SimulatedTron:
    """Replaces the connection to Tron."""

    def __init__(self):
        self.models: dict[str, Any] = {}
        self.host, self.port = "tron", 6093

        #: Commands sent to other actors, as ``<actor> <command string>``.
        self.sent: list[str] = []

        #: The commands that start with any of these strings fail.
        self.fail: list[str] = []

    async def start(self, get_keys: bool = True):
        self.get_keys = get_keys

    def stop(self):
        pass

    def connected(self):
        return True

    def send_command(self, target: str, command_string: str, *_: Any, **__: Any):
        full_command = f"{target} {command_string}"
        self.sent.append(full_command)

        failed = any(full_command.startswith(prefix) for prefix in self.fail)

        command = Command(command_string)
        command.set_status(CommandStatus.FAILED if failed else CommandStatus.DONE)

        return command


class SimulatedObservatory:
    """The nodes and the network."""

    def __init__(self, config: dict[str, Any], site: str):
        self.site = site
        self.nodes = {
            name: SimulatedNode(name, node["host"])
            for name, node in config["nodes"][site].items()
        }
        self.tron = SimulatedTron()

        #: The commands run in the shell.
        self.shell: list[str] = []

        #: The arguments with which the Docker clients were created.
        self.docker_clients: list[tuple[str, dict[str, Any]]] = []

    def __getitem__(self, name: str):
        return self.nodes[name]

    def by_host(self, host: str):
        return next(node for node in self.nodes.values() if node.host == host)

    def get_docker_client(self, address: str, **kwargs: Any):
        """Replacement for ``docker.DockerClient``."""

        self.docker_clients.append((address, kwargs))
        host = address.removeprefix("tcp://").split(":")[0]

        return SimulatedDockerClient(self.by_host(host).docker)

    async def open_connection(self, host: str, port: int):
        """Replacement for ``clu.device.open_connection``."""

        assert port == 19995
        return self.by_host(host).camera.connect()

    async def create_subprocess_shell(self, cmd: str, **_: Any):
        """Replacement for ``asyncio.create_subprocess_shell``."""

        self.shell.append(cmd)
        words = cmd.split()

        if words[0] == "ping":
            node = self.by_host(words[-1])
            return SimulatedProcess(0 if node.is_on else 1, 0 if node.is_on else 10)
        elif words[0] == "ssh":
            node = self.by_host(words[1].split("@")[1])
            return SimulatedProcess(node.ssh_returncode)

        raise AssertionError(f"Unexpected command {cmd!r}.")


class SimulatedProcess:
    def __init__(self, returncode: int, duration: float = 0):
        self.returncode: int | None = None
        self._returncode = returncode
        self._duration = duration

    async def communicate(self):
        await asyncio.sleep(self._duration)
        self.returncode = self._returncode

        return b"", b""

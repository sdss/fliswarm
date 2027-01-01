
.. highlight:: console

fliswarm's documentation
========================

This is the documentation for the SDSS Python product ``fliswarm``. The current version is |fliswarm_version|.


Installation
------------

You can install the package by doing ::

  $ pip install sdss-fliswarm


Running fliswarm
----------------

To run the ``fliswarm`` actor as a daemon ::

  $ fliswarm [-c config] start

where ``config`` is a configuration file for ``fliswarm``. If a configuration file is not provided, the `internal configuration <https://github.com/sdss/fliswarm/blob/main/fliswarm/etc/fliswarm.yaml>`__ will be used. The actor can be stopped with ::

  $ fliswarm stop

It's also possible to run the actor in non-detached mode with ::

  $ fliswarm start --debug

To save the output of the process to a logfile you can do ::

  $ fliswarm start --log-file <filename>

The actor can also be run by doing ::

  $ module load fliswarm
  $ stageManager fliswarm start


How does fliswarm work?
-----------------------

``fliswarm`` provides an `actor <https://clu.readthedocs.io/en/latest/getting-started.html#introduction>`__-like interface to a set of `flicamera <https://github.com/sdss/flicamera>`_ instances, each running inside a Docker container in a different node computer. The following diagram shows a typical configuration

.. image:: _static/fliswarm_diagram.png
    :align: center
    :width: 40%

In this case we have three different node computers, each one with an attached camera that we want to control using ``flicamera``. A "manager" computer runs ``fliswarm``, which spins a Docker container in each one of the node computers. These containers run an image of ``flicamera`` that talks to its local camera. ``fliswarm`` connects to each one of the ``flicamera`` devices and manages the output, as well as submits commands to one or all the connected instances.

Why not Docker swarm?
^^^^^^^^^^^^^^^^^^^^^

The name ``fliswarm`` clearly points to `Docker swarm <https://docs.docker.com/engine/swarm/>`__ so, why not to use ``flicamera`` as a Docker service? The short answer is: that's the plan. However, at this time Docker services cannot be initiated in privileged mode, which is necessary for the flicamera container to access the node hardware. Once that changes, ``fliswarm`` will probably be rewritten to take advantage of the Docker swarm capabilities.


Setting up the manager and nodes
--------------------------------

Both the manager and node computers require a bit of special configuration before they can be used with ``fliswarm``. First, all computers need to be running a recent version of Docker Engine. All the Docker daemon services need to be accessible over TCP on port 2375. In most linux machines this can be achieved by editing ``/etc/docker/daemon.json`` and adding the content

.. code-block:: json

  {
    "hosts": ["tcp://0.0.0.0:2375", "unix:///var/run/docker.sock"]
  }

Then create the file ``/etc/systemd/system/docker.service.d/docker.conf`` with content

.. code-block:: ini

  [Service]
  ExecStart=
  ExecStart=/usr/bin/dockerd

and run ``sudo systemctl daemon-reload`` and ``sudo systemctl restart docker``. Follow `these instructions <https://docs.docker.com/config/daemon/>`__ for other systems.

The manager computer needs to run a local registry; details for setting one can be found `here <https://docs.docker.com/registry/deploying/>`__.

Finally, the node computers must be able to pull images from the local registry. If you haven't enabled certificates for the local registry, you'll need to configure the nodes to accept an insecure registry, as described `here <https://docs.docker.com/registry/insecure/>`__. In short, edit the ``/etc/docker/daemon.json`` file again and add

.. code-block:: json

  {
    "insecure-registries":["10.25.1.1:5000"],
  }

replacing ``10.25.1.1`` with the IP or hostname to the manager computer that is serving the registry. Then restart the Docker service.

.. note:: Enabling a local registry is only necessary to ensure that ``fliswarm`` can be run offline. If this is not a requirement it is possible to use a remote registry (for example the Docker Hub) by setting the configuration parameter ``registry`` to ``null``.


Configuration file
------------------

A valid configuration file, in YAML format, looks like

.. code-block:: yaml

  # CLU-like actor configuration options
  actor:
      name: fliswarm
      host: 127.0.0.1
      port: 19996
      tron_host: sdss-hub
      tron_port: 6093
      log_dir: /data/logs/actors/fliswarm

  # Address and port to the local registry. Set to null to use Docker Hub
  registry: sdss-hub:5000

  # Image and tag name
  image: sdss/flicamera:latest

  # The prefix of the container name. The final name will be
  # flicamera-gfa1, flicamera-gfa2, ...
  container_name: flicamera

  # Timeout for the ping command to check if the node is alive
  ping_timeout: 0.6

  # Timeout for the requests to the Docker daemons, in seconds
  docker_timeout: 30

  # Command to reboot a node, which is run through SSH
  reboot_command: sudo reboot

  # Which of the nodes below are enabled at each observatory
  enabled_nodes:
      APO: [gfa1, fvc]
      LCO: [gfa1]

  # A dictionary of nodes for each observatory. The observatory is selected with
  # the environment variable $OBSERVATORY.
  # user: The user to connect to the node with SSH.
  # host: The hostname or IP of the node.
  # port: The port of the flicamera actor.
  # docker-client: The address to the Docker daemon running on the node.
  # docker-uid, docker-gid: User and group that run the container (optional).
  # category: A string to group similar groups of flicamera instances.
  # power: Overrides values of the general power section for this node.
  nodes:
      APO:
          gfa1:
              user: sdss
              host: sdss-gfa1
              port: 19995
              docker-client: tcp://sdss-gfa1:2375
              docker-uid: 2005
              docker-gid: 3005
              category: gfa
              power:
                  device: nuc1
          fvc:
              user: sdss
              host: sdss-fvc
              port: 19995
              docker-client: tcp://sdss-fvc:2375
              category: fvc
              power:
                  device: null
                  command:
                      poweron: fvc nuc on
                      poweroff: fvc nuc off
      LCO:
          gfa1:
              user: sdss
              host: sdss-gfa1
              port: 19995
              docker-client: tcp://sdss-gfa1:2375
              category: gfa
              power:
                  device: nuc1

  # Actor and commands used to power cycle the nodes. The device of the node is
  # added at the end of the command, unless it is null.
  power:
      actor: jaeger
      command:
          poweron: power on
          poweroff: power off

  # List of volumes that will be mounted in the container. The syntax is the
  # same as for the Docker --mount option.
  volumes:
      data:
          driver: local
          opts:
              type: nfs
              o: nfsvers=4,addr=sdss-hub,rw
              device: :/data


.. toctree::
  :maxdepth: 2
  :hidden:

  commands
  Low-level reference<api>
  changelog

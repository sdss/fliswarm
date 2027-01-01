# Changelog

## Next release

### ⚙️ Engineering

* Update `uv_build` to 0.14, which does not use the GNU-style tar headers deprecated by PyPI in the source distribution.

## 0.8.0 - January 1, 2027

### 💥 Breaking changes

* [#5](https://github.com/sdss/fliswarm/pull/5): Require Python 3.12 or later.

### 🔧 Fixed

* Fix the `reboot` command:
  * `reboot --hard` uses the current `jaeger` commands, and switches the computers of `gfa6` and the FVC instead of their cameras. Configuration files outside the package need the same changes in the `power` sections.
  * `reboot` always finishes, does not report an error when the SSH command succeeds, and uses `reboot_command` from the configuration file.
* A node that fails does not affect the others:
  * The actor starts if a node is on but its Docker daemon is not running.
  * `reconnect` connects to all the other cameras if a node or a camera fails. The command still fails.
* Handle cameras that disconnect. `talk` finishes, reporting an error for that camera, instead of waiting forever, and the device is not considered connected any more.
* Fix `reconnect` failing because of timeouts:
  * The containers are removed without blocking the actor. Before, the ping to the other nodes could time out, and they were reported as not responding.
  * Increase the timeout of the requests to the Docker daemons from 3 to 30 seconds. It can be changed with `docker_timeout` in the configuration file.
* Report when a running container is removed, and remove also other containers that use the same image when it comes from a registry.
* Nodes that are not in `enabled_nodes` can be used after enabling them.
* Allow selecting nodes with `--category` if some of them do not have a category.
* Report the failures of the commands:
  * `talk` fails if the command does not succeed in any of the cameras. If only some of them fail it still succeeds, so that guiding continues with the others.
  * `reconnect` fails if a container is not running afterwards, if a camera does not connect, or if no enabled node matches the selection.
  * `reboot --hard` still powers on all the nodes if it could not power off some of them, but fails only at the end, and reports which nodes failed.
* `status` outputs the `node` keyword also for the nodes that were off when the actor started.
* Use an integer for the timeout of `ping` at LCO, since some versions do not accept decimals.
* Fix the help of `reconnect --force`. The option recreates the volumes, and the containers are always recreated.
* Fix the example of the configuration file and the commands in the documentation.

### ⚙️ Engineering

* [#5](https://github.com/sdss/fliswarm/pull/5): Prepare the repository for AI-assisted development.
  * Add `AGENTS.md` with instructions for developers and AI agents.
  * Check the types with `ty` in CI.
  * Add a test suite that runs the actor against simulated nodes, including tests for the known bugs.
  * Update the workflows, which now use the versions in the lockfile.
  * Split the development dependencies in the groups `dev`, `docs`, and `test`.
  * Add the project links to the package metadata.
  * Use the same structure for all the releases in the changelog.
  * Update the lockfile to the latest versions of the dependencies.
  * Support Python 3.15.

## 0.7.0 - August 17, 2026

### ✨ Improved

* Improve handling of network mode and ports when creating a container.
* Support setting UID and GID in container.

### 🔧 Fixed

* Support different flavours of `ping` at APO and LCO.

## 0.6.1 - November 1, 2025

### ✨ Improved

* Allow multiple retries when reconnecting a device.

## 0.6.0 - July 29, 2025

### 💥 Breaking changes

* Require Python 3.10 or later.

### ⚙️ Engineering

* Use `uv` for package management.
* Support Python 3.13.
* Update workflows.

## 0.5.0 - December 22, 2023

### 🔧 Fixed

* Prevent `OSError` when restarting a device.

### ⚙️ Engineering

* Support 3.12.
* Lint using `ruff`.

## 0.4.0 - December 24, 2022

### ✨ Improved

* Bind `/dev/bus/usb` in the container, which ensures the camera can be connected without having to restart the container.
* Increase CPU and memory allocation in the container.
* APO now mounts `/data` from `sdss5-hub`.

## 0.3.1 - September 11, 2022

### ✨ Improved

* Re-enabled GFA1 and 6 for APO.

## 0.3.0 - June 10, 2022

### 🚀 New

* Allow to use `force=True` when stopping or running a container.
* Allow to force enabling a node that's not in `enabled_nodes`.
* Add cameras and nodes for LCO.

### ✨ Improved

* Disabled GFA1 and 6 for APO.
* Use `nfsvers=4` for `/data` volume.

### ⚙️ Engineering

* Some engineering improvements.

## 0.2.0 - December 14, 2021

### 🚀 New

* [#1](https://github.com/sdss/fliswarm/issues/1): Implement NUC reboot commands.

### ✨ Improved

* Nodes are now organised by observatory.
* Default image name is not `sdss/flicamera:latest`.
* Add option to start `fliswarm` with only certain nodes from the CLI.
* Run containers with `network="host"` to allow instances of FLIcamera access to Tron.
* Initial operations testing at APO.

## 0.1.0 - November 11, 2020

### 🚀 New

* Initial version.

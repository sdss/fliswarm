# AGENTS.md

## Mission

`fliswarm` manages the computers that run the guide (GFA) and fibre viewing (FVC) cameras of SDSS-V. Each camera is connected to its own computer (a NUC, called a *node* here), which runs the [flicamera](https://github.com/sdss/flicamera) actor in a Docker container. `fliswarm` creates the volumes and containers in the nodes through their Docker daemons, connects to each `flicamera`, forwards commands to one or several of them at the same time, and relays their replies. It can also reboot or power cycle the nodes. It runs at both APO and LCO as a [CLU](https://github.com/sdss/clu) legacy actor that exposes commands and SDSS-style keywords over TCP/IP and that is connected to Tron.

`fliswarm` is an `asyncio` application. All the guide and FVC exposures go through it, so if it fails the telescope cannot guide and the robots cannot be reconfigured. Reliability matters more than convenience.

Keep changes small, correct, and consistent with the existing architecture. Prefer the least invasive fix that preserves the behaviour of the actor and the CLI.

## Project structure

- `fliswarm/__main__.py` — The `fliswarm` command line interface (`click`), used to start and stop the actor as a daemon.
- `fliswarm/actor.py` — The `FLISwarmActor` class. On start it connects to the nodes and to the `flicamera` devices whose container is running. It also runs the `status` command every five minutes.
- `fliswarm/commands.py` — The actor commands (`status`, `reconnect`, `reboot`, `talk`, `enable`, `disable`, `simulate`).
- `fliswarm/node.py` — The `Node` class: ping, connection to the Docker daemon, containers, and volumes.
- `fliswarm/device.py` — The `FlicameraDevice` class: TCP connection to a `flicamera` actor, which uses the CLU JSON protocol. It matches the replies with the command that originated them and adds the name of the camera as the first value of each keyword.
- `fliswarm/tools.py` — Helpers: selection of nodes, pool of command IDs, and subprocesses.
- `fliswarm/etc/fliswarm.yaml` — Configuration file, for both observatories.
- `tests/` — `pytest` tests, one module per module of the package. They run the real code of `fliswarm` and CLU against simulated nodes.
  - `simulation.py` — The simulated nodes (`SimulatedNode`), with their Docker daemon and `flicamera` actor, Tron, and the event loop with simulated time (`SimulatedLoop`).
  - `conftest.py` — The fixtures that connect `fliswarm` to the simulation and that block the network and the subprocesses.
  - `helpers.py` — Functions to send commands to the actor and to read the replies, and the decorators `at_lco` and `at_both`.
  - `markers.py` — `bug("reason")` marks a test that describes the correct behaviour but that fails due to a known bug.
- `docs/sphinx/` — Sphinx documentation.
- `pyproject.toml` — Package configuration, dependencies, and `ruff`, `ty`, and `pytest` settings. Dependencies are managed with `uv` (`uv.lock`).

## Working rules

- Preserve backwards compatibility of the configuration file, the actor commands and their options, and the actor keywords unless a task explicitly requires a breaking change. [jaeger](https://github.com/sdss/jaeger) takes the FVC images with `talk -c fvc expose` and reads the last value of `filename`, and it monitors the temperature of the GFAs with the `status` keyword. `cherno` exposes the GFAs and uses `filename_bundle`.
- The keywords are defined in [actorkeys](https://github.com/sdss/actorkeys) (`python/actorkeys/fliswarm.py`, branch `sdss5`), not in this repository. New or modified keywords, including those that come from `flicamera`, must be changed there too, or Tron will not parse them.
- Do not run the actor or any code that connects to the nodes unless explicitly asked. `reconnect` removes the containers in use, which interrupts the exposures, and `reboot` restarts computers. Without `--names` or `--category` both apply to **all** the enabled nodes.
- Never change the logic that removes containers or volumes, or that reboots or powers off nodes, without calling it out explicitly.
- A node that is off or not responding is normal. It must not affect the other nodes or prevent the actor from starting.
- Keep the code compatible with both observatories. `$OBSERVATORY` (`APO` or `LCO`) selects the section of the configuration file, and the options of `ping` are different. Site-specific values belong in the configuration file, not in the code.
- Do not block the event loop. The Docker client is synchronous: call it with `Node._run`, which uses an executor.
- The containers run an image from a local registry, so their image name has the registry as a prefix (`sdss-hub:5000/sdss/flicamera:latest`), while `image` in the configuration file does not.
- The code of CLU matters to understand this package, in particular `clu.device.Device`, `clu.command.Command`, and the parent and child commands. A child command does not finish its parent.
- `numpy` is not used directly. It is pinned in the dependencies because newer versions cannot be installed at LCO. Do not remove the pin.
- Avoid unrelated refactors or broad cleanup in the same patch.
- Add or update tests for any bug fix or feature change that affects runtime behaviour. Tests must not require Docker, Tron, or access to the network.
- New and changed code should aim for full test coverage. This is not a blocking requirement, but uncovered lines in a change should be the exception, and the overall coverage should not decrease.
- Keep tests fast and independent of each other.
- When fixing a bug that has a test marked with `bug()`, remove the mark. The mark is strict, so the test fails if the bug is fixed and the mark remains. The other tests describe the current behaviour: if a change breaks one, decide whether the change in behaviour is intended, and call it out.
- The tests follow the same formatting, linting, and type checking rules as the package, locally and in CI.
- Match the surrounding style and naming conventions of the file being edited.
- New Python files start with the same header as the existing files, followed by `from __future__ import annotations`.
- `fliswarm` requires Python 3.12 or newer, and is tested up to Python 3.15.
- Add dependencies with `uv add` (or `uv add --group <group>`) and keep `uv.lock` in sync. Do not upgrade unrelated packages in the lockfile. If a dependency of the documentation changes, update also `docs/sphinx/requirements.txt`, which is what Read the Docs uses.
- In the actor commands, report to the user through the command (`command.info()`, `command.warning()`, `command.fail()`, etc.) Every command must end with `command.finish()` or `command.fail()`, or the actors that are waiting for it will hang.
- Prefer to update the Sphinx documentation for usage and library changes. Use the `README.md` file for installation instructions and high-level descriptions.

### Git and GitHub workflow

- Do not commit or push anything without explicit permission.
- Unless explicitly asked, commit the changes directly to main, but do not commit and push in one action, since the user may change their mind and want to open a PR with the just committed changes.
- Try to follow the 72/80 rule for commit messages. It's OK to go a bit over 72 (but ideally no more than 80 characters) if necessary for clarity.
- Keep PR titles reasonably short (ideally no more than 60 characters but more if needed for clarity).
- Use the `gh` CLI for all GitHub interactions.
- When asked to work on an issue, assign it to the user, and create a branch prefixed with the type and issue number (for example `fix/42-short-description` or `feat/42-short-description`).
- Reference the issue number in commit messages, and include `Closes #42` (or `Fixes #42`) in the PR description so that GitHub links and closes the issue on merge.

### Maintaining the CHANGELOG.md file

- The second level header is the release version, in the format `## <version> - <release-date>` (for example `## 0.7.0 - August 17, 2026`). Possible subsections, in this order, are:
  - `### 💥 Breaking changes` for breaking changes.
  - `### 🚀 New` for new features.
  - `### ✨ Improved` for improvements on existing features.
  - `### 🔧 Fixed` for bug fixes.
  - `### ⚙️ Engineering` for behind-the-scenes changes that do not affect the user (packaging, linting, build system, etc.)
- Changes to the currently untagged version go under `## Next release`.
- Use `*` for the list items, as in the rest of the file.
- When opening a PR for a change, the change must be preceded by a link to the PR in the format `* [#<PR-number>](https://github.com/sdss/fliswarm/pull/<PR-number>): <text describing the change>`. Use full links, not bare `#<PR-number>` references. If a change comes from several PRs, link all of them, separated by commas.
- If a PR has multiple changes in the same subsection, list the PR once followed by a nested list with one sub-item per change.
- Keep the entries short, with items with PR numbers on top and ordered by PR.
- Always keep the Markdown files properly formatted and linted. Do not hard-wrap lines.

### Tagging

- When asked to tag, always confirm with the user if you do not receive a tag version or a semantic part to update (for example `Tag a new minor version`). The tag name should NOT be prefixed by a `v`. Update the version in `pyproject.toml` (and `uv.lock`), and update `CHANGELOG.md` by converting the `Next release` section to the released format. Commit as `Release <version>`.
- After tagging and pushing, bump the version to the next alpha release using PEP 440 format (e.g., from `0.7.0` bump to `0.7.1a1`) with a commit message `Bump version to <version>`. Do not add the `Next release` header in the `CHANGELOG` until the first change.
- Pushing a tag triggers the release workflow, which creates the GitHub release from `CHANGELOG.md` and publishes the package to PyPI as `sdss-fliswarm`. The workflow does not support pre-release tags (for example `0.8.0a1`).

## Validation commands

Run the smallest relevant validation for the scope of the change. Typical commands:

- `uv run pytest`
- `uv run ruff check .`
- `uv run ruff format --check .`
- `uv run ty check`
- `uv run --group docs sphinx-build -b html docs/sphinx docs/sphinx/_build/html` (if the documentation changed)

`ty` also checks `docs/` and `noxfile.py`, so install all the groups first with `uv sync --all-groups`.

If a `ty` diagnostic cannot be fixed, silence it on that line with `# ty: ignore[<rule>]` and a comment explaining why.

### How the tests work

- The `observatory` fixture, which all the tests use, has the simulated nodes. Use it to change their state (`observatory["gfa1"].is_on = False`, `.docker.state = "down"`, `.camera.accepts_connections = False`), to define the replies of a camera (`.camera.replies["expose"] = [(">", {}), (":", {})]`), and to check what happened (`.docker.log`, `.camera.received`, `observatory.shell`, `observatory.tron.sent`).
- The `actor` fixture is a running actor connected to all the cameras, with the configuration file of the package. `new_actor` is the same but not started. Send commands with `await send(actor, "status")` and read the values of a keyword with `get(actor, "node")`.
- The tests run at APO by default. Use `@at_lco` or `@at_both` to change it. `$OBSERVATORY` is not needed.
- Waiting takes no real time: when there is nothing to run, the event loop jumps to the next event. Use `asyncio.sleep()` in the tests to let the time pass.
- The simulated Docker daemon has only what `fliswarm` uses, and follows the behaviour of the real one (for example, the image in the `ancestor` filter needs the registry). If the code starts using something else, add it there.
- List the known bugs with `uv run pytest -rx`, and see why they fail with `uv run pytest --runxfail`.

## Before finishing

- Verify the relevant checks pass before claiming completion.
- Summarise the verification commands and outcomes in the final response.
- Keep commit messages and PR summaries focused on the behaviour that changed.

## Communication expectations

- Be explicit about assumptions when something is ambiguous.
- Call out risk or edge cases when a fix changes observable behaviour, especially anything that affects the exposures or the power of the nodes.
- If a task is blocked by missing context, ask for the required information instead of guessing.

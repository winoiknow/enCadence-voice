# Shared test for the three parts

Checks that s2s, the Device Tools Server and speaker-id follow the shared rules in [API.md](../API.md). It starts each one as its own
program with empty, temporary data, and talks to it only over the network, as the console will. It never touches a running installation.

What each part does with its own items, for example that a blocked phone really stops, is tested in that part's repository.

`test_console_with_parts.py` runs the console's own code against all three. The console's other tests are in `console/` and need no parts,
only `requirements.txt`, pytest and pytest-xdist: `python -m pytest tests/console -n 4`.

## Run it

The repositories `speech2speech` and `Device-Tools-Server` must be next to this folder. Each part runs with its own Python:

```sh
export S2S_PYTHON=…       # has speech2speech installed
export SPEAKER_PYTHON=…   # has speaker-id/requirements.txt; no voice model needed. Default: the same as S2S_PYTHON
export TOOLS_PYTHON=…     # has Device-Tools-Server/requirements.txt
python -m pytest tests --ignore=tests/console -n 3 --dist loadgroup      # needs pytest, pytest-xdist and httpx
```

A part whose Python isn't set is skipped. Set `REQUIRE_ALL=1` to make that a failure.

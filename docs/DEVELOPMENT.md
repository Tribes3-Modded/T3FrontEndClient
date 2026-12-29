# Development and releases

Player downloads are published as complete GitHub Release assets. See [player release verification](PLAYER-RELEASES.md). Cooked assets remain outside Git history and travel with their exact versioned player package.

Use Python 3.13. Install test dependencies with `python -m pip install -r requirements-dev.txt`. Run `python tools/check_source.py` and `python -m unittest discover -s . -p "test_*.py" -v`. These checks use synthetic data and loopback HTTP fixtures; they do not launch the original game.

Clone the paired repository alongside this checkout. Both repositories keep the shared modules
listed in `shared-contracts.json` so each source checkout can run tests and package its own files.
The SHA-256 pins identify the exact copies reviewed for a coordinated change. Keep the tracked LF
bytes and update both copies and pins together.

Repository CI checks its own pins. Before handing off a paired change, check both inventories and
their files with `python tools/check_source.py --peer ../T3BackEndServer`. The paired check requires the
same paths, pins, and bytes in both checkouts. Running clients and hosts negotiate compatibility
through release versions, protocol versions, and capabilities.

Use a feature branch for a fix, commit its focused tests and validation scope, and open a PR when review is useful. Record source commit IDs for both repositories in each release's provenance. Do not edit an installed package as the only copy of a fix.

The original Steam installation, verified host/client content packages, portable Python/Tk runtime, UE4SS binaries, cooked map payloads, TLS keys and populated configuration stay outside Git. Existing builders consume explicitly supplied verified package paths and SHA-256 manifests. Some historical default paths still refer to the research workstation; provide explicit --source/--output paths. The Windows desktop builder also expects its external runtime-sources prerequisites. This is a source baseline, not a fresh game installation or a claim that a clone alone can launch a match.

The backend builder requires both an external host package and matching frontend package. Matching cooked-map fingerprints, protocol versions and native qualification are release requirements. GitHub source checks do not deploy either component.

## Map boundaries

The proposed `boundary_layer` geometry and its authoring validator are described in the
[backend boundary contract](https://github.com/Tribes3-Modded/T3BackEndServer/blob/test/docs/BOUNDARY_LAYER.md#geometry-map-data).
The Starter displays match warnings from the host and uses the advertised
`boundaryDefault` and `boundaryOverridesEnabled` fields for lobby controls.
The draft review and override qualification are tracked separately.
[Backend #111](https://github.com/Tribes3-Modded/T3BackEndServer/issues/111) · [Starter #97](https://github.com/Tribes3-Modded/T3FrontEndClient/issues/97)

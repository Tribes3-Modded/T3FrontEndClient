"""Put a verified Clan Wars release and its signed updates in a Windows-only ZIP."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_clan_wars_client import CLIENT
from build_linux_client import file_sha
from map_sync import overlay
from map_sync_contract import map_catalog
from starter_update import DIRECT_CHANNEL, INDEX, decode_index, encoded
from tools.verify_player_release import safe_name


OPENER = "Clan Wars 3 Client.exe"
PREVIOUS_OPENER = "Clan Wars - Windows.exe"
MANIFEST = CLIENT + "package-manifest.json"
INVITATION = CLIENT + "group-invitation.json"


def build(source, source_proof, output, feed, *, catalog_path=None, asset_roots=(), map_objectives=None):
    proof = json.loads(source_proof.read_bytes())
    if (source.stat().st_size, file_sha(source)) != (proof["bytes"], proof["sha256"]):
        raise ValueError("The source ZIP differs from its verified release.")
    signed = decode_index((feed / INDEX).read_bytes(), channel=DIRECT_CHANNEL)
    if output.exists():
        raise FileExistsError(output)
    partial = output.with_suffix(".zip.partial")
    with ZipFile(source) as original:
        manifest = json.loads(original.read(MANIFEST))
        catalog = map_catalog(manifest)
        rows = {row["path"]: row for row in manifest["files"]}
        files = signed["files"]
        frozen = {name for names in manifest["map_runtime"].values() for name in names}
        if (signed["revision"] < manifest["starter_update_revision"] or frozen & files.keys()
                or not set(manifest["starter_update_files"]) <= files.keys() <= rows.keys()):
            raise ValueError("The signed feed does not match this client package.")
        members = set(original.namelist())
        runtime = {MANIFEST, INVITATION} | {CLIENT + name for name in rows}
        if members == runtime | {OPENER, CLIENT}:
            opener = OPENER
        elif members == runtime | {PREVIOUS_OPENER, "START HERE.txt", "Clan Wars - Linux.sh"}:
            opener = PREVIOUS_OPENER
        else:
            raise ValueError("Unexpected source package layout.")
        launcher = original.read(opener)
        invitation = original.read(INVITATION)
        if not launcher.startswith(b"MZ"):
            raise ValueError("The source does not include the Windows opener.")
        changed = {}
        for name, row in files.items():
            if rows[name] != dict(row, path=name):
                data = (feed / ("starter-file-" + row["sha256"] + ".bin")).read_bytes()
                if (len(data), hashlib.sha256(data).hexdigest()) != (row["bytes"], row["sha256"]):
                    raise ValueError(f"Signed update failed verification: {name}")
                changed[name] = data
                rows[name] = dict(row, path=name)
        map_sources = {}
        if catalog_path is not None:
            remote = json.loads(catalog_path.read_bytes())
            cooked, map_sources, catalog, definitions = overlay(manifest, remote)
            rows = {name: row for name, row in rows.items() if not name.startswith("content/")} | cooked
            manifest.update(community_maps=remote["community_maps"], map_definitions=definitions,
                            shared_content=remote["shared_content"],
                            map_runtime={name: manifest["map_runtime"].get(name, []) for name in catalog})
        if map_objectives is not None:
            host = json.loads((map_objectives / "package-manifest.json").read_bytes())
            for row in host["files"]:
                name = row["path"]
                parts = safe_name(name).parts
                if (len(parts) == 3 and parts[0] == "lua" and parts[1] in catalog
                        and parts[2] == "objectives.lua" and (map_objectives / name).is_file()):
                    data = (map_objectives / name).read_bytes()
                    if (len(data), hashlib.sha256(data).hexdigest()) != (row["bytes"], row["sha256"]):
                        raise ValueError(f"Map objective descriptor failed verification: {name}")
                    changed[name] = data
                    rows[name] = row
        manifest.update(files=list(rows.values()), starter_update_revision=signed["revision"],
                        starter_update_files=sorted(files))
        if map_catalog(manifest) != catalog:
            raise ValueError("The Windows package changed a map fingerprint.")
        with ZipFile(partial, "x", ZIP_DEFLATED, compresslevel=1) as archive:
            archive.writestr(OPENER, launcher)
            archive.mkdir(CLIENT)
            archive.writestr(INVITATION, invitation)
            for index, name in enumerate(rows, 1):
                safe_name(name)
                if name in changed:
                    archive.writestr(CLIENT + name, changed[name])
                else:
                    origin = map_sources.get(name, name)
                    if origin is None:
                        asset = rows[name]["sha256"] + ".asset"
                        path = next((root / asset for root in asset_roots if (root / asset).is_file()), None)
                        if path is None:
                            raise FileNotFoundError(f"Missing verified map payload: {name}")
                        payload = path.open("rb")
                    else:
                        payload = original.open(CLIENT + origin)
                    with payload as old, archive.open(CLIENT + name, "w") as new:
                        while chunk := old.read(4 * 1024**2):
                            new.write(chunk)
                if index % 2000 == 0:
                    print(f"Packed {index:,}/{len(rows):,} client files", flush=True)
            archive.writestr(MANIFEST, encoded(manifest))

    with ZipFile(partial) as archive:
        names = archive.namelist()
        expected = {OPENER, CLIENT, MANIFEST, INVITATION} | {CLIENT + name for name in rows}
        if (names[:2] != [OPENER, CLIENT] or set(names) != expected
                or len(names) != len({name.casefold() for name in names})):
            raise ValueError("Unexpected Windows package layout.")
        if (archive.read(OPENER) != launcher or archive.read(MANIFEST) != encoded(manifest)
                or archive.read(INVITATION) != invitation):
            raise ValueError("The opener, invitation, or manifest changed in the output ZIP.")
        for name, row in rows.items():
            entry = archive.getinfo(CLIENT + name)
            with archive.open(entry) as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if (entry.file_size, digest) != (row["bytes"], row["sha256"]):
                raise ValueError(f"ZIP member failed verification: {name}")
    partial.rename(output)
    return dict(archive=output.name, bytes=output.stat().st_size, sha256=file_sha(output),
                windows_opener=OPENER, starter_revision=signed["revision"],
                maps=len(catalog), verified_members=len(names) - 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "source-proof", "output", "feed", "proof"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--assets", type=Path, action="append", default=[])
    parser.add_argument("--map-objectives", type=Path)
    args = parser.parse_args()
    result = build(args.source, args.source_proof, args.output, args.feed, catalog_path=args.catalog,
                   asset_roots=args.assets, map_objectives=args.map_objectives)
    with args.proof.open("xb") as stream:
        stream.write(encoded(result))
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()

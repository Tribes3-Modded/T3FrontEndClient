"""Prepare the optional Starter cosmetics catalog. This tool never uploads assets."""
import argparse
from base64 import b64encode
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import official_skins as skins
import player_profile as profile
from starter_update import encoded, sha


def _members(args):
    if args.models:
        yield 'catalog.json', profile._child(args.models, 'catalog.json')
    for root, folder in ((args.models, 'models'), (args.legacy, 'skins'),
                         (args.champions, profile.CHAMPION_WEAPON_PACK)):
        if root:
            source = profile._child(root, folder)
            if not source.is_dir():
                raise ValueError(f'Missing {folder} directory.')
            for path in source.rglob('*'):
                name = path.relative_to(root).as_posix()
                if profile._child(root, name).is_file():
                    yield name, path
    if args.thumpers:
        for slug in profile.THUMPER_SHA256:
            source = profile._child(args.thumpers, f'{slug}/Cooked')
            if not source.is_dir() or not any(source.iterdir()):
                raise ValueError(f'Missing Thumper cook for {slug}.')
            for path in source.iterdir():
                yield f'{profile.THUMPER_WEAPON_PACK}/{slug}/{path.name}', profile._child(source, path.name)
    if args.materials:
        from skin_materials import verify_studio_materials
        verify_studio_materials(args.materials)
        for name in sorted(skins.MATERIALS):
            yield name, profile._child(args.materials, Path(name).name)
    if args.world_materials:
        from skin_materials import WORLD_PACK, verify_world_materials
        for name in verify_world_materials(args.world_materials):
            yield f'{WORLD_PACK}/{name}', profile._child(args.world_materials, name)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate official skin ID or design field.')
    return result


def _release(args, folder):
    files, total = {}, 0
    designs = {}
    if args.designs:
        designs = json.loads(profile._read(args.designs, 256 * 1024), object_pairs_hook=_unique)
    now = int(time.time())
    index = {'format': skins.DOMAIN, 'channel': args.channel, 'revision': args.revision,
             'issued': now, 'expires': now + 90 * 86400, 'designs': designs, 'files': files}
    for name, source in _members(args):
        data = profile._read(source, skins.file_limit(name))
        total += len(data)
        if total > skins.MAX_TOTAL or len(files) >= skins.MAX_FILES or name in files:
            raise ValueError('Official skin files exceed limits or contain duplicate paths.')
        digest = sha(data)
        files[name] = {'bytes': len(data), 'sha256': digest}
        content = folder / 'files' / digest
        if not content.exists():
            content.write_bytes(data)
    if not designs and not files:
        raise ValueError('Provide a design list, a model library, or a supported cook.')
    skins.validate_index(index, args.channel)
    if 'catalog.json' in files:
        skins.check_previews((folder / 'files' / files['catalog.json']['sha256']).read_bytes(), files)
    return encoded(index), len(designs), len(files), total


# FIX(skin-catalog-rename) #1129: Windows can briefly deny the last move of a completed folder.
# Depends on: staging beside the output and Path.rename refusing an existing destination on Windows.
def _finish_catalog(stage, output):
    for delay in (.05, .1, .2, None):
        if os.path.lexists(output):
            raise FileExistsError(output)
        try:
            stage.rename(output)
            return
        except PermissionError as error:
            if (sys.platform != 'win32' or getattr(error, 'winerror', None) != 5 or delay is None
                    or not stage.is_dir() or os.path.lexists(output)):
                raise
            time.sleep(delay)


def build(args):
    output = args.output.absolute()
    if output.exists() or not output.parent.is_dir():
        raise ValueError('Select a new output directory in an existing parent.')
    if shutil.disk_usage(output.parent).free < skins.MAX_TOTAL + 256 * 1024**2:
        raise ValueError('Insufficient space for the skin catalog build.')
    with TemporaryDirectory(dir=output.parent, prefix='.skin-build-') as temporary:
        stage = Path(temporary) / 'publish'
        folder = stage / 'skins'
        (folder / 'files').mkdir(parents=True)
        payload, designs, count, total = _release(args, folder)
        if args.unsigned:
            (stage / 'unsigned-payload.json').write_bytes(payload)
        else:
            unsigned = Path(temporary) / 'payload.json'
            signature = Path(temporary) / 'signature.bin'
            unsigned.write_bytes(payload)
            subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', '-File',
                            str(ROOT / 'tools/sign_starter_update.ps1'), '-Thumbprint', args.certificate,
                            '-Payload', str(unsigned), '-Signature', str(signature)], check=True)
            index = encoded({'payload': b64encode(payload).decode(),
                             'signature': b64encode(signature.read_bytes()).decode()})
            skins._verified(index, args.channel)
            (folder / (args.channel + '.json')).write_bytes(index)
        _finish_catalog(stage, output)
    status = 'Unsigned rehearsal only' if args.unsigned else 'Signed catalog'
    print(f'{status} | {args.channel} r{args.revision} | {designs} designs | {count} files | {total} bytes')


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--channel', choices=('stable', 'test'), required=True)
    cli.add_argument('--revision', type=int, required=True)
    cli.add_argument('--output', type=Path, required=True)
    cli.add_argument('--designs', type=Path, help='Official design JSON keyed by permanent ID')
    cli.add_argument('--models', type=Path, help='Library containing catalog.json and models/')
    cli.add_argument('--legacy', type=Path, help='Verified library containing skins/')
    cli.add_argument('--champions', type=Path, help='Verified library containing ChampionWeaponSkins/')
    cli.add_argument('--thumpers', type=Path, help='Weapons folder containing both approved Thumper cooks')
    cli.add_argument('--materials', type=Path, help='Cooked SkinStudio/ material directory')
    cli.add_argument('--world-materials', type=Path, help='Cooked WeaponSkinsWorld/ material directory')
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--unsigned', action='store_true', help='Local inventory rehearsal only')
    mode.add_argument('--certificate', help='Thumbprint for the existing Starter signing certificate')
    return cli


if __name__ == '__main__':
    build(parser().parse_args())

"""Cook an isolated Phoenix lobby and package the staged Windows menu for Dev Starter."""
from argparse import ArgumentParser
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from uuid import uuid4

from run_preview import CLIENT_REPO, LOBBY

sys.path.insert(0, str(CLIENT_REPO))
from tools.build_client_release import (MAX_MENU_ARCHIVE_BYTES, MENU_FILES, MENU_SUFFIXES, ReleaseError,
                                        file_sha256, menu_member)


PAKS = 'TribesRecovered/Content/Paks'
SKIP_DIRS = {'saved', 'logs', 'configbackup', 'crashreportclient'}


def cook(project, engine, output):
    """Run the UE Windows development cook without opening an editor."""
    from native_resource_gate import NativeResourceBusy, native_resources
    from owned_native_session import run_owned_job

    if os.name != 'nt':
        raise ValueError('Run the UE Windows cook on Windows.')
    project, engine, output = (Path(p).resolve() for p in (project, engine, output))
    uat = engine / 'Engine/Build/BatchFiles/RunUAT.bat'
    if not uat.is_file() or project.name != 'TribesRecovered.uproject' or not project.is_file():
        raise ValueError('Pass the UE 5.8 installation and the isolated TribesRecovered.uproject.')
    if output.exists() or project.parent == output or project.parent in output.parents:
        raise ValueError('Choose a new cook output folder outside the preview project.')
    # Batch files run under cmd.exe. Reject characters that cmd expands inside a path.
    if any(char in str(path) for path in (project, uat, output) for char in '%!&|<>^"\r\n'):
        raise ValueError('Use input and output paths without cmd.exe metacharacters.')
    args = [str(uat), 'BuildCookRun', f'-project={project}', '-target=TribesRecovered',
            '-platform=Win64', '-clientconfig=Development', '-build', '-cook', f'-map={LOBBY}',
            '-stage', '-pak', '-archive', f'-archivedirectory={output}', '-unattended', '-nop4']
    command = [os.environ.get('ComSpec', 'cmd.exe'), '/d', '/v:off', '/c', 'run-cook.cmd']
    receipts = project.parent / 'Saved/PhoenixRuns'
    receipts.mkdir(parents=True, exist_ok=True)
    artifact = receipts / f'menu-cook-{uuid4().hex}'
    print(f'Cook logs: {artifact}', flush=True)
    try:
        with native_resources(timeout_ms=20000), tempfile.TemporaryDirectory(dir=receipts) as runner:
            script = f'@echo off\ncd /d "{project.parent}"\ncall {subprocess.list2cmdline(args)}\nexit /b %errorlevel%\n'
            (Path(runner) / 'run-cook.cmd').write_text(script, encoding='mbcs', newline='\r\n')
            result = run_owned_job(command, runner, dict(os.environ), artifact, budget=None)
    except NativeResourceBusy as exc:
        raise ValueError('Close or finish the active Unreal session before cooking the menu.') from exc
    if result.get('status') != 'terminal' or result.get('exit_code') != 0:
        raise ValueError(f'Unreal cook did not succeed. See {artifact}.')
    for stage in (output / 'Windows', output / 'WindowsNoEditor', output):
        if all((stage / name.removeprefix('Menu/')).is_file() for name in MENU_FILES):
            return stage
    raise ValueError(f'Unreal finished without the staged menu executable and PAK. See {artifact}.')


def staged_files(stage):
    for root in ('Engine', 'TribesRecovered'):
        for path in sorted((stage / root).rglob('*')):
            relative = path.relative_to(stage)
            if (path.is_file() and path.suffix.lower() in MENU_SUFFIXES
                    and not any(part.casefold() in SKIP_DIRS for part in relative.parts)):
                yield f'Menu/{relative.as_posix()}', path
    if (stage / 'NOTICES.txt').is_file():
        yield 'Menu/NOTICES.txt', stage / 'NOTICES.txt'


def package(stage, output, extra_paks=(), armor_catalog=None):
    """Write a deterministic ZIP of staged menu inputs and optional local armor shards."""
    stage, output = Path(stage).resolve(), Path(output).resolve()
    files = dict(staged_files(stage))
    for pak in map(Path, extra_paks):
        if pak.suffix.lower() != '.pak' or f'Menu/{PAKS}/{pak.name}' in files:
            raise ValueError(f'Expected a new .pak name: {pak.name}')
        files[f'Menu/{PAKS}/{pak.name}'] = pak
    if armor_catalog:
        files[f'Menu/{PAKS}/Phoenix-Cooked-Armor.json'] = Path(armor_catalog)
    if not MENU_FILES <= files.keys() or output.exists():
        raise ValueError('Use a complete Windows staged menu and an unused ZIP path.')
    seen = set()
    for name, path in files.items():
        if path.is_symlink():
            raise ValueError(f'The staged menu member is a link: {name}')
        menu_member(name, stat.S_IFREG, path.stat().st_size, seen)
    with tempfile.TemporaryDirectory(prefix='menu-package-', dir=output.parent) as temp:
        archive = Path(temp) / 'menu.zip'
        with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_STORED) as bundle:
            for name, path in sorted(files.items()):
                member = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
                member.external_attr = (stat.S_IFREG | 0o644) << 16
                with path.open('rb') as source, bundle.open(member, 'w', force_zip64=True) as target:
                    shutil.copyfileobj(source, target, 1 << 20)
        if archive.stat().st_size > MAX_MENU_ARCHIVE_BYTES:
            raise ValueError('Split the cook into smaller menu PAKs before publishing the ZIP.')
        digest = file_sha256(archive)
        archive.rename(output)
    return digest


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    build = commands.add_parser('cook')
    build.add_argument('--project', required=True, type=Path)
    build.add_argument('--engine', required=True, type=Path)
    build.add_argument('--output', required=True, type=Path)
    pack = commands.add_parser('package')
    pack.add_argument('--stage', required=True, type=Path, help='Windows stage containing Engine and TribesRecovered.')
    pack.add_argument('--output', required=True, type=Path)
    pack.add_argument('--extra-pak', type=Path, action='append', default=[])
    pack.add_argument('--armor-catalog', type=Path)
    args = parser.parse_args()
    try:
        if args.command == 'cook':
            print(cook(args.project, args.engine, args.output))
        else:
            print(f'{package(args.stage, args.output, args.extra_pak, args.armor_catalog)}  {args.output.name}')
    except (OSError, ValueError, ReleaseError) as exc:
        parser.exit(2, f'{exc}\n')


if __name__ == '__main__':
    main()

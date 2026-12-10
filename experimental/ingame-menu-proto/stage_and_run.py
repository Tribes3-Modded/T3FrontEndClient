"""TEST-ONLY: stage a private retail game tree and run the in-game menu prototype.

The private tree is built from an existing Starter game install with hardlinks and
junctions, outside the repository and outside the Starter's own sessions folder.
Content/Community and Content/Maps/Community are per-map junctions so a map can be
held out at launch and added while the game runs (step 3).
"""
import argparse
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import uuid

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
from native_resource_gate import NativeResourceBusy, native_resources  # noqa: E402
from owned_native_session import run_owned_job  # noqa: E402

EXE = Path('Topaz/Binaries/Win64/TribesRivals.exe')
MOD = EXE.parent / 'ue4ss/Mods/CommunityLauncher/Scripts/main.lua'
MODE = '/Game/Topaz/Game/BP_TopazGameMode_CTF_Persistent_BotBackfill.BP_TopazGameMode_CTF_Persistent_BotBackfill_C'
MENU_MAP = '/Game/Maps/Active/Drydock/Arena_Drydock_P'
MENU_MODE = '/Script/Engine.GameModeBase'
HOST_CLASSES = ['/Game/UI/Components/Game/WBP_Game_ScoreBar_CTF_FlagIcon.WBP_Game_ScoreBar_CTF_FlagIcon_C']


def junction(link, target):
    link.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(link), str(target)], check=True,
                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)


def hardlink_files(source, target):
    target.mkdir(parents=True, exist_ok=True)
    for item in source.iterdir():
        if item.is_file() and item.suffix.lower() not in ('.log', '.dmp'):
            os.link(item, target / item.name)


def map_folders(content, map_id):
    return [content / 'Community' / map_id, content / 'Maps/Community' / map_id]


def stage(source, game, holdout=()):
    hardlink_files(source, game)
    junction(game / 'Engine', source / 'Engine')
    for name in ('Plugins', 'Assembly'):
        junction(game / 'Topaz' / name, source / 'Topaz' / name)
    hardlink_files(source / 'Topaz', game / 'Topaz')
    binaries = EXE.parent
    hardlink_files(source / binaries, game / binaries)
    junction(game / binaries / 'D3D12', source / binaries / 'D3D12')
    shutil.copytree(source / binaries / 'ue4ss', game / binaries / 'ue4ss',
                    ignore=shutil.ignore_patterns('*.log', '*.dmp'))
    content_src, content = source / 'Topaz/Content', game / 'Topaz/Content'
    hardlink_files(content_src, content)
    for item in content_src.iterdir():
        if item.is_dir() and item.name not in ('Community', 'Maps'):
            junction(content / item.name, item)
    for sub in ('Community', 'Maps'):
        (content / sub).mkdir(parents=True, exist_ok=True)
        for item in (content_src / sub).iterdir():
            if item.is_file():
                os.link(item, content / sub / item.name)
            elif sub == 'Maps' and item.name == 'Community':
                continue
            elif item.name not in holdout:
                junction(content / sub / item.name, item)
    (content / 'Maps/Community').mkdir(parents=True, exist_ok=True)
    for item in (content_src / 'Maps/Community').iterdir():
        if item.name not in holdout:
            junction(content / 'Maps/Community' / item.name, item)


def install_map(source, game, map_id):
    """Simulate a finished download: the map's folders appear in the private tree."""
    for src, dst in zip(map_folders(source / 'Topaz/Content', map_id), map_folders(game / 'Topaz/Content', map_id)):
        junction(dst, src)


def running(image):
    listing = subprocess.run(['tasklist', '/FI', f'IMAGENAME eq {image}', '/FO', 'CSV', '/NH'],
                             capture_output=True, text=True, check=True)
    return any(row and row[0].lower() == image.lower() for row in csv.reader(listing.stdout.splitlines()))


def render(text, values):
    for key, value in values.items():
        text = text.replace('@@' + key + '@@', value)
    if '@@' in text:
        raise RuntimeError('incomplete menu template')
    return text


def lua_string(value):
    return json.dumps(value)


def lua_list(values):
    return '{' + ','.join(json.dumps(v) for v in values) + '}'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True, help='Starter game-install .../game folder')
    parser.add_argument('--session', type=Path, required=True, help='Starter lobby-install session.json')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--seconds', type=int, default=300)
    parser.add_argument('--holdout', action='append', default=[])
    parser.add_argument('--helper', default='static', help='static | module:function for the helper loop')
    parser.add_argument('--clicks', default='', help='TEST-ONLY with --watch: seconds to post left clicks, e.g. 30,35,40')
    parser.add_argument('--watch', action='store_true', help='TEST-ONLY: log window z-order and capture the game window once a second')
    parser.add_argument('--resx', type=int, default=1600)
    parser.add_argument('--resy', type=int, default=900)
    # A plain engine mode: no CTF match, so no 30 s Prepare loading screen, match music or CTF HUD.
    parser.add_argument('--mode', default=MENU_MODE, help='menu map game mode')
    args = parser.parse_args()

    for image in ('TribesRivals.exe', 'TribesRecovered.exe', 'UnrealEditor.exe'):
        if running(image):
            raise SystemExit(f'{image} is running; not starting.')
    out = args.out.resolve() / time.strftime('run-%Y%m%d-%H%M%S')
    out.mkdir(parents=True)
    game, profile, exchange = out / 'game', out / 'profile', out / 'exchange'
    exchange.mkdir()
    t = time.monotonic()
    stage(args.source.resolve(strict=True), game, set(args.holdout))
    print(f'STAGED|{time.monotonic() - t:.1f}s|{out}', flush=True)
    ini = profile / 'Saved/Config/Windows/Engine.ini'
    ini.parent.mkdir(parents=True)
    ini.write_text(f'[/Script/EngineSettings.GameMapsSettings]\nGameDefaultMap={MENU_MAP}\n'
                   f'GlobalDefaultGameMode={args.mode}\nLocalMapOptions=?game={args.mode}\n', encoding='ascii')
    argv = json.loads(args.session.read_bytes())['argv']
    replacements = {'-UserDir=': str(profile), '-abslog=': str(out / 'game.log'),
                    '-REAResearchScope=': uuid.uuid4().hex}
    argv = [next((p + v for p, v in replacements.items() if a.startswith(p)), a) for a in argv]
    argv[0] = str(game / EXE)
    argv += ['-windowed', f'-ResX={args.resx}', f'-ResY={args.resy}', '-NoVSync']
    events = out / 'events.txt'
    (game / MOD).write_text(render((HERE / 'menu.lua').read_text(encoding='utf-8'), {
        'EVENTS': lua_string(events.as_posix()), 'EXCHANGE': lua_string(exchange.as_posix()),
        'HOST_CLASSES': lua_list(HOST_CLASSES)}), encoding='utf-8')
    (out / 'argv.json').write_text(json.dumps(argv, indent=1))

    if args.helper == 'static':
        from helper import StaticHelper as Helper
    else:
        module, name = args.helper.split(':')
        Helper = getattr(__import__(module), name)
    helper = Helper(exchange, game=game, source=args.source.resolve(), out=out)
    cancel = out / 'cancel.json'
    env = dict(os.environ, SteamAppId='2687970', SteamGameId='2687970')
    result = {}
    try:
        gate = native_resources(timeout_ms=0)
        gate.__enter__()
    except NativeResourceBusy:
        raise SystemExit('GATE_BUSY: another session holds the native resource gate; not waiting.')
    try:
        print('GATE_TAKEN', flush=True)
        # TEST-ONLY: window z-order log for the splash timing investigation.
        watcher = None if not args.watch else subprocess.Popen(
            [sys.executable, str(HERE / 'winwatch.py'), '--out', str(out / 'windows.txt'),
             '--stop', str(out / 'watch-stop'), '--clicks', args.clicks],
            creationflags=subprocess.CREATE_NO_WINDOW)
        launched = time.monotonic()
        worker = threading.Thread(target=lambda: result.update(run_owned_job(
            argv, game, env, out / 'execution', args.seconds, cancel)))
        worker.start()
        seen = 0
        try:
            while worker.is_alive():
                if events.is_file():
                    lines = events.read_text(errors='replace').splitlines()
                    for line in lines[seen:]:
                        print(f'EVENT|{time.monotonic() - launched:6.1f}s|{line}', flush=True)
                        helper.on_event(line)
                    seen = len(lines)
                helper.tick()
                time.sleep(0.25)
        except KeyboardInterrupt:
            pass
        finally:
            if worker.is_alive():
                cancel.write_text(json.dumps({'cancel': True, 'reason': 'prototype run ended'}))
            worker.join(60)
            (out / 'watch-stop').write_text('game ended')
            try:
                watcher and watcher.wait(5)
            except subprocess.TimeoutExpired:
                watcher.kill()
            if hasattr(helper, 'close'):
                helper.close()
    finally:
        gate.__exit__(None, None, None)
    print('GATE_RELEASED', flush=True)
    print('RESULT|' + json.dumps({k: result.get(k) for k in ('status', 'exit_code', 'elapsed_seconds',
                                                            'job_active_processes_after_cleanup')}), flush=True)


if __name__ == '__main__':
    os.chdir(HERE)
    sys.path.insert(0, str(HERE))
    main()

"""Check the source inventory and paired protocol copies without starting a game."""
import argparse,ast,hashlib,json,os,re,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
EXCLUDE={'.git','.venv','__pycache__','.test-tools','.pytest_cache'}
BINARY={'.exe','.dll','.pyd','.pak','.sig','.zip','.uasset','.uexp','.ubulk','.dmp','.key','.pem','.pfx','.p12'}
SECRET=re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}')
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def verify_peer_pins(peer, local_pins):
    peer_contract = json.loads((peer / 'shared-contracts.json').read_bytes())
    if peer_contract['format'] != 1:
        raise ValueError('Unsupported paired shared-contracts.json format.')
    peer_pins = peer_contract['files']
    missing = sorted(local_pins.keys() - peer_pins.keys())
    extra = sorted(peer_pins.keys() - local_pins.keys())
    if missing or extra:
        raise ValueError(f'Paired contract paths differ. Missing from peer: {missing}. Only in peer: {extra}.')
    for name, expected in local_pins.items():
        if peer_pins[name] != expected:
            raise ValueError('Paired contract pin differs: ' + name)
    return peer_contract


# Files shipped as standalone scripts as well as in the launcher/host Lua tree.
# Keep the inventory even for mirrors discovered by name, so a deletion fails.
COMMON_MIRRORS = {'flag_markers', 'flag_projection', 'asset_pack_shapes'}
HOST_MIRRORS = COMMON_MIRRORS | {'energy_regen', 'flag_capture', 'lift_zones'}
STARTER_MIRRORS = COMMON_MIRRORS | {'spectator_client', 'spectator_materials'}

# Standalone module, factory in the live script, blank lines before its closing
# delimiter. Only these wrappers are packaging. Compare the entire body as bytes.
HOST_FACTORIES = (
    # FIX(host-turret-copies) #607 (Starter) and #800 (backend)
    # Depends on: both checkers compare the complete turret factory in each host checkout.
    ('base_turrets', 'baseKitTurretFactory', 1),
    ('flag_return', 'flagReturnFactory', 1),
    ('flag_thrower_guard', 'flagThrowerGuardFactory', 1),
    ('grenade_launcher', 'grenadeLauncherFactory', 0),
    ('player_team_owner', 'playerTeamOwnerFactory', 1),
    ('retail_base_teams', 'retailBaseFactory', 0),
    ('spawn_ready', 'spawnReadyFactory', 1),
    ('spectator_host', 'spectatorHostFactory', 1),
)
STARTER_FACTORIES = (
    ('arc_trace', 'arcTraceFactory', 0),
    ('flag_release_handoff', 'flagReleaseFactory', 0),
    ('heavy_bolt_visual', 'heavyBoltVisualFactory', 0),
    ('projectile_launch_visual', 'projectileLaunchVisualFactory', 0),
    ('weapon_input', 'weaponInputFactory', 2),
)


def verify_runtime_copies(root):
    """Read only this checkout's sources, including when it is the --peer."""
    host = (root / 'host/lua').is_dir()
    lua = root / ('host/lua' if host else 'lua')
    fixes = root / 'runtime-fixes'
    mirrors = HOST_MIRRORS if host else STARTER_MIRRORS
    # Snowblind's original weather is embedded in a composite. The Starter's
    # lua/snowblind_weather.lua is a compatibility loader, not that composite.
    overlap = {p.stem for p in fixes.glob('*.lua') if (lua / p.name).is_file()}
    for stem in sorted(mirrors | (overlap - {'snowblind_weather'})):
        source = fixes / (stem + '.lua')
        target = lua / source.name
        if source.read_bytes() != target.read_bytes():
            raise ValueError(f'Runtime copies differ: {source} and {target}')

    def embedded(target, data, stem, opening, closing):
        source = fixes / (stem + '.lua')
        body = source.read_bytes()
        marker = opening.encode('ascii')
        # Anchor both ends to complete lines, including a possible first/last line.
        script = b'\n' + data + b'\n'
        block = b'\n' + marker + b'\n' + body + closing.encode('ascii') + b'\n'
        if not body.strip() or data.splitlines().count(marker) != 1 or block not in script:
            raise ValueError(f'Embedded runtime copy differs: {source} in {target} at {opening}')

    live = lua / ('network.lua' if host else 'client.lua')
    data = live.read_bytes()
    factories = HOST_FACTORIES if host else STARTER_FACTORIES
    for stem, factory, gap in factories:
        embedded(live, data, stem, f'local {factory}=(function()', '\n' * gap + 'end)()')
    if not host:
        # FIX(pawn-team-shared) T3BackEndServer#1138: client.lua's pawn_team is the shared module, byte for byte.
        # Depends on: runtime-fixes/pawn_team.lua being the copy the host loads too.
        for stem in ('mission_boundary_warning', 'pawn_team'):
            embedded(live, data, stem, f'-- BEGIN SHARED {stem}.lua', f'-- END SHARED {stem}.lua')
    weather = lua / 'snowblind_weather.lua' if host else fixes / 'snowblind_weather_fingerprint.lua'
    embedded(weather, weather.read_bytes(), 'snowblind_weather',
             'local originalFactory=(function()', '\nend)()')


def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--peer',type=Path);args=p.parse_args()
 count=0
 for directory,dirs,names in os.walk(ROOT):
  dirs[:]=[d for d in dirs if d not in EXCLUDE]
  for name in names:
   path=Path(directory)/name;rel=path.relative_to(ROOT)
   if path.suffix.lower() in BINARY:
    raise ValueError('Non-source artifact in checkout: '+str(rel))
   if path.stat().st_size>=2*1024*1024:
    raise ValueError('Unexpected large source member: '+str(rel))
   raw=path.read_bytes()
   if SECRET.search(raw):
    raise ValueError('Possible credential in '+str(rel))
   if path.suffix in ('.py','.pyw'):ast.parse(raw,filename=str(rel));count+=1
 contract=json.loads((ROOT/'shared-contracts.json').read_bytes())
 if contract['format']!=1:
  raise ValueError('Unsupported shared-contracts.json format.')
 peer_contract=verify_peer_pins(args.peer,contract['files']) if args.peer else None
 for name,expected in contract['files'].items():
  if digest(ROOT/name)!=expected:
   raise ValueError('Update coordinated contract for changed file: '+name)
  if args.peer and digest(args.peer/name)!=expected:
   raise ValueError('Paired source differs: '+name)
 roots=(ROOT,args.peer) if args.peer else (ROOT,)
 for root in roots:
  verify_runtime_copies(root)
 print(f'Gameplay Lua copies verified in {len(roots)} checkout(s).')
 # FIX(shared-map-inventory) #589 (Starter) and #800 (backend)
 # Depends on: release_contract.map_runtime_payload requires all shared Lua files in current source.
 runtime_pins=contract.get('map_runtime')
 if peer_contract is not None and peer_contract.get('map_runtime')!=runtime_pins:
  raise ValueError('Paired map runtime pins differ.')
 sys.path.insert(0,str(ROOT))
 from release_contract import map_runtime_payload
 for root in roots:
  map_runtime_payload(lambda name:(root/name).read_bytes(),runtime_pins,
                      host=(root/'host'/'lua').is_dir())
 print(f'{len(runtime_pins)} shared map runtime files verified.')
 print(f'{count} Python sources parsed; {len(contract["files"])} shared contracts verified; source artifact/credential checks passed.')
if __name__=='__main__':main()

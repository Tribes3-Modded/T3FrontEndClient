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
 runtime_pins=contract.get('map_runtime')
 if peer_contract is not None and peer_contract.get('map_runtime')!=runtime_pins:
  raise ValueError('Paired map runtime pins differ.')
 if runtime_pins is not None:
  sys.path.insert(0,str(ROOT))
  from release_contract import map_runtime_payload
  roots=(ROOT,args.peer) if args.peer else (ROOT,)
  for root in roots:
   map_runtime_payload(lambda name:(root/name).read_bytes(),runtime_pins,
                       host=(root/'host'/'lua').is_dir())
  print(f'{len(runtime_pins)} shared map runtime files verified.')
 print(f'{count} Python sources parsed; {len(contract["files"])} shared contracts verified; source artifact/credential checks passed.')
if __name__=='__main__':main()

"""Verify and compare cooked community maps in two local development bundles.

This read-only comparison does not prove game-protocol compatibility or verify
the installed base game. It is not yet a client/server version handshake.
"""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from community_maps import LEGACY_MAPS, declared_definitions, declared_map_shared, declared_maps, declared_shared_content, shared_owners
from verified_file_cache import MAX_MERGED_HOST_FILES, MAX_PACKAGE_FILES, MAX_PACKAGE_MANIFEST_BYTES
from verified_file_cache import PackageTree, member_size_is
from verified_file_cache import digest as verified_digest


MAPS=LEGACY_MAPS
# Casefolded, like the walked paths below.
SOUND_PACK_CONTENT='content/community/soundpacks/'
# Asset pack models (docs/ASSET_PACKS.md) share the tree the same way and are never map content either.
ASSET_PACK_CONTENT='content/community/assetpacks/'


class CompatibilityError(ValueError): pass


def read_package_manifest(bundle):
    root=Path(bundle).resolve(strict=True)
    with (root/'package-manifest.json').open('rb') as stream: raw=stream.read(MAX_PACKAGE_MANIFEST_BYTES+1)
    if len(raw)>MAX_PACKAGE_MANIFEST_BYTES: raise CompatibilityError('Manifest is too large.')
    manifest=json.loads(raw)
    if not isinstance(manifest,dict): raise CompatibilityError('Invalid package manifest.')
    return root,manifest


def packaged_map_ids(bundle):
    _,manifest=read_package_manifest(bundle)
    try: return declared_maps(manifest)
    except ValueError as exc: raise CompatibilityError(str(exc)) from exc


def inventory(bundle, *, manifest_reader=read_package_manifest, only=None):
    """Check the whole inventory; hash every map's files, or with only=<map id> just that map's and the base's.

    Starting a match needs only the selected map, and hashing all of a large package can outlast the
    Starter's start request on a small host. Every other file is still checked for presence and size."""
    root,manifest=manifest_reader(bundle)
    items=manifest.get('files')
    limit = MAX_PACKAGE_FILES if manifest_reader is read_package_manifest else MAX_MERGED_HOST_FILES
    if not isinstance(items,list) or not 1<=len(items)<=limit: raise CompatibilityError('Invalid manifest inventory.')
    try:
        definitions=declared_definitions(manifest)
        maps=tuple(definitions)
        shared_content=declared_shared_content(manifest,definitions)
        map_shared=declared_map_shared(manifest,definitions)
    except ValueError as exc: raise CompatibilityError(str(exc)) from exc
    if only is not None and only not in definitions: raise CompatibilityError('Map is not in the package: '+str(only))
    runtime=manifest.get('map_runtime')
    if runtime is None:
        runtime={name:[] for name in maps}
    elif not isinstance(runtime,dict) or set(runtime)!=set(maps):
        raise CompatibilityError('Runtime map ownership differs from declared maps.')
    for paths in runtime.values():
        if (not isinstance(paths,list) or any(not isinstance(path,str) for path in paths)
                or len(set(paths))!=len(paths)):
            raise CompatibilityError('Invalid runtime map inventory.')
        for path in paths:
            rel=PurePosixPath(path)
            if (rel.as_posix()!=path or not path.startswith('lua/') or not path.endswith('.lua')
                    or rel.is_absolute() or '..' in rel.parts or ':' in path or '\\' in path):
                raise CompatibilityError('Unsafe runtime map path.')
    groups={name:{} for name in maps};base=None;seen=set();listed=set();expected_content=set()
    # FIX(package-check-no-resolve-per-file) #1328: each map's prefixes once, and one directory listing per folder
    # instead of resolve() per file, which made Start slow on maps with many asset pack files.
    # Depends on: PackageTree.member returning None for links, junctions and unmatched names (they still resolve),
    # and the content census below refusing every link under content/.
    prefixes=[]
    for name in maps:
        definition=definitions[name]
        # Clear/weather levels share one asset family, but retain distinct
        # level identities and include only their own level package files.
        owned=('content/Maps/Community/'+definition.asset_group+'/'+definition.level+'.',
               'content/Community/'+definition.asset_group+'/')
        if definition.shared_group: owned+=('content/Community/'+definition.shared_group+'/',)
        prefixes.append((name,owned,frozenset(runtime[name])))
    tree=PackageTree(root)
    for item in items:
        if not isinstance(item,dict) or not isinstance(item.get('path'),str): raise CompatibilityError('Invalid inventory entry.')
        path=item['path'];rel=PurePosixPath(path)
        normalized=rel.as_posix().casefold()
        if ('\\' in path or rel.is_absolute() or '..' in rel.parts or ':' in path or not rel.parts or normalized in seen):
            raise CompatibilityError('Unsafe or duplicate inventory path.')
        seen.add(normalized)
        listed.add(path)
        owners=[name for name,owned,scripts in prefixes if path.startswith(owned) or path in scripts]
        owners.extend(name for name in shared_owners(path,shared_content,map_shared) if name not in owners)
        if path.startswith('content/'):
            if not owners: raise CompatibilityError('Unrecognized staged content: '+path)
            expected_content.add(normalized)
        if not owners and path!='base-game-manifest.json': continue
        length,digest=item.get('bytes'),item.get('sha256')
        if type(length) is not int or length<0 or not isinstance(digest,str) or not re.fullmatch(r'[0-9a-f]{64}',digest):
            raise CompatibilityError('Invalid content digest.')
        found=tree.member(path)
        if found is not None:
            target=found[0]
            try: same=member_size_is(target,length)
            except (OSError,ValueError): same=False  # Gone or no longer a regular file: the specific refusal.
            if not same:
                raise CompatibilityError('Missing, escaped, or changed content: '+path)
        else:
            target=root.joinpath(*rel.parts).resolve(strict=True)
            if root not in target.parents or not target.is_file() or target.stat().st_size!=length:
                raise CompatibilityError('Missing, escaped, or changed content: '+path)
        if only is not None and owners and only not in owners: continue
        actual=verified_digest(target,resolved=found is not None)
        if actual!=digest: raise CompatibilityError('Content digest mismatch: '+path)
        if not owners: base=digest
        else:
            for owner in owners: groups[owner][path]=(length,digest)
    if any(path not in listed for paths in runtime.values() for path in paths):
        raise CompatibilityError('Declared map runtime is missing from the package inventory.')
    content=root/'content'
    present=content.is_dir()
    # A retail-only Windows Starter contains runtime files, but no cooked map content.
    if content.is_symlink() or content.is_junction() or (not present and (expected_content or content.exists())):
        raise CompatibilityError('Content root is missing or is a link.')
    actual_content=set()
    # The census reads the same folder listings as the members above, so each folder is listed once (#1328).
    walk=tree.walk(('content',)) if present else ()
    try:
        for parts, entry in walk:
            if entry.is_symlink() or entry.is_junction():
                raise CompatibilityError('Linked content is not supported: '+'/'.join(parts))
            if entry.is_dir(follow_symlinks=False): continue
            if not entry.is_file(follow_symlinks=False): raise CompatibilityError('Unsupported content entry.')
            relative='/'.join(parts).casefold()
            if relative in actual_content: raise CompatibilityError('Duplicate staged content path.')
            actual_content.add(relative)
    except OSError as error:
        raise CompatibilityError('Content directory could not be inspected.') from error
    # Sound packs share the cooked content tree but are never map content (docs/SOUND_PACKS.md); the content
    # sync places them and verifies them against sound-packs/<id>/pack.json. Links there are still refused above.
    actual_content={path for path in actual_content
                    if path in expected_content or not path.startswith((SOUND_PACK_CONTENT,ASSET_PACK_CONTENT))}
    if actual_content != expected_content:
        raise CompatibilityError('Staged content differs from the package inventory.')
    if base is None: raise CompatibilityError('Base-game manifest is missing.')
    if only is not None: groups={only:groups[only]}
    for name in groups:
        paths=groups[name]
        definition=definitions[name]
        if definition.native:
            if not runtime[name]: raise CompatibilityError('Native map runtime is missing: '+name)
            continue
        prefix='content/Maps/Community/'+definition.asset_group+'/'+definition.level
        for required in (prefix+'.umap',prefix+'.uexp'):
            if required not in paths: raise CompatibilityError('Map inventory is incomplete: '+name)
        if not any(path.startswith('content/Community/'+definition.asset_group+'/') for path in paths):
            raise CompatibilityError('Map assets are missing: '+name)
    return base,groups


def compare(host,client):
    host_base,host_groups=inventory(host);client_base,client_groups=inventory(client)
    result={'base_game_manifest_matches':host_base==client_base,'map_identities_match':host_groups.keys()==client_groups.keys(),'maps':{}}
    for name in sorted(host_groups.keys()|client_groups.keys()):
        server,player=host_groups.get(name,{}),client_groups.get(name,{})
        common=server.keys() & player.keys()
        result['maps'][name]={'matches':server==player,'host_files':len(server),'client_files':len(player),
                              'missing_on_client':len(server.keys()-player.keys()),
                              'extra_on_client':len(player.keys()-server.keys()),
                              'changed':sum(server[k]!=player[k] for k in common)}
    result['compatible_map_files']=result['base_game_manifest_matches'] and result['map_identities_match'] and all(x['matches'] for x in result['maps'].values())
    result['scope']='verified cooked maps, declared shared map runtime and base-game manifest; no gameplay or protocol compatibility proof'
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('private_host');parser.add_argument('client')
    args=parser.parse_args()
    try: result=compare(args.private_host,args.client)
    except (OSError,ValueError,TypeError) as exc:
        print(json.dumps({'compatible_map_files':False,'error':str(exc)},indent=2));return 1
    print(json.dumps(result,indent=2))
    return 0 if result['compatible_map_files'] else 1


if __name__=='__main__': raise SystemExit(main())

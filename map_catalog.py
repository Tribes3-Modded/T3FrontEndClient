"""Version fingerprints for locally verified community map inventories."""
import hashlib
import json

from compare_map_packages import inventory, read_package_manifest


def verified_catalog(bundle, *, manifest_reader=read_package_manifest, only=None):
    """Verify listed files, then fingerprint each map and base manifest.

    A digest detects differing packaged content; it does not authenticate the
    client, prove gameplay compatibility, or verify the installed base game.
    With only=<map id>, hash just that map's files and return {map id: digest}.
    """
    base, groups=inventory(bundle, manifest_reader=manifest_reader, only=only)
    result={}
    for name in groups:
        entries=[[path,size,digest] for path,(size,digest) in sorted(groups[name].items())]
        data=json.dumps({'format':1,'map':name,'base_manifest_sha256':base,'files':entries},
                        sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('ascii')
        result[name]=hashlib.sha256(data).hexdigest()
    return result

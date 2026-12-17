"""Stage one copy of each shared Unreal asset and generate the armor recipes."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil


TEXTURES = '/Game/Recovered/CharacterTextures_20261018T171554Z_c6bac7'
MATERIALS = '/Game/Phoenix/Armor/Dyes'
CLASSES = ('Light', 'Medium', 'Heavy')


def document(path):
    return json.loads(Path(path).read_bytes())


def objects(path):
    return {key: values[0]['properties'] for key, values in document(path)['rows'].items()
            if len(values) == 1}


def retail_package(path):
    return path.split('.', 1)[0].replace('/Game/', 'Topaz/Content/', 1) + '.uasset'


def object_path(path):
    return f"{path}.{path.rsplit('/', 1)[1]}"


def build(root, sources):
    coverage = document(sources['coverage'])
    suit_definitions = document(sources['suits'])['rows']
    equipment = objects(sources['equipment'])
    segments = objects(sources['segments'])
    materials = objects(sources['dyes'])
    meshes = {(item['source_mesh'].split('.', 1)[0] + '.uasset').casefold(): item['ue_asset']
              for item in document(sources['mesh_bindings'])['meshes']}
    parent_plan = document(sources['parent_plan'])
    recognized = {item['parameter']['parameter_identity'][1] for item in parent_plan['inputs']
                  if item['kind'] == 'numeric_parameter'}
    library = Path(sources['assets'])
    content = root / 'Project' / 'Content'
    staged = set()

    def stage(file):
        relative = file.relative_to(library)
        if relative not in staged:
            target = content / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target)
            staged.add(relative)

    def asset(path):
        stage(library / (path.removeprefix('/Game/').split('.', 1)[0] + '.uasset'))
        return path

    def texture(path):
        relative = retail_package(path).removeprefix('Topaz/Content/').removesuffix('.uasset')
        return asset(object_path(f'{TEXTURES}/{relative}'))

    parent = asset(parent_plan['material_asset'])
    for item in parent_plan['inputs']:
        if item['kind'] == 'texture':
            asset(item['asset'])

    master_path = retail_package('/Game/Character/Master_Material_A/MIC_Utopia_Char_Master_A')
    master = materials[master_path]
    dye_ids, dyes, authored_dyes = {}, {}, {}
    unmatched = Counter()
    for key, material in sorted(materials.items()):
        if key == master_path:
            continue
        if retail_package(material['Parent']['ObjectPath']) != master_path:
            raise ValueError(f'Unexpected retail dye parent for {key}')
        dye_id = str(len(dye_ids))
        dye_ids[key] = dye_id
        name = f'MI_{Path(key).stem}'
        path = object_path(f'{MATERIALS}/{name}_{dye_id}')
        dyes[dye_id] = path
        values = {}
        for item in (master, material):
            for field in ('ScalarParameterValues', 'VectorParameterValues'):
                values.update((entry['ParameterInfo']['Name'], entry['ParameterValue'])
                              for entry in item.get(field, ()))
        wraps = [entry['ParameterValue']['ObjectPath'] for item in (master, material)
                 for entry in item.get('TextureParameterValues', ())
                 if entry['ParameterInfo']['Name'] == 'PrimaryMix']
        authored_dyes[dye_id] = {'asset': path, 'wrap': texture(wraps[-1]),
                                 'parameters': {k: v for k, v in values.items() if k in recognized}}
        unmatched.update(values.keys() - recognized - {'RefractionDepthBias'})

    part_ids, parts, shared_meshes = {}, {}, {}
    for path, segment in sorted(segments.items()):
        part_id = str(len(part_ids))
        part_ids[path] = part_id
        mesh = meshes[retail_package(segment['Mesh']['ObjectPath']).casefold()]
        location = library / (mesh.removeprefix('/Game/').split('.', 1)[0] + '.uasset')
        attachment = 'CurvatureTexture' in segment
        if mesh not in shared_meshes:
            for dependency in location.parent.parent.rglob('*.uasset'):
                stage(dependency)
            shared_meshes[mesh] = {'mesh': mesh, 'attachment': attachment}
        normal = segment['NormalTexture' if attachment else 'Normal']
        curve = segment['CurvatureTexture' if attachment else 'Curvature']
        parts[part_id] = {'mesh': mesh, 'normal': texture(normal['ObjectPath']),
                          'curvature': texture(curve['ObjectPath'])}

    defaults = document(sources['defaults'])
    suits = {weight: {'default': defaults[weight]} for weight in CLASSES}
    for row in coverage:
        if row['key'] in ('default', 'custom'):
            continue
        names = suit_definitions[row['retail_definition']]['children']
        body, appearances = [], []
        attachment = None
        for child in names:
            choice = equipment[retail_package(child['AssetPathName'])]
            if 'Mesh' in choice:
                part_id = part_ids[retail_package(choice['Mesh']['ObjectPath'])]
                if shared_meshes[parts[part_id]['mesh']]['attachment']:
                    if attachment is not None:
                        raise ValueError(f"Suit has multiple jetpacks: {row['retail_definition']}")
                    attachment = part_id
                else:
                    body.append(part_id)
            elif 'Material' in choice:
                appearances.append(dye_ids[retail_package(choice['Material']['ObjectPath'])])
        if len(body) != 5 or attachment is None or len(appearances) not in (1, 2):
            raise ValueError(f"Incomplete retail suit: {row['retail_definition']}")
        # The second dye in the Nextwave/Twitching presets is the retail
        # Appearance.EnemySkin item. The local showcase uses Appearance.Skin.
        suits[row['class']][row['key']] = {'parts': body, 'attachment': attachment, 'dye': appearances[0]}

    index = {'version': 2, 'parts': parts, 'dyes': dyes, 'suits': suits}
    plan = {'version': 2, 'parent': parent, 'meshes': list(shared_meshes.values()),
            'dyes': list(authored_dyes.values())}
    return index, plan, {'parts': len(parts), 'unique_meshes': len(shared_meshes), 'dyes': len(dyes),
                         'classes': {weight: len(entries) for weight, entries in suits.items()},
                         'staged_source_bytes': sum((content / file).stat().st_size for file in staged),
                         'staged_source_files': len(staged),
                         'unsupported_dye_parameter_counts': dict(unmatched)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workspace', type=Path)
    parser.add_argument('sources', type=Path)
    args = parser.parse_args()
    index, plan, report = build(args.workspace, document(args.sources))
    for name, data in [('Phoenix-Cooked-Armor.json', index), ('plan.json', plan), ('source-size.json', report)]:
        payload = json.dumps(data, separators=(',', ':'), sort_keys=True) + '\n'
        (args.workspace / name).write_text(payload, encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()

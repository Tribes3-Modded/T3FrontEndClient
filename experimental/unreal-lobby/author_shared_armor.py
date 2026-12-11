"""Author shared armor parts in an isolated Unreal editor project."""
import json
import os
from pathlib import Path

import unreal


DIRECTORY = '/Game/Phoenix/Armor/Materials'


def set_dye(material, values):
    edit = unreal.MaterialEditingLibrary
    for name, value in values.items():
        if isinstance(value, dict):
            color = unreal.LinearColor(r=value['R'], g=value['G'], b=value['B'], a=value['A'])
            edit.set_material_instance_vector_parameter_value(material, name, color)
        else:
            edit.set_material_instance_scalar_parameter_value(material, name, float(value))


def author_parts(plan):
    edit = unreal.MaterialEditingLibrary
    assets = unreal.EditorAssetLibrary
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    parent = unreal.load_asset(plan['parent'])
    wrap = unreal.load_asset(plan['wrap'])
    assert isinstance(parent, unreal.Material) and isinstance(wrap, unreal.Texture2D)
    observed = []
    for part in plan['parts']:
        mesh = unreal.load_asset(part['mesh'])
        normal = unreal.load_asset(part['normal'])
        curvature = unreal.load_asset(part['curvature'])
        assert isinstance(mesh, unreal.SkeletalMesh), part['mesh']
        assert isinstance(normal, unreal.Texture2D) and isinstance(curvature, unreal.Texture2D), part
        name = f"MI_{part['equipment']}"
        path = f'{DIRECTORY}/{name}'
        material = assets.load_asset(path) if assets.does_asset_exist(path) else tools.create_asset(
            name, DIRECTORY, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
        assert isinstance(material, unreal.MaterialInstanceConstant), path
        edit.set_material_instance_parent(material, parent)
        set_dye(material, plan['parameters'])
        # The recovered shader picks textures by region when used on a single
        # preassembled retail mesh. Each separate part has just its own maps.
        for binding in range(10):
            texture = normal if binding < 5 else curvature
            edit.set_material_instance_texture_parameter_value(material, f'T{binding}', texture)
        edit.set_material_instance_texture_parameter_value(material, 'T11', wrap)
        edit.update_material_instance(material)

        slots = list(mesh.get_editor_property('materials'))
        assert len(slots) == 1, (part['mesh'], len(slots))
        slots[0].set_editor_property('material_interface', material)
        mesh.set_editor_property('materials', slots)
        if not part['attachment']:
            models = list(mesh.get_editor_property('source_models'))
            assert models, part['mesh']
            for lod in models:
                lod.set_editor_property('allow_cpu_access', True)
            mesh.set_editor_property('source_models', models)
        assert assets.save_loaded_asset(material) and assets.save_loaded_asset(mesh)
        observed.append({
            'mesh': mesh.get_path_name(),
            'material': material.get_path_name(),
            'normal': [normal.blueprint_get_size_x(), normal.blueprint_get_size_y()],
            'curvature': [curvature.blueprint_get_size_x(), curvature.blueprint_get_size_y()],
        })
        unreal.log(f"PHOENIX_ARMOR_PART {observed[-1]}")
    return observed


def author_catalog(plan):
    edit = unreal.MaterialEditingLibrary
    assets = unreal.EditorAssetLibrary
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    parent = unreal.load_asset(plan['parent'])
    assert isinstance(parent, unreal.Material), plan['parent']
    for dye in plan['dyes']:
        package, name = dye['asset'].split('.', 1)[0].rsplit('/', 1)
        wrap = unreal.load_asset(dye['wrap'])
        assert isinstance(wrap, unreal.Texture2D), dye['wrap']
        material = unreal.load_asset(dye['asset']) if assets.does_asset_exist(dye['asset']) else tools.create_asset(
            name, package, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
        edit.set_material_instance_parent(material, parent)
        set_dye(material, dye['parameters'])
        edit.set_material_instance_texture_parameter_value(material, 'T11', wrap)
        edit.update_material_instance(material)
        assert assets.save_loaded_asset(material), dye['asset']
    for part in plan['meshes']:
        mesh = unreal.load_asset(part['mesh'])
        assert isinstance(mesh, unreal.SkeletalMesh), part['mesh']
        slots = list(mesh.get_editor_property('materials'))
        assert slots, part['mesh']
        for slot in slots:
            slot.set_editor_property('material_interface', parent)
        mesh.set_editor_property('materials', slots)
        if not part['attachment']:
            models = list(mesh.get_editor_property('source_models'))
            assert models, part['mesh']
            for lod in models:
                lod.set_editor_property('allow_cpu_access', True)
            mesh.set_editor_property('source_models', models)
        assert assets.save_loaded_asset(mesh), part['mesh']
    return {'meshes': len(plan['meshes']), 'dyes': len(plan['dyes'])}


if __name__ == '__main__':
    root = Path(os.environ['PHOENIX_ARMOR_PILOT'])
    plan = json.loads((root / 'plan.json').read_bytes())
    observed = author_catalog(plan) if plan.get('version') == 2 else author_parts(plan)
    (root / 'authored-parts.json').write_text(json.dumps(observed, indent=2) + '\n', encoding='utf-8')

"""UE 5.3 editor script for a clean, isolated copy of the private weapon projects.

Cook only the new WeaponSkinsWorld packages. Texture references continue to
resolve in the selected, verified weapon library. No new mesh or skeleton.
"""
from pathlib import Path

import unreal as ue

assets = ue.EditorAssetLibrary
edit = ue.MaterialEditingLibrary
root = '/Game/Community/'
world = root + 'WeaponSkinsWorld/'
content = Path(ue.Paths.convert_relative_path_to_full(ue.Paths.project_content_dir())) / 'Community'


def duplicate(relative):
    path = world + relative
    if assets.does_asset_exist(path):
        raise RuntimeError('Use a clean content project. Already exists ' + path)
    result = assets.duplicate_asset(root + relative, path)
    if not result:
        raise RuntimeError('Missing source asset ' + relative)
    return result


def world_material(relative):
    material = duplicate(relative)
    # Disconnect camera-space reprojection entirely, including depth scaling.
    # Keeping the unused parameters can let a wrong template go unnoticed.
    nodes = [expr for expr in ue.ObjectIterator(ue.MaterialExpression) if expr.get_outer() == material]
    projection, = [node for node in nodes if isinstance(node, ue.MaterialExpressionCustom)
                   and 'first-person projection' in node.get_editor_property('description')]
    edit.delete_material_expression(material, projection)
    for node in nodes:
        if isinstance(node, ue.MaterialExpressionScalarParameter) and str(
                node.get_editor_property('parameter_name')) in ('FOV', 'Scale In Depth'):
            edit.delete_material_expression(material, node)
    edit.recompile_material(material)
    assert assets.save_loaded_asset(material, only_if_is_dirty=False)
    return material


for part in ('Body', 'Chamber'):
    parent = world_material('WeaponSkinsLocal/M_WeaponSkin' + part)
    for path in sorted((content / 'WeaponSkinsLocal').glob('*/MI_' + part + '.uasset')):
        instance = duplicate(path.relative_to(content).with_suffix('').as_posix())
        edit.set_material_instance_parent(instance, parent)
        edit.update_material_instance(instance)
        assert instance.get_editor_property('parent') == parent
        assert assets.save_loaded_asset(instance, only_if_is_dirty=False)

for pack in ('ChampionWeaponSkins', 'CustomWeaponSkins'):
    for path in sorted((content / pack).glob('*/M_*.uasset')):
        # The readout always comes from the native gun.
        if path.stem != 'M_Telemetry_glass':
            world_material(path.relative_to(content).with_suffix('').as_posix())

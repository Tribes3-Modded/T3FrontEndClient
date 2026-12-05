"""Author menu-only Rollercoaster materials in an isolated Unreal 5.8 project."""
import unreal


DIRECTORY = '/Game/Phoenix/Scene'
ASSETS = unreal.EditorAssetLibrary
EDIT = unreal.MaterialEditingLibrary
TOOLS = unreal.AssetToolsHelpers.get_asset_tools()
PROPERTY = unreal.MaterialProperty

SAND_BASE = """
float2 p = P.xy;
float2 rippleAxis = float2(0.87, 0.5);
float phase = dot(p, rippleAxis) * 0.19 + sin(p.y * 0.009 + p.x * 0.005) * 2.1;
float ripple = sin(phase) / (1.0 + fwidth(phase) * fwidth(phase));
float drift = 0.5 + 0.32 * sin(p.x * .0019 + p.y * .0008)
                  + 0.18 * sin(p.y * .0041 - p.x * .0016);
float speckle = (sin(p.x * 2.8) * sin(p.y * 2.1)) /
                (1.0 + dot(fwidth(p), fwidth(p)) * 2.6);
return lerp(float3(.35, .22, .112), float3(.60, .42, .235), saturate(drift))
       + ripple * float3(.027, .020, .012) + speckle * .018;
"""
SAND_NORMAL = """
float2 p = P.xy;
float phase = dot(p, float2(.87, .5)) * .19 + sin(p.y * .009 + p.x * .005) * 2.1;
float fade = rcp(1.0 + fwidth(phase) * fwidth(phase));
float slope = (cos(phase) + .29 * cos(phase * 2.0)) * .24 * fade;
float grit = sin(p.x * 1.7 + p.y * 2.3) * .052 / (1.0 + dot(fwidth(p), fwidth(p)) * 2.6);
return normalize(float3(-slope * .87 + grit, -slope * .5 - grit, 1));
"""
WATER_BASE = """
float depth = saturate(V.r * 1.65);
float sun = sin(dot(P.xy, float2(.006, .008))) * .5 + .5;
return lerp(float3(.04, .29, .225), float3(.014, .137, .148), depth) + sun * .014;
"""
WATER_NORMAL = """
float2 p = P.xy * .043;
float phaseA = dot(p, float2(.82, .56)) + T * .82;
float phaseB = dot(p, float2(-.43, .90)) * 1.54 - T * .97;
float a = cos(phaseA + .43 * sin(p.y * .29)) / (1 + fwidth(phaseA) * fwidth(phaseA));
float b = sin(phaseB + .31 * sin(p.x * .27)) / (1 + fwidth(phaseB) * fwidth(phaseB));
return normalize(float3(a * .14 - b * .071, a * .097 + b * .12, 1));
"""


def custom(material, code, inputs, prop):
    expression = EDIT.create_material_expression(material, unreal.MaterialExpressionCustom, 200, 0)
    expression.set_editor_property('code', code)
    expression.set_editor_property('output_type', unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    ports = []
    for name in inputs:
        port = unreal.CustomInput()
        port.set_editor_property('input_name', name)
        ports.append(port)
    expression.set_editor_property('inputs', ports)
    for name, source in inputs.items():
        assert EDIT.connect_material_expressions(source, '', expression, name)
    assert EDIT.connect_material_property(expression, '', prop)


def material(name, base, normal, roughness, specular, water=False):
    path = DIRECTORY + '/' + name
    asset = ASSETS.load_asset(path) if ASSETS.does_asset_exist(path) else TOOLS.create_asset(
        name, DIRECTORY, unreal.Material, unreal.MaterialFactoryNew())
    asset.set_editor_property('two_sided', True)
    EDIT.delete_all_material_expressions(asset)
    position = EDIT.create_material_expression(asset, unreal.MaterialExpressionWorldPosition, -200, 0)
    base_inputs, normal_inputs = {'P': position}, {'P': position}
    if water:
        base_inputs['V'] = EDIT.create_material_expression(asset, unreal.MaterialExpressionVertexColor, -200, 120)
        normal_inputs['T'] = EDIT.create_material_expression(asset, unreal.MaterialExpressionTime, -200, 240)
    custom(asset, base, base_inputs, PROPERTY.MP_BASE_COLOR)
    custom(asset, normal, normal_inputs, PROPERTY.MP_NORMAL)
    for value, prop in ((roughness, PROPERTY.MP_ROUGHNESS), (specular, PROPERTY.MP_SPECULAR)):
        constant = EDIT.create_material_expression(asset, unreal.MaterialExpressionConstant, 0, 400)
        constant.set_editor_property('r', value)
        assert EDIT.connect_material_property(constant, '', prop)
    EDIT.recompile_material(asset)
    assert ASSETS.save_loaded_asset(asset)


material('M_LobbySand', SAND_BASE, SAND_NORMAL, .85, .13)
material('M_LobbyWater', WATER_BASE, WATER_NORMAL, .21, .55, water=True)

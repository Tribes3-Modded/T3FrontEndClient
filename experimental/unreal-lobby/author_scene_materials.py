"""Author the Rollercoaster menu’s sand, blowing sand, and water materials."""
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
float swell = dot(P.xy, float2(-.011, .006)) - T * 1.35 + .9 * sin(P.y * .0031);
float crossWave = dot(P.xy, float2(.009, .023)) - T * 1.72;
float crest = smoothstep(.48, .98, sin(swell) * .72 + sin(crossWave) * .28);
float sunPatch = .42 + .58 * smoothstep(-.4, .7, sin(P.x * .002 + P.y * .0013 - T * .39));
float3 body = lerp(float3(.037, .29, .235), float3(.011, .12, .148), depth);
return body * (.94 + .08 * sin(swell)) + float3(.14, .18, .15) * crest * sunPatch;
"""
WATER_NORMAL = """
float2 p = P.xy * .043;
float phaseA = dot(p, float2(.82, .56)) + T * .82;
float phaseB = dot(p, float2(-.43, .90)) * 1.54 - T * .97;
float a = cos(phaseA + .43 * sin(p.y * .29)) / (1 + fwidth(phaseA) * fwidth(phaseA));
float b = sin(phaseB + .31 * sin(p.x * .27)) / (1 + fwidth(phaseB) * fwidth(phaseB));
float swell = cos(dot(P.xy, float2(-.011, .006)) - T * 1.35 + .9 * sin(P.y * .0031));
return normalize(float3(a * .21 - b * .088 - swell * .17, a * .13 + b * .15 + swell * .09, 1));
"""

# A second translucent draw follows the dune geometry a few centimetres above
# the surface. World coordinates keep the gusts continuous across mesh seams.
DUST_MASK = """
float2 wind = float2(-.88, .475);
float along = dot(P.xy, wind);
float across = dot(P.xy, float2(-wind.y, wind.x));
float travel = along - 235. * T - 33. * sin(T * .72);
float lane = across + 61. * sin(travel * .0026 + across * .0011)
                    + 19. * sin(travel * .0074 - across * .0023);
float ribbon = .5 + .5 * sin(lane * .027 + sin(lane * .008));
float gust = .52 * sin(travel * .006 + across * .002) +
             .30 * sin(travel * .0123 - lane * .0047) + .18 * sin(travel * .022 + lane * .009);
float grain = sin(lane * .17 + travel * .015) / (1. + fwidth(lane) * .17);
return .41 * smoothstep(-.22, .67, gust) * smoothstep(.15, .93, ribbon) * (.86 + .14 * grain);
"""
DUST_LIFT = """
float gust = .5 + .5 * sin(dot(P.xy, float2(-.0049, .0027)) - T * 1.32);
return float3(0, 0, 4. + 32. * gust * gust);
"""

def custom(material, code, inputs, prop, scalar=False):
    expression = EDIT.create_material_expression(material, unreal.MaterialExpressionCustom, 200, 0)
    expression.set_editor_property('code', code)
    expression.set_editor_property('output_type', unreal.CustomMaterialOutputType.CMOT_FLOAT1
                                   if scalar else unreal.CustomMaterialOutputType.CMOT_FLOAT3)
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
        base_inputs['T'] = normal_inputs['T']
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


def author_drifting_sand():
    name = 'M_LobbyBlowingSand'
    path = DIRECTORY + '/' + name
    asset = ASSETS.load_asset(path) if ASSETS.does_asset_exist(path) else TOOLS.create_asset(
        name, DIRECTORY, unreal.Material, unreal.MaterialFactoryNew())
    EDIT.delete_all_material_expressions(asset)
    asset.set_editor_property('blend_mode', unreal.BlendMode.BLEND_TRANSLUCENT)
    asset.set_editor_property('shading_model', unreal.MaterialShadingModel.MSM_UNLIT)
    position = EDIT.create_material_expression(asset, unreal.MaterialExpressionWorldPosition, -200, 0)
    time = EDIT.create_material_expression(asset, unreal.MaterialExpressionTime, -200, 160)
    inputs = {'P': position, 'T': time}
    custom(asset, DUST_MASK, inputs, PROPERTY.MP_OPACITY, scalar=True)
    # The 5.3 Python API does not expose this material property. The time-driven
    # opacity still moves the sand across the mesh when rendered as an overlay.
    vertex_lift = getattr(PROPERTY, 'MP_WORLD_POSITION_OFFSET', None)
    if vertex_lift is not None:
        custom(asset, DUST_LIFT, inputs, vertex_lift)
    tint = EDIT.create_material_expression(asset, unreal.MaterialExpressionConstant3Vector, -200, 300)
    tint.set_editor_property('constant', unreal.LinearColor(.92, .69, .42, 1.))
    assert EDIT.connect_material_property(tint, '', PROPERTY.MP_EMISSIVE_COLOR)
    EDIT.recompile_material(asset)
    assert ASSETS.save_loaded_asset(asset)


author_drifting_sand()

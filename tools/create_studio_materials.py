"""UE 5.3 editor script. Run in an isolated content project with the private projection template."""
import unreal as ue

edit = ue.MaterialEditingLibrary
assets = ue.EditorAssetLibrary
props = ue.MaterialProperty


def build(first):
    name = 'M_StudioFirst' if first else 'M_StudioBody'
    package = '/Game/Community/SkinStudio'
    if first:
        m = assets.duplicate_asset('/Game/Community/WeaponSkinsLocal/M_WeaponSkinBody', package + '/' + name)
        assert m
        # Keep the existing first person world-position offset and its input parameters.
        found = False
        for expr in [x for x in ue.ObjectIterator(ue.MaterialExpression) if x.get_outer() == m]:
            if isinstance(expr, ue.MaterialExpressionCustom) and 'first-person projection' in expr.get_editor_property('description'):
                found = True
            elif isinstance(expr, ue.MaterialExpressionWorldPosition):
                continue
            elif isinstance(expr, ue.MaterialExpressionScalarParameter) and str(expr.get_editor_property('parameter_name')) in ('FOV','Scale In Depth'):
                continue
            else:
                edit.delete_material_expression(m, expr)
        assert found
    else:
        m = ue.AssetToolsHelpers.get_asset_tools().create_asset(name, package, ue.Material, ue.MaterialFactoryNew())
    m.set_editor_property('used_with_skeletal_mesh', True)

    def node(cls, x, y, **values):
        result = edit.create_material_expression(m, cls, x, y)
        for key, value in values.items():
            result.set_editor_property(key, value)
        return result

    def link(source, dest, pin):
        assert edit.connect_material_expressions(source, '', dest, pin)

    def scalar(name, default, y):
        return node(ue.MaterialExpressionScalarParameter, -960, y, parameter_name=name, default_value=default)

    base = node(ue.MaterialExpressionVectorParameter, -960, 0, parameter_name='StudioBase',
                default_value=ue.LinearColor(.05, .1, .16, 1))
    accent = node(ue.MaterialExpressionVectorParameter, -960, 220, parameter_name='StudioAccent',
                  default_value=ue.LinearColor(.04, .6, .84, 1))
    uv = node(ue.MaterialExpressionTextureCoordinate, -960, 470)
    decal = scalar('StudioDecal', 0, 600)
    def input_pin(name):
        pin = ue.CustomInput()
        pin.set_editor_property('input_name', name)
        return pin

    mask = node(ue.MaterialExpressionCustom, -630, 420, output_type=ue.CustomMaterialOutputType.CMOT_FLOAT1,
                inputs=[input_pin('coords'), input_pin('style')], code="""
float2 p = frac(coords*2.0)-0.5;
float band = abs(frac(coords.y*5.0 + coords.x*1.25)-0.5);
float trim = 1.0-smoothstep(0.012,0.02,band);
float shape = abs(p.y + p.x*0.6);
if(style>1.5) shape = abs(p.y-abs(p.x)*0.52+0.1);
if(style>2.5) {
 float a = atan2(p.x,p.y);
 float t = abs(frac(a*0.795774715+0.5)-0.5)*1.25663706;
 shape = length(p)*cos(0.99-t)-0.185;
}
return max(trim,style<0.5 ? 0.0 : 1.0-smoothstep(0.062,0.07,shape));""")
    link(uv, mask, 'coords')
    link(decal, mask, 'style')
    mix = node(ue.MaterialExpressionLinearInterpolate, -300, 50)
    link(base, mix, 'A')
    link(accent, mix, 'B')
    link(mask, mix, 'Alpha')
    glow = node(ue.MaterialExpressionMultiply, -340, 510)
    link(scalar('StudioGlow', 0, 750), glow, 'A')
    link(mask, glow, 'B')
    emission = node(ue.MaterialExpressionMultiply, -140, 400)
    link(glow, emission, 'A')
    link(accent, emission, 'B')
    if first:
        # The projected gun can sit in deep shadow even with a sunlit backdrop.
        # Add exposure-compensated studio fill to the view model only. Keep world lighting.
        fill = node(ue.MaterialExpressionCustom, 140, 350, output_type=ue.CustomMaterialOutputType.CMOT_FLOAT3,
                    inputs=[input_pin(key) for key in ('paint', 'trimLight', 'surfaceN', 'strength')],
                    code="""
float light = (0.33 + 0.67 * saturate(dot(surfaceN, float3(0.32,0.25,0.91)) * 0.5 + 0.5));
return (paint * light * strength + trimLight * 0.24) * View.OneOverPreExposure;
""")
        link(mix, fill, 'paint')
        link(emission, fill, 'trimLight')
        link(node(ue.MaterialExpressionPixelNormalWS, -180, 980), fill, 'surfaceN')
        link(scalar('StudioFill', .38, 1250), fill, 'strength')
        emission = fill

    for expr, prop in [(mix, props.MP_BASE_COLOR), (emission, props.MP_EMISSIVE_COLOR),
                       (scalar('StudioMetallic', .35, 900), props.MP_METALLIC),
                       (scalar('StudioRoughness', .42, 1050), props.MP_ROUGHNESS)]:
        assert edit.connect_material_property(expr, '', prop)
    edit.recompile_material(m)
    assert assets.save_loaded_asset(m, only_if_is_dirty=False)


build(False)
build(True)

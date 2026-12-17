import unreal
import math
import os

editor = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
scene = os.environ.get('PHOENIX_MENU_SCENE', 'PhoenixOasis')
views = {
    'PhoenixOasis': ((-23980.0, 55834.0, 3812.77), (-21500.0, 60500.0, 3000.0)),
    # Team 1 catwalkA.0. Unreal uses the opposite world Y of the mission.
    # The camera looks along the deck toward the dunes.
    'PhoenixBridge': ((48003.11, -82893.56, 7369.63), (44045.96, -70499.22, 6700.0)),
}
eye_position, target_position = views[scene]
if not editor.new_level_from_template('/Game/Community/PhoenixMenu/' + scene,
                                     '/Game/Maps/Community/Rollercoaster/Arena_Rollercoaster_2026_P'):
    raise RuntimeError('Unable to create an isolated copy of the Rollercoaster menu scene')

eye = unreal.Vector(*eye_position)
target = unreal.Vector(*target_position)
direction = target - eye
scale = math.sqrt(direction.x**2 + direction.y**2 + direction.z**2)
forward = unreal.Vector(direction.x/scale, direction.y/scale, direction.z/scale)
bridge_planes = ()
if scene == 'PhoenixBridge':
    horizontal_length = math.hypot(forward.x, forward.y)
    right = unreal.Vector(-forward.y/horizontal_length, forward.x/horizontal_length, 0.0)
    up = unreal.Vector(-forward.z*right.y, forward.z*right.x, horizontal_length)
    # Keep a margin around the 65-degree game camera. Test each world-space
    # box against the frame so long terrain tiles do not retain nearby props.
    bridge_planes = (forward * -1.0,
                     right - forward * 0.74, right * -1.0 - forward * 0.74,
                     up - forward * 0.46, up * -1.0 - forward * 0.46)
protected = ('Landscape', 'Light', 'Sky', 'Fog', 'Reflection', 'WorldSettings', 'GameState',
             'PostProcess', 'LevelScript', 'WorldData', 'Water')
remove = []
for actor in actors.get_all_level_actors():
    kind = actor.get_class().get_name()
    if any(item in kind for item in protected):
        continue
    if isinstance(actor, unreal.StaticMeshActor):
        origin, extent = actor.get_actor_bounds(False)
        distance = origin - eye
        if bridge_planes:
            if any(distance.x*plane.x + distance.y*plane.y + distance.z*plane.z
                   > 75 + extent.x*abs(plane.x) + extent.y*abs(plane.y) + extent.z*abs(plane.z)
                   for plane in bridge_planes):
                remove.append(actor)
            continue
        radius = math.sqrt(extent.x**2 + extent.y**2 + extent.z**2)
        along = distance.x*forward.x + distance.y*forward.y + distance.z*forward.z
        length = math.sqrt(distance.x**2 + distance.y**2 + distance.z**2)
        if length > (radius + 50) and along + radius < length * 0.60:
            remove.append(actor)
    elif any(item in kind for item in ('PlayerStart', 'Trigger', 'NavMesh', 'KillZ', 'Spectator')):
        remove.append(actor)
    elif bridge_planes and kind in ('InstancedFoliageActor', 'AmbientSound'):
        remove.append(actor)
if remove:
    actors.destroy_actors(remove)
if not editor.save_current_level():
    raise RuntimeError('Unable to save the isolated oasis level')
print(f'PHOENIX_OASIS_READY removed={len(remove)} remaining={len(actors.get_all_level_actors())}')

"""Synthetic pad fleet, with no published descriptor or installed content required."""
import unittest

import asset_pack_contract as apc


def pair():
    packs = []
    for kind in ('BASE', 'VEH'):
        root = '/Game/Community/AssetPacks/T2/' + kind
        roles = {}
        doc = dict(asset_root=root, pack='T2-' + kind, format=1, kind='asset-pack', source_game='tribes2',
                   set='T2', pack_type=kind, version='2000.01.01.001', roles=roles)
        packs.append((doc['pack'], doc['version'], ('a' if kind == 'BASE' else 'b') * 64, doc))
        for role in (('vehicle_pad', 'vehicle_station') if kind == 'BASE'
                     else ('grav_cycle', 'assault_tank', 'scout_flier', 'bomber', 'hapc', 'mobile_base')):
            folder = root + '/' + ''.join(word.title() for word in role.split('_'))
            hull = dict(kind='convex', vertices=[[-1, -1, 0], [5, -1, 0], [0, 1, 0], [0, 0, 2]])
            body = dict(name='Root', parent=None, location=[0, 0, 1], rotation=[0, 0, 0])
            sockets = [dict(name=name, bone='Root', location=[i, 0, i], rotation=[0, 0, 0])
                       for i, name in enumerate(('Mount0', 'Mount1', 'Eye'))]
            seats = [dict(socket=s['name'], visible=True) for s in sockets[:2 if role == 'assault_tank' else 1]]
            game = dict(collision=[hull], skeleton=[body], seats=seats)
            if role == 'vehicle_pad':
                game['spawn'] = dict(relative_to=dict(value='pad_origin'),
                                     vehicles=[dict(vehicle=r, location=[-3, 0, h], rotation=[0, 180, 0])
                                               for r, h in zip(apc.VEHICLE_SEATS, (5, 8, 6))])
            model = dict(mesh=folder + '/SK_Hull', mesh_kind='skeletal', sockets=sockets,
                         materials=[dict(slot=i, instance=f'{folder}/MI_{i}') for i in range(3)])
            model['animation'] = dict(bones=['Root'], states=dict(rest='Idle'),
                                      sequences=[dict(name=n, asset=folder + '/A_' + n, length=1,
                                                      poses=dict(first=[[0, 0, 0]])) for n in ('Idle', 'Deploy')],
                                      triggers=[dict(event='use_enter' if role == 'vehicle_station'
                                                     else 'vehicle_spawned', play='Deploy')])
            roles[role] = dict(source_scale=1, pivot=dict(translation=[0, 0, 0]), gameplay=game, model=model)
    return packs


class PadFleetTest(unittest.TestCase):
    def test_seats_eye_and_flight_bounds_follow_the_descriptor(self):
        for docs in (pair(), pair()[::-1]):
            rows = apc.runtime_rows(docs, 1)
            self.assertEqual(set(rows['roles']), set(apc.VEHICLE_SEATS) | {'vehicle_pad', 'vehicle_station'})
            self.assertEqual(rows['roles']['vehicle_pad']['shapes'][0]['kind'], 'convex')
            self.assertEqual(rows['roles']['grav_cycle']['shapes'][0],
                             dict(kind='box', centre=[0, 2, 1], half_extent=[1, 3, 1], rotation=[0, 0, 0]))
            fleet = rows['vehicles']
            self.assertEqual(fleet['sha256'], 'b' * 64)
            self.assertEqual(fleet['scenery']['vehicle_station']['animation']['use']['radius'], 10 ** .5)
            cycle, tank, flier = fleet['choices']
            self.assertEqual(list(cycle['seats']), ['Seat_Driver'])
            self.assertEqual(tank['seats']['Seat_Top']['socket'], 'Mount1')
            self.assertEqual(tank['seats']['Seat_Top']['bone'], 'Passenger')
            self.assertEqual(tank['seats']['Seat_Top']['place']['location'], [1, 0, 2])
            self.assertEqual(flier['eye']['location'], [2, 0, 3])
            self.assertEqual(flier['offset'], [-3, 0, 6])
            self.assertEqual(flier['yaw'], 180)
            self.assertTrue(cycle['spec']['forward_x'])
            self.assertIn('Mount0', apc.lua_value(rows))

        docs = pair()
        flier = docs[1][3]['roles']['scout_flier']
        flier['model']['sockets'][0]['name'] = flier['gameplay']['seats'][0]['socket'] = 'mount0'
        flier['model']['sockets'][2]['name'] = 'eye'
        choice = apc.runtime_rows(docs, 1)['vehicles']['choices'][2]
        self.assertEqual(choice['seats']['Seat_Driver']['socket'], 'mount0')
        self.assertEqual(choice['eye']['location'], [2, 0, 3])
        flier['model']['sockets'].append(dict(flier['model']['sockets'][0], name='Mount0'))
        with self.assertRaises(apc.AssetPackError):
            apc.runtime_rows(docs, 1)

    def test_partial_or_ambiguous_fleets_are_not_activated(self):
        for key in ('vehicle_pad', 'vehicle_station'):
            self.assertNotIn('vehicles', apc.runtime_rows(pair()[:1], 1))
            docs = pair()
            del docs[0][3]['roles'][key]
            with self.assertRaises(apc.AssetPackError):
                apc.runtime_rows(docs, 1)
        for broken in ('eye', 'mount', 'foreign', 'repeated', 'skeleton', 'spawn', 'rotation'):
            with self.subTest(broken=broken):
                docs = pair()
                entry = docs[1][3]['roles']['assault_tank']
                model, game = entry['model'], entry['gameplay']
                spawns = docs[0][3]['roles']['vehicle_pad']['gameplay']['spawn']['vehicles']
                if broken == 'eye':
                    model['sockets'].pop()
                elif broken == 'mount':
                    game['seats'].pop()
                elif broken == 'foreign':
                    model['mesh'] = '/Game/Community/AssetPacks/TA/VEH/Other/SK_Other'
                elif broken == 'repeated':
                    model['sockets'].append(model['sockets'][0])
                elif broken == 'skeleton':
                    game['skeleton'][0]['parent'] = 'Root'
                elif broken == 'spawn':
                    spawns.append(spawns[0])
                else:
                    spawns[0]['rotation'] = [80, 0, 0]
                with self.assertRaises(apc.AssetPackError):
                    apc.runtime_rows(docs, 1)

    def test_staged_versions_and_spawn_clip_are_both_checked(self):
        import json
        from unittest.mock import patch
        import asset_packs
        docs = pair()
        raw = {i: json.dumps(d).encode() for i, _, _, d in docs}
        announcement = dict(style=apc.DEFAULT_STYLE,
                            packs=[dict(id=i, version=v, sha256=h, bytes=len(raw[i])) for i, v, h, _ in docs])
        text = 'asset_packs={"T2-BASE","T2-VEH"}\nsource_units_per_metre=1\n'

        def draw(staged):
            with patch.object(asset_packs, 'cached', side_effect=lambda _, row: raw[row['id']]):
                return asset_packs.match_rows(announcement, text, None, emit=lambda _: None, staged=staged)

        versions = {i: v for i, v, _, _ in docs}
        for ident in versions:
            with self.assertRaises(asset_packs.AssetPackRefused):
                draw({**versions, ident: '2000.01.01.002'})
        roles = draw(versions)['gameplay']['roles']
        anim = roles['scout_flier']['spawn_animation']
        self.assertTrue(anim['mesh'].endswith('/SK_Hull.SK_Hull'))
        self.assertEqual(anim['triggers'][0]['event'], 'vehicle_spawned')
        raw['T2-VEH'] = raw['T2-VEH'].replace(b'/T2/VEH/ScoutFlier/A_', b'/TA/VEH/ScoutFlier/A_')
        self.assertNotIn('spawn_animation', draw(versions)['gameplay']['roles']['scout_flier'])

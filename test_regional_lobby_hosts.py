from collections import Counter
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from community_transport import CommunityError
from direct_network import ENROLL_ROUTE, write_json
from map_sync_contract import SESSION_VERSION
from regional_lobby_hosts import CreateLobby, HostChoice, choose_host, host_choices, lobby_options, resume_create


def endpoint(name):
    return {'hostname':name+'.example.com','public_address':'8.8.8.8','https_port':18443,'access_token':'a'*43}


def capabilities(**changes):
    return dict({'gameClientReady':True,'matchStartEnabled':True,'mapSessionSync':SESSION_VERSION,
                 'maps':[{'id':'Drydock'}]},**changes)


class LobbyHostTests(unittest.TestCase):
    def test_selector_only_lists_current_or_saved_invited_hosts(self):
        current=endpoint('central')
        invited=endpoint('east')
        rows=[]
        for index,(name,live) in enumerate((('central',True),('east',True),('uninvited',True),('old',False))):
            rows.append({'hostname':name+'.example.com','address':'8.8.8.8','port':18443,
                         'name':name,'server_id':f'{index:064x}','live':live,'compatible':True})
        directory=SimpleNamespace(rows=lambda:rows)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            records=root/'directory-invitations';records.mkdir()
            write_json(records/(rows[1]['server_id']+'.json'),invited)
            write_json(records/(rows[3]['server_id']+'.json'),endpoint('old'))
            choices=host_choices(directory,root,current,lambda _row, connection:connection,current_private=True,auto_access=False)
            self.assertEqual([host.label for host in choices],['central','east'])

    def test_auto_routes_to_fastest_eligible_host_and_manual_chooses_only_its_target(self):
        request=CreateLobby('Player','Drydock',False,'standard')
        choices=[HostChoice(name,endpoint(name))for name in ('central','east','public','west')]
        expected_times={'central':.12,'east':.04,'public':.01,'west':.02}
        called=Counter()
        def latency(host):
            return expected_times[host.label]
        def probe(host):
            name=host.label
            called[name]+=1
            if name=='public':
                return host,capabilities(publicOnly=True)
            if name=='west':
                return host,capabilities(maps=[{'id':'Katabatic'}])
            return host,capabilities()
        picked,options=choose_host(choices,request,probe,latency=latency)
        self.assertEqual(picked.label,'east')
        self.assertEqual(options,{'map_id':'Drydock'})
        self.assertEqual(called,Counter(east=1,public=1,west=1))
        called.clear()
        picked,_=choose_host(choices,request,probe,chosen=choices[0],latency=latency)
        self.assertEqual(picked.label,'central')
        self.assertEqual(called,Counter(central=1))
        with self.assertRaisesRegex(CommunityError,'starting map'):
            choose_host(choices,request,probe,chosen=choices[-1],latency=latency)

    def test_automatic_enrollment_transmits_only_the_ticket_to_the_friend_host(self):
        from regional_player_access import authorize_host
        row={'hostname':'east.example.com','address':'8.8.8.8','port':18443,'server_id':'b'*64,
             'private_enrollment':{'first_udp_port':18443,'last_udp_port':18452}}
        primary=endpoint('central')
        calls=[]
        def client(connection):
            def request(route,data,**options):
                calls.append((connection,route,data))
                if route=='regional-ticket':
                    return {'ticket':'x'*43}
                return {'registered':True,'device_id':1,'access_token':'y'*43}
            return SimpleNamespace(_request=request,close=lambda:None)
        with tempfile.TemporaryDirectory() as folder:
            result=authorize_host(row,Path(folder),primary=primary,client_factory=client,validate=lambda r:r)
        self.assertEqual(calls[0],(primary,'regional-ticket',{'server_id':'b'*64}))
        self.assertEqual(calls[1][1:],(ENROLL_ROUTE.removeprefix('/api/'),{'regional_ticket':'x'*43}))
        self.assertEqual(calls[1][0]['hostname'],row['hostname'])
        self.assertNotEqual(calls[1][0]['access_token'],primary['access_token'])
        self.assertEqual(result['access_token'],'y'*43)

    def test_preserves_form_options_and_does_not_create_a_second_existing_lobby(self):
        request=CreateLobby('Player','Drydock',True,'scrim','East')
        options=lobby_options(request,capabilities(privateLobbyAdmission=True,lobbyMatchTypes=True))
        self.assertEqual(options,{'map_id':'Drydock','locked':True,'match_type':'scrim'})
        calls=[]
        gui=SimpleNamespace(closing=False,capabilities_loaded=True,controls_busy=False,room={'phase':'setup'},
                            status=SimpleNamespace(set=calls.append),
                            run_async=lambda *_:self.fail('Must reuse the existing lobby.'))
        resume_create(gui,request)
        self.assertEqual(calls,['Resumed your lobby on East.'])

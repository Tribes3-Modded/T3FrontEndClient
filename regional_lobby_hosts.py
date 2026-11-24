"""Pick an invited Direct Host before submitting a single Create lobby request."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from community_transport import CommunityError
from direct_network import read_json
from map_sync_contract import SESSION_VERSION
from steam_identity import SteamIdentityError


AUTO = 'Auto (best ping)'


@dataclass(frozen=True)
class HostChoice:
    label: str
    connection: dict | None
    row: dict | None = None


@dataclass(frozen=True)
class CreateLobby:
    name: str
    map_id: str | None
    locked: bool
    match_type: str
    host_label: str = ''


def endpoint(connection):
    return (connection['hostname'].lower(),connection['public_address'],connection['https_port'])


def host_choices(directory, local, current, validate, *, current_private, auto_access):
    candidates = {}
    for row in directory.rows():
        if not row['live'] or not row['compatible']:
            continue
        address = (row['hostname'],row['address'],row['port'])
        if current_private and address == endpoint(current):
            connection = current
        else:
            path = local/'directory-invitations'/(row['server_id']+'.json')
            try:
                connection = validate(row,read_json(path,16384))
            except (OSError,ValueError):
                connection = None
            if connection is not None and 'access_token' not in connection:
                connection = None
            if connection is None and (not auto_access or 'private_enrollment' not in row):
                continue
        label = row['name']
        if label.casefold() == AUTO.casefold() or any(host.label.casefold()==label.casefold()
                                                    for host in candidates.values()):
            label += ' · ' + row['server_id'][:8]
        candidates[address] = HostChoice(label,connection,row)
    if current_private and endpoint(current) not in candidates:
        label = current['hostname']
        if any(host.label.casefold()==label.casefold() for host in candidates.values()):
            label += f":{current['https_port']} (current)"
        candidates[endpoint(current)] = HostChoice(label,current)
    return sorted(candidates.values(),key=lambda host:host.label.casefold())


def lobby_options(request, caps):
    if not caps.get('gameClientReady') or not caps.get('matchStartEnabled') or caps.get('publicOnly'):
        raise CommunityError('This host does not allow private lobby creation with this invitation.')
    options = {}
    if request.map_id and caps.get('mapSessionSync') == SESSION_VERSION:
        if not any(row['id']==request.map_id for row in caps.get('maps',())):
            raise CommunityError('The selected starting map is unavailable on this host.')
        options['map_id'] = request.map_id
    if request.locked and not caps.get('privateLobbyAdmission'):
        raise CommunityError('This host does not support locking a lobby.')
    if request.match_type!='standard' and not caps.get('lobbyMatchTypes'):
        raise CommunityError('This host does not offer the selected match type.')
    if caps.get('privateLobbyAdmission'):
        options['locked'] = request.locked
    if caps.get('lobbyMatchTypes'):
        options['match_type'] = request.match_type
    return options


def choose_host(candidates, request, probe, *, latency, chosen=None):
    def check(host):
        selected,caps = probe(host)
        return selected,lobby_options(request,caps)

    if chosen is not None:
        return check(chosen)
    if not candidates:
        raise CommunityError('No host is available for lobby creation.')
    if len(candidates)==1:
        return check(candidates[0])

    def ping(host):
        try:
            return latency(host),host
        except (CommunityError,OSError,ValueError):
            return None

    with ThreadPoolExecutor(max_workers=min(6,len(candidates)),thread_name_prefix='lobby-hosts') as pool:
        results = [result for result in pool.map(ping,candidates) if result is not None]
    for _, host in sorted(results,key=lambda item:item[0]):
        try:
            return check(host)
        except (CommunityError,OSError,ValueError):
            continue
    raise CommunityError('No host is available for this lobby. Choose a different map or try again.')


def submit_lobby(gui, request, options):
    def created(room):
        gui.render(room)
        gui.show_panel('lobbies')
        gui.status.set('Lobby hosted on '+request.host_label+'.')
    if gui.run_async(lambda:gui.lobby.create(request.name,**options),created):
        gui.status.set('Creating lobby on '+request.host_label+'…')


def resume_create(gui, request):
    """Complete a switched host request after its normal capability/resume checks."""
    if gui.closing:
        return
    if not gui.capabilities_loaded or gui.controls_busy:
        gui.root.after(150,lambda:resume_create(gui,request))
        return
    if gui.room is not None:
        gui.status.set('Resumed your lobby on '+request.host_label+'.')
        return
    try:
        options = lobby_options(request,gui.caps)
    except CommunityError as exc:
        gui.status.set(str(exc))
        return
    submit_lobby(gui,request,options)


def install_picker(gui, directory, local, current, on_connected, validate, probe, can_change_host, show_directory, *, auto_access):
    import threading
    import tkinter as tk
    from tkinter import ttk
    from dataclasses import replace
    from directory_transport import measure_ping

    parent = gui.lobby_create_button.master
    column = int(gui.lobby_create_button.grid_info()['column'])
    row = tk.Frame(parent,bg=parent.cget('bg'))
    row.grid(row=4,column=column,sticky='w',padx=(12 if column else 0,0),pady=(6,0))
    gui.label(row,'LOBBY HOST',9,bg=parent.cget('bg')).pack(side='left',padx=(0,8))
    choice = tk.StringVar(gui.root,value=AUTO)
    picker = ttk.Combobox(row,textvariable=choice,width=23,state='readonly')
    picker.pack(side='left')
    ttk.Button(row,text='Browse…',command=show_directory).pack(side='left',padx=(8,0))
    saved = {}
    def options():
        return host_choices(directory,local,current,validate,current_private=not gui.lobby.public_only,
                            auto_access=auto_access)
    def latency(host):
        endpoint_row = host.row or {'hostname':host.connection['hostname'],
                                    'address':host.connection['public_address'],'port':host.connection['https_port']}
        return measure_ping(endpoint_row)
    def display_hosts(hosts):
        saved.clear()
        saved.update((host.label,host) for host in hosts)
        picker.configure(values=(AUTO,*saved))
    display_hosts(options())
    picker.configure(postcommand=lambda:display_hosts(options()))
    refreshing = threading.Event()
    def warm_directory():
        if gui.closing:
            return
        if not refreshing.is_set():
            refreshing.set()
            def fetch():
                try:
                    directory.refresh()
                finally:
                    refreshing.clear()
            threading.Thread(target=fetch,daemon=True,name='lobby-directory').start()
        gui.root.after(20_000,warm_directory)
    gui.root.after_idle(warm_directory)

    def refresh():
        directory.refresh()
        return options()

    def begin():
        if not can_change_host():
            gui.status.set('Leave your current lobby or game before creating another lobby.')
            return
        try:
            name = gui.player_name_for_action()
        except (ValueError,SteamIdentityError) as exc:
            gui.status.set(str(exc))
            return
        selected_map = next((item['id'] for item in gui.map_options
                             if item['label']==gui.create_map_name.get()),None)
        locked = getattr(gui,'lock_lobby',None)
        match_type = getattr(gui,'lobby_match_type',None)
        request = CreateLobby(name,selected_map,bool(locked and locked.get()),
                              match_type.get().lower() if match_type else 'standard')
        manual = saved.get(choice.get())
        if choice.get()!=AUTO and manual is None:
            gui.status.set('That lobby host is unavailable. Choose Auto or another server.')
            return
        def decide():
            if manual is not None:
                return choose_host((),request,probe,chosen=manual,latency=latency)
            return choose_host(options() if directory.online else refresh(),request,probe,latency=latency)
        def chosen(result):
            if not can_change_host():
                return
            target,host_options = result
            planned = replace(request,host_label=target.label)
            if endpoint(target.connection)==endpoint(current):
                submit_lobby(gui,planned,host_options)
            else:
                on_connected((target.connection,planned))
                gui.close()
        if gui.run_async(decide,chosen):
            gui.status.set('Checking lobby host…' if manual else 'Finding the best lobby host…')

    gui.lobby_create_button.configure(command=begin)
    gui.create_button.configure(command=begin)

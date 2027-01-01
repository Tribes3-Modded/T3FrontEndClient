"""Real Tk control state with delayed lobby replies; no native game or live server."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import copy,gc,threading,time,tkinter as tk,unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from desktop_launcher import Desktop
from community_maps import BY_ID
from community_transport import CommunityClient, CommunityError, CommunityConnectionError, MATCH_MODE_LABELS
from map_sync_contract import CATALOG_VERSION
from test_desktop_launcher import FakeLobby,FakeGame

class DesktopRecoveryTests(unittest.TestCase):
 def setUp(self):
  self.root=tk.Tk();self.root.withdraw();self.lobby=FakeLobby();self.game=FakeGame()
  profile=TemporaryDirectory();self.addCleanup(profile.cleanup)  # never the developer's own saved settings
  self.app=Desktop(self.root,self.lobby,lambda _:self.game,name_settings_dir=profile.name)
  self.wait(lambda:not self.app.busy);self.app.render(copy.deepcopy(self.lobby.room))
 def tearDown(self):
  if not self.app.closing:self.app.close()
  self.app.close_worker.join(3);gc.collect()
 def wait(self,predicate):
  deadline=time.monotonic()+5
  while time.monotonic()<deadline:
   self.root.update()
   if predicate():return
   time.sleep(.01)
  self.fail('UI operation did not finish')
 def choose(self, name):
  self.app.map_name.set(self.app.map_picker_labels[name])
  self.app.choose_map()

 def assert_map_choice(self, name):
  choice = self.app.map_name.get()
  self.assertEqual(choice, self.app.map_picker_labels[name])
  self.assertIn(choice, self.app.map_combo['values'])

 def test_selection_while_refresh_is_busy_is_not_dropped_or_overwritten(self):
  entered,release=threading.Event(),threading.Event();old=copy.deepcopy(self.lobby.room)
  def refresh():entered.set();release.wait(3);return old
  self.app.run_async(refresh,self.app.render);self.assertTrue(entered.wait(2))
  try:
   self.choose('Drydock');self.app.render(old)
   self.assert_map_choice('Drydock')
   self.assertEqual(str(self.app.start_button['state']),'disabled')
   self.app.call_action('start');self.assertNotIn(('start',{}),self.lobby.calls)
  finally:release.set()
  self.wait(lambda:not self.app.busy and self.app.pending_map is None)
  self.assertIn(('map',{'map':'Drydock'}),self.lobby.calls)
  self.assertEqual(self.app.room['map'],'Drydock')
 def test_latest_of_rapid_map_choices_is_applied_after_first_reply(self):
  entered,release=threading.Event(),threading.Event();action=self.lobby.action
  def delayed(operation,**data):
   if operation=='map'and data['map']=='Drydock':entered.set();release.wait(3)
   return copy.deepcopy(action(operation,**data))
  self.lobby.action=delayed;self.choose('Drydock');self.assertTrue(entered.wait(2))
  try:
   self.choose('Torment');self.assert_map_choice('Torment')
  finally:release.set()
  self.wait(lambda:not self.app.busy and self.app.pending_map is None)
  self.assertEqual([data['map']for op,data in self.lobby.calls if op=='map'],['Drydock','Torment'])
  self.assertEqual(self.app.room['map'],'Torment');self.assert_map_choice('Torment')
 def enable_mode_change(self):
  maps = ['Katabatic', 'Drydock']
  self.app.caps.update(roomModeChange=1, lobbyModes={'ctf': maps, 'tdm': maps})
  self.app.render(copy.deepcopy(self.lobby.room))

 def test_map_picker_waits_for_mode_change_reply(self):
  self.enable_mode_change()
  entered, release = threading.Event(), threading.Event()
  original = self.lobby.action

  def action(operation, **data):
   if operation == 'mode':
    self.lobby.calls.append((operation, data))
    entered.set()
    release.wait(3)
    self.lobby.room['matchMode'] = data['matchMode']
    return copy.deepcopy(self.lobby.room)
   return original(operation, **data)

  self.lobby.action = action
  self.app.room_mode.set(MATCH_MODE_LABELS['tdm'])
  self.app.choose_room_mode()
  try:
   self.assertTrue(entered.wait(2))
   self.assertEqual(str(self.app.map_combo['state']), 'disabled')
   self.choose('Drydock')
   self.assertIsNone(self.app.pending_map)
  finally:
   release.set()
  self.wait(lambda: not self.app.busy)
  self.assertEqual(self.app.room['matchMode'], 'tdm')
  self.assert_map_choice('Katabatic')
  self.assertEqual(str(self.app.map_combo['state']), 'readonly')
  self.assertNotIn(('map', {'map': 'Drydock'}), self.lobby.calls)

 def test_queued_mode_change_holds_map_picker_until_rejected(self):
  self.enable_mode_change()
  refreshing, release_refresh = threading.Event(), threading.Event()
  changing, release_change = threading.Event(), threading.Event()
  original = self.lobby.action

  def refresh():
   refreshing.set()
   release_refresh.wait(3)
   return copy.deepcopy(self.lobby.room)

  def action(operation, **data):
   if operation == 'mode':
    changing.set()
    release_change.wait(3)
    raise CommunityError('Mode rejected')
   return original(operation, **data)

  self.lobby.action = action
  self.app.run_async(refresh, self.app.render, background=True)
  try:
   self.assertTrue(refreshing.wait(2))
   self.assertEqual(str(self.app.map_combo['state']), 'readonly')
   self.app.room_mode.set(MATCH_MODE_LABELS['tdm'])
   self.app.choose_room_mode()
   self.assertIsNotNone(self.app.queued_action)
   self.assertEqual(str(self.app.map_combo['state']), 'disabled')
   release_refresh.set()
   self.wait(changing.is_set)
   self.assertEqual(str(self.app.map_combo['state']), 'disabled')
  finally:
   release_refresh.set()
   release_change.set()
  self.wait(lambda: not self.app.busy)
  self.assertEqual(self.app.room_mode.get(), MATCH_MODE_LABELS['ctf'])
  self.assertEqual(str(self.app.map_combo['state']), 'readonly')
  self.assertIn('Mode rejected', self.app.status.get())
  self.choose('Drydock')
  self.wait(lambda: not self.app.busy and self.app.pending_map is None)
  self.assertIn(('map', {'map': 'Drydock'}), self.lobby.calls)

 def match_control_fixture(self, *, stop_error=None, reset_error=None):
  match = {'id': 'a' * 32}
  self.lobby.room.update(phase='ready', match=match)
  self.app.render(copy.deepcopy(self.lobby.room))
  original = self.lobby.action

  def action(operation, **data):
   if operation == 'stop':
    self.lobby.calls.append((operation, data))
    if stop_error:
     raise stop_error
    self.lobby.room['phase'] = 'stopping'
    return copy.deepcopy(self.lobby.room)
   if operation == 'reset':
    self.lobby.calls.append((operation, data))
    if reset_error:
     raise reset_error
    if self.lobby.room['phase'] not in ('stopped', 'ended', 'failed'):
     raise CommunityError('The previous match has not finished cleanup.')
    self.lobby.room.update(phase='setup', match=None)
    return copy.deepcopy(self.lobby.room)
   return copy.deepcopy(original(operation, **data))

  self.lobby.action = action

 def refresh_lobby_now(self):
  self.root.after_cancel(self.app.refresh_handle)
  self.app.refresh()
  self.wait(lambda: not self.app.busy and self.app.queued_action is None)

 def test_stop_match_waits_for_cleanup_then_opens_new_setup_once(self):
  self.match_control_fixture()
  self.app.stop_button.invoke()
  self.wait(lambda: not self.app.busy and self.app.room['phase'] == 'stopping')
  self.refresh_lobby_now()
  self.assertNotIn(('reset', {}), self.lobby.calls)
  self.assertEqual(str(self.app.leave_button['state']), 'normal')

  self.lobby.room['phase'] = 'stopped'
  self.refresh_lobby_now()
  self.assertEqual(self.app.room['phase'], 'setup')
  self.assertEqual(self.app.room['code'], self.lobby.room['code'])
  self.refresh_lobby_now()
  actions = [op for op, _ in self.lobby.calls if op in ('stop', 'reset')]
  self.assertEqual(actions, ['stop', 'reset'])

 def test_stop_setup_waits_until_restart_releases_new_setup(self):
  self.match_control_fixture()
  self.app.stop_button.invoke()
  self.wait(lambda: not self.app.busy and self.app.room['phase'] == 'stopping')
  self.lobby.room.update(phase='stopped', restart={'stage': 'draining', 'reason': 'Test restart'})
  self.refresh_lobby_now()
  self.assertEqual(str(self.app.reset_button['state']), 'disabled')
  self.assertNotIn(('reset', {}), self.lobby.calls)

  del self.lobby.room['restart']
  self.refresh_lobby_now()
  self.assertEqual(self.app.room['phase'], 'setup')
  self.assertEqual(self.lobby.calls.count(('reset', {})), 1)

 def test_failed_stop_never_opens_new_setup_automatically(self):
  self.match_control_fixture(stop_error=CommunityConnectionError('Stop was not confirmed.'))
  self.app.stop_button.invoke()
  self.wait(lambda: not self.app.busy)
  self.assertEqual(self.app.status.get(), 'Stop was not confirmed.')
  self.lobby.room['phase'] = 'stopped'
  self.refresh_lobby_now()
  self.assertNotIn(('reset', {}), self.lobby.calls)
  self.assertEqual(str(self.app.reset_button['state']), 'normal')

  self.app.reset_button.invoke()
  self.wait(lambda: not self.app.busy and self.app.room['phase'] == 'setup')
  self.assertEqual(self.lobby.calls.count(('reset', {})), 1)

 def test_stop_setup_ignores_a_replacement_match(self):
  self.match_control_fixture()
  self.app.stop_button.invoke()
  self.wait(lambda: not self.app.busy and self.app.room['phase'] == 'stopping')
  self.lobby.room.update(phase='stopped', match={'id': 'b' * 32})
  self.refresh_lobby_now()
  self.assertNotIn(('reset', {}), self.lobby.calls)
  self.assertEqual(self.app.room['match']['id'], 'b' * 32)

 def test_setup_rejection_leaves_the_manual_action_available(self):
  self.match_control_fixture(reset_error=CommunityError('The previous match has not finished cleanup.'))
  self.app.stop_button.invoke()
  self.wait(lambda: not self.app.busy and self.app.room['phase'] == 'stopping')
  self.lobby.room['phase'] = 'failed'
  self.refresh_lobby_now()
  self.assertEqual(self.app.room['phase'], 'failed')
  self.assertEqual(self.app.status.get(), 'The previous match has not finished cleanup.')
  self.assertEqual(str(self.app.reset_button['state']), 'normal')
  self.refresh_lobby_now()
  self.assertEqual(self.lobby.calls.count(('reset', {})), 1)

 def test_finished_lobby_can_be_left_without_new_setup(self):
  self.app.render(dict(self.lobby.room,phase='stopped'))
  self.assertEqual(str(self.app.leave_button['state']),'normal')
  self.app.leave_button.invoke();self.wait(lambda:not self.app.busy and self.app.room is None)
 def test_join_passes_the_displayed_map_to_game_owner(self):
  expected=[]
  def start(*,expected_map=None):expected.append(expected_map)
  self.game.start=start;self.app.render(dict(self.lobby.room,phase='ready'))
  self.app.join_game();self.wait(lambda:not self.app.busy)
  self.assertEqual(expected,['Katabatic'])
 def test_close_releases_membership_without_blocking_tk(self):
  self.app.close();self.app.close_worker.join(3)
  self.assertFalse(self.app.close_worker.is_alive());self.assertIn(('leave',{}),self.lobby.calls)
 def test_window_handoff_preserves_running_lobby_membership(self):
  self.lobby.room.update(phase='ready', match={'id': 'a' * 32, 'status': 'ready'})
  self.app.render(copy.deepcopy(self.lobby.room))
  try:
   self.app.close(keep_window=True)
   self.app.close_worker.join(3)
   self.assertFalse(self.app.close_worker.is_alive())
   self.assertNotIn(('leave', {}), self.lobby.calls)
  finally:
   self.root.destroy()
 def test_closing_local_match_panel_preserves_running_local_lobby(self):
  self.lobby.local_host = True
  self.lobby.room.update(phase='ready', match={'id': 'a' * 32, 'status': 'ready'})
  self.app.render(copy.deepcopy(self.lobby.room))
  self.app.close()
  self.app.close_worker.join(3)
  self.assertFalse(self.app.close_worker.is_alive())
  self.assertNotIn(('leave', {}), self.lobby.calls)
 def test_capability_handshake_recovers_existing_lobby_without_creating_another(self):
  self.app.render(None);resumed=[]
  def resume():resumed.append(True);return copy.deepcopy(self.lobby.room)
  self.lobby.resume=resume
  self.app.set_capabilities({'matchStartEnabled':True,'gameClientReady':True,'lobbyResumeEnabled':True})
  self.wait(lambda:not self.app.busy and self.app.room is not None)
  self.assertEqual(resumed,[True]);self.assertFalse(any(op=='create'for op,*_ in self.lobby.calls))
 def test_recovered_running_lobby_can_be_left_without_reentering_game(self):
  self.app.render(None)
  self.lobby.room.update(phase='ready', match={'id': 'a' * 32, 'status': 'ready'})
  self.lobby.resume = lambda: copy.deepcopy(self.lobby.room)
  self.lobby.lock = threading.RLock()
  self.lobby.code = self.lobby.room['code']
  self.app.set_capabilities({'matchStartEnabled': True, 'gameClientReady': True, 'lobbyResumeEnabled': True})
  self.wait(lambda: not self.app.busy and self.app.room is not None)
  self.assertEqual(str(self.app.leave_button['state']), 'normal')
  self.app.leave_button.invoke()
  self.wait(lambda: not self.app.busy and self.app.room is None)
  self.assertEqual(self.app.status.get(), 'Left lobby.')
  self.assertFalse(self.game.started)
  self.assertIsNone(self.lobby.code)
 def test_lost_map_reply_keeps_choice_and_confirms_without_repeating_post(self):
  original=self.lobby.action;lost=[]
  def action(operation,**data):
   result=copy.deepcopy(original(operation,**data))
   if operation=='map'and not lost:
    lost.append(True);raise CommunityConnectionError('reply lost')
   return result
  self.lobby.action=action;self.choose('Drydock')
  self.wait(lambda:self.app.map_retry_count==1 and not self.app.busy)
  self.assert_map_choice('Drydock')
  self.assertEqual(str(self.app.start_button['state']),'disabled')
  self.wait(lambda:self.app.pending_map is None and not self.app.busy)
  self.assertEqual(self.app.room['map'],'Drydock')
  self.assertEqual(sum(op=='map'for op,_ in self.lobby.calls),1)
  self.assertTrue(any(op=='state'for op,_ in self.lobby.calls))
 def test_connection_loss_before_map_post_reads_back_then_applies_choice(self):
  original=self.lobby.action;lost=[]
  def action(operation,**data):
   if operation=='map'and not lost:
    lost.append(True);raise CommunityConnectionError('not delivered')
   return copy.deepcopy(original(operation,**data))
  self.lobby.action=action;self.choose('Drydock')
  self.wait(lambda:self.app.pending_map is None and not self.app.busy)
  self.assertEqual(self.app.room['map'],'Drydock')
  operations = [op for op, _ in self.lobby.calls]
  self.assertEqual(operations.count('map'), 1)
  self.assertIn('state', operations[:operations.index('map')])
 def test_persistent_outage_stops_retrying_and_reselecting_can_recover(self):
  original=self.lobby.action;calls=[]
  def offline(operation,**data):calls.append(operation);raise CommunityConnectionError('offline')
  self.lobby.action=offline;self.choose('Drydock')
  self.wait(lambda:self.app.map_retry_count==3 and not self.app.busy)
  # Normal periodic refreshes may also read state during the outage.
  self.assertEqual(calls.count('map'),1);self.assertGreaterEqual(calls.count('state'),2)
  self.assert_map_choice('Drydock')
  self.assertEqual(str(self.app.start_button['state']),'disabled')
  self.assertEqual(self.app.map_retry_at,float('inf'))
  self.lobby.action=original;self.choose('Torment')
  self.wait(lambda:self.app.pending_map is None and not self.app.busy)
  self.assertEqual(self.app.room['map'],'Torment')
 def test_server_rejection_does_not_retry_a_denied_selection(self):
  calls=[]
  def denied(operation,**data):calls.append(operation);raise CommunityError('Only leader can choose')
  self.lobby.action=denied;self.choose('Drydock')
  self.wait(lambda:self.app.pending_map is None and not self.app.busy)
  self.assertEqual(calls,['map']);self.assert_map_choice('Katabatic')
 def background_refresh(self,reply):
  entered,release=threading.Event(),threading.Event();original=self.lobby.action
  def action(operation,**data):
   if operation=='state':entered.set();release.wait(3);return copy.deepcopy(reply)
   return original(operation,**data)
  self.lobby.action=action
  self.root.after_cancel(self.app.refresh_handle);self.app.refresh()
  self.assertTrue(entered.wait(2));self.addCleanup(release.set)
  return release
 def test_background_lobby_refresh_keeps_setup_buttons_stable(self):
  widgets=(self.app.blue_button,self.app.red_button,self.app.start_button,self.app.leave_button)
  before=[str(w['state'])for w in widgets]
  release=self.background_refresh(self.lobby.room)
  self.assertTrue(self.app.busy);self.assertFalse(self.app.controls_busy)
  self.app.render(self.app.room)
  self.assertEqual([str(w['state'])for w in widgets],before)
  release.set();self.wait(lambda:not self.app.busy)
  self.assertEqual([str(w['state'])for w in widgets],before)
 def test_background_lobby_refresh_cannot_restore_setup_after_match_start(self):
  self.app.caps['lobbyStartCancellation'] = True
  self.lobby.code, self.lobby.token, self.lobby.player_id = 'ABC234', 'token', 'one'
  starting = dict(self.app.room, phase='starting', match={'id': 'match', 'status': 'starting'})
  self.lobby.request_match_start = Mock(return_value=starting)
  self.lobby.cancel_lobby_start = Mock()
  release = self.background_refresh(self.app.room)
  self.root.after_cancel(self.app.refresh_handle)

  self.app.start_button.invoke()
  self.wait(lambda: self.app.room['phase'] == 'starting')
  release.set()
  self.wait(lambda: not self.app.busy)

  self.assertEqual(self.app.room.get('match'), starting['match'])
  self.assertEqual(str(self.app.start_button['state']), 'disabled')
  self.lobby.request_match_start.assert_called_once()
  self.lobby.action = Mock(return_value=dict(starting, phase='ready', match={'id': 'match', 'status': 'ready'}))
  self.app.refresh()
  self.wait(lambda: not self.app.busy and self.app.lobby_start is None)
  self.assertEqual(str(self.app.game_button['state']), 'normal')

 def test_join_clicked_during_refresh_is_queued_once_and_not_lost(self):
  ready=dict(self.lobby.room,phase='ready');self.app.render(ready)
  release=self.background_refresh(ready)
  self.assertEqual(str(self.app.game_button['state']),'normal')
  self.app.game_button.invoke();self.app.game_button.invoke()
  self.assertIsNotNone(self.app.queued_action);self.assertFalse(self.game.started)
  self.assertEqual(str(self.app.game_button['state']),'disabled')
  release.set();self.wait(lambda:not self.app.busy and self.game.started)
  self.assertIsNone(self.app.queued_action)
 def test_team_clicked_during_refresh_is_applied_after_fresh_state(self):
  release=self.background_refresh(self.lobby.room)
  self.app.blue_button.invoke();self.app.blue_button.invoke()
  self.assertFalse(any(op=='team'for op,_ in self.lobby.calls))
  release.set();self.wait(lambda:not self.app.busy and self.app.queued_action is None)
  self.assertEqual([data for op,data in self.lobby.calls if op=='team'],[{'team':'blue'}])
 def test_live_match_poll_keeps_refresh_button_enabled(self):
  self.app.caps['spectateEnabled']=True;self.app.set_entry_open(True);self.app.render_live_controls()
  entered,release=threading.Event(),threading.Event()
  def matches():entered.set();release.wait(3);return[]
  self.lobby.live_matches=matches;self.addCleanup(release.set)
  self.root.after_cancel(self.app.live_refresh_handle);self.app.live_tick()
  self.assertTrue(entered.wait(2));self.app.render_live_controls()
  self.assertEqual(str(self.app.live_refresh_button['state']),'normal')
  release.set();self.wait(lambda:not self.app.live_request_busy)
  self.assertEqual(str(self.app.live_refresh_button['state']),'normal')

 def test_selected_match_refresh_keeps_counts_and_shows_only_current_lobby_players(self):
  current_id, other_id = 'a'*32, 'b'*32
  matches = [dict(id=match_id, map='Katabatic', label=BY_ID['Katabatic'].label,
                  playerCount=count, playerCapacity=24, spectatorCount=0, spectatorCapacity=25,
                  canSpectate=True) for match_id,count in ((current_id,2),(other_id,4))]
  transport = CommunityClient('test.invalid',443,'100.64.0.1',{})
  transport._request = Mock(return_value={'matches':matches})
  self.lobby.live_matches = transport.live_matches
  self.lobby.room.update(match={'id':current_id,'status':'ready'})
  self.lobby.room['players'][0]['team'] = 'blue'
  self.lobby.room['players'][1]['team'] = 'red'
  self.app.room = copy.deepcopy(self.lobby.room)
  self.app.caps['spectateEnabled'] = True
  self.app.set_entry_open(True)
  self.app.render_live_matches(matches)

  def select_and_refresh(match_id):
   previous_calls = transport._request.call_count
   self.app.live_list.selection_set(match_id)
   self.app.select_live_match(None)
   self.wait(lambda:not self.app.live_request_busy)
   self.assertGreater(transport._request.call_count,previous_calls)
   transport._request.assert_called_with('matches',use_lobby_token=False)

  select_and_refresh(current_id)
  table = self.app.live_roster_table
  self.assertEqual([table.item(row,'values') for row in table.get_children()],[('One','Two')])
  select_and_refresh(other_id)
  self.assertEqual(table.get_children(),())
  self.assertEqual(self.app.live_list.set(other_id,'players'),'4 / 24')


 def test_team_reasons_are_optional_and_scoped_to_listed_matches(self):
  ident = 'a' * 32
  client = CommunityClient('test.invalid', 443, '100.64.0.1', {})
  client.server_maps = {'Katabatic': 'Katabatic'}
  response = {'matches': [dict(id=ident, map='Katabatic', label='Katabatic', playerCount=1,
                               playerCapacity=24, spectatorCount=0, spectatorCapacity=25, canSpectate=True)]}
  client._request = Mock(return_value=response)
  self.assertNotIn('teamBlocks', client.live_matches()[0])
  response['matchTeamBlocks'] = {ident: {'blue': 'Wait 5s'}}
  self.assertEqual(client.live_matches()[0]['teamBlocks'], {'blue': 'Wait 5s'})
  for invalid in ({'b' * 32: {}}, {ident: {'green': 'Wait'}}, {ident: {'blue': 2}}, {ident: {'red': 'x'*161}}):
   response['matchTeamBlocks'] = invalid
   with self.assertRaises(CommunityError):
    client.live_matches()

 def test_live_rosters_refresh_when_the_server_catalog_changes_while_browsing(self):
  old, new = 'a' * 32, 'b' * 32
  transport = CommunityClient('test.invalid', 443, '100.64.0.1', {})
  transport.server_maps = {'Katabatic': 'Katabatic'}
  maps = [{'id': 'Katabatic', 'label': 'Katabatic Renamed'}, {'id': 'DraftT2028', 'label': 'New Arena'}]
  matches = [dict(id=identity, map=option['id'], label=option['label'], playerCount=1, playerCapacity=24,
                  spectatorCount=0, spectatorCapacity=25, canSpectate=True)
             for identity, option in zip((old, new), maps)]
  roster = {old: [{'name': 'Blue Pilot', 'team': 'blue'}], new: [{'name': 'Red Pilot', 'team': 'red'}]}
  replies = {'matches': {'matches': matches, 'matchRosters': roster},
             'capabilities': {'mapFileSync': CATALOG_VERSION, 'maps': maps}}
  transport._request = Mock(side_effect=lambda route, **_kwargs: replies[route])

  self.lobby.live_matches = transport.live_matches
  self.app.set_entry_open(True)
  self.app.caps['spectateEnabled'] = True
  self.app.refresh_live_matches()
  self.wait(lambda: not self.app.live_request_busy)
  self.assertEqual(set(self.app.live_targets), {old, new})
  self.assertEqual([call.args[0] for call in transport._request.call_args_list], ['matches', 'capabilities'])
  for identity, expected in ((old, ('Blue Pilot', '')), (new, ('', 'Red Pilot'))):
   self.app.live_list.selection_set(identity)
   self.app.render_live_roster()
   table = self.app.live_roster_table
   self.assertEqual([table.item(row, 'values') for row in table.get_children()], [expected])

 def test_setup_wire_list_is_separate_from_live_matches_and_join_uses_an_opaque_id(self):
  lobby_id, match_id = 'a' * 32, 'b' * 32
  transport = CommunityClient('test.invalid', 443, '100.64.0.1', {})
  transport.server_maps = {'Katabatic': 'Katabatic'}
  setup = dict(id=lobby_id, map='Katabatic', label='Katabatic', matchMode='ctf',
               playerCount=1, playerCapacity=24, canJoin=True, joinReason='')
  match = dict(id=match_id, map='Katabatic', label='Katabatic', playerCount=2, playerCapacity=24,
               spectatorCount=0, spectatorCapacity=25, canSpectate=True)
  joined = {'lobbyId': lobby_id, 'room': {'code': 'ABC234', 'playerId': 'pilot'}, 'token': 'k' * 32}
  transport._request = Mock(return_value={'matches': [match], 'lobbies': [setup]})
  self.assertEqual(transport.live_matches(), [match, dict(setup, setup=True, canSpectate=False)])
  for invalid in (dict(setup, id=match_id), dict(setup, code='ABC234'), dict(setup, playerCount=25)):
   transport._request.return_value = {'matches': [match], 'lobbies': [invalid]}
   with self.assertRaises(CommunityError):
    transport.live_matches()

  transport._request.return_value = joined
  self.assertEqual(transport.join_setup_lobby(lobby_id, 'Pilot'), joined['room'])
  transport._request.assert_called_with('join-lobby', {'lobbyId': lobby_id, 'name': 'Pilot'}, use_lobby_token=False)
  self.assertEqual(transport.code, 'ABC234')

 def test_guard_the_list_shows_when_the_match_details_are_out_of_date(self):
  lobby_id, match_id = 'a' * 32, 'b' * 32
  transport = CommunityClient('test.invalid', 443, '100.64.0.1', {})
  transport.server_maps = {'Katabatic': 'Katabatic'}
  setup = dict(id=lobby_id, map='Katabatic', label='Katabatic', matchMode='ctf',
               playerCount=1, playerCapacity=24, canJoin=True, joinReason='')
  match = dict(id=match_id, map='Katabatic', label='Katabatic', playerCount=2, playerCapacity=24,
               spectatorCount=0, spectatorCapacity=25, canSpectate=True)
  reply = {'matches': [match], 'lobbies': [setup]}
  for extra, label in (({}, None), ({'matchDetailsStale': True}, 'Updating'),
                       ({'matchDetailsStale': True, 'matchStates': {match_id: 'ending'}}, 'Ending')):
   transport._request = Mock(return_value={**reply, **extra})
   self.assertEqual([row.get('stateLabel') for row in transport.live_matches()], [label, None])

 def test_guard_the_browser_says_when_a_match_or_lobby_is_between_two_states(self):
  lobby_id, match_id = 'a' * 32, 'b' * 32
  transport = CommunityClient('test.invalid', 443, '100.64.0.1', {})
  transport.server_maps = {'Katabatic': 'Katabatic'}
  setup = dict(id=lobby_id, map='Katabatic', label='Katabatic', matchMode='ctf',
               playerCount=1, playerCapacity=24, canJoin=True, joinReason='')
  match = dict(id=match_id, map='Katabatic', label='Katabatic', playerCount=2, playerCapacity=24,
               spectatorCount=0, spectatorCapacity=25, canSpectate=True)
  reply = {'matches': [match], 'lobbies': [setup]}
  for states, labels in (({}, (None, None)),
                         ({'matchStates': {match_id: 'starting'}, 'lobbyStates': {lobby_id: 'between'}},
                          ('Starting', 'Between matches')),
                         ({'matchStates': {match_id: 'later', lobby_id: 'ending'}, 'lobbyStates': {match_id: 'between'}},
                          (None, None))):
   transport._request = Mock(return_value={**reply, **states})
   rows = transport.live_matches()
   self.assertEqual(tuple(row.get('stateLabel') for row in rows), labels)
   self.app.render_live_matches(rows)
   shown = [self.app.live_list.item(row['id'], 'values')[-1] for row in rows]
   self.assertEqual(shown[1], labels[1] or 'In setup')
   self.assertEqual(shown[0] == 'Starting', labels[0] == 'Starting')
  transport._request = Mock(return_value={**reply, 'matchStates': []})
  with self.assertRaises(CommunityError):
   transport.live_matches()

 def test_the_lead_goes_to_the_server_as_a_lobby_action(self):
  transport = CommunityClient('test.invalid', 443, '100.64.0.1', {})
  transport.code, transport.token, transport.player_id = 'ABC234', 'k' * 32, 'one'
  room = {'code': 'ABC234', 'playerId': 'one'}
  transport._request = Mock(return_value={'room': room})
  self.assertEqual(transport.action('leader', playerId='two'), room)
  transport._request.assert_called_once_with('leader', {'code': 'ABC234', 'playerId': 'two'})

 def test_remote_lobby_discovery_uses_the_open_only_route(self):
  transport = CommunityClient('test.invalid', 443, '100.64.0.1', {})
  transport._request = Mock(return_value={'matches': [], 'lobbies': []})
  self.assertEqual(transport.live_matches(open_only=True), [])
  transport._request.assert_called_once_with('open-lobbies', use_lobby_token=False)
  self.assertEqual(transport.live_matches(), [])
  transport._request.assert_called_with('matches', use_lobby_token=False)

 def test_live_matches_still_reject_unadvertised_maps_after_one_catalog_refresh(self):
  transport = CommunityClient('test.invalid', 443, '100.64.0.1', {})
  transport.server_maps = {'Katabatic': 'Katabatic'}
  replies = {'matches': {'matches': [dict(id='a' * 32, map='DraftT2028', label='New Arena', playerCount=0,
                                         playerCapacity=24, spectatorCount=0, spectatorCapacity=25,
                                         canSpectate=True)]},
             'capabilities': {'mapFileSync': CATALOG_VERSION,
                              'maps': [{'id': 'Katabatic', 'label': 'Katabatic'}]}}
  transport._request = Mock(side_effect=lambda route, **_kwargs: replies[route])
  with self.assertRaisesRegex(CommunityError, 'Invalid live match list'):
   transport.live_matches()
  self.assertEqual([call.args[0] for call in transport._request.call_args_list], ['matches', 'capabilities'])

if __name__=='__main__':unittest.main()

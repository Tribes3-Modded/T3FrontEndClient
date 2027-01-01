"""Real file staging/consumption boundaries without a native game process."""
import hidden_windows
import os
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager, nullcontext, redirect_stdout
import io
import sys
from types import SimpleNamespace
from unittest.mock import patch

import client_entry
import client_preparation

from bulk_asset_cache import BulkStageCache
from client_preparation import EXECUTABLE,consume,digest,lock_stable_game,stable_session_executable,stage
from verified_file_cache import identity, verify_package

class ClientPreparationTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(prefix='tribes-prepared-client-')
  self.root=Path(self.tmp.name).resolve();self.package=self.root/'package';self.source=self.root/'source';self.workspace=self.root/'workspace'
  for p in (self.package,self.source,self.workspace):p.mkdir()
  for root,name,data in ((self.source,EXECUTABLE,b'EXE!'+bytes.fromhex('e8621439ff')+b'payload'),
                         (self.source,Path('Topaz/Content/Paks/original.pak'),b'original-pak'),
                         (self.package,Path('runtime/ue4ss/runtime.dll'),b'runtime'),
                         (self.package,Path('content/Maps/map.uasset'),b'cooked-map')):
   path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
  self.original=self.inventory(self.source)
  self.original['executable_sha256']=digest(self.source/EXECUTABLE)
  self.package_manifest=self.inventory(self.package)
  (self.package/'package-manifest.json').write_text(json.dumps(self.package_manifest))
  self.catalog={'Stonehenge':'a'*64}
  self.source_ids={x['path']:list(identity(self.source/x['path']))for x in self.original['files']}
 def tearDown(self):self.tmp.cleanup()
 def inventory(self,root):
  return {'files':[{'path':p.relative_to(root).as_posix(),'bytes':p.stat().st_size,'sha256':digest(p)}for p in sorted(root.rglob('*'))if p.is_file()]}
 def prepare(self,emit=lambda _:None,**kwargs):
  return stage(self.package,self.source,self.workspace,self.package_manifest,self.original,self.source_ids,'fixture verified bytes',
               catalog=self.catalog,emit=emit,
               cache_factory=lambda p:BulkStageCache(p,filesystem_loader=lambda _:None,emit=lambda _:None),patches=((4,'e8621439ff'),),**kwargs)
 def claim(self,descriptor,**kwargs):
  return consume(self.package,self.source,self.workspace,descriptor['path'],descriptor['sha256'],
                 expected_map='Stonehenge',expected_content_hash='a'*64,**kwargs)
 def test_real_preparation_is_private_and_has_no_profile_or_native_process(self):
  original=(self.source/EXECUTABLE).read_bytes();descriptor=self.prepare();record=self.claim(descriptor)
  run=Path(record['run']);game=run/'game'
  self.assertEqual((self.source/EXECUTABLE).read_bytes(),original)
  self.assertNotEqual(identity(self.source/EXECUTABLE)[:2],identity(game/EXECUTABLE)[:2])
  self.assertEqual((game/EXECUTABLE).read_bytes()[4:9],b'\x90'*5)
  self.assertEqual((game/'Topaz/Content/Maps/map.uasset').read_bytes(),b'cooked-map')
  self.assertEqual((game/EXECUTABLE.parent/'ue4ss/runtime.dll').read_bytes(),b'runtime')
  self.assertFalse((run/'profile').exists());self.assertFalse(record['native_started']);self.assertFalse(record['profile_created'])
 def test_downloaded_sound_packs_are_staged_and_recorded(self):
  from sound_packs import SoundPackCache
  cache=SoundPackCache(self.workspace,'test')
  rows=[]
  for name,raw in (('pack.json',b'{"pack":"T2-ENV"}'),('content/Community/SoundPacks/T2/ENV/SW_a.uasset',b'cooked-sound'),
                   ('content/Maps/map.uasset',b'cooked-map')):
   row={'path':name,'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}
   path=cache.file(row['sha256']);path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
   rows.append((dict(row,path='sound-packs/T2-ENV/pack.json') if name=='pack.json' else row,path))
  # Only pack files under content/Community/SoundPacks/ and pack.json descriptors are accepted.
  descriptor=self.prepare(sound_packs=rows[:2])
  record=self.claim(descriptor);run=Path(record['run'])
  self.assertEqual((run/'game/Topaz/Content/Community/SoundPacks/T2/ENV/SW_a.uasset').read_bytes(),b'cooked-sound')
  self.assertEqual((run/'sound-packs/T2-ENV/pack.json').read_bytes(),b'{"pack":"T2-ENV"}')
  self.assertEqual(record['sound_packs'],[rows[0][0]])
  with self.assertRaisesRegex(ValueError,'Unexpected sound pack file'):
   self.prepare(sound_packs=[rows[2]])
 def test_installed_asset_pack_models_are_staged_and_their_versions_recorded(self):
  # Guard for asset-pack-model-version-match (#614): the descriptor names what the prepared game holds.
  import asset_packs
  rows=[]
  for name,raw in (('content/Community/AssetPacks/TA/BASE/VehiclePad/SK_STN_VehicleSpawner.uasset',b'pad-mesh'),
                   ('content/Community/AssetPacks/TA/BASE/VehiclePad/SK_STN_VehicleSpawner.uexp',b'pad-body')):
   row={'path':name,'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}
   path=asset_packs.model_content_file(self.workspace,row['sha256']);path.parent.mkdir(parents=True,exist_ok=True)
   path.write_bytes(raw);rows.append((row,path))
  record=self.claim(self.prepare(asset_pack_models=(rows,{'TA-BASE':'2026.12.19.002'})));run=Path(record['run'])
  self.assertEqual((run/'game/Topaz/Content/Community/AssetPacks/TA/BASE/VehiclePad/SK_STN_VehicleSpawner.uasset').read_bytes(),b'pad-mesh')
  self.assertEqual(record['asset_pack_models'],{'TA-BASE':'2026.12.19.002'})
  self.assertEqual(self.claim(self.prepare())['asset_pack_models'],{})
 def test_an_asset_pack_model_never_fails_the_stage(self):
  # A model file that would displace another file skips that pack's model (retail look); the join goes on.
  row={'path':'content/Community/AssetPacks/TA/BASE/x.uasset','bytes':3,'sha256':hashlib.sha256(b'abc').hexdigest()}
  import asset_packs
  path=asset_packs.model_content_file(self.workspace,row['sha256']);path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'abc')
  record=self.claim(self.prepare(asset_pack_models=([(row,path),(row,path)],{'TA-BASE':'2026.12.19.002'})))
  self.assertEqual(record['asset_pack_models'],{})
  self.assertFalse((Path(record['run'])/'game/Topaz/Content/Community/AssetPacks').exists())
 # T3BackEndServer#1424: a path too long for Windows in this game folder.
 def cached_rows(self,files,place):
  rows=[]
  for name,raw in files:
   row={'path':name,'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}
   path=place(row['sha256']);path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw);rows.append((row,path))
  return rows
 def too_long(self):
  # 197 characters: a store path still under the downloader's 240, but longer than Windows allows once placed
  # under any game folder (the fixture's is over 62 characters).
  return 'Deep_'+'d'*95+'/Long_'+'x'*84+'.uasset'
 def test_a_sound_pack_that_cannot_be_placed_is_left_out_and_the_join_goes_on(self):
  # Guard for sound-pack-never-blocks-join (#1424): the whole pack, its pack.json too, is left out with one line.
  from sound_packs import SoundPackCache
  cache=SoundPackCache(self.workspace,'test')
  rows=self.cached_rows((('sound-packs/T2-ENV/pack.json',b'{"pack":"T2-ENV"}'),
                         ('content/Community/SoundPacks/T2/ENV/SW_a.uasset',b'cooked-sound'),
                         ('sound-packs/TA-ENV/pack.json',b'{"pack":"TA-ENV"}'),
                         ('content/Community/SoundPacks/TA/ENV/SW_short.uasset',b'ta-short'),
                         ('content/Community/SoundPacks/TA/ENV/'+self.too_long(),b'ta-long')),cache.file)
  lines=[]
  record=self.claim(self.prepare(emit=lines.append,sound_packs=rows,path_limit=259));run=Path(record['run'])
  sounds=run/'game/Topaz/Content/Community/SoundPacks'
  self.assertEqual((sounds/'T2/ENV/SW_a.uasset').read_bytes(),b'cooked-sound')
  self.assertFalse((sounds/'TA').exists())
  self.assertFalse((run/'sound-packs/TA-ENV').exists())
  self.assertEqual([row['path'] for row in record['sound_packs']],['sound-packs/T2-ENV/pack.json'])
  self.assertTrue(any(line.startswith('SOUND_PACK_NOT_STAGED|id=TA-ENV|reason=path_too_long|') for line in lines),lines)
 def test_a_bad_cached_pack_never_blocks_a_join_for_its_own_map_or_another(self):
  # Guard for sound-pack-never-blocks-join and sound-packs-only-the-maps-set (#1424): the bad TA-ENV is already in
  # the cache, as on a Starter that downloaded it before it was unlisted.
  import test_sound_packs as fixtures
  from sound_packs import SoundPackCache, SoundPackSync
  store=fixtures.FakeStore()
  for pack in ('T2-ENV','TA-ENV'):
   store.pack(pack,extra_files={'TA-ENV':{'content/Community/SoundPacks/TA/ENV/'+self.too_long():b'long'}}.get(pack))
  cache=SoundPackCache(self.workspace,'test')
  for sound_set in ('T2','TA'):
   SoundPackSync(fixtures.STORE,cache,opener=store.open,emit=lambda _:None,workers=1).sync(sound_set)
  objectives={}
  for sound_set in ('T2','TA'):
   raw=('return {sound_set="'+sound_set+'"}').encode()
   path=self.workspace/('objectives-'+sound_set+'.lua');path.write_bytes(raw)
   objectives[sound_set]=[({'path':'lua/Map/objectives.lua','bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()},None,path)]
  with patch('sound_packs.index_channel',return_value='test'),redirect_stdout(io.StringIO()):
   self.assertEqual(client_entry.map_sound_sets(self.package,objectives['T2']),('T2',))
   t2=client_entry.installed_sound_packs(self.workspace,{'files':[]},client_entry.map_sound_sets(self.package,objectives['T2']))
   ta=client_entry.installed_sound_packs(self.workspace,{'files':[]},client_entry.map_sound_sets(self.package,objectives['TA']))
   none=client_entry.installed_sound_packs(self.workspace,{'files':[]},client_entry.map_sound_sets(self.package,None))
  self.assertTrue(t2 and all('/TA/' not in row['path'] and 'TA-' not in row['path'] for row,_ in t2))
  self.assertEqual(none,[])
  record=self.claim(self.prepare(sound_packs=t2,path_limit=259))
  self.assertEqual([row['path'] for row in record['sound_packs']],['sound-packs/T2-ENV/pack.json'])
  lines=[]
  record=self.claim(self.prepare(emit=lines.append,sound_packs=ta,path_limit=259))
  self.assertEqual(record.get('sound_packs',[]),[])
  self.assertIn('SOUND_PACK_NOT_STAGED|id=TA-ENV|reason=path_too_long',' '.join(lines))
 def test_an_asset_pack_model_with_a_too_long_path_draws_retail(self):
  # Guard for asset-pack-model-path-limit (#1424).
  import asset_packs
  rows=self.cached_rows((('content/Community/AssetPacks/TA/BASE/'+self.too_long(),b'mesh'),),
                        lambda sha:asset_packs.model_content_file(self.workspace,sha))
  lines=[]
  record=self.claim(self.prepare(emit=lines.append,asset_pack_models=(rows,{'TA-BASE':'2026.12.19.002'}),path_limit=259))
  self.assertEqual(record['asset_pack_models'],{})
  self.assertFalse((Path(record['run'])/'game/Topaz/Content/Community/AssetPacks').exists())
  self.assertTrue(any(line.startswith('ASSET_PACK_MODEL_NOT_STAGED|id=TA-BASE|reason=path_too_long|') for line in lines))
 def test_windows_path_limit_counts_both_names_in_utf16_units(self):
  # A user folder may contain a supplementary character even when every published name is ASCII.
  from content_paths import placed_length
  for sep in ('/', '\\'):
   for marker in ('\u00e9','\udc80','\U0001f680','\ud83d\ude80'):
    prefix='C:'+sep+'Users'+sep+marker+sep
    room=259-len(prefix.encode('utf-16-le','surrogatepass'))//2
    regular=prefix+'d'*(room-42)+sep+'x'
    self.assertEqual(placed_length(regular),259)
    self.assertEqual(placed_length(regular.replace('Users','Usersx')),260)
    self.assertEqual(client_preparation._too_long([regular.replace('Users','Usersx')],259),0)
    for path in (prefix+'x'*room, prefix+'d'*(room-32)+sep+'x'):
     with self.subTest(path=ascii(path)):
      self.assertEqual(client_preparation._too_long([path],259),0)
      self.assertEqual(client_preparation._too_long([path],258),259)
      over=path.replace('Users','Usersx')
      self.assertEqual(client_preparation._too_long([over],259),260)
      self.assertEqual(client_preparation._too_long([over],None),0)
 def test_optional_pack_in_supplementary_folder_falls_back_at_staging_limit(self):
  from sound_packs import SoundPackCache
  self.workspace=self.root/'user-\U0001f680'
  self.workspace.mkdir()
  cache=SoundPackCache(self.workspace,'test')
  sound='Community/SoundPacks/TA/ENV/x.uasset'
  rows=self.cached_rows((('sound-packs/TA-ENV/pack.json',b'{}'),('content/'+sound,b'sound')),cache.file)
  with self.stable() as stable:
   target=stable.game/'Topaz/Content'/sound
   limit=len(str(target.with_name('.tmp-'+'a'*26)).encode('utf-16-le'))//2
   lines=[]
   self.prepare(stable=stable,sound_packs=rows,path_limit=limit-1,emit=lines.append)
   self.assertFalse(target.exists())
   self.assertFalse((stable.lobby/'sound-packs/TA-ENV/pack.json').exists())
   self.assertTrue(any('SOUND_PACK_NOT_STAGED|id=TA-ENV|reason=path_too_long' in s for s in lines))
   self.prepare(stable=stable,sound_packs=rows,path_limit=limit)
   self.assertEqual(target.read_bytes(),b'sound')
 def test_requested_map_already_in_place_still_checks_the_windows_temporary_name(self):
  self.workspace=self.root/'user-\U0001f680'
  self.workspace.mkdir()
  original=next(row for row in self.package_manifest['files'] if row['path']=='content/Maps/map.uasset')
  name='Community/Stonehenge/map.uasset'
  overlay=[(dict(original,path='content/'+name),original['path'],None)]
  with self.stable() as stable:
   target=stable.game/'Topaz/Content'/name
   limit=len(str(target.with_name('.tmp-'+'a'*26)).encode('utf-16-le'))//2
   self.prepare(stable=stable,map_overlay=overlay,path_limit=None)
   self.assertEqual(target.read_bytes(),b'cooked-map')
   self.prepare(stable=stable,map_overlay=overlay,additive=True,path_limit=limit)
   with self.assertRaisesRegex(ValueError,'too long for Windows.*map.uasset'):
    self.prepare(stable=stable,map_overlay=overlay,additive=True,path_limit=limit-1)
   self.assertEqual(target.read_bytes(),b'cooked-map')
 def test_windows_deep_map_uses_short_sibling_then_reuses_the_same_file(self):
  from content_paths import placed_length
  self.workspace=self.root/'user-\U0001f680'
  self.workspace.mkdir()
  row=next(item for item in self.package_manifest['files'] if item['path']=='content/Maps/map.uasset')
  with self.stable() as kept:
   prefix=str(kept.game/'Topaz/Content/Community/Example')
   fill=259-len(prefix.encode('utf-16-le'))//2-2-31
   self.assertGreater(fill,0)
   name='Community/Example/'+'z'*fill+'/short.uasset'
   overlay=[(dict(row,path='content/'+name),row['path'],None)]
   target=kept.game/'Topaz/Content'/name
   self.assertEqual(placed_length(target),269)
   limit=259
   swapped=[]
   replace=os.replace
   def observe(path,destination):
    if destination==target:
     self.assertEqual(path.parent,target.parent)
     self.assertRegex(path.name,r'^\.tmp-[a-z2-7]{26}$')
     self.assertEqual(len(str(path).encode('utf-16-le'))//2,limit)
     swapped.append(path)
    return replace(path,destination)
   with patch('os.replace',observe):
    for additive in (False,False,True):
     descriptor=self.prepare(stable=kept,map_overlay=overlay,additive=additive,path_limit=limit)
     record=self.claim(descriptor,stable=kept,additive=additive)
     self.assertEqual(record['stable_game'],str(kept.game))
     self.assertEqual(target.read_bytes(),b'cooked-map')
    self.assertEqual(len(swapped),1)
    self.assertFalse(swapped[0].exists())
    changed=self.workspace/'updated.asset'
    changed.write_bytes(b'new version')
    update=[(dict(overlay[0][0],bytes=changed.stat().st_size,sha256=digest(changed)),None,changed)]
    with self.assertRaisesRegex(ValueError,'different revision of an open map asset'):
     self.prepare(stable=kept,map_overlay=update,additive=True,path_limit=limit)
    self.assertEqual(target.read_bytes(),b'cooked-map')
    descriptor=self.prepare(stable=kept,map_overlay=update,additive=True,replace_stale=True,path_limit=limit)
    self.claim(descriptor,stable=kept,additive=True)
    self.assertEqual(len(swapped),2)
    self.assertFalse(swapped[1].exists())
   with self.assertRaisesRegex(ValueError,'too long for Windows.*short.uasset'):
    self.prepare(stable=kept,map_overlay=update,path_limit=limit-1)
   self.assertEqual(target.read_bytes(),b'new version')
 def test_rejected_map_names_the_file_that_is_still_too_long(self):
  row=next(item for item in self.package_manifest['files'] if item['path']=='content/Maps/map.uasset')
  with self.stable() as kept:
   # With the ordinary temporary leaf the first row looks longer. Only the second still fails.
   entries=['Community/'+'d'*55+'/a.uasset','Community/'+'b'*81+'.uasset']
   overlay=[(dict(row,path='content/'+item),row['path'],None) for item in entries]
   last=kept.game/'Topaz/Content'/entries[1]
   limit=len(str(last).encode('utf-16-le'))//2-1
   with self.assertRaisesRegex(ValueError,r'too long for Windows.*b{81}\.uasset'):
    self.prepare(stable=kept,map_overlay=overlay,path_limit=limit)
   self.assertFalse(last.exists())
 def test_only_overflow_shortens_a_temporary_name(self):
  from content_paths import placed_length
  folder=self.workspace/('x'*18)
  folder.mkdir()
  target=folder/'test.uasset'
  normal=placed_length(target)
  for limit,pattern in ((None,r'^\.staging-[0-9a-f]{32}$'), (normal,r'^\.staging-[0-9a-f]{32}$'),
                        (normal-1,r'^\.tmp-[a-z2-7]{26}$'),(normal-10,r'^\.tmp-[a-z2-7]{26}$')):
   with self.subTest(limit=limit):
    with patch('os.replace',wraps=os.replace) as replace:
     client_preparation._replace_text(target,'content',path_limit=limit)
    self.assertRegex(replace.call_args.args[0].name,pattern)
    self.assertEqual(target.read_bytes(),b'content')
    self.assertEqual(list(folder.iterdir()),[target])
  self.assertEqual(placed_length(target),normal)
  self.assertEqual(client_preparation._too_long([target],normal-11),normal-10)
 def test_failed_replacement_preserves_unowned_files(self):
  target=self.workspace/'map.uasset'
  target.write_bytes(b'before')
  def interrupted(path,created):
   with client_preparation._new_file(path,created) as stream:stream.write(b'partial')
   raise OSError('interrupted')
  with self.assertRaisesRegex(OSError,'interrupted'):
   client_preparation._replace_owned(target,interrupted)
  self.assertEqual(list(self.workspace.iterdir()),[target])
  for failure in (OSError,FileExistsError):
   with self.subTest(failure=failure):
    moved=self.workspace/'moved'
    def displaced(path,created):
     with client_preparation._new_file(path,created) as stream:stream.write(b'partial')
     path.rename(moved)
     path.write_bytes(b'unrelated')
     raise failure('interrupted')
    with self.assertRaisesRegex(failure,'interrupted'):
     client_preparation._replace_owned(target,displaced)
    others=[p for p in self.workspace.iterdir() if p not in (target,moved)]
    self.assertEqual([p.read_bytes() for p in others],[b'unrelated'])
    others[0].unlink()
    moved.unlink()
  self.assertEqual(target.read_bytes(),b'before')
 def test_collision_before_a_copy_or_menu_link_keeps_the_unrelated_file(self):
  import uuid
  from content_paths import placed_length
  target=self.workspace/'map.uasset'
  target.write_bytes(b'before')
  source=self.package/'content/Maps/map.uasset'
  for limit,leaf in ((None,'.staging-'+'0'*32),(placed_length(target)-1,'.tmp-'+'a'*26)):
   with self.subTest(limit=limit),patch('client_preparation.uuid.uuid4',return_value=uuid.UUID(int=0)):
    foreign=target.with_name(leaf)
    foreign.write_bytes(b'unrelated')
    with self.assertRaises(FileExistsError):
     client_preparation._replace_text(target,'new',path_limit=limit)
    with self.assertRaises(FileExistsError):
     client_preparation._replace_link(target,source,path_limit=limit)
    self.assertTrue(foreign.exists())
    self.assertEqual(foreign.read_bytes(),b'unrelated')
    self.assertEqual(target.read_bytes(),b'before')
 def test_launcher_writes_utf8_and_native_newlines_without_reopening_a_reserved_name(self):
  binary=self.workspace/EXECUTABLE.parent
  script=binary/'ue4ss/Mods/CommunityLauncher/Scripts/main.lua'
  mods=binary/'ue4ss/Mods/mods.txt'
  text='-- caf\u00e9 \U0001f30d\nreturn "second"\n'
  expected={script:text.replace('\n',os.linesep).encode('utf-8'),mods:('CommunityLauncher : 1'+os.linesep).encode()}
  client_entry.write_launcher_script(binary,text)
  self.assertEqual({p:p.read_bytes() for p in expected},expected)
  original=client_preparation._new_file
  for target in expected:
   for replace in (False,True):
    with self.subTest(target=target.name,replace=replace):
     target.write_bytes(b'previous')
     moved=self.workspace/f'moved-{target.name}-{replace}'
     temporary=[]
     @contextmanager
     def after_close(path,created):
      with original(path,created) as stream:
       yield stream
      if path.parent==target.parent:
       temporary.append(path)
       path.rename(moved)
       if replace:path.write_bytes(b'unrelated')
     with patch.object(client_preparation,'_new_file',after_close),self.assertRaisesRegex(ValueError,'changed before replacement'):
      client_entry.write_launcher_script(binary,text)
     self.assertEqual(target.read_bytes(),b'previous')
     self.assertEqual(len(temporary),1)
     if replace:
      self.assertEqual(temporary[0].read_bytes(),b'unrelated')
      temporary[0].unlink()
     else:self.assertFalse(temporary[0].exists())
     self.assertEqual(moved.read_bytes(),expected[target])
     moved.unlink()
 def test_cleanup_denial_keeps_the_original_populate_error(self):
  target=self.workspace/'map.uasset'
  target.write_bytes(b'before')
  for operation in ('lstat','unlink'):
   with self.subTest(operation=operation):
    failure=OSError('copy failed')
    def interrupted(path,created):
     with client_preparation._new_file(path,created) as output:
      output.write(b'partial')
     raise failure
    with patch.object(Path,operation,side_effect=PermissionError('locked')),self.assertRaises(OSError) as caught:
     client_preparation._replace_owned(target,interrupted)
    self.assertIs(caught.exception,failure)
    self.assertEqual(target.read_bytes(),b'before')
    retained,=[p for p in self.workspace.iterdir() if p!=target]
    self.assertEqual(retained.read_bytes(),b'partial')
    retained.unlink()
 def test_failed_bulk_copy_and_link_remove_only_their_partial_file(self):
  from content_paths import placed_length
  target=self.workspace/'map.uasset'
  target.write_bytes(b'before')
  source=self.package/'content/Maps/map.uasset'
  limit=placed_length(target)-10
  for fs in (None,'NTFS'):
   with self.subTest(fs=fs):
    cache=BulkStageCache(self.workspace/'cache',filesystem_loader=lambda _:fs,emit=lambda _:None)
    def populate(path,created):
     cache.stage(source,path,expected_sha256=digest(source),expected_bytes=source.stat().st_size,on_created=created)
    method='_fill_owned_file' if fs is None else '_count'
    with patch.object(cache,method,side_effect=OSError('interrupted')),self.assertRaisesRegex(OSError,'interrupted'):
     client_preparation._replace_owned(target,populate,path_limit=limit)
    self.assertFalse(list(target.parent.glob('.tmp-*')))
    self.assertEqual(target.read_bytes(),b'before')
    self.assertEqual(source.read_bytes(),b'cooked-map')
 def test_short_stale_link_respects_a_locked_target_and_retries_after_release(self):
  from content_paths import placed_length
  source=self.package/'content/Maps/map.uasset'
  target=self.workspace/'stale.uasset'
  target.write_bytes(b'before')
  limit=placed_length(target)-10
  original=os.link
  def link(file,path):
   self.assertRegex(path.name,r'^\.tmp-[a-z2-7]{26}$')
   original(file,path)
  with patch('os.link',link),patch('os.replace',side_effect=PermissionError('in use')),self.assertRaises(client_preparation.OpenAssetLocked):
   client_preparation._replace_link(target,source,path_limit=limit)
  self.assertEqual(target.read_bytes(),b'before')
  self.assertEqual(list(self.workspace.iterdir()),[target])
  with patch('os.link',link):
   client_preparation._replace_link(target,source,path_limit=limit)
  self.assertTrue(source.samefile(target))
  self.assertEqual(list(self.workspace.iterdir()),[target])
 def test_cached_link_is_owned_before_its_last_check(self):
  source=self.package/'content/Maps/map.uasset'
  target=self.workspace/'map.uasset'
  sha=digest(source)
  cache=BulkStageCache(self.workspace/'cache',filesystem_loader=lambda _:'NTFS',emit=lambda _:None)
  cached=cache.root/sha[:2]/(sha+'.asset')
  cached.parent.mkdir()
  cached.write_bytes(source.read_bytes())
  original=os.link
  def cross_volume(file,path):
   if file==source:
    error=OSError('other volume')
    error.winerror=17
    raise error
   return original(file,path)
  def stop(name):
   if name=='cache_hardlinks':raise OSError('after link')
  def populate(path,created):
   cache.stage(source,path,expected_sha256=sha,expected_bytes=source.stat().st_size,on_created=created)
  with patch('os.link',cross_volume),patch.object(cache,'_count',stop),self.assertRaisesRegex(OSError,'after link'):
   client_preparation._replace_owned(target,populate,path_limit=None)
  self.assertEqual(list(self.workspace.iterdir()),[cache.root])
  self.assertEqual(cached.read_bytes(),b'cooked-map')
 def test_a_map_file_too_long_stops_before_copying_and_names_the_file(self):
  # Guard for map-path-limit-plain-error (#1424): a plain error naming the file, before anything is copied. A
  # tiny limit stands in for a long one: the fixture can't write a real over-long file on every Windows.
  with self.assertRaisesRegex(ValueError,r'too long for Windows in this game folder \(\d+ characters, limit 20\): \S+'):
   self.prepare(path_limit=20)
  self.assertFalse(any(self.workspace.rglob('map.uasset')))
  self.assertFalse(any(self.workspace.rglob(EXECUTABLE.name)))
 def copy_join_runtime(self):
  root = Path(client_entry.__file__).resolve().parent
  self.package_manifest['build_id'] = 'prepared-join-fixture'
  (self.package / 'package-manifest.json').write_text(json.dumps(self.package_manifest), encoding='utf-8')
  for name in ('lua/client.lua', 'lua/damnation_water.lua', 'runtime-fixes/projectile_inheritance.lua'):
   path = self.package / name
   path.parent.mkdir(parents=True, exist_ok=True)
   path.write_bytes((root / name).read_bytes())
  (self.package / 'connection-policy.json').write_text('{}', encoding='utf-8')
 def test_retail_menu_travel_uses_only_current_match_caps(self):
  from lupa.lua54 import LuaRuntime

  self.copy_join_runtime()
  menu = SimpleNamespace(expected='fixture', fullscreen_default=False, directory=lambda run:run/'profile')
  menu.mount_match = lambda game, outputs:setattr(menu, 'game', game)
  menu.travel = lambda destination, code, run, spectate:code
  with (patch.object(client_entry, 'ROOT', self.package),
        patch('player_profile.user_profile_root', return_value=self.root/'radar profile'),
        patch.object(client_entry, 'installation_options', return_value=(str(self.source), self.workspace)),
        patch.object(client_entry, 'discover_game', return_value=self.source),
        patch.object(client_entry, 'running_image', return_value=True),
        patch.object(client_entry, 'validate_destination', return_value='127.0.0.1:7777'),
        patch('client_preparation.lock_stable_game', return_value=nullcontext()),
        patch('local_http_proxy.loopback_http_failure_preflight'),
        redirect_stdout(io.StringIO())):
   for caps, rules in (({'light': 210, 'medium': 0, 'heavy': 135}, None), (None, None),
                       (None, {'vehicle': {'tilt_control': 'throttle', 'tilt_damping': 0.15, 'tilt_free': True}}),
                       (None, {'vehicle': {'tilt_control': 'mouse', 'tilt_damping': 2, 'tilt_free': False}})):
    descriptor = self.prepare()
    argv = ['--endpoint', '127.0.0.1:7777', '--expected-map', 'Stonehenge',
            '--expected-content-hash', 'a'*64, '--prepared', descriptor['path'],
            '--prepared-sha256', descriptor['sha256']]
    if caps:
     argv += ['--speed-caps', json.dumps(caps)]
    if rules:
     argv += ['--client-rules', json.dumps(rules)]
    code = client_entry.main(argv, retail_join=menu)
    LuaRuntime().compile(code)
    # client-rules (T3BackEndServer#992): run the script's own lines, up to the table the vehicle files get.
    start = code.index('local clientRules=')
    lines = code[start:code.index('\n', code.index('vehicle_rules=', start))]
    lines = 'local current,gs,pc,valid,scope,signature\n' + lines + '}\nreturn vehicleEnv.vehicle_rules'
    received = LuaRuntime().execute(lines)
    self.assertEqual(dict(received) if received else None, rules and rules['vehicle'])
    self.assertIn('local externalTravel=true', code)
    self.assertIn('local minimapCenterFile=' + json.dumps(
        (self.root/'radar profile/minimap-center.txt').as_posix(), ensure_ascii=False), code)
    self.assertIn('local speedCaps=' + (client_entry.pack_lua(caps) if caps else 'nil') + '\n', code)
 def test_prepared_join_renders_projectile_settings_and_the_local_flag_marker_size(self):
  from lupa.lua54 import LuaRuntime

  self.copy_join_runtime()
  valid_label = 'Palo Alto "Beta" \\ West (US West)'
  for wall, (settings, saved_size, handoff_size, server_label) in zip((None, "block", "ignore"), (
      ({}, None, None, None), ({}, 75, None, valid_label), ({'thumper': [30, 70]}, 75, 100, 'Invalid\nlabel')), strict=True):
   with self.subTest(settings=settings, saved_size=saved_size, handoff_size=handoff_size):
    descriptor = self.prepare()
    argv = ['client.py', '--endpoint', '127.0.0.1:7777', '--expected-map', 'Stonehenge',
            '--expected-content-hash', 'a'*64, '--prepared', descriptor['path'],
            '--prepared-sha256', descriptor['sha256'], '--show-flag-indicators']
    caps = {'light': 210, 'medium': 0, 'heavy': 135} if wall == 'block' else None
    if caps:
     argv += ['--speed-caps', json.dumps(caps)]
    if wall:
     argv += ['--boundary-wall', wall]
    if handoff_size is not None:
     argv += ['--flag-marker-percent', str(handoff_size)]
    if settings:
     argv += ['--projectile-inheritance', json.dumps(settings)]
    if server_label is not None:
     argv.append('--match-server-label=' + server_label)
    launched = []

    def run_owned_job(argv, game, env, artifact, **kwargs):
     payload = artifact.parent / 'projectile-inheritance.txt'
     script = Path(argv[0]).parent / 'ue4ss/Mods/CommunityLauncher/Scripts/main.lua'
     code = script.read_text(encoding='utf-8')
     LuaRuntime().compile(code)
     wall_value = {None: 'nil', 'block': 'true', 'ignore': 'false'}[wall]
     self.assertIn(f'local blockPerimeter={wall_value}\n', code)
     self.assertIn('local speedCaps=' + (client_entry.pack_lua(caps) if caps else 'nil') + '\n', code)
     expected_label = json.dumps(valid_label, ensure_ascii=False) if server_label == valid_label else 'nil'
     self.assertIn(f'local matchServerLabel={expected_label}\n', code)
     self.assertIn('local minimapCenterFile=' + json.dumps(
         (self.root/f'player-size-{saved_size}/minimap-center.txt').as_posix(), ensure_ascii=False), code)
     self.assertIn(f'local markerScale={(handoff_size or saved_size or 100) / 100}\n', code)
     self.assertEqual('applyProjectileInheritance(gs:GetWorld(),pc)' in code, bool(settings))
     if settings:
      self.assertEqual(payload.read_bytes(), b'T3PROJECTILE1\nthumper|30|70\n')
     else:
      self.assertFalse(payload.exists())
     launched.append(argv[0])
     return {'status': 'terminal', 'exit_code': 0}

    with (patch.object(sys, 'argv', argv), patch.object(client_entry, 'ROOT', self.package),
          patch.object(client_entry, 'installation_options', return_value=(str(self.source), self.workspace)),
          patch.object(client_entry, 'discover_game', return_value=self.source),
          patch.object(client_entry, 'running_image', return_value=True),
          patch.object(client_entry, 'validate_destination', return_value='127.0.0.1:7777'),
          patch('client_preparation.lock_stable_game', return_value=nullcontext()),
          patch('local_http_proxy.loopback_http_failure_preflight'),
          patch('player_profile.ProfileSession') as profile,
          patch('player_profile.user_profile_root', return_value=self.root/f'player-size-{saved_size}'),
          patch.dict(sys.modules, {'owned_native_session': SimpleNamespace(run_owned_job=run_owned_job)}),
          redirect_stdout(io.StringIO())):
     if saved_size is not None:
      from player_profile import save_flag_marker_percent
      save_flag_marker_percent(saved_size)
     profile.return_value.__enter__.return_value.directory.side_effect = lambda run: run / 'profile'
     client_entry.main()
    self.assertEqual(len(launched), 1)
 @unittest.skipUnless(sys.platform == 'win32', 'Uses Win32 volume probes')
 def test_proton_non_root_volume_falls_back_to_verified_copy(self):
  from unittest.mock import Mock
  import bulk_asset_cache as bulk

  def drive_path(_, volume, __):
   volume.value = self.workspace.anchor
   return True

  source = self.source/'Topaz/Content/Paks/original.pak'
  for probe in ('GetVolumePathNameW', 'GetVolumeInformationW'):
   with self.subTest(probe=probe):
    kernel = SimpleNamespace(GetVolumePathNameW=Mock(side_effect=drive_path),
                             GetDriveTypeW=Mock(return_value=3),
                             GetVolumeInformationW=Mock(return_value=False))
    if probe == 'GetVolumePathNameW':
     kernel.GetVolumePathNameW.side_effect = None
     kernel.GetVolumePathNameW.return_value = False
    target = self.workspace/probe/'session/original.pak'
    with patch.object(bulk.ctypes, 'WinDLL', return_value=kernel):
     with patch.object(bulk.ctypes, 'get_last_error', return_value=144):
      cache = BulkStageCache(self.workspace/probe/'cache', emit=lambda _: None)
      self.assertFalse(cache.enabled)
      self.assertEqual(cache.stage(source, target, expected_sha256=digest(source),
                                   expected_bytes=source.stat().st_size), 'copy')
      self.assertEqual(target.read_bytes(), source.read_bytes())
      self.assertFalse(target.samefile(source))
      self.assertFalse(cache.root.exists())
     with patch.object(bulk.ctypes, 'get_last_error', return_value=5):
      with self.assertRaises(OSError) as error:
       bulk.local_filesystem(self.workspace)
      self.assertEqual(error.exception.winerror, 5)

 def test_private_copy_is_exclusive_and_never_a_hardlink(self):
  source=self.source/EXECUTABLE;target=self.root/'private.exe'
  client_preparation._copy_private(source,target)
  self.assertEqual(target.read_bytes(),source.read_bytes());self.assertFalse(source.samefile(target))
  target.write_bytes(b'keep existing owner')
  with self.assertRaises(OSError):client_preparation._copy_private(source,target)
  self.assertEqual(target.read_bytes(),b'keep existing owner')
 def test_overlay_stages_verified_download_instead_of_original_map_member(self):
  download=self.workspace/'download.asset';download.write_bytes(b'new-map')
  row={'path':'content/Maps/map.uasset','bytes':7,'sha256':digest(download)}
  descriptor=stage(self.package,self.source,self.workspace,self.package_manifest,self.original,self.source_ids,'fixture',
                   catalog=self.catalog,map_overlay=[(row,None,download)],emit=lambda _:None,patches=((4,'e8621439ff'),),
                   cache_factory=lambda p:BulkStageCache(p,filesystem_loader=lambda _:None,emit=lambda _:None))
  record=self.claim(descriptor)
  self.assertEqual((Path(record['run'])/'game/Topaz/Content/Maps/map.uasset').read_bytes(),b'new-map')
  self.assertEqual((self.package/row['path']).read_bytes(),b'cooked-map')
 def test_optional_minimap_graphic_is_staged_privately_and_missing_file_falls_back(self):
  from base64 import b64decode
  png=b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jX2sAAAAASUVORK5CYII=')
  download=self.workspace/'image.asset'
  download.write_bytes(png)
  row={'path':'lua/Stonehenge/map.png','bytes':len(png),'sha256':digest(download)}
  config={'settings':{'image':'map.png','center':[50,120]},'image':row}
  for available in (True, False):
   with self.subTest(available=available):
    if not available:download.unlink()
    descriptor=stage(self.package,self.source,self.workspace,self.package_manifest,self.original,self.source_ids,
                     'fixture',catalog=self.catalog,map_overlay=[(row,None,download)],emit=lambda _:None,
                     patches=((4,'e8621439ff'),),minimap=config)
    record=self.claim(descriptor)
    self.assertEqual(record['map_minimap']['settings']['center'], [50,120])
    image=Path(record['run'])/'minimap.png'
    if available:
     self.assertEqual(record['map_minimap']['image'],row)
     self.assertEqual(image.read_bytes(),png)
     self.assertFalse(image.samefile(download))
     client_preparation.remove_staged_game(self.workspace, Path(record['run']))
     self.assertFalse(image.exists())
     self.assertEqual(download.read_bytes(),png)
    else:
     self.assertIsNone(record['map_minimap']['image'])
     self.assertFalse(image.exists())
 def test_map_sounds_are_staged_apart_from_the_objectives_and_a_bad_copy_drops_only_them(self):
  # T3BackEndServer#657: the launcher takes one objectives file per map, so sounds.json must never join them.
  objectives=self.workspace/'objectives.asset';objectives.write_bytes(b'return {}')
  sounds=self.workspace/'sounds.asset';sounds.write_bytes(b'{"format":1}')
  orow={'path':'lua/Stonehenge/objectives.lua','bytes':objectives.stat().st_size,'sha256':digest(objectives)}
  srow={'path':'lua/Stonehenge/sounds.json','bytes':sounds.stat().st_size,'sha256':digest(sounds)}
  for good in (True,False):
   with self.subTest(good=good):
    row=srow if good else dict(srow,sha256='0'*64)
    lines=[]
    descriptor=stage(self.package,self.source,self.workspace,self.package_manifest,self.original,self.source_ids,
                     'fixture',catalog=self.catalog,map_overlay=[(orow,None,objectives),(row,None,sounds)],
                     emit=lines.append,patches=((4,'e8621439ff'),),objectives_downloaded=True,objective_copies=True)
    record=self.claim(descriptor)
    self.assertEqual([item['path'] for item in record['map_objectives']],['lua/Stonehenge/objectives.lua'])
    staged=Path(record['run'])/client_preparation.MAP_SOUNDS_STAGED
    if good:
     self.assertEqual(record['map_sounds'],srow)
     self.assertEqual(staged.read_bytes(),b'{"format":1}')
     self.assertFalse(staged.samefile(sounds))
     client_preparation.remove_staged_game(self.workspace,Path(record['run']))
     self.assertFalse(staged.exists())
    else:
     self.assertNotIn('map_sounds',record)
     self.assertFalse(staged.exists())
     self.assertIn('MAP_SOUNDS_NOT_STAGED|reason=ValueError',lines)
 def test_only_objectives_lua_joins_the_map_objectives(self):
  # T3FrontEndClient#807: any other lua/ map file, now or later, is left out by name and never stops the map.
  objectives=self.workspace/'objectives.asset';objectives.write_bytes(b'return {}')
  other=self.workspace/'other.asset';other.write_bytes(b'{}')
  orow={'path':'lua/Stonehenge/objectives.lua','bytes':objectives.stat().st_size,'sha256':digest(objectives)}
  xrow={'path':'lua/Stonehenge/later.json','bytes':other.stat().st_size,'sha256':digest(other)}
  lines=[]
  descriptor=stage(self.package,self.source,self.workspace,self.package_manifest,self.original,self.source_ids,
                   'fixture',catalog=self.catalog,map_overlay=[(xrow,None,other),(orow,None,objectives)],
                   emit=lines.append,patches=((4,'e8621439ff'),),objectives_downloaded=True,objective_copies=True)
  record=self.claim(descriptor)
  self.assertEqual(record['map_objectives'],[orow])
  self.assertIn('MAP_FILE_NOT_STAGED|path=lua/Stonehenge/later.json',lines)
  self.assertFalse((Path(record['run'])/'downloaded-objectives'/'lua'/'Stonehenge'/'later.json').exists())
 def test_stable_shared_objective_cache_takes_the_map_sounds_apart(self):
  from map_sync import cache_path
  raw=b'return {}';sound=b'{"format":1}'
  rows=[]
  for path,data in (('lua/Stonehenge/objectives.lua',raw),('lua/Stonehenge/sounds.json',sound)):
   sha=hashlib.sha256(data).hexdigest()
   cached=cache_path(self.workspace,sha+'.asset',session=True)
   cached.parent.mkdir(exist_ok=True)
   cached.write_bytes(data)
   rows.append(({'path':path,'bytes':len(data),'sha256':sha},None,cached))
  with self.stable() as stable:
   descriptor=self.prepare(stable=stable,map_overlay=rows,objectives_downloaded=True,session_map_cache=True)
   record=self.claim(descriptor,stable=stable)
   self.assertEqual(record['map_objectives'],[rows[0][0]])
   self.assertEqual(record['map_sounds'],rows[1][0])
 def test_selected_map_preparation_does_not_read_unrelated_bundled_assets(self):
  (self.package/'content/Maps/map.uasset').unlink()
  steps = []
  package = verify_package(self.package, skip_cooked=True, progress=lambda n,total:steps.append((n,total)))
  count = sum(not row['path'].startswith('content/') for row in package['files'])
  self.assertGreater(count,0)
  self.assertEqual(steps,[(n,count) for n in range(count+1)])
  download = self.workspace/'selected.asset'
  download.write_bytes(b'selected')
  item = {'path':'content/Community/Selected/Tile.uasset','bytes':8,'sha256':digest(download)}
  descriptor = stage(self.package,self.source,self.workspace,package,self.original,self.source_ids,'fixture',
                     catalog=self.catalog,map_overlay=[(item,None,download)],emit=lambda _:None,
                     patches=((4,'e8621439ff'),),
                     cache_factory=lambda p:BulkStageCache(p,filesystem_loader=lambda _:None,emit=lambda _:None))
  record = self.claim(descriptor)
  self.assertEqual((Path(record['run'])/'game/Topaz/Content/Community/Selected/Tile.uasset').read_bytes(),b'selected')
  self.assertNotIn('content/Maps/map.uasset', record['package_inputs'])
 def test_independent_bulk_jobs_overlap_and_publish_only_complete_outputs(self):
  barrier=threading.Barrier(2);entered=[];guard=threading.Lock()
  class ConcurrentCache(BulkStageCache):
   def stage(cache,source,destination,**kwargs):
    with guard:entered.append(Path(source).name)
    barrier.wait(timeout=3)
    return super().stage(source,destination,**kwargs)
  descriptor=stage(self.package,self.source,self.workspace,self.package_manifest,self.original,self.source_ids,'fixture',catalog=self.catalog,
                   emit=lambda _:None,patches=((4,'e8621439ff'),),cache_factory=lambda p:ConcurrentCache(p,filesystem_loader=lambda _:None,emit=lambda _:None))
  record=self.claim(descriptor)
  self.assertCountEqual(entered,['original.pak','map.uasset'])
  self.assertEqual(record['bulk_stage']['private_copied_bytes'],len(b'original-pak')+len(b'cooked-map'))
 def test_bulk_failure_waits_for_other_writers_and_never_publishes_a_descriptor(self):
  release,finished=threading.Event(),threading.Event()
  class FailingCache(BulkStageCache):
   def stage(cache,source,destination,**kwargs):
    if Path(source).name=='map.uasset':release.set();raise ValueError('bulk failure')
    if not release.wait(3):raise AssertionError('other worker never ran')
    result=super().stage(source,destination,**kwargs);finished.set();return result
  with self.assertRaisesRegex(ValueError,'bulk failure'):
   stage(self.package,self.source,self.workspace,self.package_manifest,self.original,self.source_ids,'fixture',catalog=self.catalog,
         emit=lambda _:None,patches=((4,'e8621439ff'),),cache_factory=lambda p:FailingCache(p,filesystem_loader=lambda _:None,emit=lambda _:None))
  self.assertTrue(finished.is_set());self.assertEqual(list(self.workspace.glob('client-*/prepared.json')),[])
  self.assertEqual((self.source/EXECUTABLE).read_bytes(),b'EXE!'+bytes.fromhex('e8621439ff')+b'payload')
 def test_original_change_invalidates_ready_stage(self):
  descriptor=self.prepare();(self.source/EXECUTABLE).write_bytes(b'changed')
  with self.assertRaisesRegex(ValueError,'changed'):self.claim(descriptor)
 def test_package_update_invalidates_ready_stage(self):
  descriptor=self.prepare();(self.package/'package-manifest.json').write_text('{}')
  with self.assertRaisesRegex(ValueError,'updated'):self.claim(descriptor)
 def test_staged_runtime_change_invalidates_ready_stage(self):
  descriptor=self.prepare();run=Path(descriptor['path']).parent
  (run/'game'/EXECUTABLE.parent/'ue4ss/runtime.dll').write_bytes(b'tamper')
  with self.assertRaisesRegex(ValueError,'changed'):self.claim(descriptor)
 def test_added_game_file_invalidates_inventory(self):
  descriptor=self.prepare();(Path(descriptor['path']).parent/'game/unexpected.dll').write_bytes(b'extra')
  with self.assertRaisesRegex(ValueError,'inventory'):self.claim(descriptor)
 def test_descriptor_edit_is_not_authorized_by_its_filename(self):
  descriptor=self.prepare();Path(descriptor['path']).write_text('{}')
  with self.assertRaisesRegex(ValueError,'descriptor changed'):self.claim(descriptor)
 def test_selected_map_fingerprint_must_match_at_consume(self):
  descriptor=self.prepare()
  with self.assertRaisesRegex(ValueError,'map files'):
   consume(self.package,self.source,self.workspace,descriptor['path'],descriptor['sha256'],expected_map='Stonehenge',expected_content_hash='b'*64)
  self.claim(descriptor)  # a rejected content check did not spend the stage
 def test_expired_stage_is_not_reused(self):
  descriptor=self.prepare()
  with self.assertRaisesRegex(ValueError,'expired'):self.claim(descriptor,clock=lambda:float('inf'))
 def stable(self):
  return lock_stable_game(self.package,self.source,self.workspace)
 def test_vehicle_join_retires_stale_pad_copy_without_changing_optional_cache(self):
  import asset_packs
  import vehicle_assets as vehicles
  raw=b'old pad mesh'
  row=dict(path='content/Community/AssetPacks/TA/BASE/VehiclePad/Mesh.uasset',
           bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())
  cache=asset_packs.model_content_file(self.workspace,row['sha256'])
  cache.parent.mkdir(parents=True,exist_ok=True)
  cache.write_bytes(raw)
  models=([(row,cache)],{'TA-BASE':'2026.12.19.001'})
  announcement=dict(style='source_game_default',packs=[vehicles.BASE_PACK,vehicles.PACK])
  with self.stable() as stable:
   before=self.prepare(stable=stable,asset_pack_models=models)
   pad=stable.game/'Topaz/Content'/vehicles.STATION.namespace/'VehiclePad'
   self.assertEqual((pad/'Mesh.uasset').read_bytes(),raw)
   with patch.object(asset_packs,'cached',return_value=b'verified fixture'):
    selected=vehicles.compatible_models(announcement,self.workspace,models)
   fresh=self.prepare(stable=stable,asset_pack_models=selected)
   self.assertNotEqual(before['sha256'],fresh['sha256'])
   self.assertEqual(self.claim(fresh,stable=stable)['asset_pack_models'],{})
   self.assertEqual(list(pad.iterdir()),[])
   self.assertEqual(cache.read_bytes(),raw)
   ordinary=self.prepare(stable=stable,asset_pack_models=models)
   self.assertEqual(self.claim(ordinary,stable=stable)['asset_pack_models'],models[1])
   self.assertEqual((pad/'Mesh.uasset').read_bytes(),raw)
 def test_damaged_ready_is_rebuilt_once_on_the_same_install(self):
  with self.stable() as stable:
   self.prepare(stable=stable)
   for raw in (b'',b'{',b'[]',b'{"bulk":null}',bytes([255])):
    with self.subTest(raw=raw):
     stable.ready.write_bytes(raw)
     restored=self.prepare(stable=stable)
     self.assertEqual(self.claim(restored,stable=stable)['stable_game'],str(stable.game))
     self.assertTrue(json.loads(stable.ready.read_bytes())['bulk'])
     asset=stable.game/'Topaz/Content/Paks/original.pak'
     before=identity(asset)
     self.prepare(stable=stable)
     self.assertEqual(before,identity(asset))
 def test_stable_slot_reuses_verified_executable_runtime_and_bulk_across_preparations(self):
  with self.stable() as stable:
   first=self.prepare(stable=stable)
   files=[stable.game/path for path in (EXECUTABLE,EXECUTABLE.parent/'ue4ss/runtime.dll',
                                        'Topaz/Content/Paks/original.pak')]
   first_stats=[(identity(path),path.stat().st_nlink) for path in files]
  with self.stable() as stable:
   second=self.prepare(stable=stable)
   self.assertEqual(Path(first['path']).parent,stable.lobby)
   self.assertEqual(first['path'],second['path'])
   self.assertNotEqual(first['sha256'],second['sha256'])
   self.assertEqual(list(self.workspace.glob('client-*')),[])
   self.assertEqual(first_stats,[(identity(path),path.stat().st_nlink) for path in files])
   self.assertFalse(files[0].samefile(self.source/EXECUTABLE))
   self.assertFalse((Path(second['path']).parent/'game').exists())
   with self.assertRaisesRegex(ValueError,'descriptor changed'):self.claim(first,stable=stable)
   self.assertEqual(self.claim(second,stable=stable)['stable_game'],str(stable.game))
 def test_stable_slot_refreshes_verified_map_files_and_removes_old_generated_files(self):
  replacement=self.workspace/'new-map';replacement.write_bytes(b'new overlay')
  member={'path':'content/Maps/new.uasset','sha256':digest(replacement),'bytes':len(b'new overlay')}
  with self.stable() as stable:
   first=self.prepare(stable=stable)
   content=stable.game/'Topaz/Content/Maps'
   stale=stable.game/EXECUTABLE.parent/'ue4ss/old-run.lua';stale.write_bytes(b'stale')
   dll=stable.game/EXECUTABLE.parent/'ue4ss/runtime.dll'
   dll.write_bytes(b'modified')
   second=self.prepare(stable=stable,map_overlay=[(member,None,replacement)])
   with self.assertRaisesRegex(ValueError,'descriptor changed'):self.claim(first,stable=stable)
   self.claim(second,stable=stable)
   self.assertEqual(dll.read_bytes(),b'runtime')
   self.assertFalse(stale.exists())
   self.assertFalse((content/'map.uasset').exists())
   self.assertEqual((content/'new.uasset').read_bytes(),b'new overlay')
   self.assertEqual(replacement.read_bytes(),b'new overlay')
 def test_second_join_can_reset_spent_lobby_and_regenerate_launcher_script(self):
  from client_entry import write_launcher_script
  with self.stable() as stable:
   first=self.prepare(stable=stable)
   self.claim(first,stable=stable)
   binary=stable.game/EXECUTABLE.parent
   mod=binary/'ue4ss/Mods/CommunityLauncher/Scripts/main.lua'
   write_launcher_script(binary,'return "first"')
   self.assertEqual(mod.read_text(), 'return "first"')
   (stable.lobby/'events.txt').write_text('stale run')
  with self.stable() as stable:
   second=self.prepare(stable=stable)
   self.assertEqual(first['path'],second['path'])
   self.assertFalse((stable.lobby/'claimed.json').exists())
   self.assertFalse((stable.lobby/'events.txt').exists())
   self.assertTrue(mod.parent.is_dir())
   self.assertFalse(mod.exists())
   self.claim(second,stable=stable)
   write_launcher_script(binary,'return "second"')
   self.assertEqual(mod.read_text(), 'return "second"')
   self.assertEqual((mod.parents[2]/'mods.txt').read_text(), 'CommunityLauncher : 1\n')
   self.assertEqual(list(self.workspace.glob('lobby-install-*')),[stable.lobby])
 def test_next_join_keeps_the_previous_matchs_client_events(self):
  # #538: each preparation recreates the kept client's session folder, which erased the last match's events.
  from client_preparation import PREVIOUS_EVENTS_LIMIT
  with self.stable() as stable:
   self.claim(self.prepare(stable=stable),stable=stable)
   (stable.lobby/'events.txt').write_text('match one\n')
  with self.stable() as stable:
   self.claim(self.prepare(stable=stable),stable=stable)
   self.assertEqual((stable.lobby/'events-prev.txt').read_text(),'match one\n')
   self.assertFalse((stable.lobby/'events.txt').exists())
   (stable.lobby/'events.txt').write_text('match two\n')
  with self.stable() as stable:
   self.claim(self.prepare(stable=stable),stable=stable)
   self.assertEqual((stable.lobby/'events-prev.txt').read_text(),'match two\n')
   # Only the last 1 MiB of a long run is kept.
   (stable.lobby/'events.txt').write_bytes(b'x'*16+b'y'*PREVIOUS_EVENTS_LIMIT)
  with self.stable() as stable:
   self.claim(self.prepare(stable=stable),stable=stable)
   self.assertEqual((stable.lobby/'events-prev.txt').read_bytes(),b'y'*PREVIOUS_EVENTS_LIMIT)
  with self.stable() as stable:
   # A match that wrote no events leaves nothing to keep.
   self.prepare(stable=stable)
   self.assertFalse((stable.lobby/'events-prev.txt').exists())
 def test_stable_preparation_references_shared_objectives_without_copying_them(self):
  cache=self.workspace/'map-downloads';cache.mkdir()
  rows=[]
  for name in ('KatabaticT22026','MinotaurT22026'):
   raw=f'return {{map_id="{name}"}}'.encode()
   sha=hashlib.sha256(raw).hexdigest()
   destination=cache/(sha+'.asset');destination.write_bytes(raw)
   rows.append(({'path':f'lua/{name}/objectives.lua','bytes':len(raw),'sha256':sha},None,destination))
  with self.stable() as stable:
   descriptor=self.prepare(stable=stable,map_overlay=rows,objectives_downloaded=True)
   record=self.claim(descriptor,stable=stable)
   self.assertTrue(record['map_objective_cache'])
   self.assertEqual(record['map_objectives'],[row[0] for row in rows])
   self.assertFalse((stable.lobby/'downloaded-objectives').exists())
 def test_stable_preparation_records_the_per_map_objective_cache(self):
  from map_sync import cache_path
  raw=b'return {}'
  sha=hashlib.sha256(raw).hexdigest()
  cached=cache_path(self.workspace,sha+'.asset',session=True)
  cached.parent.mkdir()
  cached.write_bytes(raw)
  item={'path':'lua/BeggarsRunTWLT22026/objectives.lua','bytes':len(raw),'sha256':sha}
  with self.stable() as stable:
   descriptor=self.prepare(stable=stable,map_overlay=[(item,None,cached)],objectives_downloaded=True,session_map_cache=True)
   record=self.claim(descriptor,stable=stable)
   self.assertTrue(record['map_objective_cache'])
   self.assertTrue(record['map_objective_session_cache'])
   self.assertEqual(record['map_objectives'],[item])

 def test_stable_slot_blocks_concurrent_access_and_requires_terminal_native_job_evidence(self):
  with self.stable() as stable:
   descriptor=self.prepare(stable=stable)
   claimed=self.claim(descriptor,stable=stable)
   run=Path(claimed['run'])
   argv=[str(stable.game/EXECUTABLE),'-UserDir='+str(run/'profile')]
   stable.starting(run,argv)
   with self.assertRaisesRegex(ValueError,'already preparing'):
    with self.stable():self.fail('Unexpected second stable lease')
  with self.assertRaisesRegex(ValueError,'no confirmed cleanup'):
   with self.stable():self.fail('Missing receipt authorized writes')
  (run/'execution').mkdir()
  (run/'session.json').write_text(json.dumps({'source':str(self.source),'argv':argv}))
  receipt=run/'execution/execution.json'
  record={'argv':argv,'cwd':str(stable.game),'status':'terminal','assigned_suspended':True,'job_active_processes_at_parent_exit':1}
  receipt.write_text(json.dumps(record))
  self.assertEqual(stable_session_executable(self.package,run,record),stable.game/EXECUTABLE)
  with self.assertRaisesRegex(ValueError,'no confirmed cleanup'):
   with self.stable():self.fail('A busy Job authorized writes')
  record['job_active_processes_after_cleanup']=0
  receipt.write_text(json.dumps(record))
  with self.stable() as next_stage:
   self.assertFalse(next_stage.native.exists())
   self.prepare(stable=next_stage)
   self.assertFalse(receipt.exists())
 def test_desktop_cancellation_can_release_slot_without_inner_receipt(self):
  path=self.workspace/'direct-desktop-control'/('a'*32)/'owner/execution.json'
  path.parent.mkdir(parents=True)
  wrapper=[str(self.package/'python/python.exe'),'-B','-u',str(self.package/'client.py'),
           '--workspace',str(self.workspace)]
  receipt={'argv':wrapper,'cwd':str(self.package),'pid':os.getpid(),'status':'running','assigned_suspended':True}
  path.write_text(json.dumps(receipt))
  from unittest.mock import patch
  with self.stable() as stable, patch('client_preparation._retain_recovery_job', return_value=False):
   record=self.claim(self.prepare(stable=stable),stable=stable)
   stable.starting(Path(record['run']),[str(stable.game/EXECUTABLE)],path)
  with self.assertRaisesRegex(ValueError,'no confirmed cleanup'):
   with self.stable():self.fail('A running wrapper cannot release the slot')
  path.write_text(json.dumps(dict(receipt,status='cancelled_by_owner_request',job_active_processes_after_cleanup=0)))
  with self.stable() as next_stage:self.assertFalse(next_stage.native.exists())
 def test_reservation_left_by_an_earlier_release_of_this_install_is_released_by_its_job(self):
  # #263, #261: the player stopped a game on one release, then the Starter updated. Every release of an
  # install shares the slot (#228), so the earlier release's finished Job must release it.
  def reserve(stable, owner, attempt, **receipt_fields):
   path = self.workspace/'direct-desktop-control'/attempt/'owner/execution.json'
   path.parent.mkdir(parents=True, exist_ok=True)
   wrapper = [str(owner/'python/python.exe'), '-B', '-u', str(owner/'client.py'), '--workspace', str(self.workspace)]
   receipt = {'argv': wrapper, 'cwd': str(owner), 'pid': 4242, 'status': 'cancelled_by_owner_request',
              'assigned_suspended': True, 'job_active_processes_at_parent_exit': 0, **receipt_fields}
   path.write_text(json.dumps(receipt))
   stable.native.write_text(json.dumps({'run': str(stable.lobby), 'argv': [str(stable.game/EXECUTABLE)],
                                        'desktop': {'path': str(path), 'pid': 4242, 'argv': wrapper}}))
  earlier = self.root/'releases'/'test-v2026.12.04.005'  # a sibling of this package: the same install
  other_install = self.root/'elsewhere'/'releases'/'v2026.12.04.003'
  cases = (
   ('earlier release, Job finished and empty', earlier, {}, True),
   ('earlier release, game still running', earlier, {'status': 'running'}, False),
   ('earlier release, processes still in the Job', earlier, {'job_active_processes_at_parent_exit': 1}, False),
   ('a different install', other_install, {}, False),
  )
  for number, (label, owner, fields, released) in enumerate(cases):
   with self.subTest(label):
    with self.stable() as stable:
     reserve(stable, owner, f'{number:032x}', **fields)
    if released:
     with self.stable() as next_stage:
      self.assertFalse(next_stage.native.exists())
    else:
     with self.assertRaisesRegex(ValueError, 'no confirmed cleanup'):
      with self.stable(): self.fail(label + ' authorized writes')
     stable.native.unlink()

 def test_launch_still_binds_the_desktop_job_to_this_release(self):
  path = self.workspace/'direct-desktop-control'/('b'*32)/'owner/execution.json'
  path.parent.mkdir(parents=True)
  earlier = self.root/'releases'/'test-v2026.12.04.005'
  wrapper = [str(earlier/'python/python.exe'), '-B', '-u', str(earlier/'client.py'), '--workspace', str(self.workspace)]
  path.write_text(json.dumps({'argv': wrapper, 'cwd': str(earlier), 'pid': os.getpid(), 'status': 'running',
                              'assigned_suspended': True}))
  from unittest.mock import patch
  with self.stable() as stable, patch('client_preparation._retain_recovery_job', return_value=False):
   record = self.claim(self.prepare(stable=stable), stable=stable)
   with self.assertRaisesRegex(ValueError, 'Unexpected desktop Job binding'):
    stable.starting(Path(record['run']), [str(stable.game/EXECUTABLE)], path)

 @unittest.skipUnless(os.name == 'nt', 'Windows Job objects')
 def test_named_desktop_job_recovers_a_missing_cleanup_receipt(self):
  import uuid
  from unittest.mock import patch
  from owned_native_session import K
  attempt = uuid.uuid4().hex
  path = self.workspace/'direct-desktop-control'/attempt/'owner/execution.json'
  path.parent.mkdir(parents=True)
  name = client_preparation.desktop_game_job_name(attempt)
  job = K.CreateJobObjectW(None, name)
  self.assertTrue(job)
  try:
   wrapper = [str(self.package/'python/python.exe'), '-B', '-u', str(self.package/'client.py'),
              '--workspace', str(self.workspace)]
   receipt = {'argv': wrapper, 'cwd': str(self.package), 'pid': os.getpid(), 'status': 'running',
              'assigned_suspended': True, 'job_name': name}
   path.write_text(json.dumps(receipt))
   with self.stable() as stable, patch('client_preparation._retain_recovery_job', return_value=True) as retain:
    record = self.claim(self.prepare(stable=stable), stable=stable)
    stable.starting(Path(record['run']), [str(stable.game/EXECUTABLE)], path)
    retain.assert_called_once_with(name)
   path.unlink()
   self.assertFalse(client_preparation._recovery_job_is_gone(name))
   with self.assertRaisesRegex(ValueError, 'no confirmed cleanup'):
    with self.stable(): self.fail('An existing Job authorized writes')
  finally:
   K.CloseHandle(job)
  self.assertTrue(client_preparation._recovery_job_is_gone(name))
  with self.stable() as next_stage:
   self.assertFalse(next_stage.native.exists())

 @unittest.skipUnless(os.name == 'nt', 'Windows Job objects')
 def test_missing_session_recovers_only_after_the_named_job_is_gone(self):
  import uuid
  from owned_native_session import K

  attempt = uuid.uuid4().hex
  name = client_preparation.desktop_game_job_name(attempt)
  job = K.CreateJobObjectW(None, name)
  self.assertTrue(job)
  try:
   with self.stable() as stable:
    argv = [str(stable.game/EXECUTABLE)]
    # The stable payload and ownership record can outlive the session directory.
    self.assertFalse(stable.lobby.exists())
    desktop = {
     'path': str(self.workspace/'direct-desktop-control'/attempt/'owner/execution.json'),
     'pid': os.getpid(),
     'argv': [str(self.package/'python/python.exe'), '-B', '-u', str(self.package/'client.py'),
              '--workspace', str(self.workspace)],
     'job_name': name,
    }
    record = {'run': str(stable.lobby), 'argv': argv, 'desktop': desktop}
    stable.native.write_text(json.dumps(record))
   with self.assertRaisesRegex(ValueError, 'no confirmed cleanup'):
    with self.stable(): self.fail('An existing Windows Job authorized writes')
  finally:
   K.CloseHandle(job)

  with self.subTest('foreign session path'):
   stable.native.write_text(json.dumps(dict(record, run=str(self.root/stable.lobby.name))))
   with self.assertRaisesRegex(ValueError, 'no confirmed cleanup'):
    with self.stable(): self.fail('A foreign session authorized writes')

  with self.subTest('older reservation without named Job or terminal receipt'):
   stable.native.write_text(json.dumps(dict(record, desktop={'path': desktop['path']})))
   with self.assertRaisesRegex(ValueError, 'no confirmed cleanup'):
    with self.stable(): self.fail('A legacy marker had no cleanup proof')

  with self.subTest('named Job has exited'):
   stable.native.write_text(json.dumps(record))
   with self.stable() as next_stage:
    self.assertFalse(next_stage.native.exists())

  with self.subTest('older reservation with matching terminal desktop receipt'):
   older = {key: value for key, value in desktop.items() if key != 'job_name'}
   receipt = Path(older['path'])
   receipt.parent.mkdir(parents=True)
   receipt.write_text(json.dumps({
    'cwd': str(self.package), 'pid': older['pid'], 'argv': older['argv'],
    'assigned_suspended': True, 'status': 'terminal', 'job_active_processes_after_cleanup': 0,
   }))
   stable.native.write_text(json.dumps(dict(record, desktop=older)))
   with self.stable() as next_stage:
    self.assertFalse(next_stage.native.exists())
    self.prepare(stable=next_stage)

 def test_exactly_one_concurrent_consumer_wins(self):
  descriptor=self.prepare();results=[];barrier=threading.Barrier(2)
  def claim():
   barrier.wait()
   try:self.claim(descriptor);results.append('claimed')
   except FileExistsError:results.append('spent')
  threads=[threading.Thread(target=claim)for _ in range(2)]
  for t in threads:t.start()
  for t in threads:t.join(5)
  self.assertEqual(sorted(results),['claimed','spent'])
 def test_another_installation_cannot_consume_stage(self):
  descriptor=self.prepare();other=self.root/'other';other.mkdir()
  with self.assertRaisesRegex(ValueError,'different installation'):
   consume(self.package,other,self.workspace,descriptor['path'],descriptor['sha256'])
 def test_actual_parent_verify_game_identity_contract_can_prepare_and_consume(self):
  parent=Path(__file__).resolve().parent/'lib/client_support.py'
  spec=importlib.util.spec_from_file_location('pinned_client_identity_owner',parent)
  support=importlib.util.module_from_spec(spec);spec.loader.exec_module(support)
  support.ROOT=self.package
  base=self.package/'base-game-manifest.json';base.write_text(json.dumps(self.original))
  self.package_manifest['files'].append({'path':base.name,'bytes':base.stat().st_size,'sha256':digest(base)})
  (self.package/'package-manifest.json').write_text(json.dumps(self.package_manifest))
  cache=self.workspace/'verified-source.json'
  cache.write_bytes(b'[]')
  original,observed,verification=support.verify_game(self.source,self.workspace)
  self.assertEqual(json.loads(cache.read_bytes())['identities'],observed)
  self.assertEqual(observed,{item['path']:list(identity(self.source/item['path']))for item in original['files']})
  self.original,self.source_ids=original,observed
  self.assertTrue(self.claim(self.prepare())['private_executable_sha256'])
 def test_canonical_prepare_only_path_runs_shared_timing_and_never_native(self):
  parent=Path(__file__).resolve().parent/'lib/client_support.py'
  support_spec=importlib.util.spec_from_file_location('actual_cli_support',parent)
  support=importlib.util.module_from_spec(support_spec);support_spec.loader.exec_module(support);support.ROOT=self.package
  replacement=Path(__file__).with_name('client_entry.py')
  spec=importlib.util.spec_from_file_location('actual_prepared_cli',replacement)
  module=importlib.util.module_from_spec(spec)
  with patch.dict(sys.modules,{'client_support':support}):spec.loader.exec_module(module)
  module.verify_package=lambda:self.package_manifest
  module.verify_game=lambda source,workspace,force:(self.original,self.source_ids,'verified fixture')
  module.discover_game=lambda _:self.source
  module.installation_options=lambda game,workspace:(game,self.workspace)
  module.running_image=lambda _:(_ for _ in()).throw(AssertionError('prepare-only reached native launch preflight'))
  original_stage=client_preparation.stage
  def fixture_stage(*args,**kwargs):
   kwargs.update(patches=((4,'e8621439ff'),),cache_factory=lambda p:BulkStageCache(p,filesystem_loader=lambda _:None,emit=lambda _:None))
   return original_stage(*args,**kwargs)
  output=io.StringIO()
  with patch.object(sys,'argv',[str(replacement),'--prepare-only','--game-dir',str(self.source),'--workspace',str(self.workspace)]), \
       patch('map_catalog.verified_catalog',return_value=self.catalog),patch.object(client_preparation,'stage',fixture_stage),redirect_stdout(output):
   module.main()
  rows=output.getvalue().splitlines()
  phases=[json.loads(row[len('STARTUP_PHASE|'):])for row in rows if row.startswith('STARTUP_PHASE|')]
  self.assertTrue(any(row['phase']=='client-preparation'and row['state']=='complete'for row in phases))
  descriptors=[json.loads(row[len('CLIENT_PREPARED|'):])for row in rows if row.startswith('CLIENT_PREPARED|')]
  self.assertEqual(len(descriptors),1)
  with self.stable() as stable:record=self.claim(descriptors[0],stable=stable)
  self.assertFalse(record['native_started'])
  self.assertFalse((Path(record['run'])/'profile').exists())

if __name__=='__main__':unittest.main()



class StorageCleanupTests(unittest.TestCase):
    def test_legacy_metadata_cleanup_requires_terminal_receipt_and_preserves_profiles(self):
        from tools.cleanup_client_sessions import historical_payloads, remove_historical_session
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            package, workspace = root/'package', root/'workspace'
            package.mkdir()
            workspace.mkdir()
            control = workspace/'direct-desktop-control'
            for number in range(4):
                run = workspace/f'client-{number:012x}'
                run.mkdir()
                (run/'claimed.json').write_text('{}')
                if number == 2:
                    (run/'profile').mkdir()
                os.utime(run, (1, 1))
                if number == 3:
                    continue
                owner = control/f'{number:032x}'/'owner'
                owner.mkdir(parents=True)
                (owner/'stdout.log').write_text('Session: '+str(run)+'\n')
                (owner/'execution.json').write_text(json.dumps({
                    'argv': [str(package/'python/python.exe'), '-B', '-u', str(package/'client.py'),
                             '--workspace', str(workspace)],
                    'cwd': str(package), 'assigned_suspended': True, 'status': 'terminal',
                    'job_active_processes_after_cleanup': int(number == 1),
                }))
            self.assertEqual(historical_payloads(workspace, package), ([], []))
            eligible, kept = historical_payloads(workspace, package, remove_sessions=True)
            self.assertEqual(eligible, [workspace/'client-000000000000'])
            self.assertEqual(len(kept), 3)
            remove_historical_session(workspace, eligible[0])
            self.assertFalse(eligible[0].exists())
            self.assertTrue(all(path.is_dir() for path in kept))

    def test_payload_removal_preserves_hardlink_source_and_evidence(self):
        from client_preparation import remove_staged_game
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root / 'original-steam-file'
            source.write_bytes(b'original')
            workspace = root / 'workspace'
            run = workspace / 'client-0123456789ab'
            game = run / 'game'
            game.mkdir(parents=True)
            os.link(source, game / 'staged-link')
            receipt = run / 'game.log'
            receipt.write_text('game evidence')
            remove_staged_game(workspace, run)
            remove_staged_game(workspace, run)
            self.assertFalse(game.exists())
            self.assertEqual(source.read_bytes(), b'original')
            self.assertEqual(receipt.read_text(), 'game evidence')

    def test_cleanup_rejects_unowned_paths(self):
        from client_preparation import remove_staged_game
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            workspace = root / 'workspace'
            workspace.mkdir()
            outside = root / 'client-0123456789ab'
            (outside / 'game').mkdir(parents=True)
            with self.assertRaises(ValueError):
                remove_staged_game(workspace, outside)
            self.assertTrue((outside / 'game').is_dir())


class OneKeptGame(unittest.TestCase):
    """The in-game menu and classic matches run one kept game, so TribesRivals.exe has one path (#394)."""

    setUp = ClientPreparationTest.setUp
    inventory = ClientPreparationTest.inventory

    def tearDown(self):
        self.doCleanups()  # release the game's lock before its folder is removed
        ClientPreparationTest.tearDown(self)

    HOME = 'Topaz/Content/Community/Home.umap'
    ARENA = 'Topaz/Content/Community/Maps/Arena.umap'

    def stage(self, kept, lines=None, **options):
        return stage(self.package, self.source, self.workspace, self.package_manifest, self.original, self.source_ids,
                     'fixture verified bytes', catalog=options.pop('catalog', self.catalog),
                     emit=(lambda _: None) if lines is None else lines.append, stable=kept,
                     cache_factory=lambda p: BulkStageCache(p, filesystem_loader=lambda _: None, emit=lambda _: None),
                     patches=((4, 'e8621439ff'),), **options)

    def kept_count(self, lines):
        return next(line for line in lines if line.startswith('CLIENT_PREPARATION_KEPT|')).split('|')[1]

    def match_maps(self):
        """A match's files as the map store hands them over: one map of its own and one general file."""
        rows = []
        for name, raw in (('content/Community/Maps/Arena.umap', b'arena'), ('content/Maps/Other.uasset', b'other')):
            download = self.workspace / 'map-downloads' / (hashlib.sha256(raw).hexdigest() + '.asset')
            download.parent.mkdir(exist_ok=True)
            download.write_bytes(raw)
            rows.append(({'path': name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}, None, download))
        return rows

    def menu_session(self):
        """The menu took the kept game and its running game has written its own files into it."""
        kept = self.enterContext(lock_stable_game(self.package, self.source, self.workspace))
        self.stage(kept, objective_copies=True)
        for name in (self.HOME, 'Topaz/Binaries/Win64/ue4ss/UE4SS.log'):
            (kept.game / name).parent.mkdir(parents=True, exist_ok=True)
            (kept.game / name).write_bytes(b'written by the running menu')
        return kept

    def test_every_menu_start_runs_the_same_executable_and_restages_only_what_changed(self):
        lines = []
        with lock_stable_game(self.package, self.source, self.workspace) as first:
            self.stage(first, lines, objective_copies=True)
            executable = first.game / EXECUTABLE
            stamp = identity(executable)
            self.assertEqual(self.kept_count(lines), '0/2')
            # What a session leaves behind: its home map and its Lua.
            for name in (self.HOME, 'Topaz/Binaries/Win64/ue4ss/Mods/main.lua'):
                (first.game / name).parent.mkdir(parents=True, exist_ok=True)
                (first.game / name).write_bytes(b'left by the last session')
            (first.game / 'Topaz/Content/Paks/original.pak').unlink()
        self.assertFalse(any(path.name.startswith('client-') for path in self.workspace.iterdir()))
        lines = []
        with lock_stable_game(self.package, self.source, self.workspace) as second:
            self.stage(second, lines, objective_copies=True)
            self.assertEqual(second.game / EXECUTABLE, executable)
            self.assertEqual(identity(executable), stamp)  # not rewritten
            self.assertEqual(self.kept_count(lines), '1/2')  # only the deleted pak was staged again
            self.assertEqual(sorted(path.relative_to(second.game).as_posix()
                                    for path in second.game.rglob('*') if path.is_file()),
                             ['Topaz/Binaries/Win64/TribesRivals.exe', 'Topaz/Binaries/Win64/ue4ss/runtime.dll',
                              'Topaz/Content/Maps/map.uasset', 'Topaz/Content/Paks/original.pak'])

    def test_a_classic_match_after_the_menu_uses_that_same_executable(self):
        with lock_stable_game(self.package, self.source, self.workspace) as menu:
            self.stage(menu, objective_copies=True)
            executable, stamp = menu.game / EXECUTABLE, identity(menu.game / EXECUTABLE)
            (menu.game / self.HOME).parent.mkdir(parents=True)
            (menu.game / self.HOME).write_bytes(b'home')
        with lock_stable_game(self.package, self.source, self.workspace) as match:
            descriptor = self.stage(match)
            self.assertEqual((match.game / EXECUTABLE, identity(match.game / EXECUTABLE)), (executable, stamp))
            self.assertFalse((match.game / self.HOME).exists())
            consume(self.package, self.source, self.workspace, descriptor['path'], descriptor['sha256'], stable=match)

    def test_a_match_prepared_while_the_menu_is_open_only_adds_its_maps(self):
        from client_preparation import open_menu_game
        kept = self.menu_session()
        before = {path: identity(path) for path in kept.game.rglob('*') if path.is_file()}
        lines = []
        shared = open_menu_game(self.package, self.source, self.workspace)
        if True:
            descriptor = self.stage(shared, lines, additive=True, map_overlay=self.match_maps())
            self.assertEqual(shared.game, kept.game)
            # Nothing the running game has was removed or rewritten, the executable included.
            self.assertEqual({path: identity(path) for path in before}, before)
            self.assertEqual((kept.game / self.ARENA).read_bytes(), b'arena')
            self.assertFalse((kept.game / 'Topaz/Content/Maps/Other.uasset').exists())  # the menu never mounted these
            self.assertEqual(self.kept_count(lines), '0/1')
            with self.assertRaisesRegex(ValueError, 'prepared for the open in-game menu'):
                consume(self.package, self.source, self.workspace, descriptor['path'], descriptor['sha256'],
                        stable=shared)  # a classic join cannot use it: the whole game was not checked
            record = consume(self.package, self.source, self.workspace, descriptor['path'], descriptor['sha256'],
                             stable=shared, additive=True)
            self.assertEqual(list(record['game_outputs']), [self.ARENA])
            self.assertEqual(record['stable_game'], str(kept.game))
            # The same match again finds its map in place.
            lines = []
            self.stage(shared, lines, additive=True, map_overlay=self.match_maps())
            self.assertEqual(self.kept_count(lines), '1/1')

    # Guards for menu-keeps-played-maps (T3FrontEndClient#1121): a menu start keeps what the last session prepared.
    def played(self, install=True):
        """A menu start, a match that added Arena to its game, then the Starter closed. Arena's version stays installed."""
        from client_preparation import open_menu_game
        with lock_stable_game(self.package, self.source, self.workspace) as kept:
            self.stage(kept, objective_copies=True)
            shared = open_menu_game(self.package, self.source, self.workspace)
            self.stage(shared, additive=True, map_overlay=self.match_maps())
            game = kept.game
        if install:
            self.install({'content/Community/Maps/Arena.umap': b'arena'})
        return game

    def install(self, files, map_id='Arena'):
        """A cached map version listing these files, as the map store leaves it; each one newer than the last."""
        raw = json.dumps({'format': 1, 'maps': {map_id: 'x'}, 'files': [
            {'path': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
            for name, data in files.items()]}).encode()
        folder = self.workspace / 'map-downloads'
        folder.mkdir(exist_ok=True)
        manifest = folder / (hashlib.sha256(raw).hexdigest() + '.json')
        manifest.write_bytes(raw)
        self.installed = getattr(self, 'installed', 0) + 1
        os.utime(manifest, ns=(self.installed * 10**9, self.installed * 10**9))
        for data in files.values():
            asset = folder / (hashlib.sha256(data).hexdigest() + '.asset')
            if not asset.exists():  # a download already there may be linked into the game: never rewrite it
                asset.write_bytes(data)

    def restart(self, lines):
        with lock_stable_game(self.package, self.source, self.workspace) as kept:
            descriptor = self.stage(kept, lines, objective_copies=True)
            consume(self.package, self.source, self.workspace, descriptor['path'], descriptor['sha256'], stable=kept)
            return kept.game

    def kept_maps(self, lines, reason=None):
        fields = next(line for line in lines if line.startswith('CLIENT_PREPARATION_KEPT_MAPS|')).split('|')
        return fields[1] if reason is None else dict(field.split('=') for field in fields[2:])[reason]

    def test_a_menu_start_keeps_a_played_map(self):
        game = self.played()
        stamp = identity(game / self.ARENA)
        lines = []
        self.restart(lines)  # the inventory check accepts the kept file
        self.assertEqual(self.kept_maps(lines), '1')
        self.assertEqual(self.kept_maps(lines, 'bytes'), str(len(b'arena')))
        self.assertEqual(identity(game / self.ARENA), stamp, 'the played map was removed or linked again')
        from client_preparation import open_menu_game
        with lock_stable_game(self.package, self.source, self.workspace):
            shared = open_menu_game(self.package, self.source, self.workspace)
            lines = []
            self.stage(shared, lines, additive=True, map_overlay=self.match_maps())
        self.assertEqual(self.kept_count(lines), '1/1', 'the next join prepared the kept map again')
        self.assertEqual(identity(game / self.ARENA), stamp)

    def test_a_changed_map_file_is_removed_and_prepared_again(self):
        game = self.played()
        (game / self.ARENA).write_bytes(b'ARENA')  # same size, other bytes
        lines = []
        self.restart(lines)
        self.assertEqual(self.kept_maps(lines), '0')
        self.assertEqual(self.kept_maps(lines, 'changed'), '1')
        self.assertFalse((game / self.ARENA).exists())
        from client_preparation import open_menu_game
        with lock_stable_game(self.package, self.source, self.workspace):
            shared = open_menu_game(self.package, self.source, self.workspace)
            self.stage(shared, additive=True, map_overlay=self.match_maps())
        self.assertEqual((game / self.ARENA).read_bytes(), b'arena')

    def test_an_outdated_map_version_is_removed(self):
        game = self.played(install=False)
        self.install({'content/Community/Maps/Arena.umap': b'arena v2'})  # only a newer version is installed
        lines = []
        self.restart(lines)
        self.assertEqual(self.kept_maps(lines), '0')
        self.assertEqual(self.kept_maps(lines, 'outdated'), '1')
        self.assertFalse((game / self.ARENA).exists())

    def overlay(self, files):
        rows = []
        for name, data in files.items():
            download = self.workspace / 'map-downloads' / (hashlib.sha256(data).hexdigest() + '.asset')
            download.parent.mkdir(exist_ok=True)
            if not download.exists():
                download.write_bytes(data)
            rows.append(({'path': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}, None, download))
        return rows

    def test_a_file_an_older_version_had_is_removed_beside_the_newer_one(self):
        from client_preparation import open_menu_game
        v1 = {'content/Community/Maps/Arena.umap': b'arena', 'content/Community/Maps/Dropped.uasset': b'dropped'}
        v2 = {'content/Community/Maps/Arena.umap': b'arena'}  # the newer version dropped a file, kept the rest
        with lock_stable_game(self.package, self.source, self.workspace) as kept:
            self.stage(kept, objective_copies=True)
            shared = open_menu_game(self.package, self.source, self.workspace)
            self.stage(shared, additive=True, map_overlay=self.overlay(v1))
            self.install(v1)
            self.stage(shared, additive=True, map_overlay=self.overlay(v2))
            self.install(v2)
            game = kept.game
        stamp = identity(game / self.ARENA)
        lines = []
        self.restart(lines)
        self.assertFalse((game / 'Topaz/Content/Community/Maps/Dropped.uasset').exists(),
                         'a file only the older version had stayed beside the newer one')
        self.assertEqual(self.kept_maps(lines, 'outdated'), '1')
        self.assertEqual(identity(game / self.ARENA), stamp, 'the newer version\'s files were not kept')

    def test_a_path_another_installed_version_changes_is_prepared_fresh(self):
        game = self.played()
        self.install({'content/Community/Maps/Arena.umap': b'arena v2'})  # a newer version, not joined yet
        lines = []
        self.restart(lines)
        self.assertEqual(self.kept_maps(lines, 'versions'), '1')
        self.assertFalse((game / self.ARENA).exists(), 'a match prepared during another would meet this file')

    def test_an_unknown_file_is_removed(self):
        game = self.played()
        stray = game / 'Topaz/Content/Community/Maps/Stray.umap'
        stray.write_bytes(b'stray')
        self.install({'content/Community/Maps/Stray.umap': b'stray'}, 'Stray')  # installed, but never prepared here
        lines = []
        self.restart(lines)
        self.assertEqual(self.kept_maps(lines), '1')
        self.assertEqual(self.kept_maps(lines, 'unknown'), '1')
        self.assertFalse(stray.exists())
        self.assertTrue((game / self.ARENA).exists())

    def test_kept_maps_stay_under_the_limit(self):
        import client_preparation
        game = self.played()
        with patch.object(client_preparation, 'MAP_KEEP_LIMIT', len(b'arena') - 1):
            lines = []
            self.restart(lines)
        self.assertEqual(self.kept_maps(lines), '0')
        self.assertEqual(self.kept_maps(lines, 'limit'), '1')
        self.assertFalse((game / self.ARENA).exists())

    ARENA_FILES = {'content/Community/Maps/Arena.umap': b'arena', 'content/Community/Maps/Arena_B.uasset': b'arena2'}
    BRAVO_FILES = {'content/Community/Bravo/Bravo.umap': b'bravo1', 'content/Community/Bravo/Bravo_B.uasset': b'bravo2'}

    def played_two(self):
        """Arena played first, then Bravo, in one session; both versions stay installed."""
        from client_preparation import open_menu_game
        with lock_stable_game(self.package, self.source, self.workspace) as kept:
            self.stage(kept, objective_copies=True)
            self.start_files = sum(1 for path in kept.game.rglob('*') if path.is_file())
            shared = open_menu_game(self.package, self.source, self.workspace)
            for map_id, files in (('Arena', self.ARENA_FILES), ('Bravo', self.BRAVO_FILES)):
                self.stage(shared, additive=True, map_overlay=self.overlay(files), catalog={map_id: 'x'})
                self.install(files, map_id)
                time.sleep(0.05)  # Bravo is played later
            game = kept.game
        return game

    def assert_only_bravo_kept(self, game, lines):
        names = lambda files: ['Topaz/Content/' + name[len('content/'):] for name in files]
        self.assertTrue(all((game / name).exists() for name in names(self.BRAVO_FILES)),
                        'the most recently played map was not kept whole')
        self.assertFalse(any((game / name).exists() for name in names(self.ARENA_FILES)),
                         'a map was kept in part')
        self.assertEqual(self.kept_maps(lines), '2')
        self.assertEqual(self.kept_maps(lines, 'limit'), '2')
        self.assertIn('CLIENT_PREPARATION_MAPS_NOT_KEPT|limit|Arena', lines)

    def test_over_the_file_count_the_start_keeps_the_last_played_map_whole(self):
        import client_preparation
        game = self.played_two()
        room = client_preparation.MAX_PACKAGE_FILES + self.start_files + 3  # room for one two-file map, not two
        with patch.object(client_preparation, 'MAX_PREPARED_IDENTITIES', room):
            lines = []
            self.restart(lines)  # the start still succeeds
        self.assert_only_bravo_kept(game, lines)

    def test_over_the_byte_limit_the_start_keeps_the_last_played_map_whole(self):
        import client_preparation
        game = self.played_two()
        with patch.object(client_preparation, 'MAP_KEEP_LIMIT', len(b'bravo1bravo2')):
            lines = []
            self.restart(lines)
        self.assert_only_bravo_kept(game, lines)

    def test_a_map_over_the_limit_takes_every_older_map_with_it(self):
        import client_preparation
        from client_preparation import open_menu_game
        charlie = {'content/Community/Charlie/Charlie.umap': b'charlie'}  # played first, and small
        with lock_stable_game(self.package, self.source, self.workspace) as kept:
            self.stage(kept, objective_copies=True)
            shared = open_menu_game(self.package, self.source, self.workspace)
            for map_id, files in (('Charlie', charlie), ('Arena', self.ARENA_FILES), ('Bravo', self.BRAVO_FILES)):
                self.stage(shared, additive=True, map_overlay=self.overlay(files), catalog={map_id: 'x'})
                self.install(files, map_id)
                time.sleep(0.05)
            game = kept.game
        # Bravo and Charlie together would fit; Arena, played between them, doesn't.
        with patch.object(client_preparation, 'MAP_KEEP_LIMIT', len(b'bravo1bravo2charlie')):
            lines = []
            self.restart(lines)
        self.assertTrue((game / 'Topaz/Content/Community/Bravo/Bravo.umap').exists())
        self.assertFalse((game / 'Topaz/Content/Community/Charlie/Charlie.umap').exists(),
                         'a map played longer ago was kept while a later one went')
        self.assertIn('CLIENT_PREPARATION_MAPS_NOT_KEPT|limit|Arena,Charlie', lines)

    # Guards for join-record-bounded (T3FrontEndClient#1135).
    CHARLIE_FILES = {'content/Community/Charlie/Charlie.umap': b'charlie'}

    def three_joins(self, lines):
        """Arena, Bravo, then Charlie joined from one menu session; returns the ready record's bulk rows."""
        from client_preparation import open_menu_game
        with lock_stable_game(self.package, self.source, self.workspace) as kept:
            self.stage(kept, objective_copies=True)
            shared = open_menu_game(self.package, self.source, self.workspace)
            for map_id, files in (('Arena', self.ARENA_FILES), ('Bravo', self.BRAVO_FILES),
                                  ('Charlie', self.CHARLIE_FILES)):
                self.install(files, map_id)
                descriptor = self.stage(shared, lines if map_id == 'Charlie' else None, additive=True,
                                        map_overlay=self.overlay(files), catalog={map_id: 'x'})
                time.sleep(0.05)
            consume(self.package, self.source, self.workspace, descriptor['path'], descriptor['sha256'],
                    stable=shared, additive=True)  # the join goes on
            game = kept.game
            record = json.loads(kept.ready.read_text())
        return game, record

    @staticmethod
    def game_names(files):
        return {'Topaz/Content/' + name[len('content/'):] for name in files}

    def test_over_the_record_bound_the_oldest_map_goes_never_the_running_ones(self):
        import client_preparation
        lines = []
        with patch.object(client_preparation, 'RECORD_TARGET', 1):  # every row that may go, goes
            game, record = self.three_joins(lines)
        rows = set(record['bulk'])
        self.assertFalse(rows & self.game_names(self.ARENA_FILES), 'the map played longest ago kept its rows')
        self.assertLessEqual(self.game_names(self.BRAVO_FILES), rows, 'the map prepared last before the join lost rows')
        self.assertLessEqual(self.game_names(self.CHARLIE_FILES), rows, "this join's own rows went")
        self.assertIn('Topaz/Content/Paks/original.pak', rows)  # the game's own rows never go
        self.assertIn('CLIENT_PREPARATION_RECORD_TRIMMED|Arena', lines)
        self.assertNotIn('Arena', record['played'])
        self.assertTrue(all((game / name).exists() for name in self.game_names(self.ARENA_FILES)),
                        'trimming the record removed files under the running game')

    def test_the_record_drops_the_oldest_map_first_and_never_this_joins_rows(self):
        import client_preparation
        from client_preparation import open_menu_game
        zulu = {'content/Community/Zulu/Zulu.umap': b'zulu'}
        lines = []
        with lock_stable_game(self.package, self.source, self.workspace) as kept:
            self.stage(kept, objective_copies=True)
            shared = open_menu_game(self.package, self.source, self.workspace)
            for map_id, files in (('Zulu', zulu), ('Arena', self.ARENA_FILES), ('Bravo', self.BRAVO_FILES),
                                  ('Charlie', self.CHARLIE_FILES)):
                if map_id != 'Charlie':  # this join's rows belong to no installed map, as a sound pack's don't
                    self.install(files, map_id)
                # Each map row costs 1 MB; 6 map rows go over a 5.5 MB record, so exactly one row has to go.
                with patch.object(client_preparation, '_row_cost',
                                  lambda name, row: 10**6 if name.startswith('Topaz/Content/Community/') else 0), \
                        patch.object(client_preparation, 'RECORD_TARGET', 55 * 10**5):
                    self.stage(shared, lines if map_id == 'Charlie' else None, additive=True,
                               map_overlay=self.overlay(files), catalog={map_id: 'x'})
                time.sleep(0.05)
            rows = set(json.loads(kept.ready.read_text())['bulk'])
        self.assertIn('CLIENT_PREPARATION_RECORD_TRIMMED|Zulu', lines)
        self.assertFalse(rows & self.game_names(zulu), 'the map played longest ago kept its rows')
        self.assertLessEqual(self.game_names(self.ARENA_FILES), rows, 'a later map went before the oldest one')
        self.assertLessEqual(self.game_names(self.CHARLIE_FILES), rows, "this join's own rows went")

    def test_under_the_record_bound_nothing_is_trimmed(self):
        lines = []
        _, record = self.three_joins(lines)
        rows = set(record['bulk'])
        for files in (self.ARENA_FILES, self.BRAVO_FILES, self.CHARLIE_FILES):
            self.assertLessEqual(self.game_names(files), rows)
        self.assertFalse(any(line.startswith('CLIENT_PREPARATION_RECORD_TRIMMED') for line in lines))

    def test_a_join_cut_off_midway_keeps_only_what_the_record_confirms(self):
        from client_preparation import open_menu_game
        from bulk_asset_cache import BulkStageCache
        game = self.played()
        stamp = identity(game / self.ARENA)
        half = 'Topaz/Content/Community/Maps/Half.umap'
        raw = b'half of a map'
        download = self.workspace / 'map-downloads' / (hashlib.sha256(raw).hexdigest() + '.asset')
        download.write_bytes(raw)
        self.install({'content/Community/Maps/Half.umap': raw}, 'Half')  # its version is installed: only the record decides
        row = {'path': 'content/Community/Maps/Half.umap', 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}

        def cut_off(cache, source, destination, **_):
            Path(destination).write_bytes(raw[:4])  # the Starter was closed while this file was written
            raise KeyboardInterrupt

        with lock_stable_game(self.package, self.source, self.workspace) as kept:
            self.stage(kept, objective_copies=True)
            shared = open_menu_game(self.package, self.source, self.workspace)
            with patch.object(BulkStageCache, 'stage', cut_off), self.assertRaises(KeyboardInterrupt):
                self.stage(shared, additive=True, map_overlay=[(row, None, download)])
        (game / half).write_bytes(raw[:4])  # also a half file under the map's own name
        lines = []
        self.restart(lines)
        self.assertEqual(self.kept_maps(lines), '1')
        self.assertEqual(identity(game / self.ARENA), stamp, 'a file the record confirms was not kept')
        self.assertEqual(sorted(path.name for path in (game / half).parent.iterdir()), ['Arena.umap'],
                         'a half-written file was kept')

    def test_a_map_that_differs_from_the_one_the_game_has_open_stops_the_join(self):
        from client_preparation import open_menu_game
        kept = self.menu_session()
        (kept.game / self.ARENA).parent.mkdir(parents=True)
        (kept.game / self.ARENA).write_bytes(b'another revision, open in the game')
        shared = open_menu_game(self.package, self.source, self.workspace)
        with self.assertRaisesRegex(ValueError, 'different revision of an open map asset'):
            self.stage(shared, additive=True, map_overlay=self.match_maps())
        self.assertEqual((kept.game / self.ARENA).read_bytes(), b'another revision, open in the game')

    def asset_pack_rows(self, data):
        """One installed TA-VEH model file, as client_entry hands it to stage (#663)."""
        cached = self.workspace / 'asset-packs/content' / hashlib.sha256(data).hexdigest()
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(data)
        row = {'path': 'content/Community/AssetPacks/TA/VEH/Beowulf/SK_VEH_Beowulf.uexp', 'bytes': len(data),
               'sha256': hashlib.sha256(data).hexdigest()}
        return [(row, str(cached))], {'TA-VEH': '2026.12.19.001'}

    TANK = 'Topaz/Content/Community/AssetPacks/TA/VEH/Beowulf/SK_VEH_Beowulf.uexp'

    def test_a_vehicles_off_then_vehicles_on_match_on_one_map_joins_in_one_session(self):
        # #663 (Blueshift, Dec 20): the vehicles-off match left the tank's other bytes in the menu's game.
        from client_preparation import open_menu_game
        self.menu_session()
        shared = open_menu_game(self.package, self.source, self.workspace)
        for data in (b'tank as published', b'tank render copy'):
            descriptor = self.stage(shared, additive=True, map_overlay=self.match_maps(),
                                    asset_pack_models=self.asset_pack_rows(data), replace_stale=True)
            record = consume(self.package, self.source, self.workspace, descriptor['path'], descriptor['sha256'],
                             stable=shared, additive=True)
            self.assertEqual((shared.game / self.TANK).read_bytes(), data)
            self.assertEqual(record['asset_pack_models'], {'TA-VEH': '2026.12.19.001'})
        self.assertFalse(list((shared.game / self.TANK).parent.glob('.staging-*')))

    def test_a_stale_file_is_still_refused_unless_the_menu_says_its_last_match_is_over(self):
        from client_preparation import open_menu_game
        self.menu_session()
        shared = open_menu_game(self.package, self.source, self.workspace)
        self.stage(shared, additive=True, asset_pack_models=self.asset_pack_rows(b'tank as published'))
        with self.assertRaisesRegex(ValueError, 'different revision of an open map asset'):
            self.stage(shared, additive=True, asset_pack_models=self.asset_pack_rows(b'tank render copy'))
        self.assertEqual((shared.game / self.TANK).read_bytes(), b'tank as published')
        with self.assertRaisesRegex(ValueError, 'menu'):
            self.stage(shared, replace_stale=True)  # never for a whole-game stage

    def test_a_stale_file_the_game_still_holds_open_asks_for_a_game_restart(self):
        import client_preparation as preparation
        from client_preparation import OpenAssetLocked, open_menu_game
        self.menu_session()
        shared = open_menu_game(self.package, self.source, self.workspace)
        self.stage(shared, additive=True, asset_pack_models=self.asset_pack_rows(b'tank as published'))
        real_replace = os.replace

        def replace(source, target):
            if Path(target).name == 'SK_VEH_Beowulf.uexp':
                raise PermissionError(13, 'in use by TribesRivals.exe')  # Windows: open without delete sharing
            return real_replace(source, target)

        with (patch.object(preparation.os, 'replace', side_effect=replace),
              self.assertRaisesRegex(OpenAssetLocked, 'still has a file from the last match open')):
            self.stage(shared, additive=True, asset_pack_models=self.asset_pack_rows(b'tank render copy'),
                       replace_stale=True)
        self.assertEqual((shared.game / self.TANK).read_bytes(), b'tank as published')
        self.assertFalse(list((shared.game / self.TANK).parent.glob('.staging-*')))

    def test_a_match_on_a_map_the_game_ships_adds_nothing_and_still_joins(self):
        from client_preparation import open_menu_game
        self.menu_session()
        shared = open_menu_game(self.package, self.source, self.workspace)
        descriptor = self.stage(shared, additive=True)
        record = consume(self.package, self.source, self.workspace, descriptor['path'], descriptor['sha256'],
                         stable=shared, additive=True)
        self.assertEqual(record['game_outputs'], {})

    def test_the_next_start_reuses_the_game_files_after_a_match_was_added(self):
        from client_preparation import open_menu_game
        kept = self.menu_session()
        self.stage(open_menu_game(self.package, self.source, self.workspace), additive=True,
                   map_overlay=self.match_maps())
        lines = []
        self.stage(kept, lines, objective_copies=True)  # the next start, same lock for the test
        self.assertEqual(self.kept_count(lines), '2/2')
        self.assertFalse((kept.game / self.ARENA).exists())
        self.assertFalse((kept.game / self.HOME).exists())

    def test_maps_cannot_be_added_unless_a_menu_holds_the_game(self):
        from client_preparation import open_menu_game
        with lock_stable_game(self.package, self.source, self.workspace) as kept:
            self.stage(kept)
        with self.assertRaisesRegex(ValueError, 'not holding the game files'):
            open_menu_game(self.package, self.source, self.workspace)  # the lock cannot be skipped with no menu open
        with self.assertRaisesRegex(ValueError, 'only be added to the kept game'):
            self.stage(None, additive=True)

    def run_client(self, *arguments):
        """The real client entry point, in this process, on the fixture game."""
        support_spec = importlib.util.spec_from_file_location(
            'menu_open_cli_support', Path(__file__).resolve().parent / 'lib/client_support.py')
        support = importlib.util.module_from_spec(support_spec)
        support_spec.loader.exec_module(support)
        support.ROOT = self.package
        entry = Path(__file__).with_name('client_entry.py')
        spec = importlib.util.spec_from_file_location('menu_open_cli', entry)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'client_support': support}):
            spec.loader.exec_module(module)
        module.verify_package = lambda: self.package_manifest
        module.verify_game = lambda source, workspace, force: (self.original, self.source_ids, 'verified fixture')
        module.discover_game = lambda _: self.source
        module.installation_options = lambda game, workspace: (game, self.workspace)
        module.running_image = lambda _: self.fail('A preparation reached the native launch checks.')
        original_stage = client_preparation.stage

        def fixture_stage(*args, **kwargs):
            kwargs.update(patches=((4, 'e8621439ff'),), cache_factory=lambda p: BulkStageCache(
                p, filesystem_loader=lambda _: None, emit=lambda _: None))
            return original_stage(*args, **kwargs)

        output = io.StringIO()
        with (patch.object(sys, 'argv', [str(entry), '--prepare-only', '--game-dir', str(self.source),
                                         '--workspace', str(self.workspace), *arguments]),
              patch('map_catalog.verified_catalog', return_value=self.catalog),
              patch.object(client_preparation, 'stage', fixture_stage), redirect_stdout(output)):
            module.main()
        self.output = output.getvalue().splitlines()
        return [json.loads(row[len('CLIENT_PREPARED|'):]) for row in self.output
                if row.startswith('CLIENT_PREPARED|')]

    def test_the_client_prepares_a_match_inside_the_open_menus_game(self):
        from client_preparation import open_menu_game
        kept = self.menu_session()
        before = {path: identity(path) for path in kept.game.rglob('*') if path.is_file()}
        with self.assertRaisesRegex(ValueError, 'already preparing or running'):
            self.run_client()  # a classic preparation is still refused while the menu holds the game
        descriptor, = self.run_client('--menu-open')
        self.assertEqual({path: identity(path) for path in before}, before)
        self.assertEqual(Path(descriptor['path']).parent, kept.lobby)
        record = consume(self.package, self.source, self.workspace, descriptor['path'], descriptor['sha256'],
                         stable=open_menu_game(self.package, self.source, self.workspace), additive=True)
        self.assertIs(record['additive'], True)
        self.assertFalse(any('CLIENT_MENU_FALLBACK' in line for line in self.output))

    def fallback_reason(self):
        line, = (line for line in self.output if line.startswith('CLIENT_MENU_FALLBACK|'))
        return line

    def test_a_match_that_cannot_be_added_to_the_menus_game_is_prepared_in_a_folder_of_its_own(self):
        kept = self.menu_session()
        before = {path: identity(path) for path in kept.game.rglob('*') if path.is_file()}
        original_stage = client_preparation.stage

        def stage_that_fails_inside_the_menu(*args, **kwargs):
            if kwargs.get('additive'):
                raise OSError('the  disk said\nno')
            return original_stage(*args, **kwargs)

        with patch.object(client_preparation, 'stage', stage_that_fails_inside_the_menu):
            descriptor, = self.run_client('--menu-open')
        self.assertEqual(self.fallback_reason(), "CLIENT_MENU_FALLBACK|This match is prepared in a folder of its own, "
                         "not inside the open menu's game: the disk said no")
        run = Path(descriptor['path']).parent
        self.assertRegex(run.name, '^client-[0-9a-f]{12}$')
        self.assertEqual({path: identity(path) for path in before}, before)
        # The join from the menu accepts it and links the maps from that folder, as every release before did.
        record = consume(self.package, self.source, self.workspace, descriptor['path'], descriptor['sha256'],
                         stable=kept, additive=True)
        self.assertNotIn('stable_game', record)
        self.assertEqual((run / 'game/Topaz/Content/Maps/map.uasset').read_bytes(), b'cooked-map')

    def retry_menu(self, kept, *, units, early=False, long_map=False, limit=259):
        """Prepare, consume and inspect the links requested by the real menu after either fallback."""
        from content_paths import placed_length
        from phoenix_retail_start import RetailSession
        from sound_packs import SoundPackCache

        def name(folder, temporary=False):
            prefix = str(kept.game / 'Topaz/Content' / folder) + os.sep
            suffix = '/.tmp-' + 'a' * 26 if temporary else '.uasset'
            fill = units - len((prefix + suffix).encode('utf-16-le')) // 2
            self.assertGreater(fill, 0)
            result = folder + '/' + 'x' * fill + ('/a.uasset' if temporary else suffix)
            target = kept.game / 'Topaz/Content' / result
            if temporary:
                self.assertEqual(placed_length(target), units + 10)  # the published 41-unit allowance
            else:
                self.assertEqual(len(str(target).encode('utf-16-le')) // 2, units)
            return 'content/' + result

        overlay = self.match_maps()[:1]
        if long_map:
            overlay[0][0]['path'] = name('Community/Maps/Example', temporary=True)
        sound = name('Community/SoundPacks/TA/ENV')
        rows = ClientPreparationTest.cached_rows(self, (
            ('sound-packs/TA-ENV/pack.json', b'{"pack":"TA-ENV"}'),
            ('content/Community/SoundPacks/TA/ENV/short.uasset', b'good'),
            (sound, b'long')), SoundPackCache(self.workspace, 'test').file)
        model_rows, versions = self.asset_pack_rows(b'tank')
        model, _ = model_rows[0]
        model['path'] = name('Community/AssetPacks/TA/VEH', temporary=True)
        original = client_preparation.stage

        def stage_match(*args, **options):
            options.update(map_overlay=overlay, sound_packs=rows, asset_pack_models=(model_rows, versions),
                           path_limit=limit)
            return original(*args, **options)

        # A failed lock probe prevents the additive attempt. A digest error happens after its pack checks.
        with (patch.object(client_preparation, 'stage', stage_match),
              patch.object(client_preparation, 'open_menu_game', wraps=client_preparation.open_menu_game,
                           side_effect=ValueError('menu unavailable') if early else None),
              patch.object(client_preparation, '_patched_digest', wraps=client_preparation._patched_digest,
                           side_effect=None if early else OSError('menu stage failed'))):
            descriptor, = self.run_client('--menu-open')
        self.assertIn('menu unavailable' if early else 'menu stage failed', self.fallback_reason())
        record = consume(self.package, self.source, self.workspace, descriptor['path'], descriptor['sha256'],
                         stable=kept, additive=True)
        self.assertNotIn('stable_game', record)
        source = Path(record['run']) / 'game'
        self.assertLess(len(str(source)), len(str(kept.game)))
        session = RetailSession.__new__(RetailSession)
        session.game = kept.game
        with patch('os.link') as link:
            session.mount_match(source, record['game_outputs'])
        targets = [call.args[1] for call in link.call_args_list]
        self.assertIn(kept.game / 'Topaz/Content' / overlay[0][0]['path'].removeprefix('content/'), targets)
        fits = limit is None or units <= limit
        self.assertEqual([s['path'] for s in record.get('sound_packs', [])],
                         ['sound-packs/TA-ENV/pack.json'] if fits else [])
        self.assertEqual((source.parent / 'sound-packs/TA-ENV/pack.json').exists(), fits)
        self.assertEqual(record['asset_pack_models'], versions if fits else {})
        self.assertEqual(sum('SoundPacks' in p.parts for p in targets), 2 if fits else 0)
        self.assertEqual(sum('AssetPacks' in p.parts for p in targets), 1 if fits else 0)
        if not fits:
            for prefix in ('SOUND_PACK_NOT_STAGED', 'ASSET_PACK_MODEL_NOT_STAGED'):
                self.assertTrue(any(s.startswith(prefix) and f'|length={units}|' in s for s in self.output))

    def test_menu_retry_checks_pack_paths_at_the_kept_game(self):
        self.workspace = self.root / 'user-\U0001f680'
        self.workspace.mkdir()
        kept = self.menu_session()
        for units in (259, 260, 277, 278):
            with self.subTest(units=units):
                self.retry_menu(kept, units=units)

    def test_menu_retry_before_the_first_stage_keeps_the_real_limit(self):
        kept = self.menu_session()
        self.retry_menu(kept, units=260, early=True)
        self.retry_menu(kept, units=260, early=True, limit=None)

    def test_menu_retry_refuses_the_map_before_copying_to_the_short_folder(self):
        kept = self.menu_session()
        for early in (False, True):
            with self.subTest(early=early), self.assertRaisesRegex(ValueError, 'too long for Windows.*a.uasset'):
                self.retry_menu(kept, units=260, early=early, long_map=True)
        self.assertFalse(list(self.workspace.glob('client-*/game/**/a.uasset')))
        self.retry_menu(kept, units=259, early=True, long_map=True)

    def test_classic_and_unmounted_files_only_need_the_staging_folder_to_fit(self):
        kept = self.menu_session()
        # Both paths fit the separate game but would be too long under the kept game.
        for mounted, folder in ((False, 'Community/Maps'), (True, 'Maps')):
            with self.subTest(mounted=mounted):
                overlay = self.match_maps()[:1]
                name = folder + '/' + 'a' * 70 + '.uasset'
                overlay[0][0]['path'] = 'content/' + name
                limit = len(str(kept.game / 'Topaz/Content' / name).encode('utf-16-le')) // 2 - 1
                descriptor = self.stage(None, map_overlay=overlay, path_limit=limit,
                                        mount_game=kept.game if mounted else None)
                self.assertTrue((Path(descriptor['path']).parent / 'game/Topaz/Content' / name).is_file())

    def test_a_menu_stage_that_falls_back_after_announcing_its_session_reports_only_the_fallback_session(self):
        # #649: the menu stage announces the open menu's folder, then finds an open map at another revision.
        from client_preparation import logged_stage
        kept = self.menu_session()
        (kept.game / self.ARENA).parent.mkdir(parents=True)
        (kept.game / self.ARENA).write_bytes(b'another revision, open in the game')
        original_stage = client_preparation.stage

        def stage_with_this_match_map(*args, **kwargs):
            if kwargs.get('additive'):
                kwargs['map_overlay'] = self.match_maps()
            return original_stage(*args, **kwargs)

        with patch.object(client_preparation, 'stage', stage_with_this_match_map):
            descriptor, = self.run_client('--menu-open')
        run = Path(descriptor['path']).parent
        self.assertRegex(run.name, '^client-[0-9a-f]{12}$')
        announced = [line for line in self.output if line.startswith('Session: ')]
        self.assertEqual(announced, ['Session: ' + str(kept.lobby), 'Session: ' + str(run)])
        self.assertIn('different revision of an open map asset. Restart Starter before joining.', self.fallback_reason())
        # The Starter takes the session the run really used, and checks it against the descriptor.
        self.assertEqual(logged_stage(self.output), run)
        self.assertEqual((kept.game / self.ARENA).read_bytes(), b'another revision, open in the game')

    def test_prepare_only_with_between_matches_replaces_stale_community_file_without_fallback(self):
        # FIX(prepare-between-matches-stale) #672: when the menu is home between matches,
        # --prepare-only --between-matches --menu-open replaces stale community files in place.
        kept = self.menu_session()
        (kept.game / self.ARENA).parent.mkdir(parents=True)
        (kept.game / self.ARENA).write_bytes(b'another revision, from the finished match')
        original_stage = client_preparation.stage

        def stage_with_this_match_map(*args, **kwargs):
            if kwargs.get('additive'):
                kwargs['map_overlay'] = self.match_maps()
            return original_stage(*args, **kwargs)

        with patch.object(client_preparation, 'stage', stage_with_this_match_map):
            descriptor, = self.run_client('--between-matches', '--menu-open')
        self.assertEqual(Path(descriptor['path']).parent, kept.lobby)
        self.assertFalse(any('CLIENT_MENU_FALLBACK' in line for line in self.output))
        self.assertEqual((kept.game / self.ARENA).read_bytes(), b'arena')
        # Without --prepare-only, --between-matches never grants replace_stale to another process.
        self.assertFalse(client_entry.between_matches(
            None, SimpleNamespace(prepare_only=False, menu_open=True, between_matches=True)
        ))
        self.assertFalse(client_entry.between_matches(
            None, SimpleNamespace(prepare_only=True, menu_open=False, between_matches=True)
        ))

    def test_only_a_menu_fallback_withdraws_an_announced_session(self):
        from client_preparation import logged_stage
        self.assertEqual(logged_stage(['Session: a', 'CLIENT_MENU_FALLBACK|why', 'Session: b']), Path('b'))
        self.assertIsNone(logged_stage(['Session: a', 'CLIENT_MENU_FALLBACK|why']))
        with self.assertRaisesRegex(ValueError, 'more than one session'):
            logged_stage(['Session: a', 'Session: b'])
        with self.assertRaisesRegex(ValueError, 'more than one session'):
            logged_stage(['CLIENT_MENU_FALLBACK|why', 'Session: a', 'Session: b'])

    def test_the_menu_mode_with_no_menu_holding_the_game_also_prepares_a_folder_of_its_own(self):
        with lock_stable_game(self.package, self.source, self.workspace) as kept:
            self.stage(kept)
        descriptor, = self.run_client('--menu-open')
        self.assertIn('The in-game menu is not holding the game files.', self.fallback_reason())
        self.assertRegex(Path(descriptor['path']).parent.name, '^client-[0-9a-f]{12}$')

    def test_a_join_from_the_menu_uses_the_menus_game_and_any_other_join_takes_the_lock(self):
        from unittest.mock import Mock
        argv = ['--endpoint', '127.0.0.1:7777', '--prepared', 'prepared.json', '--prepared-sha256', 'a' * 64,
                '--expected-map', 'Stonehenge', '--expected-content-hash', 'a' * 64]
        cases = ((SimpleNamespace(artifacts=self.root, stable='the menu\'s game'), 'the menu\'s game', True),
                 (SimpleNamespace(artifacts=self.root, stable=None), 'locked', False),  # a menu in a folder of its own
                 (None, 'locked', False))
        for retail, used, menu_open in cases:
            with (self.subTest(retail=retail), patch.object(client_entry, 'ROOT', self.package),
                  patch.object(client_entry, 'installation_options', return_value=(str(self.source), self.workspace)),
                  patch.object(client_entry, 'discover_game', return_value=self.source),
                  patch.object(client_entry, 'prepare_or_join', return_value='joined') as join,
                  patch('client_preparation.open_menu_game', side_effect=AssertionError('no lock test in a join')),
                  patch('client_preparation.lock_stable_game', Mock(return_value=nullcontext('locked'))) as classic):
                self.assertEqual(client_entry.main(argv, retail_join=retail), 'joined')
                self.assertEqual(classic.call_count, 0 if menu_open else 1)
                self.assertEqual(join.call_args.args[4], used)
                self.assertIs(join.call_args.kwargs['menu_open'], menu_open)
        # The fixture game here too: this refusal comes after the game folder is looked up.
        with (patch.object(client_entry, 'installation_options', return_value=(str(self.source), self.workspace)),
              patch.object(client_entry, 'discover_game', return_value=self.source),
              self.assertRaisesRegex(ValueError, 'Only a preparation')):
            client_entry.main([*argv, '--menu-open'])

    def test_a_classic_start_cannot_take_the_game_while_the_menu_holds_it(self):
        self.menu_session()
        with self.assertRaisesRegex(ValueError, 'already preparing or running'):
            with lock_stable_game(self.package, self.source, self.workspace):
                self.fail('Two sessions held one game folder.')

    @unittest.skipUnless(os.name == 'nt', 'Uses the Windows rule that a running program cannot be written')
    def test_the_game_is_left_alone_while_one_is_still_running_from_it(self):
        import ctypes
        from ctypes import wintypes
        with lock_stable_game(self.package, self.source, self.workspace) as first:
            self.stage(first)
            leftover = first.game / 'left-by-the-session.txt'
            leftover.write_bytes(b'still in use')
        create = ctypes.WinDLL('kernel32', use_last_error=True).CreateFileW
        create.restype = wintypes.HANDLE
        create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                           wintypes.DWORD, wintypes.HANDLE)
        # Read access that denies writers, as the loader holds a running program's file.
        running = create(str(first.game / EXECUTABLE), 0x80000000, 1, None, 3, 0, None)
        self.assertNotEqual(running, wintypes.HANDLE(-1).value)
        try:
            with self.assertRaisesRegex(ValueError, 'still running from the last session'):
                with lock_stable_game(self.package, self.source, self.workspace):
                    self.fail('Staging went ahead under a running game.')
            self.assertTrue(leftover.is_file())
        finally:
            ctypes.WinDLL('kernel32').CloseHandle(wintypes.HANDLE(running))
        with lock_stable_game(self.package, self.source, self.workspace) as later:
            self.stage(later)
        self.assertFalse(leftover.exists())

    def test_games_left_by_earlier_menu_starts_are_removed_with_their_size_and_match_sessions_are_not(self):
        from client_preparation import remove_per_run_games
        left, match, other = (self.workspace / name for name in
                              ('client-0123456789ab', 'client-ba9876543210', 'client-notours'))
        for run in (left, match, other):
            (run / 'game/Topaz').mkdir(parents=True)
            (run / 'game/Topaz/big.pak').write_bytes(b'p' * 60_000_000)
            (run / 'prepared.json').write_text('{}')
        os.link(self.source / 'Topaz/Content/Paks/original.pak', left / 'game/Topaz/linked.pak')
        (match / 'session.json').write_text('{}')
        (self.workspace / 'client-00000000000a').mkdir()  # already reclaimed
        lines = []
        self.assertEqual(remove_per_run_games(self.workspace, lines.append), 1)
        self.assertFalse((left / 'game').exists())
        self.assertTrue((left / 'prepared.json').is_file())
        self.assertTrue((match / 'game/Topaz/big.pak').is_file())
        self.assertTrue((other / 'game/Topaz/big.pak').is_file())
        self.assertEqual((self.source / 'Topaz/Content/Paks/original.pak').read_bytes(), b'original-pak')
        self.assertEqual(lines, [
            f'Removed an old menu game folder: {left / "game"} (0.1 GB of files, 0.1 GB freed; '
            'the rest is shared with other folders).',
            'Removed 1 old menu game folder(s) in all; 0.1 GB freed.'])
        self.assertEqual(remove_per_run_games(self.workspace, lines.append), 0)

    def test_a_folder_that_cannot_be_removed_is_reported_and_the_start_goes_on(self):
        from client_preparation import remove_per_run_games
        for name in ('client-0123456789ab', 'client-ba9876543210'):
            (self.workspace / name / 'game').mkdir(parents=True)
        lines = []
        with patch('client_preparation.remove_staged_game', side_effect=PermissionError('in use')) as remove:
            self.assertEqual(remove_per_run_games(self.workspace, lines.append), 0)
        self.assertEqual(remove.call_count, 1)
        self.assertEqual(lines, ['CLIENT_STORAGE_CLEANUP_DEFERRED|in use'])

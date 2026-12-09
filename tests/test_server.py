import asyncio
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
import wave
from unittest.mock import patch

import numpy as np
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

def load_viewer():
    spec = importlib.util.spec_from_file_location('viewer', Path(__file__).parents[1] / 'server.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


viewer = load_viewer()
STEM = 'input-' + 'a' * 32
# What the gateway Webapp's GET /api/auth/me answers with and without a signed-in session.
SESSION = {'user_id': 'hermes', 'email': '', 'display_name': 'hermes', 'org_id': '', 'provider': 'basic',
           'expires_at': 1800000000}
UNAUTHENTICATED = {'error': 'unauthenticated', 'detail': 'Unauthorized', 'reason': 'no_cookie', 'login_url': '/login'}


def fixture(root):
    start = 1800000000000
    events = [{'event': 'recording_started', 'unix_ms': start, 'rate': 16000,
               'output_rate': 24000, 'vad': 'synthetic', 'device_name': 'Synthetic test microphone', 'session_id': 'synthetic'}]
    for direction, rate, suffix in [('input', 16000, '.wav'), ('output', 24000, '-output.wav')]:
        t = np.arange(rate * 6) / rate
        signal = (.22 * np.sin(2*np.pi*(330 if direction == 'input' else 660)*t) * (np.sin(t*5)**2) * 32767).astype('<i2')
        with wave.open(str(root / (STEM + suffix)), 'wb') as wav:
            wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(rate);wav.writeframes(signal.tobytes())
        for i in range(60):
            events.append({'event': 'audio', 'direction': direction, 'received_unix_ms': start+(i+1)*100,
                           'offset_samples': i*rate//10, 'samples': rate//10})
    def frame(t, **f):
        events.append({'event': 'diagnostic' if f['type'] in ('transcript', 'turn_started', 'turn_finished', 'playback_ended') else 'server',
                       'received_unix_ms': start+t, 'frame': {'turn_id': 'test-turn', **f}})
    events.append({'event':'diagnostic','unix_ms':start+1200,'frame':{'type':'capture_started','capture_id':'capture','wake':False}})
    frame(2500, type='turn_started', capture_id='capture', source='speech')
    frame(2500, type='transcript', role='user', text='How does the microphone sound?')
    frame(3000, type='speaking')
    frame(3100, type='transcript', role='assistant', text='Here is a synthetic reply for checking the viewer.')
    frame(6000, type='turn_done')
    frame(6001, type='turn_finished', outcome='completed', next_action='standby', playback_pending=True)
    frame(6200, type='playback_ended', reason='reported')
    events.append({'event':'recording_ended','unix_ms':start+6201,'reason':'standby'})
    events.sort(key=viewer.stamp)
    (root / (STEM + '.jsonl')).write_text(''.join(json.dumps(e)+'\n' for e in events))
    return start


class AudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.start = fixture(self.root)
        self.root_patch = patch.object(viewer, 'ROOT', self.root)
        self.root_patch.start()

    def tearDown(self):
        self.root_patch.stop();self.tmp.cleanup()

    def test_clip_alignment_and_levels(self):
        samples, rate, _ = viewer.clip(STEM, 'input', self.start+1000, self.start+2000)
        self.assertEqual(len(samples), rate)
        expected, _ = viewer.pcm_read(self.root/(STEM+'.wav'),rate,rate*2)
        np.testing.assert_array_equal(samples, expected)
        result = viewer.analyze(samples, rate)
        self.assertEqual(result['duration'], 1)
        self.assertEqual(len(result['levels']), 100)
        self.assertGreater(result['peak_db'], result['rms_db'])
        self.assertTrue(result['spectrum'])

    def test_active_wav_with_stale_header(self):
        path=self.root/(STEM+'.wav')
        with path.open('r+b') as f:
            f.seek(40);f.write((320).to_bytes(4,'little'))
        samples, rate = viewer.pcm_read(path, 16000, 32000)
        self.assertEqual(len(samples), rate)

    def test_conversation_and_partial_jsonl(self):
        with (self.root/(STEM+'.jsonl')).open('a') as f:f.write('{"unfinished"')
        result=viewer.describe(STEM, viewer.timeline(STEM))
        self.assertEqual(len(result['turns']),1)
        self.assertEqual(result['turns'][0]['user'],'How does the microphone sound?')
        self.assertIn('synthetic reply',result['turns'][0]['assistant'])

    def test_path_traversal_and_symlink_rejected(self):
        with self.assertRaises(web.HTTPNotFound):viewer.recording_path('../secrets','')
        (self.root/('input-'+'b'*32+'.jsonl')).symlink_to(self.root/(STEM+'.jsonl'))
        with self.assertRaises(web.HTTPNotFound):viewer.timeline('input-'+'b'*32)

    def test_burst_reply_preserves_first_sample_and_microphone_tail(self):
        samples = np.arange(92736).astype('<i2')
        with wave.open(str(self.root/(STEM+'-output.wav')), 'wb') as wav:
            wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(24000);wav.writeframes(samples.tobytes())
        events = [e for e in viewer.timeline(STEM) if e.get('event') == 'recording_started' or e.get('direction') == 'input']
        offset = 0
        for time, count in [(3000,16384),(3001,16384),(3001,16384),(3549,16384),(4231,16384),(4914,10816)]:
            events.append({'event':'audio','direction':'output','received_unix_ms':self.start+time,
                           'offset_samples':offset,'samples':count})
            offset += count
        for direction,time,frame in [
            ('server',500,{'type':'wake_grant','claim_id':'wake-2','wake_word':'Hey Arya'}),
            ('diagnostic',1500,{'type':'turn_started','turn_id':'count','capture_id':None,'source':'speech'}),
            ('diagnostic',1500,{'type':'transcript','turn_id':'count','role':'user','text':'count',
                                      'activation':{'kind':'wake','claim_id':'wake-2'}}),
            ('server',3000,{'type':'speaking','turn_id':'count'}),
            ('server',4930,{'type':'turn_done','turn_id':'count'}),
            ('diagnostic',4931,{'type':'turn_finished','turn_id':'count','outcome':'completed','next_action':'listen','playback_pending':True}),
            ('diagnostic',7788,{'type':'playback_ended','turn_id':'count','reason':'reported'})]:
            events.append({'event':direction,'received_unix_ms':self.start+time,'frame':frame})
        events.sort(key=viewer.stamp)
        (self.root/(STEM+'.jsonl')).write_text(''.join(json.dumps(e)+'\n' for e in events))
        reply,_,_=viewer.clip(STEM,'output',self.start+2750,self.start+4930)
        np.testing.assert_array_equal(reply,samples)
        turn=viewer.describe(STEM,events)['turns'][0]
        self.assertEqual(turn['playback_end'],self.start+7788)
        self.assertEqual(turn['activation']['claim_id'],'wake-2')
        self.assertEqual(turn['user_end'],self.start+1500)

    def test_diagnostic_transcripts_do_not_duplicate_wire_transcripts(self):
        events=[e for e in viewer.timeline(STEM) if e.get('frame',{}).get('type')!='transcript']
        events.append({'event':'server','unix_ms':self.start+3000,'frame':{'type':'transcript','turn_id':'test-turn','role':'assistant','text':'wire copy'}})
        for role,text in [('user','The request'),('assistant','One two three four five')]:
            events.append({'event':'diagnostic','received_unix_ms':self.start+4000,
                           'frame':{'type':'transcript','turn_id':'test-turn','role':role,'text':text}})
        turn=viewer.describe(STEM,events)['turns'][0]
        self.assertEqual(turn['user'],'The request')
        self.assertEqual(turn['assistant'],'One two three four five')

    def test_zero_turn_capture_shows_activation_vad_and_stt_skip(self):
        events = [e for e in viewer.timeline(STEM) if e.get('event') == 'recording_started' or e.get('event') == 'audio']
        events += [
            {'event':'client','received_unix_ms':self.start+100,'frame':{'type':'wake','claim_id':'wake-1','wake_word':'test'}},
            {'event':'server','received_unix_ms':self.start+200,'frame':{'type':'wake_grant','claim_id':'wake-1','wake_word':'test'}},
            {'event':'diagnostic','received_unix_ms':self.start+300,'frame':{'type':'vad','probability':.9,'speech_ms':210,'accepted':False,'reason':'speech_too_short'}},
            {'event':'diagnostic','received_unix_ms':self.start+400,'frame':{'type':'stt_skipped','reason':'capture_abandoned'}},
            {'event':'recording_stopped','received_unix_ms':self.start+500,'reason':'queue_full'},
        ]
        (self.root/(STEM+'.jsonl')).write_text(''.join(json.dumps(e)+'\n' for e in events))
        result=viewer.inspect_recording(STEM)
        self.assertEqual(result['turns'],[])
        self.assertEqual(len(result['activations']),1)
        self.assertEqual(result['vad']['max_speech_ms'],210)
        self.assertIn('stt skipped',[a['stage'] for a in result['activity']])
        self.assertTrue(result['incomplete'])

    def test_missing_wav_is_empty_audio(self):
        (self.root / (STEM + '-output.wav')).unlink()
        samples, rate, _ = viewer.clip(STEM, 'output', self.start, self.start + 7000)
        self.assertEqual(len(samples), 0)
        self.assertEqual(rate, 24000)

    def test_spec_examples_decode_without_legacy_inference(self):
        # Synthetic examples from hermes-converse/specs/recordings.md.
        fixtures = Path(__file__).parent / 'fixtures'
        conversation, failed = [[json.loads(line) for line in (fixtures / name).read_text().splitlines()]
                                for name in ('conversation.jsonl', 'denied-wake.jsonl')]
        result = viewer.describe(STEM, conversation)
        self.assertEqual([t['id'] for t in result['turns']], ['t1', 't2'])
        self.assertTrue(result['turns'][0]['interrupted'])
        self.assertLess(result['turns'][1]['start'], result['turns'][0]['end'])
        self.assertEqual(result['turns'][1]['playback_end'], 1800000001950)
        self.assertEqual(result['completion_reason'], 'standby')
        result = viewer.describe(STEM, failed)
        self.assertEqual(result['turns'], [])
        self.assertEqual(result['completion_reason'], 'wake_denied')


    def missed_wake_events(self):
        events = [{'event':'recording_started','unix_ms':self.start,'reason':'wake','session_id':'synthetic',
                   'device_name':'Synthetic','vad':'silero','rate':16000,'output_rate':24000},
                  {'event':'client','received_unix_ms':self.start+1200,'frame':{'type':'heard','wake_word':'test'}}]
        # Two seconds of loud blocks that the detector calls unvoiced, written in late batches.
        for i in range(60):
            events.append({'event':'diagnostic','unix_ms':self.start+9000,'frame':{
                'type':'vad','processed_unix_ms':self.start+2000+i*32,'phase':'generation','accepted':False,
                'probability':.001,'rms':900 if i % 4 else 100,'gain':2,'threshold':300,'reason':'not_voiced',
                'speech_ms':0,'min_speech_ms':250,'speech_threshold':.5}})
        events.append({'event':'recording_ended','unix_ms':self.start+11000,'reason':'wake_timeout'})
        return events

    def write(self, events):
        (self.root/(STEM+'.jsonl')).write_text(''.join(json.dumps(e)+'\n' for e in events))

    def test_wake_without_capture_is_a_missed_request(self):
        self.write(self.missed_wake_events())
        listed=viewer.list_recordings()[0]['outcome']
        self.assertTrue(listed['missed_request'])
        self.assertEqual((listed['start_reason'],listed['end_reason'],listed['captures']),('wake','wake_timeout',0))
        timeline=viewer.inspect_recording(STEM)['vad_timeline']
        self.assertEqual(len(timeline['blocks']),60)
        self.assertEqual(timeline['blocks'][0][0],2.0)  # Placed at processing time, not the batch write.
        self.assertEqual(timeline['loud_unvoiced'],[[2.032,3.92]])
        self.assertEqual([m['label'] for m in timeline['markers']],['heard','ended wake_timeout'])

    def test_voiced_or_playback_blocks_are_not_loud_unvoiced(self):
        events=self.missed_wake_events()
        for e in events:
            f=e.get('frame',{})
            if f.get('type')=='vad' and f['processed_unix_ms']>=self.start+3000:
                f['probability']=.9
            elif f.get('type')=='vad':
                f['phase']='playback'
        self.write(events)
        self.assertEqual(viewer.inspect_recording(STEM)['vad_timeline']['loud_unvoiced'],[])

    def test_captured_denied_and_stopped_wakes_are_not_missed(self):
        # A wake word heard after the capture started is still a captured request.
        events=self.missed_wake_events()
        events.insert(1,{'event':'diagnostic','received_unix_ms':self.start+900,'frame':{'type':'capture_started','capture_id':'c','wake':False}})
        events.insert(2,{'event':'diagnostic','received_unix_ms':self.start+3000,'frame':{'type':'endpoint','capture_id':'c','reason':'threshold','wake':False,'pause_ms':900,'speech_ms':1300}})
        events.insert(3,{'event':'diagnostic','received_unix_ms':self.start+3500,'frame':{'type':'stt_completed','capture_id':'c','text':'Turn on the lamp.','text_chars':17}})
        result=viewer.describe(STEM,events)['outcome']
        self.assertFalse(result['missed_request'])
        self.assertEqual(result['endpoints'],[{'reason':'threshold','speech_ms':1300}])
        self.assertEqual(result['transcript'],'Turn on the lamp.')
        denied=[json.loads(line) for line in (Path(__file__).parent/'fixtures'/'denied-wake.jsonl').read_text().splitlines()]
        self.assertFalse(viewer.describe(STEM,denied)['outcome']['missed_request'])
        stopped=self.missed_wake_events()
        stopped.insert(-1,{'event':'recording_stopped','unix_ms':self.start+5000,'reason':'queue_full'})
        self.assertFalse(viewer.describe(STEM,stopped)['outcome']['missed_request'])
        active=self.missed_wake_events()[:-1]
        self.assertFalse(viewer.describe(STEM,active)['outcome']['missed_request'])
        conversation=[json.loads(line) for line in (Path(__file__).parent/'fixtures'/'conversation.jsonl').read_text().splitlines()]
        result=viewer.describe(STEM,conversation)['outcome']
        self.assertFalse(result['missed_request'])
        self.assertEqual(result['captures'],2)
        self.assertEqual(result['transcript'],'Tell me a story')


def uncached_listing():
    """The listing before summaries were cached: every JSONL parsed on every call."""
    results = []
    for p in viewer.ROOT.glob('input-*.jsonl'):
        if not viewer.ID.fullmatch(p.stem) or p.is_symlink():
            continue
        try:
            item = viewer.describe(p.stem, viewer.timeline(p.stem))
            item['turn_count'] = len(item.pop('turns'))
            results.append(item)
        except (OSError, KeyError, StopIteration, web.HTTPException):
            continue
    return sorted(results, key=lambda x: x['start'], reverse=True)


def synthetic_set(root, n, ended=True):
    stem = f'input-{n:032x}'
    start = 1800000000000 + n * 60000
    events = [{'event': 'recording_started', 'unix_ms': start, 'rate': 16000, 'output_rate': 24000,
               'vad': 'synthetic', 'device_name': f'Synthetic device {n % 3}', 'session_id': f'synthetic-{n}',
               'reason': 'wake'},
              {'event': 'diagnostic', 'unix_ms': start + 500,
               'frame': {'type': 'capture_started', 'capture_id': f'c{n}', 'wake': True}},
              {'event': 'diagnostic', 'unix_ms': start + 1500,
               'frame': {'type': 'turn_started', 'turn_id': f't{n}', 'capture_id': f'c{n}', 'source': 'speech'}},
              {'event': 'diagnostic', 'unix_ms': start + 1600,
               'frame': {'type': 'stt_completed', 'text': f'synthetic request {n}'}}]
    if ended:
        events.append({'event': 'recording_ended', 'unix_ms': start + 3000, 'reason': 'standby'})
    (root / (stem + '.jsonl')).write_text(''.join(json.dumps(e) + '\n' for e in events))
    return stem


class ListingCacheTests(unittest.TestCase):
    COUNT = 1000

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.stems = [synthetic_set(self.root, n, ended=n % 10 != 0) for n in range(self.COUNT)]
        (self.root / 'input-not-a-recording.jsonl').write_text('{}\n')
        (self.root / f'input-{"f" * 32}.jsonl').write_text('{"event": "audio"}\n')  # Unparseable: no start.
        self.root_patch = patch.object(viewer, 'ROOT', self.root)
        self.root_patch.start()
        viewer._summaries.clear()
        self.parse = patch.object(viewer, 'timeline', wraps=viewer.timeline)
        self.parsed = self.parse.start()

    def tearDown(self):
        self.parse.stop();self.root_patch.stop();self.tmp.cleanup();viewer._summaries.clear()

    def parsed_stems(self):
        stems = [c.args[0] for c in self.parsed.call_args_list]
        self.parsed.reset_mock()
        return stems

    def test_unchanged_sets_are_not_parsed_again(self):
        first = viewer.list_recordings()
        self.assertEqual(len(first), self.COUNT)
        self.assertEqual(len(self.parsed_stems()), self.COUNT + 1)
        second = viewer.list_recordings()
        self.assertEqual(self.parsed_stems(), [])
        self.assertEqual(second, first)
        self.assertEqual(second, uncached_listing())

    def test_changed_set_is_parsed_again(self):
        viewer.list_recordings();self.parsed_stems()
        active = self.stems[10]
        with (self.root / (active + '.jsonl')).open('a') as f:
            f.write(json.dumps({'event': 'recording_ended', 'unix_ms': 1800000000000 + 10 * 60000 + 9000,
                                'reason': 'standby'}) + '\n')
        touched = self.root / (self.stems[11] + '.jsonl')
        os.utime(touched, ns=(touched.stat().st_atime_ns, touched.stat().st_mtime_ns + 1000))
        listing = viewer.list_recordings()
        self.assertEqual(sorted(self.parsed_stems()), sorted([active, self.stems[11]]))
        entry = next(item for item in listing if item['id'] == active)
        self.assertFalse(entry['active'])
        self.assertEqual(entry['completion_reason'], 'standby')
        self.assertEqual(listing, uncached_listing())

    def test_replaced_set_is_parsed_again(self):
        viewer.list_recordings();self.parsed_stems()
        path = self.root / (self.stems[5] + '.jsonl')
        replacement = self.root / 'replacement.tmp'
        replacement.write_text(path.read_text().replace('synthetic request 5', 'synthetic request X'))
        os.utime(replacement, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns))
        os.replace(replacement, path)
        listing = viewer.list_recordings()
        self.assertEqual(self.parsed_stems(), [self.stems[5]])
        self.assertEqual(listing, uncached_listing())

    def test_deleted_and_expired_sets_are_dropped(self):
        viewer.list_recordings()
        viewer.delete_recording(self.stems[3])
        (self.root / (self.stems[4] + '.jsonl')).unlink()
        self.parsed_stems()
        listing = viewer.list_recordings()
        self.assertEqual(self.parsed_stems(), [])
        ids = {item['id'] for item in listing}
        self.assertNotIn(self.stems[3], ids)
        self.assertNotIn(self.stems[4], ids)
        self.assertEqual(len(listing), self.COUNT - 2)
        self.assertTrue((self.root / 'deleted' / (self.stems[3] + '.jsonl')).exists())
        self.assertNotIn(self.root / (self.stems[3] + '.jsonl'), viewer._summaries)
        self.assertNotIn(self.root / (self.stems[4] + '.jsonl'), viewer._summaries)
        self.assertEqual(listing, uncached_listing())

    def test_new_set_and_symlink(self):
        viewer.list_recordings();self.parsed_stems()
        added = synthetic_set(self.root, self.COUNT)
        link = self.root / f'input-{"e" * 32}.jsonl'
        link.symlink_to(self.root / (self.stems[0] + '.jsonl'))
        listing = viewer.list_recordings()
        self.assertEqual(self.parsed_stems(), [added])
        self.assertEqual(listing[0]['id'], added)
        self.assertNotIn(link.stem, {item['id'] for item in listing})
        self.assertEqual(listing, uncached_listing())

    def test_unreadable_set_is_not_cached(self):
        path = self.root / (self.stems[7] + '.jsonl')
        real = self.parsed._mock_wraps
        def unreadable(stem):
            if stem == self.stems[7]:
                raise PermissionError(stem)
            return real(stem)
        self.parsed.side_effect = unreadable
        self.assertNotIn(self.stems[7], {item['id'] for item in viewer.list_recordings()})
        self.assertNotIn(path, viewer._summaries)
        self.parsed.side_effect = None
        self.assertIn(self.stems[7], {item['id'] for item in viewer.list_recordings()})

    def test_returned_entries_do_not_alias_the_cache(self):
        viewer.list_recordings()[0]['device'] = 'changed by a caller'
        self.assertEqual(viewer.list_recordings(), uncached_listing())


class AuthTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # A stand-in for the gateway Webapp's GET /api/auth/me. `self.me` is what it answers:
        # a (status, body) pair, or a coroutine function for the odd cases.
        self.me=(401,UNAUTHENTICATED);self.seen=[]
        async def me(request):
            self.seen.append(request)
            if callable(self.me):return await self.me(request)
            return web.json_response(self.me[1],status=self.me[0])
        app=web.Application();app.router.add_get('/api/auth/me',me)
        self.webapp=TestServer(app);await self.webapp.start_server()
        self.patches=[patch.object(viewer,'WEBAPP',str(self.webapp.make_url('')).rstrip('/')),
                      patch.object(viewer,'AUTH_TIMEOUT',.3)]
        for p in self.patches:p.start()
        self.client=TestClient(TestServer(viewer.create_app()));await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close();await self.webapp.close()
        for p in self.patches:p.stop()

    def data_requests(self):
        ajax={'X-Requested-With':'XMLHttpRequest'}
        return [('GET','/api/recordings',{}),('GET',f'/api/recordings/{STEM}',{}),
                ('GET',f'/api/recordings/{STEM}/events',{}),
                ('GET',f'/api/recordings/{STEM}/audio?start=0&end=1000',{}),
                ('GET',f'/api/recordings/{STEM}/audio?start=0&end=1000&view=analysis',{}),
                ('DELETE',f'/api/recordings/{STEM}',{'headers':ajax}),
                ('POST','/api/recordings/delete',{'headers':ajax,'json':{'ids':[STEM]}}),
                ('GET','/api/unknown',{})]

    async def assert_no_handler_runs(self,expected):
        with tempfile.TemporaryDirectory() as folder, patch.object(viewer,'ROOT',Path(folder)), \
                patch.object(viewer,'timeline',wraps=viewer.timeline) as read, \
                patch.object(viewer,'list_recordings',wraps=viewer.list_recordings) as listed, \
                patch.object(viewer,'delete_recording',wraps=viewer.delete_recording) as deleted:
            fixture(Path(folder))
            before={p.name for p in Path(folder).iterdir()}
            for method,path,options in self.data_requests():
                response=await self.client.request(method,path,**options)
                self.assertEqual(response.status,expected,f'{method} {path}')
                self.assertNotIn(b'ynthetic',await response.read())
            self.assertEqual((read.call_count,listed.call_count,deleted.call_count),(0,0,0))
            self.assertEqual({p.name for p in Path(folder).iterdir()},before)

    async def test_every_data_route_requires_webapp_session(self):
        await self.assert_no_handler_runs(401)
        self.assertEqual(len(self.seen),len(self.data_requests()))

    async def test_session_allows_and_unauthenticated_denies(self):
        self.me=(200,SESSION)
        response=await self.client.get('/api/recordings',headers={'Cookie':'hermes_session_at=test'})
        self.assertEqual(response.status,200)
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        self.me=(401,UNAUTHENTICATED)
        response=await self.client.get('/api/recordings',headers={'Cookie':'hermes_session_at=garbage'})
        self.assertEqual(response.status,401)
        self.assertEqual(await response.text(),'Sign in to the Hermes Webapp')

    async def test_cookie_is_forwarded_verbatim_and_nothing_else(self):
        self.me=(200,SESSION)
        cookie='__Secure-hermes_session_at_ab12=a.b-c_d; hermes_webapp_signin_ab12=ef; other="1 2"'
        response=await self.client.get('/api/recordings?next=/elsewhere',headers={
            'Cookie':cookie,'Authorization':'Bearer browser-token','X-Hermes-Session-Token':'browser-token',
            'X-Forwarded-For':'203.0.113.9','X-Forwarded-Proto':'https','X-Forwarded-Prefix':'/voice-debugger',
            'X-Forwarded-Host':'other.example','Origin':'https://other.example'})
        self.assertEqual(response.status,200)
        request=self.seen[-1]
        self.assertEqual((request.method,request.path_qs),('GET','/api/auth/me'))
        self.assertEqual(request.headers.getall('Cookie'),[cookie])
        self.assertEqual(request.headers['Host'],f'127.0.0.1:{self.webapp.port}')
        for name in ('Authorization','X-Hermes-Session-Token','Origin'):
            self.assertNotIn(name,request.headers)
        self.assertFalse([name for name in request.headers if name.lower().startswith('x-forwarded')])
        # Cookies the Webapp sets on its answer (a refreshed session) never reach the browser.
        async def refreshed(request):
            response=web.json_response(SESSION);response.set_cookie('hermes_session_at','rotated');return response
        self.me=refreshed
        response=await self.client.get('/api/recordings',headers={'Cookie':cookie})
        self.assertEqual(response.status,200)
        self.assertNotIn('Set-Cookie',response.headers)

    async def test_only_an_answer_that_renewed_the_session_is_reused(self):
        # A session the Webapp accepts as it stands is asked about on every request.
        self.me=(200,SESSION);live={'Cookie':'hermes_session_at=live'}
        for _ in range(3):self.assertEqual((await self.client.get('/api/recordings',headers=live)).status,200)
        self.assertEqual(len(self.seen),3)
        # Signing out there takes effect on the next request here.
        self.me=(401,UNAUTHENTICATED)
        self.assertEqual((await self.client.get('/api/recordings',headers=live)).status,401)
        # An expired access token makes the Webapp renew (one audit record each time) and set
        # cookies the browser never gets: that answer stands for AUTH_REUSE seconds.
        async def renewed(request):
            response=web.json_response(SESSION);response.set_cookie('hermes_session_at','rotated');return response
        self.me=renewed;stale={'Cookie':'hermes_session_rt=stale'};self.seen.clear()
        clock=[1000.0]
        with patch.object(viewer,'monotonic',lambda:clock[0]):
            for _ in range(5):
                response=await self.client.get('/api/recordings',headers=stale)
                self.assertEqual(response.status,200);self.assertNotIn('Set-Cookie',response.headers)
            self.assertEqual(len(self.seen),1)
            # Other cookies are another browser: never served from this one's answer.
            self.me=(401,UNAUTHENTICATED)
            for cookie in ('hermes_session_rt=other','hermes_session_rt=stale; x=1',''):
                self.assertEqual((await self.client.get('/api/recordings',headers={'Cookie':cookie})).status,401)
            self.assertEqual((await self.client.get('/api/recordings')).status,401)
            self.assertEqual((await self.client.get('/api/recordings',headers=stale)).status,200)
            # After the window the Webapp is asked again, and its 401 and 503 are never reused.
            clock[0]+=viewer.AUTH_REUSE
            self.assertEqual((await self.client.get('/api/recordings',headers=stale)).status,401)
            self.me=(500,{});self.assertEqual((await self.client.get('/api/recordings',headers=stale)).status,503)
            self.me=(200,SESSION);self.assertEqual((await self.client.get('/api/recordings',headers=stale)).status,200)
            self.me=(401,UNAUTHENTICATED)
            self.assertEqual((await self.client.get('/api/recordings',headers=stale)).status,401)
            # An answer that sets cookies but is not a session is not reused either.
            async def cleared(request):
                response=web.json_response(UNAUTHENTICATED,status=401);response.del_cookie('hermes_session_at');return response
            async def odd(request):
                response=web.json_response({});response.set_cookie('hermes_session_at','x');return response
            for answer,status in ((cleared,401),(odd,503)):
                self.me=answer;self.assertEqual((await self.client.get('/api/recordings',headers=stale)).status,status)
            self.assertEqual(self.client.app['renewed'],{})
            # The table is bounded.
            self.me=renewed
            for n in range(300):await self.client.get('/api/recordings',headers={'Cookie':f'n={n}'})
            self.assertEqual(len(self.client.app['renewed']),256)
            clock[0]+=viewer.AUTH_REUSE
            await self.client.get('/api/recordings',headers=stale)
            self.assertEqual(len(self.client.app['renewed']),1)

    async def test_no_cookie_is_not_a_session(self):
        # The viewer never decides by itself: without a cookie the Webapp still answers.
        response=await self.client.get('/api/recordings')
        self.assertEqual(response.status,401)
        self.assertEqual(self.seen[-1].headers.get('Cookie',''),'')

    async def test_anything_but_a_session_or_401_fails_closed(self):
        async def text(request):return web.Response(text='<html>ok</html>',content_type='text/html')
        async def invalid(request):return web.Response(text='{"user_id":',content_type='application/json')
        async def redirect(request):raise web.HTTPFound('/login')
        async def slow(request):
            await asyncio.sleep(2);return web.json_response(SESSION)
        answers=[(500,{'detail':'Internal Server Error'}),(503,{'detail':"Auth provider 'basic' unreachable"}),
                 (403,{'detail':'Forbidden'}),(400,{'detail':'Invalid Host header.'}),(404,{'detail':'Not Found'}),
                 (200,[SESSION]),(200,None),(200,{}),(200,{'user_id':''}),(200,{'error':'unauthenticated'}),
                 (201,SESSION),text,invalid,redirect,slow]
        for answer in answers:
            self.me=answer
            response=await self.client.get('/api/recordings',headers={'Cookie':'hermes_session_at=test'})
            self.assertEqual(response.status,503,answer)
        self.me=slow
        await self.assert_no_handler_runs(503)

    async def test_unreachable_webapp_fails_closed(self):
        await self.webapp.close()
        await self.assert_no_handler_runs(503)

    async def test_page_has_no_password_form_and_links_to_the_webapp(self):
        for path,mount in [('/ui','/ui/'),('','/'),('/hermes/app','/hermes/app/')]:
            with patch.object(viewer,'WEBAPP_PATH',path):
                response=await self.client.get('/')
                page=await response.text()
            self.assertEqual(response.status,200)
            self.assertIn(f'<a id="sign-in" data-webapp-path="{path}" href="{mount}" target="_blank" rel="noopener">Sign in</a>',page)
            self.assertNotIn('__WEBAPP_PATH__',page)
            self.assertNotIn('<form id="login',page)
            self.assertNotIn('type="password"',page)
            self.assertIn("script-src 'self'",response.headers['Content-Security-Policy'])
            self.assertNotIn('unsafe-inline',response.headers['Content-Security-Policy'])
        script=(viewer.STATIC/'app.js').read_text().lower()
        for gone in ('password','webui','/api/auth/login'):
            self.assertNotIn(gone,script)
        self.assertEqual(self.seen,[])  # Pages are served without asking the Webapp.

    def test_webapp_settings(self):
        for path in ('ui','//other.example','https://other.example','/ui?x','/ui#x','/ui/../x'):
            with patch.dict(os.environ,{'WEBAPP_PATH':path}), self.assertRaises(ValueError,msg=path):
                load_viewer()
        # The old WebUI settings are gone: they are neither read nor a fallback.
        old={'WEBUI_URL':'http://127.0.0.1:8787','WEBUI_PATH':'/old'}
        with patch.dict(os.environ,{**old,'WEBAPP_URL':'http://127.0.0.1:9000/','WEBAPP_PATH':'/'}):
            module=load_viewer()
        self.assertEqual((module.WEBAPP,module.WEBAPP_PATH),('http://127.0.0.1:9000',''))
        with patch.dict(os.environ,old):
            for name in ('WEBAPP_URL','WEBAPP_PATH'):os.environ.pop(name,None)
            module=load_viewer()
        self.assertEqual((module.WEBAPP,module.WEBAPP_PATH),('http://127.0.0.1:9119','/ui'))
        self.assertFalse(hasattr(module,'WEBUI') or hasattr(module,'WEBUI_PATH'))

    async def test_authenticated_clip_and_analysis(self):
        self.me=(200,SESSION)
        with tempfile.TemporaryDirectory() as folder, patch.object(viewer,'ROOT',Path(folder)):
            start=fixture(Path(folder))
            url=f'/api/recordings/{STEM}/audio?direction=input&start={start+1000}&end={start+2000}'
            response=await self.client.get(url)
            self.assertEqual(response.status,200)
            with wave.open(io.BytesIO(await response.read())) as wav:
                self.assertEqual(wav.getnframes(),16000)
            response=await self.client.get(url,headers={'Range':'bytes=100-199'})
            self.assertEqual(response.status,206)
            self.assertEqual(len(await response.read()),100)
            self.assertEqual(response.headers['Content-Range'],'bytes 100-199/32044')
            response=await self.client.get(url,headers={'Range':'bytes=999999-'})
            self.assertEqual(response.status,416)
            response=await self.client.get(url+'&view=analysis')
            analysis=await response.json()
            self.assertEqual((analysis['duration'],analysis['window']),(1,1))
            # A device that sent nothing for part of the window (half duplex,
            # while it speaks): the window is reported so the viewer can say so.
            wide=url.replace(f'end={start+2000}',f'end={start+60000}')
            analysis=await (await self.client.get(wide+'&view=analysis')).json()
            self.assertEqual(analysis['window'],59)
            self.assertLess(analysis['duration'],analysis['window'])
            response=await self.client.get(url.replace('direction=input','direction=bad'))
            self.assertEqual(response.status,400)

    async def test_delete_requires_login_and_same_origin_request_header(self):
        url=f'/api/recordings/{STEM}'
        with tempfile.TemporaryDirectory() as folder, patch.object(viewer,'ROOT',Path(folder)):
            fixture(Path(folder))
            response=await self.client.delete(url,headers={'X-Requested-With':'XMLHttpRequest'})
            self.assertEqual(response.status,401)
            self.me=(200,SESSION)
            response=await self.client.delete(url)
            self.assertEqual(response.status,403)
            self.assertEqual(len(list(Path(folder).iterdir())),3)
            other=Path(folder)/'input-unrelated.wav'
            other.write_bytes(b'keep')
            response=await self.client.delete(url,headers={'X-Requested-With':'XMLHttpRequest'})
            self.assertEqual(response.status,200)
            self.assertEqual({p.name for p in Path(folder).iterdir()},{other.name,'deleted'})
            self.assertEqual(len(list((Path(folder)/'deleted').iterdir())),3)
            response=await self.client.delete(url,headers={'X-Requested-With':'XMLHttpRequest'})
            self.assertEqual(response.status,200)

    async def test_delete_moves_symlink_without_following_it(self):
        self.me=(200,SESSION)
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as outside, patch.object(viewer,'ROOT',Path(folder)):
            fixture(Path(folder))
            external=Path(outside)/'private.txt'
            external.write_text('keep')
            path=Path(folder)/(STEM+'.wav')
            path.unlink();path.symlink_to(external)
            response=await self.client.delete(f'/api/recordings/{STEM}',headers={'X-Requested-With':'XMLHttpRequest'})
            self.assertEqual(response.status,200)
            self.assertEqual(external.read_text(),'keep')
            self.assertEqual({p.name for p in Path(folder).iterdir()},{'deleted'})
            self.assertTrue((Path(folder)/'deleted'/(STEM+'.wav')).is_symlink())
            response=await self.client.delete('/api/recordings/not-a-recording',headers={'X-Requested-With':'XMLHttpRequest'})
            self.assertEqual(response.status,404)

    async def test_recording_page_and_proxy_prefix(self):
        response=await self.client.get(f'/recordings/{STEM}')
        self.assertEqual(response.status,200)
        self.assertIn('<base href="/">',await response.text())
        response=await self.client.get(f'/recordings/{STEM}',headers={'X-Forwarded-Prefix':'/voice-debugger'})
        self.assertEqual(response.status,200)
        self.assertIn('<base href="/voice-debugger/">',await response.text())
        response=await self.client.get('/recordings/invalid')
        self.assertEqual(response.status,404)
        response=await self.client.get('/',headers={'X-Forwarded-Prefix':'//other.example'})
        self.assertEqual(response.status,400)

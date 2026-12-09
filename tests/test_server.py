import importlib.util
import asyncio
from concurrent.futures import ThreadPoolExecutor
import threading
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

spec = importlib.util.spec_from_file_location('viewer', Path(__file__).parents[1] / 'server.py')
viewer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(viewer)
STEM = 'input-' + 'a' * 32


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
        self.status={'auth_enabled': True,'logged_in':False}
        async def status(request):
            self.cookie=request.headers.get('Cookie')
            return web.json_response(self.status)
        app=web.Application();app.router.add_get('/api/auth/status',status)
        self.webui=TestServer(app);await self.webui.start_server()
        self.p=patch.object(viewer,'WEBUI',str(self.webui.make_url('')).rstrip('/'));self.p.start()
        self.client=TestClient(TestServer(viewer.create_app()));await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close();await self.webui.close();self.p.stop()

    async def test_every_data_route_requires_webui_session(self):
        for path in ['/api/negative-samples','/api/negative-samples/'+'b'*32+'/download','/api/recordings',f'/api/recordings/{STEM}',f'/api/recordings/{STEM}/events',f'/api/recordings/{STEM}/audio?start=0&end=1000']:
            response=await self.client.get(path)
            self.assertEqual(response.status,401)

    async def test_preserved_negative_requires_no_export_and_survives_log_rotation(self):
        self.status['logged_in'] = True
        with tempfile.TemporaryDirectory() as folder, patch.object(viewer, 'ROOT', Path(folder)):
            root = Path(folder)
            start = fixture(root)
            cid = 'b' * 32
            row = {'event': 'turn', 'turn_id': 'original', 'capture_id': cid,
                   'recording': STEM, 'start_ms': start, 'user_end_ms': start + 2500,
                   'end_ms': start + 6200, 'transcript': 'background TV'}
            marker = {'event': 'false_wake', 'capture_id': cid, 'turn_id': 'report',
                      'unix_ms': start + 6100, 'reason': 'television'}
            saved = root / 'negative-samples' / cid
            saved.mkdir(parents=True)
            (saved / 'microphone.wav').write_bytes((root / (STEM + '.wav')).read_bytes())
            (saved / 'reply-0.wav').write_bytes((root / (STEM + '-output.wav')).read_bytes())
            (saved / 'report.json').write_text(json.dumps({'marker': marker, 'turn': row,
                                                         'replies': ['reply-0.wav']}))
            response = await self.client.get('/api/negative-samples')
            rows = await response.json()
            self.assertTrue(rows[0]['preserved'])
            self.assertEqual(rows[0]['id'], cid)
            response = await self.client.get(f'/api/negative-samples/{cid}/microphone.wav')
            self.assertEqual(response.status, 200)
            self.assertTrue((await response.read()).startswith(b'RIFF'))
            response = await self.client.post(f'/api/negative-samples/{cid}/export',
                                              headers={'X-Requested-With': 'XMLHttpRequest'})
            self.assertEqual(response.status, 400)
            response = await self.client.delete(f'/api/negative-samples/{cid}',
                                                headers={'X-Requested-With': 'XMLHttpRequest'})
            self.assertEqual(response.status, 200)
            self.assertFalse(saved.exists())
            self.assertTrue((root / (STEM + '.wav')).exists())

    async def test_review_exports_five_minute_window_including_request(self):
        self.status['logged_in'] = True
        with tempfile.TemporaryDirectory() as folder, patch.object(viewer, 'ROOT', Path(folder)):
            root = Path(folder)
            start = fixture(root)
            cid = 'c' * 32
            row = {'event': 'turn', 'turn_id': cid, 'capture_id': cid,
                   'session_id': 'before-reconnect', 'conversation_id': 'conversation1', 'recording': STEM,
                   'start_ms': start, 'user_end_ms': start + 2500, 'end_ms': start + 6200,
                   'transcript': 'review this', 'reply': ''}
            old = {**row, 'turn_id': 'old', 'start_ms': start - 600000, 'end_ms': start - 590000}
            other = {**row, 'turn_id': 'other-device', 'session_id': 'other', 'conversation_id': 'conversation2'}
            marker = {'event': 'review_requested', 'capture_id': cid, 'turn_id': cid,
                      'unix_ms': start + 6000, 'reason': 'misheard me', 'session_id': 'synthetic', 'conversation_id': 'conversation1'}
            (root / 'turns.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in [old, other, row, marker]))
            response = await self.client.get('/api/to-review')
            rows = await response.json()
            self.assertEqual(rows[0]['turn_count'], 1)
            self.assertEqual(rows[0]['reason'], 'misheard me')
            response = await self.client.get('/api/negative-samples')
            self.assertEqual(await response.json(), [])
            response = await self.client.post(f'/api/to-review/{cid}/export',
                                              headers={'X-Requested-With': 'XMLHttpRequest'})
            self.assertEqual(response.status, 200, await response.text())

    async def test_review_reply_clip_uses_recent_window(self):
        self.status['logged_in'] = True
        with tempfile.TemporaryDirectory() as folder, patch.object(viewer, 'ROOT', Path(folder)):
            root = Path(folder)
            start = fixture(root)
            cid = 'e' * 32
            events = [json.loads(line) for line in (root / (STEM + '.jsonl')).read_text().splitlines()]
            index = 0
            for event in events:
                if event.get('event') == 'audio' and event.get('direction') == 'output':
                    event['turn_id'] = cid
                    event['received_unix_ms'] = start + (10000 + index * 100 if index < 30 else 380000 + (index-30)*100)
                    index += 1
            (root / (STEM + '.jsonl')).write_text(''.join(json.dumps(e)+'\n' for e in events))
            row = {'event': 'turn', 'turn_id': cid, 'session_id': 's', 'recording': STEM,
                   'start_ms': start, 'user_end_ms': start+10000, 'end_ms': start+410000}
            marker = {'event': 'review_requested', 'turn_id': cid, 'session_id': 's', 'unix_ms': start+660000}
            (root / 'turns.jsonl').write_text(json.dumps(row)+'\n'+json.dumps(marker)+'\n')
            response = await self.client.post(f'/api/to-review/{cid}/export',
                                              headers={'X-Requested-With': 'XMLHttpRequest'})
            self.assertEqual(response.status, 200, await response.text())
            import zipfile
            with zipfile.ZipFile(root / 'to-review' / (cid+'.zip')) as archive:
                with wave.open(io.BytesIO(archive.read('000-output.wav')), 'rb') as wav:
                    actual = wav.readframes(wav.getnframes())
            with wave.open(str(root / (STEM+'-output.wav')), 'rb') as wav:
                wav.setpos(3*wav.getframerate())
                self.assertEqual(actual, wav.readframes(3*wav.getframerate()))

    async def test_review_export_includes_both_reconnect_reply_parts(self):
        self.status['logged_in'] = True
        with tempfile.TemporaryDirectory() as folder, patch.object(viewer, 'ROOT', Path(folder)):
            root = Path(folder)
            start = fixture(root)
            resumed = 'input-' + 'd' * 32
            for suffix in ('.jsonl', '.wav', '-output.wav'):
                (root / (resumed+suffix)).write_bytes((root / (STEM+suffix)).read_bytes())
            with wave.open(str(root / (resumed+'-output.wav')), 'rb') as wav:
                rate = wav.getframerate()
                pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype='<i2') // 2
            with wave.open(str(root / (resumed+'-output.wav')), 'wb') as wav:
                wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(rate);wav.writeframes(pcm.tobytes())
            for stem in (STEM, resumed):
                events = [json.loads(line) for line in (root / (stem+'.jsonl')).read_text().splitlines()]
                for event in events:
                    if event.get('event') == 'audio' and event.get('direction') == 'output':
                        event['turn_id'] = 'test-turn'
                (root / (stem+'.jsonl')).write_text(''.join(json.dumps(e)+'\n' for e in events))
            cid = 'c' * 32
            row = {'event': 'turn', 'turn_id': 'test-turn', 'capture_id': 'original-capture',
                   'session_id': 's', 'recording': STEM, 'recordings': [STEM, resumed],
                   'start_ms': start, 'user_end_ms': start+2500, 'end_ms': start+6200}
            marker = {'event': 'review_requested', 'turn_id': cid, 'session_id': 's', 'unix_ms': start+6100}
            (root / 'turns.jsonl').write_text(json.dumps(row)+'\n'+json.dumps(marker)+'\n')
            response = await self.client.post(f'/api/to-review/{cid}/export',
                                              headers={'X-Requested-With': 'XMLHttpRequest'})
            self.assertEqual(response.status, 200, await response.text())
            import zipfile
            with zipfile.ZipFile(root / 'to-review' / (cid+'.zip')) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                parts = manifest['turns'][0]['output_clips']
                self.assertEqual(len(parts), 2)
                self.assertNotEqual(archive.read(parts[0]), archive.read(parts[1]))

    async def test_delete_waits_for_earlier_export_and_prevents_republication(self):
        self.status['logged_in'] = True
        with tempfile.TemporaryDirectory() as folder, patch.object(viewer, 'ROOT', Path(folder)):
            cid = 'f' * 32
            destination = Path(folder) / 'to-review' / (cid + '.zip')
            destination.parent.mkdir()
            destination.write_bytes(b'old export')
            started, deleting = asyncio.Event(), asyncio.Event()
            release = threading.Event()
            loop = asyncio.get_running_loop()
            original_change = viewer.archive_change
            def rebuild(collection, capture_id):
                loop.call_soon_threadsafe(started.set)
                if not release.wait(5):
                    raise TimeoutError('test did not release export')
                destination.write_bytes(b'rebuilt export')
                return destination
            async def observe(request, operation, *args):
                if operation is viewer.delete_saved:
                    deleting.set()
                return await original_change(request, operation, *args)
            headers = {'X-Requested-With': 'XMLHttpRequest'}
            tasks = []
            with patch.object(viewer, 'export_saved', rebuild), patch.object(viewer, 'archive_change', observe):
                try:
                    tasks.append(asyncio.create_task(self.client.post(f'/api/to-review/{cid}/export', headers=headers)))
                    await asyncio.wait_for(started.wait(), 3)
                    tasks.append(asyncio.create_task(self.client.delete(f'/api/to-review/{cid}', headers=headers)))
                    await asyncio.wait_for(deleting.wait(), 3)
                    self.assertFalse(tasks[1].done())
                    # Neither another review ZIP nor a negative sample shares this build's lock.
                    for collection in ('to-review', 'negative-samples'):
                        other = 'e' * 32
                        if collection == 'to-review':
                            artifact = destination.parent / (other + '.zip')
                            artifact.write_bytes(b'unrelated review')
                        else:
                            artifact = Path(folder) / collection / other
                            artifact.mkdir(parents=True)
                            (artifact / 'microphone.wav').write_bytes(b'unrelated negative')
                        response = await asyncio.wait_for(self.client.delete(
                            f'/api/{collection}/{other}', headers=headers), 2)
                        self.assertEqual(response.status, 200)
                        self.assertFalse(artifact.exists())
                        self.assertFalse(tasks[1].done())
                finally:
                    release.set()
                    responses = await asyncio.gather(*tasks)
                self.assertEqual([r.status for r in responses], [200, 200])
                self.assertFalse(destination.exists())

    async def test_queued_exports_leave_reads_and_deletes_available(self):
        self.status['logged_in'] = True
        loop = asyncio.get_running_loop()
        # One shared worker makes accidental use of the default pool observable.
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
        started, queued = asyncio.Event(), asyncio.Event()
        release = threading.Event()
        calls, tasks = [], []
        first, second, negative = 'a' * 32, 'b' * 32, 'c' * 32
        with tempfile.TemporaryDirectory() as folder, patch.object(viewer, 'ROOT', Path(folder)):
            root = Path(folder)
            saved = root / 'negative-samples' / negative
            saved.mkdir(parents=True)
            (saved / 'microphone.wav').write_bytes(b'synthetic saved audio')
            def rebuild(collection, capture_id):
                calls.append(capture_id)
                if capture_id == first:
                    loop.call_soon_threadsafe(started.set)
                    if not release.wait(10):
                        raise TimeoutError('test did not release export')
                destination = root / 'to-review' / (capture_id + '.zip')
                destination.parent.mkdir(exist_ok=True)
                destination.write_bytes(b'synthetic archive')
                return destination
            original_change = viewer.archive_change
            async def observe(request, operation, *args):
                if args == ('to-review', second):
                    queued.set()
                return await original_change(request, operation, *args)
            headers = {'X-Requested-With': 'XMLHttpRequest'}
            with patch.object(viewer, 'export_saved', rebuild), patch.object(viewer, 'archive_change', observe):
                try:
                    tasks.append(asyncio.create_task(self.client.post(
                        f'/api/to-review/{first}/export', headers=headers)))
                    await asyncio.wait_for(started.wait(), 3)
                    tasks.append(asyncio.create_task(self.client.post(
                        f'/api/to-review/{second}/export', headers=headers)))
                    await asyncio.wait_for(queued.wait(), 3)
                    response = await asyncio.wait_for(self.client.get('/api/recordings'), 2)
                    self.assertEqual(response.status, 200)
                    response = await asyncio.wait_for(self.client.delete(
                        f'/api/negative-samples/{negative}', headers=headers), 2)
                    self.assertEqual(response.status, 200)
                    self.assertFalse(saved.exists())
                    self.assertEqual(calls, [first])
                finally:
                    release.set()
                    responses = await asyncio.gather(*tasks)
                self.assertEqual([r.status for r in responses], [200, 200])
                self.assertEqual(calls, [first, second])

    async def test_failed_rebuild_keeps_previous_zip_and_removes_temp(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(viewer, 'ROOT', Path(folder)):
            root = Path(folder)
            start = fixture(root)
            cid = 'f' * 32
            rows = [{'event': 'turn', 'turn_id': cid, 'session_id': 'synthetic',
                     'recording': STEM, 'start_ms': start, 'user_end_ms': start + 2500,
                     'end_ms': start + 6000},
                    {'event': 'review_requested', 'turn_id': cid,
                     'session_id': 'synthetic', 'unix_ms': start + 6000}]
            (root / 'turns.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
            destination = root / 'to-review' / (cid + '.zip')
            destination.parent.mkdir()
            destination.write_bytes(b'previous export')
            with patch.object(viewer, 'clip', side_effect=OSError('synthetic source read failure')):
                with self.assertRaises(OSError):
                    viewer.export_saved('to-review', cid)
            self.assertEqual(destination.read_bytes(), b'previous export')
            self.assertEqual(list(destination.parent.iterdir()), [destination])

    async def test_delete_supersedes_export_waiting_for_build_slot(self):
        self.status['logged_in'] = True
        with tempfile.TemporaryDirectory() as folder, patch.object(viewer, 'ROOT', Path(folder)):
            cid = 'd' * 32
            destination = Path(folder) / 'to-review' / (cid + '.zip')
            destination.parent.mkdir()
            destination.write_bytes(b'previous export')
            slot = self.client.server.app['export_slot']
            await slot.acquire()  # An unrelated build owns the dedicated worker.
            queued = asyncio.Event()
            original_change = viewer.archive_change
            async def observe(request, operation, *args):
                if operation is viewer.export_saved:
                    queued.set()
                return await original_change(request, operation, *args)
            headers = {'X-Requested-With': 'XMLHttpRequest'}
            with patch.object(viewer, 'archive_change', observe), patch.object(viewer, 'export_saved') as build:
                task = asyncio.create_task(self.client.post(f'/api/to-review/{cid}/export', headers=headers))
                try:
                    await asyncio.wait_for(queued.wait(), 3)
                    response = await asyncio.wait_for(self.client.delete(
                        f'/api/to-review/{cid}', headers=headers), 2)
                    self.assertEqual(response.status, 200)
                    self.assertFalse(destination.exists())
                finally:
                    slot.release()
                    response = await task
                self.assertEqual(response.status, 409)
                build.assert_not_called()
                self.assertFalse(destination.exists())

    async def test_missing_selected_audio_keeps_previous_zip(self):
        self.status['logged_in'] = True
        with tempfile.TemporaryDirectory() as folder, patch.object(viewer, 'ROOT', Path(folder)):
            root = Path(folder)
            start = fixture(root)
            source = root / (STEM + '.jsonl')
            events = [json.loads(line) for line in source.read_text().splitlines()]
            for event in events:
                if event.get('event') == 'audio' and event.get('direction') == 'output':
                    event['turn_id'] = 'test-turn'
            source.write_text(''.join(json.dumps(event) + '\n' for event in events))
            cid = 'f' * 32
            rows = [{'event': 'turn', 'turn_id': 'test-turn', 'session_id': 'synthetic',
                     'recording': STEM, 'start_ms': start, 'user_end_ms': start + 2500,
                     'end_ms': start + 6000},
                    {'event': 'review_requested', 'turn_id': cid,
                     'session_id': 'synthetic', 'unix_ms': start + 6000}]
            (root / 'turns.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
            destination = root / 'to-review' / (cid + '.zip')
            destination.parent.mkdir()
            destination.write_bytes(b'previous export')
            (root / (STEM + '-output.wav')).unlink()
            # Interactive playback still tolerates missing audio; exports cannot silently omit it.
            samples, _, _ = viewer.clip(STEM, 'output', start, start + 6000, 'test-turn')
            self.assertEqual(len(samples), 0)
            samples, _, _ = viewer.clip(STEM, 'output', start + 7000, start + 8000,
                                        'test-turn', strict=True)
            self.assertEqual(len(samples), 0)  # No selected chunks is a valid empty clip.
            response = await self.client.post(f'/api/to-review/{cid}/export',
                                               headers={'X-Requested-With': 'XMLHttpRequest'})
            self.assertEqual(response.status, 409)
            self.assertIn('Source audio was removed', await response.text())
            self.assertEqual(destination.read_bytes(), b'previous export')
            self.assertEqual(list(destination.parent.iterdir()), [destination])

    async def test_report_cannot_export_itself_as_a_negative(self):
        self.status['logged_in'] = True
        with tempfile.TemporaryDirectory() as folder, patch.object(viewer, 'ROOT', Path(folder)):
            root = Path(folder)
            start = fixture(root)
            cid = 'b' * 32
            rows = [{'event': 'turn', 'turn_id': 'report', 'capture_id': cid},
                    {'event': 'false_wake', 'turn_id': 'report', 'capture_id': cid, 'unix_ms': start}]
            (root / 'turns.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
            response = await self.client.post(f'/api/negative-samples/{cid}/export',
                                              headers={'X-Requested-With': 'XMLHttpRequest'})
            self.assertEqual(response.status, 400)
            self.assertFalse((root / 'negative-samples').exists())

    async def test_cookie_validation_and_fail_closed(self):
        self.status['logged_in']=True
        response=await self.client.get('/api/recordings',headers={'Cookie':'hermes_session=test'})
        self.assertEqual(response.status,200)
        self.assertEqual(self.cookie,'hermes_session=test')
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        self.status['auth_enabled']=False
        response=await self.client.get('/api/recordings')
        self.assertEqual(response.status,401)

    async def test_authenticated_clip_and_analysis(self):
        self.status['logged_in']=True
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
            self.status['logged_in']=True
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
        self.status['logged_in']=True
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

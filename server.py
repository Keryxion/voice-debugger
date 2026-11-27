"""Interaction viewer. Authentication is delegated to the local Hermes WebUI."""
import asyncio
import io
from html import escape
import json
import os
from pathlib import Path
import re
import struct
import wave

from aiohttp import ClientSession, ClientTimeout, web
import numpy as np

HERMES_HOME = Path(os.environ.get('HERMES_HOME', str(Path.home() / '.hermes'))).expanduser()
ROOT = Path(os.environ.get('RECORDINGS_DIR', str(HERMES_HOME / 'logs/converse-recordings'))).expanduser()
STATIC = Path(__file__).parent / 'static'
WEBUI = os.environ.get('WEBUI_URL', 'http://127.0.0.1:8787')
WEBUI_PATH = os.environ.get('WEBUI_PATH', '/ui').rstrip('/')
if WEBUI_PATH and (not WEBUI_PATH.startswith('/') or WEBUI_PATH.startswith('//')
                   or any(c in WEBUI_PATH for c in ('?', '#', '..'))):
    raise ValueError('WEBUI_PATH must be a same-origin URL path')
ID = re.compile(r'input-[a-f0-9]{32}\Z')
MAX_CLIP_SECONDS = 120


def recording_path(stem, suffix):
    if not ID.fullmatch(stem):
        raise web.HTTPNotFound()
    path = ROOT / (stem + suffix)
    if path.is_symlink():
        raise web.HTTPNotFound()
    return path


def timeline(stem):
    events = []
    try:
        with recording_path(stem, '.jsonl').open() as file:
            for line in file:
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue  # The last line can still be in flight.
    except FileNotFoundError:
        raise web.HTTPNotFound(text='Recording expired or was removed')
    return events


def stamp(e):
    return e.get('received_unix_ms', e.get('unix_ms', 0))


def describe(stem, events):
    meta = next((e for e in events if e.get('event') == 'recording_started'), {})
    start = meta.get('unix_ms', 0)
    end = max((stamp(e) for e in events), default=start)
    turns = []
    by_id = {}
    boundary = start
    diagnostic_turns = {e['frame'].get('turn_id') for e in events
                        if e.get('event') == 'diagnostic' and e.get('frame', {}).get('type') == 'transcript'}
    activation = None
    for e in events:
        f = e.get('frame', {})
        if e.get('event') == 'client' and f.get('type') == 'state' and f.get('state') == 'listening':
            if f.get('turn_id') in by_id:
                by_id[f['turn_id']]['playback_end'] = stamp(e)
            else:
                boundary = stamp(e)
        if e.get('event') not in ('server', 'diagnostic'):
            continue
        if f.get('type') == 'wake_grant':
            activation = {'kind': 'wake_word', 'wake_word': f.get('wake_word'),
                          'claim_id': f.get('claim_id'), 'time': stamp(e)}
            boundary = stamp(e)

        kind, tid, t = f.get('type'), f.get('turn_id'), stamp(e)
        if not tid or kind not in ('transcript', 'speaking', 'turn_done', 'interrupted', 'thinking'):
            continue
        if tid not in by_id:
            turn = {'id': tid, 'start': boundary, 'end': end, 'user': '', 'assistant': '', 'speaking': None, 'interrupted': False, 'activation': activation, 'playback_end': None}
            turns.append(turn)
            by_id[tid] = turn
            activation = None
            turn['user_end'] = t
        turn = by_id[tid]
        if kind == 'transcript':
            if tid in diagnostic_turns and e.get('event') != 'diagnostic':
                continue
            if f.get('activation'):
                turn['activation'] = f['activation']
            role = f.get('role')
            text = f.get('text')
            if text and role == 'user':
                turn['user'] = text
                turn['user_end'] = t
            elif text and role == 'assistant':
                turn['assistant'] += text
        elif kind == 'speaking' and turn['speaking'] is None:
            turn['speaking'] = t
        elif kind == 'interrupted':
            turn['interrupted'] = True
        elif kind == 'turn_done':
            turn['end'] = t
            boundary = t
    for turn in turns:
        if turn['speaking'] is None:
            continue
        cursor = turn['speaking']
        for e in events:
            t = stamp(e)
            if (e.get('event') == 'audio' and e.get('direction') == 'output'
                    and turn['speaking'] - 250 <= t <= turn['end']):
                cursor = max(cursor, t) + e.get('samples', 0) * 1000 / meta.get('output_rate', 24000)
        turn['playback_end'] = turn['playback_end'] or max(turn['end'], cursor)
    return {'id': stem, 'session_id': meta.get('session_id'), 'device': meta.get('device_name') or 'Unnamed device',
            'vad': meta.get('vad'), 'rate': meta.get('rate', 16000), 'output_rate': meta.get('output_rate', 24000),
            'start': start, 'end': end, 'events': len(events), 'turns': turns}


def list_recordings():
    results = []
    for p in ROOT.glob('input-*.jsonl'):
        if not ID.fullmatch(p.stem) or p.is_symlink():
            continue
        try:
            item = describe(p.stem, timeline(p.stem))
            item['turn_count'] = len(item.pop('turns'))
            results.append(item)
        except (OSError, web.HTTPException):
            continue
    return sorted(results, key=lambda x: x['start'], reverse=True)


def pcm_read(path, first, last):
    """Read PCM even while wave.writeframesraw has not patched the RIFF length."""
    with path.open('rb') as f:
        if f.read(4) != b'RIFF':
            raise ValueError('Not a WAV file')
        f.seek(12)
        rate = None
        while header := f.read(8):
            if len(header) < 8:
                return np.empty(0, dtype=np.int16), rate or 16000
            kind, size = struct.unpack('<4sI', header)
            if kind == b'fmt ':
                fmt, channels, rate, _, _, bits = struct.unpack('<HHIIHH', f.read(16))
                if (fmt, channels, bits) != (1, 1, 16):
                    raise ValueError('Expected mono PCM16')
                f.seek(size - 16 + size % 2, 1)
            elif kind == b'data':
                f.seek(first * 2, 1)
                data = f.read(max(0, last - first) * 2)
                return np.frombuffer(data[:len(data) // 2 * 2], dtype='<i2'), rate
            else:
                f.seek(size + size % 2, 1)
    return np.empty(0, dtype=np.int16), rate or 16000


def clip(stem, direction, start, end):
    events = timeline(stem)
    meta = describe(stem, events)
    rate = meta['rate' if direction == 'input' else 'output_rate']
    start = max(meta['start'], start)
    end = max(start, min(end, start + MAX_CLIP_SECONDS * 1000))
    chunks = [e for e in events if e.get('event') == 'audio' and e.get('direction') == direction]
    selected = []
    for e in chunks:
        offset = e.get('offset_samples', 0)
        count = e.get('samples', e.get('bytes', 0) // 2)
        t = stamp(e)
        if direction == 'output':
            if start <= t <= end:
                selected.append((offset, offset + count))
            continue
        # Microphone chunks represent audio preceding arrival.
        chunk_start = t - count * 1000 / rate
        if t >= start and chunk_start <= end:
            first = offset + max(0, round((start - chunk_start) * rate / 1000))
            last = offset + min(count, round((end - chunk_start) * rate / 1000))
            if last > first:
                selected.append((first, last))
    suffix = '.wav' if direction == 'input' else '-output.wav'
    if not selected:
        return np.empty(0, dtype=np.int16), rate, start
    try:
        first, last = min(a for a, _ in selected), max(b for _, b in selected)
        samples, rate = pcm_read(recording_path(stem, suffix), first, min(last, first + rate * MAX_CLIP_SECONDS))
        return samples, rate, start
    except FileNotFoundError:
        raise web.HTTPNotFound(text='Audio expired or was removed')


def analyze(samples, rate):
    x = samples.astype(np.float32) / 32768
    duration = len(x) / rate
    hop = max(1, rate // 100)
    levels = []
    for i in range(0, len(x), hop):
        block = x[i:i + hop]
        levels.append([round(i / rate, 3), round(float(20 * np.log10(max(1e-5, np.sqrt(np.mean(block * block))))), 1),
                       round(float(20 * np.log10(max(1e-5, np.max(np.abs(block))))), 1)])
    nfft = 512
    step = max(128, int(len(x) / 700))
    padded = np.pad(x, (0, max(0, nfft - len(x))))
    spectrum = []
    for i in range(0, max(1, len(padded) - nfft + 1), step):
        db = 20 * np.log10(np.maximum(1e-5, np.abs(np.fft.rfft(padded[i:i+nfft] * np.hanning(nfft))) / (nfft / 2)))
        spectrum.append(np.clip(np.round((db + 100) * 2.55), 0, 255).astype(int).tolist())
    return {'duration': duration, 'rate': rate, 'levels': levels, 'spectrum': spectrum,
            'fft_size': nfft, 'spectrum_step': step / rate, 'floor_db': -100,
            'rms_db': round(float(20 * np.log10(max(1e-5, np.sqrt(np.mean(x*x))))) , 1) if len(x) else -100,
            'peak_db': round(float(20 * np.log10(max(1e-5, np.max(np.abs(x))))), 1) if len(x) else -100,
            'clipped_percent': round(float(np.mean(np.abs(x) >= .999) * 100), 3) if len(x) else 0}


@web.middleware
async def auth(request, handler):
    if request.path.startswith('/api/'):
        try:
            async with request.app['http'].get(WEBUI + '/api/auth/status', headers={'Cookie': request.headers.get('Cookie', '')}) as r:
                status = await r.json()
        except Exception:
            raise web.HTTPServiceUnavailable(text='WebUI authentication is unavailable')
        if not status.get('auth_enabled') or not status.get('logged_in'):
            raise web.HTTPUnauthorized(text='Sign in to the Hermes WebUI')
    response = await handler(request)
    response.headers.update({'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                             'Referrer-Policy': 'same-origin', 'X-Frame-Options': 'SAMEORIGIN',
                             'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'self'"})
    return response


async def sessions(request):
    return web.json_response(await asyncio.to_thread(list_recordings))


def delete_recording(stem):
    if not ID.fullmatch(stem):
        raise web.HTTPNotFound()
    try:
        directory = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return
    try:
        try:
            os.mkdir('deleted', mode=0o700, dir_fd=directory)
        except FileExistsError:
            pass
        deleted = os.open('deleted', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
        try:
            for suffix in ('.jsonl', '.wav', '-output.wav'):
                name = stem + suffix
                try:
                    os.rename(name, name, src_dir_fd=directory, dst_dir_fd=deleted)
                except FileNotFoundError:
                    pass
        finally:
            os.close(deleted)
    finally:
        os.close(directory)


async def delete(request):
    # A custom header forces cross-origin browser requests through CORS preflight.
    if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
        raise web.HTTPForbidden()
    await asyncio.to_thread(delete_recording, request.match_info['stem'])
    return web.json_response({'deleted': True})


async def detail(request):
    stem = request.match_info['stem']
    return web.json_response(await asyncio.to_thread(lambda: describe(stem, timeline(stem))))


async def audio(request):
    stem = request.match_info['stem']
    direction = request.query.get('direction', 'input')
    if direction not in ('input', 'output'):
        raise web.HTTPBadRequest()
    try:
        start, end = float(request.query['start']), float(request.query['end'])
        if not np.isfinite([start, end]).all() or end <= start:
            raise ValueError()
    except (KeyError, ValueError):
        raise web.HTTPBadRequest(text='Invalid time window')
    samples, rate, _ = await asyncio.to_thread(clip, stem, direction, start, end)
    if request.query.get('view') == 'analysis':
        return web.json_response(await asyncio.to_thread(analyze, samples, rate))
    def encode():
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(rate)
            wav.writeframes(samples.tobytes())
        return buffer.getvalue()
    body = await asyncio.to_thread(encode)
    headers = {'Accept-Ranges': 'bytes'}
    if requested := request.headers.get('Range'):
        match = re.fullmatch(r'bytes=(\d*)-(\d*)', requested)
        if not match or not any(match.groups()):
            raise web.HTTPRequestRangeNotSatisfiable(headers={'Content-Range': f'bytes */{len(body)}'})
        first, last = match.groups()
        if first:
            first = int(first)
            last = min(int(last), len(body)-1) if last else len(body)-1
        else:
            first, last = max(0, len(body)-int(last)), len(body)-1
        if first > last or first >= len(body):
            raise web.HTTPRequestRangeNotSatisfiable(headers={'Content-Range': f'bytes */{len(body)}'})
        headers['Content-Range'] = f'bytes {first}-{last}/{len(body)}'
        return web.Response(body=body[first:last+1], status=206, headers=headers, content_type='audio/wav')
    return web.Response(body=body, headers=headers, content_type='audio/wav')


async def raw(request):
    return web.json_response(await asyncio.to_thread(timeline, request.match_info['stem']))


async def lifecycle(app):
    async with ClientSession(timeout=ClientTimeout(total=5), cookie_jar=__import__('aiohttp').DummyCookieJar()) as http:
        app['http'] = http
        yield


async def index(request):
    if request.match_info.get('stem') and not ID.fullmatch(request.match_info['stem']):
        raise web.HTTPNotFound()
    prefix = request.headers.get('X-Forwarded-Prefix', '').rstrip('/')
    if prefix and (not prefix.startswith('/') or prefix.startswith('//')
                   or any(c in prefix for c in ('?', '#', '..'))):
        raise web.HTTPBadRequest()
    template = await asyncio.to_thread((STATIC / 'index.html').read_text)
    return web.Response(text=template.replace('__WEBUI_PATH__', escape(WEBUI_PATH, quote=True))
                                      .replace('__BASE_PATH__', escape(prefix, quote=True)),
                        content_type='text/html')


def create_app():
    app = web.Application(middlewares=[auth])
    app.cleanup_ctx.append(lifecycle)
    app.router.add_get('/api/recordings', sessions)
    app.router.add_get('/api/recordings/{stem}', detail)
    app.router.add_delete('/api/recordings/{stem}', delete)
    app.router.add_get('/api/recordings/{stem}/audio', audio)
    app.router.add_get('/api/recordings/{stem}/events', raw)
    app.router.add_get('/', index)
    app.router.add_get('/recordings/{stem}', index)
    app.router.add_static('/static/', STATIC)
    return app


if __name__ == '__main__':
    web.run_app(create_app(), host='127.0.0.1', port=int(os.environ.get('PORT', '8793')), access_log=None)

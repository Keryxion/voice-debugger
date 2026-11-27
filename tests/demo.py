"""Local synthetic browser QA: no private audio or WebUI credentials."""
import asyncio
import json
from pathlib import Path
import tempfile
from aiohttp import web
from test_server import fixture, viewer

async def main():
    with tempfile.TemporaryDirectory() as root:
        start=fixture(Path(root));viewer.ROOT=Path(root)
        election={'event':'diagnostic','received_unix_ms':start+100,
                  'frame':{'type':'arbitration','policy':'wake_signal','decided_by':'score',
                           'confidence_bonus_db':6,'window_ms':750,'claims':[
            {'device_name':'Synthetic louder mic','wake.confidence':.8,'wake.volume':.2,
             'wake.volume_db':-13.98,'wake.volume_offset_db':0,'wake.calibrated_volume_db':-13.98,
             'wake.confidence_bonus_db':4.8,'wake.score':-9.18,'claim.outcome':'granted'},
            {'device_name':'Synthetic quieter mic','wake.confidence':.99,'wake.volume':.1,
             'wake.volume_db':-20,'wake.volume_offset_db':0,'wake.calibrated_volume_db':-20,
             'wake.confidence_bonus_db':5.94,'wake.score':-14.06,'claim.outcome':'denied'}]}}
        with next(Path(root).glob('*.jsonl')).open('a') as file:
            file.write(json.dumps(election)+'\n')
        auth=web.Application()
        async def status(request):return web.json_response({'auth_enabled':True,'logged_in':True})
        auth.router.add_get('/api/auth/status',status)
        runner=web.AppRunner(auth);await runner.setup();await web.TCPSite(runner,'127.0.0.1',18787).start()
        viewer.WEBUI='http://127.0.0.1:18787'
        app=web.AppRunner(viewer.create_app());await app.setup();await web.TCPSite(app,'127.0.0.1',18793).start()
        print('Synthetic preview: http://127.0.0.1:18793',flush=True)
        try:await asyncio.Event().wait()
        finally:await app.cleanup();await runner.cleanup()

asyncio.run(main())

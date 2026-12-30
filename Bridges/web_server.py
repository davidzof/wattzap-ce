"""Shared HTTP + WebSocket transport for WattzAp 3D and the BLE bridge.

SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0

Licensed under the PolyForm Noncommercial License 1.0.0.
Commercial use requires separate written permission
from the copyright holder.

https://polyformproject.org/licenses/noncommercial/1.0.0/
"""
import asyncio
import json
from pathlib import Path
from aiohttp import web, WSMsgType

class WebServer:
    def __init__(self, directory, host='127.0.0.1', port=28774, on_control=None):
        self.directory=Path(directory).resolve()
        self.routes_directory=self.directory/'routes'
        self.host=host
        self.port=port
        self.on_control=on_control
        self.clients=set()
        self.runner=None
        self.latest={}
        self.controls=[]
        self.app=web.Application()
        self.app.router.add_get('/ws', self.websocket)
        self.app.router.add_get('/', self.index)
        self.app.router.add_get('/api/routes', self.list_routes)
        self.app.router.add_get('/routes/{filename}', self.route_file)
        self.app.router.add_get('/js/{filename}', self.javascript_file)
        self.app.router.add_get('/{filename}', self.static)

    async def index(self, request):
        return await self.static_file('index.html')

    async def static(self, request):
        name=request.match_info['filename']
        if name not in ('index.html','app.js','style.css','riders.json'):
            raise web.HTTPNotFound()
        return await self.static_file(name)

    async def javascript_file(self, request):
        # Serve only the application's approved JavaScript modules.
        name = request.match_info['filename']
        if name not in ('race-engine.js', 'race-radio.js'):
            raise web.HTTPNotFound()
        return await self.static_file(f'js/{name}')

    async def static_file(self, name):
        path=self.directory/name
        if not path.is_file():
            raise web.HTTPNotFound()
        # ES modules must be served with a JavaScript MIME type (not text/plain).
        headers = {'Content-Type': 'text/javascript; charset=utf-8'} if path.suffix == '.js' else None
        return web.FileResponse(path, headers=headers)

    async def list_routes(self, request):
        """List GPX files; no arbitrary directory browsing or file disclosure."""
        routes=[]
        if self.routes_directory.is_dir():
            for path in sorted(self.routes_directory.iterdir(),key=lambda p:p.name.casefold()):
                if path.is_file() and path.suffix.lower()=='.gpx' and not path.is_symlink():
                    dem=path.with_suffix('.dem.json')
                    routes.append({'filename':path.name,'hasDem':dem.is_file() and not dem.is_symlink()})
        return web.json_response({'routes':routes},headers={'Cache-Control':'no-store'})

    async def route_file(self, request):
        """Serve only GPX and DEM JSON files from the dedicated routes folder."""
        name=request.match_info['filename']
        if not name or Path(name).name!=name or '\\' in name:
            raise web.HTTPNotFound()
        if not (name.lower().endswith('.gpx') or name.lower().endswith('.dem.json')):
            raise web.HTTPNotFound()
        path=self.routes_directory/name
        if path.is_symlink() or not path.is_file() or path.resolve().parent!=self.routes_directory.resolve():
            raise web.HTTPNotFound()
        return web.FileResponse(path,headers={'Cache-Control':'no-store'})

    async def websocket(self, request):
        ws=web.WebSocketResponse(heartbeat=20, max_msg_size=4096)
        await ws.prepare(request)
        self.clients.add(ws)
        try:
            if self.latest:
                await ws.send_json(self.latest)
            async for message in ws:
                if message.type==WSMsgType.TEXT:
                    try:
                        data=json.loads(message.data)
                        if not isinstance(data,dict) or data.get('type')!='control':
                            continue
                        if 'targetPower' in data:
                            value=int(data['targetPower'])
                            if not 0<=value<=2000: continue
                            control={'type':'control','targetPower':value}
                        elif 'gradient' in data:
                            value=float(data['gradient'])
                            if not -40<=value<=40: continue
                            control={'type':'control','gradient':value}
                        else: continue
                        self.controls.append(control)
                        if len(self.controls)>100: self.controls.pop(0)
                        if self.on_control:
                            self.on_control(control)
                    except (ValueError,TypeError,OverflowError):
                        continue
                elif message.type==WSMsgType.ERROR:
                    break
        finally:
            self.clients.discard(ws)
        return ws

    async def publish(self, data):
        if not data: return
        self.latest.update(data)
        if not self.clients: return
        payload=json.dumps(data,separators=(',',':'))
        for ws in list(self.clients):
            try: await ws.send_str(payload)
            except Exception: self.clients.discard(ws)

    async def start(self):
        self.runner=web.AppRunner(self.app)
        await self.runner.setup()
        try:
            await web.TCPSite(self.runner,self.host,self.port).start()
        except Exception:
            await self.runner.cleanup()
            self.runner=None
            raise
        print(f'[WEB] http://{self.host}:{self.port}')
        self.routes_directory.mkdir(exist_ok=True)
        print(f'[WEB] Serving files from: {self.directory}')
        print(f'[WEB] Routes directory: {self.routes_directory}')
        if not (self.directory / "index.html").is_file():
            print('[WEB] WARNING: index.html not found')

    async def close(self):
        for ws in list(self.clients): await ws.close()
        if self.runner: await self.runner.cleanup()

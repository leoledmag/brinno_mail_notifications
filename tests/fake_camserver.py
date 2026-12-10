"""A fake Brinno camera server speaking the binary WebSocket protocol."""

from __future__ import annotations

import asyncio
import json
import struct

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestServer

from .conftest import jpeg

CAMERA_ID = "AABBCCDDEEFF"
EMAIL = "doorbell@example.com"


def trailer(status: int, uid: int) -> bytes:
    return struct.pack("<II", status, uid)


class FakeCamServer:
    def __init__(self) -> None:
        self.commands: list[int] = []
        self.hello: tuple[str, str] | None = None
        self.offline = False
        self.stream_tasks: list[asyncio.Task] = []
        self.frames_sent = 0
        self.server: TestServer | None = None

    @property
    def url(self) -> str:
        assert self.server is not None
        return f"ws://{self.server.host}:{self.server.port}/"

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/", self.handler)
        self.server = TestServer(app, host="127.0.0.1")
        await self.server.start_server()

    async def close(self) -> None:
        for task in self.stream_tasks:
            task.cancel()
        if self.server:
            await self.server.close()

    async def _stream(self, ws: web.WebSocketResponse, uid: int) -> None:
        colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255)]
        i = 0
        while not ws.closed:
            await ws.send_bytes(jpeg(colors[i % 3]) + trailer(0, uid))
            self.frames_sent += 1
            i += 1
            await asyncio.sleep(0.02)

    async def handler(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        stream: asyncio.Task | None = None
        async for msg in ws:
            if msg.type is not WSMsgType.BINARY:
                continue
            data: bytes = msg.data
            uid = struct.unpack_from("<I", data)[0]
            cmd = uid & 31
            self.commands.append(cmd)
            if cmd == 1:
                camera = data[4:37].rstrip(b"\x00").decode()
                email = data[37:77].rstrip(b"\x00").decode()
                self.hello = (camera, email)
                status = 5 if (self.offline or camera != CAMERA_ID) else 0
                await ws.send_bytes(b"\x01" + trailer(status, uid))
            elif cmd == 2:
                stream = asyncio.create_task(self._stream(ws, uid))
                self.stream_tasks.append(stream)
            elif cmd == 3:
                if stream:
                    stream.cancel()
                    stream = None
                await ws.send_bytes(trailer(0, uid))
            elif cmd == 4:
                listing = {"dirListV2": {"days": [{"dname": 20261209, "date": "2026/12/09", "events": [{"fname": 202400, "time": "20:24:00"}]}]}}
                await ws.send_bytes(json.dumps(listing).encode() + trailer(0, uid))
            elif cmd == 5:
                dname, fname, flag = struct.unpack_from("<III", data, 4)
                assert (dname, fname >> 5, flag) == (20261209, 202400, 255)
                for color in [(1, 2, 3), (4, 5, 6), (7, 8, 9)]:
                    await ws.send_bytes(jpeg(color) + trailer(0, uid))
                await ws.send_bytes(trailer(0, uid))
            elif cmd == 6:
                await ws.send_bytes(trailer(0, uid))
        if stream:
            stream.cancel()
        return ws

"""Exercise the real HA config flow and light service against a local Twitch fixture."""

import asyncio
import shutil
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
from homeassistant import bootstrap, core, loader
from homeassistant.config_entries import ConfigEntryState

from custom_components.stream_lights import twitch


class MarketplaceInstall(unittest.IsolatedAsyncioTestCase):
    async def test_setup_events_and_unload(self):
        channel = "fixture-channel"
        subscription_types = []
        sockets = []
        refreshes = []
        allow_auth = False

        async def issue(request):
            return web.json_response(
                {
                    "device_code": "fixture-device",
                    "user_code": "FIXTURE",
                    "expires_in": 600,
                    "interval": 5,
                }
            )

        async def token(request):
            fields = await request.post()
            if fields["grant_type"] == "refresh_token":
                refreshes.append(fields["refresh_token"])
                return web.json_response(
                    {"access_token": "refreshed", "refresh_token": "rotated"}
                )
            if not allow_auth:
                return web.json_response(
                    {"message": "authorization_pending"}, status=400
                )
            return web.json_response(
                {"access_token": "temporary", "refresh_token": "initial"}
            )

        async def validate(request):
            return web.json_response(
                {
                    "client_id": twitch.CLIENT_ID,
                    "user_id": channel,
                    "login": "demo",
                    "expires_in": 60
                    if request.headers["Authorization"] == "OAuth temporary"
                    else 9000,
                    "scopes": list(twitch.SCOPES),
                }
            )

        async def subscribe(request):
            data = await request.json()
            self.assertEqual(data["condition"]["broadcaster_user_id"], channel)
            subscription_types.append(data["type"])
            return web.json_response({}, status=202)

        async def socket(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            sockets.append(ws)
            await ws.send_json(
                {
                    "metadata": {"message_type": "session_welcome"},
                    "payload": {
                        "session": {"id": "fixture", "keepalive_timeout_seconds": 30}
                    },
                }
            )
            async for _ in ws:
                pass
            return ws

        app = web.Application()
        app.add_routes(
            [
                web.post("/device", issue),
                web.post("/token", token),
                web.get("/validate", validate),
                web.post("/subscriptions", subscribe),
                web.get("/ws", socket),
            ]
        )
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        address = "127.0.0.1:" + str(runner.addresses[0][1])
        stack = self.enterContext(ExitStack())
        for field, url in [
            ("ISSUER", "http://" + address),
            ("SOCKET", "ws://" + address + "/ws"),
            ("SUBSCRIPTIONS", "http://" + address + "/subscriptions"),
        ]:
            stack.enter_context(patch.object(twitch, field, url))
        cfg = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shutil.copytree(
            Path(__file__).resolve().parents[1] / "custom_components",
            cfg / "custom_components",
        )
        hass = core.HomeAssistant(str(cfg))
        loader.async_setup(hass)
        hass.config.skip_pip = True
        self.addAsyncCleanup(hass.async_stop)
        self.assertIsNotNone(
            await bootstrap.async_from_config_dict(
                {
                    "homeassistant": {"time_zone": "UTC"},
                    "http": {"server_host": "127.0.0.1", "server_port": 0},
                    "light": {},
                },
                hass,
            )
        )
        await hass.async_start()
        lamp = "light.stream_test"
        attrs = {
            "supported_color_modes": ["rgb"],
            "color_mode": "rgb",
            "rgb_color": [0, 255, 0],
            "brightness": 80,
        }
        hass.states.async_set(lamp, "on", attrs)

        async def change(call):
            current = hass.states.get(lamp)
            fields = {
                k: v for k, v in call.data.items() if k in ("rgb_color", "brightness")
            }
            hass.states.async_set(
                lamp,
                "on" if call.service == "turn_on" else "off",
                {**current.attributes, **fields},
                context=call.context,
            )

        for service in ("turn_on", "turn_off"):
            hass.services.async_register("light", service, change)
        flow = hass.config_entries.flow
        form = await flow.async_init("stream_lights", context={"source": "user"})
        result = await flow.async_configure(form["flow_id"], {"light": "light.missing"})
        self.assertIn("light", result["errors"])
        result = await flow.async_configure(form["flow_id"], {"light": lamp})
        self.assertEqual(result["description_placeholders"]["code"], "FIXTURE")
        pending = await flow.async_configure(form["flow_id"], {})
        self.assertEqual(pending["errors"]["base"], "pending")
        allow_auth = True
        await asyncio.sleep(5.1)
        result = await flow.async_configure(form["flow_id"], {})
        entry = result["result"]

        async def until(test, timeout=12):
            async with asyncio.timeout(timeout):
                while not test():
                    await asyncio.sleep(0.05)

        await until(lambda: len(subscription_types) == 2)
        self.assertEqual(entry.state, ConfigEntryState.LOADED)
        self.assertEqual(entry.data["refresh_token"], "rotated")
        self.assertEqual(refreshes, ["initial"])

        async def send(kind, mid, **fields):
            await sockets[-1].send_json(
                {
                    "metadata": {"message_type": "notification", "message_id": mid},
                    "payload": {
                        "subscription": {"type": kind},
                        "event": {"broadcaster_user_id": channel, **fields},
                    },
                }
            )

        def rgb():
            return tuple(hass.states.get(lamp).attributes["rgb_color"])

        await send("channel.chat.message", "one", message={"text": "!bg red"})
        await until(lambda: rgb() == (255, 0, 0))
        await send("channel.chat.message", "two", message={"text": "!bg green"})
        await send("channel.cheer", "small", bits=99)
        await asyncio.sleep(0.15)
        self.assertEqual(rgb(), (255, 0, 0))
        await send("channel.cheer", "three", bits=100)
        await until(lambda: rgb() == (0, 0, 255))
        await until(lambda: rgb() == (255, 0, 0))
        self.assertEqual(hass.states.get(lamp).attributes["brightness"], 80)
        await send("channel.cheer", "four", bits=100)
        await until(lambda: rgb() == (0, 0, 255))
        self.assertTrue(await hass.config_entries.async_unload(entry.entry_id))
        self.assertEqual(rgb(), (255, 0, 0))

"""Twitch device authorization and EventSub WebSocket transport."""

import asyncio
from collections import deque
from time import monotonic
from urllib.parse import urlsplit

from aiohttp import ClientTimeout

CLIENT_ID = "38x2zy9o2xdds4ukop0o0a5mhrbmbd"
SCOPES = {"user:read:chat", "bits:read"}
ISSUER = "https://id.twitch.tv/oauth2"
SOCKET = "wss://eventsub.wss.twitch.tv/ws"
SUBSCRIPTIONS = "https://api.twitch.tv/helix/eventsub/subscriptions"


class TwitchError(Exception):
    """A request failed. Do not include credentials or raw server bodies."""

    def __init__(self, status, reason=""):
        super().__init__(f"Twitch HTTP {status}")
        self.status = status
        self.reason = reason


async def request(session, method, url, **kwargs):
    async with session.request(
        method, url, allow_redirects=False, timeout=ClientTimeout(total=15), **kwargs
    ) as response:
        data = await response.json(content_type=None)
        if not 200 <= response.status < 300:
            raise TwitchError(
                response.status, data.get("message", data.get("error", ""))
            )
        return data


async def device(session):
    return await request(
        session,
        "POST",
        ISSUER + "/device",
        data={"client_id": CLIENT_ID, "scopes": " ".join(sorted(SCOPES))},
    )


async def exchange(session, **fields):
    return await request(
        session, "POST", ISSUER + "/token", data={"client_id": CLIENT_ID, **fields}
    )


async def identity(session, token):
    data = await request(
        session,
        "GET",
        ISSUER + "/validate",
        headers={"Authorization": "OAuth " + token},
    )
    if data["client_id"] != CLIENT_ID or not SCOPES.issubset(data.get("scopes") or ()):
        raise TwitchError(401)
    return data


class Listener:
    def __init__(self, session, entry, save, lights):
        self.session = session
        self.entry = entry
        self.save = save
        self.lights = lights
        self.seen = deque(maxlen=512)
        self.validated = 0

    async def validate(self):
        try:
            account = await identity(self.session, self.entry.data["access_token"])
            if account["expires_in"] <= 120:
                raise TwitchError(401)
        except TwitchError as err:
            if err.status != 401:
                raise
            tokens = await exchange(
                self.session,
                grant_type="refresh_token",
                refresh_token=self.entry.data["refresh_token"],
            )
            self.save({key: tokens[key] for key in ("access_token", "refresh_token")})
            account = await identity(self.session, tokens["access_token"])
        if account["user_id"] != self.entry.unique_id:
            raise TwitchError(401)
        self.validated = monotonic()

    async def subscribe(self, sid):
        uid = self.entry.unique_id
        for event in ("channel.chat.message", "channel.cheer"):
            condition = {"broadcaster_user_id": uid}
            if event == "channel.chat.message":
                condition["user_id"] = uid
            try:
                await request(
                    self.session,
                    "POST",
                    SUBSCRIPTIONS,
                    headers={
                        "Client-Id": CLIENT_ID,
                        "Authorization": "Bearer " + self.entry.data["access_token"],
                    },
                    json={
                        "type": event,
                        "version": "1",
                        "condition": condition,
                        "transport": {"method": "websocket", "session_id": sid},
                    },
                )
            except TwitchError as err:
                if event != "channel.cheer" or err.status not in (400, 403):
                    raise

    async def connect(self, url):
        async with asyncio.timeout(15):
            ws = await self.session.ws_connect(url)
        try:
            message = await ws.receive_json(timeout=12)
            if message["metadata"]["message_type"] != "session_welcome":
                raise ValueError("Missing Twitch welcome")
            session = message["payload"]["session"]
            return (
                ws,
                session["id"],
                (session.get("keepalive_timeout_seconds") or 10) + 5,
            )
        except BaseException:
            await ws.close()
            raise

    async def listen(self):
        await self.validate()
        ws, sid, timeout = await self.connect(SOCKET)
        try:
            await self.subscribe(sid)
            while True:
                message = await ws.receive_json(timeout=timeout)
                meta, payload = message["metadata"], message["payload"]
                kind = meta["message_type"]
                if kind == "session_reconnect":
                    url = payload["session"]["reconnect_url"]
                    target = urlsplit(url)
                    if (
                        target.scheme != "wss"
                        or not (target.hostname or "").endswith(".twitch.tv")
                        or target.username
                    ):
                        raise ValueError("Invalid Twitch reconnect URL")
                    old = ws
                    ws, _, timeout = await self.connect(url)
                    await old.close()
                elif kind == "revocation":
                    if payload["subscription"]["status"] == "authorization_revoked":
                        raise TwitchError(401)
                    raise ValueError("Subscription revoked")
                elif kind == "notification":
                    event = payload["event"]
                    mid = meta["message_id"]
                    if (
                        event.get("broadcaster_user_id") == self.entry.unique_id
                        and mid not in self.seen
                    ):
                        self.seen.append(mid)
                        await self.lights.event(payload["subscription"]["type"], event)
                if monotonic() - self.validated > 3300:
                    await self.validate()
        finally:
            await ws.close()

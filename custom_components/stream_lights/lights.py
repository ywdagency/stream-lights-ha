"""Apply chat colors and restore a light after a Cheer."""

import asyncio
import logging
from time import monotonic, time

from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

_LOGGER = logging.getLogger(__name__)
COLORS = {"red": [255, 0, 0], "green": [0, 255, 0], "blue": [0, 0, 255]}
ALIASES = {
    "красный": "red",
    "червоний": "red",
    "зеленый": "green",
    "зелёный": "green",
    "зелений": "green",
    "синий": "blue",
    "синій": "blue",
}
MODES = {"rgb", "rgbw", "rgbww", "hs", "xy"}


def eligible(state):
    return state is not None and bool(
        MODES.intersection(state.attributes.get("supported_color_modes") or ())
    )


def snapshot(state):
    if state.state == "off":
        return {"service": "turn_off", "fields": {}}
    attrs = state.attributes
    fields = {k: attrs[k] for k in ("brightness", "effect") if attrs.get(k) is not None}
    key = {"color_temp": "color_temp_kelvin", "white": "white"}.get(
        attrs.get("color_mode"), f"{attrs.get('color_mode')}_color"
    )
    if key == "white":
        fields[key] = attrs.get("brightness", 255)
    elif attrs.get(key) is not None:
        fields[key] = attrs[key]
    elif attrs.get("rgb_color"):
        fields["rgb_color"] = attrs["rgb_color"]
    return {"service": "turn_on", "fields": fields}


class Lights:
    def __init__(self, hass, entry):
        self.hass = hass
        self.entry = entry
        self.store = Store(hass, 1, "stream_lights.pulse." + entry.entry_id)
        self.pending = None
        self.cancel_timer = None
        self.lock = asyncio.Lock()
        self.next_chat = 0

    async def start(self):
        self.pending = await self.store.async_load()
        if self.pending:
            self.arm(max(0, self.pending["until"] - time()))

    def cancel(self):
        if self.cancel_timer:
            self.cancel_timer()
            self.cancel_timer = None

    def arm(self, delay):
        self.cancel()

        async def expired(_):
            async with self.lock:
                if self.pending:
                    remaining = self.pending["until"] - time()
                    if remaining > 0:
                        self.arm(remaining)
                    else:
                        await self.restore()

        self.cancel_timer = async_call_later(self.hass, delay, expired)

    async def apply(self, entity, service, fields, context=None):
        await self.hass.services.async_call(
            "light",
            service,
            {"entity_id": entity, **fields},
            blocking=True,
            context=context,
        )

    def flashing(self, state):
        if state.state != "on":
            return False
        if state.context.id == self.pending["context"]:
            return True
        rgb = state.attributes.get("rgb_color")
        return bool(
            rgb
            and rgb[2] > max(rgb[:2]) + 45
            and state.attributes.get("brightness", 255) >= 220
        )

    async def clear(self):
        self.cancel()
        self.pending = None
        await self.store.async_remove()

    async def restore(self):
        if not self.pending:
            return
        entity = self.pending["entity"]
        state = self.hass.states.get(entity)
        if not state or state.state not in ("on", "off"):
            self.arm(15)
            return
        if self.flashing(state):
            before = self.pending["before"]
            try:
                await self.apply(entity, before["service"], before["fields"])
            except HomeAssistantError:
                self.arm(15)
                return
        await self.clear()

    async def event(self, kind, data):
        words = data.get("message", {}).get("text", "").strip().lower().split()
        color = (
            ALIASES.get(words[1], words[1])
            if len(words) == 2 and words[0] == "!bg"
            else None
        )
        chat = kind == "channel.chat.message" and color in COLORS
        cheer = kind == "channel.cheer" and data.get("bits", 0) >= 100
        if not (chat or cheer):
            return
        async with self.lock:
            entity = self.entry.options.get("light", self.entry.data["light"])
            state = self.hass.states.get(entity)
            if not eligible(state) or state.state not in ("on", "off"):
                return
            if self.pending and self.pending["entity"] != entity:
                await self.restore()
                if self.pending:
                    return
            if chat:
                if monotonic() < self.next_chat:
                    return
                await self.apply(entity, "turn_on", {"rgb_color": COLORS[color]})
                self.next_chat = monotonic() + 60
                if self.pending:
                    await self.clear()
            else:
                before = (
                    self.pending["before"]
                    if self.pending and self.flashing(state)
                    else snapshot(state)
                )
                context = Context()
                self.pending = {
                    "before": before,
                    "context": context.id,
                    "entity": entity,
                    "until": time() + 4,
                }
                await self.store.async_save(self.pending)
                try:
                    await self.apply(
                        entity,
                        "turn_on",
                        {"rgb_color": COLORS["blue"], "brightness": 255},
                        context,
                    )
                finally:
                    self.arm(4)

"""Stream Lights for Home Assistant."""

import asyncio
import logging
from contextlib import suppress

from aiohttp import ClientError
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .lights import Lights
from .twitch import Listener, TwitchError

DOMAIN = "stream_lights"
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry):
    lights = Lights(hass, entry)
    await lights.start()

    def save(tokens):
        hass.config_entries.async_update_entry(entry, data={**entry.data, **tokens})

    twitch = Listener(async_get_clientsession(hass), entry, save, lights)

    async def run():
        delay = 2
        while True:
            try:
                await twitch.listen()
            except TwitchError as err:
                if err.status in (400, 401, 403):
                    entry.async_start_reauth(hass)
                    return
            except (
                ClientError,
                TimeoutError,
                ValueError,
                KeyError,
                TypeError,
                HomeAssistantError,
                OSError,
            ):
                pass
            _LOGGER.debug("Reconnecting to Twitch in %s seconds", delay)
            await asyncio.sleep(delay)
            delay = min(60, delay * 2)

    task = entry.async_create_background_task(hass, run(), "Stream Lights EventSub")
    entry.runtime_data = (task, lights)
    return True


async def async_unload_entry(hass, entry):
    task, lights = entry.runtime_data
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    async with lights.lock:
        await lights.restore()
        lights.cancel()
    return True


async def async_remove_entry(hass, entry):
    await Store(hass, 1, "stream_lights.pulse." + entry.entry_id).async_remove()

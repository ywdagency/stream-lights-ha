"""Select a lamp and authorize the channel using a Twitch device code."""

from time import monotonic

import voluptuous as vol
from aiohttp import ClientError
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import EntitySelector, EntitySelectorConfig

from . import DOMAIN
from .lights import eligible
from .twitch import TwitchError, device, exchange, identity


def schema(default=vol.UNDEFINED):
    return vol.Schema(
        {
            vol.Required("light", default=default): EntitySelector(
                EntitySelectorConfig(domain="light")
            )
        }
    )


class StreamLightsFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            self.light = user_input["light"]
            if eligible(self.hass.states.get(self.light)):
                return await self.async_step_authorize()
            errors["light"] = "unsupported_light"
        return self.async_show_form(step_id="user", data_schema=schema(), errors=errors)

    async def async_step_reauth(self, entry_data):
        self.light = entry_data["light"]
        return await self.async_step_authorize()

    async def async_step_authorize(self, user_input=None):
        session = async_get_clientsession(self.hass)
        errors = {}
        try:
            if not getattr(self, "device", None) or monotonic() >= self.expires:
                self.device = await device(session)
                self.expires = monotonic() + self.device["expires_in"]
                self.interval = max(5, self.device.get("interval", 5))
                self.poll_after = monotonic() + self.interval
            elif user_input is not None:
                if monotonic() < self.poll_after:
                    errors["base"] = "pending"
                else:
                    self.poll_after = monotonic() + self.interval
                    tokens = await exchange(
                        session,
                        device_code=self.device["device_code"],
                        grant_type="urn:ietf:params:oauth:grant-type:device_code",
                        scopes="bits:read user:read:chat",
                    )
                    channel = await identity(session, tokens["access_token"])
                    await self.async_set_unique_id(channel["user_id"])
                    data = {
                        key: tokens[key] for key in ("access_token", "refresh_token")
                    }
                    if self.source == config_entries.SOURCE_REAUTH:
                        self._abort_if_unique_id_mismatch()
                        return self.async_update_reload_and_abort(
                            self._get_reauth_entry(), data_updates=data
                        )
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(
                        title=channel["login"], data={**data, "light": self.light}
                    )
        except TwitchError as err:
            if err.reason == "authorization_pending":
                errors["base"] = "pending"
            elif err.reason == "slow_down" or err.status == 429:
                self.interval = getattr(self, "interval", 5) + 5
                self.poll_after = monotonic() + self.interval
                errors["base"] = "pending"
            elif err.status in (400, 401, 403):
                return self.async_abort(reason="auth_failed")
            else:
                errors["base"] = "cannot_connect"
        except (ClientError, TimeoutError, OSError, ValueError):
            errors["base"] = "cannot_connect"
        if not getattr(self, "device", None):
            return self.async_abort(reason="cannot_connect")
        return self.async_show_form(
            step_id="authorize",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={
                "code": self.device["user_code"],
                "activation_url": "https://www.twitch.tv/activate",
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return LampOptions()


class LampOptions(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        errors = {}
        if user_input is not None:
            if eligible(self.hass.states.get(user_input["light"])):
                return self.async_create_entry(data=user_input)
            errors["light"] = "unsupported_light"
        entry = self.config_entry
        return self.async_show_form(
            step_id="init",
            data_schema=schema(entry.options.get("light", entry.data["light"])),
            errors=errors,
        )

"""Config and options flow for Brinno Mail Notifications."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .cloud import BrinnoAuthError, BrinnoDuoCloud, BrinnoError
from .const import (
    CONF_CLOUD_EMAIL,
    CONF_CLOUD_PASSWORD,
    CONF_DELETE_AFTER_DOWNLOAD,
    CONF_EMAIL,
    CONF_IMAP_FOLDER,
    CONF_IMAP_PORT,
    CONF_IMAP_SERVER,
    CONF_LIVE_MAX_SECONDS,
    CONF_MAILBOX_NAME,
    CONF_MARK_AS_READ,
    CONF_PASSWORD,
    CONF_SENDER_FILTER,
    CONF_SUBJECT_FILTER,
    CONF_USE_SSL,
    CONF_VISITOR_TIMEOUT,
    DEFAULT_IMAP_FOLDER,
    DEFAULT_LIVE_MAX_SECONDS,
    DEFAULT_SENDER_FILTER,
    DEFAULT_SUBJECT_FILTER,
    DEFAULT_VISITOR_TIMEOUT,
    DOMAIN,
    MEDIA_FOLDER,
)
from .coordinator import REAUTH_CLOUD, REAUTH_IMAP, async_get_auth_failures
from .mail_handler import MailAuthError, MailError, MailFolderError, MailHandler

_LOGGER = logging.getLogger(__name__)

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
EMAIL = TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL))


def _seconds(minimum: int, maximum: int) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step=1,
            unit_of_measurement="s",
            mode=NumberSelectorMode.BOX,
        )
    )


async def _async_test_imap(
    hass: HomeAssistant, data: Mapping[str, Any], folder: str
) -> str | None:
    """Return an error key, or None when the mailbox can be opened."""
    handler = MailHandler(
        imap_server=data[CONF_IMAP_SERVER],
        imap_port=data[CONF_IMAP_PORT],
        use_ssl=data[CONF_USE_SSL],
        email_address=data[CONF_EMAIL],
        password=data[CONF_PASSWORD],
        mailbox_name=data[CONF_MAILBOX_NAME],
        mark_as_read=False,
        delete_after_download=False,
        media_path=hass.config.path(MEDIA_FOLDER),
        folder=folder,
    )
    try:
        await hass.async_add_executor_job(handler.test_connection)
    except MailAuthError:
        return "invalid_auth"
    except MailFolderError:
        return "invalid_folder"
    except MailError as err:
        _LOGGER.debug("IMAP test failed: %s", err)
        return "cannot_connect"
    except Exception:  # noqa: BLE001 - shown to the user as "unknown"
        _LOGGER.exception("Unexpected error testing the IMAP connection")
        return "unknown"
    return None


async def _async_test_cloud(hass: HomeAssistant, email: str, password: str) -> str | None:
    """Return an error key, or None when the Brinno DUO account signs in."""
    client = BrinnoDuoCloud(async_get_clientsession(hass), email, password)
    try:
        await client.async_login()
    except BrinnoAuthError:
        return "cloud_invalid_auth"
    except BrinnoError as err:
        _LOGGER.debug("Brinno cloud test failed: %s", err)
        return "cloud_cannot_connect"
    except Exception:  # noqa: BLE001 - shown to the user as "unknown"
        _LOGGER.exception("Unexpected error signing in to the Brinno cloud")
        return "unknown"
    return None


class BrinnoMailNotificationsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1
    MINOR_VERSION = 2

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            names = [
                entry.data.get(CONF_MAILBOX_NAME)
                for entry in self._async_current_entries()
            ]
            await self.async_set_unique_id(user_input[CONF_EMAIL].strip().lower())
            self._abort_if_unique_id_configured()
            if user_input[CONF_MAILBOX_NAME] in names:
                errors["base"] = "name_exists"
            elif error := await _async_test_imap(
                self.hass, user_input, DEFAULT_IMAP_FOLDER
            ):
                errors["base"] = error
            else:
                return self.async_create_entry(
                    title=user_input[CONF_MAILBOX_NAME], data=user_input
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_MAILBOX_NAME): str,
                vol.Required(CONF_IMAP_SERVER): str,
                vol.Required(CONF_IMAP_PORT, default=993): int,
                vol.Required(CONF_USE_SSL, default=True): bool,
                vol.Required(CONF_EMAIL): str,
                vol.Required(CONF_PASSWORD): PASSWORD,
                vol.Optional(CONF_MARK_AS_READ, default=False): bool,
                vol.Optional(CONF_DELETE_AFTER_DOWNLOAD, default=False): bool,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Ask for the password that was rejected: IMAP first, then Brinno."""
        entry = self._get_reauth_entry()
        failures = async_get_auth_failures(self.hass, entry)
        if (
            REAUTH_CLOUD in failures
            and REAUTH_IMAP not in failures
            and entry.options.get(CONF_CLOUD_EMAIL)
        ):
            return await self.async_step_reauth_cloud()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            folder = entry.options.get(CONF_IMAP_FOLDER, DEFAULT_IMAP_FOLDER)
            if error := await _async_test_imap(self.hass, data, folder):
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD}),
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )

    async def async_step_reauth_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new password of the Brinno DUO app account."""
        entry = self._get_reauth_entry()
        cloud_email = entry.options[CONF_CLOUD_EMAIL]
        errors: dict[str, str] = {}
        if user_input is not None:
            password = user_input[CONF_CLOUD_PASSWORD]
            if error := await _async_test_cloud(self.hass, cloud_email, password):
                errors["base"] = error
            else:
                # Options are updated here rather than through the "options"
                # argument, which Home Assistant 2025.2 does not have yet.
                self.hass.config_entries.async_update_entry(
                    entry, options={**entry.options, CONF_CLOUD_PASSWORD: password}
                )
                return self.async_update_reload_and_abort(entry)
        return self.async_show_form(
            step_id="reauth_cloud",
            data_schema=vol.Schema({vol.Required(CONF_CLOUD_PASSWORD): PASSWORD}),
            description_placeholders={"email": cloud_email},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return BrinnoOptionsFlow()


class BrinnoOptionsFlow(OptionsFlow):
    """Mailbox tuning and the optional Brinno DUO cloud account."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = {
                key: (value.strip() if isinstance(value, str) else value)
                for key, value in user_input.items()
            }
            for key in (CONF_VISITOR_TIMEOUT, CONF_LIVE_MAX_SECONDS):
                user_input[key] = int(user_input[key])
            folder = user_input.get(CONF_IMAP_FOLDER) or DEFAULT_IMAP_FOLDER
            user_input[CONF_IMAP_FOLDER] = folder

            cloud_email = user_input.get(CONF_CLOUD_EMAIL, "")
            cloud_password = user_input.get(CONF_CLOUD_PASSWORD, "")
            current = self.config_entry.options.get(CONF_IMAP_FOLDER, DEFAULT_IMAP_FOLDER)
            if folder != current and (
                error := await _async_test_imap(self.hass, self.config_entry.data, folder)
            ):
                errors[CONF_IMAP_FOLDER] = error
            if bool(cloud_email) != bool(cloud_password):
                errors["base"] = "cloud_incomplete"
            elif cloud_email and not errors:
                if error := await _async_test_cloud(
                    self.hass, cloud_email, cloud_password
                ):
                    errors["base"] = error
            if not errors:
                return self.async_create_entry(data=user_input)

        options = {**self.config_entry.options, **(user_input or {})}
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_IMAP_FOLDER,
                    default=options.get(CONF_IMAP_FOLDER, DEFAULT_IMAP_FOLDER),
                ): str,
                vol.Optional(
                    CONF_SENDER_FILTER,
                    default=options.get(CONF_SENDER_FILTER, DEFAULT_SENDER_FILTER),
                ): str,
                vol.Optional(
                    CONF_SUBJECT_FILTER,
                    default=options.get(CONF_SUBJECT_FILTER, DEFAULT_SUBJECT_FILTER),
                ): str,
                vol.Required(
                    CONF_VISITOR_TIMEOUT,
                    default=options.get(CONF_VISITOR_TIMEOUT, DEFAULT_VISITOR_TIMEOUT),
                ): _seconds(5, 3600),
                vol.Optional(
                    CONF_CLOUD_EMAIL, default=options.get(CONF_CLOUD_EMAIL, "")
                ): str,
                vol.Optional(
                    CONF_CLOUD_PASSWORD, default=options.get(CONF_CLOUD_PASSWORD, "")
                ): PASSWORD,
                vol.Required(
                    CONF_LIVE_MAX_SECONDS,
                    default=options.get(CONF_LIVE_MAX_SECONDS, DEFAULT_LIVE_MAX_SECONDS),
                ): _seconds(10, 3600),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)

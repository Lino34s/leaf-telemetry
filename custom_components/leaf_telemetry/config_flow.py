from homeassistant.components import webhook
from homeassistant.config_entries import ConfigFlow
from homeassistant.const import CONF_WEBHOOK_ID

from .const import DOMAIN


class LeafTelemetryConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if user_input is None:
            return self.async_show_form(step_id="user")
        return self.async_create_entry(
            title="Leaf Telemetry",
            data={CONF_WEBHOOK_ID: webhook.async_generate_id()})

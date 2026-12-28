from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SIGNAL


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([LastUpload(hass)])


class LastUpload(SensorEntity):
    _attr_name = "Leaf Telemetry última receção"
    _attr_unique_id = f"{DOMAIN}_last_upload"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_should_poll = False

    def __init__(self, hass):
        self._data = hass.data[DOMAIN]

    @property
    def native_value(self):
        last = self._data["last"]
        return dt_util.parse_datetime(last["received"]) if last else None

    @property
    def extra_state_attributes(self):
        last = self._data["last"] or {}
        return {k: v for k, v in last.items() if k != "received"}

    async def async_added_to_hass(self):
        @callback
        def update():
            self.async_write_ha_state()

        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL, update))

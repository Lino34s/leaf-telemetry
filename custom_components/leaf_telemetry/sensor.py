from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SIGNAL


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([
        LastUpload(hass),
        TripSensor(hass, "trip_energy", "última viagem energia estimada",
                   "energy_interpolated_net_kwh", "kWh"),
        TripSensor(hass, "trip_coverage", "última viagem cobertura do registo",
                   "coverage_pct", "%"),
        TripSensor(hass, "trip_delta", "última viagem desequilíbrio máximo",
                   "delta_max_mv", "mV"),
        CellsSensor(hass),
    ])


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


class TripSensor(LastUpload):
    """One value of the most recent trip; the full summary as attributes."""

    _attr_device_class = None

    def __init__(self, hass, key, name, field, unit):
        super().__init__(hass)
        self._field = field
        self._attr_name = f"Leaf Telemetry {name}"
        self._attr_unique_id = f"{DOMAIN}_{key}"
        self._attr_native_unit_of_measurement = unit

    @property
    def native_value(self):
        return (self._data.get("trip") or {}).get(self._field)

    @property
    def extra_state_attributes(self):
        trip = self._data.get("trip") or {}
        return {k: v for k, v in trip.items() if k != "cells_mv"}


class CellsSensor(TripSensor):
    """Lowest cell at the last full sweep; all 96 voltages as an attribute."""

    _unrecorded_attributes = frozenset({"cells_mv"})

    def __init__(self, hass):
        super().__init__(hass, "cells", "célula mais baixa", "cells_mv", "mV")

    @property
    def native_value(self):
        cells = super().native_value
        return min(cells) if cells else None

    @property
    def extra_state_attributes(self):
        trip = self._data.get("trip") or {}
        return {"cells_mv": trip.get("cells_mv"), "recording_start": trip.get("recording_start")}

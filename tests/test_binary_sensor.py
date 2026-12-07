"""Test the binary_sensor component."""

from unittest.mock import patch

from aio_remeha_modbus.gtw08.main_control_monitoring import ApplianceDemandStatus, MonitoringStatus
from homeassistant.components.binary_sensor.const import DOMAIN as BinarySensorDomain
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .conftest import DOMAIN, setup_platform


async def test_sensors(hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit):
    """Test available sensors."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        assert len(hass.states.async_all(domain_filter=BinarySensorDomain)) == 22

        registry = er.async_get(hass)
        statuses = [*list(ApplianceDemandStatus), *list(MonitoringStatus)]

        for status in statuses:
            assert isinstance(status.name, str)
            entity_id = registry.async_get_entity_id(
                BinarySensorDomain, DOMAIN, status.name.lower()
            )
            assert isinstance(entity_id, str)
            state = hass.states.get(entity_id)
            assert state is not None
            assert state.entity_id == entity_id

            # Sensor state must not be empty. See issue #107
            assert state.state in [STATE_ON, STATE_OFF]

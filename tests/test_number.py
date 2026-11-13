"""Tests for NumberEntity instances in the Remeha Modbus integration."""

from unittest.mock import patch

import pytest
from aio_remeha_modbus.gtw08 import GTW08
from homeassistant.components.number import NumberDeviceClass
from homeassistant.components.number.const import ATTR_MAX, ATTR_MIN, ATTR_STEP
from homeassistant.components.number.const import DOMAIN as NumberDomain
from homeassistant.const import ATTR_DEVICE_CLASS, ATTR_UNIT_OF_MEASUREMENT, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from modbus_connection.mock import MockModbusUnit
from pytest_homeassistant.common import MockConfigEntry

from custom_components.remeha_modbus.const import DOMAIN
from custom_components.remeha_modbus.coordinator import RemehaUpdateCoordinator

from .conftest import setup_platform
from .util import get_entity_id


async def test_climates(hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit):
    """Test climates."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        # DhwHysteresisEntity + RemehaSummerWinterNumber + RemehaNeutralBandNumber
        # + RemehaBivalentTemperature + RemehaCompressorMinTemperature
        # + 3 RemehaHeatingCurveNumber entities for the single central heating zone.
        assert len(hass.states.async_all(domain_filter="number")) == 11


async def test_dhw_hysteresis(
    hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit
):
    """Test a single DhwHysteresisEntity."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        hysteresis = hass.states.get("number.remeha_modbus_test_hub_dhw_hysteresis")
        assert hysteresis is not None
        assert hysteresis.state == "3.0"
        assert hysteresis.domain == "number"
        assert hysteresis.name == "Remeha Modbus test_hub DHW hysteresis"

        # Update the state
        # Update some attributes
        await hass.services.async_call(
            domain=NumberDomain,
            service="set_value",
            service_data={
                "entity_id": hysteresis.entity_id,
                "value": 20.0,
            },
            blocking=True,
        )

        hysteresis = hass.states.get(hysteresis.entity_id)
        assert hysteresis is not None
        assert hysteresis.state == "20.0"


@pytest.mark.parametrize(
    ("attribute", "expected"),
    [
        pytest.param(ATTR_MIN, 0.0, id="min"),
        pytest.param(ATTR_MAX, 40.0, id="max"),
    ],
)
async def test_dhw_hysteresis_limits_are_floats(
    *,
    hass: HomeAssistant,
    remeha_api: GTW08,
    mock_config_entry: MockConfigEntry,
    remeha_modbus_unit: MockModbusUnit,
    attribute: str,
    expected: float,
):
    """Test that the DHW hysteresis limits are plain floats, not Limits enum members."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        hysteresis = hass.states.get("number.remeha_modbus_test_hub_dhw_hysteresis")
        assert hysteresis is not None

        # Limits subclasses float, so an equality check alone would not catch enum leakage.
        assert hysteresis.attributes[attribute] == expected
        assert type(hysteresis.attributes[attribute]) is float


async def test_summer_winter(
    hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit
):
    """Test the appliance summer/winter threshold number entity (AP073)."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        summer_winter = hass.states.get("number.remeha_modbus_test_hub_summer_winter_threshold")
        assert summer_winter is not None
        assert summer_winter.state == "22.0"
        assert summer_winter.domain == "number"

        await hass.services.async_call(
            domain=NumberDomain,
            service="set_value",
            service_data={
                "entity_id": summer_winter.entity_id,
                "value": 25.0,
            },
            blocking=True,
        )

        summer_winter = hass.states.get(summer_winter.entity_id)
        assert summer_winter is not None
        assert summer_winter.state == "25.0"


async def test_neutral_band(hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit):
    """Test the appliance neutral-band number entity (AP075)."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        entity_id = get_entity_id(hass, "neutral_band_summer_winter", "number")
        assert entity_id is not None
        neutral_band = hass.states.get(entity_id)
        assert neutral_band is not None
        assert neutral_band.state == "4.0"

        await hass.services.async_call(
            domain=NumberDomain,
            service="set_value",
            service_data={"entity_id": neutral_band.entity_id, "value": 5.0},
            blocking=True,
        )

        neutral_band = hass.states.get(neutral_band.entity_id)
        assert neutral_band is not None
        assert neutral_band.state == "5.0"


@pytest.mark.parametrize(
    ("unique_id", "register", "initial", "min_value", "max_value", "new_value"),
    [
        pytest.param(
            "bivalent_temperature",
            487,
            "5.0",
            -10.0,
            20.0,
            -7.0,
            id="bivalent_temperature_HP000",
        ),
        pytest.param(
            "compressor_min_temperature",
            489,
            "-20.0",
            -20.0,
            5.0,
            3.0,
            id="compressor_min_temperature_HP051",
        ),
    ],
)
async def test_heat_pump_temperature_numbers(
    *,
    hass: HomeAssistant,
    remeha_api,
    mock_config_entry,
    remeha_modbus_unit,
    unique_id: str,
    register: int,
    initial: str,
    min_value: float,
    max_value: float,
    new_value: float,
):
    """Test the appliance-level heat pump temperature number entities (HP000, HP051)."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        entity_id = get_entity_id(hass, unique_id, "number")
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == initial
        assert state.attributes[ATTR_MIN] == min_value
        assert state.attributes[ATTR_MAX] == max_value
        assert state.attributes[ATTR_STEP] == 1
        assert state.attributes[ATTR_UNIT_OF_MEASUREMENT] == UnitOfTemperature.CELSIUS
        assert state.attributes[ATTR_DEVICE_CLASS] == NumberDeviceClass.TEMPERATURE

        await hass.services.async_call(
            domain=NumberDomain,
            service="set_value",
            service_data={"entity_id": entity_id, "value": new_value},
            blocking=True,
        )

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == str(new_value)

        # The register holds an int16 with a scale of 0.01.
        (raw,) = await remeha_api.async_read_registers(register, struct_format=">h")
        assert raw == int(new_value * 100)


@pytest.mark.parametrize(
    ("unique_id", "value"),
    [
        pytest.param("bivalent_temperature", -11.0, id="HP000_low"),
        pytest.param("bivalent_temperature", 21.0, id="HP000_high"),
        pytest.param("compressor_min_temperature", -21.0, id="HP051_low"),
        pytest.param("compressor_min_temperature", 6.0, id="HP051_high"),
    ],
)
async def test_heat_pump_temperature_numbers_out_of_range(
    *,
    hass: HomeAssistant,
    remeha_api,
    mock_config_entry,
    remeha_modbus_unit,
    unique_id: str,
    value: float,
):
    """Test that out-of-range values for HP000 and HP051 are rejected."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        entity_id = get_entity_id(hass, unique_id, "number")
        assert entity_id is not None
        initial = hass.states.get(entity_id)
        assert initial is not None

        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                domain=NumberDomain,
                service="set_value",
                service_data={"entity_id": entity_id, "value": value},
                blocking=True,
            )

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == initial.state


@pytest.mark.parametrize(
    ("unique_id", "register"),
    [
        pytest.param("bivalent_temperature", 487, id="HP000"),
        pytest.param("compressor_min_temperature", 489, id="HP051"),
    ],
)
async def test_heat_pump_temperature_numbers_not_an_int(
    *,
    hass: HomeAssistant,
    remeha_api,
    mock_config_entry,
    remeha_modbus_unit,
    unique_id: str,
    register: int,
):
    """Test that fractional values for HP000 and HP051 are rejected, since only whole degrees are supported."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        entity_id = get_entity_id(hass, unique_id, "number")
        assert entity_id is not None
        initial = hass.states.get(entity_id)
        assert initial is not None
        (initial_raw,) = await remeha_api.async_read_registers(register, struct_format=">h")

        with pytest.raises(ServiceValidationError) as exc_info:
            await hass.services.async_call(
                domain=NumberDomain,
                service="set_value",
                service_data={"entity_id": entity_id, "value": 3.5},
                blocking=True,
            )

        assert exc_info.value.translation_domain == DOMAIN
        assert exc_info.value.translation_key == "value_not_an_int"
        assert exc_info.value.translation_placeholders == {"value": "3.5"}

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == initial.state

        (raw,) = await remeha_api.async_read_registers(register, struct_format=">h")
        assert raw == initial_raw


async def test_heat_pump_temperature_numbers_device(
    hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit
):
    """Test that the HP000 and HP051 entities are linked to the mainboard device."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        entity_registry = er.async_get(hass)
        entity_id = get_entity_id(hass, "summer_winter", "number")
        assert entity_id is not None
        summer_winter = entity_registry.async_get(entity_id)
        assert summer_winter is not None
        assert summer_winter.device_id is not None

        for unique_id in [
            "bivalent_temperature",
            "compressor_min_temperature",
        ]:
            entity_id = get_entity_id(hass, unique_id, "number")
            assert entity_id is not None
            entry = entity_registry.async_get(entity_id)
            assert entry is not None
            assert entry.unique_id == unique_id
            assert entry.device_id == summer_winter.device_id


@pytest.mark.parametrize("remeha_modbus_unit", ["modbus_store_no_dhw_climate.json"], indirect=True)
async def test_dhw_hysteresis_unavailable(
    hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit
):
    """Test a single DhwHysteresisEntity."""

    with patch(
        "custom_components.remeha_modbus.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        hysteresis = hass.states.get("number.remeha_modbus_test_hub_dhw_hysteresis")
        assert hysteresis is None


@pytest.mark.parametrize(
    ("field", "initial", "new_value"),
    [
        pytest.param("heating_curve_slope", 0.5, 1.2, id="slope_CP230"),
        pytest.param("heating_curve_base_comfort", 20.0, 22.5, id="base_comfort_CP210"),
        pytest.param("heating_curve_base_reduced", 17.0, 15.0, id="base_reduced_CP220"),
    ],
)
async def test_heating_curve(
    *,
    hass: HomeAssistant,
    remeha_api: GTW08,
    mock_config_entry: MockConfigEntry,
    remeha_modbus_unit: MockModbusUnit,
    field: str,
    initial: float,
    new_value: float,
):
    """Test the heating curve number entities of a central heating zone."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        entity_id = f"number.remeha_modbus_test_hub_circa1_{field}"
        state = hass.states.get(entity_id)
        assert state is not None
        assert float(state.state) == initial

        await hass.services.async_call(
            domain=NumberDomain,
            service="set_value",
            service_data={"entity_id": entity_id, "value": new_value},
            blocking=True,
        )

        state = hass.states.get(entity_id)
        assert state is not None
        assert float(state.state) == new_value

        # Re-read the appliance to verify that the value was actually written to the register.
        coordinator: RemehaUpdateCoordinator = mock_config_entry.runtime_data["coordinator"]
        await coordinator.async_refresh()
        await hass.async_block_till_done()

        state = hass.states.get(entity_id)
        assert state is not None
        assert float(state.state) == new_value


@pytest.mark.parametrize(
    ("max_flow_temp_register", "max_value"),
    [
        pytest.param(4500, 45.0, id="max_flow_temp_CP000"),
        pytest.param(9000, 75.0, id="capped_at_75"),
        pytest.param(0, 30.0, id="no_max_flow_temp"),
    ],
)
@pytest.mark.parametrize("field", ["heating_curve_base_comfort", "heating_curve_base_reduced"])
async def test_heating_curve_base_limits(
    *,
    hass: HomeAssistant,
    remeha_api: GTW08,
    mock_config_entry: MockConfigEntry,
    remeha_modbus_unit: MockModbusUnit,
    field: str,
    max_flow_temp_register: int,
    max_value: float,
):
    """Test that the heating curve bases range from 15 °C to the maximum flow temperature."""

    remeha_modbus_unit.holding[672] = max_flow_temp_register

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        state = hass.states.get(f"number.remeha_modbus_test_hub_circa1_{field}")
        assert state is not None
        assert state.attributes[ATTR_MIN] == 15.0
        assert state.attributes[ATTR_MAX] == max_value
        # Without CP000 the zone falls back to a Limits member, which must not leak into HA.
        assert type(state.attributes[ATTR_MAX]) is float
        assert state.attributes[ATTR_STEP] == 0.5

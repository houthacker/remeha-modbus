"""Tests for select entities."""

from unittest.mock import MagicMock, patch

import pytest
from aio_remeha_modbus.gtw08.system_discovery_table import DeviceBoard, DeviceBoardType
from homeassistant.components.select.const import DOMAIN as SelectDomain
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations

from custom_components.remeha_modbus.const import DOMAIN
from custom_components.remeha_modbus.coordinator import RemehaUpdateCoordinator
from custom_components.remeha_modbus.errors import RemehaModbusError

from .conftest import setup_platform

# Entities are looked up by unique id, since their entity id depends on the translated name.
SILENT_MODE = "appliance_silent_mode"

BLOCKING_INPUT_SELECTS = [
    "blocking_input_1_logic",
    "blocking_input_1_configuration",
    "blocking_input_2_logic",
    "blocking_input_2_configuration",
]
REMOTE_CONTROL_SELECTS = [
    "modbus_mapping",
    "remote_control_type",
    "heat_demand_type",
]
COMMON_SELECTS = [SILENT_MODE, *BLOCKING_INPUT_SELECTS, *REMOTE_CONTROL_SELECTS]

CU_HW_SELECTS = [
    "digital_input_1_configuration",
    "digital_input_2_configuration",
    "digital_input_1_contact_logic",
    "digital_input_2_contact_logic",
]

DIGITAL_INPUT_CONFIGURATION_OPTIONS = ["off", "smart_grid", "release_compressor", "release_backup"]
CONTACT_LOGIC_OPTIONS = ["normally_open", "normally_closed"]
MODBUS_MAPPING_OPTIONS = ["default", "siemens_compatibility"]
REMOTE_CONTROL_TYPE_OPTIONS = [
    "remote_management_both",
    "remote_management_power",
    "remote_management_temperature",
    "monitoring_only",
]
REMOTE_HEAT_DEMAND_OPTIONS = ["none", "cooling_siemens", "heating_siemens", "heating", "cooling"]


def _entity_id(hass: HomeAssistant, unique_id: str) -> str:
    """Return the entity id of the select entity with the given unique id."""

    entity_id = er.async_get(hass).async_get_entity_id(SelectDomain, DOMAIN, unique_id)
    assert entity_id is not None

    return entity_id


def _assert_cu_hw_selects(hass: HomeAssistant, expect_cu_hw_selects: bool):
    """Assert which select entities have been added."""

    entity_registry = er.async_get(hass)

    for unique_id in COMMON_SELECTS:
        assert hass.states.get(_entity_id(hass, unique_id)) is not None

    for unique_id in CU_HW_SELECTS:
        entity_id = entity_registry.async_get_entity_id(SelectDomain, DOMAIN, unique_id)
        if expect_cu_hw_selects:
            assert entity_id is not None
            assert hass.states.get(entity_id) is not None
        else:
            assert entity_id is None


async def test_cu_hw_selects_not_added(
    hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit
):
    """Test that the digital input selects are not added if the mainboard is not CU_HW."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        coordinator: RemehaUpdateCoordinator = mock_config_entry.runtime_data["coordinator"]
        mainboard: DeviceBoard = coordinator.get_mainboard()
        assert mainboard.board_category is not None
        assert mainboard.board_category.type is not DeviceBoardType.CU_HW

        assert len(hass.states.async_all(domain_filter=SelectDomain)) == len(COMMON_SELECTS)
        _assert_cu_hw_selects(hass, expect_cu_hw_selects=False)


@pytest.mark.parametrize(
    "mainboards",
    [
        pytest.param([], id="no_mainboard"),
        pytest.param([MagicMock(spec=DeviceBoard, board_category=None)], id="no_category"),
    ],
)
@pytest.mark.parametrize("remeha_modbus_unit", ["azorra_ace_store.json"], indirect=True)
async def test_cu_hw_selects_not_added_without_mainboard_category(
    hass: HomeAssistant,
    remeha_api,
    mock_config_entry,
    remeha_modbus_unit,
    mainboards: list[DeviceBoard],
):
    """Test that the digital input selects are not added if the mainboard type is unknown."""

    with (
        patch(
            "aio_remeha_modbus.gtw08.GTW08",
            new=lambda *args, **kwargs: remeha_api,
        ),
        patch(
            "custom_components.remeha_modbus.coordinator.RemehaUpdateCoordinator.get_devices",
            return_value=mainboards,
        ),
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        assert len(hass.states.async_all(domain_filter=SelectDomain)) == (
            len(COMMON_SELECTS) if mainboards else 0
        )
        if mainboards:
            # No entities are added if no mainboard exists
            _assert_cu_hw_selects(hass, expect_cu_hw_selects=False)


@pytest.mark.parametrize("remeha_modbus_unit", ["azorra_ace_store.json"], indirect=True)
async def test_cu_hw_selects(
    hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit
):
    """Test the digital input selects of a heat pump boiler (CU_HW mainboard)."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        coordinator: RemehaUpdateCoordinator = mock_config_entry.runtime_data["coordinator"]
        mainboard: DeviceBoard = coordinator.get_mainboard()
        assert mainboard.board_category is not None
        assert mainboard.board_category.type is DeviceBoardType.CU_HW

        assert len(hass.states.async_all(domain_filter=SelectDomain)) == len(COMMON_SELECTS) + len(
            CU_HW_SELECTS
        )
        _assert_cu_hw_selects(hass, expect_cu_hw_selects=True)

        # Registers 9009 and 9010 are 0 in the fixture, registers 9011 and 9012 are NaN (0xff).
        for unique_id, expected_state, expected_options in [
            (CU_HW_SELECTS[0], "off", DIGITAL_INPUT_CONFIGURATION_OPTIONS),
            (CU_HW_SELECTS[1], "off", DIGITAL_INPUT_CONFIGURATION_OPTIONS),
            (CU_HW_SELECTS[2], STATE_UNKNOWN, CONTACT_LOGIC_OPTIONS),
            (CU_HW_SELECTS[3], STATE_UNKNOWN, CONTACT_LOGIC_OPTIONS),
        ]:
            state = hass.states.get(_entity_id(hass, unique_id))
            assert state is not None
            assert state.state == expected_state
            assert state.attributes["options"] == expected_options


@pytest.mark.parametrize(
    ("unique_id", "option"),
    [
        (CU_HW_SELECTS[0], "smart_grid"),
        (CU_HW_SELECTS[1], "release_backup"),
        (CU_HW_SELECTS[2], "normally_closed"),
        (CU_HW_SELECTS[3], "normally_open"),
        (BLOCKING_INPUT_SELECTS[0], "closed"),
        (BLOCKING_INPUT_SELECTS[1], "smart_grid_ready"),
        (BLOCKING_INPUT_SELECTS[2], "closed"),
        (BLOCKING_INPUT_SELECTS[3], "ch_blocking"),
    ],
)
@pytest.mark.parametrize("remeha_modbus_unit", ["azorra_ace_store.json"], indirect=True)
async def test_cu_hw_select_option(
    hass: HomeAssistant,
    *,
    remeha_api,
    mock_config_entry,
    remeha_modbus_unit,
    unique_id: str,
    option: str,
):
    """Test selecting an option on the digital input selects."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        entity_id = _entity_id(hass, unique_id)
        await hass.services.async_call(
            domain=SelectDomain,
            service="select_option",
            service_data={"entity_id": entity_id, "option": option},
            blocking=True,
        )

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == option

        # The option must have been written to the appliance.
        coordinator: RemehaUpdateCoordinator = mock_config_entry.runtime_data["coordinator"]
        await coordinator.async_refresh()
        coordinator.async_update_listeners()
        await hass.async_block_till_done()

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == option


@pytest.mark.parametrize("remeha_modbus_unit", ["azorra_ace_store.json"], indirect=True)
async def test_cu_hw_select_invalid_option(
    hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit
):
    """Test that selecting an unsupported option is rejected."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        entity_id = _entity_id(hass, CU_HW_SELECTS[0])
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                domain=SelectDomain,
                service="select_option",
                service_data={"entity_id": entity_id, "option": "normally_open"},
                blocking=True,
            )

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == "off"


@pytest.mark.parametrize("remeha_modbus_unit", ["azorra_ace_store.json"], indirect=True)
async def test_remote_control_select_states(
    hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit
):
    """Test the initial states and options of the remote control selects."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        # The fixture does not define registers 12, 258 and 259, so they read as 0.
        for unique_id, expected_state, expected_options in [
            (REMOTE_CONTROL_SELECTS[0], "default", MODBUS_MAPPING_OPTIONS),
            (REMOTE_CONTROL_SELECTS[1], "remote_management_both", REMOTE_CONTROL_TYPE_OPTIONS),
            (REMOTE_CONTROL_SELECTS[2], "none", REMOTE_HEAT_DEMAND_OPTIONS),
        ]:
            state = hass.states.get(_entity_id(hass, unique_id))
            assert state is not None
            assert state.state == expected_state
            assert state.attributes["options"] == expected_options


@pytest.mark.parametrize(
    ("unique_id", "option"),
    [
        (REMOTE_CONTROL_SELECTS[0], "siemens_compatibility"),
        (REMOTE_CONTROL_SELECTS[1], "monitoring_only"),
        (REMOTE_CONTROL_SELECTS[2], "heating"),
    ],
)
@pytest.mark.parametrize("remeha_modbus_unit", ["azorra_ace_store.json"], indirect=True)
async def test_remote_control_select_option(
    hass: HomeAssistant,
    *,
    remeha_api,
    mock_config_entry,
    remeha_modbus_unit,
    unique_id: str,
    option: str,
):
    """Test selecting an option on the remote control selects."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        entity_id = _entity_id(hass, unique_id)
        await hass.services.async_call(
            domain=SelectDomain,
            service="select_option",
            service_data={"entity_id": entity_id, "option": option},
            blocking=True,
        )

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == option

        # The option must have been written to the appliance.
        coordinator: RemehaUpdateCoordinator = mock_config_entry.runtime_data["coordinator"]
        await coordinator.async_refresh()
        coordinator.async_update_listeners()
        await hass.async_block_till_done()

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == option


@pytest.mark.parametrize("remeha_modbus_unit", ["azorra_ace_store.json"], indirect=True)
async def test_heat_demand_type_availability_follows_remote_control_type(
    hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit
):
    """Test that heat_demand_type is unavailable while the remote control type is monitoring_only."""

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        heat_demand_id = _entity_id(hass, REMOTE_CONTROL_SELECTS[2])
        control_type_id = _entity_id(hass, REMOTE_CONTROL_SELECTS[1])

        # The fixture reads as remote_management_both, so heat_demand_type is available.
        state = hass.states.get(heat_demand_id)
        assert state is not None
        assert state.state == "none"

        await hass.services.async_call(
            domain=SelectDomain,
            service="select_option",
            service_data={"entity_id": control_type_id, "option": "monitoring_only"},
            blocking=True,
        )
        await hass.async_block_till_done()

        # Switching to monitoring_only makes heat_demand_type unavailable.
        state = hass.states.get(heat_demand_id)
        assert state is not None
        assert state.state == STATE_UNAVAILABLE

        await hass.services.async_call(
            domain=SelectDomain,
            service="select_option",
            service_data={"entity_id": control_type_id, "option": "remote_management_both"},
            blocking=True,
        )
        await hass.async_block_till_done()

        # Switching back makes it available again.
        state = hass.states.get(heat_demand_id)
        assert state is not None
        assert state.state == "none"


@pytest.mark.parametrize("remeha_modbus_unit", ["azorra_ace_store.json"], indirect=True)
async def test_remote_control_select_setter_error(
    hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit
):
    """Test that a rejected write is reported as an invalid option."""

    # The setter is captured by the entity during setup, so patch it before setting up the platform.
    with (
        patch.object(
            remeha_api.main_control_monitoring,
            "async_set_heat_demand_type",
            side_effect=ValueError,
        ),
        patch(
            "custom_components.remeha_modbus.GTW08",
            new=lambda *args, **kwargs: remeha_api,
        ),
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        entity_id = _entity_id(hass, REMOTE_CONTROL_SELECTS[2])
        with pytest.raises(RemehaModbusError):
            await hass.services.async_call(
                domain=SelectDomain,
                service="select_option",
                service_data={"entity_id": entity_id, "option": "heating"},
                blocking=True,
            )

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == "none"


@pytest.mark.parametrize("language", ["en", "de", "nl", "zh-Hant"])
@pytest.mark.parametrize("remeha_modbus_unit", ["azorra_ace_store.json"], indirect=True)
async def test_select_translations(
    hass: HomeAssistant, remeha_api, mock_config_entry, remeha_modbus_unit, language: str
):
    """Test that the name and every option of each select entity is translated."""

    await hass.config.async_update(language=language)

    with patch(
        "aio_remeha_modbus.gtw08.GTW08",
        new=lambda *args, **kwargs: remeha_api,
    ):
        await setup_platform(
            hass=hass, config_entry=mock_config_entry, remeha_modbus_unit=remeha_modbus_unit
        )
        await hass.async_block_till_done()

        translations = await async_get_translations(hass, language, "entity", {DOMAIN})
        entity_registry = er.async_get(hass)

        missing: list[str] = []
        for unique_id in [*COMMON_SELECTS, *CU_HW_SELECTS]:
            entity_id = _entity_id(hass, unique_id)
            entry = entity_registry.async_get(entity_id)
            state = hass.states.get(entity_id)
            assert entry is not None
            assert entry.translation_key is not None
            assert state is not None

            prefix = f"component.{DOMAIN}.entity.{SelectDomain}.{entry.translation_key}"
            missing.extend(
                key
                for key in [
                    f"{prefix}.name",
                    *(f"{prefix}.state.{option}" for option in state.attributes["options"]),
                ]
                if key not in translations
            )

            # The entity name must be the translated name.
            name = translations.get(f"{prefix}.name")
            assert state.attributes["friendly_name"] == f"Remeha Modbus test_hub {name}"

        assert missing == []

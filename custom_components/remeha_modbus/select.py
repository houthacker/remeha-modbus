"""Platform for select entities in the Remeha Modbus integration."""

import logging
from collections.abc import Callable
from enum import Enum
from functools import cached_property
from types import CoroutineType
from typing import Any, override

from aio_remeha_modbus.gtw08 import GTW08
from aio_remeha_modbus.gtw08.appliance import (
    BlockingInputActivation,
    BlockingInputSetting,
    DIContactLogicConfiguration,
    DigitalInputConfiguration,
    SilentMode,
)
from aio_remeha_modbus.gtw08.main_control_monitoring import (
    ModbusMapping,
    RemoteControlType,
    RemoteHeatDemandType,
)
from aio_remeha_modbus.gtw08.system_discovery_table import DeviceBoard, DeviceBoardType
from homeassistant.components.select import SelectEntity
from homeassistant.components.select.const import DOMAIN as SelectDomain
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from custom_components.remeha_modbus.const import DOMAIN, ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID
from custom_components.remeha_modbus.coordinator import RemehaUpdateCoordinator
from custom_components.remeha_modbus.errors import RemehaModbusError
from custom_components.remeha_modbus.helpers.entities import EntityHandle

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Create the select entities based on the given config entry."""

    api: GTW08 = entry.runtime_data["api"]
    coordinator: RemehaUpdateCoordinator = entry.runtime_data["coordinator"]
    mainboard: DeviceBoard = coordinator.get_mainboard()
    parent_device_id: int = mainboard.id

    entities = [
        RemehaSelectEntity(
            api=api,
            coordinator=coordinator,
            parent_device_id=parent_device_id,
            name="appliance_silent_mode",
            options=SilentMode,
            get_current_option_func=lambda a: a.appliance.silent_mode,
            set_current_option_func=api.appliance.async_set_silent_mode,
        ),
        RemehaSelectEntity(
            api=api,
            coordinator=coordinator,
            parent_device_id=parent_device_id,
            name="blocking_input_1_logic",
            options=BlockingInputActivation,
            get_current_option_func=lambda a: a.appliance.blocking_input_1_activation,
            set_current_option_func=api.appliance.async_set_blocking_input_1_activation,
        ),
        RemehaSelectEntity(
            api=api,
            coordinator=coordinator,
            parent_device_id=parent_device_id,
            name="blocking_input_1_configuration",
            options=BlockingInputSetting,
            get_current_option_func=lambda a: a.appliance.blocking_input_1_setting,
            set_current_option_func=api.appliance.async_set_blocking_input_1_setting,
        ),
        RemehaSelectEntity(
            api=api,
            coordinator=coordinator,
            parent_device_id=parent_device_id,
            name="blocking_input_2_logic",
            options=BlockingInputActivation,
            get_current_option_func=lambda a: a.appliance.blocking_input_2_activation,
            set_current_option_func=api.appliance.async_set_blocking_input_2_activation,
        ),
        RemehaSelectEntity(
            api=api,
            coordinator=coordinator,
            parent_device_id=parent_device_id,
            name="blocking_input_2_configuration",
            options=BlockingInputSetting,
            get_current_option_func=lambda a: a.appliance.blocking_input_2_setting,
            set_current_option_func=api.appliance.async_set_blocking_input_2_setting,
        ),
        RemehaSelectEntity(
            api=api,
            coordinator=coordinator,
            parent_device_id=parent_device_id,
            name="rc_modbus_mapping",
            options=ModbusMapping,
            get_current_option_func=lambda a: a.main_control_monitoring.rc_modbus_mapping,
            set_current_option_func=api.main_control_monitoring.async_set_rc_modbus_mapping,
        ),
        RemehaSelectEntity(
            api=api,
            coordinator=coordinator,
            parent_device_id=parent_device_id,
            name=ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID,
            options=RemoteControlType,
            get_current_option_func=lambda a: a.main_control_monitoring.rc_remote_control_type,
            set_current_option_func=api.main_control_monitoring.async_set_rc_remote_control_type,
        ),
        RemehaSelectEntity(
            api=api,
            coordinator=coordinator,
            parent_device_id=parent_device_id,
            name="rc_heat_demand",
            options=RemoteHeatDemandType,
            get_current_option_func=lambda a: a.main_control_monitoring.rc_heat_demand,
            set_current_option_func=api.main_control_monitoring.async_set_rc_heat_demand,
            availability_func=lambda a: (
                a.main_control_monitoring.rc_remote_control_type
                is not RemoteControlType.MONITORING_ONLY
            ),
            dependent_entity=EntityHandle(
                SelectDomain, DOMAIN, ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID
            ),
        ),
    ]

    # Add select entities that are only available on CU_HW boards
    if mainboard.board_category and mainboard.board_category.type is DeviceBoardType.CU_HW:
        entities += [
            RemehaSelectEntity(
                api=api,
                coordinator=coordinator,
                parent_device_id=parent_device_id,
                name="digital_input_1_configuration",
                options=DigitalInputConfiguration,
                get_current_option_func=lambda a: a.appliance.digital_input_1_configuration,
                set_current_option_func=api.appliance.async_set_digital_input_1_configuration,
            ),
            RemehaSelectEntity(
                api=api,
                coordinator=coordinator,
                parent_device_id=parent_device_id,
                name="digital_input_2_configuration",
                options=DigitalInputConfiguration,
                get_current_option_func=lambda a: a.appliance.digital_input_2_configuration,
                set_current_option_func=api.appliance.async_set_digital_input_2_configuration,
            ),
            RemehaSelectEntity(
                api=api,
                coordinator=coordinator,
                parent_device_id=parent_device_id,
                name="digital_input_1_contact_logic",
                options=DIContactLogicConfiguration,
                get_current_option_func=lambda a: a.appliance.digital_input_1_contact_logic,
                set_current_option_func=api.appliance.async_set_digital_input_1_contact_logic,
            ),
            RemehaSelectEntity(
                api=api,
                coordinator=coordinator,
                parent_device_id=parent_device_id,
                name="digital_input_2_contact_logic",
                options=DIContactLogicConfiguration,
                get_current_option_func=lambda a: a.appliance.digital_input_2_contact_logic,
                set_current_option_func=api.appliance.async_set_digital_input_2_contact_logic,
            ),
        ]

    async_add_entities(entities)


class RemehaSelectEntity[E: Enum](CoordinatorEntity[RemehaUpdateCoordinator], SelectEntity):
    """Super class for select entities."""

    _attr_has_entity_name = True

    def __init__(
        self,
        *,
        api: GTW08,
        coordinator: RemehaUpdateCoordinator,
        parent_device_id: int | None,
        name: str,
        options: type[E],
        get_current_option_func: Callable[[GTW08], E | None],
        set_current_option_func: Callable[[E], CoroutineType[Any, Any, None]],
        availability_func: Callable[[GTW08], bool] | None = None,
        dependent_entity: EntityHandle | None = None,
    ):
        """Create a new select entity."""

        super().__init__(coordinator=coordinator)

        if parent_device_id is None:
            _LOGGER.warning("Select entity [%s] not linked to a parent device.", name)

        self._parent_device_id = parent_device_id
        self._enum_type = options
        self._getter = get_current_option_func
        self._setter = set_current_option_func
        self._availability_func = availability_func
        self._dependent_entity = dependent_entity

        self._attr_unique_id = name
        self._attr_options = [e.name.lower() for e in options]
        self._attr_translation_key = name

        self._api = api

    @callback
    def _handle_dependent_entity_state_change(self, _) -> None:
        self.async_write_ha_state()

    @override
    async def async_added_to_hass(self) -> None:
        """Subscribe to updates of the dependent entity, if provided."""

        await super().async_added_to_hass()

        if self._dependent_entity is not None:
            registry = er.async_get(self.hass)
            entity_id = registry.async_get_entity_id(
                self._dependent_entity.domain,
                self._dependent_entity.platform,
                self._dependent_entity.unique_id,
            )

            assert isinstance(entity_id, str)

            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [entity_id], self._handle_dependent_entity_state_change
                )
            )

    @property
    @override
    def available(self) -> bool:
        """Whether this entity is available."""

        if self._availability_func is not None:
            return self._availability_func(self._api) and super().available

        return super().available

    @property
    @override
    def current_option(self) -> str | None:
        value = self._getter(self._api)
        return None if value is None else value.name.lower()

    @override
    async def async_select_option(self, option: str) -> None:
        if option not in self._attr_options or option not in [
            e.name.lower() for e in self._enum_type
        ]:
            raise RemehaModbusError(
                translation_domain=DOMAIN,
                translation_key="invalid_select_option",
                translation_placeholders={"option": option},
            )

        value = self._enum_type[option.upper()]

        try:
            await self._setter(value)

            self.async_write_ha_state()
        except ValueError as ex:
            raise RemehaModbusError(
                translation_domain=DOMAIN,
                translation_key="invalid_select_option",
                translation_placeholders={"option": option},
            ) from ex

    @cached_property
    def device_info(self) -> DeviceInfo | None:
        """Return information about the device this entity belongs to.

        Returns
            `DeviceInfo | None`: The device info, or `None` if this entity is not owned by any device.

        """

        if self._parent_device_id is None:
            return None

        device_instance: DeviceBoard | None = self.coordinator.get_device(id=self._parent_device_id)
        return (
            DeviceInfo(
                identifiers={(DOMAIN, str(device_instance.article_number))},
                hw_version=f"HW{device_instance.hardware_version[0]:02d}.{device_instance.hardware_version[1]:02d}",
                manufacturer="Remeha",
                model=str(device_instance.board_category),
                sw_version=f"SW{device_instance.software_version[0]:02d}.{device_instance.software_version[1]:02d}",
            )
            if device_instance is not None
            and device_instance.hardware_version is not None
            and device_instance.software_version is not None
            else None
        )

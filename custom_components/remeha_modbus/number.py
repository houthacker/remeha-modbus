"""Platform for number entities in the Remeha Modbus integration."""

import asyncio
import logging
from abc import ABC, abstractmethod
from functools import cached_property
from typing import override

from aio_remeha_modbus.gtw08 import GTW08
from aio_remeha_modbus.gtw08.climate_zone import ClimateZone
from aio_remeha_modbus.gtw08.const import Limits
from aio_remeha_modbus.gtw08.main_control_monitoring import RemoteControlType
from aio_remeha_modbus.gtw08.system_discovery_table import DeviceBoard
from homeassistant.components.number import NumberDeviceClass, NumberEntity
from homeassistant.components.select.const import DOMAIN as SelectDomain
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfRatio, UnitOfTemperature, UnitOfTime
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from custom_components.remeha_modbus.const import (
    DOMAIN,
    ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID,
    TEMPERATURE_STEP,
)
from custom_components.remeha_modbus.coordinator import RemehaUpdateCoordinator
from custom_components.remeha_modbus.helpers.entities import EntityHandle

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add all Remeha Modbus number entities based on the given config entry."""

    api: GTW08 = entry.runtime_data["api"]
    coordinator: RemehaUpdateCoordinator = entry.runtime_data["coordinator"]

    entities: list[NumberEntity] = []

    # TODO Is this the correct parent device board?
    mainboard: DeviceBoard = coordinator.get_mainboard()
    entities += [
        PowerSetpointOverride(
            api,
            coordinator,
            mainboard.id,
            EntityHandle(SelectDomain, DOMAIN, ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID),
        ),
        HeatingFlowSetpointOverride(
            api,
            coordinator,
            mainboard.id,
            EntityHandle(SelectDomain, DOMAIN, ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID),
        ),
        CoolingFlowSetpointOverride(
            api,
            coordinator,
            mainboard.id,
            EntityHandle(SelectDomain, DOMAIN, ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID),
        ),
        RemehaSummerWinterNumber(api, coordinator, mainboard.id),
        RemehaNeutralBandNumber(api, coordinator, mainboard.id),
        RemehaBivalentTemperature(api, coordinator, mainboard.id),
        RemehaCompressorMinTemperature(api, coordinator, mainboard.id),
        MinChBeforeDhw(api, coordinator, mainboard.id),
        MaxDhwProductionTime(api, coordinator, mainboard.id),
        RemehaChBackupDelay(api, coordinator, mainboard.id),
    ]

    dhw_climates: list[ClimateZone] = coordinator.get_climates(lambda c: c.is_domestic_hot_water())
    if dhw_climates:
        entities += [DhwHysteresisEntity(api, coordinator, climate.id) for climate in dhw_climates]
    else:
        _LOGGER.debug("No DHW zones found, skipping Number entities belonging to a DHW zone.")

    entities += [
        entity_type(api, coordinator, climate.id)
        for climate in coordinator.get_climates(lambda c: c.is_central_heating())
        for entity_type in (HeatingCurveSlope, HeatingCurveBaseComfort, HeatingCurveBaseReduced)
    ]

    async_add_entities(entities)


class RemehaNumberEntity(CoordinatorEntity[RemehaUpdateCoordinator], NumberEntity, ABC):
    """A generic number entity."""

    def __init__(
        self,
        api: GTW08,
        coordinator: RemehaUpdateCoordinator,
        dependent_entity: EntityHandle | None = None,
    ):
        """Create a new number entity."""

        super().__init__(coordinator)

        self._api: GTW08 = api
        self._dependent_entity = dependent_entity

    @callback
    def _handle_dependent_entity_state_change(self, _) -> None:
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        """Subscribe to dependent entity updates if one was provided."""

        await super().async_added_to_hass()

        if self._dependent_entity is not None:
            entity_id = await self._async_dependent_entity_id(self._dependent_entity)
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [entity_id], self._handle_dependent_entity_state_change
                )
            )

    async def _async_dependent_entity_id(self, handle: EntityHandle) -> str:
        """Return the entity id of the entity described by `handle`.

        Platforms are set up concurrently, so the dependent entity may not be
        registered yet when this entity is added.
        """

        registry = er.async_get(self.hass)

        def lookup() -> str | None:
            return registry.async_get_entity_id(handle.domain, handle.platform, handle.unique_id)

        if (entity_id := lookup()) is not None:
            return entity_id

        future: asyncio.Future[str] = self.hass.loop.create_future()

        @callback
        def _handle_registry_update(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
            if event.data["action"] != "create" or future.done():
                return
            if (entity_id := lookup()) is not None:
                future.set_result(entity_id)

        remove_listener = self.hass.bus.async_listen(
            er.EVENT_ENTITY_REGISTRY_UPDATED, _handle_registry_update
        )

        # The dependent entity may have been registered between the lookup above
        # and the subscription.
        if (entity_id := lookup()) is not None:
            remove_listener()
            return entity_id

        try:
            return await future
        finally:
            remove_listener()

    @abstractmethod
    def get_owning_device(self) -> int | None:
        """Return the id of the owning device."""

    @cached_property
    def device_info(self) -> DeviceInfo | None:
        """Return information about the device this instance belongs to.

        Returns
            `DeviceInfo | None`: The device info, or `None` if this instance is not owned by any device.

        """

        owning_device = self.get_owning_device()
        if owning_device is None:
            return None

        device_instance: DeviceBoard | None = self.coordinator.get_device(id=owning_device)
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


class RemehaApplianceNumberEntity(RemehaNumberEntity):
    """A number entity that resides on the appliance level."""

    def __init__(
        self,
        api: GTW08,
        coordinator: RemehaUpdateCoordinator,
        owning_device_id: int | None,
        dependent_entity: EntityHandle | None = None,
    ):
        """Create a new appliance-level number entity."""

        super().__init__(api, coordinator, dependent_entity)

        self._owning_device_id = owning_device_id

    @override
    def get_owning_device(self) -> int | None:
        return self._owning_device_id


class RemehaZonedNumberEntity(RemehaNumberEntity):
    """A number entity belonging to a climate zone."""

    def __init__(
        self,
        api: GTW08,
        coordinator: RemehaUpdateCoordinator,
        zone_id: int,
        dependent_entity: EntityHandle | None = None,
    ):
        """Create a new zoned number entity."""

        super().__init__(api, coordinator, dependent_entity)

        self._zone_id = zone_id

    @property
    def _zone(self) -> ClimateZone:
        """Return the modbus climate zone."""
        zone = self.coordinator.get_climate(self._zone_id)
        assert zone is not None

        return zone

    @override
    def get_owning_device(self) -> int | None:
        return self._zone.owning_device


class DhwHysteresisEntity(RemehaZonedNumberEntity):
    """Hysteresis entity linked to a RemehaDhwClimate."""

    _attr_has_entity_name = True
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_max_value = float(Limits.HYSTERESIS_MAX_TEMP)
    _attr_native_min_value = float(Limits.HYSTERESIS_MIN_TEMP)
    _attr_native_step = TEMPERATURE_STEP
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_should_poll = False
    _attr_translation_key = "dhw_hysteresis"

    def __init__(
        self,
        api: GTW08,
        coordinator: RemehaUpdateCoordinator,
        zone_id: int,
        dependent_entity: EntityHandle | None = None,
    ):
        """Create a new DHW hysteresis entity."""

        super().__init__(api, coordinator, zone_id, dependent_entity)

        self._attr_unique_id = f"dhw_zone_{zone_id}_hysteresis"

    @property
    def native_value(self) -> float | None:
        """Return the current hysteris."""

        return self._zone.dhw_calorifier_hysteresis

    async def async_set_native_value(self, value: float) -> None:
        """Update the current hysteris value."""

        zone: ClimateZone = self._zone
        await zone.async_set_dhw_calorifier_hysteresis(value)
        self.async_write_ha_state()


class PowerSetpointOverride(RemehaApplianceNumberEntity):
    """Entity to configure the power percentage for external remote control."""

    _attr_has_entity_name = True
    _attr_device_class = NumberDeviceClass.POWER_FACTOR
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfRatio.PERCENTAGE
    _attr_should_poll = False
    _attr_translation_key = "power_setpoint_override"

    def __init__(
        self,
        api: GTW08,
        coordinator: RemehaUpdateCoordinator,
        owning_device_id: int | None,
        dependent_entity: EntityHandle | None = None,
    ):
        """Create a power setpoint entity."""

        super().__init__(api, coordinator, owning_device_id, dependent_entity)

        self._attr_unique_id = "power_setpoint_override"

    @property
    def available(self) -> bool:
        """Whether this entity is available.

        This entity is unavailable when `select.rc_remote_control_type`
        is `MONITORING_ONLY`.
        """

        return (
            self.coordinator.get_main_control_monitoring().rc_remote_control_type
            is not RemoteControlType.MONITORING_ONLY
            and super().available
        )

    @property
    def native_value(self) -> float | None:
        """Return the power setpoint as a percentage."""

        return self.coordinator.get_main_control_monitoring().rc_heat_demand_power_setpoint

    @override
    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.coordinator.get_main_control_monitoring().async_set_rc_heat_demand_power_setpoint(
                int(value)
            )
            self.async_write_ha_state()
        except ValueError as ex:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="value_not_an_int_percentage",
                translation_placeholders={"value": str(value)},
            ) from ex


class HeatingFlowSetpointOverride(RemehaApplianceNumberEntity):
    """Entity to override the CH heating flow temperature."""

    _attr_has_entity_name = True
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_min_value = 20
    _attr_native_max_value = 70
    _attr_native_step = TEMPERATURE_STEP
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_should_poll = False
    _attr_translation_key = "heating_flow_setpoint_override"

    def __init__(
        self,
        api: GTW08,
        coordinator: RemehaUpdateCoordinator,
        owning_device_id: int | None,
        dependent_entity: EntityHandle | None = None,
    ):
        """Create a heating setpoint entity."""

        super().__init__(api, coordinator, owning_device_id, dependent_entity)

        self._attr_unique_id = "heating_flow_setpoint_override"

    @property
    def available(self) -> bool:
        """Whether this entity is available.

        This entity is unavailable when `select.rc_remote_control_type`
        is `MONITORING_ONLY`.
        """

        return (
            self.coordinator.get_main_control_monitoring().rc_remote_control_type
            is not RemoteControlType.MONITORING_ONLY
            and super().available
        )

    @property
    def native_value(self) -> float | None:
        """Return the heating setpoint."""

        return self.coordinator.get_main_control_monitoring().rc_heat_demand_heating_setpoint

    @override
    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.get_main_control_monitoring().async_set_rc_heat_demand_heating_setpoint(
            int(value)
        )
        self.async_write_ha_state()


class CoolingFlowSetpointOverride(RemehaApplianceNumberEntity):
    """Entity to override the CH cooling flow temperature."""

    _attr_has_entity_name = True
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_min_value = 11
    _attr_native_max_value = 23
    _attr_native_step = TEMPERATURE_STEP
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_should_poll = False
    _attr_translation_key = "cooling_flow_setpoint_override"

    def __init__(
        self,
        api: GTW08,
        coordinator: RemehaUpdateCoordinator,
        owning_device_id: int | None,
        dependent_entity: EntityHandle | None = None,
    ):
        """Create a cooling setpoint entity."""

        super().__init__(api, coordinator, owning_device_id, dependent_entity)

        self._attr_unique_id = "cooling_flow_setpoint_override"

    @property
    def available(self) -> bool:
        """Whether this entity is available.

        This entity is unavailable when `select.rc_remote_control_type`
        is `MONITORING_ONLY`.
        """

        return (
            self.coordinator.get_main_control_monitoring().rc_remote_control_type
            is not RemoteControlType.MONITORING_ONLY
            and super().available
        )

    @property
    def native_value(self) -> float | None:
        """Return the cooling setpoint."""

        return self.coordinator.get_main_control_monitoring().rc_heat_demand_cooling_setpoint

    @override
    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.get_main_control_monitoring().async_set_rc_heat_demand_cooling_setpoint(
            int(value)
        )
        self.async_write_ha_state()


class MinChBeforeDhw(RemehaApplianceNumberEntity):
    """Entity to configure the minimum (central) heating time before DHW production."""

    _attr_has_entity_name = True
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_min_value = 0
    _attr_native_max_value = 10
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_should_poll = False
    _attr_translation_key = "min_time_between_dhw_productions"

    def __init__(
        self, api: GTW08, coordinator: RemehaUpdateCoordinator, owning_device_id: int | None
    ):
        """Create a min-heating before DHW production entity."""

        super().__init__(api, coordinator, owning_device_id)

        self._attr_unique_id = "min_time_between_dhw_productions"

    @property
    def native_value(self) -> float | None:
        """Return the minimum heating time between DHW productions (parameter DP048)."""

        return self.coordinator.get_appliance().min_time_between_dhw_productions

    @override
    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.coordinator.get_appliance().async_set_min_time_between_dhw_productions(value)
            self.async_write_ha_state()
        except ValueError as ex:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="value_not_an_int",
                translation_placeholders={"value": str(value)},
            ) from ex


class MaxDhwProductionTime(RemehaApplianceNumberEntity):
    """Entity to configure the maximum time allowed for DHW production."""

    _attr_has_entity_name = True
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_min_value = 1
    _attr_native_max_value = 10
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_should_poll = False
    _attr_translation_key = "max_dhw_production_time"

    def __init__(
        self, api: GTW08, coordinator: RemehaUpdateCoordinator, owning_device_id: int | None
    ):
        """Create a max DHW production time entity."""

        super().__init__(api, coordinator, owning_device_id)

        self._attr_unique_id = "max_dhw_production_time"

    @property
    def native_value(self) -> float | None:
        """Return the maximum DHW production time in hours (parameter DP047)."""

        return self.coordinator.get_appliance().max_dhw_production_time

    @override
    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.coordinator.get_appliance().async_set_max_dhw_production_time(value)
            self.async_write_ha_state()
        except ValueError as ex:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="value_not_an_int",
                translation_placeholders={"value": str(value)},
            ) from ex


class RemehaChBackupDelay(RemehaApplianceNumberEntity):
    """Entity to configure the backup delay in CH heating mode."""

    _attr_has_entity_name = True
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_min_value = 0
    _attr_native_max_value = 600
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_should_poll = False
    _attr_translation_key = "starting_delay_ch_backup"

    def __init__(
        self, api: GTW08, coordinator: RemehaUpdateCoordinator, owning_device_id: int | None
    ):
        """Create a CH backup delay entity."""

        super().__init__(api, coordinator, owning_device_id)

        self._attr_unique_id = "starting_delay_ch_backup"

    @property
    def native_value(self) -> float | None:
        """Return the backup delay in CH heating mode (parameter HP030)."""

        return self.coordinator.get_appliance().starting_delay_ch_backup

    @override
    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.coordinator.get_appliance().async_set_starting_delay_ch_backup(value)
            self.async_write_ha_state()
        except ValueError as ex:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="value_not_an_int",
                translation_placeholders={"value": str(value)},
            ) from ex


class RemehaBivalentTemperature(RemehaApplianceNumberEntity):
    """Number entity to hold the outside temperature above which the backup generator is blocked."""

    _attr_has_entity_name = True
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_min_value = -10.0
    _attr_native_max_value = 20.0
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_should_poll = False
    _attr_translation_key = "bivalent_temperature"

    def __init__(
        self, api: GTW08, coordinator: RemehaUpdateCoordinator, owning_device_id: int | None
    ):
        """Create a bivalent temperature entity."""

        super().__init__(api, coordinator, owning_device_id)

        self._attr_unique_id = "bivalent_temperature"

    @property
    def native_value(self) -> float | None:
        """Return the bivalent temperature (parameter HP000)."""

        return self.coordinator.get_appliance().bivalent_temperature

    @override
    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.coordinator.get_appliance().async_set_bivalent_temperature(value)
            self.async_write_ha_state()
        except ValueError as ex:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="value_not_an_int",
                translation_placeholders={"value": str(value)},
            ) from ex


class RemehaCompressorMinTemperature(RemehaApplianceNumberEntity):
    """Number entity to hold the minimum outside temperature below which the heat pump compressor is stopped."""

    _attr_has_entity_name = True
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_min_value = -20.0
    _attr_native_max_value = 5.0
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_should_poll = False
    _attr_translation_key = "compressor_min_temperature"

    def __init__(
        self, api: GTW08, coordinator: RemehaUpdateCoordinator, owning_device_id: int | None
    ):
        """Create a bivalent temperature entity."""

        super().__init__(api, coordinator, owning_device_id)

        self._attr_unique_id = "compressor_min_temperature"

    @property
    def native_value(self) -> float | None:
        """Return the minimum outside temperature before the compressor is stopped (parameter HP051)."""

        return self.coordinator.get_appliance().heat_pump_compressor_min_temperature

    @override
    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.coordinator.get_appliance().async_set_heat_pump_compressor_min_temperature(
                value
            )
            self.async_write_ha_state()
        except ValueError as ex:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="value_not_an_int",
                translation_placeholders={"value": str(value)},
            ) from ex


class RemehaSummerWinterNumber(RemehaApplianceNumberEntity):
    """Number entity for the summer/winter outdoor temperature threshold (parameter AP073).

    Above this outside temperature the appliance switches to summer mode and stops heating.
    """

    _attr_has_entity_name = True
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_min_value = 10.0
    _attr_native_max_value = 30.5
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = "°C"
    _attr_should_poll = False
    _attr_translation_key = "summer_winter_threshold"

    def __init__(
        self, api: GTW08, coordinator: RemehaUpdateCoordinator, owning_device_id: int | None
    ):
        """Create a new summer/winter threshold entity."""

        super().__init__(api, coordinator, owning_device_id)

        self._attr_unique_id = "summer_winter"

    @property
    def native_value(self) -> float | None:
        """Return the current summer/winter threshold."""

        return self.coordinator.get_appliance().summer_winter

    async def async_set_native_value(self, value: float) -> None:
        """Update the summer/winter threshold."""

        await self.coordinator.get_appliance().async_set_summer_winter(value)
        self.async_write_ha_state()


class RemehaNeutralBandNumber(RemehaApplianceNumberEntity):
    """Number entity for the neutral band below the summer/winter limit (parameter AP075).

    Within this band the appliance neither heats nor cools (transition season).
    """

    _attr_has_entity_name = True
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_min_value = 0.0
    _attr_native_max_value = 20.0
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = "°C"
    _attr_should_poll = False
    _attr_translation_key = "neutral_band_summer_winter"

    def __init__(
        self, api: GTW08, coordinator: RemehaUpdateCoordinator, owning_device_id: int | None
    ):
        """Create a new neutral-band entity."""

        super().__init__(api, coordinator, owning_device_id)

        self._attr_unique_id = "neutral_band_summer_winter"

    @property
    def native_value(self) -> float | None:
        """Return the current neutral band."""

        return self.coordinator.get_appliance().neutral_band_summer_winter

    async def async_set_native_value(self, value: float) -> None:
        """Update the neutral band."""

        await self.coordinator.get_appliance().async_set_neutral_band_summer_winter(value)
        self.async_write_ha_state()


class RemehaHeatingCurveNumber(RemehaZonedNumberEntity):
    """Base class for the heating curve settings of a central heating zone."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _field: str

    def __init__(self, api: GTW08, coordinator: RemehaUpdateCoordinator, zone_id: int):
        """Create a new heating curve entity."""

        super().__init__(api, coordinator, zone_id)

        self._attr_unique_id = f"zone_{zone_id}_{self._field}"
        self._attr_translation_key = self._field
        self._attr_translation_placeholders = {"zone": self._zone.short_name or f"Zone {zone_id}"}

    @property
    def native_value(self) -> float | None:
        """Return the current value."""

        return getattr(self._zone, self._field)


class HeatingCurveSlope(RemehaHeatingCurveNumber):
    """Slope of the heating curve (parameter CP230)."""

    _field = "heating_curve_slope"
    _attr_native_min_value = 0.0
    _attr_native_max_value = 4.0
    _attr_native_step = 0.1

    async def async_set_native_value(self, value: float) -> None:
        """Update the current value."""

        await self._zone.async_set_heating_curve_slope(value)
        self.async_write_ha_state()


class RemehaHeatingCurveBaseNumber(RemehaHeatingCurveNumber):
    """Base temperature of the heating curve. 15 °C means off."""

    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_min_value = 15.0
    _attr_native_step = TEMPERATURE_STEP
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    @property
    def native_max_value(self) -> float:
        """Return the maximum flow temperature of the zone (parameter CP000), capped at 75 °C."""

        # The library refuses curve bases above 75 °C, whatever CP000 allows.
        return float(min(self._zone.max_temp, 75.0))


class HeatingCurveBaseComfort(RemehaHeatingCurveBaseNumber):
    """Base temperature of the heating curve in comfort mode (parameter CP210)."""

    _field = "heating_curve_base_comfort"

    async def async_set_native_value(self, value: float) -> None:
        """Update the current value."""

        await self._zone.async_set_heating_curve_base_comfort(value)
        self.async_write_ha_state()


class HeatingCurveBaseReduced(RemehaHeatingCurveBaseNumber):
    """Base temperature of the heating curve in reduced mode (parameter CP220)."""

    _field = "heating_curve_base_reduced"

    async def async_set_native_value(self, value: float) -> None:
        """Update the current value."""

        await self._zone.async_set_heating_curve_base_reduced(value)
        self.async_write_ha_state()

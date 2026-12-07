"""Coordinator for fetching modbus data of Remeha devices."""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, cast
from uuid import UUID

from aio_remeha_modbus.gtw08 import GTW08
from aio_remeha_modbus.gtw08.appliance import Appliance
from aio_remeha_modbus.gtw08.climate_zone import (
    ClimateZone,
    ClimateZoneType,
)
from aio_remeha_modbus.gtw08.const import (
    BoilerConfiguration,
    BoilerEnergyLabel,
    ClimateZoneScheduleId,
    PVSystem,
    PVSystemOrientation,
    Weekday,
)
from aio_remeha_modbus.gtw08.const import UnitOfTemperature as RemehaUnitOfTemperature
from aio_remeha_modbus.gtw08.errors import (
    DiscoveryTableCorruptedError,
    InvalidZoneSchedule,
)
from aio_remeha_modbus.gtw08.main_control_monitoring import MainControlMonitoring
from aio_remeha_modbus.gtw08.schedule import (
    HourlyForecast,
    WeatherForecast,
    generate_dhw_day_schedule,
)
from aio_remeha_modbus.gtw08.system_discovery_table import DeviceBoard
from dateutil.parser import parse
from homeassistant.components.switch.const import DOMAIN as SwitchPlatform
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from modbus_connection.exceptions import ModbusError

from custom_components.remeha_modbus.api.store import RemehaModbusStorage, WaitingListEntry
from custom_components.remeha_modbus.blend.scheduler.const import (
    SchedulerLinkView,
    ScheduleUpdate,
    ZoneScheduleUID,
)
from custom_components.remeha_modbus.blend.scheduler.helpers import get_updated_dhw_schedules
from custom_components.remeha_modbus.const import (
    DHW_BOILER_CONFIG_SECTION,
    DHW_BOILER_ENERGY_LABEL,
    DHW_BOILER_HEAT_LOSS_RATE,
    DHW_BOILER_VOLUME,
    DOMAIN,
    ISSUE_DISCOVERY_TABLE_CORRUPTED,
    ISSUE_DISCOVERY_TABLE_CORRUPTED_LEARN_MORE_URL,
    ISSUE_INVALID_ZONE_SCHEDULE,
    ISSUE_TRACKER_URL,
    PV_ANNUAL_EFFICIENCY_DECREASE,
    PV_CONFIG_SECTION,
    PV_INSTALLATION_DATE,
    PV_NOMINAL_POWER_WP,
    PV_ORIENTATION,
    PV_TILT,
    UnsubscribeCallback,
)
from custom_components.remeha_modbus.errors import (
    IncorrectEntityPlatformError,
    MainboardNotFound,
    RemehaIncorrectServiceCall,
    RemehaServiceError,
)
from custom_components.remeha_modbus.helpers.entities import is_scheduler_switch

_LOGGER = logging.getLogger(__name__)


def _config_to_boiler_config(config: ConfigEntry) -> BoilerConfiguration:
    section = config.data[DHW_BOILER_CONFIG_SECTION]

    return BoilerConfiguration(
        volume=section.get(DHW_BOILER_VOLUME, None),
        heat_loss_rate=section.get(DHW_BOILER_HEAT_LOSS_RATE, None),
        energy_label=(
            BoilerEnergyLabel(section[DHW_BOILER_ENERGY_LABEL])
            if DHW_BOILER_ENERGY_LABEL in section and section[DHW_BOILER_ENERGY_LABEL] is not None
            else None
        ),
    )


def _config_to_pv_config(config: ConfigEntry) -> PVSystem:
    section = config.data[PV_CONFIG_SECTION]

    return PVSystem(
        nominal_power=section[PV_NOMINAL_POWER_WP],
        orientation=PVSystemOrientation(section[PV_ORIENTATION]),
        tilt=section.get(PV_TILT, None),
        annual_efficiency_decrease=section.get(PV_ANNUAL_EFFICIENCY_DECREASE, None),
        installation_date=(
            parse(section[PV_INSTALLATION_DATE]).date() if PV_INSTALLATION_DATE in section else None
        ),
    )


def _issue_discovery_table_repair(hass: HomeAssistant) -> None:
    ir.async_create_issue(
        hass=hass,
        domain=DOMAIN,
        issue_domain=DOMAIN,
        issue_id=ISSUE_DISCOVERY_TABLE_CORRUPTED,
        is_fixable=True,
        is_persistent=False,
        learn_more_url=ISSUE_DISCOVERY_TABLE_CORRUPTED_LEARN_MORE_URL,
        severity=ir.IssueSeverity.ERROR,
        translation_key="discovery_table_corrupted",
    )


class Subscriber[T]:
    """An internal class to store event subscribers in."""

    _callback: Callable[[T], None]
    """The original callback function."""

    has_been_called: bool
    """Whether this subscriber has been called at least once."""

    def __init__(self, fn: Callable[[T], None]):
        """Create a new subscriber."""

        self._callback = fn
        self.has_been_called = False

    @callback
    async def async_notify(self, arg: T) -> None:
        """Notify the subscriber of an event."""

        self._callback(arg)
        self.has_been_called = True


class RemehaUpdateCoordinator(DataUpdateCoordinator):
    """Remeha Modbus coordinator."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        api: GTW08,
        store: RemehaModbusStorage,
    ):
        """Create a new instance the Remeha Modbus update coordinator."""

        # Update every 30 seconds. This is not user-configurable, since it depends on the amount of
        # configured (hard-coded) modbus entities
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=30),
            always_update=False,
            config_entry=config_entry,
        )

        self._store: RemehaModbusStorage = store
        self._api: GTW08 = api
        self._device_boards: dict[int, DeviceBoard] = {}

        # This list is populated by the added_to_hass() callback of the climate entities.
        self._climate_entity_ids: list[str] = []

        self._schedule_subscribers: set[Subscriber[ScheduleUpdate]] = set()

    def _is_before_first_update(self) -> bool:
        return not self.data or "climates" not in self.data

    async def _async_setup(self):
        await self._store.async_load()

    async def _async_update_data(
        self,
    ) -> dict[str, Appliance | dict[int, ClimateZone] | bool | dict[str, Any]]:
        try:
            before_first_update = self._is_before_first_update()
            await self._api.async_update()
            self._device_boards = {
                board.id: board for board in self._api.discovery_table.device_boards
            }

            # Fire an event for each updated ZoneSchedule, but only after the
            # initial refresh.
            # The reason for this is that any known listeners register themselves
            # only after HA has started. At that point, at least one update has been
            # executed causing both old_zones and new_zones to have a value.
            if not before_first_update:
                await self._async_fire_dhw_schedule_update_events(
                    old_zones=self.data["climates"],
                    new_zones={
                        zone.id: zone
                        for zone in self._api.zones
                        if zone.type is not ClimateZoneType.NOT_PRESENT
                    },
                )

            # Check if a repair exist for an invalid zone schedule and resolve it.
            #
            # Sometimes (observed at night) a zone schedule shows as invalid. Presumably,
            # this is caused by the appliance executing some maintenance occupying
            # the L-bus. When the GTW-08 attempts to read the schedule, some registers
            # read incorrectly causing an exception here.
            # Reaching this line means that async_update() succeeded.
            ir.async_delete_issue(self.hass, domain=DOMAIN, issue_id=ISSUE_INVALID_ZONE_SCHEDULE)

        except DiscoveryTableCorruptedError as ex:
            _issue_discovery_table_repair(self.hass)

            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="update_failed_discovery_table_corrupted"
            ) from ex
        except ModbusError as ex:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed_modbus_exception",
                translation_placeholders={"modbus_message": str(ex)},
            ) from ex
        except InvalidZoneSchedule as ex:
            _LOGGER.warning(
                "Failed to parse zone schedule", exc_info=ex, stack_info=True, stacklevel=10
            )

            address_placeholder = {}
            address = ex.translation_placeholders.get("address")
            if address:
                address_placeholder["address"] = str(address)

            ir.async_create_issue(
                hass=self.hass,
                domain=DOMAIN,
                issue_domain=DOMAIN,
                issue_id=ISSUE_INVALID_ZONE_SCHEDULE,
                is_fixable=True,
                is_persistent=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key=f"{ISSUE_INVALID_ZONE_SCHEDULE}{'' if address else '_unknown_address'}",
                translation_placeholders=address_placeholder
                | {"issue_tracker_url": ISSUE_TRACKER_URL},
            )
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key=f"update_failed_invalid_zone_schedule{'' if address else '_unknown_address'}",
                translation_placeholders=address_placeholder,
            ) from ex

        # Log ignored zones
        for zone in [zone for zone in self._api.zones if zone.type is ClimateZoneType.NOT_PRESENT]:
            _LOGGER.debug("Ignoring ClimateZone(%s) because its type is NOT_PRESENT", zone.id)

        return {
            "appliance": self._api.appliance,
            "climates": {
                zone.id: zone
                for zone in self._api.zones
                if zone.type is not ClimateZoneType.NOT_PRESENT
            },
            "sensors": {
                field_name: getattr(self._api.appliance, field_name)
                for field_name in self._api.appliance.resolved_fields
            }
            | {
                field_name: getattr(self._api.main_control_monitoring, field_name)
                for field_name in self._api.main_control_monitoring.resolved_fields
                if field_name not in ["current_error", "error_priority"]
            }
            # The current error must be shown as a user-readable error
            | {"current_error": self._api.main_control_monitoring.error_as_str()}
            # The buffer tank fields have generic names, so prefix them to prevent collisions.
            | {
                f"buffer_{field_name}": getattr(self._api.buffer_tank, field_name)
                for field_name in self._api.buffer_tank.resolved_fields
            },
        }

    async def _async_fire_dhw_schedule_update_events(
        self, old_zones: dict[int, ClimateZone], new_zones: dict[int, ClimateZone]
    ) -> None:
        updated_schedules = get_updated_dhw_schedules(old=old_zones, new=new_zones)
        for subscriber in self._schedule_subscribers:
            # Subscribers that haven't been called before receive all zone schedules
            # while subscribers that do have been called before receive only updated
            # zone schedules.
            updates = (
                updated_schedules
                if subscriber.has_been_called
                else [
                    ScheduleUpdate(
                        zone_id=zone.id,
                        schedule_id=zone.selected_schedule,
                        day=day,
                        time_slots=time_slots,
                    )
                    for zone in new_zones.values()
                    if zone.is_domestic_hot_water()
                    and zone.current_schedule is not None
                    and zone.selected_schedule is not None
                    for day, time_slots in zone.current_schedule.items()
                    if time_slots is not None
                ]
            )

            for update in updates:
                await subscriber.async_notify(update)

    def track_zone_schedule_updates(
        self, callback: Callable[[ScheduleUpdate], None]
    ) -> UnsubscribeCallback:
        """Register `callback` to be called when updated `ZoneSchedule`s are received from modbus.

        The `callback` is only called if the related zone is a DHW zone.
        Since they're internal events and not domain events, zone schedule updates do not trigger
        an HA event and therefore are not visible as such in `remeha_modbus` entity states.

        The rationale to not expose them as domain events is that the coordinator needs to know
        whether a subscriber has received these updates before to determine what update set to
        send to individual subscribers.

        Args:
            callback (Callable[[tuple[Weekday, list[Timeslot]]], None]): The callback to call. If the callback
            raises an exception during its execution, any subsequent callbacks are not executed.

        Returns:
            A zero-argument callable to unsubscribe from these updates. Calling it multiple times
            has no additional effect and does not raise an exception.

        """
        subscriber = Subscriber(callback)
        self._schedule_subscribers.add(subscriber)

        return lambda: (
            self._schedule_subscribers.remove(subscriber)
            if callback in self._schedule_subscribers
            else None
        )

    async def async_force_system_rediscovery(self):
        """Force the Remeha appliance to execute system discovery.

        This instructs the appliance to rebuild the discovery table(registers 128 - 199).

        Raises:
            `ModbusException` if writing the related modbus register fails.

        """

        await self._api.discovery_table.reset()

    def get_device(self, id: int) -> DeviceBoard | None:
        """Return the device instance with `id` (0-based).

        Returns
            `DeviceInstance | None`: The device instance, or `None` if no device has the given `id`.

        """

        return self._device_boards.get(id, None)

    def get_devices(
        self, predicate: Callable[[DeviceBoard], bool] = lambda _: True
    ) -> list[DeviceBoard]:
        """Return all device instances that match the given predicate.

        Args:
            predicate (Callable[[DeviceBoard], bool]): The predicate to evaluate on all device instances. Defaults to `True`.

        Returns:
            `list[DeviceBoard]`: The list of all matching device instances.

        """

        return [d for d in self._device_boards.values() if predicate(d) is True]

    def get_mainboard(self) -> DeviceBoard:
        """Return the mainboard device.

        If no mainboard is found, this method issues a repair and raises an error afterwards.

        Returns:
            DeviceBoard: The mainboard device (e.g. EHC-10)

        Raises:
            MainboardNotFound: If there is no mainboard device.

        """

        devices = self.get_devices(lambda board: board.is_mainboard())
        if devices:
            return devices[0]

        _issue_discovery_table_repair(self.hass)
        raise MainboardNotFound(translation_domain=DOMAIN, translation_key="mainboard_not_found")

    def get_main_control_monitoring(self) -> MainControlMonitoring:
        """Return the status- and control fields of the appliance."""

        return self._api.main_control_monitoring

    def get_appliance(self) -> Appliance:
        """Return the appliance status info."""

        return self.data["appliance"]

    def get_climate(self, id: int) -> ClimateZone | None:
        """Return the climate instance with `id`.

        Args:
            id (int): The one-based climate zone id.

        Returns:
            `ClimateZone | None`: The climate instance, or `None` if no climate has the given `id`.

        """

        return self.data["climates"][id] if self.data["climates"] else None

    async def async_repair_invalid_schedules(self) -> int:
        """Overwrite all unparsable day schedules with a default schedule.

        This works on the raw schedule registers, since a zone with an invalid schedule
        is not available through the API (and neither are any entities during first setup).

        Returns:
            `int`: The amount of day schedules that were overwritten.

        """

        return await self._api.async_repair_invalid_schedules()

    def has_climates(self, predicate: Callable[[ClimateZone], bool]) -> bool:
        """Return whether at least one climate matching `predicate` exists."""

        return len(self.get_climates(predicate)) > 0

    def get_climates(self, predicate: Callable[[ClimateZone], bool]) -> list[ClimateZone]:
        """Return all climate that match the given predicate."""

        return [climate for climate in self.data["climates"].values() if predicate(climate) is True]

    def get_sensor_value(self, key: str) -> Any:
        """Get the current value of a sensor.

        Args:
            key (str): The unique name of the sensor.

        """

        return self.data["sensors"].get(key)

    def enqueue_for_linking(self, uuid: UUID, zone_schedule_uid: ZoneScheduleUID):
        """Store the given identifiers, preparing them for linking a `ZoneSchedule` to a `scheduler.schedule`.

        If an equal entry already exists, this method has no effect.

        Args:
            uuid (UUID): The unique identifier added to the list of tags in the `scheduler.schedule`.
            zone_schedule_uid (ZoneScheduleUID): The unique identification of the `ZoneSchedule`.

        """

        self._store.add_to_linking_waiting_list(uuid=uuid, zone_schedule_uid=zone_schedule_uid)

    def remove_from_linking_waiting_list(self, uuid: UUID) -> WaitingListEntry | None:
        """Pop the waiting identifiers with uuid `uuid` from the waiting list.

        Args:
            uuid (UUID): The uuid listed in the tags of the `scheduler.schedule`

        Returns:
            A tuple containing the requested identifiers to be linked, or `None` if no such item exists.

        """

        return self._store.remove_from_linking_waiting_list(uuid=uuid)

    def notify_of_modbus_sourced_update(self, entity_id: str):
        """Notify us that the next update of `entity_id` originates from modbus.

        Args:
            entity_id (str): The entity id from the `scheduler.schedule`.

        """

        # TODO Can this be replaced by an event source?
        self._store.notify_of_modbus_sourced_update(entity_id)

    def is_modbus_sourced_update(self, entity_id: str) -> bool:
        """Return whether an update of `entity_id` is expected.

        Args:
            entity_id (str): The entity id from the `scheduler.schedule`

        Returns:
            `True` if an update is expected, `False` otherwise.

        """

        return self._store.is_modbus_sourced_update(entity_id)

    async def async_upsert_scheduler_link(
        self, uid: ZoneScheduleUID, scheduler_entity_id: str
    ) -> None:
        """Create or update a scheduler link.

        Args:
            uid (ZoneScheduleUID): The unique identifier of the zone schedule.
            scheduler_entity_id (str): The `entity_id` of the `scheduler.schedule`.

        Raises:
            `IncorrectEntityPlatformError` if `scheduler_entity_id` does not refer to
            an entity of `scheduler.schedule`.

        """

        if not is_scheduler_switch(self.hass, scheduler_entity_id):
            raise IncorrectEntityPlatformError(
                translation_domain=DOMAIN,
                translation_key="incorrect_entity_platform",
                translation_placeholders={
                    "entity_id": scheduler_entity_id,
                    "expected_platform": SwitchPlatform,
                    "expected_component": "scheduler",
                },
            )

        await self._store.async_upsert_schedule_attributes(uid, scheduler_entity_id)

    async def async_get_scheduler_links(self) -> list[SchedulerLinkView]:
        """Return a list of all current scheduler links."""
        return [
            SchedulerLinkView(
                zone_schedule_uid=ZoneScheduleUID(
                    zone_id=entry.zone_id,
                    schedule_id=ClimateZoneScheduleId(entry.schedule_id),
                    weekday=entry.weekday,
                ),
                scheduler_entity_id=entry.schedule_entity_id,
            )
            for entry in await self._store.async_get_all()
        ]

    async def async_get_linked_zone_schedule_uid(
        self, schedule_entity_id: str
    ) -> ZoneScheduleUID | None:
        """Get the unique identification of the `ZoneSchedule` that is linked to the given `schedule_entity_id`.

        Args:
            schedule_entity_id (str): The entity id of the linked `scheduler.schedule`.

        Returns:
            ZoneScheduleUID | None: The linked zone schedule identification, or `None` if no such link exists.

        """

        entry = await self._store.async_get_attributes_by_entity_id(schedule_entity_id)
        return (
            ZoneScheduleUID(
                zone_id=entry.zone_id,
                schedule_id=ClimateZoneScheduleId(entry.schedule_id),
                weekday=entry.weekday,
            )
            if entry is not None
            else None
        )

    async def async_get_linked_scheduler_entity(self, uid: ZoneScheduleUID) -> str | None:
        """Get the entity id of the `scheduler.schedule` that is linked to the `ZoneSchedule` having the given id values.

        Args:
            uid: The unique identity of the zone schedule.

        Returns:
            str | None: The entity id of the linked `scheduler.schedule`, or `None` if no such entity exists.

        """

        entry = await self._store.async_get_attributes_by_zone(uid=uid)
        return entry.schedule_entity_id if entry else None

    async def async_read_registers(
        self, start_register: int, register_count: int, struct_format: str
    ) -> tuple[Any, ...]:
        """Read registers directly from the modbus interface.

        Args:
            start_register (int): The register to start reading at.
            register_count (int): The amount of registers to read.
            struct_format (str | bytes): The struct format to convert the register bytes to.

        Returns:
            A tuple containing values unpacked according to the format string.

        Raises:
            ModbusException: if a modbus error occurred while reading the registers.
            struct.error: if `struct_format` is an illegal struct format.

        """

        return await self._api.async_read_registers(
            address=start_register,
            count=register_count,
            struct_format=struct_format,
        )

    async def async_dhw_auto_schedule(
        self,
        hourly_forecasts: list[dict[str, Any]],
        temperature_unit: UnitOfTemperature = UnitOfTemperature.CELSIUS,
    ) -> None:
        """Create a schedule for tomorrow based on the given forecast.

        `hourly_forecasts` is a partial result of the `weather.get_forecasts` service, namely the list of forecasted conditions
        of the next 24 hours.

        ### Example hourly forecast
        ```
            {
                'datetime': '2025-05-13T15:00:00+02:00',
                'condition': 'sunny',
                'temperature': 22.0,
                'precipitation': 0.0,
                'wind_bearing': 92,
                'wind_speed': 14.0,
                'wind_speed_bft': 3,
                'solar_irradiance': 806
            }
        ```
        Attrs:
            hourly_forecasts (list[dict]): A list containing hourly forecasts for the next 24 hours.
            temperature_unit (UnitOfTemperature): The temperature of the weather unit providing the forecast. Converted to `UnitOfTemperature.CELSIUS` if necessary.
        """

        _LOGGER.debug("Searching for DHW zones")
        dhw_zones: list[ClimateZone] = self.get_climates(lambda zone: zone.is_domestic_hot_water())

        if not dhw_zones:
            raise RemehaIncorrectServiceCall(
                translation_domain=DOMAIN, translation_key="auto_schedule_no_dhw_climate"
            )
        if len(dhw_zones) > 1:
            _LOGGER.warning(
                "Found multiple DHW climate entities, using the first for auto scheduling."
            )

        dhw_zone: ClimateZone = dhw_zones[0]
        _LOGGER.debug("Using DHW zone with id=%d", dhw_zone.id)

        weather_forecast: WeatherForecast = WeatherForecast(
            unit_of_temperature=RemehaUnitOfTemperature(temperature_unit.value),
            forecasts=[HourlyForecast.from_dict(e) for e in hourly_forecasts],
        )

        # Exit if weather_forecast does not contain a `solar_irradiance` field.
        if not weather_forecast.forecasts or weather_forecast.forecasts[0].solar_irradiance is None:
            raise RemehaIncorrectServiceCall(
                translation_domain=DOMAIN, translation_key="auto_schedule_no_solar_irradiance"
            )

        if dhw_zone.dhw_calorifier_hysteresis is None:
            _LOGGER.warning("Cannot generate schedule: no DHW calorifier hysteresis available.")
            raise RemehaServiceError(
                translation_domain=DOMAIN, translation_key="auto_schedule_value_error"
            )

        time_slots = generate_dhw_day_schedule(
            weather_forecast=weather_forecast,
            pv_system=_config_to_pv_config(cast(ConfigEntry[Any], self.config_entry)),
            boiler_config=_config_to_boiler_config(cast(ConfigEntry[Any], self.config_entry)),
            calorifier_hysteresis=dhw_zone.dhw_calorifier_hysteresis,
            appliance_seasonal_mode=self.get_appliance().season_mode,
        )
        day = Weekday(datetime.now().weekday())

        _LOGGER.debug("Schedule generated:\n\n%s\n\n, now pushing it to the appliance.", time_slots)

        try:
            await dhw_zone.async_set_day_schedule(ClimateZoneScheduleId.SCHEDULE_1, day, time_slots)

        except ModbusError as e:
            raise RemehaServiceError(
                translation_domain=DOMAIN, translation_key="auto_schedule_modbus_error"
            ) from e
        except ValueError as e:
            raise RemehaServiceError(
                translation_domain=DOMAIN, translation_key="auto_schedule_value_error"
            ) from e

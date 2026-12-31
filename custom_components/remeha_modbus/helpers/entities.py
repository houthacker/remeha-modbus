"""Helper methods for entity-related functionality."""

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
from typing import overload

from aio_remeha_modbus.gtw08.climate_zone import ClimateZone
from homeassistant.components.climate.const import DOMAIN as ClimatePlatform
from homeassistant.components.switch.const import DOMAIN as SwitchPlatform
from homeassistant.const import STATE_ON, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from custom_components.remeha_modbus.blend.scheduler.const import SchedulerDomain
from custom_components.remeha_modbus.const import DOMAIN, SWITCH_SCHEDULE_SYNC
from custom_components.remeha_modbus.errors import EntityNotFoundError


def integration_entities(hass: HomeAssistant, entry_name: str) -> Iterable[str]:
    """Get entity IDs for entities tied to an integration/domain.

    This method was moved to an instance method of the ConfigEntryExtension class
    in Home Assistant 2026.5.0 to service its intended purpose as a jinja2 extension.

    The original source is located at
    https://github.com/home-assistant/core/blob/2026.4.4/homeassistant/helpers/template/__init__.py#L1209

    Provide `entry_name` as domain to get all entity id's for an integration/domain
    or provide a config entry title for filtering between instances of the same
    integration.
    """

    # Don't allow searching for config entries without title.
    if not entry_name:
        return []

    # first try if there are any config entries with a matching title
    entities: list[str] = []
    ent_reg = er.async_get(hass)
    for entry in hass.config_entries.async_entries():
        if entry.title != entry_name:
            continue
        entries = er.async_entries_for_config_entry(ent_reg, entry.entry_id)
        entities.extend(entry.entity_id for entry in entries)
    if entities:
        return entities

    # fallback to just returning entities for a domain
    from homeassistant.helpers.entity import entity_sources  # noqa: PLC0415

    return [
        entity_id
        for entity_id, info in entity_sources(hass).items()
        if info["domain"] == entry_name
    ]


def generate_unique_id(source: ClimateZone | int) -> str:
    """Generate the `unique_id` if the related climate entity.

    Args:
        source (ClimateZone | int): The source to base the unique id on.

    Returns: the unique_id of the related climate entity.

    Raises:
        `TypeError` if source is of an invalid type.

    """

    zone_id: int
    if isinstance(source, int):
        zone_id = source
    elif isinstance(source, ClimateZone):
        zone_id = source.id
    else:
        raise TypeError("source")

    return f"zone_{zone_id}"


def is_scheduler_switch(hass: HomeAssistant, entity_id: str) -> bool:
    """Return whether the given entity id is of a `switch` in the `scheduler` component."""

    state = hass.states.get(entity_id)
    if state is None:
        return False

    if state.domain != SwitchPlatform:
        return False

    return entity_id in integration_entities(hass, SchedulerDomain)


@overload
def get_entity_id_for_zone(hass: HomeAssistant, zone: ClimateZone) -> str:
    pass


@overload
def get_entity_id_for_zone(hass: HomeAssistant, zone: int) -> str:
    pass


def get_entity_id_for_zone(hass: HomeAssistant, zone: ClimateZone | int) -> str:
    """Get an `entity_id` of the given climate zone.

    Until Home Assistant `2027.3.0`, this method returns an entity from either
    the `water_heater` or the `climate` platform.

    ### Note:
    The returned entity id may not be the only entity id for the given `ClimateZone`,
    since such a zone can have an entity in both the `water_heater` and `climate`
    domain until backward compatibility ends in HA 2027.3.0

    Args:
        hass (HomeAssistant): The HA instance.
        zone (ClimateZone | int): The zone or zone id to retrieve the entity id of.

    Returns:
        The `entity_id`.

    Raises:
        `EntityNotFoundError` if the entity_id cannot be retrieved.

    """

    entity_registry = er.async_get(hass)
    zone_id = zone.id if isinstance(zone, ClimateZone) else zone
    unique_id = generate_unique_id(zone_id)
    entity_id = entity_registry.async_get_entity_id(Platform.WATER_HEATER, DOMAIN, unique_id)
    if entity_id is not None:
        return entity_id

    # TODO Remove backwards compatibility in HA 2027.3.0
    entity_id = entity_registry.async_get_entity_id(Platform.CLIMATE, DOMAIN, unique_id)
    if entity_id is not None:
        return entity_id

    raise EntityNotFoundError(
        translation_domain=DOMAIN,
        translation_key="entity_not_found",
        translation_placeholders={"platform": ClimatePlatform, "unqiue_id": unique_id},
    )


def is_schedule_sync_enabled(hass: HomeAssistant) -> bool:
    """Return whether schedule synchronization is enabled.

    Whether schedule synchronization is enabled depends on the state of a `switch`
    entity having a `unique_id` of `const.SWITCH_SCHEDULE_SYNC`. This allows users to
    enable and disable schedule synchronization using for example a script or automation.
    """

    entity_registry = er.async_get(hass)
    schedule_sync_switch = entity_registry.async_get_entity_id(
        SwitchPlatform, DOMAIN, SWITCH_SCHEDULE_SYNC
    )
    if schedule_sync_switch is None:
        return False

    return hass.states.get(schedule_sync_switch) == STATE_ON


@dataclass(frozen=True)
class EntityHandle:
    """A handle for finding an entity based on its `unique_id`."""

    domain: str
    """The component domain of the entity, e.g. 'number' or 'light'."""

    platform: str
    """The integration the entity resides in, e.g. 'remeha_modbus'."""

    unique_id: str
    """The unique id of the entity."""


async def async_get_entity_id(hass: HomeAssistant, handle: EntityHandle) -> str:
    """Return the entity id of the entity described by `handle`.

    Platforms are set up concurrently, so the entity may not be registered yet
    when this is called. Waits for the entity registry update event in that case.

    Args:
        hass (HomeAssistant): The HA instance.
        handle (EntityHandle): The handle describing the entity to look up.

    Returns:
        The `entity_id`.

    """

    registry = er.async_get(hass)

    def lookup() -> str | None:
        return registry.async_get_entity_id(handle.domain, handle.platform, handle.unique_id)

    if (entity_id := lookup()) is not None:
        return entity_id

    future: asyncio.Future[str] = hass.loop.create_future()

    @callback
    def _handle_registry_update(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        if event.data["action"] != "create" or future.done():
            return
        if (entity_id := lookup()) is not None:
            future.set_result(entity_id)

    remove_listener = hass.bus.async_listen(
        er.EVENT_ENTITY_REGISTRY_UPDATED, _handle_registry_update
    )

    # The entity may have been registered between the lookup above and the subscription.
    if (entity_id := lookup()) is not None:
        remove_listener()
        return entity_id

    try:
        return await future
    finally:
        remove_listener()

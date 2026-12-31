"""Test entities helper methods."""

import asyncio
import logging
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import EntityPlatform
from pytest_homeassistant.common import MockConfigEntry

from custom_components.remeha_modbus.const import DOMAIN, ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID
from custom_components.remeha_modbus.helpers.entities import (
    EntityHandle,
    async_get_entity_id,
    integration_entities,
)


async def test_integration_entities(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """Test integration_entities function.

    The original source of this test is located at
    https://github.com/home-assistant/core/blob/2026.4.4/tests/helpers/template/test_init.py#L1821
    """
    # test entities for untitled config entry
    config_entry = MockConfigEntry(domain="mock", title="")
    config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create("sensor", "mock", "untitled", config_entry=config_entry)

    assert integration_entities(hass, "") == []

    # test entities for given config entry title
    config_entry = MockConfigEntry(domain="mock", title="Mock bridge 2")
    config_entry.add_to_hass(hass)
    entity_entry = entity_registry.async_get_or_create(
        "sensor", "mock", "test", config_entry=config_entry
    )
    assert integration_entities(hass, "Mock bridge 2") == [entity_entry.entity_id]

    # test entities for given non unique config entry title
    config_entry = MockConfigEntry(domain="mock", title="Not unique")
    config_entry.add_to_hass(hass)
    entity_entry_not_unique_1 = entity_registry.async_get_or_create(
        "sensor", "mock", "not_unique_1", config_entry=config_entry
    )
    config_entry = MockConfigEntry(domain="mock", title="Not unique")
    config_entry.add_to_hass(hass)
    entity_entry_not_unique_2 = entity_registry.async_get_or_create(
        "sensor", "mock", "not_unique_2", config_entry=config_entry
    )
    assert integration_entities(hass, "Not unique") == [
        entity_entry_not_unique_1.entity_id,
        entity_entry_not_unique_2.entity_id,
    ]

    # test integration entities not in entity registry
    mock_entity = entity.Entity()
    mock_entity.hass = hass
    mock_entity.entity_id = "light.test_entity"
    mock_entity.platform = EntityPlatform(
        hass=hass,
        logger=logging.getLogger(__name__),
        domain="light",
        platform_name="entryless_integration",
        platform=None,
        scan_interval=timedelta(seconds=30),
        entity_namespace=None,
    )
    await mock_entity.async_internal_added_to_hass()
    assert integration_entities(hass, "entryless_integration") == ["light.test_entity"]

    # Test non existing integration/entry title
    assert integration_entities(hass, "abc123") == []


async def test_async_get_entity_id_already_registered(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """Test that async_get_entity_id returns immediately when the entity is registered."""

    config_entry = MockConfigEntry(domain=DOMAIN, title="test")
    config_entry.add_to_hass(hass)
    entry = entity_registry.async_get_or_create(
        "select", DOMAIN, ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID, config_entry=config_entry
    )

    handle = EntityHandle("select", DOMAIN, ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID)
    entity_id = await async_get_entity_id(hass, handle)

    assert entity_id == entry.entity_id


async def test_async_get_entity_id_waits_for_registration(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """Test that async_get_entity_id waits for the entity to be registered."""

    config_entry = MockConfigEntry(domain=DOMAIN, title="test")
    config_entry.add_to_hass(hass)

    handle = EntityHandle("select", DOMAIN, ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID)

    # Start the lookup before the entity is registered.
    task = asyncio.create_task(async_get_entity_id(hass, handle))
    await hass.async_block_till_done()

    # The task should still be pending since the entity is not registered yet.
    assert not task.done()

    # Now register the entity.
    entry = entity_registry.async_get_or_create(
        "select", DOMAIN, ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID, config_entry=config_entry
    )
    await hass.async_block_till_done()

    entity_id = await task
    assert entity_id == entry.entity_id


async def test_async_get_entity_id_ignores_non_create_events(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """Test that async_get_entity_id ignores registry update events that are not creates."""

    config_entry = MockConfigEntry(domain=DOMAIN, title="test")
    config_entry.add_to_hass(hass)

    handle = EntityHandle("select", DOMAIN, ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID)

    task = asyncio.create_task(async_get_entity_id(hass, handle))
    await hass.async_block_till_done()

    # Fire an update event for a different entity; the task should still be pending.
    other_entry = entity_registry.async_get_or_create(
        "sensor", DOMAIN, "other", config_entry=config_entry
    )
    entity_registry.async_update_entity(other_entry.entity_id, name="updated")
    await hass.async_block_till_done()

    assert not task.done()

    # Now register the target entity.
    entry = entity_registry.async_get_or_create(
        "select", DOMAIN, ENTITY_REMOTE_CONTROL_TYPE_UNIQUE_ID, config_entry=config_entry
    )
    await hass.async_block_till_done()

    entity_id = await task
    assert entity_id == entry.entity_id

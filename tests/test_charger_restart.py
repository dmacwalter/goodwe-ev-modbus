"""The charger reports "upgrading" mid-session, then restarts itself."""

from datetime import timedelta
from unittest.mock import MagicMock

import pytest

from custom_components.goodwe_ev_dm.const import ACTIVE_READ_RETRIES
from custom_components.goodwe_ev_dm.coordinator import GoodweEVCoordinator
from custom_components.goodwe_ev_dm.switch import SWITCHES, GoodweSwitch

ACTIVE = timedelta(seconds=45)
BACKOFF = timedelta(seconds=210)


class FakeClient:
    def __init__(self, registers):
        self.registers = registers
        self.online = True
        self.connected = True

    def connect(self):
        self.connected = self.online
        return self.online

    def close(self):
        self.connected = False

    def read_holding_registers(self, start, count, device_id):
        if not self.online:
            raise ConnectionResetError("reset by peer")
        resp = MagicMock()
        resp.isError.return_value = False
        resp.registers = [self.registers.get(start + i, 0) for i in range(count)]
        return resp


def registers(status, car=2, power=46):
    return {10017: status, 10075: car, 10015: power}


@pytest.fixture
def coordinator(hass):
    c = GoodweEVCoordinator(
        hass, "127.0.0.1", 502, 247,
        scan_interval_idle=60, scan_interval_active=45,
        read_delay=0, release_when_idle=False, active_backoff=210,
    )
    c._client = FakeClient(registers(3))
    return c


def charging_switch(coordinator):
    entry = MagicMock(entry_id="x", data={"host": "127.0.0.1"})
    desc = next(d for d in SWITCHES if d.key == "charge_control")
    return GoodweSwitch(coordinator, entry, desc)


@pytest.mark.parametrize(
    ("regs", "expected"),
    [
        (registers(3), True),
        (registers(3, power=0), True),
        (registers(9), True),
        (registers(9, car=1, power=0), False),
        (registers(9, power=0), False),
        (registers(1, car=1, power=0), False),
    ],
)
async def test_charging_switch(coordinator, regs, expected):
    coordinator._client.registers = regs
    await coordinator.async_refresh()
    assert charging_switch(coordinator).is_on is expected


async def test_quick_retries_then_backoff_then_recovery(coordinator):
    await coordinator.async_refresh()
    client = coordinator._client
    client.online = False
    for _ in range(ACTIVE_READ_RETRIES):
        await coordinator.async_refresh()
        assert not coordinator.last_update_success
        assert coordinator.update_interval == ACTIVE
    await coordinator.async_refresh()
    assert coordinator.update_interval == BACKOFF

    client.online = True
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.update_interval == ACTIVE

    # The allowance is per outage.
    client.online = False
    await coordinator.async_refresh()
    assert coordinator.update_interval == ACTIVE


async def test_charger_fault_still_backs_off_at_once(coordinator):
    coordinator._client.registers = registers(5, car=2, power=0)
    await coordinator.async_refresh()
    assert coordinator.update_interval == BACKOFF

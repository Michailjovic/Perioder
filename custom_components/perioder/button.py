"""Button platform for Perioder.

- "Confirm pill taken": one tap logs today's dose, so the dashboard doesn't
  need `perioder.log_pill_taken` for the common case (today, right now). If
  tracking wasn't active yet, this also auto-activates it (v0.9.7, see
  storage.py's `async_log_pill_taken()`) - today becomes `pack_start_date`.
  `date.*_pack_start_date` (date.py, v0.9.9) is there for picking a
  *different* day than today (the actual first day, backdated) - there used
  to be a `button.*_start_new_pack` here too, but a today-only button next
  to a full date picker doing the same underlying call
  (`async_start_new_pack()`) was one redundant control too many; removed in
  v0.9.9. `perioder.start_new_pack` (the service) is unaffected, still
  there for automations/voice/NFC.
- "Test notification" (v0.9.10): fires `notifications.async_notify_owner()`
  directly, bypassing every bit of `__init__.py`'s reminder/escalation
  timing logic (reminder_time, grace period, pause/missed state, the
  periodic tick). Exists to isolate "the notify pipeline itself is broken
  (bad/missing `owner_notify_device`, no legacy `notify.mobile_app_*`
  service for it, HA can't reach the phone)" from "the pipeline is fine,
  it's just not the right moment yet" - the two look identical from
  "nothing arrived on my phone". Sends without a `data=` argument, so - as
  found live 2026-08-09 - it never exercised the bug in
  notifications.async_send_to_device() that broke the *real* reminder/
  escalation (which always sends actionable buttons via `data=`); a green
  test notification here didn't necessarily mean the actual reminder worked.
  Also drops a `persistent_notification` (Settings bell icon) reporting
  whether `owner_notify_device` was even configured, since a misconfigured
  device fails *silently* on the push side (see notifications.py's
  `async_notify_owner()`/`async_send_to_device()` - by design, one
  supporter's bad notify target shouldn't raise and block anything else).
- "Undo pill taken today" (M8, v0.9.40): deletes today's `pill_log` entry
  and gives the stock decrement back - "confirmed by mistake" had no route
  back at all before this (PARAMETERS-AND-UI.md 4.4).
- "Bought a new pack" (M8, v0.9.40): `pills_in_stock += pack_size` in one
  tap, for the common "just bought more, don't want to count/type the
  total" case - `number.*_pills_in_stock` still exists for setting an
  exact count.
- One "Log symptom: <x>" button per entry in `const.SYMPTOMS` (M5) - the
  "rychlé akce ... log symptomu" quick action from
  ANALYZA-A-ROADMAP.md section 2.9, logging via the same storage method as
  `perioder.log_symptom`.

The matching services still exist for backdating or automation/voice/NFC
use cases.
"""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import slugify

from . import notifications
from .const import CONF_OWNER_NOTIFY_DEVICE, CONF_PACK_SIZE, DOMAIN, SYMPTOMS
from .settings import get_settings
from .storage import PerioderData
from .time_util import local_now, local_today


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up Perioder buttons for one cycle owner."""
    data: PerioderData = hass.data[DOMAIN][entry.entry_id]
    entities: list[ButtonEntity] = [
        ConfirmPillTakenButton(entry, data),
        UndoPillTodayButton(entry, data),
        BoughtPackButton(entry, data),
        TestNotificationButton(entry),
    ]
    entities.extend(LogSymptomButton(entry, data, symptom) for symptom in SYMPTOMS)
    async_add_entities(entities)


class TestNotificationButton(ButtonEntity):
    """Pressing this sends a one-off test push straight to `owner_notify_device`,
    with no reminder-time/grace-period/pause checks in the way - see the
    module docstring above for why this exists.
    """

    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry
        self._attr_translation_key = "test_notification"
        self.entity_id = f"button.{slugify(entry.title)}_test_notification"
        self._attr_unique_id = f"{entry.entry_id}_test_notification"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Perioder",
        )

    async def async_press(self) -> None:
        settings = get_settings(self._entry)
        device_id = settings.get(CONF_OWNER_NOTIFY_DEVICE)

        await notifications.async_notify_owner(
            self.hass,
            self._entry,
            "🔔 Perioder - testovací notifikace",
            "Pokud tohle vidíš na telefonu, notifikační kanál (owner_notify_device -> notify.mobile_app_* služba) funguje.",
        )

        if device_id:
            outcome = (
                f"owner_notify_device je nastavené ({device_id}) - notifikace byla odeslána. "
                "Pokud na telefonu nic nepřišlo, zkontroluj v logu (Nastavení > Systém > Logy) "
                "hlášku 'Perioder: no legacy notify.mobile_app_* service found for device' - "
                "znamená to, že to zařízení nemá odpovídající notify.mobile_app_* službu "
                "(stará/odpojená Companion app)."
            )
        else:
            outcome = (
                "owner_notify_device NENÍ v Configure nastavené - notifikace se neměla kam "
                "poslat (viz DEBUG log). Nastav ho v Nastavení > Zařízení a služby > Perioder > "
                "Configure > 'Tvoje vlastní notifikační zařízení'."
            )

        await self.hass.services.async_call(
            "persistent_notification",
            "create",
            {
                "title": "Perioder - test notifikace",
                "message": f"Tlačítko zmáčknuto {local_now().strftime('%H:%M:%S')}. {outcome}",
                "notification_id": f"perioder_test_notification_{self._entry.entry_id}",
            },
        )


class ConfirmPillTakenButton(ButtonEntity):
    """Pressing this logs today's dose as taken.

    v0.9.7: if contraception tracking wasn't active yet, this also
    auto-activates it (see storage.py's `async_log_pill_taken()`) - so this
    button alone is enough for the common "just start taking it" case, and
    `date.*_pack_start_date` is only needed to explicitly (re)set/backdate
    the pack start date to something other than today.
    """

    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._data = data
        self._attr_translation_key = "confirm_pill_taken"
        self.entity_id = f"button.{slugify(entry.title)}_confirm_pill_taken"
        self._attr_unique_id = f"{entry.entry_id}_confirm_pill_taken"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Perioder",
        )

    async def async_press(self) -> None:
        await self._data.async_log_pill_taken(local_today())
        # v0.9.34: re-check/reschedule immediately - a confirmed dose can
        # decrement pills_in_stock past the low-stock threshold, or clear
        # today's reminder/escalation, and neither should wait for the (now
        # much coarser) _HEARTBEAT ceiling. Same pattern switch.py/select.py/
        # time.py already use for their own settings.
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()


class UndoPillTodayButton(ButtonEntity):
    """Pressing this deletes today's `pill_log` entry (if any) and gives the
    stock decrement back if it was "taken" - see storage.py's
    `async_undo_pill_taken()` (M8, v0.9.40, PARAMETERS-AND-UI.md 4.4).
    """

    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._data = data
        self._attr_translation_key = "undo_pill_today"
        self.entity_id = f"button.{slugify(entry.title)}_undo_pill_today"
        self._attr_unique_id = f"{entry.entry_id}_undo_pill_today"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Perioder",
        )

    async def async_press(self) -> None:
        await self._data.async_undo_pill_taken(local_today())
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()


class BoughtPackButton(ButtonEntity):
    """Pressing this adds one full pack (`pack_size` tablets) to
    `number.*_pills_in_stock` in one tap (M8, v0.9.40).
    """

    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry, data: PerioderData) -> None:
        self._entry = entry
        self._data = data
        self._attr_translation_key = "bought_pack"
        self.entity_id = f"button.{slugify(entry.title)}_bought_pack"
        self._attr_unique_id = f"{entry.entry_id}_bought_pack"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Perioder",
        )

    async def async_press(self) -> None:
        pack_size = get_settings(self._entry)[CONF_PACK_SIZE]
        await self._data.async_set_pills_in_stock(self._data.pills_in_stock + pack_size)
        if self._data.async_request_reschedule is not None:
            await self._data.async_request_reschedule()


class LogSymptomButton(ButtonEntity):
    """Pressing this logs one symptom (see const.SYMPTOMS) with a timestamp."""

    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry, data: PerioderData, symptom: str) -> None:
        self._data = data
        self._symptom = symptom
        self._attr_translation_key = f"log_symptom_{symptom}"
        self.entity_id = f"button.{slugify(entry.title)}_log_symptom_{symptom}"
        self._attr_unique_id = f"{entry.entry_id}_log_symptom_{symptom}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Perioder",
        )

    async def async_press(self) -> None:
        await self._data.async_log_symptom(self._symptom)

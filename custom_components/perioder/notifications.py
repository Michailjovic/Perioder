"""Notification dispatch for Perioder (M4).

Two audiences, both resolved from a Home Assistant `device_id` (picked via
`DeviceSelector(integration="mobile_app")` in Config/Options Flow) to that
device's legacy per-device `notify.mobile_app_<slug>` service - deliberately
NOT the newer (HA 2024.10+) `notify.send_message` entity action, even though
that looks like the "modern"/correct choice.

Confirmed live 2026-08-09: `notify.send_message` rejects any extra `data`
payload at all - `voluptuous.Invalid: extra keys not allowed @ data['data']`
- for a mobile_app notify entity. It only supports a plain `title`/`message`,
not actionable buttons, Android channel/importance, iOS interruption-level/
critical sound, or any other companion-app-specific field this integration
needs (`pill_actions()`, `INTENSITY_DATA`, below). This is a confirmed,
still-open Home Assistant limitation as of 2026.8 - see
https://github.com/orgs/home-assistant/discussions/3684 ("Support advanced
companion app notification options for notify entities and groups", opened
2026-05-07, unresolved) - not a bug in this integration. The legacy
per-device service is still the only way to send anything beyond a bare
title/message; this is why v0.9.20's actionable buttons only ever "worked"
for the plain-message test-notification button (no `data=` argument, so it
never hit this) and never for the actual daily reminder until now. If HA
ever adds real support for this to `notify.send_message`, this module is
the only place that would need to change.

If no matching legacy service is found (e.g. mobile_app device removed, its
name changed since `owner_notify_device`/a supporter's `device_id` was
picked, or a future HA version finally drops the legacy service), the call
is skipped with a warning instead of raising - a bad/stale notify target for
one supporter shouldn't block anything else in the integration.

- `async_notify_owner()`: the cycle owner's own device (`owner_notify_device`
  setting) - used for the daily contraception reminder/escalation.
- `async_notify_supporters()`: every supporter subscribed to the given
  category (see const.SUPPORTER_CATEGORIES), respecting each supporter's own
  `detail_level` (general vs. detailed message).

v0.8.0 adds `pill_actions()`: the two mobile_app notification actions
("Vzal(a) jsem" / "Odložit") attached to the owner's reminder/escalation
notifications, via the legacy service's `data.actions` field. Tapping one
fires the `mobile_app_notification_action` event, handled in __init__.py.
"""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import slugify

from .const import (
    ACTION_APPLY_DRIFT_PREFIX,
    ACTION_CATCHUP_ALL_MISSED_PREFIX,
    ACTION_CATCHUP_ALL_TAKEN_PREFIX,
    ACTION_CONFIRM_PILL_LATE_PREFIX,
    ACTION_DISMISS_DRIFT_PREFIX,
    ACTION_CONFIRM_PILL_PREFIX,
    ACTION_NO_PILLS_PREFIX,
    ACTION_PACK_STARTED_PREFIX,
    ACTION_PERIOD_NOT_YET_PREFIX,
    ACTION_PERIOD_STARTED_TODAY_PREFIX,
    ACTION_POSTPONE_PILL_PREFIX,
    ACTION_STILL_PERIOD_PREFIX,
    ACTION_STOCK_OK_PREFIX,
    ACTION_WATCHDOG_ISSUE_PREFIX,
    ACTION_WATCHDOG_SKIP_PREFIX,
    ACTION_WATCHDOG_STILL_TAKING_PREFIX,
    CONF_OWNER_NOTIFY_DEVICE,
    DETAIL_DETAILED,
    INTENSITY_CRITICAL,
    INTENSITY_NORMAL,
    INTENSITY_QUIET,
    INTENSITY_URGENT,
)
from .settings import get_settings, get_supporters

_LOGGER = logging.getLogger(__name__)

# v0.9.37 - stable per-entry, per-kind notification tag/group so a new
# Perioder push replaces the previous one of the same kind in the phone's
# notification shade instead of stacking next to it forever. Confirmed
# live 2026-08-29: with no `tag` at all (the state before this), every
# daily reminder AND every escalation nag created a brand new, separate
# notification - Alina kept *seeing* old "Čas na prášek" / "Stále
# nepotvrzeno" notifications sitting in her shade well into the pack's
# pause week (her period), even though `_async_check_contraception_notifications()`
# in __init__.py had already correctly stopped sending anything new the
# moment `pill_math.is_pill_day()` turned false for the day - it looked
# exactly like "still getting reminded to take the pill during my period",
# but nothing new was actually being sent, the old ones just never got
# cleaned up. Fixed two ways: every send below now carries a stable tag
# (`notification_tag()`) so the next one replaces instead of stacking, and
# __init__.py explicitly clears the pill-reminder tag
# (`async_clear_owner_notification()`) the moment a dose is confirmed taken
# or the pack enters a pause day - self-healing even for notifications
# already sent under the pre-fix code.
NOTIFICATION_GROUP = "perioder"

TAG_PILL_REMINDER = "pill_reminder"
TAG_MISSED_DOSE = "missed_dose"
TAG_RESTOCK = "restock"
TAG_LOW_STOCK = "low_stock"
TAG_PERIOD_HEADS_UP = "period_heads_up"
TAG_PMS_WINDOW = "pms_window"
TAG_FERTILITY_WINDOW = "fertility_window"
# M8 (v0.9.39) - ASK_PERIOD and WAIT_RESTART deliberately SHARE one tag:
# "at most one open question at a time" (PARAMETERS-AND-UI.md 2.2) means a
# new one replacing the old one in the phone's shade is the correct
# behaviour, not a bug to avoid. The stock check is independent of that
# conversation (can fire alongside it) so it gets its own tag.
TAG_CONVERSATION = "conversation"
TAG_STOCK_CHECK = "stock_check"
# M8 phase C (v0.9.40) - the catch-up prompt and the skip-ended notice each
# get their own tag: neither is part of the ASK_PERIOD/WAIT_RESTART "one
# open question at a time" conversation, and both can legitimately fire
# alongside it.
TAG_CATCHUP = "catchup"
TAG_SKIP_ENDED = "skip_ended"
TAG_LONG_PAUSE = "long_pause"  # v0.10.2 (#10)
# M8 phase D (v0.10.0) - own tags, same reasoning: neither shares the "one
# open question" ASK_PERIOD/WAIT_RESTART slot, and both can legitimately
# fire alongside it or each other.
TAG_DRIFT = "drift"
TAG_WATCHDOG = "watchdog"


def notification_tag(entry_id: str, kind: str) -> str:
    """A stable per-(entry, kind) notification tag - see the module note above."""
    return f"perioder_{kind}_{entry_id}"


# v0.9.20 - how pushy the daily reminder/escalation should be, see
# const.py's NOTIFICATION_INTENSITIES. Field names/values are the mobile_app
# notify platform's own `data` payload, documented at
# https://companion.home-assistant.io/docs/notifications/notifications-basic
# (channel/importance/priority/ttl - Android) and
# https://companion.home-assistant.io/docs/notifications/critical-notifications
# (push.interruption-level/push.sound - iOS). Android channels are
# per-*name* - the first notification sent to a given channel name creates
# it with that importance and that sticks even if a later notification asks
# for a different importance on the same name (Android's own rule, not
# something this integration controls) - that's why each intensity gets its
# own distinct channel name rather than trying to vary importance within one
# shared "Perioder" channel. "critical" deliberately reuses Android's
# reserved `alarm_stream` channel name (see the Companion docs' "Android
# Alarm Stream" section) instead of a custom name - that's the one that
# actually bypasses silent/vibrate mode, which is the whole point of the
# "kritická" tier; a custom channel at "high" importance (what "urgent"
# uses) still respects the phone's ringer mode.
INTENSITY_DATA: dict[str, dict[str, Any]] = {
    INTENSITY_QUIET: {
        "channel": "Perioder – tichá",
        "importance": "low",
        "push": {"interruption-level": "passive"},
    },
    INTENSITY_NORMAL: {
        "channel": "Perioder",
        "importance": "default",
        "push": {"interruption-level": "active"},
    },
    INTENSITY_URGENT: {
        "channel": "Perioder – naléhavá",
        "importance": "high",
        "priority": "high",
        "ttl": 0,
        "push": {"interruption-level": "time-sensitive"},
    },
    INTENSITY_CRITICAL: {
        "channel": "alarm_stream",
        "importance": "high",
        "priority": "high",
        "ttl": 0,
        "push": {
            "interruption-level": "critical",
            "sound": {"name": "default", "critical": 1, "volume": 1.0},
        },
    },
}


def intensity_data(level: str) -> dict[str, Any]:
    """The `data` payload fragment for one notification intensity level.

    Falls back to `INTENSITY_NORMAL`'s payload for an unrecognized level
    (e.g. a config entry from before this setting existed) rather than
    raising - a bad/missing intensity should never be the reason a
    reminder fails to send.
    """
    return dict(INTENSITY_DATA.get(level, INTENSITY_DATA[INTENSITY_NORMAL]))


def pill_actions(entry_id: str) -> list[dict[str, str]]:
    """Notification actions for the owner's daily reminder/escalation.

    The action identifiers are suffixed with `entry_id` so the shared event
    listener in __init__.py can tell which cycle owner a tap belongs to, and
    so two different Perioder entries never collide in the mobile app.
    """
    return [
        {"action": f"{ACTION_CONFIRM_PILL_PREFIX}{entry_id}", "title": "Vzal(a) jsem"},
        {"action": f"{ACTION_POSTPONE_PILL_PREFIX}{entry_id}", "title": "Odložit"},
    ]


def escalation_actions(entry_id: str) -> list[dict[str, str]]:
    """M8, v0.9.39 (S1) - the escalation gains a third action covering the
    single most common real-world deviation: she took it and just didn't
    tap the notification. Exactly 3 actions - the Companion app's hard cap
    (see const.py's `ACTION_*` note / IMPLEMENTATION-BRIEF.md
    non-negotiable 4).
    """
    return [
        {"action": f"{ACTION_CONFIRM_PILL_PREFIX}{entry_id}", "title": "Vzal(a) jsem"},
        {"action": f"{ACTION_CONFIRM_PILL_LATE_PREFIX}{entry_id}", "title": "Vzala jsem, jen nepotvrdila"},
        {"action": f"{ACTION_POSTPONE_PILL_PREFIX}{entry_id}", "title": "Odložit"},
    ]


def ask_period_actions(entry_id: str) -> list[dict[str, str]]:
    """M8, v0.9.39 - PARAMETERS-AND-UI.md 2.2's ASK_PERIOD question."""
    return [
        {"action": f"{ACTION_PERIOD_STARTED_TODAY_PREFIX}{entry_id}", "title": "Začala dnes"},
        {"action": f"{ACTION_PERIOD_NOT_YET_PREFIX}{entry_id}", "title": "Ještě ne"},
    ]


def wait_restart_actions(entry_id: str) -> list[dict[str, str]]:
    """M8, v0.9.39 - PARAMETERS-AND-UI.md 2.2's WAIT_RESTART question -
    "the restart question IS day 1's pill reminder". `ACTION_NO_PILLS_PREFIX`
    here doubles as the stock check's own "Nemám" action below - same
    effect either way (stock = 0, notify supporters, re-arm).
    """
    return [
        {"action": f"{ACTION_PACK_STARTED_PREFIX}{entry_id}", "title": "Začala jsem"},
        {"action": f"{ACTION_STILL_PERIOD_PREFIX}{entry_id}", "title": "Ještě mám periodu"},
        {"action": f"{ACTION_NO_PILLS_PREFIX}{entry_id}", "title": "Nemám balení"},
    ]


def stock_check_actions(entry_id: str) -> list[dict[str, str]]:
    """M8, v0.9.39 (B5) - the conditional "do you have the next pack" check."""
    return [
        {"action": f"{ACTION_STOCK_OK_PREFIX}{entry_id}", "title": "Mám"},
        {"action": f"{ACTION_NO_PILLS_PREFIX}{entry_id}", "title": "Nemám"},
    ]


def catchup_actions(entry_id: str) -> list[dict[str, str]]:
    """M8 phase C (v0.9.40) - the catch-up prompt (PARAMETERS-AND-UI.md
    4.2b). Tapping the notification BODY (not a button) opens her
    dashboard instead, for the mixed yes/no case these two buttons can't
    express - see `data.clickAction` at the call site in __init__.py.
    """
    return [
        {"action": f"{ACTION_CATCHUP_ALL_TAKEN_PREFIX}{entry_id}", "title": "Ano, všechny"},
        {"action": f"{ACTION_CATCHUP_ALL_MISSED_PREFIX}{entry_id}", "title": "Ne, žádný"},
    ]


def drift_actions(entry_id: str, proposed_date: str) -> list[dict[str, str]]:
    """M8 phase D (v0.10.0, NOTIFICATION-LOGIC-PLAN.md 6.6 rule 4). The
    apply action encodes the proposed date in the action id itself
    (`PERIODER_APPLY_DRIFT_{iso_date}_{entry_id}`) so the handler in
    __init__.py can re-run `assess_drift()` before applying it - the
    notification may be days old by the time it's tapped.
    """
    return [
        {"action": f"{ACTION_APPLY_DRIFT_PREFIX}{proposed_date}_{entry_id}", "title": "Posunout"},
        {"action": f"{ACTION_DISMISS_DRIFT_PREFIX}{entry_id}", "title": "Je to správně"},
    ]


def watchdog_actions(entry_id: str) -> list[dict[str, str]]:
    """M8 phase D (v0.10.0, NOTIFICATION-LOGIC-PLAN.md 6.4)."""
    return [
        {"action": f"{ACTION_WATCHDOG_STILL_TAKING_PREFIX}{entry_id}", "title": "Beru dál"},
        {"action": f"{ACTION_WATCHDOG_SKIP_PREFIX}{entry_id}", "title": "Neberu toto balení"},
        {"action": f"{ACTION_WATCHDOG_ISSUE_PREFIX}{entry_id}", "title": "Něco nesedí"},
    ]


def _legacy_notify_service(hass: HomeAssistant, device_id: str) -> str | None:
    """The legacy per-device `notify.mobile_app_<slug>` service name for a
    mobile_app device, if one is currently registered - see module
    docstring for why this (not `notify.send_message`) is what actually
    gets called.

    v0.9.24 slugified `device.name` (the device registry's own name field)
    - wrong, confirmed live 2026-08-09: a device the user later renamed via
    Settings > Devices ("1plus") still failed with "no legacy
    notify.mobile_app_* service found", even though it was correctly
    selected as `owner_notify_device`. The legacy service's slug is fixed
    at mobile_app registration time from the *push-registration* device
    name (`config_entry.data["device_name"]`, the `mobile_app` integration's
    own `ATTR_DEVICE_NAME`) - it does NOT get renamed when the user renames
    the device afterwards in the UI. `device.name`/`device.name_by_user`
    can legitimately differ from that original registration name, so
    slugifying either of them can point at a service that was never
    created.

    Fixed by trying, in order of decreasing authority: every mobile_app
    config entry's own stored `device_name` (the actual source the legacy
    service slug was built from), then `device.name_by_user`, then
    `device.name` - first one that resolves to a service that actually
    exists wins. A device normally only has one mobile_app config entry, so
    in practice this is "try the real registration name, then fall back to
    whatever's shown in the UI".
    """
    device = dr.async_get(hass).async_get(device_id)
    if device is None:
        return None

    candidates: list[str] = []
    for entry_id in device.config_entries:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is not None and entry.domain == "mobile_app":
            registered_name = entry.data.get("device_name")
            if registered_name:
                candidates.append(registered_name)
    if device.name_by_user:
        candidates.append(device.name_by_user)
    if device.name:
        candidates.append(device.name)

    tried: list[str] = []
    for name in candidates:
        service = f"mobile_app_{slugify(name)}"
        if service in tried:
            continue
        tried.append(service)
        if hass.services.has_service("notify", service):
            return service

    _LOGGER.debug(
        "Perioder: no legacy notify.mobile_app_* service matched device %s - tried %s",
        device_id,
        tried,
    )
    return None


async def async_send_to_device(
    hass: HomeAssistant, device_id: str, title: str, message: str, *, data: dict[str, Any] | None = None
) -> bool:
    """Send a notification to a device_id, or log a warning if it can't be resolved.

    `data` is passed straight through as the legacy service's own `data`
    field - e.g. `{"actions": pill_actions(entry_id)}` for actionable
    buttons, or an `INTENSITY_DATA` entry for channel/importance/push.

    Returns whether a legacy service was actually found and called (M8, A7)
    - `async_notify_owner()` uses this to feed invariant I5's consecutive-
    failure counter. Supporter/clear-notification callers ignore the return
    value; a bad/stale target for one of them shouldn't block anything else.
    """
    service = _legacy_notify_service(hass, device_id)
    if service is None:
        _LOGGER.warning(
            "Perioder: no legacy notify.mobile_app_* service found for device %s - notification not sent (%s)",
            device_id,
            title,
        )
        return False

    payload: dict[str, Any] = {"title": title, "message": message}
    if data:
        payload["data"] = data
    await hass.services.async_call("notify", service, payload, blocking=False)
    return True


async def _async_track_owner_notify_result(hass: HomeAssistant, entry, perioder_data, success: bool) -> None:
    """Invariant I5 (NOTIFICATION-LOGIC-PLAN.md section 4) - a send that
    silently no-ops is worse than no notification, because the debug trace
    happily reports success for everything *around* it. Counts consecutive
    failed owner sends in storage and raises/dismisses a stable-id
    `persistent_notification` (admin-facing) at >= 2 in a row - the same
    "update the same notification in place" pattern
    `_async_update_debug_trace()` uses in __init__.py.

    Wrapped in its own try/except: this bookkeeping must never be the
    reason a notification call raises.
    """
    try:
        await perioder_data.async_mark_notify_result(success)
        failures = perioder_data.notifications.get("notify_failures", 0)
        notification_id = f"perioder_notify_failure_{entry.entry_id}"
        if failures >= 2:
            await hass.services.async_call(
                "persistent_notification",
                "create",
                {
                    "title": f"Perioder – {entry.title}: odesílání ownerovi selhává",
                    "message": (
                        f"Posledních {failures} pokusů o odeslání push notifikace ownerovi selhalo - "
                        "zkontroluj owner_notify_device v Nastavení > Zařízení a služby > Perioder."
                    ),
                    "notification_id": notification_id,
                },
            )
        else:
            await hass.services.async_call(
                "persistent_notification", "dismiss", {"notification_id": notification_id}
            )
    except Exception:  # noqa: BLE001 - see docstring
        _LOGGER.exception("Perioder: could not update notify-failure tracking for '%s'", entry.title)


async def async_clear_notification(hass: HomeAssistant, device_id: str, tag: str) -> None:
    """Dismiss a previously sent tagged notification on one device, if it's
    still showing (v0.9.37).

    Companion-app convention: sending `message: "clear_notification"` with
    the same `tag` a notification was sent with removes it from the
    phone's shade - see
    https://companion.home-assistant.io/docs/notifications/notifications-basic/#clearing-a-notification.
    A no-op if nothing with that tag is currently showing, so this is safe
    to call unconditionally as a self-heal (e.g. every time a pause day is
    reached), not just right after the matching send.
    """
    await async_send_to_device(hass, device_id, "", "clear_notification", data={"tag": tag})


async def async_clear_owner_notification(hass: HomeAssistant, entry, tag: str) -> None:
    """Dismiss a tagged notification on the cycle owner's own device, if one
    is configured - same device lookup as `async_notify_owner()` below.
    """
    device_id = get_settings(entry).get(CONF_OWNER_NOTIFY_DEVICE)
    if not device_id:
        return
    await async_clear_notification(hass, device_id, tag)


async def async_clear_supporter_notifications(
    hass: HomeAssistant, entry, category: str, tag: str
) -> None:
    """Dismiss a tagged notification on every supporter subscribed to
    `category` (v0.10.1).

    The counterpart to `async_clear_owner_notification()` for the two
    notification kinds that only ever reach supporters. Before this,
    TAG_RESTOCK and TAG_LOW_STOCK were the only kinds with no proactive
    clear at all: a stale "balení brzy dojde" push sat in the shade
    indefinitely once the condition behind it had gone away, which reads as
    a live warning and is the exact confusion the v0.9.37 tag work was
    supposed to end. Same device lookup and same fail-soft behaviour as
    `async_notify_supporters()`.
    """
    for supporter in get_supporters(entry):
        if category not in supporter.get("categories", []):
            continue
        await async_clear_notification(hass, supporter["device_id"], tag)


async def async_notify_owner(
    hass: HomeAssistant,
    entry,
    title: str,
    message: str,
    *,
    data: dict[str, Any] | None = None,
    perioder_data: Any | None = None,
) -> None:
    """Notify the cycle owner's own device, if one is configured.

    `perioder_data` (M8, A7) - pass the entry's `PerioderData` to feed
    invariant I5's consecutive-failure counter from the *service
    resolution* outcome specifically (not from "no device configured at
    all", a distinct and already-visible setup issue). Callers that don't
    need failure tracking (or don't have a PerioderData handy) can omit it.
    """
    device_id = get_settings(entry).get(CONF_OWNER_NOTIFY_DEVICE)
    if not device_id:
        _LOGGER.debug(
            "Perioder: no owner_notify_device configured for '%s' - skipping owner notification (%s)",
            entry.title,
            title,
        )
        return
    sent = await async_send_to_device(hass, device_id, title, message, data=data)
    if perioder_data is not None:
        await _async_track_owner_notify_result(hass, entry, perioder_data, sent)


async def async_notify_supporters(
    hass: HomeAssistant,
    entry,
    category: str,
    *,
    title: str,
    general_message: str,
    detailed_message: str,
    data: dict[str, Any] | None = None,
) -> None:
    """Notify every supporter subscribed to `category`, at their own detail level.

    `data` (v0.9.37) is passed through unchanged to every supporter this
    reaches - normally just `{"tag": ..., "group": NOTIFICATION_GROUP}` so
    repeat notices of the same kind replace each other instead of piling
    up, same reasoning as the owner's reminder/escalation - see the module
    note above.
    """
    for supporter in get_supporters(entry):
        if category not in supporter.get("categories", []):
            continue
        message = detailed_message if supporter.get("detail_level") == DETAIL_DETAILED else general_message
        await async_send_to_device(hass, supporter["device_id"], title, message, data=data)

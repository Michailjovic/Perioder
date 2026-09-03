"""Constants for the Perioder integration."""
from __future__ import annotations

DOMAIN = "perioder"

STORAGE_VERSION = 1
STORAGE_KEY_PREFIX = "perioder"

# Config / options keys - core settings
CONF_NAME = "name"
CONF_CYCLE_LENGTH = "cycle_length"
CONF_PERIOD_DURATION = "period_duration"
CONF_GOAL = "goal"
CONF_PMS_WINDOW_DAYS = "pms_window_days"
CONF_REGIMEN_TYPE = "regimen_type"
CONF_PACK_SIZE = "pack_size"
CONF_PAUSE_DAYS = "pause_days"
CONF_REMINDER_TIME = "reminder_time"

# Config / options keys - notifications (M4)
CONF_OWNER_NOTIFY_DEVICE = "owner_notify_device"
CONF_ESCALATION_GRACE_MINUTES = "escalation_grace_minutes"
CONF_ESCALATION_REPEAT_MINUTES = "escalation_repeat_minutes"
CONF_ESCALATION_MAX_COUNT = "escalation_max_count"
CONF_RESTOCK_DAYS_BEFORE = "restock_days_before"

# Config / options keys - cycle transition notifications (v0.9.29, closes
# the M4 scope note - see __init__.py's module docstring). Only "period"
# needs its own setting: it's a "days before" heads-up
# (CATEGORY_PERIOD = "blížící se perioda", see SUPPORTER_CATEGORIES below),
# unlike the "pms"/"fertility" categories, whose notification simply fires
# the moment their already-configurable window starts (pms_window_days /
# the fixed fertile_window() calendar-day math) - nothing new to set there.
CONF_PERIOD_HEADS_UP_DAYS = "period_heads_up_days"

# Config / options keys - M8 conversation / drift (v0.9.39, see
# IMPLEMENTATION-BRIEF.md / PARAMETERS-AND-UI.md section 2.2 and
# NOTIFICATION-LOGIC-PLAN.md section 6.9). `pack_start_notify_time` is a
# deliberately separate, morning time from `reminder_time` - ASK_PERIOD and
# the stock check are "is the pack/pill in the drawer" preparation
# questions, not the evening dose reminder itself.
CONF_PACK_START_NOTIFY_TIME = "pack_start_notify_time"
CONF_DRIFT_DETECTION_ENABLED = "drift_detection_enabled"
CONF_WATCHDOG_DAYS = "watchdog_days"
CONF_BLEED_OFFSET_DAYS = "bleed_offset_days"

# Config / options keys - shared calendar (M5)
CONF_SHARED_CALENDAR_CATEGORIES = "shared_calendar_categories"

# Config / options keys - pill stock (v0.8.0)
CONF_LOW_STOCK_THRESHOLD = "low_stock_threshold"

# Config / options keys - notification intensity (v0.9.20)
CONF_NOTIFICATION_INTENSITY = "notification_intensity"

# Config / options keys - M8 phase C (v0.9.40) - where her own dashboard
# view lives, so the catch-up prompt notification (section 4.2b) can set
# `data.clickAction` and open the card directly instead of only offering
# the two "all yes"/"all no" buttons for what is often a mixed answer.
# Optional; empty means no clickAction is set (existing behaviour, just no
# tap-to-open).
CONF_OWNER_DASHBOARD_PATH = "owner_dashboard_path"

# Config / options keys - debug trace on/off (v0.9.27) - the persistent_
# notification + sensor.*_notification_debug that _async_update_debug_trace()
# (see __init__.py) writes after every check. Default stays on: it's what
# made every notification bug this integration has ever had diagnosable
# without guessing - but once things are working it's a standing bell-icon
# notification some people would rather not see, hence a real on/off.
CONF_DEBUG_NOTIFICATIONS = "debug_notifications_enabled"

DEFAULT_CYCLE_LENGTH = 28
DEFAULT_PERIOD_DURATION = 5
DEFAULT_GOAL = "track"
DEFAULT_PMS_WINDOW_DAYS = 4
DEFAULT_REGIMEN_TYPE = "21_7"
DEFAULT_REMINDER_TIME = "21:00:00"
DEFAULT_DEBUG_NOTIFICATIONS = True

# Grace period before "pending" becomes "missed" (also used by pill_status()
# for the sensor, so the displayed status and the notification engine always
# agree on what "missed" means). Repeat/max count control the escalation
# nag to the owner after that point; none of this affects supporters, who
# only ever get one missed_dose notification per day (see notifications.py).
DEFAULT_ESCALATION_GRACE_MINUTES = 60
DEFAULT_ESCALATION_REPEAT_MINUTES = 30
DEFAULT_ESCALATION_MAX_COUNT = 3
DEFAULT_RESTOCK_DAYS_BEFORE = 3
DEFAULT_PERIOD_HEADS_UP_DAYS = 2  # 0 disables the "blížící se perioda" heads-up entirely

DEFAULT_PACK_START_NOTIFY_TIME = "09:00:00"
DEFAULT_DRIFT_DETECTION_ENABLED = True
DEFAULT_WATCHDOG_DAYS = 3  # 0 disables
DEFAULT_BLEED_OFFSET_DAYS = 2
DEFAULT_OWNER_DASHBOARD_PATH = ""

# How pushy the daily reminder + its escalation should be on the owner's
# phone (v0.9.20) - only these two notifications; not supporters, not the
# one-shot restock/low-stock notices. Maps to concrete mobile_app `data`
# fields in notifications.py's INTENSITY_DATA (Android notification channel/
# importance, iOS interruption-level/critical sound) - see that module for
# the actual payloads and links to the Home Assistant Companion docs they're
# based on.
INTENSITY_QUIET = "quiet"
INTENSITY_NORMAL = "normal"
INTENSITY_URGENT = "urgent"
INTENSITY_CRITICAL = "critical"
NOTIFICATION_INTENSITIES = [INTENSITY_QUIET, INTENSITY_NORMAL, INTENSITY_URGENT, INTENSITY_CRITICAL]
DEFAULT_NOTIFICATION_INTENSITY = INTENSITY_NORMAL

# Below this many physical pills left at home, warn once (until restocked).
# Separate from restock_days_before: that one is about the *current pack*
# (its active days are running out - time to open a new one); this one is
# about the *physical supply at home* (number.*_pills_in_stock) - do you
# actually have a next pack, or do you need to go buy more. See v0.8.0.
DEFAULT_LOW_STOCK_THRESHOLD = 5

# Which block types show up (generically, no detail) on calendar.*_shared_calendar.
# The cycle owner picks these (see ANALYZA-A-ROADMAP.md section 2.7); in this
# project's admin-controlled model (section 2.5) that choice is still made
# via Options Flow/update_settings like every other setting.
SHARED_CALENDAR_PMS = "pms"
SHARED_CALENDAR_PERIOD = "period"
SHARED_CALENDAR_FERTILE = "fertile"
SHARED_CALENDAR_PAUSE = "pause"
SHARED_CALENDAR_CATEGORIES = [
    SHARED_CALENDAR_PMS,
    SHARED_CALENDAR_PERIOD,
    SHARED_CALENDAR_FERTILE,
    SHARED_CALENDAR_PAUSE,
]
DEFAULT_SHARED_CALENDAR_CATEGORIES = [SHARED_CALENDAR_PERIOD]

# Goals - what the cycle owner is currently using the tracking for.
GOAL_TRACK = "track"
GOAL_AVOID = "avoid"
GOAL_PLAN = "plan"
GOALS = [GOAL_TRACK, GOAL_AVOID, GOAL_PLAN]

# Contraception regimen types.
REGIMEN_21_7 = "21_7"
REGIMEN_24_4 = "24_4"
REGIMEN_CONTINUOUS = "continuous"
REGIMEN_CUSTOM = "custom"
REGIMEN_TYPES = [REGIMEN_21_7, REGIMEN_24_4, REGIMEN_CONTINUOUS, REGIMEN_CUSTOM]

# (pack_size, pause_days) for the built-in regimen types.
# REGIMEN_CUSTOM has no fixed pair - pack_size/pause_days come from config instead.
REGIMEN_PACK_DEFAULTS: dict[str, tuple[int, int]] = {
    REGIMEN_21_7: (21, 7),
    REGIMEN_24_4: (24, 4),
    REGIMEN_CONTINUOUS: (28, 0),
}

# Cycle phases.
PHASE_MENSTRUATION = "menstruation"
PHASE_FOLLICULAR = "follicular"
PHASE_OVULATION = "ovulation"
PHASE_LUTEAL = "luteal"

# Fertility levels.
#
# `suppressed` (v0.11.0) is not a point on the fertile/low/safer scale - it
# means the question does not apply right now, because hormonal contraception
# is being taken and no dose in the last full pack cycle was recorded as
# missed. Before this existed, `sensor.*_fertility` reported a calendar
# estimate unconditionally, and `settings.effective_cycle_length()`
# deliberately derives the cycle length from the *pack rhythm* while
# contraception is active - so the sensor was computing days 10-17 of the
# pack schedule and labelling them "fertile" for someone whose ovulation is
# suppressed. That is not a conservative error, it is a false statement about
# the quantity the sensor is named after, and it is one a user could act on.
FERTILITY_FERTILE = "fertile"
FERTILITY_LOW = "low"
FERTILITY_SAFER = "safer"
FERTILITY_SUPPRESSED = "suppressed"
FERTILITY_LEVELS = [FERTILITY_FERTILE, FERTILITY_LOW, FERTILITY_SAFER, FERTILITY_SUPPRESSED]

# Contraception day status.
CONTRACEPTION_TAKEN = "taken"
CONTRACEPTION_PENDING = "pending"
CONTRACEPTION_PAUSED = "paused"
CONTRACEPTION_INACTIVE = "inactive"
CONTRACEPTION_MISSED = "missed"

# Supporter notification categories.
CATEGORY_PMS = "pms"
CATEGORY_PERIOD = "period"
CATEGORY_CONTRACEPTION_RESTOCK = "contraception_restock"
CATEGORY_MISSED_DOSE = "missed_dose"
CATEGORY_FERTILITY = "fertility"
SUPPORTER_CATEGORIES = [
    CATEGORY_PMS,
    CATEGORY_PERIOD,
    CATEGORY_CONTRACEPTION_RESTOCK,
    CATEGORY_MISSED_DOSE,
    CATEGORY_FERTILITY,
]

# Supporter notification detail level.
DETAIL_GENERAL = "general"
DETAIL_DETAILED = "detailed"
DETAIL_LEVELS = [DETAIL_GENERAL, DETAIL_DETAILED]

# Mobile app push-notification action identifiers (v0.8.0) - suffixed with a
# config entry_id at send time so multiple cycle owners in one Home Assistant
# don't collide, and so the shared event listener in __init__.py knows which
# entry's storage/settings to act on. See notifications.py / __init__.py.
ACTION_CONFIRM_PILL_PREFIX = "PERIODER_CONFIRM_PILL_"
ACTION_POSTPONE_PILL_PREFIX = "PERIODER_POSTPONE_PILL_"
# M8 (v0.9.39) - the ASK_PERIOD / WAIT_RESTART conversation and the
# conditional stock check, PARAMETERS-AND-UI.md section 2.2. Reused across
# more than one notification where the effect is identical (e.g.
# ACTION_NO_PILLS_PREFIX answers both WAIT_RESTART's "Nemám balení" button
# and the stock check's "Nemám" button - same underlying action).
ACTION_PERIOD_STARTED_TODAY_PREFIX = "PERIODER_PERIOD_TODAY_"
ACTION_PERIOD_NOT_YET_PREFIX = "PERIODER_PERIOD_NOT_YET_"
ACTION_PACK_STARTED_PREFIX = "PERIODER_PACK_STARTED_"
ACTION_STILL_PERIOD_PREFIX = "PERIODER_STILL_PERIOD_"
ACTION_NO_PILLS_PREFIX = "PERIODER_NO_PILLS_"
ACTION_CONFIRM_PILL_LATE_PREFIX = "PERIODER_CONFIRM_PILL_LATE_"
ACTION_STOCK_OK_PREFIX = "PERIODER_STOCK_OK_"
# M8 phase C (v0.9.40) - the catch-up prompt (PARAMETERS-AND-UI.md 4.2b).
ACTION_CATCHUP_ALL_TAKEN_PREFIX = "PERIODER_CATCHUP_ALL_TAKEN_"
ACTION_CATCHUP_ALL_MISSED_PREFIX = "PERIODER_CATCHUP_ALL_MISSED_"
# M8 phase D (v0.10.0) - the drift notification (NOTIFICATION-LOGIC-PLAN.md
# 6.6 rule 4) and the watchdog (rule 5, section 6.4).
ACTION_APPLY_DRIFT_PREFIX = "PERIODER_APPLY_DRIFT_"
ACTION_DISMISS_DRIFT_PREFIX = "PERIODER_DISMISS_DRIFT_"
ACTION_WATCHDOG_STILL_TAKING_PREFIX = "PERIODER_WATCHDOG_STILL_TAKING_"
ACTION_WATCHDOG_SKIP_PREFIX = "PERIODER_WATCHDOG_SKIP_"
ACTION_WATCHDOG_ISSUE_PREFIX = "PERIODER_WATCHDOG_ISSUE_"
EVENT_MOBILE_APP_NOTIFICATION_ACTION = "mobile_app_notification_action"

# Common symptoms for perioder.log_symptom (M2+).
SYMPTOM_CRAMPS = "cramps"
SYMPTOM_HEADACHE = "headache"
SYMPTOM_LOW_ENERGY = "low_energy"
SYMPTOM_MOOD_CHANGE = "mood_change"
SYMPTOMS = [SYMPTOM_CRAMPS, SYMPTOM_HEADACHE, SYMPTOM_LOW_ENERGY, SYMPTOM_MOOD_CHANGE]

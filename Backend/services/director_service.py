"""The director's panel, as a table of contents.

This file was 1576 lines of everything the control panel does, and the reason
that was a problem is not tidiness: it is that a person opening it to change
one number had to read past six unrelated subjects to be sure they had found
the only place that number is computed. The subjects were already marked out
in banner comments; they are modules now, and this file re-exports them so
every caller and every test keeps the import it had.

    director_common       the rule that a day already on Drive is closed
    director_live         who is on shift and who is on the floor, right now
    director_analytics    what was made today, by phase and by person
    director_attendance   overriding a day, and resetting one
    director_day_export   unlocking a day that has already gone to Drive
    director_batteries    the battery catalogue and its label lines
    director_journal      reading the administrative action log back
    director_salary       the payroll workbook

Nothing moved between subjects and nothing changed behaviour: the two shared
helpers lost their leading underscore because a private name imported from
another module is a contradiction, and that is the whole of the diff beyond
the move.

The hardcoded label-keyed ROLE_PRIORITY dict that used to live here is long
retired: roster and report order come from the dictionary the director
drag-orders («Довідник посад») via services/spec_order.spec_priority_map.
"""

from services.director_analytics import (
    get_phases_analytics,
    get_print_analytics,
    get_worker_output,
    worker_output_totals,
)
from services.director_attendance import (
    get_worker_attendance_history,
    override_attendance,
    override_day_attendance,
    reset_day_attendance,
    reset_worker_attendance,
)
from services.director_batteries import (
    create_battery_config,
    create_weight_unit,
    delete_battery_config,
    list_battery_configs,
    list_weight_units,
    update_battery_config,
)
from services.director_common import KYIV_TZ
from services.director_day_export import get_day_export_state, reopen_exported_day
from services.director_journal import get_action_logs
from services.director_live import (
    board_as_read,
    get_live_attendance_board,
    get_live_shifts_status,
)
from services.director_salary import generate_salary_report, list_salary_runs

__all__ = [
    "KYIV_TZ",
    "board_as_read",
    "create_battery_config",
    "create_weight_unit",
    "delete_battery_config",
    "generate_salary_report",
    "get_action_logs",
    "get_day_export_state",
    "get_live_attendance_board",
    "get_live_shifts_status",
    "get_phases_analytics",
    "get_print_analytics",
    "get_worker_attendance_history",
    "get_worker_output",
    "list_battery_configs",
    "list_salary_runs",
    "list_weight_units",
    "override_attendance",
    "override_day_attendance",
    "reopen_exported_day",
    "reset_day_attendance",
    "reset_worker_attendance",
    "update_battery_config",
    "worker_output_totals",
]

"""Staff, posts and the panel's exports, as a table of contents.

This file was 1653 lines covering six unrelated subjects, and the cost of that
is not tidiness: a person opening it to change how a payroll number is refused
had to satisfy themselves that the refusal was not also written somewhere in
the other 1600. The subjects are modules now, and this file re-exports them so
every caller and every test keeps the import it had.

    admin_authority     the rank ladder: who may edit whose card
    admin_leaderboard   the roster every management screen draws
    admin_posts         the «Довідник посад» dictionary the director orders
    admin_people        creating a worker card, correcting one, refusing a copy
    admin_roles         changing what somebody may do, and issuing the password
    admin_archive       taking somebody off the roster, and putting them back
    admin_reports       the Excel downloads and the day merge behind them

Nothing moved between subjects and nothing changed behaviour. Four helpers lost
their leading underscore because they are now imported across modules, and a
private name imported from elsewhere is a contradiction the reader has to stop
and check. That is the whole of the diff beyond the move.
"""

from services.admin_archive import (
    archived_worker_card,
    list_archived_workers,
    list_failed_trainees,
    remove_worker,
    restore_worker,
)
from services.admin_leaderboard import get_leaderboard_data
from services.admin_people import (
    code_conflict_detail,
    contact_conflict_detail,
    create_worker_manually,
    get_worker_contacts,
    normalized_full_name,
    normalized_worker_code,
    undo_employment_change,
    update_worker_profile,
)
from services.admin_posts import (
    MANAGEMENT_SPECIALIZATIONS,
    create_specialization,
    get_specializations,
    reorder_specializations,
    update_specialization_flags,
)
from services.admin_reports import (
    DEFAULT_EXPORT_DAYS,
    KYIV_TZ,
    MAX_EXPORT_ROWS,
    get_attendance_rows,
    get_daily_shift_data,
    get_logs_dataframe,
    get_output_rows,
    get_stats_dataframe,
    get_workers_dataframe,
)
from services.admin_roles import (
    change_worker_password,
    clear_telegram_binding,
    reopen_first_password_window,
    reset_worker_password,
    update_worker_role,
)

__all__ = [
    "DEFAULT_EXPORT_DAYS",
    "KYIV_TZ",
    "MANAGEMENT_SPECIALIZATIONS",
    "MAX_EXPORT_ROWS",
    "archived_worker_card",
    "change_worker_password",
    "clear_telegram_binding",
    "code_conflict_detail",
    "contact_conflict_detail",
    "create_specialization",
    "create_worker_manually",
    "get_attendance_rows",
    "get_daily_shift_data",
    "get_leaderboard_data",
    "get_logs_dataframe",
    "get_output_rows",
    "get_specializations",
    "get_stats_dataframe",
    "get_worker_contacts",
    "get_workers_dataframe",
    "list_archived_workers",
    "list_failed_trainees",
    "normalized_full_name",
    "normalized_worker_code",
    "remove_worker",
    "reopen_first_password_window",
    "reorder_specializations",
    "reset_worker_password",
    "restore_worker",
    "undo_employment_change",
    "update_specialization_flags",
    "update_worker_profile",
    "update_worker_role",
]

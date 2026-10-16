"""«Працює», «Звільнений», «Не пройшов стажування», «Дубль реєстрації» — one rule, read twice.

The owner, 11.09.2026: a person's card should say what they ARE, and the
archive should say why somebody is in it. Until this module the plant had one
column — `workers.archived_at` — so every screen could only say «в архіві»,
the same word over somebody the plant dismissed and somebody whose trial
period ended badly. Those are two different facts about two different people,
and payroll, HR and the foreman who watched the trial all ask them apart.

**The reason is stored, the status is derived.** `workers.archive_reason`
holds one of two codes and nothing else; what a screen prints is computed from
the pair by this function. A second column holding the word itself would need
every writer to keep the two agreeing, and one of them eventually would not —
whereas one column and one rule cannot disagree with itself.

`Frontend/src/lib/workerStatus.ts` carries the same three cases for the
screens, and the two are pinned BY NAME on both sides — `test_worker_status.py`
here, `workerStatus.test.ts` there — so neither can drift without turning the
other's test red in the same push.

One caller this rule deliberately does NOT have: the live roster. A hire
entered for a future Monday waits IN the archive with no reason on them
(`employment_dates.not_yet_started`), so feeding those rows through here would
print «Звільнений» over somebody who starts next week. The roster payload
carries neither column, and that is why.
"""

from datetime import datetime

# Codes `ck_workers_archive_reason` allows, spelled once. Three writers
# stamp this column — the dossier's archive button, a trial resolved as failed
# on a tablet, and the office door to the same question — and a typo in any of
# them would reach the database as a constraint violation instead of a screen.
DISMISSED = "dismissed"
INTERNSHIP_FAILED = "internship_failed"

# «Ш-3»: a card typed twice is archived, never deleted, with the reason
# «Дубль реєстрації». A value of the column since «Ш-6» (f3a8c6d2e914): before
# it the CHECK knew two codes, a duplicate was stored as NULL and read back as
# «Звільнений», and the migration backfilled those from their journal line.
DUPLICATE = "duplicate"

# What a person reads. Ordinary string literals, because these ARE the UI: the
# badge in the archive prints exactly these words.
WORKING_LABEL = "Працює"
DISMISSED_LABEL = "Звільнений"
INTERNSHIP_FAILED_LABEL = "Не пройшов стажування"
DUPLICATE_LABEL = "Дубль реєстрації"


def status_of(archived_at: datetime | None, archive_reason: str | None) -> str:
    """What this person is, from the two columns that know.

    Three cases, in the order they are decided:

    - **not archived** → «Працює». The reason is meaningless here and is not
      read: `ck_workers_archive_reason_archived` already forbids a reason on
      somebody who works, so a row that got this far cannot carry one.
    - **archived, `internship_failed`** → «Не пройшов стажування».
    - **archived, `duplicate`** → «Дубль реєстрації» («Ш-6»).
    - **archived, anything else** → «Звільнений». «Anything else» is `dismissed`
      and, just as importantly, NULL: everybody archived before this column
      existed is in the archive with no reason recorded, and the plant knows
      they left without knowing why. Saying «Звільнений» about them is the
      truth; inventing a third word for «we did not write it down» would put a
      state on screen that no decision ever produced.
    """
    if archived_at is None:
        return WORKING_LABEL
    if archive_reason == INTERNSHIP_FAILED:
        return INTERNSHIP_FAILED_LABEL
    if archive_reason == DUPLICATE:
        return DUPLICATE_LABEL
    return DISMISSED_LABEL

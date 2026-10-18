"""When a trial period is over, and what may be at the end of it.

The rule is the owner's, 27.08.2026: **five different days on which the person
was present for at least an hour**. On the sixth day they are no longer a
trainee. Since «Э-1» (17.10.2026) the five is the post's own number,
`specializations.trainee_days`, set in «Довідник посад». Not five consecutive days and not «a week» — a trainee who comes in on
Monday, Wednesday and Friday has been looked at three times, and that is what
the plant is counting.

Both halves matter and both were said out loud:

- **Different days**, so two marks for one date cannot add up to two days. The
  count is `COUNT(DISTINCT shifts.date)`, and the date is the shift's, not the
  mark's — a correction typed on Monday about Friday is Friday.
- **At least an hour.** A day someone was marked present and went home is not a
  day anybody watched them work. Zero hours with `is_present = true` happens
  routinely: it is what a foreman leaves behind after marking the roster and
  filling in the times later.

What the person becomes is `specializations.trainee_next_posts`, and the shape
of that column narrows the offered list — it never answers by itself. Until
03.09.2026 a single-entry array promoted the person automatically; the owner
ended that («день 6 всегда спрашивает»), and since the trainee flavours merged
into the one `trainee` post the column is normally NULL anyway:

- **one post** — the foreman is asked, with exactly that one on offer.
- **several** — the foreman picks between exactly those, and only the person
  who watched the trainee for five days knows which.
- **NULL or empty** — the foreman picks from every ordinary post.

`assert_promotable` is the floor under all three. A trainee period may not end
in a management post and may not end in another trainee post, whatever is in
the dictionary and whatever arrives in a request body.
"""

from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, and_

from core.role_registry import DEFAULT_ROLE_CODE, known_role, role_rank

if TYPE_CHECKING:
    from database.models import Attendance

# Five different days, the owner's instruction of 27.08.2026 -- and since «Э-1»
# (17.10.2026) only the DEFAULT: every trainee post carries its own number in
# `specializations.trainee_days`, and the nightly pass reads that column, never
# this constant. Two readers keep it: the column's server default says the same
# five, and the HR reminder about the paper status «стажер»
# (`admin_incomplete.finished_paper_trainees`), which has no post to read a
# number from -- it asks whether somebody has worked five days here at all.
DEFAULT_TRAINEE_DAYS = 5
# The bounds `ck_specializations_trainee_days` holds the column to («Э-1»).
TRAINEE_DAYS_MIN = 1
TRAINEE_DAYS_MAX = 60

# «присутствует ≥1 часа» — sixty minutes, counted as hours*60 + minutes so that
# a mark of «0 год 90 хв» is the hour and a half it plainly is.
MIN_MINUTES_PER_DAY = 60


def qualifying_mark(attendance: "type[Attendance]") -> ColumnElement[bool]:
    """Whether one attendance row is a day somebody watched this person work.

    Both halves of the owner's rule about a single mark, as one SQL predicate:
    present, and for at least the hour — counted as hours*60 + minutes so that
    «0 год 90 хв» is the hour and a half it plainly is. Present-with-zero-hours
    is what a foreman leaves behind after ticking the roster and filling the
    times in later, and it must not count anywhere.

    Two counters use it — the nightly trial-end pass over trainee POSTS
    (`trainee_promotions`) and the HR reminder about the paper status «стажер»
    (`admin_incomplete`). They disagree about everything else (which people,
    which posts, since when), but a day either qualifies or it does not, and
    that rule may not fork. The model class comes in as a parameter because
    core/ does not import from database/ — the callers own their models.
    """
    return and_(
        attendance.is_present.is_(True),
        attendance.hours * 60 + attendance.minutes >= MIN_MINUTES_PER_DAY,
    )


def promotion_refusal(
    spec_code: str,
    *,
    is_trainee_post: bool,
    is_retired: bool,
    default_role_code: str | None = None,
) -> str | None:
    """Why this post may not be the end of a trial period, in Ukrainian.

    Returns None when it may. Every caller is a refusal the person reads, so
    the reason is the message and there is no second wording anywhere.

    `default_role_code` is the post's entry in «Довідник посад», and since
    «Ж-1b» (05.09.2026) it is what decides this on its own. A post is not
    management because of its name: «Груп лідер» and «Старший паяльник» are
    ordinary dictionary rows whose default bundle hands out rank, and
    registering somebody onto one is how the plant makes a foreman. A trial
    period ending on a tablet may not do that, whatever the dictionary says
    today — so the rank is read from the dictionary and refused above `worker`.

    The two name checks that used to stand in front of it are gone.
    They asked whether the post code was spelled like a bundle code, or was
    one of «director»/«shift_supervisor» — the two job titles that predated
    «Довідник посад». Both are now real dictionary rows with real `post_{id}`
    bundles at rank 6 and rank 5, so the rank check below refuses them for the
    reason that was always the true one: the post hands out authority, not
    that somebody typed a particular word.

    `spec_code` therefore decides nothing any more. It stays in the signature
    because both callers hand it over positionally and it is what makes the
    call read as «this post, with these flags»; taking it out would be a churn
    of two service files to save one unused name.
    """
    if is_retired:
        return "Ця посада виведена з ужитку — оберіть чинну"
    if is_trainee_post:
        return "Стажування не може закінчитися ще одним стажуванням"
    if not known_role(default_role_code):
        # Fail closed, and this is the line that makes the rank check below a
        # guard rather than a coincidence. `role_rank` reads through
        # `get_role`, which answers 0 for anything it cannot name: a post
        # bundle missing from the snapshot is floored to «Працівник» on
        # purpose (a process on the shipped fallback map must still let the
        # plant log in), and a bundle code that is not a post code resolves to
        # nothing and to the same zero. Either way an unrefreshed or empty
        # registry would report rank 0 for «Директор» — the post whose bundle
        # stands at rank 6 — and a trial period could end on it.
        #
        # Losing the name checks in «Ж-1b» is what made that reachable: until
        # then «Директор» was refused by spelling as well, and the two guards
        # covered for each other. One guard has to hold on its own, so when
        # the bundle cannot be named this refuses instead of guessing. The
        # cost is a minute of refusals on a process that has not loaded the
        # registry yet (ROLE_CACHE_TTL_SECONDS), against a tablet minting a
        # director; the refusal names the wait.
        return "Права цієї посади зараз не прочитати — спробуйте ще раз за хвилину"
    if role_rank(default_role_code) > role_rank(DEFAULT_ROLE_CODE):
        return "Ця посада дає права керівника — призначає її панель керування"
    return None

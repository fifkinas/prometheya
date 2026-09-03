"""When a trial period is over, and what may be at the end of it.

The rule is the owner's, 27.08.2026: **five different days on which the person
was present for at least an hour**. On the sixth day they are no longer a
trainee. Not five consecutive days and not «a week» — a trainee who comes in on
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

from core.role_registry import DEFAULT_ROLE_CODE, management_roles, role_rank

if TYPE_CHECKING:
    from database.models import Attendance

# Five different days, from the owner's instruction. The sixth day is when the
# period is over, which is why the job that checks this runs before the shift
# opens rather than during it.
QUALIFYING_DAYS = 5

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


# Posts that are job titles rather than trades, and were never bundles. They
# are management for this purpose even though no `roles` row says so.
LEGACY_MANAGEMENT_POSTS = ("director", "shift_supervisor")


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

    `default_role_code` is the post's entry in «Довідник посад», and it is
    the one check that reads live data rather than the code. A post is not
    management because of its name: «Груп лідер» and «Старший паяльник»
    are ordinary dictionary rows whose default bundle hands out rank, and
    registering somebody onto one is how the plant makes a foreman. A trial
    period ending on a tablet may not do that, whatever the dictionary says
    today — so the rank is read from the dictionary and refused above `worker`.
    """
    if is_retired:
        return "Ця посада виведена з ужитку — оберіть чинну"
    if is_trainee_post:
        return "Стажування не може закінчитися ще одним стажуванням"
    if spec_code in management_roles() or spec_code in LEGACY_MANAGEMENT_POSTS:
        return "Керівну посаду так не призначають — це робиться в панелі керування"
    if role_rank(default_role_code) > role_rank(DEFAULT_ROLE_CODE):
        return "Ця посада дає права керівника — призначає її панель керування"
    return None

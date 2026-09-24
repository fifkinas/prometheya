"""The groups a post belongs to («Р-20», 24.09.2026).

Four trades and management. The codes are the ones `ck_specializations_group`
spells out and migration `a7d2e9c4b163` seeded, in the same order; the names
are what the dictionary card and the trainee picker print. A sixth group is a
code change and a deploy on purpose: the picker reads the group, and a group
nobody taught it would be a list with no default post behind it.

The names are shipped to the panel by `GET /admin/specializations/manage`
rather than copied into the client, so the two cannot drift.
"""

MANAGEMENT_GROUP = "management"

POST_GROUP_LABELS: dict[str, str] = {
    "solderer": "Паяльники",
    "welder": "Зварники",
    "handyman": "Різноробочі",
    "feeder": "Фідери",
    MANAGEMENT_GROUP: "Керівництво",
}


def group_label(code: str | None) -> str:
    """A group's name for a sentence, «не задана» when the post has none."""
    if code is None:
        return "не задана"
    return POST_GROUP_LABELS.get(code, code)

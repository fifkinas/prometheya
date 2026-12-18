"""Proves the integrity migration survives a database that is already broken.

`Backend/prestart.sh` runs `alembic upgrade head` as the backend's ENTRYPOINT.
A migration that fails on the plant's data is not an inconvenience -- it is the
whole system refusing to start, at six in the morning, on a shift day. And the
plant's data is exactly what cannot be inspected from a development machine.

So this builds a scratch database at the revision *before* the constraints,
fills it with every kind of damage the constraints would reject, migrates it,
and checks both that the migration succeeded and that it repaired rather than
destroyed. Running `alembic upgrade head` on an empty database proves nothing
about this: an empty database satisfies every constraint ever written.

    DATABASE_URL=postgresql+psycopg://... python scripts/check_migration_repairs.py

Run from the repo root. Needs CREATE DATABASE rights; the scratch database is
dropped at the end whether or not the check passes.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg


def _alembic_dir() -> Path:
    """
    Where alembic.ini lives.

    From a checkout that is Backend/; inside the backend container the same
    files sit at /app, because the image copies Backend/ to the root. The script
    has to work in both, since running it against the container's database is
    the quickest way to try it.
    """
    here = Path(__file__).resolve().parent
    for candidate in (here.parent / "Backend", here.parent, Path("/app")):
        if (candidate / "alembic.ini").is_file():
            return candidate
    sys.exit(
        "alembic.ini not found -- run this from the repo root or the backend container"
    )


SCRATCH_DB = "migration_repair_check"

# The revision that introduced the constraints, and the one before it.
BEFORE = "b41d9e2c7a58"

# Where the second round of damage goes in: the last revision before roles
# became data. `ck_workers_system_role` still exists here, and it is what makes
# the drift below possible to simulate honestly — see LATE_DAMAGE.
MIDPOINT = "c4e8b7d3f2a6"

# Where the roles table exists but the trainee right does not yet — the only
# window in which a bundle of the director's own can be planted for
# b7d1c93a0f45 to find.
ROLES_ARE_DATA = "f2a6c9b4d817"

# The last revision before a9e4c7b1d503 that already has printers and
# label_kinds in it — where the registry can be damaged before the box label
# is asked to move.
PRINTERS_LANDED = "b3e7a1d5c084"

# The last revision before c3f8b1d64a29 — the first point at which the two
# audio tables exist and can be damaged the way somebody with psql would.
AUDIO_LANDED = "d7a3f9c2e815"

# The revision a1e5c93b7d40 sits on. There is nothing to damage in the schema
# here — the payroll table does not exist yet, and that is the point: the
# damage is somebody having made it by hand before the migration got there.
BEFORE_PAYROLL = "c3f8b1d64a29"

# The revision b8c2f47e91d3 sits on. Same shape as BEFORE_PAYROLL: the table is
# new, so the only thing that can be wrong with it on the morning of the deploy
# is somebody having built it themselves.
BEFORE_UI_SETTINGS = "a1e5c93b7d40"

# The revision c7a4e18b6f92 sits on. Same again, with one addition worth having:
# this is the first singleton whose hand-made version can carry a SECOND row, so
# the delete has to happen before the CHECK is created rather than after.
BEFORE_EXPORT_SETTINGS = "b8c2f47e91d3"

# The revision a4e7c2b9f513 sits on. Dropping a constraint is the one kind of
# migration whose dangerous direction is DOWN: coming back up the ladder means
# re-imposing a rule on rows that were legal while it was off. The last step walks
# it, because "the downgrade repairs first" is a claim, not a fact, until
# something has actually run it against rows that violate the constraint.
BEFORE_OPTIONAL_STEALTH = "d2f9a4c1e7b6"

# The revision f3b8d2c6a917 sits on: the last moment the dictionary still holds
# Cyrillic codes, and the only place a trainee's 5-day history can be written
# ACROSS two trial flavours before the merge collapses them into one.
BEFORE_ENGLISH_CODES = "e1a9d7c3b204"

# f3b8d2c6a917 is Migration A itself: the trainee merge is done and every code
# is a slug, which is exactly the world a6e3d9c2b571 (the internship dates)
# wakes up in. The trainee-history block is applied here so its backfill has
# history to read.
BEFORE_INTERNSHIP_DATES = "f3b8d2c6a917"

# a4e9c1d7b528 is the last revision before d1a8c5f2b703 puts an hour on the
# first password. Its backfill is a four-way join, and the whole risk in it is
# that a join written slightly wrong covers NOBODY — which looks exactly like
# success, right up to the morning a manager promoted yesterday cannot get in.
BEFORE_FIRST_PASSWORD_WINDOW = "a4e9c1d7b528"

# d1a8c5f2b703 is the last revision before b6e4d9a2c751 turns the bundle list
# into the plant's org chart, and the last moment «Керівник» is one bundle worn
# by two people: the director and the man who runs the shift. Everything risky
# in that migration is a predicate with two arms — it must move the second man
# and not the first, who wears the same bundle under the other job title, and
# not a third who carries the shift supervisor's job title on a lower bundle
# because somebody put him there deliberately. A predicate with one arm too
# many moves nobody, which looks exactly like a clean deploy.
#
# The script comes back to this revision once in the middle of the run: the
# migration refuses half its work when it finds a bundle it did not write under
# `shift_lead`, and that refusal and the ordinary deploy cannot be two facts
# about one database. See the two passes over head in main().
BEFORE_ORG_CHART = "d1a8c5f2b703"

# b6e4d9a2c751 is the last revision before e8b3d5f2a7c4 turns a battery's name
# from a typed string into five derived columns. The damage that belongs here is
# nine names, because `battery_configs.name` has never had a rule: it is the
# join key of every work log, print row and payroll line, so the migration reads
# it, derives from it and may not write it — and the whole risk is a repair step
# that "corrects" a spelling and detaches a card from its own output.
#
# The cards go in at this revision rather than lower down on purpose. They cross
# the constructor exactly once, so a captured cell is captured once and the
# counts the migration prints are the counts a director would read on the plant.
BEFORE_BATTERY_CONSTRUCTOR = "b6e4d9a2c751"

# e3a9f6c1b724 is the last revision before a3f7d1c5e982 builds the scanned
# shop floor. Its five tables are new, so -- as with BEFORE_PAYROLL -- the only
# damage the morning of the deploy can hold is somebody having made some of
# them by hand. See PRODUCTION_BY_HAND.
BEFORE_PRODUCTION_FLOOR = "e3a9f6c1b724"

# a3f7d1c5e982 is the last revision before c6e2a8d4f175 adds the instructions.
# Both of its tables are new, and the one a person could have started by hand
# is `instructions` -- a title and a text are the easiest thing in the plan to
# type in with psql. See INSTRUCTIONS_BY_HAND.
BEFORE_INSTRUCTIONS = "a3f7d1c5e982"

# c6e2a8d4f175 is the last revision before e7b3c9d5a216 adds the table PIN: two
# nullable columns on `workers`, the easiest thing in the plan to add by hand
# with psql, and a pair that must travel together. See STATION_PIN_BY_HAND.
BEFORE_STATION_PIN = "c6e2a8d4f175"

# Batch «К», one migration per deploy, each with the revision it sits on.
# e7b3c9d5a216 is the last revision before f2a8c4e6b391 closes the Drive pause
# into a range: one nullable DATE beside `skip_upload_date`, the easiest thing
# in the plan to add by hand. See EXPORT_PAUSE_BY_HAND.
BEFORE_SKIP_RANGE = "e7b3c9d5a216"

# f2a8c4e6b391 is the last revision before a4c6e8f1d257 moves four retention
# windows into a settings row -- a singleton, which by hand can carry a second
# row, an empty value and a window shorter than the floor. See
# RETENTION_BY_HAND.
BEFORE_RETENTION = "f2a8c4e6b391"

# a4c6e8f1d257 is the last revision before b5d7f9a2c368 adds the roster's two
# list switches to worker_ui_settings: two nullable booleans, the easiest thing
# in the plan to add by hand. See UI_TOGGLES_BY_HAND.
BEFORE_WORKER_UI_TOGGLES = "a4c6e8f1d257"

# b5d7f9a2c368 is the last revision before c7e9b1d3f479 gives each announcement
# a reading speed of its own: one nullable INTEGER beside `gain`, and the same
# thing to add by hand. See SLOT_TEMPO_BY_HAND.
BEFORE_SLOT_TEMPO = "b5d7f9a2c368"

# c7e9b1d3f479 is the last revision before d8f1a3c5e580 says why somebody is in
# the archive and how a trial period ended -- two nullable columns, and the one
# migration in batch «К» that also DROPS a constraint the plant runs on. See
# ARCHIVE_REASON_BY_HAND, and FAILED_TRIAL_AT_HEAD for the way back down.
BEFORE_ARCHIVE_REASON = "c7e9b1d3f479"

# d8f1a3c5e580 is the last revision before e9a2b4d6f691 lets one person choose
# which notifications reach them: a three-column table, and the easiest thing in
# the plan to start by hand from the plan's own paragraph. See
# NOTIFICATION_PREFS_BY_HAND.
BEFORE_NOTIFICATION_PREFS = "d8f1a3c5e580"

# e9a2b4d6f691 is the last revision before f1b3c5e7a802 seeds the right to see
# the site as somebody else. It adds no column and no table -- what it writes
# is rows of `role_permissions`, which is data a director edits by hand in
# «Системні ролі», so what has to be rehearsed is what it does NOT touch.
# See VIEW_AS_OTHER_BY_HAND.
BEFORE_VIEW_AS_OTHER = "e9a2b4d6f691"

# f1b3c5e7a802 is the last revision before c7e3a1d9b620 raises the group
# leader's post to rank 4, gives it «Бригадир»'s rights and seats its one
# wearer on it. Like the revision above it adds no column -- what it writes is
# a rank, rows of `role_permissions`, one post and one person's bundle, so what
# has to be rehearsed is the raise-only and copy-only promises, and the four
# shapes it must leave alone. See RANKS_BY_HAND.
BEFORE_RANKS_FOLLOW_THE_POST = "f1b3c5e7a802"

# c7e3a1d9b620 is the last revision before d4f8b2c6e910 puts a printer on a
# table's own PC instead of on the server's USB. It adds a column to `printers`,
# a column to `workplaces` and two tables -- so unlike the two revisions above
# it has real adoption work to rehearse: a transport somebody typed as a word
# this release has never heard of, an agent row that can never be enrolled, and
# a table pointing at a printer that is not there. See STATION_PRINTERS_BY_HAND.
BEFORE_STATION_PRINTERS = "c7e3a1d9b620"

# d4f8b2c6e910 is the last revision before f2c6a4e8b1d3 lets a printer say what
# is wrong with it. Two nullable columns and one widened CHECK -- small, and with
# three shapes worth rehearsing: a state literal left over from the withdrawn
# batch «Н», a state with no time beside it, and a time with no state. See
# PRINTER_CONDITION_BY_HAND.
BEFORE_PRINTER_CONDITION = "d4f8b2c6e910"

# f2c6a4e8b1d3 is the last revision before b5d9a2c7e134 lets a foreman say who
# may sit at one particular table. One array column and one widened CHECK, with
# three shapes worth rehearsing: a column somebody added by hand against a plan
# he had read, carrying a default and a NOT NULL this release does not want; an
# empty list where NULL is the only spelling of «будь-хто»; and a release reason
# typed in while the old CHECK was off. See TABLE_ACCESS_BY_HAND.
BEFORE_TABLE_ACCESS = "f2c6a4e8b1d3"

# b5d9a2c7e134 is the last revision before e4c9a7b2f150 stops calling a printed
# label a pack. Two nullable columns, three widened CHECKs, one widened index and
# one new table -- and six shapes worth rehearsing: a label nobody ever scanned, a
# pack that carries one scan and must keep its stage, two assembly scans typed
# onto a single pass, half a discard, a discard stamp left on a label that was
# never binned, and a stage literal nobody can read. See PRINTED_BLANK_BY_HAND.
BEFORE_PRINTED_BLANK = "b5d9a2c7e134"

# e4c9a7b2f150 is the last revision before a7d2e9c4b163 gives a bundle a list of
# sections and a post a group. Two seeded rights, three columns, one new table --
# and four shapes worth rehearsing: a section list somebody emptied, a group
# nobody has heard of, a default post standing outside any group, and two default
# posts inside one. See POSTS_AND_SECTIONS_BY_HAND.
BEFORE_POSTS_AND_SECTIONS = "e4c9a7b2f150"

# a7d2e9c4b163 is the last revision before c3f8b1d6e295 adds five columns to
# five tables -- who seated whom, the idle threshold, a card's sticker size, the
# «Нововведення» read-stamp and a catalogue file's state. Five shapes worth
# rehearsing: a seating that names a person nobody holds, a threshold typed
# below its floor, a sticker size nobody has heard of under a default this
# release does not want, a catalogue file with an unreadable state and half a
# stamp, and a stamp left on a job that failed. See FLOOR_EXTRAS_BY_HAND.
BEFORE_FLOOR_EXTRAS = "a7d2e9c4b163"

# c3f8b1d6e295 is the last revision before d9a4c7e2f318 moves the rule a
# disputed day is settled by out of code and into one row. The shape worth
# rehearsing is a table somebody started by hand: a second row, an hours rule in
# words nobody wrote code for, and an order that names one reason twice and
# forgets two. See MERGE_SETTINGS_BY_HAND.
BEFORE_MERGE_SETTINGS = "c3f8b1d6e295"

# d9a4c7e2f318 is the last revision before b8e4f1a6c357 gives the hall plan a
# table of its own («О-5»). The shape worth rehearsing is a drawings table
# somebody started by hand: a drawing that is not a list, a version of zero, a
# key the rule refuses, and the hall held twice. See CANVAS_BY_HAND.
BEFORE_CANVAS_DOCUMENTS = "d9a4c7e2f318"

# b8e4f1a6c357 is the last revision before c6e2a9d4f871 turns the station PC
# into the row and gives every device on it a row («С-2»). The shape worth
# rehearsing: a PC link somebody added to `printers` by hand in words, a server
# printer with an agent beside it, and a device table started by hand with no
# key, a kind in Ukrainian, a presence that contradicts its date and one Godex
# written twice. See STATION_DEVICES_BY_HAND.
BEFORE_STATION_DEVICES = "b8e4f1a6c357"

# c6e2a9d4f871 is the last revision before e5b8c2f7a931 brings the orders from
# Dnipro («У-M»): the partner's post, and the order with its rows, history and
# files. The shape worth rehearsing: an order stub whose states were typed in
# words, a partner's flag typed as text, the post typed in and retired, and the
# order's three tables started by hand with orphans, zeros, one article twice
# and a file past the cap -- beside a warehouse settings table of two rows with
# the write-off switched on in Ukrainian. See ORDERS_BY_HAND.
BEFORE_ORDERS = "c6e2a9d4f871"

# e5b8c2f7a931 is the last revision before a8d3f1c6e529 brings the table
# tablets («Т-M»), today the printer on the network («Т-3»): an address, a
# third transport, and the rule that ties the two. The shape worth
# rehearsing: an address column started by hand as text, with a blank, an
# address typed onto a USB card, a network card with none, one spelled in
# capitals and padded, and a second card on that same address -- the
# transport CHECK dropped by hand to let them in. See TABLE_TABLETS_BY_HAND.
BEFORE_TABLE_TABLETS = "e5b8c2f7a931"

# a8d3f1c6e529 is the last revision before b7e3d9a2c614 gives a large 3D model
# a queue of its own («Р-25») and takes `catalog_media.status` away. The shapes
# worth rehearsing: a photo somebody left «queued» -- the upgrade must refuse
# rather than decide whether the floor sees it -- and a jobs table started by
# hand with no key, no CHECK and no unique: two jobs on one card, a job on no
# card and on two, an empty upload, words the queue never wrote, a result on a
# job that has none and none on one that should, a finish on a job still
# running, a card that is gone and an uploader nobody is. See MODEL_JOBS_BY_HAND.
BEFORE_MODEL_JOBS = "a8d3f1c6e529"

# b7e3d9a2c614 is the last revision before d4a8f2c6e917 gives «Керівник зміни»
# the director's rights and splits «who leads whom» off view_all_logs («Х-M»).
# Data only, so the shapes worth rehearsing are rows: one of the ten already
# ticked onto the shift lead by hand (it must not be counted twice), a bundle
# somebody started by hand on view_all_logs (it keeps «sees everybody»), two
# cards with view_all_logs given and refused personally, and the
# management cards the «відмічаю себе сам» switch reaches -- or must not: an
# archived director and a line worker. See SUPERVISOR_RIGHTS_BY_HAND.
BEFORE_SUPERVISOR_RIGHTS = "b7e3d9a2c614"

# d4a8f2c6e917 is the last revision before e6b2c9f4a713 creates the label
# editor's versions («П-9»). The shapes worth rehearsing are the ones a table
# somebody started by hand would hold: a version written twice, two versions of
# one key both printing, a key in Cyrillic, a roll of zero and a roll typed in
# words, a template that is not a list, a row with no version, and a NULL where
# the flag belongs. See LABEL_LAYOUTS_BY_HAND.
BEFORE_LABEL_LAYOUTS = "d4a8f2c6e917"

# e6b2c9f4a713 is the last revision before b9d4e2a7c813 replaces
# `retention_settings` with a row per kind in `retention_windows` («Ш-5»). The
# shapes worth rehearsing: the session window carried both ways, and a windows
# table somebody started by hand -- a text `days`, a word, a zero, a business
# window nobody chose on the site, a twin, a row with no kind, an author who
# does not exist and a key on another column. See RETENTION_WINDOWS_BY_HAND.
BEFORE_RETENTION_WINDOWS = "e6b2c9f4a713"

# b9d4e2a7c813 is the last revision before f3a8c6d2e914 keeps what the director
# voids («Ш-6»): `voided_attendances`, the payout void as a status with the
# partial `uq_paid_days_worker_date_live`, and `'duplicate'` in
# `ck_workers_archive_reason`. The shapes worth rehearsing: a voided table
# somebody started by hand with a TEXT `audit`, `payouts.voided_at` added as
# text, the CHECK already holding `'duplicate'`, and a duplicate stored as NULL
# with its journal line. See VOIDED_HISTORY_BY_HAND.
BEFORE_VOIDED_HISTORY = "b9d4e2a7c813"

# f3a8c6d2e914 is the last revision before c5e8a2f4d716 turns the salary rates
# into a list («Щ»): `pay_rates` with dated amounts, a rate per post in place of
# `is_high_rate`, the default rate on the singleton in place of its pair. The
# shapes worth rehearsing: a pair the office changed (205/165), a rates table
# somebody started by hand (a name in two cases, one with no name), a high-rate
# post that is retired, an old receipt and an old workbook row. See
# PAY_RATES_BY_HAND.
BEFORE_PAY_RATES = "f3a8c6d2e914"

# c5e8a2f4d716 is the last revision before d7c3a9e5f182 mirrors the staff into
# the Hik-Connect portal («ХК-1»): `hik_persons` and the one-row `hik_settings`,
# both new, nothing to repair. The stage plants one row in every state and a
# switched-on settings row, proves each constraint refuses, and goes down and up
# over them. See HIK_CONNECT_PLANTED.
BEFORE_HIK_CONNECT = "c5e8a2f4d716"

# d7c3a9e5f182 is the last revision before a4c7e2f9b318 gives the trainee stage
# its own length («Э»): `specializations.trainee_days`, the third answer
# `'extended'` with `extended_days` and `extension_reason`, and a row that may
# say zero marked days. The shapes worth rehearsing: a `trainee_days` column
# somebody added by hand from the plan (NULL everywhere, one post at 99, one at
# 7), and an `extended_days` added by hand holding 99 on an open question. See
# TRAINEE_STAGE_BY_HAND; TRAINEE_STAGE_AT_HEAD is the way back down.
BEFORE_TRAINEE_STAGE = "d7c3a9e5f182"

# a4c7e2f9b318 is the last revision before f4b7d2e9a516 keeps the door's events
# («ХК-6») and the plant's breaks («ХК-7»): `door_events`, `presence_days` and
# `work_breaks`, all new, plus the poll's watermark on `hik_settings`. Nothing to
# repair. The stage goes down over the seeded breaks, up, plants an event with no
# person, an unparsed one and a retired break, proves each constraint refuses,
# and goes down and up over them. See DOOR_EVENTS_PLANTED.
BEFORE_DOOR_EVENTS = "a4c7e2f9b318"

# f4b7d2e9a516 is the last revision before b3e8d1f4a627 says what kind of
# payroll run a row is and which person it was for («Ж-6»):
# `salary_report_runs.kind` ('workbook' | 'person', NOT NULL, CHECKed) and
# `salary_report_runs.worker_id`, nullable, SET NULL, with its index. The repair
# reads a person sheet's kind back from its note. The stage goes down over the
# plant's workbook runs alone, up, plants two person runs, deletes one person
# (the run stays a person's, its person NULL, off the workbook list), and goes
# down and up over them -- the kind comes back from the note. See
# SALARY_RUN_WORKER_PLANTED.
BEFORE_SALARY_RUN_WORKER = "f4b7d2e9a516"

# b3e8d1f4a627 is the last revision before c8f2a6d4e193 gives the warehouse
# several warehouses («Ж-4a»): `warehouses` seeded with «Склад 1» (the default),
# `material_stocks` — a shelf per material per warehouse — filled with every
# material's total, and the ledger stamped with that warehouse and the author
# «—» before both go NOT NULL; the tx_type CHECK widened by RETURN and
# TRANSFER, and two new CHECKs (a return names a person, a transfer row carries
# its group). The stage goes down over the plant's ledger alone, up, plants a
# second warehouse with a split shelf, an issue and a return naming people and
# a transfer pair, goes down over them (returns and transfer legs fold into
# receipts and issues, counted) and up again. See WAREHOUSES_PLANTED.
BEFORE_WAREHOUSES = "b3e8d1f4a627"

# c8f2a6d4e193 is the last revision before d6a2f8c4b519 («Ж-4e») gives a bill
# of material one key: every line with no `battery_id` is linked to its card by
# the name it carries (exactly, then with the case and the outer spaces ignored
# when one card answers), lines that land on one (card, material) pair fold onto
# the newest with each one printed, and `battery_name` goes. A line that names no
# card refuses the whole upgrade, and the older stages leave such lines on the way
# up (two in SEED, one in ARTICLES_AS_TYPED) - so the passes before [31/95] stop
# here, [31/95] is the refusal and the repair a person makes, and [58/95]
# rehearses the migration's own repair. See BOM_LINES_AS_TYPED.
BEFORE_ONE_BOM_KEY = "c8f2a6d4e193"

# «И-5b» (e3b7c9d2a614): the registry «Доступи» and the leaver's checklist --
# four tables born empty, `manage_accesses` seeded to «Директор» and
# «Програміст», the person's journal widened by 'access'. [59/95] proves it on a
# database that already holds archived people (nothing is written backwards for
# them: nobody recorded what they held), then fills the registry and takes it
# down: counted, the journal's lines folded into 'other', the right stripped
# from the bundles and from a person's own granted and refused arrays.
BEFORE_ACCESSES = "d6a2f8c4b519"

# «И-5c» (f7c2a9d4b815): the Google account a Workspace access rotates. Repair
# first -- every `api_google` row with no account becomes `manual`, counted --
# then the two CHECKs, and the step kinds gain `google` (the leaver's own
# account suspended). [60/95] plants two such rows and a manual one below it,
# goes up, then plants an address and a suspension step at head and goes down
# (the addresses counted, the step folded into `drive`) and up again.
BEFORE_ACCOUNT_ADDRESS = "e3b7c9d2a614"

# «И-5f» (c4e7a2d9f316): who changed a password last, and every `api_google`
# row re-labelled `manual` (decision «В-45»: the API path stays dark). The tail of
# [60/95] plants an automatic row with its address and an author at head, goes
# down to this revision (the author counted and dropped) and up (the row
# manual, counted), then down and up once more: the second fix finds nothing.
BEFORE_MANUAL_ROTATION = "e2b7c4f9a531"

# «КЯ-1» + «КЯ-7» (a9d3f7c1e5b2): `ck_stage_events_source` gains `found` (a
# defect found at a work table) and `ck_workplace_bindings_reason` gains
# `badge` (the holder freed the table with their own badge). [61/95] plants a
# found defect and a badge release at head and goes down (both folded,
# counted), then plants a source and a reason neither list knows with the
# CHECKs off and goes up (both repaired, counted, the CHECKs bite).
BEFORE_FLOOR_DEFECT = "f7c2a9d4b815"

# «Ж-1e» (f3c8a1d6e924): the article is any text. `ck_battery_configs_article_parts`
# goes, its all-or-none half stays as `ck_battery_configs_parts_together`, and
# `ck_battery_configs_name_shape` arrives. No repair is written -- no migration
# rewrites a name -- so a name the shape refuses stops the upgrade, named.
# [62/95] plants a card off the scheme with parts at head and goes down (its
# parts cleared, counted), plants two misshapen names below, is refused, renames
# them as a person would and goes up. See FREE_ARTICLE_CARDS.
BEFORE_FREE_ARTICLE = "c9e4a7d2f158"

# «КЯ-18» (b4e8c2a6f193): a battery's norms become dated rows, seeded from the
# columns in the same migration. [63/95] goes down to the revision before it,
# plants a card with all four norms set, one with the soldering norm alone and
# one with a soldering norm of zero, goes up -- four rows, one row, none, each
# at the floor of the record (2020-01-01, «КЯ-18b») and each column equal to
# the row in force today -- proves the CHECKs bite, goes down (counted, the
# columns kept) and up again (seeded once more, not doubled). See DATED_NORM_CARDS.
BEFORE_DATED_NORMS = "d8b3f6a1e472"

# «СК-24» + «СК-25» (f6a2c9e4b718): a device row says when a fresh table code
# proved it, and where the phone stood. [64/95] goes down to the revision
# before it, adds the six columns BY HAND with a table that has no time and a
# position the rules refuse (the broken database), plants a table session and
# a phone, goes up -- the orphan table and the bad position cleared and
# counted, the table session stamped proved at its own birth, the phone left
# unproved -- proves the three CHECKs bite, goes down (the columns gone) and up
# again. See FLOOR_PROOF_PLANT.
BEFORE_FLOOR_PROOF = "b4e8c2a6f193"

# «СК-35» (d1f4a8c3e672): a worker's chat remembers the phone that bound it.
# [65/95] goes down to the revision before it, plants a bound chat and a trusted
# phone, goes up -- the chat untouched and the column NULL, because nothing says
# which phone an existing chat came from -- proves the key refuses a phone that
# does not exist and empties itself when the phone goes, goes down (counted, the
# chat kept) and up again. See CHAT_REMEMBERS_PLANT.
BEFORE_CHAT_REMEMBERS_PHONE = "c3d7e1a95b26"

CHAT_REMEMBERS_PLANT = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, tg_chat_id) VALUES
    (9952, 'Чат Без Пам''яті', 'CR952', 'worker', false, '5550009952');
INSERT INTO worker_devices (id, worker_id, token_hash, label, trusted_at, trusted_by) VALUES
    (9952, 9952, repeat('a', 64), 'Телефон', now(), 'first'),
    (9953, 9952, repeat('b', 64), 'Другий телефон', now(), 'device');
"""

FORGET_CHAT_REMEMBERS_PLANT = """
UPDATE workers SET tg_bound_device_id = NULL WHERE id = 9952;
DELETE FROM worker_devices WHERE worker_id = 9952;
DELETE FROM workers WHERE id = 9952;
"""

# «АВ-1» + «АВ-2» (bb9d82922acd): the quality signals' thresholds and table, and
# the idle floor lowered 30 -> 15 under the CHECK's own name. [66/95] goes down
# to the revision before it, drops the idle CHECK by hand and types 5 into the
# threshold (a value past any floor), goes up -- 5 clamped to 15 and counted --
# proves the defaults and every new CHECK bite, plants a signal and an idle 20,
# goes down -- the signal counted, 20 raised to the old floor of 30 and counted
# -- and up again with nothing to repair. See QUALITY_ALERTS_PLANT.
BEFORE_QUALITY_ALERTS = "e4a7c2f91d58"

QUALITY_ALERTS_PLANT = """
ALTER TABLE production_settings DROP CONSTRAINT IF EXISTS ck_production_settings_idle_after;
UPDATE production_settings SET idle_after_minutes = 5;
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) VALUES
    (9950, 'Сигнал Якості', 'QA950', 'worker', false);
"""

FORGET_QUALITY_ALERTS_PLANT = """
UPDATE production_settings SET idle_after_minutes = 120;
DELETE FROM workers WHERE id = 9950;
"""

# «ПР-1» + «ПР-4» (f6b3d8a2c917): the premium for exceeding the norm. [67/95]
# goes down to the revision before it and plants what a hand could have left:
# the threshold's CHECK dropped and 250 typed past it, the old piece-bonus
# switch on, and both new columns added by hand -- a coefficient of 0,50 and a
# «Премія діє з» somebody filled in. Up: 250 clamped to 200, 0,50 to 1,00, the
# date cleared (a deploy never switches money on), each counted; every CHECK
# and the one-live-premium-per-day index bite; a receipt is planted. Down: the
# receipt and its days counted, the switch back and false. Up again: nothing to
# repair. See PREMIUM_PLANT.
BEFORE_PREMIUM = "bb9d82922acd"

PREMIUM_PLANT = """
ALTER TABLE payroll_settings DROP CONSTRAINT IF EXISTS ck_payroll_settings_bonus_threshold;
UPDATE payroll_settings SET piece_bonus_threshold = 250, piece_bonus_enabled = true;
ALTER TABLE payroll_settings ADD COLUMN premium_coefficient NUMERIC(6, 2);
UPDATE payroll_settings SET premium_coefficient = 0.50;
ALTER TABLE payroll_settings ADD COLUMN premium_from DATE;
UPDATE payroll_settings SET premium_from = DATE '2026-11-01';
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) VALUES
    (9949, 'Премія Перевірка', 'PR949', 'worker', false);
"""

FORGET_PREMIUM_PLANT = """
UPDATE payroll_settings SET piece_bonus_threshold = 105, premium_coefficient = 1.30;
DELETE FROM workers WHERE id = 9949;
"""


# «Р-25g-a» (c2e8a4f6b913): a part's name and layer as data. [68/95] goes down
# to the premium and plants a `layer_labels` somebody made by hand: a blank
# label on the holder, a tenth code nobody classifies, and the cells' label
# renamed by a person. Up: the blank reset to the seed and the stranger dropped,
# each counted, the person's word kept, the missing six seeded; every CHECK of
# the three tables and the one-live-rule index bite, and a retired rule frees
# its key. Down: the rules and the stage views counted. Up again: nothing to
# repair. See NAMES_AS_DATA_PLANT.
BEFORE_NAMES_AS_DATA = "f6b3d8a2c917"
# «У-5b» (157880891d9a): a card keeps a norm for welding and soldering only.
# The migration refuses to drop the assembly and testing norms while any card
# or dated row still carries one -- and this file's own broken database does
# carry them, by design: e5b8c2f7a931's repair reads 9981's «40» and the orders
# rehearsal types a testing norm of 30, and «КЯ-18» seeds rows from both. So
# every rehearsal above climbs to BEFORE_TWO_NORMS, the revision before it, not
# to head, and checks its own case there exactly as before; [69/95] then meets
# that data at head, is refused with both counts and nothing changed, clears it
# as the owner's word would, goes up, down and up again. See TWO_NORMS_PLANT.
BEFORE_TWO_NORMS = "c2e8a4f6b913"

TWO_NORMS_PLANT = """
INSERT INTO battery_configs (id, name, norm, norm_weld, norm_assemble) VALUES
    (9947, 'PRO-NORMS-9947', 12, 30, 40);
INSERT INTO battery_norms (battery_id, task, norm, valid_from, set_by_name) VALUES
    (9947, 'testing', NULL, DATE '2020-01-01', 'Рука'),
    (9947, 'welding', 30, DATE '2020-01-01', 'Рука');
"""

# The owner's word, as the harness plays it: the cards' two norms cleared, the
# dated rows of the two tasks gone.
TWO_NORMS_CARDS_CLEARED = "UPDATE battery_configs SET norm_assemble = NULL, norm_test = NULL"
TWO_NORMS_ROWS_CLEARED = "DELETE FROM battery_norms WHERE task IN ('assembly', 'testing')"

FORGET_TWO_NORMS_PLANT = """
DELETE FROM battery_norms WHERE battery_id = 9947;
DELETE FROM battery_configs WHERE id = 9947;
"""

TWO_NORMS_CENSUS = (
    "SELECT (SELECT count(*) FROM battery_configs "
    "WHERE norm_assemble IS NOT NULL OR norm_test IS NOT NULL), "
    "(SELECT count(*) FROM battery_norms WHERE task IN ('assembly', 'testing'))"
)
TWO_NORMS_KEPT_ROWS = "SELECT count(*) FROM battery_norms WHERE task IN ('welding', 'soldering')"


def norm_column_count(conn: psycopg.Connection) -> int:
    return one_of(
        conn,
        "SELECT count(*) FROM information_schema.columns WHERE table_name = 'battery_configs' "
        "AND column_name IN ('norm_assemble', 'norm_test')",
    )


def norm_check_names(conn: psycopg.Connection) -> set[str]:
    return {
        row[0]
        for row in conn.execute(
            "SELECT conname FROM pg_constraint WHERE conname IN "
            "('ck_battery_configs_norm_assemble', 'ck_battery_configs_norm_test')"
        ).fetchall()
    }


def task_check(conn: psycopg.Connection) -> str:
    return one_of(
        conn,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_battery_norms_task'",
    )


def two_norms_refused(result, cards: int, rows: int) -> bool:
    return (
        result.returncode != 0
        and f"{cards} battery card(s)" in result.stderr
        and f"{rows} battery_norms row(s)" in result.stderr
        and "Nothing was changed" in result.stderr
    )



NAMES_AS_DATA_PLANT = """
CREATE TABLE layer_labels (
    code VARCHAR(20) PRIMARY KEY,
    label_uk VARCHAR NOT NULL,
    updated_by_name VARCHAR(120),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
);
INSERT INTO layer_labels (code, label_uk, updated_by_name) VALUES
    ('holder', '   ', 'Рука'),
    ('heat_shrink', 'Термоусадка', 'Рука'),
    ('cells', 'Комірки пакета', 'Рука');
INSERT INTO battery_configs (id, name, norm) VALUES (9948, 'PRO-NAMES-9948', 1);
"""

FORGET_NAMES_AS_DATA_PLANT = """
DELETE FROM battery_configs WHERE id = 9948;
UPDATE layer_labels SET label_uk = 'Комірки 21700', updated_by_name = NULL WHERE code = 'cells';
"""


# «ЗВ-0a» (a9d3f7c2e514): the scanned stages and the stage an order shipped by.
# [70/95] runs after [69/95] has brought the two norms to head: it goes down
# to 157880891d9a, the revision under it, and plants the five columns as somebody
# might have added them by hand: nullable, without a default. The one settings
# row (`ck_production_settings_singleton`) has nothing ticked; order 9946
# carries a stage nobody knows and 9945 a real one. Up: the empty set restored,
# the stranger cleared -- each counted -- the real stage kept, and both CHECKs
# and NOT NULL bite. Down: the kept stage counted. Up again over a NULL tick
# beside three unticked: the NULL filled and counted, the three kept.
BEFORE_SCAN_ROUTE = "157880891d9a"

# «БХ-1» (b8d4f2a6c913): the sixth post group «Інше», «Бухгалтер», the order
# clerk and the office key. [71/95] goes down to a9d3f7c2e514 and plants what
# a hand on the database might have left: the group CHECK dropped and a post
# filed under a group nobody knows, and «HR-менеджер» marked management's
# default. Up: the stranger's group cleared and counted before the CHECK goes
# back on (repair, then constrain), «HR-менеджер» moved into «Інше» with the
# mark taken off and counted. Down while somebody wears «Бухгалтер»: refused.
# Down once nobody does: «HR-менеджер» back under management, the partner's
# post without a group, the new rows gone, five groups. Up again: they return.
BEFORE_OFFICE_POSTS = "a9d3f7c2e514"

# «ЗВ-1» (c7e2a9f4b318): shipments per article. [72/95] goes down to
# b8d4f2a6c913 and plants an order shipped whole before the act existed;
# `verify_order_shipments` says the rest.
BEFORE_ORDER_SHIPMENTS = "b8d4f2a6c913"

# «ЗВ-3» (e3c9a5d1f742): packing, the fifth route stage. [73/95] plants a
# packed pack, its scan, a packing table, an order shipped by packing and a
# route of packing alone at head, then goes down to c7e2a9f4b318;
# `verify_packing_stage` says the rest.
BEFORE_PACKING = "c7e2a9f4b318"

# «СК-45» (a4d8f2c6e913): the door from home. [74/95] goes down to
# e3c9a5d1f742, adds its columns and tables by hand with broken values, and
# migrates over them; `verify_home_login` says the rest.
BEFORE_HOME_LOGIN = "e3c9a5d1f742"

# «Ж-9» (f1c7a3e9b258): «Оформлення» by date. [75/95] goes down to
# a4d8f2c6e913 and plants D2's seven shapes in `worker_journal`;
# `verify_employment_kinds` says the rest.
BEFORE_EMPLOYMENT_KINDS = "a4d8f2c6e913"

# «Т-13a» (d2a6f9c4e817): the screens' plan and the shell's PIN. [76/95] goes
# down to f1c7a3e9b258, makes the two singletons and the two tablet columns by
# hand with broken values, and migrates over them; `verify_tablet_screens`
# says the rest.
BEFORE_TABLET_SCREENS = "f1c7a3e9b258"

# «НЛ-1a» (e5b8c2d7f413): how a printer's stickers are made. [77/95] goes down
# to d2a6f9c4e817, makes `printers.print_mode` by hand as TEXT with a CHECK of
# the same name and a different rule, plants an empty, a misspelt and a valid
# value, and migrates over them; `verify_print_mode` says the rest.
BEFORE_PRINT_MODE = "d2a6f9c4e817"

# «ДЛ-1b» (c8e3f1a7d529): the tombstone of a removed card, the «different
# people» pairs and the back-fill of the four cards removed by hand on
# 18.11.2026. [78/95] goes down to b4e8a2d6c915, makes `worker_removals` by
# hand, plants the notes (one number beside two cards, one beside a card that is
# gone) and a void reason nobody allowed, and migrates over them;
# `verify_worker_removals` says the rest.
BEFORE_WORKER_REMOVALS = "b4e8a2d6c915"

# «Я-19» (d4a9e2c7b158): a table drawn on the hall's scheme is a table. [79/95]
# goes down to e7c2a9d4b381 («ДР-1») and first plants a stub whose code is not a code --
# the migration must stop with the list and leave the scheme as it was -- then
# the real damage: two stubs to mint, a stub over a row that already has its
# code (spelled with a capital and a space), a dated plan keyed by the stubs
# and a second day that already names the row; `verify_hall_tables` says the rest.
BEFORE_HALL_TABLES = "e7c2a9d4b381"

# «ЗВ-5» (b8f4d2e6a917): «Етапи зі сканером» on each order. [80/95] goes down to
# a4e7c2b9d153 («БХ-5»), plants orders placed, cancelled and shipped (by assembly,
# with no stage, by packing) under a plant route of «Збірка · ВТК» and migrates;
# then makes the five columns by hand with NULL ticks and a row with none, and
# migrates over them; `verify_order_route` says the rest.
BEFORE_ORDER_ROUTE = "a4e7c2b9d153"

# «ЗВ-6» (f2b7d9c4a518): a truck is a row and carries its waybill. [81/95] first
# plants at head a truck with a waybill number and a scan and goes down to
# b8f4d2e6a917 («ЗВ-5») -- the scan deleted and counted, the number counted --
# then plants shipment rows of six sendings on one order (two articles on one
# press, two presses at one moment by two senders, a press with a voided row
# and no sender, a press differing only by its note) and one on a second order,
# a hand-added `truck_id` naming no truck on a row and on a file, and a waybill
# file with no truck under a dropped kind CHECK; `verify_order_trucks` says the rest.
BEFORE_ORDER_TRUCKS = "b8f4d2e6a917"
ORDER_TRUCKS_AT_HEAD = """
INSERT INTO battery_configs (id, name, norm) VALUES
    (9390, 'ZV6-TRUCK-A', 1), (9395, 'ZV6-TRUCK-B', 1);
INSERT INTO workers (id, full_name, unique_code, system_role) VALUES
    (9397, 'Відправник А', 'O397', 'worker'), (9398, 'Відправник Б', 'O398', 'worker');
INSERT INTO production_orders (id, order_number, customer) VALUES
    (9391, 'ORD-ZV6-A', 'ТОВ «Машини»'), (9392, 'ORD-ZV6-B', 'ТОВ «Машини»');
INSERT INTO production_order_items (id, order_id, battery_id, quantity) VALUES
    (9393, 9391, 9390, 20), (9394, 9391, 9395, 20), (9396, 9392, 9390, 5);
INSERT INTO production_order_trucks
    (id, order_id, number, sent_at, waybill_number, waybill_by_name, waybill_at) VALUES
    (9399, 9391, 1, '2026-11-30 10:00+02', 'ТТН-ZV6', 'Офіс', now());
INSERT INTO production_order_shipments
    (id, order_id, item_id, truck_id, quantity, shipped_at, shipped_by_id, shipped_by_name)
    VALUES (93900, 9391, 9393, 9399, 1, '2026-11-30 10:00+02', 9397, 'Відправник А');
INSERT INTO production_order_files
    (id, order_id, kind, truck_id, filename, content_type, size_bytes, sha256, data) VALUES
    (93910, 9391, 'waybill', 9399, 'ттн.pdf', 'application/pdf', 4, repeat('a', 64),
     decode('25504446', 'hex')),
    (93911, 9391, 'invoice', NULL, 'накладна.pdf', 'application/pdf', 4, repeat('b', 64),
     decode('25504446', 'hex'));
"""
ORDER_TRUCKS_BELOW = """
INSERT INTO production_order_shipments
    (id, order_id, item_id, quantity, shipped_at, shipped_by_id, shipped_by_name, note,
     voided_at, voided_by_name, void_reason) VALUES
    (93901, 9391, 9393, 2, '2026-12-01 10:00+02', 9397, 'Відправник А', NULL, NULL, NULL, NULL),
    (93902, 9391, 9394, 1, '2026-12-01 10:00+02', 9397, 'Відправник А', NULL, NULL, NULL, NULL),
    (93903, 9391, 9393, 1, '2026-12-02 10:00+02', 9398, 'Відправник Б', 'Машина 1',
     NULL, NULL, NULL),
    (93904, 9391, 9394, 1, '2026-12-02 10:00+02', 9397, 'Відправник А', 'Машина 1',
     NULL, NULL, NULL),
    (93905, 9391, 9393, 1, '2026-12-03 10:00+02', NULL, '', NULL, NULL, NULL, NULL),
    (93906, 9391, 9394, 1, '2026-12-03 10:00+02', NULL, '', NULL, now(), 'Директор', 'Помилка'),
    (93907, 9391, 9393, 1, '2026-12-03 10:00+02', NULL, '', 'інша', NULL, NULL, NULL),
    (93908, 9392, 9396, 1, '2026-12-01 10:00+02', 9397, 'Відправник А', NULL, NULL, NULL, NULL);
ALTER TABLE production_order_shipments ADD COLUMN truck_id INTEGER;
UPDATE production_order_shipments SET truck_id = 424242 WHERE id = 93903;
ALTER TABLE production_order_files ADD COLUMN truck_id INTEGER;
UPDATE production_order_files SET truck_id = 434343 WHERE id = 93911;
ALTER TABLE production_order_files DROP CONSTRAINT ck_production_order_files_kind;
INSERT INTO production_order_files
    (id, order_id, kind, filename, content_type, size_bytes, sha256, data) VALUES
    (93912, 9391, 'waybill', 'без машини.pdf', 'application/pdf', 4, repeat('c', 64),
     decode('25504446', 'hex'));
"""
# Each planted row and the truck number it must ride after the migration.
ORDER_TRUCKS_EXPECTED = {
    93900: (9391, 1),
    93901: (9391, 2),
    93902: (9391, 2),
    93903: (9391, 3),
    93904: (9391, 4),
    93905: (9391, 5),
    93906: (9391, 5),
    93907: (9391, 6),
    93908: (9392, 1),
}
FORGET_ORDER_TRUCKS = """
DELETE FROM production_orders WHERE id IN (9391, 9392);
DELETE FROM battery_configs WHERE id IN (9390, 9395);
DELETE FROM workers WHERE id IN (9397, 9398);
"""

# «ДЛ-2» (d6b3f9a2c847): the merge of duplicate cards leaves «Лише програміст».
# [82/95] plants at head two cards holding the right personally - one wearing
# «Програміст», one not -- and goes down to f2b7d9c4a518 («ЗВ-6»): the right
# comes off every bundle but «Програміст» and out of the other card's grants,
# both counted. Below, the director's post bundle is ticked by hand, the way a
# director could have done it between the deploy and a rollback. Up: the
# seed meets that row and fails nothing, counts three builtins and three post
# bundles, and reaches the eight and nobody else; `verify_merge_rights` says
# the rest.
BEFORE_MERGE_RIGHTS = "f2b7d9c4a518"
MERGE_RIGHTS_AT_HEAD = """
INSERT INTO workers (id, full_name, unique_code, system_role, granted_permissions) VALUES
    (9481, 'Об''єднувач Програміст', 'O481', 'programmer', ARRAY['merge_workers']),
    (9482, 'Об''єднувач Особистий', 'O482', 'worker', ARRAY['merge_workers', 'print_labels']);
"""
MERGE_RIGHTS_TICKED_BY_HAND = """
INSERT INTO role_permissions (role_code, permission_code)
SELECT s.default_role_code, 'merge_workers' FROM specializations s
WHERE s.code = 'director';
"""
MERGE_RIGHTS_HOLDERS = (
    "SELECT string_agg(role_code, ',' ORDER BY role_code) FROM role_permissions "
    "WHERE permission_code = 'merge_workers'"
)
MERGE_RIGHTS_POST_BUNDLES = (
    "SELECT string_agg(default_role_code, ',' ORDER BY default_role_code) FROM specializations "
    "WHERE code IN ('director', 'shift_supervisor', 'group_leader', 'hr_manager')"
)
FORGET_MERGE_RIGHTS = "DELETE FROM workers WHERE id IN (9481, 9482);"

# «ЗВ-5c» (c3f8a1d6e924): the plant-wide ticks leave. [85/95] checks them gone at
# head, goes down to c5e9a3d71f24 («ПМ-1a») -- the whole line back, the CHECK
# with it -- then plants a route of «Збірка» alone and drops `scan_packing` and
# the CHECK by hand, and goes up over that; `verify_plant_route_drop` says the
# rest. [70/95], [73/95] and [80/95] read the plant's ticks on this revision
# rather than at head, which no longer has them.
BEFORE_PLANT_ROUTE_DROP = "c5e9a3d71f24"
PLANT_ROUTE_COLUMNS = (
    "scan_assembly",
    "scan_welding",
    "scan_soldering",
    "scan_testing",
    "scan_packing",
)
PLANT_ROUTE_COUNT = (
    "SELECT count(*) FROM information_schema.columns "
    "WHERE table_name = 'production_settings' AND column_name IN "
    "('scan_assembly', 'scan_welding', 'scan_soldering', 'scan_testing', 'scan_packing')"
)
PLANT_ROUTE_CHECK = (
    "SELECT count(*) FROM pg_constraint WHERE conname = 'ck_production_settings_route_not_empty'"
)
PLANT_ROUTE_BY_HAND = """
UPDATE production_settings
    SET scan_assembly = true, scan_welding = false, scan_soldering = false,
        scan_testing = false, scan_packing = false;
ALTER TABLE production_settings DROP CONSTRAINT ck_production_settings_route_not_empty;
ALTER TABLE production_settings DROP COLUMN scan_packing;
"""

BEFORE_REQUEST_TOPICS = "d6b3f9a2c847"
REQUEST_TOPICS_AT_HEAD = """
INSERT INTO workers (id, full_name, unique_code, system_role, granted_permissions) VALUES
    (9491, 'Звертальник Вигаданий', 'Z491', 'worker', ARRAY['answer_bug_reports', 'print_labels']);
INSERT INTO worker_requests
    (id, worker_id, worker_name, kind, message, worker_post, context,
     handed_at, handed_by_name, handed_from) VALUES
    (94911, 9491, 'Звертальник Вигаданий', 'bug', repeat('б', 700), 'Паяльщик',
     '{"page": "/station/s1_0", "online": true}', now(), 'Перевіряльник', 'other');
INSERT INTO worker_requests (id, worker_id, worker_name, kind, message) VALUES
    (94912, 9491, 'Звертальник Вигаданий', 'bug', 'Друга помилка того ж дня'),
    (94913, 9491, 'Звертальник Вигаданий', 'other', 'Питання про спецодяг'),
    (94914, 9491, 'Звертальник Вигаданий', 'payout', repeat('в', 600));
INSERT INTO worker_request_files
    (request_id, kind, content_type, byte_count, sha256, storage_path, filename,
     width, height, uploaded_by_name) VALUES
    (94911, 'photo', 'image/webp', 1234, repeat('a', 64), '94911/zk-check.webp',
     'Знімок.webp', 640, 480, 'Звертальник Вигаданий');
"""
REQUEST_TOPICS_HOLDERS = (
    "SELECT coalesce(string_agg(role_code || ':' || permission_code, ',' "
    "ORDER BY role_code, permission_code), '') FROM role_permissions "
    "WHERE permission_code IN ('answer_staff_requests', 'answer_bug_reports')"
)
REQUEST_TOPICS_POST_BUNDLES = (
    "SELECT count(DISTINCT r.code) FROM roles r "
    "JOIN specializations s ON s.default_role_code = r.code "
    "WHERE r.is_post_base AND NOT r.is_external AND s.code IN ('director', 'hr_manager')"
)
FORGET_REQUEST_TOPICS = (
    "DELETE FROM worker_requests WHERE worker_id = 9491; DELETE FROM workers WHERE id = 9491;"
)
BEFORE_ASSISTANT = "e4a7c9d2f816"
ASSISTANT_AT_HEAD = """
INSERT INTO workers (id, full_name, unique_code, system_role, granted_permissions) VALUES
    (9501, 'Питальник Вигаданий', 'Q501', 'worker', ARRAY['use_assistant', 'print_labels']);
INSERT INTO assistant_threads (id, worker_id, title) VALUES (95011, 9501, 'Скільки клею?');
INSERT INTO assistant_messages (thread_id, role, status, text) VALUES
    (95011, 'user', 'done', 'Скільки клею на складі?');
INSERT INTO assistant_messages (thread_id, role, status, text, answered_at, input_tokens) VALUES
    (95011, 'assistant', 'done', 'Дванадцять кілограмів.', now(), 120);
INSERT INTO assistant_usage_days (day, questions, input_tokens) VALUES (current_date, 1, 120)
    ON CONFLICT (day) DO NOTHING;
INSERT INTO assistant_settings (id, questions_per_day) VALUES (1, 20) ON CONFLICT (id) DO NOTHING;
"""
ASSISTANT_HOLDERS = (
    "SELECT coalesce(string_agg(role_code, ',' ORDER BY role_code), '') FROM role_permissions "
    "WHERE permission_code = 'use_assistant'"
)
ASSISTANT_POST_BUNDLES = (
    "SELECT count(DISTINCT r.code) FROM roles r "
    "JOIN specializations s ON s.default_role_code = r.code "
    "WHERE r.is_post_base AND NOT r.is_external "
    "AND s.code IN ('director', 'shift_supervisor', 'group_leader')"
)
ASSISTANT_TABLES = (
    "SELECT count(*) FROM (VALUES ('assistant_threads'), ('assistant_messages'), "
    "('assistant_usage_days'), ('assistant_settings')) AS t(name) "
    "WHERE to_regclass(t.name) IS NOT NULL"
)
FORGET_ASSISTANT = "DELETE FROM workers WHERE id = 9501;"

# «ПМ-1a» S3 (d7a2c4f9b631): the assistant's money settings get their own right,
# on «Директор» and «Програміст» only. [86/95] grants it to a card beside
# another right, goes down to c3f8a1d6e924 and up again.
BEFORE_MANAGE_ASSISTANT = "c3f8a1d6e924"
MANAGE_ASSISTANT_AT_HEAD = """
INSERT INTO workers (id, full_name, unique_code, system_role, granted_permissions) VALUES
    (9511, 'Налаштувальник Вигаданий', 'Q511', 'worker',
     ARRAY['manage_assistant', 'print_labels']);
"""
MANAGE_ASSISTANT_HOLDERS = (
    "SELECT coalesce(string_agg(role_code, ',' ORDER BY role_code), '') FROM role_permissions "
    "WHERE permission_code = 'manage_assistant'"
)
FORGET_MANAGE_ASSISTANT = "DELETE FROM workers WHERE id = 9511;"

# «БХ-2a» (e4b8c2f6a917): the rates and the rules of «Оплати» split off
# export_salary onto manage_pay_rates, seeded to every holder but the builtin
# «Бухгалтер». [87/95] plants two cards holding the right at head, goes down to
# d7a2c4f9b631, plants a hand-made bundle with export_salary, a card holding
# export_salary only personally and an HR card with it revoked, and goes up.
BEFORE_MANAGE_PAY_RATES = "d7a2c4f9b631"
MANAGE_PAY_RATES_AT_HEAD = """
INSERT INTO workers (id, full_name, unique_code, system_role, granted_permissions,
                     revoked_permissions) VALUES
    (9531, 'Ставочник Вигаданий', 'Q531', 'worker',
     ARRAY['manage_pay_rates', 'print_labels'], ARRAY[]::varchar[]),
    (9532, 'Відмовник Вигаданий', 'Q532', 'worker', ARRAY[]::varchar[],
     ARRAY['manage_pay_rates']);
"""
MANAGE_PAY_RATES_BELOW = """
INSERT INTO roles (code, label_uk, rank, display_order, is_builtin, is_management,
                   long_session)
VALUES ('payroll_desk_by_hand', 'Розрахунковий стіл', 4, 960, false, true, true);
INSERT INTO role_permissions (role_code, permission_code) VALUES
    ('payroll_desk_by_hand', 'access_control_panel'),
    ('payroll_desk_by_hand', 'export_salary');
INSERT INTO workers (id, full_name, unique_code, system_role, granted_permissions,
                     revoked_permissions) VALUES
    (9533, 'Касирка Вигадана', 'Q533', 'worker', ARRAY['export_salary'], ARRAY[]::varchar[]),
    (9534, 'Кадровичка Без Відомості', 'Q534', 'hr', ARRAY[]::varchar[],
     ARRAY['export_salary']);
"""
MANAGE_PAY_RATES_HOLDERS = (
    "SELECT coalesce(string_agg(role_code, ',' ORDER BY role_code), '') FROM role_permissions "
    "WHERE permission_code = 'manage_pay_rates'"
)
EXPORT_SALARY_HOLDERS = (
    "SELECT coalesce(string_agg(role_code, ',' ORDER BY role_code), '') FROM role_permissions "
    "WHERE permission_code = 'export_salary'"
)
MANAGE_PAY_RATES_PEOPLE = (
    "SELECT count(*) FROM workers WHERE granted_permissions @> ARRAY['manage_pay_rates'::varchar] "
    "OR revoked_permissions @> ARRAY['manage_pay_rates'::varchar]"
)
MANAGE_PAY_RATES_GRANTED = (
    "SELECT count(*) FROM workers WHERE granted_permissions @> ARRAY['manage_pay_rates'::varchar]"
)
MANAGE_PAY_RATES_REVOKED = (
    "SELECT count(*) FROM workers WHERE revoked_permissions @> ARRAY['manage_pay_rates'::varchar]"
)
FORGET_MANAGE_PAY_RATES = (
    "DELETE FROM workers WHERE id IN (9531, 9532, 9533, 9534); "
    "DELETE FROM roles WHERE code = 'payroll_desk_by_hand';"
)

# «Л-4» (c9f4e2a7b318): the post is written «Паяльщик», the classifier's form.
# [88/95] goes down to e4b8c2f6a917 (the seeded labels go back by code, a
# hand-typed rewrite stays), plants hand-typed posts naming the person in four
# case forms -- one with its own bundle --, a post that would read like another
# after the rename (with its bundle), and a material, an instruction and a
# journal line naming the tool; goes up, down and up again.
BEFORE_PAIALSHCHYK = "e4b8c2f6a917"

# «СК-52» (d3a7f1c9e254): `workers.password_set_at`, a password's date, and
# ck_workers_password_stamp_needs_password. [89/95] checks the CHECK bites at
# head, goes down to c9f4e2a7b318 (the column goes, every password stays),
# adds the column by hand with a naive date beside no password and a date
# beside a password, and goes up: the orphan date cleared and counted, the
# other kept, then the CHECK.
BEFORE_PASSWORD_STAMP = "c9f4e2a7b318"
PASSWORD_STAMP_AT_HEAD = """
INSERT INTO workers (id, full_name, unique_code, system_role, password_hash, password_set_at)
VALUES (9541, 'Датований Вигаданий', 'Q541', 'worker', 'x', now());
"""
PASSWORD_STAMP_BELOW = """
ALTER TABLE workers ADD COLUMN password_set_at TIMESTAMP WITHOUT TIME ZONE;
INSERT INTO workers (id, full_name, unique_code, system_role, password_hash, password_set_at)
VALUES (9542, 'Сирота Вигаданий', 'Q542', 'worker', NULL, '2026-12-10 14:05'),
       (9543, 'Паролець Вигаданий', 'Q543', 'worker', 'x', '2026-12-10 14:05');
"""
FORGET_PASSWORD_STAMP = "DELETE FROM workers WHERE id IN (9541, 9542, 9543);"
PASSWORD_STAMP_COLUMN = (
    "SELECT data_type FROM information_schema.columns WHERE table_name = 'workers' "
    "AND column_name = 'password_set_at'"
)
# «ПМ-2b» (e8c4a2f7d193): the assistant's internet search. [90/95] plants a
# web question, its `web_off` answer with one cited page and two searches at
# head and checks the seven CHECKs bite; goes down to d3a7f1c9e254 (the
# `web_off` answer becomes `unavailable`, counted, the columns go); adds every
# column by hand of the wrong type and with values outside the rules; and goes
# up: each repaired and counted, the types right, the CHECKs biting again.
BEFORE_WEB_SEARCH = "d3a7f1c9e254"
WEB_SEARCH_AT_HEAD = """
INSERT INTO workers (id, full_name, unique_code, system_role, granted_permissions) VALUES
    (9551, 'Шукач Вигаданий', 'Q551', 'worker', ARRAY['use_assistant']);
INSERT INTO assistant_threads (id, worker_id, title) VALUES (95511, 9551, 'Струм 21700');
INSERT INTO assistant_messages (id, thread_id, role, status, text, source) VALUES
    (955111, 95511, 'user', 'done', 'Який струм?', 'web');
INSERT INTO assistant_messages
    (id, thread_id, role, status, error_code, answered_at, web_searches, sources) VALUES
    (955112, 95511, 'assistant', 'failed', 'web_off', now(), 2,
     '[{"title": "Datasheet", "url": "https://maker.example/ds.pdf"}]');
INSERT INTO assistant_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING;
"""
NINE_PAGES = (
    "UPDATE assistant_messages SET sources = (SELECT jsonb_agg(jsonb_build_object("
    "'title', 't', 'url', 'https://e.example/' || n)) FROM generate_series(1, 9) n) "
    "WHERE id = 955112"
)
WEB_SEARCH_REFUSED_AT_HEAD = (
    ("UPDATE assistant_messages SET source = 'everywhere' WHERE id = 955111", "a third source"),
    ("UPDATE assistant_messages SET source = 'web' WHERE id = 955112", "a source on an answer"),
    ("UPDATE assistant_messages SET web_searches = -1 WHERE id = 955112", "negative searches"),
    (NINE_PAGES, "nine pages"),
    ("UPDATE assistant_messages SET sources = '{}' WHERE id = 955112", "pages not as a list"),
    ("UPDATE assistant_messages SET error_code = 'elsewhere' WHERE id = 955112", "a fourth code"),
    ("UPDATE assistant_settings SET web_searches_per_day = 0 WHERE id = 1", "a cap of 0"),
    ("UPDATE assistant_settings SET web_searches_per_day = 501 WHERE id = 1", "a cap of 501"),
    ("UPDATE assistant_settings SET price_per_thousand_searches = 0 WHERE id = 1", "a free search"),
    (
        "INSERT INTO assistant_usage_days (day, web_searches) VALUES ('2026-01-04', -1)",
        "a negative day",
    ),
)
WEB_SEARCH_BELOW = """
ALTER TABLE assistant_settings ADD COLUMN web_search_enabled TEXT,
    ADD COLUMN web_searches_per_day TEXT, ADD COLUMN price_per_thousand_searches TEXT;
UPDATE assistant_settings SET web_search_enabled = 'yes', web_searches_per_day = '9000',
    price_per_thousand_searches = '0' WHERE id = 1;
ALTER TABLE assistant_usage_days ADD COLUMN web_searches BIGINT;
INSERT INTO assistant_usage_days (day, web_searches) VALUES ('2026-01-05', -3);
ALTER TABLE assistant_messages ADD COLUMN source TEXT, ADD COLUMN web_searches INTEGER,
    ADD COLUMN sources JSON;
UPDATE assistant_messages SET source = 'internet' WHERE id = 955111;
UPDATE assistant_messages SET source = 'web', web_searches = -1, sources = '{"a": 1}'
    WHERE id = 955112;
"""
WEB_SEARCH_TYPES = (
    "SELECT string_agg(table_name || '.' || column_name || '=' || data_type, ',' "
    "ORDER BY table_name, column_name) FROM information_schema.columns "
    "WHERE table_schema = 'public' AND column_name IN ('web_search_enabled', "
    "'web_searches_per_day', 'price_per_thousand_searches', 'web_searches', 'source', 'sources') "
    "AND table_name LIKE 'assistant_%'"
)
WEB_SEARCH_TYPES_AT_HEAD = (
    "assistant_messages.source=character varying,"
    "assistant_messages.sources=jsonb,"
    "assistant_messages.web_searches=integer,"
    "assistant_settings.price_per_thousand_searches=numeric,"
    "assistant_settings.web_search_enabled=boolean,"
    "assistant_settings.web_searches_per_day=integer,"
    "assistant_usage_days.web_searches=integer"
)
FORGET_WEB_SEARCH = """
DELETE FROM assistant_threads WHERE id = 95511;
DELETE FROM workers WHERE id = 9551;
DELETE FROM assistant_usage_days WHERE day IN ('2026-01-04', '2026-01-05');
"""

# «ПМ-2e» (f5b9d2c8a417): the model and the level of thought per question.
# [91/95] plants an answer made with Opus 5.5 at «Високий» at head and checks
# the four CHECKs bite and a table pair is accepted; goes down to e8c4a2f7d193
# (the columns go, the card's model stays, the pattern CHECK is back and lets
# a Haiku in); adds every column by hand of the wrong type with values outside
# the rules; and goes up: each repaired and counted, the types right, the
# CHECKs biting again.
BEFORE_MODEL_LEVEL = "e8c4a2f7d193"
MODEL_LEVEL_AT_HEAD = """
INSERT INTO workers (id, full_name, unique_code, system_role, granted_permissions) VALUES
    (9581, 'Питач Вигаданий', 'Q581', 'worker', ARRAY['use_assistant']);
INSERT INTO assistant_threads (id, worker_id, title) VALUES (95811, 9581, 'Клей');
INSERT INTO assistant_messages (id, thread_id, role, status, text) VALUES
    (958111, 95811, 'user', 'done', 'Скільки клею?');
INSERT INTO assistant_messages
    (id, thread_id, role, status, text, answered_at, model, effort) VALUES
    (958112, 95811, 'assistant', 'done', 'Досить.', now(), 'claude-opus-5-5', 'high'),
    (958113, 95811, 'assistant', 'done', 'Так.', now(), NULL, NULL),
    (958114, 95811, 'assistant', 'done', 'Ні.', now(), 'claude-sonnet-5-5', 'low');
INSERT INTO assistant_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING;
"""
# Since «ПМ-3» (c3d8f1a6b294) the head takes any of the service's model names,
# so a model outside it stands for the Haiku the list refused here before.
MODEL_LEVEL_REFUSED_AT_HEAD = (
    ("UPDATE assistant_settings SET model = 'gpt-5' WHERE id = 1", "a card outside the service"),
    (
        "UPDATE assistant_settings SET public_models = ARRAY['gpt-5'] WHERE id = 1",
        "a model outside the service for everybody",
    ),
    ("UPDATE assistant_settings SET public_models = NULL WHERE id = 1", "no list"),
    ("UPDATE assistant_settings SET public_max_effort = 'ultra' WHERE id = 1", "a sixth level"),
    ("UPDATE assistant_settings SET public_max_effort = NULL WHERE id = 1", "no top level"),
    ("UPDATE assistant_messages SET effort = 'ultra' WHERE id = 958112", "an unknown level"),
    ("UPDATE assistant_messages SET effort = 'high' WHERE id = 958111", "a level on a question"),
    ("UPDATE assistant_messages SET model = NULL WHERE id = 958112", "a level without a model"),
)
MODEL_LEVEL_ACCEPTED_AT_HEAD = (
    "UPDATE assistant_settings SET model = 'claude-fable-5-2', "
    "public_models = ARRAY['claude-opus-5-5'], public_max_effort = 'max' WHERE id = 1"
)
MODEL_LEVEL_BELOW = """
UPDATE assistant_settings SET model = 'claude-haiku-5-5' WHERE id = 1;
ALTER TABLE assistant_settings ADD COLUMN public_models TEXT[], ADD COLUMN public_max_effort TEXT;
UPDATE assistant_settings SET public_models = ARRAY['claude-fable-5-2', 'claude-haiku-5-5',
    'claude-opus-5-5', 'claude-fable-5-2', 'claude-opus-5-5-and-a-name-far-longer-than-forty'],
    public_max_effort = 'ultra' WHERE id = 1;
ALTER TABLE assistant_messages ADD COLUMN effort TEXT;
UPDATE assistant_messages SET effort = 'high' WHERE id = 958111;
UPDATE assistant_messages SET effort = 'max' WHERE id = 958112;
UPDATE assistant_messages SET effort = 'low' WHERE id = 958113;
UPDATE assistant_messages SET effort = 'turbo' WHERE id = 958114;
"""
MODEL_LEVEL_TYPES = (
    "SELECT string_agg(table_name || '.' || column_name || '=' || data_type, ',' "
    "ORDER BY table_name, column_name) FROM information_schema.columns "
    "WHERE table_schema = 'public' AND column_name IN ('public_models', 'public_max_effort', "
    "'effort') AND table_name LIKE 'assistant_%'"
)
MODEL_LEVEL_TYPES_AT_HEAD = (
    "assistant_messages.effort=character varying,"
    "assistant_settings.public_max_effort=character varying,"
    "assistant_settings.public_models=ARRAY"
)
FORGET_MODEL_LEVEL = """
DELETE FROM assistant_threads WHERE id = 95811;
DELETE FROM workers WHERE id = 9581;
UPDATE assistant_settings SET model = 'claude-sonnet-5-5' WHERE id = 1;
"""

# «ПМ-3» (c3d8f1a6b294): the presets, the price of an answer, the month's money.
# [94/95] plants at head an answer of «Інженерні рішення» with its price and
# checks the table of models and every CHECK bite while a new model name passes;
# goes down to c3e8f1a6b924 (the table and the columns go, the card's new model
# and the list are put back on the old three, the old CHECKs are back); adds the
# columns by hand, one of the wrong type, with values outside the rules; and goes
# up: each repaired and counted, the old answers given their preset and price,
# the day its sum, everything biting again.
BEFORE_PRESETS = "c3e8f1a6b924"
PRESETS_AT_HEAD = """
INSERT INTO workers (id, full_name, unique_code, system_role, granted_permissions) VALUES
    (9591, 'Набірник Вигаданий', 'Q591', 'worker', ARRAY['use_assistant']);
INSERT INTO assistant_threads (id, worker_id, title) VALUES (95911, 9591, 'Струм');
INSERT INTO assistant_messages (id, thread_id, role, status, text) VALUES
    (959111, 95911, 'user', 'done', 'Який струм заряду?');
INSERT INTO assistant_messages
    (id, thread_id, role, status, text, answered_at, model, effort, preset, cost_usd) VALUES
    (959112, 95911, 'assistant', 'done', 'Два ампери.', now(), 'claude-opus-5-5', 'xhigh',
     'engineering', 0.21);
INSERT INTO assistant_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING;
INSERT INTO assistant_usage_days (day, cost_usd) VALUES ('2026-02-04', 1.5);
"""
PRESETS_REFUSED_AT_HEAD = (
    (
        "INSERT INTO assistant_models (id, family, name, price_input, price_output, "
        "price_cache_write, price_cache_read, is_current) VALUES "
        "('claude-opus-7', 'opus', 'Opus 7', 4, 20, 5, 0.2, true)",
        "a second current Opus",
    ),
    (
        "INSERT INTO assistant_models (id, family, name, is_current) VALUES "
        "('claude-sonnet-7', 'sonnet', 'Sonnet 7', true)",
        "a current model without prices",
    ),
    (
        "INSERT INTO assistant_models (id, family, name, price_input, price_output, "
        "price_cache_write, price_cache_read) VALUES "
        "('claude-opus-8', 'opus', 'Opus 8', 0, 20, 5, 0.2)",
        "a free input",
    ),
    (
        "INSERT INTO assistant_models (id, family, name) VALUES ('gpt-5', 'opus', 'GPT')",
        "a model name outside the service",
    ),
    (
        "INSERT INTO assistant_models (id, family, name) VALUES "
        "('claude-haiku-9', 'haiku', 'Haiku')",
        "a family outside the three",
    ),
    (
        "INSERT INTO assistant_models (id, family, name) VALUES ('claude-opus-9', 'opus', ' ')",
        "a model without a name",
    ),
    (
        "UPDATE assistant_messages SET preset = 'everyday' WHERE id = 959111",
        "a preset on a question",
    ),
    ("UPDATE assistant_messages SET preset = 'ultra' WHERE id = 959112", "an unknown preset"),
    ("UPDATE assistant_messages SET cost_usd = -1 WHERE id = 959112", "a negative price"),
    ("UPDATE assistant_messages SET cost_usd = 0.01 WHERE id = 959111", "a price on a question"),
    ("UPDATE assistant_usage_days SET cost_usd = -1 WHERE day = '2026-02-04'", "a negative day"),
    (
        "UPDATE assistant_usage_days SET cost_usd = NULL WHERE day = '2026-02-04'",
        "a day with no sum",
    ),
    ("UPDATE assistant_settings SET monthly_usd_limit = 0 WHERE id = 1", "a limit of nothing"),
    ("UPDATE assistant_settings SET monthly_usd_limit = NULL WHERE id = 1", "no limit"),
    ("UPDATE assistant_settings SET hardest_per_day = 0 WHERE id = 1", "no hardest question a day"),
    ("UPDATE assistant_settings SET model = 'gpt-5' WHERE id = 1", "a card outside the service"),
    (
        "UPDATE assistant_settings SET public_models = ARRAY['claude-opus-5-5', 'gpt-5'] "
        "WHERE id = 1",
        "a list with a model outside the service",
    ),
)
PRESETS_ACCEPTED_AT_HEAD = """
INSERT INTO assistant_models (id, family, name) VALUES ('claude-opus-6', 'opus', 'Opus 6');
UPDATE assistant_settings SET model = 'claude-opus-6',
    public_models = ARRAY['claude-opus-6', 'claude-opus-5-5'] WHERE id = 1;
"""
PRESETS_BELOW = """
ALTER TABLE assistant_messages ADD COLUMN preset VARCHAR(12), ADD COLUMN cost_usd TEXT;
UPDATE assistant_messages SET preset = 'everyday', cost_usd = '0.5' WHERE id = 959111;
UPDATE assistant_messages SET preset = 'turbo', cost_usd = '-3' WHERE id = 959112;
INSERT INTO assistant_messages
    (id, thread_id, role, status, text, answered_at, model, effort,
     input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, web_searches) VALUES
    (959113, 95911, 'assistant', 'done', 'Три ампери.', '2026-02-03 12:00+02',
     'claude-sonnet-5-5', 'high', 1000, 200, 0, 0, 1),
    (959114, 95911, 'assistant', 'done', 'Чотири.', '2026-02-03 13:00+02',
     'claude-sonnet-5-5', 'low', 1000, 0, 0, 0, 0);
ALTER TABLE assistant_usage_days ADD COLUMN cost_usd NUMERIC(14, 6);
INSERT INTO assistant_usage_days (day, cost_usd) VALUES ('2026-02-03', -2);
UPDATE assistant_usage_days SET cost_usd = NULL WHERE day = '2026-02-04';
ALTER TABLE assistant_settings ADD COLUMN monthly_usd_limit NUMERIC(10, 2),
    ADD COLUMN hardest_per_day INTEGER;
UPDATE assistant_settings SET monthly_usd_limit = 0, hardest_per_day = 5000 WHERE id = 1;
"""
PRESETS_TYPES = (
    "SELECT string_agg(table_name || '.' || column_name || '=' || data_type, ',' "
    "ORDER BY table_name, column_name) FROM information_schema.columns "
    "WHERE table_schema = 'public' AND column_name IN ('preset', 'cost_usd', "
    "'monthly_usd_limit', 'hardest_per_day', 'warned_month') AND table_name LIKE 'assistant_%'"
)
PRESETS_TYPES_AT_HEAD = (
    "assistant_messages.cost_usd=numeric,"
    "assistant_messages.preset=character varying,"
    "assistant_settings.hardest_per_day=integer,"
    "assistant_settings.monthly_usd_limit=numeric,"
    "assistant_settings.warned_month=date,"
    "assistant_usage_days.cost_usd=numeric"
)
FORGET_PRESETS = """
DELETE FROM assistant_threads WHERE id = 95911;
DELETE FROM workers WHERE id = 9591;
DELETE FROM assistant_usage_days WHERE day IN ('2026-02-03', '2026-02-04');
"""

# «ЗВ-8» + «ЗВ-9» (a9c4e7b2d815): the drafts, the close by hand, the kinds of a
# cancel and the archive. [92/95] plants at head a draft and four orders, one of
# each, checks that every CHECK and key bites, goes down, and leaves below the
# order's columns made by hand: a NULL mark, a mark on an order in work, a mark
# with no reason, a reason with no mark, a kind off the list and one beside an
# order in work, an archive mark on an order in work, an archiver who is no card.
BEFORE_ORDER_DRAFTS = "f5b9d2c8a417"
ORDER_DRAFTS_AT_HEAD = """
INSERT INTO workers (id, full_name, unique_code, system_role) VALUES
    (94801, 'Архіваріус Вигаданий', 'Q94801', 'worker');
INSERT INTO production_orders (id, order_number, customer) VALUES
    (94810, 'ORD-ZV9-A', 'ТОВ «Архів»');
INSERT INTO production_orders
    (id, order_number, customer, status, shipped_at, closed_short, close_reason) VALUES
    (94811, 'ORD-ZV9-B', 'ТОВ «Архів»', 'shipped', now(), true, 'Решту забрали самі');
INSERT INTO production_orders
    (id, order_number, customer, status, cancelled_at, cancel_reason, cancel_kind,
     archived_at, archived_by_id, archived_by_name) VALUES
    (94812, 'ORD-ZV9-C', 'ТОВ «Архів»', 'cancelled', now(), 'Помилка при введенні', 'mistake',
     now(), 94801, 'Архіваріус Вигаданий');
INSERT INTO production_orders (id, order_number, customer, status, shipped_at) VALUES
    (94813, 'ORD-ZV9-D', 'ТОВ «Архів»', 'shipped', now());
INSERT INTO production_order_drafts (id, owner_id, token, payload) VALUES
    (94821, 94801, 'zv8-ключ', '{"lines": []}');
"""
ORDER_DRAFTS_REFUSED_AT_HEAD = (
    (
        "INSERT INTO production_order_drafts (owner_id, token, payload) "
        "VALUES (94801, 'zv8-ключ', '{}')",
        "a second draft of one person under one token",
    ),
    (
        "INSERT INTO production_order_drafts (owner_id, token, payload) "
        "VALUES (94801, 'zv8-список', '[]')",
        "a payload that is no object",
    ),
    (
        "INSERT INTO production_order_drafts (owner_id, token, payload) "
        "VALUES (94801, ' ', '{}')",
        "a blank token",
    ),
    (
        "INSERT INTO production_order_drafts (owner_id, token, payload) "
        "VALUES (94899, 'zv8-нічий', '{}')",
        "a draft of nobody",
    ),
    (
        "UPDATE production_orders SET closed_short = true, close_reason = 'x' WHERE id = 94810",
        "a close by hand on an order in work",
    ),
    (
        "UPDATE production_orders SET closed_short = true, close_reason = ' ' WHERE id = 94813",
        "a close by hand with a blank reason",
    ),
    (
        "UPDATE production_orders SET close_reason = 'x' WHERE id = 94813",
        "a close reason with no mark",
    ),
    (
        "UPDATE production_orders SET closed_short = NULL WHERE id = 94813",
        "no answer whether it was closed by hand",
    ),
    (
        "UPDATE production_orders SET cancel_kind = 'mistake' WHERE id = 94813",
        "a cancel kind on a shipped order",
    ),
    (
        "UPDATE production_orders SET cancel_kind = 'weather' WHERE id = 94812",
        "a cancel kind off the list",
    ),
    (
        "UPDATE production_orders SET archived_at = now() WHERE id = 94810",
        "an order in work in the archive",
    ),
    (
        "UPDATE production_orders SET archived_by_id = 94899 WHERE id = 94812",
        "an archiver who is no card",
    ),
)
ORDER_DRAFTS_BELOW = """
ALTER TABLE production_orders ADD COLUMN closed_short BOOLEAN,
    ADD COLUMN close_reason VARCHAR(300), ADD COLUMN cancel_kind VARCHAR(16),
    ADD COLUMN archived_at TIMESTAMPTZ, ADD COLUMN archived_by_id INTEGER;
UPDATE production_orders SET closed_short = false WHERE id NOT BETWEEN 94810 AND 94813;
UPDATE production_orders SET closed_short = true, close_reason = 'Ще в роботі',
    cancel_kind = 'mistake', archived_at = now(), archived_by_id = 94801 WHERE id = 94810;
UPDATE production_orders SET closed_short = true, close_reason = 'Решту забрали самі',
    archived_at = now(), archived_by_id = 94899 WHERE id = 94811;
UPDATE production_orders SET cancel_kind = 'weather' WHERE id = 94812;
UPDATE production_orders SET closed_short = true, close_reason = '  ' WHERE id = 94813;
"""
# id: the mark, its reason, the kind, whether archived, by whom.
ORDER_DRAFTS_REPAIRED = [
    (94810, False, None, None, False, None),
    (94811, True, "Решту забрали самі", None, True, None),
    (94812, False, None, None, False, None),
    (94813, False, None, None, False, None),
]
FORGET_ORDER_DRAFTS = """
DELETE FROM production_orders WHERE id BETWEEN 94810 AND 94813;
DELETE FROM workers WHERE id = 94801;
"""

# «ЗВ-16» (c3e8f1a6b924): a waybill file up to 10 MiB, taken off with its
# reason, never deleted. [93/95] plants at head a truck with a scan taken off
# (7 MiB, over the old 5), a live scan and the order's invoice, checks that
# both CHECKs bite, goes down (the scan comes back live, the old 5 MiB CHECK
# comes back NOT VALID over the heavy one), and leaves below the columns made
# by hand: a mark on the invoice, a mark without a reason, a reason without
# a mark. Up repairs and counts each, and both CHECKs bite again.
BEFORE_WAYBILL_VOID = "a9c4e7b2d815"
WAYBILL_VOID_AT_HEAD = """
INSERT INTO production_orders (id, order_number, customer) VALUES
    (94910, 'ORD-ZV16-A', 'ТОВ «Накладна»');
INSERT INTO production_order_trucks (id, order_id, number, sent_at) VALUES
    (94920, 94910, 1, now());
INSERT INTO production_order_files
    (id, order_id, kind, truck_id, filename, content_type, size_bytes, sha256, data,
     voided_at, voided_by_name, void_reason) VALUES
    (94930, 94910, 'waybill', 94920, 'ттн-1.pdf', 'application/pdf', 7340032,
     repeat('a', 64), decode('25504446', 'hex'), now(), 'Офіс Накладних', 'Не та накладна'),
    (94931, 94910, 'waybill', 94920, 'ттн-2.pdf', 'application/pdf', 1024,
     repeat('b', 64), decode('25504446', 'hex'), NULL, NULL, NULL),
    (94932, 94910, 'invoice', NULL, 'рахунок.pdf', 'application/pdf', 1024,
     repeat('c', 64), decode('25504446', 'hex'), NULL, NULL, NULL);
"""
WAYBILL_VOID_REFUSED_AT_HEAD = (
    (
        "UPDATE production_order_files SET voided_at = now(), void_reason = 'Не те' "
        "WHERE id = 94932",
        "a mark on the order's own paper",
    ),
    (
        "UPDATE production_order_files SET voided_at = now() WHERE id = 94931",
        "a mark without a reason",
    ),
    (
        "UPDATE production_order_files SET voided_at = now(), void_reason = ' ' "
        "WHERE id = 94931",
        "a mark with a blank reason",
    ),
    (
        "UPDATE production_order_files SET void_reason = 'Не те' WHERE id = 94931",
        "a reason without a mark",
    ),
    (
        "UPDATE production_order_files SET size_bytes = 10485761 WHERE id = 94931",
        "a file one byte over 10 MiB",
    ),
    (
        "UPDATE production_order_files SET size_bytes = 0 WHERE id = 94931",
        "an empty file",
    ),
)
# Below a9c4e7b2d815's head the columns are made by hand, one wrong thing each.
# The 7 MiB scan is left alone: under the NOT VALID 5 MiB CHECK an UPDATE of
# that row is checked again and refused, so the reason without a mark is a
# fourth, small scan planted below.
WAYBILL_VOID_BELOW = """
ALTER TABLE production_order_files ADD COLUMN voided_at TIMESTAMPTZ,
    ADD COLUMN voided_by_name VARCHAR(120), ADD COLUMN void_reason VARCHAR(300);
UPDATE production_order_files SET voided_at = now(), void_reason = 'Не те' WHERE id = 94932;
UPDATE production_order_files SET voided_at = now(), voided_by_name = 'Хтось' WHERE id = 94931;
INSERT INTO production_order_files
    (id, order_id, kind, truck_id, filename, content_type, size_bytes, sha256, data,
     void_reason) VALUES
    (94933, 94910, 'waybill', 94920, 'ттн-3.pdf', 'application/pdf', 1024,
     repeat('d', 64), decode('25504446', 'hex'), 'Без позначки');
"""
FORGET_WAYBILL_VOID = """
DELETE FROM production_orders WHERE id = 94910;
"""

PAIALSHCHYK_SEEDED = (
    ("solderer", "Паяльник", "Паяльщик"),
    ("connector_solderer", "Паяльник конекторів", "Паяльщик конекторів"),
    ("senior_solderer", "Старший паяльник", "Старший паяльщик"),
)
PAIALSHCHYK_PAIRS = (
    "('solderer', 'Паяльщик'), ('connector_solderer', 'Паяльщик конекторів'), "
    "('senior_solderer', 'Старший паяльщик')"
)
PAIALSHCHYK_SEEDED_SPECS = (
    f"SELECT count(*) FROM specializations WHERE (code, label_uk) IN ({PAIALSHCHYK_PAIRS})"
)
PAIALSHCHYK_SEEDED_BUNDLES = (
    "SELECT count(*) FROM roles r JOIN specializations s "
    "ON r.is_post_base AND r.code = 'post_' || s.id "
    f"WHERE (s.code, r.label_uk) IN ({PAIALSHCHYK_PAIRS})"
)
# Every label of a post or a bundle, keyed so two reads can be compared.
PAIALSHCHYK_LABELS = (
    "SELECT 's:' || code, label_uk FROM specializations "
    "UNION ALL SELECT 'r:' || code, label_uk FROM roles"
)
PAIALSHCHYK_PAY_RATE = "(SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1)"
PAIALSHCHYK_BELOW = f"""
INSERT INTO specializations (code, label_uk, display_order, default_role_code, pay_rate_id)
VALUES
    ('l4_lower', 'паяльник плат', 9921, 'worker', {PAIALSHCHYK_PAY_RATE}),
    ('l4_upper', 'ПАЯЛЬНИК SMD', 9922, 'worker', {PAIALSHCHYK_PAY_RATE}),
    ('l4_genitive', 'Стажер паяльника', 9923, 'worker', {PAIALSHCHYK_PAY_RATE}),
    ('l4_plural', 'Наставник паяльників', 9924, 'worker', {PAIALSHCHYK_PAY_RATE}),
    ('l4_clash_old', 'Паяльник кабелів', 9925, 'worker', {PAIALSHCHYK_PAY_RATE}),
    ('l4_clash_new', 'паяльщик кабелів', 9926, 'worker', {PAIALSHCHYK_PAY_RATE});
INSERT INTO roles
    (code, label_uk, rank, display_order, is_builtin, is_management, long_session, is_post_base)
SELECT 'post_' || s.id, s.label_uk, 1, 900 + s.id, false, false, true, true
FROM specializations s WHERE s.code IN ('l4_genitive', 'l4_clash_old');
INSERT INTO materials (name, unit) VALUES ('Жало до паяльника Л4', 'шт');
INSERT INTO instructions (title, spec_code, kind)
VALUES ('Перевірка паяльника Л4', 'solderer', 'process');
INSERT INTO admin_action_logs (admin_name, action_type, description, timestamp)
VALUES ('Журнал Л4', 'Edit', 'Посаду змінено: Зварник → Паяльник Л4', now());
"""
PAIALSHCHYK_PLANTED = (
    "SELECT s.code, s.label_uk, r.label_uk FROM specializations s "
    "LEFT JOIN roles r ON r.is_post_base AND r.code = 'post_' || s.id "
    "WHERE s.code LIKE 'l4\\_%' ORDER BY s.code"
)
PAIALSHCHYK_TOOL = (
    "SELECT (SELECT name FROM materials WHERE name LIKE 'Жало до %Л4'), "
    "(SELECT title FROM instructions WHERE title LIKE 'Перевірка %Л4'), "
    "(SELECT description FROM admin_action_logs WHERE admin_name = 'Журнал Л4')"
)
FORGET_PAIALSHCHYK = (
    "DELETE FROM roles WHERE code IN "
    "(SELECT 'post_' || id FROM specializations WHERE code LIKE 'l4\\_%'); "
    "DELETE FROM specializations WHERE code LIKE 'l4\\_%'; "
    "DELETE FROM materials WHERE name = 'Жало до паяльника Л4'; "
    "DELETE FROM instructions WHERE title = 'Перевірка паяльника Л4'; "
    "DELETE FROM admin_action_logs WHERE admin_name = 'Журнал Л4';"
)
HALL_TABLES_ZONE = {
    "id": "y19-zone",
    "kind": "zone",
    "x": 0,
    "y": 0,
    "w": 800,
    "h": 400,
    "z": 0,
    "payload": {"label": "Пайка", "letter": "y", "posts": []},
}


def _hall_stub(item_id: str, x: int, code: str, label: str, kind: str | None) -> dict:
    return {
        "id": item_id,
        "kind": "workplace",
        "x": x,
        "y": 40,
        "w": 40,
        "h": 40,
        "z": 1,
        "payload": {"planned_code": code, "label_uk": label, "station_kind": kind},
    }


def _plan_card(item_id: str, people: list[int], **key) -> dict:
    return {
        "id": item_id,
        "kind": "workplace",
        "x": 1000,
        "y": 1000,
        "w": 200,
        "h": 200,
        "z": 0,
        "payload": {**key, "people": people, "posts": [], "note": None},
    }

WORKER_REMOVALS_NOTE = "Стас, програміст — дубль картки № {code}, видалено вручну 18.11.2026"
WORKER_REMOVALS_PLANT = """
INSERT INTO workers (id, full_name, unique_code, system_role) VALUES
    (9611, 'Залишена Картка Один', 'R611', 'worker'),
    (9612, 'Залишена Картка Два', 'R612', 'worker'),
    (9616, 'Картка З Тим Самим Номером', '9603', 'worker');
CREATE TABLE worker_removals (id serial PRIMARY KEY, unique_code text, note text);
INSERT INTO worker_removals (unique_code, note) VALUES ('9601', 'вручну');
ALTER TABLE voided_attendances DROP CONSTRAINT IF EXISTS ck_voided_attendances_reason;
"""
WORKER_REMOVALS_VOIDED = (
    "INSERT INTO voided_attendances (id, shift_id, worker_id, is_present, hours, minutes, "
    "is_auto_self, original_id, work_date, shift_foreman_name, audit, voided_by_name, reason) "
    "VALUES (%s, NULL, %s, false, 0, 0, false, %s, DATE '2026-11-17', '', '[]'::jsonb, %s, %s)"
)

OFFICE_POSTS_PLANT = """
ALTER TABLE specializations DROP CONSTRAINT IF EXISTS ck_specializations_group;
UPDATE specializations SET group_code = 'склад'
WHERE id = (SELECT min(id) FROM specializations WHERE group_code IS NULL);
UPDATE specializations SET is_group_default = false WHERE group_code = 'management';
UPDATE specializations SET group_code = 'management', is_group_default = true
WHERE code = 'hr_manager';
"""

SCAN_COLUMNS_BY_HAND = """
INSERT INTO production_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING;
ALTER TABLE production_settings
    ADD COLUMN scan_assembly BOOLEAN,
    ADD COLUMN scan_welding BOOLEAN,
    ADD COLUMN scan_soldering BOOLEAN,
    ADD COLUMN scan_testing BOOLEAN;
"""

SCAN_ROUTE_PLANT = (
    SCAN_COLUMNS_BY_HAND
    + """
UPDATE production_settings
    SET scan_assembly = false, scan_welding = false, scan_soldering = false, scan_testing = false;
ALTER TABLE production_orders ADD COLUMN shipped_stage TEXT;
INSERT INTO production_orders (id, order_number, customer, shipped_stage) VALUES
    (9946, 'ORD-09946', 'Маршрут', 'packed'),
    (9945, 'ORD-09945', 'Маршрут', 'assembled');
"""
)

SCAN_ROUTE_NULL_TICK = (
    SCAN_COLUMNS_BY_HAND
    + """
UPDATE production_settings
    SET scan_assembly = NULL, scan_welding = false, scan_soldering = false, scan_testing = false;
"""
)

FORGET_SCAN_ROUTE_PLANT = """
DELETE FROM production_orders WHERE id IN (9945, 9946);
UPDATE production_settings
    SET scan_assembly = true, scan_welding = true, scan_soldering = true, scan_testing = true;
"""


FLOOR_PROOF_PLANT = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) VALUES
    (9951, 'Доказ Присутності', 'FP951', 'worker', false);
ALTER TABLE worker_sessions
    ADD COLUMN proved_at TIMESTAMP WITH TIME ZONE,
    ADD COLUMN proved_station_code VARCHAR(16),
    ADD COLUMN geo_lat DOUBLE PRECISION,
    ADD COLUMN geo_lon DOUBLE PRECISION,
    ADD COLUMN geo_accuracy_m INTEGER,
    ADD COLUMN geo_state VARCHAR(12);
INSERT INTO worker_sessions
    (worker_id, jti, device_label, expires_at, created_at, station_code,
     proved_station_code, geo_state, geo_lat, geo_lon)
VALUES
    (9951, 'sk24table0000000000000000000001', 'Стіл w1_0', now() + interval '1 hour',
     TIMESTAMPTZ '2026-10-31 08:15+02', 'w1_0', NULL, NULL, NULL, NULL),
    (9951, 'sk24phone0000000000000000000002', 'Chrome на Android', now() + interval '1 hour',
     TIMESTAMPTZ '2026-10-31 08:20+02', NULL, NULL, NULL, NULL, NULL),
    (9951, 'sk24broke0000000000000000000003', 'Chrome на Android', now() + interval '1 hour',
     TIMESTAMPTZ '2026-10-31 08:25+02', NULL, 'a1_0', 'bogus', 10, NULL);
"""

FORGET_FLOOR_PROOF_PLANT = """
DELETE FROM worker_sessions WHERE worker_id = 9951;
DELETE FROM workers WHERE id = 9951;
"""

failures: list[str] = []


def check(condition: bool, description: str) -> None:
    print(f"  {'ok  ' if condition else 'FAIL'}  {description}")
    if not condition:
        failures.append(description)


def refused(conn: psycopg.Connection, sql: str) -> bool:
    """
    True when the database throws the statement out.

    A CHECK that exists is not the same as a CHECK that bites: one created
    NOT VALID, or written against the wrong column, sits in pg_constraint
    looking exactly like one that works. The connection is autocommit, so a
    rejected statement leaves nothing to roll back.

    DataError is caught beside IntegrityError because some limits are carried by
    the column type instead of by a constraint: `battery_cells.code` is
    VARCHAR(7), so an eighth character is thrown out with 22001 before
    ck_battery_cells_code is ever consulted. Both are the database refusing the
    write, which is the question this function asks — catching only the
    constraint would end the whole run in a traceback on the one statement the
    schema refuses hardest.
    """
    try:
        conn.execute(sql)
    except (psycopg.errors.IntegrityError, psycopg.errors.DataError):
        return True
    return False


def swap_database(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{name}"))


def psycopg_url(url: str) -> str:
    """SQLAlchemy's driver prefix is not something psycopg understands."""
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


# --------------------------------------------------------------------------
# The damage. One statement per fault so a failure names the fault.
# --------------------------------------------------------------------------
SEED = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) VALUES
    (9001, 'Бригадир Дубль', 'D001', 'sub_admin', false),
    (9002, 'Робітник Один',  'D002', 'worker',    false),
    (9003, 'Робітник Два',   'D003', NULL,        false),
    (9004, 'Роль З Майбутнього', 'D004', 'overlord', false),
    -- The HR manager exists here for one reason: two migrations disagree about
    -- her, and the order they run in is the whole point. f1b6d3e9c257 switches
    -- can_mark_self ON for every rank at or above 1 and sweeps her up with the
    -- seniors; a3f7c81b5d24 takes it back off by name. Without a row to bite,
    -- the check that she cannot mark herself passes over an empty table.
    (9012, 'Кадровичка Дубль', 'D012', 'hr', false);

-- A post the code-level list never knew, and one spelled like a management
-- role. The dictionary migration must capture the first as retired (not
-- assignable, not lost) and keep the second out entirely.
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, specialization) VALUES
    (9005, 'Мотальник Легасі', 'D005', 'worker', false, 'мотальник'),
    (9006, 'Спец Керівник',    'D006', 'worker', false, 'shift_supervisor');

-- Hidden long before anyone was asked to say why. ck_workers_stealth_reason
-- (batch 10) rejects exactly this row, and the reason cannot be recovered from
-- anywhere -- so the migration has to supply one rather than refuse to start,
-- and it may not un-hide the person to make the problem go away.
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) VALUES
    (9007, 'Прихований Ветеран', 'D007', 'worker', true);

-- Two shifts for one foreman on one day: the fault that made the panel answer
-- 500 to every open and every close. Both carry data, and the *later* one is
-- the one that was closed.
INSERT INTO shifts (id, date, foreman_id, status, submitted_at) VALUES
    (9101, DATE '2026-03-02', 9001, 'draft',  NULL),
    (9102, DATE '2026-03-02', 9001, 'closed', TIMESTAMPTZ '2026-03-02 17:05+02'),
    (9103, DATE '2026-03-03', 9001, NULL,     NULL),
    (9104, DATE '2026-03-04', 9001, 'sent-to-accounting', NULL),
    -- A day exported long before day_exports existed. Its revision has to be
    -- backfilled, or the first correction of that date would call itself
    -- revision 1, build the very same file name and drop a duplicate on Drive.
    (9105, DATE '2026-03-05', 9001, 'exported', TIMESTAMPTZ '2026-03-05 17:05+02');

-- One worker on both halves of the duplicated shift, disagreeing, plus a
-- straightforwardly duplicated row on the survivor.
INSERT INTO attendances (id, shift_id, worker_id, is_present, hours, minutes) VALUES
    (9201, 9101, 9002, true,  9,    0),
    (9202, 9102, 9002, true,  4,   30),
    (9203, 9101, 9003, NULL,  NULL, NULL),
    (9204, 9103, 9002, true,  99,  -5),
    (9205, 9103, 9003, true,  8,   61);

-- The audit trail hangs off the row that is about to lose the merge.
INSERT INTO attendance_audit (id, attendance_id, director_id, old_hours, new_hours) VALUES
    (9301, 9201, 9001, 9, 8);

INSERT INTO work_logs (id, shift_id, worker_id, battery_name, task_type, amount,
                       is_defect, time_period) VALUES
    (9401, 9101, 9002, '6СТ-190', 'Пайка',  10, NULL, NULL),
    (9402, 9102, 9002, NULL,      'Сварка',  5, true, 'MORNING'),
    (9403, 9103, 9002, '6СТ-190', 'Збірка', -7, NULL, 'EVENING');

-- Client-only defaults left NULLs no filter ever saw (A-7): a battery that is
-- neither active nor archived, and an order with no status.
INSERT INTO battery_configs (id, name, norm, is_active) VALUES
    (9901, 'PRO-ПРИМАРА', 1, NULL);
INSERT INTO production_orders (id, order_number, status) VALUES
    (9951, 'ORD-БЕЗ-СТАТУСУ', NULL);

INSERT INTO print_logs (id, worker_id, role, amount) VALUES
    (9501, 9002, 'welder', NULL),
    (9502, 9002, 'welder', -3);

INSERT INTO materials (id, name, unit, current_stock) VALUES
    (9601, 'Свинець',  'кг', -12.5),
    (9602, 'Нікель',   'м',  NULL),
    (9603, 'Пластик',  'кг', 'NaN'::float8),
    (9604, 'Електроліт','л', 1e20),
    (9605, 'Корпус',   'шт', 40.0);

INSERT INTO material_transactions (id, material_id, amount, tx_type) VALUES
    (9701, 9605,  10.0, 'AUTO_SPENT'),
    (9702, 9605, -10.0, 'auto_spend'),
    (9703, 9605,   5.0, 'IN');

-- Two bill-of-material lines for the same pair: this one silently doubled the
-- material charged against every shift building that battery.
INSERT INTO battery_specs (id, battery_name, material_id, quantity_per_unit) VALUES
    (9801, '6СТ-190', 9605,  2.0),
    (9802, '6СТ-190', 9605,  3.0),
    (9803, '6СТ-100', 9605, -1.5);
"""


# --------------------------------------------------------------------------
# The second round, applied at MIDPOINT. A role value nothing knows about
# cannot be inserted while ck_workers_system_role exists — which is exactly why
# it has to be dropped first. That is not a contrivance: the production schema
# has drifted from the migration history before (see the comments in
# c4e8b7d3f2a6), and a database restored from a hand-edited dump is the case
# invariant 10 exists for. Without this, f2a6c9b4d817 would fail on the FK.
# --------------------------------------------------------------------------
LATE_DAMAGE = """
ALTER TABLE workers DROP CONSTRAINT IF EXISTS ck_workers_system_role;
UPDATE workers SET system_role = 'капітан' WHERE id = 9004;
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) VALUES
    (9008, 'Роль-Привид', 'D008', 'ghost_role', false);
"""


# --------------------------------------------------------------------------
# The third round, applied at ROLES_ARE_DATA. From batch 10 onwards the
# director invents permission bundles from the panel, so every later migration
# that grants a right meets rows nobody in this repository wrote. Seeding them
# here is the only way to prove what those migrations do with such a row.
#
# Three bundles, because the right answer is not the same for all of them:
#
# - `night_lead` holds one right and opens nothing a later migration hands out.
#   b7d1c93a0f45 must leave it exactly as found — who prints for trainees is the
#   director's decision, not a migration's.
# - `stock_keeper` holds `view_all_logs`, which until d8b3f1c6a742 was also the
#   key to the warehouse. That migration renames a capability rather than
#   handing out a new one, so this bundle MUST come out of it holding
#   `view_warehouse` — skipping it would quietly take away a screen the
#   director had already granted.
# - `print_desk` holds `print_labels` beside `view_all_logs`: the pair that
#   printed labels for another person until e3a9f6c1b724 split
#   `print_for_others` off the read right (11.09.2026). That split follows the
#   capability too, so this bundle MUST come out of it holding the new right,
#   and `stock_keeper` must not — the read right alone never printed a label.
#   Added on that date; without it no bundle the director built held the pair,
#   and the migration's third arm would have been checked against nobody.
# --------------------------------------------------------------------------
DIRECTOR_MADE_BUNDLE = """
INSERT INTO roles (code, label_uk, rank, display_order, is_builtin) VALUES
    ('night_lead', 'Нічний старший', 2, 90, false),
    ('stock_keeper', 'Комірник', 2, 91, false),
    ('print_desk', 'Друкарня', 2, 92, false);
INSERT INTO role_permissions (role_code, permission_code) VALUES
    ('night_lead', 'view_own_logs'),
    ('stock_keeper', 'view_own_logs'),
    ('stock_keeper', 'view_all_logs'),
    ('print_desk', 'print_labels'),
    ('print_desk', 'view_own_logs'),
    ('print_desk', 'view_all_logs');
"""


# --------------------------------------------------------------------------
# Also at ROLES_ARE_DATA: a shift nobody has ever submitted, only autosaved.
#
# e4a9c7b2f651 backfills `attendances.marked_at` from the shift, and a draft
# has no `submitted_at` at all — the fallback to `last_activity_at` is the only
# thing that gives a day still in progress any time whatsoever. Nothing else in
# this fixture exercises it: every shift in SEED either carries a submission
# stamp or has no stamp of any kind.
# --------------------------------------------------------------------------
DRAFT_STILL_OPEN = """
INSERT INTO shifts (id, date, foreman_id, status, submitted_at, last_activity_at) VALUES
    (9106, DATE '2026-03-06', 9001, 'draft', NULL, TIMESTAMPTZ '2026-03-06 11:20+02');
INSERT INTO attendances (id, shift_id, worker_id, is_present, hours, minutes) VALUES
    (9206, 9106, 9002, true, 6, 0);
"""


# --------------------------------------------------------------------------
# Also at ROLES_ARE_DATA: the two shapes batch 17's migrations have to survive.
#
# `can_mark_self` hand-added and left nullable, with NULLs in it — the drift
# c1f7b4e3d902 documents, and the one shape this flag must never keep: every
# reader asks `.is_(True)`, a NULL is neither, and the person would be missing
# from their own attendance list with nothing on screen to explain it.
#
# «Програміст» already in the dictionary AND retired. b4e9a1f2c703 seeds the
# post with INSERT … ON CONFLICT DO NOTHING, so on a plant where a director
# typed it in himself and then retired it the seed is a no-op — and the post
# the owner asked to pin at the very top would be un-assignable. The repair
# is what puts it back into service.
# --------------------------------------------------------------------------
BATCH_17_DRIFT = """
ALTER TABLE workers ADD COLUMN can_mark_self BOOLEAN;
UPDATE workers SET can_mark_self = NULL;
INSERT INTO specializations (code, is_high_rate, display_order, is_retired, default_role_code)
VALUES ('programmer', true, 77, true, 'worker');
"""


# --------------------------------------------------------------------------
# Also at ROLES_ARE_DATA: half of batch 19's grant already in place.
#
# a3f6b2e70c94 seeds `override_attendance` to four bundles by code. On a plant
# where somebody ticked the box by hand first — or where a half-finished deploy
# ran the seed once already — the insert meets uq_role_permissions_role_perm.
# ON CONFLICT DO NOTHING is what keeps that from failing the whole upgrade, and
# this is what proves it rather than asserting it.
#
# And the shape b6d3f8c04e17 has to survive: `action` is a closed vocabulary
# guarded by a CHECK, so the only way an unknown value gets in is somebody
# dropping the constraint to force an INSERT through. Widening a CHECK cannot
# invalidate a row that already satisfied the narrow one — this is the case
# that would otherwise fail ADD CONSTRAINT and take the deploy with it.
# --------------------------------------------------------------------------
BATCH_19_DRIFT = """
INSERT INTO role_permissions (role_code, permission_code) VALUES
    ('hr', 'override_attendance');
ALTER TABLE attendance_history DROP CONSTRAINT IF EXISTS ck_attendance_history_action;
INSERT INTO attendance_history (id, worker_id, work_date, actor_name, action, details) VALUES
    (9111, 9002, DATE '2026-03-05', 'Директор', 'hand_edit', 'правив руками в базі');
"""


# --------------------------------------------------------------------------
# Also at ROLES_ARE_DATA: half of d4b7e2a9c163's grant already in place —
# the same trap BATCH_19_DRIFT sets for the override right. The permission
# column is a plain string, so a row for a right the code does not know yet
# is exactly what a hand edit leaves behind; the seed must step over it
# rather than fail the deploy on uq_role_permissions_role_perm.
# --------------------------------------------------------------------------
ARCHIVE_TICKED_BY_HAND = """
INSERT INTO role_permissions (role_code, permission_code) VALUES
    ('hr', 'archive_workers');
"""


# --------------------------------------------------------------------------
# Also at ROLES_ARE_DATA: the two bundles e5b2c8a41f36 retires, both in use.
#
# Production has neither shape — «Керівник зміни» never had a holder, and every
# post defaults to «Працівник» — which is exactly why they belong here. Both
# foreign keys the retirement has to get past are ON DELETE RESTRICT
# (`fk_workers_system_role`, and the one under
# `specializations.default_role_code`), so a database that happens to be empty
# of holders proves nothing about the order the migration works in: the DELETE
# would succeed by having nothing to refuse.
#
# The post is seeded retired, at a place in the list a director chose, and with
# the high-rate flag off. A repair that rewrote the whole row to fix one column
# would put a job title back into the dropdown and move it, and nobody would
# notice until somebody's pay tier changed.
# --------------------------------------------------------------------------
RETIRED_BUNDLES_IN_USE = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) VALUES
    (9010, 'Керівник Зміни Єдиний', 'D010', 'shift_supervisor', false),
    (9011, 'Директор Заводу',       'D011', 'director',         false);
INSERT INTO specializations (code, is_high_rate, display_order, is_retired, default_role_code)
VALUES ('начальник цеху', false, 88, true, 'director');
"""


# --------------------------------------------------------------------------
# Applied once the printer tables exist, before a9e4c7b1d503 moves the box
# label onto the long roll.
#
# The registry is the one part of this schema a director edits from a screen,
# and the screen can leave it half empty. Two shapes matter here:
#
#   * the `box` row is simply gone. An UPDATE would report zero and say
#     nothing; the migration inserts instead, which is why it is written as
#     INSERT ... ON CONFLICT DO UPDATE rather than as an UPDATE.
#   * the whole `batteries` machine is gone, and with it the kind that pointed
#     at it. fk_label_kinds_printer_code is RESTRICT, so pointing the box label
#     at a printer that no longer exists fails and takes the deploy down. The
#     migration re-seeds the machine first.
#
# Note what this does to the printer checks below: the `batteries` row they
# assert is now the one a9e4c7b1d503 wrote, not the one f5c1e8a3b0d7 wrote.
# That is the point. The two seeds have to be the same numbers, and a database
# that has lost the row has to come back with the roll that is in the machine.
# --------------------------------------------------------------------------
PRINTER_REGISTRY_DAMAGE = """
DELETE FROM label_kinds WHERE code IN ('box', 'battery_small');
DELETE FROM printers WHERE code = 'batteries';
"""


# --------------------------------------------------------------------------
# Also applied once the printers exist, before a3d7f1c9e582 adds the two office
# columns: the office already keeping them, in psql, in its own words.
#
# This is the likeliest drift in the whole file. «Оформлення» and «Працює з»
# were kept on paper for years, and the plant's schema was built by create_all()
# once already — so a bare ADD COLUMN here is a deployment that aborts over a
# column somebody added themselves, and the backend not starting on a shift
# morning.
#
# Three shapes, and the migration has to answer each differently:
#
#   * 9005 carries «офіційно» — the right fact in the wrong vocabulary. It has
#     to become NULL, because the ADD CONSTRAINT that follows would otherwise
#     refuse the row and take the upgrade with it. NULL is «не вказано», and
#     «До заповнення» is where somebody says it properly.
#   * 9006 carries a value the vocabulary does know. A repair that cleared the
#     column wholesale would be tidier to write and would throw away the only
#     paperwork the office had entered.
#   * 9006 also carries a first working day nobody can derive: he has never
#     been marked present, so the backfill's correlated MIN returns NULL for
#     him. Without `WHERE employed_since IS NULL` the UPDATE would overwrite a
#     typed-in date with nothing — silently, and on every such person at once.
# --------------------------------------------------------------------------
OFFICE_COLUMNS_BY_HAND = """
ALTER TABLE workers ADD COLUMN employment_kind VARCHAR(20);
ALTER TABLE workers ADD COLUMN employed_since DATE;
UPDATE workers SET employment_kind = 'офіційно'   WHERE id = 9005;
UPDATE workers SET employment_kind = 'unofficial' WHERE id = 9006;
UPDATE workers SET employed_since  = DATE '2019-04-01' WHERE id = 9006;
"""


# --------------------------------------------------------------------------
# A journal written long before anybody decided what may be forgotten.
#
# b2e7f4a9c135 adds `keep_forever` as a GENERATED column, which means the
# interesting rows are the ones that were already there: ADD COLUMN computes
# the expression for every existing row, and if it did not, the monthly pass
# would see a table of NULLs and the plant's whole history would be one
# `NOT keep_forever` away from deletion. So the rows go in BEFORE head, in the
# mixture a real journal is: two kinds that may go, two that never may — and
# one action type that did not exist when the policy was written, which is the
# case the NOT IN exists for.
#
# The dates matter as much as the types. 2024 is older than any retention
# window the plant will ever set, so «old enough» is never the reason a row
# survives here — only its type is.
# --------------------------------------------------------------------------
JOURNAL_BEFORE_THE_POLICY = """
INSERT INTO admin_action_logs (admin_name, action_type, description, timestamp) VALUES
    ('Директор', 'Фото',    'Замінено фото: Іваненко І.',            TIMESTAMPTZ '2024-03-01 09:00+02'),
    ('Директор', 'Профіль', 'Телефон: 067... -> 050...',             TIMESTAMPTZ '2024-03-02 09:00+02'),
    ('Директор', 'Ролі',    'Змінено роль: Бригадир -> Керівник',    TIMESTAMPTZ '2024-03-03 09:00+02'),
    ('Директор', 'Доступ',  'Надано доступ до Панелі керування',     TIMESTAMPTZ '2024-03-04 09:00+02'),
    ('Директор', 'Явка',    'Перезаписано явку за 04.03',            TIMESTAMPTZ '2024-03-05 09:00+02'),
    ('Директор', 'Транспорт', 'Тип, якого ще не існувало',           TIMESTAMPTZ '2024-03-06 09:00+02');
"""


# --------------------------------------------------------------------------
# The trainee posts, as a real plant types them.
#
# c4d8b1f7a293 has to answer «which of these posts is a trial post» on a
# dictionary nobody filled in with that question in mind. Production holds
# three: the seeded `trainee`, and two Ukrainian rows — «Стажер паяльщик» and
# «Стажер зварник» — that `d7f2c5e8a9b4` put in above, duplicating the seeded
# row without meaning to. The backfill is a prefix match over all of them, and
# what this block adds is the three cases those two do not cover.
#
# Three shapes matter, and each of them is a way a once-only backfill goes
# wrong:
#
#   * a hand-typed row nobody predicted («Стажер пакувальник»). It has to be
#     marked, because the flag is what the nightly pass reads and a trial post
#     nobody marked is a trainee who is never promoted.
#   * «Студент», which must NOT be. A student is here for the summer and goes
#     back to school; promoting them into a welder on their fifth day is what
#     an over-eager «%стаж%» would do.
#   * `connector_solderer` already in the dictionary, at the low rate, because
#     the director added it himself last week. The seed is ON CONFLICT DO
#     NOTHING, so his row is the one that counts — rate, order and all — and a
#     migration that overwrote it would silently reprice everybody on it.
# --------------------------------------------------------------------------
TRAINEE_POSTS_BY_HAND = """
INSERT INTO specializations (code, is_high_rate, display_order, is_retired, default_role_code)
VALUES ('Стажер пакувальник', false, 93, false, 'worker'),
       ('Студент',            false, 94, false, 'worker'),
       ('connector_solderer', false, 95, false, 'worker');
"""


# --------------------------------------------------------------------------
# Also applied once the printers exist: the state b8e2d4a7c951 walks into.
#
# Four shapes, each a different answer:
#
#   * the two overlay arrays already added by hand, with a right sitting in
#     BOTH on one worker. The CHECK the migration adds would refuse the row,
#     so it has to repair first — and the safe direction for a repair of
#     rights is fewer: the revocation wins, the grant goes.
#   * `is_elite` on a line worker (9002), whose bundle does not open the
#     panel. The switch granted something real, so the array must inherit it.
#   * `is_elite` on the plant's «Директор» (9011), whose bundle already opens
#     the panel. The switch granted nothing, and a copied grant would show a
#     false «змінено вручну» badge in the new dossier tab.
#   * a senior solderer wearing «Старший» (9013) — the no-op repoint case for
#     a post whose clone source is NOT its dictionary default: the column was
#     never allowed to say `senior`, the code kept that mapping, and the
#     migration has to reproduce it rather than clone the column.
# --------------------------------------------------------------------------
RIGHTS_BY_HAND = """
ALTER TABLE workers ADD COLUMN granted_permissions VARCHAR[];
ALTER TABLE workers ADD COLUMN revoked_permissions VARCHAR[];
UPDATE workers SET granted_permissions = ARRAY['export_salary', 'view_warehouse'],
                   revoked_permissions = ARRAY['export_salary']
WHERE id = 9003;
UPDATE workers SET is_elite = true WHERE id IN (9002, 9011);
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, specialization) VALUES
    (9013, 'Старша Паяльщиця', 'D013', 'senior', false, 'senior_solderer');
"""


# --------------------------------------------------------------------------
# Applied once the two audio tables exist: the state c3f8b1d64a29 walks into.
#
# The tempo column added by hand — nullable, no default, and holding 150,
# which is faster than the rule the migration is about to impose allows. The
# ADD CONSTRAINT fails on that row unless the value is repaired first.
#
# `audio_source` the same way, across five slots that between them cover every
# answer the migration has to give:
#
#   * 9701 — a recorded slot whose hash matches the OLD formula exactly. Its
#     hash must be rewritten to the new one at tempo 100, or the panel greets
#     deploy day with «Запис застарів» on audio that is perfectly correct, and
#     the repair it offers is a paid re-synthesis of all sixteen.
#   * 9702 — the same, with no voice recorded, so the `voice_id or ''` half of
#     the formula is exercised too. Its source says «файл», which is not a
#     word the vocabulary knows.
#   * 9703 — text edited after the recording was made, so its hash already
#     disagreed. It must be left alone: that row IS stale, and rewriting it
#     would tell the owner an old mp3 matches the new words.
#   * 9704 — a hash with no recording behind it. Nothing to protect, nothing
#     to rewrite.
#   * 9705 — a source the vocabulary does know, typed in by hand. Left alone,
#     like the «неофіційно» in OFFICE_COLUMNS_BY_HAND above.
# --------------------------------------------------------------------------
AUDIO_BY_HAND = """
ALTER TABLE audio_settings ADD COLUMN speech_tempo INTEGER;
UPDATE audio_settings SET speech_tempo = 150 WHERE id = 1;

ALTER TABLE announcement_slots ADD COLUMN audio_source VARCHAR(10);

INSERT INTO announcement_slots
    (id, time, text, enabled, chime, voice_id, audio, audio_hash, audio_source)
VALUES
    (9701, TIME '03:01', 'Обід о дванадцятій', true, false, 'voice-house',
     decode('4944330300', 'hex'),
     encode(sha256(convert_to('voice-house' || chr(10) || 'Обід о дванадцятій', 'UTF8')), 'hex'),
     NULL),
    (9702, TIME '03:02', 'Кінець зміни', true, false, NULL,
     decode('4944330300', 'hex'),
     encode(sha256(convert_to(chr(10) || 'Кінець зміни', 'UTF8')), 'hex'),
     'файл'),
    (9703, TIME '03:03', 'Текст, виправлений після запису', true, false, 'voice-house',
     decode('4944330300', 'hex'),
     encode(sha256(convert_to('voice-house' || chr(10) || 'Текст до правки', 'UTF8')), 'hex'),
     'tts'),
    (9704, TIME '03:04', 'Слова без запису', true, false, 'voice-house',
     NULL,
     encode(sha256(convert_to('voice-house' || chr(10) || 'Слова без запису', 'UTF8')), 'hex'),
     NULL),
    (9705, TIME '03:05', 'Підпис до власного запису', true, false, NULL,
     decode('4944330300', 'hex'), NULL, 'upload');
"""


# --------------------------------------------------------------------------
# Applied before a1e5c93b7d40: the rates table, made by hand.
#
# The migration creates this table itself, so on the plant's server it will be
# correct by construction and every repair in it is dead code — until somebody
# reads the plan, sees that the rates are moving into the database, and makes
# the table with psql before the deploy. Then all four faults arrive at once,
# and each one on its own turns ADD CONSTRAINT into a backend that will not
# start at six in the morning:
#
#   * nullable rate columns, because CREATE TABLE by hand rarely says NOT NULL;
#   * an empty high rate in the row that survives — the migration reads it
#     through COALESCE, so an empty column and a nought take the same repair;
#   * a low rate of 165 beside it, which is a price somebody set on purpose and
#     must come out the other side untouched;
#   * a second row, holding noughts, which makes the singleton and both rate
#     CHECKs impossible at the same time. It has to go before the columns are
#     locked NOT NULL, or the deploy fails on a row it was about to delete.
# --------------------------------------------------------------------------
PAYROLL_BY_HAND = """
CREATE TABLE payroll_settings (
    id INTEGER PRIMARY KEY,
    rate_high INTEGER,
    rate_low INTEGER,
    updated_at TIMESTAMPTZ
);

INSERT INTO payroll_settings (id, rate_high, rate_low) VALUES
    (1, NULL, 165),
    (2, 0, 0);
"""


# --------------------------------------------------------------------------
# b8c2f47e91d3 makes worker_ui_settings, and the interesting case is again the
# one where it is already there. Three faults, and the third is the one that
# stops the deploy dead:
#
#   * a nullable flag, and a NULL sitting in it. NULL is not «off»: it is a
#     column somebody created without a default and never filled, and it has to
#     become the shipped answer, not the opposite of it;
#   * a row somebody set on purpose, which the repair must not touch — this is a
#     preference, and rewriting it would be the migration overruling a person;
#   * a row for a worker who has since been deleted, in a table with no foreign
#     key. ADD CONSTRAINT reads the whole table, so that one row is the
#     difference between a backend that starts and one that does not.
# --------------------------------------------------------------------------
UI_SETTINGS_BY_HAND = """
CREATE TABLE worker_ui_settings (
    worker_id INTEGER PRIMARY KEY,
    show_employment_tint BOOLEAN,
    updated_at TIMESTAMPTZ
);

INSERT INTO worker_ui_settings (worker_id, show_employment_tint) VALUES
    (9002, false),
    (9003, NULL),
    (9404, false);
"""


# --------------------------------------------------------------------------
# c7a4e18b6f92 makes export_settings, the schedule that decides whether the
# day's workbooks reach Google Drive. Four faults in the hand-made version, and
# the first two are the ones that would stop the plant's paperwork rather than
# the deploy:
#
#   * nullable weekday columns with an empty one among them. An empty day has
#     to become TRUE — «nobody filled this in» is not «do not upload», and the
#     wrong repair here is a folder that silently stays empty every Tuesday;
#   * a day somebody deliberately switched off, which must survive untouched:
#     that is the whole feature, expressed before the feature arrived;
#   * a second row, which makes the singleton impossible and has to go before
#     the CHECK is created;
#   * no CHECK at all, so nothing yet stops a third one.
# --------------------------------------------------------------------------
EXPORT_SCHEDULE_BY_HAND = """
CREATE TABLE export_settings (
    id INTEGER PRIMARY KEY,
    upload_mon BOOLEAN,
    upload_tue BOOLEAN,
    upload_wed BOOLEAN,
    upload_thu BOOLEAN,
    upload_fri BOOLEAN,
    upload_sat BOOLEAN,
    upload_sun BOOLEAN,
    skip_upload_date DATE,
    updated_at TIMESTAMPTZ
);

INSERT INTO export_settings
    (id, upload_mon, upload_tue, upload_wed, upload_thu, upload_fri, upload_sat, upload_sun)
VALUES
    (1, true, true, NULL, true, true, true, false),
    (2, false, false, false, false, false, false, false);
"""


# --------------------------------------------------------------------------
# Also applied before e1a9d7c3b204, which translates the labels b8e2d4a7c951
# filled with specialization codes.
#
# The repair has to tell three kinds of row apart, and this database holds all
# three by the time it runs: a seeded English code that must be translated
# ('programmer', 'connector_solderer'), a code the director typed in Ukrainian
# that IS its own label ('Студент', 'начальник цеху'), and — added here — a
# label a person has since edited, which must survive whatever the dictionary
# says. Joined through the specialization rather than a literal `post_N`: the
# ids depend on the order this harness inserted the dictionary in.
# --------------------------------------------------------------------------
POST_LABEL_EDITED_BY_HAND = """
UPDATE roles SET label_uk = 'Паяльник конекторів (нічна зміна)'
 WHERE code = (SELECT 'post_' || id FROM specializations WHERE code = 'connector_solderer');
"""


# --------------------------------------------------------------------------
# Applied at BEFORE_ENGLISH_CODES, the last revision before f3b8d2c6a917
# merges every trial flavour into one English `trainee` and slugs the rest.
#
# One person, five qualifying days, and the thing that makes her worth
# seeding: the days are stamped across TWO trial flavours, because a foreman
# corrected her sub-type mid-week. The 5-day trial belongs to the person
# (owner decision B2), so after the merge those five days must still count as
# five — a migration that only moved one flavour would silently reset her
# counter on day four.
#
# She also wears her post's own permission bundle (`post_{id}` of the post
# «Стажер паяльщик»), holds an OPEN promotion question, and has one day paid
# under the old stamp — the three other tables the merge has to move through
# in the same transaction. And beside her, a control row that must NOT move:
# a senior solderer's day stamped high-rate, because «nothing repriced» is
# only a claim until a high stamp has actually crossed the migration intact.
#
# Two more shapes, both about what the migration must NOT do:
#
#   * the merge TARGET itself, pinned at the low rate. `is_high_rate` is a
#     switch the director owns from «Довідник посад», and the merge pours the
#     flavours' low-rate history into this row — so the migration may set its
#     trial flag and must leave its rate exactly as found.
#   * a trial answered before the merge, whose answer is a Cyrillic code in
#     `trainee_promotions.chosen_spec`. That column is a stamp like the other
#     five, and the dossier reads it back years after the question closed.
# --------------------------------------------------------------------------
TRAINEE_ACROSS_FLAVOURS = """
-- Written out rather than assumed: the check after the upgrade is about this
-- exact value, and it has to pass because the migration left the row alone —
-- not because the migration wrote the same answer over it.
INSERT INTO specializations (code, is_retired, is_high_rate, is_trainee)
VALUES ('trainee', false, false, true)
ON CONFLICT (code) DO UPDATE SET is_high_rate = false, is_trainee = true;

INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, specialization)
SELECT 9014, 'Стажистка Наскрізна', 'D014', 'post_' || s.id, false, 'Стажер паяльщик'
FROM specializations s WHERE s.code = 'Стажер паяльщик';

INSERT INTO shifts (id, date, foreman_id, status, submitted_at) VALUES
    (9121, DATE '2026-04-01', 9001, 'closed', TIMESTAMPTZ '2026-04-01 17:05+03'),
    (9122, DATE '2026-04-02', 9001, 'closed', TIMESTAMPTZ '2026-04-02 17:05+03'),
    (9123, DATE '2026-04-03', 9001, 'closed', TIMESTAMPTZ '2026-04-03 17:05+03'),
    (9124, DATE '2026-04-04', 9001, 'closed', TIMESTAMPTZ '2026-04-04 17:05+03'),
    (9125, DATE '2026-04-05', 9001, 'closed', TIMESTAMPTZ '2026-04-05 17:05+03');

-- Explicit marked_at: these rows are inserted ABOVE e4a9c7b2f651, where the
-- column already carries a live now() default — and a check below rightly
-- treats any post-deploy stamp as the backfill having lied about time.
INSERT INTO attendances (id, shift_id, worker_id, is_present, hours, minutes, spec_code, marked_at) VALUES
    (9221, 9121, 9014, true, 8, 0, 'Стажер паяльщик', TIMESTAMPTZ '2026-04-01 09:10+03'),
    (9222, 9122, 9014, true, 8, 0, 'Стажер паяльщик', TIMESTAMPTZ '2026-04-02 09:10+03'),
    (9223, 9123, 9014, true, 8, 0, 'Стажер зварник',  TIMESTAMPTZ '2026-04-03 09:10+03'),
    (9224, 9124, 9014, true, 8, 0, 'Стажер зварник',  TIMESTAMPTZ '2026-04-04 09:10+03'),
    (9225, 9125, 9014, true, 8, 0, 'Стажер зварник',  TIMESTAMPTZ '2026-04-05 09:10+03'),
    (9226, 9121, 9013, true, 8, 0, 'senior_solderer', TIMESTAMPTZ '2026-04-01 09:10+03');

INSERT INTO payouts (id, worker_id, worker_name, rate_high, rate_low, total_amount) VALUES
    (9451, 9014, 'Стажистка Наскрізна', 200, 165, 1320);
INSERT INTO paid_days (id, payout_id, worker_id, work_date, hours, spec_code, amount) VALUES
    (9461, 9451, 9014, DATE '2026-04-01', 8, 'Стажер паяльщик', 1320);

INSERT INTO trainee_promotions (worker_id, worker_name, spec_code, qualifying_days, ended_on) VALUES
    (9014, 'Стажистка Наскрізна', 'Стажер паяльщик', 5, DATE '2026-04-05');

-- A trial that ended and was answered «мотальник» before the merge. He has no
-- attendance at all: his five days predate `attendances.spec_code`, which is
-- what most of the plant's finished trials look like. Both his stamps are
-- Cyrillic and each takes a different road through the migration — spec_code
-- «Стажер зварник» merges into 'trainee', chosen_spec «мотальник» is
-- transliterated with its dictionary row.
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, specialization) VALUES
    (9015, 'Мотальник Випущений', 'D015', 'worker', false, 'мотальник');

INSERT INTO trainee_promotions
    (worker_id, worker_name, spec_code, qualifying_days, ended_on,
     resolved_at, resolved_by_name, chosen_spec) VALUES
    (9015, 'Мотальник Випущений', 'Стажер зварник', 5, DATE '2026-03-20',
     TIMESTAMPTZ '2026-03-21 10:00+02', 'Бригадир Дубль', 'мотальник');
"""


def pricing_census(conn: psycopg.Connection) -> tuple[int, int, int]:
    """The three numbers f3b8d2c6a917 swears it does not move.

    How many attendance stamps price HIGH (their code's dictionary row says
    is_high_rate — a stamp with no row prices LOW, which the LEFT-less JOIN
    encodes), how many carry a stamp at all, and how many distinct qualifying
    days worker 9014 has as a trainee. Taken once before the migration and
    once after: equal or the migration repriced somebody's history.
    """
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    # Since c5e8a2f4d716 («Щ») the flag is the post's rate: HIGH is «Висока».
    flag = one(
        "SELECT count(*) FROM information_schema.columns WHERE "
        "table_name = 'specializations' AND column_name = 'is_high_rate'"
    )
    high = one(
        "SELECT count(*) FROM attendances a "
        "JOIN specializations s ON s.code = a.spec_code WHERE s.is_high_rate"
        if flag
        else "SELECT count(*) FROM attendances a "
        "JOIN specializations s ON s.code = a.spec_code "
        "JOIN pay_rates r ON r.id = s.pay_rate_id WHERE r.label_uk = 'Висока'"
    )
    stamped = one("SELECT count(*) FROM attendances WHERE spec_code IS NOT NULL")
    qualifying = one(
        "SELECT count(DISTINCT sh.date) FROM attendances a "
        "JOIN shifts sh ON sh.id = a.shift_id "
        "JOIN specializations sp ON sp.code = a.spec_code "
        "WHERE a.worker_id = 9014 AND a.is_present IS TRUE AND sp.is_trainee "
        "AND (a.hours * 60 + COALESCE(a.minutes, 0)) >= 60"
    )
    return high, stamped, qualifying


# Filled by main() at BEFORE_ENGLISH_CODES, read by verify() at head.
PRICING_BEFORE: tuple[int, int, int] | None = None


# --------------------------------------------------------------------------
# Applied at BEFORE_INTERNSHIP_DATES — after the merge, before a6e3d9c2b571
# adds the internship dates. Three lives for the backfill to read:
#
# - 9014 already exists from the block above and is the OPEN case: she wears
#   `trainee` tonight with an unanswered promotion, so her start must be her
#   first qualifying day and her end must stay NULL — the open question is
#   part of the CURRENT internship and must not push the start past itself.
# - 9520 is the CLOSED case, twice over: two finished internships, and only
#   the second one may end up on the card. Her start must be the first
#   qualifying day AFTER the first trial's end — the same boundary the
#   nightly counter draws — and her end the Kyiv day the last answer landed.
# - 9521 is the case the plant mostly is: no trainee history at all, and a
#   backfill honest about evidence leaves every one of her dates NULL.
#
# The ten attendance stamps here are counted by INTERNSHIP_STAMPED_ROWS: they
# enter AFTER the pricing census was taken and cross only Migration B, so the
# census check at head adds exactly that many to «stamped» and nothing else.
# --------------------------------------------------------------------------
INTERNSHIP_HISTORY = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, specialization) VALUES
    (9520, 'Випускниця Історична', 'D520', 'worker', false, 'solderer'),
    (9521, 'Ветеранка Безстажу',   'D521', 'worker', false, 'motalnyk');

-- Foreman 9013, not 9001: uq_shifts_foreman_date is one shift per foreman per
-- date, and 9001 already runs shifts on some of these dates in earlier blocks.
INSERT INTO shifts (id, date, foreman_id, status, submitted_at) VALUES
    (9131, DATE '2026-02-01', 9013, 'closed', TIMESTAMPTZ '2026-02-01 17:05+02'),
    (9132, DATE '2026-02-02', 9013, 'closed', TIMESTAMPTZ '2026-02-02 17:05+02'),
    (9133, DATE '2026-02-03', 9013, 'closed', TIMESTAMPTZ '2026-02-03 17:05+02'),
    (9134, DATE '2026-02-04', 9013, 'closed', TIMESTAMPTZ '2026-02-04 17:05+02'),
    (9135, DATE '2026-02-05', 9013, 'closed', TIMESTAMPTZ '2026-02-05 17:05+02'),
    (9136, DATE '2026-03-05', 9013, 'closed', TIMESTAMPTZ '2026-03-05 17:05+02'),
    (9137, DATE '2026-03-06', 9013, 'closed', TIMESTAMPTZ '2026-03-06 17:05+02'),
    (9138, DATE '2026-03-08', 9013, 'closed', TIMESTAMPTZ '2026-03-08 17:05+02'),
    (9139, DATE '2026-03-09', 9013, 'closed', TIMESTAMPTZ '2026-03-09 17:05+02'),
    (9140, DATE '2026-03-10', 9013, 'closed', TIMESTAMPTZ '2026-03-10 17:05+02');

INSERT INTO attendances (id, shift_id, worker_id, is_present, hours, minutes, spec_code, marked_at) VALUES
    (9231, 9131, 9520, true, 8, 0, 'trainee', TIMESTAMPTZ '2026-02-01 09:10+02'),
    (9232, 9132, 9520, true, 8, 0, 'trainee', TIMESTAMPTZ '2026-02-02 09:10+02'),
    (9233, 9133, 9520, true, 8, 0, 'trainee', TIMESTAMPTZ '2026-02-03 09:10+02'),
    (9234, 9134, 9520, true, 8, 0, 'trainee', TIMESTAMPTZ '2026-02-04 09:10+02'),
    (9235, 9135, 9520, true, 8, 0, 'trainee', TIMESTAMPTZ '2026-02-05 09:10+02'),
    (9236, 9136, 9520, true, 8, 0, 'trainee', TIMESTAMPTZ '2026-03-05 09:10+02'),
    (9237, 9137, 9520, true, 8, 0, 'trainee', TIMESTAMPTZ '2026-03-06 09:10+02'),
    (9238, 9138, 9520, true, 8, 0, 'trainee', TIMESTAMPTZ '2026-03-08 09:10+02'),
    (9239, 9139, 9520, true, 8, 0, 'trainee', TIMESTAMPTZ '2026-03-09 09:10+02'),
    (9240, 9140, 9520, true, 8, 0, 'trainee', TIMESTAMPTZ '2026-03-10 09:10+02');

INSERT INTO trainee_promotions
    (worker_id, worker_name, spec_code, qualifying_days, ended_on,
     resolved_at, resolved_by_name, chosen_spec) VALUES
    (9520, 'Випускниця Історична', 'trainee', 5, DATE '2026-02-05',
     TIMESTAMPTZ '2026-02-06 10:00+02', 'Бригадир Зразковий', 'welder'),
    (9520, 'Випускниця Історична', 'trainee', 5, DATE '2026-03-10',
     TIMESTAMPTZ '2026-03-12 09:00+02', 'Бригадир Зразковий', 'solderer');
"""

# How many stamped attendance rows INTERNSHIP_HISTORY adds after the census.
INTERNSHIP_STAMPED_ROWS = 10


# --------------------------------------------------------------------------
# Applied at BEFORE_FIRST_PASSWORD_WINDOW, for d1a8c5f2b703's grace backfill.
# Four rows, and exactly one of them may come out with a window open:
#
# - 9560 is the case the grace exists for: a manager promoted yesterday
#   afternoon who has not typed a password yet. NULL here would lock her out of
#   a door nobody told her about.
# - 9561 is an ordinary worker with no password either — because a worker never
#   has one. A window on her row would mean nothing, since her bundle has no
#   password login to open.
# - 9562 has left. `identify_contact` already answers an archived row exactly
#   as it answers a stranger, so a window here is a door on a bolted wall.
# - 9563 is the plant's normal management row: she has a password, so there is
#   no first password left to set.
#
# 'hr' is used rather than a bundle invented here: it is long_session in
# BUILTIN_ROLES and f2a6c9b4d817 has already written the roles rows by this
# point, so the join has something true to join to.
# --------------------------------------------------------------------------
PASSWORDLESS_MANAGERS = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, specialization,
                     password_hash, pin_code, archived_at) VALUES
    (9560, 'Кадровичка Щойно Підвищена', 'D560', 'hr',     false, 'solderer', NULL, NULL, NULL),
    (9561, 'Паяльщиця Без Пароля',       'D561', 'worker', false, 'solderer', NULL, NULL, NULL),
    (9562, 'Кадровичка Звільнена',       'D562', 'hr',     false, 'solderer', NULL, NULL,
     TIMESTAMPTZ '2026-06-01 10:00+03'),
    (9563, 'Кадровичка При Паролі',      'D563', 'hr',     false, 'solderer',
     '$2b$12$notarealhashbutthecolumnonlyneedsastring', NULL, NULL);
"""


# --------------------------------------------------------------------------
# Battery weights as they were actually typed. `weight` was free text with no
# pattern anywhere, and on 04.09.2026 the plant's stickers were found reading
# «Вага: 1,95 кг кг» -- the renderer appends the unit and two cards carried it
# inside the number as well.
#
# b9e2f4a71c53 takes each value apart. Every shape below is one somebody could
# plausibly have typed, and the last three are the ones that cannot be read at
# all: the migration must clear those and say which cards they were, not invent
# a number for them.
# --------------------------------------------------------------------------
WEIGHTS_AS_TYPED = """
INSERT INTO battery_configs (id, name, norm, weight, is_active) VALUES
    (9740, 'PRO-ОДИНИЦЯ-ВСЕРЕДИНІ', 10, '1,95 кг',  true),
    (9741, 'PRO-ГОЛЕ-ЧИСЛО',        10, '2,40',      true),
    (9742, 'PRO-КРАПКА-БЕЗ-ПРОБІЛУ', 10, '1.32кг',   true),
    (9743, 'PRO-ГРАМИ',             10, '950 г',     true),
    (9744, 'PRO-ЛАТИНКА',           10, '3 KG',      true),
    (9745, 'PRO-ПЕРЕНОС-РЯДКА',     10, '1,5' || chr(10) || 'кг', true),
    (9746, 'PRO-СЛОВАМИ',           10, 'важка',     true),
    (9747, 'PRO-ПОРОЖНЬО',          10, '   ',       true);
"""


# --------------------------------------------------------------------------
# Applied at BEFORE_ORG_CHART: the second man wearing the bundle at the top.
#
# Production has exactly this row and only this one. The shift supervisor's
# stored post string has always been `shift_supervisor`, and his bundle has
# been `super_admin` since e5b2c8a41f36 folded «Директор» into «Керівник» —
# so the org chart has said «one boss, no supervisors» ever since. Moving him
# onto the named bundle for the shift is the only thing b6e4d9a2c751 does that
# changes what a live person may do, and it is the only thing in it that
# cannot be undone by ticking a box afterwards.
#
# He carries a hand-made deviation in each overlay array: one right the plant
# granted him personally, one it took away from him. Both are deviations from
# a bundle he stops wearing, so both must be gone afterwards — a repoint that
# left them standing would hand the payroll export back to somebody it was
# deliberately taken from, on deploy day, silently. token_version 3 is a
# knowable number for the same reason: it has to read 4 on the other side,
# because a rights change that does not end the person's sessions is a rights
# change his browser has not heard about.
#
# Three of the four controls need no fixture of their own and are checked where
# they already sit. Worker 9006 carries this same job title on «Працівник»,
# because a human put him there — the `system_role = 'super_admin'` arm of the
# predicate is the whole of what leaves him alone. Workers 9011 (the top
# bundle) and 9010 («Бригадир» since e5b2c8a41f36 demoted him off the retired
# one) carry no post string at all, so the `specialization` arm is what leaves
# them alone, and it leaves them alone on a NULL rather than on a different
# word. The fourth control is the director himself, who did not exist in this
# fixture at all until the row below.
# --------------------------------------------------------------------------
SECOND_MAN_ON_THE_TOP_BUNDLE = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, specialization,
                     password_hash, granted_permissions, revoked_permissions, token_version)
VALUES (9016, 'Керівник Зміни Другий', 'D016', 'super_admin', false, 'shift_supervisor',
        '$2b$12$notarealhashbutthecolumnonlyneedsastring',
        ARRAY['delete_action_logs'], ARRAY['export_salary'], 3);
"""


# --------------------------------------------------------------------------
# Applied at BEFORE_ORG_CHART beside him: the director himself, the man the
# predicate must NOT move.
#
# Measured on the plant on 05.09.2026: exactly two people carry either of the
# two job titles, both of them wear `super_admin`, and those two are the only
# wearers of that bundle anywhere. So the arm that tells the two apart is the
# post string and nothing else — and until this row there was nobody in the
# fixture on whom that arm could fail. 9011 wears the top bundle with no post
# at all, which is rejected for the wrong reason (a NULL, not a different
# word), and would go on passing if the predicate read `specialization IS
# DISTINCT FROM 'director'` or dropped the post arm altogether.
#
# He also keeps the post «Директор» alive across the rollback in the middle of
# this script, which is what lets the second pass exercise the branch that
# finds a post already owning its own bundle. `token_version` is 5 rather than
# the column default so the checks can say he was not touched AT ALL, instead
# of saying he happens to look the way he started.
# --------------------------------------------------------------------------
THE_DIRECTOR_HIMSELF = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, specialization,
                     password_hash, token_version)
VALUES (9017, 'Директор Заводу Другий', 'D017', 'super_admin', false, 'director',
        '$2b$12$notarealhashbutthecolumnonlyneedsastring', 5);
"""


# --------------------------------------------------------------------------
# Applied BETWEEN the two passes over head: the post «Керівник зміни» in the
# dictionary already, typed in by a director and then retired.
#
# It goes in there rather than with the rest of the fixture so that the first
# pass can prove the harder thing — that a refused deploy creates NO post at
# all — and the second can still prove what happens to one that was already
# there. Both matter and neither is the other. The story is the plain one: the
# refusal says in so many words that the post was not created and sends the
# director to «Системні ролі», and a director told the deploy did not add the
# post adds it himself from «Довідник посад», then thinks better of it and
# retires it rather than deleting a row people might already hold.
#
# Two of b6e4d9a2c751's guarded branches exist for exactly that row and
# neither of them runs against a clean database: the INSERT falls through
# ON CONFLICT (code), and the un-retire UPDATE is the repair b4e9a1f2c703
# already had to write once — a post that exists and refuses every assignment
# is indistinguishable from success in a deploy log.
#
# `default_role_code` is 'worker' because that is what the screen gives a new
# post: the column is NOT NULL under a RESTRICT foreign key, so the row cannot
# have been typed in pointing at nothing. It is also what makes the clone step
# run afterwards, and what would otherwise have gone wrong quietly — a post
# left on «Працівник» demotes its holder to rank 0 at the first ordinary save
# of his dossier.
#
# The label is deliberately the same word the migration would have written. A
# different one would exercise the identical ON CONFLICT branch and would then
# have to be asserted in place of the name every screen shows, which is the
# more useful of the two things to pin. `display_order` carries the tell
# instead: the migration writes 0 for a row it inserts, so a 7 on the other
# side is the proof that the director's row was kept rather than rewritten.
# --------------------------------------------------------------------------
POST_TYPED_IN_AND_RETIRED = """
INSERT INTO specializations (code, label_uk, display_order, is_high_rate, is_retired,
                             default_role_code)
VALUES ('shift_supervisor', 'Керівник зміни', 7, false, true, 'worker');
"""


# --------------------------------------------------------------------------
# Applied at BEFORE_ORG_CHART and taken away again before the real run: a
# bundle somebody else already put under the code the new one wants.
#
# `create_role` takes the code straight from the request body and constrains
# only its charset, so until this deploy any director could type `shift_lead`
# into «Системні ролі» at any rank, with any flags and any rights. This is the
# dangerous version of that row: rank 6, so its wearer edits everybody in the
# building, and no `long_session`, so its wearer cannot sign in or bind
# Telegram at all. b6e4d9a2c751 clones a post's rights OUT of this row and
# seats a live person ON it, so a migration that merely counted the row and
# carried on would have handed the shift supervisor the director's keys and
# then locked him out of the system holding them.
#
# It cannot share a run with the rest of the fixture, which is why this script
# migrates to head twice. The refusal is all-or-nothing by design — it skips
# the post «Керівник зміни» AND the chair move — so a database that contains
# this row cannot also demonstrate the deploy the plant is going to get, and a
# database that demonstrates the deploy never reaches the refusal at all. The
# first pass proves the refusal, the row is then cleared exactly the way the
# migration's own log tells a director to clear it, and the second pass proves
# the deploy.
# --------------------------------------------------------------------------
STRANGER_UNDER_THE_NEW_CODE = """
INSERT INTO roles (code, label_uk, rank, display_order, is_builtin, is_management,
                   long_session, is_post_base)
VALUES ('shift_lead', 'Нічна зміна', 6, 45, false, true, false, false);
INSERT INTO role_permissions (role_code, permission_code) VALUES
    ('shift_lead', 'manage_system'),
    ('shift_lead', 'view_all_logs');
"""


# --------------------------------------------------------------------------
# And what the director does after reading the refusal. The log offers him two
# repairs, rename or delete; deleting is the shorter one and reaches the same
# place, and fk_role_permissions_role_code is CASCADE, so the two rights go
# with the row.
# --------------------------------------------------------------------------
STRANGER_CLEARED_BY_HAND = """
DELETE FROM roles WHERE code = 'shift_lead';
"""


# --------------------------------------------------------------------------
# Applied at BEFORE_BATTERY_CONSTRUCTOR: nine battery cards, named the nine
# ways a free-text field labelled «Назва» actually gets filled in.
#
# e8b3d5f2a7c4 derives five columns out of that string and then constrains
# them, so every row here asks the same question in a different spelling: what
# happens to a name the migration cannot take apart. The promised answer is
# «nothing at all» — the name is what every work log, print row and bill of
# material joins on, and a repair that tidied one would silently detach a card
# from its own output. Only the five new columns may be written.
#
#   9750  the house spelling, and what all twelve live cards look like;
#   9751  two digits in S and a revision that is not «01» — a grammar written
#         for `6S3P-…-01` alone would refuse the plant's own second card;
#   9752  by the scheme, naming a cell nobody has entered. This is the capture
#         path: the code lands in `battery_cells` retired and without a
#         manufacturer, and the card keeps a structured article instead of
#         being left with five NULLs forever;
#   9753  the same name in lower case. Not the scheme, and deliberately not
#         repairable either: upper-casing it would be writing `name`;
#   9754  what this file's own older battery fixtures are called;
#   9755  somebody else's prefix, which is what a card copied in from another
#         plant's paperwork looks like;
#   9756  a zero group, which is not a battery;
#   9757  a leading zero. The plan expected this one to parse and then fail the
#         round trip; against the frozen regex it matches nothing at all,
#         because `[1-9][0-9]?` refuses the `0` before the round trip is ever
#         computed. The row is kept for the outcome rather than the route —
#         five NULLs and an untouched name are what a director cares about,
#         and the two arms are indistinguishable from the card's side;
#   9758  the prismatic band, and the row the FIRST grammar would have thrown
#         out: its form factor is «SHP320», six characters of letters and
#         digits, where the rule said four or five digits until 05.09.2026.
#         Its cell «35AH» is unknown too, so it proves the widening and the
#         capture path in one row — under the old shape neither would have
#         happened and three of the plant's own cards would have stayed
#         unparsed for good.
#
# `norm` is named in every INSERT because it is NOT NULL with no server default
# (A3: this migration deliberately does not add one), so a raw INSERT that
# leaves it out fails on the column rather than on anything being tested.
#
# The two specification lines are the other half. One names a card by the exact
# article it will be linked to; the other names a card that does not exist and
# must come out the far side unlinked, undeleted and named on the deploy log.
# Both point at the same material on purpose: afterwards one row is
# (9750, 9605) and the other (NULL, 9605), which is what proves
# uq_battery_specs_battery_material does not collapse an orphan onto a card.
# --------------------------------------------------------------------------
ARTICLES_AS_TYPED = """
INSERT INTO battery_configs (id, name, norm, is_active) VALUES
    (9750, 'PRO-6S3P-21700-EVE50E-01',  1, true),
    (9751, 'PRO-12S2P-21700-50S-02',    1, true),
    (9752, 'PRO-6S3P-21700-P42A-01',    1, true),
    (9753, 'pro-6s3p-21700-eve50e-01',  1, true),
    (9754, 'PRO-6S3P',                  1, true),
    (9755, 'EPS-3S2P-18650-50S-01',     1, true),
    (9756, 'PRO-0S3P-21700-50S-01',     1, true),
    (9757, 'PRO-06S3P-21700-50S-01',    1, true),
    (9758, 'PRO-6S1P-SHP320-35AH-01',   1, true);

INSERT INTO battery_specs (id, battery_name, material_id, quantity_per_unit) VALUES
    (9810, 'PRO-6S3P-21700-EVE50E-01', 9605, 2),
    (9811, 'PRO-ЗНИКЛА-КАРТКА',        9605, 1);
"""

# The nine names exactly as they were typed above, so that «the migration never
# writes `name`» is one equality instead of nine — and so the same equality can
# be asked again after the rollback, where it is the whole of what the
# downgrade promises about these rows.
ARTICLE_NAMES = {
    9750: "PRO-6S3P-21700-EVE50E-01",
    9751: "PRO-12S2P-21700-50S-02",
    9752: "PRO-6S3P-21700-P42A-01",
    9753: "pro-6s3p-21700-eve50e-01",
    9754: "PRO-6S3P",
    9755: "EPS-3S2P-18650-50S-01",
    9756: "PRO-0S3P-21700-50S-01",
    9757: "PRO-06S3P-21700-50S-01",
    9758: "PRO-6S1P-SHP320-35AH-01",
}


# --------------------------------------------------------------------------
# Also applied at BEFORE_BATTERY_CONSTRUCTOR, for e3a9f6c1b724: five people
# whose rights are not their bundle's. That migration splits `print_for_others`
# off `view_all_logs`, and it is the first split to meet the per-person arrays
# b8e2d4a7c951 added, so «a split takes nothing away» has to hold per person
# too (review of N4, 11.09.2026). Seeded here because this is the last stop
# the script makes between those two migrations.
#
#   9570  a line worker personally handed `view_all_logs`: printed for others
#         yesterday on his bundle's print_labels, so he is granted the new
#         right personally;
#   9571  a foreman whose `view_all_logs` was personally revoked: printed for
#         nobody, and the new row on «Бригадир» must not change that, so the
#         new right is revoked beside it;
#   9572  a wearer of the director's own `stock_keeper` (view_all_logs, no
#         print_labels) personally handed print_labels — the other half of the
#         pair as the personal one, granted like 9570;
#   9573  a senior with a revocation of `view_all_logs` his bundle never held.
#         It took nothing away, so it is not carried: carrying it would take
#         the N4 repair away from exactly the man it was made for;
#   9574  a worker handed `view_all_logs` with print_labels revoked. He printed
#         nothing at all, so he is handed nothing.
#
# can_mark_self is spelt out because two checks count line workers and HR who
# may mark themselves, and neither is about these rows.
# --------------------------------------------------------------------------
OVERLAYS_BEFORE_THE_SPLIT = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, can_mark_self,
                     granted_permissions, revoked_permissions) VALUES
    (9570, 'Друкар Із Власним Правом',  'D570', 'worker',       false, false,
     ARRAY['view_all_logs'], ARRAY[]::varchar[]),
    (9571, 'Бригадир Без Журналів',     'D571', 'sub_admin',    false, false,
     ARRAY[]::varchar[], ARRAY['view_all_logs']),
    (9572, 'Комірник Із Друком',        'D572', 'stock_keeper', false, false,
     ARRAY['print_labels'], ARRAY[]::varchar[]),
    (9573, 'Старший Із Давнім Зняттям', 'D573', 'senior',       false, false,
     ARRAY[]::varchar[], ARRAY['view_all_logs']),
    (9574, 'Робітник Без Друку',        'D574', 'worker',       false, false,
     ARRAY['view_all_logs'], ARRAY['print_labels']);
"""


# --------------------------------------------------------------------------
# Applied at head, for c4d7e9a2f318. The three owners a media row can name, one
# of each, created here rather than borrowed from the fixtures above: the
# CASCADE proof deletes its battery card, and the nine cards at 9750-9758 are
# the subject of an equality this file asks twice -- once at head and once after
# the rollback -- so deleting one of those would quietly move a check that is
# about something else. The name below does not follow the article scheme on
# purpose: all five parts stay NULL, which `ck_battery_configs_parts_together`
# allows and which is exactly what a hand-named card looks like.
# --------------------------------------------------------------------------
CATALOG_MEDIA_OWNERS = """
INSERT INTO battery_configs (id, name, norm, is_active) VALUES
    (9770, 'PRO-КАРТКА-З-ФОТО', 1, true);

INSERT INTO battery_cells (id, code, form_factor, is_active) VALUES
    (9771, 'MED50E', '21700', true);

INSERT INTO materials (id, name, unit, current_stock) VALUES
    (9772, 'Тримач для 3D-моделі', 'шт', 6);
"""

# The column list every media insert shares, written out once. All six NOT NULL
# columns have to be in it -- only `content_encoding` carries a server default --
# because a shorter INSERT would fail on a missing column rather than on the
# constraint the statement was written to provoke, and `refused()` cannot tell
# those two apart: both are the database throwing the write out.
MEDIA_INSERT = (
    "INSERT INTO catalog_media (battery_id, cell_id, material_id, kind, content, "
    "content_type, content_encoding, byte_size, sha256, uploaded_by_name) VALUES "
)

# Four real digests, so the four rows differ from one another the way four
# uploads would. What `ck_catalog_media_sha256` checks is the SHAPE -- 64
# lower-case hex characters -- and these are `sha256(b"photo")` and its three
# siblings rather than a run of 'a's, so nobody reading this later has to wonder
# whether the constraint would accept anything at all.
MEDIA_SHA_PHOTO = "55c64d0fcd6f9d5f7c828093857e3fdfda68478bb4e9bd24d481ef391c7804e8"
MEDIA_SHA_MODEL = "9372c470eeadd5ecd9c3c74c2b3cb633f8e2f2fad799250a0f70d652b6b825e4"
MEDIA_SHA_CELL = "39d02b42938b2b75d027ebeb25c9d1fd0b71b6e0453e217a2e85cedc7e4637b4"
MEDIA_SHA_MATERIAL = "40b30b4e8f0d137056ac497e859ea198c1a00db4267d1ade9c458d04024e2981"


# One card at head, for the three bench facts d5c9b3e7a142 added. A card and
# not a fixture set: every rule below is a per-row CHECK, so one row is the
# whole of what they can be tested against.
BENCH_FACT_CARD = """
INSERT INTO battery_configs (id, name, norm, is_active) VALUES
    (9780, 'PRO-КАРТКА-З-ПРОВОДОМ', 1, true);
"""


# --------------------------------------------------------------------------
# Applied at BEFORE_PRODUCTION_FLOOR, for a3f7d1c5e982: a shop floor somebody
# started in psql from the plan before the deploy. Each shape is one the
# migration's repair half has to answer, and each on its own would turn an ADD
# CONSTRAINT into a backend that does not start:
#
#   * a settings table with no primary key and two rows under id 1, the first
#     pointing at a battery card that does not exist -- the repeat has to be
#     renumbered and dropped before the singleton CHECK, and the battery
#     emptied before the foreign key;
#   * a workplaces table whose `id` is a bare integer (no key, no default), so
#     the bindings and scans cannot reference it until it gets both;
#   * a table code typed in Ukrainian («стіл_1»), which the slug CHECK refuses
#     and which must be transliterated, not deleted: the label is what the
#     person typed, and it stays -- and a label longer than the 80 the column
#     allows, which is cut only with the whole text in the log;
#   * two codes that differ only by case (`t1_2`, `T1_2`). Folding the second
#     collides with the first, so the repair has to de-duplicate as well as
#     fold -- and the code that was already legal is the one that stays put;
#   * five packs numbered by hand with five or six digits and no sequence at
#     all, which pass the Luhn check once zero-padded. Their serials are
#     widened, not renumbered (they are written on packs), and the sequence the
#     migration creates must start past the highest of them, or the first pack
#     the station mints lands on a hand-made one. One of them names an order
#     and a person that do not exist, and both links are emptied;
#   * a sixth pack, `100017`, which pads to a serial whose check digit is
#     wrong: every station would refuse it, so it is re-minted, not kept;
#   * two of the five name no battery card -- one a card that does not exist,
#     one none at all. That is refused, not repaired, so [21/95] reaches the floor
#     twice: the refusal, then the deploy once a person has pointed both packs
#     at their card (PACKS_GIVEN_THEIR_CARD).
#
# And the two post bundles the rights seed has to tell apart: `post_9001` holds
# the control panel and is worn, so it runs the floor; `post_9002` is a clone
# of «Старший», a line worker with a login, so it does not.
# --------------------------------------------------------------------------
PRODUCTION_BY_HAND = """
INSERT INTO battery_configs (id, name, norm, is_active) VALUES
    (9790, 'PRO-ПЕРЕД-СКАНАМИ', 1, true);

CREATE TABLE production_settings (
    id INTEGER,
    current_battery_id INTEGER
);
INSERT INTO production_settings (id, current_battery_id) VALUES
    (1, 9799),
    (1, 9790);

CREATE TABLE workplaces (
    id INTEGER,
    code TEXT,
    label_uk TEXT
);
INSERT INTO workplaces (id, code, label_uk) VALUES
    (9791, 'стіл_1', 'Стіл 1'),
    (9792, 't1_2', repeat('Тестування 1 ', 8)),
    (9793, 'T1_2', 'Тестування 2');

CREATE TABLE battery_units (
    id SERIAL PRIMARY KEY,
    serial TEXT,
    battery_id INTEGER,
    order_id INTEGER,
    created_by_id INTEGER
);
INSERT INTO battery_units (id, serial, battery_id, order_id, created_by_id) VALUES
    (9794, '100016', 9790, NULL, NULL),
    (9795, '100024', 9790, 987654, 987655),
    (9796, '100032', 9790, NULL, NULL),
    (9798, '100017', 9790, NULL, NULL),
    (9788, '100008', 9786, NULL, NULL),
    (9789, '99994', NULL, NULL, NULL);

INSERT INTO roles (code, label_uk, rank, display_order, is_builtin, is_management,
                   long_session, is_post_base)
VALUES
    ('post_9001', 'Начальник дільниці', 3, 900, false, true, true, true),
    ('post_9002', 'Старший пакувальник', 1, 901, false, false, true, true);
INSERT INTO role_permissions (role_code, permission_code) VALUES
    ('post_9001', 'access_control_panel'),
    ('post_9001', 'view_all_logs'),
    ('post_9001', 'view_warehouse');
INSERT INTO role_permissions (role_code, permission_code)
SELECT 'post_9002', permission_code FROM role_permissions WHERE role_code = 'senior';
-- Every post base bundle is `post_{id}` of its own dictionary row, and every
-- post defaults to it: the rows go in after the bundles, under the RESTRICT FK.
INSERT INTO specializations (id, code, label_uk, is_high_rate, is_retired, display_order,
                             default_role_code)
VALUES
    (9001, 'section_chief', 'Начальник дільниці', false, false, 96, 'post_9001'),
    (9002, 'senior_packer', 'Старший пакувальник', false, false, 97, 'post_9002');

INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, specialization) VALUES
    (9797, 'Начальник Дільниці', 'D797', 'post_9001', false, 'section_chief');
"""

# What the refusal over PRODUCTION_BY_HAND asks a person to do: point each pack
# with no card at the card it is.
PACKS_GIVEN_THEIR_CARD = """
UPDATE battery_units SET battery_id = 9790 WHERE id IN (9788, 9789);
"""


# --------------------------------------------------------------------------
# Applied at a3f7d1c5e982, just below c6e2a8d4f175: an instructions table
# somebody started by hand from the plan -- no key, TEXT everywhere, no
# `is_published` -- and four rows in it. One is filed under a post properly and
# must come through untouched. One is the plan's own case: a blank title and
# neither a post nor a card, which no repair can give an owner, so it is
# deleted with its words written into the action journal first. One sits on a
# card with no title and a kind nobody ever defined, and is repaired: named
# after its first line, filed as «process». One names a card that does not
# exist and keeps its post.
# --------------------------------------------------------------------------
INSTRUCTIONS_BY_HAND = """
CREATE TABLE instructions (
    id INTEGER,
    title TEXT,
    body_md TEXT,
    spec_code TEXT,
    battery_id INTEGER,
    kind TEXT
);
INSERT INTO instructions (id, title, body_md, spec_code, battery_id, kind) VALUES
    (9781, 'Зварювання стрічки', 'Крок 1: зачистити контакт.', 'section_chief', NULL, 'process'),
    (9782, '   ', E'Перевірка ізоляції\\nперед пайкою', NULL, NULL, NULL),
    (9783, '', E'## Каска на ділянці\\nобов''язково', NULL, 9790, 'безпека'),
    (9784, 'Батарея, якої немає', '', 'section_chief', 98765, 'quality');
"""


# --------------------------------------------------------------------------
# Applied at c6e2a8d4f175, just below e7b3c9d5a216: the table PIN's two columns
# added by hand from the plan -- TEXT and a naive TIMESTAMP rather than the
# types the migration wants -- and four people in them. One has a hash and no
# date, and keeps the hash with the deploy's date. One has a date and no hash,
# and loses the date. One has the digits themselves typed into the hash column,
# which never worked and must not stay: cleared, and named in the log by id,
# never by value. One is done properly and must come through untouched.
# --------------------------------------------------------------------------
PIN_HASH_BY_HAND = "$2b$12$l7FTg7GwFIMsLU3ju7I0I.p/J5wg/RRzoplqQbv6joiZyAU5wugS2"
PIN_IN_CLEAR_BY_HAND = "5307"
STATION_PIN_BY_HAND = f"""
ALTER TABLE workers ADD COLUMN station_pin_hash TEXT;
ALTER TABLE workers ADD COLUMN station_pin_set_at TIMESTAMP;
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) VALUES
    (9761, 'Пін Без Дати',          'D761', 'worker', false),
    (9762, 'Дата Без Піна',         'D762', 'worker', false),
    (9763, 'Пін Відкритим Текстом', 'D763', 'worker', false),
    (9764, 'Пін Як Слід',           'D764', 'worker', false);
UPDATE workers SET station_pin_hash = '{PIN_HASH_BY_HAND}' WHERE id = 9761;
UPDATE workers SET station_pin_set_at = '2026-09-01 08:00' WHERE id = 9762;
UPDATE workers SET station_pin_hash = '{PIN_IN_CLEAR_BY_HAND}',
                   station_pin_set_at = '2026-09-02 09:00' WHERE id = 9763;
UPDATE workers SET station_pin_hash = '{PIN_HASH_BY_HAND}',
                   station_pin_set_at = '2026-09-03 10:00' WHERE id = 9764;
"""


# --------------------------------------------------------------------------
# Applied at e7b3c9d5a216, just below f2a8c4e6b391: the pause's last day added
# by hand from the plan as TEXT, typed the way a person here writes a date, and
# typed before the first day -- so the adoption has to read «08.09.2026» as a
# date before the repair can see that it precedes 10 September. The export row
# is a singleton, so one row carries the case; the others are in
# tests/test_k_schema.py. verify_skip_range() puts the row back as
# c7a4e18b6f92's own check expects it («no skip is invented»).
# --------------------------------------------------------------------------
EXPORT_PAUSE_BY_HAND = """
ALTER TABLE export_settings ADD COLUMN skip_upload_until TEXT;
UPDATE export_settings SET skip_upload_date = DATE '2026-09-10',
                           skip_upload_until = '08.09.2026' WHERE id = 1;
"""


# --------------------------------------------------------------------------
# Applied at f2a8c4e6b391, just below a4c6e8f1d257: the retention row started
# by hand from the plan. Three of the four columns, one of them TEXT, no CHECK,
# and a second row. Row 1 carries every fault the repair must clamp rather than
# refuse: a shift window of 10 days (under the 30-day floor), an empty journal
# window, a cosmetic window of 5000 days (over the ceiling); the fourth column
# is missing and must arrive with today's 30. The run sets no
# SHIFT_RETENTION_DAYS, so the seed is the code's own 60.
# --------------------------------------------------------------------------
RETENTION_BY_HAND = """
CREATE TABLE retention_settings (
    id INTEGER PRIMARY KEY,
    shift_days INTEGER,
    worker_journal_days TEXT,
    cosmetic_journal_days INTEGER
);
INSERT INTO retention_settings (id, shift_days, worker_journal_days, cosmetic_journal_days) VALUES
    (1, 10, NULL, 5000),
    (2, 90, '90', 30);
"""


# --------------------------------------------------------------------------
# Applied at a4c6e8f1d257, just below b5d7f9a2c368: the two list switches added
# by hand to the settings rows step [9] left behind (9002 and 9003), one as TEXT
# holding Ukrainian. «ні» is a deliberate off and must survive as false; a word
# nobody can read and a NULL are both «nobody said» and become the default,
# true; the other deliberate false stays.
# --------------------------------------------------------------------------
UI_TOGGLES_BY_HAND = """
ALTER TABLE worker_ui_settings ADD COLUMN show_present TEXT;
ALTER TABLE worker_ui_settings ADD COLUMN show_absent BOOLEAN;
UPDATE worker_ui_settings SET show_present = 'ні', show_absent = NULL WHERE worker_id = 9002;
UPDATE worker_ui_settings SET show_present = 'може', show_absent = false WHERE worker_id = 9003;
"""


# --------------------------------------------------------------------------
# Applied at b5d7f9a2c368, just below c7e9b1d3f479: a per-announcement tempo
# added by hand as TEXT, on the slots stage [7] left behind.
#   * 9701 — 150 %, past the ceiling. Clamped to 110 rather than emptied: the
#     direction was somebody's decision and only the distance is the rule's,
#     which is how d7a3f9c2e815 treated the same number on the global knob.
#   * 9702 — a word instead of a number. Emptied, and an empty tempo reads as
#     «як загальний» — the tempo the row was already being read at.
#   * 9703 — 30 %, under the floor. Clamped up to 60.
#   * 9704 — 90 %, inside the range and left exactly as typed.
#   * 9705 — nothing typed at all, and still nothing afterwards.
# --------------------------------------------------------------------------
SLOT_TEMPO_BY_HAND = """
ALTER TABLE announcement_slots ADD COLUMN tempo TEXT;
UPDATE announcement_slots SET tempo = '150'      WHERE id = 9701;
UPDATE announcement_slots SET tempo = 'повільно' WHERE id = 9702;
UPDATE announcement_slots SET tempo = '30'       WHERE id = 9703;
UPDATE announcement_slots SET tempo = '90'       WHERE id = 9704;
"""


# --------------------------------------------------------------------------
# Applied at c7e9b1d3f479, just below d8f1a3c5e580: an archive reason and a
# trial outcome added by hand as TEXT, with the words a person here types.
#   * 9771 — «звільнено», which is what the code 'dismissed' means. Read.
#   * 9772 — a reason on somebody who is NOT archived. Cleared: the other
#     repair, archiving that person, is a decision nobody pressed.
#   * 9773 — «пішов сам», which neither the column nor any screen knows.
#     Cleared, and named in the log.
#   * 9774 — «не пройшов стажування», read as 'internship_failed', with the
#     trial question still open beside it (9781).
#   * 9781 — an open question carrying a result. The result goes: nobody has
#     answered it yet.
#   * 9782 — a trial closed in a post before the column existed, which is the
#     plan's repair: every such row is a promotion.
# The half-closed row the repair reopens cannot be planted here -- the OLD
# constraint is still standing at this revision and would refuse it -- so that
# path is rehearsed in tests/test_k_schema.py and, for real, by the downgrade.
# --------------------------------------------------------------------------
ARCHIVE_REASON_BY_HAND = """
ALTER TABLE workers ADD COLUMN archive_reason TEXT;
ALTER TABLE trainee_promotions ADD COLUMN outcome TEXT;
INSERT INTO workers
    (id, full_name, unique_code, system_role, is_hidden, archived_at, archive_reason) VALUES
    (9771, 'Звільнений Словом',   'D771', 'worker', false,
     TIMESTAMPTZ '2026-08-01 10:00+03', 'звільнено'),
    (9772, 'Причина Без Архіву',  'D772', 'worker', false,
     NULL,                              'dismissed'),
    (9773, 'Причина Незрозуміла', 'D773', 'worker', false,
     TIMESTAMPTZ '2026-08-02 10:00+03', 'пішов сам'),
    (9774, 'Стажер Невдалий',     'D774', 'worker', false,
     TIMESTAMPTZ '2026-08-03 10:00+03', 'не пройшов стажування');
INSERT INTO trainee_promotions
    (id, worker_id, worker_name, spec_code, qualifying_days, ended_on,
     resolved_at, resolved_by_name, chosen_spec, outcome) VALUES
    (9781, 9774, 'Стажер Невдалий', 'trainee', 5, DATE '2026-07-30',
     NULL, NULL, NULL, 'не пройшов'),
    (9782, 9771, 'Звільнений Словом', 'trainee', 5, DATE '2026-07-20',
     TIMESTAMPTZ '2026-08-01 09:00+03', 'Бригадир Зразковий', 'welder', NULL);
"""


# --------------------------------------------------------------------------
# Applied at d8f1a3c5e580, just below e9a2b4d6f691: the notification table
# started by hand, with no key, no foreign key and a comma-separated string
# where an array belongs.
#   * 9771 twice -- the same person saved twice, which a table with no primary
#     key accepts and the service does not. The row saved last stays, and its
#     hand-typed list becomes a real one.
#   * 9773 -- «колись», a mode nothing recognises. Becomes 'all', which is what
#     that account was already getting, and is named in the log.
#   * 9774 -- no mode at all and an empty list. Same answer, same log line.
#   * 999998 -- a preference for a card that is gone, and one for nobody at
#     all. Both deleted before the foreign key can refuse the whole deploy.
# --------------------------------------------------------------------------
NOTIFICATION_PREFS_BY_HAND = """
CREATE TABLE worker_notification_prefs (
    worker_id  INTEGER,
    mode       TEXT,
    muted_kinds TEXT,
    updated_at TIMESTAMPTZ
);
INSERT INTO worker_notification_prefs (worker_id, mode, muted_kinds, updated_at) VALUES
    (9771,   'усі',      NULL,                        TIMESTAMPTZ '2026-09-01 10:00+03'),
    (9771,   'вимкнено', 'draft_reminder, low_stock', TIMESTAMPTZ '2026-09-05 10:00+03'),
    (9773,   'колись',   'backup_ok',                 TIMESTAMPTZ '2026-09-02 10:00+03'),
    (9774,   NULL,       '',                          TIMESTAMPTZ '2026-09-03 10:00+03'),
    (999998, 'off',      'shift_closed',              TIMESTAMPTZ '2026-09-04 10:00+03'),
    (NULL,   'off',      NULL,                        TIMESTAMPTZ '2026-09-04 11:00+03');
"""


# --------------------------------------------------------------------------
# Applied at e9a2b4d6f691, just below f1b3c5e7a802. Rights are data, so what
# this stage plants is the three shapes the seed must leave exactly as found:
#   * post_9001 -- a bundle of the director's own, already carrying the right
#     because he ticked it in «Системні ролі» before the deploy. A migration
#     seeds; it does not tidy up after the person who owns the plant.
#   * 9771 -- one person granted it by hand from the dossier.
#   * 9773 -- and one person refused it by hand.
# The upgrade must touch none of the three, and the downgrade must take the
# code out of all of them: one release back the enum has no such member.
# --------------------------------------------------------------------------
VIEW_AS_OTHER_BY_HAND = """
INSERT INTO role_permissions (role_code, permission_code) VALUES
    ('post_9001', 'view_as_other');
UPDATE workers SET granted_permissions = ARRAY['view_as_other']::varchar[] WHERE id = 9771;
UPDATE workers SET revoked_permissions = ARRAY['view_as_other']::varchar[] WHERE id = 9773;
"""


# --------------------------------------------------------------------------
# Applied at f1b3c5e7a802, just below c7e3a1d9b620.
#
# The stage resets the group leader's post base ITSELF rather than assuming
# what it holds: `main()` reaches head twice before this point, so by the time
# the fixture runs the migration has already raised that row once. Rank 2, both
# flags false and a hand-ticked `export_salary` beside the two rights of
# «Працівник» are what a director could have left there from «Права посади» --
# and every one of them is a promise this file makes: raise, never lower; raise
# a flag, never clear one; add rights, never take one away.
#
# The base is always addressed through `specializations.default_role_code`
# rather than as `post_12`: dev, this harness and the plant carry different
# dictionary ids for the same row, and the migration derives the code the same
# way.
#
# Five people, and four of them exist to be left exactly as found:
#   * 9791 -- the plant's own shape («Шпак Жанна»): the post «Груп лідер» on
#     builtin «Бригадир», with one right granted by hand and one refused by
#     hand. She is the only mover, and both arrays have to survive her move.
#   * 9792 -- the head of HR carrying that same post on the `hr` bundle
#     («Сайкевич Галина»). Her post is relabelled and NOTHING else: no bundle
#     change, no token bump, no notice.
#   * 9793 -- already on the post's own base, moved there from the dossier
#     before the window. He gains the rank and the rights with the row, so his
#     token is bumped, but no second notice is stamped over the first.
#   * 9794 -- a solderer somebody deliberately seated on «Бригадир». A
#     migration about one post does not sweep up a decision about another.
#   * 9796 -- archived on «Бригадир». The archive is not re-organised at 06:30.
# Each carries a `unique_code`, because the two journal rows are found by
# number: `b6e4d9a2c751` signs the same admin_name on this database.
# --------------------------------------------------------------------------
RANKS_BY_HAND = """
UPDATE roles SET rank = 2, is_management = false, long_session = false
 WHERE code = (SELECT default_role_code FROM specializations WHERE code = 'group_leader');
DELETE FROM role_permissions
 WHERE role_code = (SELECT default_role_code FROM specializations WHERE code = 'group_leader');
INSERT INTO role_permissions (role_code, permission_code)
SELECT s.default_role_code, p FROM specializations s,
    unnest(ARRAY['print_labels', 'view_own_logs', 'export_salary']) AS p
 WHERE s.code = 'group_leader';
UPDATE roles SET rank = 2
 WHERE code = (SELECT default_role_code FROM specializations WHERE code = 'assembler');
INSERT INTO workers
    (id, full_name, unique_code, system_role, specialization, is_hidden, token_version,
     granted_permissions, revoked_permissions, archived_at) VALUES
    (9791, 'Груп Лідер Живий', 'L2C-01', 'sub_admin', 'group_leader', false, 7,
     ARRAY['access_control_panel']::varchar[], ARRAY['delete_workers']::varchar[], NULL),
    (9792, 'Кадровик З Посадою', 'L2C-02', 'hr', 'group_leader', false, 3,
     '{}', '{}', NULL),
    (9794, 'Бригадир Вручну', 'L2C-04', 'sub_admin', 'solderer', false, 1,
     '{}', '{}', NULL),
    (9796, 'Груп Лідер В Архіві', 'L2C-06', 'sub_admin', 'group_leader', false, 1,
     '{}', '{}', TIMESTAMPTZ '2026-09-01 10:00+03');
INSERT INTO workers
    (id, full_name, unique_code, system_role, specialization, is_hidden, token_version,
     granted_permissions, revoked_permissions, archived_at)
SELECT 9793, 'Груп Лідер Заздалегідь', 'L2C-03', s.default_role_code, 'group_leader',
       false, 5, '{}', '{}', NULL
  FROM specializations s WHERE s.code = 'group_leader';
"""


# --------------------------------------------------------------------------
# Applied at head, for the downgrade, and the only place the reopen path runs
# against real rows: below d8f1a3c5e580 a closed trial must name a post, and a
# failed one names none. 9784 belongs to somebody who ALREADY has an open
# question (9785), so the way back down has to delete it rather than open a
# second one the partial unique index would refuse; 9781 above, closed as
# failed by verify_archive_reason(), is the one it reopens.
# --------------------------------------------------------------------------
FAILED_TRIAL_AT_HEAD = """
INSERT INTO workers
    (id, full_name, unique_code, system_role, is_hidden, archived_at, archive_reason) VALUES
    (9775, 'Стажер Двічі', 'D775', 'worker', false,
     TIMESTAMPTZ '2026-09-01 10:00+03', 'internship_failed');
INSERT INTO trainee_promotions
    (id, worker_id, worker_name, spec_code, qualifying_days, ended_on,
     resolved_at, resolved_by_name, chosen_spec, outcome) VALUES
    (9784, 9775, 'Стажер Двічі', 'trainee', 5, DATE '2026-08-25',
     TIMESTAMPTZ '2026-09-01 09:00+03', 'Бригадир Зразковий', NULL, 'failed'),
    (9785, 9775, 'Стажер Двічі', 'trainee', 5, DATE '2026-09-05',
     NULL, NULL, NULL, NULL);
"""


# --------------------------------------------------------------------------
# Applied at c7e3a1d9b620, just below d4f8b2c6e910: a station printer somebody
# started by hand from the plan, in every shape the adoption has to survive.
#
# Four printers of its own rather than the three the image seeds, because an
# earlier stage deletes one of those and the migration puts it back -- a fixture
# that leaned on `spec` would be reading a row another stage owns.
#
# `print_agents` is typed the way a person types a table: no primary key, no
# sequence, every column TEXT. Five rows, and only two of them survive as they
# were planted:
#   * 9751 -- an agent with an empty string where the key hash goes. That row
#     can never be enrolled and can never satisfy the length CHECK; it goes back
#     to «registered in the panel, waiting for an agent», which is a state the
#     panel has a button for.
#   * 9752 -- a second row for the printer 9751 already holds. The unique would
#     refuse the deploy; the later row goes.
#   * 9753 -- an agent on printer 99999, which does not exist. The FK would
#     refuse the deploy; the row goes and its id is named in the log.
#   * 9754 -- a real 64-character hash with no enrolment date beside it. The
#     pair CHECK would refuse the deploy; the date is stamped, never the hash
#     cleared -- a working key is not thrown away to satisfy a constraint.
#   * 9755 -- a revocation with nobody's name on it. The name is filled in;
#     the revocation is NEVER undone, which is the one repair direction this
#     table is not allowed to take.
#
# `workplaces` gets the pointer by hand too: one table pointing at a printer
# that is not there (nulled, named by code in the log) and one pointing at a
# real one (left exactly as found).
# --------------------------------------------------------------------------
AGENT_KEY_BY_HAND = "0123456789abcdef" * 4
STATION_PRINTERS_BY_HAND = f"""
INSERT INTO printers
    (code, label_uk, usb_serial, device_fallback,
     width_mm, height_mm, gap_mm, darkness, speed) VALUES
    ('m3_zbirka', 'Принтер столу збирання',   'M3AAAA01', 'MOCK', 58, 40, 3, 12, 4),
    ('m3_zvarka', 'Принтер столу зварювання', 'M3AAAA02', 'MOCK', 58, 40, 3, 12, 4),
    ('m3_payka',  'Принтер столу паяння',     'M3AAAA03', 'MOCK', 58, 40, 3, 12, 4),
    ('m3_vilnyi', 'Принтер без агента',       'M3AAAA04', 'MOCK', 58, 40, 3, 12, 4);

ALTER TABLE printers ADD COLUMN transport TEXT;
UPDATE printers SET transport = 'lan' WHERE code = 'm3_zbirka';

CREATE TABLE print_agents (
    id INTEGER,
    printer_id TEXT,
    key_hash TEXT,
    enrolled_at TEXT,
    revoked_at TEXT,
    revoked_by_name TEXT
);
INSERT INTO print_agents
    (id, printer_id, key_hash, enrolled_at, revoked_at, revoked_by_name) VALUES
    (9751, (SELECT id::text FROM printers WHERE code = 'm3_zbirka'),
     '', NULL, NULL, NULL),
    (9752, (SELECT id::text FROM printers WHERE code = 'm3_zbirka'),
     NULL, NULL, NULL, NULL),
    (9753, '99999', NULL, NULL, NULL, NULL),
    (9754, (SELECT id::text FROM printers WHERE code = 'm3_zvarka'),
     '{AGENT_KEY_BY_HAND}', NULL, NULL, NULL),
    (9755, (SELECT id::text FROM printers WHERE code = 'm3_payka'),
     NULL, NULL, '2026-09-10 12:00', NULL);

ALTER TABLE workplaces ADD COLUMN printer_id TEXT;
INSERT INTO workplaces (id, code, label_uk, station_kind) VALUES
    (9756, 'm3_zbirka_1', 'Збирання М-3',   'assembly'),
    (9757, 'm3_zvarka_1', 'Зварювання М-3', 'welding');
UPDATE workplaces SET printer_id = '99999' WHERE id = 9756;
UPDATE workplaces SET printer_id = (SELECT id::text FROM printers WHERE code = 'm3_zvarka')
 WHERE id = 9757;
"""


# --------------------------------------------------------------------------
# A printer state started by hand at BEFORE_PRINTER_CONDITION. The four printer
# rows are the ones the stage before planted, so this fixture only writes the
# state onto them.
#
# `last_condition` goes in as TEXT, the way somebody in a hurry adds a column;
# `last_condition_at` goes in as a real TIMESTAMPTZ, because f2c6a4e8b1d3 retypes
# the first column and deliberately does not touch the second -- if a plant ever
# typed that one as TEXT the deploy would stop, and the harness must not hide it
# by planting the shape the migration happens to fix.
#
# The four shapes: a literal from the withdrawn batch «Н» («paused» is a Zebra
# state, and this plant has no Zebra); a state with no time; a time with no
# state; and one honest pair that must come through untouched. The run log gets
# its CHECK dropped and a source nobody can read, because that word can only be
# inserted while the constraint is off -- which is exactly the shape a hand
# repair on the plant leaves behind.
# --------------------------------------------------------------------------
PRINTER_CONDITION_BY_HAND = """
ALTER TABLE printers ADD COLUMN last_condition TEXT;
ALTER TABLE printers ADD COLUMN last_condition_at TIMESTAMP WITH TIME ZONE;

UPDATE printers SET last_condition = 'paused', last_condition_at = '2026-09-18 09:00+03'
 WHERE code = 'm3_zbirka';
UPDATE printers SET last_condition = 'attention', last_condition_at = NULL
 WHERE code = 'm3_zvarka';
UPDATE printers SET last_condition = NULL, last_condition_at = '2026-09-18 09:05+03'
 WHERE code = 'm3_payka';
UPDATE printers SET last_condition = 'ready', last_condition_at = '2026-09-18 09:10+03'
 WHERE code = 'm3_vilnyi';

ALTER TABLE label_runs DROP CONSTRAINT ck_label_runs_source;
INSERT INTO label_runs (id, printer_code, label_kind, requested, printed, source) VALUES
    (9761, 'm3_zbirka', 'unit_qr', 5, 5, 'kiosk'),
    (9762, 'm3_zbirka', 'unit_qr', 3, 3, 'phone');
"""


# --------------------------------------------------------------------------
# Applied at head, once f2c6a4e8b1d3 is up: the run the foreman's wall tablet
# wrote. Its only purpose is the way back down -- «tablet» is a word the old
# CHECK refuses, so the downgrade has to read it as something else or fail.
# --------------------------------------------------------------------------
TABLET_RUN_AT_HEAD = """
INSERT INTO label_runs (id, printer_code, label_kind, requested, printed, source) VALUES
    (9763, 'people', 'people', 2, NULL, 'tablet');
"""


# --------------------------------------------------------------------------
# Who may sit where, started by hand at BEFORE_TABLE_ACCESS. Somebody read the
# plan and reached for the column before the release did: `allowed_posts` is
# already there, typed with a default and a NOT NULL, so every table on the
# plant now claims a restriction -- an empty one, which is a second spelling of
# «будь-хто» and the one b5d9a2c7e134 refuses to keep.
#
# Two benches were narrowed by hand: one with post codes the dictionary knows,
# one with a post's Ukrainian label instead of its code. Both are kept, because
# the schema does not judge a code and the panel does -- and a bench that says
# «only welders work here» goes on saying it until a person says otherwise.
#
# The release reasons are planted the only way a person can plant them: with
# the CHECK off. One word this release is about to adopt («retired», what the
# panel writes when a table is switched off under somebody) and one it never
# will.
# --------------------------------------------------------------------------
TABLE_ACCESS_BY_HAND = """
ALTER TABLE workplaces ADD COLUMN allowed_posts VARCHAR[] NOT NULL DEFAULT '{}';

INSERT INTO workplaces (id, code, label_uk, station_kind) VALUES
    (9821, 'm3_payka_1', 'Паяння М-3', 'soldering');

UPDATE workplaces SET allowed_posts = ARRAY['welder', 'solderer'] WHERE id = 9757;
UPDATE workplaces SET allowed_posts = ARRAY['Зварник'] WHERE id = 9821;

INSERT INTO workers (id, full_name, unique_code, system_role) VALUES
    (9820, 'Стояв За Вимкненим Столом', 'O420', 'worker');

ALTER TABLE workplace_bindings DROP CONSTRAINT ck_workplace_bindings_reason;
INSERT INTO workplace_bindings
    (id, workplace_id, worker_id, bound_at, released_at, release_reason) VALUES
    (9822, 9757, 9820, '2026-09-17 06:30+03', '2026-09-17 14:00+03', 'retired'),
    (9823, 9757, 9820, '2026-09-18 06:30+03', '2026-09-18 14:00+03', 'вимкнено'),
    (9824, 9757, 9820, '2026-09-19 06:30+03', '2026-09-19 14:00+03', 'left');
"""


# --------------------------------------------------------------------------
# Applied at head, once b5d9a2c7e134 is up: the release the panel writes when a
# table is switched off under the person standing at it. Its only purpose is
# the way back down -- «retired» is a word the old CHECK refuses, so the
# downgrade has to read it as something the old set admits or it stops a
# rollback at half past six.
# --------------------------------------------------------------------------
RETIRED_AT_HEAD = """
INSERT INTO workplace_bindings
    (id, workplace_id, worker_id, bound_at, released_at, release_reason) VALUES
    (9825, 9821, 9820, '2026-09-19 06:30+03', '2026-09-19 15:00+03', 'retired');
"""


# --------------------------------------------------------------------------
# Applied at head, for the downgrade. From a4e7c2b9f513 onwards a hidden worker
# needs no reason, so any plant that runs this build will accumulate rows that
# ck_workers_stealth_reason would reject on the way back down.
# --------------------------------------------------------------------------
HIDDEN_WITHOUT_A_REASON = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) VALUES
    (9009, 'Прихований Без Пояснень', 'D009', 'worker', true);
"""


# --------------------------------------------------------------------------
# Planted at BEFORE_PRINTED_BLANK, where a minted serial is born «зібрано» and
# the floor has no word at all for a label that went in the bin. Both stage
# CHECKs come off first -- the live ones refuse the discarded row and the
# unreadable literal this rehearsal needs -- and the two discard columns are
# added by hand, one of them carrying a default this release does not want, so
# the adoption idiom is exercised beside the repairs. Several of these shapes
# converge on the same final row, because the repairs run in order and each one
# hands its rows to the next; the counts in the deploy log are the only place
# the difference between them survives, which is why verify_printed_blank reads
# the log as well as the table.
# --------------------------------------------------------------------------
PRINTED_BLANK_BY_HAND = """
ALTER TABLE battery_units DROP CONSTRAINT IF EXISTS ck_battery_units_stage;
ALTER TABLE stage_events DROP CONSTRAINT IF EXISTS ck_stage_events_stage;
ALTER TABLE battery_units ADD COLUMN discarded_at TIMESTAMPTZ;
ALTER TABLE battery_units ADD COLUMN discarded_by_name VARCHAR(120) DEFAULT '';

INSERT INTO workers (id, full_name, unique_code, system_role) VALUES
    (9830, 'Друкар Наперед', 'P830', 'worker');

INSERT INTO battery_units
    (id, serial, battery_id, current_stage, rework_pass, created_by_id, created_at,
     discarded_at, discarded_by_name) VALUES
    (9831, '9000000010', 9790, 'assembled', 1, 9830, '2026-09-15 07:10+03', NULL, NULL),
    (9832, '9000000028', 9790, 'assembled', 1, 9830, '2026-09-15 07:11+03', NULL, NULL),
    (9833, '9000000036', 9790, 'assembled', 1, NULL, '2026-09-15 07:12+03', NULL, NULL),
    (9834, '9000000044', 9790, 'assembled', 1, 9830, '2026-09-15 07:13+03', NULL, NULL),
    (9835, '9000000051', 9790, 'assembled', 1, 9830, '2026-09-15 07:14+03', NULL, NULL),
    (9836, '9000000069', 9790, 'discarded', 1, 9830, '2026-09-15 07:15+03',
     '2026-09-16 15:00+03', NULL),
    (9837, '9000000077', 9790, 'discarded', 1, 9830, '2026-09-15 07:16+03',
     '2026-09-16 15:00+03', 'Бригадир Вручну'),
    (9838, '9000000085', 9790, 'вигадане', 1, 9830, '2026-09-15 07:17+03', NULL, NULL),
    (9839, '9000000093', 9790, 'assembled', 1, 9830, '2026-09-15 07:18+03',
     '2026-09-16 15:30+03', 'Бригадир Вручну');

INSERT INTO stage_events (id, unit_id, stage, pass_no, source, scanned_at) VALUES
    (9840, 9834, 'welded', 1, 'station', '2026-09-15 08:00+03'),
    (9841, 9835, 'assembled', 1, 'station', '2026-09-15 07:30+03'),
    (9842, 9835, 'assembled', 1, 'handheld', '2026-09-15 07:31+03');

INSERT INTO label_runs
    (id, printer_code, label_kind, requested, printed, unprinted, source) VALUES
    (9843, 'm3_zbirka', 'unit_qr', 3, 2, '["9000000036"]', 'phone');
"""


# --------------------------------------------------------------------------
# Planted at BEFORE_POSTS_AND_SECTIONS, where a bundle opens every section its
# rights allow and a post belongs to no group at all. Three columns are added
# by hand ahead of the file, two of them carrying a default this release does
# not want, so the adoption idiom is exercised beside the repairs: an empty
# section list (which is «жодного розділу» -- not a thing a director can mean
# from the screen), a group nobody has heard of, a default post outside any
# group, and two default posts inside one. The group leader and the senior
# welder are given a post base of their own here rather than assumed, because
# the two seeded arms of the file reach a post through its base and a dictionary
# whose posts share the builtin bundles would rehearse neither. The group
# leader's base is given no `manage_system`: she may not hold it -- that is what
# «Р-16» is for -- and a right outside «Бригадир»'s set left standing on that row
# survives the rollback of «Л-2c», where the final block would read it as a leak.
# --------------------------------------------------------------------------
POSTS_AND_SECTIONS_BY_HAND = """
ALTER TABLE roles ADD COLUMN control_panel_sections VARCHAR[] DEFAULT '{}';
ALTER TABLE specializations ADD COLUMN group_code VARCHAR(16) DEFAULT 'unknown';
ALTER TABLE specializations ADD COLUMN is_group_default BOOLEAN;

INSERT INTO specializations (code, label_uk, display_order, default_role_code) VALUES
    ('welder', 'Зварник', 9101, 'worker'),
    ('senior_welder', 'Старший зварник', 9102, 'worker'),
    ('packer', 'Пакувальник', 9103, 'worker'),
    ('storekeeper', 'Комірник', 9104, 'worker'),
    ('group_leader', 'Груп лідер', 9105, 'worker')
ON CONFLICT (code) DO NOTHING;

INSERT INTO roles
    (code, label_uk, rank, display_order, is_builtin, is_management, long_session, is_post_base)
SELECT 'post_' || s.id, LEFT(s.label_uk, 60),
       CASE WHEN s.code = 'group_leader' THEN 4 ELSE 1 END,
       900 + s.id, false, s.code = 'group_leader', true, true
FROM specializations s WHERE s.code IN ('group_leader', 'senior_welder')
ON CONFLICT (code) DO NOTHING;

UPDATE specializations s SET default_role_code = 'post_' || s.id
WHERE s.code IN ('group_leader', 'senior_welder');

INSERT INTO role_permissions (role_code, permission_code)
SELECT 'post_' || s.id, right_code
FROM specializations s,
     unnest(ARRAY['print_labels', 'view_own_logs', 'view_all_logs', 'download_excel',
                  'view_warehouse', 'submit_reports']) AS right_code
WHERE s.code = 'group_leader'
ON CONFLICT DO NOTHING;

INSERT INTO role_permissions (role_code, permission_code)
SELECT 'post_' || s.id, right_code
FROM specializations s,
     unnest(ARRAY['print_labels', 'view_own_logs', 'submit_reports',
                  'print_trainee_labels', 'print_for_others']) AS right_code
WHERE s.code = 'senior_welder'
ON CONFLICT DO NOTHING;

UPDATE roles SET control_panel_sections = ARRAY['main', 'audit'] WHERE code = 'senior';

UPDATE specializations SET group_code = 'кузня' WHERE code = 'packer';
UPDATE specializations SET group_code = NULL, is_group_default = true WHERE code = 'storekeeper';
UPDATE specializations SET group_code = 'welder', is_group_default = true
WHERE code IN ('welder', 'senior_welder');
"""


# --------------------------------------------------------------------------
# Planted at BEFORE_FLOOR_EXTRAS, where nobody could be seated by somebody else,
# the idle threshold was a thought, a card had no sticker size of its own and a
# catalogue file had no state. The five columns are added by hand ahead of the
# file, one of them with a default this release does not want (every card would
# otherwise read «Велика» after the deploy, a choice nobody made). Two seatings
# of their own on the soldering table of «О-4», so the rehearsal does not lean on
# rows an earlier stage may have released differently: one names the person who
# really seated her, one names an id nobody holds. Two files on the card the
# shop floor was built on, since a card holds one photo and one model at most.
# --------------------------------------------------------------------------
FLOOR_EXTRAS_BY_HAND = (
    """
ALTER TABLE workplace_bindings ADD COLUMN bound_by_id INTEGER;
INSERT INTO workplace_bindings
    (id, workplace_id, worker_id, bound_at, released_at, release_reason, bound_by_id) VALUES
    (9851, 9821, 9820, '2026-09-21 06:30+03', '2026-09-21 14:00+03', 'left', 9797),
    (9852, 9821, 9820, '2026-09-22 06:30+03', '2026-09-22 14:00+03', 'left', 99999);

ALTER TABLE production_settings ADD COLUMN idle_after_minutes INTEGER;
UPDATE production_settings SET idle_after_minutes = 10 WHERE id = 1;

ALTER TABLE battery_configs ADD COLUMN preferred_label_kind VARCHAR(16) DEFAULT 'battery_spec';
UPDATE battery_configs SET preferred_label_kind = 'велика' WHERE id = 9790;

ALTER TABLE worker_ui_settings ADD COLUMN seen_changes_at TIMESTAMPTZ;
INSERT INTO worker_ui_settings (worker_id, show_employment_tint) VALUES (9820, true)
ON CONFLICT (worker_id) DO NOTHING;
UPDATE worker_ui_settings SET seen_changes_at = '2026-09-20 10:00+03' WHERE worker_id = 9820;

ALTER TABLE catalog_media ADD COLUMN status VARCHAR(12);
ALTER TABLE catalog_media ADD COLUMN confirmed_at TIMESTAMPTZ;
ALTER TABLE catalog_media ADD COLUMN confirmed_by_name VARCHAR(120);
INSERT INTO catalog_media (battery_id, cell_id, material_id, kind, content, content_type,
    content_encoding, byte_size, sha256, uploaded_by_name, status, confirmed_at,
    confirmed_by_name) VALUES
    (9790, NULL, NULL, 'photo', decode('52494646', 'hex'), 'image/webp', 'identity', 4, '"""
    + MEDIA_SHA_PHOTO
    + """',
     'Директор Заводу', 'готово', '2026-09-20 11:00+03', NULL),
    (9790, NULL, NULL, 'model3d', decode('1f8b08', 'hex'), 'model/gltf-binary', 'gzip', 3, '"""
    + MEDIA_SHA_MODEL
    + """',
     'Директор Заводу', 'failed', '2026-09-20 11:05+03', 'Директор Заводу');
"""
)


# --------------------------------------------------------------------------
# Planted at BEFORE_MERGE_SETTINGS, where the rule was code. A table started by
# hand with TEXT where the canon has varchar, two rows where there is one, an
# hours rule typed as a Ukrainian word, and an order of three that says
# «Лікарняний» twice. The second row holds a valid rule on purpose: the row
# that survives is id 1, whatever the other one says.
#
# «Р-23» (amended in place 25.09.2026): the merge's author, started by hand as
# TEXT on one export whose name is longer than the canon's 120 -- the adoption
# keeps the first 120 characters and says it changed the type.
# --------------------------------------------------------------------------
MERGE_SETTINGS_BY_HAND = """
CREATE TABLE merge_settings (id INTEGER PRIMARY KEY, hours_rule TEXT, absence_order TEXT[]);
INSERT INTO merge_settings (id, hours_rule, absence_order) VALUES
    (1, 'найменше', ARRAY['sick', 'sick', 'truancy']),
    (2, 'highest', ARRAY['sick', 'vacation', 'personal', 'truancy']);
ALTER TABLE day_exports ADD COLUMN triggered_by_name TEXT;
INSERT INTO day_exports (work_date, revision, file_name, triggered_by_name)
VALUES (DATE '2001-01-01', 1, 'Глобальний_Звіт_2001-01-01.xlsx', repeat('Я', 130));
"""

# The day the fixture above exported: read back after the adoption and below.
MERGE_AUTHOR_DAY = "DATE '2001-01-01'"


# --------------------------------------------------------------------------
# Planted at BEFORE_CANVAS_DOCUMENTS, where the hall had no plan. A drawings
# table started by hand with no actor column: the hall twice -- once as an
# object that is not a list, at version zero, and once as a real drawing at
# version 4, which is the one that must survive -- a key in Cyrillic, and a
# row with nothing in it at all.
# --------------------------------------------------------------------------
CANVAS_BY_HAND = """
CREATE TABLE canvas_documents (
    id SERIAL PRIMARY KEY, doc_key TEXT, items JSONB, version INTEGER
);
INSERT INTO canvas_documents (doc_key, items, version) VALUES
    ('hall', '{"zone": 1}', 0),
    ('hall', '[{"id": "keep"}]', 4),
    ('Зала', '[]', 1),
    (NULL, NULL, NULL);
"""

# A drawing the owner saved, planted at head so the way down has something to count.
CANVAS_DRAWN = (
    "UPDATE canvas_documents SET items = '[{\"id\": \"a\"}, {\"id\": \"b\"}]', "
    "version = 5 WHERE doc_key = 'hall'"
)


# --------------------------------------------------------------------------
# Planted at BEFORE_STATION_DEVICES, where a PC was the agent of one printer.
#
# Five printers of its own:
#   * c6_one  -- an agent printer whose PC (9901, named «station-1» in the
#     old `label_uk`) holds a key; the plain case, linked by the old column.
#   * c6_two  -- an agent printer on PC 9902, with a hand-added `agent_id` of
#     «99999»: the old link printed, so it wins.
#   * c6_usb  -- a server printer with an agent row beside it (9903), which the
#     old table allowed; the link is cut, the printer keeps its USB.
#   * c6_free -- an agent printer whose hand-added PC is «station-7», a word.
#   * c6_lost -- an agent printer pointing at PC 88888, which is not there.
#
# `station_devices`, typed by hand: `id` with no key and no numbering, the
# kind and the text as TEXT, a product longer than the canon, and one row of
# each shape the adoption has to survive -- a device on a PC that is not there
# (9913), a device with no key (9914), a keyboard linked to a printer card
# (9915), a Godex written twice (9916 is the older), a present row with an
# absent date (9911), an absent row with none (9917) which also shares 9911's
# card, a presence nobody wrote (9912, whose kind is «сканер»), and a display
# with no id at all.
#
# The director's bundle holds `manage_devices` already, ticked in by hand: the
# seed says it added one bundle, not two.
# --------------------------------------------------------------------------
STATION_DEVICES_BY_HAND = f"""
INSERT INTO printers
    (code, label_uk, usb_serial, device_fallback, transport,
     width_mm, height_mm, gap_mm, darkness, speed) VALUES
    ('c6_one',  'Принтер С-2 один',     '', 'MOCK', 'agent', 30, 20, 2, 12, 5),
    ('c6_two',  'Принтер С-2 два',      '', 'MOCK', 'agent', 30, 20, 2, 12, 5),
    ('c6_usb',  'Принтер С-2 сервера',  'C6USB001', 'MOCK', 'usb', 58, 40, 3, 12, 4),
    ('c6_free', 'Принтер С-2 вільний',  '', 'MOCK', 'agent', 30, 20, 2, 12, 5),
    ('c6_lost', 'Принтер С-2 загублений', '', 'MOCK', 'agent', 30, 20, 2, 12, 5);

INSERT INTO print_agents
    (id, printer_id, label_uk, registered_by_name, key_hash, enrolled_at) VALUES
    (9901, (SELECT id FROM printers WHERE code = 'c6_one'), 'station-1', 'Міграція',
     '{AGENT_KEY_BY_HAND}', '2026-09-20 09:00+03'),
    (9902, (SELECT id FROM printers WHERE code = 'c6_two'), '', 'Міграція', NULL, NULL),
    (9903, (SELECT id FROM printers WHERE code = 'c6_usb'), 'srv-agent', 'Міграція', NULL, NULL);

ALTER TABLE print_agents ADD COLUMN hostname TEXT;
UPDATE print_agents SET hostname = repeat('x', 90) WHERE id = 9902;

ALTER TABLE printers ADD COLUMN agent_id TEXT;
UPDATE printers SET agent_id = '99999' WHERE code = 'c6_two';
UPDATE printers SET agent_id = 'station-7' WHERE code = 'c6_free';
UPDATE printers SET agent_id = '88888' WHERE code = 'c6_lost';

CREATE TABLE station_devices (
    id INTEGER,
    agent_id INTEGER,
    kind TEXT,
    device_key TEXT,
    product TEXT,
    present BOOLEAN,
    absent_since TIMESTAMPTZ,
    last_seen_at TIMESTAMPTZ,
    printer_id INTEGER
);
INSERT INTO station_devices
    (id, agent_id, kind, device_key, product, present, absent_since, last_seen_at, printer_id)
VALUES
    (9911, 9901, 'printer', 'usb:195f:0001:254607F6', 'Godex G500', TRUE,
     '2026-09-26 12:00+03', '2026-09-26 10:00+03', (SELECT id FROM printers WHERE code = 'c6_one')),
    (9912, 9901, 'сканер', 'usb:1-1.3:0c2e:0b61', repeat('Щ', 100), NULL, NULL,
     '2026-09-26 10:00+03', NULL),
    (9913, 99999, 'hid', 'usb:1-1.2:046d:c31c', 'Бездомна', TRUE, NULL,
     '2026-09-26 10:00+03', NULL),
    (9914, 9901, 'hid', '', 'Без ключа', TRUE, NULL, '2026-09-26 10:00+03', NULL),
    (9915, 9901, 'hid', 'usb:1-1.4:046d:c31c', 'Клавіатура', TRUE, NULL,
     '2026-09-26 10:00+03', (SELECT id FROM printers WHERE code = 'c6_two')),
    (9916, 9901, 'printer', 'usb:195f:0001:254607F6', 'Godex G500', TRUE, NULL,
     '2026-09-20 10:00+03', NULL),
    (9917, 9902, 'printer', 'usb:195f:0001:AAAA0001', 'Godex G500', FALSE, NULL,
     '2026-09-25 10:00+03', (SELECT id FROM printers WHERE code = 'c6_one')),
    (NULL, 9902, 'display', 'drm:HDMI-A-1', 'HDMI-A-1', TRUE, NULL, NULL, NULL);

INSERT INTO role_permissions (role_code, permission_code) VALUES
    ('super_admin', 'manage_devices');
"""

# Planted at head so the way down has something to count: a name given on the
# site, a second printer on one PC, and a PC that carries no printer at all.
STATION_DEVICES_AT_HEAD = """
UPDATE print_agents SET label_uk = 'Стіл збирання' WHERE id = 9901;
UPDATE printers SET agent_id = 9901 WHERE code = 'c6_free';
INSERT INTO print_agents (id, hostname, registered_by_name) VALUES (9904, 'station-9', 'Міграція');
"""


# --------------------------------------------------------------------------
# Planted at BEFORE_ORDERS, where an order was a three-column stub nothing wrote.
#
# Five orders typed into the stub, beside 9951 of the base seed (A-7's «active»):
#   * 9961 -- «active», the plain case; a customer longer than the canon, a
#     shipping date on an order that never shipped, a placer who is not there
#     and a stock answer in words.
#   * 9962 -- «Done», shipped in somebody's word, with no date.
#   * 9963 -- «canceled», the American spelling, with no date.
#   * 9964 -- «щось», a state nobody wrote code for, holding the number
#     ORD-09965 that 9965 would have been given.
#   * 9965 -- «в роботі», no number, and its own number already taken.
#
# Two battery cards and a reel to order them against. The partner's flag added
# to `roles` as TEXT: «так» on a bundle of the director's own and «true» on the
# builtin «Працівник», which no builtin may be. The post itself typed in and
# retired before the migration came. The order's three tables started by hand:
# items with an order that is not there, a card that is not there, a zero, one
# article written twice, a quantity past the cap and a row with no id;
# corrections numbered 3 twice and one homeless; files with a kind in words,
# one empty, one past 5 MiB and one homeless. The pick mode as a sentence, the
# warehouse settings as two rows with the write-off switched on in Ukrainian,
# and three warehouse arrivals: one booked for an order, one whose order is a
# word, one whose order and pack are not there. The assembly norm typed as
# text on the two cards: « 40 » and a zero («У-5a»).
# --------------------------------------------------------------------------
ORDERS_BY_HAND = """
INSERT INTO battery_configs (id, name, norm, is_active) VALUES
    (9981, 'У-ВИРІБ-3S4P', 150, true),
    (9982, 'У-ВИРІБ-8S4P', 90, true);
INSERT INTO materials (id, name, unit, current_stock) VALUES
    (9681, 'Стрічка нікелева У-М', 'м', 100);

ALTER TABLE production_orders ADD COLUMN customer TEXT;
ALTER TABLE production_orders ADD COLUMN shipped_at TEXT;
ALTER TABLE production_orders ADD COLUMN placed_by_id INTEGER;
ALTER TABLE production_orders ADD COLUMN stock_status TEXT;
INSERT INTO production_orders (id, order_number, description, status) VALUES
    (9961, 'ORD-ДНІПРО-1', 'Перше з Дніпра', 'active'),
    (9962, NULL, 'Відвантажене словом', 'Done'),
    (9963, NULL, 'Скасоване по-американськи', 'canceled'),
    (9964, 'ORD-09965', 'Чужий номер', 'щось'),
    (9965, NULL, 'Номер уже зайнятий', 'в роботі');
UPDATE production_orders SET customer = repeat('К', 130), shipped_at = '2026-09-30 10:00+03',
    placed_by_id = 999999, stock_status = 'багато' WHERE id = 9961;

ALTER TABLE roles ADD COLUMN is_external TEXT;
INSERT INTO roles (code, label_uk, rank, display_order, is_builtin) VALUES
    ('u_partner', 'Партнер, набраний вручну', 0, 93, false);
UPDATE roles SET is_external = 'так' WHERE code = 'u_partner';
UPDATE roles SET is_external = 'true' WHERE code = 'worker';

INSERT INTO specializations (code, label_uk, display_order, is_high_rate, is_retired,
                             default_role_code)
VALUES ('order_manager', 'Менеджер замовлень', 950, false, true, 'worker');

CREATE TABLE production_order_items (
    id INTEGER, order_id INTEGER, battery_id INTEGER, quantity TEXT, position INTEGER
);
INSERT INTO production_order_items (id, order_id, battery_id, quantity, position) VALUES
    (9971, 9961, 9981, '500', 3),
    (9972, 9961, 9981, '200', NULL),
    (9973, 9961, 9982, '150000', 1),
    (9974, 99999, 9981, '5', 0),
    (9975, 9961, NULL, '5', 0),
    (9976, 9962, 88888, '5', 0),
    (9977, 9962, 9982, '0', 0),
    (NULL, 9962, 9981, '40', 5);

CREATE TABLE production_order_revisions (
    id INTEGER, order_id INTEGER, revision TEXT, changed_by_name TEXT, changes TEXT,
    changed_at TIMESTAMPTZ
);
INSERT INTO production_order_revisions
    (id, order_id, revision, changed_by_name, changes, changed_at) VALUES
    (9981, 9961, '3', 'Директор', '[{"field": "note", "old": "", "new": "терміново"}]',
     '2026-09-30 10:00+03'),
    (9982, 9961, '3', NULL, NULL, '2026-09-30 11:00+03'),
    (9983, 77777, '0', 'Ніхто', '[]', NULL);

CREATE TABLE production_order_files (
    id INTEGER, order_id INTEGER, kind TEXT, filename TEXT, size_bytes TEXT, sha256 TEXT,
    data BYTEA
);
INSERT INTO production_order_files (id, order_id, kind, filename, size_bytes, sha256, data)
VALUES
    (9991, 9961, 'накладна', 'накладна.pdf', '1', 'abc', decode('255044462d312e34', 'hex')),
    (9992, 9961, 'invoice', 'порожній.pdf', NULL, NULL, decode('', 'hex')),
    (9993, 9961, 'invoice', 'великий.zip', NULL, NULL,
     convert_to(repeat('x', 5242881), 'UTF8')),
    (9994, 66666, 'other', 'бездомний.pdf', NULL, NULL, decode('00', 'hex'));

ALTER TABLE production_settings ADD COLUMN assembly_pick_mode TEXT;
UPDATE production_settings SET assembly_pick_mode = 'тільки замовлення';

CREATE TABLE warehouse_settings (id TEXT, auto_spend_by_scan TEXT);
INSERT INTO warehouse_settings (id, auto_spend_by_scan) VALUES ('3', 'так'), ('7', 'ні');

ALTER TABLE material_transactions ADD COLUMN order_id TEXT;
ALTER TABLE material_transactions ADD COLUMN unit_id INTEGER;
INSERT INTO material_transactions (id, material_id, amount, tx_type, order_id, unit_id) VALUES
    (9681, 9681, 40.0, 'IN', '9961', NULL),
    (9682, 9681, 10.0, 'IN', 'ORD-1', NULL),
    (9683, 9681, 5.0, 'IN', '55555', 4444444);

ALTER TABLE battery_configs ADD COLUMN norm_assemble TEXT;
UPDATE battery_configs SET norm_assemble = ' 40 ' WHERE id = 9981;
UPDATE battery_configs SET norm_assemble = '0' WHERE id = 9982;
"""

# Planted at head so the way down has something to count: a customer and a due
# date on one more order, the two switches turned on, and somebody wearing the
# partner's post with its key granted to him by hand.
ORDERS_AT_HEAD = """
UPDATE production_orders SET customer = 'ТОВ «Дніпро-Акум»', external_number = 'DN-17',
    due_date = '2026-10-20' WHERE id = 9964;
UPDATE production_settings SET assembly_pick_mode = 'order';
UPDATE warehouse_settings SET auto_spend_by_scan = true;
UPDATE battery_configs SET norm_test = 30 WHERE id = 9981;
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, specialization,
                     granted_permissions) VALUES
    (9966, 'Партнер Із Дніпра', 'U966',
     (SELECT default_role_code FROM specializations WHERE code = 'order_manager'), false,
     'order_manager', ARRAY['assign_external_posts']);
"""

# Back at head after the rehearsal: the wearer and the hand-made bundle leave,
# so the final block finds the post nobody wears and takes it down whole --
# every older downgrade below then meets a roles table it knows.
ORDERS_CLEARED = """
DELETE FROM workers WHERE id = 9966;
DELETE FROM roles WHERE code = 'u_partner';
"""


# Planted at BEFORE_TABLE_TABLETS, where a printer had no address and two
# transports. Every row is a card somebody could have typed while widening the
# CHECK by hand ahead of the release.
TABLE_TABLETS_BY_HAND = """
ALTER TABLE printers ADD COLUMN address TEXT;
ALTER TABLE printers DROP CONSTRAINT ck_printers_transport;
INSERT INTO printers
    (code, label_uk, usb_serial, device_fallback, transport, address,
     width_mm, height_mm, gap_mm, darkness, speed) VALUES
    ('t3_blank', 'Т-3 порожня адреса',       'T3USB001', 'MOCK', 'usb',  '   ',
     58, 40, 3, 12, 4),
    ('t3_stray', 'Т-3 адреса на USB',        'T3USB002', 'MOCK', 'usb',  '192.168.0.70',
     58, 40, 3, 12, 4),
    ('t3_blind', 'Т-3 мережевий без адреси', '', '', 'tcp',  NULL,
     30, 20, 2, 12, 5),
    ('t3_caps',  'Т-3 написано великими',    '', '', ' TCP', ' 192.168.0.71 ',
     30, 20, 2, 12, 5),
    ('t3_twin',  'Т-3 двійник',              '', '', 'tcp',  '192.168.0.71',
     30, 20, 2, 12, 5);

-- «Т-1»: a badge table started by hand. 9971 holds two badges in force; 9972
-- has one revoked with no reason and one given a word of its own and no time.
INSERT INTO workers (id, full_name, unique_code, system_role) VALUES
    (9971, 'Бейдж Двічі',      'T971', 'worker'),
    (9972, 'Бейдж Загублений', 'T972', 'worker');
CREATE TABLE worker_badges (
    id SERIAL PRIMARY KEY,
    worker_id INTEGER NOT NULL REFERENCES workers(id) ON DELETE CASCADE,
    token_hash VARCHAR(64) NOT NULL,
    issued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    issued_by_name VARCHAR(120) NOT NULL DEFAULT '',
    revoked_at TIMESTAMPTZ,
    revoked_reason VARCHAR(16));
INSERT INTO worker_badges (worker_id, token_hash, issued_at, revoked_at, revoked_reason) VALUES
    (9971, repeat('a', 64), TIMESTAMPTZ '2026-10-01 08:00+03', NULL, NULL),
    (9971, repeat('b', 64), TIMESTAMPTZ '2026-10-02 08:00+03', NULL, NULL),
    (9972, repeat('c', 64), TIMESTAMPTZ '2026-10-01 08:00+03',
     TIMESTAMPTZ '2026-10-02 09:00+03', NULL),
    (9972, repeat('d', 64), TIMESTAMPTZ '2026-10-01 08:00+03', NULL, 'stolen');

-- Table sessions З-5b opened before the column: one names a table, one a word
-- that is no code, one is a phone.
INSERT INTO worker_sessions (worker_id, jti, device_label, expires_at) VALUES
    (9971, 't1table000000000000000000000001', 'Стіл 1_1',          now() + interval '1 hour'),
    (9971, 't1table000000000000000000000002', 'Стіл Збирання',     now() + interval '1 hour'),
    (9971, 't1phone000000000000000000000003', 'Chrome на Android', now() + interval '1 hour');

-- «Т-2b»: a tablet table started by hand. One row reads a charge of 140 % and
-- «not charging since» while it charges; one device was written twice; one
-- row points at a table that is gone.
CREATE TABLE station_tablets (
    id SERIAL PRIMARY KEY,
    device_id VARCHAR(64) NOT NULL,
    workplace_id INTEGER,
    model VARCHAR(80) NOT NULL DEFAULT '',
    label_uk VARCHAR(80) NOT NULL DEFAULT '',
    app VARCHAR(40) NOT NULL DEFAULT '',
    battery SMALLINT,
    plugged BOOLEAN,
    unplugged_since TIMESTAMPTZ,
    address VARCHAR(45),
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    offline_notified_at TIMESTAMPTZ);
INSERT INTO station_tablets (device_id, model, battery, plugged, unplugged_since, last_seen_at,
                             workplace_id) VALUES
    ('t2b_hot0001', 'гарячий', 140,  true,  now(), now(), NULL),
    ('t2b_twin001', 'старий',  50,   NULL,  NULL,  now() - interval '1 hour', NULL),
    ('t2b_twin001', 'новий',   51,   NULL,  NULL,  now(), NULL),
    ('t2b_lost001', 'загублений', 60, true, NULL,  now(), 999999);
"""

# Back at head after the rehearsal: the five cards and the two people leave
# (their badges and sessions with them), so nothing older meets a row it never
# had a word for.
TABLE_TABLETS_CLEARED = """
DELETE FROM printers WHERE code IN ('t3_blank', 't3_stray', 't3_blind', 't3_caps', 't3_twin');
DELETE FROM workers WHERE id IN (9971, 9972);
DELETE FROM station_tablets WHERE device_id LIKE 't2b_%';
"""


# Planted at BEFORE_MODEL_JOBS on the card the shop floor was built on, whose
# photo and model are stored since the floor's extras: the photo is put back to
# «queued», a flow b7e3d9a2c614 removes, and the upgrade is expected to stop.
MODEL_JOBS_PENDING_FILE = """
UPDATE catalog_media SET status = 'queued' WHERE battery_id = 9790 AND kind = 'photo';
"""

# Then the photo is confirmed, as the refusal tells a person to do, and the
# queue somebody started by hand goes in. Card 9790 keeps its live model and
# gains a ready job beside it -- the owner's answer of 03.10.2026: the floor
# sees the old model while the new one waits.
MODEL_JOBS_BY_HAND = """
UPDATE catalog_media SET status = 'confirmed' WHERE battery_id = 9790 AND kind = 'photo';

INSERT INTO workers (id, full_name, unique_code, system_role) VALUES
    (9991, 'Завантажив Модель', 'R991', 'worker');
INSERT INTO battery_configs (id, name, norm, is_active) VALUES
    (9993, 'PRO-Р25-ЧЕРГА',   1, true),
    (9994, 'PRO-Р25-ОБРОБКА', 1, true),
    (9995, 'PRO-Р25-БЕЗ-СТАНУ', 1, true);

CREATE TABLE catalog_media_jobs (
    id SERIAL PRIMARY KEY,
    battery_id INTEGER,
    cell_id INTEGER,
    material_id INTEGER,
    status VARCHAR(10),
    size_in BIGINT,
    original_name VARCHAR(160) NOT NULL DEFAULT '',
    uploaded_by_id INTEGER,
    uploaded_by_name VARCHAR(120) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    attempts SMALLINT NOT NULL DEFAULT 0,
    report JSONB,
    content BYTEA,
    byte_size INTEGER,
    sha256 VARCHAR(64),
    layers JSONB,
    frame_box JSONB);
INSERT INTO catalog_media_jobs
    (battery_id, cell_id, material_id, status, size_in, original_name, uploaded_by_id,
     uploaded_by_name, created_at, started_at, finished_at, content, byte_size, sha256) VALUES
    (9790, NULL, NULL, 'ready', 145808700, 'PRO-ПЕРЕД-СКАНАМИ.glb', 9991,
     'Завантажив Модель', '2026-10-03 10:00+03', '2026-10-03 10:01+03',
     '2026-10-03 10:04+03', decode('1f8b08', 'hex'), 3, repeat('a', 64)),
    (9790, NULL, NULL, 'queued', 1000, 'стара.glb', 9991,
     'Завантажив Модель', '2026-10-02 10:00+03', NULL, NULL, NULL, NULL, NULL),
    (NULL, NULL, NULL, 'queued', 1000, 'нічия.glb', NULL,
     '', '2026-10-03 11:00+03', NULL, NULL, NULL, NULL, NULL),
    (9790, 9771, NULL, 'queued', 1000, 'дві-картки.glb', NULL,
     '', '2026-10-03 11:01+03', NULL, NULL, NULL, NULL, NULL),
    (NULL, NULL, 9772, 'queued', 0, 'обірвалося.glb', NULL,
     '', '2026-10-03 11:02+03', NULL, NULL, NULL, NULL, NULL),
    (NULL, 9771, NULL, 'готово', 2000, 'словом.glb', 99999,
     'Хтось Звільнений', '2026-10-03 11:03+03', NULL, NULL, NULL, NULL, NULL),
    (NULL, NULL, 9772, 'ready', 3000, 'без-результату.glb', NULL,
     '', '2026-10-03 11:04+03', '2026-10-03 11:05+03', NULL, NULL, 3, repeat('b', 64)),
    (9993, NULL, NULL, 'queued', 4000, 'з-чужим-результатом.glb', NULL,
     '', '2026-10-03 11:06+03', NULL, NULL, decode('1f8b08', 'hex'), NULL, NULL),
    (9994, NULL, NULL, 'processing', 5000, 'ще-стискається.glb', NULL,
     '', '2026-10-03 11:07+03', '2026-10-03 11:08+03', '2026-10-03 11:09+03',
     NULL, NULL, NULL),
    (999999, NULL, NULL, 'queued', 6000, 'картку-видалено.glb', NULL,
     '', '2026-10-03 11:10+03', NULL, NULL, NULL, NULL, NULL),
    (9995, NULL, NULL, NULL, 7000, 'без-стану.glb', NULL,
     '', '2026-10-03 11:11+03', NULL, NULL, NULL, NULL, NULL);

-- «СК-4» rides the same file: two tablets, and one pilot counter somebody
-- added by hand that reads a charge of 140 %.
ALTER TABLE station_tablets ADD COLUMN battery_min_today SMALLINT;
INSERT INTO station_tablets (device_id, model, battery, plugged, battery_min_today) VALUES
    ('ck4_tab0001', 'збирання', 80, true, 140),
    ('ck4_tab0002', 'пайка',    90, true, NULL);
"""

# Back at head after the rehearsal: the three cards, the uploader and the two
# tablets leave, so the final block meets nothing an older revision never had.
# Since «КЯ-18» (b4e8c2a6f193) a card at head carries dated norm rows behind a
# RESTRICT key: a block that forgets its own cards forgets their rows first,
# and the guard skips it at a revision that has no such table yet.
FORGET_NORM_ROWS = (
    "DO $$ BEGIN IF to_regclass('public.battery_norms') IS NOT NULL THEN "
    "DELETE FROM battery_norms WHERE battery_id IN "
    "(SELECT id FROM battery_configs WHERE {cond}); END IF; END $$"
)

MODEL_JOBS_CLEARED = """
DO $$ BEGIN IF to_regclass('public.battery_norms') IS NOT NULL THEN DELETE FROM battery_norms WHERE battery_id IN (SELECT id FROM battery_configs WHERE id IN (9993, 9994, 9995)); END IF; END $$;
DELETE FROM battery_configs WHERE id IN (9993, 9994, 9995);
DELETE FROM workers WHERE id = 9991;
DELETE FROM station_tablets WHERE device_id LIKE 'ck4_%';
"""

# What d4a8f2c6e917 reads, spelled out the way the migration spells it: the ten
# rights «Директор» held and «Керівник зміни» lacked on 07.10.2026, the group
# leader's own post base, and the three senior bundles.
DIRECTORS_RIGHTS_SQL = (
    "('approve_orders', 'assign_roles', 'delete_workers', 'erase_labels', 'export_salary', "
    "'manage_devices', 'manage_orders', 'manage_system', 'manage_warehouse', 'view_as_other')"
)
LEAD_BASE_CODE = (
    "SELECT r.code FROM roles r JOIN specializations s ON s.default_role_code = r.code "
    "WHERE r.is_post_base AND s.code = 'group_leader'"
)
SENIOR_BUNDLE_CODES = (
    "SELECT r.code FROM roles r JOIN specializations s ON s.default_role_code = r.code "
    "WHERE r.is_post_base AND s.code IN ('senior_welder', 'senior_solderer') "
    "UNION SELECT code FROM roles WHERE code = 'senior' AND is_builtin"
)

# Planted at b7e3d9a2c614. One of the ten ticked onto the shift lead by hand; a
# bundle somebody built by hand on view_all_logs; and five cards -- a live
# shift lead and an archived director, both with the switch off, a line worker
# with it off, a worker given view_all_logs personally and a foreman refused it.
SUPERVISOR_RIGHTS_BY_HAND = """
INSERT INTO role_permissions (role_code, permission_code) VALUES ('shift_lead', 'manage_orders');

INSERT INTO roles (code, label_uk, rank, display_order, is_builtin) VALUES
    ('x_watch', 'Спостерігач вручну', 2, 94, false);
INSERT INTO role_permissions (role_code, permission_code) VALUES ('x_watch', 'view_all_logs');

INSERT INTO workers
    (id, full_name, unique_code, system_role, can_mark_self, archived_at,
     granted_permissions, revoked_permissions) VALUES
    (9941, 'Керівник Зміни Ручний', 'X941', 'shift_lead', false, NULL,
     ARRAY[]::varchar[], ARRAY[]::varchar[]),
    (9942, 'Директор Архівний',     'X942', 'super_admin', false, '2026-10-01 12:00+03',
     ARRAY[]::varchar[], ARRAY[]::varchar[]),
    (9943, 'Працівник Лінії',       'X943', 'worker', false, NULL,
     ARRAY[]::varchar[], ARRAY[]::varchar[]),
    (9944, 'Бачить Усіх Особисто',  'X944', 'worker', false, NULL,
     ARRAY['view_all_logs']::varchar[], ARRAY[]::varchar[]),
    (9945, 'Бригадир Без Огляду',   'X945', 'sub_admin', true, NULL,
     ARRAY[]::varchar[], ARRAY['view_all_logs']::varchar[]);
"""

# Back at head after the rehearsal: the five cards and the hand-built bundle
# leave (its rights go with it, ON DELETE CASCADE); the hand-ticked right on
# the shift lead stays, because at head the shift lead holds it anyway.
SUPERVISOR_RIGHTS_CLEARED = """
DELETE FROM workers WHERE id BETWEEN 9941 AND 9945;
DELETE FROM roles WHERE code = 'x_watch';
"""

# --------------------------------------------------------------------------
# Planted at BEFORE_LABEL_LAYOUTS, where every label was the code's own. A
# versions table started by hand with one roll column typed as text: the unit
# label on 58 x 40 three times, versions 2 and 3 both printing and version 3
# written twice -- the first copy is the one that stays, and of the two printing
# the newer keeps printing -- then five rows that are not layouts at all, and a
# battery sticker whose flag is NULL.
# --------------------------------------------------------------------------
LABEL_LAYOUTS_BY_HAND = """
CREATE TABLE label_layouts (
    id SERIAL PRIMARY KEY, label_kind TEXT, roll_w_mm INTEGER, roll_h_mm TEXT,
    version INTEGER, items JSONB, is_active BOOLEAN
);
INSERT INTO label_layouts (label_kind, roll_w_mm, roll_h_mm, version, items, is_active) VALUES
    ('unit_qr', 58, '40', 1, '[{"kind": "qr", "x": 0}]', false),
    ('unit_qr', 58, '40', 2, '[{"kind": "qr", "x": 1}]', true),
    ('unit_qr', 58, '40', 3, '[{"kind": "qr", "x": 2}]', true),
    ('unit_qr', 58, '40', 3, '[]', false),
    ('Етикетка', 58, '40', 1, '[]', false),
    ('box', 0, '20', 1, '[]', false),
    ('box', 65, 'широкий', 1, '[]', false),
    ('box', 65, '20', 1, '{"x": 1}', false),
    ('box', 65, '20', NULL, '[]', NULL),
    ('battery_small', 65, '20', 1, '[]', NULL);
"""


# --------------------------------------------------------------------------
# Planted at BEFORE_RETENTION_WINDOWS, where the session window is still a
# column of `retention_settings` (set to 45 first). The hand table has a SERIAL
# key, a TEXT `days` and a TEXT author: «sessions» says 90 and must take the 45
# the code ran on; «exported_shifts» says 60 and was never chosen on the site,
# so it becomes «назавжди»; a word and a zero are emptied; « old_kind » and
# «old_kind» are one kind written twice (the first stays, trimmed, at 14); a
# row with no kind goes; an author id that names nobody is emptied.
# --------------------------------------------------------------------------
RETENTION_WINDOWS_BY_HAND = """
UPDATE retention_settings SET session_history_days = 45 WHERE id = 1;
CREATE TABLE retention_windows (
    id SERIAL PRIMARY KEY, kind TEXT, days TEXT, changed_by_id TEXT
);
INSERT INTO retention_windows (kind, days, changed_by_id) VALUES
    ('sessions', '90', NULL),
    ('exported_shifts', '60', NULL),
    ('worker_journal', 'назавжди', NULL),
    ('cosmetic_journal', '0', '999999'),
    (' old_kind ', ' 14 ', NULL),
    ('old_kind', '15', NULL),
    (NULL, '7', NULL);
"""


# --------------------------------------------------------------------------
# Planted at BEFORE_VOIDED_HISTORY. A hand-made `voided_attendances` with a TEXT
# `audit` -- one line not JSON at all, one a JSON object rather than a list, one
# with no reason; `payouts.voided_at` added as TEXT -- one receipt stamped with
# a date, one with a word, one live; the CHECK already holding `'duplicate'`
# (one card stored so), and a card «Ш-3» archived as a duplicate with NULL and
# the journal line the backfill reads.
# --------------------------------------------------------------------------
VOIDED_HISTORY_BY_HAND = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, archived_at) VALUES
    (9861, 'Двічі Записаний', 'D861', 'worker', false, TIMESTAMPTZ '2026-10-10 10:00+03'),
    (9862, 'Отримувач Виплат', 'D862', 'worker', false, NULL),
    (9863, 'Дубль Уже Збережений', 'D863', 'worker', false, TIMESTAMPTZ '2026-10-11 10:00+03');
INSERT INTO worker_journal (worker_id, actor_name, action_type, details) VALUES
    (9861, 'Кадровик', 'archive',
     'Архівовано як дубль реєстрації: ''Двічі Записаний'' (№D861).');
ALTER TABLE workers DROP CONSTRAINT ck_workers_archive_reason;
ALTER TABLE workers ADD CONSTRAINT ck_workers_archive_reason CHECK (archive_reason IS NULL OR
    archive_reason IN ('dismissed', 'internship_failed', 'duplicate'));
UPDATE workers SET archive_reason = 'duplicate' WHERE id = 9863;
CREATE TABLE voided_attendances (
    id SERIAL PRIMARY KEY, worker_id INTEGER, original_id INTEGER, work_date DATE,
    audit TEXT, voided_by_name TEXT, reason TEXT
);
INSERT INTO voided_attendances (worker_id, original_id, work_date, audit, voided_by_name, reason)
VALUES
    (9862, 98801, DATE '2026-10-01', 'зламаний слід', 'Директор', 'reset_worker'),
    (9862, 98802, DATE '2026-10-01', '{"new_hours": 9}', 'Директор', 'reset_day'),
    (9862, 98803, DATE '2026-10-01', '[]', 'Директор', NULL);
ALTER TABLE payouts ADD COLUMN voided_at TEXT;
INSERT INTO payouts (id, worker_id, worker_name, rate_high, rate_low, total_amount, voided_at)
VALUES
    (9871, 9862, 'Отримувач Виплат', 200, 160, 1280, '2026-10-05 12:00'),
    (9872, 9862, 'Отримувач Виплат', 200, 160, 1280, 'скасовано'),
    (9873, 9862, 'Отримувач Виплат', 200, 160, 1280, NULL);
INSERT INTO paid_days (id, payout_id, worker_id, work_date, hours, amount) VALUES
    (9881, 9871, 9862, DATE '2026-10-01', 8, 1280),
    (9882, 9872, 9862, DATE '2026-10-03', 8, 1280),
    (9883, 9873, 9862, DATE '2026-10-02', 8, 1280);
"""


# --------------------------------------------------------------------------
# Planted at BEFORE_PAY_RATES. The office's pair at 205/165; a `pay_rates`
# somebody started by hand with the high name lower-case, the same name in
# capitals (no amounts behind it) and a row with no name; two posts on the high
# flag, one of them retired; an old receipt with its pair and a line, and an
# old workbook row with its pair.
# --------------------------------------------------------------------------
PAY_RATES_BY_HAND = """
UPDATE payroll_settings SET rate_high = 205, rate_low = 165 WHERE id = 1;
CREATE TABLE pay_rates (id SERIAL PRIMARY KEY, label_uk TEXT);
INSERT INTO pay_rates (label_uk) VALUES ('висока'), ('ВИСОКА'), ('');
INSERT INTO specializations (code, label_uk, display_order, is_high_rate, is_retired,
    default_role_code) VALUES
    ('rate_probe_high', 'Проба високої', 9901, true, false, 'worker'),
    ('rate_probe_retired', 'Проба списаної', 9902, true, true, 'worker'),
    ('rate_probe_low', 'Проба звичайної', 9903, false, false, 'worker');
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) VALUES
    (9891, 'Отримувач Старої Пари', 'D891', 'worker', false);
INSERT INTO payouts (id, worker_id, worker_name, rate_high, rate_low, total_amount) VALUES
    (9892, 9891, 'Отримувач Старої Пари', 205, 165, 1320);
INSERT INTO paid_days (id, payout_id, worker_id, work_date, hours, spec_code, amount) VALUES
    (9893, 9892, 9891, DATE '2026-10-05', 8, 'rate_probe_low', 1320);
INSERT INTO salary_report_runs (id, period_start, period_end, rate_high, rate_low,
    high_rate_codes, row_count, total_hours, total_salary) VALUES
    (9894, DATE '2026-09-01', DATE '2026-09-30', 205, 165, 'rate_probe_high', 1, 8, 1320);
"""

# Planted at head, after the rates list is verified («Щ»). Receipt 9895 is one
# a director paid at two rates of the list (its lines say 200 and 180); 9898
# has no line at all, the case `COALESCE` exists for. Both carry the NULL pair
# every receipt since c5e8a2f4d716 writes.
NULL_PAIR_RECEIPTS = """
INSERT INTO payouts (id, worker_id, worker_name, rate_high, rate_low, total_amount) VALUES
    (9895, 9891, 'Отримувач Старої Пари', NULL, NULL, 3040),
    (9898, 9891, 'Отримувач Старої Пари', NULL, NULL, 0);
INSERT INTO paid_days (id, payout_id, worker_id, work_date, hours, spec_code, amount,
    rate_amount, rate_label) VALUES
    (9896, 9895, 9891, DATE '2026-10-06', 8, 'rate_probe_low', 1600, 200, 'особиста'),
    (9897, 9895, 9891, DATE '2026-10-07', 8, 'rate_probe_high', 1440, 180, 'висока');
"""


# Planted at head after d7c3a9e5f182 came back up empty («ХК-1»): one mirror row
# in each of the seven states -- four people the ERP made, two portal strangers
# (one ignored, and with no code: the portal keeps none for him), one the portal
# lost -- one door taken away by the effective period, and the switch on with an
# «Архів» department picked, so the downgrade has something to count and
# something to say.
HIK_CONNECT_PLANTED = """
INSERT INTO hik_persons (worker_id, hik_code, hik_person_id, status, synced_name, attempts,
    last_error, next_attempt_at, revoked_via) VALUES
    (9001, 'E0009001', NULL, 'pending', NULL, 0, NULL, NULL, NULL),
    (9002, 'E0009002', 'p-9002', 'active', 'Робітник Один', 0, NULL, NULL, NULL),
    (9005, 'E0009005', 'p-9005', 'revoked', 'Мотальник Легасі', 0, NULL, NULL, 'validity'),
    (9006, 'E0009006', NULL, 'failed', NULL, 2, 'Достигнуто максимальное количество людей',
        now() + interval '30 minutes', NULL),
    (NULL, 'Prs0000002', 'p-2', 'foreign', 'Кущ Діма', 0, NULL, NULL, NULL),
    (NULL, NULL, 'p-6', 'ignored', 'Installer', 0, NULL, NULL, NULL),
    (9007, 'E0009007', NULL, 'absent', 'Прихований Ветеран', 0, NULL, NULL, NULL);
INSERT INTO hik_settings (id, enabled, department_id, department_name, access_level_id,
    access_level_name, archive_department_id, archive_department_name, updated_by) VALUES
    (1, true, 'dep-1', 'Prometeya', 'lvl-1', 'Prometeya', 'dep-9', 'Архів', 'Бригадир Дубль');
"""

# --------------------------------------------------------------------------
# Planted at BEFORE_TRAINEE_STAGE («Э»). A `trainee_days` column added by hand
# with no default (so every post holds NULL), one probe post at 99 and one at
# 7; an `extended_days` column added by hand, holding 99 on an open question
# that was never extended.
# --------------------------------------------------------------------------
TRAINEE_STAGE_BY_HAND = """
ALTER TABLE specializations ADD COLUMN trainee_days INTEGER;
INSERT INTO specializations (code, label_uk, display_order, is_trainee, default_role_code,
    pay_rate_id, trainee_days) VALUES
    ('stage_probe_null', 'Проба без днів', 9911, true, 'worker',
     (SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1), NULL),
    ('stage_probe_far', 'Проба далеких днів', 9912, true, 'worker',
     (SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1), 99),
    ('stage_probe_seven', 'Проба семи днів', 9913, true, 'worker',
     (SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1), 7);
ALTER TABLE trainee_promotions ADD COLUMN extended_days INTEGER;
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, specialization) VALUES
    (9713, 'Стажер Ручного Стовпця', 'D713', 'worker', false, 'stage_probe_seven');
INSERT INTO trainee_promotions
    (id, worker_id, worker_name, spec_code, qualifying_days, ended_on, extended_days) VALUES
    (9716, 9713, 'Стажер Ручного Стовпця', 'stage_probe_seven', 7, DATE '2026-10-10', 99);
"""

# Planted at head, after the stage is verified: 9711's question answered
# «Продовжити» by 3 days, 9712's opened by «Завершити зараз» with no marked day.
TRAINEE_STAGE_AT_HEAD = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden, specialization) VALUES
    (9711, 'Стажер Продовжений', 'D711', 'worker', false, 'stage_probe_seven'),
    (9712, 'Стажер Достроковий', 'D712', 'worker', false, 'stage_probe_seven');
INSERT INTO trainee_promotions
    (id, worker_id, worker_name, spec_code, qualifying_days, ended_on, resolved_at,
     resolved_by_name, chosen_spec, outcome, extended_days, extension_reason) VALUES
    (9714, 9711, 'Стажер Продовжений', 'stage_probe_seven', 7, DATE '2026-10-12',
     TIMESTAMPTZ '2026-10-13 09:00+03', 'Керівник Зміни', NULL, 'extended', 3, 'Мало практики'),
    (9715, 9712, 'Стажер Достроковий', 'stage_probe_seven', 0, DATE '2026-10-14',
     NULL, NULL, NULL, NULL, NULL, NULL);
"""

# Taken out at BEFORE_TRAINEE_STAGE once the way down is read, so no later
# stage counts a row it did not plant.
TRAINEE_STAGE_PROBES_OUT = """
DELETE FROM trainee_promotions WHERE worker_id IN (9711, 9712, 9713);
DELETE FROM workers WHERE id IN (9711, 9712, 9713);
DELETE FROM specializations WHERE code LIKE 'stage_probe_%';
"""


# Planted at head after f4b7d2e9a516 came back up («ХК-6»): one event of a known
# person and his day, one event of a portal id nobody is linked to, one record
# the parser could not read (no person, `parsed` false), one seeded break
# retired the day after it started and one added -- so the downgrade has three
# events (two without a person), a day and seven breaks (one retired) to count.
DOOR_EVENTS_PLANTED = """
INSERT INTO door_events (source, external_id, occurred_at, hik_person_id, worker_id,
    device_name, direction, parsed, payload) VALUES
    ('webhook', 'ev-1', '2026-10-19 07:52:11+03', 'p-9002', 9002, 'Прохідна 1', 'in', true,
        '{"eventId": "ev-1", "picUrl": "[зображення прибрано]"}'),
    ('import', 'sha1:00', '2026-10-19 08:01:00+03', 'p-unknown', NULL, 'Прохідна 1',
        'unknown', true, NULL),
    ('webhook', 'raw:00', '2026-10-19 08:02:00+03', NULL, NULL, NULL, 'unknown', false,
        '{"what": "no time"}');
INSERT INTO presence_days (worker_id, day, first_in, events_count, status) VALUES
    (9002, '2026-10-19', '2026-10-19 07:52:11+03', 1, 'no_exit');
UPDATE work_breaks SET retired_on = valid_from + 1 WHERE starts = '10:20';
INSERT INTO work_breaks (name, starts, ends, valid_from) VALUES
    ('Перерва', '10:30', '10:35', '2026-10-19');
"""


# Planted at head after b3e8d1f4a627 came back up («Ж-6»): two people, one
# person sheet each, then the first person's card deleted -- so the downgrade
# has one run still pointing at a person and one whose person is already gone,
# both of the kind 'person'.
SALARY_RUN_WORKER_PLANTED = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) VALUES
    (9931, 'Пішов Після Відомості', 'D931', 'worker', false),
    (9932, 'Лишився Після Відомості', 'D932', 'worker', false);
INSERT INTO salary_report_runs (id, period_start, period_end, high_rate_codes, row_count,
    total_hours, total_salary, kind, worker_id, pricing_note) VALUES
    (9933, DATE '2026-09-01', DATE '2026-09-30', '', 3, 24, 4320, 'person', 9931,
        'Відомість за період для Пішов Після Відомості: 01.09.2026–30.09.2026.'),
    (9934, DATE '2026-09-01', DATE '2026-09-30', '', 2, 16, 2880, 'person', 9932,
        'Відомість за період для Лишився Після Відомості: 01.09.2026–30.09.2026.');
DELETE FROM workers WHERE id = 9931;
"""


# Planted at head after c8f2a6d4e193 came back up («Ж-4a»): a second warehouse,
# a material whose 30 lie 20 on the default shelf and 10 on the second, an issue
# to a person, a return from one, and a transfer of 5 as its two legs. Every
# row names its author, so the downgrade has four rows that lose a name, one
# return and two legs to fold.
WAREHOUSES_PLANTED = """
INSERT INTO warehouses (id, name, is_default, is_active) VALUES
    (9941, 'Склад Дільниця', false, true);
INSERT INTO materials (id, name, unit, current_stock) VALUES
    (9942, 'Стрічка Двох Складів', 'м', 30);
INSERT INTO material_stocks (material_id, warehouse_id, quantity) VALUES
    (9942, (SELECT id FROM warehouses WHERE is_default), 20),
    (9942, 9941, 10);
INSERT INTO material_transactions (id, material_id, warehouse_id, amount, tx_type,
    comment, actor_name, counterparty_id, counterparty_name, transfer_group) VALUES
    (9943, 9942, (SELECT id FROM warehouses WHERE is_default), -4, 'OUT', NULL,
        'Комірник Складу', 9002, 'Зварник Отримувач', NULL),
    (9944, 9942, (SELECT id FROM warehouses WHERE is_default), 4, 'RETURN', 'зайве',
        'Комірник Складу', 9002, 'Зварник Отримувач', NULL),
    (9945, 9942, (SELECT id FROM warehouses WHERE is_default), -5, 'TRANSFER', NULL,
        'Комірник Складу', NULL, NULL, '00000000-0000-4000-8000-000000009945'),
    (9946, 9942, 9941, 5, 'TRANSFER', NULL,
        'Комірник Складу', NULL, NULL, '00000000-0000-4000-8000-000000009945');
"""


def main() -> int:
    base_url = os.getenv("DATABASE_URL")
    if not base_url:
        sys.exit("DATABASE_URL is not set")

    backend = _alembic_dir()
    admin_url = psycopg_url(swap_database(base_url, "postgres"))
    scratch_sa_url = swap_database(base_url, SCRATCH_DB)
    scratch_url = psycopg_url(scratch_sa_url)

    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}"')
        conn.execute(f'CREATE DATABASE "{SCRATCH_DB}"')

    try:
        env = {**os.environ, "DATABASE_URL": scratch_sa_url}

        print(f"[1/95] schema at {BEFORE}")
        subprocess.run(
            ["alembic", "upgrade", BEFORE],
            cwd=backend,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )

        print("[2/95] seeding a thoroughly broken database")
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(SEED)

        print(f"[3/95] alembic upgrade {MIDPOINT}")
        subprocess.run(
            ["alembic", "upgrade", MIDPOINT],
            cwd=backend,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )

        print("[4/95] drifting the schema the way production has drifted before")
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(LATE_DAMAGE)

        print(
            f"[5/95] alembic upgrade {ROLES_ARE_DATA}, then a bundle of the director's own"
        )
        subprocess.run(
            ["alembic", "upgrade", ROLES_ARE_DATA],
            cwd=backend,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(DIRECTOR_MADE_BUNDLE)
            conn.execute(DRAFT_STILL_OPEN)
            conn.execute(BATCH_17_DRIFT)
            conn.execute(BATCH_19_DRIFT)
            conn.execute(ARCHIVE_TICKED_BY_HAND)
            conn.execute(RETIRED_BUNDLES_IN_USE)

        print(
            f"[6/95] alembic upgrade {PRINTERS_LANDED}, then a registry somebody emptied, "
            "two office columns somebody added, a journal nobody had a policy for, "
            "trainee posts typed in by hand and rights columns half-installed"
        )
        subprocess.run(
            ["alembic", "upgrade", PRINTERS_LANDED],
            cwd=backend,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(PRINTER_REGISTRY_DAMAGE)
            conn.execute(OFFICE_COLUMNS_BY_HAND)
            conn.execute(JOURNAL_BEFORE_THE_POLICY)
            conn.execute(TRAINEE_POSTS_BY_HAND)
            conn.execute(RIGHTS_BY_HAND)

        print(
            f"[7/95] alembic upgrade {AUDIO_LANDED}, then two audio columns somebody "
            "added by hand and five slots that answer differently"
        )
        subprocess.run(
            ["alembic", "upgrade", AUDIO_LANDED],
            cwd=backend,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(AUDIO_BY_HAND)

        print(
            f"[8/95] alembic upgrade {BEFORE_PAYROLL}, then a rates table somebody "
            "made by hand before the deploy"
        )
        subprocess.run(
            ["alembic", "upgrade", BEFORE_PAYROLL],
            cwd=backend,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(PAYROLL_BY_HAND)

        print(
            f"[9/95] alembic upgrade {BEFORE_UI_SETTINGS}, then a settings table with "
            "a nullable switch and a row belonging to nobody"
        )
        subprocess.run(
            ["alembic", "upgrade", BEFORE_UI_SETTINGS],
            cwd=backend,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(UI_SETTINGS_BY_HAND)

        print(
            f"[10/95] alembic upgrade {BEFORE_EXPORT_SETTINGS}, then an upload schedule "
            "with an empty day in it and a second row, and a post bundle somebody renamed"
        )
        subprocess.run(
            ["alembic", "upgrade", BEFORE_EXPORT_SETTINGS],
            cwd=backend,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(EXPORT_SCHEDULE_BY_HAND)
            conn.execute(POST_LABEL_EDITED_BY_HAND)

        print(
            f"[11/95] alembic upgrade {BEFORE_ENGLISH_CODES}, then a trainee whose five "
            "days straddle two trial flavours — and a census of what payroll would pay"
        )
        subprocess.run(
            ["alembic", "upgrade", BEFORE_ENGLISH_CODES],
            cwd=backend,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        global PRICING_BEFORE
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(TRAINEE_ACROSS_FLAVOURS)
            PRICING_BEFORE = pricing_census(conn)

        print(
            f"[12/95] alembic upgrade {BEFORE_INTERNSHIP_DATES}, then three careers "
            "for the internship-date backfill to read"
        )
        subprocess.run(
            ["alembic", "upgrade", BEFORE_INTERNSHIP_DATES],
            cwd=backend,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(INTERNSHIP_HISTORY)

        print(
            f"[13/95] alembic upgrade {BEFORE_FIRST_PASSWORD_WINDOW}, then four accounts "
            "with no password, only one of which should be handed a grace window"
        )
        subprocess.run(
            ["alembic", "upgrade", BEFORE_FIRST_PASSWORD_WINDOW],
            cwd=backend,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(PASSWORDLESS_MANAGERS)

        print(
            f"[14/95] still at {BEFORE_FIRST_PASSWORD_WINDOW}: eight battery cards whose "
            "weight was typed eight different ways, three of them unreadable"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(WEIGHTS_AS_TYPED)

        print(
            f"[15/95] alembic upgrade {BEFORE_ORG_CHART}, then the shift supervisor "
            "wearing the bundle at the top with a hand-made right in each of his two "
            "overlay arrays, the director beside him under the other job title, and a "
            "stranger already sitting under the code the new bundle wants"
        )
        subprocess.run(
            ["alembic", "upgrade", BEFORE_ORG_CHART],
            cwd=backend,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(SECOND_MAN_ON_THE_TOP_BUNDLE)
            conn.execute(THE_DIRECTOR_HIMSELF)
            conn.execute(STRANGER_UNDER_THE_NEW_CODE)

        # Head is reached twice, because the refusal and the deploy cannot both
        # be true of one database. b6e4d9a2c751 skips the post «Керівник зміни»
        # AND the chair move when it finds a bundle it did not write under
        # `shift_lead`, so a run carrying that row proves nothing about what the
        # plant gets on deploy day, and a run without it never reaches the
        # refusal at all. Pass one is the refusal; then the database is walked
        # back down and the stranger cleared, the way the refusal tells a human
        # to clear it; pass two is the deploy, and it is the one verify() reads.
        # One below head since «Ж-4e»: SEED's two bill-of-material lines name
        # no card, and d6a2f8c4b519 refuses exactly that. The refusal is proved in
        # [31/95], where every such line the older stages plant is in place; the
        # stranger is all this pass is about, and it is all below that revision.
        print(f"[16/95] alembic upgrade {BEFORE_ONE_BOM_KEY}, over the stranger")
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_ONE_BOM_KEY],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the migration stopped at a bundle it is meant to step around.")
            print("Refusing to touch one row is not the same as refusing to deploy.")
            return 1

        print("[17/95] checking what the refusal protected")
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_refusal(conn)

        print(
            f"[18/95] alembic downgrade {BEFORE_ORG_CHART}, then the stranger cleared "
            "by hand and the post typed in by hand — the two things the refusal asks "
            "a human for"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_ORG_CHART],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: a deploy that refused half its work could not be rolled back.")
            print("A migration that only goes one way is one nobody dares run twice.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                conn.execute(
                    "SELECT count(*) FROM roles WHERE code = 'shift_lead'"
                ).fetchone()[0]
                == 1,
                "the rollback left the stranger exactly where it found it. Its DELETE "
                "is guarded on `is_builtin`, a flag only a migration ever writes — "
                "without that guard the upgrade would decline to touch a director's "
                "own row and the downgrade would delete it an hour later",
            )
            conn.execute(STRANGER_CLEARED_BY_HAND)
            conn.execute(POST_TYPED_IN_AND_RETIRED)

        # The org chart is walked separately from the constructor above it, and
        # not folded into one `upgrade head`, for two reasons. The nine cards
        # have to be in the table BEFORE e8b3d5f2a7c4 reads it, or the run
        # proves only that the migration survives an empty catalogue. And with
        # the two runs apart, the «[МІГРАЦІЯ]» lines printed below are the
        # constructor's own — «розібрано на частини», «не вдалося розібрати»,
        # the captured cells — which is the log a director compares against the
        # staging rehearsal before the push to `main`.
        print(
            f"[19/95] alembic upgrade {BEFORE_BATTERY_CONSTRUCTOR}, then nine battery "
            "cards named nine different ways and two specification lines, one of them "
            "naming a card that does not exist, and five people whose rights are not "
            "their bundle's"
        )
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_BATTERY_CONSTRUCTOR],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the org chart could not be reached a second time.")
            print("The battery cards go in on top of it, so nothing after it can run.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(ARTICLES_AS_TYPED)
            conn.execute(OVERLAYS_BEFORE_THE_SPLIT)

        print(
            f"[20/95] alembic upgrade {BEFORE_PRODUCTION_FLOOR}, then a shop floor "
            "somebody started by hand: two settings rows under one id, tables with no key, "
            "a table code in Ukrainian and two that differ by case, six packs with short "
            "serials (one with a wrong check digit, two with no card), two post bundles"
        )
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_PRODUCTION_FLOOR],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the revisions under the scanned shop floor could not be applied.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(PRODUCTION_BY_HAND)

        # The floor is reached twice here too, for the reason [16/95] gives:
        # two packs name no card, which a3f7d1c5e982 refuses outright, and the
        # refusal and the deploy cannot both be true of one database. Pass one
        # must stop with both packs named and leave the floor as it found it;
        # pass two runs after a person has pointed them at their card. Both
        # stop at a3f7d1c5e982 rather than head, so the instructions somebody
        # typed in by hand can go in above the floor and below c6e2a8d4f175.
        print(
            f"[21/95] alembic upgrade {BEFORE_INSTRUCTIONS}, over two packs with no card, "
            "then again"
        )
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_INSTRUCTIONS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        check(
            result.returncode != 0
            and "9788" in result.stderr
            and "9789" in result.stderr
            and "Nothing was applied" in result.stderr,
            "a pack naming no card stops the deploy, and the refusal names both packs: "
            "the card cannot be guessed and the pack cannot be dropped",
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            serial = conn.execute("SELECT serial FROM battery_units WHERE id = 9794").fetchone()[0]
            check(
                version == BEFORE_PRODUCTION_FLOOR and serial == "100016",
                "and the refused run left nothing behind: still at e3a9f6c1b724, the hand "
                "serials unpadded",
            )
            conn.execute(PACKS_GIVEN_THEIR_CARD)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_INSTRUCTIONS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the migration could not be applied to a damaged database.")
            print("On the plant's server that is the backend refusing to start.")
            return 1

        print(
            "[22/95] four instructions somebody typed in by hand - one addressed to nobody "
            "under a blank title, one nameless on a card, one on a card that does not "
            f"exist, one filed properly -- then alembic upgrade {BEFORE_STATION_PIN}"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(INSTRUCTIONS_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_STATION_PIN],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the instructions could not be adopted from a hand-made table.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        instructions_log = result.stdout

        # The instructions stop one revision short of head so the table PIN
        # somebody added by hand can go in above them and below e7b3c9d5a216.
        print(
            "[23/95] a table PIN started by hand - a hash with no date, a date with no "
            "hash, the digits in clear, one done properly -- then alembic upgrade "
            f"{BEFORE_SKIP_RANGE}"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(STATION_PIN_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_SKIP_RANGE],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the table PIN could not be adopted from hand-made columns.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        station_pin_log = result.stdout

        # Batch «К» from here, one stage per migration in the chain order, each
        # planting its own hand-made damage one revision short of the next.
        print(
            "[24/95] a Drive pause end added by hand as text, typed before its start "
            f"-- then alembic upgrade {BEFORE_RETENTION}"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(EXPORT_PAUSE_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_RETENTION],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the Drive pause could not be adopted from a hand-made column.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        skip_range_log = result.stdout

        print(
            "[25/95] a retention row started by hand - a second row, a TEXT column, an "
            "empty window, one under its floor and one over its ceiling -- then alembic "
            f"upgrade {BEFORE_WORKER_UI_TOGGLES}"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(RETENTION_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_WORKER_UI_TOGGLES],
            cwd=backend,
            env={k: v for k, v in env.items() if k != "SHIFT_RETENTION_DAYS"},
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the retention row could not be adopted from a hand-made table.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        retention_log = result.stdout
        # Read here rather than at [32/95]: since «Ш-5» head has no
        # `retention_settings` -- b9d4e2a7c813 carries it into `retention_windows`.
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_retention(conn, retention_log)

        print(
            "[26/95] the roster's two list switches added by hand - one TEXT holding "
            "«ні» and a word nobody can read, one with a NULL -- then alembic upgrade "
            f"{BEFORE_SLOT_TEMPO}"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(UI_TOGGLES_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_SLOT_TEMPO],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the list switches could not be adopted from hand-made columns.")
            print("On the plant's server that is the backend refusing to start.")
            return 1

        print(
            "[27/95] a per-announcement tempo added by hand as text - one past the "
            "ceiling, one under the floor, one a word nobody can read -- then alembic "
            f"upgrade {BEFORE_ARCHIVE_REASON}"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(SLOT_TEMPO_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_ARCHIVE_REASON],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the per-slot tempo could not be adopted from a hand-made column.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        slot_tempo_log = result.stdout

        print(
            "[28/95] an archive reason and a trial result added by hand - two words "
            "typed in Ukrainian, a reason on somebody who works here, a word neither "
            f"column knows -- then alembic upgrade {BEFORE_NOTIFICATION_PREFS}"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(ARCHIVE_REASON_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_NOTIFICATION_PREFS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the archive reason could not be adopted from hand-made columns.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        archive_reason_log = result.stdout

        print(
            "[29/95] a notification table started by hand - no key, one person saved "
            "twice, a mode nothing recognises, a list typed as a string, a row for "
            f"nobody -- then alembic upgrade {BEFORE_VIEW_AS_OTHER}"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(NOTIFICATION_PREFS_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_VIEW_AS_OTHER],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the notification preferences could not be adopted by hand.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        notification_prefs_log = result.stdout

        print(
            "[30/95] the right to see the site as somebody else already ticked onto a "
            "bundle of the director's own, granted to one person by hand and refused to "
            f"another -- then alembic upgrade {BEFORE_ONE_BOM_KEY}"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(VIEW_AS_OTHER_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_ONE_BOM_KEY],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the right to see the site as somebody else could not be seeded.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        view_as_other_log = result.stdout

        # «Ж-4e» over every bill-of-material line the older stages left without a
        # card: SEED's «6СТ-190» and «6СТ-100», the constructor's
        # «PRO-ЗНИКЛА-КАРТКА», and one planted here that two cards answer to once
        # the case is ignored. Pass one must refuse with all four named and leave
        # the database exactly as it found it; then a person points each line at
        # its card -- what the refusal asks for -- and pass two is the deploy,
        # the one verify() reads.
        print(
            "[31/95] alembic upgrade head over four bill-of-material lines that name no "
            "card -- refused, nothing changed -- then each pointed at its card by hand, "
            "and alembic upgrade head"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(BOM_LINE_TWO_CARDS_ANSWER)
            check(
                conn.execute("SELECT battery_id FROM battery_specs WHERE id = 9811").fetchone()[0]
                is None
                and conn.execute(
                    "SELECT battery_name FROM battery_specs WHERE id = 9811"
                ).fetchone()[0]
                == "PRO-ЗНИКЛА-КАРТКА",
                "the line naming a card that does not exist came through «Ж-1» unlinked, "
                "undeleted and spelled the way it was typed: a row nobody can explain is a "
                "question for a director, and «Ж-4e» asks it before it deploys",
            )
            lines_before = bom_lines(conn)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        check(
            result.returncode != 0
            and "[МІГРАЦІЯ] 4 специфікації без відповідної батареї:" in result.stderr
            and all(
                f"«{name}»" in result.stderr
                for name in ("6СТ-190", "6СТ-100", "PRO-ЗНИКЛА-КАРТКА", BOM_LINE_TWO_CARDS)
            )
            and "Нічого не змінено." in result.stderr,
            "a line naming no card stops the deploy, and the refusal counts and names all "
            "four: the card cannot be guessed, and the line is the plant's own paperwork",
        )
        check(
            f"специфікація #9812 «{BOM_LINE_TWO_CARDS}» підходить до кількох карток: "
            "«PRO-6S3P-21700-EVE50E-01», «pro-6s3p-21700-eve50e-01» — оберіть одну"
            in result.stdout,
            "and the line two cards answer to is printed with both of them, not settled "
            "by picking one",
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            check(
                version == BEFORE_ONE_BOM_KEY and bom_lines(conn) == lines_before,
                "and the refused run left nothing behind: still at c8f2a6d4e193, "
                "`battery_name` in place, every line exactly as it was",
            )
            conn.execute(BOM_LINES_GIVEN_THEIR_CARD)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the bill of material could not be given one key, though every")
            print("line had been pointed at its card. On the plant's server that is the")
            print("backend refusing to start.")
            return 1
        one_bom_key_log = result.stdout

        print("[32/95] checking what it did")
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            # First: it puts the export row back the way verify() expects it.
            verify_skip_range(conn, skip_range_log)
            verify_retention_windows_at_head(conn)
            verify_worker_ui_toggles(conn)
            verify_slot_tempo(conn, slot_tempo_log)
            verify_archive_reason(conn, archive_reason_log)
            verify_notification_prefs(conn, notification_prefs_log)
            verify_view_as_other(conn, view_as_other_log)
            verify(conn)
            verify_one_bom_key(conn, one_bom_key_log)
            verify_production_floor(conn)
            verify_instructions(conn, instructions_log)
            verify_station_pin(conn, station_pin_log)

        # c7e3a1d9b620 is a data migration over rows every other stage has
        # already left at head, so this one goes down before it goes up: the
        # two `alembic upgrade head` calls above have run it twice already, and
        # a fixture that assumed rank 0 would be describing a database nobody
        # has. Down to f1b3c5e7a802 -- which is this file's own downgrade,
        # rehearsed before the fixture is planted rather than after -- then the
        # hand-made shapes, then up.
        print(
            f"[33/95] alembic downgrade {BEFORE_RANKS_FOLLOW_THE_POST}, then a group "
            "leader's post base a director left at rank 2 with a right of his own on "
            "it, five people around it -- then alembic upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_RANKS_FOLLOW_THE_POST],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: c7e3a1d9b620 could not be taken back down over its own work.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(RANKS_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the group leader could not be seated on the post's own base.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        ranks_log = result.stdout
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_ranks_follow_the_post(conn, ranks_log)

        with psycopg.connect(scratch_url, autocommit=True) as conn:
            # The person somebody had already seated on the base from the
            # dossier steps off BEFORE the rollback: while he stands there the
            # downgrade keeps the rights where they are -- a rollback never
            # strips rights from under a live person -- and that branch is
            # pinned in pytest. Here the other branch is the one read.
            conn.execute("UPDATE workers SET system_role = 'worker' WHERE id = 9793")
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_RANKS_FOLLOW_THE_POST],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "c7e3a1d9b620 comes back down over a seated group leader")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_ranks_follow_the_post_downgrade(conn)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached again after the rank rehearsal.")
            return 1

        # Still at head. c4d7e9a2f318 adds a table and nothing else, so there
        # is no repair to rehearse and no earlier revision to damage -- what
        # there is instead is eight rules that have never met a row. They meet
        # eleven here.
        print(
            "[34/95] a battery card, a cell and a material at head, then every media "
            "row the catalogue must refuse and the four it must accept"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(CATALOG_MEDIA_OWNERS)
            verify_catalog_media(conn)

        # Still at head, and the same shape of stage as [34/95] above:
        # d5c9b3e7a142 adds three columns to a table that already exists, so
        # there is no earlier revision to damage and no repair to rehearse.
        # What there is instead is three rules that have never met a row, and
        # a fourth that was rewritten to cover a seventh column -- the one
        # thing in this migration that can silently stop biting.
        print(
            "[35/95] a battery card at head, then every bench fact the card must "
            "refuse and the three it must accept"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(BENCH_FACT_CARD)
            verify_bench_facts(conn)

        # d4f8b2c6e910 is the newest link, so like [33/95] it goes down before
        # it goes up: the upgrades above have already run it, and a fixture that
        # assumed the columns were absent would be describing a database nobody
        # has. Down to c7e3a1d9b620 -- its own downgrade, rehearsed here rather
        # than only at the end -- then the hand-made shapes, then up.
        print(
            f"[36/95] alembic downgrade {BEFORE_STATION_PRINTERS}, then a station "
            "printer started by hand: a transport nobody can read, five agent rows "
            "and a table pointing at a printer that is gone -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_STATION_PRINTERS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: d4f8b2c6e910 could not be taken back down over its own work.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(STATION_PRINTERS_BY_HAND)
        # Up to d4f8b2c6e910 itself and read there: from c6e2a9d4f871 on, the
        # agent row no longer points at its printer, and the rules this stage
        # pins («a second agent for one printer is refused») are that
        # revision's, not head's. Then the rest of the chain.
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_PRINTER_CONDITION],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the station printers could not be adopted.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_station_printers(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the station printers rehearsal.")
            return 1

        # f2c6a4e8b1d3 is the newest link now, so the same shape again: down
        # over its own work, the hand-made states, up. Then one more round trip
        # with a tablet run standing in the log, because «tablet» is a word the
        # old CHECK refuses -- the downgrade either reads it as something the
        # old set admits or it stops a rollback at half past six.
        print(
            f"[37/95] alembic downgrade {BEFORE_PRINTER_CONDITION}, then a printer "
            "state typed by hand: a literal from the withdrawn batch «Н», a state "
            "with no time and a time with no state -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_PRINTER_CONDITION],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: f2c6a4e8b1d3 could not be taken back down over its own work.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(PRINTER_CONDITION_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the printer state could not be adopted.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_printer_condition(conn, result.stdout)
            conn.execute(TABLET_RUN_AT_HEAD)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_PRINTER_CONDITION],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "f2c6a4e8b1d3 comes back down over a run printed from a tablet")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_printer_condition_downgrade(conn)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached again after the state rehearsal.")
            return 1

        # b5d9a2c7e134 is the newest link now, so the same shape once more:
        # down over its own work, the restriction and the reasons somebody typed
        # by hand, up. Then one more round trip with a table switched off under
        # a person, because «retired» is a word the old CHECK refuses -- the
        # downgrade either reads it as something the old set admits or it stops
        # a rollback at half past six.
        print(
            f"[38/95] alembic downgrade {BEFORE_TABLE_ACCESS}, then a restriction "
            "typed by hand: a column carrying a default nobody wants, an empty list "
            "where NULL is the only spelling, and a release reason written with the "
            "CHECK off -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_TABLE_ACCESS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: b5d9a2c7e134 could not be taken back down over its own work.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(TABLE_ACCESS_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the table restrictions could not be adopted.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_table_access(conn, result.stdout)
            conn.execute(RETIRED_AT_HEAD)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_TABLE_ACCESS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(
                False,
                "b5d9a2c7e134 comes back down over a table switched off under a person",
            )
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_table_access_downgrade(conn)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached again after the access rehearsal.")
            return 1

        # The last rehearsal before the floor is taken apart, and the one that
        # changes what every scan on the plant means.
        print(
            f"[39/95] alembic downgrade {BEFORE_PRINTED_BLANK}, then a bench that "
            "printed ahead of itself: labels nobody scanned, a pack with a weld on "
            "it, two assembly scans typed onto one pass, half a discard and a stage "
            "nobody can read -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_PRINTED_BLANK],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: e4c9a7b2f150 could not be taken back down over its own work.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(PRINTED_BLANK_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the printed labels could not be told apart from packs.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_printed_blank(conn, result.stdout)
        refusal = subprocess.run(
            ["alembic", "downgrade", BEFORE_PRINTED_BLANK],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        check(
            refusal.returncode != 0
            and "ALLOW_LOSSY_DOWNGRADE" in (refusal.stdout + refusal.stderr),
            "a rollback that would delete assembly scans stops by itself and names the switch "
            "that overrides it -- those scans are the only record that a person held the pack",
        )
        lossy = dict(env, ALLOW_LOSSY_DOWNGRADE="1")
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_PRINTED_BLANK],
            cwd=backend,
            env=lossy,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(
                False,
                "e4c9a7b2f150 comes back down once the loss is accepted out loud",
            )
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_printed_blank_downgrade(conn)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the printed-label rehearsal.")
            return 1

        # The dictionary's own rehearsal: who may assign a post, what a bundle
        # opens in the panel, and which group a post is in.
        print(
            f"[40/95] alembic downgrade {BEFORE_POSTS_AND_SECTIONS}, then a dictionary "
            "somebody had started sorting by hand: an emptied section list, a group "
            "nobody has heard of, a default post outside any group and two inside one "
            "-- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_POSTS_AND_SECTIONS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: a7d2e9c4b163 could not be taken back down over its own work.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(POSTS_AND_SECTIONS_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the posts could not be grouped and the sections could not be set.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_posts_and_sections(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_POSTS_AND_SECTIONS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "a7d2e9c4b163 comes back down over a dictionary it has grouped")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_posts_and_sections_downgrade(conn)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the dictionary rehearsal.")
            return 1

        # The floor's extras: who seated whom, the idle threshold, a card's
        # sticker, the read-stamp and a catalogue file's state. The upgrade
        # stops at c3f8b1d6e295 itself: the file left «failed» is this stage's
        # own evidence, and b7e3d9a2c614 refuses any file that is not confirmed
        # (rehearsed at [47/95]). The final upgrade to head passes, because
        # c3f8b1d6e295's second run backfills every row as «confirmed».
        print(
            f"[41/95] alembic downgrade {BEFORE_FLOOR_EXTRAS}, then five columns "
            "somebody had added by hand: a seating by nobody, a threshold of ten minutes, "
            "a sticker size nobody has heard of, a file with an unreadable state and half "
            f"a stamp, a stamp on a failed job -- then upgrade {BEFORE_MERGE_SETTINGS}"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_FLOOR_EXTRAS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: c3f8b1d6e295 could not be taken back down over its own work.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(FLOOR_EXTRAS_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_MERGE_SETTINGS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the floor's extras could not be added over a hand-started schema.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_floor_extras(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_FLOOR_EXTRAS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "c3f8b1d6e295 comes back down over the five columns it added")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_floor_extras_downgrade(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the floor's extras rehearsal.")
            return 1

        # The rule a disputed day is settled by, out of code and into one row.
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_merge_settings_seed(conn)
        print(
            f"[42/95] alembic downgrade {BEFORE_MERGE_SETTINGS}, then a merge table somebody "
            "had started by hand: two rows, an hours rule in words, an order that names one "
            "reason twice -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_MERGE_SETTINGS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: d9a4c7e2f318 could not be taken back down over its own row.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(MERGE_SETTINGS_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the merge rule could not be adopted over a hand-started table.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_merge_settings(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_MERGE_SETTINGS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "d9a4c7e2f318 comes back down over the rule the director changed")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_merge_settings_downgrade(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the merge rule rehearsal.")
            return 1

        # The hall plan, a drawing of its own («О-5»).
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_canvas_documents_seed(conn)
        print(
            f"[43/95] alembic downgrade {BEFORE_CANVAS_DOCUMENTS}, then a drawings table "
            "somebody had started by hand: the hall twice, a drawing that is not a list, a "
            "version of zero, a Cyrillic key -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_CANVAS_DOCUMENTS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: b8e4f1a6c357 could not be taken back down over its own empty hall.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(CANVAS_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the hall plan could not be adopted over a hand-started table.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_canvas_documents(conn, result.stdout)
            conn.execute(CANVAS_DRAWN)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_CANVAS_DOCUMENTS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "b8e4f1a6c357 comes back down over a hall the owner had drawn")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_canvas_documents_downgrade(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the hall plan rehearsal.")
            return 1

        # The station PC as the row, and every device on it («С-2»).
        print(
            f"[44/95] alembic downgrade {BEFORE_STATION_DEVICES}, then a PC link typed "
            "into the printers in words, a server printer with an agent beside it and a "
            "device table started by hand -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_STATION_DEVICES],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: c6e2a9d4f871 could not be taken back down over its own empty tables.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(STATION_DEVICES_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the station devices could not be adopted over a hand-started table.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_station_devices(conn, result.stdout)
            conn.execute(STATION_DEVICES_AT_HEAD)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_STATION_DEVICES],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "c6e2a9d4f871 comes back down over a PC with two printers and a name")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_station_devices_downgrade(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the station devices rehearsal.")
            return 1

        # The orders from Dnipro and the partner's post («У-M»).
        print(
            f"[45/95] alembic downgrade {BEFORE_ORDERS}, then an order stub whose states "
            "were typed in words, a partner's flag typed as text and the order's three "
            "tables started by hand -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_ORDERS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: e5b8c2f7a931 could not be taken back down over its own empty tables.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(ORDERS_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the orders could not be adopted over a hand-started stub and tables.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_orders(conn, result.stdout)
            conn.execute(ORDERS_AT_HEAD)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_ORDERS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "e5b8c2f7a931 comes back down over an order with rows and a wearer")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_orders_downgrade(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the orders rehearsal.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(ORDERS_CLEARED)

        # The table tablets, today the printer on the network («Т-M», «Т-3»).
        print(
            f"[46/95] alembic downgrade {BEFORE_TABLE_TABLETS}, then an address column "
            "started by hand as text and five network and USB cards typed around it, a "
            "badge table started by hand and three PIN sessions -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_TABLE_TABLETS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: a8d3f1c6e529 could not be taken back down over an empty column.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(TABLE_TABLETS_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the network printer could not be adopted over a hand-started column.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_table_tablets(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_TABLE_TABLETS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "a8d3f1c6e529 comes back down over a network printer")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_table_tablets_downgrade(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the network printer rehearsal.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(TABLE_TABLETS_CLEARED)

        # A large 3D model's own queue («Р-25»), and the state column it retires.
        print(
            f"[47/95] alembic downgrade {BEFORE_MODEL_JOBS}, then a photo left «queued» "
            "(the upgrade must refuse it), then a jobs table started by hand with eleven "
            "uploads a hand-written queue collects -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_MODEL_JOBS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: b7e3d9a2c614 could not be taken back down over a stored model.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(MODEL_JOBS_PENDING_FILE)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        check(
            result.returncode != 0
            and "Файлів каталогу не в стані «confirmed»: 1" in result.stdout
            and "файл(ів) каталогу не підтверджено" in result.stderr,
            "a file still waiting for its confirmation stops the upgrade with the count: the "
            "revision that removes the state does not decide whether the floor sees that file",
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
                == BEFORE_MODEL_JOBS
                and conn.execute(
                    "SELECT to_regclass('public.catalog_media_jobs') IS NULL"
                ).fetchone()[0],
                "and the refusal leaves the database where it stood: the old revision, no queue",
            )
            conn.execute(MODEL_JOBS_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the model queue could not be built over a hand-started table.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_model_jobs(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_MODEL_JOBS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "b7e3d9a2c614 comes back down over a queue with a ready job in it")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_model_jobs_downgrade(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the model queue rehearsal.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(MODEL_JOBS_CLEARED)

        # «Керівник зміни» as the director one rung lower, and «who leads
        # whom» split off view_all_logs («Х-M»). Data only, so the stage plants
        # rows at the revision below and reads what the upgrade made of them.
        print(
            f"[48/95] alembic downgrade {BEFORE_SUPERVISOR_RIGHTS}, then a right ticked by hand, "
            "a bundle built on view_all_logs and five cards -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_SUPERVISOR_RIGHTS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: d4a8f2c6e917 could not be taken back down over the two new rights.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(SUPERVISOR_RIGHTS_BY_HAND)
            before = supervisor_rights_census(conn)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the shift lead's rights could not be seeded over a hand-ticked one.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            new_rows = verify_supervisor_rights(conn, result.stdout, before)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_SUPERVISOR_RIGHTS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "d4a8f2c6e917 comes back down over the bundles and cards it changed")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_supervisor_rights_downgrade(conn, result.stdout, new_rows)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the shift lead's rehearsal.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(SUPERVISOR_RIGHTS_CLEARED)

        # The label editor's versions («П-9»): a table of its own, adopted from
        # one started by hand, and counted on the way back down.
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_label_layouts_seed(conn)
        print(
            f"[49/95] alembic downgrade {BEFORE_LABEL_LAYOUTS}, then a versions table somebody "
            "had started by hand: a version written twice, two printing at once, a Cyrillic "
            "kind, a roll of zero and one in words, a template that is not a list -- "
            "then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_LABEL_LAYOUTS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: e6b2c9f4a713 could not be taken back down over its own empty table.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(LABEL_LAYOUTS_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the label layouts could not be adopted over a hand-started table.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_label_layouts(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_LABEL_LAYOUTS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "e6b2c9f4a713 comes back down over the versions somebody saved")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_label_layouts_downgrade(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the label layouts rehearsal.")
            return 1

        # «Ш-5»: the session window carried down into `retention_settings` and
        # back up into its row, then a windows table started by hand adopted.
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute("UPDATE retention_windows SET days = 60 WHERE kind = 'sessions'")
        print(
            f"[50/95] alembic downgrade {BEFORE_RETENTION_WINDOWS} with a 60-day session "
            "window, then a windows table somebody had started by hand: a text window, a "
            "word, a zero, a business window nobody chose, a twin, a row with no kind, an "
            "author who does not exist, a key on another column -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_RETENTION_WINDOWS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: b9d4e2a7c813 could not be taken back down over its seeded rows.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_retention_windows_carried_down(conn)
            conn.execute(RETENTION_WINDOWS_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the retention windows could not be adopted over a hand-made table.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_retention_windows(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_RETENTION_WINDOWS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "b9d4e2a7c813 comes back down over the windows it adopted")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_retention_windows_downgrade(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the retention windows rehearsal.")
            return 1

        # «Ш-6»: what the director voids, kept -- down over an empty table, then
        # a voided table, a text stamp and a three-word CHECK started by hand.
        print(
            f"[51/95] alembic downgrade {BEFORE_VOIDED_HISTORY}, then a voided-marks table "
            "somebody had started by hand with a text audit (one not JSON, one not a list, "
            "one with no reason), payouts.voided_at as text (a date, a word, nothing), the "
            "archive CHECK already holding 'duplicate', a duplicate stored as NULL -- then "
            "upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_VOIDED_HISTORY],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: f3a8c6d2e914 could not be taken back down over its own empty table.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_voided_history_downgrade(conn)
            conn.execute(VOIDED_HISTORY_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the voided history could not be adopted over what was made by hand.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_voided_history(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_VOIDED_HISTORY],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "f3a8c6d2e914 comes back down over the voided rows it adopted")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_voided_history_downgrade(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the voided history rehearsal.")
            return 1

        # «Щ»: the salary rates as a list -- down over the seeded rows, then the
        # office's pair, a rates table started by hand and two high posts.
        print(
            f"[52/95] alembic downgrade {BEFORE_PAY_RATES}, then the office's pair at "
            "205/165, a rates table somebody had started by hand (one name in two cases, "
            "one with no name), a retired high-rate post, an old receipt and an old "
            "workbook row -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_PAY_RATES],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: c5e8a2f4d716 could not be taken back down over its seeded rates.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_pay_rates_downgrade(conn)
            conn.execute(PAY_RATES_BY_HAND)
            receipts_before = pay_rates_receipts(conn)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the rates list could not be built over what was made by hand.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_pay_rates(conn, result.stdout, receipts_before)
            # Two receipts written the «Щ» way, with no pair: the downgrade
            # has to give each one back, or `ck_payouts_rates` refuses it.
            conn.execute(NULL_PAIR_RECEIPTS)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_PAY_RATES],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "c5e8a2f4d716 comes back down over the rates it built")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_pay_rates_downgrade(conn, result.stdout)
                verify_null_pair_receipts_downgrade(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the rates list rehearsal.")
            return 1

        # «ХК-1»: the Hik-Connect mirror -- down over its own empty tables, up,
        # one row in every state and the switch on, down over them, up again.
        print(
            f"[53/95] alembic downgrade {BEFORE_HIK_CONNECT} over the empty Hik-Connect "
            "tables, upgrade head, then one mirror row in each of the seven states and the "
            "switch on -- the constraints refuse, the downgrade counts them -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_HIK_CONNECT],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: d7c3a9e5f182 could not be taken back down over its own empty tables.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_hik_connect_downgrade(conn, result.stdout, planted=False)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the Hik-Connect tables could not be created.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_hik_connect(conn, result.stdout)
            conn.execute(HIK_CONNECT_PLANTED)
            verify_hik_connect_refusals(conn)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_HIK_CONNECT],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "d7c3a9e5f182 comes back down over a row in every state")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_hik_connect_downgrade(conn, result.stdout, planted=True)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the Hik-Connect rehearsal.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                conn.execute("SELECT count(*) FROM hik_persons").fetchone()[0] == 0
                and conn.execute("SELECT count(*) FROM hik_settings").fetchone()[0] == 0,
                "and back up the mirror starts empty: the portal is read again, not remembered",
            )

        # «Э»: the trainee stage -- down over the seeded default, then a
        # `trainee_days` and an `extended_days` added by hand, then up; then an
        # extended row and a zero-day row at head, and the lossy way down.
        print(
            f"[54/95] alembic downgrade {BEFORE_TRAINEE_STAGE}, then a trainee_days column "
            "somebody had added by hand (NULL everywhere, one post at 99, one at 7) and an "
            "extended_days holding 99 on an open question -- then upgrade head; then an "
            "extended row and a zero-day row at head, and down again"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_TRAINEE_STAGE],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: a4c7e2f9b318 could not be taken back down over its own default.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_trainee_stage_downgrade(conn)
            conn.execute(TRAINEE_STAGE_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the trainee stage could not be built over what was made by hand.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_trainee_stage(conn, result.stdout)
            conn.execute(TRAINEE_STAGE_AT_HEAD)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_TRAINEE_STAGE],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "a4c7e2f9b318 comes back down over an extended row and a zero-day row")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_trainee_stage_downgrade(conn, result.stdout)
                conn.execute(TRAINEE_STAGE_PROBES_OUT)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the trainee stage rehearsal.")
            return 1

        # «ХК-6» / «ХК-7»: the door's events and the plant's breaks -- down over
        # the seeded breaks, up, an event with no person, an unparsed one and a
        # retired break planted, down over them, up again.
        print(
            f"[55/95] alembic downgrade {BEFORE_DOOR_EVENTS} over the seeded breaks, upgrade "
            "head, then an event with no person, an unparsed one and a retired break -- the "
            "constraints refuse, the downgrade counts them -- then upgrade head"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_DOOR_EVENTS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: f4b7d2e9a516 could not be taken back down over its seeded breaks.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_door_events_downgrade(conn, result.stdout, planted=False)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the door's tables could not be created.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_door_events(conn, result.stdout)
            conn.execute(DOOR_EVENTS_PLANTED)
            verify_door_events_refusals(conn)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_DOOR_EVENTS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "f4b7d2e9a516 comes back down over an event of every kind")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_door_events_downgrade(conn, result.stdout, planted=True)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the door's rehearsal.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                conn.execute("SELECT count(*) FROM door_events").fetchone()[0] == 0
                and conn.execute("SELECT count(*) FROM work_breaks").fetchone()[0] == 6,
                "and back up the events start empty and the six breaks are seeded again",
            )

        # «Ж-6»: what kind of payroll run, and which person it was for -- down
        # over the plant's workbook runs alone, up, two person runs planted and
        # one person deleted, down over them, up again with the kind read back.
        print(
            f"[56/95] alembic downgrade {BEFORE_SALARY_RUN_WORKER} over the workbook runs, "
            "upgrade head, then two person sheets and one of the two people deleted -- "
            "the run keeps its kind, its person NULL, off the workbook list; the downgrade "
            "counts them -- then upgrade head, the kind read back from the note"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_SALARY_RUN_WORKER],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: b3e8d1f4a627 could not be taken back down over the workbook runs.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_salary_run_worker_downgrade(conn, result.stdout, planted=False)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the person column could not be added to the payroll runs.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_salary_run_worker(conn, result.stdout)
            conn.execute(SALARY_RUN_WORKER_PLANTED)
            check(
                conn.execute(
                    "SELECT worker_id IS NULL FROM salary_report_runs WHERE id = 9933"
                ).fetchone()[0]
                and conn.execute(
                    "SELECT worker_id FROM salary_report_runs WHERE id = 9934"
                ).fetchone()[0]
                == 9932,
                "a deleted person leaves his run behind with no person; the other keeps his",
            )
            check(
                conn.execute(
                    "SELECT count(*) FROM salary_report_runs "
                    "WHERE id IN (9933, 9934) AND kind = 'person'"
                ).fetchone()[0]
                == 2,
                "and both runs stay a person's -- the one with no person left included",
            )
            check(
                conn.execute(
                    "SELECT count(*) FROM salary_report_runs "
                    "WHERE id IN (9933, 9934) AND kind = 'workbook'"
                ).fetchone()[0]
                == 0,
                "so neither reads as the plant's workbook on the run list in «Оплати»",
            )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_SALARY_RUN_WORKER],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: b3e8d1f4a627 could not be taken back down over the person runs.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_salary_run_worker_downgrade(conn, result.stdout, planted=True)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the person runs' rehearsal.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                conn.execute(
                    "SELECT count(*) FROM salary_report_runs WHERE worker_id IS NOT NULL"
                ).fetchone()[0]
                == 0,
                "and back up every run, the two person runs included, starts with no person",
            )
            check(
                conn.execute(
                    "SELECT count(*) FROM salary_report_runs "
                    "WHERE id IN (9933, 9934) AND kind = 'person'"
                ).fetchone()[0]
                == 2
                and conn.execute(
                    "SELECT count(*) FROM salary_report_runs WHERE kind = 'person'"
                ).fetchone()[0]
                == 2,
                "but the two person sheets are a person's again, read back from their notes",
            )
            check(
                "відомостей однієї особи, упізнаних за приміткою: 2" in result.stdout,
                "and the log counts the two it read back",
            )
            conn.execute("DELETE FROM salary_report_runs WHERE id IN (9933, 9934)")
            conn.execute("DELETE FROM workers WHERE id = 9932")

        # «Ж-4a»: several warehouses -- down over the plant's ledger alone, up,
        # a split shelf, a return and a transfer planted, down over them (the
        # folds counted), up again.
        print(
            f"[57/95] alembic downgrade {BEFORE_WAREHOUSES} over the plant's ledger, upgrade "
            "head, then a second warehouse, a split shelf, an issue and a return naming "
            "people and a transfer pair -- the downgrade folds them into receipts and "
            "issues and counts them -- then upgrade head, every total on «Склад 1» again"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_WAREHOUSES],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: c8f2a6d4e193 could not be taken back down over the plant's ledger.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_warehouses_downgrade(conn, result.stdout, planted=False)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the warehouses could not be added over the plant's materials.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_warehouses(conn, result.stdout)
            conn.execute(WAREHOUSES_PLANTED)
            check(
                conn.execute(
                    "SELECT m.current_stock = sum(s.quantity) FROM materials m "
                    "JOIN material_stocks s ON s.material_id = m.id WHERE m.id = 9942 "
                    "GROUP BY m.current_stock"
                ).fetchone()[0],
                "the planted material's two shelves add up to its total",
            )
            check(
                refused(
                    conn,
                    "DELETE FROM warehouses WHERE id = 9941",
                ),
                "a warehouse with a shelf and a history is never deleted "
                "(fk_material_stocks_warehouse, fk_material_transactions_warehouse)",
            )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_WAREHOUSES],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: c8f2a6d4e193 could not be taken back down over a return and a transfer.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_warehouses_downgrade(conn, result.stdout, planted=True)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the warehouses' rehearsal.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                conn.execute(
                    "SELECT quantity FROM material_stocks s JOIN warehouses w "
                    "ON w.id = s.warehouse_id WHERE s.material_id = 9942 AND w.is_default"
                ).fetchone()[0]
                == 30
                and conn.execute("SELECT count(*) FROM warehouses").fetchone()[0] == 1,
                "and back up the split is gone, as the downgrade said: the whole 30 lie "
                "on «Склад 1», the only warehouse",
            )
            check(
                conn.execute(
                    "SELECT count(*) FROM material_transactions "
                    "WHERE id BETWEEN 9943 AND 9946 AND actor_name = '—' "
                    "AND counterparty_name IS NULL AND tx_type IN ('IN', 'OUT')"
                ).fetchone()[0]
                == 4,
                "while the four rows stay, receipts and issues by «—»",
            )
            conn.execute("DELETE FROM material_transactions WHERE id BETWEEN 9943 AND 9946")
            conn.execute("DELETE FROM materials WHERE id = 9942")

        # «Ж-4e»: the repair itself. Down over the linked lines (each gets its
        # card's name back), legacy lines planted the way the warehouse screen and
        # a hand in psql left them plus one naming no card (refused, nothing
        # changed), that one removed, up (linked by the exact name and by the
        # trimmed and lower-cased one, two pairs folded and printed), down and up
        # again over lines that all have their card.
        print(
            f"[58/95] alembic downgrade {BEFORE_ONE_BOM_KEY} over the linked lines, then "
            "lines with no card id -- by the exact name, by the name in another case and "
            "spacing, two pairs that land on one card and material -- and one naming no "
            "card: upgrade head refused, nothing changed; that line removed, upgrade head; "
            "down and up again"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_ONE_BOM_KEY],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: d6a2f8c4b519 could not be taken back down over the linked lines.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_one_bom_key_downgrade(conn, result.stdout)
            conn.execute(BOM_LINES_AS_TYPED)
            lines_before = bom_lines(conn)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        check(
            result.returncode != 0
            and "[МІГРАЦІЯ] 2 специфікації без відповідної батареї: " in result.stderr
            and "«PRO-НЕМАЄ-ТАКОЇ-КАРТКИ»" in result.stderr
            and "«PRO-ПЕРЕЙМЕНОВАНА-І-ЗНИКЛА»" in result.stderr
            and "Нічого не змінено." in result.stderr
            and "специфікація #9837 «PRO-НЕМАЄ-ТАКОЇ-КАРТКИ» — картки з такою назвою немає"
            in result.stdout
            and "специфікація #9839 «PRO-ПЕРЕЙМЕНОВАНА-І-ЗНИКЛА» — картки з такою назвою "
            "немає" in result.stdout,
            "a line naming no card, and one under a former name whose card is gone, "
            "still stop the deploy among eight that could be linked, counted and named",
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            check(
                version == BEFORE_ONE_BOM_KEY and bom_lines(conn) == lines_before,
                "and nothing was written before the refusal: no line linked, no duplicate "
                "folded, `battery_name` in place",
            )
            conn.execute("DELETE FROM battery_specs WHERE id IN (9837, 9839)")
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the legacy bill-of-material lines could not be given their card.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_one_bom_key_repairs(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_ONE_BOM_KEY],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: d6a2f8c4b519 could not be taken back down over the repaired lines.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_one_bom_key_downgrade(conn, result.stdout, planted=True)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: head could not be reached after the bill of material's rehearsal.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "прив'язано за назвою 0, без урахування регістру й пробілів 0, за колишньою "
                "назвою 0, дублів прибрано 0" in result.stdout
                and conn.execute(
                    "SELECT count(*) FROM battery_specs WHERE id BETWEEN 9830 AND 9838"
                ).fetchone()[0]
                == 6,
                "and the second pass over lines that all have their card links nothing and "
                "folds nothing: the six survivors are still six",
            )
            conn.execute("DELETE FROM battery_specs WHERE id BETWEEN 9830 AND 9838")
            conn.execute("DELETE FROM battery_renames WHERE id IN (9861, 9862)")

        # «И-5b» (e3b7c9d2a614): down over a plain head, two people archived
        # before the registry existed, up; then a filled registry at head, down
        # again (counted, the journal folded, the right stripped from bundles and
        # from personal arrays), and up a last time for the stage after.
        print(
            f"[59/95] alembic downgrade {BEFORE_ACCESSES}, then two people archived before "
            "the registry -- upgrade head writes them no checklist; then a filled registry, "
            "down and up again"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_ACCESSES],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: e3b7c9d2a614 could not be taken back down over an empty registry.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_accesses_downgrade(conn, result.stdout)
            conn.execute(ARCHIVED_BEFORE_ACCESSES)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the registry «Доступи» could not be created over archived people.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_accesses(conn, result.stdout)
            conn.execute(REGISTRY_AT_HEAD)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_ACCESSES],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: e3b7c9d2a614 could not be taken back down over a filled registry.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_accesses_downgrade(conn, result.stdout, planted=True)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the registry «Доступи» could not come back up after its downgrade.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_accesses(conn, result.stdout)
            conn.execute(FORGET_ACCESS_PEOPLE)

        # «И-5c» (f7c2a9d4b815): down over an empty registry, two Workspace rows
        # with no account and a manual one, up (both repaired to manual, counted,
        # the CHECKs bite); an address and a suspension step at head, down
        # (counted, folded into `drive`), and up a last time.
        print(
            f"[60/95] alembic downgrade {BEFORE_ACCOUNT_ADDRESS}, then two Workspace accesses "
            "with no account -- upgrade head makes them manual, counted; then an address and "
            "a suspension step at head, down and up again"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_ACCOUNT_ADDRESS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: f7c2a9d4b815 could not be taken back down over an empty registry.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_account_address_downgrade(conn, result.stdout)
            conn.execute(WORKSPACE_ROWS_WITHOUT_ADDRESS)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: Workspace accesses with no account could not be repaired.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_account_address(conn, result.stdout, repaired=2)
            conn.execute(ADDRESS_AT_HEAD)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_ACCOUNT_ADDRESS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: f7c2a9d4b815 could not be taken back down over an address and a step.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_account_address_downgrade(conn, result.stdout, planted=True)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the account address could not come back up after its downgrade.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            # The way down dropped the address of the one automatic row, so the
            # way up finds it without one again and makes it manual: counted.
            verify_account_address(conn, result.stdout, repaired=1)
            conn.execute(AUTOMATIC_ROW_AT_HEAD)
        for relabelled in (1, 0):
            result = subprocess.run(
                ["alembic", "downgrade", BEFORE_MANUAL_ROTATION],
                cwd=backend,
                env=env,
                capture_output=True,
                text=True,
            )
            print(result.stdout.rstrip())
            if result.returncode != 0:
                print(result.stderr.rstrip())
                print("\nFAIL: c4e7a2d9f316 could not be taken back down.")
                return 1
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_manual_rotation_downgrade(conn, result.stdout, authors=1)
            result = subprocess.run(
                ["alembic", "upgrade", BEFORE_TWO_NORMS],
                cwd=backend,
                env=env,
                capture_output=True,
                text=True,
            )
            print(result.stdout.rstrip())
            if result.returncode != 0:
                print(result.stderr.rstrip())
                print("\nFAIL: an automatic Workspace access could not be re-labelled manual.")
                print("On the plant's server that is the backend refusing to start.")
                return 1
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_manual_rotation(conn, result.stdout, relabelled=relabelled)
                if relabelled:
                    # The author went with the column; plant one again for the
                    # second way down to count, and nothing automatic.
                    conn.execute(
                        "UPDATE shared_accesses SET last_rotated_by_id = 9431 WHERE id = 9432"
                    )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(FORGET_WORKSPACE_ROWS)

        # «КЯ-1» + «КЯ-7» (a9d3f7c1e5b2): a found defect and a badge release at
        # head, down (folded into `station` and `left`, counted); then a source
        # and a reason neither list knows with the CHECKs off, up (repaired to
        # `manual` and `left`, counted, the CHECKs bite).
        print(
            f"[61/95] alembic downgrade {BEFORE_FLOOR_DEFECT} over a found defect and a "
            "badge release, then a source and a reason nobody knows -- upgrade head "
            "repairs them, counted"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(FLOOR_DEFECT_AT_HEAD)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_FLOOR_DEFECT],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: a9d3f7c1e5b2 could not be taken back down over a found defect.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_floor_defect_downgrade(conn, result.stdout, planted=True)
            conn.execute(FLOOR_DEFECT_BY_HAND)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: a source and a release reason nobody knows could not be repaired.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_floor_defect(conn, result.stdout)
            conn.execute(FORGET_FLOOR_DEFECT)

        # «Ж-1e»: the article is free text. At head a card whose name is off
        # the scheme while its parts are not is stored, and the new shape
        # bites; down, its parts are cleared (printed) and every name stays;
        # below, two names the shape refuses stop the upgrade with nothing
        # changed; a person renames them, and up it goes.
        print(
            f"[62/95] alembic downgrade {BEFORE_FREE_ARTICLE} over a card named off the "
            "scheme with parts, then two cards whose names break the new shape: upgrade "
            "head refused, nothing changed; renamed, upgrade head"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_free_article(conn)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_FREE_ARTICLE],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: f3c8a1d6e924 could not be taken back down over a card off the scheme.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_free_article_downgrade(conn, result.stdout)
            conn.execute(NAMES_OFF_THE_SHAPE)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        check(
            result.returncode != 0
            and "[МІГРАЦІЯ] 2 картки з артикулом не за правилом: " in result.stderr
            and "Нічого не змінено." in result.stderr
            and "картка #9987 « PRO-ПРОБІЛ-ПОПЕРЕДУ» — пробіл на початку або в кінці"
            in result.stdout
            and f"картка #9988 «{NAME_49}» — 49 символів, а можна 48" in result.stdout,
            "a padded name and a 49-character one stop the deploy, each named with its "
            "reason: nothing but a person may rewrite a name, so the migration refuses "
            "rather than repairs",
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
                == BEFORE_FREE_ARTICLE
                and dict(
                    conn.execute(
                        "SELECT id, name FROM battery_configs WHERE id IN (9987, 9988)"
                    ).fetchall()
                )
                == {9987: " PRO-ПРОБІЛ-ПОПЕРЕДУ", 9988: NAME_49},
                "and nothing was written before the refusal: the revision and both names "
                "are as they were",
            )
            conn.execute(NAMES_PUT_RIGHT)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the renamed cards could not be taken up to the free article.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "назв не за правилом 0, виправлено 0" in result.stdout
                and one_of(conn, "SELECT count(*) FROM pg_constraint "
                           "WHERE conname = 'ck_battery_configs_name_shape'") == 1,
                "renamed by a person, the two cards go up and the shape is back on",
            )
            conn.execute(FORGET_NORM_ROWS.format(cond="id BETWEEN 9984 AND 9988"))
            conn.execute("DELETE FROM battery_configs WHERE id BETWEEN 9984 AND 9988")

        # «КЯ-18»: the norms become dated rows, seeded from the columns.
        print(
            f"[63/95] alembic downgrade {BEFORE_DATED_NORMS}, then a card with four norms, "
            "one with the soldering norm alone and one with a zero -- upgrade head seeds "
            "a row per set norm at the floor, each column equal to the row in force today"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_DATED_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: b4e8c2a6f193 could not be taken down over an empty history.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(DATED_NORM_CARDS)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the battery norms could not be seeded from the cards.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_dated_norms(conn, result.stdout)
            norm_rows_at_head = one_of(conn, "SELECT count(*) FROM battery_norms")
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_DATED_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: b4e8c2a6f193 could not be taken down over a seeded history.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_dated_norms_downgrade(conn, result.stdout, norm_rows_at_head)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the battery norms could not be seeded a second time.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                one_of(
                    conn,
                    "SELECT count(*) FROM battery_norms WHERE battery_id BETWEEN 9971 AND 9973",
                )
                == 5,
                "up a second time the seed writes the same five rows, not ten",
            )
            conn.execute(FORGET_DATED_NORM_CARDS)

        # «СК-24» + «СК-25»: the floor proof and the position on a device row.
        print(
            f"[64/95] alembic downgrade {BEFORE_FLOOR_PROOF}, then the six columns added by "
            "hand with a table that has no time and a refused position, a table session "
            "and a phone -- upgrade head repairs, stamps the table session and constrains"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_FLOOR_PROOF],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: f6a2c9e4b718 could not be taken down.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(FLOOR_PROOF_PLANT)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the device rows could not be repaired and proved.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_floor_proof(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_FLOOR_PROOF],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: f6a2c9e4b718 could not be taken down over proved rows.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                one_of(
                    conn,
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name = 'worker_sessions' AND column_name IN ("
                    "'proved_at', 'proved_station_code', 'geo_lat', 'geo_lon', "
                    "'geo_accuracy_m', 'geo_state')",
                )
                == 0
                and one_of(
                    conn, "SELECT count(*) FROM worker_sessions WHERE worker_id = 9951"
                )
                == 3,
                "down: the six columns are gone, and every device row is still there",
            )
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the floor proof could not be added a second time.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "стіл без часу очищено 0; хибних геопозицій очищено 0" in result.stdout,
                "up a second time over clean columns nothing needs repairing",
            )
            conn.execute(FORGET_FLOOR_PROOF_PLANT)

        # «СК-35»: the chat remembers its phone.
        print(
            f"[65/95] alembic downgrade {BEFORE_CHAT_REMEMBERS_PHONE}, then a bound chat and "
            "two phones -- upgrade head adds the column empty, no backfill"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_CHAT_REMEMBERS_PHONE],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: d1f4a8c3e672 could not be taken down.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(CHAT_REMEMBERS_PLANT)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the column could not be added over a bound chat.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_chat_remembers(conn)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_CHAT_REMEMBERS_PHONE],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: d1f4a8c3e672 could not be taken down over a remembered phone.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "забуто записів 1" in result.stdout,
                "down: the phone the chat remembered is counted, not lost in silence",
            )
            check(
                one_of(
                    conn,
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name = 'workers' AND column_name = 'tg_bound_device_id'",
                )
                == 0
                and one_of(conn, "SELECT tg_chat_id FROM workers WHERE id = 9952") == "5550009952"
                and one_of(conn, "SELECT count(*) FROM worker_devices WHERE id = 9952") == 1,
                "down: the column is gone, the chat still bound and its phone still there",
            )
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the column could not be added a second time.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                one_of(conn, "SELECT tg_bound_device_id FROM workers WHERE id = 9952") is None,
                "up a second time the column is empty again: nothing guessed it back",
            )
            conn.execute(FORGET_CHAT_REMEMBERS_PLANT)

        # «АВ-1» + «АВ-2»: the quality signals and the idle floor.
        print(
            f"[66/95] alembic downgrade {BEFORE_QUALITY_ALERTS}, then an idle threshold of 5 "
            "past a hand-dropped CHECK -- upgrade head clamps it to 15 and counts it"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_QUALITY_ALERTS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: bb9d82922acd could not be taken down.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(QUALITY_ALERTS_PLANT)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the quality signals could not be added over an idle threshold of 5.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_quality_alerts(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_QUALITY_ALERTS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: bb9d82922acd could not be taken down over a kept signal.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "забуто сигналів 1" in result.stdout and "у рядках 1" in result.stdout,
                "down: the kept signal is counted, and the threshold under the old floor too",
            )
            check(
                one_of(conn, "SELECT idle_after_minutes FROM production_settings") == 30
                and refused(conn, "UPDATE production_settings SET idle_after_minutes = 20")
                and one_of(conn, "SELECT to_regclass('quality_alerts') IS NULL")
                and one_of(
                    conn,
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name = 'production_settings' "
                    "AND column_name IN ('defect_alert_percent', 'defect_alert_window_days', "
                    "'refusal_streak')",
                )
                == 0,
                "down: 20 raised to 30, the 30..480 CHECK back, the table and columns gone",
            )
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the quality signals could not be added a second time.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "виправлено значень 0" in result.stdout
                and one_of(conn, "SELECT idle_after_minutes FROM production_settings") == 30,
                "up a second time over a value in range nothing needs repairing",
            )
            conn.execute(FORGET_QUALITY_ALERTS_PLANT)

        # «ПР-1» + «ПР-4»: the premium's settings and receipts, the piece bonus retired.
        print(
            f"[67/95] alembic downgrade {BEFORE_PREMIUM}, then a threshold of 250, a "
            "coefficient of 0,50 and a premium date typed by hand -- upgrade head clamps, "
            "clears and counts them"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_PREMIUM],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: f6b3d8a2c917 could not be taken down.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(PREMIUM_PLANT)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the premium could not be added over hand-made columns.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_premium(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_PREMIUM],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: f6b3d8a2c917 could not be taken down over a kept receipt.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "забуто квитанцій 1, днів 2" in result.stdout,
                "down: the kept receipt and both its days are counted",
            )
            check(
                one_of(conn, "SELECT NOT piece_bonus_enabled FROM payroll_settings WHERE id = 1")
                and one_of(conn, "SELECT to_regclass('premium_payouts') IS NULL")
                and one_of(conn, "SELECT to_regclass('premium_paid_days') IS NULL")
                and one_of(
                    conn,
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name = 'payroll_settings' "
                    "AND column_name IN ('premium_coefficient', 'premium_from')",
                )
                == 0
                and refused(conn, "UPDATE payroll_settings SET piece_bonus_threshold = 201"),
                "down: the switch is back and off, the tables and columns gone, the "
                "threshold's CHECK kept",
            )
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the premium could not be added a second time.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "коефіцієнтів заповнено 0, виправлено 0" in result.stdout
                and "дат премії скинуто 0" in result.stdout
                and "порогів виправлено 0" in result.stdout
                and "було ввімкнено 0" in result.stdout,
                "up a second time nothing needs repairing",
            )
            conn.execute(FORGET_PREMIUM_PLANT)

        # «Р-25g-a»: part rules, layer labels, stage views.
        print(
            f"[68/95] alembic downgrade {BEFORE_NAMES_AS_DATA}, then a layer_labels made by "
            "hand -- a blank label and a tenth code; upgrade head resets, drops and counts them"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_NAMES_AS_DATA],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: c2e8a4f6b913 could not be taken down.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(NAMES_AS_DATA_PLANT)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the part rules could not be added over a hand-made label table.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_names_as_data(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_NAMES_AS_DATA],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: c2e8a4f6b913 could not be taken down over kept rules.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "забуто правил 2, виглядів етапів 1" in result.stdout,
                "down: both rules and the stage view are counted",
            )
            check(
                one_of(
                    conn,
                    "SELECT to_regclass('part_rules') IS NULL "
                    "AND to_regclass('layer_labels') IS NULL "
                    "AND to_regclass('catalog_stage_views') IS NULL",
                ),
                "down: the three tables are gone",
            )
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the part rules could not be added a second time.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "підписів скинуто до початкових 0, кодів поза дев'ятьма відкинуто 0"
                in result.stdout
                and one_of(conn, "SELECT count(*) FROM layer_labels") == 9,
                "up a second time from nothing: the nine seeded, nothing to repair",
            )
            conn.execute(FORGET_NAMES_AS_DATA_PLANT)

        # «У-5b»: the assembly and testing norms go, and never over data.
        print(
            "[69/95] alembic upgrade head over cards and dated rows still carrying an "
            "assembly and a testing norm -- refused twice with both counts, nothing "
            "changed; cleared as the owner would, then up, down and up again"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(TWO_NORMS_PLANT)
            cards, rows = conn.execute(TWO_NORMS_CENSUS).fetchone()
            kept_rows = one_of(conn, TWO_NORMS_KEPT_ROWS)
            check(
                cards >= 1 and rows >= 1,
                f"below 157880891d9a {cards} card(s) and {rows} dated row(s) carry the two norms",
            )
        result = subprocess.run(
            ["alembic", "upgrade", "head"],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                two_norms_refused(result, cards, rows),
                "cards and rows with the two norms stop the upgrade, both counts named",
            )
            check(
                one_of(conn, "SELECT version_num FROM alembic_version") == BEFORE_TWO_NORMS
                and norm_column_count(conn) == 2
                and len(norm_check_names(conn)) == 2
                and "assembly" in task_check(conn)
                and conn.execute(TWO_NORMS_CENSUS).fetchone() == (cards, rows),
                "and the refusal changed nothing: the revision, both columns, their CHECKs, "
                "the four-task CHECK and every value as they were",
            )
            conn.execute(TWO_NORMS_CARDS_CLEARED)
        result = subprocess.run(
            ["alembic", "upgrade", "head"],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                two_norms_refused(result, 0, rows),
                "dated rows alone, a NULL norm among them, still stop it: «0 battery card(s)»",
            )
            conn.execute(TWO_NORMS_ROWS_CLEARED)
        result = subprocess.run(
            ["alembic", "upgrade", "head"],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the assembly and testing norms could not be dropped over clean data.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "welding and soldering only" in result.stdout
                and norm_column_count(conn) == 0
                and not norm_check_names(conn)
                and "assembly" not in task_check(conn)
                and one_of(conn, TWO_NORMS_KEPT_ROWS) == kept_rows,
                "up: both columns and their CHECKs gone, the task CHECK names two, "
                "every welding and soldering row kept",
            )
            check(
                refused(
                    conn,
                    "INSERT INTO battery_norms (battery_id, task, norm, valid_from, set_by_name) "
                    "VALUES (9947, 'assembly', 5, CURRENT_DATE - 1, 'x')",
                )
                and refused(
                    conn,
                    "INSERT INTO battery_norms (battery_id, task, norm, valid_from, set_by_name) "
                    "VALUES (9947, 'testing', 5, CURRENT_DATE - 1, 'x')",
                ),
                "from here on a dated row for assembly or testing is refused",
            )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_TWO_NORMS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: 157880891d9a could not be taken down.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "no values restored" in result.stdout
                and norm_column_count(conn) == 2
                and len(norm_check_names(conn)) == 2
                and "assembly" in task_check(conn)
                and conn.execute(TWO_NORMS_CENSUS).fetchone() == (0, 0),
                "down: the two columns back, empty, with their CHECKs, and four tasks again",
            )
            check(
                refused(conn, "UPDATE battery_configs SET norm_assemble = 0 WHERE id = 9947")
                and refused(conn, "UPDATE battery_configs SET norm_test = -1 WHERE id = 9947"),
                "down: a zero or a negative assembly or testing norm is refused again",
            )
        result = subprocess.run(
            ["alembic", "upgrade", "head"],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the assembly and testing norms could not be dropped a second time.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                norm_column_count(conn) == 0 and "assembly" not in task_check(conn),
                "up a second time: nothing to refuse, the two columns gone again",
            )
            conn.execute(FORGET_TWO_NORMS_PLANT)

        # «ЗВ-0a»: the scanned stages and the stage an order shipped by.
        print(
            f"[70/95] alembic downgrade {BEFORE_SCAN_ROUTE}, then scan columns made by "
            "hand -- a NULL tick, a row with nothing ticked, an unknown shipped stage; "
            "upgrade head fills, restores, clears and counts them"
        )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_SCAN_ROUTE],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: a9d3f7c2e514 could not be taken down.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(SCAN_ROUTE_PLANT)
        # Not head: «ЗВ-5c» (c3f8a1d6e924) drops the plant's ticks this stage
        # reads, so it reads them on the revision below and goes on after.
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_PLANT_ROUTE_DROP],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the scan route could not be added over hand-made columns.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            verify_scan_route(conn, result.stdout)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_SCAN_ROUTE],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: a9d3f7c2e514 could not be taken down over a shipped stage.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "забуто етапів відвантаження 1" in result.stdout,
                "down: the one kept shipped stage is counted",
            )
            check(
                one_of(
                    conn,
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE (table_name = 'production_settings' AND column_name LIKE 'scan_%') "
                    "OR (table_name = 'production_orders' AND column_name = 'shipped_stage')",
                )
                == 0,
                "down: the five columns are gone",
            )
            conn.execute(SCAN_ROUTE_NULL_TICK)
        result = subprocess.run(
            ["alembic", "upgrade", BEFORE_PLANT_ROUTE_DROP],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the scan route could not be added a second time.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "порожніх позначок заповнено 1, порожніх наборів етапів відновлено 0, "
                "невідомих етапів відвантаження очищено 0" in result.stdout,
                "up over a NULL tick: only the NULL is counted",
            )
            check(
                one_of(
                    conn,
                    "SELECT scan_assembly::text || scan_welding || scan_soldering || scan_testing "
                    "FROM production_settings WHERE id = 1",
                )
                == "truefalsefalsefalse",
                "the NULL becomes a tick and the three unticked are kept: assembly only",
            )
            conn.execute(FORGET_SCAN_ROUTE_PLANT)
        result = _alembic(backend, env, "upgrade", "head")
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the scan route could not be taken on to head.")
            return 1

        # «БХ-1»: the office group, «Бухгалтер», the order clerk and the key.
        print(
            f"[71/95] alembic downgrade {BEFORE_OFFICE_POSTS}, then a stranger group and "
            "«HR-менеджер» as management's default; upgrade head repairs, then constrains"
        )
        # The rehearsals above stop at BEFORE_TWO_NORMS, below this revision, so
        # the bundles' counts there are the ones before the office key. Here, at
        # head, each bundle the key was seeded onto holds exactly one right more.
        with psycopg.connect(scratch_url, autocommit=True) as conn:

            def rights(code: str) -> int:
                return one_of(
                    conn, f"SELECT count(*) FROM role_permissions WHERE role_code = '{code}'"
                )

            def post_rights(post: str) -> int:
                return one_of(
                    conn,
                    "SELECT count(*) FROM role_permissions rp JOIN specializations s "
                    f"ON rp.role_code = s.default_role_code WHERE s.code = '{post}'",
                )

            check(
                rights("super_admin") == 39
                and rights("programmer") == 42
                and rights("shift_lead") == 36,
                "head: «Директор» 39, «Програміст» 42, «Керівник зміни» 36 — each +1 "
                "assign_office_posts from b8d4f2a6c913 («БХ-1», 13.11.2026) over the counts "
                "[32/95] reads at BEFORE_TWO_NORMS, +1 merge_workers from c8e3f1a7d529 "
                "(«ДЛ-1b», 25.11.2026: «Програміст») or d6b3f9a2c847 («ДЛ-2», 06.12.2026: "
                "the other two), then e4a7c9d2f816 («ЗК-1», 07.12.2026): "
                "answer_staff_requests on «Директор» and «Програміст», answer_bug_reports "
                "on «Програміст» alone, nothing on the shift lead; then c5e9a3d71f24 "
                "(«ПМ-1a», 10.12.2026): use_assistant on all three; then d7a2c4f9b631 "
                "(«ПМ-1a» S3, 10.12.2026): manage_assistant on «Директор» and «Програміст»; "
                "then e4b8c2f6a917 («БХ-2a», 10.12.2026): manage_pay_rates on all three",
            )
            check(
                post_rights("director") == 32 and post_rights("shift_supervisor") == 19,
                "head: the director's post bundle 32 and the shift's 19 — the key reaches "
                "every post bundle at rank 5 and up that is not external, «ДЛ-2» seeds "
                "merge_workers on both, «ЗК-1» answer_staff_requests on the director's "
                "post alone, «ПМ-1a» use_assistant on both, and «БХ-2a» manage_pay_rates "
                "on the director's post alone, the one of the two holding export_salary",
            )
            check(
                one_of(conn, "SELECT count(*) FROM roles WHERE is_builtin") == 8
                and one_of(
                    conn,
                    "SELECT default_role_code FROM specializations WHERE code = 'accountant'",
                )
                == "accountant",
                "head: eight builtin bundles with «Бухгалтер», and her post points at that "
                "builtin rather than a clone of its own, so the panel cannot drift her rights",
            )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_OFFICE_POSTS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: b8d4f2a6c913 could not be taken down.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            stranger = one_of(
                conn, "SELECT min(id) FROM specializations WHERE group_code IS NULL"
            )
            conn.execute(OFFICE_POSTS_PLANT)
        result = subprocess.run(
            ["alembic", "upgrade", "head"],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the office group could not be added over a stranger group.")
            print("On the plant's server that is the backend refusing to start.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                "Посад із групою поза шістьма, групу знято: 1" in result.stdout,
                "up: the post filed under a group nobody knows is counted",
            )
            check(
                one_of(conn, f"SELECT group_code FROM specializations WHERE id = {stranger}")
                is None,
                "and its group is cleared rather than guessed, before the CHECK goes back on",
            )
            check(
                "Посаду «hr_manager» перенесено до групи «Інше»: 1, "
                "позначку «за замовчуванням» знято: 1" in result.stdout,
                "«HR-менеджер» moved into «Інше» and its default mark taken off, both counted",
            )
            check(
                one_of(
                    conn,
                    "SELECT group_code || ':' || is_group_default::text FROM specializations "
                    "WHERE code = 'hr_manager'",
                )
                == "office:false",
                "«Інше» has no default post",
            )
            check(
                one_of(
                    conn,
                    "SELECT count(*) FROM roles WHERE code = 'accountant' AND is_builtin",
                )
                == 1
                and one_of(
                    conn,
                    "SELECT count(*) FROM specializations "
                    "WHERE code IN ('accountant', 'order_clerk') AND group_code = 'office'",
                )
                == 2,
                "«Бухгалтер» is a builtin bundle and both new posts sit in «Інше»",
            )
            wearer, old_role, old_post = conn.execute(
                "SELECT id, system_role, specialization FROM workers "
                "WHERE archived_at IS NULL ORDER BY id LIMIT 1"
            ).fetchone()
            conn.execute(
                "UPDATE workers SET system_role = 'accountant', specialization = 'accountant' "
                f"WHERE id = {wearer}"
            )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_OFFICE_POSTS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        check(
            result.returncode != 0
            and "Refusing to downgrade b8d4f2a6c913" in result.stdout + result.stderr,
            "down while somebody wears «Бухгалтер»: refused, nobody's rights pulled away",
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(
                "UPDATE workers SET system_role = %s, specialization = %s WHERE id = %s",
                (old_role, old_post, wearer),
            )
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_OFFICE_POSTS],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: b8d4f2a6c913 could not be taken down once nobody wore it.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                one_of(conn, "SELECT group_code FROM specializations WHERE code = 'hr_manager'")
                == "management"
                and one_of(
                    conn, "SELECT group_code FROM specializations WHERE code = 'order_manager'"
                )
                is None,
                "down: «HR-менеджер» back under management, the partner's post without a group",
            )
            check(
                one_of(
                    conn,
                    "SELECT count(*) FROM specializations "
                    "WHERE code IN ('accountant', 'order_clerk')",
                )
                == 0
                and one_of(conn, "SELECT count(*) FROM roles WHERE code = 'accountant'") == 0
                and one_of(
                    conn,
                    "SELECT count(*) FROM role_permissions "
                    "WHERE permission_code = 'assign_office_posts'",
                )
                == 0,
                "down: the two posts, the builtin bundle and the key are gone",
            )
            check(
                "office"
                not in one_of(
                    conn,
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conname = 'ck_specializations_group'",
                ),
                "down: the CHECK names five groups again",
            )
        result = subprocess.run(
            ["alembic", "upgrade", "head"],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print("\nFAIL: the office group could not be added a second time.")
            return 1
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            check(
                one_of(
                    conn,
                    "SELECT count(*) FROM specializations "
                    "WHERE code IN ('accountant', 'order_clerk', 'hr_manager', 'order_manager') "
                    "AND group_code = 'office'",
                )
                == 4,
                "up again: the four posts of «Інше» are back",
            )

        if not verify_order_shipments(backend, env, scratch_url):
            return 1

        if not verify_packing_stage(backend, env, scratch_url):
            return 1

        if not verify_home_login(backend, env, scratch_url):
            return 1

        if not verify_employment_kinds(backend, env, scratch_url):
            return 1

        if not verify_tablet_screens(backend, env, scratch_url):
            return 1

        if not verify_print_mode(backend, env, scratch_url):
            return 1

        if not verify_worker_removals(backend, env, scratch_url):
            return 1

        if not verify_hall_tables(backend, env, scratch_url):
            return 1

        if not verify_order_route(backend, env, scratch_url):
            return 1

        if not verify_order_trucks(backend, env, scratch_url):
            return 1

        if not verify_merge_rights(backend, env, scratch_url):
            return 1

        if not verify_request_topics(backend, env, scratch_url):
            return 1

        if not verify_assistant(backend, env, scratch_url):
            return 1

        if not verify_plant_route_drop(backend, env, scratch_url):
            return 1

        if not verify_manage_assistant(backend, env, scratch_url):
            return 1

        if not verify_manage_pay_rates(backend, env, scratch_url):
            return 1

        if not verify_paialshchyk(backend, env, scratch_url):
            return 1

        if not verify_password_stamp(backend, env, scratch_url):
            return 1

        if not verify_web_search(backend, env, scratch_url):
            return 1

        if not verify_model_and_level(backend, env, scratch_url):
            return 1
        if not verify_order_drafts(backend, env, scratch_url):
            return 1
        if not verify_waybill_void(backend, env, scratch_url):
            return 1

        if not verify_presets_and_prices(backend, env, scratch_url):
            return 1

        print(
            f"[95/95] alembic downgrade {BEFORE_PRODUCTION_FLOOR}, then "
            f"{BEFORE_OPTIONAL_STEALTH}, with a reasonless stealth in it"
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            conn.execute(HIDDEN_WITHOUT_A_REASON)
            conn.execute(FAILED_TRIAL_AT_HEAD)
            columns_at_head = payroll_columns(conn)
            # One person granted the first shop-floor right personally and
            # refused the second: the downgrade has to strip both arrays, not
            # only the bundles.
            conn.execute(
                "UPDATE workers SET granted_permissions = ARRAY['view_production'], "
                "revoked_permissions = ARRAY['manage_production'] WHERE id = 9797"
            )
        # The shop floor is taken down on its own first: `payroll_settings` is
        # gone long before BEFORE_OPTIONAL_STEALTH, so «lost exactly two columns»
        # can only be read at the revision the floor sits on.
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_PRODUCTION_FLOOR],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "a3f7d1c5e982 comes back down over a floor with a scan on it")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_floor_defect_downgrade(conn)
                verify_account_address_downgrade(conn)
                verify_accesses_downgrade(conn)
                verify_one_bom_key_downgrade(conn)
                verify_warehouses_downgrade(conn)
                verify_salary_run_worker_downgrade(conn)
                verify_door_events_downgrade(conn)
                verify_hik_connect_downgrade(conn)
                verify_trainee_stage_downgrade(conn)
                verify_pay_rates_downgrade(conn)
                verify_voided_history_downgrade(conn)
                verify_retention_windows_downgrade(conn)
                verify_label_layouts_downgrade(conn)
                verify_supervisor_rights_downgrade(conn)
                verify_model_jobs_downgrade(conn)
                verify_table_tablets_downgrade(conn)
                verify_orders_downgrade(conn)
                verify_station_devices_downgrade(conn)
                verify_canvas_documents_downgrade(conn)
                verify_merge_settings_downgrade(conn)
                verify_floor_extras_downgrade(conn)
                verify_posts_and_sections_downgrade(conn)
                verify_printed_blank_downgrade(conn)
                verify_table_access_downgrade(conn)
                verify_printer_condition_downgrade(conn)
                verify_station_printers_downgrade(conn)
                verify_ranks_follow_the_post_downgrade(conn)
                verify_view_as_other_downgrade(conn)
                verify_notification_prefs_downgrade(conn)
                verify_archive_reason_downgrade(conn)
                verify_slot_tempo_downgrade(conn)
                verify_worker_ui_toggles_downgrade(conn)
                verify_retention_downgrade(conn)
                verify_skip_range_downgrade(conn)
                verify_station_pin_downgrade(conn)
                verify_instructions_downgrade(conn)
                verify_production_floor_downgrade(conn, columns_at_head)
        result = subprocess.run(
            ["alembic", "downgrade", BEFORE_OPTIONAL_STEALTH],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(result.stderr.rstrip())
            check(False, "the downgrade repaired the rows its constraint would reject")
        else:
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                verify_downgrade(conn)

    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}"')

    if failures:
        print(f"\n{len(failures)} check(s) failed:")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("\nOK: a broken database migrates, and the repairs preserved the data.")
    return 0




# «КЯ-18», [63/95]: three cards planted below b4e8c2a6f193. 9971 has all four
# norms; 9972 the soldering norm alone; 9973 a soldering norm of zero, which no
# row may carry -- it is counted and left to its column.
DATED_NORM_CARDS = """
INSERT INTO battery_configs (id, name, norm, norm_weld, norm_assemble, norm_test) VALUES
    (9971, 'НОРМИ-ЧОТИРИ', 20, 30, 40, 50),
    (9972, 'НОРМИ-ПАЯННЯ', 7, NULL, NULL, NULL),
    (9973, 'НОРМИ-НУЛЬ', 0, NULL, NULL, NULL)
"""
FORGET_DATED_NORM_CARDS = """
DELETE FROM battery_norms WHERE battery_id BETWEEN 9971 AND 9973;
DELETE FROM battery_configs WHERE id BETWEEN 9971 AND 9973;
"""

DATED_NORM_REFUSALS = (
    (
        "INSERT INTO battery_norms (battery_id, task, norm, valid_from, set_by_name) "
        "VALUES (9971, 'welding', 0, CURRENT_DATE - 1, 'x')",
        "ck_battery_norms_norm",
    ),
    (
        "INSERT INTO battery_norms (battery_id, task, norm, valid_from, set_by_name) "
        "VALUES (9971, 'welding', 5, CURRENT_DATE + 2, 'x')",
        "ck_battery_norms_valid_from",
    ),
    (
        "INSERT INTO battery_norms (battery_id, task, norm, valid_from, set_by_name) "
        "VALUES (9971, 'packing', 5, CURRENT_DATE - 1, 'x')",
        "ck_battery_norms_task",
    ),
    (
        "INSERT INTO battery_norms (battery_id, task, norm, valid_from, set_by_name) "
        "VALUES (9971, 'soldering', NULL, CURRENT_DATE - 1, 'x')",
        "ck_battery_norms_soldering",
    ),
    ("DELETE FROM battery_configs WHERE id = 9972", "fk_battery_norms_battery"),
)


def verify_dated_norms(conn: psycopg.Connection, log: str) -> None:
    """At head over DATED_NORM_CARDS: a row per set norm, each column equal to it."""
    rows = conn.execute(
        "SELECT battery_id, task, norm, valid_from, set_by_name, note, set_by_id "
        "FROM battery_norms WHERE battery_id BETWEEN 9971 AND 9973 ORDER BY battery_id, task"
    ).fetchall()
    check(
        [(r[0], r[1], r[2]) for r in rows]
        == [
            (9971, "assembly", 40),
            (9971, "soldering", 20),
            (9971, "testing", 50),
            (9971, "welding", 30),
            (9972, "soldering", 7),
        ],
        "four norms set are four rows, the soldering norm alone is one, and a zero is none",
    )
    check(
        all(
            r[3] == dt.date(2020, 1, 1)
            and r[4] == "картка батареї"
            and r[5] == "перенесено з картки"
            and r[6] is None
            for r in rows
        ),
        "every seeded row runs from the floor of the record, 2020-01-01 («КЯ-18b»), "
        "«картка батареї», «перенесено з картки», signed by nobody",
    )
    # «Щ»'s rule, read in SQL: the row with the greatest «діє з» not after today.
    in_force = {
        (r[0], r[1]): r[2]
        for r in conn.execute(
            "SELECT DISTINCT ON (battery_id, task) battery_id, task, norm FROM battery_norms "
            "WHERE battery_id BETWEEN 9971 AND 9973 "
            "AND valid_from <= (timezone('Europe/Kyiv', now()))::date "
            "ORDER BY battery_id, task, valid_from DESC"
        ).fetchall()
    }
    cached = {
        (card, task): value
        for card, *values in conn.execute(
            "SELECT id, norm, norm_weld, norm_assemble, norm_test FROM battery_configs "
            "WHERE id BETWEEN 9971 AND 9973"
        ).fetchall()
        for task, value in zip(("soldering", "welding", "assembly", "testing"), values, strict=True)
    }
    check(
        len(in_force) == 5 and all(cached[key] == norm for key, norm in in_force.items()),
        "each column equals the row in force today: the cache invariant holds from the seed",
    )
    check(
        "лишених на картці: 1" in log,
        "the zero soldering norm is counted in the log and left to the card",
    )
    for sql, name in DATED_NORM_REFUSALS:
        try:
            conn.execute(sql)
        except psycopg.errors.IntegrityError as refused:
            check(name in str(refused), f"{name} refuses what it names")
        else:
            check(False, f"{name} refuses what it names")


def verify_dated_norms_downgrade(conn: psycopg.Connection, log: str, rows: int) -> None:
    """At BEFORE_DATED_NORMS over the seed: the rows counted and gone, the columns kept."""
    check(
        f"Буде втрачено рядків історії норм батарей: {rows} " in log
        and one_of(conn, "SELECT to_regclass('battery_norms') IS NULL") is True
        and conn.execute(
            "SELECT norm, norm_weld, norm_assemble, norm_test FROM battery_configs WHERE id = 9971"
        ).fetchone()
        == (20, 30, 40, 50),
        "down, every row is counted and dropped and the card keeps today's norms",
    )


# «Ж-1e», [62/95]: three cards planted at head. 9984 is the card this batch
# exists for -- the owner's Starlink article, its parts those of «…-01»; 9985
# is spelled by the scheme with the parts it spells; 9986 is named by hand
# with no parts.
FREE_ARTICLE_CARDS = """
INSERT INTO battery_configs (id, name, norm, cells_series, cells_parallel, form_factor,
                             cell_code, revision, is_active) VALUES
    (9984, 'PRO-6S3P-21700-EVE50E-01 (стрлк)', 1, 6, 3, '21700', 'EVE50E', 1, true),
    (9985, 'PRO-7S3P-21700-EVE50E-01',         1, 7, 3, '21700', 'EVE50E', 1, true);
INSERT INTO battery_configs (id, name, norm, is_active) VALUES
    (9986, 'Зразок для виставки', 1, true);
"""
FREE_ARTICLE_NAMES = {
    9984: "PRO-6S3P-21700-EVE50E-01 (стрлк)",
    9985: "PRO-7S3P-21700-EVE50E-01",
    9986: "Зразок для виставки",
}

# Planted below f3c8a1d6e924, where nothing checks a name's shape: what a psql
# session or a pre-«Ж-1» form could have left.
NAME_49 = "PRO-6S3P-21700-EVE50E-01 ДЛЯ ЗАМОВНИКА З ДНІПРА 1"
NAMES_OFF_THE_SHAPE = f"""
INSERT INTO battery_configs (id, name, norm, is_active) VALUES
    (9987, ' PRO-ПРОБІЛ-ПОПЕРЕДУ', 1, true),
    (9988, '{NAME_49}', 1, true);
"""
NAMES_PUT_RIGHT = """
UPDATE battery_configs SET name = 'PRO-ПРОБІЛ-ПОПЕРЕДУ' WHERE id = 9987;
UPDATE battery_configs SET name = 'PRO-6S3P-21700-EVE50E-01 ДЛЯ ДНІПРА' WHERE id = 9988;
"""


def one_of(conn: psycopg.Connection, sql: str):
    """The single value a query returns."""
    return conn.execute(sql).fetchone()[0]


def _alembic(backend, env, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["alembic", *args], cwd=backend, env=env, capture_output=True, text=True)


def verify_order_shipments(backend, env, scratch_url: str) -> bool:
    """[72/95] «ЗВ-1» (c7e2a9f4b318): shipments per article.

    Down to b8d4f2a6c913 and plant an order shipped whole before the act
    existed, beside one still in work. Up: the shipped order's article is
    carried as one row of its whole quantity, the order in work gets none,
    and the quantity CHECK, the void CHECK and the composite key (an article
    of another order) bite. Down: the dropped rows are counted, the table and
    the item key are gone. Up again: carried again. The planted rows are
    removed at the end so [95/95]'s long way down meets the database it knew.
    False when alembic itself fails.
    """
    print(f"[72/95] alembic downgrade {BEFORE_ORDER_SHIPMENTS}, then a whole-order shipment")
    result = _alembic(backend, env, "downgrade", BEFORE_ORDER_SHIPMENTS)
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c7e2a9f4b318 could not be taken down.")
        return False
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        battery = int(
            one_of(
                conn,
                "INSERT INTO battery_configs (name, norm) VALUES ('ZV1-SHIP', 1) RETURNING id",
            )
        )
        shipped = int(
            one_of(
                conn,
                "INSERT INTO production_orders (order_number, customer, status, shipped_at, "
                "shipped_by_name) VALUES ('ORD-ZV1-A', 'ТОВ «Відправки»', 'shipped', now(), "
                "'Директор') RETURNING id",
            )
        )
        placed = int(
            one_of(
                conn,
                "INSERT INTO production_orders (order_number, customer) "
                "VALUES ('ORD-ZV1-B', 'ТОВ «Відправки»') RETURNING id",
            )
        )
        conn.execute(
            "INSERT INTO production_order_items (order_id, battery_id, quantity) "
            f"VALUES ({shipped}, {battery}, 7), ({placed}, {battery}, 3)"
        )
        foreign_item = int(
            one_of(conn, f"SELECT id FROM production_order_items WHERE order_id = {placed}")
        )
        item = int(
            one_of(conn, f"SELECT id FROM production_order_items WHERE order_id = {shipped}")
        )
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c7e2a9f4b318 could not be applied over a shipped order.")
        return False
    check(
        "рядків відправок для вже відвантажених замовлень перенесено 1" in result.stdout,
        "up: the carry of the whole-order shipments is counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        # Since «ЗВ-6» a row rides a truck: the carried row's own, so each
        # refusal below is the constraint it names and not the NOT NULL.
        truck = one_of(
            conn, f"SELECT truck_id FROM production_order_shipments WHERE order_id = {shipped}"
        )
    insert = (
        "INSERT INTO production_order_shipments "
        "(order_id, item_id, truck_id, quantity, shipped_at, voided_at, void_reason) VALUES "
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        carried = conn.execute(
            "SELECT quantity, shipped_by_name, note IS NOT NULL "
            f"FROM production_order_shipments WHERE order_id = {shipped}"
        ).fetchall()
        check(carried == [(7, "Директор", True)], "up: the shipped order's article is carried")
        check(
            one_of(
                conn,
                f"SELECT count(*) FROM production_order_shipments WHERE order_id = {placed}",
            )
            == 0,
            "up: an order in work carries nothing",
        )
        check(
            refused(conn, insert + f"({shipped}, {item}, {truck}, 0, now(), NULL, NULL)"),
            "up: ck_production_order_shipments_quantity bites",
        )
        check(
            refused(conn, insert + f"({shipped}, {item}, {truck}, 1, now(), now(), ' ')"),
            "up: ck_production_order_shipments_void bites",
        )
        check(
            refused(
                conn, insert + f"({shipped}, {foreign_item}, {truck}, 1, now(), NULL, NULL)"
            ),
            "up: fk_production_order_shipments_item refuses another order's article",
        )
    result = _alembic(backend, env, "downgrade", BEFORE_ORDER_SHIPMENTS)
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c7e2a9f4b318 could not be taken down over a shipment.")
        return False
    check(
        "рядків відправок видалено 1" in result.stdout,
        "down: the dropped shipment rows are counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, "SELECT to_regclass('production_order_shipments') IS NULL"),
            "down: the shipments table is gone",
        )
        check(
            one_of(
                conn,
                "SELECT count(*) FROM pg_constraint "
                "WHERE conname = 'uq_production_order_items_id_order'",
            )
            == 0,
            "down: the item key is gone",
        )
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c7e2a9f4b318 could not be applied a second time.")
        return False
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(
                conn,
                f"SELECT count(*) FROM production_order_shipments WHERE order_id = {shipped}",
            )
            == 1,
            "up again: the whole-order shipment is carried again",
        )
        conn.execute(f"DELETE FROM production_orders WHERE id IN ({shipped}, {placed})")
        conn.execute(f"DELETE FROM battery_configs WHERE id = {battery}")
    return True


PACKING_PLANT = """
INSERT INTO battery_configs (id, name, norm) VALUES (9371, 'ZV3-PACK', 1);
INSERT INTO battery_units (id, serial, battery_id, current_stage, rework_pass) VALUES
    (9372, '9000037210', 9371, 'packed', 1),
    (9373, '9000037228', 9371, 'ready', 1);
INSERT INTO stage_events (id, unit_id, stage, pass_no, source) VALUES
    (9374, 9372, 'tested_ok', 1, 'station'),
    (9375, 9372, 'packed', 1, 'station');
INSERT INTO workplaces (id, code, label_uk, station_kind) VALUES
    (9376, 'zv3_pack_1', 'Пакування ЗВ-3', 'packing');
INSERT INTO production_orders (id, order_number, customer, status, shipped_at, shipped_stage)
    VALUES (9377, 'ORD-ZV3-A', 'ТОВ «Пакування»', 'shipped', now(), 'packed');
UPDATE production_settings
    SET scan_assembly = false, scan_welding = false, scan_soldering = false,
        scan_testing = false, scan_packing = true;
"""

FORGET_PACKING_PLANT = """
DELETE FROM production_orders WHERE id = 9377;
DELETE FROM workplaces WHERE id = 9376;
DELETE FROM stage_events WHERE unit_id IN (9372, 9373);
DELETE FROM battery_units WHERE id IN (9372, 9373);
DELETE FROM battery_configs WHERE id = 9371;
UPDATE production_settings
    SET scan_assembly = true, scan_welding = true, scan_soldering = true, scan_testing = true;
"""


def verify_packing_stage(backend, env, scratch_url: str) -> bool:
    """[73/95] «ЗВ-3» (e3c9a5d1f742): packing, the fifth route stage.

    At head the five widened CHECKs take what packing writes -- a packed pack,
    its scan, a packing table, an order shipped by packing, a route of packing
    alone -- and still refuse a stranger and a route with no tick. Down to
    c7e2a9f4b318: each narrowing is repaired first and counted (the pack back
    to «Готово», the scan gone, the table without a kind, the order read by
    «ВТК», the four ticks back) and the column is gone. Up again: the tick is
    back, unticked. The planted rows are removed at the end so [95/95]'s long
    way down meets the database it knew. False when alembic itself fails.

    The plant's ticks are dropped at head by «ЗВ-5c» (c3f8a1d6e924), so this
    stage starts and ends on the revision below it, then goes on to head.
    """
    result = _alembic(backend, env, "downgrade", BEFORE_PLANT_ROUTE_DROP)
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c3f8a1d6e924 could not be taken down to plant a packing route.")
        return False
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(PACKING_PLANT)
        check(
            refused(conn, "UPDATE battery_units SET current_stage = 'вигадане' WHERE id = 9373"),
            "above: ck_battery_units_stage still refuses a stranger",
        )
        check(
            refused(conn, "UPDATE workplaces SET station_kind = 'painting' WHERE id = 9376"),
            "above: ck_workplaces_station_kind still refuses a stranger",
        )
        check(
            refused(conn, "UPDATE production_settings SET scan_packing = false"),
            "above: ck_production_settings_route_not_empty refuses a route with no tick",
        )
    print(f"[73/95] alembic downgrade {BEFORE_PACKING}, over a packed pack and its table")
    result = _alembic(backend, env, "downgrade", BEFORE_PACKING)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: e3c9a5d1f742 could not be taken down over a packed pack.")
        return False
    check(
        "упакованих виробів повернуто до «Готово» 1, сканів пакування видалено 1, "
        "столів пакування без типу 1, замовлень із відвантаженням за пакуванням "
        "переведено на ВТК 1, маршрутів лише з пакуванням відновлено 1" in result.stdout,
        "down: every narrowing is repaired first and counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, "SELECT current_stage FROM battery_units WHERE id = 9372") == "ready",
            "down: the packed pack is back at «Готово»",
        )
        check(
            conn.execute("SELECT stage FROM stage_events WHERE unit_id = 9372").fetchall()
            == [("tested_ok",)],
            "down: the packing scan is gone, the verdict before it stays",
        )
        check(
            one_of(conn, "SELECT station_kind FROM workplaces WHERE id = 9376") is None,
            "down: the packing table has no kind",
        )
        check(
            one_of(conn, "SELECT shipped_stage FROM production_orders WHERE id = 9377")
            == "ready",
            "down: the order shipped by packing is read by «ВТК»",
        )
        check(
            tuple(
                conn.execute(
                    "SELECT scan_assembly, scan_welding, scan_soldering, scan_testing "
                    "FROM production_settings"
                ).fetchone()
            )
            == (True, True, True, True),
            "down: the route of packing alone gets the four back",
        )
        check(
            one_of(
                conn,
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'production_settings' AND column_name = 'scan_packing'",
            )
            == 0,
            "down: the fifth tick is gone",
        )
        check(
            refused(conn, "UPDATE battery_units SET current_stage = 'packed' WHERE id = 9373"),
            "down: ck_battery_units_stage refuses packed again",
        )
    result = _alembic(backend, env, "upgrade", BEFORE_PLANT_ROUTE_DROP)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: e3c9a5d1f742 could not be applied a second time.")
        return False
    check(
        "порожніх позначок пакування заповнено 0" in result.stdout,
        "up again: the fifth tick is added and counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, "SELECT bool_or(scan_packing) FROM production_settings") is False,
            "up again: packing comes back unticked",
        )
        conn.execute(FORGET_PACKING_PLANT)
    result = _alembic(backend, env, "upgrade", "head")
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: the packing stage could not be taken on to head.")
        return False
    return True


# A string of bcrypt's shape, as core/passwords.py writes it; nothing verifies it here.
HOME_BCRYPT_SHAPED = "$2b$12$" + "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0"


def verify_home_login(backend, env, scratch_url: str) -> bool:
    """[74/95] «СК-45» (a4d8f2c6e913): the door from home, over hand-made columns.

    Down to e3c9a5d1f742, then what somebody reading the plan could have added
    by hand: the four columns in the wrong types (TEXT, a naive TIMESTAMP, a
    BIGINT chat, a naive `tg_bound_at`), one person whose «hash» is the password itself, one whole and
    bcrypt-shaped, one bcrypt-shaped without its chat; a `home_sessions` with a
    row no server issued; an `auth_settings` turned on by hand with a second row
    and no CHECK. Up: the plain password and the partial triple are cleared and
    counted by id, the whole one is kept with its naive time read as Kyiv's,
    the binding time is kept and read as Kyiv's,
    the hand-made session is gone, the switch stays on, the extra row goes and
    the three constraints bite. The planted values are cleared at the end so
    [95/95]'s long way down meets the database it knew. False when alembic
    itself fails.
    """
    print(f"[74/95] alembic downgrade {BEFORE_HOME_LOGIN}, then the door from home by hand")
    result = _alembic(backend, env, "downgrade", BEFORE_HOME_LOGIN)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: a4d8f2c6e913 could not be taken down.")
        return False
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        plain, whole, partial = [
            row[0] for row in conn.execute("SELECT id FROM workers ORDER BY id LIMIT 3").fetchall()
        ]
        conn.execute(
            "ALTER TABLE workers ADD COLUMN home_password_hash TEXT, "
            "ADD COLUMN home_password_set_at TIMESTAMP WITHOUT TIME ZONE, "
            "ADD COLUMN home_password_chat_id BIGINT, "
            "ADD COLUMN tg_bound_at TIMESTAMP WITHOUT TIME ZONE"
        )
        conn.execute("UPDATE workers SET tg_bound_at = '2026-11-09 08:30' WHERE id = %s", (whole,))
        conn.execute(
            "UPDATE workers SET home_password_hash = 'сонце2026', "
            "home_password_set_at = '2026-11-10 12:00', home_password_chat_id = 555000 "
            "WHERE id = %s",
            (plain,),
        )
        conn.execute(
            "UPDATE workers SET home_password_hash = %s, "
            "home_password_set_at = '2026-11-10 12:00', home_password_chat_id = 555001 "
            "WHERE id = %s",
            (HOME_BCRYPT_SHAPED, whole),
        )
        conn.execute(
            "UPDATE workers SET home_password_hash = %s, "
            "home_password_set_at = '2026-11-10 12:00' WHERE id = %s",
            (HOME_BCRYPT_SHAPED, partial),
        )
        conn.execute(
            "CREATE TABLE home_sessions (id SERIAL PRIMARY KEY, worker_id INTEGER, jti TEXT)"
        )
        conn.execute("INSERT INTO home_sessions (worker_id, jti) VALUES (%s, 'ручний')", (whole,))
        conn.execute(
            "CREATE TABLE auth_settings (id INTEGER PRIMARY KEY, home_login_enabled BOOLEAN)"
        )
        conn.execute("INSERT INTO auth_settings VALUES (1, true), (2, NULL)")

    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: a4d8f2c6e913 could not adopt the hand-made door.")
        return False
    out = result.stdout
    check(
        "значення не є хешем bcrypt, пароль для входу з дому стерто (1)" in out
        and "сонце2026" not in out,
        "up: the plain password is cleared and counted, never printed",
    )
    check(
        "пароль для входу з дому збережено неповно, стерто (1)" in out,
        "up: the triple without its chat is cleared and counted",
    )
    check(
        "home_sessions: прибрано записів, які не видавав сервер: 1" in out,
        "up: the session no server issued is gone",
    )
    check(
        "auth_settings: прибрано зайві записи: 1" in out
        and "увімкнено (так стояло до розгортання)" in out,
        "up: the extra settings row goes, the switch turned on by hand stays on",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        triple = "SELECT home_password_hash, home_password_set_at, home_password_chat_id "
        check(
            conn.execute(triple + "FROM workers WHERE id = %s", (plain,)).fetchone()
            == (None, None, None),
            "up: the person whose hash was the password has no home password",
        )
        check(
            conn.execute(triple + "FROM workers WHERE id = %s", (partial,)).fetchone()
            == (None, None, None),
            "up: the person without a chat has no home password",
        )
        kept = conn.execute(
            "SELECT home_password_hash, "
            "to_char(home_password_set_at AT TIME ZONE 'Europe/Kyiv', 'YYYY-MM-DD HH24:MI'), "
            "home_password_chat_id FROM workers WHERE id = %s",
            (whole,),
        ).fetchone()
        check(
            kept == (HOME_BCRYPT_SHAPED, "2026-11-10 12:00", "555001"),
            "up: the whole triple stays, its naive time read as Kyiv's, the chat as text",
        )
        bound = conn.execute(
            "SELECT data_type, (SELECT to_char(tg_bound_at AT TIME ZONE 'Europe/Kyiv', "
            "'YYYY-MM-DD HH24:MI') FROM workers WHERE id = %s) FROM information_schema.columns "
            "WHERE table_name = 'workers' AND column_name = 'tg_bound_at'",
            (whole,),
        ).fetchone()
        check(
            bound == ("timestamp with time zone", "2026-11-09 08:30"),
            "up: a hand-made naive tg_bound_at becomes timestamptz, its time read as Kyiv's",
        )
        check(
            one_of(conn, "SELECT count(*) FROM home_sessions") == 0,
            "up: home_sessions is the migration's own, empty",
        )
        check(
            conn.execute("SELECT id, home_login_enabled FROM auth_settings").fetchall()
            == [(1, True)],
            "up: one settings row, still on",
        )
        check(
            refused(
                conn,
                f"UPDATE workers SET home_password_chat_id = NULL WHERE id = {whole}",
            ),
            "head: ck_workers_home_password_whole refuses a password without its chat",
        )
        check(
            refused(conn, "INSERT INTO auth_settings (id, home_login_enabled) VALUES (2, false)"),
            "head: ck_auth_settings_singleton refuses a second row",
        )
        check(
            refused(
                conn,
                "INSERT INTO home_sessions (worker_id, jti, device_label, expires_at, created_at) "
                f"VALUES ({whole}, 'a', 'b', now() - interval '1 day', now())",
            ),
            "head: ck_home_sessions_expires_after_birth refuses an end before the birth",
        )
        conn.execute(
            "UPDATE workers SET home_password_hash = NULL, home_password_set_at = NULL, "
            "home_password_chat_id = NULL, tg_bound_at = NULL WHERE id = %s",
            (whole,),
        )
        conn.execute("UPDATE auth_settings SET home_login_enabled = false")
    return True


# D2's seven shapes, one person each (9281-9289) and a line whose person is gone:
# a chain from a registration, a same-day pair, a card that contradicts its
# journal, a kind with no date, an unknown label, a deleted worker's line, and
# the card's own dated lines: a change «з DD.MM.YYYY», a correction «діє з»
# that moves it earlier, and a change dated inside the corrected run; then the
# acts of P-154 B2: a date moved later (9287), a cancelled change (9288) and a
# same-day change back, which the card journals as a cancel (9289).
EMPLOYMENT_KINDS_PLANT = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden,
                     employment_kind, employment_kind_since) VALUES
    (9281, 'Ланцюг Оформлення', 'EK281', 'worker', false, 'official', DATE '2026-10-08'),
    (9282, 'Пара Одного Дня', 'EK282', 'worker', false, 'unofficial', DATE '2026-10-21'),
    (9283, 'Картка Проти Журналу', 'EK283', 'worker', false, 'official', DATE '2026-11-01'),
    (9284, 'Без Дати', 'EK284', 'worker', false, 'trainee', NULL),
    (9285, 'Чужа Мітка', 'EK285', 'worker', false, 'official', DATE '2026-10-31'),
    (9286, 'Дата У Рядку', 'EK286', 'worker', false, 'trainee', DATE '2026-10-10'),
    (9287, 'Пізніша Дата', 'EK287', 'worker', false, 'official', DATE '2026-10-20'),
    (9288, 'Скасована Зміна', 'EK288', 'worker', false, 'unofficial', DATE '2026-09-15'),
    (9289, 'Назад Того Ж Дня', 'EK289', 'worker', false, 'trainee', DATE '2026-10-01');
INSERT INTO worker_journal (worker_id, actor_name, action_type, details, created_at) VALUES
    (9281, 'Кадри', 'registration',
     'Додано працівника ''Ланцюг Оформлення'' (№EK281), посада: Паяльщик, права: «Працівник», '
     'оформлення: стажер', TIMESTAMPTZ '2026-09-05 09:00+03'),
    (9281, 'Кадри', 'profile',
     'Змінено профіль ''Ланцюг Оформлення'': оформлення: ''Стажер'' на ''Неофіційно''',
     TIMESTAMPTZ '2026-09-24 23:30+03'),
    (9281, 'Кадри', 'profile',
     'Змінено профіль ''Ланцюг Оформлення'': оформлення: ''Неофіційно'' на ''Офіційно'', '
     'телефон: ''—'' на ''+380660000281''', TIMESTAMPTZ '2026-10-08 10:00+03'),
    (9282, 'Кадри', 'profile',
     'Змінено профіль ''Пара Одного Дня'': оформлення: ''не вказано'' на ''Офіційно''',
     TIMESTAMPTZ '2026-10-21 10:00+03'),
    (9282, 'Кадри', 'profile',
     'Змінено профіль ''Пара Одного Дня'': оформлення: ''Офіційно'' на ''Неофіційно''',
     TIMESTAMPTZ '2026-10-21 11:00+03'),
    (9283, 'Кадри', 'profile',
     'Змінено профіль ''Картка Проти Журналу'': оформлення: ''Стажер'' на ''Неофіційно''',
     TIMESTAMPTZ '2026-10-08 10:00+03'),
    (9285, 'Кадри', 'profile',
     'Змінено профіль ''Чужа Мітка'': оформлення: ''Неофіційно'' на ''Офіціально''',
     TIMESTAMPTZ '2026-10-31 10:00+03'),
    (9286, 'Кадри', 'profile',
     'Змінено профіль ''Дата У Рядку'': оформлення: ''Неофіційно'' на ''Офіційно'' '
     'з 15.10.2026', TIMESTAMPTZ '2026-10-20 10:00+03'),
    (9286, 'Кадри', 'profile',
     'Змінено профіль ''Дата У Рядку'': оформлення ''Офіційно'': діє з 05.10.2026 '
     '(було з 15.10.2026)', TIMESTAMPTZ '2026-10-22 10:00+03'),
    (9286, 'Кадри', 'profile',
     'Змінено профіль ''Дата У Рядку'': оформлення: ''Офіційно'' на ''Стажер'' '
     'з 10.10.2026', TIMESTAMPTZ '2026-10-26 10:00+03'),
    (9287, 'Кадри', 'profile',
     'Змінено профіль ''Пізніша Дата'': оформлення: ''Неофіційно'' на ''Офіційно'' '
     'з 10.10.2026', TIMESTAMPTZ '2026-10-12 10:00+03'),
    (9287, 'Кадри', 'profile',
     'Змінено профіль ''Пізніша Дата'': оформлення ''Офіційно'': діє з 20.10.2026 '
     '(було з 10.10.2026)', TIMESTAMPTZ '2026-10-22 10:00+03'),
    (9288, 'Кадри', 'profile',
     'Змінено профіль ''Скасована Зміна'': оформлення: ''не вказано'' на ''Неофіційно'' '
     'з 15.09.2026', TIMESTAMPTZ '2026-09-15 10:00+03'),
    (9288, 'Кадри', 'profile',
     'Змінено профіль ''Скасована Зміна'': оформлення: ''Неофіційно'' на ''Офіційно'' '
     'з 06.11.2026', TIMESTAMPTZ '2026-11-06 10:00+02'),
    (9288, 'Кадри', 'profile',
     'Змінено профіль ''Скасована Зміна'': оформлення: скасовано зміну на ''Офіційно'' '
     'з 06.11.2026 — знову ''Неофіційно'' з 15.09.2026', TIMESTAMPTZ '2026-11-07 10:00+02'),
    (9289, 'Кадри', 'registration',
     'Додано працівника ''Назад Того Ж Дня'' (№EK289), посада: Паяльщик, права: «Працівник», '
     'оформлення: стажер', TIMESTAMPTZ '2026-10-01 09:00+03'),
    (9289, 'Кадри', 'profile',
     'Змінено профіль ''Назад Того Ж Дня'': оформлення: ''Стажер'' на ''Офіційно'' '
     'з 03.11.2026', TIMESTAMPTZ '2026-11-03 10:00+02'),
    (9289, 'Кадри', 'profile',
     'Змінено профіль ''Назад Того Ж Дня'': оформлення: скасовано зміну на ''Офіційно'' '
     'з 03.11.2026 — знову ''Стажер'' з 01.10.2026', TIMESTAMPTZ '2026-11-03 10:05+02'),
    (NULL, 'Кадри', 'profile',
     'Змінено профіль ''Звільнений'': оформлення: ''Стажер'' на ''Офіційно''',
     TIMESTAMPTZ '2026-10-01 10:00+03');
"""

FORGET_EMPLOYMENT_KINDS_PLANT = """
DELETE FROM worker_journal WHERE worker_id BETWEEN 9281 AND 9289
    OR (worker_id IS NULL AND details LIKE 'Змінено профіль ''Звільнений''%');
DELETE FROM workers WHERE id BETWEEN 9281 AND 9289;
"""

EMPLOYMENT_ROWS_SQL = (
    "SELECT worker_id, kind, valid_from::text FROM worker_employment_kinds "
    "WHERE worker_id BETWEEN 9281 AND 9289 ORDER BY worker_id, valid_from"
)


def verify_employment_kinds(backend, env, scratch_url: str) -> bool:
    """[75/95] «Ж-9» (f1c7a3e9b258): «Оформлення» by date.

    Down to a4d8f2c6e913 and plant D2's seven shapes. Up: the chain becomes its
    rows from the registration's day (a change typed at 23:30 Kyiv time lands
    on that Kyiv day), the same-day pair one row, the card that contradicts
    its journal an opening row, its change and a closing row by the card, the
    undated kind one row from 1970-01-01, the unknown label is skipped and the
    card's kind stands; the gone person's line is skipped; the card's own
    dated lines give their dates, and the change inside the corrected run
    takes the run's old start with it, so no closing row is needed; a date
    moved later hands the run's start back to the previous kind, a cancel and a
    same-day change back re-file the run to the kind before (P-154 B2); each
    repair is counted and the CHECK and the key bite. Down: the table is gone and its
    rows counted. Up again: the same rows. The planted rows are removed at the
    end so [95/95]'s long way down meets the database it knew.
    False when alembic itself fails.
    """
    print(f"[75/95] alembic downgrade {BEFORE_EMPLOYMENT_KINDS}, then D2's seven shapes")
    result = _alembic(backend, env, "downgrade", BEFORE_EMPLOYMENT_KINDS)
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: f1c7a3e9b258 could not be taken down.")
        return False
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(EMPLOYMENT_KINDS_PLANT)
    expected = [
        (9281, "trainee", "2026-09-05"),
        (9281, "unofficial", "2026-09-24"),
        (9281, "official", "2026-10-08"),
        (9282, "unofficial", "2026-10-21"),
        (9283, "trainee", "1970-01-01"),
        (9283, "unofficial", "2026-10-08"),
        (9283, "official", "2026-11-01"),
        (9284, "trainee", "1970-01-01"),
        (9285, "official", "2026-10-31"),
        (9286, "unofficial", "1970-01-01"),
        (9286, "official", "2026-10-05"),
        (9286, "trainee", "2026-10-10"),
        (9286, "trainee", "2026-10-15"),
        (9287, "unofficial", "1970-01-01"),
        (9287, "unofficial", "2026-10-10"),
        (9287, "official", "2026-10-20"),
        (9288, "unofficial", "2026-09-15"),
        (9288, "unofficial", "2026-11-06"),
        (9289, "trainee", "2026-10-01"),
        (9289, "trainee", "2026-11-03"),
    ]
    for attempt in ("up", "up again"):
        result = _alembic(backend, env, "upgrade", "head")
        print(result.stdout.rstrip())
        if result.returncode != 0:
            print(result.stderr.rstrip())
            print(f"\nFAIL: f1c7a3e9b258 could not be applied ({attempt}).")
            return False
        check(
            "рядків журналу з невідомим оформленням пропущено 1; "
            "закривальних рядків за карткою додано 1; "
            "рядків журналу без працівника пропущено 1" in result.stdout,
            f"{attempt}: the unknown label, the closing row and the gone line are counted",
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            rows = [tuple(row) for row in conn.execute(EMPLOYMENT_ROWS_SQL).fetchall()]
            check(rows == expected, f"{attempt}: D2's rows, one per change, the card last")
            check(
                refused(
                    conn,
                    "INSERT INTO worker_employment_kinds (worker_id, kind, valid_from) "
                    "VALUES (9284, 'офіційно', DATE '2026-11-02')",
                ),
                f"{attempt}: ck_worker_employment_kinds_kind refuses a stranger",
            )
            check(
                refused(
                    conn,
                    "INSERT INTO worker_employment_kinds (worker_id, kind, valid_from) "
                    "VALUES (9282, 'official', DATE '2026-10-21')",
                ),
                f"{attempt}: uq_worker_employment_kinds_from refuses a second row on a date",
            )
        if attempt == "up":
            result = _alembic(backend, env, "downgrade", BEFORE_EMPLOYMENT_KINDS)
            print(result.stdout.rstrip())
            if result.returncode != 0:
                print(result.stderr.rstrip())
                print("\nFAIL: f1c7a3e9b258 could not be taken down over its rows.")
                return False
            check(
                "Оформлення за датами прибрано: рядків видалено" in result.stdout,
                "down: the dropped rows are counted",
            )
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                check(
                    one_of(conn, "SELECT to_regclass('worker_employment_kinds') IS NULL"),
                    "down: the table is gone, the journal it was read from stays",
                )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(FORGET_EMPLOYMENT_KINDS_PLANT)
    return True


def verify_tablet_screens(backend, env, scratch_url: str) -> bool:
    """[76/95] «Т-13a» (d2a6f9c4e817): the screens' plan and the shell's PIN, over hand-made tables.

    Down to f1c7a3e9b258, then what somebody reading the plan could have made by
    hand: `screen_on` as TEXT and a naive `dark_beat_at` on a tablet; a
    `tablet_screen_settings` with no primary key, `weekdays` as TEXT and a naive
    `override_until`, a second row, hours backwards, an override that is not a
    word of the two and days past the mask; a
    `tablet_shell_settings` whose PIN record has a hash one byte short. Up: the
    columns get their types (the naive time read as Kyiv's), the extra row goes,
    each broken value falls back to its default and is counted, the short record
    is cleared whole, and the CHECKs bite. The planted tablet is removed at the
    end so [95/95]'s long way down meets the database it knew. False when
    alembic itself fails.
    """
    print(f"[76/95] alembic downgrade {BEFORE_TABLET_SCREENS}, then the screens' plan by hand")
    result = _alembic(backend, env, "downgrade", BEFORE_TABLET_SCREENS)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: d2a6f9c4e817 could not be taken down.")
        return False
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(
            "ALTER TABLE station_tablets ADD COLUMN screen_on TEXT, "
            "ADD COLUMN dark_beat_at TIMESTAMP WITHOUT TIME ZONE"
        )
        conn.execute(
            "INSERT INTO station_tablets (device_id, screen_on, dark_beat_at) "
            "VALUES ('harness-screen-01', 'off', '2026-11-10 21:00')"
        )
        conn.execute(
            "CREATE TABLE tablet_screen_settings (id INTEGER, on_at TIME, off_at TIME, "
            "weekdays TEXT, override VARCHAR(3), override_until TIMESTAMP WITHOUT TIME ZONE)"
        )
        conn.execute(
            "INSERT INTO tablet_screen_settings VALUES "
            "(1, '19:00', '07:00', '300', 'yes', now()), "
            "(2, '07:00', '19:00', '63', NULL, NULL)"
        )
        conn.execute(
            "CREATE TABLE tablet_shell_settings (id INTEGER PRIMARY KEY, pin_salt BYTEA, "
            "pin_hash BYTEA, pin_iterations INTEGER, pin_set_at TIMESTAMPTZ)"
        )
        conn.execute(
            "INSERT INTO tablet_shell_settings VALUES "
            "(1, decode(repeat('ab', 16), 'hex'), decode(repeat('cd', 31), 'hex'), 600000, now())"
        )

    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: d2a6f9c4e817 could not adopt the hand-made plan.")
        return False
    out = result.stdout
    check(
        "station_tablets.screen_on: тип виправлено на BOOLEAN" in out
        and "station_tablets.dark_beat_at: час без поясу прочитано як київський" in out,
        "up: the two tablet columns get their types",
    )
    check(
        "tablet_screen_settings: прибрано зайві записи: 1" in out,
        "up: the second row of the plan goes",
    )
    check(
        "tablet_screen_settings.weekdays: стовпчик іншого типу замінено" in out
        and "tablet_screen_settings.override_until: час без поясу прочитано як київський" in out
        and "tablet_screen_settings: первинний ключ додано" in out,
        "up: the hand-made plan gets its column types and its primary key",
    )
    check(
        "години за замовчуванням 1; ручне слово прибрано 1; кінець без ручного прибрано 0; "
        "дні за замовчуванням 1; розклад увімкнено 1" in out,
        "up: each broken value of the plan falls back and is counted",
    )
    check(
        "неповний чи хибний запис PIN стерто (1)" in out,
        "up: the PIN record one byte short is cleared and counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            conn.execute(
                "SELECT id, to_char(on_at, 'HH24:MI'), to_char(off_at, 'HH24:MI'), weekdays, "
                "by_schedule, override, override_until FROM tablet_screen_settings"
            ).fetchall()
            == [(1, "07:00", "19:00", 63, True, None, None)],
            "up: one row of the plan, at the defaults",
        )
        check(
            conn.execute(
                "SELECT screen_on, to_char(dark_beat_at AT TIME ZONE 'Europe/Kyiv', "
                "'YYYY-MM-DD HH24:MI') FROM station_tablets WHERE device_id = 'harness-screen-01'"
            ).fetchone()
            == (False, "2026-11-10 21:00"),
            "up: «off» became false, the naive dark beat was read as Kyiv's",
        )
        check(
            conn.execute(
                "SELECT pin_salt, pin_hash, pin_iterations, pin_set_at FROM tablet_shell_settings"
            ).fetchall()
            == [(None, None, None, None)],
            "up: the shell's row stays, its record cleared whole",
        )
        check(
            conn.execute(
                "SELECT data_type FROM information_schema.columns WHERE table_name = "
                "'tablet_screen_settings' AND column_name IN ('weekdays', 'override_until') "
                "ORDER BY column_name"
            ).fetchall()
            == [("timestamp with time zone",), ("smallint",)],
            "up: weekdays is a smallint again, the override's end a moment with its zone",
        )
        check(
            refused(conn, "INSERT INTO tablet_screen_settings (id) VALUES (1)"),
            "head: the plan's primary key refuses a second copy of row 1",
        )
        check(
            refused(conn, "UPDATE tablet_screen_settings SET on_at = '20:00'"),
            "head: ck_tablet_screen_settings_hours refuses an evening before the morning",
        )
        check(
            refused(conn, "UPDATE tablet_screen_settings SET override = 'x'"),
            "head: ck_tablet_screen_settings_override refuses a third word",
        )
        check(
            refused(conn, "UPDATE tablet_screen_settings SET override_until = now()"),
            "head: ck_tablet_screen_settings_until refuses an end with no override",
        )
        check(
            refused(conn, "INSERT INTO tablet_shell_settings (id) VALUES (2)"),
            "head: ck_tablet_shell_settings_singleton refuses a second row",
        )
        check(
            refused(
                conn,
                "UPDATE tablet_shell_settings SET pin_salt = decode(repeat('ab', 16), 'hex'), "
                "pin_hash = decode(repeat('cd', 31), 'hex'), pin_iterations = 600000, "
                "pin_set_at = now()",
            ),
            "head: ck_tablet_shell_settings_pin_whole refuses a hash one byte short",
        )
        check(
            refused(
                conn,
                "UPDATE tablet_shell_settings SET pin_salt = decode(repeat('ab', 16), 'hex'), "
                "pin_hash = decode(repeat('cd', 32), 'hex'), pin_iterations = 1000, "
                "pin_set_at = now()",
            ),
            "head: ck_tablet_shell_settings_pin_rounds refuses a thousand rounds",
        )
        conn.execute("DELETE FROM station_tablets WHERE device_id = 'harness-screen-01'")
    return True


PRINT_MODE_PRINTERS = """
INSERT INTO printers
    (code, label_uk, usb_serial, device_fallback,
     width_mm, height_mm, gap_mm, darkness, speed) VALUES
    ('pm_drawn', 'Принтер малюнком',     'PMAAAA01', 'MOCK', 58, 40, 3, 12, 4),
    ('pm_typo',  'Принтер з помилкою',   'PMAAAA02', 'MOCK', 58, 40, 3, 12, 4),
    ('pm_empty', 'Принтер без значення', 'PMAAAA03', 'MOCK', 58, 40, 3, 12, 4);
"""


def verify_print_mode(backend, env, scratch_url: str) -> bool:
    """[77/95] «НЛ-1a» (e5b8c2d7f413): `printers.print_mode` over a hand-made column.

    Down to d2a6f9c4e817, then what somebody reading the plan could have made by
    hand: `print_mode` as TEXT under a CHECK named `ck_printers_print_mode`
    that holds another rule, and three planted printers — one on «picture»,
    one misspelt «Picture », one empty. Up: the empty value and every printer
    already there become «text» and are counted, the misspelt one becomes
    «text» and is counted apart (a printer never starts drawing without its
    test print), the valid «picture» stays, the hand-made CHECK is replaced,
    and the real one refuses a third word and an empty value. Down: the
    printers that drew pictures are counted and the column goes. Up again:
    every printer is on «text». The planted printers are removed at the end so
    [95/95]'s long way down meets the database it knew. False when alembic
    itself fails.
    """
    print(f"[77/95] alembic downgrade {BEFORE_PRINT_MODE}, then a hand-made print_mode")
    result = _alembic(backend, env, "downgrade", BEFORE_PRINT_MODE)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: e5b8c2d7f413 could not be taken down.")
        return False
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(PRINT_MODE_PRINTERS)
        conn.execute(
            "ALTER TABLE printers ADD COLUMN print_mode TEXT "
            "CONSTRAINT ck_printers_print_mode CHECK (print_mode <> 'never')"
        )
        conn.execute(
            "UPDATE printers SET print_mode = CASE code WHEN 'pm_drawn' THEN 'picture' "
            "WHEN 'pm_typo' THEN 'Picture ' END"
        )
        printers = one_of(conn, "SELECT count(*) FROM printers")

    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: e5b8c2d7f413 could not adopt the hand-made print_mode.")
        return False
    out = result.stdout
    check(
        f"printers.print_mode: принтерів на «Шрифт принтера» — {printers - 2}" in out,
        "up: every empty value becomes «text», counted",
    )
    check(
        "printers.print_mode: невідомий вид наклейок замінено на «Шрифт принтера» — 1" in out,
        "up: the misspelt «Picture » becomes «text», counted apart",
    )
    check(
        "printers.print_mode: перевірку ck_printers_print_mode замінено" in out,
        "up: the hand-made CHECK of the same name is replaced",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            conn.execute(
                "SELECT code, print_mode FROM printers "
                "WHERE code IN ('pm_drawn', 'pm_empty', 'pm_typo') ORDER BY code"
            ).fetchall()
            == [("pm_drawn", "picture"), ("pm_empty", "text"), ("pm_typo", "text")],
            "up: the valid «picture» stays, the other two are «text»",
        )
        check(
            one_of(conn, "SELECT count(*) FROM printers WHERE print_mode = 'text'")
            == printers - 1,
            "up: every printer that was there before is on «text»",
        )
        check(
            one_of(
                conn,
                "SELECT data_type || ':' || is_nullable || ':' || column_default "
                "FROM information_schema.columns WHERE table_name = 'printers' "
                "AND column_name = 'print_mode'",
            )
            == "character varying:NO:'text'::character varying",
            "up: VARCHAR, NOT NULL, defaulted to «text»",
        )
        check(
            refused(conn, "UPDATE printers SET print_mode = 'bitmap' WHERE code = 'pm_typo'"),
            "head: ck_printers_print_mode refuses a third word",
        )
        check(
            refused(conn, "UPDATE printers SET print_mode = NULL WHERE code = 'pm_typo'"),
            "head: print_mode refuses an empty value",
        )

    result = _alembic(backend, env, "downgrade", BEFORE_PRINT_MODE)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: e5b8c2d7f413 could not be taken down a second time.")
        return False
    check(
        "повернуто до шрифту принтера — 1" in result.stdout,
        "down: the one printer that drew pictures is counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(
                conn,
                "SELECT count(*) FROM information_schema.columns WHERE table_name = 'printers' "
                "AND column_name = 'print_mode'",
            )
            == 0,
            "down: the column is gone",
        )

    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: e5b8c2d7f413 could not come up a second time.")
        return False
    check(
        f"printers.print_mode: принтерів на «Шрифт принтера» — {printers}" in result.stdout,
        "up again: every printer starts on «text»",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute("DELETE FROM printers WHERE code IN ('pm_drawn', 'pm_empty', 'pm_typo')")
    return True


def verify_worker_removals(backend, env, scratch_url: str) -> bool:
    """[78/95] «ДЛ-1b» (c8e3f1a7d529): the tombstone and its back-fill over planted damage.

    Down to b4e8a2d6c915, then: a hand-made `worker_removals` with a row of its
    own, two kept cards, the notes of 18.11.2026 — number 9601 twice beside one
    card and once beside the other (a number in several notes), number 9602
    beside a card that is gone (the mark's worker NULL), number 9603 beside a
    card while another live card holds 9603 today (P-159 amendment 1, A6) —
    and a void reason no CHECK allowed, the CHECK itself dropped. Up: the
    hand-made table goes aside with its row, one tombstone per number (9601
    kept by the card with more marks, 9602 with no kept card, 9603 filed
    without a code, its number in the plan), the notes relabelled `merge`, the
    stray reason repaired, the new CHECKs bite and a removal without a number
    stands. Down: the tombstones counted, the hand-made table back in its
    place, the notes `reset_worker` again. Up again: the same three
    tombstones. The planted rows and the hand-made table
    are removed at the end so [95/95]'s long way down meets the database it
    knew. False when alembic itself fails.
    """
    print(f"[78/95] alembic downgrade {BEFORE_WORKER_REMOVALS}, then planted notes")
    result = _alembic(backend, env, "downgrade", BEFORE_WORKER_REMOVALS)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c8e3f1a7d529 could not be taken down.")
        return False
    note_1 = WORKER_REMOVALS_NOTE.format(code="9601")
    note_2 = WORKER_REMOVALS_NOTE.format(code="9602")
    note_3 = WORKER_REMOVALS_NOTE.format(code="9603")
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(WORKER_REMOVALS_PLANT)
        for row in (
            (9611, 9611, 9611, note_1, "reset_worker"),
            (9612, 9611, 9612, note_1, "reset_worker"),
            (9613, 9612, 9613, note_1, "reset_worker"),
            (9614, None, 9614, note_2, "reset_worker"),
            (9615, 9612, 9615, "Директор", "oops"),
            (9616, 9612, 9616, note_3, "reset_worker"),
        ):
            conn.execute(WORKER_REMOVALS_VOIDED, row)

    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c8e3f1a7d529 could not adopt the planted damage.")
        return False
    out = result.stdout
    check(
        "worker_removals: таблицю, створену вручну, відкладено як worker_removals_hand_made "
        "(рядків: 1)" in out,
        "up: the hand-made table goes aside with its row, counted",
    )
    check(
        "voided_attendances.reason: невідома причина замінена на «reset_worker» — 1" in out,
        "up: the void reason nobody allowed is repaired, counted",
    )
    check(
        "номер 9601 — відмітки біля кількох карток" in out,
        "up: a number noted beside two cards is said",
    )
    check(
        "номер 9602 — картки, біля якої лишилися відмітки, уже немає" in out,
        "up: a number whose kept card is gone is said",
    )
    check(
        "номер 9603 уже має інша картка — записано без номера, номер лишається за нею" in out,
        "up: a number a live card holds is said",
    )
    check(
        "записано 3 (номери: 9601, 9602, 9603); відміток переозначено на «merge»: 5" in out,
        "up: three tombstones filed, five notes relabelled",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            conn.execute(
                "SELECT plan->>'number', unique_code, kind, kept_worker_id, removed_worker_id, "
                "plan->>'source', (plan->>'marks')::int FROM worker_removals "
                "WHERE plan->>'number' IN ('9601', '9602', '9603') ORDER BY plan->>'number'"
            ).fetchall()
            == [
                ("9601", "9601", "merged", 9611, None, "manual 18.11.2026", 3),
                ("9602", "9602", "merged", None, None, "manual 18.11.2026", 1),
                ("9603", None, "merged", 9612, None, "manual 18.11.2026", 1),
            ],
            "up: 9601 kept by the card with more marks, 9602 with no kept card, "
            "9603 filed without a code because a live card holds it",
        )
        check(
            conn.execute(
                "SELECT id, reason FROM voided_attendances WHERE id BETWEEN 9611 AND 9616 "
                "ORDER BY id"
            ).fetchall()
            == [
                (9611, "merge"),
                (9612, "merge"),
                (9613, "merge"),
                (9614, "merge"),
                (9615, "reset_worker"),
                (9616, "merge"),
            ],
            "up: the notes are `merge`, the stray reason `reset_worker`",
        )
        check(
            one_of(conn, "SELECT count(*) FROM worker_removals_hand_made") == 1,
            "up: the hand-made row is kept aside, untouched",
        )
        check(
            refused(
                conn,
                "INSERT INTO worker_removals (kind, unique_code) VALUES ('merged', '9601')",
            ),
            "head: uq_worker_removals_code refuses a number filed twice",
        )
        check(
            refused(conn, "INSERT INTO worker_removals (kind, unique_code) VALUES ('gone', 'X1')"),
            "head: ck_worker_removals_kind refuses a third kind",
        )
        check(
            refused(
                conn,
                "INSERT INTO worker_removals (kind, unique_code, kept_worker_id) "
                "VALUES ('empty', 'X2', 9611)",
            ),
            "head: ck_worker_removals_kept refuses an empty card with a kept card",
        )
        check(
            refused(conn, "INSERT INTO worker_removals (kind, unique_code) VALUES ('empty', ' ')"),
            "head: ck_worker_removals_code refuses a blank number",
        )
        check(
            not refused(conn, "INSERT INTO worker_removals (kind) VALUES ('empty'), ('empty')"),
            "head: removals without a number stand side by side",
        )
        conn.execute("DELETE FROM worker_removals WHERE unique_code IS NULL AND plan = '{}'::jsonb")
        check(
            refused(conn, "UPDATE voided_attendances SET reason = 'oops' WHERE id = 9615"),
            "head: ck_voided_attendances_reason refuses a reason it does not name",
        )
        check(
            refused(
                conn,
                "INSERT INTO worker_distinct_pairs (worker_a_id, worker_b_id) VALUES (9612, 9611)",
            ),
            "head: ck_worker_distinct_pairs_order refuses a pair the wrong way round",
        )

    result = _alembic(backend, env, "downgrade", BEFORE_WORKER_REMOVALS)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c8e3f1a7d529 could not be taken down a second time.")
        return False
    out = result.stdout
    check(
        "Буде втрачено записів про видалені картки: 3" in out,
        "down: the tombstones are counted before they go",
    )
    check(
        "worker_removals: таблицю, створену вручну, повернуто на місце" in out,
        "down: the hand-made table is put back",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(
                conn,
                "SELECT count(*) FROM voided_attendances WHERE id IN (9611, 9612, 9613, 9614, "
                "9616) AND reason = 'reset_worker'",
            )
            == 5,
            "down: the notes are `reset_worker` again",
        )
        check(
            one_of(conn, "SELECT count(*) FROM worker_removals WHERE note = 'вручну'") == 1,
            "down: the hand-made table holds its own row again",
        )

    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c8e3f1a7d529 could not come up a second time.")
        return False
    check(
        "записано 3 (номери: 9601, 9602, 9603)" in result.stdout,
        "up again: the same three tombstones",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(
            "DELETE FROM worker_removals WHERE plan->>'number' IN ('9601', '9602', '9603')"
        )
        conn.execute("DELETE FROM voided_attendances WHERE id BETWEEN 9611 AND 9616")
        conn.execute("DELETE FROM workers WHERE id IN (9611, 9612, 9616)")
        conn.execute("DROP TABLE worker_removals_hand_made")
    return True


def verify_hall_tables(backend, env, scratch_url: str) -> bool:
    """[79/95] «Я-19» (d4a9e2c7b158): every stub of the hall becomes a row, over planted damage.

    Down to c8e3f1a7d529. First a scheme whose only stub has a code that is
    not a code («Стіл 1»): up must STOP, naming it, and leave the revision and
    the scheme as they were -- a drawn table is never deleted. Then the damage
    the migration repairs: stubs `y19_new1` (a soldering bench) and `y19_new2`
    (a stage outside the five), a stub «Y19_Have » over the switched-on row
    `y19_have` that stands nowhere on the scheme, the day plan of 14.03.2031
    keyed by all three stubs (people on two), the day of 15.03.2031 naming the
    row already beside a card for its stub. Up: two rows minted switched off
    with no first switch-on, the row linked untouched and dated, the scheme
    by id only at version + 1, the first day re-keyed with its people, the
    second day left alone, and both CHECKs bite. Down: the dates counted, the
    minted rows stay rows. Up again: nothing on paper. The planted rows and
    days go, the scheme comes back as it was, so [95/95]'s long way down meets
    the database it knew. False when alembic itself fails.
    """
    print(
        f"[79/95] alembic downgrade {BEFORE_HALL_TABLES}, then hall stubs: one that is "
        "not a code (the migration stops), then stubs, a stub over a row, a dated plan"
    )
    result = _alembic(backend, env, "downgrade", BEFORE_HALL_TABLES)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: d4a9e2c7b158 could not be taken down.")
        return False

    def write_hall(conn: psycopg.Connection, items: list[dict]) -> None:
        conn.execute(
            "UPDATE canvas_documents SET items = %s::jsonb WHERE doc_key = 'hall'",
            (json.dumps(items, ensure_ascii=False),),
        )

    with psycopg.connect(scratch_url, autocommit=True) as conn:
        original_items, original_version = conn.execute(
            "SELECT items, version FROM canvas_documents WHERE doc_key = 'hall'"
        ).fetchone()
        bad = [HALL_TABLES_ZONE, _hall_stub("y19-bad", 40, "Стіл 1", "Стіл", "soldering")]
        write_hall(conn, bad)

    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    check(
        result.returncode != 0
        and "код «Стіл 1» (елемент y19-bad) — не код стола" in result.stdout + result.stderr,
        "up over a stub that is not a code: the migration stops and names it",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, "SELECT version_num FROM alembic_version") == BEFORE_HALL_TABLES,
            "the stop leaves the revision where it was",
        )
        check(
            one_of(conn, "SELECT items FROM canvas_documents WHERE doc_key = 'hall'") == bad
            and one_of(conn, "SELECT count(*) FROM workplaces WHERE code LIKE 'стіл%%'") == 0,
            "the stop leaves the scheme as drawn and makes no row",
        )
        conn.execute(
            "INSERT INTO workplaces (code, station_kind, label_uk, is_active) "
            "VALUES ('y19_have', 'welding', 'Зварка наявна', true)"
        )
        have_id = one_of(conn, "SELECT id FROM workplaces WHERE code = 'y19_have'")
        write_hall(
            conn,
            [
                HALL_TABLES_ZONE,
                _hall_stub("y19-1", 40, "y19_new1", "  Пайка   нова ", "soldering"),
                _hall_stub("y19-2", 120, "y19_new2", "", "painting"),
                _hall_stub("y19-3", 200, "Y19_Have ", "Інша назва", None),
            ],
        )
        hall_version = one_of(conn, "SELECT version FROM canvas_documents WHERE doc_key = 'hall'")
        conn.execute(
            "INSERT INTO canvas_documents (doc_key, items, version, updated_at) VALUES "
            "('personnel_2031_03_14', %s::jsonb, 3, now()), "
            "('personnel_2031_03_15', %s::jsonb, 5, now())",
            (
                json.dumps(
                    [
                        _plan_card("c1", [9801, 9802], planned_code="y19_new1"),
                        _plan_card("c2", [], planned_code="y19_new2"),
                        _plan_card("c3", [9803], planned_code="Y19_Have "),
                    ]
                ),
                json.dumps(
                    [
                        _plan_card("d1", [9804], workplace_id=have_id),
                        _plan_card("d2", [], planned_code="Y19_Have "),
                    ]
                ),
            ),
        )

    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: d4a9e2c7b158 could not repair the planted stubs.")
        return False
    out = result.stdout
    check(
        "Схема залу: заготовок 3 — створено вимкнених столів 2, прив'язано наявних 1, "
        "етап не з п'яти скинуто: 1" in out,
        "up: three stubs — two rows minted, one linked, one unknown stage dropped, counted",
    )
    check(
        "Плани розподілу: карток переведено на столи 3, планів переписано 1" in out,
        "up: the dated plan's three cards re-keyed; the day naming the row is left",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        rows = conn.execute(
            "SELECT code, station_kind, label_uk, is_active, first_on_at IS NOT NULL "
            "FROM workplaces WHERE code LIKE 'y19%%' ORDER BY code"
        ).fetchall()
        check(
            rows
            == [
                ("y19_have", "welding", "Зварка наявна", True, True),
                ("y19_new1", "soldering", "Пайка нова", False, False),
                ("y19_new2", None, "y19_new2", False, False),
            ],
            "up: the minted rows are off and never on, names folded or the code; "
            "the row that had the code keeps its own name and stage and is dated",
        )
        ids = dict(conn.execute("SELECT code, id FROM workplaces WHERE code LIKE 'y19%%'").fetchall())
        items, version = conn.execute(
            "SELECT items, version FROM canvas_documents WHERE doc_key = 'hall'"
        ).fetchone()
        check(
            [item["payload"] for item in items if item["kind"] == "workplace"]
            == [
                {"workplace_id": ids["y19_new1"]},
                {"workplace_id": ids["y19_new2"]},
                {"workplace_id": ids["y19_have"]},
            ]
            and version == hall_version + 1,
            "up: the scheme names every table by id, nothing on paper, version + 1",
        )
        day_items, day_version = conn.execute(
            "SELECT items, version FROM canvas_documents WHERE doc_key = 'personnel_2031_03_14'"
        ).fetchone()
        check(
            [(card["payload"].get("workplace_id"), card["payload"]["people"]) for card in day_items]
            == [(ids["y19_new1"], [9801, 9802]), (ids["y19_new2"], []), (ids["y19_have"], [9803])]
            and not any("planned_code" in card["payload"] for card in day_items)
            and day_version == 4,
            "up: the dated plan follows its stubs to their rows, people kept, version + 1",
        )
        kept_items, kept_version = conn.execute(
            "SELECT items, version FROM canvas_documents WHERE doc_key = 'personnel_2031_03_15'"
        ).fetchone()
        check(
            kept_items[1]["payload"].get("planned_code") == "Y19_Have " and kept_version == 5,
            "up: a day that already names the row keeps its stub card -- two cards for one "
            "table would refuse its next save",
        )
        check(
            refused(
                conn,
                "UPDATE canvas_documents SET items = items || "
                "'[{\"kind\": \"workplace\", \"payload\": {\"planned_code\": \"y19_x\"}}]'"
                "::jsonb WHERE doc_key = 'hall'",
            ),
            "head: ck_canvas_documents_hall_no_paper refuses a table on paper in the hall",
        )
        check(
            refused(conn, "UPDATE workplaces SET is_active = true WHERE code = 'y19_new1'"),
            "head: ck_workplaces_first_on refuses an active table that never was switched on",
        )
        check(
            not refused(
                conn,
                "INSERT INTO workplaces (code, label_uk, is_active) VALUES ('y19_hand', 'Рука', true)",
            ),
            "head: a row written by hand takes now() as its first switch-on",
        )

    result = _alembic(backend, env, "downgrade", BEFORE_HALL_TABLES)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: d4a9e2c7b158 could not be taken down a second time.")
        return False
    check(
        "workplaces.first_on_at прибрано: столів, що втратили дату першого ввімкнення" in result.stdout,
        "down: the dates that go are counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, "SELECT count(*) FROM workplaces WHERE code IN ('y19_new1', 'y19_new2')")
            == 2
            and one_of(
                conn,
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'workplaces' AND column_name = 'first_on_at'",
            )
            == 0,
            "down: the column goes, the minted rows stay rows",
        )

    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: d4a9e2c7b158 could not come up a second time.")
        return False
    check(
        "Схема залу: заготовок немає — столи не створювалися" in result.stdout,
        "up again: nothing on paper, nothing minted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(
            "DELETE FROM canvas_documents "
            "WHERE doc_key IN ('personnel_2031_03_14', 'personnel_2031_03_15')"
        )
        conn.execute(
            "UPDATE canvas_documents SET items = %s::jsonb, version = %s WHERE doc_key = 'hall'",
            (json.dumps(original_items, ensure_ascii=False), original_version),
        )
        conn.execute("DELETE FROM workplaces WHERE code LIKE 'y19%%'")
    return True


ORDER_ROUTE_COLUMNS = "scan_assembly, scan_welding, scan_soldering, scan_testing, scan_packing"
# The plant's route the back-fill copies: «Збірка · ВТК».
ORDER_ROUTE_PLANT_TICKS = (True, False, False, True, False)
ORDER_ROUTE_PLANT_SETTINGS = """
UPDATE production_settings
    SET scan_assembly = true, scan_welding = false, scan_soldering = false,
        scan_testing = true, scan_packing = false;
"""
ORDER_ROUTE_PLANT = (
    ORDER_ROUTE_PLANT_SETTINGS
    + """
INSERT INTO production_orders (id, order_number, customer, status) VALUES
    (9381, 'ORD-ZV5-A', 'ТОВ «Маршрут»', 'placed');
INSERT INTO production_orders (id, order_number, customer, status, cancelled_at) VALUES
    (9382, 'ORD-ZV5-B', 'ТОВ «Маршрут»', 'cancelled', now());
INSERT INTO production_orders (id, order_number, customer, status, shipped_at, shipped_stage)
    VALUES
    (9383, 'ORD-ZV5-C', 'ТОВ «Маршрут»', 'shipped', now(), 'assembled'),
    (9384, 'ORD-ZV5-D', 'ТОВ «Маршрут»', 'shipped', now(), NULL),
    (9385, 'ORD-ZV5-E', 'ТОВ «Маршрут»', 'shipped', now(), 'packed');
"""
)
# What somebody reading the plan could have added by hand: five nullable
# columns with no default and a CHECK of the same name with another rule; one
# order with NULL ticks beside set ones, one with every tick off.
ORDER_ROUTE_BY_HAND = """
ALTER TABLE production_orders
    ADD COLUMN scan_assembly BOOLEAN, ADD COLUMN scan_welding BOOLEAN,
    ADD COLUMN scan_soldering BOOLEAN, ADD COLUMN scan_testing BOOLEAN,
    ADD COLUMN scan_packing BOOLEAN,
    ADD CONSTRAINT ck_production_orders_route_not_empty CHECK (true);
UPDATE production_orders
    SET scan_assembly = NULL, scan_welding = false, scan_soldering = NULL,
        scan_testing = true, scan_packing = NULL
    WHERE id = 9381;
UPDATE production_orders
    SET scan_assembly = false, scan_welding = false, scan_soldering = false,
        scan_testing = false, scan_packing = false
    WHERE id = 9382;
"""
FORGET_ORDER_ROUTE_PLANT = "DELETE FROM production_orders WHERE id BETWEEN 9381 AND 9386"


def _order_ticks(conn: psycopg.Connection, order_id: int) -> tuple:
    return tuple(
        conn.execute(
            f"SELECT {ORDER_ROUTE_COLUMNS} FROM production_orders WHERE id = {order_id}"
        ).fetchone()
    )


def _orders_by_status(conn: psycopg.Connection) -> tuple[int, int]:
    """The orders the back-fill takes from the plant, and the shipped ones."""
    return (
        one_of(
            conn, "SELECT count(*) FROM production_orders WHERE status IN ('placed', 'cancelled')"
        ),
        one_of(conn, "SELECT count(*) FROM production_orders WHERE status = 'shipped'"),
    )


def verify_order_route(backend, env, scratch_url: str) -> bool:
    """[80/95] «ЗВ-5» (b8f4d2e6a917): «Етапи зі сканером» move onto each order.

    Down to a4e7c2b9d153 and plant, under a plant route of «Збірка · ВТК», an
    order in work, a cancelled one and three shipped ones (by «Збірка», with no
    stage, by «Пакування»). Up: the placed and the cancelled take the plant's
    ticks, each shipped one every stage up to its stage (NULL is «ВТК»), each
    repair counted; the CHECK bites and a new row takes the four work stages.
    Down again, the columns made by hand -- nullable, no default, a CHECK of
    the same name that allows anything -- with NULL ticks beside set ones and a
    row with every tick off. Up: the NULL ticks take their defaults, the empty
    row the plant's route, the real CHECK replaces the false one. The planted
    rows are removed at the end so [95/95]'s long way down meets the database
    it knew; the plant's route is dropped at head by «ЗВ-5c» and comes back
    down as the whole line. False when alembic itself fails.
    """
    print(f"[80/95] alembic downgrade {BEFORE_ORDER_ROUTE}, then orders under a short plant route")
    result = _alembic(backend, env, "downgrade", BEFORE_ORDER_ROUTE)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: b8f4d2e6a917 could not be taken down.")
        return False
    check(
        "[MIGRATION] production_orders.scan_* dropped" in result.stdout,
        "down: the five ticks are dropped and the forgotten routes counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(
                conn,
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'production_orders' AND column_name IN ("
                "'scan_assembly', 'scan_welding', 'scan_soldering', 'scan_testing', "
                "'scan_packing')",
            )
            == 0,
            "down: production_orders has no scan_ column",
        )
        conn.execute(ORDER_ROUTE_PLANT)
        from_plant, from_shipped = _orders_by_status(conn)

    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: b8f4d2e6a917 could not be applied over the planted orders.")
        return False
    check(
        f"{from_plant} placed/cancelled orders took the plant's route, "
        f"{from_shipped} shipped orders took the stages up to their shipped stage, "
        "0 orders had empty ticks filled with the defaults, "
        "0 orders with no ticked stage took the plant's route" in result.stdout,
        "up: every order is back-filled and each repair counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            _order_ticks(conn, 9381) == ORDER_ROUTE_PLANT_TICKS,
            "up: the order in work takes the plant's «Збірка · ВТК»",
        )
        check(
            _order_ticks(conn, 9382) == ORDER_ROUTE_PLANT_TICKS,
            "up: the cancelled order takes the plant's «Збірка · ВТК»",
        )
        check(
            _order_ticks(conn, 9383) == (True, False, False, False, False),
            "up: the order shipped by «Збірка» reads «Збірка» alone",
        )
        check(
            _order_ticks(conn, 9384) == (True, True, True, True, False),
            "up: the order shipped with no stage reads through «ВТК»",
        )
        check(
            _order_ticks(conn, 9385) == (True, True, True, True, True),
            "up: the order shipped by «Пакування» reads all five",
        )
        check(
            refused(
                conn,
                "UPDATE production_orders SET scan_assembly = false, scan_testing = false "
                "WHERE id = 9381",
            ),
            "up: ck_production_orders_route_not_empty refuses an order with no tick",
        )
        check(
            refused(conn, "UPDATE production_orders SET scan_welding = NULL WHERE id = 9381"),
            "up: a tick is NOT NULL",
        )
        conn.execute(
            "INSERT INTO production_orders (id, order_number, customer, status) "
            "VALUES (9386, 'ORD-ZV5-F', 'ТОВ «Маршрут»', 'placed')"
        )
        check(
            _order_ticks(conn, 9386) == (True, True, True, True, False),
            "up: a new order takes the four work stages, «Пакування» off",
        )
        conn.execute("DELETE FROM production_orders WHERE id = 9386")

    print(f"[80/95] alembic downgrade {BEFORE_ORDER_ROUTE}, then the five ticks by hand")
    result = _alembic(backend, env, "downgrade", BEFORE_ORDER_ROUTE)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: b8f4d2e6a917 could not be taken down a second time.")
        return False
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        # «ЗВ-5c»'s downgrade brought the plant's row back as the whole line;
        # the short route is planted again for the empty order to take.
        conn.execute(ORDER_ROUTE_PLANT_SETTINGS)
        conn.execute(ORDER_ROUTE_BY_HAND)
        from_plant, from_shipped = _orders_by_status(conn)
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: b8f4d2e6a917 could not be applied over hand-made columns.")
        return False
    check(
        f"{from_plant - 2} placed/cancelled orders took the plant's route, "
        f"{from_shipped} shipped orders took the stages up to their shipped stage, "
        "1 orders had empty ticks filled with the defaults, "
        "1 orders with no ticked stage took the plant's route" in result.stdout,
        "up over hand-made columns: the NULL ticks and the empty row are repaired and counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            _order_ticks(conn, 9381) == (True, False, True, True, False),
            "up: the NULL ticks take their defaults, the set ones stay",
        )
        check(
            _order_ticks(conn, 9382) == ORDER_ROUTE_PLANT_TICKS,
            "up: the order with every tick off takes the plant's route",
        )
        check(
            "scan_packing"
            in one_of(
                conn,
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'ck_production_orders_route_not_empty'",
            ),
            "up: the hand-made CHECK is replaced by the real one",
        )
        check(
            conn.execute(
                "SELECT column_name, is_nullable, column_default FROM information_schema.columns "
                "WHERE table_name = 'production_orders' AND column_name IN "
                "('scan_assembly', 'scan_packing') ORDER BY column_name"
            ).fetchall()
            == [("scan_assembly", "NO", "true"), ("scan_packing", "NO", "false")],
            "up: the hand-made columns are NOT NULL with their defaults",
        )
        conn.execute(FORGET_ORDER_ROUTE_PLANT)
    # The plant's short route needs no putting back: «ЗВ-5c» (c3f8a1d6e924)
    # dropped it on the way up, and its downgrade brings back the whole line.
    return True


def verify_order_trucks(backend, env, scratch_url: str) -> bool:
    """[81/95] «ЗВ-6» (f2b7d9c4a518): a truck becomes a row and carries its waybill.

    At head, a truck with a waybill number, a scan and an invoice beside it.
    Down to b8f4d2e6a917: the scan is deleted and counted, the number counted,
    the invoice stays, the columns and the table are gone and the old kind
    CHECK is back. Below, shipment rows of six sendings on one order and one on
    another, a hand-added `truck_id` naming no truck on a row and on a file,
    and a waybill file with no truck under a dropped kind CHECK. Up: one truck
    per sending, numbered within its order by moment then lowest row id, the
    voided row riding its press's truck; every repair counted; NOT NULL, the
    composite keys, the waybill CHECKs and the number's key bite. The planted
    rows are removed at the end so [95/95]'s long way down meets the database
    it knew. False when alembic itself fails.
    """
    print(f"[81/95] a truck with its waybill at head, then alembic downgrade {BEFORE_ORDER_TRUCKS}")
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(ORDER_TRUCKS_AT_HEAD)
    result = _alembic(backend, env, "downgrade", BEFORE_ORDER_TRUCKS)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: f2b7d9c4a518 could not be taken down over a truck with a waybill.")
        return False
    check(
        "[MIGRATION] production_order_trucks dropped; 1 waybill files deleted, "
        "1 trucks forgot their waybill number" in result.stdout,
        "down: the waybill scan deleted and the forgotten number counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, "SELECT to_regclass('production_order_trucks') IS NULL"),
            "down: the trucks table is gone",
        )
        check(
            one_of(
                conn,
                "SELECT count(*) FROM information_schema.columns WHERE column_name = 'truck_id' "
                "AND table_name IN ('production_order_shipments', 'production_order_files')",
            )
            == 0,
            "down: neither the shipments nor the files keep a truck_id",
        )
        check(
            conn.execute(
                "SELECT id FROM production_order_files WHERE order_id = 9391 ORDER BY id"
            ).fetchall()
            == [(93911,)],
            "down: the scan is gone, the invoice stays",
        )
        check(
            refused(conn, "UPDATE production_order_files SET kind = 'waybill' WHERE id = 93911"),
            "down: the old kind CHECK is back and refuses a waybill",
        )
        conn.execute(ORDER_TRUCKS_BELOW)
        trucks = one_of(
            conn,
            "SELECT count(*) FROM (SELECT 1 FROM production_order_shipments "
            "GROUP BY order_id, shipped_at, shipped_by_id, COALESCE(note, '')) g",
        )
        rows = one_of(conn, "SELECT count(*) FROM production_order_shipments")

    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: f2b7d9c4a518 could not be applied over the planted sendings.")
        return False
    check(
        f"{trucks} trucks made from the sendings already recorded, "
        f"{rows} shipment rows linked to their truck, "
        "1 shipment rows and 1 files had a truck_id naming no truck of their order cleared, "
        "1 waybill files without a truck became 'other'" in result.stdout,
        "up: one truck per sending, every row linked, each repair counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        riding = {
            row_id: (order_id, number)
            for row_id, order_id, number in conn.execute(
                "SELECT s.id, t.order_id, t.number FROM production_order_shipments s "
                "JOIN production_order_trucks t ON t.id = s.truck_id "
                "WHERE s.order_id IN (9391, 9392)"
            ).fetchall()
        }
        check(
            riding == ORDER_TRUCKS_EXPECTED,
            "up: each row rides its sending's truck, numbered by moment then lowest row id",
        )
        check(
            conn.execute(
                "SELECT number, sent_at = '2026-12-03 10:00+02', waybill_number "
                "FROM production_order_trucks WHERE order_id = 9391 AND number = 5"
            ).fetchone()
            == (5, True, None),
            "up: the truck takes its press's moment and no waybill",
        )
        check(
            one_of(conn, "SELECT truck_id IS NULL FROM production_order_files WHERE id = 93911"),
            "up: the invoice's truck_id that named no truck is cleared",
        )
        check(
            one_of(conn, "SELECT kind FROM production_order_files WHERE id = 93912") == "other",
            "up: the waybill file without a truck became 'other'",
        )
        check(
            refused(conn, "UPDATE production_order_shipments SET truck_id = NULL WHERE id = 93901"),
            "up: a shipment row's truck is NOT NULL",
        )
        other_truck = one_of(
            conn, "SELECT id FROM production_order_trucks WHERE order_id = 9392 AND number = 1"
        )
        check(
            refused(
                conn,
                f"UPDATE production_order_shipments SET truck_id = {other_truck} WHERE id = 93901",
            ),
            "up: fk_production_order_shipments_truck refuses another order's truck",
        )
        check(
            refused(
                conn,
                "INSERT INTO production_order_trucks (order_id, number, sent_at) "
                "VALUES (9391, 1, now())",
            ),
            "up: uq_production_order_trucks_order_number refuses a number twice",
        )
        check(
            refused(
                conn,
                "INSERT INTO production_order_trucks (order_id, number, sent_at) "
                "VALUES (9391, 0, now())",
            ),
            "up: ck_production_order_trucks_number refuses a truck № 0",
        )
        check(
            refused(
                conn,
                "UPDATE production_order_trucks SET waybill_number = '   ' WHERE order_id = 9391",
            ),
            "up: ck_production_order_trucks_waybill refuses a blank number",
        )
        file_insert = (
            "INSERT INTO production_order_files "
            "(order_id, kind, truck_id, filename, content_type, size_bytes, sha256, data) VALUES "
        )
        own_truck = one_of(
            conn, "SELECT id FROM production_order_trucks WHERE order_id = 9391 AND number = 1"
        )
        tail = "'x.pdf', 'application/pdf', 4, repeat('d', 64), decode('25504446', 'hex'))"
        check(
            refused(conn, file_insert + f"(9391, 'waybill', NULL, {tail}"),
            "up: ck_production_order_files_waybill_truck refuses a waybill without a truck",
        )
        check(
            refused(conn, file_insert + f"(9391, 'invoice', {own_truck}, {tail}"),
            "up: ck_production_order_files_waybill_truck refuses an invoice on a truck",
        )
        check(
            refused(conn, file_insert + f"(9391, 'waybill', {other_truck}, {tail}"),
            "up: fk_production_order_files_truck refuses another order's truck",
        )
        check(
            refused(conn, file_insert + f"(9391, 'pdf', NULL, {tail}"),
            "up: ck_production_order_files_kind still refuses an unknown kind",
        )
        conn.execute(file_insert + f"(9391, 'waybill', {own_truck}, {tail}")
        check(
            one_of(
                conn,
                f"SELECT count(*) FROM production_order_files WHERE truck_id = {own_truck}",
            )
            == 1,
            "up: a waybill scan on its own order's truck is accepted",
        )
        conn.execute(FORGET_ORDER_TRUCKS)
    return True


def verify_merge_rights(backend, env, scratch_url: str) -> bool:
    """[82/95] «ДЛ-2» (d6b3f9a2c847): the merge of duplicate cards for the keepers.

    No schema changes, so the damage is data a hand could have left: at head
    two cards hold the right personally; below, the director's post bundle is
    ticked by hand. Down: every bundle but «Програміст» loses the right, the
    card that does not wear «Програміст» loses its grant and keeps the rest,
    both counted. Up over the hand-ticked row: nothing fails, three builtins
    and three post bundles are counted, and the holders are exactly the
    programmer, the director, the shift lead, HR and the four posts' bundles --
    no senior, «Бригадир» or «Бухгалтер». The planted cards are removed at the
    end so [95/95]'s long way down meets the database it knew. False when
    alembic itself fails.
    """
    print(f"[82/95] two personal grants at head, then alembic downgrade {BEFORE_MERGE_RIGHTS}")
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(MERGE_RIGHTS_AT_HEAD)
        posts = one_of(conn, MERGE_RIGHTS_POST_BUNDLES).split(",")
        eight = ",".join(sorted({"hr", "programmer", "shift_lead", "super_admin", *posts}))
        check(
            len(set(posts)) == 4 and one_of(conn, MERGE_RIGHTS_HOLDERS) == eight,
            "head: merge_workers on «Програміст», «Директор», «Керівник зміни», "
            "«HR-Менеджер» and the bundles of the four posts, nobody else",
        )
    result = _alembic(backend, env, "downgrade", BEFORE_MERGE_RIGHTS)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: d6b3f9a2c847 could not be taken down over two personal grants.")
        return False
    check(
        "«merge_workers» знято з наборів, крім «Програміст»: 7; з особистих прав людей: 1"
        in result.stdout,
        "down: seven bundles and one card's grant lose the right, counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, MERGE_RIGHTS_HOLDERS) == "programmer",
            "down: «Програміст» alone holds merge_workers again, as c8e3f1a7d529 left it",
        )
        check(
            one_of(
                conn,
                "SELECT array_to_string(granted_permissions, ',') FROM workers WHERE id = 9481",
            )
            == "merge_workers"
            and one_of(
                conn,
                "SELECT array_to_string(granted_permissions, ',') FROM workers WHERE id = 9482",
            )
            == "print_labels",
            "down: the programmer's own grant stays, the other card keeps its other grant",
        )
        conn.execute(MERGE_RIGHTS_TICKED_BY_HAND)
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: d6b3f9a2c847 could not be applied over a bundle ticked by hand.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    check(
        "Вбудованих наборів, що отримали «merge_workers»: 3" in result.stdout
        and "«HR-менеджер», що отримали «merge_workers»: 3" in result.stdout,
        "up: the hand-ticked row is met, not doubled -- three builtins, three post bundles",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, MERGE_RIGHTS_HOLDERS) == eight,
            "up: the same eight holders as at head, and no senior, «Бригадир» or «Бухгалтер»",
        )
        conn.execute(FORGET_MERGE_RIGHTS)
    return True


def verify_request_topics(backend, env, scratch_url: str) -> bool:
    """[83/95] «ЗК-1» (e4a7c9d2f816): the written kinds of «Звернення» and their files.

    At head the database holds what only the new schema admits: a bug report
    of 700 characters, handed over from «Інше», with a context and a photo row;
    a second open bug of the same person (the narrowed open-kind index); an
    «Інше»; an old payout ask of 600 characters a hand could have left; and a
    personal grant of `answer_bug_reports` beside another right. Down: both
    rights leave every bundle and the card keeps its other right, the files
    table goes, the three written rows are deleted and the long payout is cut
    to 500 before the old CHECK and index return -- every count printed. Up:
    nothing fails, three builtins, the two post bundles and «Програміст» are
    counted, and the holders are the same as at head. The planted rows are
    removed so [95/95]'s long way down meets the database it knew. False when
    alembic itself fails.
    """
    print(f"[83/95] three written rows and a file at head, then alembic downgrade {BEFORE_REQUEST_TOPICS}")
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(REQUEST_TOPICS_AT_HEAD)
        holders = one_of(conn, REQUEST_TOPICS_HOLDERS)
        bundles = len(holders.split(",")) if holders else 0
        posts = one_of(conn, REQUEST_TOPICS_POST_BUNDLES)
        check(
            bundles == 4 + posts and posts == 2,
            "head: answer_staff_requests on «Директор», «Програміст», «HR-Менеджер» and "
            "the two post bundles, answer_bug_reports on «Програміст» alone",
        )
    result = _alembic(backend, env, "downgrade", BEFORE_REQUEST_TOPICS)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: e4a7c9d2f816 could not be taken down over written rows and a file.")
        return False
    check(
        f"знято з наборів: {bundles}; з особистих прав людей: 1" in result.stdout,
        "down: every bundle and the one card lose both rights, counted",
    )
    check(
        "«інше», «помилка» видалено: 3; довгих текстів обрізано до 500 символів: 1"
        in result.stdout,
        "down: the three written rows deleted, the long payout cut, counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, REQUEST_TOPICS_HOLDERS) == "",
            "down: no bundle holds either right",
        )
        check(
            one_of(
                conn,
                "SELECT array_to_string(granted_permissions, ',') FROM workers WHERE id = 9491",
            )
            == "print_labels",
            "down: the card keeps its other grant",
        )
        check(
            one_of(conn, "SELECT to_regclass('worker_request_files') IS NULL"),
            "down: the files table is gone",
        )
        check(
            one_of(
                conn,
                "SELECT string_agg(kind || ':' || length(message), ',') "
                "FROM worker_requests WHERE worker_id = 9491",
            )
            == "payout:500",
            "down: only the payout ask is left, cut to 500 characters",
        )
        check(
            refused(
                conn,
                "INSERT INTO worker_requests (worker_id, worker_name, kind, message) "
                "VALUES (9491, 'Звертальник Вигаданий', 'bug', 'ні')",
            ),
            "down: the old CHECK refuses a written kind again",
        )
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: e4a7c9d2f816 could not be applied again after its own downgrade.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    check(
        "Вбудованих наборів, що отримали «answer_staff_requests»: 3" in result.stdout
        and f"«HR-менеджер», що отримали «answer_staff_requests»: {posts}" in result.stdout
        and "Вбудованих наборів, що отримали «answer_bug_reports»: 1" in result.stdout,
        "up: three builtins, the two post bundles and «Програміст» counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, REQUEST_TOPICS_HOLDERS) == holders,
            "up: the same holders as at head",
        )
        conn.execute(FORGET_REQUEST_TOPICS)
    return True


def verify_assistant(backend, env, scratch_url: str) -> bool:
    """[84/95] «ПМ-1a» (c5e9a3d71f24): the assistant's four tables and its right.

    New tables only, so nothing is repaired before a constraint; what has to
    hold is the way down over live rows. At head a conversation with a question
    and an answer, a day's counters, a saved settings row and a personal grant
    of `use_assistant` beside another right. Down: the right leaves every bundle
    and the card keeps its other right, counted; the four tables go with their
    rows. Up: nothing fails, the three builtins and the three post bundles are
    counted, and the holders are the same as at head. The planted person is
    removed so [95/95]'s long way down meets the database it knew. False when
    alembic itself fails.
    """
    print(f"[84/95] a conversation and a personal grant at head, then alembic downgrade {BEFORE_ASSISTANT}")
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(ASSISTANT_AT_HEAD)
        holders = one_of(conn, ASSISTANT_HOLDERS)
        bundles = len(holders.split(",")) if holders else 0
        posts = one_of(conn, ASSISTANT_POST_BUNDLES)
        check(
            bundles == 3 + posts and posts >= 1,
            "head: use_assistant on «Директор», «Програміст», «Керівник зміни» and the post bundles",
        )
    result = _alembic(backend, env, "downgrade", BEFORE_ASSISTANT)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c5e9a3d71f24 could not be taken down over a conversation and a grant.")
        return False
    check(
        f"«use_assistant» знято з наборів: {bundles}; з особистих прав людей: 1" in result.stdout,
        "down: every bundle and the one card lose the right, counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(one_of(conn, ASSISTANT_HOLDERS) == "", "down: no bundle holds the right")
        check(
            one_of(
                conn,
                "SELECT array_to_string(granted_permissions, ',') FROM workers WHERE id = 9501",
            )
            == "print_labels",
            "down: the card keeps its other grant",
        )
        check(one_of(conn, ASSISTANT_TABLES) == 0, "down: the four tables are gone")
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c5e9a3d71f24 could not be applied again after its own downgrade.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    check(
        "Вбудованих наборів, що отримали «use_assistant»: 3" in result.stdout
        and f"що отримали «use_assistant»: {posts}" in result.stdout,
        "up: three builtins and the post bundles counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(one_of(conn, ASSISTANT_TABLES) == 4, "up: the four tables are back")
        check(one_of(conn, ASSISTANT_HOLDERS) == holders, "up: the same holders as at head")
        conn.execute(FORGET_ASSISTANT)
    return True


def verify_plant_route_drop(backend, env, scratch_url: str) -> bool:
    """[85/95] «ЗВ-5c» (c3f8a1d6e924): the plant-wide ticks dropped.

    At head the five columns and their CHECK are gone. Down to c5e9a3d71f24:
    the five come back NOT NULL with the old defaults -- the whole line -- and
    the CHECK refuses a row with no tick again. Then the damage somebody could
    have done by hand on a rollback: a route of «Збірка» alone, `scan_packing`
    and the CHECK already dropped. Up over it: nothing fails, the forgotten
    route is named, and the columns are gone. False when alembic itself fails.
    """
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(one_of(conn, PLANT_ROUTE_COUNT) == 0, "head: production_settings has no scan_ column")
        check(one_of(conn, PLANT_ROUTE_CHECK) == 0, "head: the plant's route CHECK is gone")
    print(f"[85/95] alembic downgrade {BEFORE_PLANT_ROUTE_DROP}, then a short route by hand")
    result = _alembic(backend, env, "downgrade", BEFORE_PLANT_ROUTE_DROP)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c3f8a1d6e924 could not be taken down.")
        return False
    check(
        "[MIGRATION] production_settings.scan_* restored as the whole line" in result.stdout,
        "down: the restore is reported",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            conn.execute(
                "SELECT column_name, is_nullable, column_default FROM information_schema.columns "
                "WHERE table_name = 'production_settings' AND column_name LIKE 'scan\\_%' "
                "ORDER BY column_name"
            ).fetchall()
            == [
                ("scan_assembly", "NO", "true"),
                ("scan_packing", "NO", "false"),
                ("scan_soldering", "NO", "true"),
                ("scan_testing", "NO", "true"),
                ("scan_welding", "NO", "true"),
            ],
            "down: the five ticks are back, NOT NULL with their old defaults",
        )
        check(
            tuple(
                conn.execute(
                    f"SELECT {', '.join(PLANT_ROUTE_COLUMNS)} FROM production_settings WHERE id = 1"
                ).fetchone()
                or ()
            )
            in ((), (True, True, True, True, False)),
            "down: the settings row reads the whole line",
        )
        check(
            refused(
                conn,
                "UPDATE production_settings SET scan_assembly = false, scan_welding = false, "
                "scan_soldering = false, scan_testing = false, scan_packing = false",
            )
            or one_of(conn, "SELECT count(*) FROM production_settings") == 0,
            "down: ck_production_settings_route_not_empty refuses no tick again",
        )
        check(one_of(conn, PLANT_ROUTE_CHECK) == 1, "down: the CHECK is back")
        conn.execute("INSERT INTO production_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING")
        conn.execute(PLANT_ROUTE_BY_HAND)
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c3f8a1d6e924 could not be applied over a hand-dropped column.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    check(
        "the plant row's forgotten route was not the whole line (assembly)" in result.stdout,
        "up over hand damage: the short route is named, the missing column is no failure",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(one_of(conn, PLANT_ROUTE_COUNT) == 0, "up: the columns are gone again")
        check(one_of(conn, PLANT_ROUTE_CHECK) == 0, "up: the CHECK is gone again")
    return True


def verify_manage_assistant(backend, env, scratch_url: str) -> bool:
    """[86/95] «ПМ-1a» S3 (d7a2c4f9b631): the assistant's money settings, a right of their own.

    Nothing is constrained, so nothing is repaired; what has to hold is the way
    down over a live grant and back. At head the right sits on «Директор» and
    «Програміст» and nowhere else, and a card holds it beside another right.
    Down: the two bundles and the card lose it, counted, and the card keeps its
    other right. Up: the two builtins are counted and the holders are the same
    as at head. The planted person is removed so [95/95]'s long way down meets
    the database it knew. False when alembic itself fails.
    """
    print(
        f"[86/95] a personal grant of manage_assistant at head, "
        f"then alembic downgrade {BEFORE_MANAGE_ASSISTANT}"
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(MANAGE_ASSISTANT_AT_HEAD)
        holders = one_of(conn, MANAGE_ASSISTANT_HOLDERS)
        check(
            holders == "programmer,super_admin",
            "head: manage_assistant on «Директор» and «Програміст» only",
        )
    result = _alembic(backend, env, "downgrade", BEFORE_MANAGE_ASSISTANT)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: d7a2c4f9b631 could not be taken down over a grant.")
        return False
    check(
        "«manage_assistant» знято з наборів: 2; з особистих прав людей: 1" in result.stdout,
        "down: the two bundles and the one card lose the right, counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(one_of(conn, MANAGE_ASSISTANT_HOLDERS) == "", "down: no bundle holds the right")
        check(
            one_of(
                conn,
                "SELECT array_to_string(granted_permissions, ',') FROM workers WHERE id = 9511",
            )
            == "print_labels",
            "down: the card keeps its other grant",
        )
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: d7a2c4f9b631 could not be applied again after its own downgrade.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    check(
        "Вбудованих наборів, що отримали «manage_assistant»: 2" in result.stdout,
        "up: the two builtins counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, MANAGE_ASSISTANT_HOLDERS) == holders, "up: the same holders as at head"
        )
        conn.execute(FORGET_MANAGE_ASSISTANT)
    return True


def verify_manage_pay_rates(backend, env, scratch_url: str) -> bool:
    """[87/95] «БХ-2a» (e4b8c2f6a917): the rates and the rules of «Оплати», a right of their own.

    Nothing is constrained, so nothing is repaired; what has to hold is the seed
    and the way down and back. At head the right sits on every bundle holding
    export_salary except the builtin «Бухгалтер». Two cards are planted at head,
    one granting the right and one revoking it. Down: every bundle and both cards
    lose it, counted, and the granting card keeps its other right. Below, a
    hand-made bundle with export_salary, a card holding export_salary only
    personally and an HR card with it revoked are planted. Up: the hand-made
    bundle is counted among the bundles, the first card is granted the right,
    the HR card has it revoked beside export_salary, «Бухгалтер» stays without
    it. The planted rows are removed so [95/95]'s long way down meets the
    database it knew. False when alembic itself fails.
    """
    print(
        f"[87/95] two cards holding manage_pay_rates at head, "
        f"then alembic downgrade {BEFORE_MANAGE_PAY_RATES}"
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        holders = one_of(conn, MANAGE_PAY_RATES_HOLDERS)
        payers = one_of(conn, EXPORT_SALARY_HOLDERS)
        expected = ",".join(code for code in payers.split(",") if code != "accountant")
        check(
            "accountant" in payers.split(",") and holders == expected,
            "head: manage_pay_rates on every holder of export_salary but «Бухгалтер»",
        )
        granted_at_head = one_of(conn, MANAGE_PAY_RATES_GRANTED)
        revoked_at_head = one_of(conn, MANAGE_PAY_RATES_REVOKED)
        conn.execute(MANAGE_PAY_RATES_AT_HEAD)
        people = one_of(conn, MANAGE_PAY_RATES_PEOPLE)
    result = _alembic(backend, env, "downgrade", BEFORE_MANAGE_PAY_RATES)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: e4b8c2f6a917 could not be taken down over a grant and a revoke.")
        return False
    bundles = len(holders.split(",")) if holders else 0
    check(
        f"«manage_pay_rates» знято з наборів: {bundles}; з особистих прав людей: {people}"
        in result.stdout,
        "down: every bundle and both planted cards lose the right, counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(one_of(conn, MANAGE_PAY_RATES_HOLDERS) == "", "down: no bundle holds the right")
        check(one_of(conn, MANAGE_PAY_RATES_PEOPLE) == 0, "down: no card holds the right")
        check(
            one_of(
                conn,
                "SELECT array_to_string(granted_permissions, ',') FROM workers WHERE id = 9531",
            )
            == "print_labels",
            "down: the granting card keeps its other grant",
        )
        conn.execute(MANAGE_PAY_RATES_BELOW)
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: e4b8c2f6a917 could not be applied again after its own downgrade.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    check(
        "Наборів із «export_salary», що отримали «manage_pay_rates» (крім вбудованого "
        f"«Бухгалтер»): {bundles + 1}" in result.stdout,
        "up: every holder of export_salary but «Бухгалтер» counted, the hand-made one too",
    )
    check(
        "Людей з особистим «export_salary», що отримали «manage_pay_rates»: "
        f"{granted_at_head + 1}" in result.stdout,
        "up: the card holding export_salary only personally is granted the right, counted",
    )
    check(
        "Людей зі знятим «export_salary», яким знято й «manage_pay_rates»: "
        f"{revoked_at_head + 1}" in result.stdout,
        "up: the HR card with export_salary revoked has the right revoked too, counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        after = one_of(conn, MANAGE_PAY_RATES_HOLDERS).split(",")
        check(
            sorted(after) == sorted([*holders.split(","), "payroll_desk_by_hand"]),
            "up: the holders at head and the hand-made bundle, «Бухгалтер» not among them",
        )
        check(
            one_of(
                conn,
                "SELECT array_to_string(granted_permissions, ',') FROM workers WHERE id = 9533",
            )
            == "export_salary,manage_pay_rates",
            "up: the personal export_salary carries manage_pay_rates beside it",
        )
        check(
            one_of(
                conn,
                "SELECT array_to_string(revoked_permissions, ',') FROM workers WHERE id = 9534",
            )
            == "export_salary,manage_pay_rates",
            "up: the revoked export_salary takes the HR bundle's manage_pay_rates with it",
        )
        conn.execute(FORGET_MANAGE_PAY_RATES)
    return True


def _paialshchyk_typed(conn: psycopg.Connection) -> set[tuple[str, str]]:
    """Every post or bundle label carrying «паяльщик» that is not a seeded one."""
    seeded = {new for _code, _old, new in PAIALSHCHYK_SEEDED}
    return {
        (key, label)
        for key, label in conn.execute(PAIALSHCHYK_LABELS).fetchall()
        if "паяльщи" in label.lower() and label not in seeded
    }


def verify_paialshchyk(backend, env, scratch_url: str) -> bool:
    """[88/95] «Л-4» (c9f4e2a7b318): the post is written «Паяльщик», the classifier's form.

    Labels only, so nothing is constrained and nothing is repaired; what has to
    hold is which rows move and which stay. At head the three seeded posts and
    their own bundles read the new word and no post or bundle label carries the
    old one. Down: the seeded labels go back by code, counted, and every
    hand-typed label that carries the new word stays as it is. Below, four
    hand-typed posts naming the person -- lower case, upper case, genitive,
    genitive plural, one with its own bundle --, a post that would read like
    another after the rename (with its bundle), and a material, an instruction
    and a journal line naming the tool are planted. Up: the seeded rows by code,
    the four with their case kept, the bundle with its post, the clash and its
    bundle left alone and named in the log, the tool and the journal untouched.
    Down and up again: the hand-typed ones stay rewritten, a second run finds
    nothing typed to rename. The planted rows are removed so [95/95]'s long way
    down meets the database it knew. False when alembic itself fails.
    """
    print(
        f"[88/95] the seeded solderer labels at head, then alembic downgrade "
        f"{BEFORE_PAIALSHCHYK} and hand-typed labels in four case forms"
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        specs = one_of(conn, PAIALSHCHYK_SEEDED_SPECS)
        bundles = one_of(conn, PAIALSHCHYK_SEEDED_BUNDLES)
        check(
            one_of(conn, "SELECT label_uk FROM specializations WHERE code = 'solderer'")
            == "Паяльщик",
            "head: the seeded post reads «Паяльщик»",
        )
        check(
            not any(
                "паяльни" in label.lower()
                for _key, label in conn.execute(PAIALSHCHYK_LABELS).fetchall()
            ),
            "head: no post or bundle label names the person the old way",
        )
        typed_at_head = _paialshchyk_typed(conn)
    result = _alembic(backend, env, "downgrade", BEFORE_PAIALSHCHYK)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c9f4e2a7b318 could not be taken down.")
        return False
    check(
        f"Посіяним посадам повернено «паяльник»: {specs}; їхнім наборам прав: {bundles}"
        in result.stdout,
        "down: the seeded posts and their bundles go back by code, counted",
    )
    check(
        f"Назв зі словом «паяльщик», що лишаються як введені: {len(typed_at_head)}"
        in result.stdout,
        "down: the hand-typed labels with the new word are counted as staying",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, "SELECT label_uk FROM specializations WHERE code = 'solderer'")
            == "Паяльник",
            "down: the seeded post reads «Паяльник» again",
        )
        check(
            _paialshchyk_typed(conn) == typed_at_head,
            "down: a hand-typed rewrite stays -- nothing records how it was typed",
        )
        conn.execute(PAIALSHCHYK_BELOW)
        tool_below = conn.execute(PAIALSHCHYK_TOOL).fetchone()
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c9f4e2a7b318 could not be applied over hand-typed labels.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    for line, description in (
        (
            f"Посіяних посад перейменовано за кодом: {specs}",
            "up: the seeded posts renamed by code, counted",
        ),
        (
            "Посад із назвою, введеною вручну, «паяльник» → «паяльщик»: 4",
            "up: the four hand-typed posts naming the person, counted",
        ),
        (
            f"Наборів прав перейменовано: за кодом посади {bundles}, введених вручну 1; "
            "лишено разом із посадою 1",
            "up: the seeded bundles by code, the typed bundle with its post, the clash's "
            "bundle left with its post",
        ),
        (
            "Посаду «Паяльник кабелів» не перейменовано: назву «Паяльщик кабелів» уже має "
            "інша посада — вирішіть у картці посади",
            "up: the post that would read like another is named in the log for HR",
        ),
        (
            "Людей із посадою вільним текстом зі словом «паяльник» (не чіпаємо): ",
            "up: the free-text posts are counted and left alone",
        ),
    ):
        check(line in result.stdout, description)
    expected = [
        ("l4_clash_new", "паяльщик кабелів", None),
        ("l4_clash_old", "Паяльник кабелів", "Паяльник кабелів"),
        ("l4_genitive", "Стажер паяльщика", "Стажер паяльщика"),
        ("l4_lower", "паяльщик плат", None),
        ("l4_plural", "Наставник паяльщиків", None),
        ("l4_upper", "ПАЯЛЬЩИК SMD", None),
    ]
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        planted = [tuple(row) for row in conn.execute(PAIALSHCHYK_PLANTED).fetchall()]
        check(
            planted == expected,
            "up: every case form rewritten with its case kept, the bundle with its post, "
            f"the clash and its bundle as typed -- got {planted}",
        )
        check(
            one_of(conn, PAIALSHCHYK_SEEDED_SPECS) == specs
            and one_of(conn, PAIALSHCHYK_SEEDED_BUNDLES) == bundles,
            "up: the seeded posts and their bundles read the new word again",
        )
        check(
            conn.execute(PAIALSHCHYK_TOOL).fetchone() == tool_below
            and tool_below[0] == "Жало до паяльника Л4"
            and tool_below[1] == "Перевірка паяльника Л4"
            and tool_below[2] == "Посаду змінено: Зварник → Паяльник Л4",
            "up: the material, the instruction (the tool) and the journal (history) "
            "are untouched",
        )
        typed_with_planted = _paialshchyk_typed(conn)
    result = _alembic(backend, env, "downgrade", BEFORE_PAIALSHCHYK)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c9f4e2a7b318 could not be taken down over hand-typed labels.")
        return False
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            _paialshchyk_typed(conn) == typed_with_planted,
            "down again: the four hand-typed rewrites and their bundle stay rewritten",
        )
        check(
            one_of(conn, PAIALSHCHYK_SEEDED_SPECS) == 0,
            "down again: no seeded post keeps the new word",
        )
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c9f4e2a7b318 could not be applied again after its own downgrade.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    check(
        "Посад із назвою, введеною вручну, «паяльник» → «паяльщик»: 0" in result.stdout
        and f"Посіяних посад перейменовано за кодом: {specs}" in result.stdout,
        "up again: the seeded rows by code once more, nothing typed is left to rename",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(FORGET_PAIALSHCHYK)
    return True


def verify_password_stamp(backend, env, scratch_url: str) -> bool:
    """[89/95] «СК-52» (d3a7f1c9e254): a password's date stands only beside a password.

    At head the CHECK refuses a row whose password is taken while its date
    stays. Down to c9f4e2a7b318: the column is gone and the password with it
    stays. Below, the column is added by hand without a zone, with a date
    beside no password and one beside a password. Up: the orphan date is
    cleared and counted, the other kept and read as Kyiv's, the column is
    timestamptz and the CHECK bites. The planted rows are removed so [95/95]'s
    long way down meets the database it knew. False when alembic itself fails.
    """
    print(
        f"[89/95] the password date's CHECK at head, then alembic downgrade "
        f"{BEFORE_PASSWORD_STAMP} and a hand-made column with an orphan date"
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(PASSWORD_STAMP_AT_HEAD)
        check(
            refused(conn, "UPDATE workers SET password_hash = NULL WHERE id = 9541"),
            "head: a password's date without the password is refused",
        )
    result = _alembic(backend, env, "downgrade", BEFORE_PASSWORD_STAMP)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: d3a7f1c9e254 could not be taken down.")
        return False
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(conn.execute(PASSWORD_STAMP_COLUMN).fetchone() is None, "down: the column is gone")
        check(
            one_of(conn, "SELECT password_hash FROM workers WHERE id = 9541") == "x",
            "down: the password itself stays",
        )
        conn.execute(PASSWORD_STAMP_BELOW)
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: d3a7f1c9e254 could not be applied over a hand-made column.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    check(
        "Дат пароля без пароля очищено: 1" in result.stdout,
        "up: the date beside no password is cleared, counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, "SELECT password_set_at FROM workers WHERE id = 9542") is None,
            "up: the orphan date is gone",
        )
        kept = one_of(
            conn,
            "SELECT to_char(password_set_at AT TIME ZONE 'Europe/Kyiv', 'YYYY-MM-DD HH24:MI') "
            "FROM workers WHERE id = 9543",
        )
        check(kept == "2026-12-10 14:05", f"up: the date beside a password is kept, got {kept}")
        check(
            one_of(conn, PASSWORD_STAMP_COLUMN) == "timestamp with time zone",
            "up: the column is timestamptz",
        )
        check(
            refused(conn, "UPDATE workers SET password_hash = NULL WHERE id = 9543"),
            "up: the CHECK bites",
        )
        conn.execute(FORGET_PASSWORD_STAMP)
    return True


def verify_web_search(backend, env, scratch_url: str) -> bool:
    """[90/95] «ПМ-2b» (e8c4a2f7d193): the assistant's internet search.

    At head the seven CHECKs refuse what the service never writes. Down to
    d3a7f1c9e254: the `web_off` answer becomes `unavailable`, counted, and the
    columns go. Below, every column is added by hand of the wrong type, with a
    cap of 9000, a free search, negative counts, a third source, a source on an
    answer and pages that are not a list. Up: each repaired and counted, the
    switch typed «yes» read as on, the types right and the CHECKs biting. The
    planted rows are removed so [95/95]'s long way down meets the database it
    knew. False when alembic itself fails.
    """
    print(
        f"[90/95] the search's CHECKs at head, then alembic downgrade {BEFORE_WEB_SEARCH} "
        "and hand-made columns of the wrong type"
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(WEB_SEARCH_AT_HEAD)
        check(one_of(conn, WEB_SEARCH_TYPES) == WEB_SEARCH_TYPES_AT_HEAD, "head: the columns")
        for sql, what in WEB_SEARCH_REFUSED_AT_HEAD:
            check(refused(conn, sql), f"head: {what} is refused")
    result = _alembic(backend, env, "downgrade", BEFORE_WEB_SEARCH)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: e8c4a2f7d193 could not be taken down.")
        return False
    check(
        "Відповідей «пошук вимкнено» записано як недоступні: 1" in result.stdout,
        "down: the web_off answer becomes unavailable, counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(one_of(conn, WEB_SEARCH_TYPES) is None, "down: the columns are gone")
        check(
            one_of(conn, "SELECT error_code FROM assistant_messages WHERE id = 955112")
            == "unavailable",
            "down: the answer is the general failure",
        )
        conn.execute(WEB_SEARCH_BELOW)
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: e8c4a2f7d193 could not be applied over hand-made columns.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    for line in (
        "Налаштування пошуку асистента виправлено: перемикач 0, ліміт 1, ціна 1",
        # The answer's -1 and the question's NULL of the hand-made column.
        "Лічильників пошуку виправлено: днів 1, відповідей 2",
        "Повідомлень асистента виправлено: «Де шукати» 2, джерела 1, коди помилок 0",
    ):
        check(line in result.stdout, f"up: {line}")
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(one_of(conn, WEB_SEARCH_TYPES) == WEB_SEARCH_TYPES_AT_HEAD, "up: the types")
        settings = conn.execute(
            "SELECT web_search_enabled, web_searches_per_day, price_per_thousand_searches "
            "FROM assistant_settings WHERE id = 1"
        ).fetchone()
        check(settings == (True, 30, None), f"up: «yes» on, the cap 30, no price, got {settings}")
        messages = conn.execute(
            "SELECT id, source, web_searches, sources FROM assistant_messages "
            "WHERE id IN (955111, 955112) ORDER BY id"
        ).fetchall()
        check(
            messages == [(955111, None, 0, None), (955112, None, 0, None)],
            f"up: the sources, counts and pages repaired, got {messages}",
        )
        check(
            one_of(conn, "SELECT web_searches FROM assistant_usage_days WHERE day = '2026-01-05'")
            == 0,
            "up: the negative day is 0",
        )
        for sql, what in WEB_SEARCH_REFUSED_AT_HEAD:
            check(refused(conn, sql), f"up: {what} is refused")
        conn.execute(FORGET_WEB_SEARCH)
    return True


def verify_model_and_level(backend, env, scratch_url: str) -> bool:
    """[91/95] «ПМ-2e» (f5b9d2c8a417): the model and the level of thought per question.

    At head the four CHECKs refuse a Haiku card, a Haiku for everybody, no
    list, a sixth or a missing top level, an unknown level, a level on a
    question and a level without a model, and accept a pair of the table.
    Down to e8c4a2f7d193: the columns go, the card's model and the answer's
    model stay, and the pattern CHECK is back. Below, every column is added by
    hand of the wrong type, the card is a Haiku, the list holds a Haiku, a
    repeat and a name too long for the column, the top level is «ultra», and
    the levels sit on a question, beside no model and outside the five. Up:
    each repaired and counted, the types right and the CHECKs biting. The
    planted rows are removed so [95/95]'s long way down meets the database it
    knew. False when alembic itself fails.
    """
    print(
        f"[91/95] the model and level CHECKs at head, then alembic downgrade "
        f"{BEFORE_MODEL_LEVEL} and hand-made columns of the wrong type"
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(MODEL_LEVEL_AT_HEAD)
        check(one_of(conn, MODEL_LEVEL_TYPES) == MODEL_LEVEL_TYPES_AT_HEAD, "head: the columns")
        check(
            conn.execute(
                "SELECT public_models, public_max_effort FROM assistant_settings WHERE id = 1"
            ).fetchone()
            == ([], "medium"),
            "head: nobody but the card's model, up to «Середній», by default",
        )
        for sql, what in MODEL_LEVEL_REFUSED_AT_HEAD:
            check(refused(conn, sql), f"head: {what} is refused")
        conn.execute(MODEL_LEVEL_ACCEPTED_AT_HEAD)
    result = _alembic(backend, env, "downgrade", BEFORE_MODEL_LEVEL)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: f5b9d2c8a417 could not be taken down.")
        return False
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(one_of(conn, MODEL_LEVEL_TYPES) is None, "down: the columns are gone")
        check(
            one_of(conn, "SELECT model FROM assistant_settings WHERE id = 1")
            == "claude-fable-5-2",
            "down: the card's model stays",
        )
        check(
            one_of(conn, "SELECT model FROM assistant_messages WHERE id = 958112")
            == "claude-opus-5-5",
            "down: the answer's model stays",
        )
        check(
            refused(conn, "UPDATE assistant_settings SET model = 'gpt-5' WHERE id = 1"),
            "down: the pattern CHECK is back",
        )
        conn.execute(MODEL_LEVEL_BELOW)
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: f5b9d2c8a417 could not be applied over hand-made columns.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    for line in (
        "Налаштування моделей асистента виправлено: модель 1, «Моделі для всіх» 1, "
        "найвищий рівень 1",
        # The question's, the model-less answer's and the unknown one; Opus at max stays.
        "Рівнів роздумів у повідомленнях асистента виправлено: 3",
    ):
        check(line in result.stdout, f"up: {line}")
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(one_of(conn, MODEL_LEVEL_TYPES) == MODEL_LEVEL_TYPES_AT_HEAD, "up: the types")
        settings = conn.execute(
            "SELECT model, public_models, public_max_effort FROM assistant_settings WHERE id = 1"
        ).fetchone()
        check(
            settings == ("claude-sonnet-5-5", ["claude-opus-5-5", "claude-fable-5-2"], "medium"),
            f"up: the card is Sonnet, the known models once in the table's order, «Середній», "
            f"got {settings}",
        )
        messages = conn.execute(
            "SELECT id, model, effort FROM assistant_messages "
            "WHERE id BETWEEN 958111 AND 958114 ORDER BY id"
        ).fetchall()
        check(
            messages
            == [
                (958111, None, None),
                (958112, "claude-opus-5-5", "max"),
                (958113, None, None),
                (958114, "claude-sonnet-5-5", None),
            ],
            f"up: the levels repaired, got {messages}",
        )
        for sql, what in MODEL_LEVEL_REFUSED_AT_HEAD:
            check(refused(conn, sql), f"up: {what} is refused")
        conn.execute(FORGET_MODEL_LEVEL)
    return True


def verify_presets_and_prices(backend, env, scratch_url: str) -> bool:
    """[94/95] «ПМ-3» (c3d8f1a6b294): the presets, the price of an answer, the month's money.

    At head the three seeded models are current at their prices, the card's
    limit is $60 and ten hardest questions a day; a second current model of a
    family, a current one without prices, a free input, a name outside the
    service, a fourth family and a blank name are refused, and so are a preset
    or a price on a question, an unknown preset, a negative price or day, a day
    with no sum, a limit of nothing or none, no hardest question, and a card or
    a list outside the service, while a new name of the service passes. Down to
    c3e8f1a6b924: the table and the columns go, the card's new model and its
    list are put back on the old three and counted, and the old CHECK refuses
    the new name again. Below, the columns are added by hand, the price of the
    wrong type, with a preset on a question, an unknown preset, a negative day,
    a day with no sum, a limit of nothing and 5 000 hardest a day. Up: each
    repaired and counted, the old answers of a preset's pair given it and their
    price, the day its sum, everything biting again. The planted rows are
    removed so [95/95]'s long way down meets the database it knew. False when
    alembic itself fails.
    """
    print(
        f"[94/95] the presets' table and CHECKs at head, then alembic downgrade "
        f"{BEFORE_PRESETS} and hand-made columns"
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(PRESETS_AT_HEAD)
        check(one_of(conn, PRESETS_TYPES) == PRESETS_TYPES_AT_HEAD, "head: the columns")
        current = conn.execute(
            "SELECT id, price_input, price_output, price_cache_write, price_cache_read "
            "FROM assistant_models WHERE is_current ORDER BY id"
        ).fetchall()
        check(
            [(row[0], *(float(price) for price in row[1:])) for row in current]
            == [
                ("claude-fable-5-2", 8.0, 40.0, 10.0, 0.2),
                ("claude-opus-5-5", 4.0, 20.0, 5.0, 0.2),
                ("claude-sonnet-5-5", 2.0, 10.0, 2.5, 0.1),
            ],
            f"head: the three seeded models at the skill's prices, got {current}",
        )
        limits = conn.execute(
            "SELECT monthly_usd_limit, hardest_per_day FROM assistant_settings WHERE id = 1"
        ).fetchone()
        check(
            (float(limits[0]), limits[1]) == (60.0, 10),
            f"head: $60 a month, ten hardest a day, got {limits}",
        )
        for sql, what in PRESETS_REFUSED_AT_HEAD:
            check(refused(conn, sql), f"head: {what} is refused")
        conn.execute(PRESETS_ACCEPTED_AT_HEAD)
    result = _alembic(backend, env, "downgrade", BEFORE_PRESETS)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c3d8f1a6b294 could not be taken down.")
        return False
    check(
        "Моделі асистента повернуто до списку «ПМ-2e»: модель 1, «Моделі для всіх» 1"
        in result.stdout,
        "down: the card and its list are put back on the old three",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(one_of(conn, PRESETS_TYPES) is None, "down: the columns are gone")
        check(
            one_of(conn, "SELECT to_regclass('public.assistant_models')") is None,
            "down: the table of models is gone",
        )
        settings = conn.execute(
            "SELECT model, public_models FROM assistant_settings WHERE id = 1"
        ).fetchone()
        check(
            settings == ("claude-sonnet-5-5", ["claude-opus-5-5"]),
            f"down: Sonnet on the card, Opus 5.5 left in the list, got {settings}",
        )
        check(
            refused(conn, "UPDATE assistant_settings SET model = 'claude-opus-6' WHERE id = 1"),
            "down: the old list CHECK is back",
        )
        conn.execute(PRESETS_BELOW)
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c3d8f1a6b294 could not be applied over hand-made columns.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    for line in (
        "Колонок асистента іншого типу створено заново: 1",
        # The question's and the unknown one; then Opus at xhigh and Sonnet at high.
        "Наборів у повідомленнях асистента виправлено: 2, проставлено старим відповідям: 2",
        "Налаштування асистента виправлено: ліміт на місяць 1, найскладніших задач за день 1",
    ):
        check(line in result.stdout, f"up: {line}")
    check(
        "Цін відповідей асистента виправлено: 0, пораховано: " in result.stdout,
        "up: the old answers are priced",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(one_of(conn, PRESETS_TYPES) == PRESETS_TYPES_AT_HEAD, "up: the types")
        messages = [
            (row[0], row[1], None if row[2] is None else float(row[2]))
            for row in conn.execute(
                "SELECT id, preset, cost_usd FROM assistant_messages "
                "WHERE id BETWEEN 959111 AND 959114 ORDER BY id"
            ).fetchall()
        ]
        check(
            messages
            == [
                (959111, None, None),
                (959112, "engineering", 0.0),
                # 1 000 in at $2, 200 out at $10, one search at $0,01.
                (959113, "everyday", 0.014),
                (959114, None, 0.002),
            ],
            f"up: the presets and prices repaired, got {messages}",
        )
        days = [
            (str(row[0]), float(row[1]))
            for row in conn.execute(
                "SELECT day, cost_usd FROM assistant_usage_days "
                "WHERE day IN ('2026-02-03', '2026-02-04') ORDER BY day"
            ).fetchall()
        ]
        check(
            days == [("2026-02-03", 0.016), ("2026-02-04", 0.0)],
            f"up: the day holds its answers' sum, the empty one nothing, got {days}",
        )
        limits = conn.execute(
            "SELECT monthly_usd_limit, hardest_per_day FROM assistant_settings WHERE id = 1"
        ).fetchone()
        check(
            (float(limits[0]), limits[1]) == (60.0, 10),
            f"up: the card is back on $60 and ten, got {limits}",
        )
        for sql, what in PRESETS_REFUSED_AT_HEAD:
            check(refused(conn, sql), f"up: {what} is refused")
        conn.execute(FORGET_PRESETS)
    return True


def verify_order_drafts(backend, env, scratch_url: str) -> bool:
    """[92/95] «ЗВ-8», «ЗВ-9» (a9c4e7b2d815): drafts, the close by hand, the archive.

    At head the draft's key, its two CHECKs and its owner bite, and so do the
    three CHECKs, the NOT NULL and the archiver's key of the order. Down to
    f5b9d2c8a417: the draft, the mark, the kind and the archive are counted and
    forgotten, and the four orders stay with the status they had. Below, the
    order's columns made by hand hold one of each wrong thing. Up: each is
    repaired and counted, the one honest close stays, and everything bites
    again. The planted rows are removed so [95/95]'s long way down meets the
    database it knew. False when alembic itself fails.
    """
    print(
        f"[92/95] the drafts' and the archive's CHECKs at head, then alembic downgrade "
        f"{BEFORE_ORDER_DRAFTS} and the order's columns made by hand"
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(ORDER_DRAFTS_AT_HEAD)
        for sql, what in ORDER_DRAFTS_REFUSED_AT_HEAD:
            check(refused(conn, sql), f"head: {what} is refused")
    result = _alembic(backend, env, "downgrade", BEFORE_ORDER_DRAFTS)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: a9c4e7b2d815 could not be taken down.")
        return False
    check(
        "dropped with 1 drafts; 1 hand closes, 1 cancel kinds and 1 archive marks forgotten"
        in result.stdout,
        "down: what is forgotten is counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(conn, "SELECT to_regclass('production_order_drafts')") is None,
            "down: the drafts' table is gone",
        )
        statuses = conn.execute(
            "SELECT status FROM production_orders WHERE id BETWEEN 94810 AND 94813 ORDER BY id"
        ).fetchall()
        check(
            statuses == [("placed",), ("shipped",), ("cancelled",), ("shipped",)],
            f"down: the orders keep their status, got {statuses}",
        )
        conn.execute(ORDER_DRAFTS_BELOW)
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: a9c4e7b2d815 could not be applied over hand-made columns.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    check(
        # The NULL, the order in work and the blank reason; then the two reasons left over.
        "production_orders: 3 hand-close marks and 2 close reasons, 2 cancel kinds, "
        "1 archive marks and 1 archivers repaired" in result.stdout,
        "up: each repair is counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        rows = conn.execute(
            "SELECT id, closed_short, close_reason, cancel_kind, archived_at IS NOT NULL, "
            "archived_by_id FROM production_orders WHERE id BETWEEN 94810 AND 94813 ORDER BY id"
        ).fetchall()
        check(rows == ORDER_DRAFTS_REPAIRED, f"up: the orders repaired, got {rows}")
        check(
            one_of(conn, "SELECT count(*) FROM production_order_drafts") == 0,
            "up: the drafts begin empty",
        )
        conn.execute(
            "INSERT INTO production_order_drafts (owner_id, token, payload) "
            "VALUES (94801, 'zv8-ключ', '{}')"
        )
        for sql, what in ORDER_DRAFTS_REFUSED_AT_HEAD:
            check(refused(conn, sql), f"up: {what} is refused")
        conn.execute(FORGET_ORDER_DRAFTS)
        check(
            one_of(conn, "SELECT count(*) FROM production_order_drafts") == 0,
            "up: a card that goes takes its drafts",
        )
    return True


def verify_waybill_void(backend, env, scratch_url: str) -> bool:
    """[93/95] «ЗВ-16» (c3e8f1a6b924): 10 MiB a file, a scan taken off with its reason.

    At head both CHECKs bite. Down to a9c4e7b2d815: the scan taken off comes
    back live and is counted, the 7 MiB scan keeps its bytes under the old
    5 MiB CHECK made NOT VALID, and the invoice stays. Below, the columns made
    by hand hold a mark on the invoice, a mark without a reason and a fourth
    scan with a reason and no mark. Up: each is repaired and counted, the 7 MiB scan passes the
    new CHECK, and everything bites again. The planted rows are removed so
    [95/95]'s long way down meets the database it knew. False when alembic
    itself fails.
    """
    print(
        f"[93/95] the waybill files' CHECKs at head, then alembic downgrade "
        f"{BEFORE_WAYBILL_VOID} and the take-off columns made by hand"
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        conn.execute(WAYBILL_VOID_AT_HEAD)
        for sql, what in WAYBILL_VOID_REFUSED_AT_HEAD:
            check(refused(conn, sql), f"head: {what} is refused")
    result = _alembic(backend, env, "downgrade", BEFORE_WAYBILL_VOID)
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c3e8f1a6b924 could not be taken down.")
        return False
    check(
        "1 files taken off come back live; 1 files above 5242880 bytes kept under a "
        "NOT VALID check" in result.stdout,
        "down: what comes back is counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        check(
            one_of(
                conn,
                "SELECT count(*) FROM information_schema.columns WHERE table_name = "
                "'production_order_files' AND column_name IN "
                "('voided_at', 'voided_by_name', 'void_reason')",
            )
            == 0,
            "down: the take-off columns are gone",
        )
        check(
            one_of(conn, "SELECT count(*) FROM production_order_files WHERE id IN "
                   "(94930, 94931, 94932)")
            == 3,
            "down: every file keeps its row, the heavy one too",
        )
        check(
            one_of(
                conn,
                "SELECT convalidated FROM pg_constraint "
                "WHERE conname = 'ck_production_order_files_size'",
            )
            is False,
            "down: the old 5 MiB CHECK stands NOT VALID over the heavy file",
        )
        check(
            refused(
                conn,
                "UPDATE production_order_files SET size_bytes = 5242881 WHERE id = 94931",
            ),
            "down: a new row over 5 MiB meets the old CHECK",
        )
        conn.execute(WAYBILL_VOID_BELOW)
    result = _alembic(backend, env, "upgrade", "head")
    print(result.stdout.rstrip())
    if result.returncode != 0:
        print(result.stderr.rstrip())
        print("\nFAIL: c3e8f1a6b924 could not be applied over hand-made columns.")
        print("On the plant's server that is the backend refusing to start.")
        return False
    check(
        "production_order_files: 1 marks off a truck, 1 marks without a reason and "
        "1 reasons without a mark repaired; the size limit is 10485760 bytes" in result.stdout,
        "up: each repair is counted",
    )
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        rows = conn.execute(
            "SELECT id, voided_at IS NULL, voided_by_name, void_reason "
            "FROM production_order_files WHERE id BETWEEN 94930 AND 94933 ORDER BY id"
        ).fetchall()
        check(
            rows == [(94930, True, None, None), (94931, True, None, None),
                     (94932, True, None, None), (94933, True, None, None)],
            f"up: every file is live again, got {rows}",
        )
        check(
            one_of(
                conn,
                "SELECT convalidated FROM pg_constraint "
                "WHERE conname = 'ck_production_order_files_size'",
            )
            is True,
            "up: the 10 MiB CHECK holds every row",
        )
        for sql, what in WAYBILL_VOID_REFUSED_AT_HEAD:
            check(refused(conn, sql), f"up: {what} is refused")
        conn.execute(
            "UPDATE production_order_files SET voided_at = now(), "
            "voided_by_name = 'Офіс Накладних', void_reason = 'Не та накладна' WHERE id = 94931"
        )
        check(
            one_of(
                conn,
                "SELECT void_reason FROM production_order_files WHERE id = 94931",
            )
            == "Не та накладна",
            "up: a scan of a truck is taken off with its reason",
        )
        conn.execute(FORGET_WAYBILL_VOID)
        check(
            one_of(
                conn,
                "SELECT count(*) FROM production_order_files WHERE id BETWEEN 94930 AND 94933",
            )
            == 0,
            "up: the planted order goes with its files",
        )
    return True


def verify_floor_proof(conn: psycopg.Connection, log: str) -> None:
    """At head over the broken columns: repaired, stamped, and the CHECKs bite."""
    row = lambda jti: conn.execute(  # noqa: E731
        "SELECT proved_at = created_at, proved_station_code, geo_state, geo_lat "
        "FROM worker_sessions WHERE jti = %s",
        (jti,),
    ).fetchone()
    check(
        "стіл без часу очищено 1; хибних геопозицій очищено 1" in log
        and tuple(row("sk24broke0000000000000000000003")) == (None, None, None, None),
        "a table without a time and a position the rules refuse are cleared, and counted",
    )
    check(
        tuple(row("sk24table0000000000000000000001")) == (True, "w1_0", None, None)
        and "сесій стола позначено" in log,
        "a session a PIN or a badge opened at a kiosk is proved at its own birth, at its table",
    )
    check(
        tuple(row("sk24phone0000000000000000000002")) == (None, None, None, None),
        "a phone's row stays unproved: nothing in it says which door opened it",
    )
    check(
        one_of(
            conn,
            "SELECT count(*) FROM pg_constraint WHERE conname IN ("
            "'ck_worker_sessions_proved', 'ck_worker_sessions_geo_state', "
            "'ck_worker_sessions_geo_point')",
        )
        == 3
        and refused(
            conn,
            "UPDATE worker_sessions SET proved_station_code = 'w1_0' "
            "WHERE jti = 'sk24phone0000000000000000000002'",
        )
        and refused(
            conn,
            "UPDATE worker_sessions SET geo_state = 'spoofed' "
            "WHERE jti = 'sk24phone0000000000000000000002'",
        )
        and refused(
            conn,
            "UPDATE worker_sessions SET geo_state = 'ok' "
            "WHERE jti = 'sk24phone0000000000000000000002'",
        )
        and refused(
            conn,
            "UPDATE worker_sessions SET geo_state = 'ok', geo_lat = 91, geo_lon = 0 "
            "WHERE jti = 'sk24phone0000000000000000000002'",
        )
        and refused(
            conn,
            "UPDATE worker_sessions SET geo_state = 'denied', geo_lat = 48.4, geo_lon = 35.0 "
            "WHERE jti = 'sk24phone0000000000000000000002'",
        ),
        "from here on: a table without a time, a fifth state, «ok» without a point, a point "
        "off the globe and a point beside a refusal are refused",
    )
    conn.execute(
        "UPDATE worker_sessions SET geo_state = 'ok', geo_lat = 48.4, geo_lon = 35.0, "
        "geo_accuracy_m = 40, proved_at = now(), proved_station_code = 'w1_0' "
        "WHERE jti = 'sk24phone0000000000000000000002'"
    )
    check(
        one_of(
            conn,
            "SELECT geo_accuracy_m FROM worker_sessions "
            "WHERE jti = 'sk24phone0000000000000000000002'",
        )
        == 40,
        "and a real reading with its proof is accepted",
    )


def verify_free_article(conn: psycopg.Connection) -> None:
    """At head: a name off the scheme keeps its parts; the name's shape bites."""
    conn.execute(FREE_ARTICLE_CARDS)
    check(
        conn.execute(
            "SELECT cells_series, cells_parallel, cell_code, revision FROM battery_configs "
            "WHERE id = 9984"
        ).fetchone()
        == (6, 3, "EVE50E", 1),
        "the owner's «PRO-6S3P-21700-EVE50E-01 (стрлк)» is stored with the parts of «…-01» "
        "-- the write ck_battery_configs_article_parts refused until f3c8a1d6e924",
    )
    for sql, why in (
        ("' PRO-ЗАЙВИЙ-ПРОБІЛ'", "a space before the name"),
        ("'PRO-ЗАЙВИЙ-ПРОБІЛ '", "a space after it"),
        ("'PRO-ДВА  ПРОБІЛИ'", "two spaces in a row"),
        ("'PRO-' || chr(9) || 'ТАБ'", "a tab"),
        ("'PRO-' || chr(10) || 'РЯДОК'", "a line break, which is a command to an EZPL printer"),
        (f"'{NAME_49}'", "49 characters, one over NAME_MAX"),
        ("''", "an empty name"),
    ):
        check(
            refused(
                conn,
                f"INSERT INTO battery_configs (name, norm, is_active) VALUES ({sql}, 1, true)",
            ),
            f"ck_battery_configs_name_shape refuses {why}",
        )
    check(
        refused(
            conn,
            "INSERT INTO battery_configs (name, norm, cells_series, is_active) "
            "VALUES ('PRO-ОДНА-ЧАСТИНА-2', 1, 6, true)",
        ),
        "and ck_battery_configs_parts_together still refuses one part out of five",
    )


def verify_free_article_downgrade(conn: psycopg.Connection, log: str) -> None:
    """Below f3c8a1d6e924: the parts off the name are cleared, every name stays."""
    check(
        conn.execute(
            "SELECT cells_series, cells_parallel, form_factor, cell_code, revision "
            "FROM battery_configs WHERE id = 9984"
        ).fetchone()
        == (None, None, None, None, None)
        and conn.execute(
            "SELECT cells_series, cell_code FROM battery_configs WHERE id = 9985"
        ).fetchone()
        == (7, "EVE50E"),
        "the card named off the scheme loses its parts on the way down -- the restored "
        "CHECK demands they spell the name -- and the card by the scheme keeps its own",
    )
    check(
        dict(
            conn.execute(
                "SELECT id, name FROM battery_configs WHERE id BETWEEN 9984 AND 9986"
            ).fetchall()
        )
        == FREE_ARTICLE_NAMES,
        "and no name moved a byte in either direction",
    )
    check(
        "картка #9984 «PRO-6S3P-21700-EVE50E-01 (стрлк)»: частини складають "
        "«PRO-6S3P-21700-EVE50E-01» — частини очищено, назва без змін" in log
        and "частини очищено — 1 картка, назви не змінено." in log,
        "the log names the card whose parts were cleared, and counts it",
    )
    check(
        one_of(
            conn,
            "SELECT count(*) FROM pg_constraint WHERE conname IN "
            "('ck_battery_configs_name_shape', 'ck_battery_configs_parts_together')",
        )
        == 0
        and one_of(
            conn,
            "SELECT count(*) FROM pg_constraint "
            "WHERE conname = 'ck_battery_configs_article_parts'",
        )
        == 1
        and refused(
            conn,
            "INSERT INTO battery_configs (name, norm, cells_series, cells_parallel, "
            "form_factor, cell_code, revision, is_active) VALUES "
            "('PRO-8S3P-21700-EVE50E-01', 1, 6, 3, '21700', 'EVE50E', 1, true)",
        ),
        "the two new CHECKs went and the old one is back, biting: parts that disagree "
        "with the name are refused below this revision again",
    )


HIK_CONSTRAINTS = (
    "ck_hik_persons_status",
    "uq_hik_persons_worker",
    "uq_hik_persons_code",
    "uq_hik_persons_person_id",
    "ck_hik_persons_revoked_via",
    "fk_hik_persons_worker",
    "ck_hik_settings_singleton",
)


def verify_hik_connect(conn: psycopg.Connection, log: str) -> None:
    """What d7c3a9e5f182 made: two empty tables, every named constraint, the index."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one("SELECT count(*) FROM hik_persons") == 0
        and one("SELECT count(*) FROM hik_settings") == 0,
        "the Hik-Connect mirror and its settings are created empty: nothing is switched on",
    )
    present = {
        row[0]
        for row in conn.execute(
            "SELECT conname FROM pg_constraint WHERE conname LIKE '%hik_%'"
        ).fetchall()
    }
    check(
        set(HIK_CONSTRAINTS) <= present,
        "every named constraint is there: the states, the three keys, the way a door was "
        "taken away, the worker, the singleton",
    )
    check(
        one("SELECT to_regclass('public.ix_hik_persons_status') IS NOT NULL"),
        "and the index the reconciler reads the states by",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'hik_persons' "
            "AND data_type = 'timestamp with time zone'"
        )
        == 4,
        "every moment on the mirror is timestamptz (next attempt, last sync, created, updated)",
    )
    check(
        "Таблиці Hik-Connect створено порожніми" in log,
        "and the log says the sync starts switched off",
    )


def verify_hik_connect_refusals(conn: psycopg.Connection) -> None:
    """The seven planted rows went in; each rule bites on the row it exists for."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one("SELECT count(DISTINCT status) FROM hik_persons") == 7,
        "a mirror row sits in each of the seven states",
    )
    check(
        refused(
            conn,
            "INSERT INTO hik_persons (worker_id, hik_code, status) "
            "VALUES (9012, 'E0009012', 'deleted')",
        ),
        "a state outside the seven is refused (ck_hik_persons_status)",
    )
    check(
        refused(
            conn,
            "INSERT INTO hik_persons (worker_id, hik_code, status) "
            "VALUES (9002, 'E0099999', 'pending')",
        ),
        "a second record for one worker is refused (uq_hik_persons_worker)",
    )
    check(
        refused(
            conn,
            "INSERT INTO hik_persons (worker_id, hik_code, status) "
            "VALUES (9012, 'E0009002', 'pending')",
        ),
        "a second record under one portal code is refused (uq_hik_persons_code)",
    )
    check(
        refused(
            conn,
            "INSERT INTO hik_persons (worker_id, hik_code, hik_person_id, status) "
            "VALUES (9012, 'E0009012', 'p-9002', 'pending')",
        ),
        "a second record for one portal person is refused (uq_hik_persons_person_id)",
    )
    check(
        refused(
            conn,
            "INSERT INTO hik_persons (worker_id, hik_code, status, revoked_via) "
            "VALUES (9012, 'E0009012', 'revoked', 'deleted')",
        ),
        "a way of taking the door outside the three is refused (ck_hik_persons_revoked_via)",
    )
    second_without_code = not refused(
        conn,
        "INSERT INTO hik_persons (worker_id, hik_code, hik_person_id, status) "
        "VALUES (NULL, NULL, 'p-99', 'foreign')",
    )
    conn.execute("DELETE FROM hik_persons WHERE hik_person_id = 'p-99'")
    check(
        second_without_code,
        "a second person without a portal code is legal: many NULL codes never collide",
    )
    check(
        refused(
            conn,
            "INSERT INTO hik_persons (worker_id, hik_code, status) "
            "VALUES (987654, 'E0987654', 'pending')",
        ),
        "a record for a worker who does not exist is refused (fk_hik_persons_worker)",
    )
    check(
        refused(conn, "INSERT INTO hik_settings (id, enabled) VALUES (2, false)"),
        "a second settings row is refused (ck_hik_settings_singleton)",
    )


def verify_hik_connect_downgrade(
    conn: psycopg.Connection, log: str | None = None, *, planted: bool = False
) -> None:
    """d7c3a9e5f182 taken back down: both tables go, and the log counts what went."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one("SELECT to_regclass('public.hik_persons') IS NULL")
        and one("SELECT to_regclass('public.hik_settings') IS NULL"),
        "the Hik-Connect tables are gone below d7c3a9e5f182: the portal is run by hand again",
    )
    if log is None:
        return
    if not planted:
        check(
            "Записів Hik-Connect не було — втрачати нічого" in log,
            "and over empty tables the log says nothing is lost",
        )
        return
    check(
        "Буде втрачено записів Hik-Connect: 7 (з доступом: 1); у порталі люди залишаються"
        in log,
        "and the seven records are counted before they go, the one with access named",
    )
    check(
        "Синхронізацію Hik-Connect було увімкнено — далі портал ведуть вручну" in log,
        "and the log says the switch was on, so the portal is in human hands from here",
    )


DOOR_CONSTRAINTS = (
    "ck_door_events_source",
    "ck_door_events_direction",
    "ck_door_events_payload_size",
    "fk_door_events_worker",
    "uq_presence_days_worker_day",
    "ck_presence_days_status",
    "fk_presence_days_worker",
    "ck_work_breaks_span",
    "ck_work_breaks_days",
    "ck_work_breaks_retired",
)
DOOR_INDEXES = (
    "uq_door_events_source_external",
    "ix_door_events_worker_occurred",
    "ix_door_events_occurred",
    "ix_door_events_unlinked",
    "ix_presence_days_day",
)


def verify_door_events(conn: psycopg.Connection, log: str) -> None:
    """What f4b7d2e9a516 made: two empty tables, the six breaks, every rule, the watermark."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the door's events and the plant's breaks")
    check(
        one("SELECT count(*) FROM door_events") == 0
        and one("SELECT count(*) FROM presence_days") == 0,
        "the door's events and the days are created empty: nothing was ever scanned here",
    )
    check(
        one("SELECT count(*) FROM work_breaks WHERE deducted AND days_mask = 127") == 6
        and one("SELECT sum(extract(epoch FROM ends - starts) / 60) FROM work_breaks") == 70,
        "the six announced breaks are seeded, every day, deducted: 70 minutes a day",
    )
    present = {
        row[0]
        for row in conn.execute(
            "SELECT conname FROM pg_constraint WHERE conname LIKE ANY "
            "(ARRAY['%door_events%', '%presence_days%', '%work_breaks%'])"
        ).fetchall()
    }
    check(
        set(DOOR_CONSTRAINTS) <= present,
        "every named constraint is there: the source, the direction, the 4 KB, the worker, "
        "one day per person, the status, the break's span, days and retirement",
    )
    check(
        all(one(f"SELECT to_regclass('public.{name}') IS NOT NULL") for name in DOOR_INDEXES),
        "and the five indexes: the natural key, the person's day, the day, the relink, the tab",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'hik_settings' "
            "AND column_name = 'events_since' AND data_type = 'timestamp with time zone'"
        )
        == 1,
        "the poll's watermark is a timestamptz on the settings row",
    )
    check(
        "перерв заводу внесено: 6 (70 хв на день, віднімаються)" in log,
        "and the log names the six breaks and their seventy minutes",
    )


def verify_door_events_refusals(conn: psycopg.Connection) -> None:
    """The planted rows went in; each rule bites on the row it exists for."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one("SELECT count(*) FROM door_events WHERE worker_id IS NULL") == 2
        and one("SELECT count(*) FROM door_events WHERE NOT parsed") == 1,
        "an event with no person and an unparsed one are legal rows: nothing is dropped",
    )
    check(
        refused(
            conn,
            "INSERT INTO door_events (source, external_id, occurred_at) "
            "VALUES ('webhook', 'ev-1', now())",
        ),
        "the same event twice from one door is refused (uq_door_events_source_external)",
    )
    twice_without_id = not refused(
        conn,
        "INSERT INTO door_events (source, occurred_at) VALUES ('manual', now()), "
        "('manual', now())",
    )
    conn.execute("DELETE FROM door_events WHERE external_id IS NULL")
    check(
        twice_without_id,
        "two rows without an external id never collide: the key is partial",
    )
    check(
        refused(conn, "INSERT INTO door_events (source, occurred_at) VALUES ('fax', now())"),
        "a door outside the four is refused (ck_door_events_source)",
    )
    check(
        refused(
            conn,
            "INSERT INTO door_events (source, occurred_at, direction) "
            "VALUES ('manual', now(), 'sideways')",
        ),
        "a direction outside in / out / unknown is refused (ck_door_events_direction)",
    )
    check(
        refused(
            conn,
            "INSERT INTO door_events (source, occurred_at, payload) VALUES "
            "('manual', now(), jsonb_build_object('picture', repeat('A', 5000)))",
        ),
        "a payload past 4 KB is refused (ck_door_events_payload_size): no picture is kept",
    )
    check(
        refused(
            conn,
            "INSERT INTO door_events (source, occurred_at, worker_id) "
            "VALUES ('manual', now(), 987654)",
        ),
        "an event for a worker who does not exist is refused (fk_door_events_worker)",
    )
    check(
        refused(
            conn,
            "INSERT INTO presence_days (worker_id, day, first_in, events_count, status) "
            "VALUES (9002, '2026-10-19', now(), 1, 'closed')",
        ),
        "a second day for one person on one date is refused (uq_presence_days_worker_day)",
    )
    check(
        refused(
            conn,
            "INSERT INTO presence_days (worker_id, day, first_in, events_count, status) "
            "VALUES (9001, '2026-10-19', now(), 1, 'maybe')",
        ),
        "a status outside the three is refused (ck_presence_days_status)",
    )
    check(
        refused(
            conn,
            "INSERT INTO work_breaks (name, starts, ends, valid_from) "
            "VALUES ('x', '10:00', '09:00', '2026-10-19')",
        ),
        "a break that ends before it starts is refused (ck_work_breaks_span)",
    )
    check(
        refused(
            conn,
            "INSERT INTO work_breaks (name, starts, ends, days_mask, valid_from) "
            "VALUES ('x', '09:00', '10:00', 0, '2026-10-19')",
        ),
        "a break on no weekday is refused (ck_work_breaks_days)",
    )
    check(
        refused(
            conn,
            "INSERT INTO work_breaks (name, starts, ends, valid_from, retired_on) "
            "VALUES ('x', '09:00', '10:00', '2026-10-19', '2026-10-18')",
        ),
        "a break retired before it started is refused (ck_work_breaks_retired)",
    )


def verify_salary_run_worker(conn: psycopg.Connection, log: str) -> None:
    """What b3e8d1f4a627 made: a kind on every run, CHECKed, and a nullable
    person, SET NULL, indexed."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n what kind of payroll run, and the person it was for")
    check(
        one(
            "SELECT is_nullable || ' ' || column_default FROM information_schema.columns "
            "WHERE table_name = 'salary_report_runs' AND column_name = 'kind'"
        ).startswith("NO 'workbook'"),
        "every run has a kind, never empty, 'workbook' unless said otherwise",
    )
    check(
        one("SELECT count(*) FROM salary_report_runs WHERE kind <> 'workbook'") == 0,
        "and every run already there is the plant's workbook: no note names a person",
    )
    check(
        refused(
            conn,
            "INSERT INTO salary_report_runs (period_start, period_end, total_hours, "
            "total_salary, kind) VALUES ('2026-09-01', '2026-09-30', 0, 0, 'other')",
        ),
        "a third kind is refused (ck_salary_report_runs_kind)",
    )
    check(
        one(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'salary_report_runs' AND column_name = 'worker_id'"
        )
        == "YES",
        "every run has a person column, and it may be empty",
    )
    check(
        one(
            "SELECT count(*) FROM salary_report_runs WHERE worker_id IS NOT NULL"
        )
        == 0,
        "and it is empty on every run already there: they were all the plant's workbook",
    )
    check(
        one(
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conname = 'fk_salary_report_runs_worker_id'"
        )
        == "n",
        "fk_salary_report_runs_worker_id points at workers and sets NULL on a delete",
    )
    check(
        one(
            "SELECT count(*) FROM pg_indexes WHERE tablename = 'salary_report_runs' "
            "AND indexname = 'ix_salary_report_runs_worker_id'"
        )
        == 1,
        "ix_salary_report_runs_worker_id reads one person's runs",
    )
    check(
        "у журналі розрахунків з'явились вид і особа; "
        "відомостей однієї особи, упізнаних за приміткою: 0" in log,
        "and the log says the two columns arrived, with no person sheet to read back",
    )


def verify_salary_run_worker_downgrade(
    conn: psycopg.Connection, log: str | None = None, *, planted: bool = False
) -> None:
    """b3e8d1f4a627 taken back down: the two columns, the CHECK and the index go,
    the runs stay, counted."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    if one("SELECT to_regclass('public.salary_report_runs') IS NOT NULL"):
        check(
            one(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'salary_report_runs' "
                "AND column_name IN ('worker_id', 'kind')"
            )
            == 0
            and one(
                "SELECT count(*) FROM pg_indexes "
                "WHERE indexname = 'ix_salary_report_runs_worker_id'"
            )
            == 0
            and one(
                "SELECT count(*) FROM pg_constraint WHERE conname = 'ck_salary_report_runs_kind'"
            )
            == 0,
            "a payroll run has no kind and no person below b3e8d1f4a627; the CHECK and "
            "the index are gone",
        )
    if log is None:
        return
    if not planted:
        check(
            "Відомостей однієї особи, що втратять вид і особу: 0; самі рядки залишаються" in log,
            "and over the workbook runs alone the log says no person sheet loses them",
        )
        return
    check(
        "Відомостей однієї особи, що втратять вид і особу: 2; самі рядки залишаються" in log,
        "and both person sheets are counted, the one whose person is gone included",
    )
    check(
        one("SELECT count(*) FROM salary_report_runs WHERE id IN (9933, 9934)") == 2,
        "while both person runs stay, their names in the note",
    )


def verify_warehouses(conn: psycopg.Connection, log: str) -> None:
    """What c8f2a6d4e193 made: one default warehouse, a shelf per material that
    holds its whole total, a ledger stamped where and by whom, and CHECKs that bite."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n several warehouses: the shelves, the ledger, the refusals")
    check(
        one("SELECT count(*) FROM warehouses") == 1
        and one("SELECT name FROM warehouses WHERE is_default AND is_active") == "Склад 1",
        "one warehouse, «Склад 1», the default and switched on",
    )
    check(
        one(
            "SELECT count(*) FROM materials m LEFT JOIN material_stocks s "
            "ON s.material_id = m.id WHERE s.material_id IS NULL"
        )
        == 0
        and one(
            "SELECT count(*) FROM materials m JOIN material_stocks s ON s.material_id = m.id "
            "WHERE s.quantity <> m.current_stock"
        )
        == 0,
        "every material has its shelf on «Склад 1», holding exactly its total",
    )
    check(
        one(
            "SELECT count(*) FROM material_transactions t JOIN warehouses w "
            "ON w.id = t.warehouse_id WHERE NOT w.is_default"
        )
        == 0
        and one("SELECT count(*) FROM material_transactions WHERE actor_name <> '—'") == 0
        and one(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'material_transactions' AND column_name = 'warehouse_id'"
        )
        == "NO"
        and one(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'material_transactions' AND column_name = 'actor_name'"
        )
        == "NO",
        "every movement already there is «Склад 1»'s, recorded by «—»; both columns NOT NULL",
    )
    check(
        one(
            "SELECT count(*) FROM pg_indexes WHERE tablename = 'material_transactions' "
            "AND indexname IN ('ix_material_transactions_warehouse_ts', "
            "'ix_material_transactions_ts', 'ix_material_transactions_transfer_group')"
        )
        == 3,
        "the ledger's three new indexes are there, the period across every warehouse among them",
    )
    material = one("SELECT min(id) FROM materials")
    default = one("SELECT id FROM warehouses WHERE is_default")
    check(
        refused(
            conn,
            f"UPDATE material_stocks SET quantity = -1 WHERE material_id = {material}",
        ),
        "a shelf below zero is refused (ck_material_stocks_non_negative)",
    )
    check(
        refused(
            conn,
            "INSERT INTO warehouses (name, is_default) VALUES ('Другий основний', true)",
        ),
        "a second default warehouse is refused (uq_warehouses_default)",
    )
    check(
        refused(conn, "INSERT INTO warehouses (name) VALUES ('   ')"),
        "a warehouse with a blank name is refused (ck_warehouses_name_not_blank)",
    )
    check(
        refused(conn, f"UPDATE warehouses SET is_active = false WHERE id = {default}"),
        "the default warehouse cannot be switched off (ck_warehouses_default_active)",
    )
    check(
        refused(
            conn,
            "INSERT INTO material_transactions (material_id, warehouse_id, amount, tx_type, "
            f"actor_name) VALUES ({material}, {default}, 1, 'RETURN', 'Хтось')",
        ),
        "a return that names nobody is refused (ck_material_transactions_return_counterparty)",
    )
    check(
        refused(
            conn,
            "INSERT INTO material_transactions (material_id, warehouse_id, amount, tx_type, "
            f"actor_name) VALUES ({material}, {default}, 1, 'TRANSFER', 'Хтось')",
        )
        and refused(
            conn,
            "INSERT INTO material_transactions (material_id, warehouse_id, amount, tx_type, "
            f"actor_name, transfer_group) VALUES ({material}, {default}, 1, 'IN', 'Хтось', "
            "'00000000-0000-4000-8000-000000000001')",
        ),
        "a transfer row without its group, and a group on anything else, are refused "
        "(ck_material_transactions_transfer_group)",
    )
    check(
        refused(
            conn,
            "INSERT INTO material_transactions (material_id, warehouse_id, amount, tx_type, "
            f"actor_name) VALUES ({material}, {default}, 1, 'STEAL', 'Хтось')",
        ),
        "an unknown kind of movement is still refused (ck_material_transactions_tx_type)",
    )
    check(
        refused(
            conn,
            "INSERT INTO material_transactions (material_id, amount, tx_type, actor_name) "
            f"VALUES ({material}, 1, 'IN', 'Хтось')",
        ),
        "a movement on no warehouse is refused",
    )
    shelves = one("SELECT count(*) FROM material_stocks")
    check(
        f"залишки {shelves} матеріалів перенесено на його полиці" in log
        and "автором «—»:" in log,
        "and the log names the warehouse, counts the shelves and the stamped movements",
    )


# «Ж-4e», [31/95]: a line whose name two cards answer to once the case and the
# outer spaces are ignored -- 9750's article as typed and 9753's lower-case twin
# (ARTICLES_AS_TYPED). Planted at c8f2a6d4e193 beside the three unmatched lines
# the older stages left, so the refusal has to name an ambiguity as well as an
# absence.
BOM_LINE_TWO_CARDS = " Pro-6s3p-21700-Eve50e-01 "
BOM_LINE_TWO_CARDS_ANSWER = f"""
INSERT INTO battery_specs (id, battery_name, material_id, quantity_per_unit) VALUES
    (9812, '{BOM_LINE_TWO_CARDS}', 9601, 1);
"""

# What the refusal asks a person for: each of the four lines pointed at the card
# it belongs to, by typing that card's name -- the only key a line has below
# d6a2f8c4b519. The cards are ones nothing else in this file gives a line.
BOM_LINES_GIVEN_THEIR_CARD = """
UPDATE battery_specs SET battery_name = 'PRO-ПРИМАРА' WHERE id = 9802;
UPDATE battery_specs SET battery_name = 'PRO-ГРАМИ' WHERE id = 9803;
UPDATE battery_specs SET battery_name = 'PRO-12S2P-21700-50S-02' WHERE id = 9811;
UPDATE battery_specs SET battery_name = 'pro-6s3p-21700-eve50e-01' WHERE id = 9812;
"""

# «Ж-4e», [58/95]: lines planted at c8f2a6d4e193 the ways the plant can hold
# them -- the warehouse screen wrote by name alone and never set `battery_id`.
#
#   9830  the exact name of a card;
#   9831  a card's article in lower case with spaces around it -- one card
#         answers, so it is linked and the link is printed;
#   9832  and 9833: one card and one material under two spellings, the second
#         with a trailing space -- both resolve to (9744, 9602), so the older
#         9832 is folded onto 9833 and printed with its values;
#   9834  a line the card editor wrote (it carries the id) and 9835 the same
#         card and material typed by name with a leading space -- 9834 is the
#         older and goes, printed;
#   9836  a line with no material: linked like any other, folded with nothing
#         (the unique cannot reach a NULL);
#   9837  a name no card answers to -- the refusal; removed by hand after it;
#   9838  a name 9742 was renamed away from (rename 9861) -- linked through
#         `battery_renames`, the rule the app reads a replayed report by;
#   9839  a name whose rename (9862) lost its card (`battery_id` SET NULL) --
#         leads nowhere, so it refuses beside 9837 and goes with it.
#
# ASCII is what the lower-case line carries on purpose: lower() of Cyrillic
# depends on the database's locale, and the rehearsal must not.
BOM_LINES_AS_TYPED = """
INSERT INTO battery_specs (id, battery_name, battery_id, material_id, quantity_per_unit) VALUES
    (9830, 'PRO-ГОЛЕ-ЧИСЛО', NULL, 9601, 2),
    (9831, ' eps-3s2p-18650-50s-01  ', NULL, 9601, 3),
    (9832, 'PRO-ЛАТИНКА', NULL, 9602, 1),
    (9833, 'PRO-ЛАТИНКА ', NULL, 9602, 4),
    (9834, 'PRO-ПОРОЖНЬО', 9747, 9603, 1),
    (9835, ' PRO-ПОРОЖНЬО', NULL, 9603, 7),
    (9836, 'PRO-ГОЛЕ-ЧИСЛО', NULL, NULL, 1),
    (9837, 'PRO-НЕМАЄ-ТАКОЇ-КАРТКИ', NULL, 9604, 1),
    (9838, 'PRO-СТАРИЙ-АРТИКУЛ', NULL, 9601, 5),
    (9839, 'PRO-ПЕРЕЙМЕНОВАНА-І-ЗНИКЛА', NULL, 9602, 1);

INSERT INTO battery_renames (id, battery_id, old_name, new_name, renamed_by_name) VALUES
    (9861, 9742, 'PRO-СТАРИЙ-АРТИКУЛ', 'PRO-КРАПКА-БЕЗ-ПРОБІЛУ', 'Міграція'),
    (9862, NULL, 'PRO-ПЕРЕЙМЕНОВАНА-І-ЗНИКЛА', 'PRO-ДЕСЬ-ІНДЕ', 'Міграція');
"""


def bom_lines(conn: psycopg.Connection) -> list[tuple]:
    """Every bill-of-material line as it stands below d6a2f8c4b519, name included."""
    return conn.execute(
        "SELECT id, battery_name, battery_id, material_id, quantity_per_unit "
        "FROM battery_specs ORDER BY id"
    ).fetchall()


# «И-5b», [59/95]: two people archived before the registry existed, and the
# person who will own the bench's access. Ids 9421-9423 are this stage's own.
ARCHIVED_BEFORE_ACCESSES = """
INSERT INTO workers
    (id, full_name, unique_code, system_role, is_hidden, archived_at, archive_reason) VALUES
    (9421, 'Звільнений До Реєстру', 'D421', 'worker', false,
     TIMESTAMPTZ '2026-10-01 10:00+03', 'dismissed'),
    (9422, 'Стажер До Реєстру', 'D422', 'worker', false,
     TIMESTAMPTZ '2026-10-02 10:00+03', 'internship_failed');
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) VALUES
    (9423, 'Тримач Доступу', 'D423', 'worker', false);
"""

# A filled registry at head: one access, a closed holder row and an open one, an
# open checklist with its access step, a «Доступи» line in the person's journal,
# and the right granted to one person and refused to another by hand.
REGISTRY_AT_HEAD = """
INSERT INTO shared_accesses (id, name, kind, rotation, owner_worker_id) VALUES
    (9421, 'Пошта складу (стенд)', 'mailbox', 'manual', 9423);
INSERT INTO shared_access_holders (id, access_id, worker_id, granted_at, revoked_at) VALUES
    (9421, 9421, 9421, TIMESTAMPTZ '2026-09-01 10:00+03', TIMESTAMPTZ '2026-10-01 10:00+03'),
    (9422, 9421, 9423, TIMESTAMPTZ '2026-09-01 10:00+03', NULL);
INSERT INTO offboardings (id, worker_id, archived_at, status) VALUES
    (9421, 9421, TIMESTAMPTZ '2026-10-01 10:00+03', 'open');
INSERT INTO offboarding_steps
    (id, offboarding_id, title, kind, access_id, assignee_worker_id, status, due_at) VALUES
    (9421, 9421, 'Змінити пароль: Пошта складу (стенд)', 'access', 9421, 9423, 'open',
     TIMESTAMPTZ '2026-10-02 10:00+03');
INSERT INTO worker_journal (worker_id, actor_name, action_type, details) VALUES
    (9421, 'Директор', 'access', 'Офбординг: стенд И-5b');
UPDATE workers SET granted_permissions = ARRAY['manage_accesses'] WHERE id = 9423;
UPDATE workers SET revoked_permissions = ARRAY['manage_accesses'] WHERE id = 9422;
"""

FORGET_ACCESS_PEOPLE = """
DELETE FROM worker_journal WHERE worker_id BETWEEN 9421 AND 9423;
DELETE FROM workers WHERE id BETWEEN 9421 AND 9423;
"""

ACCESS_TABLES = ("shared_accesses", "shared_access_holders", "offboardings", "offboarding_steps")

# «И-5c», [60/95]: below f7c2a9d4b815 two Workspace rows with no account (the
# card could not ask for one yet) and a manual one. Ids 9431-9433 are this
# stage's own.
WORKSPACE_ROWS_WITHOUT_ADDRESS = """
INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) VALUES
    (9431, 'Власник Скриньки', 'D431', 'worker', false);
INSERT INTO shared_accesses (id, name, kind, rotation, owner_worker_id) VALUES
    (9431, 'Пошта складу (стенд И-5c)', 'mailbox', 'api_google', 9431),
    (9432, 'Пошта офісу (стенд И-5c)', 'mailbox', 'api_google', 9431),
    (9433, 'Кабінет постачальника (стенд И-5c)', 'site_account', 'manual', 9431);
"""

# At head: one row given its account and turned automatic again, and an open
# list with the leaver's suspension step.
ADDRESS_AT_HEAD = """
UPDATE shared_accesses SET account_address = 'sklad@prometeya.test', rotation = 'api_google'
    WHERE id = 9431;
INSERT INTO offboardings (id, worker_id, archived_at, status) VALUES
    (9431, 9431, TIMESTAMPTZ '2026-10-20 10:00+03', 'open');
INSERT INTO offboarding_steps
    (id, offboarding_id, title, kind, assignee_worker_id, status, due_at) VALUES
    (9431, 9431, 'Призупинити акаунт Google: petro@prometeya.test', 'google', 9431, 'open',
     TIMESTAMPTZ '2026-10-21 10:00+03');
"""

FORGET_WORKSPACE_ROWS = """
DELETE FROM offboarding_steps WHERE id = 9431;
DELETE FROM offboardings WHERE id = 9431;
DELETE FROM shared_accesses WHERE id BETWEEN 9431 AND 9433;
DELETE FROM workers WHERE id = 9431;
"""


# «И-5f», the tail of [60/95]: at head one mailbox left automatic with its
# address, and an author on it.
AUTOMATIC_ROW_AT_HEAD = """
UPDATE shared_accesses
    SET account_address = 'office@prometeya.test', rotation = 'api_google',
        last_rotated_at = TIMESTAMPTZ '2026-10-29 10:00+02', last_rotated_by_id = 9431
    WHERE id = 9432;
"""


def rotated_by_column(conn: psycopg.Connection) -> int:
    return conn.execute(
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_name = 'shared_accesses' AND column_name = 'last_rotated_by_id'"
    ).fetchone()[0]


def verify_manual_rotation(conn: psycopg.Connection, log: str, *, relabelled: int) -> None:
    """What c4e7a2d9f316 made: the author column with its FK, and no automatic row left."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n «И-5f»: the shared mailbox rotated by hand, and who rotated it")
    check(rotated_by_column(conn) == 1, "shared_accesses has last_rotated_by_id")
    check(
        "Доступів «через Google Workspace» переведено на зміну пароля вручну за "
        f"посиланням: {relabelled}" in log,
        f"the re-label is counted in the log ({relabelled}) -- a second run finds nothing",
    )
    check(
        one("SELECT count(*) FROM shared_accesses WHERE rotation = 'api_google'") == 0
        and one("SELECT rotation FROM shared_accesses WHERE id = 9432") == "manual"
        and one("SELECT account_address FROM shared_accesses WHERE id = 9432")
        == "office@prometeya.test"
        and one("SELECT count(*) FROM shared_accesses WHERE id BETWEEN 9431 AND 9433") == 3,
        "no access is automatic any more; the mailbox kept its address and its stamp, "
        "and no row was lost",
    )
    check(
        refused(
            conn,
            "UPDATE shared_accesses SET last_rotated_by_id = 999999 WHERE id = 9432",
        ),
        "and the author is a person who exists (fk_shared_accesses_rotated_by)",
    )


def verify_manual_rotation_downgrade(
    conn: psycopg.Connection, log: str, *, authors: int
) -> None:
    """c4e7a2d9f316 taken back down: the author counted and dropped, the rotation kept."""
    check(rotated_by_column(conn) == 0, "below c4e7a2d9f316 last_rotated_by_id is gone")
    check(
        f"Буде втрачено записів, хто змінив пароль доступу: {authors}" in log,
        f"the authors dropped are counted ({authors})",
    )


def account_address_column(conn: psycopg.Connection) -> int:
    return conn.execute(
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_name = 'shared_accesses' AND column_name = 'account_address'"
    ).fetchone()[0]


def verify_account_address(conn: psycopg.Connection, log: str, *, repaired: int) -> None:
    """What f7c2a9d4b815 made: the column, the repair, the two CHECKs, the `google` step."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n «И-5c»: the Google account a Workspace access rotates")
    check(account_address_column(conn) == 1, "shared_accesses has account_address")
    check(
        "Доступів «через Google» без адреси акаунта переведено на ручну зміну пароля: "
        f"{repaired}" in log,
        f"the repair is counted in the log ({repaired})",
    )
    if repaired:
        check(
            one(
                "SELECT count(*) FROM shared_accesses WHERE id IN (9431, 9432) "
                "AND rotation = 'manual' AND account_address IS NULL"
            )
            == 2
            and one("SELECT rotation FROM shared_accesses WHERE id = 9433") == "manual"
            and one("SELECT count(*) FROM shared_accesses WHERE id BETWEEN 9431 AND 9433") == 3,
            "the two Workspace rows with no account became manual; no row was lost",
        )
    check(
        refused(
            conn,
            "INSERT INTO shared_accesses (name, kind, rotation, owner_worker_id) "
            "VALUES ('Без адреси', 'mailbox', 'api_google', 9431)",
        )
        and refused(
            conn,
            "INSERT INTO shared_accesses (name, kind, rotation, owner_worker_id, account_address) "
            "VALUES ('Погана адреса', 'mailbox', 'manual', 9431, 'sklad prometeya')",
        )
        and not refused(
            conn,
            "INSERT INTO shared_accesses (name, kind, rotation, owner_worker_id, account_address) "
            "VALUES ('Стенд адреси И-5c', 'mailbox', 'api_google', 9431, 'box@prometeya.test')",
        ),
        "and the CHECKs bite: an automatic rotation names its account, the account is "
        "name@domain",
    )
    conn.execute("DELETE FROM shared_accesses WHERE name = 'Стенд адреси И-5c'")


def verify_account_address_downgrade(
    conn: psycopg.Connection, log: str | None = None, *, planted: bool = False
) -> None:
    """f7c2a9d4b815 taken back down. Without `log` only the column is asked about."""
    check(account_address_column(conn) == 0, "below f7c2a9d4b815 account_address is gone")
    if log is None:
        return
    addresses, steps = (1, 1) if planted else (0, 0)
    check(
        f"Буде втрачено адрес акаунтів Google: {addresses}" in log
        and f"Кроків «google» переведено в «drive»: {steps}" in log,
        "the downgrade counts the addresses and the suspension steps it folds",
    )
    if planted:
        check(
            conn.execute(
                "SELECT kind, title, status FROM offboarding_steps WHERE id = 9431"
            ).fetchone()
            == ("drive", "Призупинити акаунт Google: petro@prometeya.test", "open"),
            "the suspension step stays, its title and status kept, its code the older 'drive'",
        )
        check(
            refused(
                conn,
                "UPDATE offboarding_steps SET kind = 'google' WHERE id = 9431",
            ),
            "and the step kinds are narrowed back: 'google' is refused",
        )


# «КЯ-1» + «КЯ-7», [61/95]: at head, a defect a solderer found at the
# soldering table (unit 9831, table 9821, worker 9820 -- rows the earlier
# stages planted) and a table that worker freed by badge. Ids 9451-9453 are
# this stage's own.
FLOOR_DEFECT_AT_HEAD = """
INSERT INTO stage_events
    (id, unit_id, stage, pass_no, source, workplace_id, worker_id, scanned_at,
     defect_reason, defect_stage) VALUES
    (9451, 9831, 'tested_defect', 1, 'found', 9821, 9820, '2026-10-25 09:00+03',
     NULL, 'Зварювання');
INSERT INTO workplace_bindings
    (id, workplace_id, worker_id, bound_at, released_at, release_reason) VALUES
    (9452, 9821, 9820, '2026-10-25 06:30+03', '2026-10-25 09:05+03', 'badge');
"""

# Below a9d3f7c1e5b2 with both CHECKs off: a source and a release reason
# neither new list knows -- the only way such a row can exist.
FLOOR_DEFECT_BY_HAND = """
ALTER TABLE stage_events DROP CONSTRAINT ck_stage_events_source;
ALTER TABLE workplace_bindings DROP CONSTRAINT ck_workplace_bindings_reason;
INSERT INTO stage_events (id, unit_id, stage, pass_no, source, scanned_at) VALUES
    (9453, 9832, 'tested_ok', 1, 'телефон', '2026-10-25 09:10+03');
INSERT INTO workplace_bindings
    (id, workplace_id, worker_id, bound_at, released_at, release_reason) VALUES
    (9454, 9821, 9820, '2026-10-25 09:20+03', '2026-10-25 10:00+03', 'обід');
"""

FORGET_FLOOR_DEFECT = """
DELETE FROM stage_events WHERE id IN (9451, 9453);
DELETE FROM workplace_bindings WHERE id IN (9452, 9454);
"""


def floor_defect_values(conn: psycopg.Connection) -> tuple[bool, bool]:
    """Whether the two CHECKs name the new values: (`found`, `badge`)."""

    def definition(name: str) -> str:
        row = conn.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = %s", (name,)
        ).fetchone()
        return row[0] if row else ""

    return (
        "'found'" in definition("ck_stage_events_source"),
        "'badge'" in definition("ck_workplace_bindings_reason"),
    )


def verify_floor_defect(conn: psycopg.Connection, log: str) -> None:
    """What a9d3f7c1e5b2 made of a source and a reason neither list knows."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n «КЯ-1» + «КЯ-7»: a defect found at a table, a table freed by badge")
    check(floor_defect_values(conn) == (True, True), "both CHECKs carry the new value")
    check(
        "stage_events.source: невідомих джерел виправлено: 1" in log
        and "workplace_bindings.release_reason: невідомих причин виправлено: 1" in log,
        "the repair is counted in the log, one row each",
    )
    check(
        one("SELECT source FROM stage_events WHERE id = 9453") == "manual"
        and one("SELECT release_reason FROM workplace_bindings WHERE id = 9454") == "left",
        "the unknown source is read as «manual», the unknown reason as «left»; no row lost",
    )
    check(
        refused(
            conn,
            "INSERT INTO stage_events (unit_id, stage, pass_no, source) "
            "VALUES (9832, 'tested_ok', 1, 'телефон')",
        )
        and refused(
            conn,
            "INSERT INTO workplace_bindings "
            "(workplace_id, worker_id, bound_at, released_at, release_reason) VALUES "
            "(9821, 9820, '2026-10-25 11:00+03', '2026-10-25 11:30+03', 'обід')",
        )
        and not refused(
            conn,
            "INSERT INTO stage_events (id, unit_id, stage, pass_no, source, workplace_id) "
            "VALUES (9455, 9832, 'tested_defect', 1, 'found', 9821)",
        )
        and not refused(
            conn,
            "INSERT INTO workplace_bindings "
            "(id, workplace_id, worker_id, bound_at, released_at, release_reason) VALUES "
            "(9456, 9821, 9820, '2026-10-25 11:00+03', '2026-10-25 11:30+03', 'badge')",
        ),
        "and the CHECKs bite: a stranger is refused, «found» and «badge» are admitted",
    )
    conn.execute("DELETE FROM stage_events WHERE id = 9455")
    conn.execute("DELETE FROM workplace_bindings WHERE id = 9456")


def verify_floor_defect_downgrade(
    conn: psycopg.Connection, log: str | None = None, *, planted: bool = False
) -> None:
    """a9d3f7c1e5b2 taken back down. Without `log` only the CHECKs are asked about."""
    check(
        floor_defect_values(conn) == (False, False),
        "below a9d3f7c1e5b2 neither CHECK names «found» or «badge»",
    )
    if log is None:
        return
    count = 1 if planted else 0
    check(
        f"(стара версія зарахує його тримачеві стола): {count}" in log
        and f"Звільнень стола бейджем перечитано як «left»: {count}" in log,
        "the downgrade counts the found defects and the badge releases it folds",
    )
    if planted:
        check(
            conn.execute(
                "SELECT source, workplace_id, worker_id, defect_stage FROM stage_events "
                "WHERE id = 9451"
            ).fetchone()
            == ("station", 9821, 9820, "Зварювання")
            and conn.execute(
                "SELECT release_reason, released_at IS NOT NULL FROM workplace_bindings "
                "WHERE id = 9452"
            ).fetchone()
            == ("left", True),
            "the found defect is kept as a station verdict, the badge release as «left»",
        )


def access_tables(conn: psycopg.Connection) -> set[str]:
    names = ", ".join(f"'{name}'" for name in ACCESS_TABLES)
    return {
        row[0]
        for row in conn.execute(
            f"SELECT table_name FROM information_schema.tables WHERE table_name IN ({names})"
        ).fetchall()
    }


def verify_accesses(conn: psycopg.Connection, log: str) -> None:
    """What e3b7c9d2a614 made over a database that already had leavers."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n «И-5b»: the registry «Доступи» and the leaver's checklist")
    check(access_tables(conn) == set(ACCESS_TABLES), "the four tables are there")
    check(
        all(one(f"SELECT count(*) FROM {name}") == 0 for name in ACCESS_TABLES),
        "born empty: the people archived before the registry get no checklist written "
        "backwards -- nobody recorded what they held",
    )
    archived = one("SELECT count(*) FROM workers WHERE archived_at IS NOT NULL")
    check(
        archived >= 2
        and f"людей в архіві: {archived} — список офбордингу заднім числом не складається"
        in log,
        "and the migration counts them and says so",
    )
    bundles = {
        row[0]
        for row in conn.execute(
            "SELECT role_code FROM role_permissions WHERE permission_code = 'manage_accesses'"
        ).fetchall()
    }
    check(
        bundles == {"super_admin", "programmer"}
        and "Вбудованих наборів, що отримали «manage_accesses»: 2" in log,
        "manage_accesses is seeded to «Директор» and «Програміст» and to no other bundle -- "
        "not «Керівник зміни»",
    )
    names = ", ".join(f"'{name}'" for name in ACCESS_TABLES)
    columns = [
        row[0]
        for row in conn.execute(
            f"SELECT column_name FROM information_schema.columns WHERE table_name IN ({names})"
        ).fetchall()
    ]
    check(
        not [c for c in columns if any(w in c for w in ("password", "secret", "token"))],
        "no column of the four could hold a secret: names, holders, dates and hints only",
    )
    check(
        not refused(
            conn,
            "INSERT INTO worker_journal (worker_id, actor_name, action_type, details) "
            "VALUES (NULL, 'Стенд И-5b', 'access', 'Стенд')",
        ),
        "the person's journal takes 'access'",
    )
    conn.execute("DELETE FROM worker_journal WHERE actor_name = 'Стенд И-5b'")
    check(
        refused(
            conn,
            "INSERT INTO shared_accesses (name, kind, rotation, owner_worker_id) "
            "VALUES ('   ', 'mailbox', 'manual', 9423)",
        )
        and refused(
            conn,
            "INSERT INTO shared_accesses (name, kind, rotation, owner_worker_id) "
            "VALUES ('Сейф', 'safe', 'manual', 9423)",
        )
        and refused(
            conn,
            "INSERT INTO shared_accesses (name, kind, rotation) "
            "VALUES ('Без відповідального', 'mailbox', 'manual')",
        )
        and refused(
            conn,
            "INSERT INTO offboardings (worker_id, archived_at, status) VALUES (9421, now(), 'done')",
        ),
        "and the CHECKs bite: a blank name, an unknown kind, an access nobody owns, a "
        "closed checklist without its closing time",
    )


def verify_accesses_downgrade(
    conn: psycopg.Connection, log: str | None = None, *, planted: bool = False
) -> None:
    """e3b7c9d2a614 taken back down: the tables, the right and the journal code go.

    Without `log` - the long way down in [95/95], to revisions whose rights and
    journal are older shapes -- only the tables are asked about.
    """
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(not access_tables(conn), "below e3b7c9d2a614 the four registry tables are gone")
    if log is None:
        return
    check(
        one("SELECT count(*) FROM role_permissions WHERE permission_code = 'manage_accesses'")
        == 0
        and one(
            "SELECT count(*) FROM workers WHERE 'manage_accesses' = ANY(granted_permissions) "
            "OR 'manage_accesses' = ANY(revoked_permissions)"
        )
        == 0,
        "and manage_accesses is gone from every bundle and every person's own arrays",
    )
    check(
        refused(
            conn,
            "INSERT INTO worker_journal (worker_id, actor_name, action_type, details) "
            "VALUES (NULL, 'Стенд И-5b', 'access', 'Стенд')",
        ),
        "and the person's journal is narrowed back: 'access' is refused",
    )
    counted = (
        "Буде втрачено доступів: 1, тримачів: 2 (відкритих: 1), списків офбордингу: 1 "
        "(відкритих: 1), кроків: 1"
        if planted
        else "Буде втрачено доступів: 0, тримачів: 0 (відкритих: 0), списків офбордингу: 0 "
        "(відкритих: 0), кроків: 0"
    )
    check(counted in log, "the downgrade counts what it drops before it drops it")
    if planted:
        check(
            one(
                "SELECT action_type FROM worker_journal "
                "WHERE worker_id = 9421 AND details = 'Офбординг: стенд И-5b'"
            )
            == "other"
            and "Рядків журналу людини «access» переведено в «other»: 1" in log,
            "the person's «Доступи» line is kept -- folded into 'other' and counted",
        )


def verify_one_bom_key(conn: psycopg.Connection, log: str) -> None:
    """What d6a2f8c4b519 made over the four lines a person pointed at their cards."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n a bill of material keyed by its card alone («Ж-4e»)")
    check(
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'battery_specs' AND column_name = 'battery_name'"
        )
        == 0
        and one(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'battery_specs' AND column_name = 'battery_id'"
        )
        == "NO",
        "the name column is gone and the card is required",
    )
    check(
        one(
            "SELECT count(*) FROM pg_constraint WHERE conname = 'uq_battery_specs_name_material'"
        )
        == 0
        and one("SELECT to_regclass('public.ix_battery_specs_battery_name') IS NULL")
        and one(
            "SELECT count(*) FROM pg_constraint "
            "WHERE conname IN ('uq_battery_specs_battery_material', 'fk_battery_specs_battery')"
        )
        == 2
        and one("SELECT to_regclass('public.ix_battery_specs_battery_id') IS NOT NULL"),
        "the name's unique and index went with it; the card's unique, key and index stay",
    )
    check(
        dict(
            conn.execute(
                "SELECT id, battery_id FROM battery_specs "
                "WHERE id IN (9802, 9803, 9810, 9811, 9812)"
            ).fetchall()
        )
        == {9802: 9901, 9803: 9743, 9810: 9750, 9811: 9751, 9812: 9753},
        "the four lines a person pointed at their cards carry those cards, and the one "
        "the constructor already linked kept its card",
    )
    check(
        "прив'язано за назвою 4, без урахування регістру й пробілів 0, за колишньою назвою 0, "
        "дублів прибрано 0" in log,
        "and the deploy log counts the four it linked and says it folded nothing",
    )
    check(
        refused(
            conn,
            "INSERT INTO battery_specs (material_id, quantity_per_unit) VALUES (9605, 1)",
        ),
        "a line with no card is refused by the schema now, not only by the service",
    )
    check(
        refused(
            conn,
            "INSERT INTO battery_specs (battery_id, material_id, quantity_per_unit) "
            "VALUES (9750, 9605, 5)",
        ),
        "and a second line for one card and one material by "
        "uq_battery_specs_battery_material, the one natural key left",
    )


def verify_one_bom_key_repairs(conn: psycopg.Connection, log: str) -> None:
    """[58/95]: the legacy lines linked by name, by the loose name, and folded."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n legacy bill-of-material lines given their card («Ж-4e»)")
    rows = {
        row[0]: row[1:]
        for row in conn.execute(
            "SELECT id, battery_id, material_id, quantity_per_unit FROM battery_specs "
            "WHERE id BETWEEN 9830 AND 9839"
        ).fetchall()
    }
    check(
        rows.get(9830) == (9741, 9601, 2) and rows.get(9836) == (9741, None, 1),
        "the exact names are linked, the line with no material among them",
    )
    check(
        rows.get(9831) == (9755, 9601, 3)
        and "специфікацію #9831 « eps-3s2p-18650-50s-01  » прив'язано до картки "
        "«EPS-3S2P-18650-50S-01» (без урахування регістру й пробілів)" in log,
        "the article typed in lower case with spaces around it is linked to the one card "
        "that answers, and the deploy log says so line by line",
    )
    check(
        9832 not in rows
        and rows.get(9833) == (9744, 9602, 4)
        and "дубль прибрано: специфікація #9832 «PRO-ЛАТИНКА» → картка #9744" in log
        and "норма 1.0000; лишився рядок #9833" in log,
        "two spellings of one card and material fold onto the newer line, and the "
        "older is printed with its card, material and norm before it goes",
    )
    check(
        9834 not in rows
        and rows.get(9835) == (9747, 9603, 7)
        and "дубль прибрано: специфікація #9834 «PRO-ПОРОЖНЬО» → картка #9747" in log
        and "лишився рядок #9835" in log,
        "a line typed by name over one the card editor wrote folds the same way: the "
        "newest stays, the other is printed",
    )
    check(
        rows.get(9838) == (9742, 9601, 5)
        and "специфікацію #9838 «PRO-СТАРИЙ-АРТИКУЛ» прив'язано до картки "
        "«PRO-КРАПКА-БЕЗ-ПРОБІЛУ» (за колишньою назвою картки)" in log,
        "a line typed under a name its card was renamed away from is linked through "
        "`battery_renames` -- the rule the app reads a replayed report by -- and printed",
    )
    check(
        "прив'язано за назвою 2, без урахування регістру й пробілів 3, за колишньою назвою "
        "1, дублів прибрано 2" in log
        and one("SELECT count(*) FROM battery_specs WHERE battery_id IS NULL") == 0,
        "and the summary counts two exact links, three loose ones, one by a former name "
        "and two folds",
    )


def verify_one_bom_key_downgrade(
    conn: psycopg.Connection, log: str | None = None, *, planted: bool = False
) -> None:
    """d6a2f8c4b519 taken back down: the name comes back from the card, NOT NULL,
    indexed and unique with the material, and the card is optional again."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'battery_specs' AND column_name = 'battery_name'"
        )
        == "NO"
        and one(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'battery_specs' AND column_name = 'battery_id'"
        )
        == "YES"
        and one(
            "SELECT count(*) FROM pg_constraint WHERE conname = 'uq_battery_specs_name_material'"
        )
        == 1
        and one("SELECT to_regclass('public.ix_battery_specs_battery_name') IS NOT NULL")
        and one(
            "SELECT count(*) FROM pg_constraint WHERE conname = 'uq_battery_specs_battery_material'"
        )
        == 1,
        "below d6a2f8c4b519 the name is back as the revision below declared it, and the "
        "card's own unique -- e8b3d5f2a7c4's -- is left standing",
    )
    check(
        one(
            "SELECT count(*) FROM battery_specs s JOIN battery_configs c "
            "ON c.id = s.battery_id WHERE s.battery_name <> c.name"
        )
        == 0,
        "and every line carries its card's name as the card spells it",
    )
    if log is None:
        return
    lines = one("SELECT count(*) FROM battery_specs")
    check(
        f"назву батареї повернуто з картки у {lines} рядках" in log,
        "and the log counts every line it gave a name back",
    )
    if planted:
        check(
            one("SELECT battery_name FROM battery_specs WHERE id = 9833") == "PRO-ЛАТИНКА",
            "the line typed with a trailing space comes back under its card's spelling, "
            "not its own: the spelling was the defect, and the link is what is kept",
        )


def verify_warehouses_downgrade(
    conn: psycopg.Connection, log: str | None = None, *, planted: bool = False
) -> None:
    """c8f2a6d4e193 taken back down: both tables and the five columns go, the
    totals stay, returns and transfer legs fold into receipts and issues, counted."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    if one("SELECT to_regclass('public.materials') IS NOT NULL"):
        check(
            one("SELECT to_regclass('public.warehouses') IS NULL")
            and one("SELECT to_regclass('public.material_stocks') IS NULL")
            and one(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'material_transactions' AND column_name IN "
                "('warehouse_id', 'actor_id', 'actor_name', 'counterparty_id', "
                "'counterparty_name', 'transfer_group')"
            )
            == 0
            and one(
                "SELECT count(*) FROM pg_constraint WHERE conname IN "
                "('ck_material_transactions_return_counterparty', "
                "'ck_material_transactions_transfer_group')"
            )
            == 0
            and one("SELECT to_regclass('public.ix_material_transactions_ts') IS NULL"),
            "below c8f2a6d4e193 there are no warehouses, no shelves, no who-and-where "
            "on the ledger and none of its indexes",
        )
    if log is None:
        return
    check(
        refused(
            conn,
            "INSERT INTO material_transactions (material_id, amount, tx_type) "
            "SELECT min(id), 1, 'RETURN' FROM materials",
        ),
        "and the narrow CHECK is back: a return is not a kind of movement there",
    )
    if not planted:
        check(
            "складів 1, загальні залишки лишаються; повернень стало приходом: 0; ніжок "
            "переміщень стало приходом або видачею: 0; рухів, що втратили автора чи "
            "отримувача: 0" in log,
            "and over the plant's ledger alone the log says nothing folded and no name lost",
        )
        return
    check(
        "складів 2, загальні залишки лишаються; повернень стало приходом: 1; ніжок "
        "переміщень стало приходом або видачею: 2; рухів, що втратили автора чи "
        "отримувача: 4" in log,
        "and over the planted rows the log counts both warehouses, the return, both legs "
        "and the four named rows",
    )
    check(
        one("SELECT current_stock FROM materials WHERE id = 9942") == 30,
        "the material's total stays 30 though its shelves are gone",
    )
    check(
        one("SELECT tx_type || ' ' || comment FROM material_transactions WHERE id = 9944")
        == "IN Повернення від Зварник Отримувач: зайве",
        "the return became a receipt that still says it was a return, and from whom",
    )
    check(
        one(
            "SELECT string_agg(tx_type || ' ' || comment, ' | ' ORDER BY id) "
            "FROM material_transactions WHERE id IN (9945, 9946)"
        )
        == "OUT Переміщення між складами | IN Переміщення між складами",
        "the transfer's legs became an issue and a receipt that still say what they were",
    )


def verify_door_events_downgrade(
    conn: psycopg.Connection, log: str | None = None, *, planted: bool = False
) -> None:
    """f4b7d2e9a516 taken back down: the three tables and the watermark go, counted."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one("SELECT to_regclass('public.door_events') IS NULL")
        and one("SELECT to_regclass('public.presence_days') IS NULL")
        and one("SELECT to_regclass('public.work_breaks') IS NULL"),
        "the door's tables are gone below f4b7d2e9a516",
    )
    if one("SELECT to_regclass('public.hik_settings') IS NOT NULL"):
        check(
            one(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'hik_settings' AND column_name = 'events_since'"
            )
            == 0,
            "and the poll's watermark is off the settings row",
        )
    if log is None:
        return
    if not planted:
        check(
            "Подій прохідної не було — втрачати нічого" in log
            and "Буде втрачено перерв заводу: 6 (знятих: 0)" in log,
            "and over the seed alone the log says no event is lost and counts the six breaks",
        )
        return
    check(
        "Буде втрачено подій прохідної: 3 (без особи: 2), днів присутності: 1; "
        "у порталі події залишаються" in log,
        "and the three events are counted before they go, the two without a person named",
    )
    check(
        "Буде втрачено перерв заводу: 7 (знятих: 1)" in log,
        "and the seven breaks, the retired one named",
    )


def pay_rates_receipts(conn: psycopg.Connection) -> tuple:
    """Every receipt and workbook row as counts and sums -- what «Щ» must not move."""
    return conn.execute(
        "SELECT (SELECT count(*) FROM payouts), (SELECT coalesce(sum(total_amount), 0) "
        "FROM payouts), (SELECT count(*) FROM paid_days), (SELECT coalesce(sum(amount), 0) "
        "FROM paid_days), (SELECT count(*) FROM salary_report_runs)"
    ).fetchone()


def verify_pay_rates(conn: psycopg.Connection, log: str, receipts_before: tuple) -> None:
    """What c5e8a2f4d716 made of the pair, the flag and a rates table started by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    rate_of = lambda code: one(  # noqa: E731
        "SELECT r.label_uk FROM specializations s JOIN pay_rates r ON r.id = s.pay_rate_id "
        f"WHERE s.code = '{code}'"
    )
    amount_of = lambda label: one(  # noqa: E731
        "SELECT a.amount FROM pay_rate_amounts a JOIN pay_rates r ON r.id = a.rate_id "
        f"WHERE lower(r.label_uk) = lower('{label}') ORDER BY a.valid_from LIMIT 1"
    )

    print("\n the salary rates, a list")
    check(
        one("SELECT count(*) FROM pay_rates WHERE lower(label_uk) = 'висока'") == 1
        and one("SELECT label_uk FROM pay_rates WHERE lower(label_uk) = 'висока'") == "висока",
        "the hand-made rates table was adopted: its «висока» became the high rate, and its "
        "capital twin with nothing behind it went before the unique name could refuse it",
    )
    check(
        one("SELECT count(*) FROM pay_rates WHERE label_uk LIKE 'Ставка %'") == 1,
        "a rate with no name was given one rather than refused",
    )
    check(
        amount_of("Висока") == Decimal("205.00") and amount_of("Звичайна") == Decimal("165.00"),
        "the office's pair became the two rates' amounts -- 205 and 165, not the shipped 180/150",
    )
    check(
        one(
            "SELECT count(*) FROM pay_rate_amounts a JOIN pay_rates r ON r.id = a.rate_id "
            "WHERE lower(r.label_uk) IN ('висока', 'звичайна') AND a.valid_from = DATE '2026-10-16'"
        )
        == 2,
        "both from the migration's date",
    )
    check(
        one("SELECT count(*) FROM specializations WHERE pay_rate_id IS NULL") == 0
        and one(
            "SELECT is_nullable FROM information_schema.columns WHERE "
            "table_name = 'specializations' AND column_name = 'pay_rate_id'"
        )
        == "NO",
        "every post points at a rate, and none can be made without one",
    )
    check(
        rate_of("rate_probe_high") == "висока"
        and rate_of("rate_probe_retired") == "висока"
        and rate_of("rate_probe_low") == "Звичайна",
        "a high-flagged post is on the high rate, a retired one too, an ordinary one on "
        "the ordinary rate",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'specializations' "
            "AND column_name = 'is_high_rate'"
        )
        == 0,
        "and the flag is gone -- one place says how a post is priced",
    )
    check(
        one(
            "SELECT r.label_uk FROM payroll_settings s JOIN pay_rates r "
            "ON r.id = s.default_pay_rate_id WHERE s.id = 1"
        )
        == "Звичайна",
        "the default rate is the ordinary one: a day with no known post still prices low",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'payroll_settings' "
            "AND column_name IN ('rate_high', 'rate_low')"
        )
        == 0,
        "the singleton's pair is gone",
    )
    check(
        pay_rates_receipts(conn) == receipts_before
        and one("SELECT rate_high FROM payouts WHERE id = 9892") == Decimal("205.00")
        and one("SELECT rate_amount IS NULL FROM paid_days WHERE id = 9893")
        and one("SELECT rate_high FROM salary_report_runs WHERE id = 9894") == Decimal("205.00"),
        "no receipt and no workbook row moved: the old ones keep their pair, their lines no rate",
    )
    check(
        "Таблицю pay_rates знайдено готовою" in log and "Ставки зарплати тепер списком" in log,
        "and the log names the adoption and the list",
    )
    high = one("SELECT id FROM pay_rates WHERE lower(label_uk) = 'висока'")
    check(
        refused(
            conn,
            f"INSERT INTO pay_rate_amounts (rate_id, amount, valid_from) "
            f"VALUES ({high}, 0, DATE '2027-01-01')",
        )
        and refused(
            conn,
            "INSERT INTO worker_pay_rates (worker_id, amount, valid_from) "
            "VALUES (9891, -1, DATE '2027-01-01')",
        )
        and refused(conn, "INSERT INTO pay_rates (label_uk) VALUES ('ВИСОКА')")
        and refused(
            conn,
            f"INSERT INTO pay_rate_amounts (rate_id, amount, valid_from) "
            f"VALUES ({high}, 200, DATE '2026-10-16')",
        )
        and refused(
            conn,
            "INSERT INTO payouts (worker_id, worker_name, rate_high, total_amount) "
            "VALUES (9891, 'Пів пари', 200, 0)",
        ),
        "an hour cannot cost nothing, a name cannot repeat in another case, one date holds "
        "one amount, and a receipt carries both rates or none",
    )


def verify_pay_rates_downgrade(conn: psycopg.Connection, log: str | None = None) -> None:
    """c5e8a2f4d716 taken back down: the pair and the flag return, the list goes."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n and the rates list taken back down")
    check(
        one(
            "SELECT count(*) FROM information_schema.tables WHERE table_name IN "
            "('pay_rates', 'pay_rate_amounts', 'worker_pay_rates')"
        )
        == 0
        and one(
            "SELECT count(*) FROM information_schema.columns WHERE "
            "(table_name = 'specializations' AND column_name = 'pay_rate_id') OR "
            "(table_name = 'paid_days' AND column_name IN ('rate_amount', 'rate_label')) OR "
            "(table_name = 'salary_report_runs' AND column_name = 'pricing_note') OR "
            "(table_name = 'payroll_settings' AND column_name = 'default_pay_rate_id')"
        )
        == 0,
        "below c5e8a2f4d716 the three tables and the five columns are gone",
    )
    if log is None:
        return
    check(
        one("SELECT rate_high FROM payroll_settings WHERE id = 1") == 205
        and one("SELECT rate_low FROM payroll_settings WHERE id = 1") == 165,
        "the pair came back from the two rates' amounts in force",
    )
    check(
        one("SELECT is_high_rate FROM specializations WHERE code = 'rate_probe_high'")
        and not one("SELECT is_high_rate FROM specializations WHERE code = 'rate_probe_low'"),
        "and the flag from the rate each post pointed at",
    )
    check("Ставки повернуто парою 205/165" in log, "and the log says what came back")


def verify_null_pair_receipts_downgrade(conn: psycopg.Connection, log: str) -> None:
    """The «Щ» receipts with no pair got one on the way down, from their own lines."""
    one = lambda sql: conn.execute(sql).fetchone()  # noqa: E731

    print("\n and the receipts written without a pair")
    check(
        one("SELECT rate_high, rate_low FROM payouts WHERE id = 9895")
        == (Decimal("200.00"), Decimal("180.00")),
        "a receipt paid at two rates of the list took its highest and lowest line as the pair",
    )
    check(
        one("SELECT rate_high, rate_low FROM payouts WHERE id = 9898")
        == (Decimal("205.00"), Decimal("165.00")),
        "a receipt with no line took the pair restored from the amounts in force",
    )
    check(
        one("SELECT count(*) FROM payouts WHERE rate_high IS NULL OR rate_low IS NULL")[0] == 0
        and one("SELECT total_amount FROM payouts WHERE id = 9895")[0] == Decimal("3040.00"),
        "no receipt is left half-paired, and none changed its total",
    )
    check(
        "нових квитанцій, яким пару взято з їхніх рядків: 2" in log,
        "and the log counts the two receipts it paired",
    )


def verify_trainee_stage(conn: psycopg.Connection, log: str) -> None:
    """What a4c7e2f9b318 made of a hand-added trainee_days and extended_days («Э»)."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    days_of = lambda code: one(  # noqa: E731
        f"SELECT trainee_days FROM specializations WHERE code = '{code}'"
    )

    print("\n the trainee stage, its own length")
    check(
        one(
            "SELECT is_nullable || ' ' || column_default FROM information_schema.columns "
            "WHERE table_name = 'specializations' AND column_name = 'trainee_days'"
        )
        == "NO 5"
        and one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = "
            "'trainee_promotions' AND ((column_name = 'extended_days' AND is_nullable = 'YES') "
            "OR (column_name = 'extension_reason' AND character_maximum_length = 120))"
        )
        == 2,
        "trainee_days is NOT NULL DEFAULT 5, extended_days nullable, extension_reason 120",
    )
    check(
        days_of("stage_probe_null") == 5
        and days_of("stage_probe_far") == 5
        and days_of("stage_probe_seven") == 7
        and one("SELECT count(*) FROM specializations WHERE trainee_days IS NULL") == 0,
        "the hand-made column was adopted: a NULL and a 99 became the plant's five, the 7 stayed",
    )
    check(
        one("SELECT extended_days IS NULL FROM trainee_promotions WHERE id = 9716"),
        "an open question holding 99 days of an extension nobody gave had them cleared",
    )
    check(
        refused(
            conn, "UPDATE specializations SET trainee_days = 0 WHERE code = 'stage_probe_seven'"
        )
        and refused(
            conn, "UPDATE specializations SET trainee_days = 61 WHERE code = 'stage_probe_seven'"
        ),
        "and the CHECK bites: no post lasts zero days or more than sixty",
    )
    check(
        refused(
            conn,
            "UPDATE trainee_promotions SET resolved_at = now(), resolved_by_name = 'Проба', "
            "outcome = 'extended' WHERE id = 9716",
        )
        and refused(
            conn,
            "UPDATE trainee_promotions SET resolved_at = now(), resolved_by_name = 'Проба', "
            "outcome = 'extended', extended_days = 0 WHERE id = 9716",
        )
        and refused(conn, "UPDATE trainee_promotions SET outcome = 'postponed' WHERE id = 9716"),
        "an extension needs its number, 1 to 60, and no other word is a result",
    )
    conn.execute(
        "UPDATE trainee_promotions SET resolved_at = now(), resolved_by_name = 'Проба', "
        "outcome = 'extended', extended_days = 2, extension_reason = 'Проба' WHERE id = 9716"
    )
    conn.execute("UPDATE trainee_promotions SET qualifying_days = 0 WHERE id = 9716")
    check(
        one("SELECT outcome || ' ' || qualifying_days FROM trainee_promotions WHERE id = 9716")
        == "extended 0",
        "while an extension with its number closes the row, and zero marked days is a row",
    )
    check(
        "порожніх або поза 1–60 записано 5 днів:" in log
        and "очищено значень поза 1–60 або без продовження: 1" in log,
        "and the log says what it repaired",
    )


def verify_trainee_stage_downgrade(conn: psycopg.Connection, log: str | None = None) -> None:
    """a4c7e2f9b318 taken back down: the columns go, extended folds into failed, 0 into 1."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n and the trainee stage taken back down")
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE "
            "(table_name = 'specializations' AND column_name = 'trainee_days') OR "
            "(table_name = 'trainee_promotions' AND column_name IN "
            "('extended_days', 'extension_reason'))"
        )
        == 0
        and one(
            "SELECT count(*) FROM pg_constraint WHERE conname IN "
            "('ck_specializations_trainee_days', 'ck_trainee_promotions_extended_days')"
        )
        == 0,
        "below a4c7e2f9b318 the three columns and their two CHECKs are gone",
    )
    if log is None:
        return
    check(
        one("SELECT outcome FROM trainee_promotions WHERE id = 9714") == "failed"
        and one("SELECT resolved_at IS NOT NULL FROM trainee_promotions WHERE id = 9714")
        and one("SELECT qualifying_days FROM trainee_promotions WHERE id = 9715") == 1
        and one("SELECT resolved_at IS NULL FROM trainee_promotions WHERE id = 9715"),
        "the extended row folded into failed and stayed closed; the zero-day question came "
        "back as one day and stayed open",
    )
    check(
        "extended"
        not in one(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'ck_trainee_promotions_outcome'"
        )
        and "> 0"
        in one(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'ck_trainee_promotions_days'"
        ),
        "and the old outcome and days CHECKs are back word for word",
    )
    # Two of each: 9716, the open question verify_trainee_stage() closed as
    # an extension with zero days, folds and rises beside 9714 and 9715.
    check(
        "Продовжені стажування закрито як «failed» (причина лишається в журналі, не в рядку): 2"
        in log
        and "записано як 1 день: 2" in log
        and "Стажерських посад зі своєю кількістю днів: 1" in log,
        "and the log names the lossy part: the fold, the zero, the custom post",
    )


def payroll_columns(conn: psycopg.Connection) -> int:
    return conn.execute(
        "SELECT count(*) FROM information_schema.columns WHERE table_name = 'payroll_settings'"
    ).fetchone()[0]


def verify_production_floor(conn: psycopg.Connection) -> None:
    """What a3f7d1c5e982 made of the shop floor somebody started by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the shop floor, scanned -- adopted rather than rebuilt")
    check(
        one("SELECT count(*) FROM production_settings") == 1
        and one("SELECT id FROM production_settings") == 1,
        "one settings row, and it is row 1: the second hand-made row went before the "
        "singleton CHECK could refuse the table",
    )
    check(
        one("SELECT current_battery_id IS NULL FROM production_settings"),
        "and the current article that named no card was emptied, not guessed at -- the "
        "station asks for a choice, which is the honest state of a plant nobody set",
    )
    check(
        one(
            "SELECT count(*) FROM pg_constraint WHERE contype = 'p' AND conrelid IN "
            "('production_settings'::regclass, 'workplaces'::regclass)"
        )
        == 2
        and one(
            "INSERT INTO workplaces (code, label_uk) VALUES ('t_after', 'Після міграції') "
            "RETURNING id"
        )
        > 9793,
        "both keyless hand-made tables got a primary key on id, and the application's "
        "next table lands past the ids typed in by hand instead of on one of them",
    )
    check(
        one("SELECT code FROM workplaces WHERE id = 9791") == "stil_1"
        and one("SELECT label_uk FROM workplaces WHERE id = 9791") == "Стіл 1",
        "the table coded in Ukrainian was transliterated with the table f3b8d2c6a917 "
        "froze, not deleted, and its label still says what the person typed",
    )
    check(
        one("SELECT code FROM workplaces WHERE id = 9792") == "t1_2"
        and one("SELECT code FROM workplaces WHERE id = 9793") == "t1_2_2",
        "of the two codes that differ only by case, the legal one kept its code and the "
        "other took a suffix: a sticker nobody has to reprint is never the one that moves",
    )
    check(
        one("SELECT count(*) FROM workplaces WHERE id BETWEEN 9791 AND 9793") == 3,
        "and no table was lost to the repair",
    )
    check(
        one("SELECT label_uk FROM workplaces WHERE id = 9792")
        == ("Тестування 1 " * 8)[:80],
        "a 104-character label was cut to the 80 the column holds, from the end, and the "
        "whole text went to the log first",
    )
    check(
        one("SELECT serial FROM battery_units WHERE id = 9794") == "0000100016"
        and one("SELECT serial FROM battery_units WHERE id = 9789") == "0000099994"
        and one(
            "SELECT count(*) FROM battery_units WHERE id IN (9788, 9789, 9794, 9795, 9796) "
            "AND battery_id = 9790"
        )
        == 5,
        "a short hand serial with a good check digit kept its number and gained only "
        "width -- it is written on a pack somewhere, and a renumbering would orphan it",
    )
    check(
        one("SELECT order_id IS NULL AND created_by_id IS NULL FROM battery_units WHERE id = 9795"),
        "the pack whose order and author named nothing kept its row and lost only the "
        "two links, which are SET NULL anyway",
    )
    check(
        one("SELECT serial FROM battery_units WHERE id = 9798") == "0000100040",
        "`100017` pads to a serial whose check digit is wrong, so no station could ever "
        "scan it: it was re-minted from the sequence (10004, check digit 0) instead of "
        "being kept to pass the CHECK",
    )
    check(
        one("SELECT nextval('battery_unit_serial_seq')") == 10005,
        "the sequence started past the highest hand-made running number that stayed "
        "(10003), and the re-minted pack took the next one, so the first pack the "
        "station mints cannot land on either",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'post_9001' "
            "AND permission_code IN ('view_production', 'manage_production')"
        )
        == 2,
        "post_9001 -- a post clone holding the control panel, worn by one person -- got "
        "both shop-floor rights: this is the arm that reaches the floor, where people "
        "wear their post's clone and not the builtin bundle itself",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'post_9002' "
            "AND permission_code IN ('view_production', 'manage_production')"
        )
        == 0,
        "post_9002, cloned from «Старший», got neither: a senior is a line worker with a "
        "login, and test_permissions.py pins him as exactly that",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code IN "
            "('view_production', 'manage_production') AND role_code IN "
            "('super_admin', 'programmer', 'shift_lead', 'sub_admin')"
        )
        == 8
        and one(
            "SELECT count(*) FROM role_permissions WHERE permission_code IN "
            "('view_production', 'manage_production') AND role_code IN "
            "('hr', 'worker')"
        )
        == 0
        and one(
            "SELECT array_agg(permission_code ORDER BY permission_code) FROM role_permissions "
            "WHERE permission_code IN ('view_production', 'manage_production') "
            "AND role_code = 'senior'"
        )
        == ["view_production"],
        "the four builtin bundles that run the floor hold both rights, «Старший» holds the "
        "read alone -- c9e4a7d2f158 («КЯ-4») opens him the one section he corrects in, "
        "never the right to run it -- and HR and the line worker hold neither",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions f WHERE f.permission_code IN "
            "('view_production', 'manage_production') AND NOT EXISTS ("
            "SELECT 1 FROM roles r WHERE r.code = f.role_code AND ("
            "(r.is_builtin AND r.code IN ('super_admin', 'programmer', 'shift_lead', "
            "'sub_admin')) OR (r.code = 'senior' AND f.permission_code = 'view_production') "
            "OR (r.is_post_base AND (EXISTS (SELECT 1 FROM role_permissions "
            "a WHERE a.role_code = r.code AND a.permission_code = 'access_control_panel') "
            "OR (EXISTS (SELECT 1 FROM role_permissions s WHERE s.role_code = r.code AND "
            "s.permission_code = 'submit_reports') AND EXISTS (SELECT 1 FROM "
            "role_permissions v WHERE v.role_code = r.code AND "
            "v.permission_code = 'view_all_logs'))))))"
        )
        == 0,
        "and nobody holds them for any other reason: these are new rights, so a bundle "
        "the director invented -- manage_system and all -- was left exactly as found. "
        "The one later grant is «Старший»'s read, which c9e4a7d2f158 seeds by code",
    )
    check(
        one(
            "SELECT printer_code = 'spec' AND position = 5 FROM label_kinds "
            "WHERE code = 'unit_qr'"
        ),
        "the unit label went to the 58x40 roll, the only one with room for a module grid "
        "beside three lines of text, one place after the box",
    )
    check(
        refused(
            conn, "INSERT INTO battery_units (serial, battery_id) VALUES ('123456789', 9790)"
        ),
        "a nine-digit serial is refused: one digit short is a pack no scanner can find",
    )
    weld = (
        "INSERT INTO stage_events (unit_id, stage, pass_no, source) "
        "VALUES (9794, 'welded', 1, 'station')"
    )
    check(
        not refused(conn, weld) and refused(conn, weld),
        "a weld is scanned once per pass: the same label scanned again on the same pass "
        "is refused by the schema, which is the race no service check can see",
    )
    check(
        one(
            "SELECT premium_from IS NULL AND piece_bonus_threshold = 105 "
            "FROM payroll_settings WHERE id = 1"
        ),
        "the premium arrives switched off at 105 % of norm -- a premium paid from a "
        "count nobody has reconciled yet is a payroll dispute with a date on it",
    )


def verify_production_floor_downgrade(conn: psycopg.Connection, columns_at_head: int) -> None:
    """a3f7d1c5e982 taken back down: what its downgrade had to remove, and only that."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n and the shop floor taken back down")
    check(
        one(
            "SELECT count(*) FROM information_schema.tables WHERE table_name IN "
            "('production_settings', 'workplaces', 'workplace_bindings', "
            "'battery_units', 'stage_events')"
        )
        == 0,
        "the five shop-floor tables are gone below a3f7d1c5e982, and the scans with them "
        "-- which is why that downgrade is a rehearsal step and not a rollback plan",
    )
    check(
        one("SELECT to_regclass('public.battery_unit_serial_seq') IS NULL"),
        "and so is the serial sequence",
    )
    # Two piece-bonus columns go below a3f7d1c5e982; on the way down
    # a4e7c2b9d153 («БХ-5») took `payouts_from`, f6b3d8a2c917 («ПР-1») took the
    # premium's two and gave `piece_bonus_enabled` back, and c5e8a2f4d716 («Щ»)
    # gave the pair back and took `default_pay_rate_id`: one fewer than head, one
    # fewer again, one more, then two fewer.
    check(
        payroll_columns(conn) == columns_at_head - 1 - 1 + 1 - 2
        and one(
            "SELECT count(*) FROM information_schema.columns WHERE "
            "table_name = 'payroll_settings' AND column_name LIKE 'piece_bonus_%'"
        )
        == 0,
        "payroll_settings lost exactly its two piece-bonus columns and nothing it had "
        "before them -- the rates the office set are still there",
    )
    check(
        one("SELECT count(*) FROM label_kinds WHERE code = 'unit_qr'") == 0
        and one(
            "SELECT count(*) FROM role_permissions WHERE permission_code IN "
            "('view_production', 'manage_production')"
        )
        == 0,
        "the unit label kind is gone, and neither right is left on any bundle, "
        "post_9001 included -- the registry would warn about both on every refresh",
    )
    check(
        one(
            "SELECT count(*) FROM workers WHERE 'view_production' = ANY(granted_permissions) "
            "OR 'manage_production' = ANY(revoked_permissions)"
        )
        == 0
        and one("SELECT count(*) FROM workers WHERE id = 9797") == 1,
        "and the person granted one of them personally and refused the other has neither "
        "left in his arrays -- the arrays are stripped, the person is untouched",
    )


def verify_instructions(conn: psycopg.Connection, log: str) -> None:
    """What c6e2a8d4f175 made of the instructions somebody typed in by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the instructions -- adopted, repaired, and one kept only in the journal")
    filed = ("Зварювання стрічки", "Крок 1: зачистити контакт.", "section_chief", None, "process")
    check(
        conn.execute(
            "SELECT title, body_md, spec_code, battery_id, kind, is_published "
            "FROM instructions WHERE id = 9781"
        ).fetchone()
        == (*filed, False),
        "the instruction filed properly came through untouched, and unpublished: nothing "
        "typed by hand reaches the shop floor before somebody has read it",
    )
    check(
        one("SELECT count(*) FROM instructions WHERE id = 9782") == 0,
        "the instruction addressed to nobody under a blank title is gone -- no post and "
        "no card can be guessed for it",
    )
    journal = conn.execute(
        "SELECT admin_name, description, keep_forever FROM admin_action_logs "
        "WHERE action_type = 'Інструкції' AND description LIKE '%#9782%'"
    ).fetchall()
    check(
        len(journal) == 1
        and journal[0][0] == "Система (міграція)"
        and "Перевірка ізоляції" in journal[0][1]
        and "перед пайкою" in journal[0][1]
        and journal[0][2] is True,
        "and its words are not: the name it was given and the whole body are in the "
        "action journal, on a line kept forever",
    )
    check("9782" in log, "and the deploy log names it")
    check(
        conn.execute(
            "SELECT title, kind, battery_id FROM instructions WHERE id = 9783"
        ).fetchone()
        == ("Каска на ділянці", "process", 9790),
        "a nameless instruction is named after its first line with the heading marks "
        "stripped, and a kind nobody defined becomes «process» -- repaired, not deleted",
    )
    check(
        conn.execute("SELECT spec_code, battery_id FROM instructions WHERE id = 9784").fetchone()
        == ("section_chief", None),
        "a card that does not exist is emptied, and the instruction stays under its post",
    )
    new_id = conn.execute(
        "INSERT INTO instructions (title, spec_code, kind) "
        "VALUES ('Нова', 'section_chief', 'safety') RETURNING id"
    ).fetchone()[0]
    check(
        new_id > 9784,
        "the next instruction the panel creates is numbered past the ids typed in by hand",
    )
    check(
        refused(conn, "INSERT INTO instructions (title, kind) VALUES ('Нікому', 'process')"),
        "ck_instructions_scope refuses an instruction addressed to nobody",
    )
    check(
        refused(
            conn,
            "INSERT INTO instructions (title, spec_code, kind) "
            "VALUES ('   ', 'section_chief', 'process')",
        ),
        "ck_instructions_title_not_blank refuses a blank title",
    )
    check(
        refused(
            conn,
            "INSERT INTO instructions (title, spec_code, kind) "
            "VALUES ('Т', 'section_chief', 'other')",
        ),
        "ck_instructions_kind refuses a fifth kind",
    )
    check(
        refused(
            conn,
            "INSERT INTO instructions (title, spec_code, kind) "
            "VALUES ('Т', 'no_such_post', 'process')",
        ),
        "fk_instructions_spec refuses a post that is not in the dictionary",
    )
    media = (
        "INSERT INTO instruction_media "
        "(instruction_id, kind, content, content_type, filename, bytes, sha256) "
        "VALUES (9781, '{kind}', '\\x00', 'video/mp4', 'a.mp4', {size}, repeat('0', 64))"
    )
    check(
        refused(conn, media.format(kind="pdf", size=1)),
        "ck_instruction_media_kind refuses a fourth kind of attachment",
    )
    check(
        refused(conn, media.format(kind="video", size=0))
        and refused(conn, media.format(kind="video", size=52428801)),
        "ck_instruction_media_bytes refuses an empty file and one byte past 50 MiB",
    )
    check(
        not refused(conn, media.format(kind="video", size=52428800)),
        "and takes exactly 50 MiB",
    )
    conn.execute("DELETE FROM instructions WHERE id = 9781")
    check(
        one("SELECT count(*) FROM instruction_media WHERE instruction_id = 9781") == 0,
        "an instruction deleted takes its files with it",
    )
    indexes = {
        row[0]
        for row in conn.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'instructions'"
        ).fetchall()
    }
    check(
        {"ix_instructions_spec_order", "ix_instructions_battery_order"} <= indexes,
        "both navigation orders are indexed: a post's list and an article's list",
    )


def verify_instructions_downgrade(conn: psycopg.Connection) -> None:
    """c6e2a8d4f175 taken back down: both tables gone, the journal untouched."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n and the instructions taken back down")
    check(
        one(
            "SELECT to_regclass('public.instructions') IS NULL "
            "AND to_regclass('public.instruction_media') IS NULL"
        ),
        "both instruction tables are gone below c6e2a8d4f175",
    )
    check(
        one(
            "SELECT count(*) FROM admin_action_logs "
            "WHERE action_type = 'Інструкції' AND description LIKE '%#9782%'"
        )
        == 1,
        "and the journal line the upgrade wrote stays: the journal is kept forever, and "
        "the text it holds is the only copy of that instruction left",
    )


def verify_station_pin(conn: psycopg.Connection, log: str) -> None:
    """What e7b3c9d5a216 made of the table PIN somebody added by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the table PIN -- adopted, repaired, then constrained")
    check(
        one("SELECT station_pin_hash FROM workers WHERE id = 9761") == PIN_HASH_BY_HAND
        and one("SELECT station_pin_set_at IS NOT NULL FROM workers WHERE id = 9761"),
        "a hash with no date keeps its hash and is stamped with the deploy's date: the "
        "digits still work, and a missing timestamp is no reason to lock a person out",
    )
    check(
        one(
            "SELECT station_pin_hash IS NULL AND station_pin_set_at IS NULL "
            "FROM workers WHERE id = 9762"
        ),
        "a date with no hash is cleared -- it claimed a PIN nobody could use",
    )
    check(
        one(
            "SELECT station_pin_hash IS NULL AND station_pin_set_at IS NULL "
            "FROM workers WHERE id = 9763"
        ),
        "the digits typed in clear are gone, and their date with them",
    )
    check(
        "#9763" in log and "#9761" in log and "#9762" in log,
        "every repaired row is named in the deploy log by id",
    )
    check(
        PIN_IN_CLEAR_BY_HAND not in log,
        "and the log never repeats the digits it cleared",
    )
    check(
        one("SELECT station_pin_hash FROM workers WHERE id = 9764") == PIN_HASH_BY_HAND
        and one(
            "SELECT station_pin_set_at = timestamptz '2026-09-03 10:00+03' "
            "FROM workers WHERE id = 9764"
        ),
        "a PIN done properly comes through untouched, its naive time read as Kyiv's",
    )
    check(
        one(
            "SELECT data_type || coalesce(character_maximum_length::text, '') "
            "FROM information_schema.columns "
            "WHERE table_name = 'workers' AND column_name = 'station_pin_hash'"
        )
        == "character varying128"
        and one(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = 'workers' AND column_name = 'station_pin_set_at'"
        )
        == "timestamp with time zone",
        "the hand-made TEXT and naive TIMESTAMP are now VARCHAR(128) and timestamptz",
    )
    check(
        refused(conn, "UPDATE workers SET station_pin_set_at = NULL WHERE id = 9764")
        and refused(conn, "UPDATE workers SET station_pin_hash = NULL WHERE id = 9761"),
        "and ck_workers_station_pin_pair refuses both halves alone, both ways round",
    )


def verify_station_pin_downgrade(conn: psycopg.Connection) -> None:
    """e7b3c9d5a216 taken back down: both columns gone, and the pair with them."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n and the table PIN taken back down")
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'workers' "
            "AND column_name IN ('station_pin_hash', 'station_pin_set_at')"
        )
        == 0
        and one(
            "SELECT count(*) FROM pg_constraint WHERE conname = 'ck_workers_station_pin_pair'"
        )
        == 0,
        "both PIN columns and their CHECK are gone below e7b3c9d5a216",
    )
    check(
        one("SELECT count(*) FROM workers WHERE id IN (9761, 9764)") == 2,
        "and the people who held a PIN are still here -- only the digits went",
    )


def verify_skip_range(conn: psycopg.Connection, log: str) -> None:
    """What f2a8c4e6b391 made of a pause end somebody added by hand.

    Runs before verify(), and leaves the row with no skip at all: c7a4e18b6f92's
    check there asserts that no skip was invented, which the plant above would
    otherwise break.
    """
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the Drive pause -- adopted, closed into a range, then constrained")
    check(
        one(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = 'export_settings' AND column_name = 'skip_upload_until'"
        )
        == "date",
        "the hand-made TEXT end is a DATE now",
    )
    check(
        one("SELECT skip_upload_until = DATE '2026-09-10' FROM export_settings WHERE id = 1")
        is True,
        "«08.09.2026» was read as a date, found to precede the start, and the pause now ends "
        "on the day it starts -- the one day the button named",
    )
    check(
        "кінець паузи" in log.lower() or "закінчується в день" in log,
        "and the deploy log says so",
    )
    check(
        refused(
            conn,
            "UPDATE export_settings SET skip_upload_until = DATE '2026-09-09' WHERE id = 1",
        )
        and refused(
            conn,
            "UPDATE export_settings SET skip_upload_date = NULL WHERE id = 1",
        ),
        "ck_export_settings_skip_range refuses an end before its start and an end with none",
    )
    conn.execute(
        "UPDATE export_settings SET skip_upload_date = NULL, skip_upload_until = NULL "
        "WHERE id = 1"
    )


def verify_skip_range_downgrade(conn: psycopg.Connection) -> None:
    """f2a8c4e6b391 taken back down: the end and its CHECK gone, the start kept."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n and the Drive pause taken back down")
    check(
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'export_settings' AND column_name = 'skip_upload_until'"
        )
        == 0
        and one(
            "SELECT count(*) FROM pg_constraint WHERE conname = 'ck_export_settings_skip_range'"
        )
        == 0,
        "the pause end and ck_export_settings_skip_range are gone below f2a8c4e6b391",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'export_settings' AND column_name = 'skip_upload_date'"
        )
        == 1,
        "and the one-day skip the revision below reads is still there",
    )


def verify_retention(conn: psycopg.Connection, log: str) -> None:
    """What a4c6e8f1d257 made of a retention row somebody started by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the retention windows -- adopted, clamped, then constrained")
    check(
        one("SELECT count(*) FROM retention_settings") == 1,
        "the second row is gone, before the singleton CHECK could refuse the deploy",
    )
    check(
        one("SELECT shift_days FROM retention_settings WHERE id = 1") == 30,
        "a 10-day shift window is clamped up to the 30-day floor rather than refused -- "
        "the clamp keeps shifts longer, the direction nothing is lost in",
    )
    check(
        one("SELECT worker_journal_days FROM retention_settings WHERE id = 1") == 60,
        "the empty journal window takes the 60 days the code runs on",
    )
    check(
        one("SELECT cosmetic_journal_days FROM retention_settings WHERE id = 1") == 3650
        and one("SELECT session_history_days FROM retention_settings WHERE id = 1") == 30,
        "5000 falls to the ceiling, and the missing session column arrives with today's 30",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'retention_settings' AND data_type = 'integer' "
            "AND is_nullable = 'NO' AND column_name LIKE '%\\_days'"
        )
        == 4,
        "all four windows are INTEGER NOT NULL, the hand-made TEXT one included",
    )
    check(
        "10 поза межами" in log and "5000 поза межами" in log,
        "the deploy log names each clamped value with the value it had",
    )
    check(
        refused(conn, "UPDATE retention_settings SET shift_days = 29 WHERE id = 1")
        and refused(conn, "UPDATE retention_settings SET session_history_days = 366 WHERE id = 1")
        and refused(conn, "INSERT INTO retention_settings (id) VALUES (2)"),
        "and the CHECKs bite: under a floor, over a ceiling, a second row",
    )


def verify_retention_downgrade(conn: psycopg.Connection) -> None:
    """a4c6e8f1d257 taken back down: the row is gone, the constants rule again."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n and the retention windows taken back down")
    check(
        one("SELECT to_regclass('public.retention_settings') IS NULL"),
        "retention_settings is gone below a4c6e8f1d257",
    )


def verify_retention_windows_at_head(conn: psycopg.Connection) -> None:
    """What b9d4e2a7c813 made of the row [25/95] adopted: one row per technical kind."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the retention windows at head -- carried over, one row per kind")
    check(
        one("SELECT to_regclass('public.retention_settings') IS NULL"),
        "retention_settings is gone at head: b9d4e2a7c813 dropped it",
    )
    check(
        conn.execute(
            "SELECT kind, days, changed_by_id FROM retention_windows ORDER BY kind"
        ).fetchall()
        == [("absent_devices", 30, None), ("sessions", 30, None)],
        "the session window the hand row arrived with (30) and the devices' 30 are rows "
        "«з міграції»; no business kind has one -- «назавжди» by construction",
    )


def verify_retention_windows_carried_down(conn: psycopg.Connection) -> None:
    """At BEFORE_RETENTION_WINDOWS: the session window went down into its column."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the retention windows taken down over a 60-day session window")
    check(
        one("SELECT to_regclass('public.retention_windows') IS NULL")
        and one("SELECT session_history_days FROM retention_settings WHERE id = 1") == 60
        and one("SELECT shift_days FROM retention_settings WHERE id = 1") == 60,
        "retention_windows is gone and retention_settings is back as a4c6e8f1d257 made it, "
        "holding the 60-day session window",
    )


def verify_retention_windows(conn: psycopg.Connection, log: str) -> None:
    """What b9d4e2a7c813 made of a windows table somebody started by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the retention windows -- adopted, emptied rather than clamped, constrained")
    rows = conn.execute(
        "SELECT kind, days, changed_by_id FROM retention_windows ORDER BY kind"
    ).fetchall()
    check(
        ("sessions", 45, None) in rows and ("absent_devices", 30, None) in rows,
        "the technical two take what the code ran on (45, 30), not the hand table's 90",
    )
    check(
        ("exported_shifts", None, None) in rows
        and ("worker_journal", None, None) in rows
        and ("cosmetic_journal", None, None) in rows,
        "a business window nobody chose on the site, a word and a zero all become «назавжди»",
    )
    check(
        ("old_kind", 14, None) in rows and len(rows) == 6,
        "the kind written twice is kept once, the first, trimmed; the row with no kind is gone",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = "
            "'retention_windows' AND ((column_name IN ('days', 'changed_by_id') AND data_type = "
            "'integer') OR (column_name = 'changed_at' AND data_type = "
            "'timestamp with time zone' AND is_nullable = 'NO'))"
        )
        == 3,
        "days and the author are INTEGER, the stamp TIMESTAMPTZ NOT NULL",
    )
    check(
        refused(conn, "UPDATE retention_windows SET days = 0 WHERE kind = 'sessions'")
        and refused(conn, "INSERT INTO retention_windows (kind) VALUES ('sessions')")
        and refused(
            conn, "UPDATE retention_windows SET changed_by_id = 999999 WHERE kind = 'sessions'"
        ),
        "and they bite: a zero window, a kind twice, an author who does not exist",
    )
    check(
        "«назавжди» не є числом днів" in log
        and "0 поза межами 1–3650 днів" in log
        and "60 дн. записано не на сайті" in log
        and "90 дн. замінено на 45 дн." in log,
        "the deploy log names each emptied value and the replaced session window",
    )


def verify_retention_windows_downgrade(conn: psycopg.Connection, log: str | None = None) -> None:
    """Read twice: at BEFORE_RETENTION_WINDOWS with the log at hand, and at the bottom."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one("SELECT to_regclass('public.retention_windows') IS NULL"),
        "retention_windows is gone below b9d4e2a7c813",
    )
    if log is None:
        return
    check(
        one("SELECT session_history_days FROM retention_settings WHERE id = 1") == 45
        and "Буде втрачено вікно «old_kind»: 14 дн." in log
        and "Буде втрачено вікно «exported_shifts»: назавжди" in log,
        "the session window goes back into its column, and every other choice is named "
        "before it goes",
    )


def verify_voided_history(conn: psycopg.Connection, log: str) -> None:
    """What f3a8c6d2e914 made of a voided table, a stamp and a CHECK made by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the voided history -- adopted, converted, constrained")
    check(
        conn.execute(
            "SELECT original_id, audit::text, reason FROM voided_attendances "
            "WHERE original_id BETWEEN 98801 AND 98803 ORDER BY original_id"
        ).fetchall()
        == [
            (98801, "[]", "reset_worker"),
            (98802, '[{"new_hours": 9}]', "reset_day"),
            (98803, "[]", "reset_worker"),
        ],
        "a text audit that is not JSON is emptied, an object becomes a one-item list, "
        "and a line with no reason is a reset of one person",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = "
            "'voided_attendances' AND ((column_name = 'audit' AND data_type = 'jsonb') OR "
            "(column_name IN ('hours', 'shift_id', 'locked_by_id') AND data_type = 'integer') "
            "OR (column_name = 'voided_at' AND is_nullable = 'NO'))"
        )
        == 5,
        "the audit is JSONB, every column of attendances is there, the stamp NOT NULL",
    )
    check(
        refused(
            conn,
            "INSERT INTO voided_attendances (original_id, work_date, voided_by_name, reason) "
            "VALUES (1, CURRENT_DATE, 'x', 'deleted')",
        )
        and refused(
            conn,
            "INSERT INTO voided_attendances (original_id, work_date, voided_by_name, reason, "
            "worker_id) VALUES (1, CURRENT_DATE, 'x', 'reset_day', 999999)",
        ),
        "and it bites: a third reason, a person who does not exist",
    )
    check(
        conn.execute(
            "SELECT p.id, to_char(p.voided_at, 'YYYY-MM-DD'), d.voided_at = p.voided_at "
            "FROM payouts p JOIN paid_days d ON d.payout_id = p.id "
            "WHERE p.id BETWEEN 9871 AND 9873 ORDER BY p.id"
        ).fetchall()[0][1:]
        == ("2026-10-05", True)
        and one("SELECT voided_at IS NOT NULL FROM payouts WHERE id = 9872")
        and one("SELECT voided_at IS NULL FROM payouts WHERE id = 9873")
        and one("SELECT voided_at IS NULL FROM paid_days WHERE id = 9883"),
        "a text stamp is read as its instant, a word as a void at the deploy, nothing as "
        "live -- and the days carry their payout's stamp",
    )
    check(
        refused(
            conn,
            "INSERT INTO paid_days (payout_id, worker_id, work_date, hours, amount) "
            "VALUES (9873, 9862, DATE '2026-10-02', 8, 1)",
        )
        and not refused(
            conn,
            "INSERT INTO paid_days (payout_id, worker_id, work_date, hours, amount) "
            "VALUES (9873, 9862, DATE '2026-10-01', 8, 1)",
        ),
        "uq_paid_days_worker_date_live refuses a second live line for a day, and a day "
        "whose receipt was voided can be paid again",
    )
    check(
        one("SELECT archive_reason FROM workers WHERE id = 9861") == "duplicate"
        and one("SELECT archive_reason FROM workers WHERE id = 9863") == "duplicate"
        and one(
            "SELECT convalidated FROM pg_constraint WHERE conname = 'ck_workers_archive_reason'"
        )
        and refused(conn, "UPDATE workers SET archive_reason = 'інше' WHERE id = 9861"),
        "the duplicate stored as NULL is read back from its journal line, the one already "
        "stored stays, and the CHECK is valid and bites",
    )
    check(
        "слід правок «зламаний слід» не є JSON" in log
        and "позначка скасування «скасовано» не є датою" in log
        and "причина порожньо невідома" in log
        and "записано причину «duplicate»: 1" in log,
        "the deploy log names the emptied audit, the unreadable stamp, the missing reason "
        "and the backfill",
    )


def verify_voided_history_downgrade(conn: psycopg.Connection, log: str | None = None) -> None:
    """Read three times: before the planting, after the adoption's way down, at the bottom."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one("SELECT to_regclass('public.voided_attendances') IS NULL")
        and one(
            "SELECT count(*) FROM information_schema.columns WHERE column_name IN "
            "('voided_at', 'voided_by_id', 'voided_by_name') "
            "AND table_name IN ('payouts', 'paid_days')"
        )
        == 0,
        "voided_attendances and the five void columns are gone below f3a8c6d2e914",
    )
    if log is None:
        return
    check(
        one("SELECT count(*) FROM payouts WHERE id IN (9871, 9872)") == 0
        and one("SELECT count(*) FROM payouts WHERE id = 9873") == 1
        and one("SELECT count(*) FROM pg_constraint WHERE conname = 'uq_paid_days_worker_date'")
        == 1
        and one("SELECT archive_reason IS NULL FROM workers WHERE id = 9861"),
        "the voided receipts go with their days, the live one stays, the constraint is "
        "back, and a duplicate is NULL again",
    )
    check(
        "Буде втрачено скинутих відміток: 3" in log
        and "Буде видалено скасованих виплат: 2" in log,
        "and the way down names what it loses before it goes",
    )


def verify_worker_ui_toggles(conn: psycopg.Connection) -> None:
    """What b5d7f9a2c368 made of two list switches somebody added by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the roster's two lists -- adopted, filled, then made NOT NULL")
    check(
        one("SELECT show_present FROM worker_ui_settings WHERE worker_id = 9002") is False
        and one("SELECT show_absent FROM worker_ui_settings WHERE worker_id = 9002") is True,
        "«ні» typed into a TEXT column is read as the deliberate off it is, and an empty "
        "switch beside it becomes the default -- show",
    )
    check(
        one("SELECT show_present FROM worker_ui_settings WHERE worker_id = 9003") is True
        and one("SELECT show_absent FROM worker_ui_settings WHERE worker_id = 9003") is False,
        "a word nobody can read is «nobody said» and shows the list; a deliberate false stays",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'worker_ui_settings' AND column_name IN "
            "('show_present', 'show_absent') AND data_type = 'boolean' "
            "AND is_nullable = 'NO' AND column_default = 'true'"
        )
        == 2,
        "both are BOOLEAN NOT NULL DEFAULT true",
    )
    check(
        refused(conn, "UPDATE worker_ui_settings SET show_absent = NULL WHERE worker_id = 9002"),
        "and an empty switch can no longer be written",
    )


def verify_worker_ui_toggles_downgrade(conn: psycopg.Connection) -> None:
    """b5d7f9a2c368 taken back down: the two switches go, the tint stays."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n and the roster's two lists taken back down")
    check(
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'worker_ui_settings' AND column_name IN "
            "('show_present', 'show_absent')"
        )
        == 0
        and one("SELECT show_employment_tint FROM worker_ui_settings WHERE worker_id = 9002")
        is False,
        "both switches are gone below b5d7f9a2c368, and the tint preference beside them stays",
    )


def verify_slot_tempo(conn: psycopg.Connection, log: str) -> None:
    """What c7e9b1d3f479 made of a reading speed somebody typed in by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the per-announcement tempo -- adopted, clamped, then constrained")
    check(
        one(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = 'announcement_slots' AND column_name = 'tempo'"
        )
        == "integer",
        "the hand-made TEXT tempo is an INTEGER now",
    )
    check(
        one("SELECT tempo FROM announcement_slots WHERE id = 9701") == 110
        and one("SELECT tempo FROM announcement_slots WHERE id = 9703") == 60,
        "150 % comes out at the ceiling and 30 % at the floor -- somebody wanted this "
        "announcement read faster or slower, and the rule decides only how far",
    )
    check(
        one("SELECT tempo IS NULL FROM announcement_slots WHERE id = 9702"),
        "a word nobody can read is emptied, which is «як загальний» -- the tempo the "
        "announcement was already being read at",
    )
    check(
        one("SELECT tempo FROM announcement_slots WHERE id = 9704") == 90
        and one("SELECT tempo IS NULL FROM announcement_slots WHERE id = 9705"),
        "90 % is somebody's decision and stays; a slot that asked for nothing still asks "
        "for nothing, so the plant-wide knob still moves it",
    )
    check(
        "150 % поза межами" in log and "«повільно» не є числом" in log,
        "the deploy log names the clamped value and the unreadable one",
    )
    check(
        refused(conn, "UPDATE announcement_slots SET tempo = 59 WHERE id = 9705")
        and refused(conn, "UPDATE announcement_slots SET tempo = 111 WHERE id = 9705"),
        "and ck_announcement_slots_tempo bites at both ends, the bounds the plant-wide "
        "tempo has had since d7a3f9c2e815",
    )


def verify_slot_tempo_downgrade(conn: psycopg.Connection) -> None:
    """c7e9b1d3f479 taken back down: every slot is read at the plant-wide tempo."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n and the per-announcement tempo taken back down")
    check(
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'announcement_slots' AND column_name = 'tempo'"
        )
        == 0
        and one(
            "SELECT count(*) FROM pg_constraint WHERE conname = 'ck_announcement_slots_tempo'"
        )
        == 0,
        "the tempo column and its CHECK are gone below c7e9b1d3f479",
    )
    check(
        one("SELECT speech_tempo FROM audio_settings WHERE id = 1") == 110,
        "and the plant-wide tempo every slot falls back to is untouched",
    )


def verify_archive_reason(conn: psycopg.Connection, log: str) -> None:
    """What d8f1a3c5e580 made of a reason and a result typed in by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n why somebody left, and how a trial ended -- adopted, read, then constrained")
    check(
        one("SELECT archive_reason FROM workers WHERE id = 9771") == "dismissed"
        and one("SELECT archive_reason FROM workers WHERE id = 9774") == "internship_failed",
        "«звільнено» and «не пройшов стажування» are read as the two codes the screens "
        "derive a status from",
    )
    check(
        one("SELECT archive_reason IS NULL FROM workers WHERE id = 9772")
        and one("SELECT archived_at IS NULL FROM workers WHERE id = 9772"),
        "a reason on somebody who works here is cleared and the person is left at work -- "
        "archiving them is a decision nobody pressed",
    )
    check(
        one("SELECT archive_reason IS NULL FROM workers WHERE id = 9773")
        and "«пішов сам»" in log,
        "a word the column does not know is cleared and named in the deploy log, rather "
        "than left to render as an empty status nothing can explain",
    )
    check(
        one("SELECT outcome FROM trainee_promotions WHERE id = 9782") == "promoted",
        "a trial closed in a post before this column existed is a promotion, which is "
        "what the plan's repair says",
    )
    check(
        one("SELECT outcome IS NULL FROM trainee_promotions WHERE id = 9781")
        and one("SELECT resolved_at IS NULL FROM trainee_promotions WHERE id = 9781"),
        "and an open question carrying a result loses the result: nobody has answered it",
    )
    check(
        refused(conn, "UPDATE workers SET archive_reason = 'пішов сам' WHERE id = 9771")
        and refused(conn, "UPDATE workers SET archive_reason = 'dismissed' WHERE id = 9772"),
        "ck_workers_archive_reason refuses a third word, and "
        "ck_workers_archive_reason_archived a reason for somebody still at work",
    )
    check(
        refused(
            conn,
            "UPDATE trainee_promotions SET outcome = 'провалив' WHERE id = 9782",
        )
        and refused(
            conn,
            "UPDATE trainee_promotions SET chosen_spec = NULL WHERE id = 9782",
        ),
        "an unknown result is refused, and so is a promotion with no post to name",
    )
    # Closed as failed, which is the shape the whole item exists for -- and the
    # row the downgrade has to reopen, because below this revision a closed
    # trial must name a post.
    conn.execute(
        "UPDATE trainee_promotions SET resolved_at = now(), "
        "resolved_by_name = 'Бригадир Зразковий', outcome = 'failed' WHERE id = 9781"
    )
    check(
        one("SELECT outcome FROM trainee_promotions WHERE id = 9781") == "failed",
        "while a failed trial closes with no post at all -- the rewritten rule asks for "
        "one only where there is one to name",
    )


def verify_archive_reason_downgrade(conn: psycopg.Connection) -> None:
    """d8f1a3c5e580 taken back down: the old rule, and the questions reopened."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n and the archive reason taken back down")
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE column_name IN "
            "('archive_reason', 'outcome') AND table_name IN ('workers', 'trainee_promotions')"
        )
        == 0
        and one(
            "SELECT count(*) FROM pg_constraint WHERE conname IN "
            "('ck_workers_archive_reason', 'ck_workers_archive_reason_archived', "
            "'ck_trainee_promotions_outcome')"
        )
        == 0,
        "both columns and all three new constraints are gone below d8f1a3c5e580",
    )
    check(
        one("SELECT archived_at IS NOT NULL FROM workers WHERE id = 9774")
        and one("SELECT archived_at IS NOT NULL FROM workers WHERE id = 9775"),
        "and the people stay archived -- the reason went, the fact that they left did not",
    )
    check(
        one("SELECT resolved_at IS NULL FROM trainee_promotions WHERE id = 9781"),
        "the failed trial is an open question again, because one release back the plant "
        "has no word for a failure and every closed row must name a post",
    )
    check(
        one("SELECT count(*) FROM trainee_promotions WHERE id = 9784") == 0
        and one("SELECT count(*) FROM trainee_promotions WHERE id = 9785") == 1,
        "and the failed trial of somebody who ALREADY had an open question is deleted "
        "rather than opened beside it -- one open row per person is the index's rule",
    )
    check(
        refused(
            conn,
            "UPDATE trainee_promotions SET resolved_at = now(), "
            "resolved_by_name = 'Бригадир Зразковий' WHERE id = 9781",
        ),
        "and c4d8b1f7a293's own rule is back, word for word: a closed trial names its "
        "post, its foreman and its moment",
    )


def verify_notification_prefs(conn: psycopg.Connection, log: str) -> None:
    """What e9a2b4d6f691 made of a notification table started by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n who wants to hear what -- adopted, read, then keyed and constrained")
    check(
        one("SELECT count(*) FROM worker_notification_prefs WHERE worker_id = 9771") == 1
        and one("SELECT mode FROM worker_notification_prefs WHERE worker_id = 9771") == "off"
        and one("SELECT muted_kinds FROM worker_notification_prefs WHERE worker_id = 9771")
        == ["draft_reminder", "low_stock"],
        "two rows for one person collapse to the one saved last, and the list typed as a "
        "string is a list the service can read",
    )
    check(
        one("SELECT count(*) FROM worker_notification_prefs WHERE worker_id = 999998") == 0
        and one("SELECT count(*) FROM worker_notification_prefs WHERE worker_id IS NULL") == 0
        and "нікому" in log,
        "a preference belonging to nobody is deleted and named in the deploy log, rather "
        "than left for the foreign key to refuse the whole deploy over",
    )
    check(
        one("SELECT mode FROM worker_notification_prefs WHERE worker_id = 9773") == "all"
        and "«колись»" in log
        and one("SELECT mode FROM worker_notification_prefs WHERE worker_id = 9774") == "all"
        and one("SELECT muted_kinds FROM worker_notification_prefs WHERE worker_id = 9774") == [],
        "a mode nothing recognises and no mode at all both become «усі» -- what that "
        "account was already getting -- and both are named in the log",
    )
    conn.execute("INSERT INTO worker_notification_prefs (worker_id) VALUES (9772)")
    check(
        one("SELECT mode FROM worker_notification_prefs WHERE worker_id = 9772") == "all"
        and one("SELECT muted_kinds FROM worker_notification_prefs WHERE worker_id = 9772") == [],
        "and a row nobody has touched is everything, unmuted: the defaults are in the "
        "database, not only in the service that writes it",
    )
    check(
        refused(conn, "UPDATE worker_notification_prefs SET mode = 'інколи' WHERE worker_id = 9771")
        and refused(conn, "INSERT INTO worker_notification_prefs (worker_id) VALUES (9771)")
        and refused(conn, "INSERT INTO worker_notification_prefs (worker_id) VALUES (999998)"),
        "a fourth mode, a second row for the same person and a preference for a card that "
        "does not exist are all refused",
    )
    check(
        one(
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conname = 'fk_worker_notification_prefs_worker_id'"
        )
        == "c",
        "and the preference goes with the card it belongs to -- deleting a worker leaves "
        "no orphan row behind",
    )


def verify_notification_prefs_downgrade(conn: psycopg.Connection) -> None:
    """e9a2b4d6f691 taken back down: the table, and every mute in it."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n and the notification preferences taken back down")
    check(
        one("SELECT to_regclass('public.worker_notification_prefs') IS NULL"),
        "the table is gone, and with it every mute: one release back everybody hears "
        "everything they are eligible for again, which is louder and never quieter",
    )


def verify_view_as_other(conn: psycopg.Connection, log: str) -> None:
    """What f1b3c5e7a802 seeded, and everything it left exactly as found."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the right to see the site as somebody else -- two bundles, nothing else touched")
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'view_as_other' "
            "AND role_code IN ('super_admin', 'programmer')"
        )
        == 2
        and "«view_as_other»: 2" in log,
        "«Директор» and «Програміст» hold it, and the deploy log counts the two builtin "
        "bundles the seed reached",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'view_as_other' "
            "AND role_code IN ('sub_admin', 'senior', 'hr', 'worker')"
        )
        == 0,
        "and nothing below the top of the ladder gained it -- role_service refuses this code "
        "on a bundle under rank 5, so a row seeded lower would be one nobody could use. Read "
        "at head, «Керівник зміни» is no longer below that line: d4a8f2c6e917 (Batch Х, "
        "07.10.2026) gives him every right «Директор» holds, this one included",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'view_as_other' "
            "AND role_code = 'post_9001'"
        )
        == 1,
        "the tick a director had already put on a bundle of his own is still there: this "
        "migration seeds, it does not tidy up after the person who owns the plant",
    )
    check(
        one("SELECT 'view_as_other' = ANY(granted_permissions) FROM workers WHERE id = 9771")
        and one("SELECT 'view_as_other' = ANY(revoked_permissions) FROM workers WHERE id = 9773"),
        "and the two personal deviations, one granting and one refusing, are untouched",
    )


def verify_view_as_other_downgrade(conn: psycopg.Connection) -> None:
    """f1b3c5e7a802 taken back down: the code out of every place it can sit."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n and the right to see the site as somebody else taken back down")
    check(
        one("SELECT count(*) FROM role_permissions WHERE permission_code = 'view_as_other'") == 0,
        "the code is gone from every bundle, the director's own included: one release back "
        "the enum has no such member and the registry warns on it at every refresh",
    )
    check(
        one(
            "SELECT count(*) FROM workers WHERE 'view_as_other' = ANY(granted_permissions) "
            "OR 'view_as_other' = ANY(revoked_permissions)"
        )
        == 0,
        "and out of both personal arrays, which is where a tick in the dossier puts it",
    )


def verify_ranks_follow_the_post(conn: psycopg.Connection, log: str) -> None:
    """c7e3a1d9b620: the raise, the seat, the post -- and what it left alone."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    base = one("SELECT default_role_code FROM specializations WHERE code = 'group_leader'")

    print("\n the group leader's own base, raised to rank 4 and never lowered")
    check(
        one(
            "SELECT rank = 4 AND is_management AND long_session AND is_post_base "
            f"AND NOT is_builtin FROM roles WHERE code = '{base}'"
        ),
        "rank 4 -- one step above «Бригадир» -- with both flags raised to the foreman's: "
        "without long_session the phone is answered with no permission list at all and "
        "the password login dies, so the flags travel with the rank",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions f WHERE f.role_code = 'sub_admin' "
            "AND f.permission_code NOT IN ('download_excel', 'view_warehouse', 'lead_everyone') "
            f"AND NOT EXISTS (SELECT 1 FROM role_permissions b WHERE b.role_code = '{base}' "
            "AND b.permission_code = f.permission_code)"
        )
        == 0
        and "піднято до рівня 4: 1" in log
        and "скопійовано з «Бригадир» на «Груп лідер»: 11" in log,
        "it holds «Бригадир»'s whole set, and the deploy log counts the eleven rights "
        "that were not already there -- the copy reads the LIVE foreman row, so what a "
        "director ticked onto «Бригадир» travels with it. The two exceptions are the "
        "day export and the warehouse, which a7d2e9c4b163 takes back off this one post "
        "on the owner's word of 20.09.2026: this read is at head, so it sees both "
        "decisions, and naming them here is what keeps a THIRD right going missing "
        "from being read as the same thing. The fourth exception is lead_everyone, which "
        "d4a8f2c6e917 (Batch Х, 07.10.2026) seeds onto every holder of view_all_logs "
        "EXCEPT this base: the owner's group leader leads the posts outside the seniors' "
        "trades, not the whole plant",
    )
    check(
        one(
            f"SELECT count(*) FROM role_permissions WHERE role_code = '{base}' "
            "AND permission_code = 'export_salary'"
        )
        == 1,
        "and the right somebody ticked onto the post by hand is still there: this "
        "migration adds, it never deletes",
    )
    check(
        one("SELECT rank FROM roles WHERE code = 'sub_admin'") == 3
        and one("SELECT count(*) FROM role_permissions WHERE role_code = 'sub_admin'") == 15,
        "«Бригадир» itself is untouched -- the group leader was raised beside him, not "
        "out of him. Fifteen at head: +1 lead_everyone from d4a8f2c6e917, which every "
        "holder of view_all_logs gains so the foreman's roster still reaches everybody, "
        "+1 correct_production from c9e4a7d2f158 («КЯ-4»), seeded on him by code",
    )
    check(
        one(
            "SELECT rank FROM roles WHERE code = "
            "(SELECT default_role_code FROM specializations WHERE code = 'assembler')"
        )
        == 2,
        "and another post's base is still where the fixture left it: the predicate names "
        "one dictionary row and reaches no other",
    )

    print("\n one person moves, four do not")
    check(
        one(f"SELECT system_role = '{base}' FROM workers WHERE id = 9791")
        and one("SELECT token_version FROM workers WHERE id = 9791") == 8
        and one("SELECT role_notice_from FROM workers WHERE id = 9791") == "sub_admin"
        and one("SELECT role_notice_at IS NOT NULL FROM workers WHERE id = 9791")
        and "Переведено на набір своєї посади: 1" in log,
        "the group leader sits on her post's own base, every cookie she holds is locked "
        "out, and the notice is stamped so her next sign-in says «Бригадир → Груп лідер» "
        "once",
    )
    check(
        one("SELECT granted_permissions FROM workers WHERE id = 9791")
        == ["access_control_panel"]
        and one("SELECT revoked_permissions FROM workers WHERE id = 9791")
        == ["delete_workers"],
        "and both personal deviations survive the move: owner decision 26 keeps the "
        "control panel a per-person tick, so a deploy may not take by force what «К-N6» "
        "was built to preserve across a post change",
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9792") == "hr"
        and one("SELECT specialization FROM workers WHERE id = 9792") == "hr_manager"
        and one("SELECT token_version FROM workers WHERE id = 9792") == 3
        and one("SELECT role_notice_from IS NULL FROM workers WHERE id = 9792")
        and "Переведено на посаду «HR-менеджер»: 1" in log,
        "the head of HR is relabelled and nothing more -- same bundle, same nine rights, "
        "same session: a post label is not a right, and the notice speaks about bundles",
    )
    check(
        one(f"SELECT system_role = '{base}' FROM workers WHERE id = 9793")
        and one("SELECT token_version FROM workers WHERE id = 9793") == 6
        and one("SELECT role_notice_from IS NULL FROM workers WHERE id = 9793"),
        "somebody already seated from the dossier is signed out too -- the rank and the "
        "rights moved under him -- but no second notice is stamped over the first",
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9794") == "sub_admin"
        and one("SELECT token_version FROM workers WHERE id = 9794") == 1
        and one("SELECT system_role FROM workers WHERE id = 9796") == "sub_admin"
        and one("SELECT token_version FROM workers WHERE id = 9796") == 1,
        "a solderer somebody deliberately seated on «Бригадир» and an archived group "
        "leader are both left exactly as found: the predicate is the post AND the "
        "bundle AND a live card",
    )

    print("\n and the head of HR gets a post that says so")
    check(
        one(
            "SELECT NOT is_retired AND default_role_code = 'post_' || id::text "
            "FROM specializations WHERE code = 'hr_manager'"
        ),
        "«HR-менеджер» is in «Довідник посад», assignable, and owns its own hidden "
        "bundle like every post since D1",
    )
    check(
        one(
            "SELECT r.rank = 4 AND r.is_post_base AND r.is_management AND r.long_session "
            "FROM roles r JOIN specializations s ON r.code = s.default_role_code "
            "WHERE s.code = 'hr_manager'"
        )
        and one(
            "SELECT count(*) FROM role_permissions rp JOIN specializations s "
            "ON rp.role_code = s.default_role_code WHERE s.code = 'hr_manager'"
        )
        == 10,
        "and that bundle is a clone of «HR-Менеджер», not of «Працівник»: the post has "
        "to hand out what its one wearer already holds, or the first dossier save would "
        "demote the head of HR to a line worker. Ten at head: +1 lead_everyone from "
        "d4a8f2c6e917, whose holders arm reaches every bundle with view_all_logs",
    )

    print("\n signed in the journal a deploy signs, and in no other")
    check(
        one(
            "SELECT count(*) FROM admin_action_logs WHERE admin_name = 'Система (міграція)' "
            "AND action_type = 'Ролі' AND description LIKE '%L2C-01%'"
        )
        == 1
        and one(
            "SELECT count(*) FROM admin_action_logs WHERE admin_name = 'Система (міграція)' "
            "AND action_type = 'Посади' AND description LIKE '%L2C-02%'"
        )
        == 1,
        "one «Ролі» line for the bundle that moved and one «Посади» line for the post "
        "that was relabelled, found by payroll number because b6e4d9a2c751 signs the "
        "same name on this database",
    )
    check(
        one(
            "SELECT count(*) FROM worker_journal WHERE actor_name = 'Система (міграція)'"
        )
        == 0,
        "and not one worker_journal row: that table is the dossier history of what a "
        "human did to a person, and no migration in this tree has ever written it",
    )


def verify_ranks_follow_the_post_downgrade(conn: psycopg.Connection) -> None:
    """c7e3a1d9b620 taken back down, and the three things that cannot come back.

    Called twice -- once by the stage of its own and once by the final block,
    which walks the whole chain down past it -- so nothing here pins an exact
    `token_version`: every pass through the downgrade bumps it again, which is
    the point of bumping it.
    """
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    base = one("SELECT default_role_code FROM specializations WHERE code = 'group_leader'")

    print("\n the group leader back on «Бригадир», and the row she stood on left standing")
    check(
        one("SELECT system_role FROM workers WHERE id = 9791") == "sub_admin"
        and one("SELECT token_version FROM workers WHERE id = 9791") >= 9
        and one("SELECT role_notice_from IS NULL FROM workers WHERE id = 9791"),
        "found by the mark the upgrade left -- the bundle it wrote AND the notice it "
        "stamped -- and signed out again, because a rollback is a rights change too",
    )
    check(
        one(f"SELECT count(*) FROM role_permissions WHERE role_code = '{base}'") == 3
        and one(
            f"SELECT count(*) FROM role_permissions WHERE role_code = '{base}' "
            "AND permission_code = 'export_salary'"
        )
        == 1,
        "the eleven copied rights are gone and the three the post had before the deploy "
        "stay: «Бригадир»'s set MINUS «Працівник»'s floor, so a rollback never leaves a "
        "post barer than it found it",
    )
    check(
        one(f"SELECT rank = 4 AND is_management AND long_session FROM roles WHERE code = '{base}'"),
        "the rank and the two flags stay, and the deploy log says so: this file never "
        "stored what they were before, and inventing rank 0 would be the demotion the "
        "rollback exists to avoid",
    )
    check(
        one("SELECT specialization FROM workers WHERE id = 9792") == "group_leader"
        and one("SELECT system_role FROM workers WHERE id = 9792") == "hr",
        "the head of HR carries «Груп лідер» again -- reversed by the same two-column "
        "key that wrote it, so a hire registered onto the post since keeps it",
    )
    check(
        one("SELECT count(*) FROM specializations WHERE code = 'hr_manager'") == 0
        and one(
            "SELECT count(*) FROM roles WHERE is_post_base AND NOT EXISTS "
            "(SELECT 1 FROM specializations s WHERE 'post_' || s.id = roles.code)"
        )
        == 0,
        "and the post goes with its bundle, in the order the RESTRICT foreign keys "
        "police: nobody carries it, nobody wears it, nothing points at it",
    )


def verify_refusal(conn: psycopg.Connection) -> None:
    """What b6e4d9a2c751 does when the code it wants is already taken.

    This runs after the FIRST pass up (to c8f2a6d4e193), the one carrying
    STRANGER_UNDER_THE_NEW_CODE. Everything asserted here is asserted about a
    database the deploy deliberately left half alone, and none of it survives
    into verify(): the row is cleared and head is reached a second time.

    Two things are being proved. That the refusal holds — the stranger's rank
    and rights are untouched, no post was cut out of it, and no live person was
    seated on it. And that the refusal is surgical rather than a bail-out: the
    relabel and the post «Директор» stand on `super_admin`, which is protected
    and cannot have been substituted, so they land anyway. A migration that
    aborted the whole deploy over one unexpected row would be the same fault in
    the other direction — the plant would come up on a map still saying it has
    one boss and no supervisors, and nobody would know why.
    """
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n a bundle already sitting under the code the new one wants")
    check(
        one("SELECT label_uk FROM roles WHERE code = 'shift_lead'") == "Нічна зміна",
        "the row is still the one the director typed, down to its name. c8f3d1a7b264 "
        "wrote this refusal for «Програміст» and the reason has not changed: a "
        "migration that rewrote a bundle it did not create would silently redefine "
        "what everybody wearing it may do",
    )
    check(
        one("SELECT rank FROM roles WHERE code = 'shift_lead'") == 6
        and one("SELECT long_session FROM roles WHERE code = 'shift_lead'") is False,
        "with the two values that made it dangerous still on it — rank 6 and no long "
        "session. This is the shape the read-back exists to catch: seated on it, the "
        "shift supervisor would have held the director's authority over every card in "
        "the building and been unable to sign in and use it",
    )
    check(
        one("SELECT count(*) FROM role_permissions WHERE role_code = 'shift_lead'") == 5
        and one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'shift_lead' "
            "AND permission_code IN ('manage_system', 'view_all_logs', 'manage_printers', "
            "'view_action_logs', 'lead_everyone')"
        )
        == 5,
        "and its two rights were neither counted as ours nor topped up to eleven. The "
        "step compares the NUMBER of rights, not just the presence of the row, because "
        "a bundle at the right rank with the wrong rights is the failure that reads as "
        "success in every log line the deploy prints. Nor did e3a9f6c1b724 make it "
        "three: its by-code arm is guarded on is_builtin, and the stranger holds "
        "view_all_logs without print_labels, so the capability arm passes it by too. "
        "The third and fourth are manage_printers and view_action_logs, and they are "
        "not adoption either: a7d2e9c4b163 split «Принтери» and «Журнал» off "
        "manage_system and gave the new rights to every bundle that held the old one, "
        "stranger included -- its by-code arm is guarded on is_builtin like "
        "e3a9f6c1b724's -- the alternative was a director's own bundle losing a "
        "screen on the morning of a deploy it never asked for. The fifth is "
        "lead_everyone from d4a8f2c6e917, for the same reason one split later: the "
        "roster stopped reading view_all_logs, and every bundle that held it keeps "
        "what it meant. The ten director's rights of the same file did not reach it -- "
        "that arm is guarded on is_builtin too",
    )
    check(
        one("SELECT is_builtin FROM roles WHERE code = 'shift_lead'") is False,
        "and it is still not marked builtin. That flag is how the downgrade tells our "
        "row from this one, and a migration that stamped it here would have taught the "
        "rollback to delete a director's work",
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9016") == "super_admin",
        "the shift supervisor was not moved. This is what the refusal is FOR: the man "
        "stays where the plant put him rather than being seated on a bundle nobody in "
        "this deploy can vouch for, and the log says so in the same breath",
    )
    check(
        one("SELECT token_version FROM workers WHERE id = 9016") == 3,
        "and his sessions were not ended either — 3 is still 3. A rights change that "
        "did not happen must not log him out, or the plant reads a deploy that refused "
        "to act as one that acted",
    )
    check(
        one("SELECT granted_permissions FROM workers WHERE id = 9016")
        == ["delete_action_logs"]
        and one("SELECT revoked_permissions FROM workers WHERE id = 9016")
        == ["export_salary"],
        "with both hand-made deviations still on his row. They are only safe to wipe "
        "as part of the move that makes them meaningless; wiped without it, they are "
        "two decisions somebody made about one man, deleted for nothing",
    )
    check(
        one("SELECT role_notice_from FROM workers WHERE id = 9016") is None,
        "and he is told nothing at his next sign-in, because nothing happened to him. "
        "The stamp is what the notice screen renders, so a stamp left behind by a "
        "refused step would greet him with news of a change he cannot see anywhere",
    )
    check(
        one("SELECT count(*) FROM admin_action_logs WHERE description LIKE '%D016%'")
        == 0,
        "and the journal has no line about him. The journal is the record a director "
        "reads to find out what a deploy did, and a line describing a move that was "
        "refused would send him looking for the wrong repair",
    )
    check(
        one("SELECT count(*) FROM specializations WHERE code = 'shift_supervisor'") == 0,
        "and the post «Керівник зміни» was not created either. It is skipped together "
        "with the chair move rather than separately, and that pairing is the point: a "
        "post's own bundle is CUT FROM the source, so a post created here would have "
        "handed the stranger's rank and the stranger's rights to everybody registered "
        "onto it afterwards, and no screen anywhere would have said where they came "
        "from. No dictionary row means no clone was cut and nobody could be put on it",
    )
    check(
        one("SELECT label_uk FROM roles WHERE code = 'super_admin'") == "Директор",
        "while the other half of the deploy landed in full. The relabel stands on "
        "`super_admin`, which is protected against deletion and rank change, so it "
        "cannot be the row a stranger was substituted for — there is nothing here for "
        "the refusal to be careful about",
    )
    check(
        one(
            "SELECT r.rank FROM roles r JOIN specializations s "
            "ON r.code = s.default_role_code WHERE s.code = 'director'"
        )
        == 6,
        "and so did the post «Директор» with its own clone at rank 6. Half a deploy is "
        "the right answer here and a whole refusal is not: the plant would otherwise "
        "come up on the same map it has been complaining about, over a row that has "
        "nothing to do with the director",
    )


def verify_catalog_media(conn: psycopg.Connection) -> None:
    """What c4d7e9a2f318's brand-new table refuses, and what it lets through.

    `catalog_media` cannot pre-exist -- `create_all()` left prestart long ago --
    so there is nothing in it to repair, and the whole of what a migration check
    can ask is whether the schema it built enforces its contract from the first
    insert. That is the same question the per-worker journal block above asks,
    and it is worth asking harder here: this table is the only place a 4.6 MB
    file lives, five of its eight rules are what keep a row reachable from a
    screen at all, and a CHECK created NOT VALID or written against the wrong
    column sits in `pg_constraint` looking exactly like one that bites.

    The three unique constraints get the longest proof, because they are the
    ones that look wrong. They are PLAIN and not partial, and the row that shows
    why is the pair at the end: the cell's model and the material's model both
    carry a NULL `battery_id` and the identical `kind`, and they coexist,
    because Postgres treats NULLs as distinct. One photo and one model per real
    card, any number of rows that belong to something else -- with no
    `WHERE battery_id IS NOT NULL` anywhere, and with a constraint the
    schema-contract test can see.
    """
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the catalogue's pictures and models")
    check(
        not refused(
            conn,
            MEDIA_INSERT + "(9770, NULL, NULL, 'photo', decode('52494646', 'hex'), "
            "'image/webp', 'identity', 4, '" + MEDIA_SHA_PHOTO + "', 'Директор Заводу')",
        ),
        "a photograph attaches to a battery card and lands",
    )
    check(
        refused(
            conn,
            MEDIA_INSERT + "(9770, 9771, NULL, 'photo', decode('52494646', 'hex'), "
            "'image/webp', 'identity', 4, '" + MEDIA_SHA_CELL + "', 'Директор Заводу')",
        ),
        "a row naming a battery AND a cell is refused — it would be shown twice, under "
        "two different things, and neither screen could say which one owns the file",
    )
    check(
        refused(
            conn,
            MEDIA_INSERT + "(NULL, NULL, NULL, 'photo', decode('52494646', 'hex'), "
            "'image/webp', 'identity', 4, '" + MEDIA_SHA_CELL + "', 'Директор Заводу')",
        ),
        "and a row naming no owner at all is refused — nothing could reach it, nothing "
        "could delete it, and the nightly dump would carry it forever",
    )
    check(
        refused(
            conn,
            MEDIA_INSERT + "(NULL, 9771, NULL, 'video', decode('52494646', 'hex'), "
            "'video/mp4', 'identity', 4, '" + MEDIA_SHA_CELL + "', 'Директор Заводу')",
        ),
        "an unknown kind is refused: the panel has a viewer for a photograph and a "
        "viewer for a model, and a third word here is a card that renders nothing",
    )
    check(
        refused(
            conn,
            MEDIA_INSERT + "(NULL, 9771, NULL, 'model3d', decode('1f8b08', 'hex'), "
            "'model/gltf-binary', 'br', 3, '" + MEDIA_SHA_CELL + "', 'Директор Заводу')",
        ),
        "an unknown content_encoding is refused. This column IS the response header, so "
        "a third value would be sent to the browser verbatim and the file would arrive "
        "as bytes nothing can decode",
    )
    check(
        refused(
            conn,
            MEDIA_INSERT + "(NULL, 9771, NULL, 'photo', decode('52494646', 'hex'), "
            "'image/webp', 'identity', 4, '55C64D0FCD6F9D5F7C828093857E3FDF', "
            "'Директор Заводу')",
        ),
        "a sha256 that is not 64 lower-case hex characters is refused — sixteen of them "
        "go into the URL the file is cached under, and a short or upper-case digest "
        "would put a cache key there that no second upload could ever match",
    )
    check(
        refused(
            conn,
            MEDIA_INSERT + "(NULL, 9771, NULL, 'photo', decode('52494646', 'hex'), "
            "'image/webp', 'identity', 0, '" + MEDIA_SHA_CELL + "', 'Директор Заводу')",
        ),
        "a zero-byte file is refused — it is what a cut upload leaves behind, and it "
        "would be stored, hashed and served as a picture that renders as nothing",
    )
    check(
        refused(
            conn,
            MEDIA_INSERT + "(9770, NULL, NULL, 'photo', decode('52494646', 'hex'), "
            "'image/webp', 'identity', 9, '" + MEDIA_SHA_MODEL + "', 'Директор Заводу')",
        ),
        "and a SECOND photograph for the same battery card is refused. That is the "
        "browser sending the upload twice, not a director asking for two pictures — "
        "replacing a file is an UPDATE of the row that is already there",
    )
    check(
        not refused(
            conn,
            MEDIA_INSERT + "(9770, NULL, NULL, 'model3d', decode('1f8b08', 'hex'), "
            "'model/gltf-binary', 'gzip', 4605292, '" + MEDIA_SHA_MODEL + "', "
            "'Директор Заводу')",
        ),
        "while a MODEL on the same card lands beside the photograph: the rule is one of "
        "each, and the unique constraint spans `kind` for exactly that reason",
    )
    check(
        not refused(
            conn,
            MEDIA_INSERT + "(NULL, 9771, NULL, 'model3d', decode('1f8b08', 'hex'), "
            "'model/gltf-binary', 'gzip', 118904, '" + MEDIA_SHA_CELL + "', "
            "'Директор Заводу')",
        ),
        "a model attaches to a cell",
    )
    check(
        not refused(
            conn,
            MEDIA_INSERT + "(NULL, NULL, 9772, 'model3d', decode('1f8b08', 'hex'), "
            "'model/gltf-binary', 'gzip', 41208, '" + MEDIA_SHA_MATERIAL + "', "
            "'Директор Заводу')",
        ),
        "and a model attaches to a material. Both of these carry a NULL `battery_id` "
        "and the identical `kind`, and they coexist — which is the whole argument for "
        "the plain unique constraints: Postgres treats NULLs as distinct, so the rule "
        "binds one photo and one model to each real card and says nothing at all about "
        "rows that belong to something else",
    )
    check(
        one("SELECT count(*) FROM catalog_media") == 4,
        "four files in the table: two on the battery card, one on the cell, one on the "
        "material",
    )

    conn.execute(FORGET_NORM_ROWS.format(cond="id = 9770"))
    conn.execute("DELETE FROM battery_configs WHERE id = 9770")
    check(
        one("SELECT count(*) FROM catalog_media WHERE battery_id = 9770") == 0,
        "deleting the battery card took both of its files with it. ON DELETE CASCADE is "
        "the half of this design the `(owner_kind, owner_id)` pair in docs/database.md "
        "could not have had — a polymorphic id names three tables from one column and "
        "cannot be a foreign key, so the blobs would have outlived the card, "
        "unreachable from every screen and dumped every night",
    )
    check(
        one("SELECT count(*) FROM catalog_media") == 2,
        "and took nothing else: the cell's model and the material's model are untouched",
    )


def verify_bench_facts(conn: psycopg.Connection) -> None:
    """The three columns d5c9b3e7a142 added, and the rule it rewrote around them.

    A length is a distance from the pack to the end of a lead. Zero would mean
    the lead does not leave the case, which is not a battery anybody ships, and
    a negative one is not a thing — so NULL is the only «nobody has measured it»
    the column has, and both refusals below exist to keep it the only one.

    The seventh check is the one worth having a stage for. `weld_strip` is free
    text a director types, and it can reach an EZPL field, where a newline
    starts a new command to the printer. The migration DROPS the six-column
    no-newline rule and recreates it over seven, and a recreate is exactly the
    operation that can silently come back covering the wrong set: the SQL is
    built from a tuple, it is valid either way, and nothing but a row would
    ever notice. That is what the last check here is.
    """
    print("\n the bench facts of a battery card")
    check(
        refused(conn, "UPDATE battery_configs SET wire_length_mm = 0 WHERE id = 9780"),
        "a power lead 0 mm long is refused: ck_battery_configs_wire_length",
    )
    check(
        refused(conn, "UPDATE battery_configs SET balancer_length_mm = -5 WHERE id = 9780"),
        "a balancer lead of -5 mm is refused: ck_battery_configs_balancer_length",
    )
    check(
        refused(
            conn,
            "UPDATE battery_configs SET weld_strip = E'Нікель 0,15\\nдва шари' WHERE id = 9780",
        ),
        "a newline in the weld strip is refused — the recreated "
        "ck_battery_configs_text_no_newlines really does cover the seventh column, "
        "and an EZPL field cannot be handed a second command",
    )
    check(
        not refused(
            conn,
            "UPDATE battery_configs SET wire_length_mm = 150, balancer_length_mm = 75, "
            "weld_strip = 'Никелированная, 0.20x10 2 слоя' WHERE id = 9780",
        ),
        "and 15 cm of power lead, 7,5 cm of balancer and a strip note are accepted "
        "— stored in millimetres, shown in centimetres",
    )
    check(
        not refused(
            conn,
            "UPDATE battery_configs SET wire_length_mm = NULL, balancer_length_mm = NULL, "
            "weld_strip = NULL WHERE id = 9780",
        ),
        "NULL stays legal on all three: every card the plant already has came out of "
        "this migration with exactly that, and no value was invented for any of them",
    )


def verify_station_printers(conn: psycopg.Connection, log: str) -> None:
    """What d4f8b2c6e910 made of a station printer somebody started by hand.

    The four promises: a transport nobody can read is read as «usb» rather than
    refusing the deploy; an agent row that can never be enrolled goes back to
    waiting instead of failing a CHECK; a revocation is completed, never undone;
    and a table pointing at a printer that is gone prints where the plant
    prints rather than nowhere.
    """
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the printer that stands at a table, and the PC that owns it")
    check(
        one(
            "SELECT data_type FROM information_schema.columns WHERE table_name = 'printers' "
            "AND column_name = 'transport'"
        )
        == "character varying"
        and one(
            "SELECT is_nullable FROM information_schema.columns WHERE table_name = 'printers' "
            "AND column_name = 'transport'"
        )
        == "NO",
        "printers.transport is the locked column the site expects, not the TEXT it was "
        "typed as",
    )
    check(
        one("SELECT count(*) FROM printers WHERE transport NOT IN ('usb', 'agent')") == 0
        and one("SELECT transport FROM printers WHERE code = 'm3_zbirka'") == "usb",
        "«lan» was read as «usb» -- a word this release has never heard of does not "
        "stop a deploy at half past six",
    )
    check(
        "m3_zbirka" in log and "lan" in log,
        "and the log names the printer and the word it could not read, so the director "
        "can put the right one back",
    )
    check(
        refused(conn, "UPDATE printers SET transport = 'lan' WHERE code = 'm3_vilnyi'"),
        "and from now on the database refuses that word itself",
    )

    print("\n the agent rows, repaired rather than refused")
    check(
        one("SELECT count(*) FROM print_agents WHERE id IN (9752, 9753)") == 0
        and "9753" in log,
        "the second row for one printer and the agent on a printer that is not there "
        "are gone, and the orphan is named by id",
    )
    check(
        one("SELECT key_hash IS NULL AND enrolled_at IS NULL FROM print_agents WHERE id = 9751"),
        "the empty-string key became «no key»: that row waits for the panel's code "
        "instead of failing the length rule",
    )
    check(
        one(f"SELECT key_hash = '{AGENT_KEY_BY_HAND}' FROM print_agents WHERE id = 9754")
        and one("SELECT enrolled_at IS NOT NULL FROM print_agents WHERE id = 9754"),
        "a real key with no date beside it got the date -- the working key is never "
        "the half that is thrown away",
    )
    check(
        one("SELECT revoked_by_name IS NOT NULL FROM print_agents WHERE id = 9755")
        and one("SELECT revoked_at IS NOT NULL FROM print_agents WHERE id = 9755"),
        "a revocation with nobody's name on it was completed and not undone: an agent "
        "taken off the plant stays off",
    )
    check(
        one("SELECT count(*) FROM print_agents WHERE registered_by_name IS NULL") == 0,
        "and every surviving row carries the columns the site reads, filled rather than "
        "left empty",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'print_agents' "
            "AND column_name = 'id' AND column_default IS NOT NULL"
        )
        == 1
        and one(
            "INSERT INTO print_agents (printer_id, registered_by_name) "
            "SELECT id, 'Міграція' FROM printers WHERE code = 'm3_vilnyi' RETURNING id"
        )
        > 9755,
        "the keyless hand-made table got a primary key and its numbering, and the next "
        "row the panel writes lands past the ids typed in by hand",
    )
    conn.execute(
        "DELETE FROM print_agents WHERE printer_id = "
        "(SELECT id FROM printers WHERE code = 'm3_vilnyi')"
    )

    print("\n and the rules that could not bite until now")
    check(
        refused(
            conn,
            "INSERT INTO print_agents (printer_id, registered_by_name) "
            "SELECT id, 'Міграція' FROM printers WHERE code = 'm3_zbirka'",
        ),
        "a second agent for one printer is refused",
    )
    check(
        refused(
            conn,
            "INSERT INTO print_agents (printer_id, registered_by_name, key_hash, enrolled_at) "
            "SELECT id, 'Міграція', 'закоротко', now() FROM printers WHERE code = 'm3_vilnyi'",
        ),
        "a key that is not sixty-four hexadecimal characters is refused",
    )
    check(
        refused(
            conn,
            "INSERT INTO print_agents (printer_id, registered_by_name, key_hash) "
            f"SELECT id, 'Міграція', '{'f' * 64}' FROM printers WHERE code = 'm3_vilnyi'",
        ),
        "a key with no enrolment date beside it is refused",
    )
    check(
        refused(
            conn,
            "INSERT INTO print_agents (printer_id, registered_by_name, revoked_at) "
            "SELECT id, 'Міграція', now() FROM printers WHERE code = 'm3_vilnyi'",
        ),
        "and a revocation that names nobody is refused",
    )
    check(
        refused(conn, "DELETE FROM printers WHERE code = 'm3_zvarka'"),
        "a printer whose agent still holds a key cannot be deleted out from under it",
    )

    print("\n the table's own printer, and the record of what was printed")
    check(
        one("SELECT printer_id IS NULL FROM workplaces WHERE id = 9756")
        and "m3_zbirka_1" in log,
        "a table pointing at a printer that is gone prints where the plant prints, and "
        "the log names the table by the code on its sticker",
    )
    check(
        one(
            "SELECT printer_id = (SELECT id FROM printers WHERE code = 'm3_zvarka') "
            "FROM workplaces WHERE id = 9757"
        ),
        "and a table pointing at a real one was left exactly as it was found",
    )
    check(
        refused(conn, "UPDATE workplaces SET printer_id = 99999 WHERE id = 9757"),
        "from now on the database refuses a printer that is not there",
    )
    conn.execute(
        "INSERT INTO label_runs (printer_code, label_kind, requested, source) "
        "VALUES ('m3_zbirka', 'unit_qr', 200, 'phone')"
    )
    check(
        one("SELECT printed IS NULL FROM label_runs WHERE printer_code = 'm3_zbirka'"),
        "a run of two hundred is one row, and «how many actually came out» is allowed "
        "to be unknown rather than invented",
    )
    check(
        refused(
            conn,
            "INSERT INTO label_runs (printer_code, label_kind, requested, source) "
            "VALUES ('m3_zbirka', 'unit_qr', 201, 'phone')",
        )
        and refused(
            conn,
            "INSERT INTO label_runs (printer_code, label_kind, requested, printed, source) "
            "VALUES ('m3_zbirka', 'unit_qr', 5, 6, 'phone')",
        )
        and refused(
            conn,
            "INSERT INTO label_runs (printer_code, label_kind, requested, source) "
            "VALUES ('m3_zbirka', 'unit_qr', 1, 'sms')",
        ),
        "more than two hundred labels in one run, more printed than asked for, and a "
        "source nothing on the site has -- all three refused",
    )


def verify_printer_condition(conn: psycopg.Connection, log: str) -> None:
    """What f2c6a4e8b1d3 made of a printer state somebody typed by hand.

    The four promises: a literal this release has never heard of is cleared
    rather than refusing the deploy; half a fact -- a state with no time, or a
    time with no state -- is no fact and is cleared too; an honest pair comes
    through untouched; and from here on the database refuses all three shapes
    itself, so nothing but a real status read can write that column.
    """
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the state the printer reports about itself")
    check(
        one(
            "SELECT data_type FROM information_schema.columns WHERE table_name = 'printers' "
            "AND column_name = 'last_condition'"
        )
        == "character varying"
        and one(
            "SELECT is_nullable FROM information_schema.columns WHERE table_name = 'printers' "
            "AND column_name = 'last_condition'"
        )
        == "YES",
        "printers.last_condition is the locked column the site expects, not the TEXT it "
        "was typed as -- and it stays nullable, because «ще не читали» is a real state",
    )
    check(
        one("SELECT last_condition FROM printers WHERE code = 'm3_zbirka'") is None
        and one("SELECT last_condition_at FROM printers WHERE code = 'm3_zbirka'") is None,
        "«paused» -- a Zebra word left over from the batch the owner withdrew -- was "
        "cleared with the time beside it, and the deploy went on",
    )
    check(
        "m3_zbirka" in log and "paused" in log,
        "and the log names the printer and the word it could not read, so nobody has to "
        "guess what was there",
    )
    check(
        one("SELECT last_condition FROM printers WHERE code = 'm3_zvarka'") is None
        and one("SELECT last_condition_at FROM printers WHERE code = 'm3_payka'") is None,
        "a state with no time and a time with no state are both cleared: half of that "
        "fact is a claim about now that nobody can check",
    )
    check(
        one("SELECT last_condition FROM printers WHERE code = 'm3_vilnyi'") == "ready"
        and one("SELECT last_condition_at FROM printers WHERE code = 'm3_vilnyi'") is not None,
        "and the one honest pair is left exactly as it was",
    )
    check(
        refused(conn, "UPDATE printers SET last_condition = 'paused' WHERE code = 'm3_vilnyi'"),
        "from now on the database refuses a state nobody can read",
    )
    check(
        refused(
            conn,
            "UPDATE printers SET last_condition = 'ready', last_condition_at = NULL "
            "WHERE code = 'm3_vilnyi'",
        )
        and refused(
            conn,
            "UPDATE printers SET last_condition = NULL, "
            "last_condition_at = '2026-09-19 08:00+03' WHERE code = 'm3_vilnyi'",
        ),
        "and it refuses half a fact in both directions",
    )
    check(
        one("SELECT source FROM label_runs WHERE id = 9761") == "panel"
        and one("SELECT source FROM label_runs WHERE id = 9762") == "phone",
        "a run whose source nobody can read is read as «panel» -- the word that claims "
        "the least -- and the run beside it is untouched",
    )
    check(
        not refused(
            conn,
            "INSERT INTO label_runs (id, printer_code, label_kind, requested, source) "
            "VALUES (9760, 'people', 'people', 1, 'tablet')",
        )
        and refused(
            conn,
            "INSERT INTO label_runs (id, printer_code, label_kind, requested, source) "
            "VALUES (9759, 'people', 'people', 1, 'kiosk')",
        ),
        "the run log now takes the foreman's wall tablet as a source of its own, and "
        "still refuses a word that is not one of the four",
    )
    conn.execute("DELETE FROM label_runs WHERE id = 9760")


def verify_printer_condition_downgrade(conn: psycopg.Connection) -> None:
    """f2c6a4e8b1d3 taken back down, and what a tablet run becomes on the way.

    Read twice: once at BEFORE_PRINTER_CONDITION, where `label_runs` is still
    standing and the source repair can be seen, and once at the bottom of the
    chain, where the table is long gone and only the two columns can be.
    """
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the printer state taken back down")
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'printers' "
            "AND column_name IN ('last_condition', 'last_condition_at')"
        )
        == 0,
        "both columns are gone below d4f8b2c6e910, and every printer starts again at "
        "«ще не читали» -- the first poll fills it within twenty seconds",
    )
    if not one("SELECT to_regclass('public.label_runs') IS NOT NULL"):
        return
    check(
        one("SELECT count(*) FROM label_runs WHERE source = 'tablet'") == 0
        and one("SELECT source FROM label_runs WHERE id = 9763") == "station",
        "the run printed from the wall tablet is read as «station» rather than stopping "
        "the rollback: the distinction is what a rollback costs, and it is said in the log",
    )
    check(
        refused(
            conn,
            "INSERT INTO label_runs (id, printer_code, label_kind, requested, source) "
            "VALUES (9758, 'people', 'people', 1, 'tablet')",
        ),
        "and the old CHECK is back on, refusing the word it does not know",
    )


def verify_table_access(conn: psycopg.Connection, log: str) -> None:
    """What b5d9a2c7e134 made of a restriction somebody typed by hand.

    The promises: the column comes out open and nullable however it was typed,
    because NULL is the only spelling of «будь-хто» and a default of `{}` is a
    second one; a list somebody wrote is kept exactly as written, code or label,
    because the schema does not judge a post code and the panel does; the
    release reasons gain «retired» and lose nothing; and a word nobody can read
    is repaired to the reason that claims the least, out loud, with the number
    of the binding beside it.
    """
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n who may sit at which table")
    check(
        one(
            "SELECT is_nullable FROM information_schema.columns WHERE table_name = 'workplaces' "
            "AND column_name = 'allowed_posts'"
        )
        == "YES"
        and one(
            "SELECT column_default FROM information_schema.columns WHERE table_name = 'workplaces' "
            "AND column_name = 'allowed_posts'"
        )
        is None,
        "workplaces.allowed_posts lost the NOT NULL and the default it was typed with: a "
        "table says nothing about who may sit at it until somebody narrows it",
    )
    check(
        one("SELECT count(*) FROM workplaces WHERE cardinality(allowed_posts) = 0") == 0
        and one("SELECT allowed_posts FROM workplaces WHERE id = 9756") is None,
        "every empty list is read as «будь-хто» and stored as NULL -- two spellings of "
        "«anyone» is one too many for a column three screens read",
    )
    check(
        "порожніх списків прочитано як «будь-хто»" in log,
        "and the log says how many benches that was, so nobody reads the deploy as having "
        "opened a table somebody had narrowed",
    )
    check(
        one("SELECT allowed_posts FROM workplaces WHERE id = 9757") == ["welder", "solderer"],
        "a restriction written before the release shipped is kept exactly as written",
    )
    check(
        one("SELECT allowed_posts FROM workplaces WHERE id = 9821") == ["Зварник"],
        "including one written as a post's Ukrainian label rather than its code: the schema "
        "does not judge a code, the panel does, and «only welders work here» stays true of "
        "that bench until a person says otherwise",
    )
    check(
        "m3_zvarka_1" in log and "m3_payka_1" in log,
        "both narrowed tables are named in the log, because the column is the only place "
        "that list lives",
    )
    check(
        one("SELECT release_reason FROM workplace_bindings WHERE id = 9822") == "retired"
        and one("SELECT release_reason FROM workplace_bindings WHERE id = 9824") == "left",
        "the release typed in while the CHECK was off comes through as it was written, and "
        "the ordinary one beside it is untouched",
    )
    check(
        one("SELECT release_reason FROM workplace_bindings WHERE id = 9823") == "left",
        "a reason nobody can read is repaired to «left» -- the word that claims the least: "
        "he stood up, and nothing is asserted about why",
    )
    check(
        "9823" in log and "вимкнено" in log,
        "and the log names the binding and the word it could not read",
    )
    check(
        not refused(
            conn,
            "INSERT INTO workplace_bindings "
            "(id, workplace_id, worker_id, bound_at, released_at, release_reason) VALUES "
            "(9826, 9757, 9820, '2026-09-19 06:30+03', '2026-09-19 16:00+03', 'retired')",
        )
        and refused(
            conn,
            "INSERT INTO workplace_bindings "
            "(id, workplace_id, worker_id, bound_at, released_at, release_reason) VALUES "
            "(9827, 9757, 9820, '2026-09-19 06:30+03', '2026-09-19 16:00+03', 'вимкнено')",
        ),
        "from now on a table switched off under somebody releases him with a reason of its "
        "own, and the database still refuses a word that is not one of the five",
    )
    conn.execute("DELETE FROM workplace_bindings WHERE id = 9826")


def verify_table_access_downgrade(conn: psycopg.Connection) -> None:
    """b5d9a2c7e134 taken back down, and what a retirement becomes on the way.

    Read twice: once at BEFORE_TABLE_ACCESS, where both tables are still
    standing and both repairs can be seen, and once at the bottom of the chain,
    where the shop floor itself is gone and there is nothing left to read.
    """
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n who may sit where, taken back down")
    check(
        one("SELECT to_regclass('public.workplaces') IS NULL")
        or one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'workplaces' "
            "AND column_name = 'allowed_posts'"
        )
        == 0,
        "the restriction column is gone below f2c6a4e8b1d3 and every table is open again -- "
        "whoever narrowed a bench narrows it a second time, from the deploy log that named it",
    )
    if not one("SELECT to_regclass('public.workplace_bindings') IS NOT NULL"):
        return
    check(
        one("SELECT count(*) FROM workplace_bindings WHERE release_reason = 'retired'") == 0
        and one("SELECT release_reason FROM workplace_bindings WHERE id = 9825") == "left",
        "a release written because the table was switched off is read as «left» rather than "
        "stopping the rollback: the distinction is what a rollback costs, and it is said in "
        "the log",
    )
    check(
        refused(
            conn,
            "INSERT INTO workplace_bindings "
            "(id, workplace_id, worker_id, bound_at, released_at, release_reason) VALUES "
            "(9828, 9757, 9820, '2026-09-19 06:30+03', '2026-09-19 17:00+03', 'retired')",
        ),
        "and the old CHECK is back on, refusing the word it does not know",
    )


def verify_printed_blank(conn: psycopg.Connection, log: str) -> None:
    """What e4c9a7b2f150 made of a bench that printed ahead of itself.

    Several of the planted shapes end on the same row -- «надруковано», both
    discard columns empty -- because the repairs run in order and each one hands
    its rows to the next. The counts in the deploy log are the only place the
    difference between them survives, so they are read here beside the table.
    """
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n a printed label is a blank until somebody scans it")
    check(
        one("SELECT current_stage FROM battery_units WHERE id = 9831") == "printed"
        and one("SELECT current_stage FROM battery_units WHERE id = 9832") == "printed"
        and one("SELECT current_stage FROM battery_units WHERE id = 9833") == "printed",
        "three labels nobody ever scanned stop calling themselves packs -- including the one "
        "minted at a table nobody held, which no screen can split by person",
    )
    check(
        "Етикеток без жодного сканування переведено" in log,
        "and the deploy log says how many: that number is the size of the lie the board was "
        "telling before this release",
    )
    check(
        one("SELECT current_stage FROM battery_units WHERE id = 9834") == "assembled"
        and one("SELECT current_stage FROM battery_units WHERE id = 9835") == "assembled",
        "a unit with a scan of any kind on it stays a pack: one scan is proof a person held "
        "the thing, whatever the scan was for",
    )
    check(
        "Пакетів зі скануваннями залишено" in log,
        "and that count is printed beside the other, so a deploy that folds the whole floor "
        "is read in one line rather than discovered on the board",
    )
    check(
        one("SELECT count(*) FROM stage_events WHERE unit_id = 9835 AND stage = 'assembled'")
        == 1
        and one("SELECT id FROM stage_events WHERE unit_id = 9835 AND stage = 'assembled'")
        == 9841,
        "two assembly scans typed onto one pass become one, and it is the earliest that "
        "survives -- the one a refusal sentence would have quoted",
    )
    check(
        "Дублікатів сканувань збирання вилучено" in log,
        "the one DELETE this repository allows itself on an append-only table says out loud "
        "how many rows it took",
    )
    check(
        one("SELECT current_stage FROM battery_units WHERE id = 9836") == "printed"
        and one("SELECT discarded_at FROM battery_units WHERE id = 9836") is None
        and one("SELECT discarded_by_name FROM battery_units WHERE id = 9836") is None,
        "half a discard is not a discard: a date with nobody's name behind it is cleared, and "
        "the label goes back to being a label",
    )
    check(
        "Неповних записів про викидання очищено" in log
        and "Викинутих етикеток без дати повернуто" in log,
        "and both halves of that repair are named, because they are two different mistakes a "
        "hand can make and each is counted on its own",
    )
    check(
        one("SELECT current_stage FROM battery_units WHERE id = 9837") == "discarded"
        and one("SELECT discarded_by_name FROM battery_units WHERE id = 9837")
        == "Бригадир Вручну",
        "a discard written in full is kept in full -- the date and the name are the whole "
        "record that the paper was thrown away, and «Повернути» reads them back",
    )
    check(
        one("SELECT current_stage FROM battery_units WHERE id = 9839") == "printed"
        and one("SELECT discarded_at FROM battery_units WHERE id = 9839") is None
        and "Дат викидання знято з невикинутих етикеток" in log,
        "a discard stamp left on a label nobody binned is taken off it and counted: a date "
        "that explains nothing is worse on a card than no date at all",
    )
    check(
        one("SELECT current_stage FROM battery_units WHERE id = 9838") == "printed"
        and "Невідомих етапів виробу виправлено" in log,
        "a stage nobody can read is folded back to a pack, and then read as a blank like the "
        "rest of them",
    )
    check(
        (one(
            "SELECT column_default FROM information_schema.columns "
            "WHERE table_name = 'battery_units' AND column_name = 'current_stage'"
        ) or "").startswith("'printed'"),
        "and the column itself now says so: a row inserted without a stage is a printed label, "
        "not a pack -- the place the old lie was born",
    )
    check(
        one(
            "SELECT column_default FROM information_schema.columns "
            "WHERE table_name = 'battery_units' AND column_name = 'discarded_by_name'"
        )
        is None,
        "the discard columns carry no default of their own: a name is written by the person who "
        "throws the label away, never by the schema",
    )
    check(
        one("SELECT unprinted::text FROM label_runs WHERE id = 9843")
        == '[\"9000000036\"]',
        "a run that still owes a label owes the same one afterwards -- the repair reads the "
        "serials, and folding a stage may not quietly finish a run",
    )
    check(
        refused(conn, "UPDATE battery_units SET current_stage = 'вигадане' WHERE id = 9831"),
        "after the repair the table refuses the shape it was just cleaned of: a stage outside "
        "the eight cannot be written again",
    )
    check(
        refused(
            conn,
            "INSERT INTO stage_events (unit_id, stage, pass_no, source, scanned_at) VALUES "
            "(9835, 'assembled', 1, 'station', '2026-09-17 10:00+03')",
        ),
        "and a second assembly scan on one pass is refused by the index, not by the service -- "
        "the backstop under «цей номер уже відсканований»",
    )
    check(
        refused(conn, "UPDATE battery_units SET current_stage = 'discarded' WHERE id = 9831"),
        "«викинуто» without a date is refused outright: the sentence the station reads to a "
        "person names the day and the name, so neither may be missing",
    )
    check(
        refused(
            conn,
            "INSERT INTO erased_labels (serial, battery_id, battery_name, printed_at, "
            "discarded_at, discarded_by_name, erased_at, erased_by_name) VALUES "
            "('900000014', 9790, 'PRO-ПЕРЕД-СКАНАМИ', '2026-09-10 08:00+03', "
            "'2026-09-11 17:00+03', 'Бригадир Вручну', '2026-09-19 09:00+03', 'Директор Вручну')",
        ),
        "a tombstone keeps the ten-digit rule the live table keeps -- a nine-digit number in the "
        "erased list would answer a scan that no label could have carried",
    )
    check(
        refused(
            conn,
            "INSERT INTO erased_labels (serial, battery_id, battery_name, printed_at, "
            "discarded_at, discarded_by_name, erased_at, erased_by_name) VALUES "
            "('9000000150', 9790, 'PRO-ПЕРЕД-СКАНАМИ', '2026-09-10 08:00+03', "
            "'2026-09-11 17:00+03', 'Бригадир Вручну', '2026-09-10 07:00+03', 'Директор Вручну')",
        ),
        "and its three dates go in order: printed, thrown away, erased -- a row that says a "
        "label was erased before it was binned explains nothing to anybody",
    )
    check(
        not refused(
            conn,
            "INSERT INTO erased_labels (serial, battery_id, battery_name, printed_at, "
            "discarded_at, discarded_by_name, erased_at, erased_by_name, reprints) VALUES "
            "('9000000143', 9790, 'PRO-ПЕРЕД-СКАНАМИ', '2026-09-10 08:00+03', "
            "'2026-09-11 17:00+03', 'Бригадир Вручну', '2026-09-19 09:00+03', "
            "'Директор Вручну', 2)",
        ),
        "a well-formed tombstone is accepted: the number, the article, the three dates, the two "
        "names and how many times the label was reprinted before it went",
    )
    check(
        "Таблицю стертих етикеток створено порожньою" in log,
        "and the table arrived empty -- nothing was erased by the deploy itself",
    )
    check(
        one("SELECT count(*) FROM role_permissions WHERE permission_code = 'erase_labels'") == 3
        and one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'erase_labels' "
            "AND role_code IN ('super_admin', 'programmer', 'shift_lead')"
        )
        == 3,
        "«Стирає етикетки назавжди» sits on «Директор» and «Програміст» and, read at head, on "
        "«Керівник зміни» -- and on nothing else: the one irreversible button on the "
        "printed-labels card is a key of rank 5 and up since d4a8f2c6e917 (Batch Х, "
        "07.10.2026) gave the shift lead every right the director holds",
    )


def verify_printed_blank_downgrade(conn: psycopg.Connection) -> None:
    """Read twice: once at BEFORE_PRINTED_BLANK, where the shop floor still stands, and
    once at the bottom of the chain, where battery_units itself is gone. The checks that
    can be read without the floor come first; the rest return quietly."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one("SELECT to_regclass('public.erased_labels') IS NULL"),
        "the list of erased labels goes with the release that made it -- a rollback that left "
        "it standing would keep refusing serials nothing else remembers",
    )
    check(
        not one("SELECT to_regclass('public.role_permissions') IS NOT NULL")
        or one("SELECT count(*) FROM role_permissions WHERE permission_code = 'erase_labels'")
        == 0,
        "and the right to erase goes with it, off every bundle: a button nobody can reach may "
        "not stay ticked in «Системні ролі»",
    )
    if not one("SELECT to_regclass('public.battery_units') IS NOT NULL"):
        return

    check(
        one("SELECT current_stage FROM battery_units WHERE id = 9831") == "assembled"
        and one("SELECT current_stage FROM battery_units WHERE id = 9837") == "assembled",
        "coming back down, both «надруковано» and «викинуто» fold into «зібрано» -- the older "
        "release knows six stages and every row has to be one of them",
    )
    check(
        one("SELECT count(*) FROM stage_events WHERE stage = 'assembled'") == 0,
        "the assembly scans are gone with the stage that meant them: that is the loss the "
        "downgrade refuses to take without ALLOW_LOSSY_DOWNGRADE, and it is why a rollback "
        "starts with pg_dump",
    )
    check(
        one("SELECT count(*) FROM stage_events WHERE unit_id = 9834 AND stage = 'welded'") == 1,
        "and nothing else is touched: the welding scan of a real pack survives a rollback of "
        "the release that never claimed it",
    )
    check(
        refused(conn, "UPDATE battery_units SET current_stage = 'printed' WHERE id = 9831"),
        "the narrowed CHECK is back on the table, not merely dropped -- a row written by the "
        "newer code after a rollback is refused loudly instead of read as a pack",
    )


def verify_posts_and_sections(conn: psycopg.Connection, log: str) -> None:
    """What a7d2e9c4b163 made of a dictionary somebody had started sorting by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    lead_base = one("SELECT default_role_code FROM specializations WHERE code = 'group_leader'")
    senior_base = one("SELECT default_role_code FROM specializations WHERE code = 'senior_welder'")

    print("\n who assigns a post, what a bundle opens, and which group a post is in")
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'assign_trade_posts' "
            "AND role_code = 'senior'"
        )
        == 0
        and one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'assign_trade_posts' "
            "AND role_code IN ('shift_lead', 'super_admin', 'programmer')"
        )
        == 3
        and "«assign_trade_posts»: 3" in log,
        "the three bundles above «Старший» may assign a post, and the seed reached «Старший» "
        "too (the third of its three bundles) -- a right that reached the senior alone would "
        "appear for him before it appeared for anyone he asks. At head the senior holds it no "
        "more: d4a8f2c6e917 takes it off the senior bundles on the owner's word of 07.10.2026 "
        "(a senior marks and prints for his trade and changes no post)",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'assign_trade_posts' "
            f"AND role_code = '{senior_base}'"
        )
        == 0,
        "and the seed reached the senior welder's OWN bundle, not only the builtin one -- since "
        "«Д1» a live senior wears his post's clone -- which is exactly where d4a8f2c6e917 takes "
        "it back off: the senior post bases are named by post, like this seed named them",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'manage_printers' "
            f"AND role_code = '{lead_base}'"
        )
        == 1
        and one(
            "SELECT count(*) FROM role_permissions rp WHERE rp.permission_code = 'manage_system' "
            "AND NOT EXISTS (SELECT 1 FROM role_permissions m WHERE m.role_code = rp.role_code "
            "AND m.permission_code = 'manage_printers')"
        )
        == 0,
        "«Принтери» left MANAGE_SYSTEM and nobody lost the screen on the way: every bundle that "
        "held the old right holds the new one, and the group leader was given it besides",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'view_action_logs' "
            f"AND role_code = '{lead_base}'"
        )
        == 1
        and one(
            "SELECT count(*) FROM role_permissions rp WHERE rp.permission_code = 'manage_system' "
            "AND NOT EXISTS (SELECT 1 FROM role_permissions m WHERE m.role_code = rp.role_code "
            "AND m.permission_code = 'view_action_logs')"
        )
        == 0
        and one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'view_action_logs' "
            "AND role_code IN ('sub_admin', 'hr', 'senior', 'worker')"
        )
        == 0,
        "«Журнал» left MANAGE_SYSTEM for a right of its own and nobody lost it: every former "
        "holder and the group leader read it, and no bundle that only reads the calendar does "
        "(audit L-1 -- the journal never opens on VIEW_ALL_LOGS)",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions "
            f"WHERE role_code = '{lead_base}' "
            "AND permission_code IN ('download_excel', 'view_warehouse')"
        )
        == 0
        and one(
            "SELECT count(*) FROM role_permissions "
            f"WHERE role_code = '{lead_base}' AND permission_code = 'view_all_logs'"
        )
        == 1,
        "the day export and the warehouse are off the group leader's post, and only those two: "
        "a section list can narrow what she opens, so a right she should not have had to be "
        "taken from the bundle itself",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'manage_posts' "
            f"AND role_code IN ('{lead_base}', 'shift_lead')"
        )
        == 2
        and "Набір посади «Груп лідер» отримав «manage_posts»: 1" in log,
        "the dictionary opens for the two bundles «Р-16» made askers and deciders (amended "
        "25.09.2026): the group leader adds and edits the posts below her, and «Керівник "
        "зміни» answers the requests -- a decision nobody can reach the screen of is no decision",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = "
            "'post_deletion_requests' AND column_name = 'decision_note'"
        )
        == 1,
        "and a request keeps the decider's line: «відхилено» without the why is an answer the "
        "asker cannot act on",
    )
    check(
        one(f"SELECT control_panel_sections FROM roles WHERE code = '{lead_base}'")
        == ["main", "printers", "audit"],
        "her bundle names the three sections the owner named, in his order",
    )
    check(
        one("SELECT control_panel_sections FROM roles WHERE code = 'senior'")
        == ["main", "audit", "production"],
        "a list somebody had already typed by hand is left exactly as typed -- the file seeds "
        "one bundle, it does not rewrite the panel for the rest; c9e4a7d2f158 («КЯ-4») later "
        "appends «production» and nothing else, the one section the senior corrects in",
    )
    check(
        one("SELECT count(*) FROM roles WHERE cardinality(control_panel_sections) = 0") == 0
        and "Порожніх переліків розділів очищено" in log,
        "and an empty list is emptied to NULL: «жодного розділу» is not something a director "
        "can mean from the screen, while NULL is today's rule -- every section the rights allow",
    )
    check(
        one("SELECT group_code IS NULL FROM specializations WHERE code = 'packer'")
        and "Невідомих груп посад очищено" in log,
        "a group nobody in this release has heard of is cleared rather than kept: the trainee "
        "picker would offer it and the post inside it would be unreachable",
    )
    check(
        one("SELECT group_code FROM specializations WHERE code = 'welder'") == "welder"
        and one("SELECT group_code FROM specializations WHERE code = 'senior_welder'") == "welder",
        "the two trades are filled in from the map the code already had -- print_roles.py knows "
        "who welds, so no migration had to be told",
    )
    check(
        one("SELECT count(*) FROM specializations WHERE is_group_default AND group_code IS NULL")
        == 0
        and "Посад за замовчуванням поза групою скасовано" in log,
        "a default post standing outside every group is cancelled: it answers a question the "
        "picker never asks",
    )
    check(
        one("SELECT count(*) FROM specializations WHERE is_group_default AND group_code = 'welder'")
        == 1
        and "Других посад за замовчуванням у групі скасовано" in log,
        "and a group left with two defaults keeps one -- the first by the director's own order, "
        "so the choice is the dictionary's and not the row id's",
    )
    check(
        "Посад без групи" in log,
        "the posts nobody could name a group for are counted out loud instead of guessed at: "
        "«Пакувальник» belongs to a group the head of HR decides, not a migration at half past "
        "six",
    )
    check(
        refused(
            conn,
            "INSERT INTO specializations (code, label_uk, default_role_code, group_code) "
            "VALUES ('grp_test', 'Тест групи', 'worker', 'kuznia')",
        ),
        "a sixth group is refused by the schema: a group is read by the picker and by the "
        "roster order, and both would have to learn it in the same deploy",
    )
    check(
        refused(
            conn,
            "INSERT INTO specializations (code, label_uk, default_role_code, is_group_default) "
            "VALUES ('def_test', 'Тест замовчування', 'worker', true)",
        ),
        "and a default post with no group is refused outright, not repaired later",
    )
    check(
        refused(
            conn,
            "INSERT INTO specializations "
            "(code, label_uk, default_role_code, group_code, is_group_default) "
            "VALUES ('second_default', 'Другий за замовчуванням', 'worker', 'welder', true)",
        ),
        "a second default inside one group is refused by the index, not by the service -- the "
        "picker reads this column with nothing to fall back on",
    )
    check(
        one("SELECT count(*) FROM post_deletion_requests") == 0
        and "Таблицю запитів на видалення посад створено порожньою" in log,
        "the requests table arrived empty: nothing was asked for by the deploy itself",
    )
    check(
        not refused(
            conn,
            "INSERT INTO post_deletion_requests (spec_code, spec_label, requested_by_name) "
            "VALUES ('packer', 'Пакувальник', 'Бригадир Вручну')",
        )
        and refused(
            conn,
            "INSERT INTO post_deletion_requests (spec_code, spec_label, requested_by_name) "
            "VALUES ('packer', 'Пакувальник', 'Груп Лідер Вручну')",
        ),
        "one open request per post: the second foreman asking the same thing is told it is "
        "already asked, instead of adding a second line for one decision",
    )
    check(
        refused(
            conn,
            "INSERT INTO post_deletion_requests (spec_code, spec_label, requested_by_name, "
            "status) VALUES ('storekeeper', 'Комірник', 'Бригадир Вручну', 'розглядається')",
        ),
        "and a state outside the three is refused -- a request nobody can answer would sit in "
        "the panel forever",
    )


def verify_posts_and_sections_downgrade(conn: psycopg.Connection) -> None:
    """Read twice: at BEFORE_POSTS_AND_SECTIONS, and again at the bottom of the chain,
    where `specializations` itself may be gone."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one("SELECT to_regclass('public.post_deletion_requests') IS NULL"),
        "the requests table goes with the release that could answer them -- an open request "
        "left standing would name a button that no longer exists",
    )
    if not one("SELECT to_regclass('public.specializations') IS NOT NULL"):
        return

    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = "
            "'specializations' AND column_name IN ('group_code', 'is_group_default')"
        )
        == 0
        and one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'roles' "
            "AND column_name = 'control_panel_sections'"
        )
        == 0,
        "the three columns are dropped, and the values a person typed into them go with them -- "
        "which is why the downgrade prints every one of them first",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code IN "
            "('assign_trade_posts', 'manage_printers', 'view_action_logs')"
        )
        == 0,
        "all three rights come off every bundle: a tick in «Системні ролі» that opens nothing is a "
        "lie told to the person reading the matrix",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions rp JOIN specializations s "
            "ON s.default_role_code = rp.role_code WHERE s.code = 'group_leader' "
            "AND rp.permission_code IN ('download_excel', 'view_warehouse')"
        )
        == 0,
        "and the two rights the group leader lost do NOT come back: taking them was a decision "
        "about her post, not a schema change, and «Права посади» is where a person undoes it",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions rp WHERE rp.permission_code = 'manage_posts' "
            "AND (rp.role_code = 'shift_lead' OR rp.role_code IN (SELECT s.default_role_code "
            "FROM specializations s WHERE s.code = 'group_leader'))"
        )
        == 0,
        "`manage_posts` comes off the two bundles this file gave it to, and only those -- the "
        "right itself is older than the file and stays with everybody who held it before",
    )


def verify_floor_extras(conn: psycopg.Connection, log: str) -> None:
    """What c3f8b1d6e295 made of five columns somebody had started by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n who seated whom, the idle threshold, a sticker size, a read-stamp, a file's state")
    check(
        one("SELECT bound_by_id FROM workplace_bindings WHERE id = 9851") == 9797
        and one("SELECT bound_by_id IS NULL FROM workplace_bindings WHERE id = 9852")
        and "Посилань «хто посадив» на неіснуючих людей очищено: 1" in log,
        "a seating that names a real person keeps that person, and one that names an id "
        "nobody holds is emptied before the key -- the key would otherwise refuse the deploy",
    )
    check(
        refused(conn, "UPDATE workplace_bindings SET bound_by_id = 99999 WHERE id = 9851"),
        "and from here on the key refuses a seating by somebody who does not exist",
    )
    conn.execute(
        "INSERT INTO workers (id, full_name, unique_code, system_role) VALUES "
        "(9853, 'Посадив І Звільнився', 'O853', 'worker')"
    )
    conn.execute("UPDATE workplace_bindings SET bound_by_id = 9853 WHERE id = 9852")
    conn.execute("DELETE FROM workers WHERE id = 9853")
    check(
        one("SELECT bound_by_id IS NULL FROM workplace_bindings WHERE id = 9852")
        and one("SELECT count(*) FROM workplace_bindings WHERE id = 9852") == 1,
        "a card deleted takes its name off the seatings it made and leaves the seating: "
        "who sat at the table is the credit, who put her there is only its footnote",
    )
    check(
        one("SELECT idle_after_minutes FROM production_settings WHERE id = 1") == 30
        and "Поріг простою: задано 120 хв — 0, підтягнуто до меж — 1" in log,
        "a threshold of ten minutes is pulled up to the floor, not reset to two hours: "
        "whoever typed 10 meant «soon», and 30 keeps that",
    )
    check(
        refused(conn, "UPDATE production_settings SET idle_after_minutes = 481 WHERE id = 1")
        and refused(conn, "UPDATE production_settings SET idle_after_minutes = NULL WHERE id = 1"),
        "above eight hours is refused, and so is no threshold at all -- the job reads it on "
        "every tick and has nothing to fall back on",
    )
    check(
        one("SELECT preferred_label_kind IS NULL FROM battery_configs WHERE id = 9790")
        and "Невідомих розмірів наклейки знято (стало «не задано»): 1" in log,
        "a sticker size nobody has heard of becomes «Авто», which is what the card would have "
        "said had nobody touched it",
    )
    check(
        one(
            "SELECT column_default IS NULL FROM information_schema.columns WHERE "
            "table_name = 'battery_configs' AND column_name = 'preferred_label_kind'"
        ),
        "and the default somebody gave the column is gone: a card created tomorrow has made "
        "no choice, and a default of «Велика» would make one on its behalf",
    )
    check(
        refused(conn, "UPDATE battery_configs SET preferred_label_kind = 'box' WHERE id = 9790"),
        "a third kind is refused: the «Батареї» tab offers two stickers, and the box label is "
        "not one of them",
    )
    check(
        one("SELECT seen_changes_at IS NOT NULL FROM worker_ui_settings WHERE worker_id = 9820")
        and "Людей, що вже прочитали «Нововведення»: " in log,
        "a read-stamp already there is kept, and the count of them is said out loud",
    )
    check(
        one(
            "SELECT status FROM catalog_media WHERE battery_id = 9790 AND kind = 'photo'"
        )
        == "confirmed"
        and one(
            "SELECT count(*) FROM catalog_media WHERE kind <> 'model3d' OR battery_id IS NULL "
            "OR battery_id <> 9790"
        )
        == one("SELECT count(*) FROM catalog_media WHERE status = 'confirmed'")
        and "Файлів каталогу позначено підтвердженими: " in log,
        "every file already stored reads «confirmed», an unreadable state included: the plant "
        "has been serving each of them, so that is the true state of each one",
    )
    check(
        one(
            "SELECT confirmed_at IS NULL AND confirmed_by_name IS NULL FROM catalog_media "
            "WHERE battery_id = 9790 AND kind = 'photo'"
        )
        and one(
            "SELECT status = 'failed' AND confirmed_at IS NULL AND confirmed_by_name IS NULL "
            "FROM catalog_media WHERE battery_id = 9790 AND kind = 'model3d'"
        )
        and "Неповних відміток підтвердження очищено: 2" in log,
        "half a stamp is cleared, and so is a stamp on a job that failed -- a failed job keeps "
        "its state, and nobody confirmed a refusal",
    )
    check(
        refused(
            conn,
            "UPDATE catalog_media SET status = 'готово' WHERE battery_id = 9790 "
            "AND kind = 'photo'",
        )
        and refused(
            conn,
            "UPDATE catalog_media SET confirmed_at = now() WHERE battery_id = 9790 "
            "AND kind = 'photo'",
        )
        and refused(
            conn,
            "UPDATE catalog_media SET confirmed_at = now(), confirmed_by_name = 'Директор' "
            "WHERE battery_id = 9790 AND kind = 'model3d'",
        ),
        "from here on the schema refuses an unknown state, half a stamp, and a stamp on a file "
        "that is not confirmed",
    )


def verify_floor_extras_downgrade(conn: psycopg.Connection, log: str | None = None) -> None:
    """Read twice: at BEFORE_FLOOR_EXTRAS, where the log is at hand, and again at the
    bottom of the chain, where two of the five tables are gone."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE "
            "(table_name = 'workplace_bindings' AND column_name = 'bound_by_id') "
            "OR (table_name = 'production_settings' AND column_name = 'idle_after_minutes') "
            "OR (table_name = 'battery_configs' AND column_name = 'preferred_label_kind') "
            "OR (table_name = 'worker_ui_settings' AND column_name = 'seen_changes_at') "
            "OR (table_name = 'catalog_media' AND column_name IN "
            "('status', 'confirmed_at', 'confirmed_by_name'))"
        )
        == 0,
        "all seven columns of c3f8b1d6e295 are gone below it",
    )
    if log is None:
        return
    check(
        "Посадок бригадиром, чий автор буде втрачено: " in log
        and "Поріг простою, який буде втрачено: 30 хв" in log
        and "Карток із вибраною наклейкою, вибір яких буде втрачено: " in log
        and "Відміток «Прочитано» у «Нововведеннях» буде втрачено: " in log
        and "Файлів каталогу, що ще не підтверджені (стануть видимими всім): 1" in log,
        "and every value a person set is printed before its column goes: a morning that goes "
        "backwards leaves the threshold, the sticker choices and the seatings in the log",
    )


SEED_ORDER = ["sick", "vacation", "personal", "truancy"]


def verify_merge_settings_seed(conn: psycopg.Connection) -> None:
    """d9a4c7e2f318 over a chain that never had the table: the owner's rule, once."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the rule a disputed day is settled by, seeded")
    check(
        one("SELECT count(*) FROM merge_settings") == 1
        and one("SELECT hours_rule FROM merge_settings WHERE id = 1") == "lowest"
        and one("SELECT absence_order FROM merge_settings WHERE id = 1") == SEED_ORDER,
        "a fresh chain gets one row: the lowest figure paid, and «Лікарняний, Відпустка, "
        "Відгул, Прогул» -- the rule the plant ran on the morning of the deploy",
    )
    check(
        one(
            "SELECT data_type || ':' || character_maximum_length || ':' || is_nullable "
            "FROM information_schema.columns "
            "WHERE table_name = 'day_exports' AND column_name = 'triggered_by_name'"
        )
        == "character varying:120:YES",
        "and every export gains a nullable VARCHAR(120) for whoever pressed the button "
        "(«Р-23»): NULL is the scheduler",
    )


def verify_merge_settings(conn: psycopg.Connection, log: str) -> None:
    """What d9a4c7e2f318 made of a merge table somebody had started by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the merge rule adopted from a hand-started table")
    check(
        one("SELECT count(*) FROM merge_settings") == 1
        and one("SELECT hours_rule FROM merge_settings WHERE id = 1") == "lowest"
        and one("SELECT absence_order FROM merge_settings WHERE id = 1") == SEED_ORDER
        and "Зайвих рядків правил злиття видалено: 1" in log
        and "Невідомих правил годин скинуто на «менше»: 1" in log
        and "Порядків відсутностей не з чотирьох причин скинуто на "
        "«Лікарняний, Відпустка, Відгул, Прогул»: 1" in log,
        "the second row goes, the hours rule typed in words becomes «lowest» and the order "
        "that named one reason twice becomes the owner's -- each said in the log",
    )
    check(
        one(
            "SELECT data_type || ':' || character_maximum_length FROM information_schema.columns "
            "WHERE table_name = 'day_exports' AND column_name = 'triggered_by_name'"
        )
        == "character varying:120"
        and one(
            f"SELECT char_length(triggered_by_name) FROM day_exports "
            f"WHERE work_date = {MERGE_AUTHOR_DAY}"
        )
        == 120
        and "Колонку day_exports.triggered_by_name було створено як text — приводимо до "
        "VARCHAR(120)" in log
        and "Вивантажень дня без імені того, хто їх запустив "
        "(автоматичні або давніші за цей файл): " in log,
        "the merge's author started by hand as TEXT becomes VARCHAR(120), keeping the first "
        "120 characters, and the nameless exports are counted out loud («Р-23»)",
    )
    check(
        one(
            "SELECT data_type || ':' || coalesce(udt_name, '') FROM information_schema.columns "
            "WHERE table_name = 'merge_settings' AND column_name = 'absence_order'"
        )
        == "ARRAY:_varchar"
        and one(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'merge_settings' AND column_name = 'hours_rule'"
        )
        == "NO",
        "and the hand-made TEXT columns are the canon's varchar, not null",
    )
    check(
        refused(conn, "UPDATE merge_settings SET hours_rule = 'most' WHERE id = 1")
        and refused(
            conn,
            "UPDATE merge_settings SET absence_order = ARRAY['sick', 'vacation', 'personal'] "
            "WHERE id = 1",
        )
        and refused(
            conn,
            "UPDATE merge_settings SET absence_order = "
            "ARRAY['sick', 'sick', 'vacation', 'personal'] WHERE id = 1",
        )
        and refused(conn, "INSERT INTO merge_settings (id) VALUES (2)"),
        "from here on the table refuses an hours rule nobody wrote, an order of three, an "
        "order that names a reason twice, and a second row",
    )
    check(
        not refused(
            conn,
            "UPDATE merge_settings SET hours_rule = 'highest', "
            "absence_order = ARRAY['truancy', 'personal', 'vacation', 'sick'] WHERE id = 1",
        ),
        "and accepts what the card writes: the other hours rule, the four reasons reordered",
    )


def verify_merge_settings_downgrade(conn: psycopg.Connection, log: str | None = None) -> None:
    """Read twice: at BEFORE_MERGE_SETTINGS with the log at hand, and at the bottom."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one("SELECT to_regclass('public.merge_settings') IS NULL"),
        "the merge table is gone below d9a4c7e2f318: one release back the rule is code again",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'day_exports' AND column_name = 'triggered_by_name'"
        )
        == 0,
        "and the merge's author leaves day_exports with it («Р-23»)",
    )
    if log is None:
        return
    check(
        "Правила злиття явки, які буде втрачено: години — більше, порядок відсутностей — "
        "Прогул, Відгул, Відпустка, Лікарняний" in log,
        "and the rule the director had changed is printed before the table goes",
    )
    check(
        "Імен тих, хто запускав зведення дня, буде втрачено: 1" in log,
        "and the one named export is counted before its name goes",
    )


def verify_canvas_documents_seed(conn: psycopg.Connection) -> None:
    """b8e4f1a6c357 over a chain that never had the table: one empty hall."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the hall plan, seeded")
    check(
        one("SELECT count(*) FROM canvas_documents") == 1
        and one("SELECT doc_key FROM canvas_documents") == "hall"
        and one("SELECT items = '[]'::jsonb FROM canvas_documents WHERE doc_key = 'hall'")
        and one("SELECT version FROM canvas_documents WHERE doc_key = 'hall'") == 1,
        "a fresh chain gets one drawing: the hall, empty, at version 1 -- no table moves",
    )


def verify_canvas_documents(conn: psycopg.Connection, log: str) -> None:
    """What b8e4f1a6c357 made of a drawings table somebody had started by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the hall plan adopted from a hand-started table")
    check(
        one("SELECT count(*) FROM canvas_documents") == 1
        and one("SELECT version FROM canvas_documents WHERE doc_key = 'hall'") == 4
        and one(
            "SELECT items = '[{\"id\": \"keep\"}]'::jsonb FROM canvas_documents "
            "WHERE doc_key = 'hall'"
        )
        and "Схем, які не є списком елементів, очищено: 2" in log
        and "Версій схем, нижчих за 1, виправлено: 2" in log
        and "Схем із недопустимим ключем видалено: 2" in log
        and "Повторів однієї схеми видалено (залишено новішу версію): 1" in log
        and "Схему залу вже було створено — елементів на ній залишено: 1" in log,
        "the drawing that was not a list is emptied, the zero and the NULL versions become 1, "
        "the Cyrillic key and the empty row go, and of the two halls the newer drawing stays "
        "whole -- each said in the log",
    )
    check(
        one(
            "SELECT data_type || ':' || character_maximum_length FROM information_schema.columns "
            "WHERE table_name = 'canvas_documents' AND column_name = 'updated_by_name'"
        )
        == "character varying:120"
        and one(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'canvas_documents' AND column_name = 'items'"
        )
        == "NO",
        "and the columns the hand-made table lacked or typed loosely are the canon's",
    )
    check(
        refused(conn, "INSERT INTO canvas_documents (doc_key) VALUES ('hall')")
        and refused(conn, "INSERT INTO canvas_documents (doc_key) VALUES ('Зала')")
        and refused(conn, "UPDATE canvas_documents SET items = '{}' WHERE doc_key = 'hall'")
        and refused(conn, "UPDATE canvas_documents SET version = 0 WHERE doc_key = 'hall'"),
        "from here on the table refuses a second hall, a key in Cyrillic, a drawing that is "
        "not a list and a version below one",
    )
    check(
        not refused(conn, "INSERT INTO canvas_documents (doc_key) VALUES ('personnel')"),
        "and accepts the next drawing И-6 will add under its own key",
    )
    conn.execute("DELETE FROM canvas_documents WHERE doc_key = 'personnel'")


def verify_canvas_documents_downgrade(conn: psycopg.Connection, log: str | None = None) -> None:
    """Read twice: at BEFORE_CANVAS_DOCUMENTS with the log at hand, and at the bottom."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one("SELECT to_regclass('public.canvas_documents') IS NULL"),
        "the drawings table is gone below b8e4f1a6c357: one release back the hall is a list",
    )
    if log is None:
        return
    check(
        "Буде втрачено схему залу, версію 5; елементів на ній: 2" in log,
        "and the drawing the owner had saved is counted before it goes",
    )


def verify_station_devices(conn: psycopg.Connection, log: str) -> None:
    """What c6e2a9d4f871 made of a PC link and a device table started by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    printer = "(SELECT id FROM printers WHERE code = '{}')".format

    print("\n the PC is the row, and a printer points at it")
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'print_agents' "
            "AND column_name = 'printer_id'"
        )
        == 0
        and one(
            "SELECT data_type FROM information_schema.columns WHERE table_name = 'printers' "
            "AND column_name = 'agent_id'"
        )
        == "integer",
        "the old link is gone from the PC and the new one on the printer is a number, not "
        "the TEXT it was typed as",
    )
    check(
        one(f"SELECT agent_id FROM printers WHERE id = {printer('c6_one')}") == 9901
        and one(f"SELECT agent_id FROM printers WHERE id = {printer('c6_two')}") == 9902
        and "Принтерів, прикріплених до свого ПК: 3" in log,
        "each printer points at the PC the old column named -- and where a hand-added value "
        "disagreed, the link that printed won",
    )
    check(
        one(f"SELECT agent_id IS NULL FROM printers WHERE id = {printer('c6_free')}")
        and "ПК принтера записано не числом — посилання знято: c6_free" in log
        and one(f"SELECT agent_id IS NULL FROM printers WHERE id = {printer('c6_lost')}")
        and "ПК, якого немає — посилання знято: c6_lost" in log
        and one(f"SELECT agent_id IS NULL FROM printers WHERE id = {printer('c6_usb')}")
        and "Принтер сервера не прикріплюють до ПК столу — посилання знято: c6_usb" in log,
        "a PC written as a word, a PC that is not there and a server printer hung on a PC "
        "each lose the link, and the log names every printer by code",
    )
    check(
        one("SELECT hostname FROM print_agents WHERE id = 9901") == "station-1"
        and one("SELECT label_uk FROM print_agents WHERE id = 9901") == ""
        and one("SELECT length(hostname) FROM print_agents WHERE id = 9902") == 80
        and one("SELECT hostname FROM print_agents WHERE id = 9903") == "srv-agent"
        and one(
            "SELECT is_nullable FROM information_schema.columns WHERE table_name = 'print_agents' "
            "AND column_name = 'hostname'"
        )
        == "NO",
        "the hostname moved out of the name people give the PC, a hand-typed one is cut to "
        "the canon's eighty, and the column is NOT NULL",
    )
    check(
        refused(conn, f"UPDATE printers SET agent_id = 9901 WHERE id = {printer('c6_usb')}")
        and refused(conn, f"UPDATE printers SET agent_id = 99999 WHERE id = {printer('c6_free')}")
        and refused(conn, "DELETE FROM print_agents WHERE id = 9901"),
        "from here on a server printer cannot hang on a PC, a PC that is not there is "
        "refused, and a PC with a printer on it cannot be deleted from under it",
    )
    check(
        not refused(conn, f"UPDATE printers SET agent_id = 9901 WHERE id = {printer('c6_free')}"),
        "and one PC may carry a second printer -- the reason the link turned round",
    )
    conn.execute(f"UPDATE printers SET agent_id = NULL WHERE id = {printer('c6_free')}")

    print("\n the devices of every PC, adopted")
    check(
        one("SELECT count(*) FROM station_devices WHERE id IN (9913, 9914, 9916)") == 0
        and "Пристроїв без свого ПК видалено: 1" in log
        and "Пристроїв без ключа впізнавання видалено: 1" in log
        and "Повторів одного пристрою видалено (залишено новіший): 1" in log,
        "a device on a PC that is not there, a device with no key and the older of one Godex "
        "written twice are gone, each counted",
    )
    check(
        one("SELECT kind FROM station_devices WHERE id = 9912") == "other"
        and one("SELECT present FROM station_devices WHERE id = 9912")
        and one("SELECT length(product) FROM station_devices WHERE id = 9912") == 80
        and "Пристроїв невідомого виду записано як «інший»: 1" in log,
        "a kind written in Ukrainian becomes «other» for a person to correct, a presence "
        "nobody wrote is read from the date, and the product is cut to eighty",
    )
    check(
        one("SELECT absent_since IS NULL FROM station_devices WHERE id = 9911")
        and one("SELECT absent_since IS NOT NULL FROM station_devices WHERE id = 9917")
        and "Станів присутності узгоджено з датою зникнення: 3" in log,
        "a present device loses its absent date, an absent one gets one from when it was "
        "last seen",
    )
    check(
        one(f"SELECT printer_id = {printer('c6_one')} FROM station_devices WHERE id = 9911")
        and one("SELECT printer_id IS NULL FROM station_devices WHERE id = 9915")
        and one("SELECT printer_id IS NULL FROM station_devices WHERE id = 9917")
        and "Посилань на картку принтера знято (не принтер або картки немає): 1" in log
        and "Одну картку принтера мали кілька пристроїв — залишено один: 1" in log,
        "a keyboard loses the printer card it was linked to, and of two Godex claiming one "
        "card the first keeps it",
    )
    check(
        one("SELECT count(*) FROM station_devices WHERE id IS NULL") == 0
        and one("SELECT count(*) FROM station_devices") == 5
        and one(
            "SELECT count(*) FROM pg_constraint WHERE conrelid = 'station_devices'::regclass "
            "AND contype = 'p'"
        )
        == 1,
        "the display typed with no id got one, and the table has a primary key",
    )
    check(
        refused(
            conn,
            "INSERT INTO station_devices (agent_id, kind, device_key, present) "
            "VALUES (9901, 'чудо', 'usb:x', TRUE)",
        )
        and refused(
            conn,
            "INSERT INTO station_devices (agent_id, kind, device_key, present) "
            "VALUES (9901, 'hid', 'usb:y', FALSE)",
        )
        and refused(
            conn,
            "INSERT INTO station_devices (agent_id, kind, device_key, present, printer_id) "
            f"VALUES (9901, 'hid', 'usb:z', TRUE, {printer('c6_two')})",
        )
        and refused(
            conn,
            "INSERT INTO station_devices (agent_id, kind, device_key, present) "
            "VALUES (9901, 'printer', 'usb:195f:0001:254607F6', TRUE)",
        )
        and refused(
            conn,
            "INSERT INTO station_devices (agent_id, kind, device_key, present, printer_id) "
            f"VALUES (9902, 'printer', 'usb:w', TRUE, {printer('c6_one')})",
        ),
        "from here on the table refuses a kind it does not know, an absent device with no "
        "date, a printer card on a keyboard, one device written twice on one PC and one card "
        "claimed by two devices",
    )
    conn.execute(
        "INSERT INTO station_devices (agent_id, kind, device_key, present) "
        "VALUES (9903, 'hid', 'usb:1-1.1:046d:c31c', TRUE)"
    )
    conn.execute("DELETE FROM print_agents WHERE id = 9903")
    check(
        one("SELECT count(*) FROM station_devices WHERE agent_id = 9903") == 0,
        "and forgetting a PC takes its devices with it",
    )

    print("\n the right to see all of it")
    check(
        one(
            "SELECT array_agg(role_code ORDER BY role_code)::text FROM role_permissions "
            "WHERE permission_code = 'manage_devices'"
        )
        == "{programmer,shift_lead,super_admin}"
        and "Вбудованих наборів, що отримали «manage_devices»: 1" in log,
        "«Директор» and «Програміст» got manage_devices from this seed and nobody else did; the "
        "director's hand-ticked row was left alone, so the seed added one bundle. Read at head "
        "«Керівник зміни» holds it too: d4a8f2c6e917 (Batch Х, 07.10.2026) gave him every right "
        "«Директор» holds",
    )


def verify_station_devices_downgrade(conn: psycopg.Connection, log: str | None = None) -> None:
    """Read twice: at BEFORE_STATION_DEVICES with the log at hand, and at the bottom."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the station devices taken back down")
    check(
        one("SELECT to_regclass('public.station_devices') IS NULL")
        and (
            one("SELECT to_regclass('public.printers') IS NULL")
            or one(
                "SELECT count(*) FROM information_schema.columns WHERE table_name = 'printers' "
                "AND column_name = 'agent_id'"
            )
            == 0
        ),
        "the device table and the printer's link to its PC are gone below c6e2a9d4f871",
    )
    if log is None:
        return
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'print_agents' "
            "AND column_name IN ('hostname', 'address', 'last_inventory_hash', "
            "'offline_notified_at')"
        )
        == 0
        and one(
            "SELECT is_nullable FROM information_schema.columns WHERE table_name = 'print_agents' "
            "AND column_name = 'printer_id'"
        )
        == "NO",
        "the PC's four columns are gone and the agent points at its printer again, NOT NULL",
    )
    check(
        one("SELECT printer_id = (SELECT id FROM printers WHERE code = 'c6_one') "
            "FROM print_agents WHERE id = 9901")
        and one("SELECT printer_id = (SELECT id FROM printers WHERE code = 'c6_two') "
                "FROM print_agents WHERE id = 9902")
        and "Принтерів, що втратять свій ПК (на ньому їх кілька): 1" in log,
        "every PC gets back the lowest of its printers, and the second one on station-1 is "
        "counted as the printer that loses its PC",
    )
    check(
        one("SELECT count(*) FROM print_agents WHERE id = 9904") == 0
        and "ПК без принтера видалено — їх додають знову після повернення: 1" in log,
        "a PC that carries no printer cannot live in the old table and is counted as it goes",
    )
    check(
        one("SELECT label_uk FROM print_agents WHERE id = 9901") == "station-1"
        and "Назв ПК, даних на сайті, буде втрачено: 1" in log
        and "Записів про пристрої ПК буде втрачено: 5" in log,
        "the name given on the site and the device rows are counted before they go, and the "
        "old name column holds the hostname again",
    )
    check(
        one("SELECT count(*) FROM role_permissions WHERE permission_code = 'manage_devices'")
        == 0,
        "and manage_devices leaves every bundle",
    )
    check(
        refused(
            conn,
            "INSERT INTO print_agents (printer_id, registered_by_name) "
            "SELECT id, 'Міграція' FROM printers WHERE code = 'c6_one'",
        ),
        "the old rule bites again: one agent per printer",
    )


def verify_orders(conn: psycopg.Connection, log: str) -> None:
    """What e5b8c2f7a931 made of an order stub typed in words and three tables started by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    spec_id = one("SELECT id FROM specializations WHERE code = 'order_manager'")
    bundle = one("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")

    print("\n the partner's flag, the key to his post, and the post")
    check(
        one(
            "SELECT data_type FROM information_schema.columns WHERE table_name = 'roles' "
            "AND column_name = 'is_external'"
        )
        == "boolean"
        and one("SELECT is_external FROM roles WHERE code = 'u_partner'")
        and one("SELECT is_external FROM roles WHERE code = 'worker'") is False
        and "Вбудований набір не буває зовнішнім — позначку знято: worker" in log
        and one("SELECT count(*) FROM roles WHERE is_external IS NULL") == 0,
        "the flag typed as text is yes for «так», the builtin «Працівник» loses it by name, "
        "and no bundle is left without an answer",
    )
    check(
        "Наборів прав, позначених як зовнішні, до посади «Менеджер замовлень»: 1" in log
        and refused(conn, "UPDATE roles SET is_external = true WHERE code = 'super_admin'"),
        "the one external bundle typed by hand is counted before the post, and from here on "
        "a builtin is refused the flag",
    )
    check(
        one(
            "SELECT array_agg(role_code ORDER BY role_code)::text FROM role_permissions "
            "WHERE permission_code = 'assign_external_posts'"
        )
        == "{programmer}"
        and "Вбудованих наборів, що отримали «assign_external_posts»: 1" in log,
        "«Програміст» alone holds the key to the partner's post -- the director does not",
    )
    check(
        one("SELECT is_retired FROM specializations WHERE code = 'order_manager'") is False
        and bundle == f"post_{spec_id}"
        and "Посаду «Менеджер замовлень» додано: 0, повернуто в ужиток: 1" in log,
        "the post typed in and retired by hand is back in use and wears a bundle of its own",
    )
    check(
        one(
            "SELECT rank = 0 AND is_management AND long_session AND is_post_base "
            "AND is_external AND NOT is_builtin "
            "AND control_panel_sections = ARRAY['orders']::varchar[] "
            f"FROM roles WHERE code = '{bundle}'"
        )
        and one(
            "SELECT array_agg(permission_code ORDER BY permission_code)::text "
            f"FROM role_permissions WHERE role_code = '{bundle}'"
        )
        == "{access_control_panel,manage_orders}"
        and f"Набір прав посади «Менеджер замовлень» ({bundle}): створено 1, прав додано: 2" in log,
        "its bundle is rank 0, management, password + Telegram, external, opens the one "
        "section «orders» and holds two rights and nothing else",
    )

    print("\n the order stub becomes the order")
    check(
        one("SELECT status FROM production_orders WHERE id = 9961") == "placed"
        and one("SELECT status FROM production_orders WHERE id = 9951") == "placed"
        and "Замовлень «active» записано як «placed»: 2" in log,
        "«active» is «placed» now -- the base seed's order and the plain one",
    )
    check(
        one("SELECT status FROM production_orders WHERE id = 9962") == "shipped"
        and one("SELECT status FROM production_orders WHERE id = 9963") == "cancelled"
        and "Стан замовлення словами переписано: відвантажено — 1, скасовано — 1" in log
        and one("SELECT status FROM production_orders WHERE id = 9964") == "placed"
        and one("SELECT status FROM production_orders WHERE id = 9965") == "placed"
        and "Невідомий стан замовлення записано як «placed»: в роботі, щось" in log,
        "«Done» and «canceled» are read as the words they mean, and a state nobody wrote "
        "code for is placed, every word named",
    )
    check(
        one("SELECT shipped_at IS NOT NULL FROM production_orders WHERE id = 9962")
        and one("SELECT cancelled_at IS NOT NULL FROM production_orders WHERE id = 9963")
        and "Відвантаженим і скасованим без дати поставлено дату розміщення: 2" in log
        and one("SELECT shipped_at IS NULL FROM production_orders WHERE id = 9961")
        and "Дат відвантаження чи скасування, що суперечили стану, знято: 1" in log,
        "a shipped or cancelled order without a date takes the placing date, and a shipping "
        "date on an order that never shipped is cleared",
    )
    check(
        one("SELECT length(customer) FROM production_orders WHERE id = 9961") == 120
        and one("SELECT stock_status FROM production_orders WHERE id = 9961") == "unknown"
        and "Невідома відповідь складу записана як «unknown»: 1" in log
        and one("SELECT placed_by_id IS NULL FROM production_orders WHERE id = 9961")
        and "Замовлень, що посилалися на людину, якої немає: 1" in log
        and one(
            "SELECT data_type FROM information_schema.columns WHERE table_name = "
            "'production_orders' AND column_name = 'shipped_at'"
        )
        == "timestamp with time zone",
        "the customer is cut to the canon's 120, a stock answer in words is «unknown», a "
        "placer who is not there is unlinked, and a date typed as text is a date",
    )
    check(
        one("SELECT order_number FROM production_orders WHERE id = 9962") == "ORD-09962"
        and one("SELECT order_number FROM production_orders WHERE id = 9963") == "ORD-09963"
        and one("SELECT order_number IS NULL FROM production_orders WHERE id = 9965")
        and "Замовленням без номера дано номер ORD-…: 2" in log
        and "Без номера залишено (номер ORD-… уже зайнятий іншим): 1" in log,
        "an order without a number gets ORD-{id}, and the one whose number another order "
        "already holds is left without one and counted",
    )
    check(
        refused(conn, "UPDATE production_orders SET status = 'done' WHERE id = 9961")
        and refused(conn, "UPDATE production_orders SET stock_status = 'many' WHERE id = 9961")
        and refused(conn, "UPDATE production_orders SET status = 'shipped' WHERE id = 9961")
        and refused(conn, "UPDATE production_orders SET cancelled_at = now() WHERE id = 9961")
        and refused(conn, "UPDATE production_orders SET placed_by_id = 999999 WHERE id = 9961"),
        "from here on an order refuses a state in words, a stock answer in words, a shipped "
        "state without its date, a cancel date on a live order and a placer who is not there",
    )

    print("\n the rows, the corrections and the files, adopted")
    check(
        one(
            "SELECT count(*) FROM production_order_items WHERE id IN (9972, 9974, 9975, 9976, 9977)"
        )
        == 0
        and "Позицій без свого замовлення видалено: 1" in log
        and "Позицій без картки виробу видалено: 2" in log
        and "Позицій без кількості видалено: 1" in log,
        "an item of an order that is not there, of a card that is not there and of nothing "
        "at all is gone, each counted",
    )
    check(
        one("SELECT quantity FROM production_order_items WHERE id = 9971") == 700
        and "Виріб двічі в одному замовленні — рядки злито, кількість додано: 1" in log
        and one("SELECT quantity FROM production_order_items WHERE id = 9973") == 100000
        and "Кількість понад 100000 зменшено до межі: 1" in log,
        "one article written twice in one order is one line with both quantities, and a "
        "quantity past the cap is the cap",
    )
    check(
        one("SELECT quantity FROM production_order_items WHERE id = 9978") == 40
        and "production_order_items: рядків без номера або з чужим номером перенумеровано: 1" in log
        and one("SELECT position FROM production_order_items WHERE id = 9973") == 0
        and one("SELECT position FROM production_order_items WHERE id = 9971") == 1
        and one("SELECT position FROM production_order_items WHERE id = 9978") == 0,
        "the row typed with no id got one, and the positions run from 0 in each order",
    )
    item = "INSERT INTO production_order_items (order_id, battery_id, quantity) VALUES "
    check(
        refused(conn, item + "(9961, 9981, 1)")
        and refused(conn, item + "(9964, 9981, 0)")
        and refused(conn, item + "(9964, 9981, 100001)")
        and refused(conn, item + "(9964, 88888, 1)")
        and refused(conn, "DELETE FROM battery_configs WHERE id = 9981"),
        "from here on an order refuses one article twice, a quantity of 0 or past 100 000 and "
        "a card that is not there, and a card in an order cannot be deleted",
    )
    check(
        one("SELECT count(*) FROM production_order_revisions WHERE id = 9983") == 0
        and "Змін без свого замовлення видалено: 1" in log
        and one("SELECT revision FROM production_order_revisions WHERE id = 9981") == 0
        and one("SELECT revision FROM production_order_revisions WHERE id = 9982") == 1
        and "Змін замовлень перенумеровано по порядку: 2" in log
        and one("SELECT changed_by_name FROM production_order_revisions WHERE id = 9982") == ""
        and one("SELECT changes::text FROM production_order_revisions WHERE id = 9982") == "[]",
        "a homeless correction is gone, two corrections both numbered 3 run 0 and 1 in time "
        "order, and a nameless one keeps an empty name and an empty diff",
    )
    revision = "INSERT INTO production_order_revisions (order_id, revision) VALUES "
    check(
        refused(conn, revision + "(9961, 1)") and refused(conn, revision + "(9964, -1)"),
        "from here on one order's correction number is taken once and is never negative",
    )
    check(
        one("SELECT count(*) FROM production_order_files") == 1
        and "Файлів без свого замовлення видалено: 1" in log
        and "Файлів без вмісту видалено: 1" in log
        and "Файли понад 5 МБ видалено — завантажте їх стиснутими: великий.zip" in log,
        "a homeless file, an empty one and one past 5 MiB are gone, the heavy one by name",
    )
    check(
        one("SELECT size_bytes FROM production_order_files WHERE id = 9991") == 8
        and one(
            "SELECT sha256 = encode(sha256(data), 'hex') FROM production_order_files "
            "WHERE id = 9991"
        )
        and one("SELECT kind FROM production_order_files WHERE id = 9991") == "other"
        and "Файлів невідомого виду записано як «інший»: 1" in log
        and one("SELECT content_type FROM production_order_files WHERE id = 9991")
        == "application/octet-stream",
        "the size and the digest are read from the bytes whatever was typed, and a kind in "
        "words is «other»",
    )
    upload = (
        "INSERT INTO production_order_files "
        "(order_id, kind, filename, content_type, size_bytes, sha256, data) VALUES "
    )
    check(
        refused(
            conn,
            upload + "(9961, 'pdf', 'a.pdf', 'application/pdf', 1, repeat('0', 64), "
            "decode('00', 'hex'))",
        )
        and refused(
            conn,
            upload + "(9961, 'invoice', 'a.pdf', 'application/pdf', 5242881, repeat('0', 64), "
            "decode('00', 'hex'))",
        ),
        "from here on a file is an invoice or another, and never past 5 MiB",
    )

    print("\n the floor's switches and the warehouse's links")
    check(
        one("SELECT to_regclass('public.ix_battery_units_order_stage') IS NOT NULL"),
        "the order's bar has its index over the packs",
    )
    rows = one("SELECT count(*) FROM production_settings")
    check(
        rows > 0
        and one("SELECT count(*) FROM production_settings WHERE assembly_pick_mode <> 'both'") == 0
        and f"«за замовленням і за виробом»; виправлено: {rows}" in log
        and refused(conn, "UPDATE production_settings SET assembly_pick_mode = 'all'"),
        "the pick mode typed as a sentence is «both» -- «order» is the owner's word on the "
        "card, never read from a sentence -- and from here on nothing else is accepted",
    )
    check(
        one("SELECT count(*) FROM warehouse_settings") == 1
        and one("SELECT id FROM warehouse_settings") == 1
        and one("SELECT auto_spend_by_scan FROM warehouse_settings") is False
        and "Зайвих рядків налаштувань складу видалено: 1" in log
        and "Списання за сканами вимкнено — його вмикає директор на «Склад» після інвентаризації"
        in log,
        "two hand-typed rows are one row 1, and a write-off switched on as «так» is off -- "
        "the director switches it on after an inventory count",
    )
    check(
        refused(conn, "INSERT INTO warehouse_settings (id) VALUES (2)")
        and refused(conn, "UPDATE warehouse_settings SET auto_spend_by_scan = NULL"),
        "from here on the warehouse has one settings row and its switch is never unknown",
    )
    check(
        one("SELECT order_id FROM material_transactions WHERE id = 9681") == 9961
        and one("SELECT order_id IS NULL FROM material_transactions WHERE id = 9682")
        and "Складських рухів, де замовлення записано не числом — посилання знято: 1" in log
        and one(
            "SELECT order_id IS NULL AND unit_id IS NULL FROM material_transactions WHERE id = 9683"
        )
        and "Складських рухів, що посилалися на замовлення, якого немає: 1" in log
        and "Складських рухів, що посилалися на виріб, якого немає: 1" in log,
        "an arrival keeps the order it was booked for, and an order written as a word, an "
        "order that is not there and a pack that is not there are unlinked, each counted",
    )
    check(
        refused(conn, "UPDATE material_transactions SET order_id = 55555 WHERE id = 9681")
        and refused(conn, "UPDATE material_transactions SET unit_id = 4444444 WHERE id = 9681"),
        "from here on a movement points at an order and a pack that exist",
    )
    conn.execute(
        "INSERT INTO production_orders (id, order_number, customer) "
        "VALUES (9969, 'ORD-09969', 'Тимчасове')"
    )
    conn.execute(item + "(9969, 9982, 3)")
    conn.execute(
        # At head the ledger names its warehouse and author (c8f2a6d4e193, «Ж-4a»).
        "INSERT INTO material_transactions "
        "(id, material_id, amount, tx_type, order_id, warehouse_id, actor_name) "
        "VALUES (9689, 9681, 1.0, 'IN', 9969, (SELECT id FROM warehouses WHERE is_default), '—')"
    )
    fresh = one("SELECT status || ' ' || stock_status FROM production_orders WHERE id = 9969")
    conn.execute("DELETE FROM production_orders WHERE id = 9969")
    check(
        fresh == "placed unknown"
        and one("SELECT count(*) FROM production_order_items WHERE order_id = 9969") == 0
        and one("SELECT order_id IS NULL FROM material_transactions WHERE id = 9689"),
        "a new order is placed with the stock unknown, and deleting one takes its rows and "
        "unlinks the arrival booked for it",
    )
    conn.execute("DELETE FROM material_transactions WHERE id = 9689")

    check(
        one("SELECT norm_assemble FROM battery_configs WHERE id = 9981") == 40
        and one("SELECT norm_assemble IS NULL FROM battery_configs WHERE id = 9982")
        and one("SELECT count(*) FROM battery_configs WHERE norm_test IS NOT NULL") == 0
        and "Норм збирання, що не були більші за нуль, знято: 1" in log
        and "Норма ВТК на картці батареї — порожня, доки її не введуть" in log,
        "the assembly norm typed as text is read as a number, the zero is «не задана», "
        "and the testing norm opens empty (У-5a)",
    )
    check(
        refused(conn, "UPDATE battery_configs SET norm_assemble = 0 WHERE id = 9981")
        and refused(conn, "UPDATE battery_configs SET norm_test = -1 WHERE id = 9981"),
        "from here on an assembly or a testing norm is above zero or empty",
    )


def verify_orders_downgrade(conn: psycopg.Connection, log: str | None = None) -> None:
    """Read twice: at BEFORE_ORDERS with the log at hand, and at the bottom."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    column = lambda table, name: one(  # noqa: E731
        "SELECT count(*) FROM information_schema.columns "
        f"WHERE table_name = '{table}' AND column_name = '{name}'"
    )

    print("\n the orders taken back down")
    check(
        one("SELECT to_regclass('public.production_order_items') IS NULL")
        and one("SELECT to_regclass('public.production_order_revisions') IS NULL")
        and one("SELECT to_regclass('public.production_order_files') IS NULL")
        and one("SELECT to_regclass('public.warehouse_settings') IS NULL")
        and column("production_orders", "customer") == 0
        and column("material_transactions", "order_id") == 0
        and column("material_transactions", "unit_id") == 0
        and column("production_settings", "assembly_pick_mode") == 0
        and column("roles", "is_external") == 0
        and column("battery_configs", "norm_assemble") == 0
        and column("battery_configs", "norm_test") == 0
        and one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'assign_external_posts'"
        )
        == 0,
        "the order's three tables, the warehouse switch, the pick mode, the partner's flag "
        "and the key to his post are gone below e5b8c2f7a931",
    )
    if log is None:
        check(
            one("SELECT count(*) FROM specializations WHERE code = 'order_manager'") == 0
            and one(
                "SELECT count(*) FROM roles WHERE code LIKE 'post_%' "
                "AND label_uk = 'Менеджер замовлень'"
            )
            == 0,
            "nobody wears the partner's post down here, so the post and its bundle are gone",
        )
        return
    check(
        "Прив'язок складських рухів до замовлень буде втрачено: 1" in log
        and "Прив'язок складських рухів до виробів буде втрачено: 0" in log,
        "the arrival booked for an order is counted before the link goes",
    )
    check(
        "Норм збирання, введених на картках, буде втрачено: 1" in log
        and "Норм ВТК, введених на картках, буде втрачено: 1" in log,
        "the assembly and testing norms typed on the cards are counted before they go",
    )
    check(
        "Списання за сканами було увімкнено — у старій версії склад знову списує книга бригадира"
        in log
        and "Збирання працювало лише за замовленнями — у старій версії виріб знову вибирають "
        "зі списку"
        in log,
        "a write-off by scan and an order-only pick that were on are said as they go",
    )
    check(
        "Замовлень, чиї позиції, зміни й файли буде втрачено: 2 (позицій: 3, змін: 2, файлів: 1)"
        in log
        and "Замовлень, чиїх замовника, термін і історію стану буде втрачено: 4" in log,
        "the orders that lose their rows, corrections and files are counted, and so are the "
        "ones that lose their customer, due date and dates",
    )
    check(
        one("SELECT status FROM production_orders WHERE id = 9961") == "active"
        and one("SELECT status FROM production_orders WHERE id = 9951") == "active"
        and one("SELECT status FROM production_orders WHERE id = 9962") == "shipped"
        and "Замовлень «placed» повернуто в «active»: 4" in log
        and one(
            "SELECT column_default FROM information_schema.columns "
            "WHERE table_name = 'production_orders' AND column_name = 'status'"
        ).startswith("'active'"),
        "«placed» is «active» again and the default with it; a shipped order keeps its word",
    )
    check(
        one("SELECT count(*) FROM specializations WHERE code = 'order_manager'") == 1
        and "Посаду «Менеджер замовлень» залишено — її носять: 1" in log
        and one(
            "SELECT NOT ('assign_external_posts' = ANY(granted_permissions)) "
            "FROM workers WHERE id = 9966"
        ),
        "the post stays while somebody wears it, said with the count, and the key granted to "
        "a person by hand leaves his own list too",
    )
    check(
        "Наборів зовнішніх партнерів, що стануть звичайними: 2" in log,
        "and the two external bundles are counted before the flag goes",
    )


def verify_table_tablets(conn: psycopg.Connection, log: str) -> None:
    """What a8d3f1c6e529 made of an address column and five cards typed by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    card = lambda code: conn.execute(  # noqa: E731
        "SELECT transport, address, device_fallback FROM printers WHERE code = %s", (code,)
    ).fetchone()

    print("\n the printer on the network")
    check(
        one(
            "SELECT data_type || '(' || character_maximum_length || ')' "
            "FROM information_schema.columns "
            "WHERE table_name = 'printers' AND column_name = 'address'"
        )
        == "character varying(45)"
        and card("t3_blank")[1] is None
        and "printers.address: порожніх адрес прибрано: 1" in log,
        "the text column becomes the address the release names, and a blank is no address",
    )
    check(
        tuple(card("t3_caps")) == ("tcp", "192.168.0.71", "")
        and "printers.transport: написання виправлено: 1" in log,
        "a transport in capitals with a space is the word the CHECK names, its address trimmed",
    )
    check(
        tuple(card("t3_blind")) == ("usb", None, "MOCK")
        and "Мережевих принтерів без адреси переведено в емуляцію: 1" in log,
        "a network card with no address is read as the emulation it is",
    )
    check(
        tuple(card("t3_stray")) == ("usb", None, "MOCK")
        and "Адрес на картках USB і агентів прибрано: 1" in log,
        "an address typed onto a USB card is a value nobody reads, and it goes",
    )
    check(
        tuple(card("t3_twin")) == ("usb", None, "MOCK")
        and "Мережевих принтерів на чужій адресі переведено в емуляцію: 1" in log
        and "Мережевих принтерів (порт 9100): 1" in log,
        "the second card on one address loses it; the oldest keeps the machine",
    )
    check(
        refused(conn, "UPDATE printers SET transport = 'serial' WHERE code = 't3_blank'")
        and refused(conn, "UPDATE printers SET address = NULL WHERE code = 't3_caps'")
        and refused(conn, "UPDATE printers SET address = '192.168.0.72' WHERE code = 't3_blank'")
        and refused(
            conn,
            "UPDATE printers SET transport = 'tcp', address = '192.168.0.71', "
            "device_fallback = '' WHERE code = 't3_blank'",
        ),
        "from here on: a fourth transport, a network card without an address, an address on a "
        "USB card and two cards on one address are refused",
    )

    badge = lambda token: conn.execute(  # noqa: E731
        "SELECT revoked_reason, revoked_at IS NULL FROM worker_badges WHERE token_hash = %s",
        (token * 64,),
    ).fetchone()
    session = lambda jti: conn.execute(  # noqa: E731
        "SELECT station_code FROM worker_sessions WHERE jti = %s", (jti,)
    ).fetchone()[0]

    print("\n the badge")
    check(
        tuple(badge("a")) == ("reissued", False)
        and tuple(badge("b")) == (None, True)
        and "зайвих чинних бейджів погашено 1" in log,
        "of two badges in force for one person the newest stays, the older is reissued",
    )
    check(
        tuple(badge("c")) == ("lost", False)
        and tuple(badge("d")) == ("lost", False)
        and "причин дописано 2, часу дописано 1" in log,
        "a badge revoked without a word is lost, and a word of its own gets a time first",
    )
    check(
        refused(
            conn,
            "INSERT INTO worker_badges (worker_id, token_hash) VALUES (9971, repeat('e', 64))",
        )
        and refused(
            conn,
            "INSERT INTO worker_badges (worker_id, token_hash, revoked_at, revoked_reason) "
            "VALUES (9972, repeat('b', 64), now(), 'lost')",
        )
        and refused(
            conn,
            "UPDATE worker_badges SET revoked_reason = 'stolen' WHERE token_hash = repeat('c', 64)",
        )
        and refused(
            conn, "UPDATE worker_badges SET revoked_at = NULL WHERE token_hash = repeat('c', 64)"
        ),
        "from here on: a second badge in force, a code twice, an unknown reason and a reason "
        "without a time are refused",
    )
    check(
        session("t1table000000000000000000000001") == "1_1"
        and session("t1table000000000000000000000002") is None
        and session("t1phone000000000000000000000003") is None
        and "Сесій стола (PIN) позначено кодом стола: 1" in log,
        "a session labelled with a table's code becomes a table session; a word and a phone do not",
    )
    tablet = lambda device: conn.execute(  # noqa: E731
        "SELECT model, battery, unplugged_since IS NULL, workplace_id FROM station_tablets "
        "WHERE device_id = %s",
        (device,),
    ).fetchall()

    print("\n the table tablet")
    check(
        tablet("t2b_hot0001") == [("гарячий", None, True, None)]
        and "заряд поза 0–100 прибрано 1, «не заряджається» на заряджанні прибрано 1" in log,
        "a charge of 140 % is no charge, and «since» on a charging tablet is no event",
    )
    check(
        tablet("t2b_twin001") == [("новий", 51, True, None)]
        and "двійників одного планшета прибрано 1" in log,
        "of two rows for one tablet the one heard last stays",
    )
    check(
        tablet("t2b_lost001") == [("загублений", 60, True, None)]
        and "посилань на неіснуючий стіл прибрано 1" in log
        and "Планшетів столів: 3" in log,
        "a link to a table that is gone is a link to nothing",
    )
    check(
        refused(conn, "UPDATE station_tablets SET battery = 101 WHERE device_id = 't2b_hot0001'")
        and refused(
            conn,
            "UPDATE station_tablets SET unplugged_since = now() WHERE device_id = 't2b_hot0001'",
        )
        and refused(conn, "INSERT INTO station_tablets (device_id) VALUES ('t2b_hot0001')")
        and refused(
            conn,
            "UPDATE station_tablets SET workplace_id = 999999 WHERE device_id = 't2b_lost001'",
        ),
        "from here on: a charge past 100, «since» on a charging tablet, a device written twice "
        "and a table that does not exist are refused",
    )

    people = one(
        "SELECT coalesce((SELECT printer_code FROM label_kinds WHERE code = 'people'), "
        "(SELECT code FROM printers WHERE code = 'people'))"
    )
    if people is None:
        check(
            "Принтера для «Бейдж працівника» немає" in log
            and one("SELECT count(*) FROM label_kinds WHERE code = 'badge'") == 0,
            "with no people printer the badge kind waits for one and says so",
        )
    else:
        check(
            one("SELECT printer_code FROM label_kinds WHERE code = 'badge'") == people,
            "the badge kind prints where the people sticker prints",
        )


def verify_table_tablets_downgrade(conn: psycopg.Connection, log: str | None = None) -> None:
    """Read twice: at BEFORE_TABLE_TABLETS with the log at hand, and at the bottom."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the network printer and the badge taken back down")
    gone = (
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'printers' AND column_name = 'address'"
        )
        == 0
        and one("SELECT to_regclass('public.uq_printers_address') IS NULL")
    )
    badge_gone = (
        one("SELECT to_regclass('public.worker_badges') IS NULL")
        and one("SELECT to_regclass('public.station_tablets') IS NULL")
        and one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'worker_sessions' AND column_name = 'station_code'"
        )
        == 0
    )
    if log is None:
        # At the bottom `transport` itself is gone (it came with d4f8b2c6e910),
        # so the address and its index are all there is left to ask about.
        check(
            gone and badge_gone,
            "the address, its index, the badge and the tablet table are gone at the bottom",
        )
        return
    check(
        badge_gone
        and one("SELECT count(*) FROM label_kinds WHERE code = 'badge'") == 0
        and "Бейджів прибрано разом із таблицею: 4" in log
        and "Планшетів прибрано разом із таблицею: 3" in log,
        "the badge and tablet tables, the table session's code and the badge kind are gone, "
        "the badges and the tablets counted",
    )
    check(
        gone
        and one("SELECT count(*) FROM printers WHERE transport NOT IN ('usb', 'agent')") == 0,
        "the address, its index and the third transport are gone below a8d3f1c6e529",
    )
    check(
        one("SELECT transport || '/' || device_fallback FROM printers WHERE code = 't3_caps'")
        == "usb/MOCK"
        and "відмовить до повернення цієї версії): 1" in log,
        "the network printer is kept as a USB card on the emulation, and counted",
    )
    check(
        refused(conn, "UPDATE printers SET transport = 'tcp' WHERE code = 't3_caps'"),
        "the old CHECK is back and knows two transports",
    )


def verify_model_jobs(conn: psycopg.Connection, log: str) -> None:
    """What b7e3d9a2c614 made of a stored model and a queue started by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    job = lambda where: conn.execute(  # noqa: E731
        "SELECT status, content IS NOT NULL, byte_size, sha256 IS NOT NULL, uploaded_by_id, "
        "uploaded_by_name, finished_at IS NOT DISTINCT FROM coalesce(started_at, created_at) "
        f"FROM catalog_media_jobs WHERE {where}"
    ).fetchall()

    print("\n the catalogue file without a state")
    check(
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'catalog_media' AND column_name = 'status'"
        )
        == 0
        and one(
            "SELECT count(*) FROM pg_constraint WHERE conname = 'ck_catalog_media_status'"
        )
        == 0
        and "Файлів каталогу не в стані «confirmed»: 0" in log
        and "Неповних відміток підтвердження очищено: 0" in log,
        "the state column and its CHECK are gone once every file reads «confirmed»",
    )
    check(
        refused(
            conn,
            "UPDATE catalog_media SET confirmed_at = now() WHERE battery_id = 9790 "
            "AND kind = 'photo'",
        )
        and not refused(
            conn,
            "UPDATE catalog_media SET confirmed_at = now(), confirmed_by_name = 'Директор Заводу' "
            "WHERE battery_id = 9790 AND kind = 'photo'",
        ),
        "the confirmation stamp is still a pair: half of one is refused, the whole one is kept",
    )
    check(
        one(
            "SELECT count(*) FROM catalog_media WHERE battery_id = 9790 AND kind = 'model3d'"
        )
        == 1
        and job("battery_id = 9790") == [("ready", True, 3, True, 9991, "Завантажив Модель", False)],
        "the card's live model stays where the floor reads it, the ready job waits beside it -- "
        "the owner's answer of 03.10.2026",
    )

    print("\n the queue started by hand")
    check(
        "без картки або з двома прибрано 2, порожніх прибрано 1, зайвих завдань однієї картки "
        "прибрано 1, на неіснуючу картку прибрано 1" in log
        and one("SELECT count(*) FROM catalog_media_jobs WHERE battery_id = 999999") == 0,
        "a job with no card, with two, with nothing uploaded, the older of two on one card and "
        "one on a card that is gone are removed",
    )
    check(
        job("cell_id = 9771") == [("failed", False, None, False, None, "Хтось Звільнений", True)]
        and job("material_id = 9772") == [("failed", False, None, False, None, "", True)]
        and job("battery_id = 9995") == [("failed", False, None, False, None, "", True)]
        and "невідомих або неповних станів переведено в «failed» 3" in log
        and "часу завершення дописано 3" in log
        and "посилань на неіснуючого автора прибрано 1" in log,
        "a word the CHECK does not know, no state at all and a ready job with no result are "
        "failures, finished when they started; an uploader nobody is keeps only the name",
    )
    check(
        job("battery_id = 9993") == [("queued", False, None, False, None, "", False)]
        and job("battery_id = 9994") == [("processing", False, None, False, None, "", False)]
        and one("SELECT finished_at IS NULL FROM catalog_media_jobs WHERE battery_id = 9994")
        and "чужих результатів очищено 2" in log
        and "часу завершення дописано 3, прибрано 1" in log
        and "Завдань на стиснення моделей: 6" in log,
        "a result on a job that is not ready is cleared, and a finished time on a job still "
        "running is a time with no event behind it",
    )
    check(
        refused(conn, "INSERT INTO catalog_media_jobs (battery_id, size_in) VALUES (9790, 1)")
        and refused(conn, "INSERT INTO catalog_media_jobs (size_in) VALUES (1)")
        and refused(
            conn, "UPDATE catalog_media_jobs SET size_in = 0 WHERE battery_id = 9993"
        )
        and refused(
            conn, "UPDATE catalog_media_jobs SET status = 'готово' WHERE battery_id = 9993"
        )
        and refused(conn, "UPDATE catalog_media_jobs SET status = NULL WHERE battery_id = 9993")
        and refused(
            conn,
            "UPDATE catalog_media_jobs SET status = 'ready', finished_at = now() "
            "WHERE battery_id = 9993",
        )
        and refused(conn, "UPDATE catalog_media_jobs SET byte_size = NULL WHERE battery_id = 9790")
        and refused(conn, "UPDATE catalog_media_jobs SET status = 'failed' WHERE battery_id = 9993")
        and refused(
            conn, "UPDATE catalog_media_jobs SET finished_at = now() WHERE battery_id = 9994"
        )
        and refused(
            conn, "UPDATE catalog_media_jobs SET uploaded_by_id = 999999 WHERE battery_id = 9993"
        )
        and refused(
            conn, "UPDATE catalog_media_jobs SET battery_id = 999999 WHERE battery_id = 9993"
        ),
        "from here on: a second job on one card, a job with no card, an empty upload, an unknown "
        "or missing state, a ready job without its result, half a result, a failure with no "
        "time, a time on a running job, an unknown uploader and an unknown card are refused",
    )
    conn.execute(FORGET_NORM_ROWS.format(cond="id = 9995"))
    conn.execute("DELETE FROM battery_configs WHERE id = 9995")
    conn.execute("DELETE FROM workers WHERE id = 9991")
    check(
        one("SELECT count(*) FROM catalog_media_jobs") == 5
        and job("battery_id = 9790")
        == [("ready", True, 3, True, None, "Завантажив Модель", False)],
        "a card deleted takes its job with it; an uploader deleted leaves the job and the name",
    )

    print("\n the scanner register on the tablets («СК-4»)")
    check(
        conn.execute(
            "SELECT device_id, scanner_label, battery_min_today, beats_missed_today "
            "FROM station_tablets WHERE device_id LIKE 'ck4_%' ORDER BY device_id"
        ).fetchall()
        == [("ck4_tab0001", None, None, None), ("ck4_tab0002", None, None, None)]
        and "station_tablets: сканер і лічильники пілота додано на 2 планшет(ів), "
        "значень поза межами очищено 1" in log,
        "every tablet gains the three columns empty; the hand-added 140 % is cleared and counted",
    )
    check(
        refused(
            conn,
            "UPDATE station_tablets SET battery_min_today = 101 WHERE device_id = 'ck4_tab0001'",
        )
        and refused(
            conn,
            "UPDATE station_tablets SET beats_missed_today = -1 WHERE device_id = 'ck4_tab0001'",
        )
        and refused(
            conn,
            "UPDATE station_tablets SET scanner_label = repeat('x', 81) "
            "WHERE device_id = 'ck4_tab0001'",
        )
        and not refused(
            conn,
            "UPDATE station_tablets SET scanner_label = 'XB-D30 № 3', battery_min_today = 0, "
            "beats_missed_today = 0 WHERE device_id = 'ck4_tab0001'",
        ),
        "from here on a day's minimum past 100 %, a negative count and a name past 80 "
        "characters are refused; a typed scanner and two zeros are kept",
    )


def verify_model_jobs_downgrade(conn: psycopg.Connection, log: str | None = None) -> None:
    """Read twice: at BEFORE_MODEL_JOBS with the log at hand, and at the bottom."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the model queue taken back down")
    gone = one("SELECT to_regclass('public.catalog_media_jobs') IS NULL")
    if log is None:
        # At the bottom `catalog_media` itself is gone (it came with
        # c4d7e9a2f318), so the queue is all there is left to ask about.
        check(gone, "the model queue is gone at the bottom")
        return
    check(
        gone and "Завдань на стиснення видалено: 5" in log,
        "the queue goes with its table, the jobs counted",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'station_tablets' "
            "AND column_name IN ('scanner_label', 'battery_min_today', 'beats_missed_today')"
        )
        == 0
        and one("SELECT count(*) FROM station_tablets WHERE device_id LIKE 'ck4_%'") == 2
        and "Записаних сканерів планшетів видалено: 1" in log,
        "the three tablet columns go and the tablets stay; the typed scanner is counted first",
    )
    check(
        one(
            "SELECT data_type || '(' || character_maximum_length || ')' "
            "FROM information_schema.columns "
            "WHERE table_name = 'catalog_media' AND column_name = 'status'"
        )
        == "character varying(12)"
        and one("SELECT count(*) FROM catalog_media WHERE status <> 'confirmed'") == 0
        and "Файлів каталогу зі станом «confirmed»: " in log,
        "the state column comes back reading «confirmed» on every file, which is what each one is",
    )
    check(
        refused(
            conn,
            "UPDATE catalog_media SET status = 'готово' WHERE battery_id = 9790 "
            "AND kind = 'photo'",
        )
        and refused(
            conn,
            "UPDATE catalog_media SET status = 'failed' WHERE battery_id = 9790 "
            "AND kind = 'photo'",
        ),
        "both old CHECKs are back: an unknown state is refused, and so is a stamp on a file that "
        "is not confirmed",
    )


def supervisor_rights_census(conn: psycopg.Connection) -> dict[str, int]:
    """What d4a8f2c6e917 will find, counted before it runs, so its log can be read
    against the database rather than against a number written here by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "marked": one(
            "SELECT count(*) FROM workers w JOIN roles r ON r.code = w.system_role "
            "WHERE r.is_management AND w.archived_at IS NULL AND NOT w.can_mark_self"
        ),
        "granted": one(
            "SELECT count(*) FROM workers "
            "WHERE granted_permissions @> ARRAY['view_all_logs']::varchar[]"
        ),
        "revoked": one(
            "SELECT count(*) FROM workers "
            "WHERE revoked_permissions @> ARRAY['view_all_logs']::varchar[]"
        ),
        "seniors": one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'assign_trade_posts' "
            f"AND role_code IN ({SENIOR_BUNDLE_CODES})"
        ),
    }


def verify_supervisor_rights(conn: psycopg.Connection, log: str, before: dict[str, int]) -> int:
    """d4a8f2c6e917 over the rows planted at b7e3d9a2c614. Returns how many bundle
    rows carry the two new rights, which is what the downgrade must count."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    holds = lambda code, right: one(  # noqa: E731
        f"SELECT count(*) FROM role_permissions WHERE role_code = {code} "
        f"AND permission_code = '{right}'"
    )

    print("\n «Керівник зміни» as the director, one rung lower")
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'shift_lead' "
            f"AND permission_code IN {DIRECTORS_RIGHTS_SQL}"
        )
        == 10
        and "Прав директора, що отримав «Керівник зміни»: 9" in log,
        "the shift lead holds all ten of the director's rights, and the one somebody had already "
        "ticked by hand is not counted a second time",
    )

    lead_everyone = one(
        "SELECT count(*) FROM role_permissions WHERE permission_code = 'lead_everyone'"
    )
    check(
        "Вбудованих наборів, що отримали «lead_everyone»: 3" in log
        and f"Наборів із «view_all_logs», що отримали «lead_everyone»: {lead_everyone - 3}" in log
        and holds("'x_watch'", "lead_everyone") == 1,
        "«sees everybody» moves from view_all_logs to lead_everyone on every bundle that held it, "
        "a bundle somebody built by hand included, and the count says how many",
    )

    lead_base = one(f"SELECT count(*) FROM ({LEAD_BASE_CODE}) AS base")
    check(
        lead_base == 1
        and "Вбудованих наборів, що отримали «lead_outside_trades»: 3" in log
        and f"Набір посади «Груп лідер» отримав «lead_outside_trades»: {lead_base}" in log
        and holds(f"({LEAD_BASE_CODE})", "lead_everyone") == 0
        and holds(f"({LEAD_BASE_CODE})", "lead_outside_trades") == 1,
        "the group leader's own base leads everybody outside the seniors' trades and no longer "
        "everybody: view_all_logs stays for «Огляд» and «Люди», lead_everyone does not follow it",
    )

    check(
        "Карток, де «view_all_logs» надано особисто, і так само «lead_everyone»: "
        f"{before['granted']}" in log
        and "Карток, де «view_all_logs» знято особисто, і так само «lead_everyone»: "
        f"{before['revoked']}" in log
        and one(
            "SELECT granted_permissions @> ARRAY['lead_everyone']::varchar[] "
            "FROM workers WHERE id = 9944"
        )
        and one(
            "SELECT revoked_permissions @> ARRAY['lead_everyone']::varchar[] "
            "FROM workers WHERE id = 9945"
        ),
        "a card that was given view_all_logs by hand is given lead_everyone too, and a card that "
        "was refused it is refused lead_everyone -- the roster reads what the card said",
    )

    check(
        f"Наборів старших, з яких знято «assign_trade_posts»: {before['seniors']}" in log
        and one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'assign_trade_posts' "
            f"AND role_code IN ({SENIOR_BUNDLE_CODES})"
        )
        == 0,
        "no senior bundle changes a post any more -- the builtin and both senior post bases",
    )

    marks = dict(
        conn.execute(
            "SELECT id, can_mark_self FROM workers WHERE id IN (9941, 9942, 9943, 9945)"
        ).fetchall()
    )
    check(
        f"Керівникам увімкнено «відмічаю себе сам»: {before['marked']}" in log
        and marks == {9941: True, 9942: False, 9943: False, 9945: True},
        "every live management card marks its own day now; an archived director and a line "
        "worker are left as they were, and a foreman who already could is not counted",
    )

    return one(
        "SELECT count(*) FROM role_permissions "
        "WHERE permission_code IN ('lead_everyone', 'lead_outside_trades')"
    )


def verify_supervisor_rights_downgrade(
    conn: psycopg.Connection, log: str | None = None, new_rows: int | None = None
) -> None:
    """Read twice: at BEFORE_SUPERVISOR_RIGHTS with the log at hand, and at the bottom."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n «Керівник зміни» taken back down")
    if one("SELECT to_regclass('public.role_permissions') IS NOT NULL"):
        check(
            one(
                "SELECT count(*) FROM role_permissions "
                "WHERE permission_code IN ('lead_everyone', 'lead_outside_trades')"
            )
            == 0,
            "no bundle holds either of the two rights of who leads whom",
        )
    if one(
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_name = 'workers' AND column_name = 'granted_permissions'"
    ):
        check(
            one(
                "SELECT count(*) FROM workers WHERE "
                "granted_permissions && ARRAY['lead_everyone', 'lead_outside_trades']::varchar[] "
                "OR revoked_permissions && ARRAY['lead_everyone', 'lead_outside_trades']::varchar[]"
            )
            == 0,
            "and no card carries either, given or refused",
        )
    if log is None:
        return

    check(
        f"Записів двох нових прав у наборах видалено: {new_rows}" in log,
        "every bundle row of the two rights is counted as it goes",
    )
    check(
        "Прав директора знято з «Керівник зміни»: 10" in log
        and one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'shift_lead' "
            f"AND permission_code IN {DIRECTORS_RIGHTS_SQL}"
        )
        == 0,
        "the ten go back off the shift lead -- all ten, the one somebody had ticked by hand "
        "included: the downgrade cannot tell it from the nine the migration gave",
    )
    seniors = one(f"SELECT count(*) FROM ({SENIOR_BUNDLE_CODES}) AS bundles")
    check(
        f"Наборам старших повернуто «assign_trade_posts»: {seniors}" in log
        and one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'assign_trade_posts' "
            f"AND role_code IN ({SENIOR_BUNDLE_CODES})"
        )
        == seniors,
        "every senior bundle changes his trade's posts again",
    )
    check(
        one(
            "SELECT granted_permissions @> ARRAY['view_all_logs']::varchar[] "
            "FROM workers WHERE id = 9944"
        )
        and one("SELECT can_mark_self FROM workers WHERE id = 9941"),
        "the card given view_all_logs keeps it, and the shift lead keeps «відмічаю себе сам»: "
        "a switch somebody may have flipped by hand since is not the migration's to flip back",
    )


def verify_label_layouts_seed(conn: psycopg.Connection) -> None:
    """e6b2c9f4a713 over a chain that never had the table: nothing saved, the code prints."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the label layouts, created empty")
    check(
        one("SELECT count(*) FROM label_layouts") == 0
        and one(
            "SELECT count(*) FROM pg_indexes WHERE indexname = 'uq_label_layouts_active' "
            "AND indexdef LIKE '%WHERE is_active%'"
        )
        == 1,
        "a fresh chain gets the table with no row in it -- every label prints as the code "
        "lays it out -- and the partial index that keeps one printing version per key",
    )


def verify_label_layouts(conn: psycopg.Connection, log: str) -> None:
    """What e6b2c9f4a713 made of a versions table somebody had started by hand."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the label layouts adopted from a hand-started table")
    check(
        one("SELECT count(*) FROM label_layouts") == 4
        and one(
            "SELECT string_agg(version::text, ',' ORDER BY version) FROM label_layouts "
            "WHERE label_kind = 'unit_qr'"
        )
        == "1,2,3"
        and one(
            "SELECT items = '[{\"kind\": \"qr\", \"x\": 2}]'::jsonb FROM label_layouts "
            "WHERE label_kind = 'unit_qr' AND version = 3"
        )
        and "Рядків, що не є макетом, видалено: 5" in log
        and "Повторів однієї версії макета видалено (залишено перший): 1" in log
        and "Версій макетів залишено: 4" in log,
        "the five rows that are not layouts go, of the two copies of version 3 the first "
        "stays, and three versions of the unit label and one battery sticker remain -- "
        "each said in the log",
    )
    check(
        one(
            "SELECT string_agg(version::text, ',') FROM label_layouts "
            "WHERE label_kind = 'unit_qr' AND is_active"
        )
        == "3"
        and one("SELECT is_active FROM label_layouts WHERE label_kind = 'battery_small'") is False
        and "Зайвих чинних версій вимкнено (друкує новіша): 1" in log,
        "of the two printing versions the newer keeps printing, and the NULL flag is «off»",
    )
    check(
        one(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = 'label_layouts' AND column_name = 'roll_h_mm'"
        )
        == "smallint"
        and one(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'label_layouts' AND column_name = 'note'"
        )
        == "NO",
        "and the columns the hand-made table lacked or typed loosely are the canon's",
    )
    check(
        refused(
            conn,
            "INSERT INTO label_layouts (label_kind, roll_w_mm, roll_h_mm, version, items, "
            "is_active) VALUES ('unit_qr', 58, 40, 4, '[]', true)",
        )
        and refused(
            conn,
            "INSERT INTO label_layouts (label_kind, roll_w_mm, roll_h_mm, version, items) "
            "VALUES ('unit_qr', 58, 40, 3, '[]')",
        )
        and refused(
            conn,
            "INSERT INTO label_layouts (label_kind, roll_w_mm, roll_h_mm, version, items) "
            "VALUES ('Етикетка', 58, 40, 1, '[]')",
        )
        and refused(
            conn,
            "INSERT INTO label_layouts (label_kind, roll_w_mm, roll_h_mm, version, items) "
            "VALUES ('box', 0, 20, 1, '[]')",
        )
        and refused(
            conn,
            "INSERT INTO label_layouts (label_kind, roll_w_mm, roll_h_mm, version, items) "
            "VALUES ('box', 65, 20, 0, '[]')",
        )
        and refused(
            conn,
            "INSERT INTO label_layouts (label_kind, roll_w_mm, roll_h_mm, version, items) "
            "VALUES ('box', 65, 20, 1, '{}')",
        ),
        "from here on the table refuses a second printing version of one key, a version "
        "written twice, a Cyrillic kind, a roll of zero, a version below one and a "
        "template that is not a list",
    )
    check(
        not refused(
            conn,
            "INSERT INTO label_layouts (label_kind, roll_w_mm, roll_h_mm, version, items) "
            "VALUES ('unit_qr', 58, 40, 4, '[]')",
        ),
        "and accepts the next version of the same key, saved but not printing",
    )


def verify_label_layouts_downgrade(conn: psycopg.Connection, log: str | None = None) -> None:
    """Read twice: at BEFORE_LABEL_LAYOUTS with the log at hand, and at the bottom."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    check(
        one("SELECT to_regclass('public.label_layouts') IS NULL"),
        "the versions table is gone below e6b2c9f4a713: one release back every label is "
        "the code's own",
    )
    if log is None:
        return
    check(
        "Буде втрачено версій макета етикетки виробу 58 × 40: 4 (друкувалася версія 3)" in log
        and "Буде втрачено версій макета малої наклейки батареї 65 × 20: 1 "
        "(жодна не друкувалася)" in log,
        "and every key's versions are counted before they go, with the one that printed",
    )


def verify_station_printers_downgrade(conn: psycopg.Connection) -> None:
    """d4f8b2c6e910 taken back down, and the one thing that cannot come back."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n the station printers taken back down")
    check(
        one("SELECT to_regclass('public.print_agents') IS NULL")
        and one("SELECT to_regclass('public.label_runs') IS NULL")
        and one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'printers' "
            "AND column_name = 'transport'"
        )
        == 0,
        "both tables and the transport column are gone below c7e3a1d9b620",
    )
    check(
        one("SELECT to_regclass('public.workplaces') IS NULL")
        or one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'workplaces' "
            "AND column_name = 'printer_id'"
        )
        == 0,
        "and the table's pointer at its printer went with it -- read here only when "
        "`workplaces` itself is still standing",
    )
    check(
        one("SELECT count(*) FROM printers WHERE code LIKE 'm3\\_%'") == 4,
        "the machines themselves outlive the rollback: what dies with the tables is "
        "every agent's key, and each one is enrolled again from the panel",
    )


def verify_downgrade(conn: psycopg.Connection) -> None:
    """What a4e7c2b9f513's downgrade had to do to be able to finish at all."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n and the way back down")
    check(
        one(
            "SELECT count(*) FROM information_schema.tables WHERE table_name IN "
            "('production_settings', 'workplaces', 'workplace_bindings', "
            "'battery_units', 'stage_events')"
        )
        == 0
        and one("SELECT to_regclass('public.battery_unit_serial_seq') IS NULL"),
        "the scanned shop floor stays gone all the way down: no table and no sequence",
    )
    check(
        one(
            "SELECT count(*) FROM pg_constraint "
            "WHERE conname = 'ck_workers_stealth_reason'"
        )
        == 1,
        "the constraint is back",
    )
    check(
        one("SELECT is_hidden FROM workers WHERE id = 9009") is True,
        "the reasonless hidden worker is still hidden — a repair may not undo a decision",
    )
    check(
        one("SELECT stealth_reason FROM workers WHERE id = 9009")
        == "Причину не вказано (до впровадження журналу стелсу)",
        "and carries the same placeholder c4e8b7d3f2a6 used, not a second wording",
    )
    # c2d7f4b8e163's downgrade is likewise the whole table: an unanswered ask
    # is lost with it, which the office worklist makes visible before anybody
    # downgrades on purpose.
    check(
        one(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_name = 'worker_requests'"
        )
        == 0,
        "the worker-requests table is gone below c2d7f4b8e163",
    )
    # b5d8e2c1a794's downgrade is the whole table: the per-worker journal has
    # no rows anybody typed by hand — every line is a copy beside an
    # AdminActionLog line that survives — so dropping it loses no original.
    check(
        one(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_name = 'worker_journal'"
        )
        == 0,
        "the per-worker journal table is gone below b5d8e2c1a794",
    )
    # a6e3d9c2b571's downgrade is the columns and nothing else — the stamps
    # die with them, and a re-upgrade re-derives every backfilled one.
    check(
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'workers' AND column_name IN "
            "('internship_started_on', 'internship_ended_on', 'employment_kind_since')"
        )
        == 0,
        "the internship-date columns are gone below a6e3d9c2b571",
    )
    # The way down passed through f3b8d2c6a917 too, whose honest downgrade is
    # the constraints and nothing else: the one-way merge and the slugs stay,
    # and so does every word a person reads. For a post the director typed, the
    # code beside the label is now a latin slug, so `label_uk` holds the only
    # copy of the Ukrainian name — dropping it and coming back up would put
    # 'motalnyk' on the screen he reads, permanently.
    check(
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'specializations' AND column_name = 'label_uk'"
        )
        == 1,
        "label_uk survives below f3b8d2c6a917 — it is the only copy of a name a "
        "director typed, and a rollback is not a reason to lose one",
    )
    check(
        one("SELECT label_uk FROM specializations WHERE code = 'motalnyk'")
        == "мотальник",
        "with the name still in it, so a re-upgrade has nothing to invent",
    )
    check(
        one(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'specializations' AND column_name = 'label_uk'"
        )
        == "YES",
        "and only the NOT NULL came off: the revision below writes dictionary rows "
        "without a label, and the upgrade's backfill fills those blanks",
    )
    check(
        one("SELECT count(*) FROM specializations WHERE code !~ '^[a-z0-9_]+$'") == 0,
        "while the codes stay English — the merge is one-way, and a downgrade that "
        "invented Cyrillic back would be fiction",
    )
    check(
        # `is_trainee` itself is gone this far down (d7f2c5e8a9b4 is above us),
        # so the merge's one-wayness is read off the rows: the flavours were
        # deleted at head and no downgrade re-invents them.
        one(
            "SELECT count(*) FROM specializations "
            "WHERE code IN ('Стажер паяльщик', 'Стажер зварник', 'Стажер пакувальник')"
        )
        == 0,
        "and the merged trial flavours stay merged",
    )

    # And b6e4d9a2c751's own reverse leg, which is the newest and the least
    # exercised thing in this walk. Every statement in it is guarded — on the
    # mark the upgrade left on a person, on `is_builtin`, on nobody wearing a
    # bundle and no post naming it — so a downgrade that reverses NOTHING exits
    # 0 and prints a column of zeros that reads exactly like a clean rollback.
    #
    # The walk stops at d2f9a4c1e7b6, which is ABOVE f2a6c9b4d817: the roles
    # table is still here, holding the seven rows it was seeded with, which is
    # what makes these three answerable at all. What is NOT still here is
    # `workers.role_notice_from` — c1f7b4e3d902 is above us and its downgrade
    # drops the column — so the mark itself cannot be asserted, only the move
    # it steered.
    check(
        one("SELECT count(*) FROM roles WHERE code = 'shift_lead'") == 0,
        "«Керівник зміни» is gone from the bundle list on the way back down. That "
        "DELETE only fires when nobody wears the bundle and no post names it as a "
        "default, so a chair move the rollback had failed to reverse would have left a "
        "wearer behind and this row standing — the two faults are the same fault",
    )
    check(
        one("SELECT label_uk FROM roles WHERE code = 'super_admin'") == "Керівник",
        "and the bundle at the top answers to «Керівник» again, the name f2a6c9b4d817 "
        "seeded it with. The relabel back is guarded on «Директор», so this is also "
        "the only place that proves the upgrade's relabel was a real UPDATE of a real "
        "row rather than a statement that matched nothing",
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9016") == "super_admin",
        "and the shift supervisor is back on it. He is found by the marks the upgrade "
        "left on him — the bundle it wrote and the notice it stamped, read together — "
        "and not by «everybody wearing the new bundle», so a person registered onto "
        "the post since the deploy is not promoted onto the break-glass bundle by a "
        "rollback",
    )
    check(
        one("SELECT token_version FROM workers WHERE id = 9016") == 5,
        "with his sessions ended a second time: 3 before the deploy, 4 after it, 5 on "
        "the way back down. Going down is a rights change like any other, and a cookie "
        "minted while he ran the shift must not survive into the hour he does not",
    )
    check(
        one("SELECT count(*) FROM specializations WHERE code = 'shift_supervisor'")
        == 1,
        "while the job title itself stays in the dictionary, because people still carry "
        "it in workers.specialization. Deleting a post out from under its holders "
        "leaves their dossiers showing a title the dictionary cannot explain, so the "
        "rollback removes only what nobody wears and nothing points at",
    )

    # And e8b3d5f2a7c4's reverse leg, which the walk down passes through first.
    # Its downgrade is sixteen DROP COLUMNs written IF EXISTS and then five
    # DROP TABLEs, and IF EXISTS is what makes a column that was never added
    # look exactly like one that has just been removed: a reversal that
    # reversed nothing exits 0 and reads as a clean rollback. The three checks
    # below are the difference between the two. The fourth is the promise the
    # migration's own docstring makes about coming back down — the repair is
    # not undone, because nothing in `name` was ever written, so there is no
    # damage to put back and the nine cards must read as they were typed.
    check(
        one(
            "SELECT count(*) FROM information_schema.tables WHERE table_name IN "
            "('cell_manufacturers', 'battery_cells', 'material_kinds', "
            "'battery_role_bonuses', 'battery_renames')"
        )
        == 0,
        "all five constructor tables are gone below e8b3d5f2a7c4. They go in the right "
        "order or not at all — `battery_cells` cannot be dropped while "
        "`battery_configs.cell_code` still points at it — so a count of five here is "
        "also a check that the constraints came off before the columns did",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'battery_configs' AND column_name IN "
            "('cells_series', 'cells_parallel', 'form_factor', 'cell_code', 'revision', "
            "'norm_weld', 'display_name', 'modification', 'options', 'geometry', "
            "'cell_layout', 'video_url', 'weight_gross', 'weight_box')"
        )
        == 0,
        "and all fourteen columns came off the battery card. `weight_gross` and "
        "`weight_box` are the two with a tail on them: `ck_battery_configs_weight_unit` "
        "spans all three weights, so the rollback has to take it off and put it back in "
        "its single-weight form. One that only dropped the columns would leave the plant "
        "with no rule at all about a weight that never named its unit — the defect that "
        "printed «Вага: 1,95 кг кг» for a month",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE (table_name = 'battery_specs' AND column_name = 'battery_id') "
            "OR (table_name = 'materials' AND column_name = 'kind')"
        )
        == 0,
        "with the two columns it added to tables that already existed. Those are the "
        "ones a downgrade forgets, because they do not go with a table it drops — and a "
        "`battery_specs.battery_id` left standing is worse than an unfinished rollback: "
        "the next upgrade adds that column IF NOT EXISTS and only fills the NULL rows, "
        "so every stale id in it would survive into the deploy that follows",
    )
    check(
        dict(
            conn.execute(
                "SELECT id, name FROM battery_configs WHERE id BETWEEN 9750 AND 9758"
            ).fetchall()
        )
        == ARTICLE_NAMES,
        "and every one of the nine cards still reads exactly as it was typed, down the "
        "ladder as well as up it. The parts went with the columns that held them and a "
        "re-upgrade derives them again from these strings; a captured cell went with its "
        "table and is recomputable from the same strings. Nothing else was ever the "
        "migration's to lose",
    )

    # And c4d7e9a2f318's reverse leg, which the walk down passes through before
    # any of the above: it is the newest revision in the file. Its downgrade is
    # one DROP TABLE, so the only way it can go wrong is by not happening -- and
    # `catalog_media` left standing below its own revision is a table with three
    # foreign keys into `battery_configs`, `battery_cells` and `materials`, every
    # one of which the revisions below it are about to take apart.
    check(
        one(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_name = 'catalog_media'"
        )
        == 0,
        "the catalogue-media table is gone below c4d7e9a2f318, and the two files that "
        "were still in it went with it. That is a real loss rather than a clean "
        "rollback, which is why the downgrade counts the rows before it drops them and "
        "prints the number: nothing in this database can reconstruct a model whose "
        "source export lives on somebody's own machine",
    )
    check(
        one(
            "SELECT count(*) FROM pg_constraint WHERE conname IN ("
            "'ck_catalog_media_one_owner', 'ck_catalog_media_kind', "
            "'ck_catalog_media_encoding', 'ck_catalog_media_byte_size', "
            "'ck_catalog_media_sha256', 'uq_catalog_media_battery_kind', "
            "'uq_catalog_media_cell_kind', 'uq_catalog_media_material_kind', "
            "'fk_catalog_media_battery', 'fk_catalog_media_cell', "
            "'fk_catalog_media_material')"
        )
        == 0,
        "with all eleven of its constraints. `pg_constraint` is asked by name because "
        "these are the rows a re-upgrade would collide with — `create_table` names "
        "every one of them — and one left behind would make the next deploy fail on a "
        "duplicate constraint name rather than on anything a person could act on",
    )


def verify(conn: psycopg.Connection) -> None:
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731

    print("\n duplicates merged rather than dropped")
    check(
        one("SELECT count(*) FROM shifts WHERE date = DATE '2026-03-02'") == 1,
        "one shift remains for the duplicated foreman/date",
    )
    check(
        one("SELECT status FROM shifts WHERE date = DATE '2026-03-02'") == "closed",
        "the survivor kept the furthest-advanced status of the two",
    )
    check(
        one(
            "SELECT submitted_at IS NOT NULL FROM shifts WHERE date = DATE '2026-03-02'"
        ),
        "the survivor kept the submitted_at that existed",
    )
    check(
        one("SELECT count(*) FROM work_logs WHERE id IN (9401, 9402)") == 2,
        "output from both halves of the duplicate survived",
    )
    check(
        one("SELECT count(DISTINCT shift_id) FROM work_logs WHERE id IN (9401, 9402)")
        == 1,
        "and now hangs off the one surviving shift",
    )

    print("\n timesheet rows deduplicated by the payroll rule")
    check(
        one(
            "SELECT count(*) FROM attendances a JOIN shifts s ON s.id = a.shift_id "
            "WHERE s.date = DATE '2026-03-02' AND a.worker_id = 9002"
        )
        == 1,
        "one timesheet row per worker per shift",
    )
    check(
        one(
            "SELECT hours FROM attendances a JOIN shifts s ON s.id = a.shift_id "
            "WHERE s.date = DATE '2026-03-02' AND a.worker_id = 9002"
        )
        == 4,
        "the surviving row is the minimum hours among those marked present",
    )
    check(
        one("SELECT count(*) FROM attendance_audit WHERE id = 9301") == 1,
        "the audit trail was moved, not cascaded away with the duplicate",
    )
    check(
        one(
            "SELECT a.shift_id IS NOT NULL FROM attendance_audit au "
            "JOIN attendances a ON a.id = au.attendance_id WHERE au.id = 9301"
        ),
        "and it points at a timesheet row that still exists",
    )

    print("\n out-of-range values clamped")
    check(one("SELECT hours FROM attendances WHERE id = 9204") == 24, "99 hours -> 24")
    check(
        one("SELECT minutes FROM attendances WHERE id = 9204") == 0, "-5 minutes -> 0"
    )
    check(
        one("SELECT minutes FROM attendances WHERE id = 9205") == 59, "61 minutes -> 59"
    )
    check(
        one("SELECT is_present FROM attendances WHERE id = 9203") is False,
        "a NULL presence flag -> absent, which is what payroll already read",
    )
    check(
        one("SELECT amount FROM work_logs WHERE id = 9403") == 0, "negative output -> 0"
    )
    check(
        one("SELECT battery_name FROM work_logs WHERE id = 9402") == "Невідомо",
        "output with no battery name",
    )
    check(
        one("SELECT amount FROM print_logs WHERE id = 9501") == 0,
        "NULL print amount -> 0",
    )
    check(
        one("SELECT amount FROM print_logs WHERE id = 9502") == 0,
        "negative print amount -> 0",
    )

    print("\n unknown enum values mapped")
    check(
        one("SELECT status FROM shifts WHERE id = 9103") == "draft", "NULL shift status"
    )
    check(
        one("SELECT status FROM shifts WHERE id = 9104") == "draft",
        "unknown shift status",
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9003") == "worker", "NULL role"
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9004") == "worker",
        "unknown role -> least privilege, never more",
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9008") == "worker",
        "a role invented after the CHECK was dropped -> «Працівник», not the FK failing",
    )
    check(
        one(
            "SELECT count(*) FROM admin_action_logs WHERE action_type = 'Ролі' "
            "AND description LIKE '%Роль-Привид%'"
        )
        == 1,
        "and the rescue is in the action log by name, not silent",
    )
    check(
        one("SELECT tx_type FROM material_transactions WHERE id = 9701") == "IN",
        "unknown movement type with a positive amount -> IN",
    )
    check(
        one("SELECT tx_type FROM material_transactions WHERE id = 9702") == "OUT",
        "unknown movement type with a negative amount -> OUT",
    )

    print("\n client-only defaults now live in the schema")
    check(
        one("SELECT is_defect FROM work_logs WHERE id = 9401") is False,
        "NULL is_defect -> false, matching what the defect report already read",
    )
    check(
        one("SELECT is_defect FROM work_logs WHERE id = 9402") is True,
        "an explicit defect flag was left alone",
    )
    check(
        one("SELECT time_period FROM work_logs WHERE id = 9401") == "MORNING",
        "NULL time_period -> MORNING",
    )
    check(
        one("SELECT time_period FROM work_logs WHERE id = 9403") == "EVENING",
        "an explicit phase was left alone",
    )
    check(
        one("SELECT is_active FROM battery_configs WHERE id = 9901") is False,
        "NULL is_active -> archived: it was invisible to foremen all along, "
        "and true would silently put it back on every tablet",
    )
    check(
        one("SELECT status FROM production_orders WHERE id = 9951") == "placed",
        "NULL order status -> active (A-7), which e5b8c2f7a931 then writes as placed",
    )

    print("\n the warehouse")
    check(
        one("SELECT current_stock FROM materials WHERE id = 9601") == 0,
        "negative stock -> 0",
    )
    check(
        one("SELECT current_stock FROM materials WHERE id = 9602") == 0,
        "NULL stock -> 0",
    )
    check(
        one("SELECT current_stock FROM materials WHERE id = 9603") == 0,
        "NaN stock -> 0",
    )
    check(
        one("SELECT current_stock FROM materials WHERE id = 9604") == 0,
        "a stock figure that would overflow numeric -> 0, instead of failing the migration",
    )
    check(
        one("SELECT current_stock FROM materials WHERE id = 9605") == 40,
        "a stock figure that was fine was left alone",
    )
    # By id: `battery_name` is gone at head («Ж-4e»), and the survivor was
    # pointed at a card by hand in [31/95].
    check(
        one("SELECT count(*) FROM battery_specs WHERE id IN (9801, 9802)") == 1,
        "one bill-of-material line per battery and material",
    )
    check(
        one("SELECT quantity_per_unit FROM battery_specs WHERE id = 9802") == 3,
        "the surviving line is the one last written",
    )
    check(
        one("SELECT quantity_per_unit FROM battery_specs WHERE id = 9803")
        == Decimal("1.5"),
        "a negative consumption norm -> its absolute value",
    )

    print("\n deleting a worker no longer deletes the timesheet")
    check(
        one(
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conname = 'attendances_worker_id_fkey'"
        )
        == "n",
        "attendances.worker_id is ON DELETE SET NULL (D-3), not CASCADE",
    )
    check(
        one(
            "SELECT is_nullable FROM information_schema.columns WHERE table_name = 'attendances' "
            "AND column_name = 'worker_id'"
        )
        == "YES",
        "attendances.worker_id accepts NULL, so the SET NULL has somewhere to go",
    )
    check(
        one(
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conname = 'shifts_foreman_id_fkey'"
        )
        == "n",
        "shifts.foreman_id is ON DELETE SET NULL (D-4), not RESTRICT",
    )

    print("\n the specialization dictionary")
    check(
        one("SELECT count(*) FROM specializations WHERE is_retired = false") >= 14,
        "the assignable posts are seeded",
    )
    check(
        # Captured as «мотальник»; f3b8d2c6a917 slugged the code, the flag rode
        # along with its row.
        one("SELECT is_retired FROM specializations WHERE code = 'motalnyk'") is True,
        "a legacy free-text post was captured as retired, not made assignable",
    )
    check(
        one(
            "SELECT count(*) FROM specializations WHERE code IN "
            "('sub_admin', 'super_admin', 'hr')"
        )
        == 0,
        "a BUNDLE code is still not a post code: a dictionary row spelled 'super_admin' "
        "would be a second, unguarded way of becoming management, because since D1 the "
        "post is what hands the bundle out. 'director' and 'shift_supervisor' left this "
        "list in b6e4d9a2c751 — they are job titles two people already carry in "
        "workers.specialization, and neither names a bundle any more",
    )
    check(
        one("SELECT specialization FROM workers WHERE id = 9005") == "motalnyk",
        "the worker holding the legacy post moved WITH his dictionary row when "
        "f3b8d2c6a917 slugged it — what he reads («мотальник») now lives in label_uk",
    )

    print("\n the two job titles the org chart puts back")
    check(
        one("SELECT count(*) FROM specializations WHERE code = 'director'") == 1
        and one("SELECT count(*) FROM specializations WHERE code = 'shift_supervisor'")
        == 1,
        "«Директор» and «Керівник зміни» are dictionary rows now, exactly one each. "
        "b6e4d9a2c751 writes those codes literally, because slugify_post_code turns the "
        "two labels into 'dyrektor' and 'kerivnyk_zminy' — and a row under either of "
        "those would have described nobody, since the two people already carry the "
        "English strings in workers.specialization",
    )
    check(
        one("SELECT is_retired FROM specializations WHERE code = 'director'") is False
        and one("SELECT is_retired FROM specializations WHERE code = 'shift_supervisor'")
        is False,
        "and both are assignable rather than seeded out of use. «Керівник зміни» is the "
        "one that had to be REPAIRED here: this database already held it, typed in by "
        "hand and then retired, and the INSERT falls through ON CONFLICT (code) without "
        "looking at the flag. A post that exists and refuses every assignment is the "
        "shape b4e9a1f2c703 had to repair once already, and it reads as success in "
        "every line of the deploy log",
    )
    check(
        one("SELECT display_order FROM specializations WHERE code = 'shift_supervisor'")
        == 7,
        "and the rest of that hand-typed row was left alone: its place in the "
        "director's drag-order is still the 7 he gave it, not the 0 the INSERT would "
        "have written. Repair one column, then rely on the row — a migration that "
        "rewrote the whole row to fix the retirement would silently move a post in "
        "«Довідник посад», and nothing on any screen would connect that to a deploy",
    )
    check(
        one("SELECT label_uk FROM specializations WHERE code = 'director'") == "Директор"
        and one("SELECT label_uk FROM specializations WHERE code = 'shift_supervisor'")
        == "Керівник зміни",
        "each reads its Ukrainian name on screen rather than its own slug — since "
        "f3b8d2c6a917 the code and the name are two columns, and every roster, sheet "
        "and dropdown displays the second one",
    )
    check(
        one(
            "SELECT count(*) FROM specializations s "
            "WHERE s.code IN ('director', 'shift_supervisor') "
            "AND s.default_role_code <> 'post_' || s.id::text"
        )
        == 0,
        "and each owns its own hidden bundle like every post since D1. The migration "
        "has to write the row pointing at its clone SOURCE first — the column is NOT "
        "NULL under a RESTRICT foreign key, so there is nothing else to point at "
        "before the clone exists — and repoint it afterwards; a row left pointing at "
        "the source would put «Права посади» in charge of the director's real bundle",
    )
    # This particular clone was cut in the FIRST pass over head and only
    # recognised in the second: worker 9017 carries the post, so the rollback in
    # between could not delete the dictionary row, and the row kept its bundle
    # with it. That is how the «this post already owns its own bundle» branch
    # comes to run at all here. There is nothing separate to assert about it:
    # the branch it skips is idempotent by construction — the roles INSERT and
    # the rights copy are both ON CONFLICT DO NOTHING and the repoint would
    # write the value already in the column — and that idempotence is exactly
    # why skipping is safe. What the skip buys is the log line, and the promise
    # that a right the director unticked in «Права посади» is not quietly
    # copied back in from the source bundle on the next deploy.
    check(
        one(
            "SELECT r.rank FROM roles r JOIN specializations s "
            "ON r.code = s.default_role_code WHERE s.code = 'director'"
        )
        == 6
        and one(
            "SELECT count(*) FROM role_permissions rp JOIN specializations s "
            "ON rp.role_code = s.default_role_code WHERE s.code = 'director'"
        )
        == 27,
        "the director's post bundle is a clone of «Директор»: rank 6 and all nineteen "
        "rights, +1 print_for_others from e3a9f6c1b724, whose post arm reaches every "
        "post bundle carrying the trainee series, +2 shop-floor rights from "
        "a3f7d1c5e982, whose post arm reaches every post bundle holding the control "
        "panel, +2 from a7d2e9c4b163 — manage_printers and view_action_logs, whose "
        "arms reach every bundle holding manage_system — a post clone of «Директор» "
        "holds it, so both splits follow him onto his own row; +1 lead_everyone from "
        "d4a8f2c6e917 (Batch Х, 07.10.2026), whose holders arm reaches every bundle with "
        "view_all_logs, the clone included; +1 correct_production from c9e4a7d2f158 "
        "(«КЯ-4»), whose holders arm reaches every bundle with manage_production; +1 "
        "correct_exported_day from e7b3d9f2a614 («Х-9», 29.10.2026), whose holders arm "
        "reaches every bundle with manage_system — the clone holds it. "
        "The clone source is the whole safety "
        "of this — cut from «Працівник», which is what seed_post_bundle defaults to, "
        "the first ordinary save in his dossier would drop the director to rank 0",
    )
    check(
        one(
            "SELECT r.rank FROM roles r JOIN specializations s "
            "ON r.code = s.default_role_code WHERE s.code = 'shift_supervisor'"
        )
        == 5
        and one(
            "SELECT count(*) FROM role_permissions rp JOIN specializations s "
            "ON rp.role_code = s.default_role_code WHERE s.code = 'shift_supervisor'"
        )
        == 16,
        "and the shift's post bundle is a clone of «Керівник зміни»: rank 5 and the "
        "eleven rights of «Операційний день», the shape the owner chose on 05.09.2026, "
        "+1 print_for_others from e3a9f6c1b724 — the same post arm, the same split — "
        "and +2 shop-floor rights from a3f7d1c5e982, whose post arm reaches the clone "
        "through the control panel it holds, +1 lead_everyone from d4a8f2c6e917 through "
        "the view_all_logs it holds, +1 correct_production from c9e4a7d2f158 through the "
        "manage_production it holds. The director's ten rights of the same file reached the "
        "builtin «Керівник зміни» by code and not this clone: that arm is guarded on "
        "is_builtin, and a post's own bundle is the director's to tick",
    )
    check(
        one(
            "SELECT r.is_management AND r.long_session AND r.is_post_base "
            "FROM roles r JOIN specializations s ON r.code = s.default_role_code "
            "WHERE s.code = 'shift_supervisor'"
        )
        is True,
        "with the flags carried across by the clone rather than defaulted. Without "
        "long_session its wearer cannot sign in or bind Telegram at all; without "
        "is_management he turns up on the foreman's own roster and in the line "
        "broadcasts; without is_post_base «Права посади» refuses to edit him",
    )

    print("\n days exported before the export history existed")
    check(
        one("SELECT count(*) FROM day_exports WHERE work_date = DATE '2026-03-05'")
        == 1,
        "an already-exported date was given a revision to count from",
    )
    check(
        one("SELECT revision FROM day_exports WHERE work_date = DATE '2026-03-05'")
        == 1,
        "and that revision is 1, so the next export of the date is a correction",
    )
    check(
        one(
            "SELECT drive_file_id IS NULL FROM day_exports WHERE work_date = DATE '2026-03-05'"
        ),
        "with no Drive file id invented for it — the links were only ever in Telegram",
    )
    check(
        one("SELECT count(*) FROM day_exports WHERE work_date = DATE '2026-03-02'")
        == 0,
        "a day that was never exported got no revision",
    )

    print("\n stealth that predates the paperwork")
    check(
        one("SELECT is_hidden FROM workers WHERE id = 9007") is True,
        "an already-hidden worker stayed hidden — a repair may not undo a decision",
    )
    check(
        one("SELECT stealth_reason IS NOT NULL FROM workers WHERE id = 9007"),
        "and was given a reason by c4e8b7d3f2a6, which is what let its constraint go on",
    )
    check(
        one(
            "SELECT count(*) FROM pg_constraint "
            "WHERE conname = 'ck_workers_stealth_reason'"
        )
        == 0,
        "the rule itself is gone at head — hiding somebody no longer demands paperwork",
    )
    check(
        one("SELECT stealth_reason IS NULL FROM workers WHERE id = 9002"),
        "a visible worker got no invented reason",
    )
    check(
        one("SELECT is_hidden_from_rating FROM workers WHERE id = 9002") is False,
        "the rating flag was backfilled false, not left NULL for a filter to miss",
    )

    print("\n roles became data")
    check(
        one("SELECT count(*) FROM roles WHERE is_builtin") == 7,
        "the bundles the code ships with are rows now — seven of them: the original "
        "seven less the two e5b2c8a41f36 retired for naming nothing (a duplicate of "
        "«Керівник» and a rank the plant never staffed), plus «Програміст», plus the "
        "«Керівник зміни» b6e4d9a2c751 put back — not the row that was deleted, but a "
        "new bundle under a new code on the rank that was written for it and left empty",
    )
    # 10 rights at f2a6c9b4d817, plus print_trainee_labels from b7d1c93a0f45,
    # view_warehouse from d8b3f1c6a742, manage_posts from f7d3a2c8e061,
    # override_attendance from a3f6b2e70c94, and export_salary from
    # c3a8f1e7d420. The number is spelled out on purpose: a bundle that
    # silently gains a right in a migration is the one thing this file exists
    # to catch — this check failed the day override_attendance was added and
    # again the day export_salary was, which is what it is for. The last four
    # are splits, not grants: the capability was already inside view_all_logs,
    # manage_system, view_all_logs again, and view_all_logs once more (the
    # payroll workbook, audit M-4); assign_roles from c8f3d1a7b264 is the
    # sixteenth — the same kind of split again, so that putting a bundle on a
    # person stopped requiring the right to rewrite what bundles contain —
    # and archive_workers from d4b7e2a9c163 is the seventeenth, split off
    # delete_workers so that HR could archive without being able to delete.
    # +1 print_for_others from e3a9f6c1b724 (11.09.2026) makes twenty: split
    # off view_all_logs again, the print-for-somebody-else door that read
    # right had been guarding. +2 from a3f7d1c5e982 (11.09.2026) make
    # twenty-two: view_production and manage_production, new rights rather
    # than a split. +1 view_as_other makes twenty-three — f1b3c5e7a802,
    # amended in place for «К-N16b»'s sibling «К-N15b» on 12.09.2026. That
    # one is a grant and is meant to be: the owner asked for the key on
    # «Директор» as well as «Програміст», and a director who does not hold
    # a right cannot untick it either, which is how he switches it off.
    check(
        one("SELECT count(*) FROM role_permissions WHERE role_code = 'super_admin'")
        == 33,
        "«Директор» kept every right it held in the hardcoded map, and gained only the "
        "trainee labels, the warehouse read, the posts dictionary, the attendance "
        "correction, the payroll export, the archive door split out of it, the "
        "two order rights a4e9c1d7b528 seeded (writing one and approving one), and "
        "printing for others, split off view_all_logs by e3a9f6c1b724, the two "
        "shop-floor rights a3f7d1c5e982 seeded, the view-as key f1b3c5e7a802 "
        "seeds and the right to erase a label for good e4c9a7b2f150 seeds, "
        "both onto this bundle and «Програміст» and nowhere else, and the three "
        "a7d2e9c4b163 seeds onto every bundle of rank 5 and up — assigning a post on "
        "one's own section of the floor, and the printers and the journal split off "
        "manage_system, and the device page c6e2a9d4f871 seeds onto this bundle and "
        "«Програміст» and nowhere else, and the two narrow rights of who leads whom "
        "d4a8f2c6e917 (Batch Х, 07.10.2026) seeds onto every bundle of rank 5 and up, "
        "and the registry of shared accesses e3b7c9d2a614 («И-5b», 23.10.2026) seeds "
        "onto this bundle and «Програміст» and nowhere else, and the right to correct the "
        "production book c9e4a7d2f158 («КЯ-4», 25.10.2026) seeds onto every bundle holding "
        "manage_production, and the right to correct a day after its export e7b3d9f2a614 "
        "(«Х-9», 29.10.2026) seeds onto this bundle, «Програміст», «Керівник зміни» and "
        "every bundle holding manage_system. "
        "b6e4d9a2c751 changed the word over this bundle and nothing inside it — this "
        "number is where a relabel that had quietly become a re-permission would show",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions "
            "WHERE role_code = 'hr' AND permission_code = 'manage_posts'"
        )
        == 1,
        "the HR manager keeps the posts dictionary — the owner's ask of 21.08.2026, and "
        "the reason manage_posts was split off manage_system at all",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions "
            "WHERE role_code = 'hr' AND permission_code = 'manage_system'"
        )
        == 0,
        "and nothing else came with it: the audit log, the printer registry and "
        "«скинути явку за день» stayed with «Директор»",
    )
    places = [
        row[0]
        for row in conn.execute(
            "SELECT display_order FROM roles WHERE is_builtin"
        ).fetchall()
    ]
    check(
        len(set(places)) == len(places),
        "no two bundles share a place in the list. The tie this column was added to "
        "settle — two bundles at rank 6 holding the same rights — went with "
        "e5b2c8a41f36, but the column is why b6e4d9a2c751 could put a seventh bundle "
        "between «Програміст» and «Бригадир» without renumbering a single survivor. "
        "Rank is a coarse ladder for «who may edit whom» and cannot sort a list",
    )
    check(
        one("SELECT code FROM roles WHERE is_builtin ORDER BY display_order LIMIT 1")
        == "super_admin",
        "and «Директор» still heads it, at 20, which rank alone cannot decide — two "
        "bundles sit at 6. Place 10 is free and was the obvious slot for a new row; it "
        "is also ABOVE this one, and a supervisor who outranks nobody must not head the "
        "list the director reads as the org chart",
    )
    check(
        one(
            "SELECT count(*) FROM specializations s "
            "WHERE s.default_role_code <> 'post_' || s.id::text"
        )
        == 0,
        "every post defaults to its own hidden bundle — b8e2d4a7c951 repointed the "
        "column f2a6c9b4d817 seeded with «Працівник», and the clone carries exactly "
        "what the old default granted (checked by set below). The two posts "
        "b6e4d9a2c751 adds obey the same rule, and they are the first whose clone "
        "source is something other than «Працівник»",
    )
    check(
        one(
            "SELECT count(*) FROM pg_constraint WHERE conname = 'ck_workers_system_role'"
        )
        == 0,
        "the CHECK naming seven roles is gone",
    )
    check(
        one(
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conname = 'fk_workers_system_role'"
        )
        == "r",
        "and the FK replacing it is ON DELETE RESTRICT — a worn bundle cannot vanish",
    )

    print("\n and their names are Ukrainian, which b8e2d4a7c951 shipped them without")
    label_of = lambda spec: one(  # noqa: E731
        "SELECT r.label_uk FROM roles r JOIN specializations s ON r.code = 'post_' || s.id "
        f"WHERE s.code = '{spec}'"
    )
    check(
        label_of("programmer") == "Програміст",
        "a seeded English code is translated — «Права доступу» said «programmer» in production",
    )
    # The two director-typed codes below were Cyrillic when e1a9d7c3b204
    # labelled their bundles; f3b8d2c6a917 has since slugged the CODES while
    # the bundle labels stay exactly what the director typed. «Студент» slugs
    # to `student_2` — the seeded `student` already owns the plain slug, and
    # the collision suffix is what keeps two same-named posts two posts.
    check(
        label_of("student_2") == "Студент",
        "a code the director typed in Ukrainian keeps its label through the re-code",
    )
    check(
        label_of("nachalnyk_tsekhu") == "начальник цеху",
        "including one nobody would find in the dictionary of translations",
    )
    check(
        label_of("connector_solderer") == "Паяльник конекторів (нічна зміна)",
        "and a label a person edited outlives the repair — the dictionary is a "
        "default, not an authority over what somebody wrote",
    )
    check(
        one(
            "SELECT count(*) FROM roles WHERE is_post_base AND label_uk ~ '^[a-zA-Z_]+$'"
        )
        == 0,
        "no post bundle is left holding a latin identifier where a name belongs",
    )

    print("\n two bundles leave the access map")
    check(
        one("SELECT count(*) FROM roles WHERE code IN ('director', 'shift_supervisor')")
        == 0,
        "«Директор» and «Керівник зміни» are gone from «Права доступу»",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions "
            "WHERE role_code IN ('director', 'shift_supervisor')"
        )
        == 0,
        "and their rights went with them, rather than staying behind as rows a bundle "
        "created tomorrow under the same code would silently inherit",
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9011") == "super_admin",
        "the «Директор» in the fixture came out holding «Керівник» — the same fourteen "
        "rights at the same rank, which is what made the two names one bundle",
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9010") == "sub_admin",
        "and the «Керівник зміни» came out holding «Бригадир». fk_workers_system_role "
        "is RESTRICT: a migration that deleted the bundle first would not have demoted "
        "him, it would have refused to start — which on the plant's server is the "
        "backend not coming up",
    )
    check(
        one("SELECT role_notice_from FROM workers WHERE id = 9011") is None,
        "neither move left a «вашу роль змінено» stamp. The notice screen renders the "
        "old bundle through role_label(), which falls back to the raw code once the "
        "row is deleted, so the stamp would have greeted him with «director»",
    )
    # The post is queried by its post-f3b8d2c6a917 slug: the row that was typed
    # in as «начальник цеху» carries the code `nachalnyk_tsekhu` at head.
    check(
        one(
            "SELECT count(*) FROM role_permissions rp "
            "JOIN specializations s ON rp.role_code = s.default_role_code "
            "WHERE s.code = 'nachalnyk_tsekhu' AND rp.permission_code NOT IN "
            "(SELECT permission_code FROM role_permissions WHERE role_code = 'worker')"
        )
        == 0,
        "a post whose default bundle was «Директор» fell back to «Працівник», the floor "
        "— the FK under that column is RESTRICT too. Its Д1 clone still grants nothing "
        "beyond «Працівник», so the fallback survived the repoint",
    )
    check(
        one("SELECT is_retired FROM specializations WHERE code = 'nachalnyk_tsekhu'")
        is True,
        "and nothing else on the post moved: it is still retired, so the repair did not "
        "hand a withdrawn job title back to the person filling in a hiring form",
    )
    check(
        one("SELECT display_order FROM specializations WHERE code = 'nachalnyk_tsekhu'")
        == 88,
        "and still sits where the director put it",
    )
    check(
        one("SELECT count(*) FROM admin_action_logs WHERE description LIKE '%D010%'")
        == 1,
        "and the demotion is in the journal by name and payroll number. The downgrade "
        "puts the two bundles back but cannot say who held them, so this row is the "
        "only place a person can read back what deploy day did to somebody's rights",
    )

    print("\n the devices somebody is signed in on")
    check(
        one(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_name = 'worker_sessions'"
        )
        == 1,
        "the table exists after a chain that started broken — it is new, so there was "
        "nothing to repair, but it still has to survive the same run as everything "
        "before it",
    )
    check(
        one(
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conname = 'fk_worker_sessions_worker_id'"
        )
        == "c",
        "and its foreign key is ON DELETE CASCADE, unlike every other reference to "
        "workers in this schema. A shift or a print is a fact about the plant's "
        "history; a session is a live credential, and a deleted person's credentials "
        "have no business outliving them",
    )
    check(
        one(
            "SELECT count(*) FROM pg_constraint "
            "WHERE conname = 'uq_worker_sessions_jti'"
        )
        == 1,
        "`jti` is unique. It is what a cookie names its device by, and two rows under "
        "one id would make signing out of one device end whichever the query happened "
        "to return",
    )
    check(
        one(
            "SELECT count(*) FROM pg_indexes WHERE indexname = 'ix_worker_sessions_jti'"
        )
        == 1,
        "and it is indexed: that lookup runs on every authenticated request, so a "
        "sequential scan here is a sequential scan on the whole site",
    )

    print("\n labels for a trainee")
    check(
        one(
            "SELECT count(*) FROM print_logs WHERE id IN (9501, 9502) "
            "AND trainee_code IS NULL"
        )
        == 2,
        "years of print rows pass ck_print_logs_trainee untouched — the CHECK is "
        "NULL-safe, so there was nothing to repair and nothing was invented",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions rp JOIN roles r "
            "ON r.code = rp.role_code WHERE rp.permission_code = "
            "'print_trainee_labels' AND r.is_post_base IS NOT TRUE"
        )
        == 5,
        "the right reached exactly the builtin bundles whose holders meet trainees: "
        "five when b7d1c93a0f45 handed it out, three after e5b2c8a41f36 retired two "
        "of the five, four since «Програміст» arrived holding everything the owner "
        "holds, and five again since b6e4d9a2c751 seeded «Керівник зміни» with it — "
        "nobody meets a trainee more often than the man running the shift. Post "
        "clones (the two senior posts carry it since b8e2d4a7c951) counted apart",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = "
            "'print_trainee_labels' AND role_code IN ('worker', 'hr')"
        )
        == 0,
        "and not the line worker, who prints only their own labels, nor hr",
    )
    check(
        one("SELECT count(*) FROM role_permissions WHERE role_code = 'night_lead'")
        == 1,
        "a bundle the director invented was left exactly as found — who prints for "
        "trainees is their decision to make, not a migration's",
    )

    print("\n printing for somebody else gets its own key")
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'print_for_others' "
            "AND role_code IN ('super_admin', 'programmer', 'shift_lead', 'sub_admin', "
            "'senior')"
        )
        == 5,
        "the five builtin bundles e3a9f6c1b724 names by code hold it — the same five "
        "the image ships it in",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'print_for_others' "
            "AND role_code IN ('worker', 'hr')"
        )
        == 0,
        "and not the line worker, who prints only their own labels, nor hr, who holds "
        "no print_labels for it to extend",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions rp JOIN specializations s "
            "ON rp.role_code = s.default_role_code WHERE s.code = 'senior_solderer' "
            "AND rp.permission_code = 'print_for_others'"
        )
        == 1,
        "the senior solderer's post bundle holds it. This is the arm that reaches the "
        "floor: since Д1 a senior wears his post's post_{id} clone and never `senior` "
        "itself, so the builtin arm alone would have changed nothing for him",
    )
    check(
        one(
            "SELECT count(*) FROM roles r WHERE r.is_post_base AND EXISTS ("
            "SELECT 1 FROM role_permissions t WHERE t.role_code = r.code "
            "AND t.permission_code = 'print_trainee_labels') AND NOT EXISTS ("
            "SELECT 1 FROM role_permissions f WHERE f.role_code = r.code "
            "AND f.permission_code = 'print_for_others')"
        )
        == 0,
        "and so does every other post bundle carrying the trainee series — a post "
        "that prints for a trainee is a post that stands at the printer for others",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions a WHERE a.permission_code = 'print_labels' "
            "AND EXISTS (SELECT 1 FROM role_permissions v WHERE v.role_code = a.role_code "
            "AND v.permission_code = 'view_all_logs') AND NOT EXISTS (SELECT 1 FROM "
            "role_permissions f WHERE f.role_code = a.role_code "
            "AND f.permission_code = 'print_for_others')"
        )
        == 0,
        "every bundle that held print_labels beside view_all_logs — the pair that "
        "printed for somebody else the day before — holds the new right: the split "
        "renamed a capability and was not allowed to take one away",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'print_desk' "
            "AND permission_code = 'print_for_others'"
        )
        == 1,
        "including a bundle the director invented. The view_warehouse reasoning, not "
        "the trainee-labels one: this migration gave an existing capability a name, "
        "and passing the director's own bundle over would have shut a door already open",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'print_for_others' "
            "AND role_code IN ('night_lead', 'stock_keeper')"
        )
        == 0,
        "and no further. `night_lead` holds view_own_logs and nothing else, so it was "
        "left exactly as found; `stock_keeper` holds view_all_logs without "
        "print_labels, and the read right alone never printed a label for anybody",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions f "
            "WHERE f.permission_code = 'print_for_others' AND NOT EXISTS ("
            "SELECT 1 FROM roles r WHERE r.code = f.role_code AND ("
            "(r.is_builtin AND r.code IN ('super_admin', 'programmer', 'shift_lead', "
            "'sub_admin', 'senior')) "
            "OR (r.is_post_base AND EXISTS (SELECT 1 FROM role_permissions t "
            "WHERE t.role_code = r.code AND t.permission_code = 'print_trainee_labels')) "
            "OR (EXISTS (SELECT 1 FROM role_permissions a WHERE a.role_code = r.code "
            "AND a.permission_code = 'print_labels') AND EXISTS (SELECT 1 FROM "
            "role_permissions v WHERE v.role_code = r.code "
            "AND v.permission_code = 'view_all_logs'))))"
        )
        == 0,
        "and nobody holds it for any other reason: every holder is one of the five, a "
        "post bundle with the trainee series, or a bundle that already printed for "
        "others — exactly the three arms, and a fourth reach would be a grant nobody "
        "decided",
    )
    check(
        one("SELECT granted_permissions FROM workers WHERE id = 9570")
        == ["view_all_logs", "print_for_others", "lead_everyone"],
        "a line worker personally handed view_all_logs printed for others yesterday, and "
        "still can: the split is carried into his own granted_permissions, because his "
        "bundle does not carry it and the no-right refusal would otherwise meet him on "
        "deploy morning. The third entry is d4a8f2c6e917's (Batch Х, 07.10.2026) mirror of "
        "the same tick: the roster stopped reading view_all_logs for «sees everybody», so a "
        "card that said it by hand says lead_everyone too",
    )
    check(
        one("SELECT granted_permissions FROM workers WHERE id = 9572")
        == ["print_labels", "print_for_others"],
        "and so is a wearer of a view_all_logs bundle personally handed print_labels — "
        "either half of the pair may be the personal one",
    )
    check(
        one("SELECT revoked_permissions FROM workers WHERE id = 9571")
        == ["view_all_logs", "print_for_others", "lead_everyone"],
        "a foreman whose view_all_logs was personally revoked printed for nobody, and "
        "the new row on his bundle does not open that door: the revocation is carried — "
        "and d4a8f2c6e917 carries it once more onto lead_everyone, which his bundle gains "
        "through the view_all_logs it holds",
    )
    check(
        one("SELECT revoked_permissions FROM workers WHERE id = 9573")
        == ["view_all_logs", "lead_everyone"]
        and one("SELECT granted_permissions FROM workers WHERE id = 9573") == [],
        "a senior's revocation of a read right his bundle never held took nothing away, "
        "so it is not carried — carrying it would undo the N4 repair for the very man it "
        "was made for. d4a8f2c6e917's mirror reads the array, not the bundle, so the "
        "refusal of «sees everybody» is copied as a refusal of lead_everyone: it takes "
        "nothing away either",
    )
    check(
        one("SELECT granted_permissions FROM workers WHERE id = 9574")
        == ["view_all_logs", "lead_everyone"]
        and one("SELECT revoked_permissions FROM workers WHERE id = 9574")
        == ["print_labels"],
        "and a worker with print_labels revoked, who printed nothing at all, is handed "
        "nothing by this seed — only d4a8f2c6e917's mirror of his own view_all_logs tick",
    )
    carried = [
        row[0]
        for row in conn.execute(
            "SELECT description FROM admin_action_logs WHERE action_type = 'Доступ' "
            "AND admin_name = 'Система (міграція)' "
            "AND description LIKE '%«Друкує етикетки за інших»%'"
        ).fetchall()
    ]
    check(
        len(carried) == 3
        and all(
            sum(f"({code})" in line for line in carried) == 1
            for code in ("D570", "D571", "D572")
        ),
        "each carried deviation is in the journal by name and payroll number, exactly "
        "once, signed like every other deploy line — a right appearing in a dossier "
        "overnight with no line saying why is one nobody can account for",
    )

    print("\n the warehouse door gets its own key")
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'view_warehouse' "
            "AND role_code = 'hr'"
        )
        == 0,
        "«HR-Менеджер» is the one bundle that came out of the split without the "
        "warehouse — the whole reason the right was split off view_all_logs",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'hr' "
            "AND permission_code = 'view_all_logs'"
        )
        == 1,
        "and kept view_all_logs, because the attendance calendar is built on it",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions rp WHERE rp.permission_code = 'view_all_logs' "
            "AND rp.role_code <> 'hr' AND rp.role_code IS DISTINCT FROM "
            "(SELECT default_role_code FROM specializations WHERE code = 'hr_manager') "
            "AND rp.role_code IS DISTINCT FROM "
            "(SELECT default_role_code FROM specializations WHERE code = 'group_leader') "
            "AND NOT EXISTS (SELECT 1 FROM role_permissions w "
            "WHERE w.role_code = rp.role_code AND w.permission_code = 'view_warehouse')"
        )
        == 0,
        "every other holder of view_all_logs kept the screen it already opened — the "
        "split renamed a capability and was not allowed to take one away. The one other "
        "exception is «HR-менеджер»'s hidden bundle, which c7e3a1d9b620 clones from "
        "«HR-Менеджер» itself: a post base that hands out exactly what its one wearer "
        "already holds inherits her exception too, and did not lose a door either. The "
        "third is «Груп лідер»'s own base, and that one is a decision rather than an "
        "inheritance: a7d2e9c4b163 takes the warehouse and the day export off that post "
        "on the owner's word of 20.09.2026, while the attendance calendar it keeps is "
        "built on view_all_logs — so the two rights part company there on purpose",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'stock_keeper' "
            "AND permission_code = 'view_warehouse'"
        )
        == 1,
        "including a bundle the director invented. This is the deliberate difference "
        "from the trainee labels above: that migration handed out NEW capability and "
        "had no business touching an invented bundle, while this one gave an existing "
        "capability a name — passing it over would have shut a door already open",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'night_lead' "
            "AND permission_code = 'view_warehouse'"
        )
        == 0,
        "and no further: a bundle that never opened the warehouse did not acquire it",
    )

    print("\n when a person was marked, not when the statement was handed in")
    check(
        one(
            "SELECT marked_at = TIMESTAMPTZ '2026-03-02 17:05+02' "
            "FROM attendances WHERE id = 9202"
        ),
        "a mark on a submitted statement took that statement's time — the best thing "
        "the shift can honestly say about when somebody decided",
    )
    check(
        one(
            "SELECT marked_at = TIMESTAMPTZ '2026-03-06 11:20+02' "
            "FROM attendances WHERE id = 9206"
        ),
        "and one on a draft fell back to its last autosave, which is the only time an "
        "unsubmitted day has at all",
    )
    check(
        one("SELECT marked_at IS NULL FROM attendances WHERE id = 9204"),
        "a shift carrying neither stamp left the time empty — an invented one would "
        "read on the calendar as a precise fact",
    )
    check(
        one(
            "SELECT count(*) FROM attendances "
            "WHERE marked_at > TIMESTAMPTZ '2026-06-01'"
        )
        == 0,
        "and no row was stamped with the moment of the deploy: since PostgreSQL 11 "
        "ADD COLUMN with a DEFAULT fills every existing row, so e4a9c7b2f651 adds the "
        "column bare, backfills, and only then sets the default",
    )

    print("\n three printers, seeded as a photograph of the code they replaced")
    check(
        one(
            "SELECT usb_serial = '250207F4' AND width_mm = 30 AND height_mm = 20 "
            "AND gap_mm = 2 AND darkness = 12 AND speed = 5 FROM printers WHERE code = 'people'"
        ),
        "the worker-sticker printer kept every number printer_service hardcoded — a "
        "wrong one here does not fail, it prints onto the wrong roll and nobody finds "
        "out until somebody collects the labels",
    )
    check(
        one(
            "SELECT usb_serial = '254607DA' AND width_mm = 65 AND height_mm = 20 "
            "AND gap_mm = 3 AND darkness = 12 AND speed = 4 FROM printers "
            "WHERE code = 'batteries'"
        ),
        "and so did the battery printer",
    )
    check(
        one(
            "SELECT usb_serial = '254607F6' AND width_mm = 58 AND height_mm = 40 "
            "FROM printers WHERE code = 'spec'"
        ),
        "the third machine carries the serial off its own self-test page and the roll "
        "the owner measured — 58x40, not a guess copied off a neighbour",
    )
    check(
        one("SELECT count(DISTINCT usb_serial) FROM printers") == 3,
        "and no two printers answer to one serial: 254607DA and 254607F6 are one batch "
        "apart, and a copy-paste between them is invisible until the rolls come out wrong",
    )
    check(
        one(
            "SELECT count(*) FROM label_kinds k WHERE NOT EXISTS "
            "(SELECT 1 FROM printers p WHERE p.code = k.printer_code)"
        )
        == 0,
        "every label kind points at a printer that exists — the FK is RESTRICT, so the "
        "database refuses to lose the machine a sticker is still assigned to",
    )
    check(
        one(
            "SELECT count(*) FROM label_kinds WHERE printer_code = 'spec' "
            "AND code <> 'unit_qr'"
        )
        == 1,
        "the third machine is left carrying the extended battery label alone — the box "
        "label moved off it on 22.08.2026. The unit label a3f7d1c5e982 put beside it "
        "is checked with the rest of the shop floor",
    )
    check(
        one("SELECT printer_code = 'batteries' FROM label_kinds WHERE code = 'box'"),
        "and it came back pointing at the long 65x20 roll even though the whole row had "
        "been deleted first: an UPDATE would have moved nothing and reported success",
    )
    check(
        one("SELECT count(*) FROM printers WHERE code = 'batteries'") == 1,
        "the machine it points at was re-seeded before it was pointed at, because the FK "
        "is RESTRICT and a missing printer is a deploy that will not start",
    )
    check(
        one("SELECT count(*) FROM printers WHERE graphic_invert") == 0,
        "and every one of them came out of b3e7a1d5c084 reading «a set bit is "
        "black»: which way a Godex packs a GW bitmap is the one thing nobody can "
        "settle without the machine, so it is a checkbox on the card and the "
        "migration takes the reading that costs a single label to disprove",
    )
    check(
        one(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'printers' AND column_name = 'graphic_invert'"
        )
        == "NO",
        "and NOT NULL, because a NULL polarity is neither black nor white and would "
        "reach the packer as «do not invert» by accident rather than by decision",
    )

    print("\n what a battery card may say about its box and its big label")
    check(
        one("SELECT units_per_box IS NULL FROM battery_configs WHERE id = 9901"),
        "every battery that predates a7d2e4f81c93 reads as «скільки в коробці — "
        "не вказано»: a guessed number here is not a blank field, it is a wrong "
        "count printed on a box and shipped",
    )
    check(
        one("SELECT count(*) FROM battery_label_lines") == 0,
        "and no label line was seeded — the five items off the plant's own labels "
        "are what the screen offers when a card is first opened, not words the "
        "migration puts on a hundred cards nobody chose",
    )
    check(
        refused(conn, "UPDATE battery_configs SET units_per_box = 0 WHERE id = 9901"),
        "a box holding zero batteries is refused, and refused by the database: it "
        "is not «не вказано», it is a division that never terminates",
    )
    check(
        refused(
            conn,
            "INSERT INTO battery_label_lines (battery_id, position, label, "
            "value) VALUES (9901, 1, 'Ємність', "
            "'15 Ah' || chr(13) || chr(10) || '^Q100,3,0')",
        ),
        "and a carriage return inside a value is refused by the schema, not only by "
        "the router: EZPL is a line protocol, so that value hands the printer over "
        "to anyone who can edit a battery card",
    )
    check(
        one(
            "SELECT confdeltype FROM pg_constraint WHERE contype = 'f' AND "
            "conrelid = 'battery_label_lines'::regclass"
        )
        == "c",
        "the FK is ON DELETE CASCADE — a label line without its battery describes "
        "nothing",
    )

    print("\n the director's attendance lock")
    check(
        one("SELECT count(*) FROM attendances WHERE locked_at IS NOT NULL") == 0,
        "every attendance row that predates c4e8b2f7a091 reads as unlocked — two "
        "nullable columns, nothing to repair, and above all nothing invented: a "
        "backfilled lock would freeze historic days against every foreman",
    )
    check(
        one("SELECT count(*) FROM attendances WHERE id = 9204 AND locked_by_id IS NULL")
        == 1,
        "including the rows the earlier repairs had to rewrite",
    )
    check(
        one(
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conname = 'fk_attendances_locked_by_id'"
        )
        == "n",
        "and the FK is ON DELETE SET NULL — deleting a director forgets whose "
        "signature it was, it does not unlock the day",
    )

    print("\n scrap gets a cause")
    check(
        one(
            "SELECT count(*) FROM work_logs WHERE id IN (9401, 9402, 9403) "
            "AND defect_reason IS NULL AND defect_stage IS NULL"
        )
        == 3,
        "every output row that predates d2f9a4c1e7b6 reads as «cause not recorded» — "
        "two nullable columns, and nothing invented for them",
    )
    check(
        one(
            "SELECT count(*) FROM work_logs WHERE id = 9402 AND is_defect = true "
            "AND defect_reason IS NULL"
        )
        == 1,
        "including the historic DEFECT row: the plant has years of scrap nobody was "
        "ever asked to explain, and a backfilled reason would be a guess printed as "
        "a fact in the quality report",
    )
    check(
        one("SELECT count(*) FROM work_logs WHERE defect_stage = task_type") == 0,
        "and defect_stage was NOT copied from task_type — they look alike but answer "
        "different questions, and the copy would read as every foreman in the plant's "
        "history having said «знайдено там само, де й зроблено»",
    )
    check(
        one("SELECT count(*) FROM defect_reasons WHERE is_retired IS NOT TRUE") == 5,
        "the dictionary is seeded with the five reasons the shop already says out loud",
    )
    check(
        one("SELECT count(DISTINCT display_order) FROM defect_reasons") == 5,
        "each at its own position, so the foreman's dropdown has a stable order",
    )

    print("\n a promotion that no longer needs Telegram first")
    check(
        one(
            "SELECT is_nullable FROM information_schema.columns WHERE table_name = 'workers' "
            "AND column_name = 'must_change_password'"
        )
        == "NO",
        "must_change_password is NOT NULL — a leftover NULL reads as neither true nor "
        "false and would slip straight through the gate meant to hold the panel shut",
    )
    check(
        one("SELECT count(*) FROM workers WHERE must_change_password IS NOT FALSE")
        == 0,
        "and every worker that predates c1f7b4e3d902 reads as false: deploy day must "
        "not shove the whole plant's management into a change-your-password form",
    )
    check(
        one(
            "SELECT count(*) FROM workers "
            "WHERE (role_notice_from IS NOT NULL OR role_notice_at IS NOT NULL) "
            "AND id <> 9016"
        )
        == 0,
        "the two notice columns are empty for everybody c1f7b4e3d902 found — the stamp "
        "is written by whoever changes a role, so a backfilled one would greet somebody "
        "with news of a change that never happened. Worker 9016 is the one exception "
        "and is meant to be one: b6e4d9a2c751 really did move him, and this stamp is "
        "the whole way he is told about it",
    )

    print("\n which kind of «no password» an account has")
    check(
        one(
            "SELECT is_nullable FROM information_schema.columns WHERE table_name = 'workers' "
            "AND column_name = 'password_reset_required'"
        )
        == "NO",
        "password_reset_required is NOT NULL — the login screen branches on it to "
        "choose between «вас підвищено» and «ваш пароль скинуло керівництво», and a "
        "NULL is neither",
    )
    check(
        one("SELECT count(*) FROM workers WHERE password_reset_required IS NOT FALSE")
        == 0,
        "and everybody that predates e7a4d1c9b380 reads as false, including the "
        "accounts already sitting there with no password: one of those is a promotion "
        "nobody finished, not a reset, and telling them otherwise would blame "
        "management for something that never happened",
    )

    print("\n the post that is pinned to the top of every list")
    check(
        one("SELECT count(*) FROM specializations WHERE code = 'programmer'") == 1,
        "«Програміст» is there exactly once — the seed is ON CONFLICT DO NOTHING, so "
        "a post the director had already typed in is not duplicated",
    )
    check(
        one("SELECT is_retired FROM specializations WHERE code = 'programmer'")
        is False,
        "and it is back in service: a retired post cannot be assigned to anybody, so "
        "the one the owner asked to pin first would have been pinned and unusable",
    )
    check(
        one(
            "SELECT r.label_uk FROM specializations s JOIN pay_rates r ON r.id = s.pay_rate_id "
            "WHERE s.code = 'programmer'"
        )
        == "Висока",
        "while the director's own settings on it are left alone — un-retiring a post "
        "is a repair, resetting its pay tier would be an opinion",
    )

    print("\n whether a person is in their own attendance list")
    check(
        one(
            "SELECT is_nullable FROM information_schema.columns WHERE table_name = 'workers' "
            "AND column_name = 'can_mark_self'"
        )
        == "NO",
        "can_mark_self is NOT NULL even though the column was already there, nullable "
        "— every reader asks `.is_(True)`, and a NULL is neither",
    )
    check(
        one("SELECT can_mark_self FROM workers WHERE id = 9001") is True,
        "«Бригадир Дубль» may mark himself: f1b6d3e9c257 moved the DEFAULT for the "
        "ranks that have somewhere to record it — until then a senior between shifts "
        "reached the timesheet only if somebody thought of them",
    )
    check(
        one(
            "SELECT count(*) FROM workers WHERE system_role IN ('worker', 'ghost_role') "
            "AND can_mark_self IS NOT FALSE"
        )
        == 0,
        "and a line worker is untouched, an invented bundle at rank 0 with them: their "
        "day is recorded by whoever watched them work, which is what «Явка» is for",
    )
    check(
        one("SELECT can_mark_self FROM workers WHERE id = 9003") is False,
        "a NULL system_role reads as rank 0 rather than falling through the IN() list "
        "— two rows in this fixture have no bundle at all",
    )

    print("\n who may rewrite somebody else's attendance")
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'hr' "
            "AND permission_code = 'override_attendance'"
        )
        == 1,
        "a right somebody had already ticked by hand is not inserted twice",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'override_attendance' "
            "AND role_code IN ('super_admin', 'hr')"
        )
        == 2,
        "both bundles that settle the plant's day hold it — a3f6b2e70c94 granted it to "
        "four, and e5b2c8a41f36 retired two of the four",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'sub_admin' "
            "AND permission_code = 'override_attendance'"
        )
        == 0,
        "«Бригадир» does not — he marks his own shift through the foreman panel, and "
        "erasing anybody's day from behind a READ right is the hole this closes",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'sub_admin' "
            "AND permission_code = 'view_all_logs'"
        )
        == 1,
        "while he still reads the calendar: only the write moved",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'stock_keeper' "
            "AND permission_code = 'override_attendance'"
        )
        == 0,
        "and a bundle the director built with view_all_logs does not pick the write up "
        "by following the capability — that would have reproduced the hole and called "
        "it a migration",
    )

    check(
        one("SELECT action FROM attendance_history WHERE id = 9111") == "override",
        "a history row with an action nobody recognises becomes «override» — the "
        "narrowest claim in the vocabulary — instead of failing the ADD CONSTRAINT",
    )
    check(
        one(
            "SELECT count(*) FROM pg_constraint "
            "WHERE conname = 'ck_attendance_history_action'"
        )
        == 1,
        "and the CHECK the drift dropped is back, one row wider",
    )

    print("\n the payroll workbook gets its own key")
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'export_salary' "
            "AND role_code IN ('super_admin', 'hr')"
        )
        == 2,
        "«Директор» through manage_system, the HR manager by name — the two bundles "
        "c3a8f1e7d420 says it seeds, and no double insert for either",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'sub_admin' "
            "AND permission_code = 'export_salary'"
        )
        == 0,
        "«Бригадир» is the group the right exists to exclude — every foreman could "
        "download what every colleague earns from behind VIEW_ALL_LOGS (audit M-4)",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'night_lead' "
            "AND permission_code = 'export_salary'"
        )
        == 0,
        "a bundle the director invented without manage_system gains nothing — the "
        "grant follows the capability, not the roster of role names",
    )

    print("\n «Програміст», and HR one step up the ladder")
    check(
        one("SELECT rank FROM roles WHERE code = 'hr'") == 4,
        "the HR manager clears rank 3, so a foreman's card is hers to edit — the "
        "photograph and the telephone number the ladder used to refuse her",
    )
    check(
        one("SELECT rank FROM roles WHERE code = 'sub_admin'") == 3,
        "and «Бригадир» did not move with her: the point of the raise is the step "
        "between them, so a migration lifting both would have achieved nothing",
    )
    check(
        one("SELECT rank FROM roles WHERE code = 'programmer'") == 6,
        "«Програміст» sits at full authority — the tier where equals edit equals, so "
        "the owner can take the bundle back from whoever holds it",
    )
    check(
        one("SELECT count(*) FROM role_permissions WHERE role_code = 'programmer'")
        == 35,
        "every right «Директор» holds, plus delete_action_logs and "
        "assign_external_posts — thirty-four since "
        "e3a9f6c1b724 put print_for_others (+1) and a3f7d1c5e982 the two shop-floor "
        "rights (+2) into both bundles, f1b3c5e7a802 the view-as key (+1), "
        "e4c9a7b2f150 the right to erase a label for good (+1) — those two sit "
        "on this bundle and «Директор» and nowhere else — and a7d2e9c4b163 the three "
        "of batch «Р» (+3), which sit on every bundle of rank 5 and up, and "
        "c6e2a9d4f871 the device page (+1), on the two rank-6 bundles only, and "
        "e5b8c2f7a931 the key to the order partner's post (+1), on this bundle alone, and "
        "d4a8f2c6e917 the two rights of who leads whom (+2), on every bundle of rank 5 and up, "
        "and e3b7c9d2a614 the registry of shared accesses (+1), on the two rank-6 bundles only, "
        "and c9e4a7d2f158 the right to correct the production book (+1), on every bundle "
        "holding manage_production, and e7b3d9f2a614 the right to correct a day after its "
        "export (+1), on the three builtin bundles that run a day and every holder of "
        "manage_system",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions "
            "WHERE permission_code = 'assign_roles' AND role_code = 'hr'"
        )
        == 1,
        "the HR manager can put a bundle on a person — without which the rank raise "
        "above buys her nothing, because the route was gated on manage_system",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions "
            "WHERE permission_code = 'assign_roles' AND role_code = 'super_admin'"
        )
        == 1,
        "and «Директор» kept it: the split follows the capability, so every bundle "
        "holding manage_system was seeded the new right and nobody lost a screen",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions "
            "WHERE permission_code = 'assign_roles' AND role_code = 'sub_admin'"
        )
        == 0,
        "«Бригадир» did not gain it. He never held manage_system, and a foreman who "
        "could hand out bundles below his own rank is a foreman promoting his friends",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions "
            "WHERE permission_code = 'delete_action_logs'"
        )
        == 1,
        "and that one right went nowhere else — not to «Директор», who is who the "
        "journal is a record OF. It is data like every other right, so the owner can "
        "still tick it elsewhere from «Системні ролі»; a migration may not",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions rp "
            "JOIN specializations s ON rp.role_code = s.default_role_code "
            "WHERE s.code = 'programmer' AND rp.permission_code NOT IN "
            "(SELECT permission_code FROM role_permissions WHERE role_code = 'worker')"
        )
        == 0,
        "the post «Програміст» still grants what «Працівник» grants: its Д1 bundle was "
        "cloned from the floor, not from its namesake — pointing the post at the "
        "«Програміст» BUNDLE would make typing a job title into a hiring form hand "
        "out delete_action_logs. The bundle is granted from the dossier",
    )

    print("\n the two columns the office kept on paper")
    check(
        one("SELECT employment_kind IS NULL FROM workers WHERE id = 9005"),
        "«офіційно» typed into a hand-added column came out NULL — the right fact in "
        "a vocabulary the CHECK does not know, and leaving it would have failed the "
        "ADD CONSTRAINT and with it the whole upgrade",
    )
    check(
        one("SELECT employment_kind FROM workers WHERE id = 9006") == "unofficial",
        "while a value the vocabulary does know was left alone: clearing the column "
        "wholesale is easier to write and throws away the only paperwork the office "
        "had already entered",
    )
    check(
        refused(
            conn, "UPDATE workers SET employment_kind = 'офіційно' WHERE id = 9002"
        ),
        "and the rule bites now — a fourth spelling reaching this column from any of "
        "the three screens that write it would tint the HR calendar by a string "
        "nobody recognises",
    )
    check(
        not refused(conn, "UPDATE workers SET employment_kind = NULL WHERE id = 9002"),
        "NULL still passes: «не вказано» is the state most of the roster is in, not "
        "an error",
    )
    check(
        not refused(conn, "UPDATE workers SET employment_kind = 'trainee' WHERE id = 9002"),
        "and «стажер» passes since d7a3f9c2e815 — the paper status the office types "
        "in before it decides, widened by dropping and re-creating the CHECK rather "
        "than by trusting whatever shape the constraint had drifted into",
    )
    conn.execute("UPDATE workers SET employment_kind = NULL WHERE id = 9002")

    print("\n «Працює з», backfilled from the timesheet and nowhere else")
    check(
        one("SELECT employed_since = DATE '2026-03-02' FROM workers WHERE id = 9002"),
        "somebody marked present across three days starts on the earliest of them",
    )
    check(
        one("SELECT employed_since = DATE '2026-03-03' FROM workers WHERE id = 9003"),
        "and somebody whose earliest mark says ABSENT starts on the day after it — "
        "`is_present IS TRUE` is the whole difference between a first working day and "
        "the first day a foreman typed the person's name",
    )
    check(
        one("SELECT employed_since IS NULL FROM workers WHERE id = 9001"),
        "a foreman who submits shifts but is never marked present in one comes out "
        "empty, and lands on «До заповнення» — which is honest: the database does "
        "not know, and the office does",
    )
    check(
        one("SELECT employed_since = DATE '2019-04-01' FROM workers WHERE id = 9006"),
        "a date already typed into the hand-added column survived. The correlated "
        "MIN returns NULL for somebody with no marks, so without `WHERE "
        "employed_since IS NULL` this backfill would have erased it",
    )
    check(
        one(
            "SELECT count(*) FROM workers w WHERE w.employed_since IS NOT NULL "
            "AND w.id <> 9006 AND NOT EXISTS (SELECT 1 FROM attendances a "
            "JOIN shifts s ON s.id = a.shift_id "
            "WHERE a.worker_id = w.id AND a.is_present IS TRUE)"
        )
        == 0,
        "and nobody the timesheet is silent about was given a start date — an "
        "invented one reads on the card as a fact somebody checked",
    )

    print("\n what the journal may forget, decided by the database")
    kept = lambda action: one(  # noqa: E731
        "SELECT keep_forever FROM admin_action_logs "
        f"WHERE action_type = '{action}' AND admin_name = 'Директор'"
    )
    # The rows above were written before the column existed. ADD COLUMN of a
    # generated column computes it for every one of them; if it did not, the
    # whole of the plant's history would arrive NULL — and NULL is not TRUE.
    check(
        kept("Фото") is False and kept("Профіль") is False,
        "a photograph and a corrected telephone number written in 2024 are marked cosmetic",
    )
    check(
        kept("Ролі") is True and kept("Доступ") is True,
        "who got which role, and who was handed the panel, are NOT — the audit of "
        "26.08.2026 was about exactly these two lines",
    )
    check(kept("Явка") is True, "and neither is a rewritten attendance mark")
    check(
        kept("Транспорт") is True,
        "an action type nobody had heard of when the policy was written is kept — the "
        "predicate is a NOT IN, so the default is «назавжди»",
    )
    check(
        one("SELECT count(*) FROM admin_action_logs WHERE keep_forever IS NULL") == 0,
        "and no row is undecided: the database computes this column, nothing writes it",
    )
    # Not through `refused()`: that helper watches for a rejected VALUE, and
    # this is a rejected WRITE — PostgreSQL answers a generated column with
    # errors.GeneratedAlways, which is a different branch of the hierarchy.
    try:
        conn.execute(
            "UPDATE admin_action_logs SET keep_forever = true "
            "WHERE action_type = 'Фото'"
        )
        by_hand = False
    except psycopg.errors.GeneratedAlways:
        by_hand = True
    check(
        by_hand,
        "nothing can overwrite it by hand either — not psql, not a migration, not the ORM",
    )
    check(
        one(
            "SELECT count(*) FROM pg_indexes "
            "WHERE indexname = 'ix_admin_action_logs_purgeable'"
        )
        == 1,
        "the partial index the monthly pass reads is in the schema",
    )

    print("\n which posts end, and what they end in")
    # c4d8b1f7a293's answers («Стажер пакувальник» marked, «Студент» not) are
    # now read through what f3b8d2c6a917 did with them: every marked flavour
    # was merged into the one `trainee` row, and the unmarked «Студент» was
    # only re-coded. A flavour surviving the merge, or the student joining it,
    # would each mean one of the two backfills answered wrong.
    trial = lambda code: one(  # noqa: E731
        f"SELECT is_trainee FROM specializations WHERE code = '{code}'"
    )
    check(
        one("SELECT count(*) FROM specializations WHERE is_trainee") == 1
        and trial("trainee") is True,
        "one trial post remains, and it is the English `trainee` — the seeded "
        "flavours AND the hand-typed «Стажер пакувальник» all merged into it",
    )
    check(
        trial("student_2") is False,
        "«Студент» did not: a student goes back to school in September, and merging "
        "them into the trial post would put them on a promotion tablet on day five",
    )
    check(
        trial("welder") is False and trial("packer") is False,
        "and neither is any ordinary post",
    )
    check(
        one("SELECT count(*) FROM specializations WHERE code !~ '^[a-z0-9_]+$'") == 0,
        "no Cyrillic code survived anywhere in the dictionary (owner rule 03.09.2026)",
    )
    ends = lambda code: one(  # noqa: E731
        f"SELECT trainee_next_posts FROM specializations WHERE code = '{code}'"
    )
    check(
        ends("trainee") is None,
        "and the merged trial names no endings — per-flavour endings died with the "
        "flavours, and NULL is what the promotion flow reads as «ask, offer everything»",
    )
    check(
        one("SELECT count(*) FROM specializations WHERE code = 'storekeeper'") == 1,
        "«Комірник» is in the dictionary",
    )
    check(
        one("SELECT count(*) FROM specializations WHERE code = 'connector_solderer'")
        == 1,
        "and «Паяльник конекторів» is there exactly once",
    )
    check(
        one(
            "SELECT r.label_uk FROM specializations s JOIN pay_rates r ON r.id = s.pay_rate_id "
            "WHERE s.code = 'connector_solderer'"
        )
        == "Звичайна",
        "at the rate the DIRECTOR typed, not the one the seed carries — his row was "
        "already there, and ON CONFLICT DO NOTHING is what leaves it alone",
    )
    check(
        one(
            "SELECT display_order FROM specializations WHERE code = 'connector_solderer'"
        )
        == 95,
        "in the place he put it, too",
    )

    print("\n english codes, and the days they must not reprice")
    check(PRICING_BEFORE is not None, "the census at e1a9d7c3b204 was actually taken")
    after = pricing_census(conn)
    # INTERNSHIP_HISTORY lands between the census and head, and its ten
    # stamped low-rate rows cross only Migration B — so «identical» here means
    # exactly those ten more stamps, zero more HIGH ones, and not a qualifying
    # day moved.
    assert PRICING_BEFORE is not None
    expected = (
        PRICING_BEFORE[0],
        PRICING_BEFORE[1] + INTERNSHIP_STAMPED_ROWS,
        PRICING_BEFORE[2],
    )
    check(
        after == expected,
        f"payroll classification is identical: {PRICING_BEFORE} before, {after} after "
        "(high-priced stamps, stamped rows + the seeded internship history, the "
        "trainee's qualifying days)",
    )
    check(
        after[2] == 5,
        "five qualifying days across two trial flavours are still five — the trial "
        "belongs to the PERSON, and a foreman correcting the sub-type mid-week must "
        "not reset it",
    )
    check(
        one("SELECT specialization FROM workers WHERE id = 9014") == "trainee",
        "the trainee wears the merged post",
    )
    check(
        one(
            "SELECT w.system_role = 'post_' || s.id FROM workers w, specializations s "
            "WHERE w.id = 9014 AND s.code = 'trainee'"
        )
        is True,
        "and the merged post's own bundle — her dead flavour's bundle let go of her",
    )
    check(
        one("SELECT token_version FROM workers WHERE id = 9014") == 1,
        "with a token bump: the two bundles could have been edited apart, and a "
        "cookie minted against the old one may not survive the swap",
    )
    check(
        one(
            "SELECT spec_code FROM trainee_promotions "
            "WHERE worker_id = 9014 AND resolved_at IS NULL"
        )
        == "trainee",
        "the open promotion question moved with her, still exactly one and still open",
    )
    check(
        one("SELECT spec_code FROM paid_days WHERE id = 9461") == "trainee"
        and one("SELECT amount FROM paid_days WHERE id = 9461") == 1320,
        "the paid-day receipt names the merged post and its frozen amount did not move",
    )
    answered = lambda column: one(  # noqa: E731
        f"SELECT {column} FROM trainee_promotions "
        "WHERE worker_id = 9015 AND resolved_at IS NOT NULL"
    )
    check(
        answered("chosen_spec") == "motalnyk",
        "a promotion answered before the merge names the post it ended in in English "
        "too — `chosen_spec` is a code stamp like the other five, and the dossier "
        "reads it back years after the question closed",
    )
    check(
        answered("spec_code") == "trainee",
        "and the flavour it ended FROM merged with every other stamp of it",
    )
    check(
        one(
            "SELECT r.label_uk FROM specializations s JOIN pay_rates r ON r.id = s.pay_rate_id "
            "WHERE s.code = 'trainee'"
        )
        == "Звичайна",
        "the merged post still carries the rate it was seeded with: the migration "
        "sets its trial flag and nothing else, because the post's rate is the "
        "director's choice in «Довідник посад» — writing it would reprice every "
        "attendance and paid day ever stamped 'trainee'",
    )
    check(
        one(
            "SELECT r.label_uk FROM attendances a "
            "JOIN specializations s ON s.code = a.spec_code "
            "JOIN pay_rates r ON r.id = s.pay_rate_id WHERE a.id = 9226"
        )
        == "Висока",
        "the senior solderer's day beside her still prices HIGH — nothing was swept "
        "into the low-rate merge that did not belong there",
    )
    check(
        one("SELECT count(*) FROM specializations WHERE label_uk IS NULL") == 0,
        "every dictionary row now says what a person reads",
    )
    check(
        one("SELECT label_uk FROM specializations WHERE code = 'solderer'")
        == "Паяльник",
        "a seeded English code was translated from the migration's frozen snapshot",
    )
    check(
        one("SELECT label_uk FROM specializations WHERE code = 'motalnyk'")
        == "мотальник",
        "and a re-coded legacy post reads exactly as it was typed",
    )
    check(
        one(
            "SELECT count(*) FROM roles r WHERE r.is_post_base AND NOT EXISTS "
            "(SELECT 1 FROM specializations s WHERE 'post_' || s.id = r.code)"
        )
        == 0,
        "no post bundle outlived its dictionary row — rights, dictionary and bundle "
        "went in the order the RESTRICT FKs police",
    )
    conn.execute(
        "INSERT INTO specializations (code, label_uk, is_retired, pay_rate_id) "
        "VALUES ('slug_probe', 'Проба', false, "
        "(SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1))"
    )
    check(
        refused(
            conn,
            "INSERT INTO specializations (code, label_uk, is_retired, pay_rate_id) "
            "VALUES ('Проба Кирилиці', 'Проба', false, "
            "(SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1))",
        ),
        "and the slug CHECK bites: the shape the merge just cleaned out cannot come "
        "back through psql",
    )
    conn.execute("DELETE FROM specializations WHERE code = 'slug_probe'")
    # The worklist itself. The partial unique index is what lets the nightly
    # pass insert blindly (invariant 8), so it has to hold exactly one rule:
    # one OPEN question per person, and any number of closed ones.
    conn.execute(
        "INSERT INTO trainee_promotions "
        "(worker_id, worker_name, spec_code, qualifying_days, ended_on) "
        "VALUES (9005, 'Перевірка Індексу', 'trainee', 5, DATE '2024-05-01')"
    )
    check(
        refused(
            conn,
            "INSERT INTO trainee_promotions "
            "(worker_id, worker_name, spec_code, qualifying_days, ended_on) "
            "VALUES (9005, 'Перевірка Індексу', 'trainee', 5, DATE '2024-05-02')",
        ),
        "one open question per person: a second run of the nightly pass cannot put the "
        "same trainee on a tablet twice",
    )
    conn.execute(
        "UPDATE trainee_promotions SET resolved_at = now(), "
        "resolved_by_name = 'Система', chosen_spec = 'welder' WHERE worker_id = 9005"
    )
    conn.execute(
        "INSERT INTO trainee_promotions "
        "(worker_id, worker_name, spec_code, qualifying_days, ended_on) "
        "VALUES (9005, 'Перевірка Індексу', 'trainee', 5, DATE '2025-05-01')"
    )
    check(
        one("SELECT count(*) FROM trainee_promotions WHERE worker_id = 9005") == 2,
        "but somebody rehired onto a trial post a year later gets a second one",
    )
    check(
        refused(
            conn,
            "UPDATE trainee_promotions SET resolved_at = now() "
            "WHERE worker_id = 9005 AND resolved_at IS NULL",
        ),
        "and a promotion cannot be half-closed — the post, the name and the moment go "
        "in together or not at all",
    )
    conn.execute("DELETE FROM trainee_promotions WHERE worker_id = 9005")

    print("\n internship dates, read from evidence and from nothing else")
    check(
        one("SELECT internship_started_on FROM workers WHERE id = 9014")
        == dt.date(2026, 4, 1),
        "the open case starts on her first qualifying day — the open question is "
        "part of the current internship and must not push the start past itself",
    )
    check(
        one("SELECT internship_ended_on FROM workers WHERE id = 9014") is None,
        "and does not end: she is still a trainee tonight",
    )
    check(
        one("SELECT internship_started_on FROM workers WHERE id = 9520")
        == dt.date(2026, 3, 5),
        "the twice-promoted case starts with her SECOND trial's first qualifying day "
        "— the first internship belongs to the first promotion, not to the card",
    )
    check(
        one("SELECT internship_ended_on FROM workers WHERE id = 9520")
        == dt.date(2026, 3, 12),
        "and ends on the Kyiv day the last answer landed, not the fifth shift — the "
        "gap between the rule and the person is real time",
    )
    check(
        one(
            "SELECT count(*) FROM workers WHERE id = 9521 AND "
            "internship_started_on IS NULL AND internship_ended_on IS NULL"
        )
        == 1,
        "no trainee history backfills to NULL, not to an invented date",
    )
    check(
        one("SELECT count(*) FROM workers WHERE employment_kind_since IS NOT NULL") == 0,
        "«оформлення з» is backfilled from nothing: there was no evidence, so there "
        "is no date",
    )
    check(
        refused(
            conn,
            "UPDATE workers SET internship_started_on = DATE '2026-05-01', "
            "internship_ended_on = DATE '2026-04-01' WHERE id = 9521",
        ),
        "and the pair cannot read backwards: an internship that ends before it "
        "starts is refused by the schema, whichever writer tries",
    )

    print("\n the per-worker journal, and what its schema refuses")
    # Nothing to repair for b5d8e2c1a794 — the table is brand new and, with
    # create_all() gone from prestart, cannot pre-exist. What CAN be checked
    # is that the schema it built enforces its contract from day one.
    conn.execute(
        "INSERT INTO workers (id, full_name, unique_code, system_role, is_hidden) "
        "VALUES (9530, 'Журнальна Перевірка', 'D530', 'worker', false)"
    )
    conn.execute(
        "INSERT INTO worker_journal (worker_id, actor_name, action_type, details) "
        "VALUES (9530, 'Директор Заводу', 'payout', 'Виплату проведено: 1600 грн')"
    )
    check(
        one("SELECT count(*) FROM worker_journal WHERE worker_id = 9530") == 1,
        "a journal line lands, stamped by the database's own clock",
    )
    check(
        refused(
            conn,
            "INSERT INTO worker_journal (worker_id, actor_name, action_type, details) "
            "VALUES (9530, 'Директор Заводу', 'Виплата', 'кирилиця замість коду')",
        ),
        "a Cyrillic action_type is refused by the schema — the English-codes rule "
        "is a constraint here, not a convention",
    )
    conn.execute("DELETE FROM workers WHERE id = 9530")
    check(
        one(
            "SELECT count(*) FROM worker_journal "
            "WHERE details LIKE 'Виплату проведено%' AND worker_id IS NULL"
        )
        == 1,
        "deleting the card keeps the line and forgets only which card it pointed at",
    )

    print("\n a worker's ask is one row, and the schema keeps it that way")
    # c2d7f4b8e163 is another brand-new table — nothing to repair, everything
    # to enforce from the first insert.
    conn.execute(
        "INSERT INTO worker_requests (worker_id, worker_name, kind) "
        "VALUES (9002, 'Робітник Один', 'payout')"
    )
    check(
        refused(
            conn,
            "INSERT INTO worker_requests (worker_id, worker_name, kind) "
            "VALUES (9002, 'Робітник Один', 'payout')",
        ),
        "a second open payout ask is refused by name — the impatient thumb gets an "
        "answer, not a second row for the office",
    )
    check(
        refused(
            conn,
            "INSERT INTO worker_requests (worker_id, worker_name, kind) "
            "VALUES (9002, 'Робітник Один', 'dispute')",
        ),
        "a dispute without its day is refused — there is nothing it would dispute",
    )
    check(
        refused(
            conn,
            "INSERT INTO worker_requests (worker_id, worker_name, kind, work_date) "
            "VALUES (9002, 'Робітник Один', 'raise', DATE '2026-03-02')",
        ),
        "and a date on a raise ask is refused — only a dispute names a day",
    )
    check(
        refused(
            conn,
            "UPDATE worker_requests SET status = 'resolved' WHERE worker_id = 9002",
        ),
        "closing without a signature is refused: resolved means signed and stamped",
    )

    print("\n a day is paid once")
    # The whole payments feature rests on one unique constraint. Everything
    # else about it is arithmetic that can be re-run; this is the rule that
    # cannot be re-run, because the second run is somebody paid twice.
    conn.execute(
        "INSERT INTO payouts "
        "(worker_id, worker_name, rate_high, rate_low, total_amount) "
        "VALUES (9005, 'Перевірка Оплат', 200, 160, 1600)"
    )
    payout = one("SELECT id FROM payouts WHERE worker_id = 9005")
    conn.execute(
        "INSERT INTO paid_days "
        "(payout_id, worker_id, work_date, hours, spec_code, amount) "
        f"VALUES ({payout}, 9005, DATE '2025-03-03', 8, 'welder', 1600)"
    )
    check(
        refused(
            conn,
            "INSERT INTO paid_days "
            "(payout_id, worker_id, work_date, hours, spec_code, amount) "
            f"VALUES ({payout}, 9005, DATE '2025-03-03', 8, 'welder', 1600)",
        ),
        "the same day cannot be paid twice, whichever payout the second line hangs off",
    )
    check(
        refused(
            conn,
            "INSERT INTO paid_days "
            "(payout_id, worker_id, work_date, hours, spec_code, amount) "
            f"VALUES ({payout}, 9005, DATE '2025-03-04', 0, 'welder', 0)",
        ),
        "and a day with no hours in it is not a day anybody was paid for",
    )
    conn.execute(f"DELETE FROM payouts WHERE id = {payout}")
    check(
        one("SELECT count(*) FROM paid_days WHERE worker_id = 9005") == 0,
        "deleting a payout takes its day lines with it — a paid day whose receipt is "
        "gone would make a day look settled with nothing behind it",
    )

    print("\n the senior who may hand a shift in, and the HR manager who may not")
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'senior' "
            "AND permission_code = 'submit_reports'"
        )
        == 1,
        "«Старший» holds submit_reports exactly once — a3f7c81b5d24 is an INSERT ... ON "
        "CONFLICT DO NOTHING, so a director who ticked it by hand this morning gains no "
        "duplicate row",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'worker' "
            "AND permission_code = 'submit_reports'"
        )
        == 0,
        "and the line worker did not follow him up — the grant names one bundle, it does "
        "not walk the ladder below it",
    )
    check(
        one(
            "SELECT count(*) FROM workers WHERE system_role = 'hr' "
            "AND archived_at IS NOT NULL AND can_mark_self IS NOT FALSE"
        )
        == 0
        and one(
            "SELECT count(*) FROM workers WHERE system_role = 'hr' "
            "AND archived_at IS NULL AND can_mark_self IS NOT TRUE"
        )
        == 0
        and one("SELECT count(*) FROM workers WHERE system_role = 'hr' AND archived_at IS NULL")
        > 0,
        "HR stopped recording their own day here: f1b6d3e9c257 switched it on for every rank "
        "at or above 1 and swept HR in with the seniors; the owner drew the line by name "
        "on 28.08.2026, and rank cannot express it — HR sits at 4, between the foreman at "
        "3 and the director at 6, both of whom do mark themselves. Read at head every live "
        "HR card marks itself again: d4a8f2c6e917 (Batch Х, 07.10.2026) switches it on for "
        "every live wearer of a management bundle on the owner's word of that day — the "
        "seniors no longer see management, so each management person marks his own day. "
        "An archived card is left as this repair left it",
    )
    check(
        one("SELECT can_mark_self FROM workers WHERE id = 9001") is True,
        "while «Бригадир Дубль» keeps his: the UPDATE is keyed on the one code, so the "
        "ranks either side of HR are untouched",
    )

    print("\n how loud the workshop is told things")
    check(
        one("SELECT announce_gain FROM audio_settings WHERE id = 1") == 250,
        "a database built from scratch announces at 250% of the recording. The default "
        "is not 100 on purpose: the level the recordings are mastered at is the level "
        "the owner could not hear over the machines, so a deploy landing at unity is a "
        "deploy that changed nothing until somebody goes and moves a slider",
    )
    check(
        refused(conn, "UPDATE audio_settings SET announce_gain = 99 WHERE id = 1"),
        "quieter than the recording is refused — turning the announcement down is what "
        "the ducking percentage is for, and this knob only ever goes up",
    )
    check(
        refused(conn, "UPDATE audio_settings SET announce_gain = 301 WHERE id = 1"),
        "and so is louder than 300%, past which the limiter is doing all the work and "
        "the extra decibels arrive as the distortion loudnorm was introduced to end",
    )
    conn.execute(
        "INSERT INTO announcement_slots (time, text, enabled, chime) "
        "VALUES (TIME '10:20', 'Перевірка гучності', false, false)"
    )
    check(
        one("SELECT gain FROM announcement_slots WHERE text = 'Перевірка гучності'")
        is None,
        "a new slot carries no loudness of its own — NULL means «як загальна», so it "
        "follows the plant-wide slider, including when that slider later moves",
    )
    check(
        refused(
            conn,
            "UPDATE announcement_slots SET gain = 99 WHERE text = 'Перевірка гучності'",
        ),
        "a slot's own loudness obeys the same floor as the plant-wide one",
    )
    check(
        refused(
            conn,
            "UPDATE announcement_slots SET gain = 301 "
            "WHERE text = 'Перевірка гучності'",
        ),
        "and the same ceiling",
    )
    conn.execute("DELETE FROM announcement_slots WHERE text = 'Перевірка гучності'")

    print("\n how fast it is read, and who recorded it")
    check(
        one("SELECT speech_tempo FROM audio_settings WHERE id = 1") == 110,
        "150% typed into a hand-added column comes out at the ceiling, not back at "
        "100 — somebody wanted the reading changed in that direction, and the rule "
        "decides only how far it may go",
    )
    check(
        one(
            "SELECT is_nullable FROM information_schema.columns WHERE "
            "table_name = 'audio_settings' AND column_name = 'speech_tempo'"
        )
        == "NO",
        "and the column ends NOT NULL however it got here: an empty tempo is neither "
        "a speed nor «як зараз», and it reaches ffmpeg as a filter string with a hole "
        "in it",
    )
    check(
        refused(conn, "UPDATE audio_settings SET speech_tempo = 59 WHERE id = 1")
        and refused(conn, "UPDATE audio_settings SET speech_tempo = 111 WHERE id = 1"),
        "slower than 60% or faster than 110% is refused — past either end `atempo` "
        "stops sounding like a person reading and starts sounding like a fault",
    )
    check(
        one("SELECT count(*) FROM audio_settings WHERE gong_audio IS NOT NULL") == 0,
        "and no gong was invented: NULL is the ding-dong baked into the image, which "
        "is the one the plant has always heard",
    )
    check(
        one("SELECT audio_source FROM announcement_slots WHERE id = 9702") == "tts",
        "«файл» in the source column becomes «синтезовано» — the safe direction, "
        "because a row wrongly called «upload» is never offered re-recording again, "
        "while a row wrongly called «tts» at worst grows an «Озвучити» button",
    )
    check(
        one(
            "SELECT count(*) FROM announcement_slots WHERE id IN (9701, 9704) "
            "AND audio_source = 'tts'"
        )
        == 2,
        "so does an empty one, and the seeded slots with it — everything recorded "
        "before today was recorded by the synthesiser, by definition",
    )
    check(
        one("SELECT audio_source FROM announcement_slots WHERE id = 9705") == "upload",
        "while a value the vocabulary does know is left alone",
    )
    check(
        one(
            "SELECT is_nullable FROM information_schema.columns WHERE "
            "table_name = 'announcement_slots' AND column_name = 'audio_source'"
        )
        == "NO",
        "and this column too ends NOT NULL with its default, so the next slot anybody "
        "adds says where its bytes came from",
    )
    check(
        refused(
            conn,
            "UPDATE announcement_slots SET audio_source = 'файл' WHERE id = 9701",
        ),
        "the rule bites now: a recording is either synthesised or uploaded, and a "
        "third word here means `is_stale` stops being able to answer",
    )
    new_hash = (
        "encode(sha256(convert_to(coalesce(voice_id, '') || chr(10) || text || "
        "chr(10) || '100', 'UTF8')), 'hex')"
    )
    check(
        one(f"SELECT audio_hash = {new_hash} FROM announcement_slots WHERE id = 9701"),
        "a slot whose signature matched the old formula exactly was rewritten to the "
        "new one at tempo 100 — which is the speed it was recorded at, there being no "
        "other. Without this the plant's sixteen slots all read «Запис застарів» on "
        "deploy day and the repair on offer is sixteen paid re-syntheses",
    )
    check(
        one(f"SELECT audio_hash = {new_hash} FROM announcement_slots WHERE id = 9702"),
        "including one recorded before the house voice was chosen: the formula joins "
        "an absent voice as an empty string, and reading NULL there would rewrite the "
        "row to a signature nothing can ever match",
    )
    check(
        one(
            "SELECT audio_hash = encode(sha256(convert_to('voice-house' || chr(10) || "
            "'Текст до правки', 'UTF8')), 'hex') FROM announcement_slots WHERE id = 9703"
        ),
        "a slot whose text was edited after it was recorded keeps the signature it "
        "had. It disagreed with its own row before this migration and it disagrees "
        "after: that row IS stale, and rewriting it would tell the owner an old mp3 "
        "matches the new words",
    )
    check(
        one(
            "SELECT audio_hash = encode(sha256(convert_to('voice-house' || chr(10) || "
            "'Слова без запису', 'UTF8')), 'hex') FROM announcement_slots WHERE id = 9704"
        ),
        "and a signature with no recording behind it is left where it is — there is "
        "nothing to protect from going stale",
    )
    check(
        one("SELECT audio_hash IS NULL FROM announcement_slots WHERE id = 9705"),
        "nor was one invented for the uploaded recording: it was not derived from the "
        "row, so no arrangement of the row can put it out of date",
    )

    print("\n what an hour costs stops being a browser setting")
    check(
        one("SELECT count(*) FROM payroll_settings") == 1,
        "one settings row for the whole plant, and the row somebody made by hand is "
        "the one that survived — the migration adopted the table it found instead of "
        "insisting on making its own",
    )
    rate_amount = lambda label: one(  # noqa: E731
        "SELECT a.amount FROM pay_rate_amounts a JOIN pay_rates r ON r.id = a.rate_id "
        f"WHERE r.label_uk = '{label}' ORDER BY a.valid_from LIMIT 1"
    )
    check(
        rate_amount("Висока") == Decimal("180.00"),
        "an empty high rate came out at the shipped 180, and «Щ» carried it into the "
        "rate «Висока»: it is not a price anybody chose, and a NULL would have failed "
        "the NOT NULL a line later",
    )
    check(
        rate_amount("Звичайна") == Decimal("165.00"),
        "while 165 beside it was left exactly alone — a price the office had already "
        "settled on, and the rates list starts from it rather than from a default",
    )
    check(
        refused(
            conn,
            "INSERT INTO payroll_settings (id, default_pay_rate_id) "
            "SELECT 2, default_pay_rate_id FROM payroll_settings WHERE id = 1",
        ),
        "a second row is refused now — two settings rows and nothing saying which "
        "one payroll reads is the defect this table exists to remove",
    )
    check(
        refused(
            conn,
            "UPDATE pay_rate_amounts SET amount = 0 WHERE rate_id = "
            "(SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1)",
        ),
        "and an hour cannot cost nothing: a nought here is a full fortnight of work "
        "priced at zero, in a workbook nobody would think to re-check",
    )

    print("\n a screen setting belongs to the account, not to the browser")
    check(
        one("SELECT count(*) FROM worker_ui_settings WHERE worker_id = 9404") == 0,
        "the row for a worker who no longer exists is gone — nothing is lost with it, "
        "and ADD CONSTRAINT reads every row in the table before it agrees to exist",
    )
    check(
        one("SELECT show_employment_tint FROM worker_ui_settings WHERE worker_id = 9002")
        is False,
        "somebody who turned the wash off still has it off: this is a preference, and "
        "a migration tidying the table it lives in is no reason to overrule a person",
    )
    check(
        one("SELECT show_employment_tint FROM worker_ui_settings WHERE worker_id = 9003")
        is True,
        "while an empty switch reads as the shipped default — NULL is a column nobody "
        "filled, not somebody having asked for the colours to stop",
    )
    check(
        one(
            "SELECT is_nullable FROM information_schema.columns WHERE "
            "table_name = 'worker_ui_settings' AND column_name = 'show_employment_tint'"
        )
        == "NO",
        "and it ends NOT NULL, so the browser is never handed a third answer for a "
        "control that has two",
    )
    check(
        one(
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conname = 'fk_worker_ui_settings_worker_id'"
        )
        == "c",
        "the FK is ON DELETE CASCADE — the row IS the person's preference and means "
        "nothing once the account is gone",
    )
    check(
        refused(
            conn,
            "INSERT INTO worker_ui_settings (worker_id, show_employment_tint) "
            "VALUES (9404, true)",
        ),
        "so settings for a worker who does not exist cannot come back the same way "
        "they arrived",
    )

    print("\n which days the paperwork reaches Google Drive")
    check(
        one("SELECT count(*) FROM export_settings") == 1,
        "one schedule for the plant — the second row went before the singleton CHECK "
        "was created, which is the only order in which either can succeed",
    )
    check(
        one("SELECT upload_wed FROM export_settings WHERE id = 1") is True,
        "an empty day comes out ON. «Nobody filled this in» is not «do not upload», "
        "and the wrong repair here is a folder that stays quietly empty every Wednesday",
    )
    check(
        one("SELECT upload_sun FROM export_settings WHERE id = 1") is False,
        "while a day somebody switched off stays off — that is the whole feature, "
        "expressed by hand before the feature arrived",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE "
            "table_name = 'export_settings' AND column_name LIKE 'upload_%' "
            "AND is_nullable = 'NO'"
        )
        == 7,
        "all seven days end NOT NULL, so the evening job never has to decide what an "
        "empty Thursday meant",
    )
    check(
        one("SELECT skip_upload_date IS NULL FROM export_settings WHERE id = 1") is True,
        "and no skip was invented: a migration deciding the plant takes today off is a "
        "migration deciding nobody sees today's figures",
    )
    check(
        refused(conn, "INSERT INTO export_settings (id) VALUES (2)"),
        "a second schedule is refused now — two answers to «чи вивантажуємо сьогодні» "
        "and nothing saying which the export job reads",
    )

    print("\n the tablets' password moves in from the environment")
    check(
        one("SELECT count(*) FROM kiosk_settings") == 1,
        "the singleton is seeded — a panel with no row to edit would be a card that "
        "cannot close an open kiosk",
    )
    check(
        one(
            "SELECT password_hash IS NULL OR password_hash LIKE '$2%' "
            "FROM kiosk_settings WHERE id = 1"
        )
        is True,
        "seeded from whatever TABLET_KIOSK_PASSWORD held: either open (NULL) or bcrypt, "
        "never the password itself in a readable form",
    )
    check(
        one(
            "SELECT length(version_tag) BETWEEN 16 AND 32 FROM kiosk_settings WHERE id = 1"
        )
        is True,
        "and the version tag the kiosk cookies are checked against is in place",
    )
    check(
        refused(
            conn,
            "INSERT INTO kiosk_settings (id, password_hash, version_tag) "
            "VALUES (2, NULL, 'druhyi')",
        ),
        "one row is all there is — a second one would be a second password some check "
        "might read instead",
    )

    print("\n archiving splits off deletion")
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'archive_workers' "
            "AND role_code IN ('super_admin', 'programmer', 'sub_admin')"
        )
        == 3,
        "every bundle that held delete_workers kept what it could already do — the "
        "split follows the capability, like view_warehouse before it",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'hr' "
            "AND permission_code = 'archive_workers'"
        )
        == 1,
        "the HR manager holds it exactly once — the fixture ticked the box by hand "
        "before d4b7e2a9c163 ran, and ON CONFLICT DO NOTHING stepped over the row "
        "instead of failing the deploy",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'hr' "
            "AND permission_code = 'delete_workers'"
        )
        == 0,
        "and still cannot delete outright, which is the whole point of the split: the "
        "archive is reversible and the deletion frees the payroll number for good",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'archive_workers' "
            "AND role_code IN ('worker', 'senior')"
        )
        == 0,
        "the line did not pick it up",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'archive_workers' "
            "AND role_code IN ('night_lead', 'stock_keeper')"
        )
        == 0,
        "nor did a bundle the director invented without delete_workers — a rights "
        "migration hands out names for capabilities, not new keys",
    )

    print("\n every post carries its own rights, and a person their deviations")
    check(
        one(
            "SELECT w.system_role = 'post_' || s.id::text FROM workers w "
            "JOIN specializations s ON s.code = w.specialization WHERE w.id = 9005"
        ),
        "«Мотальник Легасі» wears his post's bundle now — he wore exactly what the "
        "post granted, so the repoint changed nothing and revoked no session",
    )
    check(
        one(
            "SELECT count(*) FROM role_permissions WHERE role_code = "
            "(SELECT system_role FROM workers WHERE id = 9005) AND permission_code NOT IN "
            "(SELECT permission_code FROM role_permissions WHERE role_code = 'worker')"
        )
        == 0
        and one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'worker' "
            "AND permission_code NOT IN (SELECT permission_code FROM role_permissions "
            "WHERE role_code = (SELECT system_role FROM workers WHERE id = 9005))"
        )
        == 0,
        "and that bundle grants exactly what «Працівник» granted — the clone is a "
        "copy, not an interpretation",
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9006") == "worker",
        "«Спец Керівник» held a post the dictionary refused to know when b8e2d4a7c951 "
        "ran, so there was no bundle to land him on and nothing moved him. b6e4d9a2c751 "
        "finally gave that job title a dictionary row and still did not move him: its "
        "predicate names the old BUNDLE as well as the post, and a man the plant left "
        "on «Працівник» stays on «Працівник»",
    )
    check(
        one(
            "SELECT w.system_role = 'post_' || s.id::text FROM workers w "
            "JOIN specializations s ON s.code = w.specialization WHERE w.id = 9013"
        ),
        "the senior solderer moved onto her post's bundle like everybody who wore "
        "exactly the base of their post",
    )
    check(
        one(
            "SELECT r.long_session AND NOT r.is_management AND r.rank = 1 "
            "FROM roles r JOIN workers w ON w.system_role = r.code WHERE w.id = 9013"
        ),
        "and it is a clone of «Старший» — password login, rank 1, not management. The "
        "dictionary column was never allowed to say `senior`, so that mapping lived "
        "in code, and the migration had to reproduce it rather than copy the column",
    )
    check(
        one("SELECT count(*) FROM roles WHERE is_post_base")
        == one("SELECT count(*) FROM specializations"),
        "one hidden bundle per dictionary row, retired posts included — a retired "
        "post still has wearers, and their next rights reset needs a base to land on",
    )
    check(
        one("SELECT count(*) FROM roles WHERE is_post_base AND is_builtin") == 0,
        "and none of them claims to be builtin, which is what would lock it against "
        "the «Права посади» editor",
    )
    check(
        one("SELECT granted_permissions FROM workers WHERE id = 9003")
        == ["view_warehouse"],
        "the right that sat in both hand-added arrays came out of GRANTED — the "
        "revocation wins, because a repair of rights may hand back fewer, never more",
    )
    check(
        one("SELECT revoked_permissions FROM workers WHERE id = 9003")
        == ["export_salary"],
        "and stayed in REVOKED",
    )
    check(
        one(
            "SELECT count(*) FROM admin_action_logs WHERE action_type = 'Доступ' "
            "AND description LIKE '%Робітник Два%'"
        )
        == 1,
        "with the repair in the journal by name — this is somebody's access changing "
        "overnight, and the director must be able to read whose",
    )
    check(
        refused(
            conn,
            "UPDATE workers SET granted_permissions = ARRAY['print_labels'], "
            "revoked_permissions = ARRAY['print_labels'] WHERE id = 9002",
        ),
        "and the rule bites now: a right cannot be granted and revoked at once",
    )
    check(
        one(
            "SELECT 'access_control_panel' = ANY(granted_permissions) "
            "FROM workers WHERE id = 9002"
        ),
        "the elite line worker keeps the panel as a personal grant — the switch is "
        "retired, the door it opened is not",
    )
    check(
        one(
            "SELECT 'access_control_panel' = ANY(granted_permissions) "
            "FROM workers WHERE id = 9011"
        )
        is False,
        "while the elite «Директор» got no copied grant: his bundle already opens "
        "the panel, and a redundant row would read as «змінено вручну» in the dossier",
    )
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'workers' "
            "AND column_name = 'is_elite'"
        )
        == 1,
        "is_elite itself is still there, unread — it is the cheap rollback, and it "
        "leaves one release later",
    )
    check(
        one(
            "SELECT count(*) FROM workers WHERE granted_permissions IS NULL "
            "OR revoked_permissions IS NULL"
        )
        == 0,
        "no row is undecided about its deviations — the hand-added nullable columns "
        "were repaired to empty and locked NOT NULL",
    )

    print("\n types and constraints")
    check(
        one(
            "SELECT data_type FROM information_schema.columns WHERE table_name = 'materials' "
            "AND column_name = 'current_stock'"
        )
        == "numeric",
        "the ledger is numeric, not double precision",
    )
    expected = {
        "uq_shifts_foreman_date",
        "uq_attendances_shift_worker",
        "uq_specializations_code",
        # uq_battery_specs_name_material is deliberately absent: d6a2f8c4b519
        # («Ж-4e») drops it with the column. Its going is checked in
        # verify_one_bom_key.
        "ck_shifts_status",
        "uq_roles_code",
        "ck_roles_rank",
        "uq_role_permissions_role_perm",
        "ck_attendances_hours",
        "ck_attendances_minutes",
        "ck_work_logs_amount",
        "ck_print_logs_amount",
        "ck_print_logs_trainee",
        "ck_materials_stock_non_negative",
        "ck_material_transactions_tx_type",
        # c8f2a6d4e193 («Ж-4a»): the warehouses, the shelves, and what a
        # ledger row must carry. The partial unique uq_warehouses_default is
        # an index, proved by refusal in verify_warehouses.
        "uq_warehouses_name",
        "ck_warehouses_name_not_blank",
        "ck_warehouses_default_active",
        "uq_material_stocks_pair",
        "ck_material_stocks_non_negative",
        "ck_material_transactions_return_counterparty",
        "ck_material_transactions_transfer_group",
        "ck_battery_specs_quantity_non_negative",
        "ck_battery_configs_units_per_box",
        "uq_battery_label_lines_battery_position",
        "ck_battery_label_lines_no_newlines",
        "ck_workers_employment_kind",
        "ck_trainee_promotions_resolved",
        "ck_trainee_promotions_days",
        # a4c7e2f9b318 («Э»): the stage's length and the extension's.
        "ck_specializations_trainee_days",
        "ck_trainee_promotions_extended_days",
        # uq_paid_days_worker_date is deliberately absent: f3a8c6d2e914 («Ш-6»)
        # replaced it with the partial index uq_paid_days_worker_date_live, an
        # index rather than a constraint, proved by refusal in
        # verify_voided_history.
        "ck_paid_days_hours",
        "ck_paid_days_amount",
        "ck_payouts_total",
        "ck_payouts_rates",
        "ck_audio_settings_announce_gain",
        "ck_audio_settings_speech_tempo",
        "ck_announcement_slots_gain",
        "ck_announcement_slots_audio_source",
        "ck_kiosk_settings_singleton",
        "ck_payroll_settings_singleton",
        # c5e8a2f4d716 («Щ»): the pair's two CHECKs went with the pair; the
        # list's own constraints, each with its sentence in CONSTRAINT_MESSAGES.
        "ck_pay_rate_amounts_amount",
        "uq_pay_rate_amounts_from",
        "ck_worker_pay_rates_amount",
        "uq_worker_pay_rates_from",
        "ck_workers_permission_overlap",
        "ck_export_settings_singleton",
        # e8b3d5f2a7c4, the battery constructor. Every one of these refuses
        # something a director can type, so each also has its Ukrainian sentence
        # in CONSTRAINT_MESSAGES — a constraint listed here and missing there is
        # a 500 with a PostgreSQL error string in front of the person who typed.
        "uq_cell_manufacturers_code",
        "uq_cell_manufacturers_name",
        "ck_cell_manufacturers_code_slug",
        "ck_cell_manufacturers_name_not_blank",
        "uq_battery_cells_code",
        "ck_battery_cells_code",
        "ck_battery_cells_form_factor",
        "ck_battery_cells_capacity",
        "ck_battery_cells_voltage",
        "ck_battery_cells_discharge",
        "uq_material_kinds_code",
        "ck_material_kinds_code_slug",
        "uq_battery_role_bonuses_battery_role",
        "ck_battery_role_bonuses_amount",
        "ck_battery_renames_differ",
        "ck_battery_configs_cells_series",
        "ck_battery_configs_cells_parallel",
        "ck_battery_configs_form_factor",
        "ck_battery_configs_revision",
        "ck_battery_configs_norm_weld",
        "ck_battery_configs_text_no_newlines",
        "ck_battery_configs_weight_gross",
        "ck_battery_configs_weight_box",
        # f3c8a1d6e924 («Ж-1e») dropped ck_battery_configs_article_parts and put
        # these two in its place.
        "ck_battery_configs_parts_together",
        "ck_battery_configs_name_shape",
        "uq_battery_specs_battery_material",
        # Older than this batch, and listed only now because the batch DROPS and
        # re-creates it to widen it over three weights. A migration that dropped
        # it and never put it back would leave every weight on the plant free of
        # its unit again, and nothing else in this file would notice.
        "ck_battery_configs_weight_unit",
        # a3f7d1c5e982, the scanned shop floor. The partial uniques are indexes,
        # not constraints, and are proved by refusal in verify_production_floor.
        "ck_production_settings_singleton",
        "uq_workplaces_code",
        "ck_workplaces_code",
        "ck_workplaces_station_kind",
        "ck_workplace_bindings_reason",
        "ck_workplace_bindings_release",
        "uq_battery_units_serial",
        "ck_battery_units_serial",
        "ck_battery_units_stage",
        "ck_battery_units_rework_pass",
        "ck_battery_units_defect_fields",
        "ck_stage_events_stage",
        "ck_stage_events_source",
        "ck_stage_events_pass",
        "ck_stage_events_defect_fields",
        # e4c9a7b2f150: a discard is a date and a name together, and an erased
        # label keeps the ten-digit rule the live table keeps.
        "ck_battery_units_discarded_fields",
        "uq_erased_labels_serial",
        "ck_erased_labels_serial",
        "ck_erased_labels_order",
        "ck_erased_labels_reprints",
        "ck_payroll_settings_bonus_threshold",
        # a7d2e9c4b163: a post belongs to one of five groups, a default post
        # belongs to a group, and a deletion request is in one of three states.
        # The two partial uniques are indexes, not constraints, and are proved
        # by refusal in verify_posts_and_sections.
        "ck_specializations_group",
        "ck_specializations_group_default_in_a_group",
        "ck_post_deletion_requests_status",
        # e7b3c9d5a216, the table PIN: its date and its hash travel together.
        "ck_workers_station_pin_pair",
        # ck_workers_stealth_reason is deliberately absent: a4e7c2b9f513 drops
        # it. Its going is checked by name above, in «stealth that predates the
        # paperwork» — leaving it listed here would fail this check instead.
        # e3b7c9d2a614 («И-5b»): the registry and the checklist. The two partial
        # uniques -- one open holder row per access and person, one open
        # checklist per person -- are indexes, proved by refusal in
        # Backend/tests/test_accesses.py.
        "uq_shared_accesses_name",
        "ck_shared_accesses_name_not_blank",
        "ck_shared_accesses_kind",
        "ck_shared_accesses_rotation",
        "ck_shared_access_holders_span",
        "ck_offboardings_status",
        "ck_offboardings_closed",
        "ck_offboarding_steps_kind",
        "ck_offboarding_steps_status",
        "ck_offboarding_step_skip_note",
        "ck_offboarding_steps_done",
        "ck_offboarding_steps_access",
        # f7c2a9d4b815 («И-5c»): the Google account a Workspace access rotates.
        "ck_shared_accesses_api_google_address",
        "ck_shared_accesses_address_format",
    }
    present = {
        row[0]
        for row in conn.execute(
            "SELECT conname FROM pg_constraint WHERE contype IN ('u', 'c')"
        ).fetchall()
    }
    missing = expected - present
    check(
        not missing,
        f"every constraint is in place{'' if not missing else f' (missing {missing})'}",
    )

    print("\n the grace window d1a8c5f2b703 hands out, and to whom")
    check(
        one(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'workers' "
            "AND column_name = 'first_password_open_until'"
        )
        == 1,
        "workers carries the window column",
    )
    check(
        one("SELECT first_password_open_until IS NOT NULL FROM workers WHERE id = 9560"),
        "the manager promoted yesterday and still passwordless got her grace — this is "
        "the check that catches a join which silently covers nobody",
    )
    check(
        one("SELECT first_password_open_until IS NULL FROM workers WHERE id = 9561"),
        "the ordinary worker got none: her bundle has no password login to open",
    )
    check(
        one("SELECT first_password_open_until IS NULL FROM workers WHERE id = 9562"),
        "nor did the manager who has left — identify_contact already answers her "
        "exactly as it answers a stranger",
    )
    check(
        one("SELECT first_password_open_until IS NULL FROM workers WHERE id = 9563"),
        "nor the manager who already has a password: there is no first one left to set",
    )
    check(
        one(
            "SELECT count(*) FROM workers WHERE id IN (9560, 9561, 9562, 9563) "
            "AND first_password_open_until IS NOT NULL"
        )
        == 1,
        "exactly one of the four, and not «all of them» — a backfill too generous is "
        "the old hole under a new name",
    )

    # -- b9e2f4a71c53: the weight stops carrying its own unit ----------------
    def weight_of(battery_id: int) -> tuple[str | None, str | None]:
        row = conn.execute(
            "SELECT weight, weight_unit FROM battery_configs WHERE id = %s",
            (battery_id,),
        ).fetchone()
        assert row is not None
        return row[0], row[1]

    check(
        weight_of(9740) == ("1,95", "кг"),
        "«1,95 кг» came apart into a number and a unit — the card that printed "
        "«Вага: 1,95 кг кг» on every sticker for a month",
    )
    check(
        weight_of(9741) == ("2,40", "кг"),
        "a bare number was given «кг» rather than left unusable: «кг» is exactly what "
        "the old template printed after it, so the sticker does not change",
    )
    check(
        weight_of(9742) == ("1,32", "кг"),
        "«1.32кг» — no space, a decimal point — read the same way, and the point "
        "became the comma the sticker prints",
    )
    check(
        weight_of(9743) == ("950", "г"), "«950 г» kept the unit it was actually given"
    )
    check(
        weight_of(9744) == ("3", "кг"),
        "«3 KG» is the same unit typed on the other keyboard layout, not a second one",
    )
    check(
        weight_of(9745) == ("1,5", "кг"),
        "a newline between the number and the unit is whitespace like any other, so "
        "the value is read rather than thrown away — and the newline is gone either "
        "way, which is the part that matters to a line protocol",
    )
    for battery_id, why in (
        (9746, "a weight spelled out in words"),
        (9747, "a weight that was only spaces"),
    ):
        check(
            weight_of(battery_id) == (None, None),
            f"{why} was cleared rather than guessed at — and the migration named the "
            "card on stdout so the owner knows which one to retype",
        )
    check(
        one(r"SELECT count(*) FROM battery_configs WHERE weight ~ '[\r\n]'") == 0,
        "and no weight anywhere still carries a newline: EZPL is a line protocol, and "
        "this column never had the guard `battery_label_lines` has always had",
    )
    check(
        refused(
            conn,
            "INSERT INTO battery_configs (name, norm, weight, weight_unit, is_active) "
            "VALUES ('PRO-ЗНОВУ-КГКГ', 10, '1,95 кг', 'кг', true)",
        ),
        "the unit can no longer be typed into the number: ck_battery_configs_weight "
        "is the hard limiter, and it is in the schema rather than only in the form",
    )
    check(
        refused(
            conn,
            "INSERT INTO battery_configs (name, norm, weight, is_active) "
            "VALUES ('PRO-БЕЗ-ОДИНИЦІ', 10, '1,95', true)",
        ),
        "and a number with no unit is refused too — the sticker would have to guess, "
        "and guessing is what printed «кг кг»",
    )
    check(
        refused(
            conn,
            "INSERT INTO battery_configs (name, norm, weight, weight_unit, is_active) "
            "VALUES ('PRO-ВИГАДАНА', 10, '1,95', 'пудів', true)",
        ),
        "a unit that is not in the dictionary is refused by the foreign key, so the "
        "list on screen is the list the stickers can actually print",
    )
    check(
        sorted(
            row[0]
            for row in conn.execute(
                "SELECT code FROM weight_units WHERE code IN ('кг', 'г', 'мг')"
            ).fetchall()
        )
        == ["г", "кг", "мг"],
        "the three seeded units are there for the selector to offer",
    )

    # -- b6e4d9a2c751: the list of bundles becomes the plant's org chart -----
    print("\n the bundle list reads like the plant again")
    check(
        one("SELECT label_uk FROM roles WHERE code = 'super_admin'") == "Директор",
        "the bundle at the top is «Директор» now. The relabel is guarded on the old "
        "word, so a plant that had already renamed it from «Системні ролі» keeps its "
        "own name — this database never touched it, so the rename had to land here",
    )
    check(
        one("SELECT rank FROM roles WHERE code = 'super_admin'") == 6
        and one("SELECT is_builtin FROM roles WHERE code = 'super_admin'") is True,
        "and nothing under the new name moved: same code, same rank 6, still is_builtin. "
        "Every guard in role_service.py — no delete, no rank downgrade, two rights that "
        "cannot be unticked — reads the CODE, so a rename done by rewriting the row "
        "would have unlocked the break-glass account instead of renaming it",
    )
    check(
        one("SELECT count(*) FROM roles WHERE code = 'shift_lead'") == 1,
        "«Керівник зміни» is a bundle again, under the code `shift_lead`. Not "
        "`shift_supervisor`: that string is the job title two people carry and the "
        "bundle e5b2c8a41f36 deleted, and the check above still proves no roles row "
        "wears it. Two namespaces that share a word are kept apart by their spelling "
        "or by nothing at all",
    )
    check(
        one("SELECT rank FROM roles WHERE code = 'shift_lead'") == 5,
        "at rank 5, which is SUPERVISOR_RANK exactly. c8f3d1a7b264 moved that threshold "
        "to 5 so that raising the HR manager to 4 would not also hand her authority "
        "over shifts, and the step has stood empty ever since — a bundle standing on it "
        "joins the five behaviours supervisor_roles() gates and gains nothing else",
    )
    check(
        one("SELECT display_order FROM roles WHERE code = 'shift_lead'") == 35,
        "and at place 35, between «Програміст» (30) and «Бригадир» (40), so the list a "
        "director opens reads down the page as rank 6, 6, 5, 3",
    )
    check(
        one(
            "SELECT is_builtin AND is_management AND long_session AND NOT is_post_base "
            "FROM roles WHERE code = 'shift_lead'"
        )
        is True,
        "with all four flags decided rather than left to a column default: is_builtin so "
        "the panel cannot delete the row, is_management so its wearer stays off the "
        "foreman's roster and out of the line broadcasts, long_session so he can sign in "
        "at all, and NOT is_post_base so «Системні ролі» shows him the row",
    )
    check(
        one("SELECT count(*) FROM role_permissions WHERE role_code = 'shift_lead'")
        == 32,
        "and it carries the eleven rights of «Операційний день», the shape the owner "
        "picked on 05.09.2026, +1 print_for_others from e3a9f6c1b724 — split off the "
        "view_all_logs it already held, so the shape did not widen — +2 shop-floor "
        "rights from a3f7d1c5e982, which did widen it, on purpose, and +3 from "
        "a7d2e9c4b163: assigning a post on one's own section of the floor, which "
        "register_workers above already allowed, the printers, which it did not, and "
        "the journal, which it never read (24.09.2026: rank 5 and up hold every right), "
        "and +1 more from the same file amended on 25.09.2026: manage_posts, because the "
        "owner answered that only rank 5 and above retire a post or answer a request for "
        "it, and +12 from d4a8f2c6e917 (Batch Х, 07.10.2026): the ten rights «Директор» "
        "held and this bundle lacked, and the two narrow rights of who leads whom "
        "(lead_everyone, lead_outside_trades), and +1 correct_production from "
        "c9e4a7d2f158 («КЯ-4», 25.10.2026), seeded on him by code, and +1 "
        "correct_exported_day from e7b3d9f2a614 («Х-9», 29.10.2026), seeded the same way. "
        "The number is "
        "spelled out for the same reason «Директор» has one: a bundle that silently "
        "gains a right during a deploy is the thing this file exists to catch",
    )
    check(
        one(
            "SELECT count(*) FROM ("
            "SELECT permission_code FROM role_permissions WHERE role_code = 'shift_lead' "
            "EXCEPT SELECT permission_code FROM role_permissions "
            "WHERE role_code = 'super_admin'"
            ") AS difference"
        )
        == 0
        and [
            row[0]
            for row in conn.execute(
                "SELECT permission_code FROM role_permissions WHERE role_code = 'super_admin' "
                "EXCEPT SELECT permission_code FROM role_permissions "
                "WHERE role_code = 'shift_lead'"
            ).fetchall()
        ]
        == ["manage_accesses"]
        and one(
            "SELECT count(*) FROM role_permissions WHERE role_code = 'shift_lead' "
            "AND permission_code IN ('delete_action_logs', 'assign_external_posts')"
        )
        == 0,
        "and since d4a8f2c6e917 (Batch Х, owner 07.10.2026: «у управляющего смены должны "
        "быть абсолютно такие же права, как и у директора») it holds exactly what "
        "«Директор» holds — one rung below him, over everybody strictly below — and "
        "still neither of the programmer-only pair: «Очистити журнал» and the posts of "
        "external partners. Until that file this check said the opposite: none of the "
        "director's keys (the audit log, the printer registry, the payroll workbook, the "
        "irreversible delete, the orders) had come with the bundle. One written exception "
        "since e3b7c9d2a614 («И-5b», decision 8): manage_accesses, the registry of the "
        "plant's shared keys, is the director's and the programmer's and not this bundle's",
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9016") == "shift_lead",
        "the shift supervisor wears «Керівник зміни» itself. No screen could have done "
        "this: since D1 a bundle reaches a person only through a post change, his "
        "stored post string was already `shift_supervisor`, and re-selecting the same "
        "post is a no-op — the migration is the only path that exists",
    )
    check(
        one(
            "SELECT w.system_role <> s.default_role_code FROM workers w "
            "JOIN specializations s ON s.code = 'shift_supervisor' WHERE w.id = 9016"
        ),
        "and he wears the named bundle rather than his post's `post_{id}` clone of it, "
        "which is the whole point of the row. On the clone, «Системні ролі» would list "
        "«Керівник зміни» with nobody on it while the man who runs the shift was "
        "invisible on the one screen that claims to say who runs the plant, and a right "
        "the owner ticked there would reach nobody — the confusion this batch exists to "
        "end. It is the same shape as the director, who goes on wearing the named "
        "`super_admin` and not `post_{director}`",
    )
    check(
        one("SELECT granted_permissions FROM workers WHERE id = 9016") == []
        and one("SELECT revoked_permissions FROM workers WHERE id = 9016") == [],
        "and both of his hand-made deviations are gone. They were deviations from the "
        "bundle he has stopped wearing: keeping the revocation would hold a right off a "
        "man who no longer has it anyway, and keeping the grant would leave a shift "
        "supervisor able to delete lines out of the journal",
    )
    check(
        one("SELECT token_version FROM workers WHERE id = 9016") == 4,
        "his sessions ended with the change — 3 became 4. Every cookie he holds carries "
        "the old number and stops opening anything, which is the difference between a "
        "rights change and a rights change his browser has heard about",
    )
    check(
        one("SELECT role_notice_from FROM workers WHERE id = 9016") == "super_admin",
        "and he is told once, at his next sign-in. The notice screen reads this column "
        "as the «from» half and renders it through role_label() — which is exactly why "
        "the bundle kept its code and changed only its label, so that the sentence it "
        "builds says «Директор» rather than a raw latin word",
    )
    check(
        one("SELECT role_notice_at IS NOT NULL FROM workers WHERE id = 9016"),
        "with the date beside it. Both service writers stamp the pair in one breath and "
        "the acknowledgement clears both, so a «from» with no «at» renders the modal "
        "with an empty date line under it",
    )
    # Read as a row rather than as a count. `keep_forever` is GENERATED ALWAYS
    # from `action_type`, so the three columns below are one fact and not three:
    # an edit that moved this line to a purgeable type — «Профіль», «Паролі»,
    # «Фото» — would erase deploy day's only record of a live rights change on
    # the monthly pass, and a check counting descriptions would still be green
    # the morning somebody went looking for it.
    journal = conn.execute(
        "SELECT admin_name, action_type, keep_forever FROM admin_action_logs "
        "WHERE description LIKE '%D016%'"
    ).fetchall()
    check(
        len(journal) == 1,
        "the move is in the journal by name and payroll number, exactly once. The "
        "dossier's own history is not written here on purpose — that table records what "
        "a human did to a person, and this is a deploy signing its own name",
    )
    signed, kind, forever = journal[0] if len(journal) == 1 else (None, None, None)
    check(
        signed == "Система (міграція)",
        "signed «Система (міграція)», the name e5b2c8a41f36 signed its rows with. The "
        "column is free text and every other writer puts a real person in it, so a "
        "deploy that borrowed a director's name would put a change he never made under "
        "his own signature",
    )
    check(
        kind == "Ролі",
        "and filed under «Ролі», the action type admin_roles.py writes for a bundle "
        "change. A director filtering the journal for role changes has to find deploy "
        "day in the same list as every other one, or the one entry that explains why a "
        "man's rights differ from yesterday is the one he cannot reach",
    )
    check(
        forever is True,
        "which is what puts it outside the purge. keep_forever is GENERATED ALWAYS from "
        "the action type and can never be written by hand, so this is really a second "
        "check on the TYPE: three cosmetic types may be swept at thirty days, and a "
        "rights change filed under one of them would go with them a month after the "
        "deploy — leaving no record anywhere that the plant's authority had changed",
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9017") == "super_admin"
        and one("SELECT token_version FROM workers WHERE id = 9017") == 5,
        "the director did not move, and nothing was done to him at all — his token "
        "version is the 5 he was seeded with. He carries the other new job title and "
        "wears the very bundle the predicate names, so the post string is the only "
        "thing standing between him and a demotion on deploy day. On the plant that is "
        "one of exactly two people; here it is the row that fails if the post arm is "
        "ever loosened",
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9011") == "super_admin",
        "the man wearing that same bundle with no job title at all did not move either. "
        "He fails the post arm on a NULL rather than on a different word, which is the "
        "other way that arm can be got wrong: `specialization <> 'shift_supervisor'` "
        "is not true of a NULL, and a predicate written that way would sweep him up",
    )
    check(
        one("SELECT system_role FROM workers WHERE id = 9010") == "sub_admin",
        "and the man e5b2c8a41f36 demoted to «Бригадир» is still there. He carries no "
        "job title either, and he fails both arms — which is the point of checking him "
        "separately: a new bundle spelled almost like the one he was moved off must not "
        "draw him back to it",
    )

    # -- e8b3d5f2a7c4: the article stops being a typed string ----------------
    print("\n what a battery's name is made of")

    def parts_of(
        battery_id: int,
    ) -> tuple[int | None, int | None, str | None, str | None, int | None]:
        row = conn.execute(
            "SELECT cells_series, cells_parallel, form_factor, cell_code, revision "
            "FROM battery_configs WHERE id = %s",
            (battery_id,),
        ).fetchone()
        assert row is not None
        return row[0], row[1], row[2], row[3], row[4]

    check(
        parts_of(9750) == (6, 3, "21700", "EVE50E", 1),
        "the house spelling came apart into six groups in series, three cells in "
        "parallel, a 21700 EVE50E and revision one. This one row is the whole batch: "
        "until it, «скільки ми зібрали на елементах Samsung» had no query behind it at "
        "all, because what the name MEANT was written down nowhere in this database",
    )
    check(
        parts_of(9751) == (12, 2, "21700", "50S", 2),
        "and so did a card with two digits in S and a revision that is not «01». A "
        "grammar written against `6S3P-…-01` alone takes the common card apart and "
        "silently refuses the plant's own catalogue — and a card left unparsed stays "
        "unparsed, because nothing outside a migration ever reads a legacy name again",
    )
    check(
        parts_of(9752) == (6, 3, "21700", "P42A", 1),
        "a card naming a cell nobody had entered was taken apart anyway. The alternative "
        "was five NULLs on a card that follows the scheme in every other respect, which "
        "would have left the article grammar useless in exactly the place a catalogue "
        "of hand-typed names needs it most",
    )
    check(
        conn.execute(
            "SELECT is_active, manufacturer_code, form_factor FROM battery_cells "
            "WHERE code = 'P42A'"
        ).fetchone()
        == (False, None, "21700"),
        "because «P42A» was captured into the directory so that there was a row to link "
        "to. Retired, so the constructor never offers a cell nobody has measured; and "
        "with no manufacturer, because the name does not carry one. Guessing Molicel "
        "here would have put a brand nobody confirmed onto the tablet's filter chips, "
        "which is the defect this batch exists to end rather than to repeat",
    )
    check(
        parts_of(9758) == (6, 1, "SHP320", "35AH", 1),
        "the prismatic card came apart too, and it is the row that proves the form "
        "factor was widened where the value is STORED and not only where it is matched: "
        "«SHP320» is six characters of letters and digits, and the rule this batch was "
        "planned with said four or five digits. Under that rule this card, its two "
        "siblings on the plant and the cells «29AH» and «35AH» would never have reached "
        "the directory at all",
    )
    check(
        conn.execute(
            "SELECT is_active, manufacturer_code, form_factor FROM battery_cells "
            "WHERE code = '35AH'"
        ).fetchone()
        == (False, None, "SHP320"),
        "and its cell was captured with the form factor read out of the name rather than "
        "out of a seed — «SHP320», in a column that had to grow to eight characters to "
        "hold it",
    )
    for battery_id, why in (
        (9753, "the house spelling typed in lower case"),
        (9754, "«PRO-6S3P», which is how this file's own older battery fixtures are named"),
        (9755, "a card carrying another plant's prefix"),
        (9756, "a card claiming zero groups in series"),
        (9757, "a card whose series group is spelled with a leading zero"),
    ):
        check(
            parts_of(battery_id) == (None, None, None, None, None),
            f"{why} kept all five parts empty. That is a legal state and it has to be: "
            "the twelve cards the plant already had were typed before any scheme "
            "existed, and a card the constructor cannot read must still print and still "
            "count",
        )
    check(
        dict(
            conn.execute(
                "SELECT id, name FROM battery_configs WHERE id BETWEEN 9750 AND 9758"
            ).fetchall()
        )
        == ARTICLE_NAMES,
        "and not one of the nine names moved a byte — not the lower-case one, not the "
        "leading zero, not the foreign prefix. `name` is what every work log, print row "
        "and payroll line joins on, so a migration that «corrected» a spelling would "
        "detach a card from its own output and say nothing while it did",
    )
    check(
        sorted(
            row[0]
            for row in conn.execute("SELECT code FROM cell_manufacturers").fetchall()
        )
        == ["eve", "molicel", "samsung"],
        "three manufacturers are in the directory and no fourth. Molicel is there with "
        "no cell attached to it, which is right rather than unfinished: the P42A "
        "captured above carries no manufacturer, because a captured code proves the cell "
        "existed and says nothing about who made it. Naming its maker is a row a "
        "director types, not a guess a migration makes",
    )
    check(
        one("SELECT count(*) FROM battery_cells WHERE is_active") == 2,
        "and exactly two cells are assignable: EVE50E and 50S, the two all twelve live "
        "cards are built on. The two lifted out of legacy names sit beside them retired "
        "— capturing a code records that it existed, and offering it in the constructor "
        "would hand a director a cell with no manufacturer and no electrical values, "
        "which is how a label line comes to be computed from a guess",
    )
    check(
        one("SELECT count(*) FROM material_kinds") == 7,
        "seven kinds of component are seeded, not the four this batch was planned with. "
        "«Ізоляція», «Термоусадка» and «Холдер» each have their own sheet in all "
        "seventeen preparation workbooks and their own geometry in the 3D model, so they "
        "are parts the plant fits rather than categories somebody imagined",
    )
    check(
        one("SELECT battery_id FROM battery_specs WHERE id = 9810") == 9750,
        "the bill-of-material line that named its card by article points at the card's "
        "id. The constructor's UPDATE linked it by name, and since «Ж-4e» the id is the "
        "only key the line has",
    )
    check(
        one("SELECT battery_id FROM battery_specs WHERE id = 9811") == 9751,
        "and the line naming a card that does not exist is still here, undeleted: the "
        "constructor left it unlinked and printed it, «Ж-4e» refused to deploy over it, "
        "and it carries the card a person pointed it at in [31/95]",
    )
    check(
        one(
            "SELECT confupdtype FROM pg_constraint "
            "WHERE conname = 'fk_battery_configs_cell'"
        )
        == "a",
        "the card's foreign key into the cell directory carries no ON UPDATE at all, "
        "alone among the keys this batch adds. A cascade would move `cell_code` while "
        "`name` stayed as it was, and every card on the cell would stop being spelled "
        "by the scheme without anybody touching it. The cell editor refuses a code "
        "change instead",
    )
    # Until f3c8a1d6e924 («Ж-1e») a name that disagreed with its parts was
    # refused here; since then it is the owner's «(стрлк)» card and legal, and
    # [62/95] proves both sides of that line.
    check(
        refused(
            conn,
            "INSERT INTO battery_configs (name, norm, cells_series, is_active) "
            "VALUES ('PRO-ОДНА-ЧАСТИНА', 1, 6, true)",
        ),
        "and so is a card carrying one part out of five. That is the arm a CHECK written "
        "as the equality alone would get wrong: with four columns NULL the comparison is "
        "NULL, and a NULL satisfies a CHECK — the card would be stored half-derived and "
        "every reader of its parts would see a battery with no cell at all",
    )
    check(
        refused(
            conn,
            "INSERT INTO battery_configs (name, norm, cells_series, cells_parallel, "
            "form_factor, cell_code, revision, is_active) VALUES "
            "('PRO-0S9P-21700-EVE50E-01', 1, 0, 9, '21700', 'EVE50E', 1, true)",
        ),
        "zero groups in series is refused even though this name and these parts agree "
        "perfectly — «PRO-0S9P-…» composes back into itself byte for byte. It is what "
        "shows the range CHECKs doing work the article CHECK cannot do: a battery with "
        "nothing in series is arithmetically consistent and physically not a battery",
    )
    check(
        refused(
            conn,
            "INSERT INTO battery_cells (code, form_factor, is_active) "
            "VALUES ('eve50e', '21700', true)",
        ),
        "a cell code in lower case is refused. Case is not cosmetic here: the code is "
        "spelled into every article built on it and the article CHECK compares strings, "
        "so «eve50e» beside «EVE50E» is two cells to the directory and one cell to the "
        "shop floor",
    )
    check(
        refused(
            conn,
            "INSERT INTO battery_cells (code, form_factor, is_active) "
            "VALUES ('EVE50EXX', '21700', true)",
        ),
        "and an eighth character is refused by the column type, before the CHECK is even "
        "consulted. Seven is what fits: the code is part of the article, and the article "
        "has to fit the title line of the 58×40 sticker",
    )
    check(
        refused(conn, "DELETE FROM battery_cells WHERE code = 'EVE50E'"),
        "the cell card 9750 is built on cannot be deleted out from under it. RESTRICT "
        "rather than SET NULL: clearing `cell_code` would leave four parts standing "
        "against a fifth that is empty and break the article CHECK on a row nobody "
        "touched, so «Елементи» offers «вивести з ужитку» and the delete is refused",
    )
    check(
        refused(
            conn,
            "INSERT INTO battery_role_bonuses (battery_id, specialization_code, "
            "bonus_kopecks) VALUES (9750, 'connector_solderer', 0)",
        ),
        "a premium of zero kopecks is refused. The row means «this post is paid extra "
        "for every unit over the norm», and a zero says that in a way no screen can "
        "show: an empty section reads as «надбавок немає», while a zero row reads as "
        "«надбавка є» and pays nothing",
    )
    check(
        refused(conn, "UPDATE materials SET kind = 'glue' WHERE id = 9605"),
        "a material cannot be filed under a kind that is not in the dictionary. The "
        "card's components picker groups the warehouse list by exactly these codes, so a "
        "kind typed straight into the database would be a shelf that appears under no "
        "group and is invisible to the person building the bill of material",
    )
    check(
        refused(
            conn,
            "UPDATE battery_configs SET modification = 'X' || chr(10) || '^Q100,3,0' "
            "WHERE id = 9750",
        ),
        "a newline inside one of the six catalogue fields is refused — and refused with "
        "the other five NULL, which is the half of that CHECK worth proving, because "
        "false wins over NULL in the conjunction. EZPL is a line protocol: a value "
        "carrying a newline hands the printer to whoever can edit a battery card",
    )
    check(
        refused(
            conn,
            "INSERT INTO battery_renames (battery_id, old_name, new_name, "
            "renamed_by_name) VALUES (9750, 'PRO-6S3P-21700-EVE50E-01', "
            "'PRO-6S3P-21700-EVE50E-01', 'Директор Заводу Другий')",
        ),
        "and a rename from a name to itself is refused. That table is the only place "
        "this database will ever be able to answer «як ця картка називалася раніше», so "
        "a row claiming a card was renamed to what it is already called answers the "
        "question wrongly rather than leaving it unanswered",
    )
    check(
        refused(
            conn,
            "INSERT INTO battery_configs (name, norm, weight_gross, is_active) "
            "VALUES ('PRO-БРУТТО-БЕЗ-ОДИНИЦІ', 1, '2,40', true)",
        ),
        "a GROSS weight with no unit is refused too. «PRO-БЕЗ-ОДИНИЦІ» above proves the "
        "net half still bites; this is the half a copy of the old single-weight CHECK "
        "would have missed, and it is the one that matters now, because a single "
        "`weight_unit` serves all three weights",
    )
    check(
        refused(
            conn,
            "INSERT INTO battery_configs (name, norm, weight_box, is_active) "
            "VALUES ('PRO-КОРОБКА-БЕЗ-ОДИНИЦІ', 1, '9,00', true)",
        ),
        "and so is a box weight with no unit, by the same widened CHECK rather than by a "
        "third copy of it — three unit columns on one card is how «1,95 кг» comes to "
        "stand beside «2100 г» on one sticker",
    )
    check(
        not refused(
            conn,
            "INSERT INTO battery_configs (id, name, norm, weight, weight_gross, "
            "weight_box, weight_unit, is_active) VALUES "
            "(9759, 'PRO-ТРИ-ВАГИ-ОДНА-ОДИНИЦЯ', 1, '1,95', '2,40', '9,00', 'кг', true)",
        ),
        "while all three weights under ONE «кг» is accepted, which is the direction no "
        "refusal above can prove. A widened CHECK written with AND where it needed OR "
        "refuses every gross weight anybody ever types, and every refusal in this block "
        "would still pass over it",
    )
    conn.execute(FORGET_NORM_ROWS.format(cond="id = 9759"))
    conn.execute("DELETE FROM battery_configs WHERE id = 9759")


def verify_chat_remembers(conn) -> None:
    """[65/95]: d1f4a8c3e672 at head, over a chat bound before it."""
    check(
        one_of(conn, "SELECT tg_chat_id FROM workers WHERE id = 9952") == "5550009952",
        "the chat bound before the column is still bound: a migration that dropped it "
        "would sign every worker's second factor out on the morning of the deploy",
    )
    check(
        one_of(conn, "SELECT tg_bound_device_id FROM workers WHERE id = 9952") is None,
        "and it remembers no phone. Nothing says which phone bound it, and a guess would "
        "drop a real person's chat when they forget a phone that never bound anything",
    )
    check(
        one_of(
            conn,
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conname = 'fk_workers_tg_bound_device_id'",
        )
        == "n",
        "the key says ON DELETE SET NULL: a device row going away is not a reason to refuse",
    )
    check(
        refused(conn, "UPDATE workers SET tg_bound_device_id = 999999 WHERE id = 9952"),
        "a chat cannot remember a phone that does not exist",
    )
    conn.execute("UPDATE workers SET tg_bound_device_id = 9953 WHERE id = 9952")
    conn.execute("DELETE FROM worker_devices WHERE id = 9953")
    check(
        one_of(conn, "SELECT tg_bound_device_id FROM workers WHERE id = 9952") is None
        and one_of(conn, "SELECT tg_chat_id FROM workers WHERE id = 9952") == "5550009952",
        "the phone's row deleted: the chat forgets the phone and stays bound",
    )
    # Left filled, so the way down has something to count.
    conn.execute("UPDATE workers SET tg_bound_device_id = 9952 WHERE id = 9952")


def verify_quality_alerts(conn, log: str) -> None:
    """[66/95]: bb9d82922acd at head, over an idle threshold of 5."""
    check(
        "виправлено значень 1" in log
        and one_of(conn, "SELECT idle_after_minutes FROM production_settings") == 15,
        "a threshold of 5 is clamped to the new floor of 15 and counted, not reset to 120",
    )
    check(
        one_of(
            conn,
            "SELECT defect_alert_percent::text || '/' || defect_alert_window_days::text "
            "|| '/' || refusal_streak::text FROM production_settings",
        )
        == "10/7/3",
        "the existing row takes the defaults: 10 %, 7 days, 3 refusals in a row",
    )
    for sql, what in (
        ("UPDATE production_settings SET idle_after_minutes = 14", "an idle threshold of 14"),
        ("UPDATE production_settings SET idle_after_minutes = 481", "an idle threshold of 481"),
        ("UPDATE production_settings SET defect_alert_percent = 0", "a share of 0 %"),
        ("UPDATE production_settings SET defect_alert_percent = 51", "a share of 51 %"),
        ("UPDATE production_settings SET defect_alert_window_days = 32", "a window of 32 days"),
        ("UPDATE production_settings SET refusal_streak = 1", "a streak of one refusal"),
        (
            "INSERT INTO quality_alerts (kind, defects, threshold, text) "
            "VALUES ('table', 1, 3, 'x')",
            "a signal of a kind nobody sends",
        ),
        (
            "INSERT INTO quality_alerts (kind, defects, threshold, text, recipients) "
            "VALUES ('streak', 3, 3, 'x', -1)",
            "a negative count of recipients",
        ),
    ):
        check(refused(conn, sql), f"the schema refuses {what}")
    check(
        one_of(
            conn,
            "SELECT confdeltype FROM pg_constraint WHERE conname = 'fk_quality_alerts_worker'",
        )
        == "n",
        "a signal outlives the person it names: ON DELETE SET NULL",
    )
    check(
        one_of(conn, "SELECT to_regclass('ix_stage_events_workplace_scanned') IS NOT NULL")
        and one_of(conn, "SELECT to_regclass('ix_quality_alerts_at') IS NOT NULL"),
        "the table's last accepted scan and the period list each have their index",
    )
    conn.execute(
        "INSERT INTO quality_alerts (kind, worker_id, window_days, defects, total, percent, "
        "threshold, text, recipients) VALUES ('person', 9950, 7, 2, 20, 10.0, 10, "
        "'Брак у Сигнал Якості за 7 дн.: 2 з 20 (10,0 %), поріг 10 %.', 1)"
    )
    conn.execute("UPDATE production_settings SET idle_after_minutes = 20")


def verify_premium(conn, log: str) -> None:
    """[67/95]: f6b3d8a2c917 at head, over hand-made columns and a threshold of 250."""
    check(
        "коефіцієнтів заповнено 0, виправлено 1" in log
        and "дат премії скинуто 1" in log
        and "порогів виправлено 1" in log
        and "було ввімкнено 1" in log,
        "the coefficient, the date, the threshold and the old switch are each counted",
    )
    check(
        one_of(
            conn,
            "SELECT premium_coefficient::text || '/' || piece_bonus_threshold::text "
            "|| '/' || (premium_from IS NULL)::text FROM payroll_settings WHERE id = 1",
        )
        == "1.00/200/true",
        "0,50 is clamped to 1,00, 250 to 200, and the typed date is cleared: the deploy "
        "switches no money on",
    )
    check(
        one_of(
            conn,
            "SELECT count(*) FROM information_schema.columns WHERE "
            "table_name = 'payroll_settings' AND column_name = 'piece_bonus_enabled'",
        )
        == 0
        and str(
            one_of(
                conn,
                "SELECT column_default FROM information_schema.columns WHERE "
                "table_name = 'payroll_settings' AND column_name = 'premium_coefficient'",
            )
        ).startswith("1.30"),
        "the retired switch is gone, and a new row would take the coefficient 1,30",
    )
    conn.execute(
        "INSERT INTO premium_payouts (id, worker_id, date_from, date_to, base_amount, "
        "coefficient, amount, percent, days_count) VALUES "
        "(9949, 9949, DATE '2026-11-02', DATE '2026-11-04', 300.00, 1.30, 390.00, 120.0, 1)"
    )
    second_day = (
        "INSERT INTO premium_paid_days (payout_id, worker_id, day, percent, hours, "
        "rate_amount, delta_amount) VALUES (9949, 9949, DATE '2026-11-03', 120.0, 10, 150, 300)"
    )
    conn.execute(second_day)
    receipt = (
        "INSERT INTO premium_payouts (worker_id, date_from, date_to, base_amount, "
        "coefficient, amount, percent, days_count{extra}) VALUES "
        "(9949, DATE '2026-11-02', {date_to}, 1, {coefficient}, {amount}, 101.0, {days}{more})"
    )
    plain = {
        "extra": "",
        "more": "",
        "date_to": "DATE '2026-11-04'",
        "coefficient": "1.30",
        "amount": "1",
        "days": "1",
    }
    for sql, what in (
        ("UPDATE payroll_settings SET premium_coefficient = 0.99", "a coefficient of 0,99"),
        ("UPDATE payroll_settings SET premium_coefficient = 3.01", "a coefficient of 3,01"),
        ("UPDATE payroll_settings SET premium_coefficient = NULL", "no coefficient"),
        ("UPDATE payroll_settings SET piece_bonus_threshold = 99", "a threshold of 99"),
        ("UPDATE payroll_settings SET piece_bonus_threshold = 201", "a threshold of 201"),
        (receipt.format(**{**plain, "date_to": "DATE '2026-11-01'"}), "a period that ends first"),
        (receipt.format(**{**plain, "amount": "-1"}), "a negative premium"),
        (receipt.format(**{**plain, "coefficient": "0.50"}), "a receipt at 0,50"),
        (receipt.format(**{**plain, "days": "0"}), "a receipt of no days"),
        (
            receipt.format(**{**plain, "extra": ", voided_at", "more": ", now()"}),
            "a void without a reason",
        ),
        (
            receipt.format(
                **{**plain, "extra": ", voided_at, void_reason", "more": ", now(), ' ab '"}
            ),
            "a void reason of two letters",
        ),
        (
            receipt.format(**{**plain, "extra": ", void_reason", "more": ", 'причина'"}),
            "a reason on a live receipt",
        ),
        (second_day, "a second live premium on a paid day"),
        (
            "INSERT INTO premium_paid_days (payout_id, worker_id, day, hours, rate_amount, "
            "delta_amount) VALUES (9949, 9949, DATE '2026-11-04', -1, 150, 0)",
            "negative hours",
        ),
        (
            "INSERT INTO premium_paid_days (payout_id, worker_id, day, hours, rate_amount, "
            "delta_amount) VALUES (9949, 9949, DATE '2026-11-04', 8, 0, 0)",
            "a day priced at no rate",
        ),
        ("DELETE FROM workers WHERE id = 9949", "deleting a person a premium was paid to"),
    ):
        check(refused(conn, sql), f"the schema refuses {what}")
    conn.execute("UPDATE premium_paid_days SET void = true WHERE payout_id = 9949")
    check(
        not refused(conn, second_day),
        "a day released by a void can be paid again: the index counts live days only",
    )
    check(
        one_of(
            conn,
            "SELECT string_agg(conname || '=' || confdeltype::text, ',' ORDER BY conname) "
            "FROM pg_constraint WHERE conname IN ('fk_premium_payouts_worker', "
            "'fk_premium_payouts_paid_by', 'fk_premium_paid_days_payout')",
        )
        == "fk_premium_paid_days_payout=c,fk_premium_payouts_paid_by=n,"
        "fk_premium_payouts_worker=r",
        "a receipt keeps its person, outlives its payer, and takes its days with it",
    )


def verify_names_as_data(conn, log: str) -> None:
    """[68/95]: c2e8a4f6b913 at head, over a layer_labels somebody made by hand."""
    check(
        "підписів скинуто до початкових 1, кодів поза дев'ятьма відкинуто 1" in log,
        "the blank label and the tenth code are each counted",
    )
    check(
        one_of(
            conn,
            "SELECT string_agg(code || '=' || label_uk, ',' ORDER BY code) FROM layer_labels "
            "WHERE code IN ('cells', 'holder', 'heat_shrink')",
        )
        == "cells=Комірки пакета,holder=Холдер",
        "the blank is the seed again, the stranger is gone, the person's own word is kept",
    )
    check(
        one_of(conn, "SELECT count(*) FROM layer_labels") == 9,
        "the six labels nobody typed are seeded: nine in all",
    )
    rule = (
        "INSERT INTO part_rules (scope, battery_id, match_kind, match_key, media_sha, "
        "layer_code, name_uk, state, created_by_name) VALUES "
        "({scope}, {battery}, {kind}, {key}, {sha}, {layer}, {name}, {state}, 'Т')"
    )
    plain = {
        "scope": "'plant'",
        "battery": "NULL",
        "kind": "'name'",
        "key": "'bracket 4'",
        "sha": "NULL",
        "layer": "'holder'",
        "name": "'Кронштейн'",
        "state": "'live'",
    }
    view = (
        "INSERT INTO catalog_stage_views (battery_id, stage, layers, updated_by_name) "
        "VALUES (9948, {stage}, {layers}, 'Т')"
    )
    for sql, what in (
        (rule.format(**{**plain, "battery": "9948"}), "a plant rule tied to a card"),
        (rule.format(**{**plain, "scope": "'card'"}), "a card rule without its card"),
        (
            rule.format(**{**plain, "kind": "'appearance'", "key": "'[Color I05]'"}),
            "an appearance rule for the whole plant",
        ),
        (
            rule.format(**{**plain, "scope": "'card'", "battery": "9948", "kind": "'node'"}),
            "a node rule without its geometry",
        ),
        (rule.format(**{**plain, "layer": "'heat_shrink'"}), "a tenth layer code"),
        (rule.format(**{**plain, "name": "'" + "я" * 61 + "'"}), "a name of 61 characters"),
        (rule.format(**{**plain, "name": "'  '"}), "a blank name"),
        (rule.format(**{**plain, "key": "'  '"}), "a blank CAD key"),
        (rule.format(**{**plain, "state": "'gone'"}), "an unknown state"),
        ("INSERT INTO layer_labels (code, label_uk) VALUES ('glue', 'Клей')", "a tenth label"),
        ("UPDATE layer_labels SET label_uk = ' ' WHERE code = 'cells'", "a blank label"),
        (view.format(stage="'packing'", layers="'{}'"), "a stage view of an unknown stage"),
        (
            view.format(stage="'welding'", layers="'{\"cells\": \"faded\"}'"),
            "a stage view with a fourth state",
        ),
        (
            view.format(stage="'welding'", layers="'{\"glue\": \"shown\"}'"),
            "a stage view of a tenth layer",
        ),
    ):
        check(refused(conn, sql), f"the schema refuses {what}")
    first = rule.format(**plain)
    check(not refused(conn, first), "one live plant rule for a name is accepted")
    check(refused(conn, first), "a second live rule for the same name is refused by the index")
    conn.execute(
        "UPDATE part_rules SET retired_at = now(), retired_by_name = 'Т' "
        "WHERE match_key = 'bracket 4'"
    )
    check(
        not refused(conn, first),
        "a retired rule frees its key: the index counts the unretired only, and the row stays",
    )
    check(
        not refused(
            conn, view.format(stage="'welding'", layers="'{\"cells\": \"shown\"}'")
        ),
        "a stage view of the nine layers and three states is accepted",
    )


def verify_scan_route(conn, log: str) -> None:
    """[70/95]: a9d3f7c2e514 at head, over scan columns somebody made by hand."""
    check(
        "порожніх позначок заповнено 0, порожніх наборів етапів відновлено 1, "
        "невідомих етапів відвантаження очищено 1" in log,
        "the empty set and the unknown stage are each counted",
    )
    check(
        one_of(
            conn,
            "SELECT scan_assembly AND scan_welding AND scan_soldering AND scan_testing "
            "FROM production_settings WHERE id = 1",
        )
        is True,
        "the empty set gets all four back",
    )
    check(
        one_of(
            conn,
            "SELECT string_agg(id || '=' || coalesce(shipped_stage, '-'), ',' ORDER BY id) "
            "FROM production_orders WHERE id IN (9945, 9946)",
        )
        == "9945=assembled,9946=-",
        "the unknown shipped stage is cleared and the real one kept",
    )
    for sql, what in (
        (
            "UPDATE production_settings SET scan_assembly = false, scan_welding = false, "
            "scan_soldering = false, scan_testing = false WHERE id = 1",
            "a settings row with nothing ticked",
        ),
        (
            "UPDATE production_settings SET scan_testing = NULL WHERE id = 1",
            "a NULL tick",
        ),
        (
            # Not `packed`: «ЗВ-3» (e3c9a5d1f742) made it a stage an order ships by.
            "UPDATE production_orders SET shipped_stage = 'вигадане' WHERE id = 9945",
            "a shipped stage the schema does not know",
        ),
    ):
        check(refused(conn, sql), f"the schema refuses {what}")
    check(
        not refused(conn, "UPDATE production_orders SET shipped_stage = 'ready' WHERE id = 9946"),
        "a shipped stage of the four is accepted",
    )
    conn.execute("UPDATE production_orders SET shipped_stage = NULL WHERE id = 9946")
    check(
        one_of(
            conn,
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'production_settings' AND column_name LIKE 'scan_%' "
            "AND is_nullable = 'NO' AND column_default = 'true'",
        )
        == 4,
        "the four hand-made columns are NOT NULL with the default true",
    )


if __name__ == "__main__":
    sys.exit(main())

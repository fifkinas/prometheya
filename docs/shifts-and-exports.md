# Shifts, the merge rule, exports, background jobs

## Shift lifecycle and the merge

Status flows `draft` → `closed` → `exported`.

Several foremen each get their **own** `Shift` row for the same date and independently mark attendance for overlapping sets of workers. Reconciliation happens in `services/export_job.py` (it lived in `scheduler_service.py` until the export was split out of the scheduler; `scheduler_service.py` now only registers the jobs):

- `execute_export_for_date` merges the day's closed shifts, builds Excel, uploads to Google Drive, Telegrams the admins, and flips the shifts to `exported`.
- `check_and_spam_conflicts` runs every 10 minutes but returns immediately unless the hour is 17 — it pressures foremen to agree before the 17:40 export. **Since «Р-23» (25.09.2026) it sends a set of disagreements twice at most** (the owner's answer of that day): when the set is first seen, and once more from the 17:30 tick if the same set still stands. The set is a key in Redis (`rl:conflict_warning:{date}:{sha1}` over the lines and the foremen involved, alive until 18:00); a third foreman, a changed mark or a lock that settles one person makes a new set, which is sent again. The reminder goes from 17:30 and not 17:40 because the export claims every closed shift at 17:40, after which the job finds nothing. Redis down sends anyway — a duplicate is a nuisance, a lost last warning a payroll dispute. The words of the message are the owner's own and untouched.
- **The second foreman does not wait for the job** («Р-23»). `GET /foreman/shift/current` carries `others_marks` beside `others_comments`: what the other foremen of the date handed in about the same people — `closed` and `exported` shifts only, never a draft, never a foreman's automatic row about himself. The tablet compares each with its own unsaved draft (the server cannot see it) and, only while they differ, draws «{бригадир} відмітив(ла) інакше: …» under the row with «Повідомити про розбіжність». That button is `POST /foreman/shift/{id}/conflict-notice` (`SUBMIT_REPORTS`, own shift only), `conflict_watch.send_conflict_notice`: it checks the comparison again on the server, refuses a matching draft, a person nobody else has handed in and a day the director locked, sends the `conflict_warning` kind to the other foremen whose mark differs (never the sender) in the job's own per-person shape, journals «Явка» with both versions, and answers the sentence the row shows — who was told, and who was not and why. One notice per person per shift in ten minutes: the second press is a 429 «Про цю розбіжність уже повідомлено N хв тому». `tests/test_conflict_notice.py`, `tests/test_conflict_watch.py`.
- `catch_up_missed_exports` runs 5 seconds after boot and exports any still-`closed` day, so a server that was down over an evening self-heals.

**The merge rule lives in `core/timesheet.py` and nowhere else, and its two halves are a setting.** By default (owner, 18.08.2026) the **smallest figure wins**: an absence is zero hours and settles the day against any presence, and among records that all say present the lowest hours are paid — whoever pressed «Здати зміну» last decides nothing. Which reason a doubly-absent day carries is a **priority**, not a clock («Р-22», owner #32, 20.09.2026): «Лікарняний» before «Відпустка» before «Відгул» before «Прогул». Both halves live in the one-row `merge_settings` (`d9a4c7e2f318`), edited from «Система» → «Правила злиття явки»: the director may turn the hours rule round (the higher claim paid, any presence beating an absence) and reorder the reasons. Every payer and reporter loads the row once per request (`services/merge_settings.load_rule`) and hands it in, so the 17:40 export, the admin's download, the payments grid, the cabinet and the live board settle one day one way. A director's locked mark («Перезаписати явку в усіх бригадирів») stands above the rule. **Since «Х-8»
(07.10.2026) the lock lands only where the person already is** — every shift of the date that holds a
row for them — and, when none does, in the actor's own shift of that date (`_actor_shift_for`; closed
when it is a draft holding nobody but the person and the actor). Until then it landed in every shift of
the date, row or not, and the owner found his own override as six «Прогул» rows, three of them in
seniors' shifts that had never seen him. A future date is refused 409 («Явку на майбутню дату
перезаписати не можна…»); the route answers «Явку перезаписано (змін: N)»; the dossier card reads one
line «Перезаписано: {ПІБ}» with the overwritten foremen under it, and the HR calendar's day marks
«· перезаписав {ПІБ}». The button keeps its words: «усіх бригадирів» now means every foreman who marked
the person. `consolidate_attendance` was written twice — once in the 17:40 export and once in the admin's on-demand export — and the two copies happened to agree while nothing kept them agreeing. They are the same day's payroll in two documents. `tests/test_timesheet_merge.py` pins the rule and asserts neither service has grown its own copy again.

## Correcting a day that has already been exported

Exported used to mean final. `_assert_day_not_exported` refuses all four director timesheet writers, `assert_can_edit_shift` refuses the foreman, and `reopen_shift` refused everyone — so a mistake noticed after 17:40 could only be undone with an `UPDATE` typed into the database by hand. There is now a way through, and it produces a **new file on Drive beside the old one**, never a silent overwrite.

Two pieces of state carry it:

- **`shifts.reopened_at`** — set when a shift is pulled back out of `exported`, cleared by the export that ships it again. It is the only thing separating "closed, waiting for its first export" from "closed again after a correction", and the two must not be confused: `catch_up_missed_exports` filters `reopened_at IS NULL`, so a day being corrected never re-exports on a timer. Deliberately **not** a fourth status value — `exported` is tested in fourteen places across six modules, and every one would have to learn the new name.
- **`day_exports`** — one row per (date, revision) with the file names, links and **Drive file ids**. The ids used to be logged and thrown away; renaming the superseded file needs them, and needs them to come from our own table rather than from a search by name. `mark_file_superseded` is the only call in the system that modifies a file it did not create, and it physically cannot reach a file we did not record.

Who may unlock what:

- **A foreman may recall his own exported shift** (owner decision, 17.08.2026) from the tablet — `POST /foreman/shift/{id}/reopen`. Management is Telegrammed immediately and the action log names him: he has just pulled back figures somebody was paid from.
- **A supervisor may not** recall someone else's exported shift. Unlocking one shift of an exported day would leave the rest of the date frozen and the uploaded file half-true.
- **The tablet offers the recall at the moment it is wanted.** `assert_can_edit_shift` freezes a submitted shift against its own foreman (rank below `SUPERVISOR_RANK` — management edits straight through), so a mark on a `closed` shift came back 409 and the mutation quietly refetched: the switch sprang back with nothing said, and a foreman who had submitted could not mark the director absent or find out why (owner report, 19.08.2026). `sendMark` in `useForemanDashboard.ts` now gates the *send*, asks «Відкликати і змінити», and on yes calls the same reopen endpoint and then writes the mark — the optimistic edit is already drawn by then, so accepting just lets it stand and declining refetches the server's truth over it. The server rule is untouched and remains the last word.
- **`CORRECT_EXPORTED_DAY` unlocks the whole day** («Виправляє явку після зведення дня: розблоковує, переписує, формує корекцію»; `MANAGE_SYSTEM` until «Х-9», 29.10.2026) — `POST /director/timesheet/{date}/reopen`, with a written reason that goes into `AdminActionLog` verbatim and out to the other supervisors. Back to `closed`, not `draft`: the data was submitted and only needs correcting, and the director's own write paths ask for nothing more than a day that is not `exported`.
- **And a supervisor could edit an exported shift outright, without unlocking anything** (audit 26.08.2026, finding M-2, now fixed). `assert_can_edit_shift` waved rank ≥ `SUPERVISOR_RANK` past the status check entirely — the branch exists so «Здати за бригадира» can reach a `closed` shift, which is right, but it also reached an `exported` one. Three routes went through it: `PUT /foreman/shift/{id}/attendance/{worker}`, `POST /foreman/shift/{id}/log`, and `DELETE /foreman/shift/log/{id}`. So the same edit, by the same person, against the same day, was refused on the director's screens by `_assert_day_not_exported` and accepted on the foreman panel — and the corrected figure never reached the file on Drive, because nothing marked the day for re-export. The supervisor branch now refuses `exported` — since «Х-9» with a sentence that sends the holder of the right to the person's card, where the correction is one confirmed press, and everybody else to the three people who may make it; it asks the **shift's** own status rather than the day's, which is the sharper question this function is in a position to ask — a draft nobody exported stays editable even on a day somebody else's shift was exported from. `tests/test_exported_shift_immutable.py`.

### One confirmed press («Х-9», 29.10.2026)

The owner, given four toasts «Табель за 28.10.2026 вже експортовано — зміни неможливі» on the «Оплати» day modal: the programmer, the director and the shift lead may change everything, but the consequences and proposals must be written out and a confirmation asked. Until then the way past was three acts on two screens — unlock in «Закриття дня», rewrite on the card, press «Сформувати корекцію №N» — and the refusal arrived once per shift of the date.

`services/exported_day.pass_exported_day` is the one gate, called by the four director writers (`override`, `override-day`, both resets) before any write:

- **The day is not exported** → `None`, nothing to say.
- **The caller lacks `CORRECT_EXPORTED_DAY`** (HR, a foreman) → 409 «Табель за {dd.mm.yyyy} вже зведено. Зміну після зведення вносить директор, керівник зміни або програміст з картки людини».
- **The caller holds it and did not confirm** → a structured 409, `code: day_exported`, carrying what the press will do (`consequences`): when the day was shipped and by whom (`exported_at`, `triggered_by_name`, NULL = the scheduler), the files, `revision` and `next_revision`, the person's merged mark before and the requested one after, and the day's pay before and after — omitted when the person has no rate the payroll can price, rather than drawn as a zero, and omitted for a caller without `export_salary` (`consequences(include_pay=…)`, «Р-27m» review: `correct_exported_day` does not imply the payroll right, and the rights matrix can hand out the one without the other).
- **Confirmed with a reason under five characters** → 422 «Вкажіть причину зміни після зведення».
- **Confirmed with a reason** → in the write's own transaction, `unlock_exported_day` (the reopen route's UPDATE and journal line, no commit), then the write. After the commit, `after_commit` Telegrams the supervisors and starts the re-export in the background under `job_guard` (`force_upload=True`, the presser's name as `triggered_by_name`, a «Табель» journal line «… (корекція №N) — після зміни явки»). The answer is the sentence the modal keeps on screen: «Явку перезаписано; корекція №N формується — файл з’явиться на Drive за хвилину, керівники отримають повідомлення».

**The mark is one primitive** (`exported_day.mark_changed_after_export(db, work_date, by, reason)`, factored out of the confirmed branch 31.10.2026 with no change to it): the next revision read, `unlock_exported_day` (back to `closed`, `reopened_at`, the «Табель» journal line), a `Correction` returned. It is also set by a queued station scan whose trusted bench time fell on an exported date («СК-20c», card В-65 ★ a; `docs/stations.md` «A trusted time on an exported day»): `by` None journals as «Система», the rights are never asked — the scan happened — and after the commit the supervisors get the unlock Telegram without a correction being started; the office forms it in «Закриття дня» once the queue has flushed.

The modal (`PayDayModal` → `ExportedDayConfirm`) renders the 409 inline: «Табель за … зведено … (автоматично / ПІБ), файл …», «Що станеться:» with four lines (the money line only when the server sent it), a required «Причина» and one danger button «Перезаписати і сформувати корекцію №N». There is no `useConfirm` after it and no toast: the block is the confirmation. The self-mark and the foreman panel have no such block, so on an exported day they answer with a sentence only (`refuse_exported_day`). Tests: `tests/test_exported_day_frozen.py`, `PayDayModal.test.tsx`.

**Since «Р-27y» (P-228 D3, 17.12.2026) the pay calendar asks before the press.** `payments.worker_payments` marks every day on screen and every unpaid day with `exported` (`exported_day.shipped_days`: the dates whose shift stands `exported`, with the latest `DayExport`'s time, author, revision, the next one and its file); the panel's read (`GET /director/payments/worker/{id}`) adds those facts as `shipped_days` and `may_correct_exported` (`exported_day.may_correct`). The person's own read (`/auth/profile/pay`, `/home/pay`) carries the flag only. So `PayDayModal` draws the block open with «Причина» from the start and the one press sends `confirm_correction` with the reason; the 409 above stays the gate (an older server, or a day shipped meanwhile, still opens the block on the refused press). The server's gates are unchanged: `override_attendance`, the reason of five characters, one's own hours locked. A paid day keeps its receipt: the correction changes the timesheet, the receipt's hours and sum stay, and the difference stays visible. Tests: `tests/test_pay_shipped_day.py`, `PayDayModal.test.tsx`.

**Where a correction after the export is made («Р-27m», P-156 D6):** from the person's card on that day — the panel's day set in the top bar, then «Явка» (the form and «Скинути явку за …», which read the same `day_exported` 409 and draw the same `ExportedDayConfirm`) or «Оплати» (the calendar's day, `PayDayModal`). No other route and no other rule: the server's gates are the ones above. The server leaves the money pair out for a caller without `export_salary`, and the block strips it again for such a viewer — a second layer. A refusal belongs to its day: the resend goes to the day the server refused, and moving the panel's day drops the block at once.

What the re-export does differently (`execute_export_for_date`):

- Revision 1 keeps the historic file names exactly, so an ordinary evening export is unchanged. Revision ≥ 2 adds `_Корекція_{n}` to both workbook names and stamps «КОРЕКЦІЯ №N» into the sheet title.
- **It consolidates every shift of the date, not only the ones it claimed.** The claim is still `WHERE status = 'closed'` (that is what resolves the 17:40-vs-catch-up race), but a correction re-exports a day whose other shifts are already `exported` — merging the claim alone would build a partial timesheet and then supersede the complete file with it.
- The previous revision's files are renamed «… (застаріло)», never deleted (owner decision). A backfilled revision 1 has no file id — its links only ever existed in a Telegram message — so the rename is skipped, and that is expected, not a failure.
- **It says who ran it** («Р-23», 25.09.2026). `day_exports.triggered_by_name` holds the name of the person who pressed «Фінальне зведення дня» or «Сформувати корекцію №N», copied at the press; NULL is the scheduler — the 17:40 job and the hourly catch-up — and every export older than the column, which nobody can tell apart. The Telegram notice ends «Запустив(ла): {ПІБ}» or «Запущено автоматично.»; the press writes an `AdminActionLog` «Табель» row «Сформував фінальне зведення за {dd.mm.yyyy}» (with « (корекція №N)»), beside the unlock that was already journaled that way; the panel's «Закриття дня» reads the state under its title — «Не зведено» / «Зведено 17.08 о 17:40, автоматично» / «Зведено 18.08 о 09:05, Шпак Ж. І., корекція №2» — and names the author on every file under «Вивантажено на Google Drive». `execute_export_for_date` returns whether it exported anything, so a press that lost the claim to the 17:40 job answers 409 «Цю дату щойно звів хтось інший або розклад — оновіть сторінку» instead of a success nobody earned, and journals nothing.
- **The unlock says what comes after it.** The modal reads: «Після розблокування бригадир може повернути свою зміну в чернетку й здати заново, або ви перепишете явку з картки людини. Потім сформуйте корекцію №N — інакше автоекспорт цю дату більше не чіпає.» — the unlock alone changes no figure.

`tests/test_export_revisions.py`, `tests/test_export_panel.py`, `tests/test_exported_day_frozen.py`, `tests/test_shift_reopen.py`.

## Days the plant does not want a file on Drive

The owner, 29.08.2026: «добавить функцию что сегодня явку не сливать и не заливать на гугл диск и добавить функцию выбирать дни недели когда заливать на гугл диск и когда нет.» Batch «Д9». One row, `export_settings` (singleton, `ck_export_settings_singleton`), seven `upload_mon`…`upload_sun` booleans and a nullable `skip_upload_date`.

**Only the upload is optional, and that is the whole design.** The check sits at the top of `_upload_reports_to_drive` and nowhere else, so everything before it happens on a skipped day exactly as it always has:

- the claim `closed → exported` runs, or `catch_up_missed_exports` finds the shifts still `closed` and ships the day at 18:20 anyway, from whatever state the timesheet reached by then;
- the `day_exports` row is written with NULL links, or the next correction of that date collides on its revision number.

A skipped day is a day whose paperwork is complete and whose folder is quiet. Everything around the upload already tolerated `NO_UPLOAD` — a `DayExport` with NULL links, a supersede that is a no-op — which is why this needed no new state anywhere else.

**The check is inside the upload, not at its callers**, and that is what makes the hourly catch-up obey it for free. Only `POST /director/export/run-daily` passes `force_upload=True`: somebody who named a date and pressed a button has said what they want more precisely than any standing rule, and refusing them silently is how a setting becomes a bug report.

**`skip_upload_date` is a DATE, not a flag.** «Пропустити сьогодні» pressed on Friday means Friday and expires by itself; a boolean would need a nightly job to clear it, and a job that fails leaves the plant quietly not uploading for a week. Seven columns rather than a bitmask for the neighbouring reason: a weekday reads as its own name in a query, in `alembic check`, and in the journal line.

**A pause of up to a fortnight, in one press** (item К-N1, owner 11.09.2026, on dev 12.09.2026, deployed 14.09.2026). `skip_upload_until` is the last day, inclusive, and the pair is a closed range that `_skip_range` resolves for both eras of the row — an end of NULL beside a start is that single day, which is exactly what «Пропустити сьогодні» wrote before the column existed. `set_skip_days(db, days, actor)` starts the range today, refuses anything outside 1–14 with «Пауза — від 1 до 14 днів», and journals the two dates rather than the length: «на 3 дні» read in November says nothing about which files are missing. `set_skip_today(False)` is the one way out of both kinds of pause — it clears the whole range, because the panel offers it as «Скасувати паузу» and a cancel that left four days in place would lie about what it did. The evening notice names the end of a multi-day pause («пауза до 14.09») instead of repeating «вимкнено на сьогодні» for four evenings. The panel resolves the pair exactly as `_skip_range` does, closed at both ends: on the last day of a pause the card still reads «Звіти не йдуть на Drive до 14.09» and still offers «Скасувати паузу», rather than falling back to the one-day button on the day somebody is most likely to be checking when the reports resume.

**Backups are not pausable and never were.** Nothing the nightly dump can reach reads `export_settings` — it uploads on its own schedule, before the app is even up — and `test_export_upload_schedule.py` pins that structurally, because the next person adding a pause switch would otherwise reach for the row that is already there. The pin walks the import graph out of `backup_job.py`, lazy imports included (Drive is two of them), and refuses both `export_settings` anywhere in it and the column names in every module it reached; a two-file check would have stayed green for a helper that read the row. It starts at the job and not at `scheduler_service`, where every job in the plant sits side by side — the export job among them, and that one reads the pause by design. The card says so on screen: «Нічні резервні копії це не зупиняє — вони вивантажуються завжди» (question 7, option (a)).

**The notification grew a third branch.** Before this, any missing link fell into «⚠️ Помилка Google Drive!», so a plant that had asked for Sunday off would have been told its uploads were failing every Sunday evening — and the message that means a real failure would have stopped meaning anything. A skipped day says «Вивантаження на Google Диск пропущено: за розкладом (нд)» or «…: вимкнено на сьогодні», and carries the workbook as an attachment, because the figures exist and nobody is going to find them in a folder.

`GET`/`PUT /director/export-settings` (MANAGE_SYSTEM, the same right as closing a day), drawn as seven switches and a «Пропустити сьогодні» button inside the «Закриття дня» fold — the question is asked while looking at the day. Tests: `tests/test_export_upload_schedule.py`, `DriveUploadSchedule.test.tsx`.

## A draft belongs to the foreman

**Attendance reaches management when the foreman submits the shift, not while he is filling it in.** `director_service.get_live_attendance_board(db, target_date, include_drafts=False)` reads `closed`/`exported` only; `GET /director/shifts/live-attendance?drafts=true` is the explicit ask behind «Показати чернетки» in the control panel, and only then do marks come back flagged `is_preliminary`. The same split already governs the day merge (`admin_service._day_shifts`) and the salary report.

This is a **reversal of an earlier owner decision** — drafts used to be included unconditionally, on purpose. The numbers moved under the director's eyes as the foreman typed, and «Зберегти зміну» decided nothing because everything was already upstairs. The docstring on `get_live_attendance_board` says so; do not "fix" the default back. `tests/test_live_attendance.py` pins both halves.

**Even with the drafts shown, a draft's row nobody touched is not a mark («ДФ-6», plan P-200, D1, 11.12.2026).** A draft is born full: every person of the roster «був», 9 hours, `edited_by_id` NULL. Until then `drafts=true` read it as a mark, and it stood as a «був» beside every absence of the submitted statements: on 11.12.2026 «Відсутні» on «Огляд» read 0 with «Показати чернетки» on while the submitted statements held ten absences, because three accounts that lead no crew had each opened a draft holding all 108 people as present (on 01.12, 02.12, 04.12 and 09.12 the same default stood beside 45 of the 46 absences), and every one of those people read «Бригадири не згодні» besides. Now `get_live_attendance_board` adds one `or_` to its `WHERE` when the day holds a draft: the row's shift is not a draft, or `own_shift._touched()` says somebody decided the row, the same test the panel's hand-in prune and the self-mark collapse use. The prefill is the row that is present, 9 hours, 0 minutes, with no reason, no comment, no `edited_by_id`, no lock and no `is_auto_self`; the foreman's save stamps every row of his statement («Х-10»), «Перезаписати явку» stamps and locks the row it writes, and an unstamped «не був», other hours, a note or the holder's automatic row are answers too. So «На зміні», «Відсутні» (`StatsRow`, unchanged), the roster's filter, the disagreement, «У звіт піде» and the person's card all read the same marks. A saved draft keeps every row; an overwritten row stays; a person whose only rows are such defaults is not on the board that day; a day whose statements are only drafts and hold nothing else answers `is_empty: true` and no rows, as it does without the drafts (the panel reads `data` only). Without `drafts=true` the query and the answer are what they were. *Not changed, recorded:* the «Попередній» merge (`admin_service._day_shifts(include_drafts=True)` → `_gather_consolidated_attendance`) still reads every row of a draft, untouched or not. `tests/test_live_attendance.py`.

Two consequences worth knowing before they surprise someone:

- **«На зміні» reads 0 for most of the day**, until the brigades submit. That is the intended behaviour, not a broken counter.
- A director override on a draft row used to lose a race against the foreman's very next autosave `PUT`. By default that row is no longer visible to override — but «Корекція явки» in the dossier still works, because it writes by `worker_id` + date and never depended on what the board shows.

Deliberately unchanged: **output (`Виробіток`) still flows live.** `get_phases_analytics` and `get_live_shifts_status` are untouched, so the phases chart and «Бригадир в процесі» keep moving during the day — only the marks are held back.

## Closing a shift

Closing goes through `POST /foreman/sync-shift`, not `POST /shift/{id}/close` — no client calls the latter. Its payload replaces the shift's output **only when it actually carries `work_logs`**; an empty list means "leave the output alone", because the panel records output during the shift via `/shift/{id}/log` and sends `work_logs: []` at close. Treating that empty list as authoritative deleted every output row on the shift, so the act of closing a shift erased what it had produced — and the «Виробіток» sheet came out empty again, this time with the rows genuinely gone rather than merely unjoined. `tests/test_shift_close.py`.

### The offline report: queued, replayed, shown («СК-43»)

**Where it is written.** «Зберегти зміну» with no network — a thrown non-`ApiError`, i.e. no answer at all — puts the payload (`shift_date`, `foreman_code`, the crew's attendance, `work_logs: []`) into the browser's IndexedDB under `pending_shifts`, draws the shift closed and says «Немає мережі: звіт збережено на цьому пристрої» in the save bar, for as long as the report waits on the device. An `ApiError` is the server's answer, is said in the same place in the server's words, and is never queued (`docs/frontend.md`, «A write that was refused is never reported as done»). One module owns the key, `features/foreman/offlineShiftQueue.ts` (`enqueue`, `readQueue`, `removeSent`), and every write goes through `idb-keyval`'s `update()`: the replay that lived on the kiosk read the list, awaited each send and stored what it had read at the start, so a report queued during a send was erased. The stored shape is unchanged — an array of payloads — so a report queued on a tablet before «СК-43» still replays; a value that is not an array reads as empty and a read never rewrites it. `removeSent` takes the first entry equal to the sent one by JSON, so two identical reports are two entries.

**The close runs even when the browser says it is offline** («АУ-1», 24.12.2026). React Query's default `networkMode: 'online'` holds a mutation while the browser reports offline and never calls its function, so with the tablet's Wi-Fi off the press neither failed nor finished: the `catch` that queues the report did not run, `pending_shifts` stayed empty, and a reload lost the crew's day. `useSyncShiftMutation` names `networkMode: 'always'`, so the request fails at once and the report is queued. The attendance marks name `'online'` on purpose: they wait in the open page (a reload loses them) and go out by themselves when the link is back, because failing at once would refetch the shift and draw the server's old values over every mark made without a link. The recall of a handed-in shift names `'always'`: an edit after an offline hand-in asks for it, and held it let the corrected hours stand on the screen while the report on the device kept the old ones. It now fails at once, says so, and the edit is taken back; the correction is made again when the link is back and the report has gone. A device that can neither send the report nor store it says «Звіт не збережено…» and asks not to close the page, the only copy left. `useForemanCloseShift.test.tsx`, `useForemanBookSays.test.tsx`, `foremanMutations.test.tsx`.

**Who replays it, and when.** `useOfflineShiftReplay`, mounted by `ForemanDashboard` beside `useForemanDashboard` — so every host of the book (the route `/foreman-dashboard`, the panel's «Зміна») has it. Until 11.11.2026 the only replay was mounted by the wall kiosk `/tablet` (`useOfflineShiftSync`, deleted): a page that holds nobody's session and that nobody opened — 0 loads since the 09.11 deploy — so a report queued on any device a foreman uses was never sent. Triggers: the mount, every 30 s, the browser's `online` event and «Надіслати ще раз»; one run at a time. Off while the book may not submit (`submit_reports`) and in the view-as mode, where the server refuses every write (`VIEW_AS_WRITE_REFUSAL`).

**Only one's own report is sent.** `process_offline_sync` takes the foreman from the cookie and ignores `payload.foreman_code`, so a report queued by one foreman and replayed under another's session on a shared tablet would be written into the other foreman's shift. The replay sends an entry only when its `foreman_code` equals the session's and both are non-empty; any other entry stays in the queue untouched and is drawn as «звіт іншого бригадира» with no name and no payroll number.

**Two states, for this page load only** (memory, never stored). `waiting` — not tried yet, no answer, a 5xx, or a 401 (the session lapsed; the next sign-in sends it). `refused` — any other `ApiError`, with its sentence. The timer and `online` retry only waiting entries; a refused one is tried again on the next mount or by its button. A delivery removes the entry, invalidates `foremanKeys.currentShift()` and says «Звіт за DD.MM надіслано»; a refusal invalidates the same key, because the book drew as closed a shift the server did not close. Sentry hears one event per entry per page load, at its first refusal, never for a 401.

**Removal.** Only a refused own entry has «Прибрати з пристрою», behind a confirm that says the server holds no copy. The row disappearing is the whole result; nothing is sent.

**What a late replay may rely on.** The server takes a `shift_date` from today back `SYNC_BACKDATE_DAYS` (14, an environment variable) days; older is a 422 — refused, shown with its sentence. Inside the window `process_offline_sync` upserts the attendance, replaces output only when `work_logs` is non-empty (the book sends none), asks `_assert_marked_self` only of today's shift, never demotes an `exported` shift (the data still lands), and stamps `last_activity_at` — so a report replayed twice, or after the 17:40 export, changes nothing that was already right.

### A self-mark closes the shift it had to create

«Моя явка» (`docs/auth.md`) has no crew and no «Зберегти зміну» behind it, so it has to answer for the shift status itself. The 17:40 export claims `status == "closed"` and nothing else, so a manager's mark left in a `draft` nobody submits is a day that is never paid.

The rule is decided by the shift's **contents**, not by who created it, and since «Х-10» (29.10.2026) it is one helper — `services/own_shift.target_shift_for` — for the self-mark and for a manager's override alike:

- **The writer has no shift for the date** → it is created `closed`, and the export will claim it. `submitted_at` stays `NULL`, which is what tells this kind of `closed` from a handed-in one.
- **The shift is `closed` or `exported`** → the row is written into it.
- **A draft whose other rows are all untouched prefills and that has no output** → it is a look at the panel, not a crew: the prefills are deleted, the row is written, the shift goes `closed`, and one «Зміна» journal line reads «Ремонт ДФ-1 (наживо, при відмітці): зміна #{id} закрита з однією відміткою, знято {n} типових рядків». «Untouched» is both the stamp and the shape: `edited_by_id IS NULL` (the foreman's PUT and the sync stamp it since «Х-10»), not locked, not automatic, present, 9:00, no reason, no comment — so a legacy hand-marked row with no stamp but any other value is kept.
- **A draft with a real crew** → a self-mark stays in it, and the widget's read says how many (`crew_count`): «Ви ведете зміну з бригадою (N відмічено): ваша явка піде разом із нею після «Зберегти зміну»». A manager's override of a person none of the date's shifts holds goes instead into the date's **management shift** (`management_shift`): `is_management`, `foreman_id NULL`, `closed`, `submitted_at NULL`, one per date (`uq_shifts_management_date`, a partial unique index, written with `ON CONFLICT`), never a draft (`ck_shifts_management_shape`). `get_or_create_shift` never opens it (no foreman owns it), every view labels it «Корекція керівництва» and names the author from `edited_by_id`, and the merge takes its locked rows as settled like any other lock.

**A supervisor's own mark never waits in a draft («ДФ-3», 16.11.2026, plan P-149).** The fourth case above holds for a foreman, a senior and a group leader only. A supervisor — rank ≥ `SUPERVISOR_RANK` (the director, the programmer, the shift lead) who passes `may_mark_self` — hands nobody in: «Години» is his correction tool, not a crew book, and on 16.11.2026 the programmer's own card mark sat in a draft of his own book where he had corrected a few people, so the 17:40 export never saw his day. The gate is one function, `own_shift.own_mark_never_waits` (card «В-122», answered «a»; an answer «b» widens it there and nowhere else); the roster's `can_mark_self` column alone is not it, so an HR post on a rank-5 bundle with the switch still on keeps the old rule.

- **One home per date.** A person's own row lives in one counted place, and every door reads and writes it in one order (`own_shift.own_row_home`, `.first()` — an override's locked copies make two rows of one person legal): a **locked** row of the person wherever it stands (the write is refused with the lock's sentence, nothing moves); else the person's row in the date's **management shift** (every own-mark write of every door goes there, for everybody); else the «Х-10» cases above.
- **The fourth case for a supervisor** (`own_mark_out_of_draft`): his own shift is a draft that stays a draft → the row goes into the management shift, `edited_by_id` = himself, **no lock** (it merges as the ordinary vote an own row in a closed own shift already is — `core/timesheet.py` untouched — and the card stays editable). An unlocked own row the draft still holds is deleted in the same transaction with one «Явка» line «Власну відмітку {ім'я} за {дата} перенесено з чернетки #N у корекцію керівництва». Three roads reach it: the card beside a crew or output draft; the book's «Моя явка» on a draft (`upsert_attendance` → `_own_mark_target` when `worker_id == actor.id == shift.foreman_id`); and `reopen_shift`, where a manual own row (`edited_by_id` = the holder, unlocked, not `is_auto_self`) moves to the management shift — or is dropped when one already stands there — while a foreman's row, an auto row and a locked row stay.
- **The exported day.** Once `day_is_exported(date)` none of that runs: nothing writes into an `exported` shift, creates a management shift or re-exports by itself. The card refuses the day first, as before; the book's own mark with a row already in the management shift is refused with the shared sentence (`refuse_exported_day`), and without one it stays in the draft and goes out with the late hand-in. `reopen_shift` reads the question before it turns the shift into a draft, so the recall of an exported own shift moves nothing.
- **The hand-in never forks a second row.** The book's payload carries every entry, the holder's included, and its offline replay too. In `_upsert_attendance`, when the management shift holds the holder's row his entry is taken out first: `closed` and unlocked → it updates THAT row; `exported` or locked → dropped with a log line; and an unlocked copy of him in this shift goes. `_assert_marked_self` accepts a row in this shift OR in the management shift, and `_ensure_self_attendance` writes no automatic row when the management shift holds him — a hand-in ends with exactly one row of the holder on the date.
- **What the screens say.** `_shift_state` returns the management row among the book's `attendances` in their shape (lock included) and leaves it out of `others_marks` / `others_comments`, so the holder never reads his own mark as a stranger's. A management-shift row with `edited_by_id == worker_id` and no lock is an own mark: the board ships `is_own` and `markAuthor` prints «власна відмітка»; both comment prefixes (the 17:40 file, the director's download) and other foremen's `others_marks` say «Власна відмітка» through `director_common.mark_source_label`. The card gains `own_never_waits` and `draft_others` (the touched rows of other people in today's own draft) and, with the flag, names how many of those still wait instead of promising the mark goes with the crew. An empty day in a person's file offers «Поставити явку за {дата}» — the same override route, seeded «Присутній, 9 год».

`tests/test_supervisor_own_mark.py`.

**A supervisor's hand-in carries only the rows somebody decided («ДФ-3», D9, 16.11.2026).** The panel prefills every person of the roster at 9 hours on a look, and a supervisor's roster is the plant: on 16.11.2026 the programmer tapped two people in a book of 110 rows, and handing it in would have sent the other 108 into the export with a full day each. Every road that turns his own book from draft into closed — the button (`close_shift_and_notify`, management submitting for him included) and `/sync-shift` — removes the other people's untouched prefills in the same transaction through `own_shift.drop_untouched_prefills`, judged by the one `_others` / `_touched` pair `_collapse` uses, with one «Зміна» journal line «Здача зміни #N керівником: … знято N типових рядків». The trap is `_upsert_attendance`, which stamps `edited_by_id` on every row it writes, and the tablet's payload is the whole book. So for a supervisor, on every status of the shift, `own_shift.undecided_default_lines` reads the server's rows **before** the INSERT and takes out of the payload each line that says only the default (present, 9 hours, 0 minutes, no note — `line_is_default`) while the server's row for that person is an untouched prefill, or there is no server row and the shift is closed or exported. Those lines are neither written nor removed; in a draft the prune then deletes the prefills they stood for. Every line still in the payload is an answer and is written with the author stamp. In a draft a line with **no** server row counts as decided: every roster person without a management post already holds a prefill there, so such a line is a tap whose PUT failed — a manager marked «Присутній 9 год» — and it is kept. A replay of the same payload onto the closed or the exported shift (a lost response, the tablet's queue after 17:40) therefore inserts nothing, deletes nothing and writes no second journal line; the prune runs on a draft only. The holder's own row follows D2/D4; a foreman's, a senior's and a group leader's hand-in is the whole book as before. The reads of his own row (`own_row_home`, `management_row`) and the recall flush first — the production session runs `autoflush=False`, and their `populate_existing` would otherwise drop a pending `last_activity_at` stamp — and the recall copies his row into the management shift by `INSERT … ON CONFLICT DO NOTHING` before deleting the draft's copy, so a card mark landing in the same second wins instead of raising on `uq_attendances_shift_worker` (invariant 8).

**D9's gate is the rank alone, and the book says what it leaves out (plan P-154 C, 17.11.2026).** `own_shift.book_hands_in_decided_only(person)` = `role_rank(system_role) >= SUPERVISOR_RANK`, read at the three D9 call sites (the button, `_upsert_attendance`, `/sync-shift`). D9 is about what a supervisor's press means for OTHER people's rows; `may_mark_self` (the per-person switch, the HR and accountant exclusion) decides only where his own row lives, so `own_mark_never_waits` stays the gate of D1–D5 and D7 and of nothing else. A director who switched self-marking off, or an office bundle raised to rank 5, hands in only decided rows like the rest; his own row is never D9's. A foreman's book is untouched: for him the untouched default IS the answer, and a rule «defaults nobody touched stay out» for everybody would remove nearly the plant's whole attendance. Nothing D9 leaves out is left out in silence:
- `_shift_state` (`GET /foreman/shift/current`) carries, for a book under the gate only, `decided_only: true` and `undecided_count` — the other people's untouched prefills in this draft (`own_shift.undecided_prefill_count`, the same `_others` / `_touched` pair, 0 outside a draft). A foreman's book carries neither key.
- The answers of `POST /shift/{id}/close` and `/sync-shift` carry `handed_in` (the rows of other people the book holds after the hand-in, `own_shift.others_rows_count`) and `left_out` (the prefills removed; on a replay onto a closed or exported shift, the default lines not written) for such a book only; every other answer stays `{"status": "success"}`. No `response_model`.
- The tablet draws one muted line above «Зберегти зміну» while `decided_only` and `undecided_count > 0` on a draft — «У звіт підуть лише люди, яких ви відмітили. Ще {K} ви не чіпали — їх здають їхні бригадири; щоб здати людину самому, відмітьте її.» — and after its own press keeps «Зміну здано: відміток — {N}. Типових рядків, які не пішли у звіт, — {K}.» in the bar while the shift stays handed in (`useForemanDashboard`'s `handInSummary`). A replay drained later by `useOfflineShiftReplay` says nothing new; the journal line stays its trace. *Not built, named:* a one-press «здати всіх, кого не чіпав, як «був, 9 год»» — the old practice as a deliberate act; it gets a row the day a supervisor needs it.
Pinned in `tests/test_supervisor_own_mark.py` (the `test_c*` tests: a rank-5 holder with the switch off, a custom rank-5 bundle, a foreman's closed rows compared with the code before D9, the state keys, the two answers) and in `ForemanDashboard.test.tsx` / `useForemanCloseShift.test.tsx`.

**A held draft is not «landed» («Х-11», 29.10.2026).** The override writes into every shift that already holds the person, but the timesheet, the pay day, `exported_day.merged_mark` and the 17:40 / correction export read handed-in shifts only (`services/worked_days.CLOSED`). On the plant a confirmed correction of the exported 28.10 found the person only in the actor's own unsubmitted draft, locked that row and nothing else — correction №2 shipped and the day still read «не відмічено». So when no held row is in a `CLOSED` shift, `override_day_attendance` also writes the mark where `target_shift_for(..., for_override=True)` puts it (the actor's own shift, the collapsed look-draft — then the same id, deduped — or the management shift); the drafts keep their locked copy so a later «Зберегти зміну» agrees. One handed-in holder is enough: then nothing extra is written. The journal line says it: «… — зміни не здані, також у корекції керівництва» / «також у своїй зміні» / «свою чернетку закрито». `tests/test_override_held_in_drafts.py`. `reset_worker_attendance` has no such gap — it deletes across every shift of the date, whatever its status.

**A look changes nothing («ДФ-1», 02.10.2026).** Until then `get_or_create_shift` — the GET behind opening the foreman panel — put a `closed` shift with `submitted_at IS NULL` back to draft and prefilled the whole roster at nine hours. A programmer who marked himself, opened the panel by accident and left at once had his mark hidden in a draft nobody handed in: the board, the export and the merge read closed shifts only. Now the GET prefills **only a draft**; a `closed` or `exported` shift takes no rows from a look (which also stops a worker registered after the export from gaining nine hours in the exported shift on the next open). The door for a crew after a self-mark is the recall that already exists: the status strip shows «Зміна: відмічено лише вас» with «Відкрити зміну для бригади» → `POST /shift/{id}/reopen` → draft, and the refetched GET prefills it; the journal line reads «Відкрито зміну для бригади після власної відмітки». The other order — the panel opened first, the self-mark after — collapses the draft when nobody has been marked in it yet, and leaves the mark in the draft only beside a real crew; only then does «Моя явка сьогодні» say so under the saved mark (`shift_status: "draft"` and `crew_count` on the widget's read). `tests/test_own_shift.py`. Pinned in `tests/test_self_attendance.py` and `tests/test_self_mark_survives_panel_open.py`.

**The drafts the defect left behind — a repair the owner runs.** Read-only on the plant on 02.10.2026: the programmer's shifts 2110, 1563, 624 and 599 hold his own mark inside a draft a look created; no line-paid person's shift has that shape. `scripts/repair_self_marked_drafts.py --shift 2110 --shift 1563 --shift 624 --shift 599` prints what it would do and writes nothing; `--apply` repairs each shift in its own transaction, re-read under a row lock (`services/self_mark_repair.py`). A shift is repaired only when it is a draft nobody ever handed in and its holder's own row was written by the holder; then the rows nobody marked by hand (`edited_by_id IS NULL`, not locked) are deleted, anything a person marked or the director locked is kept and named, the shift goes back to `closed`, and one «Зміна» journal row reads «Ремонт ДФ-1: зміна #{id} закрита з однією відміткою, знято {n} типових рядків». Anything else — a foreman's ordinary unsubmitted draft, a shift already closed, an own row somebody else wrote — is refused whole, and the run exits 1. Two consequences: **run it only after fix A is on the plant** (before it, one more look re-breaks the shift; an image without the service cannot even import the script), and **each repaired past date is a candidate of the hourly catch-up** (`closed` with `reopened_at IS NULL`), so it gets a `_Корекція_N` file and a «КОРЕКЦІЯ №N» Telegram line to management — the holder's own hours, never exported before. Pinned in `tests/test_self_mark_repair.py`.

### The submit will not take a day its holder has not answered for

Owner, 28.08.2026: if the person handing the shift in has not marked themselves, show them a window saying so and do not let them past until they have. Three pieces, and each is useless without the other two:

- **Opening the panel writes no row for the person opening it.** `get_or_create_shift` skips `foreman.id` in its default rows, on top of the management exclusion that was already there. That is what gives "no row" its meaning — before it, «Моя явка» was drawn switched on with nine hours nobody had typed, and a senior who worked four hours handed in a statement that said otherwise.
- **A senior of a trade is in his own roster at all.** The trade clause below matched neither `senior_welder` against the welder posts nor `senior` against the management bundles, so it deleted the very person it filters for: the switch put him in his own list and the filter took him straight back out. Invisible while the submit wrote his hours for him; a shift that could never be handed in once the lock existed. The extra arm is `Worker.id == foreman.id`, and it grants nothing — the clause above it still requires `can_mark_self`.
- **`_assert_marked_self` refuses the submit.** In `process_offline_sync`, after the payload's marks and before the automatic one, so the window where "no row" still means "was not asked". It asks `may_mark_self` — the same predicate the write uses (`docs/auth.md`) — and skips a shift that is not today's (the offline queue must drain days whose answer can no longer be given) or already `exported` (the mark would be refused by `assert_can_edit_shift`, leaving the day stuck between two refusals). Deliberately **not** in `close_shift_and_notify`: «Здати за бригадира» exists because the foreman is not there to answer.

The tablet asks the same question before it calls anything, because it is regularly offline and a refusal that only exists on the server would let the panel queue the shift and report it saved. `tests/test_self_mark_before_submit.py`, `ForemanDashboard.test.tsx`, `MyAttendanceBlock.test.tsx`.

Which workers a foreman may see is decided by `foreman_service.get_allowed_workers`, and it is the same list `assert_worker_on_roster` checks a mark against. Two rules, in this order:

- **Management is on a plant-wide roster.** They were filtered out until the owner's 2026-08 decision — a director works shifts like anyone else and is paid from the same timesheet. `is_hidden` is the switch for keeping somebody off it, not their role. «Plant-wide» is `reach_of` answering `plant` — the holder of `LEAD_EVERYONE` («Веде всіх працівників: явка і друк за всіх»; `VIEW_ALL_LOGS` until «Х-6», 07.10.2026), which is every foreman (`sub_admin`) and the three rank-5-and-up bundles (HR holds it too, and submits no shift).
- **A senior sees his own trade and himself — never management** («Х-5», 07.10.2026; the owner: «старший паяльщик видит только всех пайщиков и все, ни больше, ни меньше»). The trade is keyed off the *specialization*, not the role, so a senior solderer cannot mark a welder. From 19.08.2026 to 07.10.2026 the trade branch also admitted management (`bcb657d6`, the owner's report that the director was on nobody's list); «Р-2» took management off the senior's print list on 20.09 and left attendance on purpose, and «Х-5» takes it off attendance too — management marks its own day («Моя явка сьогодні»; `d4a8f2c6e917` switched `can_mark_self` on for every live management wearer whose switch was off — two on the plant on 07.10, the shift lead and HR), and a `LEAD_EVERYONE` foreman still has them. The filter chips are built from the people the server sends, so «Керівництво» left the senior's sheet by itself. The «and himself» half is the submit lock above pointed at the reader. `tests/test_visibility.py`, `tests/test_senior_trade_roster.py`.
- **The group leader sees «the rest» and herself** («Х-6», 07.10.2026; the owner: «групп лидер отмечает только разнорабочих, то есть всех остальных… может быть какие-то электрики»). `LEAD_OUTSIDE_TRADES` («Веде всіх поза ділянками старших») adds `core.post_groups.rest_posts`: every post below her rank that is neither management nor in a led group — handymen, feeders, preparators, a packer, tomorrow's electrician — and the trainees headed nowhere or only outside the led groups. A group is led when its posts stand on two rungs (`led_groups`), computed from the dictionary, so the day a director creates «Старший різноробочий» in the handymen's group the handymen leave her roster without a deploy. Until «Х-6» her `VIEW_ALL_LOGS` gave her the whole plant, solderers and welders included; it is a read right again («Огляд», «Люди»).
- **A trade is a set of posts, and trial posts join it from the dictionary.** A senior's finished posts are the posts of his group that stand below him («Л-2a», 07.10.2026; until then the map `SENIOR_TRADES`) — soldering is `solderer` and `connector_solderer`, split apart in batch 4 for the pay tier and not because a different person watches them. Which trainees belong to a trade is **not** a second list here: a trial post already records what it ends in (`specializations.trainee_next_posts`), so «Стажер паяльщик» is on the senior solderer's roster because the dictionary says so, and a trial post the plant invents tomorrow lands on the right roster with no deploy. A trainee whose end is undecided was on **every** senior's list from 27.08.2026 («somebody has to be able to mark them»); since «Х-5» (07.10.2026) he is on no senior's list — he is one of «the rest», marked by the group leader, until HR gives him the trade's trial post. `tests/test_senior_trade_roster.py`.

A card merged away or removed as empty («ДЛ-1b») needs nothing of its own here, and `_upsert_attendance` is deliberately unchanged: a payload that arrives after the act committed carries an id that is no longer on any roster, so it is dropped as off-roster with its `[SYNC]` log line and the rest of the book is written. A save that was already past the roster read when the act took its locks waits behind them and then meets `attendances_worker_id_fkey`, which answers 409 «Картку цієї людини щойно об’єднано з іншою або видалено — оновіть сторінку» instead of a 500 (`docs/database.md`, the tombstone section; `tests/test_concurrency.py`). The panel's own open (`get_or_create_shift`) answers the same 409 when its default rows meet a card deleted after its roster read, instead of «КРИТИЧНА ПОМИЛКА БАЗИ ДАНИХ». Both acts share that one sentence, which names both since «ДЛ-1c» (P-159 amendment 2, E8).

## An archived person leaves the lists, not the payroll

The owner's rule of 27.08.2026 has two halves that pull against each other: somebody who has left the plant is out of every list and every day's sheet, AND the days they worked before they left are still owed. So `archived_at IS NULL` is the wrong filter for a day's export — it would erase the morning somebody worked on the day they were let go — and no filter is wrong too, because a leaver from March then keeps appearing in every sheet after.

`services/employment_dates.had_left_before(worker, work_date)` is that line, and it is drawn at the START of the day: archived yesterday means gone from today's sheet; archived at lunchtime today means today is still theirs. It is applied where the marks are merged — `export_job._consolidate_shift_attendance` for the 17:40 file and `admin_reports._gather_consolidated_attendance` for the director's download — because those two are one day's payroll in two documents and a rule in only one of them is a divergence waiting to be reported as a bug. A row with no worker at all is left alone: `SET NULL` erased who it was (invariant 3), and the hours still count.

In practice such a row can only be a mark that outlived the employment — a draft nobody submitted, a tablet that still had the person cached — because `get_allowed_workers` stopped offering them the moment they were archived. That is exactly why it is worth a filter rather than a comment: the case is rare enough that nobody would notice the sheet was wrong.

Two things this deliberately does **not** touch. «Зарплата» and the payments panel read `attendances` directly and have no archive filter at all — see «Archived people are paid» above; and the «Працівники» sheet of the manual export now uses `on_the_books()`, so a list handed round the plant as "who works here" stops carrying people who left years ago, and their telephone numbers with them. `tests/test_archived_out_of_lists.py` states both halves, including the one that must NOT be filtered.

## Reports must not lose people or orders

- **Both report queries must `outerjoin` `Worker`, not `join`.** Workers can still be hard-deleted (`admin_service.remove_worker` with `mode="delete"` — the archive is the other half, see `docs/auth.md`), and `work_logs.worker_id` is `ON DELETE SET NULL` — an inner join silently drops a departed worker's entire output from the daily export and the shop total. Rows with no worker are labelled "Видалений працівник". The single most valuable regression file is `tests/test_daily_export.py`: an inner join on a column the foreman panel never fills made the «Виробіток» sheet ship empty for months, with no error anywhere.
- **The foreman panel does not use production orders at all.** It sends `order_id: null` and identifies work by `battery_name`; reports `outerjoin` `ProductionOrder` and prefer the battery, falling back to the order number only when there is no battery. That column used to be headed "Замовлення" and held a battery name in every row the plant has ever produced; owner decision 22.08.2026 (D-7) renamed it **"Виріб (Батарея)"** — the header now says what is in it. The join and the fallback both stay, so finishing orders later brings the old header back for discussion without a migration. (The panel used to send `0` — a reference to a non-existent order, now nulled by migration `a006a978024a` and blocked by an FK.)
- **HTTP headers are latin-1.** Any Ukrainian filename in `Content-Disposition` raises `UnicodeEncodeError` and 500s the whole response. Use `core.timeutils.content_disposition()`, never an f-string.

## The payroll workbook prices a day at the post held that day

«Зарплата» multiplies each person's hours by the rate in force that day. Since
«Щ» (16.10.2026, `c5e8a2f4d716`) the rates are a list — «Оплати» → «Ставки
зарплати» — and the order for one person's day is: **his own rate** in force
that day (`worker_pay_rates`, set on the «Оплати» tab of his card) → **the rate
of the post stamped on the day** (`specializations.pay_rate_id`) at its amount
in force that day (`pay_rate_amounts`, «діє з») → **the default rate**
(`payroll_settings.default_pay_rate_id`) for an unknown, legacy or empty code
and the pooled deleted rows. One function answers it, `services/pay_rates.py`
`Pricing.rate_for`, for the workbook and for «Оплати» alike. A period may
therefore hold three prices — the post's, a raise mid-period, a personal rate —
and the «Ставка» cell prints the distinct amounts in date order as text
(«150 → 180», «180 → 200 (особиста)»), a number when there is one; «Зароблено»
is the exact sum over days, quantized once. The history below is why each of
these is recorded (audit H-2):

- **The post moved under the report.** It was read off the live
  `workers.specialization`, so a person promoted on the 15th was priced at the
  new post's rate for the first fourteen days as well. `attendances.spec_code`
  now records the post held when each mark was made — every write path stamps
  it: the foreman's live PUT, the offline replay, the auto-self row a submit
  writes, the default rows a shift opens with, and the director's override —
  and `_sum_worker_hours` keys hours by `(worker, post)` so each stretch is
  priced at its own rate. Since «Х-12» (16.12.2026) the stamp is the post held
  on the shift's date (`services/day_post.posts_on`), not the live one: a
  corrected old day, a late replay and a draft of yesterday handed in today
  keep the post the day was worked under, and the confirmation on a shipped
  day prices «before» and «after» by that same post. A period containing a
  change prints both in the cells that already exist («Стажер паяльщик →
  Паяльщик», «150 → 180») on **one row per person**: a second row under one
  name is how a bookkeeper pays somebody
  twice. The column is nullable and the report falls back to the live post when
  it is NULL, so a row written by a path this missed prices the old way rather
  than dropping out of payroll. Migration `e5c9d7a2b148` backfilled history
  with the current post — precisely what the old report produced for those
  rows, so no already-issued payslip moved.
- **The two rates lived in the browser.** They were `usePersistentState` values
  in the director's own localStorage, so a second director on a second machine
  had a second pair, and the sheet named neither. Batch «Д6» moved them into
  `payroll_settings` — one row, `id = 1`, edited on «Оплати» and read
  server-side while the workbook is being built. `GET /export/salary` declares
  no rate parameters at all now, so a browser that still sends the old pair is
  ignored rather than obeyed: the period is priced the same whichever computer
  asked for it.
- **The post's rate is read live.** Moving a post to another rate today changes
  what last month's unpaid days are worth; a paid day is frozen on its receipt
  line.

Neither is a bug to remove — the list is meant to be editable — they are facts
that have to be written down. Every run records them: a `salary_report_runs`
row (period, `pricing_note` — «Ставки: Висока 180 ₴/год (Паяльщик, Зварник),
Звичайна (типова) 150 ₴/год (…); особисті ставки: 2 особи.» — who pressed the
button and when, plus the totals; runs before «Щ» keep their pair and the
high-rate codes), and the same sentence stamped under the sheet's own title.
`GET /director/salary/runs` reads the last ten back into «Оплати». The row is
written **after** the workbook is built, so a run that failed is not recorded
as one that was issued.

The workbook itself is not stored. Re-running a period with the same three
inputs reproduces it from `attendances`, which is where the hours have always
lived. `tests/test_salary_report.py`.

## Paying the days, and the one place that prices them

«Зарплата» prints what a period is worth; «Оплати» records what was handed over.
They are two readings of the same evidence, and until 27.08.2026 only the first
existed — see «What has already been paid for» in `docs/database.md` for the two
tables the second added.

**Both go through `services/worked_days.py`, and nothing else may reprice a
day.** The function that turns closed shifts and attendance rows into
`WorkedDay(worker, date, hours, post)` used to be private to
`director_salary.py`; `services/payments.py` needed exactly the same answer, and
a second copy of it is a plant where the workbook and the cash disagree about a
Tuesday. `day_amount(day, pricing)` beside it applies the rate in force that day
(`services/pay_rates.py`).
The one difference between the two callers is deliberate and documented at the
function: payments rounds **per day**, because each day is a line on a receipt,
while the workbook quantizes once per person per period.

The consequences worth knowing:

- **A day is priced by the post held that day** — `attendances.spec_code`, as
  the workbook does. A trainee promoted mid-month is two prices in one debt, and
  `tests/test_payments.py` pins it.
- **Only `closed` and `exported` shifts count.** A draft is a foreman still
  typing; paying against it would settle hours that are about to change.
- **Archived people are paid.** The owner's rule (27.08.2026) is that days
  worked before the archive are owed, so `load_worked_days` has no
  `archived_at` filter and the panel shows the debt of somebody who has left
  with an «Архів» badge beside it. What archiving removes is the person from
  daily lists and exports, not the money from the past.
- **A day says who marked it and when** («Р-12», the owner, 20.09.2026).
  `WorkedDay` carries `marked_by_id` and `marked_at`, taken from the same
  record its name and post come from — the mark that WON the merge, which is a
  different question from the smallest figure the merge chose. The id and not
  the name, because `days_from_marks` is pure and payroll has no use for
  either; `services/payments.py` resolves the ids in one query and both payment
  screens print one sentence, «Відмітив {ПІБ} · {дата} {час}». A corrector
  outranks the submitter: `attendances.edited_by_id` when it is set, the
  shift's foreman otherwise. Null when the mark predates the column or the
  person who wrote it has been deleted, and the day modal says so out loud —
  a blank line there would read as «nobody marked it», which is the one thing
  it cannot mean about a day on the calendar.
- **Nothing is typed at pay time** («Щ»). `POST /director/payments/worker/{id}`
  carries the dates and a comment; each day is priced at its own rate, the pay
  panel shows one line per rate in the selection as the server sent it
  («Висока 180 ₴/год × 56 год = 10 080 ₴»), and every `paid_days` line freezes
  `rate_amount` / `rate_label`; the receipt's `rate_high` / `rate_low` stay NULL
  and its header is derived from the lines. The one exception is the owner's
  answer (B): an optional `rate_override` prices every selected day at one
  amount, the lines freeze «вручну», and the journal line says what the list
  would have paid («за списком було б …»). `rate_override` is a number > 0, at
  most 100 000 and two decimals; anything else is a 422 naming the field
  («Інша сума для цих днів — …»), and the panel refuses it before the POST
  (below).
- **A personal entry that has not started may be replaced or withdrawn**
  (the review of 17.10.2026; decision 1's rule for a rate's amounts, applied to
  a person's). `POST /admin/worker/{id}/pay-rate` on a future date that already
  holds an entry replaces it (the journal line adds «замінено запис …, що ще не
  діяв»); `DELETE /admin/worker/{id}/pay-rate/{valid_from}` withdraws it — 200
  while `valid_from > today_kyiv()`, 409 «Запис з {дата} уже діє — задайте нову
  ставку з іншої дати» once it has started, 404 when there is none; the same
  `MANAGE_PAY_RATES` (since «БХ-2a») and rate class, and the line «Особиста ставка {ПІБ}: запис …
  з {дата} скасовано — не почав діяти» lands in «Оплати» and in the person's
  own journal (`payout`). A started entry is history and keeps its 409.
- **The grid's debt column prices like «Оплати».** `period_grid` loads every
  personal entry, not only those up to the period's last day: the debt column
  counts every unpaid day, after the period too, and must name the sum the
  person's own tab names.
- **The stamp is stable.** `load_pricing` reads the rates `ORDER BY id`, so
  two runs over the same list print the same `pricing_note`; the note prints
  the amount in force at the period's start once, then only real changes
  inside it, and the default rate as «Звичайна (типова) 150 ₴/год (…)» — after
  the name, not among the posts.

`tests/test_payments.py`, `tests/test_salary_report.py`, `tests/test_pay_rates.py`.

## Who changes how the plant pays («БХ-2a», 10.12.2026)

`EXPORT_SALARY` used to open both halves of «Оплати»: paying by the rules and
writing them. «Бухгалтер» pays and never sets a price, so the rules moved behind
`Permission.MANAGE_PAY_RATES`, «Ставки та правила оплати» (requires
`access_control_panel` and `export_salary`; `e4b8c2f6a917`). It gates:

- the rates list's writes — `POST /director/pay-rates`, `PATCH
  /director/pay-rates/{id}`, `POST …/amounts`, `DELETE …/amounts/{valid_from}`,
  `POST …/retire`, `POST …/restore`, `POST …/make-default`;
- a person's own rate — `POST /admin/worker/{id}/pay-rate` and `DELETE
  /admin/worker/{id}/pay-rate/{valid_from}`;
- the premium settings — `PUT /director/premiums/settings`;
- «Виплати ведуться з» — `PUT /director/payments/settings`;
- paying days at a typed amount — `POST /director/payments/worker/{id}` with a
  non-null `rate_override` (the review, 10.12.2026): the receipt freezes that
  price «вручну», so it is a rate change. The refusal is its own sentence,
  `director.RATE_OVERRIDE_REFUSAL`, naming «Ставки та правила оплати»; the
  same route with `rate_override` null stays on `export_salary`;
- the «КЯ-12» norm-balance reset — `POST /production/people/{id}/norm-balance/reset`
  asks for it beside `correct_production` (the review, 10.12.2026): the premium
  counts a period from `max(start, reset_from)` (`premium._starts`), so a reset
  raises the premium. The reach rule (own people, never oneself) is unchanged.

Every read stays on `EXPORT_SALARY`, and so do paying a day at the list's
rates, voiding it, the premium receipt and its void, the workbooks and the
worker requests. The
refusal is the usual `RequirePermission` sentence naming `manage_pay_rates`;
under view-as every write is refused before the gate, as before. The panel
never hides the controls from a holder of `export_salary` without the new right:
the rates list, the person's «Ставка», the premium settings, the date and the
field «Інша сума для цих днів» are drawn disabled with «Змінювати ставки може
той, хто має право «Ставки та правила оплати»» beside them
(`payments.utils.RATES_LOCKED_REASON`; it named two posts until «БХ-2c»).
A holder of `correct_production` without the new right — «Бригадир» and
«Старший» by their bundles — sees «Скинути баланс з дати…» disabled with
«Скидання балансу змінює премію — його робить директор або керівник зміни»
(`PersonNormBalance.tsx`). `tests/test_manage_pay_rates.py`,
`tests/test_norm_balance.py`.

**Three more doors («БХ-2c», P-194, 11.12.2026).** The test is the one above: a
write that changes what people are paid BY RULE asks for `manage_pay_rates`
beside the area's own right, checked in the service before anything of that
request is written, so a refused payload saves nothing.

- **A post's rate link.** `PUT /admin/specializations/{id}` and `POST
  /admin/specializations` stay on `manage_posts`. A `pay_rate_id` that differs
  from the stored one (on create: from the plant's default rate) is refused 403
  with `admin_posts.POST_RATE_REFUSAL` unless the actor holds the rules, and
  the same payload's retirement or group is not saved either. A null or an
  equal id is «unchanged»; a post created with no rate lands on the default.
  Moving a post's rate reprices every unpaid day of everybody on it. «Посади»
  draws the row's and the new-post form's «Ставка» disabled with
  `RATES_LOCKED_REASON` beside it, and the form then sends no rate.
- **A battery norm.** The premium is output over the norm, so writing one
  (anything that reaches `battery_norms.set_norm`) asks for the rules beside
  `manage_system`: `PUT /director/batteries/{id}` when a norm moves (the whole
  save is refused), `POST /director/batteries` (a card is born with its
  soldering norm), and `POST /director/batteries/import` when the file writes a
  norm (`docs/battery-import.md`). The refusal is
  `battery_norms.NORM_RIGHT_REFUSAL`, raised by the one helper
  `battery_norms.assert_may_set`; `set_norm` itself checks no rights, because
  the migration, the seeds and scripts call it. The card editor draws both
  norms disabled with the reason; on a new card «Зберегти» is disabled with it.
- **A per-post bonus on a battery.** `PUT /director/batteries/{id}/bonuses`
  stays on `manage_system`; `director_batteries.replace_bonuses` refuses a
  keeper without the rules before the first delete, 403 with
  `director_batteries.BONUS_RIGHT_REFUSAL` (`assert_may_set_bonuses`). Nothing
  reads those rows until «З-7» and the panel has no editor for them yet.
- **Outside on purpose: appointing a person to a post on another rate.** It is
  an act about one person inside the reach the assign rights already bound, it
  is journalled, and the price it lands on was written by a holder of the rules.

**The one hard pair.** `manage_pay_rates` does not act without
`export_salary` (`core/permissions.HARD_REQUIRES`): `security.permissions_for`
drops it when the payroll is missing, whichever way it went (a personal revoke,
a bundle save, «Права посади», a move to another post). Nothing stored is
rewritten, so giving the payroll back brings the rules back. Every route guard
and the session answer read `permissions_for`. The «Права» tab draws such a
right as on, from the payload's `not_acting`
(`security.held_back_by_hard_pairs`), so its hint reads «Увімкнено, але не
діє», and a press there compares the stored switch, never `effective`. It is one pair and not the whole of
`PERMISSION_REQUIRES`: the census of 11.12.2026 found the other edges describe
where a control is drawn, and two live bundles (the builtin `hr`, the post
bundle «Груп лідер») hold rights without the door by design. The SQL audiences
(`role_service.permission_predicate`, `workers_with_permission`) read bundles
and the arrays without this drop; none of them is asked for `manage_pay_rates`,
and they decide who receives a Telegram line, not who may write.

## Премія за перевиконання норми («ПР-1», P-85, 07.11.2026)

The money for working above the norm. It replaced the piece bonus («ПР-4»: `_task_block` priced every unit past the threshold at its card's `battery_role_bonuses` amount, showed it on the phone as «премія ≈ X — показ, не нарахування», and paid nothing). `services/premium.py` is the one place it is computed: the people list, the person's page and the payout all read `_period`, and a test pays what the preview showed.

**The formula.** A counted day has output with a norm (`norms_service.day_share`, both tasks together, exact) and marked hours on a closed shift (`load_worked_days`). Its pay is the rate in force that day (`Pricing.rate_for`: personal → post → default) × the hours; its Δ is `(share − 1) × pay`. A debit-only day («КЯ-5b») has `share ≤ 0` and Δ = `share × pay` (0 without hours); its pay does not join the base, because nobody worked to a norm on it. Over the period:

- **period %** = 100 + Σ Δ / Σ pay × 100 — weighted by each day's pay, so 120 % on a full day and 80 % on a half day is 106,7 %, not 100 %;
- **premium** = coefficient × Σ Δ, only when the period % is strictly **above** «Премія від» (`piece_bonus_threshold`, default 105) — 105,0 % exactly pays nothing;
- a period at or under the gate pays nothing and writes nothing: the next look starts from the same first day, so a shortfall (or a small surplus) carries.

The gate is decided on the exact `Fraction`, never on the rounded figure. The money is rounded once: the base and the premium are the exact Σ quantized half-up to the kopiyka; each day's Δ on the receipt line is rounded on its own and need not add up to the base (three days of +214,2857 ₴ are 214,29 each and 642,86 together).

**What does not count.** A day without a norm («без норми») is listed and left out. A day with output and no marked hours («явку не відмічено») **holds the whole period**: the button says «Явку не відмічено за N днів — премія чекає (DD.MM, …)», and the accountant may still pay through an earlier «по».

**The period** is the system's, not the accountant's: it starts on the latest of the day after the person's last live receipt, «Премія діє з» (`payroll_settings.premium_from`) and the norm balance's reset in force («КЯ-12», `latest_resets`). Only «по» is picked, and never later than yesterday.

**Off until a date is set.** `premium_from` is NULL after the migration; while it is, the pages say «Премію не ввімкнено — задайте «Премія діє з»», the list is empty, and a payout is refused with that sentence. No job, no scan and no export writes a premium; only an `EXPORT_SALARY` holder pressing «Виплатити премію» does. The settings («Коефіцієнт премії» 1,00..3,00, «Премія від» 100..200 %, «Премія діє з») are edited by `MANAGE_PAY_RATES` since «БХ-2a» (paying and voiding stay `EXPORT_SALARY`) and journaled «було → стало».

**The receipt** (`premium_payouts` + `premium_paid_days`) freezes the coefficient, each day's hours, rate and Δ. The payout recomputes everything on the server: the request carries «по» and, optionally, the amount the page showed — a figure that moved since is refused with the new one. Lines go in `ON CONFLICT DO NOTHING` against the partial index; a day another live premium holds is refused «Цей день уже оплачено премією: DD.MM.YYYY» and the whole payout is rolled back.

**The void** is a status with its reason (≥ 3 characters), never a delete: `voided_at`, `voided_by_id`, `void_reason`, the lines' `void` mirrored, the days released into the period again. Only the person's latest live receipt can be voided — the next period starts the day after it, so a voided receipt in the middle could never be settled again.

**What a premium freezes.** The norm balance («КЯ-5») counts only the days no live premium line holds (`norm_balance.paid_days`): «оплачено» on the balance card means the premium receipt, and the salary receipt no longer freezes it. A correction («КЯ-4», `_assert_days_unpaid`) and an article change («КЯ-14», `_paid_refusal`) refuse a premium-paid day as they refuse a salary-paid one: «День уже оплачено премією (квитанція від DD.MM): …».

**Where the second pay line shows («ПР-2», «ПР-3»).** «Оплати → Премії» (`EXPORT_SALARY`, folded until opened): the settings form, then a row per person with output in their own period or a receipt in the last month, ordered «посада → прізвище → id»; a row opens the person's page — the days table, the footer «Період 01–07.11: 108,4 % · база +1 240 ₴ · × 1,30 = 1 612 ₴», «по» (yesterday by default), «Виплатити премію 1 612 ₴» or the reason it is disabled, the receipts with «Анулювати» on the newest live one. The same block sits folded on the person's «Оплати» tab. The pay sheet (`pay_sheet.py`) has a «Премія, ₴» column — each day's signed Δ, frozen on a live receipt, live otherwise — and its total row says «Премія: виплачено DD.MM» / «не виплачено». The salary workbook has «Премія, ₴» — the live receipts PAID in the period by `paid_at`, never an accrual — and a sheet «Премії» listing them; a person paid in the period with no hours in it gets a row of their own, so the column adds up to the sheet. The phone, under «Норма за період», says at most two lines: the last receipt within a month («Премія: 390 ₴ за 25–31.10 · виплачено 01.11») and the open period («… · не виплачено», or «Премії за період немає: 97,0 %»); nothing while the premium is off, and nothing on a session opened at a table.

**Never on the floor.** `/station`, `/w` and the foreman's tablet show no premium (`/tv` did not either until it was retired, 11.11.2026, «Р-27b»): `clock_without_money` strips `premium` with the old keys. The АВ-3 digest does not carry it.

**A risk the owner should know before setting the date.** The soldering norm reads 1 on the cards nobody timed (`core/norms.py`, `PLACEHOLDER_SOLDERING_NORM`): a day over such a card is thousands of per cent, and the premium would price it. Set real norms on the cards in use first; a day past 99 999 % is refused by name rather than paid.

## Period exports: one person's sheet and the day-book («Ж-6», 22.10.2026)

Two downloads cover a period where the office used to glue days together by
hand. Both are bounded at **92 days**: past that the server answers 413
«Період не більше 92 днів — оберіть коротший проміжок або вивантажте кілька
файлів», and a start after the end is a 422 (`_bounded_period` in
`api/routers/director.py`, invariant 20).

- **One person's pay sheet** — `GET /director/export/salary/worker/{id}?start_date&end_date`
  (`EXPORT_SALARY`, the payroll workbook's right; a foreman gets 403). The file
  is «Зарплата_{Прізвище}_{start}_{end}.xlsx» through `content_disposition()`,
  one sheet «Працівник»: a title block (the name, the post today with «в
  архіві» when archived, the period, who made it and when), then one line per
  worked day — «Дата», «Посада», «Год», «Ставка, ₴/год», «Зароблено, ₴»,
  «Виплачено» (the receipt's date or «—»), «Примітка» (the personal rate's
  note) — then «ВСЬОГО», then one line about rounding. Days with zero hours and
  absences are not lines. `services/pay_sheet.py` reads the days through
  `load_worked_days` and prices them with `Pricing.rate_for` — the very path of
  the workbook and of «Оплати», so no third pricing exists. A day already paid
  at a rate other than today's list shows both, «180 (виплачено за 150)»: the
  amount is the list's, the receipt is what was handed over.
- **The rounding note is the one difference from the workbook, and it is
  printed.** The sheet rounds per day (`hours_amount`, ROUND_HALF_UP to the
  kopiyka), because each day is a line a person reads; the workbook quantizes
  once per person per period. The sheet says it in its last line — «Підсумок
  округлено по днях; у загальній відомості — за період; різниця ≤ 1 коп на
  день» — and `tests/test_pay_sheet.py` holds the two totals within half a
  kopiyka per line (hours and the run's total hours round `ROUND_HALF_UP`, as
  the workbook's do).
- **The norm balance is one line under the total** («КЯ-5», 25.10.2026):
  «Баланс норми за неоплачені дні з {dd.mm.yyyy}: −0,4 дня ≈ −9 шт PRO-6S3P»,
  or «Баланс норми: усі дні з нормою оплачено», and no line for a person with
  no norm day in the period (`norm_balance.sheet_line`, the arithmetic in
  `docs/orders.md` «The balance over the unpaid days»). It is a read beside
  the pay, never part of it.
- **Every person sheet is a run.** One person's pay is the most sensitive read
  here, so each download writes a `salary_report_runs` row of `kind` 'person'
  with `worker_id` set (`b3e8d1f4a627`, `docs/database.md`) and the journal
  line «Відомість за період для {ПІБ}: {a}–{b}» under «Оплати». The run list
  in «Оплати» (`list_salary_runs`) reads only `kind = 'workbook'` — the plant's
  workbook runs — so a hundred person sheets never push the last payroll off
  the list. Never `worker_id IS NULL`: the key is SET NULL, and a deleted
  person's sheets would read as payrolls.
- **Not under view-as.** Both payroll downloads are GETs, and the view-as mode
  lets every GET through as the viewed person, so the run row (and the sheet's
  journal line) would name that person instead of the one looking. Both refuse
  first, before any write, as `download_backup` does: the sheet with 403
  `PAY_SHEET_VIEW_AS_REFUSAL`,
  «Відомість не завантажують у режимі перегляду очима іншого…»,
  the all-people workbook with 403 `SALARY_WORKBOOK_VIEW_AS_REFUSAL`,
  «Відомість зарплати не завантажують у режимі перегляду очима іншого…».
  The day-book writes neither and is left as the one-day exports behave (no
  refusal).
- **«Явка і виробіток» for a period** — `GET /director/export/day-book?start_date&end_date`
  (`DOWNLOAD_EXCEL`, the right of the one-day downloads it concatenates). Two
  sheets, «Явка» and «Виробіток», with «Дата» in front; each day goes through
  `admin_reports.get_daily_shift_data`, the one-day workbook's own function, so
  the merge rule of `core/timesheet.py` stays the only one; the director's
  merge rule (`merge_settings.load_rule`) is read once for the period and
  passed to every day. Only handed-in
  statements count (`closed`, `exported`); the days with none are listed under
  the attendance sheet. It writes no run row: it is not money. Built in
  `asyncio.to_thread` (invariant 21).
- **People are in one order on all three.** The one-day attendance sheet, the
  17:40 file and the period book share `excel_service.attendance_sort_key`:
  the post's rank, then the name through `name_sort_key`, then the worker id
  (invariant 28), so the period file is the days' files concatenated, line for
  line. The id rides in each row under `ROW_WORKER_ID` and is left out of the
  sheet. Before «Ж-6» the one-day files sorted names by code point.

Neither filters `is_hidden`: payroll does not, and a sheet that dropped a
hidden person would disagree with the workbook about the same days.

## «Явка» by «Оформлення» («Ж-9», 16.11.2026)

The office asked for a list of the official, the unofficial or the trainees
for a day or a period (P-138), and then for several of them in one file
(P-138a). Two downloads, both behind `EXPORT_SALARY` — «Оформлення» is office
information everywhere — both refused under view-as before any read (the
journal line would name the viewed person), both journaled under
«Вивантаження» with the kinds named:

- `GET /director/export/attendance-by-employment?date&mode&employment=…` —
  the day's «Явка», `final` or `preview` like the plain download.
- `GET /director/export/day-book-by-employment?start_date&end_date&employment=…`
  — the period's «Явка» sheet alone, ≤ 92 days (`_bounded_period`).

`employment` is repeatable: `official`, `unofficial`, `trainee`, `none`, one to
four distinct values in any order. Repeats collapse, the order asked changes
nothing (files are named and titled in the card's order), an unknown value is
422 «Невідоме оформлення — оберіть зі списку», none at all is 422 «Оберіть
оформлення — хоча б одне». Nobody of the chosen kinds is a 404 sentence naming
them («… немає людей з оформленням «Офіційно» чи «Стажер» — оберіть інше
оформлення або дату»), never an empty workbook.

- **The kind is the one held on the row's own day**, read from the dated
  table `worker_employment_kinds` through `employment_history.kinds_on`, never
  from today's card. On 02.11.2026 four people of 108 were already filed
  differently from their cards; a list by today's card would put them in the
  wrong file for every past day. The table's rule and its one writer:
  `docs/database.md` «Оформлення by date».
- **Nothing here merges a mark.** `employment_exports` reads the plain day's
  rows (`admin_reports.get_attendance_rows`) and the period's
  (`period_daybook.collect`) and only files them; `tests/test_timesheet_merge.py`
  holds it to that. So the four lists never share a person and add up to the
  plain «Явка» — `none` takes a row with no kind that day and a deleted
  person's pooled row (invariant 3).
- **One kind** is that list, with no column naming the kind and no count of the
  others. **Two or more** are one sheet in the house order (invariant 28 — the
  kind never enters the sort key, the list is not cut into blocks) with a
  column «Оформлення» before «Примітка». All four is the plain «Явка» plus that
  column.
- **«Примітка»** is the next change after the row's day, «з 14.11.2026 —
  Офіційно», on the hours warning's soft yellow, and the column exists only
  when at least one row has a note.
- **The day file** is `generate_shift_report_buffer` with two keyword-only
  arguments: `title_suffix` («ЯВКА ЗА 02.11.2026 · ОФІЦІЙНІ І СТАЖЕРИ»; three
  kinds «…, … І …»; four «ЗА ОФОРМЛЕННЯМ») and `list_totals` («Разом
  присутні», «Відсутні», «Усього у списку», and a line per kind when two or
  more are ticked). The 17:40 file, Drive and the plain downloads pass neither,
  and a test compares the plain download with the builder part for part.
- **The period file has no count line per kind** (P-154 B5, kept on purpose):
  a person is a row per day there, so «Офіційні: N чол.» over a period would
  add up person-days and read as people
  (`test_the_period_file_has_no_count_line_per_kind`).
- **A correction is not held back by an earlier export** (P-154 B4). A file
  already downloaded is not a lock: «Діє з» moved or a change cancelled after
  it re-files the days, and the next download of the same day or period
  follows the base (`test_a_correction_is_not_held_back_by_a_list_already_taken`
  downloads «Офіційні», moves «Діє з» past that day, and the second download
  is the 404 sentence). The journal keeps who changed what after which
  download.
- **Names:** `Явка_{date}_офіційні_стажери.xlsx`, `Явка_проміжна_…` in preview,
  `Явка_{date}_за_оформленням.xlsx` for all four, `Явка_{start}_{end}_…` for a
  period, through `content_disposition()` (invariant 13).

## Two books during the pilot (batch «З»)

From the pilot on, a pack's welding, soldering and testing are recorded twice: by the scan at the table (`stage_events`, `docs/stations.md`) and by the foreman, who keeps entering `work_logs` exactly as before. **The foreman's book is the one that pays until the exit criterion below is met.**

- **The export is unchanged.** The 17:40 export, the «Виробіток» sheet, the payroll workbook and «Оплати» read `work_logs` and the attendance tables, and nothing on that path reads a scan: `stage_events` is read only by `services/production_service.py`, `services/production_reads.py` and `services/norms_service.py` (checked 11.09.2026). `a3f7d1c5e982` also gave `payroll_settings` a piece-bonus switch, off, with its threshold at 105 % of norm; the norms read it to show what a bonus would come to, and no payroll path pays it.
- **«Звірка» is opened every working day** — the third tab of the production panel. One row per person, article and task (welding or soldering): what the scans say, what the foreman's table says (`core.output.consolidate_output`, the net figure — never a raw sum) and the difference, largest first. People meet on `worker_id`, never on names, so two people with one surname never merge. Articles meet on the card's name, because that is what a foreman's row stores (`work_logs.battery_name`), so a card renamed during the pilot splits a person's row in two: the foreman's figure under the old name, the scans under the new one. A serial typed in at a table is in these rows like a scanned one (`docs/stations.md`, «Typing a number instead of scanning it»). The screen says the rule in one line: «Дві книги ведуться паралельно. Поки не зійдуться — платить табель бригадира.» A difference over the threshold below is explained that day, while the people who made it still remember it. For that, `GET /api/v1/production/worker/{id}/foreman-lines?date=` (`VIEW_ALL_LOGS`, `production_reads.foreman_lines`) returns the foreman's side line by line: every welding and soldering `work_logs` row for the person and day as it was written — the foreman's name, the shift, the article (`battery_name`), the task, the amount, the time period, the defect flag and the defect reason — ordered by shift and then as written, never summed, because the row's figure is `consolidate_output`'s net of exactly these lines. The drilldown on the panel (`ReconciliationDrilldown.tsx`) lists them in its right-hand column «Табель бригадира», grouped by shift so two foremen's books stand apart, each line with its article, task, half of the day and, for scrap, its reason. Below them, under «Що порівнює звірка», it keeps the reconciliation's per-article net figures with the merge rule in one sentence: «Придатні рядки однієї зміни складаються, брак — окремо. Якщо записали двоє бригадирів, береться менший виробіток і більший брак. Потім брак віднімається від придатних — так виходить число табеля.» The subtraction applies with one foreman too: `net = max(0, good − defect)` for every key. A difference the lines do not explain is usually that rule at work. The route is one step wider than the panel's `view_production`, so a viewer without `view_all_logs` sees the server's refusal sentence in that column, not an empty one. The board's «Брак» of «П-5» (whose defect it is, `docs/stations.md`) is a read of the scan log and changes no figure here: the foreman's defect lines are what the net subtracts, and the foreman's book still pays.
- **The exit is two numbers, read in this order:**
  1. **Bind rate ≥ 95 %** — the share of the day's scans credited to somebody (`totals.bind_rate`: attributed events over all welding, soldering and testing events; reprints and desk decisions are left out, a desk decision being a defect marked on the panel: `source: "manual"` with no table. A serial typed in at a station has its table and counts like a scan, here and on the people board: `_AT_A_TABLE` in `services/production_reads.py`, and `docs/stations.md`, «Typing a number instead of scanning it»). It is measured first because a table nobody bound feeds the unattributed bucket, and while that bucket is large the per-person differences are about binding, not about scanning.
  2. **A difference of at most 2 % per person per article, for five consecutive working days**, with every larger one explained. The percentage is a row's difference against the foreman's figure for it. Below 50 packs in a row, 2 % is less than one pack, so there the criterion means an exact match.
- **The exit is read on the screen, not by hand** («З-10», 05.10.2026). «Звірка» opens with the block «Вихід із подвійного обліку» (`ReconciliationExit.tsx`), fed by `GET /api/v1/production/reconcile/exit` (`VIEW_PRODUCTION`, `production_reads.exit_read`). It judges the last five *working* days before today inside a 31-day lookback (`EXIT_DAYS`, `EXIT_LOOKBACK_DAYS`): a working day is a Kyiv day either book holds something for — a welding, soldering or testing scan at a table, or a foreman's welding or soldering row in a shift of that date — so a Sunday nobody worked is skipped, not failed. Today is never judged: the foreman's book closes at the end of the shift. A day passes when both numbers hold for it: `bound × 100 ≥ 95 × scans` with at least one scan, and no row with `|difference| × 100 > 2 × foreman` (`EXIT_BIND_PERCENT`, `EXIT_DELTA_PERCENT`) — integers throughout, so a 94,96 % day is never rounded into a pass, and a row the foreman never wrote (foreman 0) always fails. The block is green — «Умову виконано: 5 з 5 днів поспіль» — only when five days are present and all five pass; otherwise it counts the streak from the newest day. Each day names the half that failed and the row furthest off (person, article, task, the two figures and the share), because a larger difference is explained by a person and that row is the one to ask about; the screen rounds a bind rate down and a share up to one decimal, so it never contradicts the server's verdict. The block ignores the panel's date: the question is always about the days behind today. The caveat of the net figure stands — a day with scrap reads as the defects' difference until the drilldown explains it.
- **Until both hold, the foreman's table pays.** Phase 2 then brings more articles, percent of norm shown to management (not on `/tv`) and the owner setting the bonus threshold; the station PIN it also listed arrived early, in this batch («З-5b», `docs/stations.md`). Retiring the foreman's per-stage entry is phase 3, a batch of its own.

## Background jobs

APScheduler (`Europe/Kyiv`), all registered in `start_scheduler()`: draft reminder 17:30, conflict detector every 10 min, daily export 17:40, `pg_dump` backup to Drive 04:00 (see `docs/backups.md`), unexported-shift reminder 03:00 (deletes nothing since «Ш-1»), stealth expiry 03:05, session and absent-device purge 03:10, permission-bundle refresh every 60 s, stock depletion forecast 08:45, weekly defect report Friday 18:30, the idle watch every 15 min 06:00–22:45 (`notify_idle_workers`, silent outside Mon–Sat 06:00–18:59, `docs/stations.md`), the director's digest 18:00 Mon–Sat and the week's on Monday 08:00 (`day_digest`, «Підсумок» below), release of today's starters 00:05, «Працює з» stamping 00:10, end of trial periods 00:15, the table told in Telegram every minute (`notify_seats`, below), release of every bound production table 23:50 (`close_open_bindings`, `docs/stations.md`), the close of every stopped label run nobody decided 23:40 (`label_run.close_undecided`, `docs/printing.md`), the door's events poll every 5 min and the door's days recompute 00:25 (`docs/hik-connect.md`, «Прохідна»). Every one of them reports out through Telegram to `super_admin`/`sub_admin` chat IDs.

Every job is wrapped in `job_guard("name")` at registration: an escaping exception is logged with a traceback, sent to Sentry, and Telegrammed to `super_admin`/`director`. **A job that swallows its own exception defeats this** — the export and backup deliberately re-raise after logging, and new jobs should too. A silent nightly failure used to be indistinguishable from success.

Sentry (`core/observability.py`, and `Sentry.init` in `main.tsx`) is a no-op unless `SENTRY_DSN` / `VITE_SENTRY_DSN` is set; both scrub cookies and headers so the `worker_code` session token never leaves the plant.

**The 17:40 notice names who fell short today** («КЯ-5», 25.10.2026). The export's Telegram message — the plain one and «ЗЛИТТЯ УСПІШНЕ, БЕЗ ВИВАНТАЖЕННЯ» (a day the plant keeps off Drive); not the Drive alarm, which carries the file and its cause only — gets one more line, «Нижче норми сьогодні: Шевченко О. 72 %, Бондар І. 85 %», from `norm_balance.below_norm_today`: the day's scanners whose day percent is under 100, in the plant's order of people (invariant 28, never by the percent), stealth people left out, thirty names at most and « і ще N» after them. Nobody under the norm, or no scan day at all, is no line. The read runs in its own savepoint after the uploads and before the commit, and a failure there is a warning in the log, never a failed export.

Structural check: `scheduler_service` must not contain a Telegram URL — that would mean it had gone back to sending notifications without retries. Everything goes through `telegram_service.send_message`.

## «Ваш стіл на сьогодні» (every minute, «ТГ-1», 05.11.2026)

`services/seat_notice.notify_seats`, under `job_guard`. A person with `tg_chat_id` and a seat in today's plan (`day_plan.effective_plan`: the day's own document, else «Типовий план») gets «Олена, сьогодні ваш стіл — «Зварка 1» (Зварювання, Цех 1). Посадив(ла): Бондар Іван.» at `shift_start − seat_notice_minutes`, and «Ваш стіл змінено: тепер «…»…» once a plan that moves them has settled (below). A word nobody knows is left out: a table outside any zone or room has no bracket, a seat from before `assigned_by_id` and a hidden or archived author have no last sentence. The owner's answer to В-85 is that it cannot be switched off: `seat_today` is `mutable=False` in the catalogue, and no value of N means «off». It requires no bound phone: `tg_bound_device_id` is NULL for every chat from before that column.

- **A seat** is a person named on a card of a table that exists and is on, and on the floor themselves. A post rule, a table still on paper and a table switched off seat nobody.
- **The two settings** are `production_settings.shift_start` and `seat_notice_minutes`, on «Система» → «Початок зміни», behind MANAGE_SYSTEM (`GET/PUT /api/v1/admin/shift-schedule`). `SHIFT_STARTS_HOUR` (06:00, the production day's boundary) is another thing, and `stock_prediction.py` still has its own 08:45: it could read this setting, and has not been pointed at it.
- **Working days and the late limit** are one rule the code already had, `station_watch.in_watch_hours`: Monday to Saturday, 06:00 to 18:59. The repo has no holiday calendar, so a public holiday that falls on those days is a working day here. A plan saved at 19:05 tells nobody, and tomorrow is another key.
- **The time is a threshold, not a moment.** Each pass compares the plan's table with the table last told, so a seat saved after `start − N` goes out as a first message, and a backend that was down at 08:15 tells everybody at its first pass.
- **`tg:seat:{worker}:{date}`** holds the table last told, for two days. It is claimed with `SET … GET` before the send and handed back if the send fails, so a restart in the middle of a pass repeats nothing; the price is that a process killed inside one send may lose that one message. It lives in Redis alone, so a Redis restart that loses its data sends the day's message again.
- **A failed send** is not told, and is tried three times per person and table, ten minutes apart (`tg:seat:try:{worker}:{date}:{table}`, `count:not_before`), which gives up by 08:35 on an 08:15 message. A chat that blocked the bot unbinds itself in `telegram_service.handle_tg_error`. An exception from the send counts as a failed send and the others still go.
- **A change settles first** («ТГ-1b», P-73): a changed table is told only when two passes in a row see it, so a person dragged across the board hears once, the table that stands, within about two minutes, and never the table they passed through. `tg:seat:seen:{worker}:{date}` holds the table the last pass saw, written for everybody on the list every pass, with the same two days as the other keys. The first message of the day waits for nothing.
- **Absent today, not told** («ТГ-1b»): a row of today's attendance with `is_present = false`, in any foreman's shift and by any reason — the foreman's mark or the person's own «Моя явка» — silences the first message and the change alike (`_absent_today`, one query a pass). No row, or a row that says present, changes nothing. A future day cannot be marked (`director_attendance`), so a person on leave who stays on «Типовий план» hears the morning message until somebody marks the day; an absence calendar would cure it and is not designed.
- **Unseated after being told:** nothing is sent. The key keeps the table, so a re-seat at the same table says nothing, and a seat at another is «змінено».
- **Redis down** sends nothing that pass (a warning, as `idle_watch`): without the memory every minute would repeat the whole list. A database failure re-raises to `job_guard` (invariant 22).

**Who seated whom.** A card's assignment is JSONB, not a row, so `assigned_by_id` is a key on it: `{"<person id>": <saver id>}`. `day_plan.stamp_authors` writes it in `canvas_service.save_document` from the document the save replaces: the board autosaves whole whoever is arranging, so the saver is the author only of a person new at that table, a person who stays keeps their author, and a seat from before the key keeps saying nothing. A day's first save compares against «Типовий план». `_workplace_card` drops the key from what a client sends, so it cannot be forged.

## «Сигнали» — quality told at the moment («АВ-1», 06.11.2026)

`services/quality_alerts.py`. Not a cron: every path that commits a `tested_defect` row (`record_test_result` on a fail, `_floor_defect`, `mark_defect`) hands its id to `schedule_defect_check`, and every refused scan `scan_refusals.keep` writes (route `scan`, never `rate`) hands its table to `schedule_streak_check`. Both run detached (`send_detached`) in a session of their own and never raise into the request.

- **The person.** The maker is the one the pay charges (`core.defects.producer_stage` → `core.credit.charged_scan`); a defect at «ВТК» names nobody. Over the last `defect_alert_window_days` Kyiv days: defects = `production_reads.defects_made_by`, work = the maker's own assembly / welding / soldering rows at a table, total = work + defects, share = `core.output.defect_rate`. Told when the share ≥ `defect_alert_percent` and total ≥ `QUALITY_ALERT_MIN_PACKS` (20). A hidden or archived maker is told about to nobody.
- **The article.** The same moment over the pack's card: defects = the window's `tested_defect` rows on its packs, work = its distinct packs with a production row at a table. Told to MANAGE_PRODUCTION holders only, with the two commonest causes.
- **The streak.** Refusals at the table since the later of its last accepted scan and the start of the day; at `refusal_streak` the holder's foremen hear «Стіл «…»: N відмови поспіль (…). Остання: «…». Підійдіть.»
- **Once.** Redis `SET NX`: `quality_alert:person:{id}:{day}` and `quality_alert:article:{id}:{day}` for a day, `refusal_streak:{table}:{since}` for an hour. Redis down sends nothing (a warning), as `idle_watch`.
- **Who hears** (`foremen_of`): MANAGE_PRODUCTION holders about everybody, SUBMIT_REPORTS holders about the people they reach (`foreman_service.reaches`), never anybody about themselves; a free table goes to MANAGE_PRODUCTION. Through `filter_chats` with the kinds `quality_person`, `quality_article`, `refusal_streak`, and the «Відкрити панель» button (`telegram_service.with_panel_button`).
- **Kept.** Every signal is a `quality_alerts` row with the text as sent and how many chats got it, 0 included. «Якість» lists the period's rows («Надіслані сигнали») beside the three thresholds («Пороги сигналів», `GET/PUT /api/v1/director/quality/alerts`); the tab's «% браку» is coloured by the stored percent.
- **Stealth.** The list is the reports' half of `core/stealth.py`, as the scan refusals are: VIEW_ALL_LOGS is granted by post («Ч»), so a reader below «Керівник зміни» reads a hidden card as «приховано» in the name and inside the kept sentence — a maker hidden after his signal included — and the row never carries the worker's id. The streak's last sentence is the station's and can name a person; it is scrubbed for every hidden card before it is sent and kept.

## «Підсумок» — the director's digest («АВ-3», 06.11.2026)

`services/day_digest.py`. One Telegram message, a glance rather than a report: «Підсумок дня» at 18:00 Monday to Saturday (twenty minutes after the 17:40 export, which may still be running), «Підсумок тижня» on Monday at 08:00 about Monday to Saturday before it. Both `misfire_grace_time=600`, both re-raise to `job_guard`.

- **The lines**, each from the reader the panel uses, nothing estimated: «Виготовлено: N пакетів — зібрано, зварено, запаяно, перевірено» (`production_charts._output_by_day`, scans at a table; N the distinct packs those scans touched); «Норма: медіана X % по M людях, нижче 80 %: k, без норми: w» (`norms_service.day_norms` → `day_percent` per person, the median taken here, over person-days for the week); «Брак: d (s %)» (the period's `tested_defect` rows, a desk decision included, over the work scans and themselves, `core.output.defect_rate`); «Відмови сканів» (`scan_refusals.total_between`, from the rows); «Явка: p з e» (`director_live.get_live_attendance_board`, submitted statements, `merged.is_present`); «Простої: i сигналів, сигнали якості: q» (the idle watch's day tally `idle_notice:count:{day}`, kept 8 days so the Monday read reaches last Monday, and the period's `quality_alerts` rows); «Склад: m матеріалів на ≤ 3 дні: names» (`stock_prediction.stock_alerts`, the 08:45 forecast's own list; five names, then «і ще n»). No plan quantity exists, so output is never set against a plan. An empty figure is a sentence («сканів виробітку не було», «зданих відомостей немає», «лічильник недоступний»), never zeros pretending to be a day.
- **Who hears.** The Friday defect report's pair of rights, ACCESS_CONTROL_PANEL and VIEW_ALL_LOGS (today the director, the programmer, «Керівник зміни»), through the mutable kind `day_digest` and the «Відкрити панель» button. Totals only: it names nobody, so stealth has nothing to mask (named series leave the hidden out; totals keep them).
- **Once.** Redis `SET NX digest:{period}:{first day}` for a day: a restart inside the grace sends nothing twice. Redis down sends anyway, with a warning — a rare duplicate is cheaper than an evening with no picture.

## The door's time beside the mark («ХК-6», 18.10.2026)

The terminal's net time (`presence_days.net_minutes`: first pass to last, less the deducted breaks in force that day) is shown beside the foreman's settled mark and **never written into it** (decision D6). No shift, timesheet, export or payment reads `presence_days`: the merge rule in `core/timesheet.py` is still the only thing that decides a paid day. The mark beside the door is read through `consolidate_attendance` with the director's merge rule, from closed and exported shifts only, so a draft never shows as «відм.».

«Прохідна» → «Завантажити Excel» (`GET /api/v1/hik/events/export.xlsx`, `VIEW_ALL_LOGS` and rank ≥ 5, at most 92 days, built in `asyncio.to_thread`) writes one row per person per day that has a pass or a settled mark, eleven columns: «Дата», «День», «ПІБ», «Посада», «Прийшов», «Пішов», «На заводі», «Перерви», «Чисто», «Відмічено» (absence reasons by their labels), «Подій». «Пішов» is the clock only for a closed day and «—» while the person is inside or never left, as the tab says it. The file is «Прохідна_{від}_{до}.xlsx» through `content_disposition()`. `tests/test_presence.py`.

## Nothing business is deleted («Ш-1», 16.10.2026)

The owner's rule from the plant, 16.10.2026: «журнал на сайті повний, абсолютно повний; нічого не видаляється; вся інформація за весь час». Shifts with their attendance and output, the dossier journal with `attendance_history`, and every line of the action journal are kept for all time. Three nightly purges left the code that day:

- 03:00 `cleanup_old_shifts` — deleted every **exported** shift older than `retention_settings.shift_days` (seeded 60) with its `work_logs` and `attendances`. It existed since 22.07.2026 (3 days by date, then 60 by date from 28.07, exported only from 08.08, a setting from 12.09); the plant's exported days before 18.08.2026 were gone by 16.10.
- 03:30 on the 1st `journal_retention.purge_cosmetic_entries` — deleted `admin_action_logs` rows with `keep_forever = false` («Профіль», «Паролі», «Фото») older than `cosmetic_journal_days` (30).
- 03:35 `worker_journal.purge_worker_journal` — deleted `worker_journal` and `attendance_history` rows older than `worker_journal_days` (60).

**What the 03:00 slot does now.** `services/unexported_shifts.remind_unexported_shifts` keeps the half of the old job that was never a deletion: shifts older than `UNEXPORTED_REMINDER_DAYS` (60, a constant inherited from the old window, not a setting) whose `status != 'exported'` are Telegrammed to every bundle at or above `SUPERVISOR_RANK` (kind `stale_shifts`). For a shift still in `draft` there is no Excel report on Drive — the 17:40 export takes `status == 'closed'` only, and so does the catch-up — so an old unexported day is a payroll day nobody reconciled. A shift reopened for a correction is `closed`, lands in the same reminder, and the message names it separately: re-exporting the day is what is missing there, not closing it. Nothing is deleted, exported or not. `tests/test_shift_retention.py`, `tests/test_scheduler_jobs.py`.

**«Ш-5» (the owner, the same day ≈ 12:25) made them a choice again.** «Система» → «Зберігання даних» has a window per kind — exported shifts with their attendance and output, the attendance edit history, the worker journal, the cosmetic journal lines, sessions, absent devices — and «Назавжди» is a value for each; the four business kinds start at «назавжди», so nothing business is deleted until somebody at rank 5 or above chooses a window, and each choice is journaled. One job applies them all at 03:10, `retention_job.apply_retention_windows`, by the same predicates the purges above used (exported shifts only, by date); a business deletion writes one line under «Система». The table, the defaults and the migration are in `docs/database.md`, «How long the plant remembers». `tests/test_retention_windows.py`, `tests/test_scheduler_jobs.py`.

## Stealth expiry (03:05)

`services/stealth_expiry.expire_stealth` is the only writer of `workers.stealth_until`. It clears the stealth flags — and the reason, author and deadline with them — for everyone whose deadline is behind us (`stealth_until < today_kyiv()`, so the deadline day itself is still a hidden day), logs each one to `AdminActionLog` under «Система», and Telegrams the list to director/super_admin. Nothing else reads the deadline: keeping it out of the six visibility filters is the whole reason it is a column. Five minutes after the unexported-shift reminder so their log lines do not interleave. `tests/test_stealth_metadata.py`.

## «Дата виходу»: a hire waits in the archive (00:05)

Owner's choice of variant, 27.08.2026. Before it, somebody entered for a future
first day was an ordinary un-archived row that `starts_on` hid from the
foremen's lists — and sat in «Штат», in the HR calendar and in every export as
a blank row three weeks early. Now registration with a `starts_on` in the
future **archives the person**, and `services/employment_dates.unarchive_started`
takes them back out on the morning the date names: it clears `archived_at`,
`archived_by_id` and `starts_on` together, writes an «Архів» line per person,
and Telegrams the list to whoever holds `REGISTER_WORKERS` — because that is
who has to finish the card.

- **`starts_on <= today`, not `== today`.** A day the server was off is a day
  nobody was let out, and the whole backlog comes out at once. `archived_at IS
  NOT NULL` is in the same WHERE so that somebody HR un-archived by hand is not
  announced a second time.
- **`starts_on` is cleared with the archive stamp.** It described a day in the
  future, and that day is today; leaving it set would put «вийде 27.08» on the
  card of somebody standing in the shop.
- **Telling a future hire from a leaver is the whole cost of the variant**, and
  it is two named predicates rather than a repeated boolean:
  `not_yet_started()` and `on_the_books()` in `services/employment_dates.py`.
  The leaderboard includes them (they are staff), the archive list excludes
  them (they have not left), «До заповнення» includes them (their card is the
  one most likely to be half-empty). A plain `archived_at IS NULL` anywhere
  else is now a bug waiting to be found.
- **`had_left_before(worker, work_date)` is the third of them**, and it is the
  one the day's paperwork asks. See «An archived person leaves the lists, not
  the payroll» below.
- The `hasStarted` date filters on the foremen's screens stay as they were.
  They compare against the **date on screen**, not against today, which is what
  keeps an old day honest — and they are the belt to this job's braces.

## «Працює з» stamping (00:10)

`services/employment_dates.stamp_employed_since` repeats nightly the rule
`a3d7f1c9e582` backfilled once: the earliest shift somebody was marked present
on, for rows where the column is still empty. One correlated UPDATE, five
minutes after the release above so their log lines do not interleave.

Doing it here rather than in the four code paths that write an attendance mark
is deliberate: one rule, one statement, no chance of the paths drifting apart.
Whoever already has a date is left alone — a rehire, or a month worked before
the plant had this system, is something a person typed and this job does not
know better. Both jobs re-raise (invariant 22): a hire who quietly failed to
come out of the archive is a person nobody can mark present, on their first day
at work. `tests/test_employment_columns.py`.

## End of trial periods (00:15)

`services/trainee_promotions.open_promotions` counts the qualifying days and
opens one row in `trainee_promotions` per person whose trial has ended — the
owner's rule of 27.08.2026: **N different days with at least an hour on
each**, and on the next day the person is not a trainee any more. N was a
constant five until batch «Э» (17.10.2026); it is now the post's own
`specializations.trainee_days` (1…60, default 5, edited in «Довідник посад» on
trainee posts only), or the extension's days when the last answer was
«Продовжити стажування».

### The trainee stage (batch «Э», 17.10.2026)

**One count, four readers.** `services/trainee_stage.py` builds the stage once
and everybody reads it: the night (`finished_stages_query`, which
`open_promotions` wraps), the person's card in «Люди» (the roster's `trial`
object, `progress_of`), the new «Люди → Стажування» list (the same object) and
the tablet's attendance roster («3 з 5» beside the post, `trial_days` /
`trial_required` on `WorkerResponse`). A second copy of the rule on a screen
would one day print «день 5 з 5» about somebody the night has not finished.
Nothing is stored: changing a post's days moves everybody on it from the next
read on.

**Where a stage runs.** It starts after the latest CLOSED row's `ended_on` (or
at the beginning of time; after an extension, on its answer day) and, while a question is open, ends at that row's
`ended_on` — days worked while nobody answers are not days of it. Its length
is the latest closed row's `extended_days` when that row is `extended` and the
person has not started a new internship since; otherwise the post's
`trainee_days`. A day counts by the old rules (`core/trainee_policy.qualifying_mark`,
DISTINCT shift dates); weekends count only when somebody marked them — there
is no weekday logic anywhere.

**The three answers.** «Підтвердити посаду» and «Не пройшов стажування» are
unchanged. «Продовжити стажування» (`outcome = 'extended'`, days 1…30 on the
form — default the post's own — and a required reason ≤ 120) closes the
question, leaves the post, rate and internship dates alone, and the question
comes back by itself after the days: the next stage starts on the ANSWER day
(the later of the closed row's `ended_on` and the answer's Kyiv date − 1, as
the exclusive start), so «продовжити на N днів» is N marked days from the
answer — a day marked while the question waited does not count toward it, and
today, if marked, is day 1 (the review of 18.10.2026). The tablet offers it at rank ≥ 4 (`may_extend_on_tablet`;
a rank-3 foreman gets 403 «Відмова: продовжити стажування на планшеті може
груп лідер або керівник зміни…», `EXTENSION_TABLET_REFUSAL`), the office
behind `register_workers`. Journal
(`AdminActionLog`, «Посади», and the worker's own journal, `post`):
«Стажування {ПІБ} продовжено на N днів: {причина}»; Telegram to the night's
audience: «Стажування {ПІБ} продовжено на N днів ({хто}): {причина}».

**«Завершити стажування зараз»** (office only, `POST
/api/v1/admin/trainees/{worker_id}/end-stage`, `register_workers` plus
`assert_can_manage`) writes the open row the night would have written, with
`ended_on` = today and the marked days so far — zero allowed, printed
«жодного відміченого дня» — and the reason in the journal: «Стажування {ПІБ}
завершено достроково ({хто}): {причина}». It is refused (409) while a question
is already open. `tests/test_trainee_progress.py`, `TestDaysPerPost` and
`TestTheThirdAnswer` in `tests/test_trainee_promotions.py`.

Night work, and it has to be. The rule is «on the sixth day», so the question
must already be on the tablet when the first foreman unlocks one; asking
mid-shift would put a blocking modal in front of somebody halfway through
marking a roster. 00:15 is the third of the three midnight passes over
`workers`, after the archive release and the «Працює з» stamp, so their log
lines do not interleave.

Every row the job opens STAYS open. Until 03.09.2026 a trial whose dictionary
entry named exactly one next post was applied by the job itself, under
«Система» in the journal; the owner ended that («день 6 всегда спрашивает») —
a machine notices that five days have passed, a person says what somebody now
is. The dictionary (`specializations.trainee_next_posts`, see
`docs/database.md`) only narrows the offered list. One Telegram message per
night names everyone waiting.

The question then belongs to the plant rather than to a brigade: `GET
/api/v1/foreman/trainee-promotions` returns every open row to every holder of
`submit_reports`, and the first foreman to answer closes it for all of them.
Since the same date the office has a second door to the same list —
`GET/POST /api/v1/admin/trainee-promotions…` behind `register_workers` — and
a dossier post change that moves the person off the trainee post resolves the
open question itself (`note_post_change`, the force-complete), stamping the
internship dates either way.
Both routes sit behind `submit_reports`, and the post a trial may end in is
filtered through `core/trainee_policy.promotion_refusal` on the way out AND on
the way back in — never a retired post, never another trial post, never one
whose dictionary entry hands out rank. Re-raises after logging (invariant 22).
`tests/test_trainee_promotions.py`.

## Permission-bundle refresh (every 60 s)

`services/role_service.reload_role_registry` reloads the in-process role snapshot. It is a **safety net, not the path**: the API refreshes its own registry after every edit, so this exists to catch a row changed straight in the database and to bound how long a just-restarted process can run on the shipped fallback map. Same interval as `ROLE_CACHE_TTL_SECONDS`, which is what `auth_bot.py` — a separate process that sees none of those writes — uses to catch up. Why the fallback exists at all: `docs/auth.md`.

## «Власні години править керівник» (M2-21a, F7)

Somebody excluded from self-marking (`self_mark_is_offered` says no: HR, by the
bundle or by the post) used to stop at the self-mark and nowhere else: she could
rewrite and lock her own day through the dossier's override, reset it, settle it
to herself at a typed rate, void the receipt, and set her own personal rate.
`self_attendance.refuse_own_hours` answers 403 «Власні години править керівник»
when the subject is the actor, in `override_day_attendance`, `override_attendance`,
`reset_worker_attendance`, `pay_days`, `void_payout`, `set_personal` and its
sibling `withdraw_personal`. Anybody else's card is untouched, and a director still
corrects his own day: he marks himself.

The controls are not drawn. `useWorkerDossier.ownHoursLocked` (`marks_own_hours` on
one's own card) hides the override and the reset. `GET /director/payments/worker/{id}`
carries `worker.own_hours_locked`, so `WorkerPaymentsPanel` reads the same answer on
each of the three screens that open it and says «Власні години та оплату править
керівник.» instead of the buttons.

## Known rough spot

The paper copy of the evening workbook (`_send_print_copy`, a plain-http push to `PRINT_AGENT_URL`) was removed on 14.11.2026 («M2-33»): nobody printed it. `192.168.0.109` remains the fallback `FRONTEND_URL` default in `auth_bot.py` / `telegram_service.py`. (CORS origins now come from `CORS_ORIGINS`; the frontend is same-origin since the HTTPS switch — `docs/https-runbook.md`.)

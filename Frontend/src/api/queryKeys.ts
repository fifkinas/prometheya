/**
 * Every React Query cache key, in one place.
 *
 * Keys used to be written as literal arrays wherever they were needed — both
 * where a query was defined and, separately, in each `invalidateQueries` call
 * that had to refresh it. `['foreman', 'workers']` appeared in three files and
 * `['foreman', 'shift', 'current']` in two, so renaming one meant finding all
 * of them; miss one and the screen silently stops refreshing after a save,
 * which is invisible in review and obvious only to the foreman staring at a
 * stale list.
 *
 * The literals live here, and `as const` keeps them exact so TypeScript still
 * distinguishes one key from another.
 */

export const authKeys = {
    session: (sessionId: string) => ['auth', 'session', sessionId] as const,
    /** «Вашу роль змінено», waiting to be shown once. Read by RoleChangeNotice. */
    roleNotice: () => ['auth', 'role-notice'] as const,
    /**
     * `/foreman/check-session` as the two app-wide overlays read it: who is
     * signed in, and whether their password is still the director's temporary
     * one.
     *
     * The same answer `foremanKeys.session()` holds, under a key of its own,
     * because the two readers want opposite things from the cache. The panels
     * tuned theirs to `gcTime: 0` so a kiosk cannot cache its way into looking
     * signed in; these overlays are mounted for the whole life of the
     * application, and an observer that never unmounts is an observer whose
     * `gcTime` never fires. Sharing the key would have quietly retired that
     * setting for every panel in the product.
     */
    managementSession: () => ['auth', 'management-session'] as const,
    /**
     * «Моя явка сьогодні» (GET /auth/profile/attendance).
     *
     * No worker id and no date, for the same reason `myDevices` carries no id:
     * the route answers from the cookie about today, and a key that named a
     * person would invite a screen to ask for somebody else's day.
     */
    myAttendance: () => ['auth', 'my-attendance'] as const,
    /** «Мій профіль»: the caller's own card (GET /auth/profile). */
    myProfile: () => ['auth', 'my-profile'] as const,
    /**
     * The devices this account is signed in on (GET /auth/sessions).
     *
     * No worker id in the key, and there must never be one: the route answers
     * from the cookie and knows nothing about ids. Keying by the person would
     * invite a screen to ask for somebody else's devices and get its own back
     * under their name.
     */
    myDevices: () => ['auth', 'my-devices'] as const,
    /** The known phones («СК-30», GET /auth/devices). No id, like `myDevices`. */
    myPhones: () => ['auth', 'my-phones'] as const,
    /** A new phone's poll («СК-30»): one request, one wait. */
    newPhoneStatus: (requestId: string) => ['auth', 'new-phone-status', requestId] as const,
    /**
     * «Оплата» in the worker cabinet: the caller's own month (GET
     * /auth/profile/pay).
     *
     * Keyed by the month drawn and by nothing else — no worker id, for the
     * same reason as `myAttendance` and `myDevices`: the route answers from
     * the cookie, and a key naming a person would invite a screen to ask for
     * somebody else's money. Deliberately NOT a sibling of
     * `directorKeys.workerPayments` even though the server builds both from
     * one function: the two doors carry different rights, and the office's
     * cached answer — rates included — must never be served to a phone.
     */
    myPay: (month: string) => ['auth', 'my-pay', month] as const,
    /**
     * The table the caller is standing at (GET /auth/profile/table, «М-5»).
     *
     * No worker id and no table code: the route answers from the binding the
     * cookie's owner holds, and a key naming a table would invite the cabinet
     * to ask about somebody else's bench. The cabinet polls it, so releasing a
     * table from the wall drops the tab within half a minute.
     */
    myTable: () => ['auth', 'my-table'] as const,
    /**
     * «Мій бейдж» (GET /auth/my-badge, «Т-7»). A one-time code: every read mints a
     * new one, and the view that reads it holds the entry with `gcTime: 0`.
     */
    myBadge: () => ['auth', 'my-badge'] as const,
    /**
     * The same question asked from a station's own browser («Т-2a»). The route
     * still answers for the cookie's owner; the table and the person the
     * station draws are in the key only so a cabinet read for somebody who has
     * left this table is never shown to the next one. Under `myTable`, so
     * every invalidation of the cabinet's table reaches it too.
     */
    myTableAtStation: (code: string, seatedWorkerId: number | null) =>
        ['auth', 'my-table', code, seatedWorkerId] as const,
    /** Every table as this person may take it, and the hall plan (GET /auth/profile/tables, «П-10»). */
    myTables: () => ['auth', 'my-tables'] as const,
    /**
     * The caller's own scanned day (GET /auth/profile/production, «М-5»).
     *
     * Keyed by the day drawn, like `myPay` is keyed by its month: the server
     * computes each day, so two days are two answers and never one filtered
     * twice. Deliberately not a sibling of `productionKeys.workerScans` — that
     * one is management's door and carries the whole plant's rights with it.
     */
    myProduction: (day: string) => ['auth', 'my-production', day] as const,
    /**
     * The same day read on a station's shared screen («Т-2a»). The route still
     * answers for the cookie's owner; the person the station draws is in the key
     * only because no logout clears the cache between two people at one table,
     * so the last one's scans are never drawn for the next one, neither before
     * the refetch lands nor after it fails. Under `myProduction`, so every
     * invalidation of the day reaches it too.
     */
    myProductionAtStation: (day: string, seatedWorkerId: number) =>
        ['auth', 'my-production', day, seatedWorkerId] as const,
    /** «КЯ-15»: the caller's own days with scans in a range — «Мій день»'s ‹ and ›. */
    myScanDays: (from: string, to: string) => ['auth', 'my-scan-days', from, to] as const,
    /** The caller's own asks and the office's answers (GET /auth/profile/requests). */
    myRequests: () => ['auth', 'my-requests'] as const,
    /**
     * «Мої звернення» in «Мій профіль» («ЗК-2»): the same route as `myRequests`
     * with the readers beside the rows — another shape, so another key.
     */
    myAppeals: () => ['auth', 'my-appeals'] as const,
    /** Whether the caller has a table PIN, and since when (GET /auth/station-pin). */
    myStationPin: () => ['auth', 'my-station-pin'] as const,
    /**
     * What the caller has asked to be told about, and the switches they may
     * move (GET /auth/notification-prefs, «К-N17»).
     *
     * No worker id, like every key above it: the route answers from the cookie
     * and the catalogue it returns is cut to the rights of whoever asked, so a
     * key naming a person would invite a screen to draw somebody else's.
     */
    myNotificationPrefs: () => ['auth', 'my-notification-prefs'] as const,
    /**
     * Whose eyes this browser is looking through, if anybody's («К-N15»).
     *
     * Read off `/auth/check` by the banner in App.tsx. Its own key rather than
     * a slice of `session()`: that one is keyed by a scanned QR code and is
     * asked for by the login screens, while this is asked once per navigation
     * by an overlay that never unmounts.
     */
    viewingAs: () => ['auth', 'viewing-as'] as const,
    /**
     * The block «Вхід з дому» in «Мій профіль» (GET /auth/profile/home-login,
     * «СК-45»). No id, like every key here: the floor cookie is the identity.
     */
    myHomeLogin: () => ['auth', 'my-home-login'] as const,
};

export const foremanKeys = {
    all: ['foreman'] as const,
    session: () => ['foreman', 'session'] as const,
    workers: () => ['foreman', 'workers'] as const,
    currentShift: () => ['foreman', 'shift', 'current'] as const,
    readonlyShift: (shiftId: string | number) => ['foreman', 'shift', 'readonly', shiftId] as const,
    activeBatteries: () => ['foreman', 'batteries', 'active'] as const,
    /** The scrap reasons the director maintains, plus the stage list. */
    defectOptions: () => ['foreman', 'defect-options'] as const,
    /** Trial periods that have ended and nobody has answered for yet. */
    traineePromotions: () => ['foreman', 'trainee-promotions'] as const,
    /** «Нові телефони» on the panel («СК-30»): the holder's own people. */
    deviceRequests: () => ['foreman', 'device-requests'] as const,
    /** «Склад» on the phone («Ж-4b»): the picker, the warehouses, «Мої рухи». */
    warehouseMaterials: () => ['foreman', 'warehouse', 'materials'] as const,
    warehouses: () => ['foreman', 'warehouse', 'warehouses'] as const,
    myMoves: () => ['foreman', 'warehouse', 'my-moves'] as const,
    /**
     * «Явка»'s line under each name («Р-27» pass 2): output, forecast, table,
     * mark. Under `currentShift` on purpose: every attendance write that
     * refreshes the shift refreshes this with it.
     */
    shiftDay: () => ['foreman', 'shift', 'current', 'day'] as const,
};

export const staffKeys = {
    /** The full roster — shared by the mobile admin panel and both warehouse screens. */
    roster: () => ['staff', 'roster'] as const,
    /**
     * «ДЛ-1a»: the cards a name being typed already resembles
     * (GET /admin/workers/similar). Nested under `roster` on purpose: a card
     * added, restored or renamed refreshes the roster, and the warning has to
     * follow it — the person just added is the next similar card.
     */
    similar: (name: string, excludeId: number | null = null) =>
        ['staff', 'roster', 'similar', name, excludeId] as const,
    /**
     * «ДЛ-1c»: «Можливі дублі», the tombstones, a merge's preview and the
     * empty card's dry run. Under `roster` for the same reason as `similar`:
     * a card added, restored, archived or merged refreshes all of them.
     */
    duplicates: () => ['staff', 'roster', 'duplicates'] as const,
    removals: () => ['staff', 'roster', 'removals'] as const,
    mergePreview: (removedId: number, keptId: number) =>
        ['staff', 'roster', 'merge-preview', removedId, keptId] as const,
    emptyPreview: (workerId: number) => ['staff', 'roster', 'empty-preview', workerId] as const,
    /** «Ж-16b»: the people «Люди» hides from a holder of `edit_any_photo`,
     *  for the photograph alone. Under `roster` for the same reason. */
    photoOnly: () => ['staff', 'roster', 'photo-only'] as const,
    specializations: () => ['staff', 'specializations'] as const,
    /** The director's dictionary view, retired posts included. Nested under
     *  `specializations` so one prefix invalidation refreshes both. */
    specializationDictionary: () => ['staff', 'specializations', 'manage'] as const,
    /** The same list with its group names («Р-20») — an object, not an array,
     *  so it cannot share the entry above; nested under it so one prefix
     *  invalidation still refreshes every copy. */
    postDictionary: () => ['staff', 'specializations', 'manage', 'groups'] as const,
    /** «Запросити видалення» («Р-16») — under `specializations`, so the panel's
     *  one prefix invalidation refreshes the asks with the posts they name. */
    postRequests: () => ['staff', 'specializations', 'requests'] as const,
    /** The «набори прав» and the rights matrix built from them (GET /admin/roles). */
    systemRoles: () => ['staff', 'system-roles'] as const,
    /**
     * The same list with every post's own bundle in it («Л-2d», fix 2).
     *
     * A key of its own, nested under `systemRoles` so one prefix invalidation
     * still refreshes both: the two answers differ, and the dossier — which
     * names a bundle and places the viewer on the ladder — must not be handed
     * the panel's longer list just because that screen was opened first.
     */
    systemRolesWithPosts: () => ['staff', 'system-roles', 'with-posts'] as const,
    /**
     * The battery cards the print forms offer (GET /print/batteries).
     *
     * Deliberately not `directorKeys.batteries()`, though both read the same
     * rows: this one is served to anybody who may print, and sharing a key
     * would serve the director's cached catalogue — retired cards and all — to
     * a foreman's dropdown.
     */
    printableBatteries: () => ['staff', 'printable-batteries'] as const,
    /** The printer cards and the label-to-printer assignment (GET /admin/printers). */
    printers: () => ['staff', 'printers'] as const,
    /** «НЛ-3b»: per printer, the cards whose name may not fit (GET /admin/printers/name-fit). */
    printersNameFit: () => ['staff', 'printers-name-fit'] as const,
    /** «ДР-7»: how many labels a run by order offers first (GET /admin/label-run-default). */
    labelRunDefault: () => ['staff', 'label-run-default'] as const,
    /**
     * The station printers and their agents («М-6»).
     *
     * Nested under `printers`, so saving a card refreshes both: the two answers
     * describe the same machines from two sides, and a card that says
     * «на зв'язку» beside a list that says «відкликано» is the disagreement
     * this key placement exists to prevent.
     */
    stationPrinters: () => ['staff', 'printers', 'agents'] as const,
    /**
     * «Пристрої» («С-3»): every PC and what hangs on it. Nested under
     * `printers` for the same reason as the station printers above — an attach
     * made on either screen changes both.
     */
    devices: () => ['staff', 'printers', 'devices'] as const,
    /**
     * «ПГ-4»: the PC sticker's preview on one machine. Not under `devices`: the
     * page's 30-second poll and every device push would redraw the picture.
     */
    pcSticker: (agentId: number, printerCode: string) =>
        ['staff', 'pc-sticker', agentId, printerCode] as const,
    /** «Екрани планшетів» («Т-13a»): under `devices`, so a device push refetches it. */
    tabletScreens: () => ['staff', 'printers', 'devices', 'tablet-screens'] as const,
    /** «Сервісний PIN планшетів» (P-154 D5): the state line, refetched with `devices`. */
    tabletPin: () => ['staff', 'printers', 'devices', 'tablet-pin'] as const,
    /**
     * «Телефони людей» on «Пристрої» («СК-30»). Not under `devices`: a phone has
     * nothing to do with what hangs on a PC, and a device push must not refetch it.
     */
    phones: () => ['staff', 'phones'] as const,
    /**
     * «Дотики за 14 днів» («Т-6a»). Not under `devices`: every device push
     * refetches that page, and a fortnight's counts do not move with a scanner
     * being plugged in — the table refetches on its own, slowly.
     */
    deviceTouches: (days: number) => ['staff', 'device-touches', days] as const,
    /** «Не з заводу» («СК-33»). Not under `devices`, for the same reason as the touches. */
    loginsNotFromPlant: () => ['staff', 'logins-not-from-plant'] as const,
    /**
     * «Макети наклейок» («П-9»): one row per kind and roll. Nested under
     * `printers`: repointing a kind or changing a card's roll changes which
     * rolls the list shows, and saving a card refreshes it with them.
     */
    labelLayouts: () => ['staff', 'printers', 'label-layouts'] as const,
    /** One kind on one roll, as the editor opens it. */
    labelLayout: (kind: string, w: number, h: number) =>
        ['staff', 'printers', 'label-layouts', kind, w, h] as const,
    /** Whether the wall tablets have a password, and when it last moved. */
    kioskPassword: () => ['staff', 'kiosk-password'] as const,
    shiftSchedule: () => ['staff', 'shift-schedule'] as const,
    /** «Вхід з дому для працівників» («СК-45»): the plant's switch. */
    homeLoginSwitch: () => ['staff', 'home-login-switch'] as const,
    /**
     * «До заповнення»: the cards still short of something (GET
     * /admin/workers/incomplete).
     *
     * Its own key rather than a derivation of `roster()`, because the roster
     * payload cannot answer the question: telephone numbers are not in it, and
     * neither is whether somebody has a photograph beyond a version number.
     * Invalidated by every card save, which is why it is a sibling of the
     * roster rather than nested under it.
     */
    incompleteWorkers: () => ['staff', 'incomplete-workers'] as const,
    /**
     * «Стажування закінчено»: paper trainees who have worked the trial days
     * (GET /admin/workers/trainee-employment).
     *
     * A sibling of `incompleteWorkers` and not a variant of it: the two lists
     * answer different questions behind different rights, and one of them is
     * refused outright to a foreman. Invalidated by every card save for the
     * same reason — the row disappears when the employment is re-filed.
     */
    finishedTrainees: () => ['staff', 'finished-trainees'] as const,
    /**
     * Trial periods that have ended and nobody has answered for yet, as the
     * office reads them (GET /admin/trainee-promotions).
     *
     * The tablets read the same rows under `foremanKeys.traineePromotions()`,
     * and the two keys are deliberately separate: the doors sit behind
     * different rights, so one cache must not serve the other — a foreman's
     * cached list arriving on an HR screen (or the reverse) would be a list
     * fetched under an authority its reader does not hold. What keeps the two
     * showing the same thing is the server, which answers both from one
     * service.
     */
    traineePromotions: () => ['staff', 'trainee-promotions'] as const,
    /**
     * One person's phone and mail (GET /admin/worker/:id/contacts).
     *
     * Per worker, because that is how the server hands them out: the roster is
     * refetched every two minutes on every management screen, and personal
     * contacts have no business sitting in a browser that never draws them.
     */
    workerContacts: (workerId: number) => ['staff', 'worker-contacts', workerId] as const,
    /**
     * One person's rights: the post's base, the personal deviations and the
     * effective set (GET /admin/worker/:id/permissions). Per worker for the
     * same reason the contacts are — nothing else needs the full matrix.
     */
    workerRights: (workerId: number) => ['staff', 'worker-rights', workerId] as const,
    /** One person's table PIN state (GET /admin/worker/:id/station-pin), per worker like the rights. */
    workerStationPin: (workerId: number) => ['staff', 'worker-station-pin', workerId] as const,
    workerBadge: (workerId: number) => ['staff', 'worker-badge', workerId] as const,
    /** Whom «Бейджі на A4…» may pick («Т-8»). Names and posts only — the codes
     *  a sheet issues are never cached under any key. */
    badgeSheetPeople: () => ['staff', 'badge-sheet-people'] as const,
    /** «Права посади»: one post's own bundle (GET /admin/specializations/:id/permissions). */
    postRights: (specId: number) => ['staff', 'post-rights', specId] as const,
    /**
     * One person's «Журнал» tab: their own journal lines merged with their
     * attendance-change history (GET /admin/worker/:id/journal).
     *
     * Per worker, like the contacts and the rights above, and no longer a
     * slice of `directorKeys.actionLogs()`: the tab used to filter the
     * plant-wide log by surname in the browser, which meant every dossier
     * held five hundred rows about everybody to draw thirty about one person.
     */
    workerJournal: (workerId: number, day: string | null = null) =>
        ['staff', 'worker-journal', workerId, day ?? 'all'] as const,
    /**
     * «Люди › Журнал» («Ж-14»): the acts with people over one period, one kind
     * and one actor's name (GET /admin/people-journal). Pages hang off the key
     * as an infinite query, so a changed filter starts at the first page.
     */
    peopleJournal: (from: string, to: string, kind: string | null, actor: string) =>
        ['staff', 'people-journal', from, to, kind ?? 'all', actor] as const,
};

export const directorKeys = {
    /**
     * CPU, memory and disk for the «Система» card («К-N13»). Outside the
     * `dashboard` prefix on purpose: a dashboard invalidation after a save has
     * no reason to re-read the server's load, which polls on its own every 10 s.
     */
    hostLoad: () => ['director', 'host-load'] as const,
    /**
     * The programmer's «Резервна копія» card («И-1»). Outside `dashboard`
     * for the same reason as `hostLoad`: it polls on its own while a copy is
     * being made, and no save elsewhere changes it.
     */
    backup: () => ['director', 'backup'] as const,
    /**
     * Everything on the director's screens, for prefix invalidation.
     *
     * The dashboard key used to be `['director_dashboard', date]` — a separate
     * namespace — so `invalidateQueries({ queryKey: ['director'] })` after
     * registering a worker matched the battery list and the audit log but not
     * the dashboard, which is the one screen that had to change. It now sits
     * under the same prefix as the rest.
     */
    all: ['director'] as const,
    /**
     * `showDrafts` is part of the key, not just of the request: the two views
     * are different data, and «Показати чернетки» has to produce a refetch
     * rather than re-serve the cached submitted-only board.
     */
    dashboard: (attDate: string, showDrafts: boolean) =>
        ['director', 'dashboard', attDate, showDrafts] as const,
    /**
     * The dashboard of a reader with nobody to ask for («Ж-12»): the panel
     * outside its door mounts `useDirectorData` with no session, and that
     * query function answers null. One key never carries two functions:
     * TanStack Query refetches a key with the options of whichever observer
     * rendered last, so on `dashboard` the panel's null replaced the HR
     * officer's «Список» at every push and every save (18.12.2026).
     */
    dashboardIdle: () => ['director', 'dashboard-idle'] as const,
    /**
     * «Журнал»: the newest 500 lines, or those of a period («Ж-7»). No
     * arguments is the no-period answer the overview's «Останні зміни» shares
     * with the tab; every period is its own cache entry, an open end an empty
     * string.
     */
    actionLogs: (from = '', to = '') => ['director', 'action-logs', from, to] as const,
    /** What the last payroll workbooks were priced with (H-2). */
    salaryRuns: () => ['director', 'salary-runs'] as const,
    /** «Щ»: the rates list and the personal rates in force. */
    payRates: () => ['director', 'pay-rates'] as const,
    /** «Щ»: one person's «Ставка» block — now, the post's, the history. */
    workerPayRate: (workerId: number) => ['director', 'pay-rates', 'worker', workerId] as const,
    /** The four preconditions for a spoken announcement, probed on the server. */
    audioStatus: () => ['director', 'audio-status'] as const,
    batteries: () => ['director', 'batteries'] as const,
    /**
     * One card's bill of material, bonuses, old names and usage counts.
     *
     * Nested UNDER `batteries()` on purpose: renaming a card, replacing its
     * components or deleting it all change the catalogue row and this answer at
     * once, and a screen that invalidated the list alone would go on quoting a
     * usage count from before the write it just made. One prefix moves both.
     */
    batteryDetails: (batteryId: number) => ['director', 'batteries', batteryId, 'details'] as const,
    /** «КЯ-18»: a card's dated norms; under `batteries()` so a save refreshes it. */
    batteryNorms: (batteryId: number) => ['director', 'batteries', batteryId, 'norms'] as const,
    /**
     * How a name prints («Ж-1e»). Keyed by the name alone and outside
     * `batteries()`: the answer depends on the roll each label kind goes to,
     * not on the catalogue, so a card save has no reason to refetch it.
     */
    batteryTitleFit: (
        name: string,
        titleBreak: number | null = null,
        font: string | null = null,
        // «НЛ-3b»: a saved card's characteristic rows bound the spec sticker's
        // name, so the card is part of the answer; null for a name alone.
        batteryId: number | null = null,
    ) => ['director', 'battery-title-fit', name, titleBreak, font, batteryId] as const,
    /** The units a battery's weight may be given in. */
    weightUnits: () => ['director', 'weight-units'] as const,
    /**
     * The cell directory — read by «Довідник елементів» and by the article
     * builder's picker.
     *
     * Deliberately NOT keyed by `include_retired`, which means both readers
     * fetch the whole directory and filter in the browser. The builder has to
     * be able to show a retired cell a card already names — the same guard the
     * weight-unit selector carries — so it needs those rows anyway, and two
     * keys over one table would be two lists to keep in step after every edit.
     */
    cells: () => ['director', 'cells'] as const,
    /** «Ж-8»: the battery colour groups, each with its cards' live shades. */
    batteryColors: () => ['director', 'battery-colors'] as const,
    /** Whose cells the plant buys, for the cell form's dropdown. */
    cellManufacturers: () => ['director', 'cell-manufacturers'] as const,
    /** What kind of part a warehouse material is, for the components picker. */
    materialKinds: () => ['director', 'material-kinds'] as const,
    materials: () => ['director', 'materials'] as const,
    /** «Списання за скануванням» and the days it wrote off («У-7»). */
    warehouseSettings: () => ['director', 'warehouse-settings'] as const,
    scanWriteOffs: () => ['director', 'scan-write-offs'] as const,
    /**
     * Everything under «Склад» that a stock movement can change («Ж-4a») — the
     * warehouses, the people a movement may name and every page of «Рухи».
     * One prefix, so a write and the «warehouse» socket signal refresh them
     * with one invalidation instead of a list to keep in step.
     */
    warehouse: () => ['director', 'warehouse'] as const,
    /** Every warehouse, switched-off ones too — the columns of «Залишки». */
    warehouses: () => ['director', 'warehouse', 'list'] as const,
    /** Who an issue or a return may name, and who may keep a warehouse. */
    warehousePeople: () => ['director', 'warehouse', 'people'] as const,
    /** «Рухи»: the filters are part of the key because the server applies them. */
    warehouseTransactions: (filters: {
        warehouseId: number | null;
        materialId: number | null;
        txType: string | null;
        dateFrom: string;
        dateTo: string;
    }) => ['director', 'warehouse', 'transactions', filters] as const,
    /**
     * The dossier's «Історія змін явки» for one worker: the last 24 hours,
     * or a chosen day's changes («Р-27m»).
     */
    attendanceHistory: (workerId: number, day: string | null = null) =>
        ['director', 'attendance-history', workerId, day ?? 'recent'] as const,
    /** Which files a day has already produced, and whether it is frozen. */
    dayExports: (workDate: string) => ['director', 'day-exports', workDate] as const,
    /** Which weekdays the reports go to Google Drive on, and today's skip. */
    exportSettings: () => ['director', 'export-settings'] as const,
    /** How long the plant keeps each kind of record, per kind («Ш-5»). */
    retentionWindows: () => ['director', 'retention-windows'] as const,
    /** What a window not yet saved would reach now — the confirm's number. */
    retentionPreview: (kind: string, days: number) =>
        ['director', 'retention-windows', 'preview', kind, days] as const,
    /** How a day two foremen marked differently is settled («Р-22»). */
    mergeSettings: () => ['director', 'merge-settings'] as const,
    /** The «Hik-Connect» card in «Система» («ХК-3»). */
    hikState: () => ['director', 'hik', 'state'] as const,
    /** The portal's departments and levels, read by «Оновити з Hik». */
    hikCatalog: () => ['director', 'hik', 'catalog'] as const,
    /** «Що буде зроблено» — the dry run. */
    hikPreview: () => ['director', 'hik', 'preview'] as const,
    /** «Хто скільки зробив» for one day — the same figures the export will carry. */
    workerOutput: (workDate: string) => ['director', 'worker-output', workDate] as const,
    /** Scrap over a period: the «Якість» tab. */
    quality: (startDate: string, endDate: string) =>
        ['director', 'quality', startDate, endDate] as const,
    /** The director's scrap-reason dictionary, retired entries included. */
    defectReasons: () => ['director', 'quality', 'reasons'] as const,
    /**
     * «Сигнали якості» over a period: the thresholds and the signals sent
     * («АВ-1»). Every period's answer carries the thresholds, so a save
     * invalidates the whole prefix (`qualityAlertsAll`), not one period.
     */
    qualityAlerts: (startDate: string, endDate: string) =>
        ['director', 'quality-alerts', startDate, endDate] as const,
    qualityAlertsAll: () => ['director', 'quality-alerts'] as const,
    /** Everyone parted with, and the payroll number each still holds. */
    archivedWorkers: () => ['director', 'archived-workers'] as const,
    /** One of them, opened: the contacts and dates the list does not carry. */
    archivedCard: (workerId: number) => ['director', 'archived-workers', workerId] as const,
    /**
     * Everyone whose trial period ended badly — a list of its own («К-N16b»).
     *
     * Not a filter over `archivedWorkers` and not under its key: the owner,
     * 12.09.2026, «не должны в архив попадать», and asked for
     * «отдельная колонка, отдельный фильтр, в отдельном всём». The server
     * answers the two questions with two routes, so a restore from either list
     * invalidates exactly one of them.
     */
    failedTrainees: () => ['director', 'failed-trainees'] as const,
    /**
     * Both payment screens at once.
     *
     * Settling days changes the person's tab AND the month grid they were
     * clicked out of, and a payout reaches back past the month on screen — so
     * the invalidation after paying is the whole branch, never one month of it.
     */
    allPayments: ['director', 'payments'] as const,
    /**
     * The payments grid for one month: people down the side, days across.
     *
     * The month is in the key because switching months is a different answer
     * and not a filter over one — the grid is built server-side.
     */
    payments: (month: string) => ['director', 'payments', month] as const,
    /**
     * The same grid over a stretch that is not a calendar month («Р-21»).
     * Under the payments prefix, so paying a day invalidates it too.
     */
    paymentsPeriod: (start: string, end: string) =>
        ['director', 'payments', 'period', start, end] as const,
    /**
     * One person's «Оплати» tab.
     *
     * Keyed by the month it draws AND the person, because the debt travelling
     * in the same payload is not month-bounded: two months of the same person
     * are two different answers, and neither may serve the other.
     */
    workerPayments: (workerId: number, month: string) =>
        ['director', 'payments', 'worker', workerId, month] as const,
    /**
     * The office worklist of what the shop floor has asked for (GET
     * /director/worker-requests).
     *
     * Under the payments prefix because it is answered on that screen and by
     * the same right, so settling somebody refreshes their asks in the same
     * sweep as the grid.
     */
    workerRequests: () => ['director', 'payments', 'worker-requests'] as const,
    /**
     * «Оплати → Премії» («ПР-2»): the list, a person's page and the settings,
     * for one invalidation after a payout, a void or a save — a payout moves
     * the person's period AND the list row they were opened from.
     */
    allPremiums: ['director', 'payments', 'premium'] as const,
    /** Everybody's open period up to `end` (the «по» of the list, yesterday by default). */
    premiumPeople: (end: string) => ['director', 'payments', 'premium', 'people', end] as const,
    /** One person's page: the period up to `end` day by day, and their receipts. */
    premiumPerson: (workerId: number, end: string) =>
        ['director', 'payments', 'premium', 'worker', workerId, end] as const,
};

export const audioKeys = {
    /** Everything on the «Звук» tab, for prefix invalidation after a save. */
    all: ['audio'] as const,
    /**
     * MPD's state and the station list in one answer.
     *
     * Polled while the tab is open, unlike everything else here: the radio is
     * a device somebody else can also change — the watchdog on the server
     * restarts the stream every minute — so a screen that only refreshed on a
     * click would show a station that stopped playing ten minutes ago.
     */
    radioStatus: () => ['audio', 'radio-status'] as const,
    slots: () => ['audio', 'slots'] as const,
    /** «Журнал відтворень»: every announcement that was sent to the speakers. */
    plays: () => ['audio', 'plays'] as const,
    /** The ElevenLabs voice list, which costs an outbound call to read. */
    voices: () => ['audio', 'voices'] as const,
    settings: () => ['audio', 'settings'] as const,
    /**
     * How much of the ElevenLabs character allowance is used («К-N14»). An
     * outbound call behind a five-minute server cache, so it is read on a
     * visit, not polled.
     */
    quota: () => ['audio', 'quota'] as const,
};

/** «Огляд»'s two count reads, behind `view_all_logs` since «M2-31». */
export const overviewKeys = {
    /** Today's scrap share — the defect card (GET /director/quality-today). */
    qualityToday: () => ['overview', 'quality_today'] as const,
    /** Today's scanned counts, no names (GET /director/production-today). */
    productionToday: () => ['overview', 'production_today'] as const,
};

/**
 * QR production accounting (batch «З»): stations, tables, the foreman's floor.
 *
 * Everything under one `production` prefix, because a WebSocket
 * `topic_update` on the `production` topic can move any of it — a scan changes
 * a station, the dashboard and the reconciliation at once — and the handler
 * invalidates the prefix rather than guessing which screens are open.
 *
 * The day is in the dashboard, reconciliation and per-worker keys for the
 * reason it is in `directorKeys.dashboard`: the server computes each day, so
 * two days are two answers and never one filtered twice.
 */
export const productionKeys = {
    all: ['production'] as const,
    /** One table's screen, per workplace code — a `station:<code>` topic moves only it. */
    station: (code: string) => ['production', 'station', code] as const,
    workplaces: () => ['production', 'workplaces'] as const,
    /** «Я-20»: what stands on each table (GET /production/workplaces/devices).
        Under `workplaces`, so whatever refreshes the tables refreshes this too. */
    tableDevices: () => ['production', 'workplaces', 'devices'] as const,
    /** The hall plan («О-5», GET /production/hall). Under `production`, so the
        topic that moves the tables moves the plan too. */
    hall: () => ['production', 'hall'] as const,
    /** The printers a table may be pointed at («М-6»). Not `staffKeys.printers` —
        that one is the system tab's list and asks for a different right. */
    tablePrinters: () => ['production', 'printers'] as const,
    /** The posts «Хто працює за столом» may tick («О-4», GET /production/posts).
        Not the post dictionary's key: that route is gated on rights a shift
        lead narrowing a table does not hold. */
    postOptions: () => ['production', 'posts'] as const,
    /** The current battery and the idle threshold. */
    settings: () => ['production', 'settings'] as const,
    /** Whom the seat dialog offers («Р-18», GET /production/seatable). */
    seatable: () => ['production', 'seatable'] as const,
    /** The assembly station's article picker (GET /production/batteries). The
        table, when named, is part of the answer since «НЛ-3a» (the fit warning
        is of its printer); the bare key is the prefix every variant shares. */
    batteries: (table?: string) =>
        table
            ? (['production', 'batteries', table] as const)
            : (['production', 'batteries'] as const),
    /** The orders an assembly table picks by («У-4»). Under `all`, so the
        `production` topic's refetch moves it with the rest of the floor. */
    stationOrders: (code: string) => ['production', 'station-orders', code] as const,
    /** «ДР-2»: a table's unfinished label run (GET /production/table-run), read on opening. */
    tableRun: (code: string) => ['production', 'table-run', code] as const,
    /**
     * «Р-27w-1»: a page of «Мій день» at a table (GET /production/station/{code}/day).
     * The seated person is part of the key: a table is shared, and a page
     * cached under one person is never another's. `stationDayAll` is the
     * prefix a scan or a print refreshes, and a seat change removes.
     */
    stationDayAll: (code: string) => ['production', 'station-day', code] as const,
    stationDay: (code: string, personId: number | null, before: string | null, limit: number) =>
        ['production', 'station-day', code, personId ?? 0, before ?? '', limit] as const,
    /** «ДР-2»: the phone's twin (GET /production/my-table/run). */
    myTableRun: () => ['production', 'my-table', 'run'] as const,
    /**
     * «ДР-2»: one label run as a card follows it. `where` is the screen's
     * transport — `station:<code>` or `my-table` — since the two ask different
     * routes behind different gates for the same run.
     */
    labelRun: (where: string, runId: number) => ['production', 'label-run', where, runId] as const,
    /**
     * «ДР-6»: a table's «Передрукувати» pane as the server keeps it
     * (GET /production/table-labels, or its `my-table` twin). `where` as for
     * `labelRun`; `history` is how many scanned rows are asked, 0 while the
     * fold is shut. `tableLabelsAll` is the prefix a scan or a print
     * invalidates, whatever the history length.
     */
    tableLabelsAll: (where: string) => ['production', 'table-labels', where] as const,
    tableLabels: (where: string, history: number) =>
        ['production', 'table-labels', where, history] as const,
    /** «ДР-6» F4: the search by the label's number, from three digits. */
    tableLabelSearch: (where: string, digits: string) =>
        ['production', 'table-labels', where, 'search', digits] as const,
    /** «Запуски друку» on the panel (GET /production/label-runs) and one opened run. */
    labelRuns: () => ['production', 'label-runs'] as const,
    panelLabelRun: (runId: number) => ['production', 'label-runs', runId] as const,
    /** The testing station's defect picker (GET /production/defect-reasons). */
    defectReasons: () => ['production', 'defect-reasons'] as const,
    /** «КЯ-10»: the same list on the phone (GET /production/my-table/defect-reasons). */
    myTableDefectReasons: () => ['production', 'my-table', 'defect-reasons'] as const,
    /** «КЯ-4»: the desk «Позначити брак» picker (GET /production/defect-options). */
    deskDefectOptions: () => ['production', 'defect-options'] as const,
    /** «КЯ-4»: whom «Зарахувати іншому» offers (GET /production/creditable). */
    creditable: () => ['production', 'creditable'] as const,
    /** «КЯ-13»: the day's nobody's scans by table and run (GET /production/unattributed). */
    unattributed: (day: string) => ['production', 'unattributed', day] as const,
    /** «КЯ-14»: what «Змінити виріб» offers (GET /production/units/change-battery/options). */
    changeBatteryOptions: () => ['production', 'change-battery-options'] as const,
    /** What the phone shows at `/w/:code` before any button. */
    phoneWorkplace: (code: string) => ['production', 'phone-workplace', code] as const,
    dashboard: (date: string) => ['production', 'dashboard', date] as const,
    /** Every day's board: a truck moves «Зараз на ділянках» whatever day is open (P-221). */
    dashboardAll: () => ['production', 'dashboard'] as const,
    /** One rack of one article («П-2»); under `production`, so a scan moves it. */
    rack: (stage: string, batteryId: number) => ['production', 'rack', stage, batteryId] as const,
    /** Every rack list: a truck takes packs off them (P-221). */
    rackAll: () => ['production', 'rack'] as const,
    /** One pack's history («Знайти виріб»). */
    unitTimeline: (serial: string) => ['production', 'unit-timeline', serial] as const,
    /** «Відмови за період» («КЯ-2»): the period and every filter, so two questions are two answers. */
    refusals: (
        start: string,
        end: string,
        workerId: number | null,
        workplaceId: number | null,
        reason: string | null,
    ) => ['production', 'refusals', start, end, workerId, workplaceId, reason] as const,
    reconciliation: (date: string) => ['production', 'reconciliation', date] as const,
    /** The dual run's exit read («З-10») — the days before today, so no date in the key. */
    reconcileExit: () => ['production', 'reconcile-exit'] as const,
    workerScans: (workerId: number, date: string) =>
        ['production', 'worker-scans', workerId, date] as const,
    /** «КЯ-15»: the days with scans in a range — the day strip's ‹ and ›. */
    workerScanDays: (workerId: number, from: string, to: string) =>
        ['production', 'worker-scan-days', workerId, from, to] as const,
    /** The foreman's raw work_logs lines for one person and day — «Звірка»'s drilldown. */
    foremanLines: (workerId: number, date: string) =>
        ['production', 'foreman-lines', workerId, date] as const,
    norms: (workerId: number, date: string) => ['production', 'norms', workerId, date] as const,
    /**
     * How many unit labels were printed over a range («П-0»).
     *
     * Both ends are in the key because both are in the question: the card
     * offers «сьогодні», «вчора» and a range the director types, and two
     * ranges are two answers rather than one filtered twice.
     */
    printed: (start: string, end: string) => ['production', 'printed', start, end] as const,
    /** «Люди» → «За період» («У-3»): every person × stage of a range. */
    productivity: (start: string, end: string) =>
        ['production', 'productivity', start, end] as const,
    /** One person's card across all their trades («У-3b»). */
    personProductivity: (workerId: number, start: string, end: string) =>
        ['production', 'person-productivity', workerId, start, end] as const,
    /**
     * Every norm-balance read — the person's, the board's — under one prefix:
     * a reset («КЯ-12») moves them all.
     */
    normBalance: () => ['production', 'norm-balance'] as const,
    /** One person's norm balance over a period, day by day («КЯ-5»). */
    personNormBalance: (workerId: number, start: string, end: string) =>
        ['production', 'norm-balance', 'person', workerId, start, end] as const,
    /**
     * The board's «Баланс» column («КЯ-5»): the window ending on the board's day.
     * Its own key, not a slice of `dashboard(date)`: a scan refetches the board
     * through the live topic, and this read costs a norm day per unpaid day.
     */
    boardNormBalance: (date: string) => ['production', 'norm-balance', 'board', date] as const,
    /** «Графіки» («КЯ-6»): every series of one period. */
    charts: (start: string, end: string) => ['production', 'charts', start, end] as const,
    /**
     * The bin and the tombstone, both under the `printed` prefix («П-8»).
     *
     * Nested on purpose: a sweep moves all three answers at once — the card's
     * «викинуто» column, the list the numbers went into, and, on an erase,
     * the list they came out of — so one prefix invalidation refreshes the
     * screen instead of three calls that can half-fail.
     *
     * Their range is the discard clock, not the printer's: «what did I bin
     * this morning» is a question about this morning, whatever day the paper
     * came off the roll.
     */
    discarded: (start: string, end: string) =>
        ['production', 'printed', 'discarded', start, end] as const,
    erased: (start: string, end: string) =>
        ['production', 'printed', 'erased', start, end] as const,
    /**
     * What an erase would take, before it is offered («П-8»).
     *
     * Under the same prefix as the bin, because a sweep in either
     * direction changes the answer. Its own ends are optional and the
     * empty string stands for «whatever the server decides is old
     * enough» — a different question from any range the director types,
     * and one the card asks first.
     */
    erasable: (
        discardedFrom?: string,
        discardedTo?: string,
        workerId?: number | 'unattributed' | null,
    ) =>
        [
            'production',
            'printed',
            'erasable',
            discardedFrom ?? '',
            discardedTo ?? '',
            workerId ?? '',
        ] as const,
    /**
     * What became of a run's serials («П-1», GET /production/units).
     *
     * Keyed by the serials themselves, joined: the run's list is the
     * question, and a second run at the same table is a different one. The
     * station topic invalidates it, so a scan at the bench repaints the
     * «щойно надруковано» rows on the screen that printed them.
     */
    units: (serials: readonly string[]) => ['production', 'units', serials.join(',')] as const,
};

/**
 * The instructions knowledge base («З-11»).
 *
 * One `instructions` prefix, so a save in the editor invalidates the list, the
 * open instruction and every filtered list a station or a phone is holding in
 * one call. The filters are part of the list key: the server applies them, so
 * a post's list and an article's list are two answers, never one filtered
 * twice. `list()` with no filters is the whole list the viewers group from.
 */
export const instructionKeys = {
    all: ['instructions'] as const,
    list: (filters: { spec_code?: string; battery_id?: number; kind?: string } = {}) =>
        ['instructions', 'list', filters] as const,
    one: (id: number) => ['instructions', 'one', id] as const,
};

export const statsKeys = {
    /**
     * One person's counters as of one day.
     *
     * The date is part of the key and not merely of the request. The picker
     * («Дані за день») has to produce a refetch, and a cache keyed only by the
     * person would re-serve Tuesday's answer under Monday's label. Same
     * reasoning as `directorKeys.dashboard`, where the day is in the key for
     * exactly this — the server computes the whole window, so two days are two
     * answers rather than one filtered twice.
     */
    worker: (workerCode: string, date: string) => ['stats', 'worker', workerCode, date] as const,
};

/**
 * «Замовлення» («У-2», 02.10.2026).
 *
 * One `orders` prefix: a write invalidates every status list, the open order
 * and the article picker in one call, and the dashboard push `orders` — sent
 * after every write and on the plant's side only — refetches the same prefix.
 * The status is part of the list key because the server filters by it.
 */
export const orderKeys = {
    all: ['orders'] as const,
    list: (status: string) => ['orders', 'list', status] as const,
    /** «ЗВ-9»: a closed list, page by page, under its search and its period. */
    closed: (
        status: string,
        filter: { q: string; date_from: string | null; date_to: string | null },
    ) => ['orders', 'list', status, 'pages', filter] as const,
    /** The numbers on the list's switch, the caller's drafts among them. */
    counts: () => ['orders', 'counts'] as const,
    /**
     * «Чернетки» («ЗВ-8»). Under `orders`: a placement on the other computer
     * takes its draft away, and the `orders` word is how this one hears it.
     */
    drafts: () => ['orders', 'drafts'] as const,
    /** The copies this browser holds of them; the word that refreshes the list refreshes these. */
    localDrafts: (owner: string | null) => ['orders', 'drafts', 'local', owner] as const,
    /** «Відвантаження» («ЗВ-10»): a sending, a void and a correction all say `orders`. */
    shipments: (filter: {
        q: string;
        date_from: string | null;
        date_to: string | null;
        waybill: string;
    }) => ['orders', 'shipments', filter] as const,
    /**
     * «Сьогодні» beside every order («ЗВ-13») and the battery's page
     * («ЗВ-14»). Both count scans, so beside the `orders` word each has a
     * prefix of its own for the `production` topic, as `unitsAll` has.
     */
    trendAll: () => ['orders', 'trend'] as const,
    trend: (period: string) => ['orders', 'trend', period] as const,
    batteryAll: () => ['orders', 'battery'] as const,
    battery: (batteryId: number) => ['orders', 'battery', batteryId] as const,
    one: (id: number) => ['orders', 'one', id] as const,
    /**
     * «ЗВ-2»: the packs behind one article line of the board, one page of one
     * stage. Under `orders`, so a write refreshes an open list; `unitsAll` is
     * the prefix a scan on the `production` topic refetches.
     */
    unitsAll: () => ['orders', 'units'] as const,
    units: (id: number, itemId: number, stage: string | null, page: number) =>
        ['orders', 'units', id, itemId, stage, page] as const,
    articles: () => ['orders', 'articles'] as const,
    /** «Замовник»'s suggestions on the order form («У-9a»). */
    customers: () => ['orders', 'customers'] as const,
    /**
     * «Завод відповідає» — the live check of the form's lines and term
     * («У-9a», P-167 D3). The whole question is the key, so a changed line
     * asks anew and an unchanged one reads the answer it already has.
     */
    check: (question: {
        items: { battery_id: number; quantity: number }[];
        due_date: string | null;
        order_id: number | null;
        /** «ЗВ-5»: the form's «Етапи зі сканером» — a moved tick asks anew. */
        route?: Record<string, boolean>;
    }) => ['orders', 'check', question] as const,
    /** The warehouse's «До замовлення» list — under `orders` so an order change refreshes it. */
    arrivals: () => ['orders', 'arrivals'] as const,
};

/**
 * One stored draft, read when the form opens on it («ЗВ-8»).
 *
 * Outside the `orders` prefix on purpose: the open form is then the newest
 * copy there is. Every `orders` word would otherwise read the draft again
 * under somebody's typing, and answer 404 the moment the order is placed.
 */
export const orderDraftKeys = {
    one: (token: string) => ['order-draft', token] as const,
};

/**
 * A catalogue card's queued 3D model («Р-25», 04.10.2026).
 *
 * One key per card: the panel polls it while the worker compresses, and the
 * upload, the confirm and the delete each write or invalidate exactly it.
 */
export const catalogKeys = {
    all: ['catalog'] as const,
    pending: (ownerKind: string, ownerId: number) =>
        ['catalog', 'pending', ownerKind, ownerId] as const,
    /**
     * «Налаштування моделі» («Р-25g-b»): one battery's tree, drafts and
     * versions, per subject. `tuningAll` is what a write invalidates — a
     * confirm turns the pending subject into the live one.
     */
    tuningAll: (ownerId: number) => ['catalog', 'tuning', ownerId] as const,
    tuning: (ownerId: number, subject: string) => ['catalog', 'tuning', ownerId, subject] as const,
    /** «Назви деталей» on «Система» («Р-25g-d»): the nine layer labels. */
    layerLabels: () => ['catalog', 'layer-labels'] as const,
    /** The plant's rules, live and withdrawn. */
    plantRules: () => ['catalog', 'part-rules'] as const,
    /** The confirmed models behind the rules — asked again after every write in the section. */
    lagging: () => ['catalog', 'lagging'] as const,
    /** Every tuning screen at once: a label or a plant rule changes what each of them shows. */
    tuningEvery: () => ['catalog', 'tuning'] as const,
};

/**
 * «Розподіл персоналу» («И-6»). One board, polled while it is open; a save
 * writes the answer straight into this key.
 */
export const personnelKeys = {
    all: ['personnel'] as const,
    /** `null` is «Типовий план» («И-6d»); a date is that day's own plan. */
    board: (day: string | null = null) => ['personnel', 'board', day ?? 'default'] as const,
    /** Every day's board at once: the hall's scheme under all of them changed («Я-2»). */
    boards: () => ['personnel', 'board'] as const,
    days: () => ['personnel', 'days'] as const,
    tables: () => ['personnel', 'tables'] as const,
    /** Today's marks on the board's cards («И-6c»): the same read as the panel's roster. */
    attendance: (day: string, drafts: boolean) => ['personnel', 'attendance', day, drafts] as const,
};

/**
 * «Нововведення» («Ю»): one read — the version, every entry and this person's
 * «Прочитано». The tab, the «нове» marks on the sections, the strip inside a
 * section and the line at the bottom all draw from it.
 */
export const changesKeys = {
    all: ['changes'] as const,
    list: () => ['changes', 'list'] as const,
};

/**
 * «Прохідна» («ХК-6») and the plant's breaks («ХК-7»). The tab polls its day;
 * an import or a breaks change invalidates `all`, because every day line, the
 * dossier's days and the totals are recomputed by either.
 */
export const doorKeys = {
    all: ['door'] as const,
    day: (day: string) => ['door', 'day', day] as const,
    workerDays: (workerId: number, from: string, to: string) =>
        ['door', 'worker', workerId, from, to] as const,
    summary: () => ['door', 'summary'] as const,
    breaks: () => ['door', 'breaks'] as const,
};

/**
 * «Доступи та офбординг» («И-5b»). A closed step closes a holder row and may
 * close the checklist, so every write invalidates `all`: the registry, the open
 * checklists and the person's card read the same rows.
 */
export const accessKeys = {
    all: ['accesses'] as const,
    registry: () => ['accesses', 'registry'] as const,
    checklists: () => ['accesses', 'offboardings'] as const,
    worker: (workerId: number) => ['accesses', 'offboardings', 'worker', workerId] as const,
};

/* «Р-27», pass 3c: the person card. `me` is the phone's own «Профіль»; a card
   another screen opens is keyed by the person's id. */
export const peopleKeys = {
    all: ['people'] as const,
    profile: (workerId: number) => ['people', 'profile', workerId] as const,
    me: () => ['people', 'profile', 'me'] as const,
};

/* «СК-45»: what a home session reads (`/api/v1/home/*`, cookie `home_code`). A
   namespace of its own, never under `auth`: the floor cabinet and the home
   cabinet read the same shapes from two doors, and one cache entry for both
   would draw a floor answer on the home screen or the other way round. */
export const homeKeys = {
    all: ['home'] as const,
    /** Whether this browser holds a live home session (GET /home/check). */
    session: () => ['home', 'session'] as const,
    profile: () => ['home', 'profile'] as const,
    pay: (month: string) => ['home', 'pay', month] as const,
    production: (day: string) => ['home', 'production', day] as const,
    scanDays: (from: string, to: string) => ['home', 'scan-days', from, to] as const,
    /** «Мої звернення» read from home («ЗК-2», D3): no writing, a file count only. */
    requests: () => ['home', 'requests'] as const,
};

/* «ЗВ-4»: the order partner's read of the floor (`GET /api/v1/floor/live`). A
   namespace of its own: the plant's hall, shifts and stock live under their
   own keys and answers, and one entry for both would draw one audience's
   answer on the other's screen. */
export const floorKeys = {
    all: ['floor'] as const,
    live: () => ['floor', 'live'] as const,
};

/* «ПМ-1a»: the panel's assistant. `status` decides whether the section shows;
   a thread is polled while its answer is pending; `settings` is the «Система»
   card (MANAGE_SYSTEM). */
export const assistantKeys = {
    all: ['assistant'] as const,
    status: () => ['assistant', 'status'] as const,
    threads: () => ['assistant', 'threads'] as const,
    thread: (threadId: number) => ['assistant', 'threads', threadId] as const,
    settings: () => ['assistant', 'settings'] as const,
};

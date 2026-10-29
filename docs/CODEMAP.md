# Code map

One line per module: what it owns, and the two or three names a caller looks
for. Read this before walking the files — it is the index the working rules
point at, and it exists so a question like «who decides which printer a label
goes to» costs one grep of this file instead of forty file reads.

What it is not: an API reference or a call graph. It says where a thing lives
and stops. The rules and the defects behind them live in the documents listed
in `CLAUDE.md`; a module's own docstring is still the truth about it.

**Keeping it true.** Nothing generates this file — a generated list of names
carries no responsibilities — so `Backend/tests/test_codemap.py` is what holds
it honest: every router, service and core module, and every frontend feature
folder, must appear here, and nothing here may name a path that is gone. A
rename updates this file in the same commit.

## Frontend — features

Each folder is a screen or a slice of one. The role who sees it is the most
useful fact about it, so it comes first in the clause.

- `Frontend/src/features/auth` — sign-in for both worker and management, plus the session hooks every screen reads — `UnifiedLogin`, `useWorkerAuth`, `useManagementSession`
- `Frontend/src/features/catalog-media` — catalogue photos and the 3D viewer, opened from the control panel — `MediaPanel`, `ModelViewer`, `useModelScene`; the server queue for a model over 6 MB («Р-25») `ModelQueueBlock`, `useModelQueue`
- `Frontend/src/features/control-panel` — the management desktop: every tab from «Огляд» to «Журнал» hangs off here, «Пристрої» and «Замовлення» among them — `ControlPanel`, `GlobalSearch`, `nav` (`NAV`, `opensSection`, `sectionsFor`; «Розподіл» behind a rank, «И-6e»), `DevicesTab`, the table tablets' group `TabletGroup` («Т-2b»), `OrdersTab`, `StationPrintersCard`, the network-printer card `NetworkPrinterDialog`, the assembly pick-mode switch `PickModeForm`, the write-off-by-scan switch `ScanWriteOffCard`; «Склад» across several warehouses («Ж-4a»): «Залишки» a column per warehouse `warehouse/StockPanel`, «Рухи» with «Excel за період» `warehouse/MovesPanel`, «Склади» `warehouse/WarehousesPanel`, and the four movements the panel and `/warehouse` share `warehouse/useStockActions`; «Заповнити з сайту» at the top of «Новий матеріал» («Ж-4d») `warehouse/SiteFill`, `warehouse/useSiteFill`; the one rights matrix, grouped and hinted («Ч-2», «Ч-3») `PermissionMatrix`, `permissionHints.hintsFor`, the card's two switches in «Права» `DossierRights`; «Система» with «Зберігання даних» at rank 5 and up, a window per kind («Ш-5»), the programmer's backup card and the tablet password moved in from «Принтери» («И-1») `SystemTab`, `RetentionPanel`, `BackupPanel`, `KioskPasswordCard`; «Доступи та офбординг» for `manage_accesses` — the registry of shared accesses with its four dialogs and the open offboarding lists («И-5b») `system/AccessesCard`; «Нововведення» at rank 6 — the list by day, the filter, the Excel («Ю») `ChangesTab`, and for every section the «нове» mark, the line inside it, the version at the bottom and the stale-build line `changes/changesCodes.freshBySection`, `ChangesStrip`, `VersionLine`, `StaleVersionLine`, `useChanges`; the «Hik-Connect» card («ХК-3») `HikConnectPanel`; «Виробництво» as a section of its own for «Старший», and the book's corrections on «Знайти виріб» and the defect shelf («КЯ-4») `production/ProductionSection`, `production/MarkDefectModal`, `production/RecreditModal`, `production/useDefectExit`; the board's «Зараховано» column («КЯ-3») `production/PeopleBoard.creditTotal`; «Виробництво → Графіки», six charts over a period, recharts in its own lazy chunk («КЯ-6») `production/ChartsView`, `production/ProductionChart`, `production/chartSeries`, and a person's «Баланс норми» with the 30-day chart («КЯ-5») `production/PersonNormBalance`
- `Frontend/src/features/foreman` — the foreman's shift, roster and battery queries and mutations, no screens of its own — `foremanQueries`, `foremanMutations`
- `Frontend/src/features/hall` — «Схема залу», the hall plan: tables where they stand and who sits at them, drawn in «Розподіл»'s «Схема» mode since «Я» — `HallCanvas` (its `under` / `over` passive layers and `locked` items; the floor plan of «Я-3»: `TableFace`, `SCALE_NOTE`), `hallCodes` (`ZONE_TINTS`, `zoneColorAt`, `rotateItem`, `makeItem`)
- `Frontend/src/features/instructions` — the instruction knowledge base as a worker and a station read it — `InstructionsViewer`, `InstructionBody`, `EmbeddedInstructions`
- `Frontend/src/features/personnel` — «Розподіл персоналу», the board of people for rank 5 and up, the panel's section «Розподіл» (`embedded`) and its own route: cards with today's mark, frames that count the cards inside, notes and tables, saved by itself — `PersonnelBoard` (with `PrintSheet`, «Друкувати» and «Завантажити Excel»), `boardAutosave.createAutosave`, `personnelCodes` (`frameCounts`, `attendanceLine`, `pickerGroups`), `PersonnelInspector` (one inspector, sections by mode «Люди» / «Схема»), `PersonnelPicker`, `schemeCodes` (`overScheme`, `toStored`, `offSchemeLine` — the plan over the hall's scheme; `keepScheme` — the draft kept across sections; `printPages` — «Вся схема» or a page per zone), `HallRedirect` (`/hall` → `/personnel?mode=scheme`)
- `Frontend/src/features/production` — pure labels and row state shared by every production screen — `stageLabels`, `unitRowState`, `printerLine`; «до норми» in words `normClock.clockLines`, `boardCell`, `segmentText` («У-5»); refused scans in words `refusals.refusalLine` («СК-2»); the norm balance in days `normBalance.balanceDays` («КЯ-5»)
- `Frontend/src/features/profile` — «Мій профіль», which any signed-in person opens about themselves — `MyProfileModal`, `DevicesPanel`, `NotificationsPanel`
- `Frontend/src/features/staff` — the HR panels inside the control panel: register, archive, print for somebody — `RegisterWorkerPanel`, `ArchivedWorkersPanel`, `PrintPanel`; the targets with the holder's own «Я — …» row first («Ч-4») `PrintTargetList`; the one archive dialog every door opens, with its reason («Ш-3») `ArchiveWorkerDialog`; a leaver's offboarding list with «Виконано» and «Пропустити — чому?», drawn on «Доступи» and on the archived card («И-5b») `OffboardingSteps`, `offboardingDates`; the «Прохід» line both person cards draw («ХК-3») `doorLine`
- `Frontend/src/features/stations` — the wall PC at one bench: assembly, weld or solder, testing — `StationApp`, `AssemblyStation`, `TestingStation`; the seated person's cabinet panel `StationCabinet` and the burst classifier `scans.classifyScan` («Т-2a»); the tablet's minute beat and its two acts `useTabletBeat` («Т-2b»), generalised as `useStationBeat` — a PC page's beat and the move it executes («О-4b»); the pilot's wedge meter `wedgeMeter` — every burst's length, slowest pause and shape, carried on the beat («СК-3»); the touch count `touchCounter` — `pointerdown` since the last beat («Т-6a»); the pick by order and the run card `OrderPicker`, `RunConfirmCard`, `runSubject.checkRows`, the article preview `BatteryPreview`, the article-change watch `scanWatch.useArticleWatch` («У-4»); the «Вхід з телефону» card on every station screen `StationLoginQrCard` («СК-9a»); «Брак» at a work table `FloorDefectDialog`, `useFloorDefect` («КЯ-1»); the whole-screen green/red flash on every scan `ScanFlash`, raised through `scanFlashCue.useScanFlash` («СК-14»); the one-screen frame `stationStyles` (`STATION_ROOT`, `STATION_SCROLL`) and its buttons `StationButton`, the scan tile `ScanTile` with the label's serial grouping and the article's revision `scanTileParts`, the login code as the work area `LoginQrTile` registered through `stationLogin` («СК-17»)
- `Frontend/src/features/workplace` — the worker's phone screen that binds them to a table and lets them leave it, and what every door to a table shares: the take, the camera, reading a scanned code — `WorkplaceBindScreen`, `useTakeTable`, `QrScanner`, `readTableCode`, `OccupiedDialog`; «Брак» from the holder's phone `PhoneFloorDefect` («КЯ-1»)

## Frontend — everything else under `src/`

- `Frontend/src/App` — the router, the lazy screens and the gates that run before any of them — `App`, `PasswordChangeGate`, `ViewAsBanner`
- `Frontend/src/MobileAuth` — the worker's phone cabinet: overview, pay, print, instructions, and the table — the one held, or three doors to one — `MobileAuth`, `Dashboard`, `TakeTableTab`, `AdminDashboard`; the newest scan with its model `LatestScanCard` («У-4»); «до норми» in the «Норма» card `NormClockLines` («У-5»)
- `Frontend/src/TabletApp` — the wall kiosk a badge unlocks, and the foreman dashboard it also carries — `TabletApp`, `useTabletCore`, `ForemanDashboard`; the root `ErrorBoundary` and the per-card `CardBoundary` («Ш-5»); the storekeeper's screen at the shelf (`/warehouse`) with its warehouse chooser `WarehouseApp`, the receipt, issue and return form `WarehouseTxModal` and the four-field transfer `WarehouseTransferModal` («Ж-4a»); the foreman's «Склад» tab `ForemanWarehouseTab` with its one take-or-return form `ForemanMoveModal` («Ж-4b»)
- `Frontend/src/api` — the typed server contract: fetchers, zod schemas, cache keys (listed below)
- `Frontend/src/components` — the shared UI kit and the app shell around every management screen — `AppShell`, `TopBar`, `Sidebar`; the extension's two fields behind both doors `trainee/ExtendTrialForm` («Э-2»)
- `Frontend/src/hooks` — cross-feature hooks: persistence, sockets, idle values — `usePersistentState`, `useStationChannel`, `useDashboardChannel`; the phone-login code a station page draws on the channel's socket («СК-9a») `useStationLoginQr`
- `Frontend/src/lib` — pure helpers with no React in them: roles, dates, validators, plurals — `roles`, `date`, `validators`; «день N з M» and the extension's checks `trialProgress` («Э-4»); the site's self-update at a safe moment, the worker registered by hand («Ю-7») `appUpdate`, `isSafeToReload`, `startAppUpdates`
- `Frontend/src/store` — the zustand stores that outlive a screen — `useAuthStore`, `useForemanStore`, `useWarehouseStore`
- `Frontend/src/test` — shared test setup and the assertions every suite reuses — `setup`, `a11y`
- `Frontend/src/theme` — resolving and persisting the dark or light choice — `useTheme`, `applyTheme`, `setThemeChoice`

## Frontend — the server contract, file by file

These are where a wire shape is decided, so they are worth naming one by one.

- `Frontend/src/api/accesses.api.ts` — «Доступи та офбординг» («И-5b»): the registry, its holders, the offboarding lists and their steps; the edit and the two Workspace actions («И-5c») — `accessesApi`, `AccessRegistry`, `OffboardingChecklist`, `RotationResult`, `ACCESS_KINDS`
- `Frontend/src/api/admin.api.ts` — the staff roster and the admin-side reports — `adminApi`, `StaffMemberSchema`, `ArchivedWorkerSchema`
- `Frontend/src/api/audio.api.ts` — the radio, the announcement slots and the «Звук» settings — `audioApi`, `RadioStatusSchema`, `AnnouncementSlotSchema`
- `Frontend/src/api/authService.ts` — signing in, identifying, and one's own profile — `authApi`, `AuthResponseSchema`, `ProfileSchema`
- `Frontend/src/api/catalog.api.ts` — catalogue photo and model URLs, and their uploads — `catalogApi`, `CatalogMediaSchema`, `CatalogLayerSchema`
- `Frontend/src/api/changes.api.ts` — «Нововведення»: the list with the version, «Прочитано», the workbook for a filter («Ю») — `changesApi`, `ChangesSchema`, `exportParams`
- `Frontend/src/api/client.ts` — the fetch wrapper every call goes through, and the error type they all throw — `api`, `ApiError`, `setSessionExpiredHandler`
- `Frontend/src/api/devices.api.ts` — «Пристрої» and «Принтери столів»: every station PC, its cards and what it reported plugged in — `devicesApi`, `StationPcSchema`, `DevicesPageSchema`
- `Frontend/src/api/director.api.ts` — materials, battery cards, label lines, payments, the retention windows («Ш-5») — `directorApi`, `MaterialSchema`, `BatterySpecSchema`, `RetentionWindowsSchema`
- `Frontend/src/api/foreman.api.ts` — the shift, the roster, the batteries, the defect reasons and the phone's takes and returns («Ж-4b») — `foremanApi`, `CurrentShiftSchema`, `WorkerInfoSchema`, `ForemanMoveSchema`
- `Frontend/src/api/instructions.api.ts` — the instruction base and its attachments — `instructionsApi`, `InstructionSummarySchema`, `InstructionMediaSchema`
- `Frontend/src/api/notificationPrefs.schema.ts` — what a person may mute and what always reaches them — `NotificationPrefsSchema`, `NotificationModeSchema`
- `Frontend/src/api/permissions.schema.ts` — one right as every rights matrix reads it: its group, what it needs, its rank floor («Ч-2», «Ч-3») — `PermissionInfoSchema`, `PermissionGroupSchema`
- `Frontend/src/api/orders.api.ts` — the orders from Dnipro: the list, one order with its stage counts, the bar and the date, the files — `ordersApi`, `OrderSchema`, `OrderDetailSchema`, `OrderEtaSchema`
- `Frontend/src/api/payments.schema.ts` — the pay day and the worker request, shared by office and phone — `PayDaySchema`, `WorkerRequestSchema`
- `Frontend/src/api/productivity.api.ts` — productivity over a range, a person × a stage, and one person's card («У-3») — `productivityApi`, `ProductivityPersonSchema`, `PersonProductivitySchema`
- `Frontend/src/api/production.api.ts` — the QR production contract: stations, bindings, scans, reconciliation; the day's net count per person («КЯ-3») and the corrections of «КЯ-4» — `productionApi`, `UnitStageSchema`, `StationKindSchema`, `DayCreditSchema`, `EventCorrectionSchema`, `CreditablePersonSchema`
- `Frontend/src/api/public.api.ts` — the shop-floor TV, the one surface with no cookie — `publicApi`, `PublicLeaderboardRowSchema`, `ProductionTodaySchema`
- `Frontend/src/api/queryKeys.ts` — every react-query cache key in one place, so invalidation cannot drift — `authKeys`, `foremanKeys`, `productionKeys`
- `Frontend/src/api/staff.api.ts` — registering people and printing labels for them — `staffApi`, `SpecializationSchema`, `ManagedSpecializationSchema`
- `Frontend/src/api/stats.api.ts` — the worker's own counters on the cabinet's first screen — `statsApi`, `WorkerStatsSchema`, `WorkSummarySchema`
- `Frontend/src/api/uiSettings.schema.ts` — the per-account screen preferences the server keeps — `UiSettingsSchema`
- `Frontend/src/api/upload.ts` — the one upload that reports progress: `XMLHttpRequest`, because `fetch` has none («Р-25») — `xhrUpload`, `UploadCancelledError`, `MODEL_UPLOAD_DEADLINE_MS`
- `Frontend/src/api/validate.ts` — report-only runtime validation of every response, and it strips unknown keys — `validate`, `validateList`; the strict variant for a card that cannot draw a foreign shape («Ш-5») — `validateStrict`, `ContractMismatchError`
- `Frontend/src/api/viewAs.api.ts` — the read-only «очима іншого» mode — `viewAsApi`, `ViewAsSchema`
- `Frontend/src/api/workerPhotos.api.ts` — builds a photo URL and fetches nothing — `workerPhotoUrl`, `workerPhotoSourceUrl`, `WorkerPhotoSize`

## Backend — routers (`Backend/api/routers/`)

- `Backend/api/routers/accesses.py` — «Доступи та офбординг» over HTTP («И-5b»): the registry and its writes behind MANAGE_ACCESSES, a step done or skipped by its assignee too, a person's list filtered to the reader; «Змінити» and the Workspace rotation («И-5c»; the suspension route left with «И-5c-fix») — `get_registry`, `create_access`, `update_access`, `rotate_access`, `complete_step`, `get_worker_checklists`
- `Backend/api/routers/admin.py` — the admin panel's writes: people, posts, roles, printers, photos — `create_worker`, `list_printers`, `get_worker_journal`
- `Backend/api/routers/audio.py` — the radio, the announcement slots and the plant-wide audio settings — `radio_status`, `add_slot`, `get_settings`
- `Backend/api/routers/auth.py` — signing in, the session, and everything a person may do about themselves — `login_worker`, `station_login`, `my_profile`, `my_tables`
- `Backend/api/routers/catalog_media.py` — the photo or 3D model on a catalogue card, and the big model's pending door — `get_catalog_media`, `upload_catalog_media`, `delete_catalog_media`, `upload_pending_model`, `confirm_pending_model`
- `Backend/api/routers/changes.py` — «Нововведення» over HTTP: the list for the panel, «Прочитано», the director's workbook at rank 6 — `list_changes`, `mark_changes_seen`, `export_changes`
- `Backend/api/routers/devices.py` — «Пристрої»: every station PC and what hangs on it, the renames, «Додати ПК» and «Прикріпити» — `list_devices`, `create_pc`, `attach_printer`
- `Backend/api/routers/director.py` — the director's panel: analytics, quality, payroll, the battery catalogue, worker requests, the programmer's backup routes («И-1»); one person's pay sheet and the period «Явка і виробіток», ≤ 92 days («Ж-6»); the action journal by period and its workbook («Ж-7») — `get_live_shifts_status`, `export_salary_report`, `export_worker_pay_sheet`, `export_period_day_book`, `export_action_logs`, `list_batteries`, `run_backup_now`, `seal_backup_for_download`, `download_backup`
- `Backend/api/routers/door_events.py` — «Прохідна» («ХК-6», «ХК-7»): the portal's event webhook (the one unauthenticated POST — HMAC of `timestamp.body` within 5 minutes or 401; the handshake under a derived key), the import of a portal export, the day, the dossier's days, the Excel, the Hik card's line; and the plant's breaks under `/director/work-breaks` — `receive_webhook`, `import_export`, `day_board`, `export_period`, `list_breaks`, `add_break`, `retire_break`
- `Backend/api/routers/foreman.py` — the foreman's own door: the session, the crew, the shift — `request_foreman_auth`, `get_foreman_workers`, `close_shift`
- `Backend/api/routers/foreman_warehouse.py` — «Ж-4b»: «Склад» on the foreman's phone, behind SUBMIT_REPORTS — the take, the return, the picker and «Мої рухи» — `take_from_warehouse`, `return_to_warehouse`, `get_my_moves`
- `Backend/api/routers/hik.py` — «ХК-3»: the «Hik-Connect» card in «Система», every route behind MANAGE_SYSTEM: the state, the settings, the live catalog, the dry run, a run now, link / ignore / retry, the bulk retry under the cap — `get_state`, `put_settings`, `get_catalog`, `get_preview`, `post_sync`, `link_person`
- `Backend/api/routers/instructions.py` — the instruction base over HTTP, reads for everyone and writes for admins — `list_instructions`, `get_instruction`, `create_instruction`
- `Backend/api/routers/orders.py` — «Замовлення» over HTTP: place, correct, cancel, ship, the files, the picker — `place_order`, `correct_order`, `ship_order`, `attach_file`
- `Backend/api/routers/personnel.py` — «Розподіл персоналу»: the board read and save, its days, its tables and its workbook, behind rank 5 — `get_board`, `save_board`, `get_days`, `get_tables`, `export_board`
- `Backend/api/routers/print.py` — creating a label job and previewing one — `create_mobile_print_job`, `create_battery_print_job`, `preview_label`
- `Backend/api/routers/print_agent.py` — the three routes a station's print agent speaks, and nothing else — `enroll`, `poll`, `ack_job`
- `Backend/api/routers/production.py` — the floor's writes: minting units, scanning, taking a table; the book's corrections behind CORRECT_PRODUCTION («КЯ-4»); the programmer's delete of a test pack — `create_units`, `scan`, `bind`, `recredit_event`, `delete_test_unit`
- `Backend/api/routers/production_reads.py` — the floor's reads: the board, the reconciliation, one person's day, a rack, one pack; the norm balance and «Графіки» («КЯ-5», «КЯ-6») — `get_dashboard`, `get_reconcile`, `get_worker_day`, `get_rack`, `get_unit_timeline`, `get_person_norm_balance`, `get_board_norm_balance`, `get_charts`, `get_refusals`, `export_refusals`
- `Backend/api/routers/public.py` — the shop-floor TV, the only routes with no cookie — `public_leaderboard`, `public_shifts_live`, `public_production_today`
- `Backend/api/routers/stats.py` — one worker's own counters — `get_worker_stats`
- `Backend/api/routers/view_as.py` — entering and leaving the read-only «очима іншого» mode — `enter_view_as`, `leave_view_as`
- `Backend/api/routers/warehouse.py` — materials and the battery bill of materials — `get_materials`, `create_material`, `get_specs`; a new material read from a shop's page and its photo stored from a link («Ж-4d») — `fetch_material_info`, `material_photo_from_url`
- `Backend/api/routers/websocket.py` — `/ws`: the QR pairing socket, the dashboard topics and print dispatch — `websocket_endpoint`
- `Backend/api/routers/workers.py` — a worker's photograph — `get_worker_photo`

## Backend — services (`Backend/services/`)

- `Backend/services/admin_archive.py` — archiving and restoring a person without losing their history; a person is never deleted («Ш-3»); a pre-registered card takes a reason before its date («Ш-6»); the archive list carries each leaver's «Прохід» door («ХК-3b») — `archive`, `remove_worker`, `restore_worker`
- `Backend/services/admin_authority.py` — pure: the rank ladder that decides who may edit whose card — `can_manage`, `assert_can_manage`, `role_grant_refusal`
- `Backend/services/admin_incomplete.py` — which cards are missing a field somebody has to fill — `list_incomplete_workers`, `missing_fields`
- `Backend/services/admin_leaderboard.py` — the roster behind every management screen and the wall board — `get_public_leaderboard`, `get_leaderboard_data`
- `Backend/services/admin_people.py` — creating and editing a worker card, and refusing a duplicate contact — `create_worker_manually`, `update_worker_profile`
- `Backend/services/admin_posts.py` — the post dictionary: the assignable posts and their order — `create_specialization`, `reorder_specializations`
- `Backend/services/admin_reports.py` — the admin panel's dataframes and the day's shift merge — `get_logs_dataframe`, `get_daily_shift_data`
- `Backend/services/admin_rights.py` — a post's base rights and one person's overrides on top — `post_base_plan`, `set_worker_permission`, `apply_post_rights`; every matrix payload's grouped rights («Ч-2») `permission_catalog`, the rank-5 refusal in one sentence `top_tier_refusal`
- `Backend/services/admin_roles.py` — moving somebody between bundles, and their password — `update_worker_role`, `change_worker_password`, `reset_worker_password`
- `Backend/services/admin_service.py` — the facade that re-exports the split admin modules
- `Backend/services/announce_service.py` — scheduling, synthesising and playing the plant's announcements — `announce_due_slots`, `effective_tempo`
- `Backend/services/audio_pipeline.py` — ElevenLabs synthesis and the two-pass loudness normalisation — `synthesize`, `normalize_loudness`
- `Backend/services/auth_service.py` — identifying a person, issuing the login ticket, the first password — `process_login`, `set_first_password`
- `Backend/services/backup_job.py` — the nightly encrypted dump and the restore that verifies it; the run's record and lock in Redis and the sealed copy the panel downloads («И-1») — `auto_backup_database`, `claim_backup_lock`, `release_backup_lock`, `read_backup_state`, `seal_manual_copy`, `take_sealed_copy`, `sweep_sealed_copies_job`
- `scripts/release_version.sh` — «Ю»: the release number `1.MM.NN` for a deploy run, from `VERSION.json` and the run number (`docs/ci.md`)
- `scripts/check_changes_entry.py` — «Ю»: one warning line when a `main` push touches the product without a `changes.json` entry; never a failure — `is_product`, `missing_entry`
- `scripts/check_stock_totals.py` — «Ж-4a»: the CI gate that every material's shelves add up to its total and every transfer has two legs that cancel; reads only, exit 1 with the list — `verdict`, `main`
- `scripts/hik_probe.py` — «ХК-2a»: the read-only probe of the Hik-Connect portal the owner runs on the plant: the token line, the departments with their level, the levels, the persons and whether they carry period fields; «path unknown» per refused step, never a write (`docs/hik-connect.md`) — `probe`, `main`
- `scripts/restore_purged_days.py` — «Ш-2»: the days the pre-Ш-1 purges deleted, copied back from one September copy restored into `prometheya_restore_check` with the job's own helpers; only what the purge took, dry run by default (`docs/backups.md`) — `scratch_copy`, `plan_restore`, `apply_plan`, `run`
- `scripts/loadtest/stations_load.py` — the load test (28.10.2026, `docs/network-100.md`): N virtual station pages against the staging port, stdlib HTTP/1.1 keep-alive and RFC 6455 client, the plant's poll/beat/socket timers and scan rhythms, a JSON report and a one-screen summary; `unlock` mints the staging kiosk cookie — `Harness`, `Station`, `Client`, `WebSocket`, `allocate`, `cmd_run`, `cmd_unlock`
- `scripts/loadtest/setup.sh` — the load test's stack on the plant server: a fresh staging copy, the plant's backend (QUARANTINE, no `.env`, internal network) and nginx on `192.168.0.109:8180`, the `lt_*` tables, the cookie; `down` removes all of it (`scripts/loadtest/README.md`)
- `scripts/loadtest/docker-compose.loadtest.yml` — the project `prometheya-loadtest` that `setup.sh` starts; its header answers each reason `docker-compose.staging.yml` gives for holding no backend
- `scripts/loadtest/server_probe.sh` — the server's side of a load test: `docker stats`, load, memory, swap, Postgres connections, the Wi-Fi link and its byte rates every 10 s into a long CSV; read-only
- `scripts/loadtest/report.py` — the generator's JSON and the probe's CSV folded into one Markdown report, the probe split before/during the measured window — `build`, `probe_section`, `main`
- `Backend/services/battery_import.py` — reading a catalogue spreadsheet and planning what it would change
- `Backend/services/broadcast_service.py` — playing audio on the speakers and broadcasting over Telegram — `audio_selfcheck`
- `Backend/services/canvas_service.py` — the canvases saved whole: the hall plan and the personnel board, one `CanvasProfile` each (item rules, cross-check, journal), the version lock, the workbook seed and the paper tables made rows («Я-7») — `CanvasProfile`, `load_document`, `save_document`, `seed_hall`, `mint_paper_tables`, `load_board`, `load_scheme`, `live_bindings`
- `Backend/services/catalog_media_service.py` — validating, stamping and storing a card's photo or model — `prepare_model`, `store`, `versions_for`, `stored_view` (what an upload answers), `unknown_parts_warning` (the «Інше» warning, «Ж-2c»)
- `Backend/services/changes.py` — «Нововведення» and the site's version («Ю»): `data/changes.json` read and checked once, the payload, a period's entries, the release line in the journal once per version — `parse`, `entries`, `payload`, `select_entries`, `app_version`, `built_at`, `record_release`, `text_limit`
- `Backend/services/changes_export.py` — «Нововведення» as a workbook for the tab's filter: the title, the version and counts, the table — `collect`, `build`, `workbook`, `file_name`
- `Backend/data/changes.json` — the list of changes itself, one entry per noticeable change, appended in the same commit as the change (`docs/frontend.md`, «Нововведення»)
- `Backend/services/conflict_watch.py` — warning about attendance conflicts (twice an evening at most), the tablet's «Повідомити про розбіжність», and the Friday defect report — `check_and_spam_conflicts`, `send_conflict_notice`, `weekly_defect_report`
- `Backend/services/day_plan.py` — the day plan read off the personnel board («И-6d»): which document the floor runs on today, each table card's rule over the people still on the floor, the 30-second seat cache under a version every save moves («И-6» review), the station's plan block — `rule_for`, `rules_for_day`, `present_people`, `plan_block`, `drop_cache`, `changed_tables`, `effective_plan`, `zone_of` (the zone's default posts, «Я-4»)
- `Backend/services/day_plan_export.py` — the day plan as a workbook («И-6f»): the plan by table, «Без стола», «Вільні столи», for `GET /personnel/board/export.xlsx` — `collect`, `build`, `workbook`, `file_name`
- `Backend/services/door_event_source.py` — «ХК-6»: the Protocol the door's events are asked through, beside the gateway so «ХК-2a» never collides with it; the real one pending until the guide, the fake for the suite — `DoorEventSource`, `HikDoorEventSource`, `FakeDoorEventSource`, `source_factory`
- `Backend/services/door_ingest.py` — «ХК-6»: the events coming in by the three doors (webhook, poll, import), ON CONFLICT DO NOTHING on (source, external_id), the person matched by the portal id, the code or the synced name, the relink after every reconcile and import, the poll's watermark and its one pending line a day — `ingest_body`, `poll_events`, `import_file`, `relink_door_events`
- `Backend/services/defect_service.py` — the defect-reason dictionary and the quality figures built on it — `get_defect_reasons`, `create_defect_reason`
- `Backend/services/device_admin.py` — the «Пристрої» page: the list, the names, the kind a person corrects, «Забути», «Додати ПК», П-11's attach and the PC move of «О-4b» — `list_devices`, `attach_printer_device`, `forget_absent_devices`, `move_pc`, `move_page`, and the 14 days of «Т-6a» `touch_days`
- `Backend/services/device_inventory.py` — what a station PC's poll says about itself and every device on it; a transition becomes a message — `record_poll`, `sync_devices`, `confirm_lost`, `deliver`
- `Backend/services/director_analytics.py` — today's output, by stage and by person — `get_phases_analytics`, `get_worker_output`
- `Backend/services/director_attendance.py` — the director's overrides and resets of a recorded day; a reset keeps what it removes in the voided table («Ш-6») — `reset_worker_attendance`, `reset_day_attendance`, `_void_marks`
- `Backend/services/director_batteries.py` — the battery cards: creating, editing, their label lines, which card a recorded name stands for («Ж-4e») — `create_battery_config`, `update_battery_config`, `card_ids_for_names`
- `Backend/services/director_cells.py` — the cell, manufacturer and material-kind dictionaries an article is built from — `create_cell`, `update_cell`
- `Backend/services/director_common.py` — pure: the one rule that an exported day is closed — `assert_day_not_exported`
- `Backend/services/director_day_export.py` — reopening an exported day for correction — `reopen_exported_day`, its two halves `unlock_exported_day` (no commit) and `notify_day_unlocked`
- `Backend/services/exported_day.py` — «Х-9»: a write on a day already on Drive — refused in words, or answered with its consequences, or unlocked and re-exported in one confirmed press — `pass_exported_day`, `consequences`, `refuse_exported_day`, `after_commit`
- `Backend/services/director_journal.py` — reading the action journal back, newest first; «Ж-7»: a period of inclusive Kyiv days with its count and the journal's first stamp; «И-5b»: the «Доступи» lines only for MANAGE_ACCESSES on every read — `get_action_logs`, `get_action_logs_for_period`, `rows_in_period`, `count_in_period`, `parse_day`, `visible_to`
- `Backend/services/director_live.py` — the live shift and attendance boards, read-only — `get_live_shifts_status`, `get_live_attendance_board`
- `Backend/services/director_salary.py` — the payroll workbook, built from merged hours — `generate_salary_report`
- `Backend/services/director_service.py` — the facade that re-exports the split director modules
- `Backend/services/employment_dates.py` — the daily passes that start and stamp employment by date; a reasoned archive is never released by its date («Ш-6»); who should hold the door («ХК-1»: not archived, started, on the staff, the hidden included) — `had_left_before`, `not_yet_started`, `unarchive_started`, `hik_desired`
- `Backend/services/excel_service.py` — building the workbooks every export hands back; the «Явка» rows' one order («посада → прізвище → id»), shared by the one-day sheet, the 17:40 file and the period book («Ж-6») — `create_excel_response`, `attendance_sort_key`, `ROW_WORKER_ID`
- `Backend/services/export_job.py` — the evening export: consolidate the day, write the books, upload, report — `execute_export_for_date`
- `Backend/services/export_settings.py` — when the export may upload to Drive, and when it may not — `upload_blocked_reason`
- `Backend/services/foreman_service.py` — the shop floor's main write path: shifts, attendance, output, reach — `reach_of`, `get_allowed_workers`, `close_shift_and_notify`
- `Backend/services/foreman_warehouse.py` — «Ж-4b»: a take or a return the foreman records about himself through the one writer, a retry within a minute answered with the row already written, a return capped at what is out on him, the storekeepers asked in Telegram — `record`, `outstanding`, `my_moves`, `checked`
- `Backend/services/gdrive_service.py` — uploading books and backups to Drive, and moving stale copies to the trash; since «И-7a» one credential chooser (the service account's key wins over the personal token), every failure named in one Ukrainian sentence, the card's identity read without the network — `upload_excel_to_drive`, `upload_backup_to_drive`, `prune_old_backups`, `identity`, `DriveUpload`
- `Backend/services/health_service.py` — whether the database, Redis and the scheduler are alive
- `Backend/services/heartbeat.py` — the outward pulse that lets an outage be noticed from outside
- `Backend/services/hik_api.py` — «ХК-1»: the only file that knows a path or a field of the Hik-Connect API; the token call real and marked [secondary]; «ХК-2a»: the three lists on the third-party sketch's paths, read defensively and unverified until the probe; every write the pending refusal until «ХК-2b» — `token_call`, `parse_token`, `token_ttl`, `parse_departments`, `parse_persons`, `next_page`, `PENDING_OPERATIONS`
- `Backend/services/hik_card.py` — «ХК-3»: what the «Hik-Connect» card and the «Прохід» line read, nothing written: the counts, the strangers, the refused, the link candidates, the plan's cap, the live catalog as a 503 sentence, the roster's door field — `state`, `catalog`, `doors`, `PortalUnavailable`
- `Backend/services/hik_gateway.py` — the door to the Hik-Connect portal: the vocabulary (no delete, no apply), the token cached in Redis, the area domain (https only), the retries (a write that may have landed is uncertain, never resent), at most three requests a second, quarantine first, no body logged and the secrets scrubbed — `HikGateway`, `HttpHikGateway`
- `Backend/services/hik_settings.py` — the one-row switch and departments of the sync, the level the department is observed to carry, and whether both keys are in `.env` (never their values) — `FIELDS`, `load`, `set_settings`, `keys_configured`
- `Backend/services/hik_sync.py` — the reconciler that mirrors the staff into the portal: a person is the platform's own id first, then the code; adopt the bridge's own codes, add into the department (its level is the grant), rename, take the door by period → «Архів» and give it back the same way, pending until the way is known, re-check every taken door, never delete; commit per write, settle an uncertain add from the next list, distrust a partial list; the face follows the ERP photo; the hook after an HR or role save, the ten-minute job, the dry run, the card's link / ignore / retry — `reconcile`, `preview`, `wake`, `run_scheduled`, `link`, `face_line`
- `Backend/services/hik_types.py` — pure: the portal's shapes and the failure types the reconciler branches on — `PortalPerson`, `PortalDepartment`, `HikRefused`, `HikUncertain`, `HikOutage`, `HikContractPending`
- `Backend/services/host_metrics.py` — the processor, memory and disk figures on the system card
- `Backend/services/idle_watch.py` — the 15-minute job that tells a trade's foremen and seniors about a bound person with no scans past the threshold — `notify_idle_workers`, `idle_text`
- `Backend/services/instruction_service.py` — the instruction base: filing, ordering, attachments — `list_instructions`, `create_instruction`
- `Backend/services/journal_export.py` — «Ж-7»: «Журнал дій» as a workbook for a period, newest first, the rows the screen lists; counted first against the 200 000-row cap (413), contact values and stealth reasons masked in «Профіль» lines (no line ever held a password), the download journalled under the real actor — `collect`, `build`, `record`, `workbook`, `masked`, `file_name`
- `Backend/services/kiosk_service.py` — the shared tablet password: read it, change it, reset it — `change_kiosk_password`, `reset_kiosk_password`
- `Backend/services/label_layout_admin.py` — «П-9»: «Макети наклейок» — the versions of a layout listed, previewed, saved, restored and test-printed; since «П-9b» the plant's rolls for a layout made ahead and the layouts a printer card's save names — `list_layouts`, `layout_detail`, `save_layout`, `restore_layout`, `test_print_layout`, `plant_rolls`, `layouts_on_roll`
- `Backend/services/label_layouts.py` — pure «П-9»: a label as a template of fields, the rules of the roll at the widest value, and the seam the print paths go through — `clean_items`, `validate_layout`, `fill_layout`, `items_for`
- `Backend/services/label_render.py` — a label as printer commands, and the same label as a picture — `plan_label`, `title_lines`, `ezpl_items`, `render_items`
- `Backend/services/merge_settings.py` — the rule a disputed day is settled by, as a row a director may edit — `load_rule`, `set_rule`
- `Backend/services/model_jobs.py` — «Р-25»: a model export up to 500 MB streamed to the spool, checked by its JSON alone, queued, then confirmed onto the card or discarded — `receive_upload`, `pending_state`, `confirm`, `discard`, `worker_check`
- `Backend/services/model_worker.py` — «Р-25»: the second process on the backend image that claims a queued model, runs the seven passes, validates the result and tells the uploader — `claim_next`, `process`, `requeue_orphans`, `sweep_spool`, `run_forever`
- `Backend/services/credit_reads.py` — «КЯ-3»: the pack histories a window of days needs, loaded once and handed to `core/credit`; one pack's whole history for the corrections; the phone's ±1 lines in words — `pack_histories`, `unit_history`, `window_lines`, `adjustments`
- `Backend/services/norm_balance.py` — «КЯ-5»: the norm balance over the unpaid days — Σ (day percent − 100) over the counted days no live receipt settled, in days and in units of the dominant article; the people board's window, the phone's line, the person sheet's line, the evening message's «Нижче норми сьогодні» — `person_balance`, `board`, `own_balance`, `below_norm_today`, `below_norm_line`, `sheet_line`
- `Backend/services/norms_service.py` — one person's scanned day and the percent of norm it comes to, and the clock to the norm — `worker_norms`, `day_norms`
- `Backend/services/notification_prefs.py` — what a person has muted, and who is left to notify
- `Backend/services/offboarding.py` — «И-5b»: the list archiving a leaver opens (done proofs, a step per held access, the management pair), a step done or skipped, the restore that cancels, the 09:00 reminder and the Hik door's settling; the Workspace rotation from a step («И-5c») with its Telegram line to the MANAGE_ACCESSES holders, the leaver's own account a hand step with its provenance and console link («И-5c-fix») — `open_checklist`, `complete_step`, `cancel_on_restore`, `rotate_access`, `send_overdue_reminders`, `remind_overdue`
- `Backend/services/order_reads.py` — an order as the screens read it: stage counts from the scan log, the bar and the date by the queue, revisions in words, what this viewer may do, the sheet — `list_orders`, `order_detail`, `change_line`, `acts`, `estimate`, `order_eta`, `sheet_rows`
- `Backend/services/order_service.py` — the order's writes, the file allowlist read from the bytes, the word to everyone — `place_order`, `update_order`, `cancel_order`, `ship_order`, `add_file`, `sniff`, `check_draft`, `set_shortage`, `announce_stock`, `recheck_short`
- `Backend/services/order_stock.py` — «У-6», a pure read: the components an order needs from the bill of material against the shelf and the other orders in work — `check`, `answers`, `arrival_orders`, `arrivals`, `notice`, `transition`
- `Backend/services/pay_rates.py` — salary rates as a list («Щ»): dated amounts, a rate per post, a personal rate, and the one function that prices a day — `load_pricing`, `Pricing.rate_for`, `list_rates`, `set_personal`, `withdraw_personal`
- `Backend/services/pay_sheet.py` — «Ж-6»: one person's pay over a period, a line per worked day — priced live as the workbook prices it, rounded per day, the receipt's frozen rate beside the live one, the run row and the journal line — `collect`, `build`, `record`, `file_name`
- `Backend/services/payments.py` — which worked days are paid, and settling the ones that are not; a void is a status, the receipt stays listed («Ш-6») — each day at the rate in force that day, the frozen rate per receipt line, the one-off override — `worker_payments`, `pay_days`, `month_grid`, `period_grid`, `void_payout`
- `Backend/services/photo_service.py` — decoding, cropping and storing a worker's photograph
- `Backend/services/post_roles.py` — a post's trade group and sticker series, read from the post dictionary — `post_trades`, `post_trade`, `print_role_of`
- `Backend/services/period_daybook.py` — «Ж-6»: «Явка і виробіток» for a period, the one-day merge looped over the days, the days with no handed-in statement listed — `collect`, `build`, `file_name`
- `Backend/services/presence.py` — «ХК-6»: a person's day from the door's events — first in, last out, the breaks in force, the net — recomputed as a target into the days table; the tab's day with the settled mark beside, the unknown persons, the dossier's days, the Hik card's line, the 00:25 job — `compute_day`, `recompute_days`, `recompute_range`, `day_board`, `worker_days`, `door_summary`, `nightly_recompute`
- `Backend/services/presence_export.py` — «ХК-6»: the «Прохідна» workbook, one row per person per day, ≤ 92 days, safe strings, built off the loop — `workbook`, `collect`, `file_name`
- `Backend/services/print_agent_service.py` — the server half of a station's print agent: enrol, dispatch, poll, ack — `dispatch`, `wait_for_jobs`, `probe_agent_printer`
- `Backend/services/printer_admin_service.py` — the printer cards, the rolls, and which label goes to which machine — `create_printer`, `create_network_printer`, `check_network_address`, `update_printer`, `assign_label_kind`
- `Backend/services/printer_service.py` — the print queue, the drain task per printer, and the write to the device — `submit_mobile_print_job`, `send_to_hardware`, `queue_test_print`, the network transport `send_to_network` / `query_condition_network` / `network_probe`
- `Backend/services/productivity.py` — «У-3»: productivity over a range, per person × stage family, and one person's card with the days — `people`, `person`, `sheet_rows`, `person_sheet_rows`
- `Backend/services/production_charts.py` — «КЯ-6»: every series of «Графіки» for one period, counts aggregated in SQL by day — output by stage, norm % per person, defects by reason and by producer, refusals from the seven-day counters (until «КЯ-6b»), the tempo per article per week, reworks per week — `charts`
- `Backend/services/production_reads.py` — the floor read-only: the board, the reconciliation, one person's day, the racks by age, one pack's history, whose defect it is, the tempo — `dashboard`, `rack_ages`, `rack_units`, `unit_timeline`, `defects_made`, `defects_made_by`
- `Backend/services/production_service.py` — the floor's writes: units, scans, bindings, defects, tables; a scan credited to somebody else by hand, with its row, the journal line and the people it may go to («КЯ-4»); a test pack deleted — `create_units`, `record_scan`, `bind_worker`, `tables_for`, the defect found at a work table `record_floor_defect` («КЯ-1»), the table freed by badge `release_by_badge` («КЯ-7»), `recredit_event`, `creditable_people`, a test pack deleted for good `delete_test_unit` («КЯ-8»)
- `Backend/services/radio_service.py` — talking to the music daemon about the station and the volume
- `Backend/services/retention_job.py` — «Ш-5»: the 03:10 pass, every kind purged by its window, «назавжди» skipped, one journal line for the business kinds — `apply_retention_windows`
- `Backend/services/retention_windows.py` — «Ш-5»: how long each kind of record is kept, a row per choice, «назавжди» a value, rank 5 and up; the registry with one predicate per kind for its count and its purge — `RETENTION_KINDS`, `effective_windows`, `as_payload`, `preview`, `set_windows`
- `Backend/services/role_service.py` — the permission bundles themselves, and who may edit one — `create_role`, `update_role`, `list_roles`
- `Backend/services/scheduler_service.py` — every background job, registered and guarded in one place — `start_scheduler`, `job_guard`
- `Backend/services/own_shift.py` — «Х-10»: the one rule for which shift a self-mark or a manager's override lands in — create closed, write into closed, collapse a draft of untouched prefills, or the per-date management shift — `target_shift_for`, `management_shift`, `crew_count`
- `Backend/services/self_attendance.py` — marking one's own day, and who is allowed to — `may_mark_self`; where the switch starts by post and the repair for the cards before it («Ч-1», run by hand through `scripts/apply_self_mark_defaults.py`) — `SELF_MARK_DEFAULT_POSTS`, `default_can_mark_self`, `follow_post_default`, `cards_below_post_default`, `apply_post_defaults`; HR never marks herself, by bundle or by post (16.10.2026) — `SELF_MARK_EXCLUDED_ROLES`, `SELF_MARK_EXCLUDED_POSTS`, `self_mark_is_offered`
- `Backend/services/self_mark_repair.py` — closing the drafts «ДФ-1» left behind, run by hand through `scripts/repair_self_marked_drafts.py` — `plan_repair`, `apply_repair`
- `Backend/services/self_production.py` — what a person may see about their own scanned day — `own_production`
- `Backend/services/self_profile.py` — what a person may change about their own account — `own_profile`
- `Backend/services/shared_accesses.py` — «И-5b»: the registry of the plant's shared credentials — names, kinds, the responsible person, holders and dates, never a secret; every write journaled «Доступи»; the Workspace account address and «Змінити» («И-5c») — `registry`, `create_access`, `update_access`, `add_holder`, `close_holder`, `mark_rotated`
- `Backend/services/workspace_admin.py` — «И-5c»: the Google Workspace Directory call behind the checklist — a shared mailbox's new password, signed out, by a separate service account as a dedicated admin whose role Google scopes to the OU «Спільні скриньки» («И-5c-fix»); a person's own address refused before any client, the target read back first, every refusal typed, nothing logged — `rotate`, `ready`, `console_url`, `WorkspaceRefusalError`
- `Backend/services/spec_order.py` — the canonical order of people: post, then surname, then id
- `Backend/services/station_pin.py` — the table password: setting it, and signing in with it
- `Backend/services/worker_badges.py` — «Т-1»: printing a badge, revoking it, and seating its holder at a table — `issue_badge`, `issue_for_own_people`, `revoke_badge`, `authenticate_badge`, `badge_state`
- `Backend/services/station_commands.py` — «Перезапустити екран» and «Перезавантажити ПК»: the in-memory box beside the print queue, the refusals, the journal on the press and the answer — `send`, `take`, `answer`, `status_of`
- `Backend/services/station_pages.py` — «О-4b» door 2: the PC station page's beat in Redis (`pc:<id>`, `pc:addr:<ip>`, `pc:<id>:command`), the page matched to its PC row by address, and the move it takes on its next beat; the page with no table yet, seated from «Пристрої» («О-4c») — `beat`, `beat_unseated`, `record_beat`, `read_pages`, `match`, `page_at`, `send_move`
- `Backend/services/station_watch.py` — the minute pulse's check for a station PC or a table tablet silent in shift hours, told once per silence — `watch_stations`, `in_watch_hours`
- `Backend/services/station_tablets.py` — «Т-2b»: the table tablet's beat, its row on «Пристрої», «не заряджається», and the two acts it does for itself, carried on the beat's answer — `record_beat`, `list_tablets`, `send`, `answer`, `command_waiting`, `forget_tablet`
- `Backend/services/station_touches.py` — «Т-6a»: the pilot's two numbers per table and Kyiv day in Redis — touches the station page counted, carried on both beats, and opens from a phone — `add_touches`, `add_phone_open`, `read_today`, `read_days`
- `Backend/services/pilot_meter.py` — «СК-3»: the pilot's instrument — a tablet's bursts and beats in Redis for a day, read as the last ten scans, the charge from first to last and the beats missed — `clean_bursts`, `record`, `read`, `summarise_bursts`, `summarise_beats`, `missed_in`, `forget`
- `Backend/services/scan_refusals.py` — «СК-2»: the scans a table turned away, counted per table and class in Redis for a week; «КЯ-2»: each one also kept for good in its own table and read by period, person and pack — `classify`, `count`, `read`, `readable`, `for_day`, `keep`, `period`, `person_summary`, `sheet`, `unit_rows`
- `Backend/services/power_watch.py` — new power said out loud: the minute census of rank ≥ 4 and the watched keys, and the acts told by their writers — `census`, `gains`, `announce`, `audience`
- `Backend/services/stats_service.py` — a worker's own summary for a day
- `Backend/services/stealth_expiry.py` — the nightly pass that expires a hide-until date
- `Backend/services/stock_prediction.py` — the nightly stock forecast (a transfer leg is not consumption; a return nets against the issues) — `weekly_consumption`, `analyze_stock_and_predict`
- `Backend/services/telegram_service.py` — every message the plant sends over Telegram — `send_message`, `management_chat_ids`
- `Backend/services/trainee_promotions.py` — finished trial periods, and how a promotion is resolved — `resolve_promotion` (promote, fail, extend), `may_end_a_trial`, `may_extend_on_tablet`, `end_stage_now`
- `Backend/services/trainee_stage.py` — the one count of a trial stage the night and three screens read («Э») — `finished_stages_query`, `progress_of`, `trial_progress`
- `Backend/services/ui_settings.py` — one person's own screen preferences
- `Backend/services/unexported_shifts.py` — the 03:00 reminder to the supervisors about old days that never reached a report; deletes nothing («Ш-1») — `remind_unexported_shifts`, `UNEXPORTED_REMINDER_DAYS`
- `Backend/services/unit_labels.py` — queueing the unit QR label for each serial just minted — `queue_unit_labels`
- `Backend/services/vault_backup.py` — «И-5a», «В-32»: the code of the compose sidecar that alone reads the vault — a consistent copy of «Сховище паролів (Vaultwarden)» from its read-only volume (sqlite's online backup of the WAL database, the signing key, the config, the attached files), proved by SQLite's integrity check and sealed to the standby's public key before a byte reaches a disk, and signed with the sidecar's own key (`sign.pub` beside the copies, «И-5a-fix-2»): the 02:20 night (`.full.enc` + `.core.enc` + their `.sig` + meta, 7 days), the on-demand copy for the standby's bundle (`--seal-now --core`) — `write_vault_tar`, `seal_copy`, `publish_sign_key`, `prune`, `daemon`, `read_meta`, `vault_present`
- `Backend/services/view_as_service.py` — entering and leaving the read-only view-as-another mode
- `Backend/services/warehouse_service.py` — materials, their movements, the warehouses and «Рухи», and the bill of materials; every movement is handed to the writer below — `process_transaction` (IN/OUT/RETURN, who took it), `record_transfer`, `list_warehouses`, `create_warehouse`, `update_warehouse` (no delete), `warehouse_people`, `history`, `ledger_rows` (= `ledger_read` as plain tuples + the pure `shape_ledger`, which the file runs in its worker thread)
- `Backend/services/warehouse_ledger.py` — «Ж-4a»: the one writer of the stock — the total and one shelf moved in SQL with the balance test, the material row locked first, the ledger row naming the warehouse, the author and the counterparty — `apply`, `transfer`, `usable_warehouse`, `default_warehouse_id`, `announce`, `totals_mismatch`
- `Backend/services/warehouse_export.py` — «Ж-4a»: «Склад» as a workbook for a period — «Залишки» (a column per warehouse and the total) and «Рухи»; 92 days and the 200 000-row cap answered 413 before a row is loaded — `collect`, `build`, `workbook`, `file_name`
- `Backend/services/work_breaks.py` — «ХК-7»: the plant's breaks as dated rows, added and retired from today on, never edited or deleted, each act journalled and today's days recomputed — `list_breaks`, `add_break`, `retire_break`, `days_label`
- `Backend/services/scan_write_off.py` — «У-7»: the assembly scan writes its pack's components off the default warehouse's shelf, through the writer, behind the warehouse switch, and the days it did — `write_off_unit`, `auto_spend_on`, `set_auto_spend`, `write_off_days`
- `Backend/services/worked_days.py` — which days a person worked, priced by the post they held that day — `days_from_marks`
- `Backend/services/worker_journal.py` — the journal on a person's own dossier, kept for all time — `record`, `worker_journal`
- `Backend/services/post_requests.py` — «Запросити видалення»: a post retired by request below rank 5, and the answer — `open_request`, `decide_request`, `list_requests`
- `Backend/services/worker_requests.py` — the worker's own requests: pay me, raise me, this day is wrong
- `Backend/services/workplace_qr.py` — the sheet and the single card of table QR codes — `render_qr_sheet`, `render_qr_card`
- `Backend/services/ws_manager.py` — the socket manager: QR sessions, print grants, topic pushes — `ConnectionManager`

## Backend — core (`Backend/core/`)

Most of this folder is pure by design: no database and no input or output, so
it can be tested as arithmetic and called from anywhere without a session.

- `Backend/core/backup_crypto.py` — pure: authenticated encryption for the nightly dump
- `Backend/core/battery_article.py` — pure: composing and parsing an article name, and the name rule — `compose`, `parse`, `normalise_name`, `name_problem`, `by_the_scheme`
- `Backend/core/battery_layers.py` — pure: which layer each mesh node belongs to (exact name → family word → «Інше», «Ж-2c») — `classify`, `family_layer`
- `Backend/core/badges.py` — pure: the badge's code — twenty-five random digits, reading a scan, the stored hash — `new_badge_code`, `badge_code_from_scan`, `badge_hash`
- `Backend/core/boxes.py` — pure: splitting an order into box-label runs
- `Backend/core/credit.py` — pure «КЯ-3»: the net credit rule every count reads — a pack's first scan of a stage +1, a pass-through 0, the faulty stage redone +1, a defect −1 to its maker on the day it was found — `pack_lines`, `credit_lines`, `net_by_task`, `charged_scan`, and the find times a scan's −1s land on `debit_times`
- `Backend/core/crud.py` — the shared print-log writes and worker lookups — `create_print_log`
- `Backend/core/defects.py` — pure: the defect stages, validating what a station sends, and which scan made a defect — `producer_stage`
- `Backend/core/devices.py` — pure: what a PC's device list may become, the key a device is recognised by, and the kind the kernel's words allow — `clean_devices`, `device_key`, `classify`, `inventory_hash`
- `Backend/core/door_events.py` — pure: «ХК-6», the one field table the portal's event records are read through (unverified until the guide), the images stripped and the 4 KB ceiling, the webhook's HMAC over `timestamp.body`, the handshake's derived key and its format rules, the header names, the import's header table — `FIELD_MAP`, `parse_portal_event`, `signature_ok`, `handshake_ok`, `import_columns`, `SIGNATURE_HEADER`
- `Backend/core/e2e_two_factor.py` — «CI-2»: the switch E2E_2FA_TO_LOG (`SWITCH_ENV`), the browser-flow stack's Telegram and nowhere else's — the 2FA confirm token goes to the backend log under the switch; the backend refuses to start with it under `COOKIE_SECURE=true`, a bot token, `APP_ENV=production` or quarantine — `requested`, `refusal`, `enabled`, `check_at_startup`, `deliver`
- `Backend/core/errors.py` — pure: the domain exceptions, translated to HTTP in one place — `NotFoundError`, `ConflictError`, `ForbiddenError`
- `Backend/core/glb.py` — pure: reading and writing binary glTF with the standard library, and the JSON chunk alone off a file on disk — `read_glb`, `read_glb_json`, `write_glb`
- `Backend/core/hik_codes.py` — pure: «ХК-1», the portal identifier, E + the worker's id, and reading it back, the name as the portal's two fields (surname, given name; the patronymic dropped), the seven mirror states — `code_for`, `worker_id_of`, `split_name`, `joined`, `STATUSES`
- `Backend/core/http.py` — the one outbound HTTP client the whole backend shares
- `Backend/core/image_formats.py` — pure: «M2-25», the three formats Pillow may decode when the bytes came from a client (JPEG, PNG, WebP), passed as `formats=` by the photo validator and the GLB texture reader, with the docstring that says why (pillow 12.3.0's eight advisories, which rembg's `pillow<13` kept until 2.0.86) — `CLIENT_IMAGE_FORMATS`
- `Backend/core/journal_policy.py` — pure: which journal entries are cosmetic — a class behind the generated column on the action journal, no longer a purge («Ш-1») — `COSMETIC_ACTIONS`, `KEEP_FOREVER_SQL`
- `Backend/core/log_context.py` — pure: the correlation tag carried through one request or job
- `Backend/core/logger.py` — the shared rotating-file and console logger
- `Backend/core/material_looks.py` — pure: repairing the materials a CAD exporter renders wrong — `apply_looks`, `split_by_layer`
- `Backend/core/model_passes.py` — pure: the server's seven compression passes, copied from `scripts/model-pipeline/prepare.sh` with its pinned tool and its ban list — `PASSES`, `BANNED`, `STEP_LABELS_UK`
- `Backend/core/money.py` — pure: «Ж-1d», a sum written the way the site writes it, «4 320 ₴», for the sentences the server composes — `hryvnia`, `rate_pair`
- `Backend/core/netpolicy.py` — pure: whether a request came from the factory network — `require_factory_lan`
- `Backend/core/origin.py` — the CORS list and the refusal of a write made by a page of another site — `foreign_origin`, `CORS_ORIGINS`
- `Backend/core/eta.py` — pure: an order's bar by stage weights and its date from each article's standard time and the queue ahead — `weighted_percent`, `passed`, `standard_time`, `estimate_queue`, `working_day_after`
- `Backend/core/label_layout_registry.py` — the printing version of every saved label layout, cached for the print path with the printer registry's floor — `refresh_label_layouts`, `active_layout`
- `Backend/core/tempo.py` — pure: a day's scans cut into runs, the median between them and the breaks it cuts out — `person_tempo`, `marked_intervals`, `summarise`
- `Backend/core/norms.py` — pure: percent of norm, over-norm units, the bonus, the clock to the norm and the day in segments — `percent_of_norm`, `over_norm_units`, `norm_clock`
- `Backend/core/notification_kinds.py` — pure: every notification kind, and which may be muted
- `Backend/core/observability.py` — wiring error reporting for the backend
- `Backend/core/output.py` — pure: two foremen's books consolidated into one figure — `consolidate_output`
- `Backend/core/passwords.py` — pure: hashing and verifying a management password — `hash_secret`, `verify_secret`, `verify_and_upgrade_secret`
- `Backend/core/permissions.py` — pure: the permission enum and its Ukrainian labels — `Permission`; the «Права» tab's groups, what each right needs and the post conditions in words («Ч-2», «Ч-3») — `PERMISSION_GROUPS`, `PERMISSION_REQUIRES`, `PERMISSION_CONDITIONS`, `CARD_FLAGS`
- `Backend/core/plural.py` — pure: the Ukrainian count form of a number — `plural`
- `Backend/core/post_groups.py` — pure: the four trades and management a post belongs to, their names, and a senior's trade by group and rank («Л-2a») — `POST_GROUP_LABELS`, `group_label`, `MANAGEMENT_GROUP`, `trade_group_of`, `trade_of`
- `Backend/core/print_roles.py` — pure: which sticker series a post suggests — `print_role_for`, `production_role_for`
- `Backend/core/printer_condition.py` — pure: a printer status code turned into a Ukrainian sentence
- `Backend/core/printer_registry.py` — the printers and label kinds as data, with the image's floor under them — `refresh_printers`, `printer_for_kind`
- `Backend/core/quarantine.py` — «И-2a»: `QUARANTINE=1`, a backend that reads and answers and sends nothing (the standby, a laptop with the plant's `.env`) — `is_quarantined`, `refuse_in_quarantine`, `QuarantineRefusalError`, `QUARANTINE_BANNER`
- `Backend/core/ratelimit.py` — the rate buckets, keyed by address or by whatever a route names — `RateLimit`, `client_ip`
- `Backend/core/redis_client.py` — the shared Redis client, its connect bounded to 2 s so a Redis that is down fails fast
- `Backend/core/role_registry.py` — the permission bundles as data, with the builtin set as the floor — `refresh_roles`, `BUILTIN_ROLES`
- `Backend/core/schemas.py` — the request and response models, and the post label formatter — `post_label`
- `Backend/core/security.py` — the cookie, the token, the kiosk, and the permission dependency — `get_current_user`, `create_session_token`, `RequirePermission`, `RequireProgrammer`
- `Backend/core/serials.py` — pure: minting and checking the ten-digit serial with its check digit — `mint_serial`, `serial_is_wellformed`
- `Backend/core/sessions.py` — a person's signed-in devices, and revoking them — `open_session`, `revoke_others`
- `Backend/core/spec_registry.py` — the post dictionary cache: label, group, base bundle, trainee next posts — `refresh_specs`, `spec_facts`, `spec_label`
- `Backend/core/stealth.py` — «И-6j»: the stealth gate in one place — the mask word, who sees a hidden person (rank ≥ 5), and a table occupant as a hall screen names him (the person himself and a supervisor read the name; everybody else «приховано», the id kept) — `HIDDEN_NAME`, `sees_hidden`, `is_masked_for`, `mask_person`
- `Backend/core/timesheet.py` — pure: several foremen's rows consolidated into the one that pays, by the director's rule — `consolidate_attendance`, `MergeRule`
- `Backend/core/timeutils.py` — pure: Kyiv-aware time, and nothing naive — `now_kyiv`, `today_kyiv`
- `Backend/core/vault_seal.py` — «В-32», pure: sealing a stream to an X25519 public key (ephemeral ECDH, HKDF-SHA256, chunked AES-256-GCM with a final flag) and opening it with the private one; «И-5a-fix-2»: the sidecar's Ed25519 signature beside each copy (over the file's sha256 and its name) and the key's 16-hex fingerprint; stdlib and the cryptography package only, copied byte for byte to `scripts/standby/vault_seal.py`; the CLI makes the standby's pair, verifies, prints the fingerprint — `seal_stream`, `open_stream`, `keygen`, `load_public`, `load_private`, `key_id`, `ensure_sign_key`, `sign_file`, `verify_file`, `fingerprint`
- `Backend/core/trainee_policy.py` — pure: when a trial is over, and which post it may end on — `promotion_refusal`
- `Backend/core/urlfetch.py` — «Ж-4d»: the one place the server fetches a link a person typed, behind the SSRF guard — every resolved address checked (loopback, private, link-local and 169.254.169.254, unique-local, reserved, the IPv4 inside a mapped address) before connecting and after each of at most three redirects, the connection to the checked address with the Host header and SNI carrying the name, 1 MiB / 5 MiB counted on the bytes, ten seconds in all, `html.parser` for the title, the description and the photo, never a price — `fetch_page_info`, `fetch_image`, `address_refused`, `parse_page`
- `Backend/core/worker_status.py` — pure: the one status a card shows, derived from the archive fields

## Backend — the station agent (`Backend/station_agent/`)

Copied to a table's PC alone; standard library only; never imported by the server.

- `Backend/station_agent/agent.py` — the table PC's side: reports the PC and every USB device and display on it, prints the jobs by serial, runs the two acts the site may ask — `Inventory`, `Station.poll_once`, `Station.command`, `Device.write`

## The CI gates (`scripts/ci/`)

One script per gate of `.github/workflows/pr.yml`, run from the repo root inside a throwaway container on the plant runner that cloned the commit itself (`docs/ci.md`, «The gates on the plant runner»). `CI_STRICT=1` everywhere but `main` makes the coverage floor and the audits blocking.

- `scripts/ci/secrets.sh` — `check_committed_secrets.py` on the depth-1 clone
- `scripts/ci/language.sh` — `check_comment_language.py`; on a `main` push also `check_changes_entry.py` against the commit before it
- `scripts/ci/frontend.sh` — npm ci, `tsc -b --force`, eslint, prettier, vitest (with the coverage floor when strict), the build, npm audit
- `scripts/ci/backend.sh` — requirements sync, the font and the Postgres 15 client, pip install, ruff, mypy, alembic, pytest, the stock-totals gate, the migration-repair, backup-restore and DB-roles checks, pip-audit; `DATABASE_URL` / `REDIS_URL` name the run's own containers

## The warm standby (`scripts/standby/`)

Bash on the second box and one file on the primary («И-2b»); `install.md` and `install-primary.md` set them up. Pinned by `Backend/tests/test_standby_scripts.py`. The owner's page for the day it is needed is `docs/failover-runbook.md` (Ukrainian); the design is `docs/backups.md`, «The second machine (И-2)».

- `scripts/standby/serve.sh` — the primary's side, named by one `authorized_keys` line: five read-only verbs, everything else refused — `dump`, `counts`, `bundle`, `image-ids`, `images`
- `scripts/standby/lib.sh` — what the three standby scripts share: the steps and their failure line, the lock, the copy of one stamp (dump, counts, bundle), the two judges, the seal, the restore, the password vault's restore with its never-older stamp and the stale-copy warning («И-5a-fix-2b»), the roles, the row check, Telegram and the ping — `begin`, `fail`, `take_lock`, `use_copy`, `judge_bundle`, `judge_stack`, `seal`, `restore_copy`, `restore_vault`, `vault_stale_words`, `apply_roles`, `check_counts`, `tell`, `prune_copies`
- `scripts/standby/pull.sh` — the hourly and nightly copy: images when they changed, the bundle listed and its compose judged before the copy is written, the sealed dump, the counts, retention of the three files together
- `scripts/standby/rehearse.sh` — the nightly proof: the newest copy restored and its compose judged, the stack started in quarantine under the box's own override, `/health` read, the report sent
- `scripts/standby/vault_seal.py` — «И-5a-fix-2»: a byte-identical copy of `Backend/core/vault_seal.py`, run by the box's own `python3` to verify a vault copy's signature against the pinned `vault_sign.pub` and open it — the key never meets an image of the primary's (the test holds the two files equal)
- `scripts/standby/failover.sh` — the standby becomes the plant: refuses while the primary answers, restores, judges the copy's compose, takes the address, starts db/redis/backend/frontend and waits, then the rest and names each one's state; `--break-in` rotates `JWT_SECRET_KEY`, blanks the bot token and the Drive token, starts no bot and sends no Telegram — `rotate_after_break_in`
- `scripts/standby/check_bundle.py` — «И-2d»: the bundle's tar listed before it is unpacked — only regular files and directories under `serve.sh`'s names, no special bits, under 64 MB; the vault's copy checked against its meta's sha256, listed, rebuilt, and counted after opening («В-32»); the name its signature covers bound to the meta's file, and that name's stamp given back for the never-older check («И-5a-fix-2b») — `check`, `check_vault_sealed`, `vault_signed_stamp`, `vault_counts`
- `scripts/standby/check_compose.py` — «И-2d»: the rendered compose file against an allowlist (no privileged, no host namespace, no capability, no bind outside the stack, `/dev` read-only, loopback ports but the three public) and, in `--quarantine`, the override's contract — `judge`; pinned by `Backend/tests/test_check_compose.py`
- `docker-compose.standby.yml` — the rehearsal's quarantine override; lives in the standby's own `~/standby/`, never in the bundle

# Roadmap — improvement program of 03.09.2026

The owner's brain-dump («Prometeya Improvements») decoded into four batches. One line per
item; the status column is updated **in the same commit** as the change it describes, so this
file is always the live state of the program. Statuses: `planned` → `in progress` → `on dev` →
`deployed`.

Global rule for the whole program: roles/specializations and every enum-like value stored in
the database are English codes only; Ukrainian stays in the UI layer (see
docs/language-policy.md).

## Batch Е — fixes & quick wins

| Item | What | Status | Date |
|---|---|---|---|
| Е1 | Sound: versioned slot/gong URLs (stale-playback bug), ▶ disabled while voicing, ffmpeg label | on dev | 03.09.2026 |
| Е2 | «Статуси бригадирів»: capability-driven filter (seniors appear, incl. /tv — owner OK), `?date=` | on dev | 03.09.2026 |
| Е3 | Archive: «Видалити назавжди» button behind `delete_workers` | on dev | 03.09.2026 |
| Е4 | Defect reasons: hard delete behind `manage_system` with typed confirmation | on dev | 03.09.2026 |
| Е5 | Migration A: English spec codes + single `trainee` post merge, `label_uk`, spec registry | on dev | 03.09.2026 |
| Е6 | Migration B: internship/employment dates, always-ask promotions, force-complete hook | on dev | 03.09.2026 |
| Е7 | Migration C: per-worker journal (2-month retention), 24 h attendance-history window | on dev | 03.09.2026 |
| Е8 | Migration D: worker cabinet tabs, «Оплата» tab, payout/raise/dispute requests | on dev | 03.09.2026 |
| Е9 | HR «Оплати» tab (renders existing PaymentsTab behind `export_salary`) | on dev | 03.09.2026 |

## Batch Ж — catalog / warehouse / orders / exports

| Item | What | Status | Date |
|---|---|---|---|
| Ж-0 | Permissions `manage_orders` / `approve_orders` + seed | on dev | 04.09.2026 |
| Ж-1 | Battery constructor: article compose/parse, cells + components directories, config fields, bonus rates | planned | |
| Ж-2 | Photos/3D: `catalog_media` (bytea + version), model-viewer wrapper (plain GLB) | planned | |
| Ж-3 | Generic xlsx importer with dry-run diff report | planned | |
| Ж-4 | Multi-warehouse: warehouses, per-warehouse stocks, RETURN/TRANSFER, history, export, URL fetch | planned | |
| Ж-5 | Orders: state machine, external `/orders` page, control-panel approval tab | planned | |
| Ж-6 | Period exports + per-person export behind `export_salary` | planned | |
| Ж-7 | Remarks journal + Excel export | planned | |

## Batch З — QR production pilot

| Item | What | Status | Date |
|---|---|---|---|
| З-0 | Printer verification day: QR label path decision (bitmap / native / spec printer) | planned | |
| З-1 | Migration: workplaces, bindings, battery_units, stage_events, `is_current` order, permissions | planned | |
| З-2 | `unit_qr` label kind + serial print flow + table QR sheets | planned | |
| З-3 | WS topics (signal-only) + `useStationChannel` | planned | |
| З-4 | Production router/service: units, scan, test-result, bind, station/dashboard reads | planned | |
| З-5 | Phone binding `/w/:code` + conflict UX; phase 2: station login by personal password | planned | |
| З-6 | Station pages `/station/:code` (assembly / weld / solder / test layouts) | planned | |
| З-7 | Percent-norm engine (configurable bonus threshold, default 105 — owner decides during pilot) | planned | |
| З-8 | ProductionPanel replaces OutputPanel; PersonCard scan sub-view; reconciliation view | planned | |
| З-9 | Pilot hardware: stations, scanners, table QRs, printer routing | planned | |
| З-10 | Dual-run rollout + reconciliation exit criterion | planned | |

## Batch И — infrastructure

| Item | What | Status | Date |
|---|---|---|---|
| И-1 | «Система» tab (programmer-only), kiosk-password card moves there | planned | |
| И-2 | Warm local standby + failover runbook + guided DB export/import + cloud checklist | planned | |
| И-3 | Bluetooth speakers: host bt-agent, hardened pairing, sink routing | planned | |
| И-4 | Instructions KB: models, admin tab, both navigation prototypes, station embed | planned | |
| И-5 | Vaultwarden + offboarding checklist engine | planned | |
| И-6 | Personnel distribution canvas (rank-6 only) | planned | |

## Cross-cutting

| Item | What | Status | Date |
|---|---|---|---|
| M2 | Full site audit (security scan, code review, Lighthouse mobile/SEO) — after Е, re-run before И ships | in progress | 03.09.2026 |
| M2-1 | Audit fix: real robots.txt (Disallow all — internal ERP must not be indexed) | on dev | 03.09.2026 |
| M2-2 | Audit fix: print-agent URL moved to env (`PRINT_AGENT_URL`, default unchanged) | on dev | 03.09.2026 |
| M2-3 | Code review of dev vs main: 23 findings confirmed, 1 refuted — the fixes are M2-4…M2-10 | on dev | 04.09.2026 |
| M2-4 | Audit fix: a card owed wages cannot be hard-deleted, and the confirm text says what the delete really does | on dev | 04.09.2026 |
| M2-5 | Audit fix: the per-worker journal splits a card save by audience, so pay-gated facts stop reaching foremen | on dev | 04.09.2026 |
| M2-6 | Audit fix: person-typed text escaped in every HTML Telegram message (18 sites, 8 files) | on dev | 04.09.2026 |
| M2-7 | Audit fix: Migration A stops repricing historic days, keeps `label_uk` on downgrade, repoints `chosen_spec` | on dev | 04.09.2026 |
| M2-8 | Audit fix: the cabinet uses Kyiv's day, repeats the server's refusal, and can dispute a day with no row | on dev | 04.09.2026 |
| M2-9 | Audit fix: the ask limit is keyed to the person, not to the plant's one NAT address; disputes bounded by the employment start | on dev | 04.09.2026 |
| M2-10 | Audit fix: Ukrainian counts agree with their number (`core/plural.py`) | on dev | 04.09.2026 |
| M2-11 | Security scan (Opus, 13 components, two adversarial voters per finding): 30 confirmed, 11 refuted — 6 of the 30 were already closed by M2-4…M2-10 | on dev | 04.09.2026 |
| M2-12 | Scan fix: the offline replay honours the roster for attendance **and** output — either could be written for any worker id | on dev | 04.09.2026 |
| M2-13 | Scan fix: the uncropped photo source goes through the rank ladder its three siblings enforce | on dev | 04.09.2026 |
| M2-14 | Scan fix: `/print/mobile`, `/print/battery`, `/print/trainee` carry the shared `label_print` rate limit | on dev | 04.09.2026 |
| M2-15 | Scan fix: photo upload refuses a decompression bomb by pixel count instead of exhausting memory | on dev | 04.09.2026 |
| M2-16 | Scan fix: Sentry no longer captures exception frame locals — the backup passphrase and PGPASSWORD were leaving with every backup failure | on dev | 04.09.2026 |
| M2-17 | Scan finding — **owner decision**: Google Drive refresh token and service-account key remain in git history (private repo, files since gitignored). Rotating them is a production action | planned | |
| M2-18 | Scan finding — **owner decision**: a promoted manager's first password and their Telegram binding are both issued from one unauthenticated request keyed only on a phone number | planned | |
| M2-19 | Scan findings still unassigned: HR→rank-6 escalation, payroll-number enumeration with lockout, two state-changing GETs, tablet socket takeover, contacts in the workers export, printer device path, host `/dev` mount | planned | |
| M3 | This document | on dev | 03.09.2026 |

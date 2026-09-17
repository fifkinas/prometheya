import type {
    DashboardPerson,
    DefectShelfUnit,
    ForemanLine,
    ProductionDashboard,
    ReconciliationRow,
    ScanEvent,
} from '@/api/production.api';

/**
 * Payloads for the «Виробництво» panel's tests, shaped exactly as the zod
 * schemas parse them. Built with overrides so each test states only the field
 * it is about.
 */

export const DAY = '2026-09-11';

export const emptyDashboard = (over: Partial<ProductionDashboard> = {}): ProductionDashboard => ({
    date: DAY,
    current_battery: null,
    wip: [],
    ready_today: [],
    defect_shelf: [],
    people: [],
    unattributed: 0,
    ...over,
});

export const person = (over: Partial<DashboardPerson> = {}): DashboardPerson => ({
    worker_id: 1,
    full_name: 'Коваль Марія',
    post_label: 'Зварник',
    photo_version: null,
    workplace_code: 'weld_1',
    counts: { assembled: 0, welded: 12, soldered: 0, tested_ok: 0, tested_defect: 0 },
    last_scan_at: '2026-09-11T09:40:00Z',
    norm: { percent: 80, without_norm: 0 },
    ...over,
});

export const shelfUnit = (over: Partial<DefectShelfUnit> = {}): DefectShelfUnit => ({
    id: 17,
    serial: '0000000125',
    battery_id: 3,
    battery_name: 'ПА-48',
    current_stage: 'defect',
    rework_pass: 0,
    defect_reason: 'Непропай',
    defect_stage: 'Паяння',
    created_at: '2026-09-11T05:00:00Z',
    defect_at: '2026-09-11T08:30:00Z',
    found_by_name: 'Петренко Петро',
    ...over,
});

export const reconRow = (over: Partial<ReconciliationRow> = {}): ReconciliationRow => ({
    worker_id: 1,
    full_name: 'Коваль Марія',
    battery_name: 'ПА-48',
    task: 'welding',
    scanned: 10,
    foreman: 10,
    delta: 0,
    ...over,
});

export const foremanLine = (over: Partial<ForemanLine> = {}): ForemanLine => ({
    id: 500,
    shift_id: 40,
    foreman_name: 'Петренко Петро',
    battery_name: 'ПА-48',
    task: 'welding',
    amount: 10,
    time_period: 'MORNING',
    is_defect: false,
    defect_reason: null,
    ...over,
});

export const scanEvent = (over: Partial<ScanEvent> = {}): ScanEvent => ({
    id: 900,
    serial: '0000000125',
    battery_name: 'ПА-48',
    stage: 'welded',
    pass_no: 1,
    worker_id: 1,
    worker_name: 'Коваль Марія',
    workplace_code: 'weld_1',
    // 08:12 in Kyiv: September is UTC+3.
    scanned_at: '2026-09-11T05:12:00Z',
    source: 'station',
    defect_reason: null,
    defect_stage: null,
    ...over,
});

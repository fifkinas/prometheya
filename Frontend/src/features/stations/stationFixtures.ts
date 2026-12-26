import { QueryClient } from '@tanstack/react-query';

import type { EventStage, ScanResult, StationView, Workplace } from '@/api/production.api';

/**
 * Test data for the station screens, in the contract's shapes.
 *
 * Imported by the station tests only; nothing in the app reaches it, so it
 * never enters a bundle.
 */

export function makeQueryClient(): QueryClient {
    return new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
}

export function makeStationView(
    workplace: Partial<Workplace> = {},
    over: Partial<StationView> = {},
): StationView {
    const table: Workplace = {
        id: 3,
        code: 'weld_1',
        station_kind: 'welding',
        label_uk: 'Зварювання 1',
        is_active: true,
        first_on_at: null,
        can_delete: false,
        allowed_posts: null,
        ...workplace,
    };
    return {
        workplace: table,
        allowed_posts_labels: [],
        // The server answers the table's own kind whenever it has one, so the
        // fixture follows the table rather than carrying a second literal that
        // a case with `station_kind: null` would silently contradict. A case
        // about a bound person at a kind-less bench passes it through `over`.
        effective_kind: table.station_kind,
        qr_base_url: 'https://svarog.net.ua',
        binding: null,
        plan: null,
        norm_clock: null,
        current_battery: null,
        today: {
            printed: 41,
            assembled: 0,
            welded: 13,
            soldered: 0,
            tested_ok: 0,
            tested_defect: 0,
        },
        last_scan: null,
        // A welding table has no printer line at all («М-5»): only assembly
        // prints unit labels. An assembly case passes its own through `over`.
        printer: null,
        tablet_command_waiting: false,
        ...over,
    };
}

export function makeScanResult(serial: string, stage: EventStage = 'welded'): ScanResult {
    return {
        unit: {
            id: 17,
            serial,
            battery_id: 7,
            battery_name: '13S4P Ebike',
            current_stage: stage === 'tested_defect' ? 'defect' : 'welded',
            rework_pass: 0,
            defect_reason: null,
            defect_stage: null,
            created_at: '2026-09-11T06:02:11+00:00',
        },
        event: {
            id: 101,
            serial,
            battery_name: '13S4P Ebike',
            stage,
            pass_no: 1,
            worker_id: 51,
            worker_name: 'Коваленко Олег',
            workplace_code: 'weld_1',
            scanned_at: '2026-09-11T07:15:02+00:00',
            source: 'station',
            defect_reason: null,
            defect_stage: null,
        },
        credited: { seat_id: 1051, worker_id: 51, full_name: 'Коваленко Олег' },
        message: 'Зараховано: Коваленко Олег.',
        stock_shortage: [],
    };
}

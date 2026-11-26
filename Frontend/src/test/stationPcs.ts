import type { StationCard, StationDevice, StationPc, StationPcPrinters } from '@/api/devices.api';
import type { WorkplaceWithBinding } from '@/api/production.api';

/**
 * One station PC as `services/device_admin.py` answers it, and what hangs on
 * it — shared by «Пристрої» and «Принтери столів», which draw the same PC to
 * two rights («С-3»). Station-1 of the plant: a Godex attached to «Складання 1».
 */

export function stationCard(over: Partial<StationCard> = {}): StationCard {
    return {
        code: 'st_1',
        label_uk: 'Принтер столу «Складання 1»',
        is_active: true,
        state: 'serial',
        device: '',
        serial: '254607F6',
        workplaces: [{ code: '1_2', label_uk: 'Складання 1' }],
        ...over,
    };
}

export function stationDevice(over: Partial<StationDevice> = {}): StationDevice {
    return {
        id: 11,
        kind: 'printer',
        label_uk: '',
        name: 'Godex G500',
        bus_path: '1-1.3',
        vendor_id: '195f',
        product_id: '0001',
        manufacturer: 'Godex',
        product: 'G500',
        serial: '254607F6',
        present: true,
        first_seen_at: '2026-09-27T08:00:00+03:00',
        last_seen_at: '2026-09-27T10:00:00+03:00',
        absent_since: null,
        printer: null,
        ...over,
    };
}

const PC_BASE = {
    agent_id: 1,
    label_uk: 'Збирання 1',
    hostname: 'station-1',
    name: 'Збирання 1',
    address: '192.168.0.245',
    agent_version: '1.1',
    reports_devices: true,
    state: 'online' as const,
    last_seen_at: '2026-09-27T10:00:00+03:00',
    registered_at: '2026-09-16T08:00:00+03:00',
    registered_by_name: 'Тест Директор',
    enrolled_at: '2026-09-16T08:30:00+03:00',
    revoked_at: null,
    revoked_by_name: null,
    uptime_seconds: 3 * 86_400 + 4 * 3_600,
    kiosk_units: [{ code: '1_2', label_uk: 'Складання 1' }],
    screens_open: 1,
    printers: [stationCard()],
};

export function stationPc(over: Partial<StationPc> = {}): StationPc {
    return { ...PC_BASE, devices: [], command: null, ...over };
}

export function stationPcPrinters(over: Partial<StationPcPrinters> = {}): StationPcPrinters {
    return { ...PC_BASE, new_printers: [], ...over };
}

export function assemblyTable(over: Partial<WorkplaceWithBinding> = {}): WorkplaceWithBinding {
    return {
        id: 1,
        code: '1_2',
        station_kind: 'assembly',
        label_uk: 'Складання 1',
        is_active: true,
        first_on_at: null,
        can_delete: false,
        allowed_posts: null,
        binding: null,
        printer_id: null,
        printer_label: null,
        ...over,
    };
}

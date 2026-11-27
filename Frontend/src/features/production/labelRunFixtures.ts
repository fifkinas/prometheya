import type { LabelRunView } from '@/api/production.api';

/** The serial of a fixture run's label at `position` (1-based): `0000006231`, … */
export function runSerial(position: number): string {
    return String(6230 + position).padStart(10, '0');
}

/**
 * A unit run as the server's `run_view` answers it, built from its labels'
 * states in order — the counts are derived the way `label_run.py` derives
 * them, so a fixture can never say «2 printed» beside three printed labels.
 */
export function makeLabelRun(
    states: string[],
    over: Partial<LabelRunView> = {},
): LabelRunView {
    const labels = states.map((state, index) => ({
        position: index + 1,
        serial: runSerial(index + 1),
        state,
        confirmed_by: state === 'printed' ? 'ack' : null,
    }));
    const count = (...wanted: string[]) => states.filter((s) => wanted.includes(s)).length;
    return {
        run_id: 501,
        state: 'printing',
        workplace_code: 'asm_1',
        workplace_label: 'Збірка 1',
        printer_code: 'agent:1',
        printer_label: 'Принтер столу asm_1',
        battery_id: 9,
        battery_name: '16S2P Scooter',
        order_id: null,
        requested: states.length,
        printed: count('printed'),
        left: count('queued', 'sent'),
        owed: count('queued', 'failed'),
        in_hand: labels.find((l) => l.state === 'sent')?.serial ?? null,
        uncertain: labels.find((l) => l.state === 'unconfirmed')?.serial ?? null,
        dropped: count('dropped'),
        stop_detail: null,
        confirm_mode: 'ack',
        created_at: '2026-11-27T08:00:00+02:00',
        finished_at: null,
        labels,
        ...over,
    };
}

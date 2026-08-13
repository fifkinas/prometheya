import { beforeEach, describe, expect, it, vi } from 'vitest';

import { foremanApi } from './foreman.api';
import { api } from './client';

vi.mock('./client', () => ({
    api: {
        get: vi.fn(),
        post: vi.fn(),
        put: vi.fn(),
        delete: vi.fn(),
    },
}));

vi.mock('@sentry/react', () => ({ captureMessage: vi.fn() }));

beforeEach(() => {
    vi.clearAllMocks();
});

describe('addWorkLog', () => {
    it('transmits the battery name', async () => {
        // The battery a foreman picks is the only identity a work log carries
        // into the daily export -- there is no order id on this path. The client
        // used to omit the field entirely, so the backend stored its schema
        // default "Невідомо" on every single entry (ledger A-23).
        await foremanApi.addWorkLog({
            shiftId: 3,
            workerId: 12,
            orderId: null,
            batteryName: 'PRO-6S3P',
            taskType: 'Паяння',
            amount: 40,
            timePeriod: 'MORNING',
        });

        const [url, payload] = vi.mocked(api.post).mock.calls[0]!;
        expect(url).toBe('/api/v1/foreman/shift/3/log');
        expect(payload).toMatchObject({
            worker_id: 12,
            order_id: null,
            battery_name: 'PRO-6S3P',
            task_type: 'Паяння',
            amount: 40,
            time_period: 'MORNING',
        });
    });

    it('transmits is_defect when a defect is recorded', async () => {
        // The defect form used to be wired to a no-op and the field was never
        // sent, so the weekly defect report could only ever see NULL rows
        // (ledger A-24).
        await foremanApi.addWorkLog({
            shiftId: 3,
            workerId: 12,
            orderId: null,
            batteryName: 'PRO-6S3P',
            taskType: 'Паяння',
            amount: 2,
            timePeriod: 'EVENING',
            isDefect: true,
        });

        const [, payload] = vi.mocked(api.post).mock.calls[0]!;
        expect(payload).toHaveProperty('is_defect', true);
    });

    it('defaults is_defect to an explicit false, never undefined', async () => {
        // WorkLog.is_defect is nullable on the backend; an absent field lands as
        // NULL, which the defect report must special-case forever. An explicit
        // false keeps new rows two-valued.
        await foremanApi.addWorkLog({
            shiftId: 1,
            workerId: 1,
            orderId: null,
            batteryName: 'PRO-3S9P',
            taskType: 'Збірка',
            amount: 5,
            timePeriod: 'AFTERNOON',
        });

        const [, payload] = vi.mocked(api.post).mock.calls[0]!;
        expect(payload).toHaveProperty('is_defect', false);
    });
});

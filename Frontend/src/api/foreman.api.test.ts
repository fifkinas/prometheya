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

describe('getWorkers', () => {
    /**
     * Zod strips what its schema does not name, and `WorkerInfo` types both of
     * these as optional — so the compiler saw nothing while every roster the
     * tablet parsed arrived with them missing. That is what made «Керівництво»
     * a chip that could not be tapped (owner, 28.08.2026): the group is filled
     * from `is_management` on the people themselves, and there was never a
     * person carrying it.
     */
    it('keeps the post order and the management flag the roster is grouped by', async () => {
        vi.mocked(api.get).mockResolvedValue([
            {
                id: 1,
                unique_code: '001',
                full_name: 'Бражник Станіслав',
                system_role: 'sub_admin',
                specialization: 'group_leader',
                is_hidden: false,
                spec_order: 3,
                is_management: true,
                photo_version: 4,
            },
        ]);

        const [worker] = await foremanApi.getWorkers();

        expect(worker).toMatchObject({ spec_order: 3, is_management: true });
    });
});

describe('getAuthStatus', () => {
    /**
     * The poll that completes a login is a POST, not a GET (M2-19-3).
     *
     * Nothing on the calling side can catch this: `useForemanLogin` spies on
     * this function, and the client's 401 rule matches by URL prefix and never
     * looks at the verb. So the verb is asserted here or nowhere — and the two
     * sides disagreeing is silent on screen, because a 405 is neither the 404
     * that ends the wait nor a network blink: the tablet just polls forever.
     */
    it('spends the session with a POST, and sends no body with it', async () => {
        vi.mocked(api.post).mockResolvedValue({ status: 'approved' });

        await foremanApi.getAuthStatus('tok en/1');

        expect(api.get).not.toHaveBeenCalled();
        const [url, body] = vi.mocked(api.post).mock.calls[0]!;
        expect(url).toBe('/api/v1/foreman/auth-status/tok%20en%2F1');
        expect(body).toBeUndefined();
    });
});

describe('sendConflictNotice («Р-23»)', () => {
    it('sends the row draft to its own shift and hands back the sentence', async () => {
        vi.mocked(api.post).mockResolvedValue({
            status: 'success',
            message: 'Повідомлено: Бригадир Здав.',
        });

        const res = await foremanApi.sendConflictNotice(42, {
            worker_id: 5,
            is_present: false,
            hours: 0,
            minutes: 0,
            absence_reason: 'sick',
        });

        const [url, payload] = vi.mocked(api.post).mock.calls[0]!;
        expect(url).toBe('/api/v1/foreman/shift/42/conflict-notice');
        expect(payload).toEqual({
            worker_id: 5,
            is_present: false,
            hours: 0,
            minutes: 0,
            absence_reason: 'sick',
        });
        expect(res.message).toBe('Повідомлено: Бригадир Здав.');
    });
});

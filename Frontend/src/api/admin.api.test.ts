import { beforeEach, describe, expect, it, vi } from 'vitest';

import { adminApi, selectForemen, type StaffMember } from './admin.api';
import { api } from './client';

vi.mock('./client', () => ({
    api: {
        get: vi.fn(),
        put: vi.fn(),
        download: vi.fn(),
    },
}));

vi.mock('@sentry/react', () => ({ captureMessage: vi.fn() }));

function staffMember(overrides: Partial<StaffMember> = {}): StaffMember {
    return {
        id: 1,
        unique_code: '001',
        full_name: 'Петренко Іван',
        specialization: 'solderer',
        system_role: 'worker',
        is_hidden: false,
        today_total: 0,
        today_output: 0,
        ...overrides,
    };
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(console, 'error').mockImplementation(() => {});
});

describe('updateWorkerProfile', () => {
    beforeEach(() => {
        vi.mocked(api.put).mockResolvedValue({ status: 'success', data: { rights_reset: null } });
    });

    it('always sends is_hidden', async () => {
        // The mobile panel did not send this field. On the backend it defaults to
        // false, so "absent from the request" meant not "leave it alone" but
        // "show them". Because of that, a manager who fixed the post of someone
        // on the hidden roster silently returned them to every foreman's list.
        await adminApi.updateWorkerProfile(7, {
            specialization: 'welder',
            is_hidden: true,
        });

        const [, payload] = vi.mocked(api.put).mock.calls[0]!;
        expect(payload).toHaveProperty('is_hidden', true);
    });

    it('hits the worker route for that exact id', async () => {
        await adminApi.updateWorkerProfile(42, {
            specialization: 'welder',
            is_hidden: false,
        });

        const [url] = vi.mocked(api.put).mock.calls[0]!;
        expect(url).toContain('/42/');
    });

    it('passes the office block on when it reads, and drops it when it does not', async () => {
        // «Ж-9» (P-154 B3): the card redraws its line from this block.
        const block = {
            employment_kind: 'official',
            employment_kind_since: '2026-11-06',
            employment_previous: { kind: 'unofficial', since: null },
        };
        vi.mocked(api.put).mockResolvedValueOnce({
            status: 'success',
            data: { rights_reset: null, employment: block },
        });
        vi.mocked(api.put).mockResolvedValueOnce({
            status: 'success',
            data: { rights_reset: null, employment: { employment_kind: 'офіційно' } },
        });

        const read = await adminApi.updateWorkerProfile(7, { specialization: 'welder' });
        const dropped = await adminApi.updateWorkerProfile(7, { specialization: 'welder' });

        expect(read.data?.employment).toEqual(block);
        expect(dropped.data).toEqual({ rights_reset: null });
    });
});

describe('getStaff', () => {
    it('returns the rows that match the schema', async () => {
        vi.mocked(api.get).mockResolvedValue({ status: 'ok', data: [staffMember()] });
        const staff = await adminApi.getStaff();
        expect(staff).toHaveLength(1);
        expect(staff[0]!.full_name).toBe('Петренко Іван');
    });

    it('returns an empty list rather than throwing when the backend sends no array', async () => {
        vi.mocked(api.get).mockResolvedValue({ status: 'ok', data: null });
        await expect(adminApi.getStaff()).resolves.toEqual([]);
    });
});

describe('selectForemen', () => {
    it('keeps only the people the server says run a brigade', () => {
        const roster = [
            staffMember({ id: 1, system_role: 'worker', runs_a_brigade: false }),
            staffMember({ id: 2, system_role: 'sub_admin', runs_a_brigade: true }),
            // A senior on his post's own bundle — the second shape the flag
            // exists for, and one no list of role codes could name.
            staffMember({ id: 5, system_role: 'post_10', runs_a_brigade: true }),
            staffMember({ id: 3, system_role: 'hr', runs_a_brigade: false }),
            staffMember({ id: 4, system_role: 'super_admin', runs_a_brigade: false }),
        ];

        const ids = selectForemen(roster).map((f) => f.id);

        // Material is issued to whoever physically takes delivery of it in the
        // shop: the foremen and the seniors, who receive solder and strip for
        // their trade (owner decision 28, 12.09.2026). This used to be a set
        // holding the literal 'sub_admin', which was blind to the post bundle
        // both of them actually wear. An ordinary worker, the HR manager and
        // the director have no place here.
        expect(ids).toEqual([2, 5]);
    });

    it('drops a row an older server sent without the flag', () => {
        // Absent is not «yes»: putting a name on the issue-to list that the
        // server would then refuse is worse than a short list.
        expect(selectForemen([staffMember({ id: 7, system_role: 'sub_admin' })])).toEqual([]);
    });

    it('returns an empty list for an empty roster', () => {
        expect(selectForemen([])).toEqual([]);
    });
});

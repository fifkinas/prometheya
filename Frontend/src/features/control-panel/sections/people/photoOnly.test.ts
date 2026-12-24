import { describe, expect, it } from 'vitest';

import type { StaffMember } from '@/api/admin.api';
import type { Specialization } from '@/api/staff.api';

import { placePhotoOnly } from './photoOnly';

const staff = (id: number, specialization: string, spec_order: number) =>
    ({ id, specialization, spec_order, full_name: `Людина ${String(id)}` }) as StaffMember;
const post = (value: string, office = false): Specialization => ({ value, label: value, office });
const hidden = (id: number, post_label: string | null) => ({
    id,
    full_name: `Прихована ${String(id)}`,
    post_label,
    photo_version: null,
});
const label = (code: string | null | undefined) => code || 'Без посади';

const STAFF = [
    staff(1, 'shift_supervisor', 4),
    staff(2, 'welder', 101),
    staff(3, 'packer', 105),
    staff(4, '', 9999),
];
const POSTS = [
    post('director', true),
    post('shift_supervisor', true),
    post('welder'),
    post('tester'),
    post('packer'),
];

const ranks = (labels: (string | null)[]) =>
    placePhotoOnly(
        labels.map((name, index) => hidden(index, name)),
        STAFF,
        POSTS,
        label,
    ).map((row) => row.spec_order);

describe('placePhotoOnly', () => {
    it('gives a held post the rank its holders have', () => {
        expect(ranks(['shift_supervisor', 'packer', null])).toEqual([4, 105, 9999]);
    });

    it('leaves an office post nobody holds where the server’s order has it', () => {
        const [director, supervisor] = ranks(['director', 'shift_supervisor']);
        expect(director).toBeLessThan(4);
        expect(supervisor).toBe(4);
    });

    it('puts a floor post nobody holds after the one before it in the dictionary', () => {
        const [tester] = ranks(['tester']);
        expect(tester).toBeGreaterThan(101);
        expect(tester).toBeLessThan(105);
    });

    it('keeps the server’s order between two rows it has no rank for', () => {
        const [first, second] = ranks(['director', 'невідома']);
        expect(second).toBeGreaterThan(first!);
    });
});

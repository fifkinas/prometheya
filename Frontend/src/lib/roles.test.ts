/**
 * Guards for the consolidated role dictionaries (audit A-34).
 *
 * These existed as four drifting copies before; the tests pin the internal
 * consistency that the consolidation restored, so a future edit to one
 * dictionary cannot silently desynchronize the others again.
 */
import { describe, expect, it } from 'vitest';

import {
    ASSIGNABLE_SPECIALIZATIONS,
    FULL_AUTHORITY_RANK,
    SPECIALIZATIONS,
    SYSTEM_ROLE_LABELS,
    SYSTEM_ROLE_ORDER,
    SYSTEM_ROLE_RANK,
    UNORDERED_ROLE,
    canAssignRank,
    canManageRank,
    getRoleLabel,
    getWorkerSpec,
    normalizeRoleKey,
} from './roles';

describe('role dictionaries', () => {
    // The ROLE_PRIORITY consistency test is gone with the map itself: roster
    // order now ships from the backend as spec_order on each worker.

    it('role keys are unique in SPECIALIZATIONS', () => {
        const values = SPECIALIZATIONS.map((s) => s.value);
        expect(new Set(values).size).toBe(values.length);
    });

    it('assignable labels can never drift from the canonical ones', () => {
        for (const { value, label } of ASSIGNABLE_SPECIALIZATIONS) {
            if (value === '') continue; // its label is the dropdown's own wording
            const canonical = SPECIALIZATIONS.find((s) => s.value === value);
            expect(canonical?.label).toBe(label);
        }
    });

    it('the empty option keeps the admin dropdown wording', () => {
        expect(ASSIGNABLE_SPECIALIZATIONS[0]).toEqual({
            value: '',
            label: '-- Без спеціальності --',
        });
    });
});

describe('system role ladder', () => {
    it('mirrors the backend ROLE_RANK exactly (services/admin_service.py)', () => {
        // A drift here makes the dossier offer roles the server refuses —
        // or hide roles it would accept. Update both ladders together.
        expect(SYSTEM_ROLE_RANK).toEqual({
            worker: 0,
            senior: 1,
            hr: 2,
            sub_admin: 3,
            shift_supervisor: 4,
            // Level with each other by owner decision — the equal rank IS the
            // rule, so neither outranks the other anywhere in the app.
            director: 6,
            super_admin: 6,
        });
        expect(FULL_AUTHORITY_RANK).toBe(6);
    });

    it('every ranked system role has a Ukrainian label', () => {
        for (const role of Object.keys(SYSTEM_ROLE_RANK)) {
            expect(SYSTEM_ROLE_LABELS[role], `label for "${role}"`).toBeTruthy();
        }
    });

    it('the top tier manages its equals, everyone below manages only inferiors', () => {
        // A director and a «Керівник» both sit at 6.
        expect(canManageRank(6, 6)).toBe(true);
        expect(canManageRank(6, 4)).toBe(true);
        // A shift supervisor still cannot touch a peer, only people under him.
        expect(canManageRank(4, 4)).toBe(false);
        expect(canManageRank(4, 3)).toBe(true);
        expect(canManageRank(3, 6)).toBe(false);
    });

    it('the top tier hands out its own rank, everyone below stays under theirs', () => {
        expect(canAssignRank(6, 6)).toBe(true);
        expect(canAssignRank(6, 0)).toBe(true);
        expect(canAssignRank(4, 4)).toBe(false);
        expect(canAssignRank(4, 3)).toBe(true);
    });
});

/**
 * «Какого хуя Директор ниже керивника — должно быть наоборот» — the owner,
 * batch 10. Nothing was sorting them: both sit at rank 6, so every list built
 * from the ladder came out in whatever order the keys were typed in.
 */
describe('system role display order', () => {
    it('mirrors the backend ROLE_DISPLAY_ORDER (services/admin_service.py)', () => {
        expect(SYSTEM_ROLE_ORDER).toEqual({
            director: 10,
            super_admin: 20,
            shift_supervisor: 30,
            sub_admin: 40,
            hr: 50,
            senior: 60,
            worker: 70,
        });
    });

    it('puts «Директор» above «Керівник» though the two are level in rank', () => {
        expect(SYSTEM_ROLE_RANK.director).toBe(SYSTEM_ROLE_RANK.super_admin);
        expect(SYSTEM_ROLE_ORDER.director).toBeLessThan(SYSTEM_ROLE_ORDER.super_admin ?? 0);
    });

    it('gives every ranked role a place, and no two the same one', () => {
        const places = Object.keys(SYSTEM_ROLE_RANK).map((role) => SYSTEM_ROLE_ORDER[role]);
        expect(places).not.toContain(undefined);
        // A shared place is the same tie the ranks already lost.
        expect(new Set(places).size).toBe(places.length);
    });

    it('sorts an unknown role to the bottom, never above the director', () => {
        expect(UNORDERED_ROLE).toBeGreaterThan(Math.max(...Object.values(SYSTEM_ROLE_ORDER)));
    });
});

describe('normalizeRoleKey', () => {
    it('accepts the key, the Ukrainian label, and mixed case', () => {
        expect(normalizeRoleKey('solderer')).toBe('solderer');
        expect(normalizeRoleKey('Паяльник')).toBe('solderer');
        expect(normalizeRoleKey('  SOLDERER ')).toBe('solderer');
    });

    it('still resolves the spelling the post carried before it was corrected', () => {
        expect(normalizeRoleKey('Паяльщик')).toBe('solderer');
        expect(normalizeRoleKey('Старший паяльщик')).toBe('senior_solderer');
    });

    it('passes unknown input through instead of losing it', () => {
        expect(normalizeRoleKey('night_watch')).toBe('night_watch');
        expect(normalizeRoleKey(null)).toBe('');
    });
});

describe('getRoleLabel', () => {
    it('returns the full label for a key or a stored label', () => {
        expect(getRoleLabel('assembler')).toBe('Оператор позиції комплектування');
        expect(getRoleLabel('Паяльник')).toBe('Паяльник');
        // A legacy row holding the old spelling renders under the new one.
        expect(getRoleLabel('Паяльщик')).toBe('Паяльник');
    });

    it('shows raw input for unknown roles and a placeholder for none', () => {
        expect(getRoleLabel('night_watch')).toBe('night_watch');
        expect(getRoleLabel(null)).toBe('Без посади');
    });
});

describe('getWorkerSpec', () => {
    it('uses the compact foreman label', () => {
        expect(getWorkerSpec({ specialization: 'assembler' })).toBe('Комплектувальник');
    });

    it('defaults to «Різноробочий» when there is nothing to show', () => {
        expect(getWorkerSpec(null)).toBe('Різноробочий');
        expect(getWorkerSpec({ specialization: null })).toBe('Різноробочий');
    });
});

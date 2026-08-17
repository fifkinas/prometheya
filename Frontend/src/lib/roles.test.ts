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
    SYSTEM_ROLE_RANK,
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

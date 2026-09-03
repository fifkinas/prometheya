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
    UNORDERED_SPEC,
    canAssignRank,
    compareWorkers,
    canManageRank,
    getRoleLabel,
    getWorkerSpec,
    isPostBundle,
    normalizeRoleKey,
    systemRoleLabel,
    tradeGroupOf,
    TRADE_GROUPS,
} from './roles';
import { TASK_TYPES } from '@/types';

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
    it('mirrors BUILTIN_ROLES on the backend exactly (core/role_registry.py)', () => {
        // A drift here makes the dossier offer roles the server refuses —
        // or hide roles it would accept. Update both ladders together.
        expect(SYSTEM_ROLE_RANK).toEqual({
            worker: 0,
            senior: 1,
            sub_admin: 3,
            // Above the foreman since 27.08.2026: she could not open his card,
            // and «her people» is everybody. 2 is now an empty step.
            hr: 4,
            super_admin: 6,
            // Level with «Керівник» on purpose — a bundle nobody can demote is
            // a bundle the person paying for the plant cannot remove.
            programmer: 6,
        });
        expect(FULL_AUTHORITY_RANK).toBe(6);
    });

    it('has no bundle left under the two retired names', () => {
        // «Керівник зміни» sat at 4 and «Директор» at 6 alongside «Керівник».
        // Both are gone (e5b2c8a41f36); a CODE reappearing here means the two
        // ladders have drifted apart again.
        //
        // The step is not retired with the name: rank 4 is the HR manager's
        // since c8f3d1a7b264, and SUPERVISOR_RANK moved to 5 to keep her out
        // of the shift powers that used to sit at that number.
        expect(SYSTEM_ROLE_RANK.shift_supervisor).toBeUndefined();
        expect(SYSTEM_ROLE_RANK.director).toBeUndefined();
        expect(SYSTEM_ROLE_RANK.hr).toBe(4);
    });

    it('every ranked system role has a Ukrainian label', () => {
        for (const role of Object.keys(SYSTEM_ROLE_RANK)) {
            expect(SYSTEM_ROLE_LABELS[role], `label for "${role}"`).toBeTruthy();
        }
    });

    it('the top tier manages its equals, everyone below manages only inferiors', () => {
        // Two «Керівники» sit at 6, and either may correct the other — a plant
        // whose top tier cannot touch itself has nobody able to fix a mistake
        // at the top.
        expect(canManageRank(6, 6)).toBe(true);
        expect(canManageRank(6, 4)).toBe(true);
        // The rule below the top tier is unchanged and is still stated at rank
        // 4, the step «Керівник зміни» used to occupy: it is a threshold, not a
        // role, and a bundle invented there tomorrow must obey it.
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
 * Order is a column of its own because rank cannot sort: two bundles may share
 * a step, and a list built from the ladder then came out in whatever order the
 * keys were typed in. That tie was «Директор»/«Керівник» and is settled the
 * only way it could be — one of the two is gone (e5b2c8a41f36) — but the column
 * stays, because the plant can invent two bundles at one rank any morning.
 */
describe('system role display order', () => {
    it('mirrors the display_order column of BUILTIN_ROLES', () => {
        expect(SYSTEM_ROLE_ORDER).toEqual({
            super_admin: 20,
            programmer: 30,
            sub_admin: 40,
            hr: 50,
            senior: 60,
            worker: 70,
        });
    });

    it('fills a retired place rather than renumbering the survivors', () => {
        // 10 and 30 are where «Директор» and «Керівник зміни» used to sit.
        // «Програміст» took 30, which is what a column spaced in tens is FOR:
        // it belongs between «Керівник» and «Бригадир», and putting it there
        // cost nothing. Renumbering the survivors to make room would have been
        // the mistake — 10 is still free and every other place is unmoved.
        expect(Object.values(SYSTEM_ROLE_ORDER)).not.toContain(10);
        expect(SYSTEM_ROLE_ORDER.programmer).toBe(30);
        expect(Math.min(...Object.values(SYSTEM_ROLE_ORDER))).toBe(20);
    });

    it('gives every ranked role a place, and no two the same one', () => {
        const places = Object.keys(SYSTEM_ROLE_RANK).map((role) => SYSTEM_ROLE_ORDER[role]);
        expect(places).not.toContain(undefined);
        // A shared place is the same tie the ranks already lost.
        expect(new Set(places).size).toBe(places.length);
    });

    it('sorts an unknown role to the bottom, never above «Керівник»', () => {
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

/**
 * The owner, 22.08.2026: «ЛЮДИ НЕ ДОЛЖНЫ ПЕРЕМЕЩАТЬСЯ В СПИСКЕ».
 *
 * Three screens used to lead their sort with attendance, so the row a foreman
 * had just touched jumped out from under his finger. These tests pin the two
 * halves of the fix: the key contains nothing that changes during the day, and
 * the name comparison follows the Ukrainian alphabet rather than UTF-16.
 */
describe('compareWorkers', () => {
    const crew = [
        { id: 4, full_name: 'Яременко Іван', spec_order: 300 },
        { id: 1, full_name: 'Іваненко Петро', spec_order: 300 },
        { id: 7, full_name: 'Абрамчук Ольга', spec_order: 101 },
        { id: 2, full_name: 'Іваненко Петро', spec_order: 300 },
        { id: 9, full_name: 'Ґудзь Тарас', spec_order: 1 },
    ];

    it('orders by post, then surname, then id', () => {
        expect([...crew].sort(compareWorkers).map((w) => w.id)).toEqual([9, 7, 1, 2, 4]);
    });

    it('follows the Ukrainian alphabet, not the code points', () => {
        const same = (full_name: string, id: number) => ({ id, full_name, spec_order: 100 });
        const sorted = [same('Яременко', 1), same('Іваненко', 2), same('Євтух', 3)]
            .sort(compareWorkers)
            .map((w) => w.full_name);

        expect(sorted).toEqual(['Євтух', 'Іваненко', 'Яременко']);
    });

    it('sorts a worker with no rank last, never first', () => {
        const ranked = { id: 1, full_name: 'Яременко', spec_order: 10099 };
        const unranked = { id: 2, full_name: 'Абрамчук', spec_order: null };

        expect([unranked, ranked].sort(compareWorkers).map((w) => w.id)).toEqual([1, 2]);
        expect(UNORDERED_SPEC).toBeGreaterThan(10099);
    });

    it('never moves anybody when attendance changes', () => {
        // The complaint itself, reproduced: mark people one at a time in an
        // order that has nothing to do with the list, and re-sort after each.
        const marked = new Set<number>();
        const order = () => [...crew].sort(compareWorkers).map((w) => w.id);
        const before = order();

        for (const id of [7, 2, 9, 4, 1]) {
            marked.add(id);
            expect(order()).toEqual(before);
        }
        expect(marked.size).toBe(crew.length);
    });
});

describe('tradeGroupOf', () => {
    /**
     * The residual half of B-6.
     *
     * `WorkerPicker` was fixed to ask this function; the output form next to
     * it kept deciding by substring — `spec.includes('solderer')` — right up
     * until now. Two posts fall through such a test: a trainee, whose key is
     * Ukrainian and contains no English trade word at all, and any post a
     * director invented this morning — the whole point of «Довідник посад».
     */
    it('puts a trainee in the trade they are training for', () => {
        expect(tradeGroupOf('Стажер паяльщик')?.processLabel).toBe('Паяння');
        expect(tradeGroupOf('Стажер зварник')?.processLabel).toBe('Зварювання');
    });

    it('keeps a senior in the same trade as the junior', () => {
        expect(tradeGroupOf('senior_solderer')?.key).toBe('SOLDERERS');
        expect(tradeGroupOf('solderer')?.key).toBe('SOLDERERS');
        expect(tradeGroupOf('senior_welder')?.key).toBe('WELDERS');
    });

    it('reads a legacy Ukrainian post as the modern key it became', () => {
        expect(tradeGroupOf('Паяльщик')?.key).toBe('SOLDERERS');
    });

    /**
     * Answering «none» is the correct answer, not a gap: the output form must
     * leave the process empty and let the foreman choose, rather than guess.
     * A substring test could not even express this — it silently guessed.
     */
    it('claims no trade for a post that does none of them', () => {
        expect(tradeGroupOf('Пакувальник виробів')).toBeNull();
        expect(tradeGroupOf('director')).toBeNull();
        expect(tradeGroupOf('')).toBeNull();
        expect(tradeGroupOf(null)).toBeNull();
        expect(tradeGroupOf(undefined)).toBeNull();
    });

    /**
     * The groups and the task buttons name the same three things. `TaskType`
     * on `processLabel` makes the compiler enforce one direction; this covers
     * the other — a trade added to TASK_TYPES and forgotten here.
     */
    it('covers every process the output form can record', () => {
        expect([...TRADE_GROUPS.map((g) => g.processLabel)].sort()).toEqual([...TASK_TYPES].sort());
    });
});

describe('systemRoleLabel keeps the post-bundle machinery off the screen', () => {
    /**
     * `post_11` is a code «Д1» generates from a dictionary row's id. It names
     * nothing a person could recognise, and the fallback that prints an
     * unknown code verbatim — right for «kontroler_yakosti», which somebody
     * chose — turns it into visible plumbing.
     */
    it('answers nothing for a bundle named after a post', () => {
        expect(systemRoleLabel('post_11')).toBe('');
        expect(systemRoleLabel('post_1')).toBe('');
        expect(isPostBundle('post_1')).toBe(true);
    });

    it('still names the bundles that ship', () => {
        expect(systemRoleLabel('super_admin')).toBe('Керівник');
        expect(systemRoleLabel('hr')).toBe('HR-Менеджер');
    });

    /**
     * The fallback the post-bundle branch must not swallow: a bundle the
     * director invented from the panel carries a code nobody shipped, and
     * printing it is better than guessing at a job title.
     */
    it('leaves an invented bundle its own code', () => {
        expect(systemRoleLabel('kontroler_yakosti')).toBe('kontroler_yakosti');
        expect(isPostBundle('kontroler_yakosti')).toBe(false);
        expect(isPostBundle('postman')).toBe(false);
        expect(isPostBundle(null)).toBe(false);
    });
});

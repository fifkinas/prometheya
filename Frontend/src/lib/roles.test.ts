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
    canRegisterRank,
    compareWorkers,
    canManageRank,
    getRoleLabel,
    getWorkerSpec,
    isPostBundle,
    normalizeRoleKey,
    rankOf,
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
            // «БХ-1» (13.11.2026): HR's sibling at the same step.
            accountant: 4,
            // SUPERVISOR_RANK, staffed by «Ж-1b» (05.09.2026): whoever stands
            // here edits any brigade's closed shift and recalls another
            // foreman's, and that step existed for years with nobody on it.
            shift_lead: 5,
            super_admin: 6,
            // Level with «Директор» on purpose — a bundle nobody can demote is
            // a bundle the person paying for the plant cannot remove.
            programmer: 6,
        });
        expect(FULL_AUTHORITY_RANK).toBe(6);
    });

    it('keeps the two management POST codes out of the bundle ladder', () => {
        // `director` and `shift_supervisor` are post codes — since «Ж-1b» rows
        // of «Довідник посад», carried as bare job titles before that. They were
        // bundle codes once and were retired as such (e5b2c8a41f36); either of
        // them reappearing HERE means somebody has confused the two
        // namespaces, which is exactly why the new bundle is `shift_lead` and
        // not `shift_supervisor`.
        expect(SYSTEM_ROLE_RANK.shift_supervisor).toBeUndefined();
        expect(SYSTEM_ROLE_RANK.director).toBeUndefined();
        expect(SYSTEM_ROLE_RANK.shift_lead).toBe(5);
        expect(SYSTEM_ROLE_RANK.hr).toBe(4);
    });

    it('every ranked system role has a Ukrainian label', () => {
        for (const role of Object.keys(SYSTEM_ROLE_RANK)) {
            expect(SYSTEM_ROLE_LABELS[role], `label for "${role}"`).toBeTruthy();
        }
    });

    it('the top tier manages its equals, everyone below manages only inferiors', () => {
        // «Директор» and «Програміст» both sit at 6, and either may correct
        // the other — a plant whose top tier cannot touch itself has nobody
        // able to fix a mistake at the top.
        expect(canManageRank(6, 6)).toBe(true);
        expect(canManageRank(6, 4)).toBe(true);
        // Below the top tier the rule is unchanged, and rank 5 is now a real
        // holder rather than a threshold: «Керівник зміни» may not edit
        // another rank-5 card, and the HR manager at 4 may not edit his.
        expect(canManageRank(5, 5)).toBe(false);
        expect(canManageRank(5, 4)).toBe(true);
        expect(canManageRank(4, 5)).toBe(false);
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

    it('registration bends for nobody, the top tier included', () => {
        // `assert_registrable_bundle` refuses an equal rank from every
        // registrar. Since «Ж-1b» the post «Директор» stands at rank 6 in the
        // dictionary, so it is unpickable on the registration form for the
        // director himself: a card is created below its creator.
        expect(canRegisterRank(6, 6)).toBe(false);
        expect(canRegisterRank(6, 5)).toBe(true);
        expect(canRegisterRank(3, 5)).toBe(false);
        expect(canRegisterRank(3, 0)).toBe(true);
    });
});

/**
 * Order is a column of its own because rank cannot sort: two bundles may share
 * a step, and a list built from the ladder then came out in whatever order the
 * keys were typed in. That tie was «Директор»/«Керівник» when both names stood
 * for one set of rights; it is «Директор»/«Програміст» now, two bundles at rank
 * 6 that are genuinely different, so the column has stopped being a workaround
 * and become what the panel reads the org chart off.
 */
/**
 * Which rank a screen judges somebody by («Л-2d», fix 8).
 *
 * Every gate here used to read `SYSTEM_ROLE_RANK` straight, and that map holds
 * the seven builtin codes and nothing else — so the post bundle most of the
 * plant wears fell through to 0, and a foreman's card was offered to whoever
 * the server then refused. The server answers now; the map is the fallback for
 * a client older than the server, and never a verdict of its own.
 */
describe('rankOf', () => {
    it('believes the server over the shipped map', () => {
        // «Груп лідер» on her post's own bundle: the map has never heard of
        // `post_12`, and the server says 4.
        expect(rankOf(4, 'post_12')).toBe(4);
        // Even when the map does know the code and disagrees — the row is the
        // truth, the map is yesterday's copy of it.
        expect(rankOf(4, 'sub_admin')).toBe(4);
    });

    it('reads a real zero as a rank, not as an unanswered question', () => {
        // `?? `, never `||`: rank 0 is «Працівник», which is an answer.
        expect(rankOf(0, 'sub_admin')).toBe(0);
    });

    it('falls back to the map when the server sent no rank', () => {
        expect(rankOf(undefined, 'sub_admin')).toBe(3);
        expect(rankOf(null, 'hr')).toBe(4);
    });

    it('answers zero for a code nobody knows, and for nothing at all', () => {
        expect(rankOf(null, 'post_12')).toBe(0);
        expect(rankOf(null, null)).toBe(0);
    });
});

describe('system role display order', () => {
    it('mirrors the display_order column of BUILTIN_ROLES', () => {
        expect(SYSTEM_ROLE_ORDER).toEqual({
            super_admin: 20,
            programmer: 30,
            // «Ж-1b», and the reason this column is spaced in tens: rank 5 slots
            // in between «Програміст» and «Бригадир» without moving anybody.
            shift_lead: 35,
            sub_admin: 40,
            hr: 50,
            accountant: 55,
            senior: 60,
            worker: 70,
        });
    });

    it('slots a new bundle into a gap rather than renumbering the others', () => {
        // 10 is where «Директор» sat when it was a bundle of its own, and it is
        // still free — «Керівник зміни» went in at 35 instead, because 10 would
        // have listed the shift lead above the director. That is what a column
        // spaced in tens is FOR, and it is also how «Програміст» got 30.
        expect(Object.values(SYSTEM_ROLE_ORDER)).not.toContain(10);
        expect(SYSTEM_ROLE_ORDER.programmer).toBe(30);
        expect(SYSTEM_ROLE_ORDER.shift_lead).toBe(35);
        expect(Math.min(...Object.values(SYSTEM_ROLE_ORDER))).toBe(20);
    });

    it('gives every ranked role a place, and no two the same one', () => {
        const places = Object.keys(SYSTEM_ROLE_RANK).map((role) => SYSTEM_ROLE_ORDER[role]);
        expect(places).not.toContain(undefined);
        // A shared place is the same tie the ranks already lost.
        expect(new Set(places).size).toBe(places.length);
    });

    it('sorts an unknown role to the bottom, never above «Директор»', () => {
        expect(UNORDERED_ROLE).toBeGreaterThan(Math.max(...Object.values(SYSTEM_ROLE_ORDER)));
    });
});

describe('normalizeRoleKey', () => {
    it('accepts the key, the Ukrainian label, and mixed case', () => {
        expect(normalizeRoleKey('solderer')).toBe('solderer');
        expect(normalizeRoleKey('Паяльщик')).toBe('solderer');
        expect(normalizeRoleKey('  SOLDERER ')).toBe('solderer');
    });

    it('resolves the label two post codes share to the dictionary row', () => {
        // «Ж-1b» renamed the `super_admin` bundle «Директор», and the post
        // string of the same name reads the same word — so two rows of
        // SPECIALIZATIONS carry that label. `director` is the one that
        // «Довідник посад» actually holds, so a lookup by label lands there.
        expect(normalizeRoleKey('Директор')).toBe('director');
        expect(normalizeRoleKey('super_admin')).toBe('super_admin');
    });

    it('still resolves the spelling the post carried before it was corrected', () => {
        // P-192 (10.12.2026): «Паяльник» became the classifier's «Паяльщик».
        expect(normalizeRoleKey('Паяльник')).toBe('solderer');
        expect(normalizeRoleKey('Старший паяльник')).toBe('senior_solderer');
        expect(normalizeRoleKey('Ст. паяльник')).toBe('senior_solderer');
        expect(normalizeRoleKey('Ст. паяльщик')).toBe('senior_solderer');
    });

    it('passes unknown input through instead of losing it', () => {
        expect(normalizeRoleKey('night_watch')).toBe('night_watch');
        expect(normalizeRoleKey(null)).toBe('');
    });
});

describe('getRoleLabel', () => {
    it('returns the full label for a key or a stored label', () => {
        expect(getRoleLabel('assembler')).toBe('Оператор позиції комплектування');
        expect(getRoleLabel('Паяльщик')).toBe('Паяльщик');
        // A legacy row holding the old spelling renders under the new one.
        expect(getRoleLabel('Паяльник')).toBe('Паяльщик');
        expect(getRoleLabel('Старший паяльник')).toBe('Старший паяльщик');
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

    /**
     * «Л-1» (12.09.2026). The server has counted a connector solderer as
     * soldering all along — its card stands in the solderers' group, and a
     * senior solderer marks these people and prints their labels. This list did
     * not, so the two sides of one question disagreed about who is a solderer.
     */
    it('counts a connector solderer as a solderer, as the server always has', () => {
        expect(tradeGroupOf('connector_solderer')?.key).toBe('SOLDERERS');
    });

    /**
     * «Л-2a» (07.10.2026). The roster ships the post's trade from its group on
     * the dictionary card, so a post a director created this afternoon lands
     * under its heading without a deploy — and the server's word outranks the
     * client's list where the two disagree.
     */
    it('lets the server trade decide when the roster ships one', () => {
        expect(tradeGroupOf('night_welder', 'welder')?.key).toBe('WELDERS');
        expect(tradeGroupOf('solderer', 'welder')?.key).toBe('WELDERS');
        expect(tradeGroupOf('solderer', 'feeder')).toBeNull();
        expect(tradeGroupOf('handyman', 'handyman')).toBeNull();
    });

    it('falls back to the post lists when the server names no trade', () => {
        expect(tradeGroupOf('assembler', null)?.key).toBe('ASSEMBLERS');
        expect(tradeGroupOf('Стажер зварник', undefined)?.key).toBe('WELDERS');
        expect(tradeGroupOf('senior_solderer', 'management')?.key).toBe('SOLDERERS');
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
        // «Керівник» until «Ж-1b». The code did not move — only the word the
        // plant reads, which is the whole of what that batch did to this
        // bundle, protection and rank included.
        expect(systemRoleLabel('super_admin')).toBe('Директор');
        expect(systemRoleLabel('shift_lead')).toBe('Керівник зміни');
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

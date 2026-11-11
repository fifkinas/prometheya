// @vitest-environment node
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
    audioKeys,
    directorKeys,
    foremanKeys,
    overviewKeys,
    staffKeys,
    statsKeys,
} from './queryKeys';

/** Whether `invalidateQueries({ queryKey: prefix })` clears the cache under `key`. */
function invalidates(prefix: readonly unknown[], key: readonly unknown[]) {
    return prefix.every((segment, i) => key[i] === segment);
}

describe('directorKeys', () => {
    it('invalidating the `director` prefix reaches the dashboard', () => {
        // This is exactly what was missing. The dashboard lived under
        // ['director_dashboard', date] -- its own namespace -- so invalidateQueries(['director'])
        // after registering a worker refreshed the battery list and the action log,
        // but NOT the dashboard: the one screen that was supposed to change.
        expect(invalidates(directorKeys.all, directorKeys.dashboard('2026-08-07', false))).toBe(
            true,
        );
    });

    it('invalidating the `director` prefix reaches every other management screen', () => {
        for (const key of [
            directorKeys.actionLogs(),
            directorKeys.batteries(),
            directorKeys.materials(),
        ]) {
            expect(invalidates(directorKeys.all, key)).toBe(true);
        }
    });

    it('dashboards for different dates are separate cache entries', () => {
        expect(directorKeys.dashboard('2026-08-06', false)).not.toEqual(
            directorKeys.dashboard('2026-08-07', false),
        );
    });

    it('the drafts view is a separate cache entry from the submitted one', () => {
        // «Показати чернетки» asks the server a different question. Sharing one
        // key would serve the submitted-only board straight back from cache and
        // the toggle would appear to do nothing.
        expect(directorKeys.dashboard('2026-08-07', true)).not.toEqual(
            directorKeys.dashboard('2026-08-07', false),
        );
        expect(invalidates(directorKeys.all, directorKeys.dashboard('2026-08-07', true))).toBe(
            true,
        );
    });
});

describe('foremanKeys', () => {
    it('the `foreman` prefix reaches every foreman query', () => {
        for (const key of [
            foremanKeys.session(),
            foremanKeys.workers(),
            foremanKeys.currentShift(),
            foremanKeys.readonlyShift(42),
            foremanKeys.activeBatteries(),
        ]) {
            expect(invalidates(foremanKeys.all, key)).toBe(true);
        }
    });

    it('different foreman queries do not collide with each other', () => {
        // The first version of this check compared only the FIRST element of the array,
        // so ['foreman','workers'] and ['foreman','shift'] looked identical --
        // and the check would have caught nothing.
        const keys = [
            foremanKeys.session(),
            foremanKeys.workers(),
            foremanKeys.currentShift(),
            foremanKeys.activeBatteries(),
        ].map((k) => JSON.stringify(k));

        expect(new Set(keys).size).toBe(keys.length);
    });

    it('the foreman prefix does not reach the management screens', () => {
        expect(invalidates(foremanKeys.all, directorKeys.dashboard('2026-08-07', false))).toBe(
            false,
        );
    });
});

describe('namespaces do not overlap', () => {
    it('every group has its own first segment', () => {
        const roots = [
            directorKeys.all[0],
            foremanKeys.all[0],
            staffKeys.roster()[0],
            overviewKeys.productionToday()[0],
            statsKeys.worker('001', '2026-09-03')[0],
            audioKeys.all[0],
        ];
        expect(new Set(roots).size).toBe(roots.length);
    });

    it('stats are partitioned per worker', () => {
        expect(statsKeys.worker('001', '2026-09-03')).not.toEqual(
            statsKeys.worker('002', '2026-09-03'),
        );
    });

    it('stats are partitioned per day as well as per worker', () => {
        // «Дані за день» in the cabinet must refetch rather than re-serve
        // yesterday's counters under today's label: the server computes every
        // window as of the chosen day, so two days are two answers.
        expect(statsKeys.worker('001', '2026-09-02')).not.toEqual(
            statsKeys.worker('001', '2026-09-03'),
        );
    });
});

describe('directorKeys payments', () => {
    it('the payments prefix reaches the grid and the one-person tab', () => {
        // Paying a person from the grid has to move both: the row they were
        // clicked out of, and the tab that was just used to settle them.
        for (const key of [
            directorKeys.payments('2026-08-01'),
            // «Р-21»: a period is the same grid, so paying a day from it
            // must move it as well.
            directorKeys.paymentsPeriod('2026-08-25', '2026-09-05'),
            directorKeys.workerPayments(7, '2026-08-01'),
        ]) {
            expect(invalidates(directorKeys.allPayments, key)).toBe(true);
        }
    });

    it('the prefix stops at payments and does not sweep the dashboard', () => {
        expect(
            invalidates(directorKeys.allPayments, directorKeys.dashboard('2026-08-01', false)),
        ).toBe(false);
    });
});

describe('audioKeys', () => {
    it('the `audio` prefix reaches every part of the «Звук» tab', () => {
        // Saving the house voice invalidates the settings AND the slot list:
        // the badge saying a recording is out of date is computed against the
        // voice, so half the tab would go on claiming to be current.
        for (const key of [
            audioKeys.radioStatus(),
            audioKeys.slots(),
            audioKeys.voices(),
            audioKeys.settings(),
        ]) {
            expect(invalidates(audioKeys.all, key)).toBe(true);
        }
    });
});

describe('keys do not spread through the codebase', () => {
    it('no component writes a key array at the call site', () => {
        // This is why queryKeys.ts exists at all. Keys were written as literals
        // wherever they were needed: both where the query is declared and
        // separately in every invalidateQueries meant to refresh it.
        // ['foreman','workers'] appeared in three files. Rename it in one place,
        // forget the other, and the screen simply stops updating after a save.
        // That is invisible in review -- visible only to the foreman who is
        // staring at a stale list.
        const offenders: string[] = [];
        const root = join(process.cwd(), 'src');

        const walk = (dir: string) => {
            for (const entry of readdirSync(dir)) {
                const full = join(dir, entry);
                if (statSync(full).isDirectory()) {
                    walk(full);
                    continue;
                }
                if (!/\.tsx?$/.test(entry)) continue;
                // The key registry itself, and tests where a literal is a fixture.
                if (entry === 'queryKeys.ts' || /\.test\.tsx?$/.test(entry)) continue;

                const source = readFileSync(full, 'utf-8');
                for (const [, line] of source.split('\n').entries()) {
                    if (/queryKey:\s*\[/.test(line)) {
                        offenders.push(`${relative(root, full)}: ${line.trim()}`);
                    }
                }
            }
        };

        walk(root);

        expect(offenders, offenders.join('\n')).toEqual([]);
    });
});

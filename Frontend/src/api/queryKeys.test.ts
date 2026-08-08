// @vitest-environment node
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
    directorKeys,
    foremanKeys,
    publicKeys,
    staffKeys,
    statsKeys,
} from './queryKeys';

/** Whether `invalidateQueries({ queryKey: prefix })` clears the cache under `key`. */
function invalidates(prefix: readonly unknown[], key: readonly unknown[]) {
    return prefix.every((segment, i) => key[i] === segment);
}

describe('directorKeys', () => {
    it('скидання за префіксом `director` зачіпає дашборд', () => {
        // This is exactly what was missing. The dashboard lived under
        // ['director_dashboard', date] -- its own namespace -- so invalidateQueries(['director'])
        // after registering a worker refreshed the battery list and the action log,
        // but NOT the dashboard: the one screen that was supposed to change.
        expect(invalidates(directorKeys.all, directorKeys.dashboard('2026-08-07'))).toBe(true);
    });

    it('скидання за префіксом `director` зачіпає всі решту екранів керівника', () => {
        for (const key of [
            directorKeys.actionLogs(),
            directorKeys.batteries(),
            directorKeys.materials(),
        ]) {
            expect(invalidates(directorKeys.all, key)).toBe(true);
        }
    });

    it('дашборди за різні дати — це різні записи кешу', () => {
        expect(directorKeys.dashboard('2026-08-06')).not.toEqual(
            directorKeys.dashboard('2026-08-07'),
        );
    });
});

describe('foremanKeys', () => {
    it('префікс `foreman` зачіпає всі запити бригадира', () => {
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

    it('різні запити бригадира не збігаються між собою', () => {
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

    it('префікс бригадира не зачіпає екранів керівника', () => {
        expect(invalidates(foremanKeys.all, directorKeys.dashboard('2026-08-07'))).toBe(false);
    });
});

describe('простори імен не перетинаються', () => {
    it('кожна група має власний перший сегмент', () => {
        const roots = [
            directorKeys.all[0],
            foremanKeys.all[0],
            staffKeys.roster()[0],
            publicKeys.leaderboard()[0],
            statsKeys.worker('001')[0],
        ];
        expect(new Set(roots).size).toBe(roots.length);
    });

    it('статистика розділена за працівниками', () => {
        expect(statsKeys.worker('001')).not.toEqual(statsKeys.worker('002'));
    });
});

describe('ключі не розповзаються по коду', () => {
    it('жоден компонент не пише ключ масивом просто в місці виклику', () => {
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

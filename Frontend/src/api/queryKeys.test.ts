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

/** Чи скине `invalidateQueries({ queryKey: prefix })` кеш під ключем `key`. */
function invalidates(prefix: readonly unknown[], key: readonly unknown[]) {
    return prefix.every((segment, i) => key[i] === segment);
}

describe('directorKeys', () => {
    it('скидання за префіксом `director` зачіпає дашборд', () => {
        // Саме цього й не було. Дашборд жив під ['director_dashboard', date] —
        // в окремому просторі імен, — тому invalidateQueries(['director'])
        // після реєстрації працівника оновлював список батарей і журнал дій,
        // але НЕ дашборд, тобто єдиний екран, який мав змінитися.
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
        // Перша версія перевірки порівнювала лише ПЕРШИЙ елемент масиву,
        // тому ['foreman','workers'] і ['foreman','shift'] виглядали
        // однаковими — і перевірка не ловила б нічого.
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
        // Це і є причина, чому файл queryKeys.ts узагалі з'явився. Ключі
        // писалися літералами там, де вони знадобилися: і там, де запит
        // оголошено, і окремо в кожному invalidateQueries, який має його
        // оновити. ['foreman','workers'] зустрічався у трьох файлах.
        // Перейменували в одному місці, забули в іншому — і екран просто
        // перестає оновлюватися після збереження. У рев'ю це не видно
        // взагалі, видно лише бригадиру, який дивиться на застарілий список.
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
                // Сам реєстр ключів і тести, де літерал — це фікстура.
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

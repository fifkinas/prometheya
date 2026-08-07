// @vitest-environment node
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * Перевірки шару токенів.
 *
 * Пройти по всіх дев'яти екранах в обох темах очима — робота людини, і вона
 * попереду. Але один клас помилок ловиться механічно й коштує найдорожче:
 * токен, оголошений лише в одній темі. Тоді в другій темі змінна не має
 * значення, колір стає прозорим або успадкованим, і текст зникає — при
 * цьому нічого не падає, збірка зелена, а бригадир бачить порожню картку.
 */

// Читаємо файл із диска, а не через import: нас цікавить сам CSS-текст,
// а не те, у що його перетворить збирач.
const css = readFileSync(resolve(process.cwd(), 'src/index.css'), 'utf-8');

/**
 * Тіло правила для теми.
 *
 * Селектор шукається саме з початку рядка: `[data-theme="dark"]` уперше
 * трапляється всередині @custom-variant вгорі файлу, і пошук простим
 * indexOf розбирав би той рядок замість самого блоку з токенами.
 */
function bodyOf(theme: 'dark' | 'light'): string {
    const rule = new RegExp(`^\\[data-theme="${theme}"\\]\\s*\\{`, 'm');
    const match = rule.exec(css);
    if (!match) throw new Error(`У index.css немає блоку [data-theme="${theme}"]`);

    const open = match.index + match[0].length - 1;
    const close = css.indexOf('}', open);
    return css.slice(open, close);
}

function tokensOf(theme: 'dark' | 'light'): Set<string> {
    return new Set([...bodyOf(theme).matchAll(/(--p-[a-z0-9-]+)\s*:/g)].map((m) => m[1]));
}

const dark = tokensOf('dark');
const light = tokensOf('light');

describe('шар токенів', () => {
    it('темна тема визначає щось осмислене', () => {
        expect(dark.size).toBeGreaterThan(15);
    });

    it('світла тема визначає рівно ті самі токени, що й темна', () => {
        const missingInLight = [...dark].filter((t) => !light.has(t));
        const missingInDark = [...light].filter((t) => !dark.has(t));

        expect(missingInLight, `немає у світлій темі: ${missingInLight}`).toEqual([]);
        expect(missingInDark, `немає у темній темі: ${missingInDark}`).toEqual([]);
    });

    it('жоден токен не лишився з тим самим значенням в обох темах помилково', () => {
        // Акцент навмисно однаковий (фірмовий бурштин), решта кольорів
        // поверхонь і тексту зобов'язані відрізнятися — інакше одна з тем
        // просто не намальована.
        const surfaces = ['--p-canvas', '--p-surface', '--p-ink', '--p-line'];

        for (const token of surfaces) {
            const d = valueOf('dark', token);
            const l = valueOf('light', token);
            expect(l, `${token} однаковий в обох темах`).not.toBe(d);
        }
    });

    it('кожен семантичний токен Tailwind посилається на наявну змінну', () => {
        // @theme inline мапить --color-* на var(--p-*). Якщо змінна зникне,
        // утиліта bg-surface мовчки перестане давати колір.
        const themeBlock = css.slice(css.indexOf('@theme inline'), css.indexOf('/* ====', css.indexOf('@theme inline')));
        const referenced = [...themeBlock.matchAll(/var\((--p-[a-z0-9-]+)\)/g)].map((m) => m[1]);

        expect(referenced.length).toBeGreaterThan(10);
        for (const token of referenced) {
            expect(dark.has(token), `${token} використовується, але не оголошений`).toBe(true);
        }
    });

    it('у проєкті не лишилося конкурентних блоків :root', () => {
        // Колись їх було три — у App.scss, TabletApp.scss і
        // DirectorDashboard.scss, — і перемагав той, що опинявся останнім
        // у каскаді. Тепер джерело правди одне.
        const rootBlocks = [...css.matchAll(/^:root\b/gm)];
        expect(rootBlocks.length).toBeLessThanOrEqual(1);
    });
});

function valueOf(theme: 'dark' | 'light', token: string): string {
    const match = bodyOf(theme).match(new RegExp(`${token}\\s*:\\s*([^;]+);`));
    return match ? match[1].trim() : '';
}

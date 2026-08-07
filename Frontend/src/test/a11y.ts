import axe from 'axe-core';
import { expect } from 'vitest';

/**
 * Проганяє axe по вузлу й падає зі списком порушень.
 *
 * Використовується axe-core напряму, без обгортки vitest-axe: остання
 * зупинилася на версії 0.1.0 задовго до vitest 4 і тягне за собою власну,
 * старішу копію того самого axe-core.
 */
export async function expectNoA11yViolations(container: HTMLElement) {
    const results = await axe.run(container, {
        // Правила, що вимагають повної сторінки (регіони, порядок заголовків,
        // унікальність landmark-ів), на ізольованому компоненті дають
        // помилкові спрацювання — їх перевіряє наскрізний прохід по екранах.
        rules: {
            region: { enabled: false },
            'page-has-heading-one': { enabled: false },
            'landmark-one-main': { enabled: false },
        },
    });

    const summary = results.violations.map(
        (v) => `${v.id} (${v.impact}): ${v.help}\n    ${v.nodes.map((n) => n.html).join('\n    ')}`,
    );

    expect(summary, summary.join('\n')).toEqual([]);
}

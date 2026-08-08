import axe from 'axe-core';
import { expect } from 'vitest';

/**
 * Runs axe over a node and fails with the list of violations.
 *
 * axe-core is used directly, without the vitest-axe wrapper: the latter stopped
 * at version 0.1.0 long before vitest 4 and drags in its own, older copy of
 * that same axe-core.
 */
export async function expectNoA11yViolations(container: HTMLElement) {
    const results = await axe.run(container, {
        // Rules that need a whole page (regions, heading order, landmark uniqueness)
        // produce false positives on an isolated component -- those are covered by an
        // end-to-end pass over the screens.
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

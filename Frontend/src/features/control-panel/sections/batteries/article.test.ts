// @vitest-environment node
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
    ARTICLE,
    ARTICLE_ANY_REVISION,
    NAME_MAX,
    PREFIX,
    SMALL_LABEL_MAX,
    byTheScheme,
    compose,
    derivedLines,
    nameProblem,
    nextFreeRevision,
    normaliseName,
    parse,
    resolve,
    type ArticleIdentity,
    type ArticleParts,
    type CellElectrical,
} from './article';

/**
 * The browser's half of one grammar, run against the file the backend runs.
 *
 * `battery_articles.fixture.json` is a byte-identical copy of
 * `Backend/tests/fixtures/battery_articles.json`, and a pytest fails if the two
 * ever differ. That pair is the only thing keeping two hand-written
 * implementations of one article grammar in step: a case added on either side
 * has to be copied to the other before either suite is green.
 *
 * Read off disk rather than imported, the way the theme and scroll-container
 * tests read `index.css`. An `import` of JSON would need `resolveJsonModule` in
 * the test project and would hand the suite whatever the bundler decided the
 * file meant; `readFileSync` runs the same bytes pytest compares.
 */
const FIXTURE = join(
    process.cwd(),
    'src/features/control-panel/sections/batteries/battery_articles.fixture.json',
);

interface ComposeCase {
    reason: string;
    parts: ArticleParts;
    name: string;
    title_fits: boolean;
}

interface ReadCase {
    reason: string;
    name: string;
    parts: ArticleParts | null;
}

interface NameCase {
    reason: string;
    typed: string;
    name: string;
    refused: boolean;
    by_scheme: boolean;
    parts: ArticleParts | null;
}

interface Fixture {
    constants: {
        article_prefix: string;
        name_max: number;
        spec_title_max: number;
        small_label_max: number;
        article_pattern: string;
        article_any_revision_pattern: string;
    };
    compose: ComposeCase[];
    parse: ReadCase[];
    resolve: ReadCase[];
    names: NameCase[];
}

const CASES = JSON.parse(readFileSync(FIXTURE, 'utf-8')) as Fixture;

// ---------------------------------------------------------------------------
// The fixture both implementations run
// ---------------------------------------------------------------------------

describe('the shared fixture', () => {
    it('carries the constants this module states and all three case lists', () => {
        // Every list below feeds a loop, and a loop over an empty list runs zero
        // assertions and reports nothing wrong — so the shape of the fixture is
        // checked before its contents are trusted. The same guard, with the same
        // numbers, is the first test on the Python side.
        expect(CASES.constants.article_prefix).toBe(PREFIX);
        // `spec_title_max` is the server's alone since «Ж-1e»: nothing here
        // counts a label line any more.
        expect(CASES.constants.name_max).toBe(NAME_MAX);
        expect(CASES.constants.small_label_max).toBe(SMALL_LABEL_MAX);
        expect(CASES.constants.article_pattern).toBe(ARTICLE.source);
        expect(CASES.constants.article_any_revision_pattern).toBe(ARTICLE_ANY_REVISION.source);

        expect(CASES.compose.length).toBeGreaterThanOrEqual(8);
        expect(CASES.parse.length).toBeGreaterThanOrEqual(20);
        expect(CASES.resolve.length).toBeGreaterThanOrEqual(12);
        // A grammar is defined as much by what it refuses, and a fixture of
        // nothing but accepted names would pass every loop below.
        expect(CASES.parse.filter((entry) => entry.parts === null).length).toBeGreaterThanOrEqual(
            12,
        );
        expect(CASES.resolve.filter((entry) => entry.parts === null).length).toBeGreaterThanOrEqual(
            5,
        );
        expect(CASES.names.length).toBeGreaterThanOrEqual(4);
        expect(CASES.names.some((entry) => entry.refused)).toBe(true);
    });
});

describe('compose', () => {
    for (const entry of CASES.compose) {
        it(`spells the one name these parts have — ${entry.reason}`, () => {
            expect(compose(entry.parts)).toBe(entry.name);
        });
    }
});

describe('a typed name', () => {
    // «Ж-1e»: the article is any text, and these four answers are what the
    // builder shows while somebody types — the same four the server gives.
    for (const entry of CASES.names) {
        it(`is stored, refused and read as the fixture says — ${entry.reason}`, () => {
            const name = normaliseName(entry.typed);
            expect(name).toBe(entry.name);
            expect(nameProblem(name) !== null).toBe(entry.refused);
            expect(byTheScheme(name)).toBe(entry.by_scheme);
            expect(parse(name)).toEqual(entry.parts);
        });
    }

    it('refuses an invisible character in the words the server uses', () => {
        expect(nameProblem('PRO-6S3P\u200b-21700')).toBe(
            'В артикулі є невидимий символ — введіть його заново з клавіатури',
        );
        expect(nameProblem('PRO-6S3P-21700-EVE50E-01 (стрлк)')).toBeNull();
    });
});

describe('parse', () => {
    for (const entry of CASES.parse) {
        it(`reads the name exactly as the fixture says — ${entry.reason}`, () => {
            expect(parse(entry.name)).toEqual(entry.parts);
        });
    }
});

describe('resolve', () => {
    for (const entry of CASES.resolve) {
        it(`reads the name exactly as the fixture says — ${entry.reason}`, () => {
            expect(resolve(entry.name)).toEqual(entry.parts);
        });
    }
});

// ---------------------------------------------------------------------------
// The round-trip law, and the one place the two readers differ
// ---------------------------------------------------------------------------

describe('the round-trip law', () => {
    it('spells every name the fixture parses back byte for byte', () => {
        // The property as it is stated — «for every name», not «for this name».
        // It is what keeps a card to a single spelling of itself, and every
        // report that joins output by `battery_name` depends on that.
        const linked = CASES.parse.filter((entry) => entry.parts !== null);
        expect(linked.length).toBeGreaterThan(0);

        for (const entry of linked) {
            const parts = parse(entry.name);
            expect(parts, entry.reason).not.toBeNull();
            expect(compose(parts!), entry.reason).toBe(entry.name);
        }
    });

    it('returns from parse the parts compose was handed', () => {
        for (const entry of CASES.compose) {
            expect(parse(compose(entry.parts)), entry.reason).toEqual(entry.parts);
        }
    });
});

describe('the forgiving reader', () => {
    it('reads a three-digit revision onto the card that already exists', () => {
        // «PRO-6S3P-21700-EVE50E-001» off a shop-floor sheet is the card already
        // in the catalogue under «PRO-6S3P-21700-EVE50E-01», not a second one.
        // Both spellings are in the delivery of 05.09.2026, and a card opened
        // for each is two norms and two output totals for one battery.
        const typed = resolve('PRO-6S3P-21700-EVE50E-001');

        expect(typed).not.toBeNull();
        expect(typed?.revision).toBe(1);
        expect(compose(typed!)).toBe('PRO-6S3P-21700-EVE50E-01');
        expect(parse('PRO-6S3P-21700-EVE50E-01')).toEqual(typed);
    });

    it('differs from parse in the width of the revision and nowhere else', () => {
        // The reason `parse` did not simply learn to accept three digits.
        // Whatever `resolve` returns has to be something the strict reader
        // accepts once `compose` has spelled it canonically, and a name the
        // strict reader already accepts has to resolve to the same parts.
        const resolvable = CASES.resolve.filter((entry) => entry.parts !== null);
        expect(resolvable.length).toBeGreaterThan(0);

        for (const entry of resolvable) {
            const parts = resolve(entry.name);
            expect(parts, entry.reason).not.toBeNull();
            expect(parse(compose(parts!)), entry.reason).toEqual(parts);
        }

        for (const entry of CASES.parse) {
            if (entry.parts !== null) {
                expect(resolve(entry.name), entry.reason).toEqual(parse(entry.name));
            }
        }
    });

    it('requires the same prefix in both patterns as the constant states', () => {
        // «PRO» is written in four places and two of them are here; the fixture
        // above is a third.
        expect(ARTICLE.source.startsWith(`^${PREFIX}-`)).toBe(true);
        expect(ARTICLE_ANY_REVISION.source.startsWith(`^${PREFIX}-`)).toBe(true);

        expect(parse('EPS-3S2P-18650-50S-01')).toBeNull();
        expect(resolve('EPS-3S2P-18650-50S-001')).toBeNull();
    });
});

// ---------------------------------------------------------------------------
// What the builder asks while a director is typing
// ---------------------------------------------------------------------------

const EVE50E: ArticleIdentity = {
    cells_series: 6,
    cells_parallel: 3,
    form_factor: '21700',
    cell_code: 'EVE50E',
};

describe('nextFreeRevision', () => {
    it('offers the first revision when the catalogue holds nothing like it', () => {
        expect(nextFreeRevision([], EVE50E)).toBe(1);
        expect(nextFreeRevision(['PRO-3S9P-21700-EVE50E-01'], EVE50E)).toBe(1);
    });

    it('skips the revisions this exact combination has already used', () => {
        expect(nextFreeRevision(['PRO-6S3P-21700-EVE50E-01'], EVE50E)).toBe(2);
        expect(
            nextFreeRevision(['PRO-6S3P-21700-EVE50E-01', 'PRO-6S3P-21700-EVE50E-02'], EVE50E),
        ).toBe(3);
    });

    it('fills a gap rather than counting past the highest revision', () => {
        // «Нова ревізія» after 02 was deleted offers 02, not 04: the article is
        // the card's identity and a revision nothing is built under is free.
        expect(
            nextFreeRevision(['PRO-6S3P-21700-EVE50E-01', 'PRO-6S3P-21700-EVE50E-03'], EVE50E),
        ).toBe(2);
    });

    it('counts only cards whose other four parts are the same', () => {
        // A different cell, a different form factor or a different S×P is a
        // different battery, and revision 01 of it is free.
        expect(
            nextFreeRevision(
                ['PRO-6S3P-21700-50S-01', 'PRO-6S3P-330-EVE50E-01', 'PRO-6S4P-21700-EVE50E-01'],
                EVE50E,
            ),
        ).toBe(1);
    });

    it('ignores every name the grammar does not read', () => {
        // Twelve cards were named before any scheme existed, and one of them
        // ending in «-01» must not take revision 01 away from a real article.
        expect(nextFreeRevision(['PRO-6S3P', 'pro-6s3p-21700-eve50e-01', ''], EVE50E)).toBe(1);
    });

    it('answers null when all ninety-nine revisions are taken', () => {
        // Not a state this plant will reach. Returning 100 would compose a name
        // `parse` refuses, so the card would save with five NULL parts and
        // nobody would be told why.
        const every = Array.from({ length: 99 }, (_, index) =>
            compose({ ...EVE50E, revision: index + 1 }),
        );
        expect(nextFreeRevision(every, EVE50E)).toBeNull();
    });
});

describe('derivedLines', () => {
    const EVE50E_VALUES: CellElectrical = {
        capacity_mah: 5000,
        nominal_voltage_mv: 3600,
        max_discharge_ma: 25000,
    };

    const THREE_S_SIX_P: ArticleParts = {
        cells_series: 3,
        cells_parallel: 6,
        form_factor: '21700',
        cell_code: 'EVE50E',
        revision: 1,
    };

    it('computes the four rows the plant prints today', () => {
        // Battery 13's own label, and every number in it comes off the card and
        // the directory: capacity by P, voltage by S, discharge by P.
        expect(derivedLines(THREE_S_SIX_P, EVE50E_VALUES)).toEqual([
            { label: 'Конфігурація', value: '3S6P' },
            { label: 'Ємність', value: '30000 мАг' },
            { label: 'Напруга', value: '10,8 В' },
            { label: 'Струмовіддача', value: '150 А' },
        ]);
    });

    it('writes a decimal with a comma and no trailing zeros', () => {
        expect(
            derivedLines(
                { ...THREE_S_SIX_P, cells_series: 6, cells_parallel: 3 },
                { capacity_mah: 5000, nominal_voltage_mv: 3700, max_discharge_ma: 15000 },
            ),
        ).toEqual([
            { label: 'Конфігурація', value: '6S3P' },
            { label: 'Ємність', value: '15000 мАг' },
            { label: 'Напруга', value: '22,2 В' },
            { label: 'Струмовіддача', value: '45 А' },
        ]);
    });

    it('offers nothing at all when any one of the three values is missing', () => {
        // Three rows and a blank fourth would be a label somebody prints without
        // noticing. The card names the cell and the missing values instead.
        expect(derivedLines(THREE_S_SIX_P, { ...EVE50E_VALUES, capacity_mah: null })).toEqual([]);
        expect(derivedLines(THREE_S_SIX_P, { ...EVE50E_VALUES, nominal_voltage_mv: null })).toEqual(
            [],
        );
        expect(derivedLines(THREE_S_SIX_P, { ...EVE50E_VALUES, max_discharge_ma: null })).toEqual(
            [],
        );
    });

    it('offers nothing for a card with no parts and none for a card with no cell', () => {
        // The two states a manually named card is in: the article does not parse,
        // or it names a cell the directory has never heard of.
        expect(derivedLines(null, EVE50E_VALUES)).toEqual([]);
        expect(derivedLines(THREE_S_SIX_P, null)).toEqual([]);
        expect(derivedLines(THREE_S_SIX_P, undefined)).toEqual([]);
    });
});

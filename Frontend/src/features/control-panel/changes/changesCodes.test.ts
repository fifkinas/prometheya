import { describe, expect, it } from 'vitest';

import type { ChangeEntry } from '@/api/changes.api';
import { exportParams } from '@/api/changes.api';
import {
    dayHeading,
    filterEntries,
    freshBySection,
    groupByDay,
    isStale,
    parseVersion,
    shortStamp,
    versionLine,
} from './changesCodes';

const entry = (at: string, section = 'people', kind = 'new'): ChangeEntry => ({
    at,
    kind,
    section,
    text: `${section} ${at}`,
    by: 'Стас, програміст',
});

const NOW = Date.parse('2026-10-18T12:00:00+03:00');
const PANEL = new Set(['people', 'payments', 'changes']);

describe('dates on the plant clock', () => {
    it('writes the day line and the short stamp in Kyiv whatever the zone of the moment', () => {
        // 21:30 UTC on the 16th is already the 17th in Kyiv.
        expect(dayHeading('2026-10-16T21:30:00Z')).toBe('Субота, 17 жовтня 2026');
        expect(shortStamp('2026-10-16T21:30:00Z')).toBe('Сб 17.10.2026 00:30');
        expect(dayHeading('2026-10-16T17:51:00+03:00')).toBe("П'ятниця, 16 жовтня 2026");
    });

    it('says the build time only when there is one', () => {
        expect(versionLine('1.02.07', '2026-10-16T14:58:00Z')).toBe(
            'Версія 1.02.07 · збірка Пт 16.10.2026 17:58',
        );
        expect(versionLine('dev', null)).toBe('Версія dev');
    });
});

describe('groupByDay and filterEntries', () => {
    const list = [
        entry('2026-10-16T17:51:00+03:00'),
        entry('2026-10-16T00:10:00+03:00', 'payments', 'fixed'),
        entry('2026-10-15T23:50:00+03:00'),
    ];

    it('groups by the Kyiv day, keeping the order given', () => {
        const groups = groupByDay(list);
        expect(groups.map((g) => [g.day, g.entries.length])).toEqual([
            ['2026-10-16', 2],
            ['2026-10-15', 1],
        ]);
    });

    it('counts both ends of the period and narrows by kind and section', () => {
        expect(
            filterEntries(list, { from: '2026-10-16', to: '2026-10-16', kind: '', section: '' }),
        ).toHaveLength(2);
        expect(filterEntries(list, { from: '', to: '', kind: 'fixed', section: '' })).toHaveLength(
            1,
        );
        expect(filterEntries(list, { from: '', to: '', kind: '', section: 'people' })).toHaveLength(
            2,
        );
    });

    it('sends the workbook only the fields that narrow it', () => {
        expect(exportParams({ from: '2026-10-01', to: '', kind: 'new', section: '' })).toEqual({
            from: '2026-10-01',
            kind: 'new',
        });
    });
});

describe('freshBySection', () => {
    it('keeps what is newer than both the read and seven days ago, per panel section', () => {
        const fresh = freshBySection(
            [
                entry('2026-10-18T10:00:00+03:00', 'people'),
                entry('2026-10-17T10:00:00+03:00', 'payments'),
                entry('2026-10-10T10:00:00+03:00', 'people'),
            ],
            '2026-10-17T12:00:00+03:00',
            PANEL,
            NOW,
        );
        expect([...fresh.keys()]).toEqual(['people']);
        expect(fresh.get('people')).toHaveLength(1);
    });

    it('lets nothing older than seven days count, even never read', () => {
        const fresh = freshBySection(
            [entry('2026-10-11T11:00:00+03:00'), entry('2026-10-11T13:00:00+03:00', 'payments')],
            null,
            PANEL,
            NOW,
        );
        expect([...fresh.keys()]).toEqual(['payments']);
    });

    it('marks no place outside the panel and never the «Нововведення» tab itself', () => {
        const fresh = freshBySection(
            [
                entry('2026-10-18T10:00:00+03:00', 'station'),
                entry('2026-10-18T10:00:00+03:00', 'changes'),
            ],
            null,
            PANEL,
            NOW,
        );
        expect(fresh.size).toBe(0);
    });
});

describe('isStale', () => {
    it('compares two release numbers and nothing else', () => {
        expect(isStale('1.02.07', '1.02.08')).toBe(true);
        expect(isStale('1.02.08', '1.02.08')).toBe(false);
        expect(isStale('dev', '1.02.08')).toBe(false);
        expect(isStale('1.02.07', 'dev')).toBe(false);
        expect(isStale('1.02.07', undefined)).toBe(false);
    });

    it('stays silent after a rollback: the server behind the tab is not an update', () => {
        expect(isStale('1.02.08', '1.02.07')).toBe(false);
        expect(isStale('1.03.00', '1.02.99')).toBe(false);
    });

    it('compares numbers, not strings', () => {
        expect(isStale('1.02.99', '1.02.100')).toBe(true);
        expect(isStale('1.02.99', '1.03.00')).toBe(true);
        expect(isStale('1.9.00', '1.10.00')).toBe(true);
    });
});

describe('parseVersion', () => {
    it('reads 1.MM.NN and nothing else', () => {
        expect(parseVersion('1.02.07')).toEqual([1, 2, 7]);
        expect(parseVersion('dev')).toBeNull();
        expect(parseVersion('1.02')).toBeNull();
        expect(parseVersion(undefined)).toBeNull();
    });
});

import { describe, expect, it } from 'vitest';

import { cardOnList, cardOnState, isFallbackHome, requestsHome } from './requestsHome';
import { openSections, opensSource, type PanelRights, type SourceId } from './sections';

/**
 * «ЗК-4»: where the office card of «Звернення» stands for a reader — the
 * first of its three mounts that renders, in the order «Оплати», «Список» /
 * «Штат», «Стан»; the first open tab when none does; nowhere without a right.
 */

function homeFor(permissions: string[], extra: Partial<PanelRights> = {}) {
    const rights: PanelRights = { permissions, allowed: null, rank: 4, ...extra };
    const viewer = { permissions, opens: (id: SourceId) => opensSource(id, rights) };
    return { home: requestsHome(viewer, openSections(rights)), viewer };
}

const DOOR = 'access_control_panel';

describe('requestsHome («ЗК-4»)', () => {
    it('puts the bookkeeper on «Оплати»', () => {
        expect(homeFor([DOOR, 'export_salary']).home).toEqual({
            section: 'people',
            tab: 'payments',
            fallback: false,
        });
    });

    it('puts a reader of «Інше» without «Оплати» on «Список»', () => {
        expect(homeFor([DOOR, 'view_all_logs', 'answer_staff_requests']).home).toEqual({
            section: 'people',
            tab: 'list',
            fallback: false,
        });
    });

    it('puts the foreman reading «Інше» on his «Штат», the same tab, without the door', () => {
        const foreman = ['submit_reports', 'view_all_logs', 'answer_staff_requests'];
        const { home, viewer } = homeFor(foreman);

        expect(home).toEqual({ section: 'people', tab: 'list', fallback: false });
        expect(cardOnList(viewer)).toBe(true);
    });

    it('puts the programmer on «Оплати», first in menu order, though «Стан» holds it too', () => {
        const { home, viewer } = homeFor(
            [
                DOOR,
                'view_all_logs',
                'export_salary',
                'answer_staff_requests',
                'answer_bug_reports',
                'manage_system',
                'register_workers',
            ],
            { rank: 7 },
        );

        expect(home).toEqual({ section: 'people', tab: 'payments', fallback: false });
        // «Оплати» opens for him, so «Список» carries no copy of its own.
        expect(cardOnList(viewer)).toBe(false);
        expect(cardOnState(viewer)).toBe(true);
    });

    it('puts a bug reader on «Стан» when it opens for him', () => {
        const { home } = homeFor([DOOR, 'view_all_logs', 'manage_system', 'answer_bug_reports']);

        expect(home).toEqual({ section: 'system', tab: 'state', fallback: false });
    });

    it('gives a bug reader who cannot open «Стан» the first tab he opens, as the fallback', () => {
        const { home } = homeFor([DOOR, 'view_all_logs', 'answer_bug_reports']);

        expect(home).toEqual({ section: 'overview', tab: 'today', fallback: true });
        expect(isFallbackHome(home, 'overview', 'today')).toBe(true);
        expect(isFallbackHome(home, 'people', 'list')).toBe(false);
    });

    it('gives the fallback to a reader whose bundle narrows past every mount', () => {
        const { home } = homeFor([DOOR, 'view_all_logs', 'export_salary'], { allowed: ['main'] });

        expect(home).toEqual({ section: 'overview', tab: 'today', fallback: true });
    });

    it('never gives the fallback to a viewer who has a home', () => {
        const { home } = homeFor([DOOR, 'view_all_logs', 'export_salary']);

        expect(home?.fallback).toBe(false);
        expect(isFallbackHome(home, 'overview', 'today')).toBe(false);
    });

    it('has no home for a viewer without any of the three rights', () => {
        expect(homeFor([DOOR, 'view_all_logs', 'manage_system']).home).toBeNull();
    });

    it('has no home for a reader who opens no section at all', () => {
        expect(homeFor([DOOR, 'answer_bug_reports']).home).toBeNull();
    });
});

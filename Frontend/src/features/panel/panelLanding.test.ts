import { describe, expect, it } from 'vitest';

import { landingSection, resolvePanelPlace } from './panelLanding';
import { openSections } from './sections';

const DIRECTOR = openSections({
    permissions: [
        'access_control_panel',
        'view_all_logs',
        'submit_reports',
        'manage_orders',
        'view_warehouse',
        'manage_system',
    ],
    rank: 6,
});
const FOREMAN = openSections({
    permissions: ['submit_reports', 'print_labels', 'view_all_logs'],
    rank: 3,
});
const JOURNAL = openSections({
    permissions: ['access_control_panel', 'view_all_logs', 'view_action_logs'],
    rank: 6,
});
const PARTNER = openSections({
    permissions: ['access_control_panel', 'manage_orders'],
    allowed: ['orders'],
    rank: 1,
});

describe('landingSection', () => {
    it('lands a mouse on «Огляд» and a finger on «Зміна»', () => {
        expect(landingSection(DIRECTOR, false)?.label).toBe('Огляд');
        expect(landingSection(DIRECTOR, true)?.label).toBe('Зміна');
    });

    it('falls back to the first open section when the preferred one is shut', () => {
        expect(landingSection(FOREMAN, false)?.label).toBe('Зміна');
        expect(landingSection(PARTNER, true)?.label).toBe('Виробництво');
    });

    it('lands nowhere when nothing opens', () => {
        expect(landingSection([], false)).toBeNull();
    });
});

describe('resolvePanelPlace', () => {
    it('is the door when nothing opens', () => {
        expect(resolvePanelPlace([], [], false)).toEqual({ kind: 'door' });
        expect(resolvePanelPlace([], ['people', 'list'], false)).toEqual({ kind: 'door' });
    });

    it('sends `/panel` to the landing section’s first tab, by the pointer', () => {
        expect(resolvePanelPlace(DIRECTOR, [''], false)).toEqual({
            kind: 'redirect',
            to: '/panel/overview/today',
        });
        expect(resolvePanelPlace(DIRECTOR, [], true)).toEqual({
            kind: 'redirect',
            to: '/panel/shift/hours',
        });
        expect(resolvePanelPlace(PARTNER, [], false)).toEqual({
            kind: 'redirect',
            to: '/panel/production/orders',
        });
    });

    it('sends a bare section to its first open tab', () => {
        expect(resolvePanelPlace(DIRECTOR, ['people'], false)).toEqual({
            kind: 'redirect',
            to: '/panel/people/list',
        });
        expect(resolvePanelPlace(FOREMAN, ['people'], false)).toEqual({
            kind: 'redirect',
            to: '/panel/people/list',
        });
    });

    it('draws a tab the session opens', () => {
        const place = resolvePanelPlace(DIRECTOR, ['production', 'orders'], false);
        expect(place.kind).toBe('tab');
        if (place.kind === 'tab') {
            expect(place.section.label).toBe('Виробництво');
            expect(place.tab.key).toBe('orders');
        }
    });

    it('sends an address of the eight-section panel to where its item lives now', () => {
        const at = (segments: string[], places = DIRECTOR) =>
            resolvePanelPlace(places, segments, false);
        expect(at(['overview', 'main'])).toEqual({ kind: 'redirect', to: '/panel/overview/today' });
        expect(at(['overview', 'audit'], JOURNAL)).toEqual({
            kind: 'redirect',
            to: '/panel/security/journal',
        });
        expect(at(['overview', 'changes'])).toEqual({
            kind: 'redirect',
            to: '/panel/system/changes',
        });
        expect(at(['shift', 'shift'])).toEqual({ kind: 'redirect', to: '/panel/shift/hours' });
        expect(at(['people', 'people'])).toEqual({ kind: 'redirect', to: '/panel/people/list' });
        expect(at(['people', 'staff'])).toEqual({ kind: 'redirect', to: '/panel/people/list' });
        expect(at(['people', 'personnel'])).toEqual({
            kind: 'redirect',
            to: '/panel/people/board',
        });
        expect(at(['production', 'batteries'])).toEqual({
            kind: 'redirect',
            to: '/panel/catalog/batteries',
        });
        expect(at(['production', 'instructions'])).toEqual({
            kind: 'redirect',
            to: '/panel/catalog/instructions',
        });
        expect(at(['quality', 'quality'])).toEqual({
            kind: 'redirect',
            to: '/panel/quality/figures',
        });
        expect(at(['warehouse', 'warehouse'])).toEqual({
            kind: 'redirect',
            to: '/panel/warehouse/stock',
        });
        expect(at(['system', 'system'])).toEqual({ kind: 'redirect', to: '/panel/system/state' });
        expect(at(['system', 'audio'])).toEqual({ kind: 'redirect', to: '/panel/system/sound' });
        expect(at(['security', 'door'])).toEqual({
            kind: 'redirect',
            to: '/panel/people/attendance',
        });
        expect(at(['security', 'security'])).toEqual({
            kind: 'redirect',
            to: '/panel/security/access',
        });
    });

    it('sends an old address whose new place is shut to the landing, never past the rights', () => {
        // The director of this file holds no view_action_logs: «Журнал» is shut.
        expect(resolvePanelPlace(DIRECTOR, ['overview', 'audit'], false)).toEqual({
            kind: 'redirect',
            to: '/panel/overview/today',
        });
    });

    it('sends an unknown or shut section, item or a longer path to the landing', () => {
        const home = { kind: 'redirect', to: '/panel/overview/today' };
        expect(resolvePanelPlace(DIRECTOR, ['nowhere'], false)).toEqual(home);
        expect(resolvePanelPlace(DIRECTOR, ['people', 'nobody'], false)).toEqual(home);
        expect(resolvePanelPlace(DIRECTOR, ['people', 'list', 'more'], false)).toEqual(home);
        // «Склад» is the partner's nowhere: the list does not hold it.
        expect(resolvePanelPlace(PARTNER, ['warehouse', 'stock'], false)).toEqual({
            kind: 'redirect',
            to: '/panel/production/orders',
        });
    });

    it('reads `/panel/people/<id>` as a person only when the panel draws one', () => {
        const place = resolvePanelPlace(DIRECTOR, ['people', '57'], false, true);
        expect(place.kind).toBe('person');
        if (place.kind === 'person') expect(place.workerId).toBe(57);
        expect(resolvePanelPlace(DIRECTOR, ['people', '57'], false)).toEqual({
            kind: 'redirect',
            to: '/panel/overview/today',
        });
        expect(resolvePanelPlace(DIRECTOR, ['people', '0'], false, true).kind).toBe('redirect');
    });
});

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
        expect(resolvePanelPlace([], ['people', 'staff'], false)).toEqual({ kind: 'door' });
    });

    it('sends `/panel` to the landing section’s first item, by the pointer', () => {
        expect(resolvePanelPlace(DIRECTOR, [''], false)).toEqual({
            kind: 'redirect',
            to: '/panel/overview/main',
        });
        expect(resolvePanelPlace(DIRECTOR, [], true)).toEqual({
            kind: 'redirect',
            to: '/panel/shift/shift',
        });
        expect(resolvePanelPlace(PARTNER, [], false)).toEqual({
            kind: 'redirect',
            to: '/panel/production/orders',
        });
    });

    it('sends a bare section to its first open item', () => {
        expect(resolvePanelPlace(DIRECTOR, ['people'], false)).toEqual({
            kind: 'redirect',
            to: '/panel/people/people',
        });
        expect(resolvePanelPlace(FOREMAN, ['people'], false)).toEqual({
            kind: 'redirect',
            to: '/panel/people/staff',
        });
    });

    it('draws an item the session opens', () => {
        const place = resolvePanelPlace(DIRECTOR, ['production', 'orders'], false);
        expect(place.kind).toBe('item');
        if (place.kind === 'item') {
            expect(place.section.label).toBe('Виробництво');
            expect(place.item.id).toBe('orders');
        }
    });

    it('sends an unknown or shut section, item or a longer path to the landing', () => {
        const home = { kind: 'redirect', to: '/panel/overview/main' };
        expect(resolvePanelPlace(DIRECTOR, ['nowhere'], false)).toEqual(home);
        expect(resolvePanelPlace(DIRECTOR, ['people', 'nobody'], false)).toEqual(home);
        expect(resolvePanelPlace(DIRECTOR, ['people', 'people', 'more'], false)).toEqual(home);
        // «Склад» is the partner's nowhere: the list does not hold it.
        expect(resolvePanelPlace(PARTNER, ['warehouse', 'warehouse'], false)).toEqual({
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
            to: '/panel/overview/main',
        });
        expect(resolvePanelPlace(DIRECTOR, ['people', '0'], false, true).kind).toBe('redirect');
    });
});

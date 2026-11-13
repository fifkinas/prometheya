import { describe, expect, it } from 'vitest';

import { openSections, type PanelRights } from './sections';

/**
 * «Р-27d» 3d-4: «Система» and «Безпека» regrouped (P-105b) — which of their
 * tabs, and which parts of a tab, each right opens. Rights only hide (R6):
 * every tab opens on the right its screen opened on before the move.
 */

const DOOR = 'access_control_panel';

/** The tabs of one section, with the parts each opens, for these rights. */
function tabsOf(path: string, rights: PanelRights): string[] {
    const section = openSections(rights).find((entry) => entry.path === path);
    return (section?.tabs ?? []).map((tab) => `${tab.label} [${tab.open.join(', ')}]`);
}

const with_ = (permissions: string[], rank = 4): PanelRights => ({
    permissions: [DOOR, ...permissions],
    allowed: null,
    rank,
});

describe('«Система»: six tabs, each on the right its screen opened on', () => {
    it('opens all six for the director, in that order', () => {
        const director = with_(
            ['view_all_logs', 'manage_system', 'manage_devices', 'manage_printers'],
            6,
        );
        expect(tabsOf('system', director)).toEqual([
            'Стан [system]',
            'Робочий день [system]',
            'Пристрої [devices, kiosk]',
            'Принтери [printers, matrix]',
            'Звук [audio]',
            'Нововведення [changes]',
        ]);
    });

    it('keeps «Нововведення» at rank 6, as its item opened: the shift lead does not see it', () => {
        const lead = with_(
            ['view_all_logs', 'manage_system', 'manage_devices', 'manage_printers'],
            5,
        );
        expect(tabsOf('system', lead).map((tab) => tab.split(' [')[0])).toEqual([
            'Стан',
            'Робочий день',
            'Пристрої',
            'Принтери',
            'Звук',
        ]);
    });

    it('opens «Пристрої» on manage_devices alone, without «Пароль планшетів»', () => {
        expect(tabsOf('system', with_(['manage_devices']))).toEqual(['Пристрої [devices]']);
    });

    it('opens «Принтери» on manage_printers alone, and the matrix only with «Огляд»', () => {
        expect(tabsOf('system', with_(['manage_printers']))).toEqual(['Принтери [printers]']);
        expect(tabsOf('system', with_(['view_all_logs']))).toEqual(['Принтери [matrix]']);
    });

    it('opens nothing of it without the door', () => {
        expect(
            tabsOf('system', {
                permissions: ['manage_system', 'manage_devices', 'manage_printers'],
                allowed: null,
                rank: 6,
            }),
        ).toEqual([]);
    });
});

describe('«Безпека»: the access cards and the journal', () => {
    it('opens both for the director; «Прохідна» is not here', () => {
        expect(
            tabsOf('security', with_(['manage_accesses', 'view_action_logs'], 6)).map(
                (tab) => tab.split(' [')[0],
            ),
        ).toEqual(['Доступи й ключі', 'Журнал']);
    });

    it('opens «Доступи й ключі» on either of its two rights, «Журнал» on view_action_logs', () => {
        expect(tabsOf('security', with_(['manage_system']))).toEqual([
            'Доступи й ключі [security]',
        ]);
        expect(tabsOf('security', with_(['manage_accesses']))).toEqual([
            'Доступи й ключі [security]',
        ]);
        expect(tabsOf('security', with_(['view_action_logs']))).toEqual(['Журнал [audit]']);
    });
});

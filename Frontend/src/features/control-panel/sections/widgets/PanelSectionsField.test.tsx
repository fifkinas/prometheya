import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import PanelSectionsField from './PanelSectionsField';
import { sameSections } from './panelSections';

const LABELS: Record<string, string> = {
    access_control_panel: 'Відкриває панель керування',
    view_all_logs: 'Бачить явку і виробіток усіх',
    manage_printers: 'Керує принтерами',
    view_action_logs: 'Читає журнал дій',
};
const labelOf = (code: string) => LABELS[code] ?? code;

function renderField(
    over: Partial<{
        value: string[] | null;
        granted: string[];
        rank: number;
        disabled: boolean;
    }> = {},
) {
    const onChange = vi.fn();
    render(
        <PanelSectionsField
            value={over.value ?? null}
            onChange={onChange}
            granted={
                over.granted ?? ['access_control_panel', 'manage_printers', 'view_action_logs']
            }
            rank={over.rank ?? 4}
            disabled={over.disabled ?? false}
            labelOf={labelOf}
        />,
    );
    return onChange;
}

/**
 * «Р-16»: the list of panel sections a bundle opens. It narrows the panel and
 * never widens it, so the field offers only what the ticked rights open.
 */
describe('PanelSectionsField', () => {
    it('draws nothing for a bundle without the panel right', () => {
        renderField({ granted: ['view_all_logs'] });

        expect(screen.queryByText('Розділи панелі керування')).not.toBeInTheDocument();
    });

    it('says a bundle of rank five and up sees everything, and offers no list', () => {
        renderField({ rank: 5 });

        expect(screen.getByText(/Набір рівня 5 і вище бачить усі розділи/)).toBeInTheDocument();
        expect(
            screen.queryByRole('switch', { name: /Усі, які відкривають права/ }),
        ).not.toBeInTheDocument();
    });

    it('starts a list from the sections the rights open today', async () => {
        const onChange = renderField();

        expect(screen.getByText('Зараз це: Принтери, Журнал')).toBeInTheDocument();
        await userEvent.click(screen.getByRole('switch', { name: /Усі, які відкривають права/ }));

        expect(onChange).toHaveBeenCalledWith(['printers', 'audit']);
    });

    it('greys a section whose own right is missing and names that right', () => {
        // Section names are anchored in this file: the «Усі…» switch's own
        // name carries «Зараз це: Принтери, Журнал».
        renderField({ value: ['printers'] });

        expect(screen.getByRole('switch', { name: /^Огляд/ })).toBeDisabled();
        // Five since «ХК-6»: «Прохідна» is opened by the same right.
        expect(screen.getAllByText('Потрібне право «Бачить явку і виробіток усіх»').length).toBe(5);
        expect(screen.getByRole('switch', { name: /^Журнал/ })).toBeEnabled();
    });

    it('keeps nav order when a section is ticked back on', async () => {
        const onChange = renderField({ value: ['audit'] });

        await userEvent.click(screen.getByRole('switch', { name: /^Принтери/ }));

        expect(onChange).toHaveBeenCalledWith(['printers', 'audit']);
    });

    it('holds an empty list with a sentence that names the repair', () => {
        renderField({ value: [] });

        expect(screen.getByRole('alert')).toHaveTextContent(
            'зніміть право «Відкриває панель керування»',
        );
    });

    it('turning «all» back on clears the list', async () => {
        const onChange = renderField({ value: ['printers'] });

        await userEvent.click(screen.getByRole('switch', { name: /Усі, які відкривають права/ }));

        expect(onChange).toHaveBeenCalledWith(null);
    });
});

describe('sameSections', () => {
    it('tells null from a list and compares lists in order', () => {
        expect(sameSections(null, null)).toBe(true);
        expect(sameSections(null, [])).toBe(false);
        expect(sameSections(['main', 'audit'], ['main', 'audit'])).toBe(true);
        expect(sameSections(['audit', 'main'], ['main', 'audit'])).toBe(false);
    });
});

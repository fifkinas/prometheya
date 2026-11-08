import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { ControlPanelRedirect } from '@/features/panel/PanelRedirects';
import { controlPanelTarget } from '@/features/panel/panelLanding';

/**
 * The old addresses of the three pages «Панель» replaced («Р-27», pass 3):
 * bookmarks, the board's «Відкрити картку» and muscle memory keep working.
 */
describe('controlPanelTarget', () => {
    it('keeps an item that still exists, under its section', () => {
        expect(controlPanelTarget('orders', '')).toBe('/panel/production/orders');
        expect(controlPanelTarget('printers/', '')).toBe('/panel/system/printers');
    });

    it('sends the bare address and an unknown item to the landing', () => {
        expect(controlPanelTarget('', '')).toBe('/panel');
        expect(controlPanelTarget('nowhere', '')).toBe('/panel');
    });

    it('takes a person to «Люди» and the scheme to «Розподіл», keeping the ask', () => {
        expect(controlPanelTarget('', '?worker=57')).toBe('/panel/people/people?worker=57');
        expect(controlPanelTarget('', '?mode=scheme')).toBe('/panel/people/personnel?mode=scheme');
    });
});

function Where() {
    const { pathname, search } = useLocation();
    return (
        <p>
            at:{pathname}
            {search}
        </p>
    );
}

describe('the old routes', () => {
    it('lead from `/control-panel/<item>` to the same item in «Панель»', () => {
        render(
            <MemoryRouter initialEntries={['/control-panel/audit']}>
                <Routes>
                    <Route path="/control-panel/*" element={<ControlPanelRedirect />} />
                    <Route path="*" element={<Where />} />
                </Routes>
            </MemoryRouter>,
        );
        expect(screen.getByText('at:/panel/overview/audit')).toBeInTheDocument();
    });

    it('lead from the board’s «Відкрити картку» to the person in «Люди»', () => {
        render(
            <MemoryRouter initialEntries={['/control-panel?worker=12']}>
                <Routes>
                    <Route path="/control-panel/*" element={<ControlPanelRedirect />} />
                    <Route path="*" element={<Where />} />
                </Routes>
            </MemoryRouter>,
        );
        expect(screen.getByText('at:/panel/people/people?worker=12')).toBeInTheDocument();
    });
});

import { act, render, renderHook, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { personPagePath, useLendPersonPage, usePersonPageOpens } from './personPageLink';
import { usePersonOpener } from './usePersonOpener';

/**
 * The one card, R4 («Р-27d» 3d-1): every list of people opens a person through
 * `usePersonOpener` — the drawer for a reader the server reads cards for, the
 * page for everybody else and for every blank «До заповнення» named.
 */

/** Where the opener sent the browser, spelled out for the assertions. */
function Where() {
    const location = useLocation();
    const state = location.state as { highlight?: string[] } | null;
    return (
        <p>
            at:{location.pathname}
            {location.search}
            {state?.highlight ? ` highlight:${state.highlight.join('+')}` : ''}
        </p>
    );
}

function Opener({ permissions, highlight }: { permissions: string[]; highlight?: string[] }) {
    const open = usePersonOpener(permissions);
    return (
        <button type="button" onClick={() => open(17, highlight)}>
            Тарас Мельничук
        </button>
    );
}

function renderOpener(permissions: string[], highlight?: string[]) {
    return render(
        <MemoryRouter initialEntries={['/panel/people/list']}>
            <Routes>
                <Route
                    path="*"
                    element={
                        <>
                            <Opener
                                permissions={permissions}
                                {...(highlight ? { highlight } : {})}
                            />
                            <Where />
                        </>
                    }
                />
            </Routes>
        </MemoryRouter>,
    );
}

describe('usePersonOpener', () => {
    it('opens the drawer over the list for a reader of cards', async () => {
        const user = userEvent.setup();
        renderOpener(['access_control_panel', 'submit_reports']);

        await user.click(screen.getByRole('button', { name: 'Тарас Мельничук' }));

        expect(screen.getByText('at:/panel/people/list?person=17')).toBeInTheDocument();
    });

    it('opens the page for a reader the server reads no cards for (HR)', async () => {
        const user = userEvent.setup();
        renderOpener(['view_all_logs', 'register_workers']);

        await user.click(screen.getByRole('button', { name: 'Тарас Мельничук' }));

        expect(screen.getByText('at:/panel/people/17')).toBeInTheDocument();
    });

    it('opens the page with the blanks ringed, whoever reads it', async () => {
        const user = userEvent.setup();
        renderOpener(['access_control_panel', 'submit_reports'], ['phone', 'photo']);

        await user.click(screen.getByRole('button', { name: 'Тарас Мельничук' }));

        expect(screen.getByText('at:/panel/people/17 highlight:phone+photo')).toBeInTheDocument();
    });
});

describe('the panel lending «Відкрити сторінку» to the drawer', () => {
    const wrapper = ({ children }: { children: ReactNode }) => <>{children}</>;

    it('says the page opens only while the panel lends it', () => {
        const reader = renderHook(() => usePersonPageOpens(), { wrapper });
        expect(reader.result.current).toBe(false);

        const lender = renderHook(({ open }) => useLendPersonPage(open), {
            initialProps: { open: true },
            wrapper,
        });
        expect(reader.result.current).toBe(true);

        act(() => lender.rerender({ open: false }));
        expect(reader.result.current).toBe(false);

        act(() => lender.rerender({ open: true }));
        expect(reader.result.current).toBe(true);
        // Leaving the panel takes the loan back.
        act(() => lender.unmount());
        expect(reader.result.current).toBe(false);
    });

    it('names the page by the person’s number', () => {
        expect(personPagePath(17)).toBe('/panel/people/17');
    });
});

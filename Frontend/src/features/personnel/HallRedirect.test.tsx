import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import HallRedirect, { HALL_TARGET } from './HallRedirect';

function Where() {
    const location = useLocation();
    return <p>{`${location.pathname}${location.search}`}</p>;
}

describe('the old hall address («Я-1»)', () => {
    it('lands on «Розподіл» in «Схема» mode', () => {
        render(
            <MemoryRouter initialEntries={['/hall']}>
                <Routes>
                    <Route path="/hall" element={<HallRedirect />} />
                    <Route path="/personnel" element={<Where />} />
                </Routes>
            </MemoryRouter>,
        );

        expect(screen.getByText('/personnel?mode=scheme')).toBeInTheDocument();
        expect(HALL_TARGET).toBe('/personnel?mode=scheme');
    });
});

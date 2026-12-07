import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import HelpPage from './HelpPage';

function renderAt(path: string) {
    const user = userEvent.setup();
    render(
        <MemoryRouter initialEntries={[path]}>
            <Routes>
                <Route path="/help" element={<HelpPage />} />
                <Route path="/help/:id" element={<HelpPage />} />
                <Route path="/cabinet" element={<p>кабінет</p>} />
            </Routes>
        </MemoryRouter>,
    );
    return user;
}

afterEach(() => {
    vi.unstubAllGlobals();
});

describe('HelpPage', () => {
    it('opens with no sign-in and asks the server nothing', () => {
        const fetchSpy = vi.fn();
        vi.stubGlobal('fetch', fetchSpy);
        renderAt('/help');
        expect(
            screen.getByRole('heading', { level: 1, name: 'Допомога за столом' }),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Початок зміни/ })).toHaveTextContent('6 кроків');
        expect(screen.getByText('Якщо не працює')).toBeInTheDocument();
        expect(fetchSpy).not.toHaveBeenCalled();
    });

    it('carries the home line of «СК-50» with the way to the cabinet', async () => {
        const user = renderAt('/help');
        expect(screen.getByText(/Зарплату й виробіток можна дивитися з дому/)).toBeInTheDocument();
        await user.click(screen.getByRole('link', { name: 'Відкрити кабінет' }));
        expect(screen.getByText('кабінет')).toBeInTheDocument();
    });

    it('searches as the worker types, opens a hit, and «Назад» keeps the words', async () => {
        const user = renderAt('/help');
        await user.type(screen.getByRole('searchbox', { name: 'Пошук у допомозі' }), 'не друкує');
        expect(screen.getByText(/^\d+ випад/)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: /Принтер не готовий/ }));
        expect(
            screen.getByRole('heading', { level: 3, name: 'Принтер не готовий' }),
        ).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Назад' }));
        expect(screen.getByRole('searchbox')).toHaveValue('не друкує');
    });

    it('says so when nothing is found', async () => {
        const user = renderAt('/help');
        await user.type(screen.getByRole('searchbox'), 'жирафа');
        expect(screen.getByText(/Нічого не знайдено/)).toBeInTheDocument();
    });

    it('opens a card straight from a link, and «Назад» goes up to the guide', async () => {
        const user = renderAt('/help/screen-no-link');
        expect(
            screen.getByRole('heading', { level: 3, name: "Немає зв'язку" }),
        ).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Назад' }));
        expect(screen.getByRole('button', { name: /Початок зміни/ })).toBeInTheDocument();
    });

    it('opens the start of a shift by its id', () => {
        renderAt('/help/start');
        expect(screen.getAllByRole('listitem')).toHaveLength(6);
    });

    it('answers a link to a card that is gone with a sentence and the way back', () => {
        renderAt('/help/no-such-card');
        expect(screen.getByText(/Такої сторінки в допомозі немає/)).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Відкрити допомогу' })).toHaveAttribute(
            'href',
            '/help',
        );
    });
});

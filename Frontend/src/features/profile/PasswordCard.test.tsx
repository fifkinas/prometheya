import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { foremanApi } from '@/api/foreman.api';
import { ToastProvider } from '@/components/ui';
import PasswordCard from './PasswordCard';

vi.mock('@/api/foreman.api', () => ({ foremanApi: { changePin: vi.fn() } }));

/**
 * «Р-10», the owner, 20.09.2026, item #15. The route existed; the only screen
 * that reached it was the curtain a director-issued password raises, so
 * somebody who simply wanted to replace their own had to ask a director — who
 * then knows the new one.
 *
 * The rules of what the route accepts are shared with that curtain
 * (`passwordRules`), and the two cases below are the ones a person actually
 * meets: a typo in the repeat, and the reassurance that the other devices are
 * gone and this one is not.
 */

function renderCard() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    render(<PasswordCard />, { wrapper });
}

async function fill(user: ReturnType<typeof userEvent.setup>, next: string, repeat: string) {
    await user.type(screen.getByLabelText('Поточний пароль'), 'стара-таємниця');
    await user.type(screen.getByLabelText('Новий пароль'), next);
    await user.type(screen.getByLabelText('Новий пароль ще раз'), repeat);
    await user.click(screen.getByRole('button', { name: 'Змінити пароль' }));
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('changing your own password', () => {
    it('sends the pair and says how many other devices went', async () => {
        vi.mocked(foremanApi.changePin).mockResolvedValue({ status: 'success', ended: 2 });
        const user = userEvent.setup();
        renderCard();

        await fill(user, 'нова-таємниця', 'нова-таємниця');

        expect(foremanApi.changePin).toHaveBeenCalledWith('стара-таємниця', 'нова-таємниця');
        expect(await screen.findByText(/Інших пристроїв завершено: 2/)).toBeInTheDocument();
    });

    it('says so plainly when there were no other devices', async () => {
        // «Інших пристроїв завершено: 0» reads as a failure of something.
        vi.mocked(foremanApi.changePin).mockResolvedValue({ status: 'success', ended: 0 });
        const user = userEvent.setup();
        renderCard();

        await fill(user, 'нова-таємниця', 'нова-таємниця');

        expect(await screen.findByText(/Інших пристроїв не було/)).toBeInTheDocument();
    });

    it('catches a mistyped repeat before it reaches the wire', async () => {
        const user = userEvent.setup();
        renderCard();

        await fill(user, 'нова-таємниця', 'нова-таємницю');

        expect(await screen.findByRole('alert')).toHaveTextContent('Паролі не збігаються.');
        expect(foremanApi.changePin).not.toHaveBeenCalled();
    });

    it('refuses a new password shorter than the route accepts', async () => {
        const user = userEvent.setup();
        renderCard();

        await fill(user, '1234567', '1234567');

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Пароль має містити щонайменше 8 символів.',
        );
        expect(foremanApi.changePin).not.toHaveBeenCalled();
    });

    it('keeps the server’s refusal beside the form instead of in a toast', async () => {
        // Invariant 29: a write the server refused is never reported as done,
        // and «Поточний пароль невірний» belongs beside the field it is about.
        vi.mocked(foremanApi.changePin).mockRejectedValue(new Error('Поточний пароль невірний'));
        const user = userEvent.setup();
        renderCard();

        await fill(user, 'нова-таємниця', 'нова-таємниця');

        expect(await screen.findByRole('alert')).toHaveTextContent('Поточний пароль невірний');
        expect(screen.getByLabelText('Новий пароль')).toHaveValue('нова-таємниця');
    });
});

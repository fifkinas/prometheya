/**
 * Render tests for the station's lock card (A-1 remainder / F-6).
 *
 * Moved from the wall kiosk's `screens.test.tsx` when `/tablet` was retired
 * («СК-9b», 11.11.2026): the station page is the one screen that still asks
 * for the tablet password, and these cases pin what it shows and that it stays
 * accessible.
 */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import KioskUnlockScreen from './KioskUnlockScreen';
import { expectNoA11yViolations } from '@/test/a11y';

describe('KioskUnlockScreen', () => {
    it('sends the typed password and does not announce success itself', async () => {
        const onUnlock = vi.fn().mockResolvedValue(undefined);
        render(<KioskUnlockScreen onUnlock={onUnlock} />);

        await userEvent.type(screen.getByLabelText('Пароль планшета'), 'correct-horse');
        await userEvent.click(screen.getByRole('button', { name: 'Розблокувати' }));

        expect(onUnlock).toHaveBeenCalledWith('correct-horse');
    });

    it('cannot be submitted empty — that would spend a rate-limit attempt for nothing', () => {
        render(<KioskUnlockScreen onUnlock={vi.fn()} />);
        expect(screen.getByRole('button', { name: 'Розблокувати' })).toBeDisabled();
    });

    it('shows what the server refused with, and clears the field to retype', async () => {
        const onUnlock = vi.fn().mockRejectedValue(new Error('Невірний пароль планшета'));
        render(<KioskUnlockScreen onUnlock={onUnlock} />);

        const field = screen.getByLabelText('Пароль планшета');
        await userEvent.type(field, 'wrong');
        await userEvent.click(screen.getByRole('button', { name: 'Розблокувати' }));

        expect(await screen.findByText('Невірний пароль планшета')).toBeInTheDocument();
        expect(field).toHaveValue('');
    });

    it('has no accessibility violations', async () => {
        const { container } = render(<KioskUnlockScreen onUnlock={vi.fn()} />);
        await expectNoA11yViolations(container);
    });
});

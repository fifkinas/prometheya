import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import BatteryPicker from './BatteryPicker';

/**
 * Step 2 of the output form, and the emptiness under it.
 *
 * The tags were drawn over a bare grid, so a tag matching no active model and
 * a plant with no active models at all looked exactly alike: an empty strip
 * under four buttons. Neither said that «Додати» was never going to light up,
 * and neither said what to do next (C-15).
 */
const EVE = { id: '1', name: 'PRO-6S3P-EVE50E', norm: 40 };
const MOLICEL = { id: '2', name: 'PRO-4S2P-P42A', norm: 30 };

describe('BatteryPicker', () => {
    it('lists the active models', () => {
        render(<BatteryPicker batteries={[EVE, MOLICEL]} selectedId="" onSelect={vi.fn()} />);

        expect(screen.getByRole('button', { name: EVE.name })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: MOLICEL.name })).toBeInTheDocument();
    });

    it('says which tag is empty, and puts the whole list back', async () => {
        render(<BatteryPicker batteries={[EVE]} selectedId="" onSelect={vi.fn()} />);

        await userEvent.click(screen.getByRole('button', { name: 'Molicel' }));
        expect(screen.getByText('За тегом порожньо')).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Показати всі' }));
        expect(screen.getByRole('button', { name: EVE.name })).toBeInTheDocument();
    });

    it('names the real problem when no model is active at all', () => {
        // Nothing the foreman can do from this screen, so there is no button —
        // what he needs is to know it is not his tablet being broken.
        render(<BatteryPicker batteries={[]} selectedId="" onSelect={vi.fn()} />);

        expect(screen.getByText('Активних моделей немає')).toBeInTheDocument();
        expect(screen.getByText(/панелі керування/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Показати всі' })).not.toBeInTheDocument();
    });
});

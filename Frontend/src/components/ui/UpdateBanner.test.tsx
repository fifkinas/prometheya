import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { UpdateBanner } from './UpdateBanner';
import { useAppUpdate } from '@/hooks/useAppUpdate';

/**
 * Until 28.08.2026 this banner was dead code: the PWA registered with
 * `registerType: 'autoUpdate'`, whose client reloads the page the moment a new
 * service worker activates — including when another tab activates it — and the
 * `onNeedRefresh` branch that feeds this store was never reached. That reload
 * is what the owner reported as «страница перезагружается 2 раз, хаотично».
 * The register type is `prompt` now, and this is the prompt.
 */
describe('UpdateBanner', () => {
    beforeEach(() => {
        useAppUpdate.setState({ needRefresh: false, applyUpdate: null });
    });

    it('renders nothing until a new version is announced', () => {
        render(<UpdateBanner />);

        expect(screen.queryByRole('status')).not.toBeInTheDocument();
    });

    it('appears on announce and applies the update only when asked to', async () => {
        const user = userEvent.setup();
        const apply = vi.fn();
        render(<UpdateBanner />);

        useAppUpdate.getState().announce(apply);

        expect(await screen.findByText('Доступне оновлення системи.')).toBeInTheDocument();
        // Announcing must not reload by itself — that is the whole point.
        expect(apply).not.toHaveBeenCalled();

        await user.click(screen.getByRole('button', { name: 'Оновити зараз' }));
        expect(apply).toHaveBeenCalledTimes(1);
    });

    it('can be put off until the form on screen is finished', async () => {
        const user = userEvent.setup();
        const apply = vi.fn();
        render(<UpdateBanner />);
        useAppUpdate.getState().announce(apply);

        await user.click(await screen.findByRole('button', { name: 'Пізніше' }));

        expect(screen.queryByRole('status')).not.toBeInTheDocument();
        expect(apply).not.toHaveBeenCalled();
    });
});

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { UpdateBanner } from './UpdateBanner';
import { useAppUpdate } from '@/hooks/useAppUpdate';

/**
 * Until 28.08.2026 this banner was dead code: the PWA registered with
 * `registerType: 'autoUpdate'`, whose client reloads the page the moment a new
 * service worker activates — including when another tab activates it — and the
 * `onNeedRefresh` branch that feeds this store was never reached. That reload
 * is what the owner reported as «страница перезагружается 2 раз, хаотично».
 * The register type is `prompt` now. Since «Ю-7» the app applies the build
 * itself at a safe moment, and this banner is the fallback the scheduler
 * raises (`nag`) after a quarter of an hour without one.
 */
describe('UpdateBanner', () => {
    beforeEach(() => {
        useAppUpdate.setState({ needRefresh: false, applyUpdate: null, dismissedAt: null });
    });

    it('renders nothing until the nag, even with a build waiting', () => {
        render(<UpdateBanner />);
        expect(screen.queryByRole('status')).not.toBeInTheDocument();

        act(() => useAppUpdate.getState().announce(vi.fn()));
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
    });

    it('appears on the nag and applies the update only when asked to', async () => {
        const user = userEvent.setup();
        const apply = vi.fn();
        render(<UpdateBanner />);

        useAppUpdate.getState().announce(apply);
        useAppUpdate.getState().nag();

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
        useAppUpdate.getState().nag();

        await user.click(await screen.findByRole('button', { name: 'Пізніше' }));

        expect(screen.queryByRole('status')).not.toBeInTheDocument();
        expect(apply).not.toHaveBeenCalled();
        // The next nag counts from here.
        expect(useAppUpdate.getState().dismissedAt).not.toBeNull();
    });
});

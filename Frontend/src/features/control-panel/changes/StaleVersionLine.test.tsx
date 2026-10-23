import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { reloadToNewVersion, SW_UPDATE_WAIT_MS, useAppUpdate } from '@/hooks/useAppUpdate';
import StaleVersionLine from './StaleVersionLine';

vi.mock('@/hooks/useAppUpdate', async (importOriginal) => {
    const real = await importOriginal<typeof import('@/hooks/useAppUpdate')>();
    return { ...real, reloadToNewVersion: vi.fn(() => Promise.resolve()) };
});

describe('StaleVersionLine («Ю», decision 7)', () => {
    afterEach(() => vi.clearAllMocks());

    it('says the site was updated, and to which version, when the server is ahead', async () => {
        render(<StaleVersionLine bundle="1.02.07" serverVersion="1.02.08" />);
        expect(
            screen.getByText(
                'Сайт оновлено до версії 1.02.08 — оновиться сам, щойно ви відійдете від екрана',
            ),
        ).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Оновити зараз' }));
        expect(reloadToNewVersion).toHaveBeenCalledOnce();
    });

    it('says nothing while the versions agree, after a rollback, or with a local build on either side', () => {
        const { rerender } = render(<StaleVersionLine bundle="1.02.08" serverVersion="1.02.08" />);
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
        rerender(<StaleVersionLine bundle="dev" serverVersion="1.02.08" />);
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
        rerender(<StaleVersionLine bundle="1.02.07" serverVersion={undefined} />);
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
        // A rollback: the server went back to an older build than this tab.
        rerender(<StaleVersionLine bundle="1.02.08" serverVersion="1.02.07" />);
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
    });
});

describe('reloadToNewVersion', () => {
    // The real one, not the mock above.
    let real: typeof reloadToNewVersion;
    beforeEach(async () => {
        real = (
            await vi.importActual<typeof import('@/hooks/useAppUpdate')>('@/hooks/useAppUpdate')
        ).reloadToNewVersion;
        useAppUpdate.setState({ needRefresh: false, applyUpdate: null });
    });
    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    it('applies a build that is already waiting, without a plain reload', async () => {
        const apply = vi.fn();
        const reload = vi.fn();
        useAppUpdate.getState().announce(apply);
        await real(reload);
        expect(apply).toHaveBeenCalledOnce();
        expect(reload).not.toHaveBeenCalled();
    });

    it('asks the worker to look, and applies the build it announces', async () => {
        const apply = vi.fn();
        const reload = vi.fn();
        const update = vi.fn(() => {
            useAppUpdate.getState().announce(apply);
            return Promise.resolve();
        });
        vi.stubGlobal('navigator', {
            serviceWorker: { getRegistration: () => Promise.resolve({ update }) },
        });
        await real(reload);
        expect(update).toHaveBeenCalledOnce();
        expect(apply).toHaveBeenCalledOnce();
        expect(reload).not.toHaveBeenCalled();
    });

    it('reloads the page when the worker finds nothing in time', async () => {
        vi.useFakeTimers();
        const reload = vi.fn();
        vi.stubGlobal('navigator', {
            serviceWorker: {
                getRegistration: () => Promise.resolve({ update: () => Promise.resolve() }),
            },
        });
        const done = real(reload);
        await vi.advanceTimersByTimeAsync(SW_UPDATE_WAIT_MS + 1);
        await done;
        expect(reload).toHaveBeenCalledOnce();
    });

    it('reloads the page where there is no service worker at all', async () => {
        const reload = vi.fn();
        vi.stubGlobal('navigator', {});
        await real(reload);
        expect(reload).toHaveBeenCalledOnce();
    });
});

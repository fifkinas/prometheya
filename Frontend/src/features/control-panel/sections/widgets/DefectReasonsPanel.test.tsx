import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import DefectReasonsPanel from './DefectReasonsPanel';
import { directorApi, type DefectReasonRow } from '@/api/director.api';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getDefectReasons: vi.fn(),
        createDefectReason: vi.fn(),
        setDefectReasonRetired: vi.fn(),
        deleteDefectReason: vi.fn(),
    },
}));

const CRACK: DefectReasonRow = { id: 7, code: 'Тріщина корпусу', is_retired: false };

function renderPanel({ canManage = true }: { canManage?: boolean } = {}) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return { queryClient, ...render(<DefectReasonsPanel canManage={canManage} />, { wrapper }) };
}

const deleteButton = () =>
    screen.getByRole('button', { name: 'Видалити причину «Тріщина корпусу»' });

/**
 * The dictionary already had the reversible half of the choice — «Вивести»
 * takes a word out of the foreman's dropdown and leaves it in every record
 * that names it. This is the other half, for the entry that should never have
 * been typed, and it is the one that cannot be tapped back.
 */
describe('deleting a defect reason', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(directorApi.getDefectReasons).mockResolvedValue([CRACK]);
        vi.mocked(directorApi.deleteDefectReason).mockResolvedValue({
            status: 'success',
            data: { id: 7, code: 'Тріщина корпусу', work_logs: 4 },
        });
    });

    it('draws a delete beside every reason for whoever may edit the dictionary', async () => {
        renderPanel();
        await screen.findByText('Тріщина корпусу');

        expect(deleteButton()).toBeInTheDocument();
    });

    it('offers none of it to a viewer who may only read the list', async () => {
        renderPanel({ canManage: false });
        await screen.findByText('Тріщина корпусу');

        expect(screen.queryByRole('button', { name: /Видалити причину/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Вивести' })).not.toBeInTheDocument();
    });

    it('promises the records keep the words they were filed under', async () => {
        renderPanel();
        await screen.findByText('Тріщина корпусу');

        await userEvent.click(deleteButton());
        const dialog = await screen.findByRole('dialog');

        expect(
            within(dialog).getByText(/Записи браку в журналах збережуть цю причину як текст/),
        ).toBeInTheDocument();
        // And points at the reversible half for the case that wants it.
        expect(within(dialog).getByText(/«Вивести»/)).toBeInTheDocument();
    });

    it('will not fire until the label has been typed back', async () => {
        renderPanel();
        await screen.findByText('Тріщина корпусу');

        await userEvent.click(deleteButton());
        const dialog = await screen.findByRole('dialog');
        const go = within(dialog).getByRole('button', { name: 'Видалити назавжди' });
        const box = screen.getByLabelText(/Щоб підтвердити, введіть «Тріщина корпусу»/);

        expect(go).toBeDisabled();

        await userEvent.type(box, 'Тріщина');
        expect(go).toBeDisabled();

        await userEvent.type(box, ' корпусу');
        expect(go).toBeEnabled();

        await userEvent.click(go);

        await waitFor(() => {
            expect(directorApi.deleteDefectReason).toHaveBeenCalledWith(7);
        });
    });

    it('refetches the list the tablets share once the reason is gone', async () => {
        // The tablet holds its own copy of this dictionary for an hour, so a
        // deleted reason would otherwise keep appearing in the foreman's
        // dropdown until that copy happened to expire.
        const { queryClient } = renderPanel();
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
        await screen.findByText('Тріщина корпусу');

        await userEvent.click(deleteButton());
        await userEvent.type(screen.getByLabelText(/Щоб підтвердити/), 'Тріщина корпусу');
        await userEvent.click(
            within(await screen.findByRole('dialog')).getByRole('button', {
                name: 'Видалити назавжди',
            }),
        );

        expect(
            await screen.findByText(/Причину «Тріщина корпусу» видалено зі списку/),
        ).toBeInTheDocument();
        const keys = invalidate.mock.calls.map((call) => JSON.stringify(call[0]?.queryKey));
        expect(keys).toContain(JSON.stringify(['director', 'quality', 'reasons']));
        expect(keys).toContain(JSON.stringify(['foreman', 'defect-options']));
    });

    it('says what went wrong in the server’s own words', async () => {
        vi.mocked(directorApi.deleteDefectReason).mockRejectedValue(
            new Error('Причину браку не знайдено'),
        );
        renderPanel();
        await screen.findByText('Тріщина корпусу');

        await userEvent.click(deleteButton());
        await userEvent.type(screen.getByLabelText(/Щоб підтвердити/), 'Тріщина корпусу');
        await userEvent.click(
            within(await screen.findByRole('dialog')).getByRole('button', {
                name: 'Видалити назавжди',
            }),
        );

        expect(await screen.findByText('Причину браку не знайдено')).toBeInTheDocument();
    });
});

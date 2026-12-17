import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { staffApi, type MergePreview } from '@/api/staff.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import MergeWorkersModal from './MergeWorkersModal';
import { signInLines, tableLine } from './mergeWords';

vi.mock('@/api/admin.api', () => ({ adminApi: { restoreWorker: vi.fn() } }));
vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession: vi.fn() } }));
vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return {
        ...actual,
        staffApi: {
            getSpecializations: vi.fn(),
            getMergePreview: vi.fn(),
            mergeWorkers: vi.fn(),
        },
    };
});

const noSignIn = { password: false, telegram: false, trusted_phones: 0, last_seen: null };

function plan(over: Partial<MergePreview> = {}): MergePreview {
    return {
        removed: {
            id: 41,
            full_name: 'Мельничук Тарас',
            unique_code: '0412',
            specialization: 'solderer',
            archived: false,
            archive_reason: null,
            sign_in: {
                password: true,
                telegram: true,
                trusted_phones: 1,
                last_seen: '2026-11-20T09:00:00+02:00',
            },
        },
        kept: {
            id: 17,
            full_name: 'Мельничук Тарас Іванович',
            unique_code: '0177',
            specialization: 'solderer',
            archived: false,
            archive_reason: null,
            sign_in: noSignIn,
        },
        gains: ['Телефон'],
        gain_lines: [
            'Телефон +380000000101 перейде на картку № 0177: за цим номером людина входитиме з телефона. Перевірте, що це її номер.',
        ],
        sign_in_note:
            'Вхід картки-дубля не переноситься: її пароль, Telegram і довірені телефони стираються, а її бейдж перестає діяти. Людині потрібен бейдж картки № 0177.',
        sign_in_warning:
            'Увага: на картці-дублі № 0412 налаштовано вхід (пароль, Telegram, довірений телефон), а на картці № 0177, що залишається, - ні. Якщо людина користується карткою № 0412, залиште її.',
        tables: [
            {
                key: 'attendances.worker_id',
                kind: 'MARKS',
                label: 'явка',
                moved: 3,
                voided: 1,
                aside: 0,
                dropped: 0,
            },
        ],
        blockers: [],
        warnings: [],
        kept_archived: false,
        digest: 'd'.repeat(64),
        ...over,
    };
}

function renderModal(onMerged = vi.fn(), onClose = vi.fn()) {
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
    render(
        <MergeWorkersModal
            isOpen
            removedId={41}
            keptId={17}
            onClose={onClose}
            onMerged={onMerged}
        />,
        { wrapper },
    );
    return { onMerged, onClose };
}

describe('MergeWorkersModal', () => {
    beforeEach(() => {
        vi.mocked(staffApi.getMergePreview).mockReset();
        vi.mocked(staffApi.mergeWorkers).mockReset();
    });

    it('draws both cards with their sign-in row, the fixed sentence and the warning', async () => {
        vi.mocked(staffApi.getMergePreview).mockResolvedValue(plan());
        renderModal();

        expect(await screen.findByText('Залишається - № 0177')).toBeInTheDocument();
        expect(screen.getByText('Видаляється - № 0412')).toBeInTheDocument();
        expect(screen.getAllByText('пароль - є')).toHaveLength(1);
        expect(screen.getAllByText('пароль - немає')).toHaveLength(1);
        expect(screen.getByText(/Вхід картки-дубля не переноситься/)).toBeInTheDocument();
        expect(screen.getByText(/Увага: на картці-дублі № 0412/)).toBeInTheDocument();
        expect(screen.getByText('явка: перенесено 3, скасовано 1')).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: 'Об’єднати: видалити № 0412, залишити № 0177' }),
        ).toBeEnabled();
    });

    it('«Залишити № {dup}» swaps the cards and reads the preview again', async () => {
        vi.mocked(staffApi.getMergePreview).mockResolvedValue(plan());
        renderModal();
        await userEvent.click(await screen.findByRole('button', { name: 'Залишити № 0412' }));
        await waitFor(() => expect(staffApi.getMergePreview).toHaveBeenLastCalledWith(17, 41));
    });

    it('a blocker disables the button and names itself under it', async () => {
        vi.mocked(staffApi.getMergePreview).mockResolvedValue(
            plan({
                blockers: ['Картка, що залишається, в архіві: спершу відновіть картку з архіву'],
                kept_archived: true,
            }),
        );
        renderModal();
        const button = await screen.findByRole('button', {
            name: 'Об’єднати: видалити № 0412, залишити № 0177',
        });
        expect(button).toBeDisabled();
        expect(
            screen.getByText(
                'Об’єднати не можна: Картка, що залишається, в архіві: спершу відновіть картку з архіву',
            ),
        ).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: 'Відновити з архіву № 0177' }),
        ).toBeInTheDocument();
    });

    it('a refused merge says the server’s sentence and nothing closes', async () => {
        vi.mocked(staffApi.getMergePreview).mockResolvedValue(plan());
        vi.mocked(staffApi.mergeWorkers).mockRejectedValue(
            new ApiError(409, {
                detail: 'Дані змінилися - перегляньте ще раз',
                code: 'merge_stale',
            }),
        );
        const { onMerged, onClose } = renderModal();
        await userEvent.click(
            await screen.findByRole('button', {
                name: 'Об’єднати: видалити № 0412, залишити № 0177',
            }),
        );
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Дані змінилися - перегляньте ще раз',
        );
        expect(onClose).not.toHaveBeenCalled();
        expect(onMerged).not.toHaveBeenCalled();
        // The stale plan is read again by itself.
        await waitFor(() => expect(staffApi.getMergePreview).toHaveBeenCalledTimes(2));
    });

    it('a merge the server did closes, says what happened and lands on the kept card', async () => {
        vi.mocked(staffApi.getMergePreview).mockResolvedValue(plan());
        vi.mocked(staffApi.mergeWorkers).mockResolvedValue({ status: 'success', data: {} });
        const { onMerged, onClose } = renderModal();
        await userEvent.click(
            await screen.findByRole('button', {
                name: 'Об’єднати: видалити № 0412, залишити № 0177',
            }),
        );
        await waitFor(() => expect(onMerged).toHaveBeenCalledWith(17));
        expect(onClose).toHaveBeenCalled();
        expect(staffApi.mergeWorkers).toHaveBeenCalledWith(41, 17, 'd'.repeat(64));
        expect(
            await screen.findByText(
                'Картки об’єднано: № 0412 видалено, записи перенесено на № 0177',
            ),
        ).toBeInTheDocument();
    });
});

describe('the words of the preview', () => {
    it('E4: booleans and counts, «не було» without a last sign-in', () => {
        expect(signInLines(noSignIn)).toEqual([
            'пароль - немає',
            'Telegram - ні',
            'довірених телефонів - 0',
            'останній вхід - не було',
        ]);
    });

    it('a table line names only what happens', () => {
        expect(
            tableLine({
                key: 'k',
                kind: 'DROP',
                label: 'сесії',
                moved: 0,
                voided: 0,
                aside: 0,
                dropped: 2,
            }),
        ).toBe('сесії: стерто 2');
    });
});

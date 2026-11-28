import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { staffApi, type DuplicateCard, type Duplicates } from '@/api/staff.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import DuplicatesPanel from './DuplicatesPanel';

vi.mock('@/api/admin.api', () => ({ adminApi: { restoreWorker: vi.fn(), getStaff: vi.fn() } }));
vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession: vi.fn() } }));
vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return {
        ...actual,
        staffApi: {
            getSpecializations: vi.fn(),
            getDuplicates: vi.fn(),
            getRemovals: vi.fn(),
            markDistinct: vi.fn(),
            unmarkDistinct: vi.fn(),
            getMergePreview: vi.fn(),
        },
    };
});

const card = (over: Partial<DuplicateCard>): DuplicateCard => ({
    id: 1,
    full_name: 'Савчук Тарас Олегович',
    number: '0101',
    post_label: 'Паяльник',
    archived: false,
    archive_reason: null,
    registered_by: 'Кадри',
    registered_at: '2026-11-18T09:12:00+02:00',
    marks: 12,
    output: 40,
    ...over,
});

const LIST: Duplicates = {
    open: [
        {
            key: '1-2',
            kind: 'likely',
            verdict: 'схоже ім’я',
            suggested_kept_id: 1,
            cards: [
                card({}),
                card({ id: 2, full_name: 'Савчук Тарас', number: '0102', marks: 1, output: 0 }),
            ],
        },
    ],
    distinct: [
        {
            a: 5,
            b: 6,
            cards: [
                { id: 5, full_name: 'Гнатюк Остап', number: '0105', archived: false },
                { id: 6, full_name: 'Гнатюк Остап Ілліч', number: '0106', archived: false },
            ],
            marked_by: 'Програміст',
            marked_at: '2026-11-20T10:00:00+02:00',
        },
    ],
};

function renderPanel(onOpen = vi.fn()) {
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
    render(<DuplicatesPanel onOpen={onOpen} />, { wrapper });
    return { onOpen };
}

describe('DuplicatesPanel', () => {
    beforeEach(() => {
        localStorage.clear();
        vi.mocked(staffApi.getDuplicates).mockReset();
        vi.mocked(staffApi.getRemovals).mockResolvedValue([
            {
                id: 9,
                kind: 'merged',
                removed_at: '2026-11-18T12:00:00+02:00',
                removed_by: 'Програміст',
                full_name: 'Бондаренко Марія',
                number: '0090',
                kept: { id: 3, full_name: 'Бондаренко Марія Олегівна', number: '0003' },
                phone: '+380000000101',
                email: 'm.dup@example.test',
            },
        ]);
        vi.mocked(staffApi.markDistinct).mockResolvedValue({ status: 'success' });
    });

    it('draws a pair with its verdict, what each card holds, and the two actions', async () => {
        vi.mocked(staffApi.getDuplicates).mockResolvedValue(LIST);
        renderPanel();
        expect(await screen.findByText('схоже ім’я')).toBeInTheDocument();
        expect(screen.getByText('Позначок явки: 12 · рядків виробітку: 40')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Об’єднати…' })).toBeInTheDocument();
        expect(screen.getByText('Позначено як різних людей · 1')).toBeInTheDocument();
        expect(await screen.findByText('Об’єднані та видалені картки · 1')).toBeInTheDocument();
    });

    it('«Це різні люди» sends the pair without asking', async () => {
        vi.mocked(staffApi.getDuplicates).mockResolvedValue(LIST);
        renderPanel();
        await userEvent.click(await screen.findByRole('button', { name: 'Це різні люди' }));
        await waitFor(() => expect(staffApi.markDistinct).toHaveBeenCalledWith(1, 2));
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('with no open pair it says so, and the folds stay', async () => {
        vi.mocked(staffApi.getDuplicates).mockResolvedValue({ ...LIST, open: [] });
        renderPanel();
        expect(await screen.findByText('Схожих карток немає')).toBeInTheDocument();
        expect(screen.getByText('Позначено як різних людей · 1')).toBeInTheDocument();
    });

    it('a failed read names its cause and offers the retry', async () => {
        vi.mocked(staffApi.getDuplicates).mockRejectedValue(new Error('Сервер не відповідає'));
        renderPanel();
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Не вдалося прочитати можливі дублі: Сервер не відповідає',
        );
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });

    it('a removed card opens to its phone and e-mail, and links to the kept card', async () => {
        vi.mocked(staffApi.getDuplicates).mockResolvedValue(LIST);
        const { onOpen } = renderPanel();
        await userEvent.click(await screen.findByText('Об’єднані та видалені картки · 1'));
        await userEvent.click(await screen.findByRole('button', { name: /Бондаренко Марія/ }));
        expect(screen.getByText('+380000000101')).toBeInTheDocument();
        expect(screen.getByText('m.dup@example.test')).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: '№ 0003' }));
        expect(onOpen).toHaveBeenCalledWith(3);
    });
});

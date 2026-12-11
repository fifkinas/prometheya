import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { changesApi, ChangesSchema, type ChangesList } from '@/api/changes.api';
import { validateStrict } from '@/api/validate';
import { ToastProvider } from '@/components/ui';
import ChangesTab from './ChangesTab';

vi.mock('@/api/changes.api', async (importOriginal) => {
    const real = await importOriginal<typeof import('@/api/changes.api')>();
    return {
        ...real,
        changesApi: { list: vi.fn(), markSeen: vi.fn(), exportXlsx: vi.fn() },
    };
});

// «Today» on the plant's clock, so the default period and the file name are fixed.
vi.mock('@/lib/date', async (importOriginal) => {
    const real = await importOriginal<typeof import('@/lib/date')>();
    return { ...real, todayKyivISO: () => '2026-10-18' };
});

const LIST: ChangesList = {
    version: '1.02.07',
    built_at: '2026-10-16T14:58:00Z',
    seen_at: null,
    kinds: [
        { id: 'new', label: 'Нове' },
        { id: 'fixed', label: 'Виправлено' },
        { id: 'changed', label: 'Змінено' },
        { id: 'removed', label: 'Прибрано' },
    ],
    sections: [
        { id: 'people', label: 'Люди', panel: true },
        { id: 'payments', label: 'Оплати', panel: true },
        { id: 'station', label: 'Екран столу', panel: false },
    ],
    // Newest first, as the server sends it.
    entries: [
        {
            at: '2026-10-16T17:51:00+03:00',
            kind: 'new',
            section: 'people',
            text: 'Люди: нова кнопка.',
            details: 'Була лише в меню.\nКнопка праворуч над таблицею.',
            by: 'Стас, програміст',
        },
        {
            at: '2026-10-16T09:05:00+03:00',
            kind: 'fixed',
            section: 'payments',
            text: 'Оплати: виправлено суму.',
            by: 'Стас, програміст',
        },
        {
            at: '2026-10-14T12:00:00+03:00',
            kind: 'changed',
            section: 'station',
            text: 'Екран столу: інший шрифт.',
            by: 'Стас, програміст',
        },
        {
            at: '2026-08-01T10:00:00+03:00',
            kind: 'removed',
            section: 'people',
            text: 'Люди: давня зміна.',
            by: 'Стас, програміст',
        },
    ],
};

function renderTab() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ChangesTab />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.mocked(changesApi.list).mockResolvedValue(LIST);
    vi.mocked(changesApi.exportXlsx).mockResolvedValue(undefined);
});

afterEach(() => vi.clearAllMocks());

describe('ChangesTab («Ю»)', () => {
    it('is the shape the server answers', () => {
        expect(() => validateStrict(ChangesSchema, LIST, 'test')).not.toThrow();
    });

    it('heads the list with the version, the build time and the last change, in Kyiv', async () => {
        renderTab();
        expect(
            await screen.findByRole('heading', {
                name: 'Версія 1.02.07 · збірка Пт 16.10.2026 17:58',
            }),
        ).toBeInTheDocument();
        expect(screen.getByText('Остання зміна Пт 16.10.2026 17:51')).toBeInTheDocument();
    });

    it('groups the last thirty days by day, newest first, each row with time, chip, section and author', async () => {
        renderTab();
        const friday = await screen.findByRole('region', { name: "П'ятниця, 16 жовтня 2026" });
        const rows = within(friday).getAllByRole('listitem');
        expect(rows).toHaveLength(2);
        expect(rows[0]).toHaveTextContent('17:51');
        expect(within(rows[0]!).getByText('Нове')).toBeInTheDocument();
        expect(within(rows[0]!).getByText('Люди')).toBeInTheDocument();
        expect(within(rows[0]!).getByText('Стас, програміст')).toBeInTheDocument();
        expect(rows[1]).toHaveTextContent('09:05');
        expect(within(rows[1]!).getByText('Виправлено')).toBeInTheDocument();

        expect(screen.getByRole('region', { name: 'Середа, 14 жовтня 2026' })).toBeInTheDocument();
        // August is outside the default thirty days.
        expect(screen.queryByText('Люди: давня зміна.')).not.toBeInTheDocument();
        expect(screen.getByText('3 записи за цим фільтром')).toBeInTheDocument();
    });

    // jsdom has no layout; the classes are the contract (the «Ю» review).
    it('gives the chip and the section fixed widths from md up, so the sentences line up', async () => {
        renderTab();
        const friday = await screen.findByRole('region', { name: "П'ятниця, 16 жовтня 2026" });
        const rows = within(friday).getAllByRole('listitem');
        expect(within(rows[0]!).getByText('Люди').className).toContain('md:w-40');
        expect(within(rows[1]!).getByText('Оплати').className).toContain('md:w-40');
        expect(within(rows[0]!).getByText('Нове').closest('.md\\:w-28')).not.toBeNull();
        expect(within(rows[1]!).getByText('Виправлено').closest('.md\\:w-28')).not.toBeNull();
    });

    it('keeps each period label with its own date field at 375', async () => {
        renderTab();
        await screen.findByText('Люди: нова кнопка.');
        for (const name of ['Період від', 'Період до']) {
            const pair = screen.getByLabelText(name).closest('.whitespace-nowrap');
            expect(pair).not.toBeNull();
            expect(pair!.querySelectorAll('input')).toHaveLength(1);
        }
        expect(
            screen.getByRole('button', { name: 'весь час' }).closest('.whitespace-nowrap'),
        ).toBeNull();
    });

    it('shows everything on «весь час»', async () => {
        renderTab();
        await screen.findByText('Люди: нова кнопка.');
        await userEvent.click(screen.getByRole('button', { name: 'весь час' }));
        expect(screen.getByText('Люди: давня зміна.')).toBeInTheDocument();
        expect(screen.getByText('4 записи за цим фільтром')).toBeInTheDocument();
    });

    it('filters by kind and by section', async () => {
        renderTab();
        await screen.findByText('Люди: нова кнопка.');
        await userEvent.selectOptions(screen.getByLabelText('Тип'), 'fixed');
        expect(screen.getByText('Оплати: виправлено суму.')).toBeInTheDocument();
        expect(screen.queryByText('Люди: нова кнопка.')).not.toBeInTheDocument();

        await userEvent.selectOptions(screen.getByLabelText('Тип'), '');
        await userEvent.selectOptions(screen.getByLabelText('Розділ'), 'station');
        expect(screen.getByText('Екран столу: інший шрифт.')).toBeInTheDocument();
        expect(screen.queryByText('Оплати: виправлено суму.')).not.toBeInTheDocument();
    });

    it('says so when the period holds nothing', async () => {
        renderTab();
        await screen.findByText('Люди: нова кнопка.');
        await userEvent.selectOptions(screen.getByLabelText('Розділ'), 'payments');
        await userEvent.selectOptions(screen.getByLabelText('Тип'), 'removed');
        expect(screen.getByText('За цей період змін не було')).toBeInTheDocument();
    });

    it('asks for the workbook with the same filter the list shows', async () => {
        renderTab();
        await screen.findByText('Люди: нова кнопка.');
        await userEvent.selectOptions(screen.getByLabelText('Тип'), 'new');
        await userEvent.click(screen.getByRole('button', { name: 'Завантажити Excel' }));
        expect(changesApi.exportXlsx).toHaveBeenCalledWith(
            { from: '2026-09-19', to: '2026-10-18', kind: 'new', section: '' },
            'Нововведення_2026-09-19_2026-10-18.xlsx',
        );
    });

    it('names the file from the first entry on «весь час»', async () => {
        renderTab();
        await screen.findByText('Люди: нова кнопка.');
        await userEvent.click(screen.getByRole('button', { name: 'весь час' }));
        await userEvent.click(screen.getByRole('button', { name: 'Завантажити Excel' }));
        expect(changesApi.exportXlsx).toHaveBeenCalledWith(
            { from: '', to: '', kind: '', section: '' },
            'Нововведення_2026-08-01_2026-10-18.xlsx',
        );
    });

    it('says why the workbook did not come', async () => {
        vi.mocked(changesApi.exportXlsx).mockRejectedValue(
            new Error('Нововведення вивантажують лише директор і програміст.'),
        );
        renderTab();
        await screen.findByText('Люди: нова кнопка.');
        await userEvent.click(screen.getByRole('button', { name: 'Завантажити Excel' }));
        expect(
            await screen.findByText('Нововведення вивантажують лише директор і програміст.'),
        ).toBeInTheDocument();
    });

    it('says the list did not load, and offers to try again', async () => {
        vi.mocked(changesApi.list).mockRejectedValue(new Error('Немає звʼязку.'));
        renderTab();
        expect(await screen.findByText('Не вдалося завантажити нововведення')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Спробувати ще раз' })).toBeInTheDocument();
    });

    it('shows no «Докладніше» on an entry without details', async () => {
        renderTab();
        const friday = await screen.findByRole('region', { name: "П'ятниця, 16 жовтня 2026" });
        const rows = within(friday).getAllByRole('listitem');
        expect(within(rows[1]!).queryByRole('button', { name: /Докладніше/ })).toBeNull();
        expect(screen.getAllByRole('button', { name: /Докладніше/ })).toHaveLength(1);
    });

    it('opens the details in place on «Докладніше» and hides them on «Згорнути»', async () => {
        renderTab();
        await screen.findByText('Люди: нова кнопка.');
        expect(screen.queryByText('Була лише в меню.')).not.toBeInTheDocument();
        const more = screen.getByRole('button', { name: /Докладніше/ });
        expect(more).toHaveAttribute('aria-expanded', 'false');

        await userEvent.click(more);
        expect(screen.getByText('Була лише в меню.')).toBeInTheDocument();
        expect(screen.getByText('Кнопка праворуч над таблицею.')).toBeInTheDocument();
        const less = screen.getByRole('button', { name: /Згорнути/ });
        expect(less).toHaveAttribute('aria-expanded', 'true');

        await userEvent.click(less);
        expect(screen.queryByText('Була лише в меню.')).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Докладніше/ })).toBeInTheDocument();
    });
});

/**
 * «Телефони людей» on «Пристрої» («СК-30»): the questions outside the fold, the
 * list inside it in the people's order, and a forget that names what ends.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { devicesApi } from '@/api/devices.api';
import type { PlantPhone, PlantPhones } from '@/api/phones.schema';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import PhonesCard from './PhonesCard';

vi.mock('@/api/devices.api', () => ({
    devicesApi: { getPhones: vi.fn(), answerPhoneRequest: vi.fn(), forgetPhone: vi.fn() },
}));

function phone(over: Partial<PlantPhone> = {}): PlantPhone {
    return {
        id: 1,
        label: 'Android · Chrome',
        place: 'стіл A-1',
        first_seen_at: '2026-10-20T07:00:00+02:00',
        last_seen_at: '2026-11-01T07:00:00+02:00',
        state: 'trusted',
        trusted_at: '2026-10-20T07:00:00+02:00',
        trusted_word: 'керівником',
        revoked_at: null,
        revoked_reason: null,
        worker_id: 7,
        worker_name: 'Коваль Ірина',
        spec_order: 5,
        ...over,
    };
}

function renderCard(answer: Partial<PlantPhones>) {
    vi.mocked(devicesApi.getPhones).mockResolvedValue({
        status: 'success',
        requests: [],
        phones: [],
        ...answer,
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>
                    <PhonesCard />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
    return client;
}

async function openFold() {
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Відомі телефони/ }));
    return user;
}

beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
});

describe('PhonesCard', () => {
    it('says so when no phone is known yet, instead of an empty table', async () => {
        renderCard({});
        expect(await screen.findByText(/Жоден телефон ще не прив'язано/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Відомі телефони/ })).toBeNull();
    });

    it("a question stands outside the fold and goes to the panel's route", async () => {
        vi.mocked(devicesApi.answerPhoneRequest).mockResolvedValue({
            status: 'success',
            result: 'trusted',
            replaced: 0,
        });
        renderCard({
            phones: [phone()],
            requests: [
                {
                    request_id: 'req-9',
                    worker_id: 7,
                    worker_name: 'Коваль Ірина',
                    spec_order: 5,
                    label: 'iPhone · Safari',
                    place: 'стіл B-2',
                    asked_at: '2026-11-02T08:00:00+02:00',
                },
            ],
        });
        const user = userEvent.setup();
        expect(
            await screen.findByText('Нові телефони: Коваль Ірина - iPhone · Safari, стіл B-2'),
        ).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Це він/вона' }));
        await user.click(screen.getByRole('button', { name: 'Додати другий' }));
        await waitFor(() =>
            expect(devicesApi.answerPhoneRequest).toHaveBeenCalledWith('req-9', 'add'),
        );
    });

    it("lists phones in the people's order, not in the order they were last seen", async () => {
        renderCard({
            phones: [
                phone({ id: 1, worker_id: 2, worker_name: 'Яременко Олег' }),
                phone({ id: 2, worker_id: 1, worker_name: 'Іваненко Анна' }),
            ],
        });
        await openFold();
        const rows = screen.getAllByRole('listitem');
        expect(rows[0]).toHaveTextContent('Іваненко Анна');
        expect(rows[1]).toHaveTextContent('Яременко Олег');
    });

    it('the post comes before the surname', async () => {
        renderCard({
            phones: [
                phone({ id: 1, worker_id: 1, worker_name: 'Іваненко Анна', spec_order: 2 }),
                phone({ id: 2, worker_id: 2, worker_name: 'Яременко Олег', spec_order: 1 }),
            ],
        });
        await openFold();
        const rows = screen.getAllByRole('listitem');
        expect(rows[0]).toHaveTextContent('Яременко Олег');
        expect(rows[1]).toHaveTextContent('Іваненко Анна');
    });

    it('a filter states its own arithmetic', async () => {
        renderCard({
            phones: [
                phone({ id: 1, worker_id: 2, worker_name: 'Яременко Олег' }),
                phone({ id: 2, worker_id: 1, worker_name: 'Іваненко Анна' }),
            ],
        });
        const user = await openFold();
        await user.type(screen.getByLabelText('Знайти людину'), 'іван');
        expect(screen.getByText('Показано 1 з 2')).toBeInTheDocument();
        expect(screen.queryByText(/Яременко Олег/)).toBeNull();
    });

    it('the forget names the person and what ends, and only then goes', async () => {
        vi.mocked(devicesApi.forgetPhone).mockResolvedValue({ status: 'success' });
        renderCard({ phones: [phone({ id: 4 })] });
        const user = await openFold();
        await user.click(screen.getByRole('button', { name: 'Забути пристрій' }));

        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('Забути телефон: Коваль Ірина?');
        expect(dialog).toHaveTextContent('усі сеанси на ньому завершаться');
        expect(dialog).toHaveTextContent('Це єдиний телефон цієї людини');
        expect(dialog).toHaveTextContent('стане довіреним без жодного підтвердження');
        expect(devicesApi.forgetPhone).not.toHaveBeenCalled();

        await user.click(within(dialog).getByRole('button', { name: 'Забути пристрій' }));
        await waitFor(() => expect(devicesApi.forgetPhone).toHaveBeenCalledWith(4));
        expect(
            await screen.findByText(/Коваль Ірина: «Android · Chrome» забуто/),
        ).toBeInTheDocument();
    });

    it("a refused forget says the server's sentence and reports nothing as done", async () => {
        vi.mocked(devicesApi.forgetPhone).mockRejectedValue(
            new ApiError(404, { detail: 'Пристрій не знайдено' }),
        );
        renderCard({ phones: [phone()] });
        const user = await openFold();
        await user.click(screen.getByRole('button', { name: 'Забути пристрій' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Забути пристрій' }));
        expect(await screen.findByText('Пристрій не знайдено')).toBeInTheDocument();
        expect(screen.queryByText(/забуто, сеанси завершено/)).toBeNull();
    });

    it('a failed poll keeps the list it could not replace, and says so', async () => {
        const client = renderCard({ phones: [phone()] });
        await openFold();
        expect(await screen.findByText(/Коваль Ірина/)).toBeInTheDocument();

        vi.mocked(devicesApi.getPhones).mockRejectedValue(new ApiError(500, { detail: 'Збій' }));
        await client.refetchQueries();

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Список телефонів не оновився, показано останній',
        );
        expect(screen.getByText(/Коваль Ірина/)).toBeInTheDocument();
    });

    it('a failed read is said, with the way to try again', async () => {
        vi.mocked(devicesApi.getPhones).mockRejectedValue(new ApiError(500, { detail: 'Збій' }));
        const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(
            <QueryClientProvider client={client}>
                <ToastProvider>
                    <ConfirmProvider>
                        <PhonesCard />
                    </ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>,
        );
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Список телефонів не завантажився',
        );
    });
});

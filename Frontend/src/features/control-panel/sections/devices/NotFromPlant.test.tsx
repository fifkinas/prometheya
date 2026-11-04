/**
 * «Не з заводу» («СК-33»): what the card says for the shapes the server answers.
 *
 * What is pinned: a far login reads as the server's distance, the kind and the
 * table are words, an empty fortnight says so instead of drawing zeros, a plant
 * with no point set says why no distance is shown and who repairs it and claims
 * nothing about far logins, a list the server cut says it was cut, a phone gets
 * blocks instead of columns, a long list starts folded, and a failed read offers
 * to try again without losing the list it had.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { devicesApi, NotFromPlantPageSchema, type NotFromPlantPage } from '@/api/devices.api';

import NotFromPlant, { NotFromPlantList } from './NotFromPlant';

const FAR = {
    session_id: 1,
    worker_id: 7,
    worker_name: 'Зварник Коваль',
    archived: false,
    at: '2026-11-02T09:15:00+02:00',
    far_m: 3202,
    place: '≈ 3,2 км',
    device: 'Chrome на Android',
    kind: 'first',
    table: 'w1_0',
} as const;

function page(overrides: Partial<NotFromPlantPage> = {}): NotFromPlantPage {
    return { days: 14, plant_known: true, truncated: false, logins: [], ...overrides };
}

beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
});

describe('NotFromPlantList', () => {
    it('draws a far login with its distance, its kind and its table', () => {
        render(<NotFromPlantList page={page({ logins: [FAR] })} />);

        const row = screen.getByRole('row', { name: /Зварник Коваль/ });
        expect(within(row).getByText('≈ 3,2 км')).toBeInTheDocument();
        expect(within(row).getByText('перший телефон, стіл w1_0')).toBeInTheDocument();
        expect(within(row).getByText('Chrome на Android')).toBeInTheDocument();
        expect(within(row).getByText('02.11 о 09:15')).toBeInTheDocument();
    });

    it('names a scan at no table without one, and counts each reason', () => {
        render(
            <NotFromPlantList
                page={page({
                    logins: [
                        FAR,
                        {
                            ...FAR,
                            session_id: 2,
                            far_m: null,
                            place: 'відмовлено',
                            kind: 'seat',
                            table: null,
                        },
                        { ...FAR, session_id: 3, far_m: null, place: 'немає', kind: 'login' },
                    ],
                })}
            />,
        );

        expect(screen.getByText('Далеко: 1. Відмовлено: 1. Немає: 1.')).toBeInTheDocument();
        const table = within(screen.getByRole('table'));
        expect(table.getByText('скан коду')).toBeInTheDocument();
        expect(table.getByText('вхід, стіл w1_0')).toBeInTheDocument();
    });

    it('says an empty fortnight in words, with no table and no zeros', () => {
        render(<NotFromPlantList page={page()} />);

        expect(screen.getByText('За 14 днів таких входів не було.')).toBeInTheDocument();
        expect(screen.queryByRole('table')).not.toBeInTheDocument();
        expect(screen.queryByText(/Далеко:/)).not.toBeInTheDocument();
    });

    it('says why there is no distance, and who repairs it', () => {
        render(<NotFromPlantList page={page({ plant_known: false })} />);

        expect(screen.getByText(/Точку заводу на сервері не задано/)).toHaveTextContent(
            'Задає програміст.',
        );
    });

    it('names a person who has left, in the table and in the phone block', () => {
        render(<NotFromPlantList page={page({ logins: [{ ...FAR, archived: true }] })} />);

        expect(
            screen.getByRole('row', { name: /Зварник Коваль \(в архіві\)/ }),
        ).toBeInTheDocument();
        expect(within(screen.getByRole('list')).getByText(/в архіві/)).toBeInTheDocument();
    });

    it('draws each login as a block with a caption for the phone', () => {
        render(<NotFromPlantList page={page({ logins: [FAR] })} />);

        const block = within(screen.getByRole('listitem'));
        expect(block.getByText('Зварник Коваль')).toBeInTheDocument();
        expect(block.getByText('02.11 о 09:15')).toBeInTheDocument();
        expect(block.getByText(/Геопозиція:/)).toHaveTextContent('Геопозиція: ≈ 3,2 км');
        expect(block.getByText('перший телефон, стіл w1_0')).toBeInTheDocument();
        expect(block.getByText('Chrome на Android')).toBeInTheDocument();
    });

    it('starts a long list folded, with its count on the fold', () => {
        const logins = Array.from({ length: 21 }, (_, i) => ({ ...FAR, session_id: i + 1 }));
        render(<NotFromPlantList page={page({ logins })} />);

        const fold = screen.getByRole('button', { name: /Входи/ });
        expect(fold).toHaveAttribute('aria-expanded', 'false');
        expect(fold).toHaveTextContent('21');
        expect(screen.queryByRole('table')).not.toBeInTheDocument();
        expect(screen.getByText(/Далеко: 21\./)).toBeInTheDocument();
    });

    it('with no plant point claims nothing about far logins', () => {
        const { unmount } = render(<NotFromPlantList page={page({ plant_known: false })} />);

        expect(screen.queryByText('За 14 днів таких входів не було.')).not.toBeInTheDocument();
        expect(screen.getByText(/входів без геопозиції не було/)).toHaveTextContent(
            'без точки заводу не сказати',
        );
        unmount();

        render(
            <NotFromPlantList
                page={page({
                    plant_known: false,
                    logins: [{ ...FAR, far_m: null, place: 'відмовлено' }],
                })}
            />,
        );

        expect(screen.getByText('Відмовлено: 1. Немає: 0.')).toBeInTheDocument();
        expect(screen.queryByText(/Далеко/)).not.toBeInTheDocument();
    });

    it('a long list and a short one remember their folds apart', () => {
        const rows = (count: number) =>
            Array.from({ length: count }, (_, i) => ({ ...FAR, session_id: i + 1 }));
        const fold = () => screen.getByRole('button', { name: /Входи/ });

        const { rerender } = render(<NotFromPlantList page={page({ logins: rows(5) })} />);
        expect(fold()).toHaveAttribute('aria-expanded', 'true');

        rerender(<NotFromPlantList page={page({ logins: rows(300) })} />);
        expect(fold()).toHaveAttribute('aria-expanded', 'false');

        rerender(<NotFromPlantList page={page({ logins: rows(3) })} />);
        expect(fold()).toHaveAttribute('aria-expanded', 'true');
    });

    it('says a list the server cut is cut', () => {
        render(<NotFromPlantList page={page({ logins: [FAR], truncated: true })} />);

        expect(
            screen.getByText(/Показано лише найновіші 1, і числа рахують тільки їх\./),
        ).toBeInTheDocument();
    });

    it('takes the answer the backend writes and refuses a kind it does not know', () => {
        const body = page({ logins: [FAR] });

        expect(NotFromPlantPageSchema.parse(body)).toEqual(body);
        expect(() =>
            NotFromPlantPageSchema.parse({ ...body, logins: [{ ...FAR, kind: 'other' }] }),
        ).toThrow();
    });
});

describe('NotFromPlant', () => {
    function renderCard() {
        const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(
            <QueryClientProvider client={client}>
                <NotFromPlant />
            </QueryClientProvider>,
        );
        return client;
    }

    it('offers to try again when the first read fails', async () => {
        const read = vi
            .spyOn(devicesApi, 'getLoginsNotFromPlant')
            .mockRejectedValueOnce(new ApiError(502, null));
        renderCard();

        const alert = await screen.findByRole('alert');
        expect(alert).toHaveTextContent('Список не завантажився');
        expect(alert).not.toHaveTextContent('API Error');

        read.mockResolvedValueOnce(page({ logins: [FAR] }));
        fireEvent.click(screen.getByRole('button', { name: 'Завантажити ще раз' }));

        expect(await screen.findByRole('row', { name: /Зварник Коваль/ })).toBeInTheDocument();
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('says a try is running while it runs', async () => {
        const read = vi
            .spyOn(devicesApi, 'getLoginsNotFromPlant')
            .mockResolvedValueOnce(page({ logins: [FAR] }));
        const client = renderCard();
        await screen.findByRole('row', { name: /Зварник Коваль/ });

        read.mockRejectedValueOnce(new ApiError(502, null));
        await client.refetchQueries();
        const button = await screen.findByRole('button', { name: 'Завантажити ще раз' });

        read.mockReturnValueOnce(new Promise<NotFromPlantPage>(() => undefined));
        fireEvent.click(button);

        await waitFor(() => expect(button).toHaveAttribute('aria-busy', 'true'));
    });

    it('promises a distance only once a read says the plant has a point', async () => {
        vi.spyOn(devicesApi, 'getLoginsNotFromPlant').mockResolvedValue(page());
        renderCard();

        expect(screen.queryByText(/був далеко від заводу/)).not.toBeInTheDocument();
        expect(await screen.findByText(/був далеко від заводу/)).toBeInTheDocument();
    });

    it('with no plant point its subtitle promises nothing about distance', async () => {
        vi.spyOn(devicesApi, 'getLoginsNotFromPlant').mockResolvedValue(
            page({ plant_known: false }),
        );
        renderCard();

        await screen.findByText(/Точку заводу на сервері не задано/);
        expect(screen.getByText(/де телефон відмовив у геопозиції/)).toBeInTheDocument();
        expect(screen.queryByText(/був далеко від заводу/)).not.toBeInTheDocument();
    });

    it('keeps the list a failed refetch could not replace, and says so', async () => {
        const read = vi
            .spyOn(devicesApi, 'getLoginsNotFromPlant')
            .mockResolvedValueOnce(page({ logins: [FAR] }));
        const client = renderCard();
        await screen.findByRole('row', { name: /Зварник Коваль/ });

        read.mockRejectedValueOnce(new Error('Немає зв’язку із сервером.'));
        await client.refetchQueries();

        expect(await screen.findByRole('alert')).toHaveTextContent('Список не оновився');
        expect(screen.getByRole('row', { name: /Зварник Коваль/ })).toBeInTheDocument();
    });
});

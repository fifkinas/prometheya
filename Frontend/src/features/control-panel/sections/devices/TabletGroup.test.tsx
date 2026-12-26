import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import TabletGroup from './TabletGroup';
import { ApiError } from '@/api/client';
import {
    devicesApi,
    type StationTablet,
    type TabletCommandStatus,
    type TabletScreens,
} from '@/api/devices.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

vi.mock('@/api/devices.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/devices.api')>();
    return {
        ...actual,
        devicesApi: {
            getTabletScreens: vi.fn(),
            saveTabletScreens: vi.fn(),
            pressTabletScreens: vi.fn(),
            getTabletPin: vi.fn(),
            saveTabletPin: vi.fn(),
            sendTabletCommand: vi.fn(),
            moveTablet: vi.fn(),
            forgetTablet: vi.fn(),
            renameTablet: vi.fn(),
            setTabletScanner: vi.fn(),
        },
    };
});

/**
 * «Планшети столів» after «Т-13» and «Т-14»: the screens' block above the
 * list, each row's screen and lock, the two acts of our shell, and the
 * service PIN of the offline door for MANAGE_SYSTEM.
 */

function renderGroup(tablets: StationTablet[] = [], canManageSystem = false) {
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
    return render(<TabletGroup tablets={tablets} tables={[]} canManageSystem={canManageSystem} />, {
        wrapper,
    });
}

function screens(over: Partial<TabletScreens> = {}): TabletScreens {
    return {
        by_schedule: true,
        on_at: '07:00',
        off_at: '19:00',
        weekdays: 63,
        override: null,
        override_until: null,
        want: 'on',
        until: '2026-11-18T19:00:00+02:00',
        line: 'Увімкнені до 19:00',
        working_now: true,
        updated_by_name: 'Тест Директор',
        updated_at: '2026-11-17T14:02:00+02:00',
        reach: { seated: 5, online: 4, can_light: 3, can_darken: 4 },
        ...over,
    };
}

/** The tablet of a test table, in our shell, on the line. */
function tablet(over: Partial<StationTablet> = {}): StationTablet {
    return {
        id: 7,
        device_id: '0123456789abcdef0123456789abcdef',
        name: 'Планшет тесту',
        label_uk: 'Планшет тесту',
        model: 'SM-X200',
        app: 'Прометея 1.0.0',
        battery: 80,
        plugged: true,
        not_charging: false,
        unplugged_since: null,
        address: '192.168.0.150',
        workplace: { code: '1_1', label_uk: 'Збирання 1' },
        state: 'online',
        first_seen_at: '2026-11-17T06:00:00+02:00',
        last_seen_at: '2026-11-17T13:59:30+02:00',
        command: null,
        pilot: null,
        kiosk_id: 'k-test-1',
        carrier: 'shell',
        screen_on: true,
        dark_beat_at: null,
        screen_lock: null,
        ...over,
    };
}

function retire(over: Partial<TabletCommandStatus>): TabletCommandStatus {
    return {
        kind: 'retire_kiosk',
        status: 'fetched',
        sent_at: '2026-11-17T14:00:00+02:00',
        sent_by: 'Тест Директор',
        answered_at: null,
        error: '',
        to_label: null,
        deadline: '2026-11-17T14:10:00+02:00',
        ...over,
    };
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(devicesApi.getTabletScreens).mockResolvedValue(screens());
    vi.mocked(devicesApi.getTabletPin).mockResolvedValue({
        set: false,
        set_at: null,
        set_by_name: null,
    });
    vi.mocked(devicesApi.sendTabletCommand).mockResolvedValue({ status: 'success' });
});

describe('«Екрани планшетів» («Т-13»)', () => {
    it('says the state in the server’s words and who changed the plan', async () => {
        renderGroup();
        const block = await screen.findByRole('region', { name: 'Екрани планшетів' });
        expect(await within(block).findByText('Увімкнені до 19:00')).toBeInTheDocument();
        expect(within(block).getByText(/Розклад змінено .* - Тест Директор/)).toBeInTheDocument();
        expect(within(block).getByRole('switch', { name: /За розкладом/ })).toBeChecked();
        expect(within(block).getByLabelText('Вмикати о')).toHaveValue('07:00');
        expect(within(block).getByLabelText('Вимикати о')).toHaveValue('19:00');
        expect(within(block).getByRole('checkbox', { name: 'сб' })).toBeChecked();
        expect(within(block).getByRole('checkbox', { name: 'нд' })).not.toBeChecked();
    });

    it('in working hours asks before darkening and names the tables, then keeps the result line', async () => {
        vi.mocked(devicesApi.pressTabletScreens).mockResolvedValue(
            screens({
                line: 'Вимкнені до чт 07:00',
                want: 'off',
                result: 'Екрани гаснуть на 4 з 5 столів до чт 07:00.',
            }),
        );
        renderGroup();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Вимкнути всі екрани' }));
        const dialog = await screen.findByRole('dialog', {
            name: 'Зараз робочий час: екрани згаснуть на 4 столах. Вимкнути?',
        });
        expect(devicesApi.pressTabletScreens).not.toHaveBeenCalled();
        await user.click(within(dialog).getByRole('button', { name: 'Вимкнути всі екрани' }));

        await waitFor(() => expect(devicesApi.pressTabletScreens).toHaveBeenCalledWith('off'));
        expect(
            await screen.findByText('Екрани гаснуть на 4 з 5 столів до чт 07:00.'),
        ).toBeInTheDocument();
        expect(screen.getByText('Вимкнені до чт 07:00')).toBeInTheDocument();
    });

    it('outside the working hours darkens without a question', async () => {
        vi.mocked(devicesApi.getTabletScreens).mockResolvedValue(
            screens({
                working_now: false,
                reach: { seated: 1, online: 1, can_light: 1, can_darken: 1 },
            }),
        );
        vi.mocked(devicesApi.pressTabletScreens).mockResolvedValue(
            screens({ result: 'Екрани гаснуть на 1 з 1 столів до чт 07:00.' }),
        );
        renderGroup();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Вимкнути всі екрани' }));
        await waitFor(() => expect(devicesApi.pressTabletScreens).toHaveBeenCalledWith('off'));
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('«Увімкнути всі екрани» says how many it lit and that the rest light by their own clock', async () => {
        vi.mocked(devicesApi.pressTabletScreens).mockResolvedValue(
            screens({
                result: 'Увімкнено 3 з 5. Решта 2 увімкнуться самі за годинником планшета.',
            }),
        );
        renderGroup();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Увімкнути всі екрани' }));
        expect(
            await screen.findByText(
                'Увімкнено 3 з 5. Решта 2 увімкнуться самі за годинником планшета.',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('saves the plan only when it changed, and shows a refusal under it', async () => {
        vi.mocked(devicesApi.saveTabletScreens).mockRejectedValueOnce(
            new ApiError(422, {
                detail: '«Вмикати о» має бути раніше за «Вимикати о».',
            }),
        );
        vi.mocked(devicesApi.saveTabletScreens).mockResolvedValueOnce(
            screens({ weekdays: 31, line: 'Увімкнені до 19:00' }),
        );
        renderGroup();
        const user = userEvent.setup();

        const save = await screen.findByRole('button', { name: 'Зберегти розклад' });
        expect(save).toBeDisabled();
        await user.click(screen.getByRole('checkbox', { name: 'сб' }));
        expect(save).toBeEnabled();

        await user.click(save);
        expect(await screen.findByRole('alert')).toHaveTextContent(
            '«Вмикати о» має бути раніше за «Вимикати о».',
        );
        expect(screen.getByRole('checkbox', { name: 'сб' })).not.toBeChecked();

        await user.click(screen.getByRole('button', { name: 'Зберегти розклад' }));
        await waitFor(() =>
            expect(devicesApi.saveTabletScreens).toHaveBeenLastCalledWith({
                by_schedule: true,
                on_at: '07:00',
                off_at: '19:00',
                weekdays: 31,
            }),
        );
        await waitFor(() =>
            expect(screen.getByRole('button', { name: 'Зберегти розклад' })).toBeDisabled(),
        );
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
});

describe('the tablet’s row', () => {
    it('says its screen, or nothing when unknown, and an unproven Fully tablet’s morning', async () => {
        renderGroup([
            tablet(),
            tablet({
                id: 8,
                name: 'Фулі',
                label_uk: 'Фулі',
                app: 'Fully 1.61',
                carrier: 'fully',
                screen_on: false,
            }),
            tablet({
                id: 9,
                name: 'Браузер',
                label_uk: 'Браузер',
                app: 'браузер',
                carrier: 'browser',
                screen_on: null,
            }),
        ]);
        expect(await screen.findByText('екран увімкнено')).toBeInTheDocument();
        expect(screen.getByText('екран вимкнено')).toBeInTheDocument();
        expect(
            screen.getAllByText('ранкове ввімкнення - за годинником самого планшета'),
        ).toHaveLength(1);
        expect(screen.getByText('SM-X200 · Прометея 1.0.0 · 192.168.0.150')).toBeInTheDocument();
    });

    it('a proven Fully tablet says nothing about its morning', async () => {
        renderGroup([
            tablet({
                app: 'Fully 1.61',
                carrier: 'fully',
                dark_beat_at: '2026-11-17T05:00:00+02:00',
            }),
        ]);
        await screen.findByText('екран увімкнено');
        expect(
            screen.queryByText('ранкове ввімкнення - за годинником самого планшета'),
        ).not.toBeInTheDocument();
    });

    it('says a screen lock the shell cleared, and one it could not as a fault (P-154 D1.3)', async () => {
        renderGroup([
            tablet({ screen_lock: { state: 'cleared', cleared_at: '2026-11-17T14:12:00+02:00' } }),
            tablet({ id: 8, screen_lock: { state: 'stuck', cleared_at: null } }),
        ]);
        expect(
            await screen.findByText(
                'На планшеті було встановлено блокування екрана - оболонка зняла його о 14:12',
            ),
        ).toBeInTheDocument();
        expect(screen.getByRole('alert')).toHaveTextContent(
            'На планшеті встановлено блокування екрана, і оболонка не змогла його зняти: після перезавантаження планшет не відкриється. Зніміть блокування на самому планшеті.',
        );
    });

    it('offers a reboot for our shell and Fully, never for a bare browser', async () => {
        renderGroup([
            tablet(),
            tablet({ id: 8, app: 'Fully 1.61', carrier: 'fully' }),
            tablet({ id: 9, app: 'браузер', carrier: 'browser' }),
        ]);
        await screen.findAllByRole('button', { name: 'Перезапустити сторінку' });
        expect(screen.getAllByRole('button', { name: 'Перезавантажити планшет' })).toHaveLength(2);
        expect(
            screen.getAllByRole('button', { name: 'Відкрити планшет на 10 хвилин' }),
        ).toHaveLength(1);
        expect(screen.getAllByRole('button', { name: 'Зняти кіоск' })).toHaveLength(1);
    });
});

describe('the two acts of our shell («Т-14»)', () => {
    it('opens the tablet for ten minutes after a confirm, naming the identity the row showed', async () => {
        renderGroup([tablet()]);
        const user = userEvent.setup();

        await user.click(
            await screen.findByRole('button', { name: 'Відкрити планшет на 10 хвилин' }),
        );
        const dialog = await screen.findByRole('dialog', {
            name: 'Відкрити планшет «Планшет тесту» на 10 хвилин?',
        });
        expect(dialog).toHaveTextContent('Через 10 хвилин кіоск повернеться сам.');
        await user.click(
            within(dialog).getByRole('button', { name: 'Відкрити планшет на 10 хвилин' }),
        );
        await waitFor(() =>
            expect(devicesApi.sendTabletCommand).toHaveBeenCalledWith(7, 'open_tablet', 'k-test-1'),
        );
    });

    it('retires the kiosk only after the tablet’s name is typed', async () => {
        renderGroup([tablet()]);
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Зняти кіоск' }));
        const dialog = await screen.findByRole('dialog', {
            name: 'Зняти кіоск із планшета «Планшет тесту»?',
        });
        const yes = within(dialog).getByRole('button', { name: 'Зняти кіоск' });
        expect(yes).toBeDisabled();

        await user.type(within(dialog).getByRole('textbox'), 'Планшет тесту');
        await user.click(yes);
        await waitFor(() =>
            expect(devicesApi.sendTabletCommand).toHaveBeenCalledWith(
                7,
                'retire_kiosk',
                'k-test-1',
            ),
        );
    });

    it.each([
        [retire({}), 'Підтвердьте на самому планшеті до 14:10: тримайте кнопку 3 секунди'],
        [
            retire({ status: 'done', answered_at: '2026-11-17T14:07:00+02:00' }),
            'Кіоск знято о 14:07',
        ],
        [
            retire({ status: 'declined', answered_at: '2026-11-17T14:03:00+02:00' }),
            'На планшеті відмовилися',
        ],
        [
            retire({ status: 'expired', answered_at: '2026-11-17T14:10:00+02:00' }),
            'Час вийшов - кіоск не знято',
        ],
    ])('the row says what came of «Зняти кіоск» (%#)', async (command, line) => {
        renderGroup([tablet({ command })]);
        expect(await screen.findByRole('status')).toHaveTextContent(line);
    });

    it('a «Зняти кіоск» never fetched reads as any command the tablet did not take', async () => {
        renderGroup([tablet({ command: retire({ status: 'expired', deadline: null }) })]);
        expect(await screen.findByRole('status')).toHaveTextContent(
            "планшет не забрав команду - перевірте, чи він на зв'язку, і надішліть знову",
        );
    });

    it('a reboot our shell refused reads in its words', async () => {
        renderGroup([
            tablet({
                command: {
                    kind: 'reboot_tablet',
                    status: 'failed',
                    sent_at: '2026-11-17T14:00:00+02:00',
                    sent_by: 'Тест Директор',
                    answered_at: '2026-11-17T14:00:20+02:00',
                    error: 'Планшет перезавантажувався менше ніж 10 хвилин тому - спробуйте пізніше.',
                    to_label: null,
                },
            }),
        ]);
        expect(await screen.findByRole('status')).toHaveTextContent(
            'планшет відмовив - Планшет перезавантажувався менше ніж 10 хвилин тому',
        );
    });
});

describe('«Сервісний PIN планшетів» (P-154 D5)', () => {
    it('is not drawn for a session without MANAGE_SYSTEM', async () => {
        renderGroup([], false);
        await screen.findByRole('region', { name: 'Екрани планшетів' });
        expect(
            screen.queryByRole('region', { name: 'Сервісний PIN планшетів' }),
        ).not.toBeInTheDocument();
        expect(devicesApi.getTabletPin).not.toHaveBeenCalled();
    });

    it('says the door is shut while no PIN is set, where the PIN is typed, and the older PIN’s life', async () => {
        renderGroup([], true);
        const block = await screen.findByRole('region', { name: 'Сервісний PIN планшетів' });
        expect(
            await within(block).findByText('Не встановлено: аварійні двері на планшетах зачинені'),
        ).toBeInTheDocument();
        expect(block).toHaveTextContent(
            'Цей PIN вводять на самому планшеті, у віконці «Службовий PIN»: його відкривають сім швидких дотиків у лівому верхньому куті екрана (оболонка від версії 1.1.0).',
        );
        expect(block).toHaveTextContent(
            "Планшет, який у цей час не на зв'язку, відкриватиметься попереднім PIN, доки не вийде на зв'язок - запам'ятайте обидва.",
        );
    });

    it('shows the server’s refusal and keeps what was typed; a saved PIN clears both fields', async () => {
        vi.mocked(devicesApi.saveTabletPin).mockRejectedValueOnce(
            new ApiError(422, {
                detail: 'PIN не може складатися з однієї цифри чи йти поспіль (123…): оберіть інший.',
            }),
        );
        vi.mocked(devicesApi.saveTabletPin).mockResolvedValueOnce({
            set: true,
            set_at: '2026-11-17T14:02:00+02:00',
            set_by_name: 'Тест Директор',
        });
        renderGroup([], true);
        const user = userEvent.setup();

        const pin = await screen.findByLabelText('Новий PIN (щонайменше 12 цифр)');
        const again = screen.getByLabelText('Ще раз');
        await user.type(pin, '123456789012');
        await user.type(again, '123456789012');
        await user.click(screen.getByRole('button', { name: 'Зберегти PIN' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'PIN не може складатися з однієї цифри чи йти поспіль (123…): оберіть інший.',
        );
        expect(pin).toHaveValue('123456789012');

        await user.clear(pin);
        await user.clear(again);
        await user.type(pin, '730519284617');
        await user.type(again, '730519284617');
        await user.click(screen.getByRole('button', { name: 'Зберегти PIN' }));

        await waitFor(() =>
            expect(devicesApi.saveTabletPin).toHaveBeenLastCalledWith(
                '730519284617',
                '730519284617',
            ),
        );
        expect(
            await screen.findByText('Встановлено 17.11.2026 14:02 - Тест Директор'),
        ).toBeInTheDocument();
        expect(pin).toHaveValue('');
        expect(again).toHaveValue('');
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
});

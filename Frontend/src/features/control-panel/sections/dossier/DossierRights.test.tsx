import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import DossierRights, { type DossierFlags } from './DossierRights';
import { adminApi, type WorkerRights } from '@/api/admin.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

vi.mock('@/api/admin.api', () => ({
    adminApi: {
        getWorkerRights: vi.fn(),
        setWorkerPermission: vi.fn(),
        applyPostRights: vi.fn(),
    },
}));

/** What GET /admin/worker/{id}/permissions answers about the person on screen. */
function rights(over: Partial<WorkerRights> = {}): WorkerRights {
    return {
        worker_id: 28,
        full_name: 'Шпак Жанна',
        role_label: 'Бригадир',
        long_session: true,
        base: ['submit_reports'],
        granted: [],
        revoked: [],
        effective: ['submit_reports'],
        locked: [],
        editable: true,
        refusal: null,
        all_permissions: [
            { code: 'submit_reports', label: 'Здає зміни' },
            { code: 'access_control_panel', label: 'Відкриває панель керування' },
            { code: 'view_all_logs', label: 'Бачить явку і виробіток усіх' },
            { code: 'view_warehouse', label: 'Бачить склад' },
        ],
        viewer_permissions: [
            'submit_reports',
            'access_control_panel',
            'view_all_logs',
            'view_warehouse',
        ],
        ...over,
    };
}

function renderRights(
    over: Partial<WorkerRights> = {},
    wearsPostBundle = false,
    canReopen = false,
    telegram: {
        firstPasswordCode?: string;
        canClearTelegram?: boolean;
        onClearTelegram?: () => void;
        onReopenFirstPassword?: () => void;
    } = {},
) {
    vi.mocked(adminApi.getWorkerRights).mockResolvedValue(rights(over));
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
    return render(
        <DossierRights
            workerId={28}
            isSelf={false}
            wearsPostBundle={wearsPostBundle}
            onChangePassword={vi.fn()}
            canResetPassword={false}
            onResetPassword={vi.fn()}
            isResettingPassword={false}
            canReopenFirstPassword={canReopen}
            onReopenFirstPassword={vi.fn()}
            {...telegram}
            isReopeningFirstPassword={false}
        />,
        { wrapper },
    );
}

beforeEach(() => {
    vi.clearAllMocks();
});

/**
 * «Л-2d», fix 3: a post's own bundle is labelled after the post, so «Старший»
 * the post and «Старший» the named bundle print the same word under the same
 * sentence while granting different things. The badge says which kind this is,
 * and the line under it says where to go and change it.
 */
describe('DossierRights base line', () => {
    it('calls a post’s own bundle a post, and points at «Довідник посад»', async () => {
        renderRights({ role_label: 'Груп лідер' }, true);

        expect(await screen.findByText('База:')).toBeInTheDocument();
        expect(screen.getByText('Груп лідер')).toBeInTheDocument();
        expect(screen.getByText('посада')).toBeInTheDocument();
        expect(screen.getByText(/змінюють їх у «Довіднику посад»/)).toBeInTheDocument();
    });

    it('calls a named bundle a bundle, and points at «Системні ролі»', async () => {
        renderRights({ role_label: 'Бригадир' }, false);

        expect(await screen.findByText('набір прав')).toBeInTheDocument();
        expect(screen.getByText(/змінюють його у «Системних ролях»/)).toBeInTheDocument();
    });
});

/**
 * «Л-2d», fix 5: `access_control_panel` opens the door and nothing behind it.
 * Every section in the panel carries a right of its own, so the row has to say
 * what this particular person would find once the door is open — the owner's
 * «switch that does nothing» is a switch that opens an empty room.
 */
describe('DossierRights and the panel right', () => {
    it('names the sections this person’s other rights already open', async () => {
        renderRights({
            base: ['submit_reports', 'view_all_logs'],
            effective: ['submit_reports', 'view_all_logs'],
        });

        expect(await screen.findByText(/Відкриє розділи:/)).toBeInTheDocument();
        // «Огляд», «Люди › Список», «Каталог › Батареї» and «Якість» all sit
        // behind view_all_logs; a section that opens whole is named alone.
        // The day's roster sits on «Люди › Явка» behind the `main` screen since 13.11.2026.
        expect(
            screen.getByText(
                /Огляд, Зміна › День, Люди › Список, Люди › Явка, Виробництво › Графіки, Каталог › Батареї, Каталог › Елементи, Каталог › Кольори, Каталог › Імпорт, Якість, Система › Принтери/,
            ),
        ).toBeInTheDocument();
    });

    it('names only the sections the person’s bundle was narrowed to', async () => {
        renderRights({
            base: ['submit_reports', 'view_all_logs', 'manage_printers'],
            effective: ['submit_reports', 'view_all_logs', 'manage_printers'],
            // «Р-16»: the panel draws the overlap of the rights and the list,
            // so the row names the overlap — «Якість» is behind a right the
            // person holds and still is not drawn. The day's roster sits on
            // «Люди › Явка» behind the `main` screen since 13.11.2026.
            panel_sections: ['main', 'printers', 'audit'],
        });

        expect(
            await screen.findByText(
                'Відкриє розділи: Огляд, Зміна › День, Люди › Явка, Виробництво › Графіки, Система › Принтери.',
            ),
        ).toBeInTheDocument();
    });

    it('says plainly that the panel would open empty, and what to add first', async () => {
        renderRights();

        expect(await screen.findByText(/Жодного розділу/)).toBeInTheDocument();
        expect(screen.getByText(/«Бачить явку і виробіток усіх»/)).toBeInTheDocument();
    });
});

/**
 * «Л-2d», fix 6, second half: «змінено вручну» marks a deviation from the base
 * and nothing else. A right the base already carries, ticked by hand as well,
 * used to wear the badge — and sent readers looking for a decision nobody made.
 */
describe('DossierRights and the «змінено вручну» badge', () => {
    it('leaves a right the base already carries unmarked', async () => {
        renderRights({
            base: ['submit_reports'],
            granted: ['submit_reports'],
            effective: ['submit_reports'],
        });

        await screen.findByText('База:');
        expect(screen.queryByText('змінено вручну')).not.toBeInTheDocument();
    });

    it('marks a right the base does not carry', async () => {
        renderRights({
            base: ['submit_reports'],
            granted: ['access_control_panel'],
            effective: ['submit_reports', 'access_control_panel'],
        });

        expect(await screen.findByText('змінено вручну')).toBeInTheDocument();
    });
});

/**
 * «СК-54» (P-187.4): one road to a password for every password account. The
 * keeper (rank 5 and up with `manage_system`) presses the window button or
 * the reset, and the card reads out the code; the retired switch
 * «Вхід без QR-коду» and the fifteen-minute tablet door are gone.
 */
describe('DossierRights and the one road to a password', () => {
    const KEEPER_LINE =
        'Вікно для пароля відкриває керівник зміни або директор: він же читає людині код.';

    it('offers the keeper the hour for a plant account and a partner alike', async () => {
        const plant = renderRights(
            { has_password: false, is_external: false, has_telegram: false },
            false,
            true,
        );
        expect(
            await screen.findByRole('button', { name: 'Відкрити вікно для пароля' }),
        ).toBeInTheDocument();
        plant.unmount();

        renderRights({ has_password: false, is_external: true }, false, true);
        expect(
            await screen.findByRole('button', { name: 'Відкрити вікно для пароля' }),
        ).toBeInTheDocument();
    });

    it('never draws the retired tablet door or the switch', async () => {
        renderRights({ has_password: false, is_external: false, has_telegram: false }, false, true);

        await screen.findByRole('button', { name: 'Відкрити вікно для пароля' });
        expect(
            screen.queryByRole('button', { name: 'Відчинити вхід без пароля на 15 хвилин' }),
        ).not.toBeInTheDocument();
        expect(screen.queryByRole('switch', { name: /Вхід без QR-коду/ })).toBeNull();
    });

    it('names the keeper to a reader who is not one', async () => {
        renderRights({ has_password: false, is_external: true }, false, false);

        expect(await screen.findByText(KEEPER_LINE)).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Відкрити вікно для пароля' }),
        ).not.toBeInTheDocument();
    });

    it('offers nothing where a password exists', async () => {
        renderRights({ has_password: true }, false, true);

        await screen.findByRole('button', { name: 'Змінити пароль' });
        expect(
            screen.queryByRole('button', { name: 'Відкрити вікно для пароля' }),
        ).not.toBeInTheDocument();
        expect(screen.queryByText(KEEPER_LINE)).toBeNull();
    });

    it('says until when the hour is open', async () => {
        renderRights(
            {
                has_password: false,
                first_password_open: true,
                first_password_open_until: '2026-12-11T09:15:00+02:00',
            },
            false,
            true,
        );

        expect(await screen.findByText(/Вікно відкрите до/)).toBeInTheDocument();
    });

    it('shows the code to read out in the form it is read, with the rule under it', async () => {
        renderRights(
            {
                has_password: false,
                is_external: false,
                first_password_open: true,
                first_password_open_until: '2026-12-11T09:15:00+02:00',
            },
            false,
            true,
            { firstPasswordCode: '482913' },
        );

        const status = await screen.findByTestId('first-password-code');
        expect(status).toHaveTextContent('Код для людини: 482 913');
        expect(status).toHaveTextContent(
            'Читайте код лише людині, яку впізнаєте: особисто або знайомим голосом.',
        );
    });

    it('gives a new code while one is live, and says the old one stops working', async () => {
        const onOpen = vi.fn();
        renderRights(
            {
                has_password: false,
                first_password_open: true,
                first_password_open_until: '2026-12-11T09:15:00+02:00',
                sign_in: { road: 'code_live' },
            },
            false,
            true,
            { onReopenFirstPassword: onOpen },
        );

        const button = await screen.findByRole('button', { name: 'Дати новий код' });
        expect(
            screen.queryByRole('button', { name: 'Відкрити вікно для пароля' }),
        ).not.toBeInTheDocument();
        expect(
            screen.getByText(
                /^Вікно відкрите до \d{2}:\d{2}\. Людина на сайті вводить свій номер телефону, код від вас і новий пароль\. Код втрачено - кнопка дасть новий, а попередній перестане діяти\.$/,
            ),
        ).toBeInTheDocument();
        await userEvent.setup().click(button);
        expect(onOpen).toHaveBeenCalledTimes(1);
    });

    it('opens the window for a dead code and a shut window alike', async () => {
        for (const road of ['code_dead', 'window_shut']) {
            const view = renderRights(
                {
                    has_password: false,
                    first_password_open: road === 'code_dead',
                    sign_in: { road },
                },
                false,
                true,
            );
            expect(
                await screen.findByRole('button', { name: 'Відкрити вікно для пароля' }),
            ).toBeInTheDocument();
            expect(screen.queryByRole('button', { name: 'Дати новий код' })).toBeNull();
            view.unmount();
        }
    });

    it('does not read out a code once the hour has shut', async () => {
        renderRights({ has_password: false, first_password_open: false }, false, true, {
            firstPasswordCode: '482913',
        });

        await screen.findByRole('button', { name: 'Відкрити вікно для пароля' });
        expect(screen.queryByText(/Код для людини/)).not.toBeInTheDocument();
    });
});

/** The clear that repairs a lost phone («СК-32»). */
describe('DossierRights Telegram binding', () => {
    it('offers the clear on a bound chat, to a worker with no password tools too', async () => {
        const onClear = vi.fn();
        renderRights({ has_telegram: true, long_session: false }, false, false, {
            canClearTelegram: true,
            onClearTelegram: onClear,
        });

        await userEvent.click(await screen.findByRole('button', { name: 'Відключити Telegram' }));

        expect(onClear).toHaveBeenCalledOnce();
    });

    it('offers the clear when no chat is bound but an old one still has its say', async () => {
        const onClear = vi.fn();
        renderRights({ has_telegram: false, old_telegram_has_say: true }, false, false, false, {
            canClearTelegram: true,
            onClearTelegram: onClear,
        });

        await userEvent.click(await screen.findByRole('button', { name: 'Відключити Telegram' }));

        expect(onClear).toHaveBeenCalledOnce();
    });

    it('does not draw a clear with nothing to clear or for a reader the route refuses', async () => {
        const unbound = renderRights({ has_telegram: false }, false, false, {
            canClearTelegram: true,
        });
        await screen.findByRole('button', { name: 'Змінити пароль' });
        expect(screen.queryByRole('button', { name: 'Відключити Telegram' })).toBeNull();
        unbound.unmount();

        renderRights({ has_telegram: true });
        await screen.findByRole('button', { name: 'Змінити пароль' });
        expect(screen.queryByRole('button', { name: 'Відключити Telegram' })).toBeNull();
    });
});

/** The card switch as the frame hands it over («Ч-2»). */
function cardFlags(over: Partial<DossierFlags> = {}): DossierFlags {
    return {
        canMarkSelf: true,
        offersSelfMark: true,
        selfMarkDefault: true,
        onChange: vi.fn(),
        dirty: false,
        onSave: vi.fn(),
        isSaving: false,
        ...over,
    };
}

/** The payload as the server groups it since «Ч-2». */
const grouped: Partial<WorkerRights> = {
    all_permissions: [
        { code: 'print_for_others', label: 'Друкує етикетки за інших', group: 'attendance' },
        { code: 'submit_reports', label: 'Здає зміни', group: 'foreman_panel' },
        {
            code: 'access_control_panel',
            label: 'Відкриває панель керування',
            group: 'control_panel',
        },
        {
            code: 'view_warehouse',
            label: 'Бачить склад',
            group: 'control_panel',
            requires: ['access_control_panel'],
        },
        { code: 'view_as_other', label: 'Дивиться сайт очима іншого', group: 'people' },
    ],
    permission_groups: [
        {
            code: 'attendance',
            label: 'Явка і кабінет',
            description: 'Власна явка людини і її кабінет.',
            flags: [
                {
                    code: 'can_mark_self',
                    label: 'Може відмічати себе',
                    condition_uk: 'Діє в панелі бригадира; HR-менеджер себе не відмічає.',
                },
            ],
        },
        { code: 'foreman_panel', label: 'Панель бригадира', description: 'Панель бригадира.' },
        {
            code: 'control_panel',
            label: 'Панель керування',
            description: 'Кожне право відкриває свій розділ.',
        },
        { code: 'people', label: 'Дії над людьми', description: 'Картки інших.' },
    ],
    viewer_permissions: [
        'print_for_others',
        'submit_reports',
        'access_control_panel',
        'view_warehouse',
        'view_as_other',
    ],
    blocked: {
        view_as_other: '«Дивиться сайт очима іншого» — ключ обслуговування: рівня 5 і вище.',
    },
};

function renderWithFlags(over: Partial<WorkerRights>, flags: DossierFlags) {
    vi.mocked(adminApi.getWorkerRights).mockResolvedValue(rights(over));
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <DossierRights
                        workerId={28}
                        isSelf={false}
                        onChangePassword={vi.fn()}
                        canResetPassword={false}
                        onResetPassword={vi.fn()}
                        isResettingPassword={false}
                        canReopenFirstPassword={false}
                        onReopenFirstPassword={vi.fn()}
                        isReopeningFirstPassword={false}
                        flags={flags}
                    />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

/**
 * «Ч-2»: every switch of a person in one tab, sorted by what it opens. The
 * card switch moved here from «Дані» and is drawn first, in «Явка і кабінет»;
 * it still writes the card's edit buffer and the card's save.
 * «Поза рейтингом» stood beside it until «M2-31».
 */
describe('DossierRights grouped, with the card switches', () => {
    it('draws the groups in the server’s order, the card switches in the first', async () => {
        renderWithFlags(grouped, cardFlags());

        const headings = await screen.findAllByRole('heading', { level: 4 });
        expect(headings.map((h) => h.textContent)).toEqual([
            'Явка і кабінет',
            'Панель бригадира',
            'Панель керування',
            'Дії над людьми',
        ]);
        const first = screen.getByRole('region', { name: 'Явка і кабінет' });
        expect(within(first).getByRole('switch', { name: /Може відмічати себе/ })).toBeChecked();
        // «M2-31»: the switch went with the shop-floor TV board it hid people from.
        expect(within(first).queryByRole('switch', { name: /Поза рейтингом/ })).toBeNull();
        expect(
            within(first).getByRole('switch', { name: /Друкує етикетки за інших/ }),
        ).toBeInTheDocument();
    });

    it('says where the self-mark switch starts on the post, and where it acts', async () => {
        renderWithFlags(grouped, cardFlags({ selfMarkDefault: false }));

        expect(await screen.findByText('За посадою: вимкнено')).toBeInTheDocument();
        expect(screen.getByText(/HR-менеджер себе не відмічає/)).toBeInTheDocument();
    });

    it('says «увімкнено» for a post whose switch starts on', async () => {
        renderWithFlags(grouped, cardFlags({ selfMarkDefault: true }));

        expect(await screen.findByText('За посадою: увімкнено')).toBeInTheDocument();
    });

    it('says nothing about the post when an older backend sends no default', async () => {
        renderWithFlags(grouped, cardFlags({ selfMarkDefault: undefined }));

        expect(
            await screen.findByRole('switch', { name: /Може відмічати себе/ }),
        ).toBeInTheDocument();
        expect(screen.queryByTestId('self-mark-default')).toBeNull();
    });

    it('writes a flipped card switch into the card, not into the rights', async () => {
        const flags = cardFlags();
        renderWithFlags(grouped, flags);

        await userEvent.click(await screen.findByRole('switch', { name: /Може відмічати себе/ }));

        expect(flags.onChange).toHaveBeenCalledWith({ can_mark_self: false });
        expect(adminApi.setWorkerPermission).not.toHaveBeenCalled();
    });

    it('offers the card’s save while a switch is unsaved, and only then', async () => {
        const flags = cardFlags({ dirty: true });
        const { unmount } = renderWithFlags(grouped, flags);

        await userEvent.click(await screen.findByRole('button', { name: 'Зберегти' }));
        expect(flags.onSave).toHaveBeenCalledTimes(1);
        unmount();

        renderWithFlags(grouped, cardFlags({ dirty: false }));
        await screen.findByRole('switch', { name: /Може відмічати себе/ });
        expect(screen.queryByRole('button', { name: 'Зберегти' })).toBeNull();
    });

    it('leaves the self-mark switch off a card it means nothing on', async () => {
        renderWithFlags(grouped, cardFlags({ offersSelfMark: false }));

        expect(
            await screen.findByRole('switch', { name: /Друкує етикетки за інших/ }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('switch', { name: /Може відмічати себе/ })).toBeNull();
        expect(screen.queryByText(/За посадою/)).toBeNull();
    });

    it('greys a grant this card refuses, with the server’s sentence', async () => {
        renderWithFlags(grouped, cardFlags());

        const row = await screen.findByRole('switch', { name: /Дивиться сайт очима іншого/ });
        expect(row).toBeDisabled();
        expect(screen.getByText(/ключ обслуговування: рівня 5 і вище/)).toBeInTheDocument();
    });

    it('says what a right lacks the moment it is flipped, before the answer lands', async () => {
        // The answer never comes: the hint is drawn from the asked-for state.
        vi.mocked(adminApi.setWorkerPermission).mockReturnValue(new Promise(() => undefined));
        renderWithFlags(grouped, cardFlags());

        await userEvent.click(await screen.findByRole('switch', { name: /Бачить склад/ }));

        expect(
            screen.getByText('Увімкнено, але не діє: потрібно «Відкриває панель керування»'),
        ).toBeInTheDocument();
        expect(adminApi.setWorkerPermission).toHaveBeenCalledWith(28, 'view_warehouse', true);
    });
});

/**
 * «БХ-2c» review: a right the hard pair holds back. The bundle holds the pay
 * rules and the payroll, the payroll was revoked personally, so the rules are
 * stored on and do not act. The row reads on, from `not_acting`, and the
 * matrix's own hint names what it waits for.
 */
describe('DossierRights and a right the hard pair holds back', () => {
    const PAY_HINT = 'Увімкнено, але не діє: потрібно «Завантажує зарплатну відомість»';
    const payRights = (over: Partial<WorkerRights> = {}): Partial<WorkerRights> => ({
        base: ['access_control_panel', 'export_salary', 'manage_pay_rates'],
        revoked: ['export_salary'],
        effective: ['access_control_panel'],
        not_acting: ['manage_pay_rates'],
        all_permissions: [
            { code: 'access_control_panel', label: 'Відкриває панель керування' },
            {
                code: 'export_salary',
                label: 'Завантажує зарплатну відомість',
                requires: ['access_control_panel'],
            },
            {
                code: 'manage_pay_rates',
                label: 'Ставки та правила оплати',
                requires: ['access_control_panel', 'export_salary'],
            },
        ],
        viewer_permissions: ['access_control_panel', 'export_salary', 'manage_pay_rates'],
        ...over,
    });

    it('draws the held-back right on, with the hint naming the payroll', async () => {
        renderRights(payRights());

        const rules = await screen.findByRole('switch', { name: /Ставки та правила оплати/ });
        expect(rules).toBeChecked();
        expect(
            within(screen.getByTestId('permission-row-manage_pay_rates')).getByText(PAY_HINT),
        ).toBeInTheDocument();
        expect(
            screen.getByRole('switch', { name: /Завантажує зарплатну відомість/ }),
        ).not.toBeChecked();
    });

    it('draws it off as before when nothing is held back', async () => {
        renderRights(payRights({ not_acting: [], revoked: ['export_salary', 'manage_pay_rates'] }));

        const rules = await screen.findByRole('switch', { name: /Ставки та правила оплати/ });
        expect(rules).not.toBeChecked();
        expect(screen.queryByText(PAY_HINT)).toBeNull();
    });

    it('reads the tab again when a click holds back another row', async () => {
        const acting = payRights({
            revoked: [],
            effective: ['access_control_panel', 'export_salary', 'manage_pay_rates'],
            not_acting: [],
        });
        renderRights(acting);
        const payroll = await screen.findByRole('switch', {
            name: /Завантажує зарплатну відомість/,
        });
        expect(screen.queryByText(PAY_HINT)).toBeNull();
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(rights(payRights()));
        vi.mocked(adminApi.setWorkerPermission).mockResolvedValue({
            status: 'success',
            data: {
                changed: true,
                sessions_ended: 1,
                granted: [],
                revoked: ['export_salary'],
                effective: ['access_control_panel'],
                not_acting: ['manage_pay_rates'],
            },
        });

        await userEvent.click(payroll);

        expect(await screen.findByText(PAY_HINT)).toBeInTheDocument();
        expect(adminApi.getWorkerRights).toHaveBeenCalledTimes(2);
        expect(screen.getByRole('switch', { name: /Ставки та правила оплати/ })).toBeChecked();
    });
});

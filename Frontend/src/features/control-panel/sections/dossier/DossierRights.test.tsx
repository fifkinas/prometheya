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
        setEntryWithoutQr: vi.fn(),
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
    canOpenTablet = canReopen,
    telegram: {
        firstPasswordCode?: string;
        canClearTelegram?: boolean;
        onClearTelegram?: () => void;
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
            canOpenTablet={canOpenTablet}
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
 * «Х-4» (08.10.2026): the first-password hour is the order partner's door
 * alone. «Х-4b» (09.10.2026): a plant account with no password gets in from a
 * table's code by one of two keys — a bound chat opens it by itself, and without one
 * the keeper opens it for fifteen minutes with the person in front of them.
 */
describe('DossierRights and the first-password door', () => {
    it('offers the keeper the login without a password for a plant account with no chat', async () => {
        renderRights({ has_password: false, is_external: false, has_telegram: false }, false, true);

        expect(
            await screen.findByRole('button', { name: 'Відчинити вхід без пароля на 15 хвилин' }),
        ).toBeInTheDocument();
        expect(
            screen.getByText(/Людина сканує QR-код з екрана будь-якого столу/),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Відкрити вікно для пароля' }),
        ).not.toBeInTheDocument();
    });

    it('says until when the login without a password is open', async () => {
        renderRights(
            {
                has_password: false,
                is_external: false,
                has_telegram: false,
                first_password_open: true,
                first_password_open_until: '2026-10-09T09:15:00+03:00',
            },
            false,
            true,
        );

        expect(await screen.findByText(/Вхід відчинено до/)).toBeInTheDocument();
    });

    it('needs no keeper when the chat is bound', async () => {
        renderRights({ has_password: false, is_external: false, has_telegram: true }, false, true);

        expect(await screen.findByText(/Telegram прив'язано. Після/)).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Відчинити вхід без пароля на 15 хвилин' }),
        ).not.toBeInTheDocument();
    });

    it('names the keeper to somebody who cannot open the tablet', async () => {
        renderRights(
            { has_password: false, is_external: false, has_telegram: false },
            false,
            false,
        );

        expect(
            await screen.findByText(/вхід без пароля їй відчиняє керівник зміни/),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Відчинити вхід без пароля на 15 хвилин' }),
        ).not.toBeInTheDocument();
    });

    /**
     * «Х-4c» (10.10.2026): HR holds ASSIGN_ROLES and keeps the partner's hour;
     * the tablet is opened from rank 5, so on a plant account she reads who
     * opens it instead of a button that would answer 403.
     */
    it('gives HR the partner’s hour and not the plant tablet', async () => {
        const plant = renderRights(
            { has_password: false, is_external: false, has_telegram: false },
            false,
            true,
            false,
        );

        expect(
            await screen.findByText(/вхід без пароля їй відчиняє керівник зміни/),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Відчинити вхід без пароля на 15 хвилин' }),
        ).not.toBeInTheDocument();
        plant.unmount();

        renderRights({ has_password: false, is_external: true }, false, true, false);

        expect(
            await screen.findByRole('button', { name: 'Відкрити вікно для пароля' }),
        ).toBeInTheDocument();
    });

    it('offers the hour to the partner, who has no tablet', async () => {
        renderRights({ has_password: false, is_external: true }, false, true);

        expect(
            await screen.findByRole('button', { name: 'Відкрити вікно для пароля' }),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Відчинити вхід без пароля на 15 хвилин' }),
        ).not.toBeInTheDocument();
    });
});

/**
 * The two things «СК-32» put on this tab: the code a keeper reads out to a
 * partner, and the clear that repairs a lost phone.
 */
describe('DossierRights Telegram binding', () => {
    it('shows the code to read out in the form it is read', async () => {
        renderRights({ has_password: false, is_external: true }, false, true, false, {
            firstPasswordCode: '482913',
        });

        expect(await screen.findByRole('status')).toHaveTextContent(
            'Код для людини: 482 913. Прочитайте його людині: він показаний один раз.',
        );
    });

    it('offers the clear on a bound chat, to a worker with no password tools too', async () => {
        const onClear = vi.fn();
        renderRights({ has_telegram: true, long_session: false }, false, false, false, {
            canClearTelegram: true,
            onClearTelegram: onClear,
        });

        await userEvent.click(
            await screen.findByRole('button', { name: 'Відключити Telegram' }),
        );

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
        const unbound = renderRights({ has_telegram: false }, false, false, false, {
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
                        canOpenTablet={false}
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

/**
 * «СК-48»: the switch «Вхід без QR-коду» on a password post. The card draws
 * what the server sent — nothing on a floor post, a grey switch with the
 * reason for a reader who may not move it — and a refused write leaves the
 * switch where it was.
 */
describe('DossierRights entry without a QR code', () => {
    const PASSWORD_SENTENCE =
        'Перший пароль можна задати без заводу: за кодом, який керівник зміни продиктує телефоном.';
    const state = (enabled: boolean, can_set = true) => ({
        enabled,
        can_set,
        kind: 'password',
        sentence: PASSWORD_SENTENCE,
    });

    it('draws the switch off with its sentence, and turns it on by the server’s answer', async () => {
        vi.mocked(adminApi.setEntryWithoutQr).mockResolvedValue({
            status: 'success',
            data: state(true),
        });
        renderRights({ entry_without_qr: state(false), has_password: true });

        const toggle = await screen.findByRole('switch', { name: /Вхід без QR-коду/ });
        expect(toggle).not.toBeChecked();
        expect(toggle).toBeEnabled();
        expect(screen.getByText(PASSWORD_SENTENCE)).toBeInTheDocument();

        // The tab reads the rights again after the write; the server now says on.
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(
            rights({ entry_without_qr: state(true), has_password: true }),
        );
        await userEvent.click(toggle);

        expect(adminApi.setEntryWithoutQr).toHaveBeenCalledWith(28, true);
        expect(
            await screen.findByText('Вхід без QR-коду увімкнено: Шпак Жанна'),
        ).toBeInTheDocument();
        expect(screen.getByRole('switch', { name: /Вхід без QR-коду/ })).toBeChecked();
    });

    it('on a password post with no password, offers the partner’s hour and its code', async () => {
        renderRights(
            {
                entry_without_qr: state(true),
                has_password: false,
                is_external: false,
                has_telegram: false,
                first_password_open: true,
                first_password_open_until: '2026-12-05T15:30:00+02:00',
            },
            false,
            true,
            true,
            { firstPasswordCode: '482913' },
        );

        expect(await screen.findByRole('switch', { name: /Вхід без QR-коду/ })).toBeChecked();
        expect(
            screen.getByRole('button', { name: 'Відкрити вікно для пароля' }),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Відчинити вхід без пароля на 15 хвилин' }),
        ).not.toBeInTheDocument();
        expect(screen.getByRole('status')).toHaveTextContent('Код для людини: 482 913.');
    });

    it('does not read out a code once the hour has shut', async () => {
        renderRights(
            {
                entry_without_qr: state(true),
                has_password: false,
                is_external: false,
                first_password_open: false,
            },
            false,
            true,
            true,
            { firstPasswordCode: '482913' },
        );

        await screen.findByRole('button', { name: 'Відкрити вікно для пароля' });
        expect(screen.queryByText(/Код для людини/)).not.toBeInTheDocument();
    });

    it('draws nothing on a floor post, where the server sends no switch', async () => {
        renderRights({ entry_without_qr: null, long_session: false });

        await screen.findByText('База:');
        expect(screen.queryByRole('switch', { name: /Вхід без QR-коду/ })).not.toBeInTheDocument();
        expect(screen.queryByTestId('entry-without-qr')).not.toBeInTheDocument();
    });

    it('shows the state and who may change it to a reader who may not', async () => {
        renderRights({ entry_without_qr: state(true, false) });

        const toggle = await screen.findByRole('switch', { name: /Вхід без QR-коду/ });
        expect(toggle).toBeChecked();
        expect(toggle).toBeDisabled();
        expect(
            screen.getByText('Вмикає керівник зміни, директор або програміст'),
        ).toBeInTheDocument();
    });

    /**
     * «СК-48b» (owner, 09.12.2026): the HR manager in another building, her
     * password reset, met «Потрібен код з екрана столу». The card names the
     * road for a person outside the plant, says what the switch is for, and
     * that the window is spent by the password.
     */
    it('says under the switch that it is needed only while there is no password', async () => {
        renderRights({ entry_without_qr: state(false), has_password: true });

        await screen.findByRole('switch', { name: /Вхід без QR-коду/ });
        expect(screen.getByText(PASSWORD_SENTENCE)).toBeInTheDocument();
        expect(
            screen.getByText(
                'Потрібно лише тоді, коли пароля немає: після призначення або скидання. ' +
                    'Щоденний вхід — за паролем і Telegram, звідки завгодно.',
            ),
        ).toBeInTheDocument();
    });

    it('points a reader who may move the switch at it when a plant password is missing', async () => {
        renderRights(
            {
                entry_without_qr: state(false),
                has_password: false,
                is_external: false,
                has_telegram: false,
            },
            false,
            true,
            true,
        );

        expect(await screen.findByTestId('outside-plant-hint')).toHaveTextContent(
            "Людина не на заводі? Увімкніть «Вхід без QR-коду» вище — під ним з'явиться " +
                '«Відкрити вікно для пароля».',
        );
        // The hall's road stays where it was, above the new line.
        expect(
            screen.getByRole('button', { name: 'Відчинити вхід без пароля на 15 хвилин' }),
        ).toBeInTheDocument();
    });

    it('names who to ask to a reader the switch refuses', async () => {
        renderRights(
            {
                entry_without_qr: state(false, false),
                has_password: false,
                is_external: false,
                has_telegram: true,
            },
            false,
            false,
            false,
        );

        expect(await screen.findByTestId('outside-plant-hint')).toHaveTextContent(
            'Людина не на заводі? Попросіть керівника зміни або директора відкрити їй вікно для пароля.',
        );
        expect(screen.queryByText(/Увімкніть «Вхід без QR-коду» вище/)).not.toBeInTheDocument();
    });

    it('says nothing about the switch where a password exists or the switch is on', async () => {
        const withPassword = renderRights({ entry_without_qr: state(false), has_password: true });
        await screen.findByRole('switch', { name: /Вхід без QR-коду/ });
        expect(screen.queryByTestId('outside-plant-hint')).not.toBeInTheDocument();
        withPassword.unmount();

        renderRights(
            { entry_without_qr: state(true), has_password: false, is_external: false },
            false,
            true,
            true,
        );
        await screen.findByRole('button', { name: 'Відкрити вікно для пароля' });
        expect(screen.queryByTestId('outside-plant-hint')).not.toBeInTheDocument();
    });

    it('says the plant window is one hour and one code, gone after the password', async () => {
        renderRights(
            { entry_without_qr: state(true), has_password: false, is_external: false },
            false,
            true,
            true,
        );

        await screen.findByRole('button', { name: 'Відкрити вікно для пароля' });
        expect(
            screen.getByText(
                'Вікно одноразове: година й один код. Після нового пароля воно зникає.',
            ),
        ).toBeInTheDocument();
    });

    it('leaves the switch where it was and says the server’s reason when the write is refused', async () => {
        vi.mocked(adminApi.setEntryWithoutQr).mockRejectedValue(
            new Error('Людина в архіві — перемикач не має сенсу'),
        );
        renderRights({ entry_without_qr: state(false) });

        await userEvent.click(await screen.findByRole('switch', { name: /Вхід без QR-коду/ }));

        expect(
            await screen.findByText('Людина в архіві — перемикач не має сенсу'),
        ).toBeInTheDocument();
        expect(screen.getByRole('switch', { name: /Вхід без QR-коду/ })).not.toBeChecked();
    });
});

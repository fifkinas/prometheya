import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
    accessesApi,
    type AccessRegistry,
    type OffboardingChecklist,
    type OffboardingStep,
    type SharedAccess,
} from '@/api/accesses.api';
import { ApiError } from '@/api/client';
import { ToastProvider } from '@/components/ui';
import AccessesCard from './AccessesCard';

vi.mock('@/api/accesses.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/accesses.api')>();
    return {
        ...actual,
        accessesApi: {
            getRegistry: vi.fn(),
            createAccess: vi.fn(),
            addHolder: vi.fn(),
            closeHolder: vi.fn(),
            markRotated: vi.fn(),
            getChecklists: vi.fn(),
            getWorkerChecklists: vi.fn(),
            completeStep: vi.fn(),
            skipStep: vi.fn(),
            updateAccess: vi.fn(),
            rotate: vi.fn(),
            mailboxPassword: vi.fn(),
        },
    };
});

const person = (id: number, full_name: string, spec_order = 50) => ({
    id,
    full_name,
    spec_order,
    archived: false,
});

const MAIL: SharedAccess = {
    id: 1,
    name: 'Пошта складу',
    kind: 'mailbox',
    rotation: 'manual',
    owner: person(7, 'Комірник Олег'),
    vault_item_hint: 'Офіс / Пошта складу',
    account_address: null,
    last_rotated_at: null,
    last_rotated_by: null,
    notes: null,
    is_active: true,
    created_at: '2026-10-23T10:00:00+03:00',
    holders: [
        {
            holder_id: 31,
            granted_at: '2026-10-01T10:00:00+03:00',
            person: person(9, 'Тримач Іван'),
        },
    ],
};

const KEY: SharedAccess = {
    ...MAIL,
    id: 2,
    name: 'Ключ від складу',
    kind: 'key',
    rotation: 'retrieve',
    vault_item_hint: null,
    holders: [],
};

const REGISTRY: AccessRegistry = {
    accesses: [MAIL, KEY],
    // Deliberately out of order: the picker sorts by «посада → прізвище → id».
    people: [person(9, 'Тримач Іван', 60), person(7, 'Комірник Олег', 10), person(5, 'Аліна', 60)],
    workspace: { ready: true, domain: 'prometeya.test' },
};

const step = (over: Partial<OffboardingStep>): OffboardingStep => ({
    id: 101,
    title: 'Змінити пароль: Пошта складу',
    kind: 'access',
    status: 'open',
    note: null,
    due_at: '2026-10-24T10:00:00+03:00',
    done_at: null,
    overdue: false,
    assignee: person(7, 'Комірник Олег'),
    done_by: null,
    can_act: true,
    access_id: 1,
    account: null,
    auto: null,
    google_account: null,
    mailbox: null,
    ...over,
});

const CHECKLIST: OffboardingChecklist = {
    id: 41,
    person: person(9, 'Пішов Петро'),
    archived_at: '2026-10-23T10:00:00+03:00',
    status: 'open',
    closed_at: null,
    open_steps: 1,
    total_steps: 2,
    oldest_due: '2026-10-24T10:00:00+03:00',
    steps: [
        step({
            id: 100,
            title: 'Вхід на сайт закрито: завершено сесій - 2',
            kind: 'sessions',
            status: 'done',
            done_at: '2026-10-23T10:00:00+03:00',
            done_by: person(1, 'Директор'),
            can_act: false,
        }),
        step({ overdue: true }),
    ],
};

function renderCard() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <AccessesCard />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(accessesApi.getRegistry).mockResolvedValue(REGISTRY);
    vi.mocked(accessesApi.getChecklists).mockResolvedValue([CHECKLIST]);
});

describe('AccessesCard («И-5b»)', () => {
    it('with nothing in it, says what to do rather than drawing an empty table', async () => {
        vi.mocked(accessesApi.getRegistry).mockResolvedValue({
            accesses: [],
            people: [],
            workspace: { ready: false, domain: null },
        });
        vi.mocked(accessesApi.getChecklists).mockResolvedValue([]);
        renderCard();

        expect(
            await screen.findByText(/Реєстр порожній\. Додайте спільну пошту/),
        ).toBeInTheDocument();
        expect(screen.getByText(/Відкритих списків немає/)).toBeInTheDocument();
    });

    it('lists each access with its owner, vault item and holders; a key has no password to mark', async () => {
        renderCard();

        const mail = (await screen.findByText('Пошта складу')).closest('li') as HTMLElement;
        expect(within(mail).getByText('Комірник Олег')).toBeInTheDocument();
        expect(within(mail).getByText('Офіс / Пошта складу')).toBeInTheDocument();
        expect(within(mail).getByText('ще не відмічали')).toBeInTheDocument();
        expect(within(mail).getByText('Тримач Іван')).toBeInTheDocument();
        expect(
            within(mail).getByRole('button', { name: 'Відмічено: пароль змінено' }),
        ).toBeInTheDocument();

        const key = screen.getByText('Ключ від складу').closest('li') as HTMLElement;
        expect(within(key).getByText('нікого не записано')).toBeInTheDocument();
        expect(within(key).getByText('пароля немає - забирають')).toBeInTheDocument();
        expect(
            within(key).queryByRole('button', { name: 'Відмічено: пароль змінено' }),
        ).not.toBeInTheDocument();
    });

    it('«Додати доступ» closes on success and sends what was typed', async () => {
        vi.mocked(accessesApi.createAccess).mockResolvedValue(3);
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Додати доступ' }));
        const dialog = await screen.findByRole('dialog');
        const submit = within(dialog).getByRole('button', { name: 'Додати доступ' });
        expect(submit).toBeDisabled();
        expect(within(dialog).getByText('Назвіть доступ')).toBeInTheDocument();

        await user.type(within(dialog).getByLabelText('Назва'), 'Кабінет постачальника');
        const owner = within(dialog).getByLabelText('Відповідальний');
        // The picker is in the canonical order: the post's rank first, then the name.
        expect(
            within(owner)
                .getAllByRole('option')
                .map((o) => o.textContent),
        ).toEqual(['Оберіть людину', 'Комірник Олег', 'Аліна', 'Тримач Іван']);
        await user.selectOptions(owner, '7');
        await user.click(submit);

        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(accessesApi.createAccess).toHaveBeenCalledWith(
            expect.objectContaining({
                name: 'Кабінет постачальника',
                kind: 'mailbox',
                rotation: 'manual',
                owner_worker_id: 7,
            }),
        );
    });

    it('a refused «Додати доступ» keeps the dialog and says the server’s reason', async () => {
        vi.mocked(accessesApi.createAccess).mockRejectedValue(
            new ApiError(409, { detail: 'Доступ з такою назвою вже є' }),
        );
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Додати доступ' }));
        const dialog = await screen.findByRole('dialog');
        await user.type(within(dialog).getByLabelText('Назва'), 'Пошта складу');
        await user.selectOptions(within(dialog).getByLabelText('Відповідальний'), '7');
        await user.click(within(dialog).getByRole('button', { name: 'Додати доступ' }));

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            'Доступ з такою назвою вже є',
        );
        expect(screen.getByRole('dialog')).toBeInTheDocument();
        expect(within(dialog).getByLabelText('Назва')).toHaveValue('Пошта складу');
    });

    it('«Закрити» on a holder asks once, names the person and closes that row', async () => {
        vi.mocked(accessesApi.closeHolder).mockResolvedValue(undefined);
        const user = userEvent.setup();
        renderCard();

        await user.click(
            await screen.findByRole('button', {
                name: 'Закрити тримача Тримач Іван для «Пошта складу»',
            }),
        );
        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('Тримач Іван більше не тримає «Пошта складу»');
        await user.click(within(dialog).getByRole('button', { name: 'Закрити тримача' }));

        await waitFor(() => expect(accessesApi.closeHolder).toHaveBeenCalledWith(31));
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    });

    it('«Додати тримача» offers only the people who do not hold it yet', async () => {
        vi.mocked(accessesApi.addHolder).mockResolvedValue(32);
        const user = userEvent.setup();
        renderCard();

        const mail = (await screen.findByText('Пошта складу')).closest('li') as HTMLElement;
        await user.click(within(mail).getByRole('button', { name: 'Додати тримача' }));
        const dialog = await screen.findByRole('dialog');
        const picker = within(dialog).getByLabelText('Хто тримає доступ');
        expect(within(picker).queryByText('Тримач Іван')).not.toBeInTheDocument();
        await user.selectOptions(picker, '5');
        await user.click(within(dialog).getByRole('button', { name: 'Записати тримача' }));

        await waitFor(() => expect(accessesApi.addHolder).toHaveBeenCalledWith(1, 5));
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    });

    it('the open checklist shows the done proof and the overdue step with its two buttons', async () => {
        renderCard();

        const list = await screen.findByRole('region', { name: 'Офбординг: Пішов Петро' });
        expect(
            within(list).getByText('Вхід на сайт закрито: завершено сесій - 2'),
        ).toBeInTheDocument();
        expect(within(list).getByText('прострочено')).toBeInTheDocument();
        expect(within(list).getAllByRole('button', { name: 'Виконано' })).toHaveLength(1);
    });

    it('«Виконано» closes the step on the server', async () => {
        vi.mocked(accessesApi.completeStep).mockResolvedValue({
            status: 'done',
            checklist_closed: true,
        });
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Виконано' }));

        await waitFor(() => expect(accessesApi.completeStep).toHaveBeenCalledWith(101));
        expect(
            await screen.findByText(/Список офбордингу «Пішов Петро» закрито/),
        ).toBeInTheDocument();
    });

    it('«Пропустити — чому?» will not send without a reason, and sends the reason typed', async () => {
        vi.mocked(accessesApi.skipStep).mockResolvedValue({
            status: 'skipped',
            checklist_closed: true,
        });
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Пропустити - чому?' }));
        const send = screen.getByRole('button', { name: 'Пропустити крок' });
        expect(send).toBeDisabled();
        expect(screen.getByText('Без причини крок не пропустити')).toBeInTheDocument();

        await user.type(
            screen.getByLabelText('Чому пропущено «Змінити пароль: Пошта складу»'),
            'Пароля він не знав',
        );
        await user.click(send);

        await waitFor(() =>
            expect(accessesApi.skipStep).toHaveBeenCalledWith(101, 'Пароля він не знав'),
        );
        await waitFor(() =>
            expect(
                screen.queryByRole('button', { name: 'Пропустити крок' }),
            ).not.toBeInTheDocument(),
        );
    });

    it('a refused step keeps the reason and says why', async () => {
        vi.mocked(accessesApi.skipStep).mockRejectedValue(
            new ApiError(409, { detail: 'Список скасовано - людина повернулася на роботу' }),
        );
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Пропустити - чому?' }));
        const field = screen.getByLabelText('Чому пропущено «Змінити пароль: Пошта складу»');
        await user.type(field, 'Причина');
        await user.click(screen.getByRole('button', { name: 'Пропустити крок' }));

        expect(
            await screen.findByText('Список скасовано - людина повернулася на роботу'),
        ).toBeInTheDocument();
        expect(field).toHaveValue('Причина');
    });
});

describe('AccessesCard: Workspace address, editing, automatic steps («И-5c»)', () => {
    const WORKSPACE_MAIL: SharedAccess = {
        ...MAIL,
        id: 3,
        name: 'Пошта офісу',
        rotation: 'api_google',
        account_address: 'office@prometeya.test',
        holders: [],
    };

    const rotateStep = step({
        id: 102,
        title: 'Змінити пароль: Пошта офісу',
        access_id: 3,
        account: 'office@prometeya.test',
        auto: 'rotate',
    });

    const withSteps = (...steps: OffboardingStep[]): OffboardingChecklist => ({
        ...CHECKLIST,
        open_steps: steps.length,
        total_steps: steps.length,
        steps,
    });

    it('a mailbox asks for its address and «через Google Workspace» is not offered («В-45»)', async () => {
        vi.mocked(accessesApi.createAccess).mockResolvedValue(4);
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Додати доступ' }));
        const dialog = await screen.findByRole('dialog');
        const rotation = within(dialog).getByLabelText('Як закривати, коли людина йде');
        expect(
            within(rotation).queryByRole('option', { name: 'Закривати через Google Workspace' }),
        ).not.toBeInTheDocument();
        expect(
            within(dialog).getByText(/ротація - вручну за посиланням \(рішення В-45\)/),
        ).toBeInTheDocument();

        await user.type(within(dialog).getByLabelText('Назва'), 'Пошта офісу');
        await user.selectOptions(within(dialog).getByLabelText('Відповідальний'), '7');
        await user.type(within(dialog).getByLabelText('Адреса скриньки'), 'office@prometeya.test');
        await user.click(within(dialog).getByRole('button', { name: 'Додати доступ' }));

        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(accessesApi.createAccess).toHaveBeenCalledWith(
            expect.objectContaining({
                kind: 'mailbox',
                rotation: 'manual',
                account_address: 'office@prometeya.test',
            }),
        );
    });

    it('an access that is not a mailbox sends no address even if one was typed before', async () => {
        vi.mocked(accessesApi.createAccess).mockResolvedValue(4);
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Додати доступ' }));
        const dialog = await screen.findByRole('dialog');
        await user.type(within(dialog).getByLabelText('Назва'), 'Кабінет');
        await user.selectOptions(within(dialog).getByLabelText('Відповідальний'), '7');
        await user.type(within(dialog).getByLabelText('Адреса скриньки'), 'x@prometeya.test');
        await user.selectOptions(within(dialog).getByLabelText('Вид'), 'site_account');
        expect(within(dialog).queryByLabelText('Адреса скриньки')).not.toBeInTheDocument();
        await user.click(within(dialog).getByRole('button', { name: 'Додати доступ' }));

        await waitFor(() =>
            expect(accessesApi.createAccess).toHaveBeenCalledWith(
                expect.objectContaining({ rotation: 'manual', account_address: '' }),
            ),
        );
    });

    it('the card says the mailboxes are rotated by hand behind a link («В-45»)', async () => {
        renderCard();

        expect(
            await screen.findByText(/Спільні скриньки Google: ротація - вручну за посиланням/),
        ).toBeInTheDocument();
    });

    it('the registry prints the Google account under the access name', async () => {
        vi.mocked(accessesApi.getRegistry).mockResolvedValue({
            ...REGISTRY,
            accesses: [WORKSPACE_MAIL],
        });
        renderCard();

        const row = (await screen.findByText('Пошта офісу')).closest('li') as HTMLElement;
        expect(within(row).getByText('office@prometeya.test')).toBeInTheDocument();
        expect(within(row).getByText(/закривати через Google Workspace/)).toBeInTheDocument();
    });

    it('«Змінити» sends only the fields that changed, and a refusal keeps the form', async () => {
        vi.mocked(accessesApi.updateAccess)
            .mockRejectedValueOnce(new ApiError(409, { detail: 'Доступ з такою назвою вже є' }))
            .mockResolvedValueOnce(['name', 'owner_worker_id']);
        const user = userEvent.setup();
        renderCard();

        const mail = (await screen.findByText('Пошта складу')).closest('li') as HTMLElement;
        await user.click(within(mail).getByRole('button', { name: 'Змінити' }));
        const dialog = await screen.findByRole('dialog');
        const save = within(dialog).getByRole('button', { name: 'Зберегти зміни' });
        expect(save).toBeDisabled();
        expect(within(dialog).getByText('Поля такі самі, як були')).toBeInTheDocument();

        const name = within(dialog).getByLabelText('Назва');
        await user.clear(name);
        await user.type(name, 'Ключ від складу');
        await user.selectOptions(within(dialog).getByLabelText('Відповідальний'), '5');
        await user.click(save);

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            'Доступ з такою назвою вже є',
        );
        expect(accessesApi.updateAccess).toHaveBeenLastCalledWith(1, {
            name: 'Ключ від складу',
            owner_worker_id: 5,
        });

        await user.clear(name);
        await user.type(name, 'Пошта комори');
        await user.click(save);
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(accessesApi.updateAccess).toHaveBeenLastCalledWith(1, {
            name: 'Пошта комори',
            owner_worker_id: 5,
        });
    });

    it('without `auto` there is no automatic button — the step stays manual', async () => {
        vi.mocked(accessesApi.getChecklists).mockResolvedValue([
            withSteps({ ...rotateStep, auto: null }),
        ]);
        renderCard();

        await screen.findByRole('region', { name: 'Офбординг: Пішов Петро' });
        expect(screen.getByRole('button', { name: 'Виконано' })).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Змінити автоматично' }),
        ).not.toBeInTheDocument();
    });

    it('«Змінити автоматично» shows the password once, copies it, and forgets it on close', async () => {
        vi.mocked(accessesApi.getChecklists).mockResolvedValue([withSteps(rotateStep)]);
        vi.mocked(accessesApi.rotate).mockResolvedValue({
            password: 'Kx7#mP2q-Lw9+Zt4@Rb8',
            signed_out: true,
            step_closed: true,
            checklist_closed: true,
            last_rotated_at: '2026-10-24T14:00:00+03:00',
        });
        const user = userEvent.setup();
        const writeText = vi.fn().mockResolvedValue(undefined);
        Object.defineProperty(navigator, 'clipboard', {
            value: { writeText },
            configurable: true,
        });
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Змінити автоматично' }));
        let dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('office@prometeya.test');
        expect(accessesApi.rotate).not.toHaveBeenCalled();
        const reads = vi.mocked(accessesApi.getChecklists).mock.calls.length;

        await user.click(within(dialog).getByRole('button', { name: 'Змінити пароль у Google' }));
        expect(accessesApi.rotate).toHaveBeenCalledWith(3, 102);
        dialog = await screen.findByRole('dialog');
        expect(within(dialog).getByLabelText('Новий пароль')).toHaveTextContent(
            'Kx7#mP2q-Lw9+Zt4@Rb8',
        );
        expect(
            within(dialog).getByText(
                'Скопіюйте у сховище паролів зараз - більше його ніхто не покаже',
            ),
        ).toBeInTheDocument();
        // Nothing is re-read while the password is on screen.
        expect(vi.mocked(accessesApi.getChecklists).mock.calls.length).toBe(reads);

        await user.click(within(dialog).getByRole('button', { name: 'Копіювати пароль' }));
        expect(writeText).toHaveBeenCalledWith('Kx7#mP2q-Lw9+Zt4@Rb8');
        expect(within(dialog).getByRole('button', { name: 'Скопійовано' })).toBeInTheDocument();

        // A stray Escape does not throw the password away.
        await user.keyboard('{Escape}');
        expect(screen.getByLabelText('Новий пароль')).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Пароль у сховищі - закрити' }));
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(screen.queryByText('Kx7#mP2q-Lw9+Zt4@Rb8')).not.toBeInTheDocument();
        expect(
            await screen.findByText(/Список офбордингу «Пішов Петро» закрито/),
        ).toBeInTheDocument();
        await waitFor(() =>
            expect(vi.mocked(accessesApi.getChecklists).mock.calls.length).toBeGreaterThan(reads),
        );
    });

    it('a refused rotation says the server’s reason and shows no password', async () => {
        vi.mocked(accessesApi.getChecklists).mockResolvedValue([withSteps(rotateStep)]);
        vi.mocked(accessesApi.rotate).mockRejectedValue(
            new ApiError(409, {
                detail: 'Google: делегування або роль адміністратора не дає права змінити цей акаунт',
            }),
        );
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Змінити автоматично' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Змінити пароль у Google' }));

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            'делегування або роль адміністратора не дає права',
        );
        expect(within(dialog).queryByLabelText('Новий пароль')).not.toBeInTheDocument();
        expect(screen.queryByText(/закрито: відкритих кроків не лишилося/)).not.toBeInTheDocument();
    });

    it('a rotation Google did not sign out of says the step stays open', async () => {
        vi.mocked(accessesApi.getChecklists).mockResolvedValue([withSteps(rotateStep)]);
        vi.mocked(accessesApi.rotate).mockResolvedValue({
            password: 'Qa1!Ws2@Ed3#Rf4%Tg5+',
            signed_out: false,
            step_closed: false,
            checklist_closed: false,
            last_rotated_at: '2026-10-24T14:00:00+03:00',
        });
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Змінити автоматично' }));
        await user.click(await screen.findByRole('button', { name: 'Змінити пароль у Google' }));

        expect(await screen.findByText(/Крок\s+лишається відкритим/)).toBeInTheDocument();
        expect(screen.getByLabelText('Новий пароль')).toHaveTextContent('Qa1!Ws2@Ed3#Rf4%Tg5+');
    });

    const googleStep = (changed: { changed_by: string | null; changed_at: string | null }) =>
        step({
            id: 103,
            title: 'Призупинити акаунт Google: petro@prometeya.test',
            kind: 'google',
            access_id: null,
            account: 'petro@prometeya.test',
            google_account: {
                address: 'petro@prometeya.test',
                console_url: 'https://admin.google.com/ac/users?q=petro@prometeya.test',
                ...changed,
            },
        });

    it('the leaver’s own account is a hand step: the address, who changed it, the console link', async () => {
        vi.mocked(accessesApi.getChecklists).mockResolvedValue([
            withSteps(
                googleStep({ changed_by: 'Пішов Петро', changed_at: '2026-10-20T09:15:00+03:00' }),
            ),
        ]);
        vi.mocked(accessesApi.completeStep).mockResolvedValue({
            status: 'done',
            checklist_closed: false,
        });
        const user = userEvent.setup();
        renderCard();

        expect(await screen.findByText('Адреса:', { exact: false })).toHaveTextContent(
            'Адреса: petro@prometeya.test',
        );
        expect(
            screen.getByText(/Адресу в картці востаннє змінив\(ла\) Пішов Петро 20\.10/),
        ).toBeInTheDocument();
        const link = screen.getByRole('link', { name: 'Знайти акаунт у консолі Google' });
        expect(link).toHaveAttribute(
            'href',
            'https://admin.google.com/ac/users?q=petro@prometeya.test',
        );
        expect(link).toHaveAttribute('target', '_blank');
        expect(screen.queryByRole('button', { name: 'Призупинити автоматично' })).toBeNull();
        expect(screen.queryByRole('button', { name: 'Змінити автоматично' })).toBeNull();

        await user.click(screen.getByRole('button', { name: 'Виконано' }));
        await waitFor(() => expect(accessesApi.completeStep).toHaveBeenCalledWith(103));
    });

    it('an address nobody changed says the journal has no edit of it', async () => {
        vi.mocked(accessesApi.getChecklists).mockResolvedValue([
            withSteps(googleStep({ changed_by: null, changed_at: null })),
        ]);
        renderCard();

        expect(await screen.findByText('Змін цієї адреси в журналі немає')).toBeInTheDocument();
    });
});

describe('AccessesCard: a shared mailbox rotated by hand behind a link («И-5f»)', () => {
    const mailboxStep = step({
        id: 103,
        title: 'Змінити пароль скриньки sklad@prometeya.test',
        mailbox: {
            address: 'sklad@prometeya.test',
            console_url: 'https://admin.google.com/ac/users?q=sklad@prometeya.test',
            vault_item_hint: 'Офіс / Пошта складу',
        },
    });

    beforeEach(() => {
        vi.mocked(accessesApi.getChecklists).mockResolvedValue([
            { ...CHECKLIST, open_steps: 1, total_steps: 1, steps: [mailboxStep] },
        ]);
    });

    it('draws the four steps in order: generate, the console link, the vault, «Пароль змінено»', async () => {
        renderCard();

        const link = await screen.findByRole('link', {
            name: 'Відкрити sklad@prometeya.test у консолі Google',
        });
        expect(link).toHaveAttribute(
            'href',
            'https://admin.google.com/ac/users?q=sklad@prometeya.test',
        );
        expect(link).toHaveAttribute('target', '_blank');
        expect(screen.getByRole('button', { name: 'Згенерувати пароль' })).toBeInTheDocument();
        expect(screen.getByText(/запис «Офіс \/ Пошта складу»/)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Пароль змінено' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Виконано' })).not.toBeInTheDocument();
    });

    it('shows the generated password once, copies it, and hides it after 60 s', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        try {
            vi.mocked(accessesApi.mailboxPassword).mockResolvedValue('Aa1!Aa1!Aa1!Aa1!Aa1!');
            const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
            const writeText = vi.fn().mockResolvedValue(undefined);
            Object.defineProperty(navigator, 'clipboard', {
                value: { writeText },
                configurable: true,
            });
            renderCard();

            await user.click(await screen.findByRole('button', { name: 'Згенерувати пароль' }));
            expect(accessesApi.mailboxPassword).toHaveBeenCalledWith(103);
            expect(await screen.findByLabelText('Новий пароль')).toHaveTextContent(
                'Aa1!Aa1!Aa1!Aa1!Aa1!',
            );
            await user.click(screen.getByRole('button', { name: 'Копіювати пароль' }));
            expect(writeText).toHaveBeenCalledWith('Aa1!Aa1!Aa1!Aa1!Aa1!');
            expect(screen.getByRole('button', { name: 'Скопійовано' })).toBeInTheDocument();

            await vi.advanceTimersByTimeAsync(60_000);
            await waitFor(() =>
                expect(screen.queryByLabelText('Новий пароль')).not.toBeInTheDocument(),
            );
            expect(screen.queryByText('Aa1!Aa1!Aa1!Aa1!Aa1!')).not.toBeInTheDocument();
            expect(
                screen.getByRole('button', { name: 'Згенерувати новий пароль' }),
            ).toBeInTheDocument();
        } finally {
            vi.useRealTimers();
        }
    });

    it('a refused generation says the server sentence and shows no password', async () => {
        vi.mocked(accessesApi.mailboxPassword).mockRejectedValue(
            new ApiError(409, { detail: 'Цей крок уже закрито - оновіть сторінку' }),
        );
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Згенерувати пароль' }));

        expect(
            await screen.findByText('Цей крок уже закрито - оновіть сторінку'),
        ).toBeInTheDocument();
        expect(screen.queryByLabelText('Новий пароль')).not.toBeInTheDocument();
    });

    it('«Пароль змінено» closes the step on the server', async () => {
        vi.mocked(accessesApi.completeStep).mockResolvedValue({
            status: 'done',
            checklist_closed: true,
        });
        const user = userEvent.setup();
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Пароль змінено' }));

        await waitFor(() => expect(accessesApi.completeStep).toHaveBeenCalledWith(103));
    });

    it('the registry row says who changed the password last', async () => {
        vi.mocked(accessesApi.getRegistry).mockResolvedValue({
            ...REGISTRY,
            accesses: [
                {
                    ...MAIL,
                    last_rotated_at: '2026-10-30T14:00:00+02:00',
                    last_rotated_by: person(7, 'Комірник Олег'),
                },
            ],
        });
        renderCard();

        const row = (await screen.findByText('Офіс / Пошта складу')).closest('li') as HTMLElement;
        expect(within(row).getByText('· Комірник Олег')).toBeInTheDocument();
    });
});

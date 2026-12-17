import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { directorApi, HikStateSchema, type HikState } from '@/api/director.api';
import { validateStrict } from '@/api/validate';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { expectNoA11yViolations } from '@/test/a11y';
import HikConnectPanel from './HikConnectPanel';

vi.mock('@/api/director.api', async (importOriginal) => {
    const real = await importOriginal<typeof import('@/api/director.api')>();
    return {
        ...real,
        directorApi: {
            getHikState: vi.fn(),
            saveHikSettings: vi.fn(),
            getHikCatalog: vi.fn(),
            getHikPreview: vi.fn(),
            runHikSync: vi.fn(),
            linkHikPerson: vi.fn(),
            ignoreHikPerson: vi.fn(),
            retryHikPerson: vi.fn(),
            retryAllHikPersons: vi.fn(),
        },
    };
});

const CAP = 'Достигнуто максимальное количество людей';
const POINTER = 'Ліцензія або звільнене місце в порталі - див. docs/hik-connect.md';

/** The first run on the plant (amendments B–C): 94 adopted, strangers, 11 capped. */
const FIRST_RUN: HikState = {
    keys_configured: true,
    quarantine: false,
    settings: {
        enabled: true,
        department_id: 'dep-1',
        department_name: 'Prometeya',
        access_level_id: 'lvl-1',
        access_level_name: 'Prometeya',
        archive_department_id: null,
        archive_department_name: null,
        updated_at: '2026-10-18T09:00:00+00:00',
        updated_by: 'Директор Тестовий',
    },
    last_report: {
        state: 'ok',
        message: 'прийнято з порталу 94, помилок 11',
        started_at: '2026-10-18T09:03:00+00:00',
        finished_at: '2026-10-18T09:03:20+00:00',
        added: 0,
        adopted: 94,
        renamed: 0,
        granted: 0,
        revoked: 0,
        faces: 0,
        failed: 11,
        foreign: 5,
        absent: 0,
        faces_pending: true,
        pending_operation: null,
    },
    counts: {
        staff: 105,
        rows: 110,
        in_portal: 99,
        active: 94,
        revoked: 0,
        foreign: 5,
        ignored: 0,
        pending: 0,
        // The server's «помилки»: the refusals «Помилки» lists, the cap's
        // having their own block and number («ХК-3b»).
        failed: 1,
        absent: 0,
    },
    foreign: [
        { id: 201, code: 'Prs0000002', person_id: 'p-2', name: 'Кущ Діма', face: true },
        { id: 205, code: null, person_id: 'p-5', name: 'Ігнатищ Дмитро', face: true },
    ],
    ignored: [],
    failed: [
        {
            id: 301,
            worker_id: 95,
            full_name: 'Андрієнко Марія Олегівна',
            code: 'E0000095',
            person_id: null,
            error: CAP,
            attempts: 2,
            next_attempt_at: '2026-10-18T10:03:00+00:00',
            cap: true,
        },
        {
            id: 303,
            worker_id: 97,
            full_name: 'Вакуленко Ігор',
            code: 'E0000097',
            person_id: null,
            error: CAP,
            attempts: 1,
            next_attempt_at: '2026-10-18T10:03:00+00:00',
            cap: true,
        },
        {
            id: 302,
            worker_id: 96,
            full_name: 'Бойко Олена',
            code: 'E0000096',
            person_id: null,
            error: "у картці порожнє ім'я - нічого надсилати",
            attempts: 1,
            next_attempt_at: null,
            cap: false,
        },
    ],
    cap: { count: 2, sentence: CAP, pointer: POINTER },
    candidates: [
        {
            id: 9,
            full_name: 'Яременко Ольга',
            unique_code: '0009',
            specialization: 'solderer',
            spec_order: 3,
        },
        {
            id: 4,
            full_name: 'Кущ Дмитро Олегович',
            unique_code: '0004',
            specialization: 'solderer',
            spec_order: 3,
        },
        {
            id: 41,
            full_name: 'Іваненко Петро',
            unique_code: '0041',
            specialization: 'solderer',
            spec_order: 3,
        },
    ],
    no_level_line: 'підрозділ «{name}» не має рівня доступу - призначте його в порталі',
};

const state = (overrides: Partial<HikState> = {}): HikState => ({ ...FIRST_RUN, ...overrides });

function renderPanel() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <HikConnectPanel />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getHikState).mockResolvedValue(FIRST_RUN);
});

describe('HikConnectPanel («ХК-3»)', () => {
    it('the fixture is a payload the strict schema accepts', () => {
        expect(validateStrict(HikStateSchema, FIRST_RUN, 'fixture')).toEqual(FIRST_RUN);
    });

    it('draws the first run: the counts, the cap with its sentence, the last run', async () => {
        renderPanel();

        const counts = await screen.findByLabelText('Лічильники');
        // The cap's people are names inside its block, not a row each.
        expect(screen.getByText(/Андрієнко Марія Олегівна.*Вакуленко Ігор/)).not.toBeNull();
        expect(screen.getByRole('button', { name: 'Повторити всіх' })).toBeInTheDocument();
        expect(screen.getAllByRole('button', { name: 'Повторити' })).toHaveLength(1);
        expect(counts).toHaveTextContent('У штаті105');
        expect(counts).toHaveTextContent('з доступом94');
        expect(counts).toHaveTextContent(/помилки1$/);
        expect(screen.getByText('Не синхронізовано через ліміт плану: 2')).toBeInTheDocument();
        expect(screen.getAllByText(CAP).length).toBeGreaterThan(0);
        expect(screen.getByText(POINTER)).toBeInTheDocument();
        expect(
            screen.getByText(/^Остання звірка: 18\.10 12:03 - прийнято з порталу 94/),
        ).toBeInTheDocument();
        // A stranger without a code is named by the platform's own id.
        expect(screen.getByText(/ID p-5/)).toBeInTheDocument();
    });

    it('says which keys are missing and where to add them, and keeps the run shut', async () => {
        vi.mocked(directorApi.getHikState).mockResolvedValue(
            state({
                keys_configured: false,
                settings: { ...FIRST_RUN.settings, enabled: false },
            }),
        );
        renderPanel();

        expect(
            await screen.findByText(
                'Ключі HIK_APP_KEY / HIK_SECRET_KEY не задані - додайте їх у GitHub Secrets і зробіть деплой',
            ),
        ).toBeInTheDocument();
        expect(screen.getByRole('switch', { name: /Синхронізація увімкнена/ })).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Синхронізувати зараз' })).toBeDisabled();
        expect(screen.getByText('Звірка неможлива без ключів')).toBeInTheDocument();
    });

    it('reads the level from the department, never picks it, and never sends one', async () => {
        vi.mocked(directorApi.getHikState).mockResolvedValue(
            state({
                settings: {
                    ...FIRST_RUN.settings,
                    enabled: false,
                    access_level_id: null,
                    access_level_name: null,
                },
                last_report: { ...FIRST_RUN.last_report!, state: 'no_level', message: 'x' },
            }),
        );
        vi.mocked(directorApi.getHikCatalog).mockResolvedValue({
            departments: [
                {
                    id: 'dep-1',
                    name: 'Prometeya',
                    level_known: true,
                    level_id: 'lvl-1',
                    level_name: 'Prometeya',
                },
                {
                    id: 'dep-2',
                    name: 'відділ1',
                    level_known: true,
                    level_id: null,
                    level_name: null,
                },
                {
                    id: 'dep-9',
                    name: 'Архів',
                    level_known: false,
                    level_id: null,
                    level_name: null,
                },
            ],
        });
        vi.mocked(directorApi.saveHikSettings).mockResolvedValue(state({ changed: true }));
        renderPanel();

        // The run found the department without a level: its own sentence, named.
        expect(
            await screen.findByText(
                'підрозділ «Prometeya» не має рівня доступу - призначте його в порталі',
            ),
        ).toBeInTheDocument();
        // The level is learned only by a run, so the switch is never held for it.
        expect(screen.getByRole('switch', { name: /Синхронізація увімкнена/ })).toBeEnabled();

        await userEvent.click(screen.getByRole('button', { name: 'Змінити налаштування' }));
        const dialog = await screen.findByRole('dialog', { name: 'Налаштування Hik-Connect' });
        expect(within(dialog).queryByLabelText('Рівень доступу')).not.toBeInTheDocument();

        await userEvent.click(within(dialog).getByRole('button', { name: 'Оновити з Hik' }));
        await waitFor(() => expect(directorApi.getHikCatalog).toHaveBeenCalledTimes(1));
        expect(await within(dialog).findByText('Prometeya', { selector: 'p' })).toBeInTheDocument();
        await userEvent.selectOptions(within(dialog).getByLabelText('Підрозділ'), 'dep-2');
        expect(
            within(dialog).getByText(
                'підрозділ «відділ1» не має рівня доступу - призначте його в порталі',
            ),
        ).toBeInTheDocument();
        await userEvent.selectOptions(within(dialog).getByLabelText('Підрозділ'), 'dep-1');
        await userEvent.selectOptions(
            within(dialog).getByLabelText('Підрозділ для архівованих'),
            'dep-9',
        );
        await userEvent.click(
            within(dialog).getByRole('button', { name: 'Зберегти налаштування' }),
        );

        await waitFor(() => expect(directorApi.saveHikSettings).toHaveBeenCalledTimes(1));
        expect(directorApi.saveHikSettings).toHaveBeenCalledWith({
            enabled: false,
            department_id: 'dep-1',
            department_name: 'Prometeya',
            archive_department_id: 'dep-9',
            archive_department_name: 'Архів',
        });
        expect(await screen.findByText('Налаштування Hik-Connect збережено')).toBeInTheDocument();
    });

    it('says a level nobody has read yet will be read by the next run', async () => {
        vi.mocked(directorApi.getHikState).mockResolvedValue(
            state({
                settings: { ...FIRST_RUN.settings, access_level_id: null, access_level_name: null },
                last_report: null,
            }),
        );
        renderPanel();

        expect(await screen.findByText('прочитає найближча звірка')).toBeInTheDocument();
    });

    it('never says «cannot switch on» under a switch that is already on', async () => {
        vi.mocked(directorApi.getHikState).mockResolvedValue(state({ keys_configured: false }));
        renderPanel();

        await screen.findByRole('switch', { name: /Синхронізація увімкнена/ });
        expect(screen.queryByText('Без ключів увімкнути не можна')).not.toBeInTheDocument();
        expect(
            screen.getByText('Увімкнено, але без ключів звірка не виконується'),
        ).toBeInTheDocument();
    });

    it('keeps the settings dialog open on a refused save and says why', async () => {
        vi.mocked(directorApi.saveHikSettings).mockRejectedValue(
            new ApiError(422, { detail: 'Ідентифікатор рівня доступу: не довше 64 символів' }),
        );
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Змінити налаштування' }));
        const dialog = await screen.findByRole('dialog', { name: 'Налаштування Hik-Connect' });
        await userEvent.click(
            within(dialog).getByRole('button', { name: 'Зберегти налаштування' }),
        );

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            'Ідентифікатор рівня доступу: не довше 64 символів',
        );
        expect(
            screen.getByRole('dialog', { name: 'Налаштування Hik-Connect' }),
        ).toBeInTheDocument();
    });

    it('links a stranger to a worker picked from the staff in the people order', async () => {
        vi.mocked(directorApi.linkHikPerson).mockResolvedValue({
            id: 201,
            worker_id: 4,
            status: 'pending',
            code: 'Prs0000002',
            person_id: 'p-2',
        });
        renderPanel();

        const row = (await screen.findByText('Кущ Діма')).closest('li') as HTMLElement;
        await userEvent.click(within(row).getByRole('button', { name: "Зв'язати з …" }));
        const dialog = await screen.findByRole('dialog', {
            name: "Зв'язати «Кущ Діма» з працівником",
        });
        const picker = within(dialog).getByLabelText('Працівник');
        const names = within(picker)
            .getAllByRole('option')
            .slice(1)
            .map((option) => option.textContent?.split(' · ')[0]);
        // «І» before «К» before «Я»: the Ukrainian alphabet, not code points.
        expect(names).toEqual(['Іваненко Петро', 'Кущ Дмитро Олегович', 'Яременко Ольга']);

        await userEvent.type(within(dialog).getByLabelText('Пошук'), 'кущ');
        await userEvent.selectOptions(within(dialog).getByLabelText('Працівник'), '4');
        await userEvent.click(within(dialog).getByRole('button', { name: "Зв'язати" }));

        await waitFor(() => expect(directorApi.linkHikPerson).toHaveBeenCalledWith(201, 4));
        expect(
            await screen.findByText("Зв'язано: Кущ Дмитро Олегович ↔ Prs0000002 - звірку запущено"),
        ).toBeInTheDocument();
    });

    it('a refused link keeps the dialog open with the server’s sentence', async () => {
        vi.mocked(directorApi.linkHikPerson).mockRejectedValue(
            new ApiError(422, { detail: 'Кущ Дмитро Олегович уже є у порталі як E0000004' }),
        );
        renderPanel();

        const row = (await screen.findByText('Кущ Діма')).closest('li') as HTMLElement;
        await userEvent.click(within(row).getByRole('button', { name: "Зв'язати з …" }));
        const dialog = await screen.findByRole('dialog', {
            name: "Зв'язати «Кущ Діма» з працівником",
        });
        await userEvent.selectOptions(within(dialog).getByLabelText('Працівник'), '4');
        await userEvent.click(within(dialog).getByRole('button', { name: "Зв'язати" }));

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            'Кущ Дмитро Олегович уже є у порталі як E0000004',
        );
    });

    it('ignores a stranger and names who', async () => {
        vi.mocked(directorApi.ignoreHikPerson).mockResolvedValue({
            id: 205,
            worker_id: null,
            status: 'ignored',
            code: null,
            person_id: 'p-5',
        });
        renderPanel();

        const row = (await screen.findByText('Ігнатищ Дмитро')).closest('li') as HTMLElement;
        await userEvent.click(within(row).getByRole('button', { name: 'Ігнорувати' }));

        await waitFor(() => expect(directorApi.ignoreHikPerson).toHaveBeenCalledWith(205));
        expect(await screen.findByText('Ігнатищ Дмитро ігнорується')).toBeInTheDocument();
    });

    it('retries a refused person', async () => {
        vi.mocked(directorApi.retryHikPerson).mockResolvedValue({
            id: 302,
            worker_id: 96,
            status: 'failed',
            code: 'E0000096',
            person_id: null,
        });
        renderPanel();

        const row = (await screen.findByText('Бойко Олена')).closest('li') as HTMLElement;
        await userEvent.click(within(row).getByRole('button', { name: 'Повторити' }));

        await waitFor(() => expect(directorApi.retryHikPerson).toHaveBeenCalledWith(302));
        expect(
            await screen.findByText('Бойко Олена: повторна спроба - звірку запущено'),
        ).toBeInTheDocument();
    });

    it('retries everybody the cap refused with one request', async () => {
        vi.mocked(directorApi.retryAllHikPersons).mockResolvedValue({ retried: 2, refused: [] });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Повторити всіх' }));

        await waitFor(() =>
            expect(directorApi.retryAllHikPersons).toHaveBeenCalledWith([301, 303]),
        );
        expect(directorApi.retryAllHikPersons).toHaveBeenCalledTimes(1);
        expect(directorApi.retryHikPerson).not.toHaveBeenCalled();
        expect(
            await screen.findByText('2 особи: повторна спроба - звірку запущено'),
        ).toBeInTheDocument();
    });

    it('names whom the bulk retry refused and counts only the retried', async () => {
        vi.mocked(directorApi.retryAllHikPersons).mockResolvedValue({
            retried: 1,
            refused: [
                {
                    id: 303,
                    name: 'Вакуленко Ігор',
                    reason: 'Повторити можна лише запис з помилкою',
                },
            ],
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Повторити всіх' }));

        expect(
            await screen.findByText('1 особа: повторна спроба - звірку запущено'),
        ).toBeInTheDocument();
        expect(
            await screen.findByText(
                'Не повторено: Вакуленко Ігор: Повторити можна лише запис з помилкою',
            ),
        ).toBeInTheDocument();
    });

    it('sends a list longer than the server takes in chunks and sums the answers', async () => {
        const capped = Array.from({ length: 501 }, (_, i) => ({
            ...FIRST_RUN.failed[0]!,
            id: 1000 + i,
            worker_id: 1000 + i,
            full_name: `Особа ${i}`,
        }));
        vi.mocked(directorApi.getHikState).mockResolvedValue(
            state({ failed: capped, cap: { count: 501, sentence: CAP, pointer: POINTER } }),
        );
        vi.mocked(directorApi.retryAllHikPersons)
            .mockResolvedValueOnce({ retried: 500, refused: [] })
            .mockRejectedValueOnce(new Error('Забагато спроб. Спробуйте пізніше.'));
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Повторити всіх' }));

        await waitFor(() => expect(directorApi.retryAllHikPersons).toHaveBeenCalledTimes(2));
        const calls = vi.mocked(directorApi.retryAllHikPersons).mock.calls;
        expect(calls.map(([ids]) => ids.length)).toEqual([500, 1]);
        expect(
            await screen.findByText('500 осіб: повторна спроба - звірку запущено'),
        ).toBeInTheDocument();
        // The chunk the server did not take is named, never counted as done.
        expect(
            await screen.findByText('Не повторено: Особа 500: Забагато спроб. Спробуйте пізніше.'),
        ).toBeInTheDocument();
    });

    it('shows «очікують» as the server counted it, a lost person once', async () => {
        // The server folds a staff worker the portal lost into `pending`;
        // `absent` is the same person and must not be added again.
        vi.mocked(directorApi.getHikState).mockResolvedValue(
            state({ counts: { ...FIRST_RUN.counts, pending: 1, absent: 1 } }),
        );
        renderPanel();

        const counts = await screen.findByLabelText('Лічильники');
        expect(counts).toHaveTextContent('очікують1помилки');
    });

    it('says the run did not start when the sync is off, naming why', async () => {
        vi.mocked(directorApi.getHikState).mockResolvedValue(
            state({ settings: { ...FIRST_RUN.settings, enabled: false } }),
        );
        vi.mocked(directorApi.retryHikPerson).mockResolvedValue({
            id: 302,
            worker_id: 96,
            status: 'failed',
            code: 'E0000096',
            person_id: null,
        });
        renderPanel();

        const row = (await screen.findByText('Бойко Олена')).closest('li') as HTMLElement;
        await userEvent.click(within(row).getByRole('button', { name: 'Повторити' }));

        expect(
            await screen.findByText(
                'Бойко Олена: повторна спроба буде з першою звіркою, але зараз її не запущено - синхронізацію вимкнено',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByText(/звірку запущено$/)).not.toBeInTheDocument();
    });

    it('lets an ignored person be linked, which undoes the ignore', async () => {
        vi.mocked(directorApi.getHikState).mockResolvedValue(
            state({
                ignored: [
                    {
                        id: 207,
                        code: 'Prs0000007',
                        person_id: 'p-7',
                        name: 'Гість Петро',
                        face: false,
                    },
                ],
            }),
        );
        renderPanel();

        const row = (await screen.findByText('Гість Петро')).closest('li') as HTMLElement;
        expect(within(row).getByRole('button', { name: "Зв'язати з …" })).toBeInTheDocument();
        expect(within(row).queryByRole('button', { name: 'Ігнорувати' })).not.toBeInTheDocument();
    });

    it('lists the dry run by what would happen, revoke way included', async () => {
        vi.mocked(directorApi.getHikPreview).mockResolvedValue({
            report: { ...FIRST_RUN.last_report! },
            acts: [
                {
                    op: 'adopt',
                    code: 'E0000001',
                    worker_id: 1,
                    line: '= Бойко Іван (E0000001) → прийняти з порталу',
                },
                {
                    op: 'revoke',
                    code: 'E0000006',
                    worker_id: 6,
                    line: '− Литвин Ганна (E0000006) → зняти доступ (архівовано)',
                },
                {
                    op: 'revoke_waiting',
                    code: 'E0000007',
                    worker_id: 7,
                    line: '- Сидоренко Ліна (E0000007) → зняти доступ; спосіб визначить проба',
                },
                {
                    op: 'foreign',
                    code: 'Prs0000002',
                    worker_id: null,
                    line: '? Кущ Діма (Prs0000002) → невідомий у порталі',
                },
            ],
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Що буде зроблено' }));
        const dialog = await screen.findByRole('dialog', { name: 'Що буде зроблено' });

        expect(
            await within(dialog).findByRole('heading', { name: 'Прийняти з порталу: 1' }),
        ).toBeInTheDocument();
        // A revoke whose way is still unknown is not a door this run shuts.
        expect(
            within(dialog).getByRole('heading', { name: 'Зняти доступ: 1' }),
        ).toBeInTheDocument();
        expect(
            within(dialog).getByRole('heading', {
                name: 'Доступ ще не знято - спосіб визначить проба: 1',
            }),
        ).toBeInTheDocument();
        expect(
            within(dialog).getByRole('heading', { name: 'Невідомі в порталі: 1' }),
        ).toBeInTheDocument();
    });

    it('lists a revoke with no way to take the door, and the reopened', async () => {
        vi.mocked(directorApi.getHikPreview).mockResolvedValue({
            report: { ...FIRST_RUN.last_report! },
            acts: [
                {
                    op: 'revoke_no_way',
                    code: 'E0000008',
                    worker_id: 8,
                    line: '− Гнатюк Олег (E0000008) → зняти доступ (архівовано; немає способу зняти доступ: потрібен підрозділ «Архів» або термін дії особи)',
                },
                {
                    op: 'reopened',
                    code: 'E0000009',
                    worker_id: 9,
                    line: '! Мазур Інна (E0000009) → доступ знову відкрито порталом, зняти',
                },
            ],
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Що буде зроблено' }));
        const dialog = await screen.findByRole('dialog', { name: 'Що буде зроблено' });

        expect(
            await within(dialog).findByRole('heading', {
                name: 'Немає способу зняти доступ: потрібен підрозділ «Архів» або термін дії особи: 1',
            }),
        ).toBeInTheDocument();
        expect(
            within(dialog).queryByRole('heading', { name: /^Зняти доступ/ }),
        ).not.toBeInTheDocument();
        expect(
            within(dialog).getByRole('heading', {
                name: 'Портал знову відкрив доступ - зняти: 1',
            }),
        ).toBeInTheDocument();
    });

    it('names the people still waiting when the dry run has no new acts', async () => {
        vi.mocked(directorApi.getHikPreview).mockResolvedValue({
            report: { ...FIRST_RUN.last_report! },
            acts: [],
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Що буде зроблено' }));

        expect(
            await screen.findByText('Нових дій немає; 3 особи чекають наступної спроби'),
        ).toBeInTheDocument();
    });

    it('says there is nothing to do when the dry run finds nothing', async () => {
        vi.mocked(directorApi.getHikState).mockResolvedValue(state({ failed: [], cap: null }));
        vi.mocked(directorApi.getHikPreview).mockResolvedValue({
            report: { ...FIRST_RUN.last_report! },
            acts: [],
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Що буде зроблено' }));

        expect(await screen.findByText('Все збігається, робити нічого')).toBeInTheDocument();
    });

    it('starts a run and says so', async () => {
        vi.mocked(directorApi.runHikSync).mockResolvedValue({
            started: true,
            message: "Звірку запущено - результат з'явиться в рядку «Остання звірка»",
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Синхронізувати зараз' }));

        expect(
            await screen.findByText(
                "Звірку запущено - результат з'явиться в рядку «Остання звірка»",
            ),
        ).toBeInTheDocument();
    });

    it('has no accessibility violations on the first-run picture', async () => {
        const { container } = renderPanel();
        await screen.findByText('Кущ Діма');

        await expectNoA11yViolations(container);
    });
});

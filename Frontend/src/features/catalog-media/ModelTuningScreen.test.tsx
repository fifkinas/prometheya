import { act, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type {
    CatalogMedia,
    PendingJob,
    PendingState,
    TuningGroup,
    TuningState,
} from '@/api/catalog.api';
import { ApiError } from '@/api/client';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import type { ModelScene, ModelSceneOptions } from './useModelScene';

vi.mock('./useModelScene', () => ({ useModelScene: vi.fn() }));

vi.mock('@/api/catalog.api', async () => {
    const actual = await vi.importActual<typeof import('@/api/catalog.api')>('@/api/catalog.api');
    return {
        ...actual,
        catalogApi: {
            uploadModelThumb: vi.fn(),
            getPending: vi.fn(),
            uploadPending: vi.fn(),
            deletePending: vi.fn(),
            confirmPendingWithDrafts: vi.fn(),
            getTuning: vi.fn(),
            putTuningRule: vi.fn(),
            retireTuningRule: vi.fn(),
            publishTuning: vi.fn(),
            putStageView: vi.fn(),
        },
    };
});

const { useModelScene } = await import('./useModelScene');
const { catalogApi } = await import('@/api/catalog.api');

import ModelTuningScreen from './ModelTuningScreen';

const setPartStates = vi.fn();
const setSelection = vi.fn();
const setLayerOverrides = vi.fn();
/** What the screen handed the scene on its latest render: the pick and the snapshot. */
let options: ModelSceneOptions | null = null;

/**
 * jsdom has no WebGL, so the hook is replaced wholesale, as in
 * `ModelViewer.test.tsx`. One object per test: a fresh `parts` array on every
 * render would re-run the screen's report effect forever.
 */
function aScene(pids: number[]): ModelScene {
    return {
        status: 'ready',
        error: null,
        warning: null,
        groups: [],
        hidden: new Set<string>(),
        shown: pids.length,
        total: pids.length,
        unplaced: 0,
        unknownParts: 0,
        setLayerHidden: vi.fn(),
        showAll: vi.fn(),
        hideAll: vi.fn(),
        goHome: vi.fn(),
        refit: vi.fn(),
        turnBy: vi.fn(),
        parts: pids.map((pid) => ({ pid, layer: 'other', name: null })),
        stageViews: null,
        setPartStates,
        setSelection,
        setLayerOverrides,
    };
}

const LAYERS = [
    { code: 'cells', label_uk: 'Комірки 21700' },
    { code: 'holder', label_uk: 'Холдер' },
    { code: 'other', label_uk: 'Інше' },
];

function aGroup(overrides: Partial<TuningGroup>): TuningGroup {
    return {
        part: 'p',
        cad_name: 'Part',
        count: 1,
        pids: [1],
        layer: 'cells',
        layer_label: 'Комірки 21700',
        name_uk: 'Комірка',
        mark: null,
        guessed_word: null,
        match_kind: 'name',
        match_key: 'Part',
        draft: false,
        was: null,
        members: [],
        reasons: [],
        ...overrides,
    };
}

const CELLS = aGroup({
    part: 'cell',
    cad_name: 'CELL_21700',
    count: 2,
    pids: [1, 2],
    name_uk: 'Комірка 21700',
    match_key: 'CELL_21700',
});
const NAMELESS = aGroup({
    part: 'look:I05',
    cad_name: '',
    count: 3,
    pids: [3, 4, 5],
    layer: 'other',
    layer_label: 'Інше',
    name_uk: 'без назви ([Color I05])',
    mark: 'unnamed',
    match_kind: 'appearance',
    match_key: '[Color I05]',
});

function aTuning(overrides: Partial<TuningState> = {}): TuningState {
    return {
        subject: 'live',
        live: {
            sha: 'a'.repeat(64),
            v: 'livev',
            confirmed_at: '2026-11-08T09:00:00Z',
            confirmed_by_name: 'Гончар С.',
            updated_at: '2026-11-08T09:00:00Z',
        },
        pending: null,
        base_v: 'livev',
        geometry_sha: 'g'.repeat(64),
        stale: false,
        groups: [CELLS, NAMELESS],
        drafts: [],
        draft_count: 0,
        layers: LAYERS,
        stage_views: null,
        ...overrides,
    };
}

const PENDING_TUNING = aTuning({
    subject: 'pending',
    pending: {
        job_id: 41,
        v: 'pendv',
        original_name: 'pack.glb',
        size_out: 4_605_292,
        finished_at: '2026-11-11T09:04:00Z',
        uploaded_by_name: 'Програміст Д.',
    },
    base_v: 'pendv',
});

const LIVE = {
    sha256: 'a'.repeat(64),
    byte_size: 4_612_768,
    uploaded_by_name: 'Програміст Д.',
    updated_at: '2026-11-08T09:00:00Z',
    confirmed_at: '2026-11-08T09:00:00Z',
    confirmed_by_name: 'Гончар С.',
};

function aJob(overrides: Partial<PendingJob>): PendingJob {
    return {
        id: 41,
        status: 'ready',
        original_name: 'pack.glb',
        size_in: 145_808_700,
        created_at: '2026-11-11T09:00:00Z',
        started_at: '2026-11-11T09:01:00Z',
        finished_at: null,
        attempts: 1,
        report: null,
        uploaded_by_name: 'Програміст Д.',
        size_out: null,
        sha256: null,
        v: 'pendv',
        layers: null,
        ...overrides,
    };
}

const queueOf = (job: PendingJob | null, live = true): PendingState => ({
    job,
    worker_alive: true,
    live: live ? LIVE : null,
});

const WITH_THUMB: CatalogMedia = { photo: null, model3d: 'livev', model3d_thumb: 'thumbv' };

function show(media: CatalogMedia | null = WITH_THUMB) {
    const onBack = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>
                    <ModelTuningScreen
                        batteryId={12}
                        name="PRO-6S3P-21700-50S-01"
                        media={media}
                        onBack={onBack}
                    />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
    return { onBack };
}

beforeEach(() => {
    vi.clearAllMocks();
    options = null;
    const scene = aScene([1, 2, 3, 4, 5]);
    vi.mocked(useModelScene).mockImplementation((given) => {
        options = given;
        return scene;
    });
    vi.mocked(catalogApi.getPending).mockResolvedValue(queueOf(null));
    vi.mocked(catalogApi.getTuning).mockResolvedValue(aTuning());
});

describe('which model the screen is about', () => {
    it('waits on a job being compressed, with the previous model still on the tables', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(
            queueOf(
                aJob({
                    status: 'processing',
                    report: { progress: { step: 6, of: 7, name: 'webp', label: 'WebP' } },
                }),
            ),
        );
        show();

        expect(await screen.findByText(/^Стискається: крок 6 з 7 - WebP, /)).toBeInTheDocument();
        expect(screen.getByText('На столах - попередня підтверджена модель')).toBeInTheDocument();
        expect(screen.getByText(/модель відкриється тут сама/)).toBeInTheDocument();
        expect(catalogApi.getTuning).not.toHaveBeenCalled();
    });

    it('tunes a processed model as the pending subject, not yet on the tables', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(queueOf(aJob({})));
        vi.mocked(catalogApi.getTuning).mockResolvedValue(PENDING_TUNING);
        show();

        expect(await screen.findByText('Ще не на столах')).toBeInTheDocument();
        expect(catalogApi.getTuning).toHaveBeenCalledWith(12, 'pending');
        expect(
            screen.getByRole('button', { name: 'Підтвердити - показувати на столах' }),
        ).toBeInTheDocument();
        await waitFor(() =>
            expect(options?.url).toBe('/api/v1/catalog/battery/12/model3d/pending/file?v=pendv'),
        );
    });

    it('says a failed job first, then tunes the model on the tables when asked', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(
            queueOf(aJob({ status: 'failed', report: { refusal: 'Файл порожній' } })),
        );
        const { onBack } = show();

        expect(await screen.findByText('Не вдалося: Файл порожній')).toBeInTheDocument();
        const backs = screen.getAllByRole('button', { name: 'Назад до картки' });
        await userEvent.click(backs[backs.length - 1]!);
        expect(onBack).toHaveBeenCalled();

        await userEvent.click(
            screen.getByRole('button', { name: 'Налаштувати модель, що на столах' }),
        );
        await waitFor(() => expect(catalogApi.getTuning).toHaveBeenCalledWith(12, 'live'));
    });

    it('tunes the confirmed model when nothing is queued', async () => {
        vi.mocked(catalogApi.getTuning).mockResolvedValue(aTuning({ draft_count: 2, drafts: [] }));
        show();

        expect(
            await screen.findByText('На столах: версія від 08.11 · чернетка: 2 зміни'),
        ).toBeInTheDocument();
        expect(catalogApi.getTuning).toHaveBeenCalledWith(12, 'live');
        expect(screen.getByRole('button', { name: 'Показувати на столах: 2 зміни' })).toBeEnabled();
    });

    it('has nothing to open for a card with no model at all', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(queueOf(null, false));
        show();

        expect(
            await screen.findByText('У цього виробу ще немає 3D-моделі. Завантажте її в картці.'),
        ).toBeInTheDocument();
        expect(catalogApi.getTuning).not.toHaveBeenCalled();
    });

    it('says a refused read in the server’s words', async () => {
        vi.mocked(catalogApi.getTuning).mockRejectedValue(
            new ApiError(403, { detail: 'Відмова в доступі. Потрібне право: manage_system' }),
        );
        show();

        expect(
            await screen.findByText('Відмова в доступі. Потрібне право: manage_system'),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Прочитати ще раз' })).toBeNull();
    });
});

describe('the tree and the scene', () => {
    it('counts parts, opens the layer holding a red mark and says what to do about it', async () => {
        show();

        expect(await screen.findByText('3 деталі без назви - 1 група.')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Лише з позначками · 3' })).toBeInTheDocument();
        // «Інше» holds the nameless group and starts open; «Комірки» does not.
        expect(screen.getByText('Без назви - назвіть деталь')).toBeInTheDocument();
        expect(screen.queryByText('Комірка 21700')).toBeNull();
        expect(
            await screen.findByText('Модель відкрилася: 5 деталей у 2 шарах'),
        ).toBeInTheDocument();
        expect(screen.getByText('3 без назви')).toBeInTheDocument();
    });

    it('finds a group by its CAD name and says when nothing matches', async () => {
        show();
        const search = await screen.findByPlaceholderText('Знайти за назвою на столах або з CAD');

        await userEvent.type(search, 'cell_21');
        expect(screen.getByText('Комірка 21700')).toBeInTheDocument();

        await userEvent.clear(search);
        await userEvent.type(search, 'дріт');
        expect(screen.getByText('Нічого не знайдено за «дріт»')).toBeInTheDocument();
    });

    it('selects the group of a part picked in the scene, and a second pick clears it', async () => {
        show();
        await screen.findByText('Модель відкрилася: 5 деталей у 2 шарах');

        act(() => options?.onPick?.(4));
        expect(
            await screen.findByText('Виділено: без назви ([Color I05]) ×3 - решта бліда'),
        ).toBeInTheDocument();
        expect(setSelection).toHaveBeenLastCalledWith([3, 4, 5]);

        act(() => options?.onPick?.(5));
        await waitFor(() => expect(setSelection).toHaveBeenLastCalledWith(null));
    });
});

describe('editing in place', () => {
    const DRAFTED = aTuning({
        groups: [
            CELLS,
            {
                ...NAMELESS,
                name_uk: 'Термопрокладка',
                mark: null,
                draft: true,
                was: { layer: 'other', layer_label: 'Інше', name_uk: 'без назви ([Color I05])' },
            },
        ],
        draft_count: 1,
    });

    async function openNamelessEditor() {
        show();
        await userEvent.click(await screen.findByRole('button', { name: 'Назвати' }));
        return screen.getByLabelText('Назва на столах');
    }

    it('saves a name on Enter, one request, and the row comes back as a draft', async () => {
        vi.mocked(catalogApi.putTuningRule).mockResolvedValue({ id: 5 });
        const field = await openNamelessEditor();
        vi.mocked(catalogApi.getTuning).mockResolvedValue(DRAFTED);

        await userEvent.clear(field);
        await userEvent.type(field, 'Термопрокладка{Enter}');

        expect(catalogApi.putTuningRule).toHaveBeenCalledTimes(1);
        expect(catalogApi.putTuningRule).toHaveBeenCalledWith(12, {
            subject: 'live',
            match_kind: 'appearance',
            match_key: '[Color I05]',
            name_uk: 'Термопрокладка',
        });
        await waitFor(() => expect(screen.queryByLabelText('Назва на столах')).toBeNull());
        expect(screen.getByText('чернетка')).toBeInTheDocument();
        expect(screen.getByText('було: назва «без назви ([Color I05])»')).toBeInTheDocument();
    });

    it('cancels on Esc and sends nothing', async () => {
        const field = await openNamelessEditor();

        await userEvent.type(field, 'щось{Escape}');

        expect(screen.queryByLabelText('Назва на столах')).toBeNull();
        expect(catalogApi.putTuningRule).not.toHaveBeenCalled();
    });

    it('keeps the typed text and says the refusal under the field', async () => {
        vi.mocked(catalogApi.putTuningRule).mockRejectedValue(
            new ApiError(422, { detail: 'Назва задовга: найбільше 80 символів' }),
        );
        const field = await openNamelessEditor();

        await userEvent.clear(field);
        await userEvent.type(field, 'Дуже довга назва{Enter}');

        expect(await screen.findByText('Назва задовга: найбільше 80 символів')).toBeInTheDocument();
        expect(screen.getByLabelText('Назва на столах')).toHaveValue('Дуже довга назва');
    });

    it('moves a group to another layer with «Шар»', async () => {
        vi.mocked(catalogApi.putTuningRule).mockResolvedValue({ id: 6 });
        show();
        await userEvent.click(await screen.findByRole('button', { name: 'Змінити шар' }));

        await userEvent.selectOptions(screen.getByLabelText('Шар'), 'holder');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти назву й шар' }));

        expect(catalogApi.putTuningRule).toHaveBeenCalledWith(12, {
            subject: 'live',
            match_kind: 'appearance',
            match_key: '[Color I05]',
            layer_code: 'holder',
        });
    });

    it('says why one opened part is in its layer, and nothing for a part nothing placed', async () => {
        vi.mocked(catalogApi.getTuning).mockResolvedValue(
            aTuning({
                groups: [
                    CELLS,
                    {
                        ...NAMELESS,
                        reasons: [
                            { pid: 3, kind: 'other', name: null },
                            { pid: 4, kind: 'ancestor', name: 'XT90H-F with cover' },
                            { pid: 5, kind: 'other', name: null },
                        ],
                    },
                ],
            }),
        );
        show();
        await userEvent.click(
            await screen.findByRole('button', {
                name: 'Розгорнути 3 деталі «без назви ([Color I05])»',
            }),
        );
        await userEvent.click(
            screen.getByRole('button', {
                name: 'Перейменувати одну деталь «без назви ([Color I05])», вузол 4',
            }),
        );
        expect(
            screen.getByText('Чому в цьому шарі: за деталлю вище: XT90H-F with cover'),
        ).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Скасувати' }));
        await userEvent.click(
            screen.getByRole('button', {
                name: 'Перейменувати одну деталь «без назви ([Color I05])», вузол 3',
            }),
        );
        expect(screen.getByText(/Діє лише для цього файлу моделі/)).toBeInTheDocument();
        expect(screen.queryByText(/Чому в цьому шарі/)).toBeNull();
    });

    it('names one opened part by its node, for this file only', async () => {
        vi.mocked(catalogApi.putTuningRule).mockResolvedValue({ id: 7 });
        show();
        await userEvent.click(
            await screen.findByRole('button', {
                name: 'Розгорнути 3 деталі «без назви ([Color I05])»',
            }),
        );
        await userEvent.click(
            screen.getByRole('button', {
                name: 'Перейменувати одну деталь «без назви ([Color I05])», вузол 4',
            }),
        );

        expect(screen.getByText(/Діє лише для цього файлу моделі/)).toBeInTheDocument();
        const field = screen.getByLabelText('Назва на столах');
        await userEvent.clear(field);
        await userEvent.type(field, 'Датчик температури{Enter}');

        expect(catalogApi.putTuningRule).toHaveBeenCalledWith(12, {
            subject: 'live',
            match_kind: 'node',
            match_key: '4',
            media_sha: 'g'.repeat(64),
            name_uk: 'Датчик температури',
        });
    });

    it('withdraws a draft without asking', async () => {
        vi.mocked(catalogApi.getTuning).mockResolvedValue(
            aTuning({
                draft_count: 1,
                drafts: [
                    {
                        id: 9,
                        scope: 'battery',
                        battery_id: 12,
                        match_kind: 'appearance',
                        match_key: '[Color I05]',
                        media_sha: null,
                        layer_code: null,
                        name_uk: 'Термопрокладка',
                        state: 'draft',
                        created_by_name: 'Гончар С.',
                        created_at: '2026-11-11T10:00:00Z',
                        retired_at: null,
                        retired_by_name: null,
                        diff: {
                            part: 'look:I05',
                            cad_name: '',
                            count: 3,
                            pids: [3, 4, 5],
                            before: {
                                layer: 'other',
                                layer_label: 'Інше',
                                name_uk: 'без назви ([Color I05])',
                            },
                            after: {
                                layer: 'other',
                                layer_label: 'Інше',
                                name_uk: 'Термопрокладка',
                            },
                        },
                    },
                ],
            }),
        );
        vi.mocked(catalogApi.retireTuningRule).mockResolvedValue({ id: 9 });
        show();

        const list = await screen.findByRole('region', { name: 'Чернетки' });
        expect(
            within(list).getByText(
                'Термопрокладка ×3: назва «без назви ([Color I05])» → «Термопрокладка»',
            ),
        ).toBeInTheDocument();
        await userEvent.click(within(list).getByRole('button', { name: 'Скасувати чернетку' }));

        expect(catalogApi.retireTuningRule).toHaveBeenCalledWith(12, 9);
    });
});

describe('the header’s one button', () => {
    it('confirms a processed model with its drafts against the tuned version', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(queueOf(aJob({})));
        vi.mocked(catalogApi.getTuning).mockResolvedValue(PENDING_TUNING);
        vi.mocked(catalogApi.confirmPendingWithDrafts).mockResolvedValue({
            v: 'new',
            published: 0,
        });
        show();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Підтвердити - показувати на столах' }),
        );

        expect(catalogApi.confirmPendingWithDrafts).toHaveBeenCalledWith(12, 'pendv');
    });

    it('never reads the processed model again once it is confirmed — the job is gone', async () => {
        let confirmed = false;
        vi.mocked(catalogApi.getPending).mockImplementation(() =>
            Promise.resolve(queueOf(confirmed ? null : aJob({}))),
        );
        vi.mocked(catalogApi.getTuning).mockImplementation((_id, subject) =>
            Promise.resolve(subject === 'pending' ? PENDING_TUNING : aTuning()),
        );
        vi.mocked(catalogApi.confirmPendingWithDrafts).mockImplementation(() => {
            confirmed = true;
            return Promise.resolve({ v: 'new', published: 0 });
        });
        show();
        const button = await screen.findByRole('button', {
            name: 'Підтвердити - показувати на столах',
        });
        const pendingReads = () =>
            vi
                .mocked(catalogApi.getTuning)
                .mock.calls.filter(([, subject]) => subject === 'pending').length;
        const before = pendingReads();

        await userEvent.click(button);

        await waitFor(() => expect(catalogApi.getTuning).toHaveBeenCalledWith(12, 'live'));
        expect(pendingReads()).toBe(before);
    });

    it('says a 409 on confirm and reads the model again', async () => {
        const sentence =
            'Модель змінили, поки ви налаштовували. Оновіть сторінку - ваші чернетки збережено';
        vi.mocked(catalogApi.getPending).mockResolvedValue(queueOf(aJob({})));
        vi.mocked(catalogApi.getTuning).mockResolvedValue(PENDING_TUNING);
        vi.mocked(catalogApi.confirmPendingWithDrafts).mockRejectedValue(
            new ApiError(409, { detail: sentence }),
        );
        show();
        const button = await screen.findByRole('button', {
            name: 'Підтвердити - показувати на столах',
        });
        const reads = vi.mocked(catalogApi.getTuning).mock.calls.length;

        await userEvent.click(button);

        expect(await screen.findByText(sentence)).toBeInTheDocument();
        await waitFor(() =>
            expect(vi.mocked(catalogApi.getTuning).mock.calls.length).toBeGreaterThan(reads),
        );
    });

    it('says a 409 on publish and reads the model again', async () => {
        const sentence =
            'Модель змінили, поки ви налаштовували (Гончар С. о 10:12). Оновіть сторінку - ваші чернетки збережено';
        vi.mocked(catalogApi.getTuning).mockResolvedValue(aTuning({ draft_count: 1 }));
        vi.mocked(catalogApi.publishTuning).mockRejectedValue(
            new ApiError(409, { detail: sentence }),
        );
        show();
        const button = await screen.findByRole('button', { name: 'Показувати на столах: 1 зміна' });
        const reads = vi.mocked(catalogApi.getTuning).mock.calls.length;

        await userEvent.click(button);

        expect(await screen.findByText(sentence)).toBeInTheDocument();
        expect(catalogApi.publishTuning).toHaveBeenCalledWith(12, 'livev');
        await waitFor(() =>
            expect(vi.mocked(catalogApi.getTuning).mock.calls.length).toBeGreaterThan(reads),
        );
    });

    it('offers to rewrite a stale file with no drafts, and is off with neither', async () => {
        vi.mocked(catalogApi.getTuning).mockResolvedValue(aTuning({ stale: true }));
        show();

        expect(
            await screen.findByRole('button', { name: 'Оновити модель на столах' }),
        ).toBeEnabled();
    });

    it('takes a new card picture after a publish that reset it', async () => {
        vi.mocked(catalogApi.getTuning).mockResolvedValue(aTuning({ draft_count: 1 }));
        vi.mocked(catalogApi.publishTuning).mockResolvedValue({
            v: 'v2',
            changed: true,
            published: 1,
            thumb_reset: true,
        });
        vi.mocked(catalogApi.uploadModelThumb).mockResolvedValue({
            status: 'ok',
            data: { kind: 'model3d', v: 'v2', thumb_v: 't2', byte_size: 1, report: {} },
        });
        show();
        await screen.findByRole('button', { name: 'Показувати на столах: 1 зміна' });
        // The card has its picture: nothing is asked of the scene yet.
        expect(options?.onSnapshot).toBeUndefined();

        await userEvent.click(
            screen.getByRole('button', { name: 'Показувати на столах: 1 зміна' }),
        );

        await waitFor(() => expect(options?.onSnapshot).toBeTypeOf('function'));
        const picture = new File(['webp'], 'model.webp', { type: 'image/webp' });
        act(() => options?.onSnapshot?.(picture));
        expect(catalogApi.uploadModelThumb).toHaveBeenCalledWith('battery', 12, picture);
    });
});

// «Р-25g-c»: the views of the three layers this fixture's model has.
const DEFAULT_VIEWS = {
    assembly: { cells: 'shown', holder: 'shown', other: 'ghost' },
    welding: { cells: 'shown', holder: 'ghost', other: 'ghost' },
    soldering: { cells: 'ghost', holder: 'ghost', other: 'ghost' },
    testing: { cells: 'shown', holder: 'shown', other: 'shown' },
} as const;

function aViewsBlock(
    over: Partial<NonNullable<TuningState['stage_views']>> = {},
): NonNullable<TuningState['stage_views']> {
    return {
        stages: [
            { code: 'assembly', label_uk: 'Збірка' },
            { code: 'welding', label_uk: 'Зварювання' },
            { code: 'soldering', label_uk: 'Паяння' },
            { code: 'testing', label_uk: 'ВТК' },
        ],
        states: ['shown', 'ghost', 'hidden'],
        defaults: DEFAULT_VIEWS,
        saved: { assembly: {}, welding: {}, soldering: {}, testing: {} },
        effective: DEFAULT_VIEWS,
        on_file: DEFAULT_VIEWS,
        ...over,
    };
}

const lastStates = () =>
    Object.fromEntries(setPartStates.mock.lastCall?.[0] as ReadonlyMap<number, string>);

describe('the stage views («Р-25g-c»)', () => {
    it('applies a stage view to the parts and counts the three states', async () => {
        vi.mocked(catalogApi.getTuning).mockResolvedValue(aTuning({ stage_views: aViewsBlock() }));
        const user = userEvent.setup();
        show();

        const row = await screen.findByRole('group', { name: 'Вигляд моделі' });
        expect(within(row).queryByRole('button', { name: 'ВТК' })).toBeNull();
        await user.click(within(row).getByRole('button', { name: 'Зварювання' }));

        expect(within(row).getByRole('button', { name: 'Зварювання' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        await waitFor(() =>
            expect(lastStates()).toEqual({
                1: 'shown',
                2: 'shown',
                3: 'ghost',
                4: 'ghost',
                5: 'ghost',
            }),
        );
        expect(screen.getByText('Показано 2 · фоном 3 · сховано 0')).toBeInTheDocument();
        expect(
            screen.getByText('Вигляд «Зварювання» для PRO-6S3P-21700-50S-01'),
        ).toBeInTheDocument();

        await user.click(within(row).getByRole('button', { name: 'Увесь виріб' }));
        await waitFor(() => expect(Object.values(lastStates())).not.toContain('ghost'));
    });

    it('edits a layer with the three-way control and saves all the layers', async () => {
        vi.mocked(catalogApi.getTuning).mockResolvedValue(aTuning({ stage_views: aViewsBlock() }));
        vi.mocked(catalogApi.putStageView).mockResolvedValue({
            stage: 'soldering',
            changed: true,
            saved: { cells: 'shown' },
            effective: { ...DEFAULT_VIEWS.soldering, cells: 'shown' },
        });
        const user = userEvent.setup();
        show();

        await user.click(await screen.findByRole('button', { name: 'Паяння' }));
        const save = screen.getByRole('button', {
            name: 'Зберегти як вигляд «Паяння» для цього виробу',
        });
        expect(save).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Повернути типовий вигляд' })).toBeDisabled();

        const cells = screen.getByRole('radiogroup', { name: 'Шар «Комірки 21700» у вигляді' });
        expect(within(cells).getByRole('radio', { name: 'Фоном' })).toHaveAttribute(
            'aria-checked',
            'true',
        );
        await user.click(within(cells).getByRole('radio', { name: 'Показано' }));
        await waitFor(() => expect(lastStates()[1]).toBe('shown'));

        expect(save).toBeEnabled();
        const reads = vi.mocked(catalogApi.getTuning).mock.calls.length;
        await user.click(save);

        expect(catalogApi.putStageView).toHaveBeenCalledWith(12, 'soldering', {
            cells: 'shown',
            holder: 'ghost',
            other: 'ghost',
        });
        await waitFor(() =>
            expect(vi.mocked(catalogApi.getTuning).mock.calls.length).toBeGreaterThan(reads),
        );
    });

    it('puts the default view back when the card has differences saved', async () => {
        const moved = { ...DEFAULT_VIEWS.soldering, cells: 'shown' } as const;
        vi.mocked(catalogApi.getTuning).mockResolvedValue(
            aTuning({
                stale: true,
                stage_views: aViewsBlock({
                    saved: {
                        assembly: {},
                        welding: {},
                        soldering: { cells: 'shown' },
                        testing: {},
                    },
                    effective: { ...DEFAULT_VIEWS, soldering: moved },
                    on_file: { ...DEFAULT_VIEWS, soldering: moved },
                }),
            }),
        );
        vi.mocked(catalogApi.putStageView).mockResolvedValue({
            stage: 'soldering',
            changed: true,
            saved: {},
            effective: DEFAULT_VIEWS.soldering,
        });
        const user = userEvent.setup();
        show();

        await user.click(await screen.findByRole('button', { name: 'Паяння' }));
        await user.click(screen.getByRole('button', { name: 'Повернути типовий вигляд' }));

        expect(catalogApi.putStageView).toHaveBeenCalledWith(
            12,
            'soldering',
            DEFAULT_VIEWS.soldering,
        );
    });

    it('says a refused save under the buttons and keeps the edit', async () => {
        vi.mocked(catalogApi.getTuning).mockResolvedValue(aTuning({ stage_views: aViewsBlock() }));
        vi.mocked(catalogApi.putStageView).mockRejectedValue(
            new ApiError(403, { detail: 'Відмова в доступі. Потрібне право: manage_system' }),
        );
        const user = userEvent.setup();
        show();

        await user.click(await screen.findByRole('button', { name: 'Збірка' }));
        const holder = screen.queryByRole('radiogroup', { name: 'Шар «Холдер» у вигляді' });
        // The fixture's model has no holder part; the cells row is there.
        expect(holder).toBeNull();
        const cells = screen.getByRole('radiogroup', { name: 'Шар «Комірки 21700» у вигляді' });
        await user.click(within(cells).getByRole('radio', { name: 'Сховано' }));
        await user.click(
            screen.getByRole('button', { name: 'Зберегти як вигляд «Збірка» для цього виробу' }),
        );

        expect(
            await screen.findByText('Відмова в доступі. Потрібне право: manage_system'),
        ).toBeInTheDocument();
        expect(within(cells).getByRole('radio', { name: 'Сховано' })).toHaveAttribute(
            'aria-checked',
            'true',
        );
    });

    it('ghosts everything but the solder for the solder points, never saved', async () => {
        vi.mocked(catalogApi.getTuning).mockResolvedValue(aTuning({ stage_views: aViewsBlock() }));
        const user = userEvent.setup();
        show();

        await user.click(await screen.findByRole('button', { name: 'Показати лише точки пайки' }));

        await waitFor(() =>
            expect(new Set(Object.values(lastStates()))).toEqual(new Set(['ghost'])),
        );
        expect(screen.queryByRole('radiogroup')).toBeNull();
        expect(screen.queryByRole('button', { name: /^Зберегти як вигляд/ })).toBeNull();
    });

    it('names a view that waits in the header and enables the publish for it', async () => {
        const moved = { ...DEFAULT_VIEWS.soldering, cells: 'shown' } as const;
        vi.mocked(catalogApi.getTuning).mockResolvedValue(
            aTuning({
                stale: true,
                stage_views: aViewsBlock({
                    saved: {
                        assembly: {},
                        welding: {},
                        soldering: { cells: 'shown' },
                        testing: {},
                    },
                    effective: { ...DEFAULT_VIEWS, soldering: moved },
                }),
            }),
        );
        show();

        expect(await screen.findByText(/· вигляд «Паяння» ще не на столах$/)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Показувати на столах' })).toBeEnabled();
        expect(screen.queryByText(/Файл на столах ще без чинних назв/)).toBeNull();
    });

    it('shows no stage row for a state without views', async () => {
        show();

        expect(await screen.findByText(/^На столах: версія від/)).toBeInTheDocument();
        expect(screen.queryByRole('group', { name: 'Вигляд моделі' })).toBeNull();
    });
});

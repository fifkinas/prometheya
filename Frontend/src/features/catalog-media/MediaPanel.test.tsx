import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useEffect } from 'react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { PendingJob, PendingState } from '@/api/catalog.api';
import { ApiError } from '@/api/client';
import { UploadCancelledError, type UploadProgress } from '@/api/upload';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import { MediaPanel } from './MediaPanel';

vi.mock('@/api/catalog.api', async () => {
    const actual = await vi.importActual<typeof import('@/api/catalog.api')>('@/api/catalog.api');
    return {
        ...actual,
        catalogApi: {
            uploadPhoto: vi.fn(),
            uploadModel: vi.fn(),
            uploadModelThumb: vi.fn(),
            deleteMedia: vi.fn(),
            getPending: vi.fn(),
            uploadPending: vi.fn(),
            confirmPending: vi.fn(),
            deletePending: vi.fn(),
        },
    };
});

/**
 * jsdom has no WebGL, so the real viewer cannot run in a test at all.
 *
 * The stand-in exposes exactly what the panel is responsible for: the URL it
 * hands over, and whether it asked for a card picture. Everything the viewer
 * itself does is tested against `useModelScene` in `ModelViewer.test.tsx`.
 */
vi.mock('./ModelViewer', () => {
    function ViewerStub({ url, onSnapshot }: { url: string; onSnapshot?: (file: File) => void }) {
        useEffect(() => {
            onSnapshot?.(new File(['webp'], 'model.webp', { type: 'image/webp' }));
        }, [onSnapshot]);
        return <div data-testid="viewer">{url}</div>;
    }
    return { default: ViewerStub };
});

const { catalogApi } = await import('@/api/catalog.api');

const ACCEPTED = {
    status: 'ok',
    data: {
        kind: 'model3d',
        v: '06889409f0894d30',
        thumb_v: null,
        byte_size: 4612768,
        report: {
            triangles: 271088,
            mesh_nodes: 245,
            images: 34,
            max_texture: [512, 512] as [number, number],
            extensions: ['EXT_texture_webp'],
            materials_corrected: 5,
        },
        layers: [
            { code: 'cells', label_uk: 'Комірки 21700', node_count: 162 },
            { code: 'solder', label_uk: 'Точки пайки', node_count: 7 },
        ],
    },
};

const NO_MEDIA = { photo: null, model3d: null, model3d_thumb: null };

/** What the PUT answers once the card picture is stored. */
const THUMB_STORED = {
    status: 'ok',
    data: { kind: 'model3d', v: 'bbb', thumb_v: 'ccc', byte_size: 4612768, report: {} },
};

/** Nothing queued, the worker alive, no model on the floor yet. */
const NOTHING_WAITS: PendingState = { job: null, worker_alive: true, live: null };

function show(props: Partial<React.ComponentProps<typeof MediaPanel>> = {}) {
    const onChanged = vi.fn();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <MediaPanel
                        ownerKind="battery"
                        ownerId={12}
                        label="PRO-6S3P-21700-50S-01"
                        media={NO_MEDIA}
                        canManage
                        onChanged={onChanged}
                        {...props}
                    />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
    return { onChanged };
}

/** A queued job as the route answers it; each test overrides what it is about. */
function aJob(overrides: Partial<PendingJob>): PendingJob {
    return {
        id: 41,
        status: 'queued',
        original_name: 'export.glb',
        size_in: 145_808_700,
        created_at: '2026-10-03T09:00:00Z',
        started_at: null,
        finished_at: null,
        attempts: 0,
        report: null,
        uploaded_by_name: 'Програміст Д.',
        size_out: null,
        sha256: null,
        v: null,
        layers: null,
        ...overrides,
    };
}

function waiting(job: PendingJob, rest: Partial<PendingState> = {}): PendingState {
    return { ...NOTHING_WAITS, job, ...rest };
}

/** A file the panel must route by size — the size is all the panel reads. */
function aBigModel(bytes = 7 * 1024 * 1024): File {
    const file = new File(['glTF'], 'export.glb', { type: 'model/gltf-binary' });
    Object.defineProperty(file, 'size', { value: bytes });
    return file;
}

/** A .glb the picker will hand over. Its bytes are never read by the panel. */
const aModel = () => new File(['glTF'], 'pack.glb', { type: 'model/gltf-binary' });

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(catalogApi.getPending).mockResolvedValue(NOTHING_WAITS);
});

describe('MediaPanel', () => {
    it('offers both slots to somebody who may change the card', () => {
        show();
        expect(screen.getByRole('button', { name: 'Завантажити фото' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Завантажити модель' })).toBeInTheDocument();
    });

    it('shows no buttons at all to somebody who may only look', () => {
        // Reading is open to everyone signed in; writing is not. A disabled
        // button would promise a right this person does not have.
        show({ canManage: false });
        expect(screen.queryByRole('button', { name: /Завантажити/ })).toBeNull();
        expect(screen.queryByRole('button', { name: /Видалити/ })).toBeNull();
    });

    it('renders the measurements the validator reported', async () => {
        vi.mocked(catalogApi.uploadModel).mockResolvedValueOnce(ACCEPTED);
        const { onChanged } = show();

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aModel());

        await waitFor(() => expect(screen.getByText('Трикутників')).toBeInTheDocument());
        // Grouped the Ukrainian way, and every number comes off the answer.
        expect(screen.getByText('271 088')).toBeInTheDocument();
        expect(screen.getByText('245')).toBeInTheDocument();
        expect(screen.getByText('512×512')).toBeInTheDocument();
        expect(onChanged).toHaveBeenCalled();
    });

    it('lists the layers with the counts the classifier resolved', async () => {
        vi.mocked(catalogApi.uploadModel).mockResolvedValueOnce(ACCEPTED);
        show();

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aModel());

        await waitFor(() => expect(screen.getByText('Комірки 21700')).toBeInTheDocument());
        expect(screen.getByText('162')).toBeInTheDocument();
        expect(screen.getByText('Точки пайки')).toBeInTheDocument();
    });

    it('keeps the warning of a model accepted with parts in «Інше» under the report', async () => {
        const warning =
            'Модель прийнято; 2 деталей без групи показано в шарі «Інше»: Bracket 7, Spacer M3';
        vi.mocked(catalogApi.uploadModel).mockResolvedValueOnce({
            ...ACCEPTED,
            data: {
                ...ACCEPTED.data,
                layers: [
                    ...ACCEPTED.data.layers,
                    {
                        code: 'other',
                        label_uk: 'Інше',
                        node_count: 2,
                        unknown_parts: ['Bracket 7', 'Spacer M3'],
                    },
                ],
                warning,
            },
        });
        show();

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aModel());

        expect(await screen.findByText(warning)).toBeInTheDocument();
        expect(screen.getByText('Інше')).toBeInTheDocument();
    });

    it('shows the server refusal verbatim, because it says how to repair it', async () => {
        // The validator's whole design is that a refusal names the measurement
        // and the command. Replacing it with «Помилка завантаження» would throw
        // away the only half the director can act on.
        const sentence =
            'Модель потребує розширення, яке браузер не завантажить: KHR_draco_mesh_compression.';
        vi.mocked(catalogApi.uploadModel).mockRejectedValueOnce(
            new ApiError(422, { detail: sentence }),
        );
        const { onChanged } = show();

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aModel());

        await waitFor(() => expect(screen.getByText(sentence)).toBeInTheDocument());
        expect(onChanged).not.toHaveBeenCalled();
    });

    it('asks before deleting, because nothing here can put the file back', async () => {
        show({ media: { photo: 'aaa', model3d: null, model3d_thumb: null } });

        await userEvent.click(screen.getByRole('button', { name: 'Видалити фото' }));

        expect(await screen.findByText('Видалити фото?')).toBeInTheDocument();
        expect(catalogApi.deleteMedia).not.toHaveBeenCalled();
    });

    it('deletes once the question is answered', async () => {
        vi.mocked(catalogApi.deleteMedia).mockResolvedValueOnce({});
        const { onChanged } = show({ media: { photo: 'aaa', model3d: null, model3d_thumb: null } });

        await userEvent.click(screen.getByRole('button', { name: 'Видалити фото' }));
        await screen.findByText('Видалити фото?');
        await userEvent.click(screen.getByRole('button', { name: 'Видалити' }));

        await waitFor(() =>
            expect(catalogApi.deleteMedia).toHaveBeenCalledWith('battery', 12, 'photo'),
        );
        expect(onChanged).toHaveBeenCalled();
    });

    it('opens the model only when asked, because three.js is 160 KB', async () => {
        // A director editing a label line must not download a 3D engine to do
        // it, so the viewer is mounted by the button and not by the card.
        show({ media: { photo: null, model3d: 'bbb', model3d_thumb: 'ccc' } });
        expect(screen.queryByTestId('viewer')).toBeNull();

        await userEvent.click(screen.getByRole('button', { name: 'Переглянути в 3D' }));

        expect(await screen.findByTestId('viewer')).toHaveTextContent(
            '/api/v1/catalog/battery/12/model3d?v=bbb',
        );
    });

    it('sends the card picture the first time somebody looks at a model', async () => {
        vi.mocked(catalogApi.uploadModelThumb).mockResolvedValueOnce(THUMB_STORED);
        const { onChanged } = show({
            media: { photo: null, model3d: 'bbb', model3d_thumb: null },
        });

        await userEvent.click(screen.getByRole('button', { name: 'Переглянути в 3D' }));

        await waitFor(() =>
            expect(catalogApi.uploadModelThumb).toHaveBeenCalledWith(
                'battery',
                12,
                expect.any(File),
            ),
        );
        expect(onChanged).toHaveBeenCalled();
    });

    it('does not re-upload a picture the card already has', async () => {
        show({ media: { photo: null, model3d: 'bbb', model3d_thumb: 'ccc' } });

        await userEvent.click(screen.getByRole('button', { name: 'Переглянути в 3D' }));
        await screen.findByTestId('viewer');

        expect(catalogApi.uploadModelThumb).not.toHaveBeenCalled();
    });
});

describe('MediaPanel — the server queue («Р-25»)', () => {
    it('never reads the queue for somebody who may only look', () => {
        // The routes answer 403 to them; a request that can only fail is not made.
        show({ canManage: false });
        expect(catalogApi.getPending).not.toHaveBeenCalled();
    });

    it('says the floor has no model yet when nothing waits', async () => {
        show();
        expect(await screen.findByText('На столах: моделі ще немає')).toBeInTheDocument();
    });

    it('names the live model, who uploaded it and who confirmed it', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue({
            ...NOTHING_WAITS,
            live: {
                sha256: 'a'.repeat(64),
                byte_size: 4_605_292,
                uploaded_by_name: 'Програміст Д.',
                updated_at: '2026-10-03T09:00:00Z',
                confirmed_at: '2026-10-03T09:30:00Z',
                confirmed_by_name: 'Директор О.',
            },
        });
        show();

        expect(
            await screen.findByText(
                'На столах зараз: 4,4 МБ від 03.10.2026, завантажив Програміст Д., підтвердив Директор О. о 12:30',
            ),
        ).toBeInTheDocument();
    });

    it('gives a failed read its own line and a way to read again', async () => {
        vi.mocked(catalogApi.getPending).mockRejectedValue(new Error('Немає мережі'));
        show();

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Стан черги не прочитано: Немає мережі',
        );
        expect(screen.getByRole('button', { name: 'Прочитати ще раз' })).toBeInTheDocument();
    });

    it('says the worker is not answering while a job waits for it', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(
            waiting(aJob({ status: 'queued' }), { worker_alive: false }),
        );
        show();

        expect(await screen.findByText(/У черзі з .+: export\.glb, 139,1 МБ/)).toBeInTheDocument();
        expect(screen.getByRole('alert')).toHaveTextContent(
            "Обробник моделей не на зв'язку - завдання чекає; скажіть програмісту",
        );
    });

    it('asks before cancelling a queued job, because the file must be sent again', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(waiting(aJob({ status: 'queued' })));
        vi.mocked(catalogApi.deletePending).mockResolvedValue({});
        show();

        await userEvent.click(await screen.findByRole('button', { name: 'Скасувати стиснення' }));
        expect(await screen.findByText('Скасувати стиснення?')).toBeInTheDocument();
        expect(catalogApi.deletePending).not.toHaveBeenCalled();

        await userEvent.click(screen.getByRole('button', { name: 'Видалити' }));
        await waitFor(() => expect(catalogApi.deletePending).toHaveBeenCalledWith('battery', 12));
    });

    it('names the pass the worker is on', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(
            waiting(
                aJob({
                    status: 'processing',
                    started_at: new Date(Date.now() - 5 * 60_000 - 1_000).toISOString(),
                    attempts: 1,
                    report: { progress: { step: 3, of: 7, name: 'prune', label: 'зайве' } },
                }),
            ),
        );
        show();

        expect(
            await screen.findByText('Стискається: крок 3 з 7 - зайве, 5 хв'),
        ).toBeInTheDocument();
    });

    const READY = aJob({
        status: 'ready',
        started_at: '2026-10-03T09:01:00Z',
        finished_at: '2026-10-03T09:04:00Z',
        attempts: 1,
        report: { mesh_nodes: 245, triangles: 271_088 },
        size_out: 4_605_292,
        sha256: 'b'.repeat(64),
        v: 'bbbbbbbbbbbbbbbb',
    });

    it('says which parts of a ready job landed in «Інше» before it is confirmed', async () => {
        const warning = 'Модель прийнято; 1 деталей без групи показано в шарі «Інше»: Bracket 7';
        vi.mocked(catalogApi.getPending).mockResolvedValue(waiting({ ...READY, warning }));
        show();

        expect(await screen.findByText(warning)).toBeInTheDocument();
    });

    it('reports only what the worker measured on a ready job', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(waiting(READY));
        show();

        expect(
            await screen.findByText('Готово: 139,1 → 4,4 МБ, 245 деталей, 271 088 трикутників'),
        ).toBeInTheDocument();
        expect(
            screen.getByText(
                'export.glb · завантажив Програміст Д.. На столах її не видно, доки ви не підтвердите.',
            ),
        ).toBeInTheDocument();
    });

    it('previews the pending file and never turns it into the card picture', async () => {
        // A snapshot of the pending model would become the LIVE model's
        // picture — the floor would see a model nobody confirmed.
        vi.mocked(catalogApi.getPending).mockResolvedValue(waiting(READY));
        show();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Переглянути оброблену модель' }),
        );

        expect(await screen.findByTestId('viewer')).toHaveTextContent(
            '/api/v1/catalog/battery/12/model3d/pending/file?v=bbbbbbbbbbbbbbbb',
        );
        expect(catalogApi.uploadModelThumb).not.toHaveBeenCalled();
    });

    it('puts the model on the card on «Підтвердити» and refreshes the card', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(waiting(READY));
        vi.mocked(catalogApi.confirmPending).mockResolvedValue(ACCEPTED);
        const { onChanged } = show();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Підтвердити - показувати на столах' }),
        );

        await waitFor(() => expect(catalogApi.confirmPending).toHaveBeenCalledWith('battery', 12));
        await waitFor(() => expect(onChanged).toHaveBeenCalled());
    });

    it('asks before throwing away a compressed model', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(waiting(READY));
        show();

        await userEvent.click(await screen.findByRole('button', { name: 'Видалити' }));

        expect(await screen.findByText('Видалити оброблену модель?')).toBeInTheDocument();
        expect(screen.getByText('Повторне завантаження займе кілька хвилин.')).toBeInTheDocument();
        expect(catalogApi.deletePending).not.toHaveBeenCalled();
    });

    it('shows the refusal of a failed job and removes it without a question', async () => {
        // Nothing of value is lost by deleting a failure, so nothing is asked.
        const refusal =
            "Серверу не вистачило пам'яті (3 ГБ) на кроці «текстури 512» - експортуйте без зайвих текстур або стисніть на своєму ПК (scripts/model-pipeline)";
        vi.mocked(catalogApi.getPending).mockResolvedValue(
            waiting(
                aJob({
                    status: 'failed',
                    finished_at: '2026-10-03T09:04:00Z',
                    report: { refusal },
                }),
            ),
        );
        vi.mocked(catalogApi.deletePending).mockResolvedValue({});
        show();

        expect(await screen.findByRole('alert')).toHaveTextContent(`Не вдалося: ${refusal}`);
        await userEvent.click(screen.getByRole('button', { name: 'Видалити' }));

        await waitFor(() => expect(catalogApi.deletePending).toHaveBeenCalledWith('battery', 12));
        expect(screen.queryByText('Видалити оброблену модель?')).toBeNull();
    });

    it('keeps a file of 6 MB or less on the old door', async () => {
        vi.mocked(catalogApi.uploadModel).mockResolvedValueOnce(ACCEPTED);
        show();

        await userEvent.upload(
            screen.getByLabelText('3D-модель картки каталогу'),
            aBigModel(6 * 1024 * 1024),
        );

        await waitFor(() => expect(catalogApi.uploadModel).toHaveBeenCalled());
        expect(catalogApi.uploadPending).not.toHaveBeenCalled();
    });

    it('re-sends a small file the server finds too heavy through the queue', async () => {
        vi.mocked(catalogApi.uploadModel).mockRejectedValueOnce(
            new ApiError(422, {
                detail: 'Забагато трикутників для миттєвого збереження: 851 183, дозволено 500 000.',
                code: 'model_needs_simplify',
            }),
        );
        vi.mocked(catalogApi.uploadPending).mockResolvedValue(waiting(aJob({})));
        show();

        const file = aModel();
        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), file);

        await waitFor(() =>
            expect(catalogApi.uploadPending).toHaveBeenCalledWith(
                'battery',
                12,
                file,
                expect.objectContaining({ signal: expect.any(AbortSignal) }),
            ),
        );
        // The refusal was a routing answer, not something the person must act on.
        expect(screen.queryByText(/Забагато трикутників/)).toBeNull();
    });

    it('says the server will simplify a heavy upload while it waits', async () => {
        const notice =
            'Модель важка: 851 183 трикутників - сервер спростить її до 500 000; картка оновиться за кілька хвилин';
        vi.mocked(catalogApi.getPending).mockResolvedValue(waiting(aJob({ notice })));
        show();

        expect(await screen.findByText(notice)).toBeInTheDocument();
    });

    it('sends a bigger file to the queue with a bar, then shows the queued job', async () => {
        let report: ((progress: UploadProgress) => void) | undefined;
        let finish: ((state: PendingState) => void) | undefined;
        vi.mocked(catalogApi.uploadPending).mockImplementation(
            (_kind, _id, _file, options) =>
                new Promise<PendingState>((resolve) => {
                    report = options?.onProgress;
                    finish = resolve;
                }),
        );
        show();
        await screen.findByText('На столах: моделі ще немає');

        const file = aBigModel();
        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), file);

        expect(catalogApi.uploadModel).not.toHaveBeenCalled();
        expect(catalogApi.uploadPending).toHaveBeenCalledWith(
            'battery',
            12,
            file,
            expect.objectContaining({ signal: expect.any(AbortSignal) }),
        );
        expect(
            screen.getByText(
                'export.glb: 7,0 МБ - модель стиснеться на сервері (кілька хвилин), потім ви її підтвердите',
            ),
        ).toBeInTheDocument();

        report?.({ sent: 1024 * 1024, total: 7 * 1024 * 1024 });
        expect(await screen.findByText('Надсилання: 1,0 з 7,0 МБ')).toBeInTheDocument();
        expect(screen.getByRole('progressbar', { name: 'Надсилання моделі' })).toHaveAttribute(
            'aria-valuenow',
            '14',
        );

        vi.mocked(catalogApi.getPending).mockResolvedValue(waiting(aJob({ status: 'queued' })));
        finish?.(waiting(aJob({ status: 'queued' })));

        expect(await screen.findByText(/У черзі з .+: export\.glb/)).toBeInTheDocument();
        expect(screen.queryByRole('progressbar')).toBeNull();
    });

    it('stops the transfer on «Скасувати надсилання» and says nothing about it', async () => {
        vi.mocked(catalogApi.uploadPending).mockImplementation(
            (_kind, _id, _file, options) =>
                new Promise<PendingState>((_resolve, reject) => {
                    options?.signal?.addEventListener('abort', () =>
                        reject(new UploadCancelledError()),
                    );
                }),
        );
        show();
        await screen.findByText('На столах: моделі ще немає');

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aBigModel());
        await userEvent.click(screen.getByRole('button', { name: 'Скасувати надсилання' }));

        await waitFor(() => expect(screen.queryByRole('progressbar')).toBeNull());
        expect(screen.queryByText('Надсилання скасовано')).toBeNull();
    });

    it('toasts the server sentence when the queue refuses the file', async () => {
        const sentence =
            'Файл не є .glb (двійковим glTF 2.0). Експортуйте як .glb - не .gltf з папкою і не .obj';
        vi.mocked(catalogApi.uploadPending).mockRejectedValue(
            new ApiError(422, { detail: sentence }),
        );
        show();
        await screen.findByText('На столах: моделі ще немає');

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aBigModel());

        expect(await screen.findByText(sentence)).toBeInTheDocument();
    });
});

describe('MediaPanel — «Налаштування моделі» («Р-25g-b»)', () => {
    const PROCESSED = aJob({
        status: 'ready',
        finished_at: '2026-10-03T09:04:00Z',
        size_out: 4_605_292,
        sha256: 'b'.repeat(64),
        v: 'bbbbbbbbbbbbbbbb',
    });
    const WITH_MODEL = { photo: null, model3d: 'aaa', model3d_thumb: 'ccc' };

    it('opens the screen after a small battery model is accepted, not the viewer here', async () => {
        vi.mocked(catalogApi.uploadModel).mockResolvedValueOnce(ACCEPTED);
        const onOpenTuning = vi.fn();
        const { onChanged } = show({ onOpenTuning });

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aModel());

        await waitFor(() => expect(onOpenTuning).toHaveBeenCalledTimes(1));
        expect(onChanged).toHaveBeenCalled();
        expect(screen.queryByTestId('viewer')).toBeNull();
    });

    it('opens the screen once the queue has accepted a big battery model', async () => {
        vi.mocked(catalogApi.uploadPending).mockResolvedValue(waiting(aJob({})));
        const onOpenTuning = vi.fn();
        show({ onOpenTuning });

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aBigModel());

        await waitFor(() => expect(onOpenTuning).toHaveBeenCalledTimes(1));
    });

    it('never opens it for a cell, which has no such screen', async () => {
        vi.mocked(catalogApi.uploadModel).mockResolvedValueOnce(ACCEPTED);
        const onOpenTuning = vi.fn();
        show({ ownerKind: 'cell', onOpenTuning });

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aModel());

        await waitFor(() => expect(screen.getByText('Трикутників')).toBeInTheDocument());
        expect(onOpenTuning).not.toHaveBeenCalled();
    });

    it('offers «Налаштувати модель» beside «Переглянути в 3D» for a stored battery model', async () => {
        const onOpenTuning = vi.fn();
        show({ media: WITH_MODEL, onOpenTuning });

        await userEvent.click(screen.getByRole('button', { name: 'Налаштувати модель' }));

        expect(onOpenTuning).toHaveBeenCalledTimes(1);
        expect(screen.getByRole('button', { name: 'Переглянути в 3D' })).toBeInTheDocument();
    });

    it('offers no «Налаштувати модель» to somebody who may only look', () => {
        show({ media: WITH_MODEL, canManage: false, onOpenTuning: vi.fn() });

        expect(screen.queryByRole('button', { name: 'Налаштувати модель' })).toBeNull();
    });

    it('points a ready battery job at the screen instead of previewing and confirming here', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(waiting(PROCESSED));
        const onOpenTuning = vi.fn();
        show({ onOpenTuning });

        expect(
            await screen.findByText(
                'Модель оброблено. Перевірте деталі й підтвердьте на екрані налаштування',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Підтвердити/ })).toBeNull();
        expect(screen.queryByRole('button', { name: 'Переглянути оброблену модель' })).toBeNull();
        expect(screen.getByRole('button', { name: 'Видалити' })).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Відкрити налаштування моделі' }));
        expect(onOpenTuning).toHaveBeenCalledTimes(1);
    });

    // «b2-fix-1»: the screen replaces the battery card, so it stays shut while
    // the card holds unsaved fields.
    const UNSAVED = 'Спершу збережіть зміни картки - інакше вони загубляться';

    it('disables «Налаштувати модель» with the reason while the card is unsaved', () => {
        const onOpenTuning = vi.fn();
        show({ media: WITH_MODEL, onOpenTuning, tuningBlockedReason: UNSAVED });

        expect(screen.getByRole('button', { name: 'Налаштувати модель' })).toBeDisabled();
        expect(screen.getByText(UNSAVED)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Переглянути в 3D' })).toBeEnabled();
    });

    it('disables «Відкрити налаштування моделі» on a ready job while the card is unsaved', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(waiting(PROCESSED));
        show({ onOpenTuning: vi.fn(), tuningBlockedReason: UNSAVED });

        expect(
            await screen.findByRole('button', { name: 'Відкрити налаштування моделі' }),
        ).toBeDisabled();
        expect(screen.getByText(UNSAVED)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Видалити' })).toBeEnabled();
    });

    it('does not open the screen by itself after an upload while the card is unsaved', async () => {
        vi.mocked(catalogApi.uploadModel).mockResolvedValueOnce(ACCEPTED);
        const onOpenTuning = vi.fn();
        const { onChanged } = show({ onOpenTuning, tuningBlockedReason: UNSAVED });

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aModel());

        await waitFor(() => expect(onChanged).toHaveBeenCalled());
        expect(onOpenTuning).not.toHaveBeenCalled();
    });

    it('does not open the screen by itself after the queue accepts while the card is unsaved', async () => {
        vi.mocked(catalogApi.uploadPending).mockResolvedValue(waiting(aJob({})));
        vi.mocked(catalogApi.getPending).mockResolvedValue(waiting(aJob({})));
        const onOpenTuning = vi.fn();
        show({ onOpenTuning, tuningBlockedReason: UNSAVED });

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aBigModel());

        expect(await screen.findByText(/У черзі з .+: export\.glb/)).toBeInTheDocument();
        expect(onOpenTuning).not.toHaveBeenCalled();
    });

    it('keeps the old ready block for a cell: preview and «Підтвердити» stay', async () => {
        vi.mocked(catalogApi.getPending).mockResolvedValue(waiting(PROCESSED));
        show({ ownerKind: 'cell', onOpenTuning: vi.fn() });

        expect(
            await screen.findByRole('button', { name: 'Підтвердити - показувати на столах' }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Відкрити налаштування моделі' })).toBeNull();
    });
});

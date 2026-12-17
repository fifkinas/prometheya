import { lazy, Suspense, useEffect, useReducer, useState, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';

import {
    catalogApi,
    catalogPendingUrl,
    megabytes,
    type CatalogOwnerKind,
    type PendingJob,
    type PendingLive,
} from '../../api/catalog.api';
import { ApiError } from '../../api/client';
import { catalogKeys } from '../../api/queryKeys';
import { Button, useConfirm, useToast } from '../../components/ui';
import { kyivClock, kyivDate } from '../control-panel/sections/production/kyivClock';

import { errorMessage, minutesWords, sinceWords, type ModelQueue } from './useModelQueue';

const ModelViewer = lazy(() => import('./ModelViewer'));

const grouped = (value: number): string => value.toLocaleString('uk-UA');

/** «Надсилання: 45,2 з 145,8 МБ» with a bar — the one thing a 500 MB upload owes the person. */
function UploadBar({
    uploading,
    onCancel,
}: {
    uploading: NonNullable<ModelQueue['uploading']>;
    onCancel: () => void;
}) {
    const { sent, total, name } = uploading;
    const percent = total > 0 ? Math.min(100, Math.round((sent / total) * 100)) : 0;
    const words = `Надсилання: ${megabytes(sent)} з ${megabytes(total)} МБ`;
    return (
        <div className="flex flex-col gap-2 rounded-lg border border-line p-3">
            <p className="text-sm text-ink">
                {name}: {megabytes(total)} МБ - модель стиснеться на сервері (кілька хвилин), потім
                ви її підтвердите
            </p>
            <span className="text-sm text-ink-muted tnum">{words}</span>
            <span
                role="progressbar"
                aria-label="Надсилання моделі"
                aria-valuenow={percent}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuetext={words}
                className="block h-2 w-full overflow-hidden rounded-full bg-surface-hover"
            >
                <span
                    className="meter-fill block h-full w-full bg-success"
                    style={{
                        transform: `scaleX(${String(Math.min(100, Math.max(0, percent)) / 100)})`,
                    }}
                />
            </span>
            <div>
                <Button variant="ghost" size="sm" onClick={onCancel}>
                    Скасувати надсилання
                </Button>
            </div>
        </div>
    );
}

/** «На столах зараз: …» — what the floor is shown while a new model waits. */
function LiveLine({ live }: { live: PendingLive | null }) {
    if (!live) return <p className="text-sm text-ink-muted">На столах: моделі ще немає</p>;
    const confirmed =
        live.confirmed_at && live.confirmed_by_name
            ? `, підтвердив ${live.confirmed_by_name} о ${kyivClock(live.confirmed_at)}`
            : '';
    return (
        <p className="text-sm text-ink-muted">
            На столах зараз: {megabytes(live.byte_size)} МБ від {kyivDate(live.updated_at)},
            завантажив {live.uploaded_by_name}
            {confirmed}
        </p>
    );
}

/** «Готово: 139,1 → 4,4 МБ, 245 деталей, 271 088 трикутників» — only what was measured. */
function readyWords(job: PendingJob): string {
    const parts = [
        job.size_out != null
            ? `${megabytes(job.size_in)} → ${megabytes(job.size_out)} МБ`
            : `${megabytes(job.size_in)} МБ`,
    ];
    if (job.report?.mesh_nodes != null) parts.push(`${grouped(job.report.mesh_nodes)} деталей`);
    if (job.report?.triangles != null) parts.push(`${grouped(job.report.triangles)} трикутників`);
    return `Готово: ${parts.join(', ')}`;
}

export interface ModelQueueBlockProps {
    ownerKind: CatalogOwnerKind;
    ownerId: number;
    queue: ModelQueue;
    /** Refetch the card row so the confirmed model's `?v=` reaches every screen. */
    onChanged: () => void;
    /**
     * A battery's ready job is tuned and confirmed on «Налаштування моделі»
     * («Р-25g-b»): with this, the preview and «Підтвердити» give way to one
     * sentence and the button that opens the screen. Cells and materials
     * pass nothing and keep the block as it was.
     */
    onOpenTuning?: (() => void) | undefined;
    /** Why the screen may not open now («b2-fix-1»), or null; see `MediaPanel`. */
    tuningBlockedReason?: string | null | undefined;
}

/**
 * The upload bar, the queued job in its state, and what the floor sees now.
 *
 * Mounted only for somebody who may write. A pending model is never shown to
 * the floor: its preview reads its own route, and the viewer is given no
 * `onSnapshot`, so a picture of the pending model can never become the live
 * model's card picture.
 */
export function ModelQueueBlock({
    ownerKind,
    ownerId,
    queue,
    onChanged,
    onOpenTuning,
    tuningBlockedReason = null,
}: ModelQueueBlockProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const key = catalogKeys.pending(ownerKind, ownerId);
    // Keyed by the job, so a replaced or deleted job never inherits an open preview.
    const [previewId, setPreviewId] = useState<number | null>(null);
    const [acting, setActing] = useState<'confirm' | 'delete' | null>(null);
    const job = queue.state.data?.job ?? null;
    const status = job?.status;

    // The minutes beside «Стискається» move on their own between two polls
    // that bring the same step.
    const [, tick] = useReducer((n: number) => n + 1, 0);
    useEffect(() => {
        if (status !== 'processing') return;
        const timer = setInterval(tick, 30_000);
        return () => clearInterval(timer);
    }, [status]);

    const previewing = job !== null && status === 'ready' && previewId === job.id;

    const settle = () => queryClient.invalidateQueries({ queryKey: key });

    const remove = async (question: { title: string; message: string } | null) => {
        if (question) {
            const agreed = await confirm({ ...question, confirmLabel: 'Видалити', danger: true });
            if (!agreed) return;
        }
        setActing('delete');
        try {
            await catalogApi.deletePending(ownerKind, ownerId);
            await settle();
        } catch (error) {
            toast.error(errorMessage(error, 'Не вдалося видалити завдання'), 6000);
        } finally {
            setActing(null);
        }
    };

    const cancelJob = () =>
        remove({
            title: 'Скасувати стиснення?',
            message: 'Файл доведеться надіслати знову.',
        });

    const accept = async () => {
        setActing('confirm');
        try {
            await catalogApi.confirmPending(ownerKind, ownerId);
            setPreviewId(null);
            await settle();
            onChanged();
        } catch (error) {
            const message =
                error instanceof ApiError ? error.message : 'Не вдалося підтвердити модель';
            toast.error(message, 6000);
        } finally {
            setActing(null);
        }
    };

    let body: ReactNode = null;
    if (queue.state.isPending) {
        body = <p className="text-sm text-ink-muted">Читаємо чергу моделей…</p>;
    } else if (queue.state.isError) {
        body = (
            <div className="flex flex-wrap items-center gap-2">
                <p role="alert" className="text-sm text-danger">
                    Стан черги не прочитано:{' '}
                    {errorMessage(queue.state.error, "немає зв'язку з сервером")}
                </p>
                <Button variant="ghost" size="sm" onClick={() => void queue.state.refetch()}>
                    Прочитати ще раз
                </Button>
            </div>
        );
    } else if (job) {
        body = (
            <JobLines
                job={job}
                workerAlive={queue.state.data?.worker_alive ?? true}
                acting={acting}
                previewing={previewing}
                onPreview={() => setPreviewId(previewing ? null : job.id)}
                onCancel={() => void cancelJob()}
                onConfirm={() => void accept()}
                onDeleteReady={() =>
                    void remove({
                        title: 'Видалити оброблену модель?',
                        message: 'Повторне завантаження займе кілька хвилин.',
                    })
                }
                onDeleteFailed={() => void remove(null)}
                onOpenTuning={onOpenTuning}
                tuningBlockedReason={tuningBlockedReason}
            />
        );
    }

    return (
        <div className="flex flex-col gap-3">
            {queue.uploading && <UploadBar uploading={queue.uploading} onCancel={queue.cancel} />}
            {body}
            {previewing && job?.v && (
                <Suspense
                    fallback={
                        <div className="h-72 w-full animate-pulse rounded-lg bg-surface-hover" />
                    }
                >
                    <ModelViewer url={catalogPendingUrl(ownerKind, ownerId, job.v)} />
                </Suspense>
            )}
            {queue.state.isSuccess && <LiveLine live={queue.state.data.live} />}
        </div>
    );
}

interface JobLinesProps {
    job: PendingJob;
    workerAlive: boolean;
    acting: 'confirm' | 'delete' | null;
    previewing: boolean;
    onPreview: () => void;
    onCancel: () => void;
    onConfirm: () => void;
    onDeleteReady: () => void;
    onDeleteFailed: () => void;
    onOpenTuning?: (() => void) | undefined;
    tuningBlockedReason: string | null;
}

function JobLines({
    job,
    workerAlive,
    acting,
    previewing,
    onPreview,
    onCancel,
    onConfirm,
    onDeleteReady,
    onDeleteFailed,
    onOpenTuning,
    tuningBlockedReason,
}: JobLinesProps) {
    const busy = acting !== null;

    if (job.status === 'queued') {
        return (
            <div className="flex flex-col gap-2">
                <p className="text-sm text-ink">
                    У черзі з {sinceWords(job.created_at)}: {job.original_name},{' '}
                    {megabytes(job.size_in)} МБ
                </p>
                {job.notice && <p className="text-sm text-ink-muted">{job.notice}</p>}
                {!workerAlive && (
                    <p role="alert" className="text-sm text-warning">
                        Обробник моделей не на зв'язку - завдання чекає; скажіть програмісту
                    </p>
                )}
                <div>
                    <Button variant="ghost" size="sm" disabled={busy} onClick={onCancel}>
                        Скасувати стиснення
                    </Button>
                </div>
            </div>
        );
    }

    if (job.status === 'processing') {
        const progress = job.report?.progress;
        const minutes = minutesWords(job.started_at);
        const line = progress
            ? `Стискається: крок ${progress.step} з ${progress.of} - ${progress.label}, ${minutes}`
            : `Стискається, ${minutes}`;
        return (
            <div className="flex flex-col gap-2">
                <p className="text-sm text-ink">
                    {line}
                    <span className="text-ink-muted"> · {job.original_name}</span>
                </p>
                {job.notice && <p className="text-sm text-ink-muted">{job.notice}</p>}
                <div>
                    <Button variant="ghost" size="sm" disabled={busy} onClick={onCancel}>
                        Скасувати стиснення
                    </Button>
                </div>
            </div>
        );
    }

    if (job.status === 'ready' && onOpenTuning) {
        return (
            <div className="flex flex-col gap-2">
                <p className="text-sm text-ink">
                    Модель оброблено. Перевірте деталі й підтвердьте на екрані налаштування
                </p>
                <p className="text-sm text-ink-muted">
                    {job.original_name} · завантажив {job.uploaded_by_name}
                </p>
                <div className="flex flex-wrap gap-2">
                    <Button
                        size="sm"
                        disabled={busy || tuningBlockedReason !== null}
                        onClick={onOpenTuning}
                    >
                        Відкрити налаштування моделі
                    </Button>
                    <Button variant="ghost" size="sm" disabled={busy} onClick={onDeleteReady}>
                        Видалити
                    </Button>
                </div>
                {tuningBlockedReason !== null && (
                    <p className="text-xs text-ink-muted">{tuningBlockedReason}</p>
                )}
            </div>
        );
    }

    if (job.status === 'ready') {
        return (
            <div className="flex flex-col gap-2">
                <p className="text-sm text-ink tnum">{readyWords(job)}</p>
                {job.warning && <p className="text-sm text-warning">{job.warning}</p>}
                <p className="text-sm text-ink-muted">
                    {job.original_name} · завантажив {job.uploaded_by_name}. На столах її не видно,
                    доки ви не підтвердите.
                </p>
                <div className="flex flex-wrap gap-2">
                    <Button variant="secondary" size="sm" onClick={onPreview}>
                        {previewing ? 'Згорнути перегляд' : 'Переглянути оброблену модель'}
                    </Button>
                    <Button
                        size="sm"
                        disabled={busy}
                        isLoading={acting === 'confirm'}
                        onClick={onConfirm}
                    >
                        Підтвердити - показувати на столах
                    </Button>
                    <Button variant="ghost" size="sm" disabled={busy} onClick={onDeleteReady}>
                        Видалити
                    </Button>
                </div>
            </div>
        );
    }

    return (
        <div className="flex flex-col gap-2">
            <p role="alert" className="text-sm text-danger">
                Не вдалося: {job.report?.refusal ?? 'обробник не записав причину'}
            </p>
            <p className="text-sm text-ink-muted">
                {job.original_name}, {megabytes(job.size_in)} МБ. Виправте експорт і завантажте файл
                знову.
            </p>
            <div>
                <Button variant="ghost" size="sm" disabled={busy} onClick={onDeleteFailed}>
                    Видалити
                </Button>
            </div>
        </div>
    );
}

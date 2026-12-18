import {
    lazy,
    Suspense,
    useCallback,
    useEffect,
    useMemo,
    useReducer,
    useRef,
    useState,
    type ReactNode,
} from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, ArrowLeft, CheckCircle2, Search } from 'lucide-react';

import {
    catalogApi,
    catalogMediaUrl,
    catalogPendingUrl,
    megabytes,
    type CatalogMedia,
    type LayerState,
    type PendingJob,
    type StageView,
    type StageViewsBlock,
    type TuningDraft,
    type TuningGroup,
    type TuningState,
    type TuningSubject,
} from '@/api/catalog.api';
import { ApiError } from '@/api/client';
import { catalogKeys, directorKeys } from '@/api/queryKeys';
import { Button, useConfirm } from '@/components/ui';
import { kyivDayClock } from '@/features/control-panel/sections/production/kyivClock';

import { resolvePartStates, shownCount, type PartState } from './partStates';
import {
    countsLine,
    hasSavedDifferences,
    isEditableStage,
    ownFromView,
    solderOnlyView,
    stateCounts,
    viewsDiffer,
    waitingStages,
    waitingWords,
    type EditableStage,
} from './stageViews';
import type { SceneReport } from './TuningCanvas';
import { TuningTree, type EditTarget } from './TuningTree';
import {
    buildTree,
    changesWord,
    groupOfPid,
    groupsWord,
    inLayersWord,
    layerByPid,
    partsWord,
    publishButton,
    screenStateOf,
    type TreeFilter,
} from './tuningLogic';
import { errorMessage, minutesWords, sinceWords, useModelQueue } from './useModelQueue';

// The one file of the screen that pulls three.js — behind its own boundary.
const TuningCanvas = lazy(() => import('./TuningCanvas'));

const DAY_MONTH = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    day: '2-digit',
    month: '2-digit',
});

/** «08.11» in the plant's time — the version a header names. */
function dayMonth(iso: string | null | undefined): string {
    if (!iso) return '-';
    const at = new Date(iso);
    return Number.isNaN(at.getTime()) ? iso : DAY_MONTH.format(at);
}

const NO_LINK = 'Немає звʼязку з сервером - спробуйте ще раз.';

const failureWords = (failure: unknown): string =>
    failure instanceof ApiError ? failure.message : errorMessage(failure, NO_LINK);

export interface ModelTuningScreenProps {
    batteryId: number;
    /** The card's name, for the header. */
    name: string;
    /** The card's media, to know whether the live model still lacks its card picture. */
    media: CatalogMedia | null | undefined;
    onBack: () => void;
}

interface ShellProps {
    name: string;
    onBack: () => void;
    truth?: ReactNode;
    actions?: ReactNode;
    children: ReactNode;
}

/** Header (card name · «Налаштування моделі» · the truth line · the actions) and the page under it. */
function Shell({ name, onBack, truth, actions, children }: ShellProps) {
    return (
        <section className="flex flex-col gap-4" aria-label="Налаштування моделі">
            <header className="flex flex-col gap-3 border-b border-line pb-4">
                <div className="flex flex-wrap items-center gap-2">
                    <Button variant="ghost" size="sm" onClick={onBack}>
                        <ArrowLeft size={16} aria-hidden="true" />
                        Назад до картки
                    </Button>
                    <p className="min-w-0 truncate text-sm text-ink-muted">Батареї / {name} /</p>
                </div>
                <div className="flex flex-wrap items-end justify-between gap-3">
                    <div className="flex min-w-0 flex-col gap-1">
                        <h2 className="text-2xl font-semibold text-ink">Налаштування моделі</h2>
                        {truth}
                    </div>
                    {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
                </div>
            </header>
            {children}
        </section>
    );
}

function Notice({ tone, children }: { tone: 'danger' | 'muted'; children: ReactNode }) {
    return (
        <div
            role={tone === 'danger' ? 'alert' : undefined}
            className={`rounded-lg border p-4 text-sm ${tone === 'danger' ? 'border-danger/40 bg-danger/10 text-danger' : 'border-line bg-surface text-ink-muted'}`}
        >
            {children}
        </div>
    );
}

/**
 * «Налаштування моделі» («Р-25g-b»): one battery's model as a tree of parts
 * beside the scene, opened in place of the battery list.
 *
 * Which model it is about comes from the card's queue state (`screenStateOf`):
 * a job still compressing, a processed one to tune and confirm, a failed one,
 * the confirmed model, or none. The display state — eyes, the selection,
 * what is open — lives in React and is never saved; only the editor and the
 * two buttons of the header write.
 */
export default function ModelTuningScreen({
    batteryId,
    name,
    media,
    onBack,
}: ModelTuningScreenProps) {
    const queue = useModelQueue('battery', batteryId, true);
    const [preferLive, setPreferLive] = useState(false);
    // Set by a confirm, or by a publish that reset the card picture: the next
    // first render of the live model takes the snapshot.
    const [thumbNeeded, setThumbNeeded] = useState(false);

    if (queue.state.isPending) {
        return (
            <Shell name={name} onBack={onBack}>
                <Notice tone="muted">Читаємо стан моделі…</Notice>
            </Shell>
        );
    }
    if (queue.state.isError) {
        return (
            <Shell name={name} onBack={onBack}>
                <Notice tone="danger">
                    {failureWords(queue.state.error)}{' '}
                    <button
                        type="button"
                        className="font-semibold underline"
                        onClick={() => void queue.state.refetch()}
                    >
                        Прочитати ще раз
                    </button>
                </Notice>
            </Shell>
        );
    }

    const screen = screenStateOf(queue.state.data, preferLive);
    const job = queue.state.data.job;

    if (screen.kind === 'processing' && job) {
        return (
            <Processing
                name={name}
                onBack={onBack}
                job={job}
                hasLive={screen.hasLive}
                workerAlive={queue.state.data.worker_alive}
            />
        );
    }
    if (screen.kind === 'failed' && job) {
        return (
            <Shell
                name={name}
                onBack={onBack}
                truth={
                    <p className="text-sm text-ink-muted">
                        {screen.hasLive
                            ? 'На столах - попередня підтверджена модель'
                            : 'Ще не на столах'}
                    </p>
                }
            >
                <Notice tone="danger">
                    Не вдалося: {job.report?.refusal ?? 'обробник не записав причину'}
                </Notice>
                <p className="text-sm text-ink-muted">
                    {job.original_name}, {megabytes(job.size_in)} МБ. Виправте експорт і завантажте
                    файл знову в картці.
                </p>
                <div className="flex flex-wrap gap-2">
                    <Button variant="secondary" onClick={onBack}>
                        Назад до картки
                    </Button>
                    {screen.hasLive && (
                        <Button variant="outline" onClick={() => setPreferLive(true)}>
                            Налаштувати модель, що на столах
                        </Button>
                    )}
                </div>
            </Shell>
        );
    }
    if (screen.kind === 'tune') {
        return (
            <Tuning
                // A new subject is a new tree: nothing selected or open carries over.
                key={screen.subject}
                batteryId={batteryId}
                name={name}
                onBack={onBack}
                subject={screen.subject}
                hasLive={screen.hasLive}
                takeSnapshot={screen.subject === 'live' && (thumbNeeded || !media?.model3d_thumb)}
                onThumbNeeded={setThumbNeeded}
            />
        );
    }
    return (
        <Shell name={name} onBack={onBack}>
            <Notice tone="muted">У цього виробу ще немає 3D-моделі. Завантажте її в картці.</Notice>
            <div>
                <Button variant="secondary" onClick={onBack}>
                    Назад до картки
                </Button>
            </div>
        </Shell>
    );
}

interface ProcessingProps {
    name: string;
    onBack: () => void;
    job: PendingJob;
    hasLive: boolean;
    workerAlive: boolean;
}

/**
 * The screen while the worker has the file (M1 «?state=processing»). It
 * becomes the tuning screen by itself: the queue poll sees `ready` and the
 * parent picks the pending subject.
 */
function Processing({ name, onBack, job, hasLive, workerAlive }: ProcessingProps) {
    // The minutes beside «Стискається» move on their own between two polls.
    const [, tick] = useReducer((n: number) => n + 1, 0);
    useEffect(() => {
        const timer = setInterval(tick, 30_000);
        return () => clearInterval(timer);
    }, []);

    const progress = job.report?.progress;
    const line =
        job.status === 'queued'
            ? `У черзі з ${sinceWords(job.created_at)}`
            : progress
              ? `Стискається: крок ${progress.step} з ${progress.of} - ${progress.label}, ${minutesWords(job.started_at)}`
              : `Стискається, ${minutesWords(job.started_at)}`;

    return (
        <Shell
            name={name}
            onBack={onBack}
            truth={
                <p className="text-sm text-ink-muted">
                    {hasLive ? 'На столах - попередня підтверджена модель' : 'Ще не на столах'}
                </p>
            }
        >
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_420px]">
                <div className="flex flex-col gap-3">
                    <div className="flex min-h-[320px] flex-col justify-center gap-2 rounded-lg border border-line bg-surface p-6">
                        <p className="text-base font-semibold text-ink tnum">{line}</p>
                        <p className="text-sm text-ink-muted tnum">
                            {job.original_name}, {megabytes(job.size_in)} МБ
                        </p>
                        {job.notice && <p className="text-sm text-ink-muted">{job.notice}</p>}
                        {!workerAlive && (
                            <p role="alert" className="text-sm text-warning">
                                Обробник моделей не на звʼязку - завдання чекає; скажіть програмісту
                            </p>
                        )}
                        <p className="text-sm text-ink">
                            Коли обробка закінчиться, модель відкриється тут сама - нічого натискати
                            не треба. Закрили сторінку - посилання прийде в Telegram.
                        </p>
                    </div>
                    <p className="text-sm text-ink-muted">Перевірки зʼявляться разом із моделлю</p>
                </div>
                <aside className="flex flex-col gap-2 rounded-lg border border-line bg-surface p-4">
                    <h3 className="text-base font-semibold text-ink">Деталі</h3>
                    <p className="text-sm text-ink">Деталі зʼявляться, коли модель стиснеться</p>
                    <p className="text-sm text-ink-muted">
                        Під час стиснення вузли ще змінюються, тож дерево будується з готового
                        файлу.
                    </p>
                </aside>
            </div>
        </Shell>
    );
}

interface TuningProps {
    batteryId: number;
    name: string;
    onBack: () => void;
    subject: TuningSubject;
    hasLive: boolean;
    takeSnapshot: boolean;
    onThumbNeeded: (needed: boolean) => void;
}

function Tuning({
    batteryId,
    name,
    onBack,
    subject,
    hasLive,
    takeSnapshot,
    onThumbNeeded,
}: TuningProps) {
    const tuning = useQuery({
        queryKey: catalogKeys.tuning(batteryId, subject),
        queryFn: () => catalogApi.getTuning(batteryId, subject),
    });

    if (tuning.isPending) {
        return (
            <Shell name={name} onBack={onBack}>
                <Notice tone="muted">Читаємо деталі моделі…</Notice>
            </Shell>
        );
    }
    if (tuning.isError) {
        return (
            <Shell name={name} onBack={onBack}>
                <Notice tone="danger">{failureWords(tuning.error)}</Notice>
                <div className="flex flex-wrap gap-2">
                    <Button variant="secondary" onClick={onBack}>
                        Назад до картки
                    </Button>
                    {!(tuning.error instanceof ApiError && tuning.error.status === 403) && (
                        <Button variant="ghost" onClick={() => void tuning.refetch()}>
                            Прочитати ще раз
                        </Button>
                    )}
                </div>
            </Shell>
        );
    }
    return (
        <TuningView
            batteryId={batteryId}
            name={name}
            onBack={onBack}
            state={tuning.data}
            hasLive={hasLive}
            takeSnapshot={takeSnapshot}
            onThumbNeeded={onThumbNeeded}
        />
    );
}

interface TuningViewProps {
    batteryId: number;
    name: string;
    onBack: () => void;
    state: TuningState;
    hasLive: boolean;
    takeSnapshot: boolean;
    onThumbNeeded: (needed: boolean) => void;
}

function TuningView({
    batteryId,
    name,
    onBack,
    state,
    hasLive,
    takeSnapshot,
    onThumbNeeded,
}: TuningViewProps) {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const subject = state.subject;
    const groups = state.groups;

    const [query, setQuery] = useState('');
    const [filter, setFilter] = useState<TreeFilter>('all');
    const [hiddenLayers, setHiddenLayers] = useState<ReadonlySet<string>>(new Set());
    const [own, setOwn] = useState<ReadonlyMap<number, PartState>>(new Map());
    const [selected, setSelected] = useState<string | null>(null);
    // The layers holding a red mark start open, the rest closed — decided
    // once, so a layer does not fold away under the row just named.
    const [openLayers, setOpenLayers] = useState<ReadonlySet<string>>(
        () =>
            new Set(
                buildTree(groups, state.layers, '', 'all')
                    .layers.filter((layer) => layer.danger)
                    .map((layer) => layer.code),
            ),
    );
    const [openGroups, setOpenGroups] = useState<ReadonlySet<string>>(new Set());
    const [editing, setEditing] = useState<EditTarget | null>(null);
    const [report, setReport] = useState<SceneReport | null>(null);
    const [acting, setActing] = useState<'confirm' | 'delete' | 'publish' | null>(null);
    const [actionError, setActionError] = useState<string | null>(null);
    const [retireErrors, setRetireErrors] = useState<ReadonlyMap<number, string>>(new Map());
    // «Р-25g-c»: the stage whose view is on, the solder-points look, or null
    // for the whole product; and the view being edited under a stage.
    const [stageMode, setStageMode] = useState<EditableStage | 'solder' | null>(null);
    const [localView, setLocalView] = useState<StageView | null>(null);
    const [viewActing, setViewActing] = useState<'save' | 'reset' | null>(null);
    const [viewError, setViewError] = useState<string | null>(null);
    const rows = useRef(new Map<string, HTMLElement>());

    const tree = useMemo(
        () => buildTree(groups, state.layers, query, filter),
        [groups, state.layers, query, filter],
    );
    const fullTree = useMemo(
        () => buildTree(groups, state.layers, '', 'all'),
        [groups, state.layers],
    );
    const layerOf = useMemo(() => layerByPid(groups), [groups]);
    const selectedGroup = useMemo(
        () =>
            selected === null ? null : (groups.find((group) => group.part === selected) ?? null),
        [groups, selected],
    );
    const selection = useMemo(() => selectedGroup?.pids ?? null, [selectedGroup]);

    const views = state.stage_views;
    const editableStage = stageMode !== null && stageMode !== 'solder' ? stageMode : null;
    const layerCodes = useMemo(() => state.layers.map((layer) => layer.code), [state.layers]);
    const activeView = useMemo(
        () =>
            stageMode === 'solder' ? solderOnlyView(layerCodes) : editableStage ? localView : null,
        [stageMode, editableStage, localView, layerCodes],
    );

    const sceneParts = report?.parts;
    const states = useMemo(() => {
        const parts = (sceneParts ?? []).map((part) => ({
            pid: part.pid,
            layer: layerOf.get(part.pid) ?? part.layer,
        }));
        return resolvePartStates({
            parts,
            // Under a stage the three-way control stands in for the layer eyes.
            hiddenLayers: editableStage ? new Set<string>() : hiddenLayers,
            own: activeView ? ownFromView(parts, activeView, own) : own,
            selection: selection === null ? null : new Set(selection),
        });
    }, [sceneParts, layerOf, editableStage, hiddenLayers, activeView, own, selection]);

    const url =
        subject === 'pending'
            ? catalogPendingUrl('battery', batteryId, state.pending?.v ?? state.base_v)
            : (catalogMediaUrl('battery', batteryId, 'model3d', state.live?.v ?? state.base_v) ??
              '');

    // After a confirm or a delete the processed job is gone: its subject is
    // dropped from the cache, never refetched — a refetch would be a 404 and a
    // console error. The queue read then turns the screen to the live model.
    const settle = async (pendingGone = false) => {
        if (pendingGone) {
            queryClient.removeQueries({
                queryKey: catalogKeys.tuning(batteryId, 'pending'),
                exact: true,
            });
        }
        await Promise.all([
            queryClient.invalidateQueries({ queryKey: catalogKeys.tuningAll(batteryId) }),
            queryClient.invalidateQueries({ queryKey: catalogKeys.pending('battery', batteryId) }),
            queryClient.invalidateQueries({ queryKey: directorKeys.batteries() }),
        ]);
    };

    const act = async (kind: 'confirm' | 'delete' | 'publish', run: () => Promise<unknown>) => {
        setActing(kind);
        setActionError(null);
        try {
            await run();
            await settle(kind !== 'publish');
        } catch (failure) {
            setActionError(failureWords(failure));
            // A 409 means somebody else changed the model: read it again, the
            // drafts are kept on the server.
            await settle();
        } finally {
            setActing(null);
        }
    };

    const confirmPending = () =>
        act('confirm', async () => {
            await catalogApi.confirmPendingWithDrafts(batteryId, state.base_v);
            onThumbNeeded(true);
        });

    const deletePending = async () => {
        const agreed = await confirm({
            title: 'Видалити оброблену модель?',
            message: 'Повторне завантаження займе кілька хвилин.',
            confirmLabel: 'Видалити',
            danger: true,
        });
        if (!agreed) return;
        await act('delete', () => catalogApi.deletePending('battery', batteryId));
    };

    const publish = () =>
        act('publish', async () => {
            const answer = await catalogApi.publishTuning(batteryId, state.base_v);
            if (answer.thumb_reset) onThumbNeeded(true);
        });

    const retire = async (draft: TuningDraft) => {
        try {
            await catalogApi.retireTuningRule(batteryId, draft.id);
            setRetireErrors((errors) => {
                const next = new Map(errors);
                next.delete(draft.id);
                return next;
            });
            await queryClient.invalidateQueries({ queryKey: catalogKeys.tuningAll(batteryId) });
        } catch (failure) {
            setRetireErrors((errors) => new Map(errors).set(draft.id, failureWords(failure)));
        }
    };

    const snapshot = useCallback(
        (file: File) => {
            catalogApi.uploadModelThumb('battery', batteryId, file).then(
                () => {
                    onThumbNeeded(false);
                    void queryClient.invalidateQueries({ queryKey: directorKeys.batteries() });
                },
                // The picture heals itself: the next first render of a model
                // without one takes it again.
                () => undefined,
            );
        },
        [batteryId, onThumbNeeded, queryClient],
    );

    const chooseStage = (next: EditableStage | 'solder' | null) => {
        setStageMode(next);
        setViewError(null);
        const effective = next !== null && next !== 'solder' ? views?.effective[next] : undefined;
        setLocalView(effective ? { ...effective } : null);
    };

    const setLayerState = (code: string, value: LayerState) =>
        setLocalView((current) => (current ? { ...current, [code]: value } : current));

    const writeView = async (stage: EditableStage, layers: StageView, kind: 'save' | 'reset') => {
        setViewActing(kind);
        setViewError(null);
        try {
            await catalogApi.putStageView(batteryId, stage, layers);
            setLocalView({ ...layers });
            await queryClient.invalidateQueries({ queryKey: catalogKeys.tuningAll(batteryId) });
        } catch (failure) {
            setViewError(failureWords(failure));
        } finally {
            setViewActing(null);
        }
    };

    const openLayer = (code: string) => setOpenLayers((current) => new Set(current).add(code));

    const toggleLayer = (code: string) =>
        setOpenLayers((current) => {
            const next = new Set(current);
            if (next.has(code)) next.delete(code);
            else next.add(code);
            return next;
        });

    const select = (group: TuningGroup) => {
        const next = selected === group.part ? null : group.part;
        setSelected(next);
        if (next === null) return;
        openLayer(group.layer);
        // After the layer opens, bring the row into view; jsdom has no scrolling.
        requestAnimationFrame(() =>
            rows.current.get(group.part)?.scrollIntoView?.({ block: 'nearest' }),
        );
    };

    const onPick = useCallback(
        (pid: number | null) => {
            const group = pid === null ? null : groupOfPid(groups, pid);
            if (group === null) {
                setSelected(null);
                return;
            }
            setSelected((current) => (current === group.part ? null : group.part));
            setOpenLayers((current) => new Set(current).add(group.layer));
            requestAnimationFrame(() =>
                rows.current.get(group.part)?.scrollIntoView?.({ block: 'nearest' }),
            );
        },
        [groups],
    );

    const onReport = useCallback((next: SceneReport) => setReport(next), []);

    const goHome = () => {
        setHiddenLayers(new Set());
        setOwn(new Map());
        setSelected(null);
    };

    const toggleHiddenLayer = (code: string) =>
        setHiddenLayers((current) => {
            const next = new Set(current);
            if (next.has(code)) next.delete(code);
            else next.add(code);
            return next;
        });

    const groupEye = (group: TuningGroup) =>
        setOwn((current) => {
            const next = new Map(current);
            const anyShown = group.pids.some((pid) => current.get(pid) !== 'hidden');
            for (const pid of group.pids) {
                if (anyShown) next.set(pid, 'hidden');
                else next.delete(pid);
            }
            return next;
        });

    const partEye = (pid: number) =>
        setOwn((current) => {
            const next = new Map(current);
            if (current.get(pid) === 'hidden') next.delete(pid);
            else next.set(pid, 'hidden');
            return next;
        });

    const toggleGroup = (part: string) =>
        setOpenGroups((current) => {
            const next = new Set(current);
            if (next.has(part)) next.delete(part);
            else next.add(part);
            return next;
        });

    const rowRef = useCallback((part: string, element: HTMLElement | null) => {
        if (element) rows.current.set(part, element);
        else rows.current.delete(part);
    }, []);

    const ready = report?.status === 'ready';
    const total = report?.parts.length ?? 0;
    const countLine = !ready
        ? null
        : stageMode !== null
          ? countsLine(stateCounts(states))
          : `Показано ${shownCount(states)} із ${total} ${total % 10 === 1 && total % 100 !== 11 ? 'деталі' : 'деталей'}`;
    const selectionLine = selectedGroup
        ? `Виділено: ${selectedGroup.name_uk} ×${selectedGroup.count} - решта бліда`
        : null;

    const busy = acting !== null;
    // The views a confirm stamps anyway; only the live file can lag behind one.
    const waiting = subject === 'live' && views ? waitingStages(views) : [];
    const waitingLine = waitingWords(waiting.map((stage) => stage.label));
    const button = publishButton(state.draft_count, state.stale, waiting.length);
    const stageName =
        editableStage === null
            ? ''
            : (views?.stages.find((stage) => stage.code === editableStage)?.label_uk ??
              editableStage);
    const canSave =
        editableStage !== null &&
        localView !== null &&
        viewsDiffer(localView, views?.effective[editableStage] ?? {});
    const canReset =
        editableStage !== null && views !== null && hasSavedDifferences(views, editableStage);
    const activeDrafts = state.drafts.filter((draft) => draft.retired_at === null);

    const truth =
        subject === 'pending' ? (
            <div className="flex flex-col gap-0.5">
                <p className="text-sm font-semibold text-warning">Ще не на столах</p>
                {state.pending && (
                    <p className="text-sm text-ink-muted">
                        {state.pending.original_name} · завантажив {state.pending.uploaded_by_name}
                    </p>
                )}
                {hasLive && (
                    <p className="text-sm text-ink-muted">
                        Поки ви не підтвердите, на столах - попередня підтверджена модель.
                    </p>
                )}
            </div>
        ) : (
            <div className="flex flex-col gap-0.5">
                <p className="text-sm font-semibold text-ink">
                    На столах: версія від{' '}
                    {dayMonth(state.live?.confirmed_at ?? state.live?.updated_at)}
                    {state.draft_count > 0 && ` · чернетка: ${changesWord(state.draft_count)}`}
                    {waitingLine && ` · ${waitingLine}`}
                </p>
                {state.stale && state.draft_count === 0 && waiting.length === 0 && (
                    <p className="text-sm text-ink-muted">
                        Файл на столах ще без чинних назв і шарів - його треба оновити.
                    </p>
                )}
            </div>
        );

    const actions =
        subject === 'pending' ? (
            <>
                <Button
                    variant="ghost"
                    disabled={busy}
                    isLoading={acting === 'delete'}
                    onClick={() => void deletePending()}
                >
                    Видалити
                </Button>
                <Button
                    disabled={busy}
                    isLoading={acting === 'confirm'}
                    onClick={() => void confirmPending()}
                >
                    Підтвердити - показувати на столах
                </Button>
            </>
        ) : (
            <Button
                disabled={busy || !button.enabled}
                isLoading={acting === 'publish'}
                onClick={() => void publish()}
            >
                {button.label}
            </Button>
        );

    return (
        <Shell name={name} onBack={onBack} truth={truth} actions={actions}>
            {actionError && <Notice tone="danger">{actionError}</Notice>}

            <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_420px]">
                <div className="flex min-w-0 flex-col gap-4">
                    {views !== null && (
                        <StageRow stages={views.stages} mode={stageMode} onChoose={chooseStage} />
                    )}

                    <Suspense
                        fallback={
                            <div className="flex h-[clamp(320px,62vh,720px)] items-center justify-center rounded-lg border border-line bg-surface text-sm text-ink-muted">
                                Модель відкривається
                            </div>
                        }
                    >
                        <TuningCanvas
                            url={url}
                            onSnapshot={takeSnapshot ? snapshot : undefined}
                            states={states}
                            selection={selection}
                            layers={layerOf}
                            onPick={onPick}
                            onReport={onReport}
                            selectionLine={selectionLine}
                            countLine={countLine}
                            onHome={goHome}
                        />
                    </Suspense>

                    <Checks
                        report={report}
                        unnamed={fullTree.unnamedParts}
                        totalParts={fullTree.totalParts}
                        layerCount={fullTree.layerCount}
                    />

                    <Drafts
                        drafts={activeDrafts}
                        layers={state.layers}
                        errors={retireErrors}
                        onRetire={(draft) => void retire(draft)}
                    />
                </div>

                <aside className="flex min-w-0 flex-col rounded-lg border border-line bg-surface lg:max-h-[calc(100dvh-160px)]">
                    {editableStage !== null && (
                        <div className="flex flex-col gap-1 border-b border-line p-4">
                            <h3 className="text-base font-semibold text-ink">
                                Вигляд «{stageName}» для {name}
                            </h3>
                            <p className="text-sm text-ink-muted">
                                Так модель відкривається на столах «{stageName}». «Фоном» - видно,
                                але блідо й не натискається.
                            </p>
                        </div>
                    )}
                    <div
                        className={`flex flex-col gap-3 border-b border-line p-4 ${editableStage !== null ? 'hidden' : ''}`}
                    >
                        <div className="flex items-baseline justify-between gap-2">
                            <h3 className="text-base font-semibold text-ink">Деталі</h3>
                            <span className="text-sm text-ink-muted tnum">
                                {fullTree.totalParts} {inLayersWord(fullTree.layerCount)}
                            </span>
                        </div>
                        <label className="relative flex items-center">
                            <span className="sr-only">Пошук деталі</span>
                            <Search
                                size={16}
                                aria-hidden="true"
                                className="pointer-events-none absolute left-3 text-ink-muted"
                            />
                            <input
                                type="search"
                                value={query}
                                onChange={(event) => setQuery(event.target.value)}
                                placeholder="Знайти за назвою на столах або з CAD"
                                className="min-h-11 w-full rounded-md border border-line-strong bg-canvas pl-9 pr-3 text-base text-ink focus:border-accent focus:outline-none"
                            />
                        </label>
                        <div
                            className="flex flex-wrap gap-2"
                            role="group"
                            aria-label="Які деталі показати"
                        >
                            <Button
                                size="sm"
                                variant={filter === 'all' ? 'secondary' : 'ghost'}
                                aria-pressed={filter === 'all'}
                                onClick={() => setFilter('all')}
                            >
                                Усі
                            </Button>
                            <Button
                                size="sm"
                                variant={filter === 'marked' ? 'secondary' : 'ghost'}
                                aria-pressed={filter === 'marked'}
                                onClick={() => setFilter('marked')}
                            >
                                Лише з позначками · {fullTree.markedParts}
                            </Button>
                        </div>
                        {fullTree.unnamedParts > 0 && (
                            <div className="rounded-md border border-danger/40 bg-danger/10 p-3 text-sm">
                                <p className="font-semibold text-danger">
                                    {partsWord(fullTree.unnamedParts)} без назви -{' '}
                                    {groupsWord(fullTree.unnamedGroups)}.
                                </p>
                                <p className="text-ink">
                                    Назвіть їх тут: на столах ці деталі зараз сірі й без імені.
                                    Переекспорт із CAD не потрібен.
                                </p>
                            </div>
                        )}
                    </div>
                    <div className="min-h-0 flex-1 lg:overflow-y-auto">
                        <TuningTree
                            tree={tree}
                            query={query}
                            filterMarked={filter === 'marked'}
                            openLayers={openLayers}
                            onToggleLayer={toggleLayer}
                            hiddenLayers={hiddenLayers}
                            onLayerEye={toggleHiddenLayer}
                            own={own}
                            onGroupEye={groupEye}
                            onPartEye={partEye}
                            openGroups={openGroups}
                            onToggleGroup={toggleGroup}
                            selected={selected}
                            onSelect={select}
                            editing={editing}
                            onEdit={setEditing}
                            context={{
                                batteryId,
                                subject,
                                geometrySha: state.geometry_sha,
                                layers: state.layers,
                            }}
                            rowRef={rowRef}
                            layerStates={editableStage !== null ? localView : null}
                            onLayerState={setLayerState}
                        />
                    </div>
                    {editableStage !== null && (
                        <div className="flex flex-col gap-2 border-t border-line p-4">
                            <Button
                                disabled={!canSave || viewActing !== null}
                                isLoading={viewActing === 'save'}
                                onClick={() =>
                                    localView && void writeView(editableStage, localView, 'save')
                                }
                            >
                                Зберегти як вигляд «{stageName}» для цього виробу
                            </Button>
                            <Button
                                variant="ghost"
                                disabled={!canReset || viewActing !== null}
                                isLoading={viewActing === 'reset'}
                                onClick={() => {
                                    const defaults = views?.defaults[editableStage];
                                    if (defaults) void writeView(editableStage, defaults, 'reset');
                                }}
                            >
                                Повернути типовий вигляд
                            </Button>
                            {viewError && <p className="text-sm text-danger">{viewError}</p>}
                        </div>
                    )}
                </aside>
            </div>
        </Shell>
    );
}

interface StageRowProps {
    stages: StageViewsBlock['stages'];
    mode: EditableStage | 'solder' | null;
    onChoose: (next: EditableStage | 'solder' | null) => void;
}

/**
 * «Вигляд: Увесь виріб | Збірка | Зварювання | Паяння» and the solder-points
 * look («Р-25g-c»). The stage names come from the server; «ВТК» sees the
 * whole product and is not offered.
 */
function StageRow({ stages, mode, onChoose }: StageRowProps) {
    return (
        <div className="flex flex-wrap items-center gap-2">
            <span className="overline">Вигляд</span>
            <div className="flex flex-wrap gap-1" role="group" aria-label="Вигляд моделі">
                <Button
                    size="sm"
                    variant={mode === null ? 'secondary' : 'ghost'}
                    aria-pressed={mode === null}
                    onClick={() => onChoose(null)}
                >
                    Увесь виріб
                </Button>
                {stages
                    .filter((stage) => isEditableStage(stage.code))
                    .map((stage) => (
                        <Button
                            key={stage.code}
                            size="sm"
                            variant={mode === stage.code ? 'secondary' : 'ghost'}
                            aria-pressed={mode === stage.code}
                            onClick={() => isEditableStage(stage.code) && onChoose(stage.code)}
                        >
                            {stage.label_uk}
                        </Button>
                    ))}
            </div>
            <Button
                size="sm"
                variant={mode === 'solder' ? 'secondary' : 'ghost'}
                aria-pressed={mode === 'solder'}
                className="sm:ml-auto"
                onClick={() => onChoose(mode === 'solder' ? null : 'solder')}
            >
                Показати лише точки пайки
            </Button>
        </div>
    );
}

function Check({
    ok,
    tone,
    children,
}: {
    ok: boolean;
    tone?: 'danger' | 'warning';
    children: ReactNode;
}) {
    const colour = ok ? 'text-success' : tone === 'warning' ? 'text-warning' : 'text-danger';
    return (
        <li className="flex items-center gap-2 text-sm text-ink">
            {ok ? (
                <CheckCircle2 size={16} aria-hidden="true" className={colour} />
            ) : (
                <AlertCircle size={16} aria-hidden="true" className={colour} />
            )}
            <span className={ok ? '' : colour}>{children}</span>
        </li>
    );
}

/** What the model is like now — four lines the viewer and the tree can vouch for. */
function Checks({
    report,
    unnamed,
    totalParts,
    layerCount,
}: {
    report: SceneReport | null;
    unnamed: number;
    totalParts: number;
    layerCount: number;
}) {
    if (report === null || report.status === 'loading') {
        return <p className="text-sm text-ink-muted">Модель відкривається</p>;
    }
    if (report.status !== 'ready') {
        return (
            <ul className="flex flex-col gap-1">
                <Check ok={false}>Модель не відкрилася</Check>
            </ul>
        );
    }
    return (
        <ul className="flex flex-wrap gap-x-6 gap-y-1">
            <Check ok>
                Модель відкрилася: {partsWord(totalParts)} {inLayersWord(layerCount)}
            </Check>
            {report.unplaced === 0 ? (
                <Check ok>Кожна деталь має шар</Check>
            ) : (
                <Check ok={false}>{partsWord(report.unplaced)} без шару</Check>
            )}
            {report.warning ? (
                <Check ok={false} tone="warning">
                    {report.warning}
                </Check>
            ) : (
                <Check ok>Текстури на місці</Check>
            )}
            {unnamed > 0 ? (
                <Check ok={false}>{unnamed} без назви</Check>
            ) : (
                <Check ok>Усі деталі мають назву й шар</Check>
            )}
        </ul>
    );
}

/** One draft in words: what it changes, from what to what, who and when. */
function draftWords(draft: TuningDraft, labelOf: ReadonlyMap<string, string>): string {
    const diff = draft.diff;
    if (diff) {
        const subject = `${diff.cad_name || diff.after.name_uk} ×${diff.count}`;
        const parts: string[] = [];
        if (diff.before.name_uk !== diff.after.name_uk) {
            parts.push(`назва «${diff.before.name_uk}» → «${diff.after.name_uk}»`);
        }
        if (diff.before.layer !== diff.after.layer) {
            parts.push(`шар «${diff.before.layer_label}» → «${diff.after.layer_label}»`);
        }
        return `${subject}: ${parts.length ? parts.join(', ') : 'без змін у цьому файлі'}`;
    }
    const target =
        draft.match_kind === 'node' ? `вузол ${draft.match_key}` : `«${draft.match_key}»`;
    const values = [
        draft.name_uk && `назва «${draft.name_uk}»`,
        draft.layer_code && `шар «${labelOf.get(draft.layer_code) ?? draft.layer_code}»`,
    ]
        .filter(Boolean)
        .join(', ');
    return `${target}: ${values || 'без змін'} - у цьому файлі таких деталей немає`;
}

function Drafts({
    drafts,
    layers,
    errors,
    onRetire,
}: {
    drafts: readonly TuningDraft[];
    layers: readonly { code: string; label_uk: string }[];
    errors: ReadonlyMap<number, string>;
    onRetire: (draft: TuningDraft) => void;
}) {
    if (drafts.length === 0) return null;
    const labelOf = new Map(layers.map((layer) => [layer.code, layer.label_uk]));
    return (
        <section
            className="flex flex-col gap-2 rounded-lg border border-line bg-surface p-4"
            aria-label="Чернетки"
        >
            <h3 className="text-base font-semibold text-ink">Чернетки: {drafts.length}</h3>
            <ul className="flex flex-col divide-y divide-line">
                {drafts.map((draft) => (
                    <li
                        key={draft.id}
                        className="flex flex-wrap items-start justify-between gap-2 py-2"
                    >
                        <div className="flex min-w-0 flex-col">
                            <p className="text-sm text-ink">{draftWords(draft, labelOf)}</p>
                            <p className="text-xs text-ink-muted">
                                {draft.created_by_name}, {kyivDayClock(draft.created_at)}
                            </p>
                            {errors.get(draft.id) && (
                                <p role="alert" className="text-sm text-danger">
                                    {errors.get(draft.id)}
                                </p>
                            )}
                        </div>
                        <Button variant="ghost" size="sm" onClick={() => onRetire(draft)}>
                            Скасувати чернетку
                        </Button>
                    </li>
                ))}
            </ul>
        </section>
    );
}

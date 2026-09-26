import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, Maximize, Minus, Plus } from 'lucide-react';

import { ApiError } from '@/api/client';
import {
    productionApi,
    type HallDocument,
    type HallItem,
    type HallItemKind,
    type WorkplaceWithBinding,
} from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, EmptyState, FullScreenLoader, Skeleton, useConfirm } from '@/components/ui';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import { kyivDayClock } from '@/features/control-panel/sections/production/kyivClock';
import { stationErrorText } from '@/features/stations/stationErrors';
import { useStationChannel } from '@/hooks/useStationChannel';
import HallCanvas from './HallCanvas';
import HallInspector from './HallInspector';
import {
    ADDABLE,
    bounds,
    fitView,
    GRID,
    makeItem,
    placeTable,
    restack,
    tablesOffPlan,
    takenCodes,
    zoomAbout,
    type HallView,
} from './hallCodes';

/** The drawing being arranged, and the version it was taken from. */
interface Draft {
    base: number;
    items: HallItem[];
    changes: number;
}

/**
 * «Схема залу» («О-5»): the shop floor drawn to the owner's workbook, every
 * table where it stands and who is sitting at it now.
 *
 * Anyone who may read the floor (`view_production`) sees it live; whoever
 * manages the floor (`manage_production`) arranges it. Arranging is a mode of
 * its own, entered by a button, so a finger resting on a tablet never drags a
 * bench across the hall; the arrangement is saved by «Зберегти схему», and a
 * save over somebody else's newer one is refused with their name, never merged.
 */
export default function HallPlan() {
    const {
        isLoading: isAuthChecking,
        isReady,
        permissions,
    } = useManagementSession('view_production');
    const canManage = permissions.includes('manage_production');

    if (isAuthChecking || !isReady) return <FullScreenLoader />;
    return <HallScreen canManage={canManage} />;
}

function HallScreen({ canManage }: { canManage: boolean }) {
    const queryClient = useQueryClient();
    const confirm = useConfirm();

    const hall = useQuery({
        queryKey: productionKeys.hall(),
        queryFn: () => productionApi.getHall(),
    });
    const tables = useQuery({
        queryKey: productionKeys.workplaces(),
        queryFn: () => productionApi.getWorkplaces(),
        refetchInterval: 30_000,
    });
    // A phone taking a table, a table switched off on «Столи», somebody else
    // saving the plan: all of it arrives on the production topic.
    const live = useStationChannel(
        'production',
        [productionKeys.hall(), productionKeys.workplaces()],
        true,
    );

    const [draft, setDraft] = useState<Draft | null>(null);
    const [selectedId, setSelectedId] = useState<string | null>(null);
    const [point, setPoint] = useState<{ x: number; y: number } | null>(null);
    const [failure, setFailure] = useState<string | null>(null);
    const [stale, setStale] = useState<string | null>(null);
    const [view, setView] = useState<HallView>({ x: -GRID, y: -GRID, scale: 1 });

    const frameRef = useRef<HTMLDivElement>(null);
    const fittedRef = useRef(false);

    const editing = draft !== null;
    const doc = hall.data;
    const items = draft?.items ?? doc?.items ?? [];
    const tableList = useMemo(() => tables.data ?? [], [tables.data]);
    const tableMap = useMemo(
        () => new Map<number, WorkplaceWithBinding>(tableList.map((t) => [t.id, t])),
        [tableList],
    );
    const selected = items.find((item) => item.id === selectedId) ?? null;
    const offPlan = tablesOffPlan(items, tableList);

    const frameSize = () => ({
        width: frameRef.current?.clientWidth ?? 800,
        height: frameRef.current?.clientHeight ?? 600,
    });

    const fit = (list: readonly HallItem[]) => {
        const { width, height } = frameSize();
        setView(fitView(bounds(list), width, height));
    };

    // The first drawing that arrives is shown whole; after that the camera is the person's.
    useLayoutEffect(() => {
        if (fittedRef.current || !doc) return;
        fittedRef.current = true;
        fit(doc.items);
        // eslint-disable-next-line react-hooks/exhaustive-deps -- once, on the first drawing
    }, [doc]);

    // Leaving the page with an arrangement not saved asks the browser to ask.
    useEffect(() => {
        if (!draft || draft.changes === 0) return;
        const warn = (event: BeforeUnloadEvent) => event.preventDefault();
        window.addEventListener('beforeunload', warn);
        return () => window.removeEventListener('beforeunload', warn);
    }, [draft]);

    // Every change goes through the draft's own latest list, never a list a
    // closure caught: a table created while the person kept dragging must land
    // in the drawing as it is when the server answers.
    const edit = (change: (current: HallItem[]) => HallItem[]) =>
        setDraft((current) =>
            current
                ? { ...current, items: change(current.items), changes: current.changes + 1 }
                : current,
        );
    const patch = (item: HallItem) =>
        edit((current) => current.map((existing) => (existing.id === item.id ? item : existing)));

    const refreshTables = () =>
        queryClient.invalidateQueries({ queryKey: productionKeys.workplaces() });

    const save = useMutation({
        mutationFn: (current: Draft) => productionApi.saveHall(current.base, current.items),
        onMutate: () => {
            setFailure(null);
            setStale(null);
        },
        onSuccess: (saved: HallDocument) => {
            queryClient.setQueryData(productionKeys.hall(), saved);
            setDraft(null);
        },
        onError: (err) => {
            if (err instanceof ApiError && err.code === 'stale_version') {
                setStale(stationErrorText(err));
            } else {
                setFailure(stationErrorText(err));
            }
        },
    });

    const seed = useMutation({
        mutationFn: () => productionApi.seedHall(),
        onMutate: () => setFailure(null),
        onSuccess: (seeded: HallDocument) => {
            queryClient.setQueryData(productionKeys.hall(), seeded);
            fit(seeded.items);
        },
        onError: (err) => setFailure(stationErrorText(err)),
        onSettled: refreshTables,
    });

    const create = useMutation({
        mutationFn: (item: HallItem) =>
            productionApi.createWorkplace({
                code: item.payload.planned_code ?? '',
                station_kind: item.payload.station_kind ?? null,
                label_uk: (item.payload.label_uk ?? '').trim() || (item.payload.planned_code ?? ''),
            }),
        onMutate: () => setFailure(null),
        onSuccess: (row, item) => {
            // The table now exists; the plan points at it from the next save.
            patch({ ...item, payload: { workplace_id: row.id } });
        },
        onError: (err) => setFailure(stationErrorText(err)),
        onSettled: refreshTables,
    });

    const toggle = useMutation({
        mutationFn: (table: WorkplaceWithBinding) =>
            productionApi.updateWorkplace(table.id, { is_active: !table.is_active }),
        onMutate: () => setFailure(null),
        onError: (err) => setFailure(stationErrorText(err)),
        onSettled: refreshTables,
    });

    const startEditing = () => {
        if (!doc) return;
        setStale(null);
        setDraft({ base: doc.version, items: doc.items, changes: 0 });
    };

    const discard = async () => {
        if (draft && draft.changes > 0) {
            const ok = await confirm({
                title: 'Скасувати зміни схеми?',
                message:
                    'Усе, що ви пересунули, додали чи прибрали після останнього збереження, зникне. ' +
                    'Столи, створені за цей час, залишаться в списку столів.',
                confirmLabel: 'Скасувати зміни',
                cancelLabel: 'Повернутися до схеми',
                danger: true,
            });
            if (!ok) return;
        }
        setDraft(null);
        setStale(null);
        setFailure(null);
    };

    const reloadNewer = async () => {
        await queryClient.invalidateQueries({ queryKey: productionKeys.hall() });
        const fresh = queryClient.getQueryData<HallDocument>(productionKeys.hall());
        setStale(null);
        setDraft(fresh ? { base: fresh.version, items: fresh.items, changes: 0 } : null);
    };

    const add = (kind: HallItemKind) => {
        const { width, height } = frameSize();
        const at = point ?? {
            x: view.x + width / 2 / view.scale,
            y: view.y + height / 2 / view.scale,
        };
        const made = makeItem(kind, at.x, at.y, items, takenCodes(items, tableList));
        if (typeof made === 'string') {
            setFailure(made);
            return;
        }
        setFailure(null);
        edit((current) => [...current, made]);
        setSelectedId(made.id);
    };

    const place = (table: WorkplaceWithBinding) => {
        const { width, height } = frameSize();
        const at = point ?? {
            x: view.x + width / 2 / view.scale,
            y: view.y + height / 2 / view.scale,
        };
        const placed = placeTable(table, at.x, at.y, items);
        edit((current) => [...current, placed]);
        setSelectedId(placed.id);
    };

    const seedHall = async () => {
        const ok = await confirm({
            title: 'Заповнити схему з книги залу?',
            message:
                'На схему ляжуть ділянки, фідери, стелажі й 92 столи з «СХЕМА ЗАЛУ НАРЯД.xlsx». ' +
                '56 столів пайки й зварки одразу з’являться в списку столів — вимкненими: вони не ' +
                'приймають сканувань і не друкуються, доки їх не ввімкнуть. Видалити стіл потім ' +
                'не можна, лише вимкнути. Решта 36 столів лишаться заготовками до «Створити стіл».',
            confirmLabel: 'Заповнити схему',
            cancelLabel: 'Не зараз',
        });
        if (ok) seed.mutate();
    };

    const newer = draft && doc && doc.version > draft.base;
    const zoom = (factor: number) => {
        const { width, height } = frameSize();
        setView((current) => zoomAbout(current, factor, width, height));
    };

    if (hall.isError) {
        return (
            <Page live={live}>
                <div
                    role="alert"
                    className="flex flex-col items-start gap-3 p-4 text-sm text-danger"
                >
                    {stationErrorText(hall.error)}
                    <Button size="sm" variant="secondary" onClick={() => void hall.refetch()}>
                        Завантажити ще раз
                    </Button>
                </div>
            </Page>
        );
    }
    if (!doc) {
        return (
            <Page live={live}>
                <div className="p-4">
                    <Skeleton lines={8} />
                </div>
            </Page>
        );
    }

    const emptyPlan = items.length === 0 && !editing;

    return (
        <Page live={live} status={<SavedLine doc={doc} draft={draft} />}>
            {canManage && (
                <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2">
                    {editing ? (
                        <>
                            <span className="text-sm text-ink-muted">Додати:</span>
                            {ADDABLE.map((entry) => (
                                <Button
                                    key={entry.kind}
                                    size="sm"
                                    variant="outline"
                                    onClick={() => add(entry.kind)}
                                >
                                    {entry.label}
                                </Button>
                            ))}
                            <span className="ml-auto flex gap-2">
                                <Button size="sm" variant="ghost" onClick={() => void discard()}>
                                    Скасувати зміни
                                </Button>
                                <Button
                                    size="sm"
                                    onClick={() => draft && save.mutate(draft)}
                                    disabled={save.isPending || !draft || draft.changes === 0}
                                >
                                    {save.isPending ? 'Зберігаємо…' : 'Зберегти схему'}
                                </Button>
                            </span>
                        </>
                    ) : (
                        !emptyPlan && (
                            <Button size="sm" variant="secondary" onClick={startEditing}>
                                Редагувати схему
                            </Button>
                        )
                    )}
                </div>
            )}

            {(failure || stale || newer) && (
                <div
                    role="alert"
                    className="flex flex-wrap items-center gap-3 border-b border-line bg-surface px-4 py-2 text-sm"
                >
                    {stale ? (
                        <>
                            <span className="text-danger">{stale}</span>
                            <Button
                                size="sm"
                                variant="secondary"
                                onClick={() => void reloadNewer()}
                            >
                                Завантажити нову версію
                            </Button>
                        </>
                    ) : newer ? (
                        <span className="text-warning">
                            Поки ви редагували, схему зберіг {doc.updated_by_name ?? 'хтось інший'}{' '}
                            (версія {doc.version}). Ваше збереження буде відхилено — завантажте нову
                            версію.
                        </span>
                    ) : (
                        <span className="text-danger">{failure}</span>
                    )}
                </div>
            )}

            <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
                <div
                    ref={frameRef}
                    className="relative min-h-[60dvh] flex-1 overflow-hidden lg:min-h-0"
                >
                    {emptyPlan ? (
                        <div className="p-6">
                            <EmptyState
                                title="Схема залу ще порожня"
                                description={
                                    canManage
                                        ? 'Заповніть її з книги залу або почніть з порожньої і додайте ділянки та столи самі.'
                                        : 'Схему розставляє той, хто керує виробництвом. Щойно її збережуть, тут буде видно кожен стіл і хто за ним працює.'
                                }
                            />
                            {canManage && (
                                <div className="mt-4 flex flex-wrap justify-center gap-2">
                                    <Button
                                        onClick={() => void seedHall()}
                                        disabled={seed.isPending}
                                    >
                                        {seed.isPending ? 'Заповнюємо…' : 'Заповнити з книги залу'}
                                    </Button>
                                    <Button variant="secondary" onClick={startEditing}>
                                        Почати з порожньої
                                    </Button>
                                </div>
                            )}
                        </div>
                    ) : (
                        <>
                            <HallCanvas
                                items={items}
                                tables={tableMap}
                                selectedId={selectedId}
                                editable={editing}
                                view={view}
                                onView={setView}
                                onSelect={setSelectedId}
                                onChange={patch}
                                onPoint={(x, y) => setPoint({ x, y })}
                            />
                            <div className="absolute bottom-3 right-3 flex gap-1 rounded-md border border-line bg-surface p-1">
                                <Button
                                    size="icon"
                                    variant="ghost"
                                    aria-label="Наблизити"
                                    onClick={() => zoom(1.25)}
                                >
                                    <Plus size={18} aria-hidden="true" />
                                </Button>
                                <Button
                                    size="icon"
                                    variant="ghost"
                                    aria-label="Віддалити"
                                    onClick={() => zoom(0.8)}
                                >
                                    <Minus size={18} aria-hidden="true" />
                                </Button>
                                <Button
                                    size="icon"
                                    variant="ghost"
                                    aria-label="Показати всю схему"
                                    onClick={() => fit(items)}
                                >
                                    <Maximize size={18} aria-hidden="true" />
                                </Button>
                            </div>
                        </>
                    )}
                </div>

                <aside className="flex max-h-[45dvh] w-full flex-col gap-6 overflow-y-auto border-t border-line bg-surface p-4 lg:max-h-none lg:w-80 lg:border-l lg:border-t-0">
                    <HallInspector
                        item={selected}
                        table={
                            typeof selected?.payload.workplace_id === 'number'
                                ? tableMap.get(selected.payload.workplace_id)
                                : undefined
                        }
                        editing={editing}
                        canManage={canManage}
                        onPatch={patch}
                        onRemove={(id) => {
                            edit((current) => current.filter((item) => item.id !== id));
                            setSelectedId(null);
                        }}
                        onRestack={(id, where) => edit((current) => restack(current, id, where))}
                        onCreateTable={(item) => create.mutate(item)}
                        creating={create.isPending}
                        onToggleActive={(table) => toggle.mutate(table)}
                        toggling={toggle.isPending}
                    />
                    {editing && offPlan.length > 0 && (
                        <section aria-label="Столи поза схемою" className="flex flex-col gap-2">
                            <h2 className="text-sm font-semibold text-ink">
                                Столи поза схемою: {offPlan.length}
                            </h2>
                            <p className="text-xs text-ink-muted">
                                Клацніть на схемі, куди поставити стіл, і натисніть «Поставити».
                            </p>
                            <ul className="flex flex-col gap-1">
                                {offPlan.map((table) => (
                                    <li
                                        key={table.id}
                                        className="flex items-center justify-between gap-2 text-sm"
                                    >
                                        <span className="min-w-0 truncate">
                                            <span className="font-mono">{table.code}</span> ·{' '}
                                            {table.label_uk}
                                            {!table.is_active && ' (вимкнений)'}
                                        </span>
                                        <Button
                                            size="sm"
                                            variant="outline"
                                            onClick={() => place(table)}
                                        >
                                            Поставити
                                        </Button>
                                    </li>
                                ))}
                            </ul>
                        </section>
                    )}
                </aside>
            </div>
        </Page>
    );
}

function Page({
    live,
    status,
    children,
}: {
    live: boolean;
    status?: ReactNode;
    children: ReactNode;
}) {
    return (
        <div className="flex h-dvh flex-col bg-canvas text-ink">
            <header className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-line bg-surface px-4 py-3">
                <Link
                    to="/control-panel"
                    className="inline-flex min-h-11 items-center gap-1 text-sm text-ink-muted hover:text-ink md:min-h-0"
                >
                    <ArrowLeft size={16} aria-hidden="true" />
                    Панель керування
                </Link>
                <h1 className="text-lg font-semibold">Схема залу</h1>
                <span className="text-xs text-ink-muted">
                    {live
                        ? 'Хто за столом — оновлюється одразу'
                        : 'Хто за столом — оновлюється раз на 30 с'}
                </span>
                {status && <span className="ml-auto text-xs text-ink-muted">{status}</span>}
            </header>
            {children}
        </div>
    );
}

function SavedLine({ doc, draft }: { doc: HallDocument; draft: Draft | null }) {
    if (draft && draft.changes > 0) {
        return <>Не збережено: змін {draft.changes}</>;
    }
    if (!doc.updated_at) return <>Версія {doc.version}</>;
    return (
        <>
            Збережено {kyivDayClock(doc.updated_at)}
            {doc.updated_by_name ? ` · ${doc.updated_by_name}` : ''} · версія {doc.version}
        </>
    );
}

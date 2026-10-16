import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, Maximize, Minus, Plus, UserPlus } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import { ApiError } from '@/api/client';
import { directorApi, type LiveAttendanceRow } from '@/api/director.api';
import {
    personnelApi,
    type PersonnelBoard as Board,
    type PersonnelItem,
} from '@/api/personnel.api';
import { personnelKeys } from '@/api/queryKeys';
import { Button, FullScreenLoader, Skeleton } from '@/components/ui';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import { resolveAttendanceStatus } from '@/features/control-panel/sections/director.utils';
import { kyivDayClock } from '@/features/control-panel/sections/production/kyivClock';
import HallCanvas from '@/features/hall/HallCanvas';
import {
    bounds,
    fitView,
    GRID,
    restack,
    SNAP,
    zoomAbout,
    type HallView,
} from '@/features/hall/hallCodes';
import { useStaffQuery } from '@/features/staff/api/staffQueries';
import { useSpecLabels } from '@/features/staff/useSpecLabels';
import { stationErrorText } from '@/features/stations/stationErrors';
import { usePersistentState } from '@/hooks/usePersistentState';
import { todayKyivISO } from '@/lib/date';
import { rankOf, SUPERVISOR_RANK } from '@/lib/roles';
import BoardItemView from './BoardItemView';
import { createAutosave, type SaveStatus } from './boardAutosave';
import PersonnelInspector from './PersonnelInspector';
import PersonnelPicker from './PersonnelPicker';
import {
    attendanceLine,
    firstPlaceIn,
    frameCounts,
    makeFrame,
    makeTable,
    makeText,
    pickerGroups,
    placePerson,
    SIZES,
} from './personnelCodes';

/** The server's own refusal (`personnel.BOARD_REFUSAL`), said before a request is made. */
export const BOARD_REFUSAL =
    'Дошку розподілу персоналу відкривають лише керівник зміни, директор і програміст.';

const CANVAS_LABEL =
    'Дошка розподілу персоналу. Стрілки пересувають вибране, Delete прибирає його з дошки, Escape знімає вибір.';

const NO_ITEMS: PersonnelItem[] = [];

/** How often today's marks are read again while the board is open. */
const ATTENDANCE_POLL_MS = 60_000;

const NO_MARKS: LiveAttendanceRow[] = [];

/** Where the camera starts on an empty board: the first cell in the corner. */
const START_VIEW: HallView = { x: -GRID, y: -GRID, scale: 1 };

interface BoardProps {
    /** Inside the control panel: no top bar, the canvas sized to the panel. */
    embedded?: boolean;
    /** «Відкрити картку» handled by the panel rather than by a page change. */
    onOpenCard?: (workerId: number) => void;
}

/** The board as it stands on this screen, and the version it was drawn over. */
interface Draft {
    base: number;
    items: PersonnelItem[];
}

/**
 * «Розподіл персоналу» («И-6»): the plant's people arranged on one board —
 * cards with a face and a post, notes, tables — by whoever runs the plant.
 *
 * Rank 5 and up: «Керівник зміни», «Директор», «Програміст» (the owner's
 * answer of 07.10.2026). The server refuses everybody else with the same
 * sentence this page says first.
 *
 * Always arrangeable, unlike the hall: the board has no «edit» mode to enter,
 * and it saves itself (`boardAutosave`). While nothing waits to be saved, the
 * screen shows the server's board — so a board somebody else saved arrives by
 * itself on the next poll. A save over a newer board is refused with the
 * saver's name, and nothing more is sent until the newer one is loaded.
 *
 * Two homes since «И-6e» (16.10.2026): the section «Розподіл» of the control
 * panel (`embedded` — the panel's chrome stands around it, so the page's own
 * top bar and its link back are not drawn), and its own route `/personnel`
 * for a link straight to it.
 */
export default function PersonnelBoard({ embedded = false, onOpenCard }: BoardProps = {}) {
    const { isLoading, isReady, rank, role, permissions } =
        useManagementSession('access_control_panel');

    if (isLoading || !isReady) return embedded ? <Skeleton lines={8} /> : <FullScreenLoader />;
    if (rankOf(rank, role) < SUPERVISOR_RANK) {
        return (
            <Page embedded={embedded}>
                <p role="alert" className="m-0 p-4 text-sm text-ink">
                    {BOARD_REFUSAL}
                </p>
            </Page>
        );
    }
    // Rank 5 and up hold the roster's right by the bundle rule; a custom bundle
    // without it gets the board without the marks rather than a 403 a minute.
    return (
        <BoardScreen
            seesAttendance={permissions.includes('view_all_logs')}
            embedded={embedded}
            {...(onOpenCard && { onOpenCard })}
        />
    );
}

function BoardScreen({
    seesAttendance,
    embedded,
    onOpenCard,
}: {
    seesAttendance: boolean;
    embedded: boolean;
    onOpenCard?: (workerId: number) => void;
}) {
    const queryClient = useQueryClient();
    const board = useQuery({
        queryKey: personnelKeys.board(),
        queryFn: () => personnelApi.getBoard(),
        refetchInterval: 30_000,
    });
    const roster = useStaffQuery();
    const postLabel = useSpecLabels();
    // The roster's own «Показати чернетки», read and never written here: a
    // draft mark reads on the board exactly as it reads on «Персонал та явка».
    const [showDrafts] = usePersistentState<boolean>('director_show_drafts', false);
    const day = todayKyivISO();
    const marks = useQuery({
        queryKey: personnelKeys.attendance(day, showDrafts),
        queryFn: () => directorApi.getLiveAttendance(day, showDrafts),
        enabled: seesAttendance,
        refetchInterval: ATTENDANCE_POLL_MS,
    });

    const [draft, setDraft] = useState<Draft | null>(null);
    const [status, setStatus] = useState<SaveStatus>({ kind: 'clean' });
    const [selectedId, setSelectedId] = useState<string | null>(null);
    const [picking, setPicking] = useState(false);
    const [query, setQuery] = useState('');
    const [point, setPoint] = useState<{ x: number; y: number } | null>(null);
    // `null` until the person moves the camera or the board: until then the
    // camera shows the whole board in whatever space the frame has.
    const [camera, setCamera] = useState<HallView | null>(null);
    const [frame, setFrame] = useState({ width: 800, height: 600 });

    const frameRef = useRef<HTMLDivElement>(null);

    const [autosave] = useState(() =>
        createAutosave({
            save: (version, items) => personnelApi.saveBoard(version, items),
            onSaved: (saved) => {
                queryClient.setQueryData(personnelKeys.board(), saved);
                // The screen keeps its own list: the server's cleaned copy
                // would take a trailing space from under a cursor mid-word.
                setDraft((current) => (current ? { ...current, base: saved.version } : current));
            },
            onStatus: setStatus,
            isStale: (error) => error instanceof ApiError && error.code === 'stale_version',
        }),
    );

    // A hidden tab, and leaving the page, send whatever waits.
    useEffect(() => {
        const onHide = () => {
            if (document.visibilityState === 'hidden') autosave.flush();
        };
        document.addEventListener('visibilitychange', onHide);
        return () => {
            document.removeEventListener('visibilitychange', onHide);
            autosave.flush();
        };
    }, [autosave]);

    // Closing the tab while a change is unsaved asks the browser to ask.
    const unsaved = status.kind === 'saving' || status.kind === 'failed';
    useEffect(() => {
        if (!unsaved) return;
        const warn = (event: BeforeUnloadEvent) => event.preventDefault();
        window.addEventListener('beforeunload', warn);
        return () => window.removeEventListener('beforeunload', warn);
    }, [unsaved]);

    const doc = board.data;
    // Nothing waiting and a newer board on the server: that board is the one shown.
    const showServer = !draft || (!!doc && doc.version > draft.base && status.kind === 'clean');
    const items = useMemo(
        () => (!showServer && draft ? draft.items : (doc?.items ?? NO_ITEMS)),
        [showServer, draft, doc],
    );
    const base = !showServer && draft ? draft.base : (doc?.version ?? 0);

    // The frame's size, measured as it changes: the fit and «+» / «−» work in it.
    const hasDoc = doc !== undefined;
    useEffect(() => {
        const element = frameRef.current;
        if (!element || typeof ResizeObserver === 'undefined') return;
        const observer = new ResizeObserver((entries) => {
            const box = entries[0]?.contentRect;
            if (box && box.width > 0 && box.height > 0) {
                setFrame({ width: box.width, height: box.height });
            }
        });
        observer.observe(element);
        return () => observer.disconnect();
    }, [hasDoc]);

    const view =
        camera ??
        (items.length > 0 ? fitView(bounds(items), frame.width, frame.height) : START_VIEW);

    const rosterById = useMemo(
        () => new Map<number, StaffMember>((roster.data ?? []).map((w) => [w.id, w])),
        [roster.data],
    );
    const groups = useMemo(
        () => pickerGroups(roster.data ?? [], items, postLabel, query),
        [roster.data, items, postLabel, query],
    );
    const marksById = useMemo(
        () =>
            new Map<number, LiveAttendanceRow>(
                (marks.data ?? NO_MARKS).map((row) => [row.worker_id, row]),
            ),
        [marks.data],
    );
    const counts = useMemo(() => frameCounts(items), [items]);
    const selected = items.find((item) => item.id === selectedId) ?? null;
    const memberOf = (item: PersonnelItem) =>
        typeof item.payload.worker_id === 'number'
            ? rosterById.get(item.payload.worker_id)
            : undefined;

    const change = (next: (current: PersonnelItem[]) => PersonnelItem[]) => {
        const updated = next(items);
        // The first change pins the camera where it is: a board that re-fitted
        // itself around every card moved would jump under the hand moving it.
        if (!camera) setCamera(view);
        setDraft({ base, items: updated });
        autosave.change(updated, base);
    };
    const lineOf = (item: PersonnelItem, member: StaffMember | undefined) => {
        if (item.kind !== 'person' || !member || !marks.isSuccess) return undefined;
        return attendanceLine(
            resolveAttendanceStatus(marksById.get(member.id)),
            member.is_management === true,
        );
    };

    /** A frame picked is where the next card goes: its first place, under its name. */
    const select = (id: string | null) => {
        setSelectedId(id);
        const frameItem = id ? items.find((item) => item.id === id) : undefined;
        if (frameItem?.kind === 'frame') setPoint(firstPlaceIn(frameItem));
    };

    const patch = (item: PersonnelItem) =>
        change((current) => current.map((existing) => (existing.id === item.id ? item : existing)));
    const remove = (id: string) => {
        change((current) => current.filter((item) => item.id !== id));
        setSelectedId(null);
    };

    /** Where the next thing goes: the last click on the floor, or the middle of the view. */
    const target = () => {
        if (point) return point;
        return {
            x: view.x + frame.width / 2 / view.scale,
            y: view.y + frame.height / 2 / view.scale,
        };
    };

    const addPerson = (worker: StaffMember) => {
        const at = target();
        const card = placePerson(worker.id, at.x, at.y, items);
        change((current) => [...current, card]);
        setSelectedId(card.id);
        // The next person lands under this one: a brigade is placed as a column.
        setPoint({ x: at.x, y: at.y + SIZES.person.h + SNAP });
    };
    const addDrawn = (make: typeof makeText) => {
        const at = target();
        const made = make(at.x, at.y, items);
        change((current) => [...current, made]);
        setPicking(false);
        setSelectedId(made.id);
        // A new frame is where the brigade goes next.
        if (made.kind === 'frame') setPoint(firstPlaceIn(made));
    };

    const reloadNewer = async () => {
        const { data: fresh } = await board.refetch();
        if (!fresh) return;
        setDraft(null);
        setSelectedId(null);
        autosave.load(fresh);
    };

    const closePanel = () => {
        setPicking(false);
        setSelectedId(null);
        autosave.flush();
    };

    const zoom = (factor: number) => setCamera(zoomAbout(view, factor, frame.width, frame.height));
    const fitAll = () => setCamera(fitView(bounds(items), frame.width, frame.height));

    if (board.isError && !doc) {
        return (
            <Page embedded={embedded}>
                <div
                    role="alert"
                    className="flex flex-col items-start gap-3 p-4 text-sm text-danger"
                >
                    {stationErrorText(board.error)}
                    <Button size="sm" variant="secondary" onClick={() => void board.refetch()}>
                        Завантажити ще раз
                    </Button>
                </div>
            </Page>
        );
    }
    if (!doc) {
        return (
            <Page embedded={embedded}>
                <div className="p-4">
                    <Skeleton lines={8} />
                </div>
            </Page>
        );
    }

    const stale = status.kind === 'stale';
    const panel: ReactNode = picking ? (
        <PersonnelPicker
            groups={groups}
            query={query}
            onQuery={setQuery}
            onPick={addPerson}
            onDone={closePanel}
            loading={roster.isLoading}
            failure={roster.isError ? stationErrorText(roster.error) : null}
        />
    ) : selected ? (
        <PersonnelInspector
            item={selected}
            member={memberOf(selected)}
            rosterLoaded={roster.isSuccess}
            postLabel={postLabel}
            onPatch={patch}
            onRemove={remove}
            onRestack={(id, where) => change((current) => restack(current, id, where))}
            onDone={closePanel}
            {...(onOpenCard && { onOpenCard })}
        />
    ) : null;

    const saveLine = <SaveLine status={status} doc={doc} onRetry={() => autosave.flush()} />;
    return (
        <Page embedded={embedded} status={embedded ? undefined : saveLine}>
            <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2">
                <Button
                    size="sm"
                    disabled={stale}
                    onClick={() => {
                        setSelectedId(null);
                        setPicking(true);
                    }}
                >
                    <UserPlus size={16} aria-hidden="true" />
                    Додати людину
                </Button>
                <Button
                    size="sm"
                    variant="outline"
                    disabled={stale}
                    onClick={() => addDrawn(makeText)}
                >
                    Текст
                </Button>
                <Button
                    size="sm"
                    variant="outline"
                    disabled={stale}
                    onClick={() => addDrawn(makeTable)}
                >
                    Таблиця
                </Button>
                <Button
                    size="sm"
                    variant="outline"
                    disabled={stale}
                    onClick={() => addDrawn(makeFrame)}
                >
                    Рамка
                </Button>
                {marks.isError && (
                    <span className="text-xs text-danger">
                        Явку на сьогодні не прочитано: {stationErrorText(marks.error)}
                    </span>
                )}
                {/* No top bar inside the panel: what the server holds is said
                    at the end of the tools instead. */}
                {embedded && <span className="ml-auto text-xs text-ink-muted">{saveLine}</span>}
            </div>

            {stale && (
                <div
                    role="alert"
                    className="flex flex-wrap items-center gap-3 border-b border-line bg-surface px-4 py-2 text-sm"
                >
                    <span className="text-danger">{stationErrorText(status.error)}</span>
                    <Button size="sm" variant="secondary" onClick={() => void reloadNewer()}>
                        Завантажити нову версію
                    </Button>
                    <span className="text-ink-muted">
                        Ваші зміни після останнього збереження зникнуть.
                    </span>
                </div>
            )}

            <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
                <div
                    ref={frameRef}
                    className="relative min-h-[55dvh] flex-1 overflow-hidden lg:min-h-0"
                >
                    <HallCanvas<PersonnelItem>
                        items={items}
                        selectedId={selectedId}
                        editable={!stale}
                        view={view}
                        onView={setCamera}
                        onSelect={select}
                        onChange={patch}
                        onPoint={(x, y) => setPoint({ x, y })}
                        onRemove={remove}
                        renderItem={(item) => {
                            const member = memberOf(item);
                            return (
                                <BoardItemView
                                    item={item}
                                    member={member}
                                    rosterLoaded={roster.isSuccess}
                                    postLabel={postLabel}
                                    attendance={lineOf(item, member)}
                                    count={counts.get(item.id)}
                                />
                            );
                        }}
                        label={CANVAS_LABEL}
                        idPrefix="canvas-personnel"
                    />
                    {items.length === 0 && (
                        <p className="pointer-events-none absolute inset-x-4 top-1/3 m-0 text-center text-sm text-ink-muted">
                            На дошці ще нікого. «Додати людину» — перша картка.
                        </p>
                    )}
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
                            aria-label="Показати всю дошку"
                            onClick={fitAll}
                        >
                            <Maximize size={18} aria-hidden="true" />
                        </Button>
                    </div>
                </div>

                {/* Under the plan on a phone, beside it from `lg`: the card stays in
                    sight and draggable while its words are edited. With nothing
                    to show, a phone gives the whole height to the plan. */}
                <aside
                    className={`${panel ? 'flex' : 'hidden lg:flex'} max-h-[45dvh] w-full flex-col gap-6 overflow-y-auto border-t border-line bg-surface p-4 lg:max-h-none lg:w-80 lg:border-l lg:border-t-0`}
                >
                    {panel ?? (
                        <p className="m-0 text-sm text-ink-muted">
                            Клацніть на порожньому місці або на рамці — туди стане наступна картка.
                            Тягніть картку, щоб пересунути, квадрат у куті — щоб змінити розмір.
                            Рамка рахує людей, чиї картки стоять у ній. Стрілки пересувають вибране,
                            Delete прибирає його з дошки. Дошка зберігається сама.
                        </p>
                    )}
                </aside>
            </div>
        </Page>
    );
}

/**
 * The board's frame. On its own route, the whole screen under a top bar with
 * the way back to the panel and the save line. Inside the panel («И-6e»), a
 * box filling what the panel's chrome leaves of the screen: the top bar (57px
 * from `md`; ≈ 124px below it, with the role line and the section strip) and
 * the content padding (32px, 48px from `lg`) — 6rem, 10rem and 7rem leave a
 * few pixels to spare. Below `lg` the plan and the inspector stack, so the box
 * only starts at that height and grows with the inspector, as the page does.
 */
function Page({
    status,
    embedded = false,
    children,
}: {
    status?: ReactNode;
    embedded?: boolean;
    children: ReactNode;
}) {
    if (embedded) {
        return (
            <div className="flex min-h-[calc(100dvh-10rem)] flex-col overflow-hidden rounded-lg border border-line bg-canvas text-ink md:min-h-[calc(100dvh-6rem)] lg:h-[calc(100dvh-7rem)] lg:min-h-[28rem]">
                {children}
            </div>
        );
    }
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
                <h1 className="text-lg font-semibold">Розподіл персоналу</h1>
                {status && <span className="ml-auto text-xs text-ink-muted">{status}</span>}
            </header>
            {children}
        </div>
    );
}

/** What the server holds, in words — never a toast. */
function SaveLine({
    status,
    doc,
    onRetry,
}: {
    status: SaveStatus;
    doc: Board;
    onRetry: () => void;
}) {
    switch (status.kind) {
        case 'saving':
            return <>Зберігаємо…</>;
        case 'failed':
            return (
                <span className="text-danger">
                    Не збережено: {stationErrorText(status.error)}{' '}
                    <button type="button" className="underline" onClick={onRetry}>
                        Спробувати ще раз
                    </button>
                </span>
            );
        case 'stale':
            return <span className="text-danger">Не збережено</span>;
        case 'clean':
            if (doc.version === 0 || !doc.updated_at) {
                return <>Зберігається сама після кожної зміни</>;
            }
            return (
                <>
                    Збережено {kyivDayClock(doc.updated_at)}
                    {doc.updated_by_name ? ` · ${doc.updated_by_name}` : ''}
                </>
            );
    }
}

import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { createPortal, flushSync } from 'react-dom';
import { Link } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, FileSpreadsheet, Maximize, Minus, Plus, Printer, UserPlus } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import { ApiError } from '@/api/client';
import { directorApi, type LiveAttendanceRow } from '@/api/director.api';
import {
    personnelApi,
    type PersonnelBoard as Board,
    type PersonnelItem,
} from '@/api/personnel.api';
import { personnelKeys } from '@/api/queryKeys';
import { Button, FullScreenLoader, Skeleton, useConfirm } from '@/components/ui';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import {
    resolveAttendanceStatus,
    shortenName,
} from '@/features/control-panel/sections/director.utils';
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
    cardsFromHall,
    dayLabel,
    dayWords,
    dropPerson,
    firstPlaceIn,
    fitAtMost,
    frameCounts,
    makeFrame,
    makeTable,
    makeText,
    pickerGroups,
    placePerson,
    rosterCounts,
    ruleChip,
    seatedAt,
    settleTable,
    SIZES,
    stripDays,
} from './personnelCodes';

/** The server's own refusal (`personnel.BOARD_REFUSAL`), said before a request is made. */
export const BOARD_REFUSAL =
    'Дошку розподілу персоналу відкривають лише керівник зміни, директор і програміст.';

/** Said as `/personnel` sends away somebody without the panel's right. */
export const ROUTE_REFUSAL = 'Розподіл персоналу відкривається з посади керівника зміни і вище';

const CANVAS_LABEL =
    'Дошка розподілу персоналу. Стрілки пересувають вибране, Delete прибирає його з дошки, Escape знімає вибір.';

const NO_ITEMS: PersonnelItem[] = [];

/** How often today's marks are read again while the board is open. */
const ATTENDANCE_POLL_MS = 60_000;

const NO_MARKS: LiveAttendanceRow[] = [];

/** Where the camera starts on an empty board: the first cell in the corner. */
const START_VIEW: HallView = { x: -GRID, y: -GRID, scale: 1 };

/*
 * «И-6f» — the board on an A4 sheet, landscape. The sheet's copy of the
 * canvas is 277 × 160 mm (the page less its 10 mm margins, a header line and
 * the legend); at 96 px an inch that is the box the camera is fitted to.
 */
const PRINT_WIDTH = 1047;
const PRINT_HEIGHT = 605;
const ignore = () => undefined;

/**
 * Only the sheet's copy prints: everything else under `body` (the app, the
 * panel around it, any dialog) is taken out of the layout, so the paper holds
 * one page. Black on white whatever the theme, since the shop floor's default
 * is the dark one and a printer has no dark paper.
 */
const PRINT_CSS = `
@media print {
  @page { size: A4 landscape; margin: 10mm; }
  html, body { background: #fff !important; height: auto !important; overflow: visible !important; }
  body > *:not(.personnel-print) { display: none !important; }
  .personnel-print {
    display: flex !important;
    color-scheme: light;
    --p-canvas: #ffffff; --p-surface: #ffffff; --p-surface-raised: #ffffff;
    --p-ink: #000000; --p-ink-muted: #333333; --p-ink-subtle: #555555;
    --p-line: #bbbbbb; --p-line-strong: #333333; --p-accent-text: #6b3d00;
  }
}
`;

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
    const { isLoading, isReady, rank, role, permissions } = useManagementSession(
        'access_control_panel',
        ROUTE_REFUSAL,
    );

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
        <DayBoard
            seesAttendance={permissions.includes('view_all_logs')}
            embedded={embedded}
            {...(onOpenCard && { onOpenCard })}
        />
    );
}

/**
 * The day on screen («И-6d»): «Типовий план» (`null`) or a date. Opens on
 * today — the day the floor is running on. Each day is its own document, so
 * the screen under the strip is mounted afresh for each: the autosave of the
 * day being left sends what waits for THAT day as it goes.
 */
function DayBoard(props: {
    seesAttendance: boolean;
    embedded: boolean;
    onOpenCard?: (workerId: number) => void;
}) {
    const [day, setDay] = useState<string | null>(() => todayKyivISO());
    return <BoardScreen key={day ?? 'default'} {...props} day={day} onDay={setDay} />;
}

function BoardScreen({
    seesAttendance,
    embedded,
    onOpenCard,
    day,
    onDay,
}: {
    seesAttendance: boolean;
    embedded: boolean;
    onOpenCard?: (workerId: number) => void;
    day: string | null;
    onDay: (day: string | null) => void;
}) {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const board = useQuery({
        queryKey: personnelKeys.board(day),
        queryFn: () => personnelApi.getBoard(day),
        refetchInterval: 30_000,
    });
    const days = useQuery({
        queryKey: personnelKeys.days(),
        queryFn: () => personnelApi.getDays(),
        refetchInterval: 60_000,
    });
    const tables = useQuery({
        queryKey: personnelKeys.tables(),
        queryFn: () => personnelApi.getTables(),
        staleTime: 60_000,
    });
    const roster = useStaffQuery();
    const postLabel = useSpecLabels();
    // The roster's own «Показати чернетки», read and never written here: a
    // draft mark reads on the board exactly as it reads on «Персонал та явка».
    const [showDrafts] = usePersistentState<boolean>('director_show_drafts', false);
    const today = todayKyivISO();
    // Today's marks belong on today's plan and on the default, which is what
    // today runs on until it has its own; on another day they would describe
    // a shift the plan is not about.
    const marks = useQuery({
        queryKey: personnelKeys.attendance(today, showDrafts),
        queryFn: () => directorApi.getLiveAttendance(today, showDrafts),
        enabled: seesAttendance && (day === null || day === today),
        refetchInterval: ATTENDANCE_POLL_MS,
    });
    /** What «Скинути день», «Зберегти як типовий» and «Взяти столи» did, in words. */
    const [note, setNote] = useState<{ text: string; failed: boolean } | null>(null);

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
    // «И-6f»: true from the browser's `beforeprint` to its `afterprint`, while
    // the sheet's own copy of the board is in the document.
    const [printing, setPrinting] = useState(false);

    const frameRef = useRef<HTMLDivElement>(null);

    const [autosave] = useState(() =>
        createAutosave({
            save: (version, items) => personnelApi.saveBoard(version, items, day),
            onSaved: (saved) => {
                queryClient.setQueryData(personnelKeys.board(day), saved);
                // A day's first save makes it a day of its own: its dot.
                if (saved.version === 1) {
                    void queryClient.invalidateQueries({ queryKey: personnelKeys.days() });
                }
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

    // The print dialog lays the page out right after `beforeprint`, so the
    // sheet's copy is committed synchronously; Ctrl+P takes the same road as
    // the button.
    useEffect(() => {
        const before = () => flushSync(() => setPrinting(true));
        const after = () => setPrinting(false);
        window.addEventListener('beforeprint', before);
        window.addEventListener('afterprint', after);
        return () => {
            window.removeEventListener('beforeprint', before);
            window.removeEventListener('afterprint', after);
        };
    }, []);

    const view =
        camera ?? (items.length > 0 ? fitAtMost(items, frame.width, frame.height) : START_VIEW);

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
    const seats = useMemo(() => seatedAt(items), [items]);
    const tablesById = useMemo(
        () => new Map((tables.data?.tables ?? []).map((table) => [table.id, table])),
        [tables.data],
    );
    const nameOf = (id: number) => {
        const member = rosterById.get(id);
        return member ? shortenName(member.full_name) : undefined;
    };
    const fromHall = useMemo(
        () => (tables.data ? cardsFromHall(tables.data.tables, items) : []),
        [tables.data, items],
    );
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

    // A person card let go may land on a table card or leave one («И-6d»);
    // every other change is the item as it now stands.
    // A table card changed in the inspector moves out the person cards it no
    // longer names.
    const patch = (item: PersonnelItem) =>
        change((current) =>
            item.kind === 'person'
                ? dropPerson(current, item)
                : item.kind === 'workplace'
                  ? settleTable(current, item)
                  : current.map((existing) => (existing.id === item.id ? item : existing)),
        );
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

    /** «Взяти столи з плану залу»: a card for every table on, where the hall puts it. */
    const takeHall = () => {
        if (fromHall.length === 0) return;
        const made = fromHall;
        change((current) => [...current, ...made]);
        setCamera(null);
        setNote({ text: `Додано столів: ${made.length}`, failed: false });
    };

    const freshDefault = () =>
        queryClient.fetchQuery({
            queryKey: personnelKeys.board(null),
            queryFn: () => personnelApi.getBoard(null),
            staleTime: 0,
        });

    /** «Скинути день до типового»: the day's items become the default's. */
    const resetDay = async () => {
        if (day === null) return;
        const yes = await confirm({
            title: `Скинути план на ${dayWords(day)} до типового?`,
            message:
                'Усе, що змінено на цей день, зникне: дошка не зберігає попередніх версій. Типовий план не зміниться.',
            confirmLabel: 'Скинути день',
            danger: true,
        });
        if (!yes) return;
        try {
            const fresh = await freshDefault();
            change(() => fresh.items);
            setSelectedId(null);
            setCamera(null);
            setNote({ text: `План на ${dayWords(day)} тепер такий, як типовий`, failed: false });
        } catch (error) {
            setNote({
                text: `Типовий план не прочитано: ${stationErrorText(error)}`,
                failed: true,
            });
        }
    };

    /** «Зберегти як типовий»: the default's items become this day's. */
    const promoteDay = async () => {
        if (day === null) return;
        const yes = await confirm({
            title: `Зробити план на ${dayWords(day)} типовим?`,
            message:
                'Типовий план заміниться цим, і його попередній вигляд не збережеться. Дні, що мають свій план, не зміняться.',
            confirmLabel: 'Зберегти як типовий',
            danger: true,
        });
        if (!yes) return;
        try {
            const fresh = await freshDefault();
            const saved = await personnelApi.saveBoard(fresh.version, items, null);
            queryClient.setQueryData(personnelKeys.board(null), saved);
            setNote({
                text: `Типовий план тепер такий, як план на ${dayWords(day)}`,
                failed: false,
            });
        } catch (error) {
            setNote({
                text: `Типовий план не збережено: ${stationErrorText(error)}`,
                failed: true,
            });
        }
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
            counts={rosterCounts(roster.data ?? [], items)}
            seatLabel={(seat) =>
                `за столом «${tablesById.get(seat.payload.workplace_id ?? -1)?.label_uk ?? '…'}»`
            }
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
            tables={tables.data}
            roster={roster.data ?? []}
            seats={seats}
        />
    ) : null;

    const renderItem = (item: PersonnelItem) => {
        const member = memberOf(item);
        return (
            <BoardItemView
                item={item}
                member={member}
                rosterLoaded={roster.isSuccess}
                postLabel={postLabel}
                attendance={lineOf(item, member)}
                count={counts.get(item.id)}
                table={
                    item.kind === 'workplace'
                        ? tablesById.get(item.payload.workplace_id ?? -1)
                        : undefined
                }
                tablesLoaded={tables.isSuccess}
                chip={item.kind === 'workplace' ? ruleChip(item, nameOf, postLabel) : undefined}
            />
        );
    };

    const saveLine = <SaveLine status={status} doc={doc} onRetry={() => autosave.flush()} />;
    return (
        <Page embedded={embedded} status={embedded ? undefined : saveLine}>
            <style>{PRINT_CSS}</style>
            {printing &&
                createPortal(
                    <PrintSheet
                        title={day === null ? 'Типовий план' : `План на ${dayWords(day)}`}
                        counts={roster.isSuccess ? rosterCounts(roster.data, items) : null}
                        canvas={
                            <HallCanvas<PersonnelItem>
                                items={items}
                                selectedId={null}
                                editable={false}
                                view={
                                    items.length > 0
                                        ? fitView(bounds(items), PRINT_WIDTH, PRINT_HEIGHT)
                                        : START_VIEW
                                }
                                onView={ignore}
                                onSelect={ignore}
                                onChange={ignore}
                                onPoint={ignore}
                                onRemove={ignore}
                                renderItem={renderItem}
                                label={CANVAS_LABEL}
                                idPrefix="print-personnel"
                            />
                        }
                    />,
                    document.body,
                )}
            {/* «И-6d»: which plan is on screen. A dot marks a day with a plan
                of its own; every other day runs on «Типовий план». */}
            <nav
                aria-label="День плану"
                className="flex flex-wrap items-center gap-1 border-b border-line px-4 py-2"
            >
                <DayButton active={day === null} onClick={() => onDay(null)}>
                    Типовий план
                </DayButton>
                {stripDays(today).map((date) => {
                    const own = days.data?.includes(date) === true;
                    const words = dayLabel(date, today);
                    return (
                        <DayButton
                            key={date}
                            active={day === date}
                            onClick={() => onDay(date)}
                            // Named whole: a separate hidden «, має свій план»
                            // was read with a space before its comma.
                            {...(own && { label: `${words}, має свій план` })}
                        >
                            {words}
                            {own && (
                                <span
                                    aria-hidden="true"
                                    data-testid="own-plan-dot"
                                    // On the pressed day the button is the
                                    // accent itself: the dot takes its ink.
                                    className={`h-1.5 w-1.5 shrink-0 rounded-full ${day === date ? 'bg-on-accent' : 'bg-accent'}`}
                                />
                            )}
                        </DayButton>
                    );
                })}
                <label className="ml-1 flex items-center gap-2 text-xs text-ink-muted">
                    Інший день
                    <input
                        type="date"
                        value={day ?? ''}
                        onChange={(e) => {
                            if (e.target.value) onDay(e.target.value);
                        }}
                        className="min-h-11 rounded-md border border-line bg-surface px-2 text-sm text-ink md:min-h-8"
                    />
                </label>
                {day !== null && (
                    <span className="ml-auto flex flex-wrap gap-2">
                        <Button
                            size="sm"
                            variant="outline"
                            disabled={stale || doc.from_default === true || doc.version === 0}
                            title={
                                doc.from_default
                                    ? 'Цей день і так іде за типовим планом'
                                    : undefined
                            }
                            onClick={() => void resetDay()}
                        >
                            Скинути день до типового
                        </Button>
                        <Button
                            size="sm"
                            variant="outline"
                            disabled={stale}
                            onClick={() => void promoteDay()}
                        >
                            Зберегти як типовий
                        </Button>
                    </span>
                )}
            </nav>
            {note && (
                <p
                    role={note.failed ? 'alert' : 'status'}
                    className={`m-0 border-b border-line px-4 py-2 text-sm ${note.failed ? 'text-danger' : 'text-ink-muted'}`}
                >
                    {note.text}
                </p>
            )}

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
                <Button
                    size="sm"
                    variant="outline"
                    disabled={stale || fromHall.length === 0}
                    title={
                        tables.data && fromHall.length === 0
                            ? 'Усі ввімкнені столи вже на дошці'
                            : undefined
                    }
                    onClick={takeHall}
                >
                    Взяти столи з плану залу
                </Button>
                {/* «И-6f»: the plan on paper (the browser's dialog also saves
                    it as PDF) and as the managers' workbook. */}
                <Button size="sm" variant="outline" onClick={() => window.print()}>
                    <Printer size={16} aria-hidden="true" />
                    Друкувати
                </Button>
                <Button
                    size="sm"
                    variant="outline"
                    title="План, люди без стола і вільні столи — три аркуші"
                    onClick={() => {
                        autosave.flush();
                        window.open(personnelApi.exportUrl(day), '_blank', 'noopener');
                    }}
                >
                    <FileSpreadsheet size={16} aria-hidden="true" />
                    Завантажити Excel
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
                    {/* Pinned to the frame's four sides: inside the panel below
                        `lg` the frame has only a minimum height, so a canvas
                        sized `h-full` resolved to the SVG's default 150px and
                        the cards fell out of sight under it. */}
                    <div data-testid="board-canvas-box" className="absolute inset-0">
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
                            renderItem={renderItem}
                            label={CANVAS_LABEL}
                            idPrefix="canvas-personnel"
                        />
                    </div>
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
                            Рамка рахує людей, чиї картки стоять у ній. Картка людини, кинута на
                            стіл, закріплює стіл за нею; станція тоді пускає лише її. Стрілки
                            пересувають вибране, Delete прибирає його з дошки. Дошка зберігається
                            сама.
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
            if (doc.from_default) {
                return <>Цей день іде за типовим планом — перша зміна збереже його окремо</>;
            }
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

/** One day on the strip: pressed while it is the plan on screen. */
function DayButton({
    active,
    onClick,
    label,
    children,
}: {
    active: boolean;
    onClick: () => void;
    /** The name read aloud, when the drawn words alone do not carry it. */
    label?: string;
    children: ReactNode;
}) {
    return (
        <button
            type="button"
            aria-pressed={active}
            aria-label={label}
            onClick={onClick}
            className={`inline-flex min-h-11 items-center gap-1.5 rounded-md px-3 text-sm md:min-h-8 ${
                active
                    ? 'bg-accent font-semibold text-on-accent'
                    : 'text-ink-muted hover:bg-surface-hover hover:text-ink'
            }`}
        >
            {children}
        </button>
    );
}

/** The sheet the print dialog lays out: the day, the counts, the board, the legend. */
function PrintSheet({
    title,
    counts,
    canvas,
}: {
    title: string;
    counts: { placed: number; total: number; without: number } | null;
    canvas: ReactNode;
}) {
    return (
        <div className="personnel-print hidden w-[277mm] flex-col gap-2 bg-canvas text-ink">
            <p className="m-0 flex items-baseline justify-between gap-4 text-sm">
                <span className="font-semibold">Розподіл персоналу — {title}</span>
                {counts && (
                    <span className="text-ink-muted">
                        {`Розставлено ${counts.placed} з ${counts.total}; без стола: ${counts.without}`}
                    </span>
                )}
            </p>
            <div className="h-[160mm] w-[277mm] overflow-hidden border border-line">{canvas}</div>
            <ul className="m-0 flex list-none flex-wrap gap-x-5 gap-y-1 p-0 text-xs text-ink-muted">
                <LegendEntry swatch="rounded-md border border-line-strong">
                    Людина: ім'я, посада, сьогоднішня відмітка
                </LegendEntry>
                <LegendEntry swatch="rounded-md border-2 border-line-strong">
                    Стіл: «Закріплено» — хто сідає, «Лише» — посади, «Будь-хто» — відкритий
                </LegendEntry>
                <LegendEntry swatch="rounded-md border-2 border-dashed border-line">
                    Стіл вимкнено
                </LegendEntry>
                <LegendEntry swatch="rounded-md border-2 border-dashed border-line-strong">
                    Рамка: зона і скільки людей у ній
                </LegendEntry>
                <LegendEntry swatch="rounded-sm border border-dashed border-line">
                    Текст
                </LegendEntry>
                <LegendEntry swatch="rounded-sm border border-line">Таблиця</LegendEntry>
            </ul>
        </div>
    );
}

function LegendEntry({ swatch, children }: { swatch: string; children: ReactNode }) {
    return (
        <li className="flex items-center gap-1.5">
            <span aria-hidden="true" className={`inline-block h-3 w-5 shrink-0 ${swatch}`} />
            {children}
        </li>
    );
}

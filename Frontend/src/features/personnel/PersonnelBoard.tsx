import {
    useEffect,
    useMemo,
    useRef,
    useState,
    type Dispatch,
    type KeyboardEvent,
    type ReactNode,
    type SetStateAction,
} from 'react';
import { createPortal, flushSync } from 'react-dom';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
    ArrowLeft,
    Eraser,
    FileSpreadsheet,
    Maximize,
    Minus,
    Plus,
    Printer,
    UserPlus,
} from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import { ApiError } from '@/api/client';
import { directorApi, type LiveAttendanceRow } from '@/api/director.api';
import { doorApi } from '@/api/door.api';
import {
    personnelApi,
    type BoardTable,
    type PersonnelBoard as Board,
    type PersonnelItem,
} from '@/api/personnel.api';
import {
    productionApi,
    type FixtureKind,
    type HallDocument,
    type HallItem,
    type HallItemKind,
} from '@/api/production.api';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { doorKeys, personnelKeys } from '@/api/queryKeys';
import {
    Button,
    DateField,
    FullScreenLoader,
    LoadFailed,
    Skeleton,
    useConfirm,
} from '@/components/ui';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import {
    resolveAttendanceStatus,
    shortenName,
} from '@/features/control-panel/sections/director.utils';
import { doorLine } from '@/features/control-panel/sections/door/doorLine';
import { kyivDayClock } from '@/features/control-panel/sections/production/kyivClock';
import HallCanvas, { SCALE_NOTE, type TableChip } from '@/features/hall/HallCanvas';
import {
    ADDABLE,
    bounds,
    fitView,
    GRID,
    makeItem,
    placeTable,
    restack,
    SNAP,
    tablesOffPlan,
    takenCodes,
    tintVar,
    tintWash,
    zoneAt,
    zoneColorAt,
    zoomAbout,
    type Box,
    type CanvasItem,
    type HallView,
} from '@/features/hall/hallCodes';
import { useStaffQuery } from '@/features/staff/api/staffQueries';
import { useSpecLabels } from '@/features/staff/useSpecLabels';
import { stationErrorText } from '@/features/stations/stationErrors';
import { usePersistentState } from '@/hooks/usePersistentState';
import { useMotionAllowed } from '@/hooks/useMotionAllowed';
import { todayKyivISO } from '@/lib/date';
import { plural } from '@/lib/plural';
import { rankOf, SUPERVISOR_RANK } from '@/lib/roles';
import BoardItemView from './BoardItemView';
import { createAutosave, type SaveStatus } from './boardAutosave';
import PersonnelInspector from './PersonnelInspector';
import PersonnelPicker from './PersonnelPicker';
import {
    attendanceLine,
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
    printDayWords,
    rosterCounts,
    ruleChip,
    seatedAt,
    settleTable,
    SIZES,
    stripDays,
} from './personnelCodes';
import {
    BOARD_MODE_KEY,
    clearedCard,
    DRAFT_DROPPED,
    hallTables,
    mintedLine,
    modeFromAddress,
    offSchemeLine,
    keepScheme,
    keptScheme,
    overScheme,
    paperTables,
    printPages,
    restoredDraft,
    seededLine,
    toStored,
    type PrintChoice,
    type PrintPage,
    type BoardMode,
    type KeptScheme,
} from './schemeCodes';

/** The server's own refusal (`personnel.BOARD_REFUSAL`), said before a request is made. */
export const BOARD_REFUSAL =
    'Дошку розподілу персоналу відкривають лише керівник зміни, директор і програміст.';

/** Said as `/personnel` sends away somebody without the panel's right. */
export const ROUTE_REFUSAL = 'Розподіл персоналу відкривається з посади керівника зміни і вище';

/** «Я-2»: why «Схема» is greyed out — said on the screen, not only in a tooltip. */
export const SCHEME_LOCKED = 'Схему залу змінює керівник зміни і вище';

const CANVAS_LABEL =
    'Дошка розподілу персоналу. Стрілки пересувають вибране, Delete прибирає його з дошки, Escape знімає вибір.';

const SCHEME_LABEL =
    'Схема залу. Стрілки пересувають вибране на пів клітинки, з Shift — на клітинку, Escape знімає вибір.';

const NO_ITEMS: PersonnelItem[] = [];
const NO_HALL: HallItem[] = [];
const NO_TABLES: BoardTable[] = [];

/** How often today's marks are read again while the board is open. */
const ATTENDANCE_POLL_MS = 60_000;

const NO_MARKS: LiveAttendanceRow[] = [];

/** Where the camera starts on an empty board: the first cell in the corner. */
const START_VIEW: HallView = { x: -GRID, y: -GRID, scale: 1 };

/*
 * «И-6f» — the board on an A4 sheet, landscape. The sheet's copy of the
 * canvas is 277 × 150 mm (the page less its 10 mm margins, a header line and
 * the legend's two lines, «Я-6»); at 96 px an inch that is the box the camera
 * is fitted to.
 */
const PRINT_WIDTH = 1047;
const PRINT_HEIGHT = 567;
const ignore = () => undefined;

/**
 * Only the sheet's copy prints: everything else under `body` (the app, the
 * panel around it, any dialog) is taken out of the layout, so the paper holds
 * the sheet's pages and nothing else. The colours — black on white with the
 * zone tints kept — are tokens, set for `.personnel-print` in `index.css`.
 */
const PRINT_CSS = `
@media print {
  @page { size: A4 landscape; margin: 10mm; }
  html, body { background: white !important; height: auto !important; overflow: visible !important; }
  body > *:not(.personnel-print) { display: none !important; }
  .personnel-print { display: block !important; }
  .personnel-print-page { break-after: page; page-break-after: always; }
  .personnel-print-page:last-child { break-after: auto; page-break-after: auto; }
}
`;

interface BoardProps {
    /** Inside the control panel: no top bar, the canvas sized to the panel. */
    embedded?: boolean;
    /** «Відкрити картку» handled by the panel rather than by a page change. */
    onOpenCard?: (workerId: number) => void;
    /**
     * «Я-2»: the mode the section opens in when the panel was asked for it
     * (`/control-panel?mode=scheme`); otherwise the address, then the mode
     * this person left it in.
     */
    initialMode?: BoardMode;
}

/** The board as it stands on this screen, and the version it was drawn over. */
interface Draft {
    base: number;
    items: PersonnelItem[];
}

/** The scheme being drawn («Я-2»), the hall version it was taken from, and the edits since. */
type SchemeDraft = KeptScheme;

/**
 * «Розподіл персоналу» («И-6»): the plant's people arranged on one board —
 * cards with a face and a post, notes, tables — by whoever runs the plant.
 *
 * Rank 5 and up: «Керівник зміни», «Директор», «Програміст» (the owner's
 * answer of 07.10.2026). The server refuses everybody else with the same
 * sentence this page says first.
 *
 * Always arrangeable: the board has no «edit» mode to enter, and it saves
 * itself (`boardAutosave`). While nothing waits to be saved, the screen shows
 * the server's board — so a board somebody else saved arrives by itself on
 * the next poll. A save over a newer board is refused with the saver's name,
 * and nothing more is sent until the newer one is loaded.
 *
 * Since «Я» (17.10.2026) the hall's scheme lies under every plan, and the
 * section has two modes: «Люди» seats people over the locked scheme — every
 * table on it is a card — and «Схема» draws the hall itself, with its own
 * explicit save, for whoever holds `manage_production`.
 *
 * Two homes since «И-6e» (16.10.2026): the section «Розподіл» of the control
 * panel (`embedded` — the panel's chrome stands around it, so the page's own
 * top bar and its link back are not drawn), and its own route `/personnel`
 * for a link straight to it; `/hall` redirects to it in «Схема».
 */
export default function PersonnelBoard({
    embedded = false,
    onOpenCard,
    initialMode,
}: BoardProps = {}) {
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
    // The scheme is the hall's own rule: `manage_production`, at this rank.
    return (
        <DayBoard
            seesAttendance={permissions.includes('view_all_logs')}
            canScheme={permissions.includes('manage_production')}
            embedded={embedded}
            {...(onOpenCard && { onOpenCard })}
            {...(initialMode && { initialMode })}
        />
    );
}

/**
 * The day on screen («И-6d»): «Типовий план» (`null`) or a date. Opens on
 * today — the day the floor is running on. Each day is its own document, so
 * the screen under the strip is mounted afresh for each: the autosave of the
 * day being left sends what waits for THAT day as it goes.
 *
 * The mode and the scheme being drawn live here, above the day: the hall is
 * one document under every day, so a change of day keeps both.
 */
function DayBoard({
    initialMode,
    canScheme,
    ...props
}: {
    seesAttendance: boolean;
    canScheme: boolean;
    embedded: boolean;
    onOpenCard?: (workerId: number) => void;
    initialMode?: BoardMode;
}) {
    const [day, setDay] = useState<string | null>(() => todayKyivISO());
    const [stored, setStored] = usePersistentState<BoardMode>(BOARD_MODE_KEY, 'people');
    const [mode, setModeState] = useState<BoardMode>(
        () =>
            initialMode ??
            modeFromAddress(window.location.search) ??
            (stored === 'scheme' ? 'scheme' : 'people'),
    );
    const [schemeDraft, setSchemeDraft] = useState<SchemeDraft | null>(() => keptScheme());
    // A draft taken back from the store is checked once against the scheme
    // the server holds now, before it is drawn on (the design's D4).
    const [restoring, setRestoring] = useState(() => keptScheme() !== null);
    const [restoreNote, setRestoreNote] = useState<string | null>(null);
    useEffect(() => {
        keepScheme(schemeDraft);
    }, [schemeDraft]);
    const setMode = (next: BoardMode) => {
        setModeState(next);
        setStored(next);
        setRestoreNote(null);
    };
    const restoreChecked = (version: number) => {
        const { draft, dropped } = restoredDraft(schemeDraft, version);
        if (dropped) {
            setSchemeDraft(draft);
            setRestoreNote(DRAFT_DROPPED);
        }
        setRestoring(false);
    };
    return (
        <BoardScreen
            key={day ?? 'default'}
            {...props}
            canScheme={canScheme}
            mode={canScheme ? mode : 'people'}
            onMode={setMode}
            schemeDraft={schemeDraft}
            onSchemeDraft={setSchemeDraft}
            restoring={restoring}
            onRestoreChecked={restoreChecked}
            restoreNote={restoreNote}
            day={day}
            onDay={setDay}
        />
    );
}

function BoardScreen({
    seesAttendance,
    canScheme,
    embedded,
    onOpenCard,
    day,
    onDay,
    mode,
    onMode,
    schemeDraft,
    onSchemeDraft,
    restoring,
    onRestoreChecked,
    restoreNote,
}: {
    seesAttendance: boolean;
    canScheme: boolean;
    embedded: boolean;
    onOpenCard?: (workerId: number) => void;
    day: string | null;
    onDay: (day: string | null) => void;
    mode: BoardMode;
    onMode: (mode: BoardMode) => void;
    schemeDraft: SchemeDraft | null;
    onSchemeDraft: Dispatch<SetStateAction<SchemeDraft | null>>;
    /** A kept draft waits for the server's scheme version before it is drawn on. */
    restoring: boolean;
    onRestoreChecked: (version: number) => void;
    restoreNote: string | null;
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
    // «ХК-6»: the door's day beside the mark, for the day the plan is about
    // (the default runs today). Same right as the marks; a refusal or a
    // failed read leaves the cards without the line, never with a wrong one.
    const doorDay = day ?? today;
    const door = useQuery({
        queryKey: doorKeys.day(doorDay),
        queryFn: () => doorApi.getDay(doorDay),
        enabled: seesAttendance,
        refetchInterval: doorDay === today ? 60_000 : false,
        retry: false,
    });
    const doorById = useMemo(
        () => new Map((door.data?.rows ?? []).map((row) => [row.worker_id, row.presence])),
        [door.data],
    );
    /** What «Скинути день», «Зберегти як типовий» and «Очистити план» did, in words. */
    const [note, setNote] = useState<{ text: string; failed: boolean } | null>(null);

    const [draft, setDraft] = useState<Draft | null>(null);
    const [status, setStatus] = useState<SaveStatus>({ kind: 'clean' });
    const [selectedId, setSelectedId] = useState<string | null>(null);
    const [schemeSelectedId, setSchemeSelectedId] = useState<string | null>(null);
    const [schemeFailure, setSchemeFailure] = useState<string | null>(null);
    const [schemeStale, setSchemeStale] = useState<string | null>(null);
    /** What the last fill laid, in the server's own counts. */
    const [seedNote, setSeedNote] = useState<string | null>(null);
    const [picking, setPicking] = useState(false);
    const [query, setQuery] = useState('');
    const [point, setPoint] = useState<{ x: number; y: number } | null>(null);
    // `null` until the person moves the camera or the board: until then the
    // camera shows the whole board in whatever space the frame has.
    const [camera, setCamera] = useState<HallView | null>(null);
    const [frame, setFrame] = useState({ width: 800, height: 600 });
    // «И-6f»: set from the browser's `beforeprint` to its `afterprint`, while
    // the sheet's own copy of the board is in the document — which copy is
    // what «Друкувати» was asked for («Я-6»); Ctrl+P prints the whole scheme.
    const [printing, setPrinting] = useState<PrintChoice | null>(null);
    const printWhat = useRef<PrintChoice>('all');

    const frameRef = useRef<HTMLDivElement>(null);

    /**
     * A board save answers the document alone; the scheme and today's seats
     * came with the read and stay until the next one.
     */
    const keepRead = (saved: Board, old: Board | undefined): Board => ({
        ...saved,
        ...(old?.scheme && { scheme: old.scheme }),
        ...(old?.live && { live: old.live }),
    });

    const [autosave] = useState(() =>
        createAutosave({
            save: (version, items) => personnelApi.saveBoard(version, items, day),
            onSaved: (saved) => {
                queryClient.setQueryData<Board>(personnelKeys.board(day), (old) =>
                    keepRead(saved, old),
                );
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

    // Closing the tab while a change is unsaved asks the browser to ask —
    // the plan's autosave in flight, or a scheme not yet «Зберегти схему».
    const unsaved =
        status.kind === 'saving' ||
        status.kind === 'failed' ||
        (schemeDraft !== null && schemeDraft.changes > 0);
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

    // «Я-1»: the scheme as saved is what the plan's cards stand on; the scheme
    // being drawn is what «Схема» shows.
    const savedScheme = doc?.scheme;
    const savedHall = savedScheme?.items ?? NO_HALL;
    const schemeVersion = savedScheme?.version ?? 0;
    const schemeItems = schemeDraft?.items ?? savedHall;
    // The kept draft against the scheme as read now, not as cached: a draft
    // drawn over an older version is dropped with one line (the design's D4).
    const fetchedNow = board.isFetchedAfterMount;
    useEffect(() => {
        if (restoring && fetchedNow && savedScheme) onRestoreChecked(savedScheme.version);
    }, [restoring, fetchedNow, savedScheme, onRestoreChecked]);
    // A card for a table on paper follows its row on the server, in the one
    // save that makes the stub a table (review D3): nothing is re-keyed or
    // saved here by itself, so a day that runs on «Типовий план» stays that
    // until somebody changes it (review D2).
    const stale = status.kind === 'stale';
    const over = useMemo(() => overScheme(items, savedHall), [items, savedHall]);
    const tableList = tables.data?.tables ?? NO_TABLES;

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
        const before = () => flushSync(() => setPrinting(printWhat.current));
        const after = () => {
            setPrinting(null);
            printWhat.current = 'all';
        };
        window.addEventListener('beforeprint', before);
        window.addEventListener('afterprint', after);
        return () => {
            window.removeEventListener('beforeprint', before);
            window.removeEventListener('afterprint', after);
        };
    }, []);

    const everything = useMemo<CanvasItem[]>(
        () => [...schemeItems, ...over.items],
        [schemeItems, over.items],
    );
    const view =
        camera ??
        (everything.length > 0 ? fitAtMost(everything, frame.width, frame.height) : START_VIEW);

    const rosterById = useMemo(
        () => new Map<number, StaffMember>((roster.data ?? []).map((w) => [w.id, w])),
        [roster.data],
    );
    const groups = useMemo(
        () => pickerGroups(roster.data ?? [], over.items, postLabel, query),
        [roster.data, over.items, postLabel, query],
    );
    const marksById = useMemo(
        () =>
            new Map<number, LiveAttendanceRow>(
                (marks.data ?? NO_MARKS).map((row) => [row.worker_id, row]),
            ),
        [marks.data],
    );
    const counts = useMemo(() => frameCounts(over.items), [over.items]);
    const seats = useMemo(() => seatedAt(over.items), [over.items]);
    const tablesById = useMemo(
        () => new Map(tableList.map((table) => [table.id, table])),
        [tableList],
    );
    const shapeTables = useMemo(() => hallTables(tableList, doc?.live), [tableList, doc?.live]);
    const nameOf = (id: number) => {
        const member = rosterById.get(id);
        return member ? shortenName(member.full_name) : undefined;
    };
    const selected = over.items.find((item) => item.id === selectedId) ?? null;
    const schemeSelected = schemeItems.find((item) => item.id === schemeSelectedId) ?? null;
    const memberOf = (item: PersonnelItem) =>
        typeof item.payload.worker_id === 'number'
            ? rosterById.get(item.payload.worker_id)
            : undefined;
    const liveAt = (workplaceId: number | null | undefined) =>
        typeof workplaceId === 'number' ? doc?.live?.[String(workplaceId)] : undefined;
    /** A table card's name in a list: the row's label, else the stub's code. */
    const cardLabel = (card: PersonnelItem) =>
        tablesById.get(card.payload.workplace_id ?? -1)?.label_uk ??
        card.payload.planned_code ??
        `№${card.payload.workplace_id ?? '?'}`;

    // Every change starts from the plan as drawn over the scheme and stores
    // what the plan keeps (`toStored`): a table on the scheme nobody touched
    // is the scheme's card, not the plan's.
    const change = (next: (current: PersonnelItem[]) => PersonnelItem[]) => {
        const updated = toStored(next(over.items), over);
        // The first change pins the camera where it is: a board that re-fitted
        // itself around every card moved would jump under the hand moving it.
        if (!camera) setCamera(view);
        setDraft({ base, items: updated });
        autosave.change(updated, base);
    };
    const lineOf = (item: PersonnelItem, member: StaffMember | undefined) => {
        // `data` and not `isSuccess`: a failed poll keeps the marks it could not
        // replace, and the tools say they are the last ones read.
        if (item.kind !== 'person' || !member || !marks.data) return undefined;
        return attendanceLine(
            resolveAttendanceStatus(marksById.get(member.id)),
            member.is_management === true,
        );
    };

    /** A frame picked is where the next card goes: its first place, under its name. */
    const select = (id: string | null) => {
        setSelectedId(id);
        const frameItem = id ? over.items.find((item) => item.id === id) : undefined;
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
    // A table on the scheme never leaves the plan: «Прибрати» clears its rule
    // and moves its people out beside it.
    const remove = (id: string) => {
        const card = over.pinned.has(id) ? over.items.find((item) => item.id === id) : undefined;
        if (card) {
            change((current) => settleTable(current, clearedCard(card)));
        } else {
            change((current) => current.filter((item) => item.id !== id));
        }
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
        const card = placePerson(worker.id, at.x, at.y, over.items);
        change((current) => [...current, card]);
        setSelectedId(card.id);
        // The next person lands under this one: a brigade is placed as a column.
        setPoint({ x: at.x, y: at.y + SIZES.person.h + SNAP });
    };
    const addDrawn = (make: typeof makeText) => {
        const at = target();
        const made = make(at.x, at.y, over.items);
        change((current) => [...current, made]);
        setPicking(false);
        setSelectedId(made.id);
        // A new frame is where the brigade goes next.
        if (made.kind === 'frame') setPoint(firstPlaceIn(made));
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
            queryClient.setQueryData<Board>(personnelKeys.board(null), (old) =>
                keepRead(saved, old ?? fresh),
            );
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

    /** «Я-5a» «Очистити план»: people, notes and table rules go; the scheme stays. */
    const clearPlan = async () => {
        const what = day === null ? 'типовий план' : `план на ${dayWords(day)}`;
        const yes = await confirm({
            title: `Очистити ${what}?`,
            message: 'Люди, примітки й правила столів зникнуть; схема залу лишиться.',
            confirmLabel: 'Очистити план',
            danger: true,
        });
        if (!yes) return;
        change(() => []);
        setSelectedId(null);
        setNote({
            text: day === null ? 'Типовий план очищено' : `План на ${dayWords(day)} очищено`,
            failed: false,
        });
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

    // =========================================================================
    // «Я-2» — «Схема»: the hall drawn here, saved by its own button
    // =========================================================================

    const editScheme = (edit: (current: HallItem[]) => HallItem[]) => {
        if (!camera) setCamera(view);
        onSchemeDraft((current) => {
            const start = current ?? { base: schemeVersion, items: savedHall, changes: 0 };
            return { ...start, items: edit(start.items), changes: start.changes + 1 };
        });
    };
    const schemePatch = (item: HallItem) =>
        editScheme((current) =>
            current.map((existing) => (existing.id === item.id ? item : existing)),
        );

    const refreshTables = () => queryClient.invalidateQueries({ queryKey: personnelKeys.tables() });

    /** A saved scheme is the scheme under every day's plan: each cached board takes it. */
    const schemeSaved = (saved: HallDocument) => {
        queryClient.setQueriesData<Board>({ queryKey: personnelKeys.boards() }, (old) =>
            old ? { ...old, scheme: { version: saved.version, items: saved.items } } : old,
        );
        void refreshTables();
    };
    const schemeError = (error: unknown) => {
        if (error instanceof ApiError && error.code === 'stale_version') {
            setSchemeStale(stationErrorText(error));
        } else {
            setSchemeFailure(stationErrorText(error));
        }
    };

    const saveScheme = useMutation({
        mutationFn: (current: SchemeDraft) => productionApi.saveHall(current.base, current.items),
        onMutate: () => {
            setSchemeFailure(null);
            setSchemeStale(null);
        },
        onSuccess: (saved) => {
            schemeSaved(saved);
            onSchemeDraft(null);
        },
        onError: schemeError,
    });

    const seed = useMutation({
        mutationFn: (replace: boolean) =>
            productionApi.seedHall(replace ? { version: schemeVersion } : undefined),
        onMutate: () => {
            setSchemeFailure(null);
            setSchemeStale(null);
            setSeedNote(null);
        },
        onSuccess: (seeded, replace) => {
            schemeSaved(seeded);
            onSchemeDraft(null);
            setSchemeSelectedId(null);
            setCamera(null);
            if (seeded.seeded) setSeedNote(seededLine(seeded.seeded, replace));
        },
        onError: schemeError,
    });

    // «Я-7»: every table still on paper on the SAVED scheme becomes a row, switched off.
    const mint = useMutation({
        mutationFn: (version: number) => productionApi.mintPaperTables(version),
        onMutate: () => {
            setSchemeFailure(null);
            setSchemeStale(null);
            setSeedNote(null);
        },
        onSuccess: (minted) => {
            schemeSaved(minted);
            onSchemeDraft(null);
            setSeedNote(mintedLine(minted.minted));
        },
        onError: schemeError,
    });

    const createTable = useMutation({
        mutationFn: (item: HallItem) =>
            productionApi.createWorkplace({
                code: item.payload.planned_code ?? '',
                station_kind: item.payload.station_kind ?? null,
                label_uk: (item.payload.label_uk ?? '').trim() || (item.payload.planned_code ?? ''),
            }),
        onMutate: () => setSchemeFailure(null),
        onSuccess: (row, item) => {
            // The table now exists; the scheme points at it from the next save.
            editScheme((current) =>
                current.map((existing) =>
                    existing.id === item.id
                        ? { ...existing, payload: { workplace_id: row.id } }
                        : existing,
                ),
            );
        },
        onError: (error) => setSchemeFailure(stationErrorText(error)),
        onSettled: refreshTables,
    });

    const toggle = useMutation({
        mutationFn: (table: BoardTable) =>
            productionApi.updateWorkplace(table.id, { is_active: !table.is_active }),
        onMutate: () => setSchemeFailure(null),
        onError: (error) => setSchemeFailure(stationErrorText(error)),
        onSettled: refreshTables,
    });

    const addHall = (kind: HallItemKind, fixture?: FixtureKind) => {
        const at = target();
        const made = makeItem(
            kind,
            at.x,
            at.y,
            schemeItems,
            takenCodes(schemeItems, tableList),
            fixture,
        );
        if (typeof made === 'string') {
            setSchemeFailure(made);
            return;
        }
        setSchemeFailure(null);
        editScheme((current) => [...current, made]);
        setSchemeSelectedId(made.id);
    };
    const placeHall = (table: BoardTable) => {
        const at = target();
        const placed = placeTable(table, at.x, at.y, schemeItems);
        editScheme((current) => [...current, placed]);
        setSchemeSelectedId(placed.id);
    };
    const offPlan = useMemo(
        () =>
            tablesOffPlan(
                schemeItems,
                tableList.filter((table) => table.is_active),
            ),
        [schemeItems, tableList],
    );

    const seedScheme = async () => {
        const replace = savedHall.length > 0;
        const yes = await confirm(
            replace
                ? {
                      title: 'Перезаповнити схему зі схеми заводу?',
                      message:
                          'Схема заміниться цілком схемою з «СХЕМА ЗАЛУ НАРЯД.xlsx»: намальоване вручну не обʼєднується з нею, а зникає, як і незбережені зміни. ' +
                          'Столи з бази не видаляються — коди з книги залу прив’яжуться до наявних столів, решта столів лишиться в списку «Поставити». ' +
                          'Картка плану, чийого стола не стане на схемі, піде в «Поза схемою» зі своїми людьми.',
                      confirmLabel: 'Перезаповнити схему',
                      cancelLabel: 'Не зараз',
                      danger: true,
                  }
                : {
                      title: 'Заповнити схему з книги залу?',
                      // No counts here: the layout lives on the server, and a
                      // number typed into this sentence went stale the day the
                      // layout changed (92 / 56 / 36 against 100 / 56 / 44). The
                      // counts are said after the fill, from what it did.
                      message:
                          'На схему ляжуть приміщення, зони, фідери, стелажі, обладнання й столи з «СХЕМА ЗАЛУ НАРЯД.xlsx». ' +
                          'Столи пайки й зварки одразу з’являться в списку столів — вимкненими: вони не ' +
                          'приймають сканувань і не друкуються, доки їх не ввімкнуть. Видалити стіл потім ' +
                          'не можна, лише вимкнути. Решта столів лишаться заготовками до «Створити стіл».',
                      confirmLabel: 'Заповнити схему',
                      cancelLabel: 'Не зараз',
                  },
        );
        if (yes) seed.mutate(replace);
    };

    const mintPaper = async () => {
        const count = paperTables(savedHall);
        const yes = await confirm({
            title: `Створити ${count} ${plural(count, 'стіл', 'столи', 'столів')} із заготовок?`,
            message:
                'Усі будуть вимкнені — на станціях і в QR їх не буде, доки ви не ввімкнете їх у «Столи».',
            confirmLabel: 'Створити столи',
            cancelLabel: 'Не зараз',
        });
        if (yes) mint.mutate(schemeVersion);
    };

    const discardScheme = async () => {
        if (schemeDraft && schemeDraft.changes > 0) {
            const yes = await confirm({
                title: 'Скасувати зміни схеми?',
                message:
                    'Усе, що ви пересунули, додали чи прибрали після останнього збереження, зникне. ' +
                    'Столи, створені за цей час, залишаться в списку столів.',
                confirmLabel: 'Скасувати зміни',
                cancelLabel: 'Повернутися до схеми',
                danger: true,
            });
            if (!yes) return;
        }
        onSchemeDraft(null);
        setSchemeSelectedId(null);
        setSchemeFailure(null);
        setSchemeStale(null);
    };

    /** «Оновити» after a 409: the newer scheme, and the draft dropped. */
    const reloadScheme = async () => {
        await board.refetch();
        onSchemeDraft(null);
        setSchemeSelectedId(null);
        setSchemeStale(null);
    };

    const switchMode = async (next: BoardMode) => {
        if (next === mode) return;
        if (next === 'people' && schemeDraft && schemeDraft.changes > 0) {
            const yes = await confirm({
                title: 'Вийти зі схеми без збереження?',
                message: 'Зміни схеми після останнього «Зберегти схему» зникнуть.',
                confirmLabel: 'Вийти без збереження',
                cancelLabel: 'Повернутися до схеми',
                danger: true,
            });
            if (!yes) return;
        }
        if (next === 'people') {
            onSchemeDraft(null);
            setSchemeFailure(null);
            setSchemeStale(null);
        }
        setSelectedId(null);
        setSchemeSelectedId(null);
        setPicking(false);
        onMode(next);
    };

    const zoom = (factor: number) => setCamera(zoomAbout(view, factor, frame.width, frame.height));
    const fitAll = () => setCamera(fitView(bounds(everything), frame.width, frame.height));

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

    const schemeMode = mode === 'scheme';
    const stubOf = (item: PersonnelItem) => {
        const hall = over.stubs.get(item.id);
        const code = item.payload.planned_code;
        if (hall)
            return {
                code: hall.payload.planned_code ?? code ?? '',
                label: hall.payload.label_uk ?? null,
            };
        return code ? { code, label: null } : undefined;
    };
    /** The rule in a word or two, for a card at a table's own size. */
    const shortRule = (item: PersonnelItem) => {
        const people = item.payload.people ?? [];
        const posts = item.payload.posts ?? [];
        const more = (n: number) => (n > 1 ? ` +${n - 1}` : '');
        if (people[0] !== undefined) {
            const name = nameOf(people[0]) ?? `№${people[0]}`;
            return `${name.split(' ')[0] ?? name}${more(people.length)}`;
        }
        if (posts[0] !== undefined) return `лише: ${postLabel(posts[0])}${more(posts.length)}`;
        if (item.payload.open_to_all) return 'Будь-хто';
        return undefined;
    };
    /** «Я-3»: the people the plan seats at a table, as the chips on it. */
    const chipsOf = (item: PersonnelItem): TableChip[] =>
        (item.payload.people ?? []).map((id) => {
            const member = rosterById.get(id);
            return {
                name: member?.full_name ?? `№${id}`,
                photo: member
                    ? workerPhotoUrl(member.id, 'thumb', member.photo_version)
                    : undefined,
            };
        });
    /** The scheme's zone a card stands in, for its rule choice («Я» review, low b). */
    const zoneOfCard = (item: PersonnelItem) => {
        const zone = zoneAt(savedHall, item.x + item.w / 2, item.y + item.h / 2);
        return zone
            ? { label: zone.payload.label ?? 'Зона', posts: zone.payload.posts ?? [] }
            : undefined;
    };

    const panel: ReactNode = schemeMode ? (
        schemeSelected ? (
            <PersonnelInspector
                mode="scheme"
                item={schemeSelected}
                table={
                    typeof schemeSelected.payload.workplace_id === 'number'
                        ? tablesById.get(schemeSelected.payload.workplace_id)
                        : undefined
                }
                live={liveAt(schemeSelected.payload.workplace_id)}
                posts={tables.data?.posts ?? []}
                onPatch={schemePatch}
                onRemove={(id) => {
                    editScheme((current) => current.filter((item) => item.id !== id));
                    setSchemeSelectedId(null);
                }}
                onRestack={(id, where) => editScheme((current) => restack(current, id, where))}
                onDone={() => setSchemeSelectedId(null)}
                onCreateTable={(item) => createTable.mutate(item)}
                creating={createTable.isPending}
                onToggleActive={(table) => toggle.mutate(table)}
                toggling={toggle.isPending}
            />
        ) : null
    ) : picking ? (
        <PersonnelPicker
            groups={groups}
            query={query}
            onQuery={setQuery}
            onPick={addPerson}
            onDone={closePanel}
            loading={roster.isLoading}
            failure={roster.isError ? stationErrorText(roster.error) : null}
            hasList={roster.data !== undefined}
            retrying={roster.isFetching}
            onRetry={() => void roster.refetch()}
            counts={rosterCounts(roster.data ?? [], over.items)}
            seatLabel={(seat) => `за столом «${cardLabel(seat)}»`}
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
            pinned={over.pinned.has(selected.id)}
            stub={over.stubs.get(selected.id)}
            live={liveAt(selected.payload.workplace_id)}
            zone={selected.kind === 'workplace' ? zoneOfCard(selected) : undefined}
        />
    ) : null;

    const renderItem = (item: PersonnelItem) => {
        const member = memberOf(item);
        const isCard = item.kind === 'workplace';
        return (
            <BoardItemView
                item={item}
                member={member}
                rosterLoaded={roster.isSuccess}
                postLabel={postLabel}
                attendance={lineOf(item, member)}
                count={counts.get(item.id)}
                table={isCard ? tablesById.get(item.payload.workplace_id ?? -1) : undefined}
                tablesLoaded={tables.isSuccess}
                chip={isCard ? ruleChip(item, nameOf, postLabel) : undefined}
                stub={isCard ? stubOf(item) : undefined}
                short={isCard ? shortRule(item) : undefined}
                tint={isCard ? zoneColorAt(savedHall, item) : undefined}
                seated={isCard ? chipsOf(item) : undefined}
                live={isCard ? liveAt(item.payload.workplace_id)?.full_name : undefined}
                door={
                    item.kind === 'person' && member && door.isSuccess
                        ? `Прохідна: ${doorLine(doorById.get(member.id))}`
                        : undefined
                }
            />
        );
    };

    // In «Люди» the scheme lies under the plan, its tables drawn as the
    // plan's cards; in «Схема» the plan's own things lie over it, faded.
    const schemeUnder = savedHall.filter((item) => item.kind !== 'workplace');
    const drawnCards = over.items.filter((item) => !over.hidden.has(item.id));
    const boardOver = drawnCards.filter((item) => item.kind !== 'workplace');
    const offLine = offSchemeLine(over.offScheme, cardLabel);
    const schemeNewer = schemeDraft !== null && schemeVersion > schemeDraft.base;
    const schemeChanges = schemeDraft?.changes ?? 0;
    const paperCount = paperTables(savedHall);

    const saveLine = <SaveLine status={status} doc={doc} onRetry={() => autosave.flush()} />;
    return (
        <Page embedded={embedded} status={embedded ? undefined : saveLine}>
            <style>{PRINT_CSS}</style>
            {printing &&
                createPortal(
                    <PrintSheet
                        title={day === null ? 'Типовий план' : printDayWords(day)}
                        counts={roster.isSuccess ? rosterCounts(roster.data, over.items) : null}
                        pages={printPages(printing, savedHall, everything)}
                        canvas={(box, index) => (
                            <HallCanvas<PersonnelItem>
                                items={drawnCards}
                                under={{ hall: schemeUnder }}
                                selectedId={null}
                                editable={false}
                                view={box ? fitView(box, PRINT_WIDTH, PRINT_HEIGHT) : START_VIEW}
                                onView={ignore}
                                onSelect={ignore}
                                onChange={ignore}
                                onPoint={ignore}
                                onRemove={ignore}
                                renderItem={renderItem}
                                postLabel={postLabel}
                                label={CANVAS_LABEL}
                                idPrefix={`print-personnel-${index}`}
                                scaleNote={false}
                            />
                        )}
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
                                    // accent's tint: the dot takes its ink.
                                    className={`h-1.5 w-1.5 shrink-0 rounded-full ${day === date ? 'bg-accent-text' : 'bg-accent'}`}
                                />
                            )}
                        </DayButton>
                    );
                })}
                <div className="ml-1 flex items-center gap-2 text-xs text-ink-muted">
                    <span>Інший день</span>
                    <div className="w-40">
                        <DateField
                            inputSize="sm"
                            aria-label="Інший день"
                            value={day}
                            onChange={(iso) => {
                                // An emptied field keeps the chosen day; the field draws it back.
                                if (iso) onDay(iso);
                            }}
                        />
                    </div>
                </div>
                {day !== null && !schemeMode && (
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
            {note && !schemeMode && (
                <p
                    role={note.failed ? 'alert' : 'status'}
                    className={`m-0 border-b border-line px-4 py-2 text-sm ${note.failed ? 'text-danger' : 'text-ink-muted'}`}
                >
                    {note.text}
                </p>
            )}

            <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2">
                <ModeSwitch
                    mode={mode}
                    canScheme={canScheme}
                    onMode={(next) => void switchMode(next)}
                />
                {schemeMode ? (
                    <>
                        <span className="text-sm text-ink-muted">Додати:</span>
                        {ADDABLE.map((entry) => (
                            <Button
                                key={entry.label}
                                size="sm"
                                variant="outline"
                                disabled={schemeStale !== null}
                                onClick={() => addHall(entry.kind, entry.fixture)}
                            >
                                {entry.label}
                            </Button>
                        ))}
                        <Button
                            size="sm"
                            variant="outline"
                            disabled={seed.isPending || schemeStale !== null}
                            onClick={() => void seedScheme()}
                        >
                            {seed.isPending
                                ? 'Заповнюємо…'
                                : savedHall.length > 0
                                  ? 'Перезаповнити зі схеми заводу'
                                  : 'Заповнити з книги залу'}
                        </Button>
                        {paperCount > 0 && (
                            <Button
                                size="sm"
                                variant="outline"
                                disabled={
                                    mint.isPending || schemeChanges > 0 || schemeStale !== null
                                }
                                title={schemeChanges > 0 ? 'Спершу збережіть схему' : undefined}
                                onClick={() => void mintPaper()}
                            >
                                {mint.isPending
                                    ? 'Створюємо…'
                                    : `Створити всі заготовки (${paperCount})`}
                            </Button>
                        )}
                        <span className="ml-auto flex flex-wrap items-center gap-2">
                            <span className="text-xs text-ink-muted">
                                <SchemeLine changes={schemeChanges} scheme={savedScheme} />
                            </span>
                            <Button
                                size="sm"
                                variant="ghost"
                                disabled={schemeChanges === 0}
                                onClick={() => void discardScheme()}
                            >
                                Скасувати зміни
                            </Button>
                            <Button
                                size="sm"
                                onClick={() => schemeDraft && saveScheme.mutate(schemeDraft)}
                                disabled={
                                    saveScheme.isPending ||
                                    schemeChanges === 0 ||
                                    schemeStale !== null
                                }
                            >
                                {saveScheme.isPending ? 'Зберігаємо…' : 'Зберегти схему'}
                            </Button>
                        </span>
                    </>
                ) : (
                    <>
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
                        {/* «И-6f»: the plan on paper (the browser's dialog also saves
                            it as PDF) and as the managers' workbook. «Я-6»: the
                            whole scheme, or a page per zone at a size a table's
                            code reads at. */}
                        <PrintMenu
                            hasZones={savedHall.some((item) => item.kind === 'zone')}
                            onPick={(choice) => {
                                printWhat.current = choice;
                                window.print();
                            }}
                        />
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
                        <Button
                            size="sm"
                            variant="outline"
                            disabled={stale || items.length === 0}
                            onClick={() => void clearPlan()}
                        >
                            <Eraser size={16} aria-hidden="true" />
                            Очистити план
                        </Button>
                        {marks.isError && (
                            <>
                                <span className="text-xs text-danger">
                                    {marks.data
                                        ? 'Явку не оновлено, показано останню: '
                                        : 'Явку на сьогодні не прочитано: '}
                                    {stationErrorText(marks.error)}
                                </span>
                                <Button
                                    size="sm"
                                    variant="outline"
                                    isLoading={marks.isFetching}
                                    onClick={() => void marks.refetch()}
                                >
                                    Завантажити ще раз
                                </Button>
                            </>
                        )}
                        {/* No top bar inside the panel: what the server holds is said
                            at the end of the tools instead. */}
                        {embedded && (
                            <span className="ml-auto text-xs text-ink-muted">{saveLine}</span>
                        )}
                    </>
                )}
            </div>
            {!canScheme && (
                <p className="m-0 border-b border-line px-4 py-1.5 text-xs text-ink-muted">
                    {SCHEME_LOCKED}
                </p>
            )}
            {restoreNote && (
                <p role="status" className="m-0 border-b border-line px-4 py-1.5 text-xs text-ink">
                    {restoreNote}
                </p>
            )}
            {schemeMode && seedNote && (
                <p
                    role="status"
                    data-testid="seed-note"
                    className="m-0 border-b border-line px-4 py-1.5 text-xs text-ink-muted"
                >
                    {seedNote}
                </p>
            )}
            {!schemeMode && offLine && (
                <p
                    data-testid="off-scheme"
                    className="m-0 border-b border-line px-4 py-1.5 text-xs text-ink-muted"
                >
                    {offLine}
                </p>
            )}
            {/* The cards stay and stay editable: only the read behind them is old,
                and somebody else's change may not be on them yet. */}
            {!schemeMode && board.isError && (
                <div className="border-b border-line px-4 py-2">
                    <LoadFailed
                        text={`План не оновився, показано останній: ${stationErrorText(board.error)}`}
                        onRetry={() => void board.refetch()}
                        busy={board.isFetching}
                    />
                </div>
            )}

            {!schemeMode && stale && (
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
            {schemeMode && (schemeFailure || schemeStale || schemeNewer) && (
                <div
                    role="alert"
                    className="flex flex-wrap items-center gap-3 border-b border-line bg-surface px-4 py-2 text-sm"
                >
                    {schemeStale ? (
                        <>
                            <span className="text-danger">{schemeStale}</span>
                            <Button
                                size="sm"
                                variant="secondary"
                                onClick={() => void reloadScheme()}
                            >
                                Оновити
                            </Button>
                            <span className="text-ink-muted">
                                Ваші зміни схеми після останнього збереження зникнуть.
                            </span>
                        </>
                    ) : schemeNewer ? (
                        <span className="text-warning">
                            Поки ви малювали, схему зберіг хтось інший (версія {schemeVersion}).
                            Ваше збереження буде відхилено — натисніть «Скасувати зміни» й почніть з
                            нової.
                        </span>
                    ) : (
                        <span className="text-danger">{schemeFailure}</span>
                    )}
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
                        {schemeMode ? (
                            <HallCanvas
                                items={schemeItems}
                                tables={shapeTables}
                                over={{
                                    html: boardOver,
                                    render: (item) => renderItem(item as PersonnelItem),
                                    opacity: 0.5,
                                }}
                                selectedId={schemeSelectedId}
                                editable={schemeStale === null}
                                view={view}
                                onView={setCamera}
                                onSelect={setSchemeSelectedId}
                                onChange={schemePatch}
                                onPoint={(x, y) => setPoint({ x, y })}
                                postLabel={postLabel}
                                label={SCHEME_LABEL}
                                idPrefix="canvas-scheme"
                            />
                        ) : (
                            <HallCanvas<PersonnelItem>
                                items={drawnCards}
                                under={{ hall: schemeUnder }}
                                locked={(item) => over.pinned.has(item.id)}
                                selectedId={selectedId}
                                editable={!stale}
                                view={view}
                                onView={setCamera}
                                onSelect={select}
                                onChange={patch}
                                onPoint={(x, y) => setPoint({ x, y })}
                                onRemove={remove}
                                renderItem={renderItem}
                                postLabel={postLabel}
                                label={CANVAS_LABEL}
                                idPrefix="canvas-personnel"
                            />
                        )}
                    </div>
                    {!schemeMode && everything.length === 0 && (
                        <p className="pointer-events-none absolute inset-x-4 top-1/3 m-0 text-center text-sm text-ink-muted">
                            На дошці ще нікого. «Додати людину» — перша картка.
                        </p>
                    )}
                    {schemeMode && schemeItems.length === 0 && (
                        <p className="pointer-events-none absolute inset-x-4 top-1/3 m-0 text-center text-sm text-ink-muted">
                            Схема залу ще порожня. «Заповнити з книги залу» покладе зони, столи,
                            фідери й стелажі з книги залу — або додайте їх самі.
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
                            aria-label={schemeMode ? 'Показати всю схему' : 'Показати всю дошку'}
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
                    className={`${panel || schemeMode ? 'flex' : 'hidden lg:flex'} max-h-[45dvh] w-full flex-col gap-6 overflow-y-auto border-t border-line bg-surface p-4 lg:max-h-none lg:w-80 lg:border-l lg:border-t-0`}
                >
                    {panel ??
                        (schemeMode ? (
                            <p className="m-0 text-sm text-ink-muted">
                                Клацніть на порожньому місці — «Додати» поставить туди новий
                                елемент. Тягніть елемент, щоб пересунути, а квадрат у куті — щоб
                                змінити розмір. Стрілки пересувають вибране на пів клітинки, з Shift
                                — на клітинку. Картки плану видно блідо: їх розставляють у режимі
                                «Люди». Схема зберігається кнопкою «Зберегти схему».
                            </p>
                        ) : (
                            <p className="m-0 text-sm text-ink-muted">
                                Клацніть на порожньому місці або на рамці — туди стане наступна
                                картка. Тягніть картку, щоб пересунути, квадрат у куті — щоб змінити
                                розмір. Рамка рахує людей, чиї картки стоять у ній. Столи стоять
                                там, де їх поставлено на схемі залу: картка людини, кинута на стіл,
                                закріплює стіл за нею, і станція тоді пускає лише її. Стрілки
                                пересувають вибране, Delete прибирає його з дошки. Дошка
                                зберігається сама.
                            </p>
                        ))}
                    {schemeMode && offPlan.length > 0 && (
                        <section aria-label="Столи поза схемою" className="flex flex-col gap-2">
                            <h2 className="m-0 text-sm font-semibold text-ink">
                                Столи поза схемою: {offPlan.length}
                            </h2>
                            <p className="m-0 text-xs text-ink-muted">
                                Клацніть на схемі, куди поставити стіл, і натисніть «Поставити».
                            </p>
                            <ul className="m-0 flex list-none flex-col gap-1 p-0">
                                {offPlan.map((table) => (
                                    <li
                                        key={table.id}
                                        className="flex items-center justify-between gap-2 text-sm"
                                    >
                                        <span className="min-w-0 truncate">
                                            <span className="font-mono">{table.code}</span> ·{' '}
                                            {table.label_uk}
                                        </span>
                                        <Button
                                            size="sm"
                                            variant="outline"
                                            disabled={schemeStale !== null}
                                            onClick={() => placeHall(table)}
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

const PRINT_CHOICES: readonly (readonly [PrintChoice, string])[] = [
    ['all', 'Вся схема'],
    ['zones', 'Кожна зона на окремій сторінці'],
];

/** The menu's choices that can be taken, in order. */
const enabledChoices = (menu: HTMLElement | null): HTMLButtonElement[] =>
    [...(menu?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? [])].filter(
        (item) => !item.disabled,
    );

/**
 * «Друкувати» («Я-6») as a menu that behaves like one: it opens on its first
 * choice, the arrows (and Home / End) move between the choices it offers,
 * Escape closes it and gives the focus back to the button, and a press
 * anywhere outside it closes it too (the review of 17.10.2026).
 */
function PrintMenu({
    hasZones,
    onPick,
}: {
    hasZones: boolean;
    onPick: (choice: PrintChoice) => void;
}) {
    const [open, setOpen] = useState(false);
    // «Р-27i» i-2: opens from the button in 120 ms; nothing under reduced motion.
    const menuMotion = useMotionAllowed() ? 'menu-in' : '';
    const box = useRef<HTMLSpanElement>(null);
    const button = useRef<HTMLButtonElement>(null);
    const menu = useRef<HTMLSpanElement>(null);

    useEffect(() => {
        if (!open) return;
        enabledChoices(menu.current)[0]?.focus();
        const outside = (event: PointerEvent) => {
            if (!box.current?.contains(event.target as Node)) setOpen(false);
        };
        document.addEventListener('pointerdown', outside);
        return () => document.removeEventListener('pointerdown', outside);
    }, [open]);

    const close = () => {
        setOpen(false);
        button.current?.focus();
    };

    const onKeyDown = (event: KeyboardEvent<HTMLSpanElement>) => {
        const items = enabledChoices(menu.current);
        const at = items.indexOf(document.activeElement as HTMLButtonElement);
        const go = (index: number) => {
            event.preventDefault();
            items[(index + items.length) % items.length]?.focus();
        };
        switch (event.key) {
            case 'Escape':
                event.preventDefault();
                close();
                return;
            case 'ArrowDown':
                go(at + 1);
                return;
            case 'ArrowUp':
                go(at < 0 ? items.length - 1 : at - 1);
                return;
            case 'Home':
                go(0);
                return;
            case 'End':
                go(items.length - 1);
                return;
            case 'Tab':
                setOpen(false);
                return;
        }
    };

    return (
        <span ref={box} className="relative">
            <Button
                ref={button}
                size="sm"
                variant="outline"
                aria-expanded={open}
                aria-haspopup="menu"
                onClick={() => setOpen((now) => !now)}
            >
                <Printer size={16} aria-hidden="true" />
                Друкувати
            </Button>
            {open && (
                <span
                    ref={menu}
                    role="menu"
                    aria-label="Що друкувати"
                    tabIndex={-1}
                    onKeyDown={onKeyDown}
                    className={`absolute left-0 top-full z-20 mt-1 flex w-64 origin-top-left flex-col rounded-md border border-line bg-surface p-1 shadow-2 ${menuMotion}`}
                >
                    {PRINT_CHOICES.map(([choice, words]) => (
                        <button
                            key={choice}
                            type="button"
                            role="menuitem"
                            tabIndex={-1}
                            disabled={choice === 'zones' && !hasZones}
                            onClick={() => {
                                setOpen(false);
                                onPick(choice);
                            }}
                            className="min-h-11 rounded-sm px-3 text-left text-sm text-ink hover:bg-surface-hover focus-visible:bg-surface-hover focus-visible:outline-none disabled:text-ink-subtle md:min-h-9"
                        >
                            {words}
                        </button>
                    ))}
                </span>
            )}
        </span>
    );
}

/**
 * «Люди | Схема» («Я-2»). «Схема» needs the hall's own right; without it the
 * button is greyed out and the sentence under the tools says why.
 */
function ModeSwitch({
    mode,
    canScheme,
    onMode,
}: {
    mode: BoardMode;
    canScheme: boolean;
    onMode: (mode: BoardMode) => void;
}) {
    const choices: readonly (readonly [BoardMode, string])[] = [
        ['people', 'Люди'],
        ['scheme', 'Схема'],
    ];
    return (
        <div
            role="group"
            aria-label="Режим розподілу"
            className="mr-2 inline-flex rounded-md border border-line p-0.5"
        >
            {choices.map(([value, words]) => (
                <button
                    key={value}
                    type="button"
                    aria-pressed={mode === value}
                    disabled={value === 'scheme' && !canScheme}
                    onClick={() => onMode(value)}
                    className={`inline-flex min-h-11 items-center rounded px-3 text-sm md:min-h-8 disabled:cursor-not-allowed disabled:opacity-50 ${
                        mode === value
                            ? 'bg-accent/10 font-semibold text-accent-text ring-1 ring-accent ring-inset'
                            : 'text-ink-muted hover:bg-surface-hover hover:text-ink'
                    }`}
                >
                    {words}
                </button>
            ))}
        </div>
    );
}

/** What the hall holds, in words: the edits not yet saved, or who saved last. */
function SchemeLine({ changes, scheme }: { changes: number; scheme: Board['scheme'] }) {
    if (changes > 0) return <>Схему не збережено: змін {changes}</>;
    return <>Схема: версія {scheme?.version ?? 0}</>;
}

/**
 * The board's frame. On its own route, the whole screen under a top bar with
 * the way back to the panel and the save line. Inside the panel («И-6e»), from
 * `lg` up the box fills what the panel's chrome leaves by layout («И-6i»): the
 * shell is the viewport's height (`AppShell fill`), the section `flex-1
 * min-h-0`, and this box takes the rest — no guessed `calc(100dvh - Nrem)`, so
 * the page has nothing to scroll; toolbars that wrap shrink the plan instead.
 * Below `lg` the plan and the inspector stack and there is no room for both on
 * one screen, so the page keeps scrolling there (the owner, 24.10.2026); the
 * wheel and a finger over the plan still move only the plan (`HallCanvas`'s
 * non-passive wheel listener, `touch-none`).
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
            <div
                data-testid="board-frame"
                className="flex flex-col overflow-hidden rounded-lg border border-line bg-canvas text-ink lg:min-h-[28rem] lg:flex-1"
            >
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
                    ? 'bg-accent/10 font-semibold text-accent-text ring-1 ring-accent ring-inset'
                    : 'text-ink-muted hover:bg-surface-hover hover:text-ink'
            }`}
        >
            {children}
        </button>
    );
}

/** The sheet the print dialog lays out: per page the day, the counts, the plan, the legend. */
function PrintSheet({
    title,
    counts,
    pages,
    canvas,
}: {
    title: string;
    counts: { placed: number; total: number; without: number } | null;
    pages: readonly PrintPage[];
    canvas: (box: Box | null, index: number) => ReactNode;
}) {
    return (
        <div className="personnel-print hidden w-[277mm] bg-canvas text-ink">
            {pages.map((page, index) => (
                <section
                    key={page.key}
                    data-testid="print-page"
                    className="personnel-print-page flex flex-col gap-2"
                >
                    <p className="m-0 flex items-baseline justify-between gap-4 text-sm">
                        <span className="font-semibold">
                            Розподіл персоналу — {title}
                            {page.zone ? ` — ${page.zone}` : ''}
                        </span>
                        <span className="text-ink-muted">
                            {counts &&
                                `Розставлено ${counts.placed} з ${counts.total}; без стола: ${counts.without}. `}
                            {SCALE_NOTE}
                        </span>
                    </p>
                    <div className="h-[150mm] w-[277mm] overflow-hidden border border-line">
                        {canvas(page.box, index)}
                    </div>
                    <PrintLegend zones={page.zones} />
                </section>
            ))}
        </div>
    );
}

/**
 * «Я-6»: the legend under the plan — the zones on the page in their tints,
 * then the symbols, each drawn the way the plan draws it.
 */
function PrintLegend({ zones }: { zones: PrintPage['zones'] }) {
    return (
        <div className="flex flex-col gap-1 text-xs text-ink-muted" data-testid="print-legend">
            {zones.length > 0 && (
                <ul className="m-0 flex list-none flex-wrap gap-x-4 gap-y-1 p-0" aria-label="Зони">
                    {zones.map((zone) => (
                        <li key={zone.id} className="flex items-center gap-1.5">
                            <span
                                aria-hidden="true"
                                className="inline-block h-3 w-5 shrink-0 rounded-[2px] border"
                                style={{
                                    background: tintWash(zone.color),
                                    borderColor: tintVar(zone.color),
                                }}
                            />
                            {zone.label}
                        </li>
                    ))}
                </ul>
            )}
            <ul className="m-0 flex list-none flex-wrap gap-x-4 gap-y-1 p-0" aria-label="Позначки">
                {LEGEND_SYMBOLS.map(([key, words]) => (
                    <li key={key} className="flex items-center gap-1.5">
                        <LegendSymbol symbol={key} />
                        {words}
                    </li>
                ))}
            </ul>
        </div>
    );
}

type LegendKey =
    | 'person'
    | 'table'
    | 'stub'
    | 'off'
    | 'reserved'
    | 'feeder'
    | 'rack'
    | 'door'
    | 'window'
    | 'tunnel'
    | 'belt';

const LEGEND_SYMBOLS: readonly (readonly [LegendKey, string])[] = [
    ['person', 'Людина без стола'],
    ['table', 'Стіл'],
    ['stub', 'Заготовка — ще немає в книзі залу'],
    ['off', 'Стіл вимкнено'],
    ['reserved', 'Стіл на сьогодні зайнятий (колір зони)'],
    ['feeder', 'Фідер'],
    ['rack', 'Стелаж'],
    ['door', 'Двері'],
    ['window', 'Вікно'],
    ['tunnel', 'Тунель'],
    ['belt', 'Стрічка'],
];

/** One symbol of the legend at 24 × 14 px, in the tokens the plan uses. */
function LegendSymbol({ symbol }: { symbol: LegendKey }) {
    const frame = 'h-3.5 w-6 shrink-0';
    switch (symbol) {
        case 'person':
            return (
                <span
                    aria-hidden="true"
                    className={`${frame} rounded-[4px] border border-line-strong bg-surface`}
                />
            );
        case 'table':
            return (
                <span
                    aria-hidden="true"
                    className={`${frame} rounded-[4px] border border-ink-subtle bg-surface-raised`}
                />
            );
        case 'stub':
            return (
                <span
                    aria-hidden="true"
                    className={`${frame} rounded-[4px] border border-dashed border-line-strong`}
                />
            );
        case 'off':
            return (
                <span
                    aria-hidden="true"
                    className={`${frame} rounded-[4px] border border-ink-subtle`}
                    style={{
                        background:
                            'repeating-linear-gradient(45deg, var(--p-line-strong) 0 1px, transparent 1px 6px)',
                    }}
                />
            );
        case 'reserved':
            return (
                <span
                    aria-hidden="true"
                    className={`${frame} rounded-[4px]`}
                    style={{ background: tintVar('graphite') }}
                />
            );
        default:
            return (
                <svg
                    aria-hidden="true"
                    width="24"
                    height="14"
                    viewBox="0 0 24 14"
                    className="shrink-0"
                >
                    {symbol === 'feeder' && (
                        <>
                            <rect
                                x="1"
                                y="1"
                                width="12"
                                height="12"
                                rx="1"
                                className="fill-surface stroke-warning"
                                strokeWidth="1.5"
                            />
                            <text
                                x="7"
                                y="10.5"
                                textAnchor="middle"
                                fontSize="9"
                                fontWeight="700"
                                className="fill-ink"
                            >
                                Ф
                            </text>
                        </>
                    )}
                    {symbol === 'rack' &&
                        [3, 8, 13, 18].map((x) => (
                            <line
                                key={x}
                                x1={x}
                                y1="13"
                                x2={x + 5}
                                y2="1"
                                className="stroke-line-strong"
                                strokeWidth="1.5"
                            />
                        ))}
                    {symbol === 'rack' && (
                        <rect
                            x="1"
                            y="1"
                            width="22"
                            height="12"
                            fill="none"
                            className="stroke-line-strong"
                        />
                    )}
                    {symbol === 'door' && (
                        <>
                            <line
                                x1="2"
                                y1="13"
                                x2="2"
                                y2="2"
                                className="stroke-hall-wall"
                                strokeWidth="2"
                            />
                            <path
                                d="M 13 13 A 11 11 0 0 0 2 2"
                                fill="none"
                                className="stroke-hall-wall"
                            />
                            <line
                                x1="0"
                                y1="13"
                                x2="24"
                                y2="13"
                                className="stroke-hall-wall"
                                strokeWidth="1"
                            />
                        </>
                    )}
                    {symbol === 'window' && (
                        <>
                            <line
                                x1="0"
                                y1="7"
                                x2="24"
                                y2="7"
                                className="stroke-hall-glass"
                                strokeWidth="6"
                            />
                            <line x1="0" y1="4" x2="24" y2="4" className="stroke-hall-wall" />
                            <line x1="0" y1="10" x2="24" y2="10" className="stroke-hall-wall" />
                        </>
                    )}
                    {symbol === 'tunnel' && (
                        <>
                            <rect
                                x="1"
                                y="1"
                                width="22"
                                height="12"
                                rx="1"
                                className="fill-surface-raised stroke-hall-wall"
                            />
                            <polyline
                                points="6,4 10,7 6,10"
                                fill="none"
                                className="stroke-ink-subtle"
                                strokeWidth="1.5"
                            />
                            <polyline
                                points="14,4 18,7 14,10"
                                fill="none"
                                className="stroke-ink-subtle"
                                strokeWidth="1.5"
                            />
                        </>
                    )}
                    {symbol === 'belt' && (
                        <>
                            <rect
                                x="1"
                                y="1"
                                width="22"
                                height="12"
                                rx="1"
                                className="fill-surface-raised stroke-hall-wall"
                            />
                            <line
                                x1="3"
                                y1="7"
                                x2="21"
                                y2="7"
                                className="stroke-ink-subtle"
                                strokeDasharray="3 2"
                                strokeWidth="1.5"
                            />
                        </>
                    )}
                </svg>
            );
    }
}

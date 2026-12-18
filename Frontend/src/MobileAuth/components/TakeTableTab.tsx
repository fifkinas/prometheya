import {
    lazy,
    Suspense,
    useLayoutEffect,
    useMemo,
    useRef,
    useState,
    type SyntheticEvent,
} from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { Camera, Maximize, Minus, Plus } from 'lucide-react';

import { authApi, type MyTables, type TakeableTable } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';
import { Button, Card, Modal } from '@/components/ui';
import HallCanvas from '@/features/hall/HallCanvas';
import { bounds, fitView, zoomAbout, type HallView } from '@/features/hall/hallCodes';
import { ChunkUnavailable } from '@/features/instructions/ChunkUnavailable';
import { CAMERA_UNAVAILABLE } from '@/features/workplace/cameraCopy';
import { formatKyivMoment } from '@/features/workplace/kyivTime';
import { OccupiedDialog } from '@/features/workplace/OccupiedDialog';
import { readTableCode } from '@/features/workplace/scannedCode';
import {
    asCanvasTable,
    groupTables,
    isFree,
    searchTables,
    type TableGroup,
} from '@/features/workplace/tableGroups';
import {
    REFRESH_MS,
    refusalText,
    retryTransient,
    useTakeTable,
} from '@/features/workplace/useTakeTable';

// Its own chunk: the camera, and behind it the decoder library, are loaded by
// the tap that opens them and by nobody who types a code instead. A failed
// import on a phone that lost the server says so in place of the viewfinder.
const QrScanner = lazy(() =>
    import('@/features/workplace/QrScanner').catch(() => ({ default: ChunkUnavailable })),
);

const OFFLINE = "Немає зв'язку із сервером.";
const PLAN_HEIGHT = 360;

/** Whether this page can open a camera at all: a secure context and a browser that has one. */
const cameraPossible = () =>
    typeof navigator !== 'undefined' && typeof navigator.mediaDevices?.getUserMedia === 'function';

interface TakeTableTabProps {
    /** The card's own id: a binding naming it is this person's own («И-6h»). */
    workerId: number | null;
    /**
     * The table the person is moving off, when «Пересісти» opened these doors
     * («Р-27» pass 2): the heading names it instead of saying they hold none.
     */
    movingFrom?: string | undefined;
}

/**
 * «Стіл» for a person who holds no table yet («П-10», 26.09.2026).
 *
 * Until the owner's words of 19.09 the cabinet had no picker at all («М-5»:
 * the sticker a person scanned was the only authorisation). Now the tab is
 * always in the strip, and while nobody holds a table for this person it
 * offers three doors onto the same `/production/bind`, in the order of value:
 * the camera inside this signed-in page — which is what repairs the 19.09
 * failure, a sticker opened by the camera app in a browser without the
 * cookie — the code field for a scuffed sticker, and the hall plan with the
 * list of tables under it. Every door ends in `useTakeTable`, so the rule
 * that protects somebody else's credit — name them before offering to take
 * their table — is the sticker page's rule word for word.
 */
export function TakeTableTab({ workerId, movingFrom }: TakeTableTabProps) {
    const tables = useQuery({
        queryKey: authKeys.myTables(),
        queryFn: () => authApi.getMyTables(),
        retry: retryTransient,
        refetchInterval: REFRESH_MS,
        refetchOnWindowFocus: true,
    });

    const taking = useTakeTable({
        isMine: (person) => workerId !== null && person.worker_id === workerId,
    });

    const navigate = useNavigate();
    const [scanning, setScanning] = useState(false);
    const [typed, setTyped] = useState('');
    /** What the last scan or the last typed code turned out to be, when it was not a table. */
    const [notice, setNotice] = useState<string | null>(null);

    const take = (code: string) => {
        setNotice(null);
        void taking.take(code);
    };

    const readText = (text: string, fromField: boolean) => {
        const read = readTableCode(text, fromField);
        if ('refusal' in read) {
            setNotice(read.refusal);
            return;
        }
        if ('session' in read) {
            // «СК-23»: the table screen's code — this page's own login link
            // signs in and seats with it, the cookie of this very browser.
            void navigate(`/?session=${encodeURIComponent(read.session)}`);
            return;
        }
        if (fromField) setTyped(read.code);
        take(read.code);
    };

    const submitCode = (event: SyntheticEvent) => {
        event.preventDefault();
        readText(typed, true);
    };

    const data = tables.data;
    if (!data) {
        if (!tables.error) return <p className="text-sm text-ink-muted">Завантажуємо столи…</p>;
        // 403 is the floor proof («СК-24»: no table code scanned on this phone
        // today): the bind would refuse it too, so no door is offered, only
        // the way to put it right — the server's sentence says which.
        return (
            <Card padding="lg">
                <p role="alert" className="text-lg font-semibold leading-relaxed text-ink">
                    {refusalText(tables.error, OFFLINE)}
                </p>
                <Button
                    size="xl"
                    className="mt-6"
                    onClick={() => void tables.refetch()}
                    isLoading={tables.isFetching}
                >
                    Спробувати ще раз
                </Button>
            </Card>
        );
    }

    // A poll that failed while the doors are up (a restart mid-deploy, the
    // phone leaving the Wi-Fi): the doors stay, and why the list may be old is
    // said above them.
    const staleReason = tables.error ? refusalText(tables.error, OFFLINE) : null;
    const takeError =
        taking.dialogPerson === null && (taking.bindError ?? taking.readError)
            ? refusalText(taking.bindError ?? taking.readError, OFFLINE)
            : null;
    const canScan = cameraPossible();

    const codeDoor = (
        <form onSubmit={submitCode} className="flex flex-col gap-2">
            <label htmlFor="take-table-code" className="text-sm font-semibold text-ink">
                Код столу
            </label>
            {/* Two storeys on a phone: beside the large button the field was
                squeezed to ≈ 30 px at 375 (the browser look, 17.10.2026). */}
            <div className="flex flex-col gap-3 sm:flex-row">
                <input
                    id="take-table-code"
                    value={typed}
                    onChange={(event) => setTyped(event.target.value.toLowerCase())}
                    autoCapitalize="none"
                    autoCorrect="off"
                    autoComplete="off"
                    spellCheck={false}
                    enterKeyHint="go"
                    placeholder="s4_8"
                    className="w-full min-w-0 rounded-lg sm:flex-1 border border-line-strong bg-surface-raised/50 px-4 py-3 font-mono text-base text-ink outline-none focus:border-accent"
                />
                <Button
                    type="submit"
                    size="lg"
                    isLoading={taking.pending && taking.dialogPerson === null}
                >
                    Зайняти стіл
                </Button>
            </div>
            <p className="text-sm text-ink-muted">
                Код надруковано під QR-кодом на наклейці столу.
            </p>
        </form>
    );

    return (
        <div className="flex flex-col gap-5">
            {staleReason && (
                <p
                    role="status"
                    className="rounded-lg border border-line bg-surface-raised px-4 py-3 text-sm text-ink-muted"
                >
                    {staleReason}
                </p>
            )}
            <Card padding="lg">
                <h2 className="text-xl font-semibold tracking-tight text-ink">
                    {movingFrom ? `Пересісти зі столу ${movingFrom}` : 'Ви зараз не за столом'}
                </h2>
                <p className="mt-1 text-sm text-ink-muted">
                    Відскануйте камерою код з екрана столу або його наклейку, введіть код столу або
                    оберіть стіл на схемі.
                </p>

                <div className="mt-5 flex flex-col gap-5">
                    {canScan ? (
                        scanning ? (
                            <Suspense
                                fallback={
                                    <p className="text-sm text-ink-muted">Вмикаємо камеру…</p>
                                }
                            >
                                <QrScanner
                                    onText={(text) => {
                                        setScanning(false);
                                        readText(text, false);
                                    }}
                                    onClose={() => setScanning(false)}
                                />
                            </Suspense>
                        ) : (
                            <Button
                                size="xl"
                                onClick={() => {
                                    setNotice(null);
                                    setScanning(true);
                                }}
                            >
                                <Camera size={20} aria-hidden="true" />
                                Сканувати наклейку столу
                            </Button>
                        )
                    ) : (
                        <p className="rounded-lg border border-line bg-surface-raised px-4 py-3 text-sm text-ink-muted">
                            {CAMERA_UNAVAILABLE}
                        </p>
                    )}

                    {codeDoor}

                    {(notice ?? takeError) && (
                        <p
                            role="alert"
                            className="rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                        >
                            {notice ?? takeError}
                        </p>
                    )}
                </div>
            </Card>

            {data.plan && <PlanDoor data={data} onTake={take} pending={taking.pending} />}

            <TableList data={data} onTake={take} pending={taking.pending} />

            <OccupiedDialog
                occupant={taking.dialogPerson}
                occupantChanged={taking.occupantChanged}
                tableLabel={taking.dialogWorkplace?.label_uk ?? ''}
                isPending={taking.pending}
                error={
                    taking.dialogPerson !== null && (taking.bindError ?? taking.readError)
                        ? refusalText(taking.bindError ?? taking.readError, OFFLINE)
                        : null
                }
                onDisplace={() => void taking.displaceShown()}
                onCancel={taking.cancel}
            />
        </div>
    );
}

interface DoorProps {
    data: MyTables;
    onTake: (code: string) => void;
    pending: boolean;
}

/** What a table's row and the plan's sheet say about it, in one sentence. */
function stateOf(table: TakeableTable): string {
    if (!table.may_take) return table.refusal ?? 'Цей стіл вам недоступний.';
    if (!table.occupant) return 'Вільний';
    const since = table.occupant.bound_at ? `, з ${formatKyivMoment(table.occupant.bound_at)}` : '';
    return `Зараз за столом: ${table.occupant.full_name}${since}`;
}

/**
 * The hall plan of «О-5» in read mode: the person's zone framed first, one
 * finger to move, two to zoom, a tap on a table opens a sheet with its state.
 */
function PlanDoor({ data, onTake, pending }: DoorProps) {
    const plan = data.plan;
    const items = useMemo(() => plan?.items ?? [], [plan]);
    const frameRef = useRef<HTMLDivElement>(null);
    const [view, setView] = useState<HallView>({ x: 0, y: 0, scale: 1 });
    const [selectedId, setSelectedId] = useState<string | null>(null);
    const fittedRef = useRef(false);

    const canvasTables = useMemo(
        () => new Map(data.tables.map((table) => [table.id, asCanvasTable(table)])),
        [data.tables],
    );
    const home = items.find(
        (item) =>
            item.kind === 'zone' && item.payload.letter && item.payload.letter === data.home_letter,
    );

    const width = () => frameRef.current?.clientWidth ?? 360;
    const fit = () => setView(fitView(bounds(home ? [home] : items), width(), PLAN_HEIGHT));

    // Framed once, on the zone the person works in; after that the camera is theirs.
    useLayoutEffect(() => {
        if (fittedRef.current || items.length === 0) return;
        fittedRef.current = true;
        fit();
        // eslint-disable-next-line react-hooks/exhaustive-deps -- once, on the first drawing
    }, [items]);

    const selected = items.find((item) => item.id === selectedId) ?? null;
    const selectedTable =
        selected && typeof selected.payload.workplace_id === 'number'
            ? data.tables.find((table) => table.id === selected.payload.workplace_id)
            : undefined;
    const sheetOpen = selected !== null && selected.kind === 'workplace';

    return (
        <Card padding="lg">
            <h2 className="text-lg font-semibold tracking-tight text-ink">Схема залу</h2>
            <p className="mt-1 text-sm text-ink-muted">
                Торкніться столу, щоб побачити, хто за ним, і зайняти його.
            </p>
            <div
                ref={frameRef}
                className="relative mt-4 overflow-hidden rounded-lg border border-line"
                style={{ height: PLAN_HEIGHT }}
            >
                <HallCanvas
                    items={items}
                    tables={canvasTables}
                    selectedId={selectedId}
                    editable={false}
                    view={view}
                    onView={setView}
                    onSelect={setSelectedId}
                    onChange={() => undefined}
                />
                <div className="absolute bottom-3 right-3 flex gap-2">
                    <Button
                        variant="secondary"
                        size="sm"
                        aria-label="Наблизити"
                        onClick={() => setView((v) => zoomAbout(v, 1.25, width(), PLAN_HEIGHT))}
                    >
                        <Plus size={18} aria-hidden="true" />
                    </Button>
                    <Button
                        variant="secondary"
                        size="sm"
                        aria-label="Віддалити"
                        onClick={() => setView((v) => zoomAbout(v, 1 / 1.25, width(), PLAN_HEIGHT))}
                    >
                        <Minus size={18} aria-hidden="true" />
                    </Button>
                    <Button
                        variant="secondary"
                        size="sm"
                        aria-label="Показати свою ділянку"
                        onClick={fit}
                    >
                        <Maximize size={18} aria-hidden="true" />
                    </Button>
                </div>
            </div>

            <Modal
                isOpen={sheetOpen}
                onClose={() => setSelectedId(null)}
                placement="bottom"
                title={selectedTable?.label_uk ?? selected?.payload.label_uk ?? 'Стіл'}
                footer={
                    selectedTable?.may_take ? (
                        <Button
                            size="xl"
                            isLoading={pending}
                            onClick={() => {
                                setSelectedId(null);
                                onTake(selectedTable.code);
                            }}
                        >
                            Зайняти стіл
                        </Button>
                    ) : undefined
                }
            >
                {selectedTable ? (
                    <div className="flex flex-col gap-2">
                        <p className="font-mono text-sm text-ink-subtle">{selectedTable.code}</p>
                        <p className="text-base text-ink">{stateOf(selectedTable)}</p>
                    </div>
                ) : (
                    <p className="text-base text-ink">
                        Цей стіл є лише на схемі - його ще не створили.
                    </p>
                )}
            </Modal>
        </Card>
    );
}

/** One table in the list: its name and state, and «Зайняти» when this person may. */
function TableRow({ table, onTake, pending }: { table: TakeableTable } & Omit<DoorProps, 'data'>) {
    const [why, setWhy] = useState(false);
    const name = (
        <div className="min-w-0 flex-1">
            <p className="font-semibold text-ink">{table.label_uk}</p>
            <p className="font-mono text-xs text-ink-subtle">{table.code}</p>
        </div>
    );

    if (!table.may_take) {
        // Muted, and the reason on a tap: the sentence is long, and forty of
        // them would bury the tables this person can take.
        return (
            <li className="py-3 opacity-70">
                <button
                    type="button"
                    aria-expanded={why}
                    onClick={() => setWhy((open) => !open)}
                    className="flex w-full items-center gap-3 text-left"
                >
                    {name}
                    <span className="shrink-0 text-sm text-ink-muted">Недоступний</span>
                </button>
                {why && <p className="mt-2 text-sm text-ink-muted">{stateOf(table)}</p>}
            </li>
        );
    }

    return (
        <li className="flex items-center gap-3 py-3">
            <div className="min-w-0 flex-1">
                <p className="font-semibold text-ink">{table.label_uk}</p>
                <p className="font-mono text-xs text-ink-subtle">{table.code}</p>
                <p className={`text-sm ${isFree(table) ? 'text-success' : 'text-ink-muted'}`}>
                    {stateOf(table)}
                </p>
            </div>
            <Button
                variant={isFree(table) ? 'primary' : 'secondary'}
                size="md"
                disabled={pending}
                onClick={() => onTake(table.code)}
                aria-label={`Зайняти стіл ${table.label_uk}`}
            >
                Зайняти
            </Button>
        </li>
    );
}

function ZoneGroup({ group, onTake, pending }: { group: TableGroup } & Omit<DoorProps, 'data'>) {
    const [open, setOpen] = useState(group.home);
    const bodyId = `take-table-${group.key}`;
    return (
        <div className="rounded-lg border border-line">
            <button
                type="button"
                aria-expanded={open}
                aria-controls={bodyId}
                onClick={() => setOpen((value) => !value)}
                className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left"
            >
                <span className="min-w-0 truncate font-semibold text-ink">
                    {group.title}
                    {group.letter && (
                        <span className="ml-2 font-mono text-ink-subtle">{group.letter}</span>
                    )}
                </span>
                <span className="shrink-0 text-sm text-ink-muted">
                    вільних {group.free} з {group.tables.length}
                </span>
            </button>
            {open && (
                <ul id={bodyId} className="divide-y divide-line px-4">
                    {group.tables.map((table) => (
                        <TableRow key={table.id} table={table} onTake={onTake} pending={pending} />
                    ))}
                </ul>
            )}
        </div>
    );
}

/** Every table this person could pick, by zone, with a search above because a zone is forty rows. */
function TableList({ data, onTake, pending }: DoorProps) {
    const [query, setQuery] = useState('');
    const groups = useMemo(() => groupTables(data), [data]);
    const found = searchTables(groups, query);
    const searching = query.trim() !== '';

    if (groups.length === 0) {
        return (
            <Card padding="lg">
                <p className="text-base text-ink-muted">
                    На заводі ще немає жодного ввімкненого столу.
                </p>
            </Card>
        );
    }

    return (
        <Card padding="lg">
            <h2 className="text-lg font-semibold tracking-tight text-ink">Усі столи</h2>
            <input
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Пошук за кодом або назвою"
                aria-label="Пошук столу"
                className="mt-3 w-full rounded-lg border border-line-strong bg-surface-raised/50 px-4 py-3 text-base text-ink outline-none focus:border-accent"
            />
            <div className="mt-4 flex flex-col gap-3">
                {searching ? (
                    found.length ? (
                        <ul className="divide-y divide-line">
                            {found.map((table) => (
                                <TableRow
                                    key={table.id}
                                    table={table}
                                    onTake={onTake}
                                    pending={pending}
                                />
                            ))}
                        </ul>
                    ) : (
                        <p className="text-sm text-ink-muted">Столу «{query.trim()}» немає.</p>
                    )
                ) : (
                    groups.map((group) => (
                        <ZoneGroup
                            key={group.key}
                            group={group}
                            onTake={onTake}
                            pending={pending}
                        />
                    ))
                )}
            </div>
        </Card>
    );
}

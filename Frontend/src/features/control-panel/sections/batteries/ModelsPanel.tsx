import { useMemo, useState } from 'react';
import { BatteryCharging, Plus } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';

import type { BatteryCell, BatteryConfig } from '@/api/director.api';
import { Badge, Button, Card, EmptyState, Input, Skeleton } from '@/components/ui';
import { directorKeys, foremanKeys } from '@/api/queryKeys';
import BatteryCardModal, {
    type BatteryCardPrefill,
} from '@/features/control-panel/sections/batteries/BatteryCardModal';

interface ModelsPanelProps {
    /** The catalogue, fetched by the host so the section strip can count it. */
    batteries: BatteryConfig[];
    isLoading: boolean;
    /**
     * The cell directory, read only to name the maker of a card's cell.
     *
     * The catalogue row carries `cell_code` and nothing about whose cell it is
     * — the maker lives on the `battery_cells` row, one join away — so the card
     * looks it up here instead of the list carrying a denormalised copy that
     * would go stale the moment the directory is corrected.
     */
    cells: BatteryCell[];
    /** `manage_system` — the permission every write behind the card asks for. */
    canManage: boolean;
    canViewWarehouse: boolean;
    canManageWarehouse: boolean;
}

/**
 * Which card the editor is open on, and what it was opened carrying.
 *
 * The card itself is looked up in `batteries` on every render rather than held
 * here, so a rename, an archive or an uploaded photograph reaches the open modal
 * through the same query every other screen reads. `seq` is the remount counter:
 * «Нова ревізія» and «Відкрити картку» both replace one card's editor with
 * another's, and the fields are seeded from props once, in `useState`.
 */
interface EditorState {
    cardId: number | null;
    prefill: BatteryCardPrefill | null;
    seq: number;
}

/** The heading a card with no cell, or a cell the directory has lost, sits under. */
const NO_MAKER = 'Інші';

/**
 * The catalogue, narrowed by a search and cut into groups by cell maker («Р-3»).
 *
 * Eighteen cards in one flat grid ordered by article is a list the director
 * reads with his finger on the screen: the modifications of one cell sit apart
 * because their articles differ in the middle, and the newest card lands
 * wherever the alphabet puts it. So: the maker is the heading, its cards are
 * sorted by cell code so one cell's modifications are adjacent, and inside a
 * cell the id orders them — ids are minted in order, so the newest card of a
 * cell is the last one, which is where the director looks for what he just
 * added.
 *
 * Group order is by card count, biggest first, because the maker the plant
 * builds most of is the one searched most often; «Інші» is last whatever its
 * count, since it is not a maker but the absence of one.
 */
function groupByMaker(
    batteries: BatteryConfig[],
    cells: BatteryCell[],
    query: string,
): { maker: string; items: BatteryConfig[] }[] {
    const needle = query.trim().toLowerCase();
    const makerOf = (b: BatteryConfig) =>
        (b.cell_code && cells.find((cell) => cell.code === b.cell_code)?.manufacturer) || NO_MAKER;

    const matches = (b: BatteryConfig) =>
        needle === '' ||
        [b.name, b.display_name, b.cell_code, b.modification].some((field) =>
            (field ?? '').toLowerCase().includes(needle),
        );

    const byMaker = new Map<string, BatteryConfig[]>();
    for (const b of batteries) {
        if (!matches(b)) continue;
        const maker = makerOf(b);
        const bucket = byMaker.get(maker);
        if (bucket) bucket.push(b);
        else byMaker.set(maker, [b]);
    }

    for (const items of byMaker.values()) {
        items.sort(
            (a, b) => (a.cell_code ?? '').localeCompare(b.cell_code ?? '', 'uk') || a.id - b.id,
        );
    }

    return [...byMaker.entries()]
        .map(([maker, items]) => ({ maker, items }))
        .sort((a, b) => {
            if (a.maker === NO_MAKER) return 1;
            if (b.maker === NO_MAKER) return -1;
            return b.items.length - a.items.length || a.maker.localeCompare(b.maker, 'uk');
        });
}

/**
 * «Моделі» — the battery catalogue, as a grid of cards over one editor.
 *
 * The grid is what it was before the constructor: an article, the soldering
 * norm, whose cells it is built on and whether foremen still see it. What
 * changed is behind the click — the card modal that used to be a name field is
 * now the constructor, and the two sub-resource editors and the media slots
 * hang off it.
 */
export default function ModelsPanel({
    batteries,
    isLoading,
    cells,
    canManage,
    canViewWarehouse,
    canManageWarehouse,
}: ModelsPanelProps) {
    const queryClient = useQueryClient();
    const [editor, setEditor] = useState<EditorState | null>(null);
    const [query, setQuery] = useState('');

    const groups = useMemo(() => groupByMaker(batteries, cells, query), [batteries, cells, query]);
    const shown = groups.reduce((total, group) => total + group.items.length, 0);

    const invalidateBatteries = () => {
        void queryClient.invalidateQueries({ queryKey: directorKeys.batteries() });
        // Foremen pick from this list, so their cached copy is stale now too.
        void queryClient.invalidateQueries({ queryKey: foremanKeys.activeBatteries() });
    };

    const invalidateCells = () => {
        void queryClient.invalidateQueries({ queryKey: directorKeys.cells() });
        invalidateBatteries();
    };

    const open = (cardId: number | null, prefill: BatteryCardPrefill | null = null) =>
        setEditor((current) => ({ cardId, prefill, seq: (current?.seq ?? 0) + 1 }));

    // Looked up rather than stored: the modal must see the row as the catalogue
    // has it right now, not as it was when the card was clicked.
    const editing = editor?.cardId != null ? batteries.find((b) => b.id === editor.cardId) : null;
    // A card the editor was opened on and that has since gone (deleted in this
    // very modal) leaves nothing to draw — the delete closes it, and this is the
    // floor under that.
    const modalReady = editor !== null && (editor.cardId === null || editing != null);

    return (
        <div className="animate-fade-in">
            <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
                <h2 className="m-0 text-xl font-semibold tracking-tight text-accent-text">
                    База батарей
                </h2>
                {/* «Батареї» is a tab `view_all_logs` opens and every write
                    behind it asks for `manage_system`, so without that right
                    this button would open a form whose «Зберегти» the server
                    answers 403 to. The cell directory beside it hides its own
                    «Нова комірка» the same way. */}
                {canManage && (
                    <Button variant="success" size="sm" onClick={() => open(null)}>
                        <Plus size={16} aria-hidden="true" />
                        Нова батарея
                    </Button>
                )}
            </div>

            {/* On a fresh install this screen was a heading and nothing else —
                no spinner while the list loaded, no word about what to do once
                it came back empty. */}
            {isLoading && <Skeleton lines={3} className="h-[110px]" />}

            {!isLoading && batteries.length === 0 && (
                <EmptyState
                    icon={<BatteryCharging size={20} aria-hidden="true" />}
                    title="Батарей ще немає"
                    description="Додайте першу модель — бригадири обиратимуть її у виробітку."
                />
            )}

            {/* The catalogue outgrew a flat grid at eighteen cards («Р-3»,
                owner 20.09.2026): the search narrows it, and the maker of the
                cell is the heading the rest is read under. */}
            {!isLoading && batteries.length > 0 && (
                <div className="mb-4 flex flex-wrap items-center gap-3">
                    <Input
                        type="search"
                        inputMode="search"
                        aria-label="Пошук батареї за артикулом, назвою, кодом елемента або модифікацією"
                        placeholder="Пошук: артикул, назва або код елемента…"
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                        className="min-w-0 flex-1 md:max-w-[320px]"
                    />
                    <span className="text-sm text-ink-muted">
                        {query.trim() === ''
                            ? `Усього ${batteries.length}`
                            : `Знайдено ${shown} з ${batteries.length}`}
                    </span>
                </div>
            )}

            {!isLoading && batteries.length > 0 && shown === 0 && (
                <EmptyState
                    icon={<BatteryCharging size={20} aria-hidden="true" />}
                    title="Нічого не знайдено"
                    description={`За запитом «${query.trim()}» немає жодної картки. Спробуйте частину артикула або код елемента.`}
                />
            )}

            {/* No scrollbar-hide here. The class removes the scrollbar
                outright, so a list capped at 65vh looked like the whole
                list — «простір виділяється, а карток не видно» (owner
                report, 19.08.2026). The count above says how many there
                are; the scrollbar says there are more below. */}
            {shown > 0 && (
                <div className="-m-2 flex max-h-[65vh] flex-col gap-5 overflow-y-auto p-2">
                    {groups.map((group) => (
                        <section key={group.maker} className="flex min-w-0 flex-col gap-3">
                            <h3 className="m-0 flex flex-wrap items-baseline gap-2 overline">
                                {group.maker}
                                <span className="text-ink-muted">{group.items.length}</span>
                            </h3>
                            <div className="grid grid-cols-1 gap-3 md:gap-4 md:[grid-template-columns:repeat(auto-fill,minmax(220px,1fr))]">
                                {group.items.map((b) => {
                                    // Nothing invented when the card names no cell, or names
                                    // one the directory has not heard of: the line is simply
                                    // absent. A card with five NULL parts is the ordinary
                                    // state of one named by hand, not a load that failed.
                                    const maker = cells.find(
                                        (cell) => cell.code === b.cell_code,
                                    )?.manufacturer;
                                    return (
                                        // A real <button>, not a <div onClick>: the card opens
                                        // the editor, so it has to be reachable with Tab and
                                        // activated with Enter -- previously that was possible
                                        // with a mouse only.
                                        <button
                                            key={b.id}
                                            type="button"
                                            onClick={() => open(b.id)}
                                            className={`min-w-0 cursor-pointer rounded-lg text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${b.is_active ? 'opacity-100' : 'opacity-50'}`}
                                        >
                                            <Card
                                                interactive
                                                surface="raised"
                                                padding="sm"
                                                className="flex h-full min-h-[110px] min-w-0 flex-col overflow-hidden"
                                            >
                                                <span className="w-full truncate text-base font-semibold leading-tight text-ink">
                                                    {b.name}
                                                </span>
                                                <span className="mt-auto flex w-full min-w-0 flex-col items-start gap-2 overflow-hidden pt-3">
                                                    <span className="truncate overline">
                                                        Норма:{' '}
                                                        <b className="text-accent-text">
                                                            {b.norm} шт.
                                                        </b>
                                                    </span>
                                                    {maker && (
                                                        <span className="w-full truncate text-sm text-ink-muted">
                                                            {maker}
                                                        </span>
                                                    )}
                                                    <Badge
                                                        tone={b.is_active ? 'success' : 'danger'}
                                                        size="sm"
                                                    >
                                                        {b.is_active ? 'Активна' : 'Архів'}
                                                    </Badge>
                                                </span>
                                            </Card>
                                        </button>
                                    );
                                })}
                            </div>
                        </section>
                    ))}
                </div>
            )}

            {/* Mounted only while open, and remounted whenever it changes card:
                every field is seeded from the row once, in `useState`, so one
                abandoned draft cannot turn up on the next card. */}
            {modalReady && editor && (
                <BatteryCardModal
                    key={`${editor.cardId ?? 'new'}-${editor.seq}`}
                    card={editing ?? null}
                    prefill={editor.prefill}
                    batteries={batteries}
                    cells={cells}
                    canManage={canManage}
                    canViewWarehouse={canViewWarehouse}
                    canManageWarehouse={canManageWarehouse}
                    onClose={() => setEditor(null)}
                    onOpenCard={(target) => open(target.id)}
                    onNewRevision={(prefill) => open(null, prefill)}
                    onChanged={invalidateBatteries}
                    onCellsChanged={invalidateCells}
                />
            )}
        </div>
    );
}

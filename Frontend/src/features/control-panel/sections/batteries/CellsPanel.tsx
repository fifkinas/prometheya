import { useState } from 'react';
import { Cpu, Plus, Trash2 } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { Badge, Button, Card, CardHeader, EmptyState, useConfirm, useToast } from '@/components/ui';
import { CatalogThumb } from '@/components/ui/CatalogThumb';
import { catalogThumbUrl } from '@/api/catalog.api';
import { directorApi, type BatteryCell } from '@/api/director.api';
import { directorKeys, foremanKeys } from '@/api/queryKeys';
import CellFormModal from '@/features/control-panel/sections/batteries/CellFormModal';

interface CellsPanelProps {
    /** manage_system: the same permission every write route here requires. */
    canManage: boolean;
}

/** The maker, the form factor and the model, in the order the row reads them. */
const identityLine = (cell: BatteryCell): string =>
    [cell.manufacturer, cell.form_factor, cell.model].filter(Boolean).join(' · ');

/**
 * The three electrical values, or which of them the directory is still short of.
 *
 * All three or none is what the card editor asks of a cell: `derivedLines`
 * returns an empty list unless every one of them is filled in, because a
 * capacity without a voltage produces two of the four label lines and a blank
 * where the third belongs. So the row says «this cell cannot feed the
 * constructor» rather than showing the numbers it does have and leaving the
 * director to work out why the card offers nothing.
 */
const electrical = (cell: BatteryCell): { measured: string | null; missing: string[] } => {
    const { capacity_mah, nominal_voltage_mv, max_discharge_ma } = cell;

    const missing: string[] = [];
    if (capacity_mah === null) missing.push('ємність');
    if (nominal_voltage_mv === null) missing.push('напругу');
    if (max_discharge_ma === null) missing.push('струмовіддачу');
    if (capacity_mah === null || nominal_voltage_mv === null || max_discharge_ma === null) {
        return { measured: null, missing };
    }

    return {
        measured: `${capacity_mah} мАг · ${nominal_voltage_mv} мВ · ${max_discharge_ma} мА`,
        missing,
    };
};

/**
 * «Елементи» — the directory the fourth field of every article is picked from.
 *
 * Built like the scrap-reason dictionary (D-5), and for the same reason: the
 * cells are data, not code. The plant buys a new one and the constructor has to
 * offer it that afternoon, without a deploy.
 *
 * The two ways out are not interchangeable and the screen says so. «Вивести»
 * takes a cell out of the constructor and leaves it in every card whose article
 * already spells its code — which is every card built on it, because the code
 * is inside the name. «Видалити» is for the code typed wrong on Monday and
 * noticed on Tuesday; the server refuses it outright the moment one card is
 * built on the cell.
 */
export default function CellsPanel({ canManage }: CellsPanelProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [formOpen, setFormOpen] = useState(false);
    const [editing, setEditing] = useState<BatteryCell | null>(null);

    const { data: cells = [], isLoading } = useQuery({
        queryKey: directorKeys.cells(),
        // Retired ones included: this is the screen where they are brought back,
        // and the rows the migration captured out of legacy articles arrive
        // retired by definition.
        queryFn: () => directorApi.getCells(true),
    });

    const refresh = () => {
        void queryClient.invalidateQueries({ queryKey: directorKeys.cells() });
        // The catalogue card names the maker of the cell its article spells, and
        // the foreman's tablet groups its battery picker by that same maker — so
        // both lists are stale the moment a row here changes, and neither is
        // refetched by anything else on this screen.
        void queryClient.invalidateQueries({ queryKey: directorKeys.batteries() });
        void queryClient.invalidateQueries({ queryKey: foremanKeys.activeBatteries() });
    };

    const activeMut = useMutation({
        mutationFn: ({ id, isActive }: { id: number; isActive: boolean }) =>
            directorApi.setCellActive(id, isActive),
        onSuccess: (res, { isActive }) => {
            toast.success(
                isActive
                    ? `Елемент «${res.data.code}» повернуто в ужиток`
                    : `Елемент «${res.data.code}» виведено з ужитку`,
            );
            refresh();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const deleteMut = useMutation({
        mutationFn: (id: number) => directorApi.deleteCell(id),
        onSuccess: (res) => {
            toast.success(`Елемент «${res.data.code}» видалено з довідника`);
            refresh();
        },
        onError: (err: Error) => toast.error(err.message || 'Не вдалося видалити', 6000),
    });

    /**
     * Names what goes, and what the reversible half of the choice would do.
     *
     * The code is retyped because the button beside it looks nearly identical
     * and is entirely undoable — and because this one cannot be undone from any
     * screen once the server has accepted it.
     */
    const remove = async (cell: BatteryCell) => {
        const ok = await confirm({
            title: `Видалити елемент «${cell.code}»?`,
            message:
                'Зникне з довідника назавжди - конструктор більше не запропонує цей елемент. ' +
                'Якщо на ньому вже побудована хоча б одна картка батареї, видалення буде ' +
                'відхилено: код елемента є частиною артикула, і картку перейменувати не можна. ' +
                'Для елемента, який просто більше не купують, оберіть «Вивести» - його можна ' +
                'повернути.',
            requireText: cell.code,
            confirmLabel: 'Видалити назавжди',
            danger: true,
        });
        if (ok) deleteMut.mutate(cell.id);
    };

    const openForm = (cell: BatteryCell | null) => {
        setEditing(cell);
        setFormOpen(true);
    };

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Cpu size={16} aria-hidden="true" />
                        Довідник елементів
                    </span>
                }
                subtitle="З цих елементів складається артикул. Виведений елемент зникає з конструктора, але лишається в усіх картках, де його вже обрано."
                action={
                    canManage && (
                        <Button size="sm" onClick={() => openForm(null)}>
                            <Plus size={16} aria-hidden="true" />
                            Новий елемент
                        </Button>
                    )
                }
            />

            {isLoading ? (
                <div className="py-4 text-center text-sm font-semibold text-ink-subtle">
                    Завантаження…
                </div>
            ) : cells.length === 0 ? (
                <EmptyState
                    title="Елементів ще немає"
                    description="Поки довідник порожній, артикул можна ввести лише вручну - і картка залишиться без частин."
                />
            ) : (
                <div className="flex max-h-[50vh] flex-col gap-2 overflow-y-auto">
                    {cells.map((cell) => {
                        const { measured, missing } = electrical(cell);
                        return (
                            <div
                                key={cell.id}
                                className="flex flex-col gap-3 rounded-md border border-line bg-canvas px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between"
                            >
                                {/* A cell is a thing a person holds: two 21700s
                                    from different makers differ by a code in
                                    this list and by the print on the wrapper in
                                    the hand. */}
                                <CatalogThumb
                                    src={catalogThumbUrl('cell', cell.id, cell.media)}
                                    label={cell.code}
                                    size="sm"
                                    className="hidden sm:block"
                                />
                                <div className="min-w-0 sm:flex-1">
                                    <div className="flex flex-wrap items-center gap-2">
                                        <span
                                            className={`font-semibold ${
                                                cell.is_active
                                                    ? 'text-ink'
                                                    : 'text-ink-subtle line-through'
                                            }`}
                                        >
                                            {cell.code}
                                        </span>
                                        {/* The server composes «Виробник не вказано» itself, so
                                            the row prints the maker slot it was given rather than
                                            inventing a second wording for the same fact. Muted
                                            because it is the absence of a value, not a value. */}
                                        <span
                                            className={`truncate text-sm ${
                                                cell.manufacturer_code === null
                                                    ? 'text-ink-subtle'
                                                    : 'text-ink-muted'
                                            }`}
                                        >
                                            {identityLine(cell)}
                                        </span>
                                    </div>

                                    {measured !== null ? (
                                        <div className="mt-1 text-sm text-ink-muted">
                                            {measured}
                                        </div>
                                    ) : (
                                        <div className="mt-1 text-sm text-warning">
                                            {missing.length === 3
                                                ? 'характеристики не вказано'
                                                : `не вказано: ${missing.join(', ')}`}{' '}
                                            - конструктор не зможе підставити рядки наклейки
                                        </div>
                                    )}

                                    {cell.datasheet_url && (
                                        <a
                                            href={cell.datasheet_url}
                                            target="_blank"
                                            rel="noreferrer"
                                            className="mt-1 inline-block text-sm text-accent-text underline"
                                        >
                                            Datasheet
                                        </a>
                                    )}
                                </div>

                                <div className="flex shrink-0 flex-wrap items-center gap-3">
                                    <Badge tone={cell.is_active ? 'success' : 'warning'} size="sm">
                                        {cell.is_active ? 'В ужитку' : 'Виведений'}
                                    </Badge>
                                    {canManage && (
                                        <>
                                            <Button
                                                type="button"
                                                variant="outline"
                                                size="sm"
                                                className="whitespace-nowrap"
                                                onClick={() => openForm(cell)}
                                            >
                                                Змінити
                                            </Button>
                                            <Button
                                                type="button"
                                                variant={cell.is_active ? 'outline' : 'secondary'}
                                                size="sm"
                                                className="whitespace-nowrap"
                                                disabled={activeMut.isPending}
                                                onClick={() =>
                                                    activeMut.mutate({
                                                        id: cell.id,
                                                        isActive: !cell.is_active,
                                                    })
                                                }
                                            >
                                                {cell.is_active ? 'Вивести' : 'Повернути'}
                                            </Button>
                                            <Button
                                                type="button"
                                                variant="danger"
                                                size="icon"
                                                aria-label={`Видалити елемент «${cell.code}»`}
                                                isLoading={
                                                    deleteMut.isPending &&
                                                    deleteMut.variables === cell.id
                                                }
                                                onClick={() => void remove(cell)}
                                            >
                                                <Trash2 size={16} aria-hidden="true" />
                                            </Button>
                                        </>
                                    )}
                                </div>
                            </div>
                        );
                    })}
                </div>
            )}

            {/* Mounted only while it is open, so the form is initialised from the
                row each time it opens: one cell's half-typed capacity must not
                appear in the next cell's field. */}
            {formOpen && (
                <CellFormModal
                    cell={editing}
                    onClose={() => setFormOpen(false)}
                    onSaved={refresh}
                />
            )}
        </Card>
    );
}

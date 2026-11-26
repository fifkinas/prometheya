import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ExternalLink, Plus, Table2 } from 'lucide-react';

import {
    productionApi,
    QR_SHEET_PAGE_SIZE,
    type TableWithDevices,
    type WorkplaceWithBinding,
} from '@/api/production.api';
import { personnelKeys, productionKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    Input,
    Modal,
    Select,
    Skeleton,
    useToast,
} from '@/components/ui';
import QuickTableForm from '@/features/hall/QuickTableForm';
import TableInspector from '@/features/hall/TableInspector';
import { standsLine, tableMatches } from '@/features/hall/tableWords';
import { stationKindLabel } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';

import IdleThresholdForm from './IdleThresholdForm';
import PickModeForm from './PickModeForm';

/** A row of the list: the table and, once read, its zone and devices. */
interface Line {
    table: WorkplaceWithBinding;
    facts: TableWithDevices | undefined;
}

const CELL = 'px-3 py-2';
const HEAD = 'px-3 py-2 font-semibold';

/**
 * «Столи» («Я-20», plan P-161 D4): the list of every table, in the scheme's
 * order, and the one card each opens.
 *
 * The columns are what a person looks a table up by — zone, code, name,
 * stage, state, what stands on it, who sits there — and the search takes a
 * code or a name, ignoring case, spaces and underscores. A row opens the same
 * table card the scheme and the board open (`TableInspector`); every change
 * is made there. «+ Додати стіл» is the picker's quick form.
 *
 * Tables the scheme does not place are a group of their own, «Прибрані»,
 * each with «Повернути на схему»: pick a zone, and the server stands the
 * table in it, still switched off.
 *
 * The QR sheet links stay in the header — a sheet is a PNG the browser
 * prints, one link per page past 35 tables.
 */
export default function WorkplacesCard({ canManageDevices = false }: { canManageDevices?: boolean }) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const [query, setQuery] = useState('');
    const [adding, setAdding] = useState(false);
    const [openId, setOpenId] = useState<number | null>(null);
    const [returning, setReturning] = useState<{ id: number; zone: string } | null>(null);
    const [failure, setFailure] = useState<string | null>(null);

    const { data, isPending, isError, error, dataUpdatedAt } = useQuery({
        queryKey: productionKeys.workplaces(),
        queryFn: () => productionApi.getWorkplaces(),
    });
    const devices = useQuery({
        queryKey: productionKeys.tableDevices(),
        queryFn: () => productionApi.getTableDevices(),
    });

    const place = useMutation({
        mutationFn: ({ id, zone }: { id: number; zone: string }) =>
            productionApi.placeWorkplace(id, { zone_item_id: zone }),
        onMutate: () => setFailure(null),
        onSuccess: (placed) => {
            setReturning(null);
            if (placed.notice) toast.info(placed.notice, 8000);
            void queryClient.invalidateQueries({ queryKey: personnelKeys.boards() });
            void queryClient.invalidateQueries({ queryKey: productionKeys.hall() });
        },
        onError: (err) => setFailure(stationErrorText(err)),
        onSettled: () => {
            void queryClient.invalidateQueries({ queryKey: productionKeys.all });
            void queryClient.invalidateQueries({ queryKey: personnelKeys.tables() });
        },
    });

    const zones = devices.data?.zones ?? [];
    const rowsById = new Map((data ?? []).map((table) => [table.id, table]));
    // The scheme's order is the devices read's; the list's own order (also the
    // scheme's since «Я-19») stands in until it arrives.
    const ordered: Line[] = devices.data
        ? devices.data.tables.flatMap((facts) => {
              const table = rowsById.get(facts.id);
              return table ? [{ table, facts }] : [];
          })
        : (data ?? []).map((table) => ({ table, facts: undefined }));
    const shown = ordered.filter((line) => tableMatches(line.table, query));
    const placed = shown.filter((line) => line.facts?.on_scheme !== false);
    const putAway = shown.filter((line) => line.facts?.on_scheme === false);
    const open = openId === null ? undefined : rowsById.get(openId);

    // The sheet is opened by a link and never fetched, so the card counts its
    // pages itself, by the rule the server applies before it refuses a page
    // past the end. One page keeps the single link it has always had.
    const activeTables = (data ?? []).filter((workplace) => workplace.is_active).length;
    const sheets = Array.from(
        { length: Math.max(1, Math.ceil(activeTables / QR_SHEET_PAGE_SIZE)) },
        (_, index) => index + 1,
    );

    const row = ({ table, facts }: Line, away: boolean) => (
        // The code cell carries the keyboard's way in; the row is a wider target.
        // eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-noninteractive-element-interactions
        <tr
            key={table.id}
            className="cursor-pointer border-t border-line align-middle hover:bg-surface-hover"
            onClick={() => setOpenId(table.id)}
        >
            <td className={`${CELL} text-ink-muted`}>{facts?.zone?.label ?? '—'}</td>
            <td className={`${CELL} font-mono text-ink`}>
                <button
                    type="button"
                    className="font-mono text-ink underline-offset-2 hover:underline"
                    aria-label={`Відкрити стіл ${table.code}`}
                    onClick={(event) => {
                        event.stopPropagation();
                        setOpenId(table.id);
                    }}
                >
                    {table.code}
                </button>
            </td>
            <td className={`${CELL} font-semibold text-ink`}>{table.label_uk}</td>
            <td className={`${CELL} text-ink-muted`}>
                {stationKindLabel(table.station_kind) ?? 'Без етапу'}
            </td>
            <td className={CELL}>
                <Badge tone={table.is_active ? 'success' : 'neutral'}>
                    {table.is_active ? 'Увімкнений' : 'Вимкнений'}
                </Badge>
            </td>
            <td className={`${CELL} text-ink-muted`}>
                {facts && facts.devices.length > 0 ? standsLine(facts) : '—'}
            </td>
            <td className={CELL}>
                {table.binding ? (
                    <span className="text-ink">{table.binding.full_name}</span>
                ) : (
                    <span className="text-ink-subtle">нікого</span>
                )}
            </td>
            {away && (
                // The return is chosen in the row itself: a zone and a press.
                // eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-noninteractive-element-interactions
                <td className={`${CELL} text-right`} onClick={(event) => event.stopPropagation()}>
                    {returning?.id === table.id ? (
                        <span className="flex flex-wrap items-end justify-end gap-2">
                            <span className="min-w-0 basis-40">
                                <Select
                                    selectSize="sm"
                                    aria-label={`Зона для столу ${table.code}`}
                                    options={zones.map((zone) => ({
                                        value: zone.id,
                                        label: zone.label || 'Зона без назви',
                                    }))}
                                    value={returning.zone}
                                    onChange={(event) =>
                                        setReturning({ id: table.id, zone: event.target.value })
                                    }
                                />
                            </span>
                            <Button
                                size="sm"
                                variant="primary"
                                isLoading={place.isPending}
                                disabled={returning.zone === ''}
                                onClick={() => place.mutate(returning)}
                            >
                                Поставити в зону
                            </Button>
                            <Button size="sm" variant="ghost" onClick={() => setReturning(null)}>
                                Скасувати
                            </Button>
                        </span>
                    ) : (
                        <Button
                            size="sm"
                            variant="outline"
                            disabled={zones.length === 0}
                            title={zones.length === 0 ? 'На схемі залу немає зон.' : undefined}
                            onClick={() => setReturning({ id: table.id, zone: zones[0]?.id ?? '' })}
                        >
                            Повернути на схему
                        </Button>
                    )}
                </td>
            )}
        </tr>
    );

    const head = (away: boolean) => (
        <thead className="bg-surface-raised">
            <tr className="text-left text-xs uppercase tracking-wide text-ink-muted">
                <th scope="col" className={HEAD}>
                    Зона
                </th>
                <th scope="col" className={HEAD}>
                    Код
                </th>
                <th scope="col" className={HEAD}>
                    Назва
                </th>
                <th scope="col" className={HEAD}>
                    Етап
                </th>
                <th scope="col" className={HEAD}>
                    Стан
                </th>
                <th scope="col" className={HEAD}>
                    Пристрої
                </th>
                <th scope="col" className={HEAD}>
                    За столом
                </th>
                {away && (
                    <th scope="col" className={HEAD}>
                        <span className="sr-only">Дії</span>
                    </th>
                )}
            </tr>
        </thead>
    );

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Table2 size={16} aria-hidden="true" />
                        Столи
                    </span>
                }
                subtitle="Кожен стіл цеху. Рядок відкриває картку столу — ту саму, що на схемі залу."
                action={
                    <div className="flex flex-wrap items-center gap-2">
                        {sheets.map((page) => (
                            <a
                                key={page}
                                href={productionApi.qrSheetUrl(
                                    dataUpdatedAt,
                                    sheets.length > 1 ? page : undefined,
                                )}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex items-center gap-2 rounded-md border border-line px-3 py-2 text-sm font-semibold text-ink hover:border-line-strong"
                            >
                                <ExternalLink size={14} aria-hidden="true" />
                                {sheets.length > 1
                                    ? `Аркуш ${page} з ${sheets.length}`
                                    : 'Відкрити аркуш QR-кодів'}
                            </a>
                        ))}
                        <Button size="sm" variant="primary" onClick={() => setAdding(true)}>
                            <Plus size={14} aria-hidden="true" />
                            Додати стіл
                        </Button>
                    </div>
                }
            />

            {failure && (
                <p
                    role="alert"
                    className="mb-4 rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                >
                    {failure}
                </p>
            )}

            {adding && (
                <div className="mb-4 max-w-md">
                    <QuickTableForm
                        zones={zones}
                        submitLabel="Створити стіл"
                        onCancel={() => setAdding(false)}
                        onCreated={(made) => {
                            setAdding(false);
                            // «Я-19» D1: a new table is off until somebody
                            // switches it on or puts a device on it.
                            toast.success(
                                `Стіл «${made.label_uk}» (${made.code}) створено вимкненим.` +
                                    (made.notice ? ` ${made.notice}` : ''),
                            );
                            void queryClient.invalidateQueries({
                                queryKey: personnelKeys.boards(),
                            });
                        }}
                    />
                </div>
            )}

            <div className="mb-3 max-w-sm">
                <Input
                    inputSize="sm"
                    label="Пошук"
                    placeholder="Код або назва"
                    autoComplete="off"
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                />
            </div>

            {isPending ? (
                <Skeleton lines={4} />
            ) : isError ? (
                <p role="alert" className="text-sm text-danger">
                    {stationErrorText(error)}
                </p>
            ) : data.length === 0 ? (
                <p className="text-sm text-ink-muted">
                    Жодного столу ще немає. Додайте перший кнопкою «Додати стіл».
                </p>
            ) : (
                <div className="flex flex-col gap-4">
                    {devices.isError && (
                        <p role="alert" className="m-0 text-sm text-danger">
                            {stationErrorText(devices.error)}
                        </p>
                    )}
                    {placed.length === 0 && putAway.length === 0 ? (
                        <p className="m-0 text-sm text-ink-muted">
                            За «{query}» столів не знайдено.
                        </p>
                    ) : null}
                    {placed.length > 0 && (
                        <div className="overflow-x-auto rounded-md border border-line">
                            <table className="w-full min-w-[760px] border-collapse text-sm">
                                {head(false)}
                                <tbody>{placed.map((line) => row(line, false))}</tbody>
                            </table>
                        </div>
                    )}
                    {putAway.length > 0 && (
                        <section aria-label="Прибрані" className="flex flex-col gap-2">
                            <h3 className="m-0 text-sm font-semibold text-ink">Прибрані</h3>
                            <p className="m-0 text-xs text-ink-muted">
                                Столи, яких немає на схемі залу. Вони вимкнені й тримають свої
                                скани.
                            </p>
                            <div className="overflow-x-auto rounded-md border border-line">
                                <table className="w-full min-w-[900px] border-collapse text-sm">
                                    {head(true)}
                                    <tbody>{putAway.map((line) => row(line, true))}</tbody>
                                </table>
                            </div>
                        </section>
                    )}
                </div>
            )}

            <IdleThresholdForm />
            <PickModeForm />

            <Modal
                isOpen={open !== undefined}
                onClose={() => setOpenId(null)}
                title={open ? `Стіл «${open.label_uk}»` : 'Стіл'}
                size="md"
            >
                {open && (
                    <TableInspector
                        workplaceId={open.id}
                        canProduction
                        canDevices={canManageDevices}
                        seatActions
                        onRemoved={() => setOpenId(null)}
                    />
                )}
            </Modal>
        </Card>
    );
}

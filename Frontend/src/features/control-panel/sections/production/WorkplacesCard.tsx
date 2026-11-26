import { useState, type SyntheticEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ExternalLink, Plus, QrCode, Table2, UserMinus, UserPlus, Users } from 'lucide-react';

import {
    productionApi,
    QR_SHEET_PAGE_SIZE,
    StationKindSchema,
    type StationKind,
    type WorkplaceWithBinding,
} from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import {
    Button,
    Card,
    CardHeader,
    Input,
    Select,
    Skeleton,
    Switch,
    useConfirm,
    useToast,
    type SelectOption,
} from '@/components/ui';
import { STATION_KIND_LABELS, stationKindLabel } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';
import IdleThresholdForm from './IdleThresholdForm';
import PickModeForm from './PickModeForm';
import { kyivClock } from './kyivClock';
import SeatDialog from './SeatDialog';
import TableAccessDialog from './TableAccessDialog';
import {
    ANYONE,
    accessLabels,
    accessSaved,
    shutsOutOccupant,
    shutsOutQuestion,
} from './tableAccess';
import { useSeating } from './useSeating';

/** The server's own rule for a table code, word for word (production_service.WORKPLACE_CODE_RULE). */
const CODE_RULE = 'Код столу — латиниця, цифри й підкреслення, до 16 символів';

const KIND_OPTIONS: SelectOption[] = [
    { value: '', label: 'Без етапу' },
    ...StationKindSchema.options.map((kind) => ({ value: kind, label: STATION_KIND_LABELS[kind] })),
];

const kindOf = (value: string): StationKind | null =>
    StationKindSchema.safeParse(value).success ? (value as StationKind) : null;

interface Draft {
    label: string;
    kind: string;
}

/**
 * «Столи»: the tables that scan, who holds each one, and their QR sheet («З-8»).
 *
 * The plan gives this no screen of its own, yet the pilot cannot start
 * without one: every station is a `workplaces` row, and until this card the
 * only way to add one was SQL. So it is the least that answers «add a table,
 * rename it, switch it off, print its code» — manage_production only, which
 * is the right the routes themselves ask for.
 *
 * A table is switched off, never deleted: where a scan happened outlives the
 * furniture, and the code is on a laminated sticker. For the same reason the
 * code is fixed once created and only the name and the stage change.
 */
export default function WorkplacesCard() {
    const queryClient = useQueryClient();
    const toast = useToast();
    const confirm = useConfirm();

    const [code, setCode] = useState('');
    const [label, setLabel] = useState('');
    const [kind, setKind] = useState('');
    const [editing, setEditing] = useState<{ id: number; draft: Draft } | null>(null);
    const [narrowing, setNarrowing] = useState<WorkplaceWithBinding | null>(null);
    const [failure, setFailure] = useState<string | null>(null);

    const { data, isPending, isError, error, dataUpdatedAt } = useQuery({
        queryKey: productionKeys.workplaces(),
        queryFn: () => productionApi.getWorkplaces(),
    });

    // Which machines a table may be sent to, and what prints for a table that
    // names none. Both come from one route so the select and the sentence that
    // warns about emptying it can never disagree.
    const choices = useQuery({
        queryKey: productionKeys.tablePrinters(),
        queryFn: () => productionApi.getTablePrinters(),
    });

    // The posts a table may be narrowed to. Asked once for the whole card and
    // read by every row: the dialog ticks codes, the rows print labels, and
    // both must be saying the same thing about the same dictionary.
    const posts = useQuery({
        queryKey: productionKeys.postOptions(),
        queryFn: () => productionApi.getPostOptions(),
    });
    const postOptions = posts.data ?? [];

    // «Посадити» / «Звільнити» («Р-18»): the same flow the foreman's phone
    // runs, its refusals landing in this card's own failure line.
    const seating = useSeating(setFailure);

    // Every change moves the stations too — a renamed table's header, a table
    // switched off refusing its next scan — so the whole branch is refreshed.
    const refresh = () => queryClient.invalidateQueries({ queryKey: productionKeys.all });

    const create = useMutation({
        mutationFn: () =>
            productionApi.createWorkplace({
                code: code.trim(),
                station_kind: kindOf(kind),
                label_uk: label.trim(),
            }),
        onSuccess: (workplace) => {
            setCode('');
            setLabel('');
            setKind('');
            setFailure(null);
            // «Я-19» D1: a new table is off until somebody switches it on or
            // puts a device on it; the server's sentence says where it stands.
            toast.success(
                `Стіл «${workplace.label_uk}» додано вимкненим.` +
                    (workplace.notice ? ` ${workplace.notice}` : ''),
            );
        },
        onError: (err) => setFailure(stationErrorText(err)),
        onSettled: refresh,
    });

    // Two mutations, not one: a switch flipped on one table must not spin the
    // Save of the row being edited, disable every other switch, or — on its
    // success — close that edit and drop the draft (review, 11.09.2026).
    const toggle = useMutation({
        mutationFn: ({ id, active }: { id: number; active: boolean }) =>
            productionApi.updateWorkplace(id, { is_active: active }),
        onMutate: () => setFailure(null),
        onError: (err) => setFailure(stationErrorText(err)),
        onSettled: refresh,
    });

    const save = useMutation({
        mutationFn: ({
            id,
            patch,
        }: {
            id: number;
            patch: Parameters<typeof productionApi.updateWorkplace>[1];
        }) => productionApi.updateWorkplace(id, patch),
        onMutate: () => setFailure(null),
        onSuccess: () => setEditing(null),
        onError: (err) => setFailure(stationErrorText(err)),
        onSettled: refresh,
    });

    // Its own mutation for the same reason `toggle` is not `save`: a printer
    // chosen on one row must not close the editor open on another and drop
    // whatever was typed into it.
    const point = useMutation({
        mutationFn: ({ id, printerId }: { id: number; printerId: number | null }) =>
            productionApi.updateWorkplace(id, { printer_id: printerId }),
        onMutate: () => setFailure(null),
        onError: (err) => setFailure(stationErrorText(err)),
        onSettled: () => {
            void refresh();
            // «Принтери столів» lists which tables each printer serves.
            void queryClient.invalidateQueries({ queryKey: productionKeys.tablePrinters() });
        },
    });

    // Its own mutation, like `toggle` and `point`: the dialog closes on its own
    // success and must not close an editor open on another row.
    const narrow = useMutation({
        mutationFn: ({ id, posts: allowed }: { id: number; posts: string[] | null }) =>
            productionApi.updateWorkplace(id, { allowed_posts: allowed }),
        onMutate: () => setFailure(null),
        onSuccess: (workplace) => {
            setNarrowing(null);
            toast.success(
                accessSaved(workplace.label_uk, accessLabels(workplace.allowed_posts, postOptions)),
            );
        },
        onError: (err) => setFailure(stationErrorText(err)),
        onSettled: refresh,
    });

    const togglingId = toggle.isPending ? toggle.variables?.id : undefined;
    const pointingId = point.isPending ? point.variables?.id : undefined;

    const fallbackLabel = choices.data?.fallback_label ?? null;
    const printerOptions: SelectOption[] = [
        { value: '', label: 'Без власного принтера' },
        ...(choices.data?.printers ?? []).map((printer) => ({
            value: String(printer.id),
            label: printer.is_active ? printer.label_uk : `${printer.label_uk} (вимкнений)`,
        })),
    ];

    /**
     * Point this table at a machine, or take its machine away.
     *
     * Choosing a printer is reversible and asks nothing. Emptying the field is
     * reversible too, but it does not read as what it does: the labels do not
     * stop, they start coming out in the server room, and whoever is standing
     * at the table finds that out by walking there. So the empty option names
     * the machine that would print instead, and waits for a yes.
     */
    const pointAtPrinter = async (workplace: WorkplaceWithBinding, value: string) => {
        const printerId = value === '' ? null : Number(value);
        if (printerId === null && workplace.printer_id !== null) {
            const yes = await confirm({
                title: `Зняти принтер зі столу «${workplace.label_uk}»?`,
                message: fallbackLabel
                    ? `Етикетки столу «${workplace.label_uk}» друкуватиме «${fallbackLabel}» у серверній — по них треба буде ходити.`
                    : `Етикетки столу «${workplace.label_uk}» не буде на чому друкувати: жодному принтеру не призначено наклейку «Етикетка виробу».`,
                confirmLabel: 'Зняти принтер',
            });
            if (!yes) return;
        }
        point.mutate({ id: workplace.id, printerId });
    };

    /**
     * Switch a table off, asking first when somebody is standing at it.
     *
     * Switching off used to be refused while a table was held. Since «О-4» it
     * releases the occupant itself, with the reason «стіл вимкнено», and ends
     * his station session -- which the switch cannot undo: flipping it back on
     * leaves an empty table, and the person binds again. So the one direction
     * that spends somebody's seat asks, and names whose.
     */
    const setActive = async (workplace: WorkplaceWithBinding, active: boolean) => {
        if (!active && workplace.binding) {
            const yes = await confirm({
                title: `Вимкнути стіл «${workplace.label_uk}», за яким стоїть ${workplace.binding.full_name}?`,
                message: `${workplace.binding.full_name} втратить це місце: закріплення закриється, а сеанс станції завершиться. Увімкнення столу назад його не поверне — він закріплюється заново.`,
                confirmLabel: 'Вимкнути стіл',
            });
            if (!yes) return;
        }
        toggle.mutate({ id: workplace.id, active });
    };

    /**
     * Write the restriction, asking first when it shuts out the person at the table.
     *
     * Narrowing is reversible and takes one tap to undo, so it asks nothing in
     * the ordinary case. The case it asks about is the one nobody sees from
     * the panel: somebody is standing at that table right now, and after the
     * save the list no longer has their post. Their own binding holds until
     * the shift ends — the gate sits after the idempotent return — so what
     * they lose is the NEXT one, which is exactly what the sentence says.
     */
    const saveAccess = async (workplace: WorkplaceWithBinding, allowed: string[] | null) => {
        const named = accessLabels(allowed, postOptions);
        if (shutsOutOccupant(workplace, named)) {
            if (!(await confirm(shutsOutQuestion(workplace, named)))) return;
        }
        narrow.mutate({ id: workplace.id, posts: allowed });
    };

    const submitNew = (event: SyntheticEvent) => {
        event.preventDefault();
        create.mutate();
    };

    const saveEdit = (workplace: WorkplaceWithBinding) => {
        if (!editing) return;
        save.mutate({
            id: workplace.id,
            patch: {
                label_uk: editing.draft.label.trim(),
                station_kind: kindOf(editing.draft.kind),
            },
        });
    };

    // The sheet is opened by a link and never fetched, so the card counts its
    // pages itself, by the rule the server applies before it refuses a page
    // past the end. One page keeps the single link it has always had.
    const activeTables = (data ?? []).filter((workplace) => workplace.is_active).length;
    const sheets = Array.from(
        { length: Math.max(1, Math.ceil(activeTables / QR_SHEET_PAGE_SIZE)) },
        (_, index) => index + 1,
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
                subtitle="Кожна станція і кожен стіл, що сканує, — окремий рядок. Вимкнений стіл відмовляє у скануванні."
                action={
                    // Plain links, opened in a tab: a sheet is a PNG the
                    // browser prints itself. The version is when the list was
                    // last read, so a table added a moment ago is on the sheet.
                    // A shop past one sheet gets a link per page, in the order
                    // the pages are cut and handed out («О-3»).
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

            {isPending ? (
                <Skeleton lines={4} />
            ) : isError ? (
                <p role="alert" className="text-sm text-danger">
                    {stationErrorText(error)}
                </p>
            ) : data.length === 0 ? (
                <p className="text-sm text-ink-muted">
                    Жодного столу ще немає. Додайте перший нижче — його код стане адресою станції.
                </p>
            ) : (
                <div className="overflow-x-auto rounded-md border border-line">
                    <table className="w-full min-w-[1040px] border-collapse text-sm">
                        <thead className="bg-surface-raised">
                            <tr className="text-left text-xs uppercase tracking-wide text-ink-muted">
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Код
                                </th>
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Назва
                                </th>
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Етап
                                </th>
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Хто працює
                                </th>
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Увімкнено
                                </th>
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    За столом
                                </th>
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Принтер
                                </th>
                                <th scope="col" className="px-3 py-2">
                                    <span className="sr-only">Дії</span>
                                </th>
                            </tr>
                        </thead>
                        <tbody>
                            {data.map((workplace) => {
                                const draft = editing?.id === workplace.id ? editing.draft : null;
                                const access = accessLabels(workplace.allowed_posts, postOptions);
                                return (
                                    <tr
                                        key={workplace.id}
                                        className="border-t border-line align-middle"
                                    >
                                        <td className="px-3 py-2 font-mono text-ink">
                                            {workplace.code}
                                        </td>
                                        <td className="px-3 py-2">
                                            {draft ? (
                                                <Input
                                                    inputSize="sm"
                                                    aria-label={`Назва столу ${workplace.code}`}
                                                    value={draft.label}
                                                    onChange={(e) =>
                                                        setEditing({
                                                            id: workplace.id,
                                                            draft: {
                                                                ...draft,
                                                                label: e.target.value,
                                                            },
                                                        })
                                                    }
                                                />
                                            ) : (
                                                <span className="font-semibold text-ink">
                                                    {workplace.label_uk}
                                                </span>
                                            )}
                                        </td>
                                        <td className="px-3 py-2">
                                            {draft ? (
                                                <Select
                                                    selectSize="sm"
                                                    aria-label={`Етап столу ${workplace.code}`}
                                                    options={KIND_OPTIONS}
                                                    value={draft.kind}
                                                    onChange={(e) =>
                                                        setEditing({
                                                            id: workplace.id,
                                                            draft: {
                                                                ...draft,
                                                                kind: e.target.value,
                                                            },
                                                        })
                                                    }
                                                />
                                            ) : (
                                                <span className="text-ink-muted">
                                                    {stationKindLabel(workplace.station_kind) ??
                                                        'Без етапу'}
                                                </span>
                                            )}
                                        </td>
                                        <td className="px-3 py-2">
                                            {/* One tap from the row, not from a
                                                settings screen: a shift lead
                                                narrows a table while the shift
                                                runs, and the row is where he is
                                                already looking. It stays
                                                readable while «Змінити» is open
                                                on this row -- the two edit
                                                different fields and the dialog
                                                saves on its own. */}
                                            <Button
                                                size="sm"
                                                variant="ghost"
                                                className="max-w-[13rem] justify-start rounded-md px-2 py-1"
                                                aria-label={`Хто працює за столом ${workplace.code}`}
                                                onClick={() => setNarrowing(workplace)}
                                            >
                                                <Users size={14} aria-hidden="true" />
                                                <span className="truncate">
                                                    {access.length === 0
                                                        ? ANYONE
                                                        : access.join(', ')}
                                                </span>
                                            </Button>
                                        </td>
                                        <td className="px-3 py-2">
                                            {/* Switching on is reversible and acts
                                                at once; switching off spends a
                                                seat, so `setActive` asks. */}
                                            <Switch
                                                checked={workplace.is_active}
                                                disabled={togglingId === workplace.id}
                                                label={
                                                    <span className="sr-only">
                                                        Стіл {workplace.label_uk} увімкнено
                                                    </span>
                                                }
                                                onChange={(checked) => {
                                                    void setActive(workplace, checked);
                                                }}
                                            />
                                        </td>
                                        <td className="px-3 py-2">
                                            {/* Who holds the table, and the two
                                                acts on that fact («Р-18»): a
                                                person without a phone is seated
                                                from here, one who left is
                                                released. A switched-off table
                                                refuses a bind, so it offers
                                                neither. */}
                                            <span className="flex flex-col items-start gap-1">
                                                {workplace.binding ? (
                                                    <span className="flex flex-col">
                                                        <span className="text-ink">
                                                            {workplace.binding.full_name}
                                                        </span>
                                                        <span className="text-xs text-ink-muted">
                                                            з{' '}
                                                            {kyivClock(workplace.binding.bound_at)}
                                                        </span>
                                                    </span>
                                                ) : (
                                                    <span className="text-ink-subtle">нікого</span>
                                                )}
                                                {workplace.is_active && (
                                                    <span className="flex gap-1">
                                                        <Button
                                                            size="sm"
                                                            variant="ghost"
                                                            className="px-2 py-1"
                                                            disabled={
                                                                seating.busyCode === workplace.code
                                                            }
                                                            aria-label={`Посадити за стіл ${workplace.code}`}
                                                            onClick={() =>
                                                                seating.openSeat(workplace)
                                                            }
                                                        >
                                                            <UserPlus
                                                                size={14}
                                                                aria-hidden="true"
                                                            />
                                                            {workplace.binding
                                                                ? 'Пересадити'
                                                                : 'Посадити'}
                                                        </Button>
                                                        {workplace.binding && (
                                                            <Button
                                                                size="sm"
                                                                variant="ghost"
                                                                className="px-2 py-1"
                                                                disabled={
                                                                    seating.busyCode ===
                                                                    workplace.code
                                                                }
                                                                aria-label={`Звільнити стіл ${workplace.code}`}
                                                                onClick={() =>
                                                                    void seating.free(workplace)
                                                                }
                                                            >
                                                                <UserMinus
                                                                    size={14}
                                                                    aria-hidden="true"
                                                                />
                                                                Звільнити
                                                            </Button>
                                                        )}
                                                    </span>
                                                )}
                                            </span>
                                        </td>
                                        <td className="px-3 py-2">
                                            {/* Only a table that mints labels
                                                has anywhere to print them: the
                                                server refuses the pointer on
                                                every other kind, and a select
                                                on all of them would be sixty
                                                boxes offering one refusal. */}
                                            {workplace.station_kind === 'assembly' ? (
                                                <Select
                                                    selectSize="sm"
                                                    aria-label={`Принтер столу ${workplace.code}`}
                                                    options={printerOptions}
                                                    disabled={
                                                        pointingId === workplace.id ||
                                                        choices.isPending
                                                    }
                                                    value={
                                                        workplace.printer_id === null
                                                            ? ''
                                                            : String(workplace.printer_id)
                                                    }
                                                    onChange={(e) =>
                                                        void pointAtPrinter(
                                                            workplace,
                                                            e.target.value,
                                                        )
                                                    }
                                                />
                                            ) : (
                                                <span className="text-xs text-ink-subtle">
                                                    не друкує етикетки виробів
                                                </span>
                                            )}
                                        </td>
                                        <td className="px-3 py-2 text-right">
                                            {draft ? (
                                                <span className="flex justify-end gap-2">
                                                    <Button
                                                        size="sm"
                                                        variant="primary"
                                                        isLoading={save.isPending}
                                                        disabled={draft.label.trim() === ''}
                                                        onClick={() => saveEdit(workplace)}
                                                    >
                                                        Зберегти
                                                    </Button>
                                                    <Button
                                                        size="sm"
                                                        variant="ghost"
                                                        onClick={() => setEditing(null)}
                                                    >
                                                        Скасувати
                                                    </Button>
                                                </span>
                                            ) : (
                                                <span className="flex justify-end gap-2">
                                                    {/* A plain link, like the
                                                        sheet above: the PNG
                                                        opens in a tab and the
                                                        office printer does the
                                                        rest. One table, for a
                                                        sticker that wore out.
                                                        A switched-off table
                                                        refuses every scan and
                                                        every bind, so its
                                                        sticker would be paper
                                                        spent on a refusal —
                                                        the reason sits on the
                                                        control, not behind a
                                                        click, and the route
                                                        refuses it too. */}
                                                    {workplace.is_active ? (
                                                        <a
                                                            href={productionApi.workplaceQrUrl(
                                                                workplace.id,
                                                            )}
                                                            target="_blank"
                                                            rel="noopener noreferrer"
                                                            aria-label={`Наклейка столу ${workplace.code}`}
                                                            className="inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1.5 text-sm font-semibold text-ink hover:border-line-strong"
                                                        >
                                                            <QrCode size={14} aria-hidden="true" />
                                                            Наклейка
                                                        </a>
                                                    ) : (
                                                        <span
                                                            aria-disabled="true"
                                                            title="Стіл вимкнено — наклейка не друкується."
                                                            aria-label={`Наклейка столу ${workplace.code}: стіл вимкнено — наклейка не друкується`}
                                                            className="inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1.5 text-sm font-semibold text-ink-muted"
                                                        >
                                                            <QrCode size={14} aria-hidden="true" />
                                                            Наклейка
                                                        </span>
                                                    )}
                                                    <Button
                                                        size="sm"
                                                        variant="secondary"
                                                        aria-label={`Змінити стіл ${workplace.code}`}
                                                        onClick={() =>
                                                            setEditing({
                                                                id: workplace.id,
                                                                draft: {
                                                                    label: workplace.label_uk,
                                                                    kind:
                                                                        workplace.station_kind ??
                                                                        '',
                                                                },
                                                            })
                                                        }
                                                    >
                                                        Змінити
                                                    </Button>
                                                </span>
                                            )}
                                        </td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </div>
            )}

            <form
                onSubmit={submitNew}
                className="mt-6 grid gap-3 border-t border-line pt-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)_minmax(0,1fr)_auto] sm:items-end"
            >
                <Input
                    inputSize="sm"
                    label="Код"
                    hint={CODE_RULE}
                    autoComplete="off"
                    value={code}
                    onChange={(e) => setCode(e.target.value)}
                />
                <Input
                    inputSize="sm"
                    label="Назва на станції"
                    autoComplete="off"
                    value={label}
                    onChange={(e) => setLabel(e.target.value)}
                />
                <Select
                    selectSize="sm"
                    label="Етап"
                    options={KIND_OPTIONS}
                    value={kind}
                    onChange={(e) => setKind(e.target.value)}
                />
                <Button
                    type="submit"
                    size="sm"
                    variant="primary"
                    isLoading={create.isPending}
                    disabled={code.trim() === '' || label.trim() === ''}
                >
                    <Plus size={14} aria-hidden="true" />
                    Додати стіл
                </Button>
            </form>

            <IdleThresholdForm />
            <PickModeForm />

            {/* Mounted only while a row is picked, so the dialog always opens on
                the restriction that row carries now -- a dialog kept mounted
                with a `open` flag would show the list the panel held before the
                last refresh. */}
            {seating.seating && (
                <SeatDialog
                    code={seating.seating.code}
                    label={seating.seating.label_uk}
                    onClose={seating.closeSeat}
                    onPick={(person) => {
                        if (seating.seating) void seating.pick(seating.seating, person);
                    }}
                />
            )}

            {narrowing && (
                <TableAccessDialog
                    label={narrowing.label_uk}
                    allowed={narrowing.allowed_posts}
                    options={postOptions}
                    isSaving={narrow.isPending}
                    onClose={() => setNarrowing(null)}
                    onSave={(allowed) => saveAccess(narrowing, allowed)}
                />
            )}
        </Card>
    );
}

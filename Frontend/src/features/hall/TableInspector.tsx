import { useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { QrCode, Trash2, UserMinus, UserPlus } from 'lucide-react';

import {
    productionApi,
    StationKindSchema,
    type RemovedTable,
    type StationKind,
    type UpdateWorkplaceBody,
    type WorkplaceWithBinding,
} from '@/api/production.api';
import { personnelKeys, productionKeys, staffKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Input,
    Select,
    useConfirm,
    useToast,
    type SelectOption,
} from '@/components/ui';
import { kyivClock } from '@/features/control-panel/sections/production/kyivClock';
import SeatDialog from '@/features/control-panel/sections/production/SeatDialog';
import TableAccessDialog from '@/features/control-panel/sections/production/TableAccessDialog';
import {
    ANYONE,
    accessLabels,
    accessSaved,
    shutsOutOccupant,
    shutsOutQuestion,
} from '@/features/control-panel/sections/production/tableAccess';
import { useSeating } from '@/features/control-panel/sections/production/useSeating';
import { STATION_KIND_LABELS, stationKindLabel } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';

import DevicePicker from './DevicePicker';
import { CODE_RULE } from './hallCodes';
import { deviceCharge, deviceName, deviceState, printerState } from './tableWords';

const KIND_OPTIONS: SelectOption[] = [
    { value: '', label: 'Без етапу' },
    ...StationKindSchema.options.map((kind) => ({ value: kind, label: STATION_KIND_LABELS[kind] })),
];

const kindOf = (value: string): StationKind | null => {
    const parsed = StationKindSchema.safeParse(value);
    return parsed.success ? parsed.data : null;
};

/** Said beside the code field while the code may still change («Я-19» D1). */
export const CODE_UNTIL_FIRST_ON = 'Код можна змінити, доки стіл не працював';

const SECTION = 'flex flex-col gap-2 rounded-md border border-line p-3';
const SECTION_TITLE = 'm-0 pl-1 overline';

/**
 * One table's card («Я-20», plan P-161 D3) — the same component on the scheme
 * of «Розподіл», on the board's «Люди» and in «Столи».
 *
 * It reads the table itself: the row from the floor's list of tables and what
 * stands on it from the devices read, so the three homes cannot drift apart.
 * What a person may change follows his rights and nothing else: the table's
 * own fields and its switch with MANAGE_PRODUCTION, its devices with
 * MANAGE_DEVICES; without a right the same fields are read.
 *
 * Every change is the server's at once — no «Зберегти схему»: the name and
 * code with one button, the stage, who may sit, the switch, the printer, the
 * sticker, and «Видалити стіл» / «Прибрати зі схеми», which the server's
 * `can_delete` picks. Refusals come back as the server says them and nothing
 * on the card claims a change the server refused.
 *
 * `rule` replaces the table's own «Хто може сісти»: on the board the day's plan
 * says who sits, and that section is the plan's. `children` follow the card —
 * the scheme's «Повернути стіл», the board's note and «Очистити стіл».
 */
export default function TableInspector({
    workplaceId,
    canProduction,
    canDevices,
    rule,
    seatActions = false,
    onRemoved,
    children,
}: {
    workplaceId: number;
    canProduction: boolean;
    canDevices: boolean;
    rule?: ReactNode;
    /** «Посадити» / «Звільнити» from the card («Р-18»): «Столи» offers them. */
    seatActions?: boolean;
    onRemoved?: (result: RemovedTable) => void;
    children?: ReactNode;
}) {
    const tables = useQuery({
        queryKey: productionKeys.workplaces(),
        queryFn: () => productionApi.getWorkplaces(),
    });
    const devices = useQuery({
        queryKey: productionKeys.tableDevices(),
        queryFn: () => productionApi.getTableDevices(),
    });
    const row = tables.data?.find((table) => table.id === workplaceId);

    if (tables.isPending) {
        return <p className="m-0 text-sm text-ink-muted">Читаємо стіл…</p>;
    }
    if (tables.isError) {
        return (
            <div className="flex flex-col gap-3">
                <p role="alert" className="m-0 text-sm text-danger">
                    {stationErrorText(tables.error)}
                </p>
                {rule}
                {children}
            </div>
        );
    }
    if (!row) {
        return (
            <div className="flex flex-col gap-3">
                <p role="alert" className="m-0 text-sm text-danger">
                    Стола №{workplaceId} немає в списку столів.
                </p>
                {children}
            </div>
        );
    }
    // Keyed by the row's own fields, so a refetch after somebody else's
    // change re-seeds the name and code fields instead of keeping old drafts.
    return (
        <TableCard
            key={`${String(row.id)}:${row.code}:${row.label_uk}`}
            row={row}
            facts={devices.data?.tables.find((table) => table.id === row.id)}
            devicesFailed={devices.isError ? stationErrorText(devices.error) : null}
            canProduction={canProduction}
            canDevices={canDevices}
            rule={rule}
            seatActions={seatActions}
            onRemoved={onRemoved}
        >
            {children}
        </TableCard>
    );
}

type Facts = NonNullable<
    Awaited<ReturnType<typeof productionApi.getTableDevices>>['tables'][number]
>;

function TableCard({
    row,
    facts,
    devicesFailed,
    canProduction,
    canDevices,
    rule,
    seatActions,
    onRemoved,
    children,
}: {
    row: WorkplaceWithBinding;
    facts: Facts | undefined;
    devicesFailed: string | null;
    canProduction: boolean;
    canDevices: boolean;
    rule: ReactNode;
    seatActions: boolean;
    onRemoved: ((result: RemovedTable) => void) | undefined;
    children: ReactNode;
}) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const confirm = useConfirm();
    const [label, setLabel] = useState(row.label_uk);
    const [code, setCode] = useState(row.code);
    const [failure, setFailure] = useState<string | null>(null);
    const [narrowing, setNarrowing] = useState(false);
    const seating = useSeating(setFailure);

    const codeOpen = row.first_on_at === null;
    const posts = useQuery({
        queryKey: productionKeys.postOptions(),
        queryFn: () => productionApi.getPostOptions(),
        enabled: canProduction && rule === undefined,
    });
    const choices = useQuery({
        queryKey: productionKeys.tablePrinters(),
        queryFn: () => productionApi.getTablePrinters(),
        enabled: canProduction && row.station_kind === 'assembly',
    });

    // A table is read on the board, the scheme, «Столи» and «Пристрої»: every
    // change refreshes all four.
    const refresh = () => {
        void queryClient.invalidateQueries({ queryKey: productionKeys.all });
        void queryClient.invalidateQueries({ queryKey: personnelKeys.tables() });
        void queryClient.invalidateQueries({ queryKey: staffKeys.devices() });
    };

    const update = useMutation({
        mutationFn: (patch: UpdateWorkplaceBody) => productionApi.updateWorkplace(row.id, patch),
        onMutate: () => setFailure(null),
        onSuccess: (saved) => {
            if (saved.notice) toast.info(saved.notice, 8000);
        },
        onError: (error) => setFailure(stationErrorText(error)),
        onSettled: refresh,
    });

    const narrow = useMutation({
        mutationFn: (allowed: string[] | null) =>
            productionApi.updateWorkplace(row.id, { allowed_posts: allowed }),
        onMutate: () => setFailure(null),
        onSuccess: (saved) => {
            setNarrowing(false);
            toast.success(
                accessSaved(saved.label_uk, accessLabels(saved.allowed_posts, posts.data ?? [])),
            );
        },
        onError: (error) => setFailure(stationErrorText(error)),
        onSettled: refresh,
    });

    // «Я-19» D2: the tab is opened inside the press (a popup blocker allows
    // that one) and pointed at the card once the table is on.
    const sticker = useMutation<unknown, Error, Window | null>({
        mutationFn: () =>
            row.is_active ? Promise.resolve(null) : productionApi.switchOnForSticker(row.id),
        onMutate: () => setFailure(null),
        onSuccess: (_on, tab) => {
            const url = productionApi.workplaceQrUrl(row.id);
            if (tab) tab.location.href = url;
            else window.open(url, '_blank', 'noopener');
        },
        onError: (error, tab) => {
            tab?.close();
            setFailure(stationErrorText(error));
        },
        onSettled: refresh,
    });

    const remove = useMutation({
        mutationFn: () => productionApi.removeWorkplace(row.id),
        onMutate: () => setFailure(null),
        onSuccess: (result) => {
            toast.success(
                result.deleted
                    ? `Стіл «${row.label_uk}» видалено.`
                    : `Стіл «${row.label_uk}» прибрано зі схеми й вимкнено.`,
            );
            void queryClient.invalidateQueries({ queryKey: personnelKeys.boards() });
            onRemoved?.(result);
        },
        onError: (error) => setFailure(stationErrorText(error)),
        onSettled: refresh,
    });

    const named = label.trim() !== row.label_uk || (codeOpen && code.trim() !== row.code);
    const saveNames = () => {
        const patch: UpdateWorkplaceBody = {};
        if (label.trim() !== row.label_uk) patch.label_uk = label.trim();
        if (codeOpen && code.trim() !== row.code) patch.code = code.trim().toLowerCase();
        update.mutate(patch);
    };

    const setActive = async (active: boolean) => {
        if (!active && row.binding) {
            const yes = await confirm({
                title: `Вимкнути стіл «${row.label_uk}», за яким стоїть ${row.binding.full_name}?`,
                message: `${row.binding.full_name} втратить це місце: закріплення закриється, а сеанс за столом завершиться. Увімкнення столу назад його не поверне — він закріплюється заново.`,
                confirmLabel: 'Вимкнути стіл',
            });
            if (!yes) return;
        }
        update.mutate({ is_active: active });
    };

    const saveAccess = async (allowed: string[] | null) => {
        const named_ = accessLabels(allowed, posts.data ?? []);
        if (shutsOutOccupant(row, named_)) {
            if (!(await confirm(shutsOutQuestion(row, named_)))) return;
        }
        narrow.mutate(allowed);
    };

    const fallbackLabel = choices.data?.fallback_label ?? null;
    const takePrinter = async () => {
        const yes = await confirm({
            title: `Зняти принтер зі столу «${row.label_uk}»?`,
            message: fallbackLabel
                ? `Етикетки столу «${row.label_uk}» друкуватиме «${fallbackLabel}» у серверній — по них треба буде ходити.`
                : `Етикетки столу «${row.label_uk}» не буде на чому друкувати: жодному принтеру не призначено наклейку «Етикетка виробу».`,
            confirmLabel: 'Зняти принтер',
        });
        if (yes) update.mutate({ printer_id: null });
    };

    const removeTable = async () => {
        const yes = await confirm(
            row.can_delete
                ? {
                      title: `Видалити стіл «${row.label_uk}»?`,
                      message: `Стіл ${row.code} ще жодного разу не працював: його рядок і місце на схемі зникнуть назавжди, код ${row.code} звільниться.`,
                      confirmLabel: 'Видалити стіл',
                      danger: true,
                  }
                : {
                      title: `Прибрати стіл «${row.label_uk}» зі схеми?`,
                      message: `Стіл уже працював, тому його не видаляють: він зникне зі схеми, вимкнеться і ляже в «Прибрані» на «Столах», звідки його можна повернути. Його скани лишаються.`,
                      confirmLabel: 'Прибрати зі схеми',
                  },
        );
        if (yes) remove.mutate();
    };

    const openSticker = () => {
        const tab = window.open('', '_blank');
        if (tab) tab.opener = null;
        sticker.mutate(tab);
    };

    const access = accessLabels(row.allowed_posts, posts.data ?? []);
    const accessText =
        row.allowed_posts === null
            ? ANYONE
            : access.length > 0
              ? access.join(', ')
              : row.allowed_posts.join(', ');
    const printer = facts?.printer ?? null;
    const printerWords = printer ? printerState(printer) : null;
    const printerOptions: SelectOption[] = [
        { value: '', label: 'Без власного принтера' },
        ...(choices.data?.printers ?? []).map((choice) => ({
            value: String(choice.id),
            label: choice.is_active ? choice.label_uk : `${choice.label_uk} (вимкнений)`,
        })),
    ];
    const onScheme = facts?.on_scheme ?? true;

    return (
        <div className="flex flex-col gap-3">
            {failure && (
                <p
                    role="alert"
                    className="m-0 rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                >
                    {failure}
                </p>
            )}

            {canProduction ? (
                <div className="flex flex-col gap-2">
                    <Input
                        label="Назва"
                        inputSize="sm"
                        autoComplete="off"
                        value={label}
                        onChange={(event) => setLabel(event.target.value)}
                    />
                    {codeOpen ? (
                        <Input
                            label="Код столу"
                            inputSize="sm"
                            autoComplete="off"
                            value={code}
                            hint={`${CODE_UNTIL_FIRST_ON}. ${CODE_RULE}.`}
                            onChange={(event) => setCode(event.target.value)}
                        />
                    ) : (
                        <p className="m-0 pl-1 text-sm text-ink-muted">
                            Код столу <span className="font-mono text-ink">{row.code}</span>
                        </p>
                    )}
                    {named && (
                        <div className="flex gap-2">
                            <Button
                                size="sm"
                                variant="primary"
                                isLoading={update.isPending}
                                disabled={label.trim() === '' || code.trim() === ''}
                                onClick={saveNames}
                            >
                                Зберегти
                            </Button>
                            <Button
                                size="sm"
                                variant="ghost"
                                onClick={() => {
                                    setLabel(row.label_uk);
                                    setCode(row.code);
                                }}
                            >
                                Скасувати
                            </Button>
                        </div>
                    )}
                </div>
            ) : (
                <div>
                    <p className="m-0 text-base font-semibold text-ink">{row.label_uk}</p>
                    <p className="m-0 font-mono text-sm text-ink-muted">{row.code}</p>
                </div>
            )}

            {canProduction ? (
                <Select
                    label="Етап"
                    selectSize="sm"
                    options={KIND_OPTIONS}
                    value={row.station_kind ?? ''}
                    disabled={update.isPending}
                    onChange={(event) =>
                        update.mutate({ station_kind: kindOf(event.target.value) })
                    }
                />
            ) : (
                <p className="m-0 pl-1 text-sm text-ink-muted">
                    Етап:{' '}
                    <span className="text-ink">
                        {stationKindLabel(row.station_kind) ?? 'без етапу'}
                    </span>
                </p>
            )}

            {rule ?? (
                <div className="flex flex-col gap-1">
                    <span className={SECTION_TITLE}>Хто може сісти</span>
                    <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm text-ink">{accessText}</span>
                        {canProduction && (
                            <Button size="sm" variant="ghost" onClick={() => setNarrowing(true)}>
                                Змінити
                            </Button>
                        )}
                    </div>
                </div>
            )}

            <div className="flex flex-wrap items-center gap-2">
                <span className={SECTION_TITLE}>Стан</span>
                <Badge tone={row.is_active ? 'success' : 'neutral'}>
                    {row.is_active ? 'Увімкнений' : 'Вимкнений'}
                </Badge>
                {canProduction && (
                    <Button
                        size="sm"
                        variant="secondary"
                        disabled={update.isPending}
                        onClick={() => void setActive(!row.is_active)}
                    >
                        {row.is_active ? 'Вимкнути стіл' : 'Увімкнути стіл'}
                    </Button>
                )}
            </div>
            {!row.is_active && (
                <p className="m-0 text-xs text-ink-muted">
                    Вимкнений стіл не приймає сканувань і не друкується на аркуші QR-кодів.
                </p>
            )}

            <section className={SECTION} aria-label="Пристрої на столі">
                <h4 className={SECTION_TITLE}>Пристрої на столі</h4>
                {devicesFailed ? (
                    <p role="alert" className="m-0 text-sm text-danger">
                        {devicesFailed}
                    </p>
                ) : !facts ? (
                    <p className="m-0 text-sm text-ink-muted">Читаємо пристрої…</p>
                ) : facts.devices.length === 0 ? (
                    <p className="m-0 text-sm text-ink-muted">На столі немає пристроїв.</p>
                ) : (
                    <ul className="m-0 flex list-none flex-col gap-2 p-0">
                        {facts.devices.map((device, index) => {
                            const state = deviceState(device);
                            const charge = deviceCharge(device);
                            // By position: a device's id is null for a reader without MANAGE_DEVICES.
                            return (
                                <li
                                    key={`${device.kind}-${String(index)}`}
                                    className="flex flex-col gap-0.5"
                                >
                                    <span className="flex flex-wrap items-center gap-2 text-sm text-ink">
                                        {deviceName(device)}
                                        <Badge tone={state.tone}>{state.text}</Badge>
                                    </span>
                                    {charge && (
                                        <span className="text-xs text-ink-muted">{charge}</span>
                                    )}
                                </li>
                            );
                        })}
                    </ul>
                )}
                {canDevices && <DevicePicker tableCode={row.code} tableLabel={row.label_uk} />}
            </section>

            {row.station_kind === 'assembly' && (
                <section className={SECTION} aria-label="Принтер">
                    <h4 className={SECTION_TITLE}>Принтер</h4>
                    {printer && printerWords ? (
                        <div className="flex flex-col gap-1">
                            <span className="flex flex-wrap items-center gap-2 text-sm text-ink">
                                {printer.label_uk}
                                <Badge tone={printerWords.tone}>{printerWords.text}</Badge>
                            </span>
                        </div>
                    ) : (
                        <p className="m-0 text-sm text-ink-muted">
                            {row.printer_id === null
                                ? 'Власного принтера немає.'
                                : (row.printer_label ?? 'Принтер столу')}
                        </p>
                    )}
                    {canProduction && (
                        <div className="flex flex-wrap items-end gap-2">
                            <div className="min-w-0 basis-56">
                                <Select
                                    label="Принтер столу"
                                    selectSize="sm"
                                    options={printerOptions}
                                    disabled={update.isPending || choices.isPending}
                                    value={row.printer_id === null ? '' : String(row.printer_id)}
                                    onChange={(event) => {
                                        const value = event.target.value;
                                        if (value === '') void takePrinter();
                                        else update.mutate({ printer_id: Number(value) });
                                    }}
                                />
                            </div>
                            {row.printer_id !== null && (
                                <Button
                                    size="sm"
                                    variant="outline"
                                    disabled={update.isPending}
                                    onClick={() => void takePrinter()}
                                >
                                    Зняти
                                </Button>
                            )}
                        </div>
                    )}
                </section>
            )}

            {(row.is_active || canProduction) && (
                <Button
                    size="sm"
                    variant="outline"
                    className="self-start"
                    disabled={sticker.isPending}
                    onClick={openSticker}
                >
                    <QrCode size={16} aria-hidden="true" />
                    {row.is_active ? 'Наклейка столу' : 'Увімкнути стіл і надрукувати наклейку'}
                </Button>
            )}

            <div className="flex flex-col gap-1">
                <p className="m-0 text-sm text-ink">
                    {row.binding
                        ? `Зараз за столом: ${row.binding.full_name}, з ${kyivClock(row.binding.bound_at)}`
                        : 'Зараз за столом нікого.'}
                </p>
                {seatActions && canProduction && row.is_active && (
                    <span className="flex flex-wrap gap-1">
                        <Button
                            size="sm"
                            variant="ghost"
                            disabled={seating.busyCode === row.code}
                            onClick={() => seating.openSeat(row)}
                        >
                            <UserPlus size={14} aria-hidden="true" />
                            {row.binding ? 'Пересадити' : 'Посадити'}
                        </Button>
                        {row.binding && (
                            <Button
                                size="sm"
                                variant="ghost"
                                disabled={seating.busyCode === row.code}
                                onClick={() => void seating.free(row)}
                            >
                                <UserMinus size={14} aria-hidden="true" />
                                Звільнити
                            </Button>
                        )}
                    </span>
                )}
            </div>

            {children}

            {canProduction && (row.can_delete || onScheme) && (
                <Button
                    size="sm"
                    variant={row.can_delete ? 'danger' : 'outline'}
                    className="self-start"
                    isLoading={remove.isPending}
                    onClick={() => void removeTable()}
                >
                    <Trash2 size={16} aria-hidden="true" />
                    {row.can_delete ? 'Видалити стіл' : 'Прибрати зі схеми'}
                </Button>
            )}

            {narrowing && (
                <TableAccessDialog
                    label={row.label_uk}
                    allowed={row.allowed_posts}
                    options={posts.data ?? []}
                    isSaving={narrow.isPending}
                    onClose={() => setNarrowing(false)}
                    onSave={(allowed) => void saveAccess(allowed)}
                />
            )}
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
        </div>
    );
}

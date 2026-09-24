import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Printer as PrinterIcon } from 'lucide-react';

import { productionApi } from '@/api/production.api';
import { productionKeys, staffKeys } from '@/api/queryKeys';
import { staffApi, type EnrollmentCode, type StationPrinter } from '@/api/staff.api';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    Modal,
    Select,
    Skeleton,
    useConfirm,
    useToast,
    type BadgeTone,
    type SelectOption,
} from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { kyivDayClock } from '../production/kyivClock';

/**
 * The rolls a station printer is created with (printer_admin_service.STATION_ROLLS).
 *
 * Three, not a free pair of millimetres: the roll decides what fits on the
 * label, and the unit sticker was measured on these three. A fourth size is a
 * card edited afterwards, not a field that lets somebody invent 58x12 here.
 *
 * 30 x 20 is first and is the default, because that is the roll the owner chose
 * for the unit label on 19.09.2026 — the badge paper the plant already buys.
 */
const ROLL_OPTIONS: SelectOption[] = [
    { value: '30x20', label: '30 x 20 мм — як бейджі, для етикеток виробу' },
    { value: '58x40', label: '58 x 40 мм — як «Великі наклейки»' },
    { value: '65x20', label: '65 x 20 мм — вузький рулон' },
];

type AgentState = 'pending' | 'online' | 'no_device' | 'offline' | 'revoked';

/**
 * Which of the five things is true about this printer right now.
 *
 * `revoked_at` is read before the probe on purpose: the server answers
 * `agent_offline` for a revoked row too — truthfully, it stopped polling — and
 * «не на зв'язку» would send somebody to look at a cable for a printer the
 * panel itself switched off.
 */
function agentState(row: StationPrinter): AgentState {
    if (row.revoked_at) return 'revoked';
    if (row.state === 'agent_pending') return 'pending';
    if (row.state === 'agent_offline') return 'offline';
    if (row.state === 'agent_no_device') return 'no_device';
    return 'online';
}

const STATE_TONE: Record<AgentState, BadgeTone> = {
    pending: 'warning',
    online: 'success',
    no_device: 'danger',
    offline: 'danger',
    revoked: 'neutral',
};

/** The state in the words of the thing that has to be done about it. */
function stateLine(row: StationPrinter): string {
    switch (agentState(row)) {
        case 'pending':
            return 'очікує реєстрації';
        case 'online':
            return "на зв'язку · принтер видно";
        case 'no_device':
            return "на зв'язку · принтер не видно";
        case 'offline':
            return row.last_seen_at
                ? `не на зв'язку з ${kyivDayClock(row.last_seen_at)}`
                : "не на зв'язку — ПК столу жодного разу не виходив на зв'язок";
        case 'revoked':
            return row.revoked_at
                ? `відкликано ${kyivDayClock(row.revoked_at)}${row.revoked_by_name ? ` · ${row.revoked_by_name}` : ''}`
                : 'відкликано';
    }
}

/** What to do about it, when there is anything to do. */
function repairLine(row: StationPrinter): string | null {
    switch (agentState(row)) {
        case 'pending':
            return 'Введіть код реєстрації на ПК столу — кнопка «Новий код» видасть його.';
        case 'no_device':
            return 'Перевірте кабель USB і живлення принтера, а також правило udev на ПК столу.';
        case 'offline':
            return 'Перевірте, чи увімкнений ПК столу і чи є в нього мережа.';
        case 'revoked':
            return 'Цей принтер не друкує. «Зареєструвати знову» видасть новий код.';
        case 'online':
            return null;
    }
}

/**
 * The code, and the two lines somebody types on the station PC.
 *
 * Shown once and stored nowhere readable: the server keeps a hash of it for
 * fifteen minutes, so this block is the only place the code ever exists in
 * plain form. Hence the whole install command beside it — a person who has to
 * remember eight characters while walking to another room is a person who
 * comes back for a second code.
 */
function EnrollmentPanel({ code, onHide }: { code: EnrollmentCode; onHide: () => void }) {
    return (
        <div className="mt-3 flex flex-col gap-2 rounded-md border border-accent/30 bg-accent/10 p-3">
            <span className="text-xs font-semibold uppercase tracking-wide text-accent-text">
                Код реєстрації дійсний {code.expires_in_minutes} хвилин, показується один раз
            </span>
            <span className="font-mono text-2xl font-bold tracking-widest text-ink">
                {code.enrollment_code}
            </span>
            <span className="text-sm text-ink-muted">На ПК столу, у терміналі:</span>
            <code className="overflow-x-auto rounded bg-surface-raised px-2 py-1 font-mono text-xs text-ink">
                sudo -u printagent prometheya-agent enroll {code.enrollment_code}
            </code>
            <code className="overflow-x-auto rounded bg-surface-raised px-2 py-1 font-mono text-xs text-ink">
                sudo systemctl enable --now prometheya-print-agent
            </code>
            <Button variant="ghost" size="sm" className="self-start" onClick={onHide}>
                Сховати код
            </Button>
        </div>
    );
}

/**
 * «Принтери столів» — the machines that print through a table's own PC («М-6»).
 *
 * Every other printer in the system hangs off the server's USB and is described
 * by a serial the server can see. These cannot be: the printer stands beside
 * the assembler, plugged into the assembly PC, and the server learns it exists
 * only because an agent on that PC calls in every twenty-five seconds. So the
 * card answers a different question from «Принтери та формати» above it — not
 * «which roll», but «is that PC talking to us, and does it see its printer» —
 * and the five states below are the five different errands that answer becomes.
 *
 * Revocation is one press and reversible by a new code, so it asks a plain
 * confirmation rather than a typed one: what it costs is the table's printing
 * until somebody walks over with a code, which is what the dialog says.
 */
export default function StationPrintersCard() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [adding, setAdding] = useState(false);
    const [workplaceId, setWorkplaceId] = useState('');
    const [roll, setRoll] = useState('30x20');
    // The code lives here and nowhere else — one agent at a time, because it is
    // shown for the machine somebody is standing in front of.
    const [shownCode, setShownCode] = useState<EnrollmentCode | null>(null);

    const agents = useQuery({
        queryKey: staffKeys.stationPrinters(),
        queryFn: staffApi.getStationPrinters,
        // A station PC going quiet produces no event this browser can hear, and
        // `last_seen_at` is what turns into «не на зв'язку» forty seconds later.
        // Fifteen seconds is the interval the printer cards above already poll at.
        refetchInterval: 15_000,
    });

    // Only while the dialog is open: the table list is view_production's, and
    // this tab's own right is manage_printers — a holder of one and not the other
    // would otherwise meet a 403 on a screen that never asked for tables.
    const tables = useQuery({
        queryKey: productionKeys.workplaces(),
        queryFn: () => productionApi.getWorkplaces(),
        enabled: adding,
    });

    const refresh = () => {
        void queryClient.invalidateQueries({ queryKey: staffKeys.stationPrinters() });
        // The printer row itself is new, and the table now points at it.
        void queryClient.invalidateQueries({ queryKey: staffKeys.printers() });
        void queryClient.invalidateQueries({ queryKey: productionKeys.workplaces() });
    };

    const add = useMutation({
        mutationFn: () => staffApi.addStationPrinter(Number(workplaceId), roll),
        onSuccess: (code) => {
            setAdding(false);
            setWorkplaceId('');
            setShownCode(code);
            refresh();
        },
        onError: (error) => toast.error(stationErrorText(error), 8000),
    });

    const newCode = useMutation({
        mutationFn: (agentId: number) => staffApi.newEnrollmentCode(agentId),
        onSuccess: (code) => {
            setShownCode(code);
            refresh();
        },
        onError: (error) => toast.error(stationErrorText(error), 8000),
    });

    const revoke = useMutation({
        mutationFn: (agentId: number) => staffApi.revokePrintAgent(agentId),
        onSuccess: () => {
            setShownCode(null);
            refresh();
        },
        onError: (error) => toast.error(stationErrorText(error), 8000),
    });

    // Slow on purpose, like the test print above: the answer is whether a label
    // came out, which a queue receipt does not give.
    const testPrint = useMutation({
        mutationFn: (printerCode: string) => staffApi.testPrint(printerCode),
        onSuccess: (result) => {
            refresh();
            toast.success(`Наклейку відправлено на ${result.device}`, 6000);
        },
        onError: (error) => toast.error(stationErrorText(error), 8000),
    });

    const askRevoke = async (row: StationPrinter) => {
        const yes = await confirm({
            title: `Відкликати агент принтера «${row.printer_label}»?`,
            message:
                'Стіл перестане друкувати етикетки одразу. Повернути друк можна новим кодом реєстрації — для цього треба підійти до ПК столу.',
            confirmLabel: 'Відкликати',
            danger: true,
        });
        if (yes) revoke.mutate(row.agent_id);
    };

    const rows = agents.data ?? [];
    const free = (tables.data ?? []).filter(
        (table) => table.station_kind === 'assembly' && table.printer_id === null,
    );
    const tableOptions: SelectOption[] = free.map((table) => ({
        value: String(table.id),
        label: `${table.label_uk} (${table.code})`,
    }));

    return (
        <Card padding="lg" className="mt-6 min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <PrinterIcon size={16} aria-hidden="true" />
                        Принтери столів
                    </span>
                }
                subtitle="Принтер біля столу друкує через агент на ПК цього столу. Сервер його не бачить — про нього розповідає сам ПК кожні 25 секунд."
                action={
                    <Button variant="success" size="sm" onClick={() => setAdding(true)}>
                        <Plus size={16} aria-hidden="true" />
                        Додати принтер столу
                    </Button>
                }
            />

            {agents.isPending ? (
                <Skeleton lines={2} className="h-[96px]" />
            ) : agents.isError ? (
                <p role="alert" className="text-sm font-semibold text-danger">
                    {stationErrorText(agents.error)}
                </p>
            ) : rows.length === 0 ? (
                <p className="text-sm text-ink-muted">
                    Жоден стіл ще не має власного принтера. Етикетки виробів друкує машина в
                    серверній — та, якій призначено наклейку «Етикетка виробу».
                </p>
            ) : (
                <div className="flex flex-col gap-3">
                    {rows.map((row) => {
                        const state = agentState(row);
                        const repair = repairLine(row);
                        return (
                            <Card
                                key={row.agent_id}
                                surface="raised"
                                padding="sm"
                                className="min-w-0"
                            >
                                <div className="flex flex-wrap items-start justify-between gap-3">
                                    <div className="flex min-w-0 flex-col gap-1">
                                        <span className="flex flex-wrap items-center gap-2">
                                            <span className="text-base font-semibold text-ink">
                                                {row.printer_label}
                                            </span>
                                            <Badge tone={STATE_TONE[state]} size="sm">
                                                {stateLine(row)}
                                            </Badge>
                                        </span>
                                        <span className="text-sm text-ink-muted">
                                            {row.workplaces.length > 0
                                                ? `Друкує для: ${row.workplaces.map((w) => w.label_uk).join(', ')}`
                                                : 'Жоден стіл на нього не вказує'}
                                        </span>
                                        <span className="text-xs text-ink-subtle">
                                            {row.hostname
                                                ? `ПК ${row.hostname}${row.agent_version ? ` · агент ${row.agent_version}` : ''}`
                                                : 'ПК ще не назвався'}
                                            {state === 'online' && row.device
                                                ? ` · ${row.device}`
                                                : ''}
                                        </span>
                                        <span className="text-xs text-ink-subtle">
                                            Створив {row.registered_by_name}
                                            {row.enrolled_at
                                                ? ` · зареєстровано ${kyivDayClock(row.enrolled_at)}`
                                                : ''}
                                        </span>
                                        {repair && (
                                            <span className="text-sm text-ink-muted">{repair}</span>
                                        )}
                                    </div>

                                    <div className="flex flex-wrap gap-2">
                                        {/* Nothing to test before an agent has
                                            enrolled, and nothing after it is
                                            revoked: the state line above already
                                            says what a press would answer. */}
                                        {state !== 'pending' && state !== 'revoked' && (
                                            <Button
                                                variant="secondary"
                                                size="sm"
                                                isLoading={
                                                    testPrint.isPending &&
                                                    testPrint.variables === row.printer_code
                                                }
                                                onClick={() => testPrint.mutate(row.printer_code)}
                                            >
                                                Тестовий друк
                                            </Button>
                                        )}
                                        <Button
                                            variant="outline"
                                            size="sm"
                                            isLoading={
                                                newCode.isPending &&
                                                newCode.variables === row.agent_id
                                            }
                                            onClick={() => newCode.mutate(row.agent_id)}
                                        >
                                            {state === 'revoked'
                                                ? 'Зареєструвати знову'
                                                : 'Новий код'}
                                        </Button>
                                        {state !== 'revoked' && (
                                            <Button
                                                variant="danger"
                                                size="sm"
                                                isLoading={
                                                    revoke.isPending &&
                                                    revoke.variables === row.agent_id
                                                }
                                                onClick={() => void askRevoke(row)}
                                            >
                                                Відкликати
                                            </Button>
                                        )}
                                    </div>
                                </div>

                                {shownCode?.agent_id === row.agent_id && (
                                    <EnrollmentPanel
                                        code={shownCode}
                                        onHide={() => setShownCode(null)}
                                    />
                                )}
                            </Card>
                        );
                    })}
                </div>
            )}

            {/* A code minted for a printer whose row is not on screen yet — the
                answer to «Додати», one refetch ahead of the list. */}
            {shownCode && !rows.some((row) => row.agent_id === shownCode.agent_id) && (
                <EnrollmentPanel code={shownCode} onHide={() => setShownCode(null)} />
            )}

            <Modal
                isOpen={adding}
                onClose={() => setAdding(false)}
                title="Новий принтер столу"
                size="md"
            >
                <div className="flex flex-col gap-4">
                    <p className="m-0 text-sm text-ink-muted">
                        Принтер призначають столу збирання — саме там друкують етикетки виробів.
                        Після створення панель видасть код реєстрації для агента на ПК цього столу.
                    </p>

                    {tables.isPending ? (
                        <Skeleton lines={2} />
                    ) : tables.isError ? (
                        <p role="alert" className="text-sm font-semibold text-danger">
                            {stationErrorText(tables.error)}
                        </p>
                    ) : tableOptions.length === 0 ? (
                        <p className="text-sm text-ink-muted">
                            Немає столу збирання без власного принтера. Додайте стіл у «Виробництво
                            → Столи» або зніміть принтер із того, що вже його має.
                        </p>
                    ) : (
                        <>
                            <Select
                                label="Стіл"
                                options={[{ value: '', label: 'Оберіть стіл' }, ...tableOptions]}
                                value={workplaceId}
                                onChange={(e) => setWorkplaceId(e.target.value)}
                            />
                            <Select
                                label="Рулон"
                                options={ROLL_OPTIONS}
                                value={roll}
                                onChange={(e) => setRoll(e.target.value)}
                                hint="Рулон можна змінити потім у картці принтера."
                            />
                        </>
                    )}

                    <div className="flex flex-wrap justify-end gap-2">
                        <Button variant="ghost" onClick={() => setAdding(false)}>
                            Скасувати
                        </Button>
                        <Button
                            variant="primary"
                            isLoading={add.isPending}
                            disabled={workplaceId === ''}
                            onClick={() => add.mutate()}
                        >
                            Створити і видати код
                        </Button>
                    </div>
                </div>
            </Modal>
        </Card>
    );
}

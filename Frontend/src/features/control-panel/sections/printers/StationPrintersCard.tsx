import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Plus, Printer as PrinterIcon } from 'lucide-react';

import { devicesApi, type StationDevice, type StationPcPrinters } from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import { Badge, Button, Card, CardHeader, LoadFailed, Skeleton, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import AddPcForm from '../devices/AddPcForm';
import AttachPrinterDialog from '../devices/AttachPrinterDialog';
import EnrollmentPanel from '../devices/EnrollmentPanel';
import PcFacts from '../devices/PcFacts';
import PrinterCardRow from '../devices/PrinterCardRow';
import RestorePcButton from '../devices/RestorePcButton';
import { usePcActions } from '../devices/usePcActions';
import {
    PC_TONE,
    RESTORE_CAUTION,
    deviceTech,
    pcRepair,
    pcStateLine,
    tablesLine,
} from '../devices/words';

type Actions = ReturnType<typeof usePcActions>;

/** One PC and the printers on it: the cards, then the Godex no card holds yet. */
function PcPrinters({
    pc,
    actions,
    onAttach,
}: {
    pc: StationPcPrinters;
    actions: Actions;
    onAttach: (device: StationDevice) => void;
}) {
    const repair = pcRepair(pc);
    const revoked = pc.state === 'revoked';
    // «ПГ-2»: on and asking — «Повернути ПК» is then the first act on the row.
    const knocking = revoked && Boolean(pc.knock);
    const nothing = pc.printers.length === 0 && pc.new_printers.length === 0;

    return (
        <Card surface="raised" padding="sm" className="min-w-0">
            <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex min-w-0 flex-col gap-1">
                    <span className="flex flex-wrap items-center gap-2">
                        <span className="text-base font-semibold text-ink">ПК «{pc.name}»</span>
                        <Badge tone={PC_TONE[pc.state]} size="sm">
                            {pcStateLine(pc)}
                        </Badge>
                    </span>
                    <PcFacts pc={pc} />
                    {repair && <span className="text-sm text-ink-muted">{repair}</span>}
                </div>
                <div className="flex flex-wrap gap-2">
                    {knocking && (
                        <RestorePcButton agentId={pc.agent_id} knocking actions={actions} />
                    )}
                    <Button
                        variant="outline"
                        size="sm"
                        isLoading={
                            actions.newCode.isPending && actions.newCode.variables === pc.agent_id
                        }
                        onClick={() => actions.newCode.mutate(pc.agent_id)}
                    >
                        {revoked ? 'Зареєструвати знову' : 'Новий код'}
                    </Button>
                    {revoked && !knocking && (
                        <RestorePcButton agentId={pc.agent_id} knocking={false} actions={actions} />
                    )}
                    {!revoked && pc.state !== 'pending' && (
                        <Button
                            variant="danger"
                            size="sm"
                            isLoading={
                                actions.revoke.isPending && actions.revoke.variables === pc.agent_id
                            }
                            onClick={() => void actions.askRevoke(pc)}
                        >
                            Відкликати
                        </Button>
                    )}
                </div>
            </div>
            {revoked && <p className="m-0 mt-2 text-sm text-ink-muted">{RESTORE_CAUTION}</p>}

            {actions.shownCode?.agent_id === pc.agent_id && (
                <EnrollmentPanel
                    code={actions.shownCode}
                    onHide={() => actions.setShownCode(null)}
                />
            )}

            {/* «П-11»'s sixth state: a Godex the PC reported that no card holds.
                First, because it is the one row here that asks for a press. */}
            {!revoked &&
                pc.new_printers.map((device) => (
                    <div
                        key={device.id}
                        className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-md border border-accent/30 bg-accent/10 p-3"
                    >
                        <div className="flex min-w-0 flex-col gap-0.5">
                            <span className="text-sm font-semibold text-ink">
                                Новий принтер: {device.name}
                            </span>
                            <span className="text-xs text-ink-subtle">{deviceTech(device)}</span>
                        </div>
                        <Button variant="primary" size="sm" onClick={() => onAttach(device)}>
                            Прикріпити
                        </Button>
                    </div>
                ))}

            {pc.printers.length > 0 && (
                <ul className="m-0 mt-2 list-none divide-y divide-line p-0">
                    {pc.printers.map((card) => (
                        <PrinterCardRow
                            key={card.code}
                            card={card}
                            pcState={pc.state}
                            testing={
                                actions.testPrint.isPending &&
                                actions.testPrint.variables.code === card.code
                            }
                            onTest={(code, mode) => actions.testPrint.mutate({ code, mode })}
                        />
                    ))}
                </ul>
            )}

            {nothing && pc.agent_version && (
                <p className="m-0 mt-2 text-sm text-ink-muted">
                    {pc.reports_devices
                        ? 'На цьому ПК ще немає принтера. Підключіть Godex — він з’явиться тут із кнопкою «Прикріпити».'
                        : `Агент ${pc.agent_version} не повідомляє про нові принтери — оновіть його до 1.1, запустивши bootstrap.sh на цьому ПК ще раз.`}
                </p>
            )}
        </Card>
    );
}

/**
 * «Принтери столів» — the machines that print through a table's own PC («М-6»,
 * reshaped by «С-3» on 27.09.2026).
 *
 * The PC is the row since «С»: a PC is added first, with no printer, and a
 * Godex plugged into it announces itself — the band «Новий принтер» with
 * «Прикріпити», two choices and nothing to type. So a holder of manage_printers
 * without «Пристрої» still does the whole job from here: add a PC, give it its
 * code, attach what it reports, test it.
 *
 * `agent_mock` is a state of its own and a danger: a card whose PC is set to
 * MOCK prints nothing, and since «С-2» the run says so instead of pretending.
 *
 * A poll that fails keeps the PCs it could not replace, and says so: their
 * «на зв'язку» is then as old as the last read, which is why it must be said.
 */
export default function StationPrintersCard() {
    const toast = useToast();
    const actions = usePcActions();
    const [adding, setAdding] = useState(false);
    const [attaching, setAttaching] = useState<{ device: StationDevice; pc: string } | null>(null);

    const page = useQuery({
        queryKey: staffKeys.stationPrinters(),
        queryFn: devicesApi.getStationPrinters,
        // A PC going quiet produces no event this browser can hear, and
        // `last_seen_at` is what turns into «не на зв'язку» forty seconds later.
        // Fifteen seconds is the interval the printer cards above poll at.
        refetchInterval: 15_000,
    });

    const retry = () => void page.refetch();
    const pcs = page.data?.pcs ?? [];
    const loose = page.data?.cards_without_pc ?? [];
    const shownElsewhere =
        actions.shownCode !== null &&
        !pcs.some((pc) => pc.agent_id === actions.shownCode?.agent_id);

    return (
        <Card padding="lg" className="mt-6 min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <PrinterIcon size={16} aria-hidden="true" />
                        Принтери столів
                    </span>
                }
                subtitle="Принтер біля столу друкує через агент на ПК цього столу. ПК сам повідомляє про себе і про кожен підключений Godex кожні 25 секунд."
                action={
                    !adding && (
                        <Button variant="success" size="sm" onClick={() => setAdding(true)}>
                            <Plus size={16} aria-hidden="true" />
                            Додати ПК
                        </Button>
                    )
                }
            />

            {adding && (
                <AddPcForm
                    onCancel={() => setAdding(false)}
                    onCreated={(code) => {
                        setAdding(false);
                        actions.setShownCode(code);
                    }}
                />
            )}
            {shownElsewhere && actions.shownCode && (
                <EnrollmentPanel
                    code={actions.shownCode}
                    onHide={() => actions.setShownCode(null)}
                />
            )}

            {page.data ? (
                <div className="flex flex-col gap-3">
                    {page.isError && (
                        <LoadFailed
                            text={`Список ПК і принтерів не оновився, показано останній: ${stationErrorText(page.error)}`}
                            onRetry={retry}
                            busy={page.isFetching}
                        />
                    )}
                    {pcs.length === 0 && loose.length === 0 && (
                        <p className="m-0 text-sm text-ink-muted">
                            Жоден ПК столу ще не зареєстровано, тож етикетки виробів друкує машина в
                            серверній — та, якій призначено наклейку «Етикетка виробу». «Додати ПК»
                            видасть код реєстрації для bootstrap.sh.
                        </p>
                    )}
                    {pcs.map((pc) => (
                        <PcPrinters
                            key={pc.agent_id}
                            pc={pc}
                            actions={actions}
                            onAttach={(device) => setAttaching({ device, pc: pc.name })}
                        />
                    ))}
                    {loose.length > 0 && (
                        <Card surface="raised" padding="sm" className="min-w-0">
                            <span className="text-base font-semibold text-ink">Картки без ПК</span>
                            <p className="m-0 mt-1 text-sm text-ink-muted">
                                Не прив&apos;язані до жодного ПК і нічого не друкують, доки до них
                                не прикріплять Godex.
                            </p>
                            <ul className="m-0 list-none divide-y divide-line p-0">
                                {loose.map((card) => (
                                    <li key={card.code} className="flex flex-col gap-0.5 py-2">
                                        <span className="text-sm font-semibold text-ink">
                                            {card.label_uk}
                                        </span>
                                        <span className="text-sm text-ink-muted">
                                            {tablesLine(card.workplaces)}
                                        </span>
                                        <span className="text-xs text-ink-subtle">{card.code}</span>
                                    </li>
                                ))}
                            </ul>
                        </Card>
                    )}
                </div>
            ) : page.isError ? (
                <LoadFailed
                    text={`Список ПК і принтерів не завантажився: ${stationErrorText(page.error)}`}
                    onRetry={retry}
                />
            ) : (
                <Skeleton lines={2} className="h-[96px]" />
            )}

            <AttachPrinterDialog
                device={attaching?.device ?? null}
                pcName={attaching?.pc ?? ''}
                onClose={() => setAttaching(null)}
                onAttached={(result) => {
                    setAttaching(null);
                    actions.refresh();
                    toast.success(
                        result.adopted
                            ? `Принтер зайняв наявну картку «${result.printer_label}» (${result.printer_code})`
                            : `Створено картку «${result.printer_label}» (${result.printer_code})`,
                        6000,
                    );
                }}
            />
        </Card>
    );
}

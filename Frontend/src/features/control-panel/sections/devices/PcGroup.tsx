import { useMutation, useQueryClient } from '@tanstack/react-query';

import {
    devicesApi,
    type DeviceKindChange,
    type StationDevice,
    type StationPc,
} from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import { Badge, Button, Card, useConfirm, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import EnrollmentPanel from './EnrollmentPanel';
import InlineName from './InlineName';
import PcFacts from './PcFacts';
import PrinterCardRow from './PrinterCardRow';
import type { usePcActions } from './usePcActions';
import {
    KIND_WORD,
    PC_TONE,
    absenceLine,
    absenceMatters,
    deviceTech,
    pcRepair,
    pcStateLine,
} from './words';

type PcActions = ReturnType<typeof usePcActions>;

/** «Це сканер» and back — the correction the kernel cannot make itself. */
function kindChange(device: StationDevice): { to: DeviceKindChange; label: string } | null {
    switch (device.kind) {
        case 'hid':
        case 'other':
            return { to: 'scanner', label: 'Це сканер' };
        case 'scanner':
            return { to: 'hid', label: 'Це не сканер' };
        default:
            return null;
    }
}

function DeviceRow({
    device,
    canAttach,
    onAttach,
    onRename,
    onKind,
    onForget,
    busy,
}: {
    device: StationDevice;
    canAttach: boolean;
    onAttach: () => void;
    onRename: (label: string) => Promise<unknown>;
    onKind: (to: DeviceKindChange) => void;
    onForget: () => void;
    busy: boolean;
}) {
    const absence = absenceLine(device);
    const change = device.present ? kindChange(device) : null;
    const kernelWords = [device.manufacturer, device.product].filter(Boolean).join(' ');

    return (
        <li className="flex flex-wrap items-start gap-x-4 gap-y-2 py-3">
            {/* A fixed column for the kind: a repeated set of five words is
                what the eye runs down to find «сканер». */}
            <span className="w-36 shrink-0 pt-0.5 text-sm text-ink-muted">
                {KIND_WORD[device.kind]}
            </span>
            <div className="flex min-w-0 flex-1 basis-64 flex-col gap-1">
                <InlineName
                    name={device.name}
                    value={device.label_uk}
                    fallback={device.kind === 'display' ? undefined : kernelWords || undefined}
                    fieldLabel={`Назва пристрою ${device.name}`}
                    onSave={onRename}
                    canEdit
                />
                <span className="text-xs text-ink-subtle">{deviceTech(device)}</span>
                {absence && (
                    <span
                        className={
                            absenceMatters(device)
                                ? 'text-sm font-semibold text-danger'
                                : 'text-sm text-ink-muted'
                        }
                    >
                        {absence}
                    </span>
                )}
                {device.printer && (
                    <span className="text-sm text-ink-muted">
                        картка «{device.printer.label_uk}» ({device.printer.code})
                    </span>
                )}
            </div>
            <div className="flex flex-wrap gap-2">
                {device.kind === 'printer' && device.present && !device.printer && canAttach && (
                    <Button variant="primary" size="sm" onClick={onAttach}>
                        Прикріпити
                    </Button>
                )}
                {change && (
                    <Button
                        variant="outline"
                        size="sm"
                        isLoading={busy}
                        onClick={() => onKind(change.to)}
                    >
                        {change.label}
                    </Button>
                )}
                {!device.present && !device.printer && (
                    <Button variant="ghost" size="sm" isLoading={busy} onClick={onForget}>
                        Забути
                    </Button>
                )}
            </div>
        </li>
    );
}

/**
 * One PC on «Пристрої»: its name, its state and facts, its printer cards, and
 * everything it reported plugged into it («С-3»).
 *
 * Cards and devices are two lists on purpose: a card is what prints (it has a
 * roll and tables), a device is what is plugged in (it has a port and a
 * serial). A Godex is both, and says so from each side — the card names its
 * serial, the device row names its card.
 */
export default function PcGroup({
    pc,
    actions,
    onAttach,
}: {
    pc: StationPc;
    actions: PcActions;
    onAttach: (device: StationDevice, pcName: string) => void;
}) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const confirm = useConfirm();
    const refresh = () => void queryClient.invalidateQueries({ queryKey: staffKeys.printers() });

    const setKind = useMutation({
        mutationFn: ({ id, to }: { id: number; to: DeviceKindChange }) =>
            devicesApi.setDeviceKind(id, to),
        onSuccess: refresh,
        onError: (error) => toast.error(stationErrorText(error), 8000),
    });

    const forgetDevice = useMutation({
        mutationFn: (id: number) => devicesApi.forgetDevice(id),
        onSuccess: refresh,
        onError: (error) => toast.error(stationErrorText(error), 8000),
    });

    // Forgetting an unnamed device loses nothing: plugged back in, it returns
    // as it was. A name somebody gave it is the one thing that does not come
    // back, so only then is the press asked about.
    const askForgetDevice = async (device: StationDevice) => {
        if (device.label_uk) {
            const yes = await confirm({
                title: `Забути «${device.name}»?`,
                message:
                    'Назву, яку йому дали на сайті, буде втрачено. Якщо пристрій підключать знову, він з’явиться під назвою виробника.',
                confirmLabel: 'Забути',
                danger: true,
            });
            if (!yes) return;
        }
        forgetDevice.mutate(device.id);
    };

    const repair = pcRepair(pc);
    const revoked = pc.state === 'revoked';
    const forgettable = (revoked || pc.state === 'pending') && pc.printers.length === 0;

    return (
        <Card padding="md" className="min-w-0">
            <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex min-w-0 flex-col gap-2">
                    <span className="flex flex-wrap items-center gap-2">
                        <InlineName
                            name={pc.name}
                            value={pc.label_uk}
                            fallback={pc.hostname || undefined}
                            fieldLabel={`Назва ПК ${pc.name}`}
                            onSave={async (label) => {
                                await devicesApi.renamePc(pc.agent_id, label);
                                refresh();
                            }}
                            canEdit
                        />
                        <Badge tone={PC_TONE[pc.state]} size="sm">
                            {pcStateLine(pc)}
                        </Badge>
                    </span>
                    <PcFacts pc={pc} />
                    {repair && <span className="text-sm text-ink-muted">{repair}</span>}
                </div>
                <div className="flex flex-wrap gap-2">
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
                    {forgettable && (
                        <Button
                            variant="ghost"
                            size="sm"
                            isLoading={
                                actions.forget.isPending && actions.forget.variables === pc.agent_id
                            }
                            onClick={() => void actions.askForget(pc)}
                        >
                            Забути ПК
                        </Button>
                    )}
                </div>
            </div>

            {actions.shownCode?.agent_id === pc.agent_id && (
                <EnrollmentPanel
                    code={actions.shownCode}
                    onHide={() => actions.setShownCode(null)}
                />
            )}

            {pc.printers.length > 0 && (
                <section className="mt-4" aria-label={`Принтери ПК ${pc.name}`}>
                    <h4 className="m-0 text-sm font-semibold text-ink">Картки принтерів</h4>
                    <ul className="m-0 list-none divide-y divide-line p-0">
                        {pc.printers.map((card) => (
                            <PrinterCardRow
                                key={card.code}
                                card={card}
                                pcState={pc.state}
                                testing={
                                    actions.testPrint.isPending &&
                                    actions.testPrint.variables === card.code
                                }
                                onTest={(code) => actions.testPrint.mutate(code)}
                            />
                        ))}
                    </ul>
                </section>
            )}

            <section className="mt-4" aria-label={`Пристрої ПК ${pc.name}`}>
                <h4 className="m-0 text-sm font-semibold text-ink">Підключено</h4>
                {!pc.agent_version ? (
                    <p className="m-0 mt-1 text-sm text-ink-muted">
                        ПК ще не виходив на зв&apos;язок — пристрої з&apos;являться після
                        реєстрації.
                    </p>
                ) : !pc.reports_devices ? (
                    // A 1.0 agent reports its one printer and nothing else; an
                    // empty list here would read as «nothing is plugged in».
                    <p className="m-0 mt-1 text-sm font-semibold text-warning">
                        Агент {pc.agent_version} не повідомляє про пристрої. Оновіть його до 1.1 —
                        запустіть bootstrap.sh на цьому ПК ще раз.
                    </p>
                ) : pc.devices.length === 0 ? (
                    <p className="m-0 mt-1 text-sm text-ink-muted">
                        ПК не повідомив жодного пристрою USB чи монітора.
                    </p>
                ) : (
                    <ul className="m-0 list-none divide-y divide-line p-0">
                        {pc.devices.map((device) => (
                            <DeviceRow
                                key={device.id}
                                device={device}
                                canAttach={!revoked}
                                onAttach={() => onAttach(device, pc.name)}
                                onRename={async (label) => {
                                    await devicesApi.renameDevice(device.id, label);
                                    refresh();
                                }}
                                onKind={(to) => setKind.mutate({ id: device.id, to })}
                                onForget={() => void askForgetDevice(device)}
                                busy={
                                    (setKind.isPending && setKind.variables?.id === device.id) ||
                                    (forgetDevice.isPending && forgetDevice.variables === device.id)
                                }
                            />
                        ))}
                    </ul>
                )}
            </section>
        </Card>
    );
}

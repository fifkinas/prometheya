import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import {
    devicesApi,
    type AgentRelease,
    type DeviceKindChange,
    type PcCommandKind,
    type StationDevice,
    type StationPc,
    type TableRef,
} from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import { Badge, Button, Card, useConfirm, useToast } from '@/components/ui';
import { kioskIdLine } from '@/features/stations/kioskIdentity';
import { stationErrorText } from '@/features/stations/stationErrors';

import { AgentUpdateLine } from './AgentUpdate';
import EnrollmentPanel from './EnrollmentPanel';
import InlineName from './InlineName';
import PageMove from './PageMove';
import PcFacts from './PcFacts';
import PcSticker, { type StickerPrinter } from './PcSticker';
import PrinterCardRow from './PrinterCardRow';
import RefusalLines from './RefusalLines';
import RestorePcButton from './RestorePcButton';
import type { usePcActions } from './usePcActions';
import {
    COMMAND_WORD,
    KIND_WORD,
    RESTORE_CAUTION,
    STICKER_WORD,
    WAKE_WORD,
    PC_TONE,
    absenceLine,
    commandLine,
    absenceMatters,
    deviceTech,
    pcRepair,
    pcStateLine,
    touchesLine,
    wakeTone,
} from './words';

type PcActions = ReturnType<typeof usePcActions>;

const COMMAND_TONE = {
    muted: 'text-sm text-ink-muted',
    good: 'text-sm text-success',
    bad: 'text-sm font-semibold text-danger',
} as const;

/** «стіл «Збирання 1»» / «столи «…», «…»» — the subject of a confirm's sentence. */
function tablesSubject(tables: readonly string[]): string | null {
    if (tables.length === 0) return null;
    return tables.length === 1 ? `стіл ${tables[0]}` : `столи ${tables.join(', ')}`;
}

/**
 * The confirm of «С-4»'s two acts, naming what stops. A restart blanks the
 * table's screen, and the scanner types into that screen; the printer is the
 * agent's and keeps printing. A reboot stops both.
 */
function commandConfirm(pc: StationPc, kind: PcCommandKind): { title: string; message: string } {
    const screens = pc.kiosk_units
        .map((unit) => unit.label_uk ?? unit.code)
        .filter(Boolean)
        .map((label) => `«${label}»`);
    if (kind === 'restart_kiosk') {
        const who = tablesSubject(screens);
        return {
            title: `Перезапустити екран ПК «${pc.name}»?`,
            message:
                (who
                    ? `${who.charAt(0).toUpperCase()}${who.slice(1)} ${screens.length === 1 ? 'не скануватиме' : 'не скануватимуть'} близько хвилини: `
                    : 'Екран цього ПК згасне приблизно на хвилину: ') +
                'браузер столу закриється і відкриється знову. Друк етикеток триває.',
        };
    }
    const printing = pc.printers.flatMap((card) => card.workplaces.map((w) => `«${w.label_uk}»`));
    const all = [...new Set([...screens, ...printing])];
    const who = tablesSubject(all);
    return {
        title: `Перезавантажити ПК «${pc.name}»?`,
        message:
            'ПК вимкнеться і ввімкнеться знову. ' +
            (who
                ? `Поки він завантажується, ${who} ${all.length === 1 ? 'не працює' : 'не працюють'} — ні сканування, ні етикеток. `
                : 'Поки він завантажується, з нього нічого не працює. ') +
            'Якщо на ПК саме друкуються етикетки, сервер команду не надішле і скаже чому.',
    };
}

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
    pagesAvailable = null,
    tables = [],
    unmatchedPages = false,
    canManageProduction = false,
    stickerPrinters = [],
    agentRelease = null,
}: {
    pc: StationPc;
    /** «ПГ-6b»: the page's release and switch; null — the card says nothing of updates. */
    agentRelease?: AgentRelease | null;
    actions: PcActions;
    onAttach: (device: StationDevice, pcName: string) => void;
    /** «О-4b»: whether Redis could say where the pages are; null — say nothing of pages. */
    pagesAvailable?: boolean | null;
    /** The active tables the PC's page may be moved to. */
    tables?: readonly TableRef[];
    /** Pages beat that matched no PC row («Сторінки без ПК у списку»). */
    unmatchedPages?: boolean;
    /** «Я-21»: the table picker's «Створити стіл…» needs the right to make tables. */
    canManageProduction?: boolean;
    /** «ПГ-4»: the active printers a PC sticker may go to; none — no button. */
    stickerPrinters?: readonly StickerPrinter[];
}) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const confirm = useConfirm();
    const refresh = () => void queryClient.invalidateQueries({ queryKey: staffKeys.printers() });
    const [sticker, setSticker] = useState(false);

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

    // No toast on success: the line under the PC turns to «надіслано» and then
    // to the PC's own answer, which is the durable proof a toast is not.
    const sendCommand = useMutation({
        mutationFn: (kind: PcCommandKind) => devicesApi.sendCommand(pc.agent_id, kind),
        onSuccess: refresh,
        onError: (error) => toast.error(stationErrorText(error), 8000),
    });

    // «ПГ-3a»: no confirmation — a wake harms nothing — and no toast: the row's
    // own line turns to «Сигнал надіслано…» and then to the PC's answer. A
    // refused press says the server's sentence and reports nothing as done.
    const wakePc = useMutation({
        mutationFn: () => devicesApi.wakePc(pc.agent_id),
        onSuccess: refresh,
        onError: (error) => toast.error(stationErrorText(error), 8000),
    });

    const askCommand = async (kind: PcCommandKind) => {
        const yes = await confirm({
            ...commandConfirm(pc, kind),
            confirmLabel: COMMAND_WORD[kind],
            danger: true,
        });
        if (yes) sendCommand.mutate(kind);
    };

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
    // «ПГ-2»: on and asking — «Повернути ПК» is then the first act on the row.
    const knocking = revoked && Boolean(pc.knock);
    const forgettable = (revoked || pc.state === 'pending') && pc.printers.length === 0;
    // The two acts need a PC that is polling now and an agent that knows them;
    // otherwise the state line and its repair above already say why not.
    const commandable = pc.state === 'online' && pc.reports_devices;
    const commandWaiting = pc.command?.status === 'sent' || pc.command?.status === 'fetched';
    const command = pc.command ? commandLine(pc.command) : null;
    // A silent PC, or a revoked one whose refusal is said beside the button. A
    // server before «ПГ-3a» sends no readiness, and then there is no button.
    const wakeable =
        pc.wake_ready !== undefined &&
        pc.wake_ready !== null &&
        (pc.state === 'offline' || pc.state === 'revoked');
    const wakeBlocked = pc.wake_blocked ?? null;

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
                    <PcFacts
                        pc={pc}
                        agentUpdate={<AgentUpdateLine pc={pc} release={agentRelease} />}
                    />
                    {/* «СК-29»: which kiosk cookie beats here — the same words
                        stand in the corner of the PC's own screen. */}
                    {pc.page?.kiosk_id !== undefined && (
                        <span className="text-sm text-ink-muted">
                            {kioskIdLine(pc.page.kiosk_id)}
                        </span>
                    )}
                    <RefusalLines
                        tables={pc.kiosk_units.map((unit) => ({
                            label: unit.label_uk ?? unit.code,
                            refusals: unit.refusals,
                        }))}
                    />
                    {/* «О-4b»: only a PC that has enrolled can carry a page;
                        a pending or revoked one has nothing to report. */}
                    {pagesAvailable !== null &&
                        (pc.state === 'online' || pc.state === 'offline') && (
                            <PageMove
                                subject={pc.name}
                                page={pc.page ?? null}
                                available={pagesAvailable}
                                tables={tables}
                                move={(toCode, kioskId) =>
                                    devicesApi.movePc(pc.agent_id, toCode, kioskId)
                                }
                                unmatchedPages={unmatchedPages}
                                canCreate={canManageProduction}
                            />
                        )}
                    {pc.touches_today && (
                        <span className="text-sm text-ink-muted">
                            {touchesLine(pc.touches_today)}
                        </span>
                    )}
                    {repair && <span className="text-sm text-ink-muted">{repair}</span>}
                    {command && (
                        <span role="status" className={COMMAND_TONE[command.tone]}>
                            {command.text}
                        </span>
                    )}
                    {pc.wake && (
                        <span role="status" className={COMMAND_TONE[wakeTone(pc.wake)]}>
                            {pc.wake.line}
                        </span>
                    )}
                    {wakeable && wakeBlocked && (
                        <span className="text-sm text-ink-muted" id={`wake-why-${pc.agent_id}`}>
                            {wakeBlocked}
                        </span>
                    )}
                </div>
                <div className="flex flex-wrap gap-2">
                    {knocking && (
                        <RestorePcButton agentId={pc.agent_id} knocking actions={actions} />
                    )}
                    {wakeable && (
                        <Button
                            variant="primary"
                            size="sm"
                            disabled={wakeBlocked !== null}
                            aria-describedby={wakeBlocked ? `wake-why-${pc.agent_id}` : undefined}
                            isLoading={wakePc.isPending}
                            onClick={() => wakePc.mutate()}
                        >
                            {WAKE_WORD}
                        </Button>
                    )}
                    {commandable && pc.kiosk_units.length > 0 && (
                        <Button
                            variant="outline"
                            size="sm"
                            disabled={commandWaiting}
                            isLoading={
                                sendCommand.isPending && sendCommand.variables === 'restart_kiosk'
                            }
                            onClick={() => void askCommand('restart_kiosk')}
                        >
                            {COMMAND_WORD.restart_kiosk}
                        </Button>
                    )}
                    {commandable && (
                        <Button
                            variant="outline"
                            size="sm"
                            disabled={commandWaiting}
                            isLoading={sendCommand.isPending && sendCommand.variables === 'reboot'}
                            onClick={() => void askCommand('reboot')}
                        >
                            {COMMAND_WORD.reboot}
                        </Button>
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
                    {stickerPrinters.length > 0 && (
                        <Button
                            variant="outline"
                            size="sm"
                            aria-expanded={sticker}
                            onClick={() => setSticker((open) => !open)}
                        >
                            {STICKER_WORD}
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
            {revoked && <p className="m-0 mt-2 text-sm text-ink-muted">{RESTORE_CAUTION}</p>}
            {sticker && stickerPrinters.length > 0 && (
                <PcSticker
                    agentId={pc.agent_id}
                    printers={stickerPrinters}
                    preferred={pc.printers.find((card) => card.is_active)?.code ?? null}
                    onClose={() => setSticker(false)}
                />
            )}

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
                                    actions.testPrint.variables.code === card.code
                                }
                                onTest={(code, mode) => actions.testPrint.mutate({ code, mode })}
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

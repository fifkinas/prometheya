import { useMutation, useQueryClient } from '@tanstack/react-query';

import {
    SHELL_ACTS,
    devicesApi,
    type StationTablet,
    type TableRef,
    type TabletAct,
} from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import { Badge, Button, Card, CardHeader, useConfirm, useToast } from '@/components/ui';
import TablePicker from '@/features/hall/TablePicker';
import { kioskIdLine } from '@/features/stations/kioskIdentity';
import { stationErrorText } from '@/features/stations/stationErrors';

import InlineName from './InlineName';
import RefusalLines from './RefusalLines';
import TabletPinBlock from './TabletPin';
import TabletScreensBlock from './TabletScreens';
import {
    TABLET_COMMAND_WORD,
    chargeLine,
    pilotLines,
    screenLines,
    screenLockLine,
    storageLine,
    tabletCommandLine,
    tabletOutboxLine,
    tabletStateLine,
    touchesLine,
} from './words';

const COMMAND_TONE = {
    muted: 'text-sm text-ink-muted',
    good: 'text-sm text-success',
    bad: 'text-sm font-semibold text-danger',
} as const;

type Carrier = NonNullable<StationTablet['carrier']>;

/** The row's carrier: the server's word, or read off `app` for an older server. */
function carrierOf(tablet: StationTablet): Carrier {
    if (tablet.carrier) return tablet.carrier;
    if (tablet.app.startsWith('Прометея')) return 'shell';
    if (tablet.app.startsWith('Fully')) return 'fully';
    return 'browser';
}

/** «стіл «Збирання 1»», the subject of the confirms. */
function tableOf(tablet: StationTablet): string {
    return tablet.workplace ? `стіл «${tablet.workplace.label_uk}»` : 'стіл цього планшета';
}

function commandConfirm(
    tablet: StationTablet,
    kind: TabletAct,
): { title: string; message: string; requireText?: string } {
    const table = tableOf(tablet);
    if (kind === 'reload_page') {
        return {
            title: `Перезапустити сторінку на планшеті «${tablet.name}»?`,
            message: `Сторінка відкриється заново - ${table} не відповідатиме близько десяти секунд. Хто сидить за столом, той і сидить.`,
        };
    }
    if (kind === 'open_tablet') {
        return {
            title: `Відкрити планшет «${tablet.name}» на 10 хвилин?`,
            message: `Оболонка зніме блокування кіоску: на планшеті можна буде вийти зі сторінки столу. Через 10 хвилин кіоск повернеться сам. Поки планшет відкритий, ${table} може не сканувати.`,
        };
    }
    if (kind === 'retire_kiosk') {
        // P-154 D2.3: the site asks, and the tablet asks again for a held hand.
        return {
            title: `Зняти кіоск із планшета «${tablet.name}»?`,
            message: `Планшет покаже картку на 10 хвилин, і кіоск знімуть, лише якщо хтось на місці триматиме кнопку 3 секунди. Після цього планшет стане звичайним Android і перестане бути столом; повернути кіоск можна лише скиданням планшета.`,
            requireText: tablet.name,
        };
    }
    return {
        title: `Перезавантажити планшет «${tablet.name}»?`,
        message:
            carrierOf(tablet) === 'shell'
                ? `Планшет вимкнеться і ввімкнеться знову - ${table} не скануватиме близько двох хвилин. Оболонка відмовить, якщо планшет перезавантажувався менше ніж 10 хвилин тому.`
                : `Планшет вимкнеться і ввімкнеться знову - ${table} не скануватиме близько двох хвилин. Без прав Device Owner у Fully Kiosk планшет команду проігнорує і залишиться на зв'язку.`,
    };
}

/**
 * «Поставити на стіл…» / «Перенести на стіл…» («СК-38», «Я-21»): the table
 * picker, whose pick is the press. The press only sends, and names the kiosk
 * identity the row showed («СК-29»); the line under the tablet says what
 * became of it.
 */
function TabletMove({
    tablet,
    tables,
    disabled,
    canCreate,
}: {
    tablet: StationTablet;
    tables: readonly TableRef[];
    disabled: boolean;
    canCreate: boolean;
}) {
    const seated = tablet.workplace !== null;
    return (
        <div className="min-w-0 max-w-md">
            <TablePicker
                label={seated ? 'Перенести на стіл…' : 'Поставити на стіл…'}
                deviceKind="tablet"
                deviceName={tablet.name}
                currentCode={tablet.workplace?.code ?? null}
                fallback={tables}
                canCreate={canCreate}
                disabled={disabled}
                disabledReason="Команду надіслано - дочекайтеся відповіді планшета."
                onPut={(toCode) =>
                    devicesApi.moveTablet(tablet.id, toCode, tablet.kiosk_id ?? null)
                }
                swap={{
                    ownId: String(tablet.id),
                    onSwap: (withId, toCode) =>
                        devicesApi.swap({
                            kind: 'tablet',
                            device_id: String(tablet.id),
                            with_id: withId,
                            to_code: toCode,
                            kiosk_id: tablet.kiosk_id ?? null,
                        }),
                }}
            />
        </div>
    );
}

function TabletRow({
    tablet,
    tables,
    canCreate,
}: {
    tablet: StationTablet;
    tables: readonly TableRef[];
    canCreate: boolean;
}) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const confirm = useConfirm();
    const refresh = () => void queryClient.invalidateQueries({ queryKey: staffKeys.devices() });
    const fail = (error: unknown) => toast.error(stationErrorText(error), 8000);

    // No toast on success: the line under the tablet turns to «надіслано»
    // and then to the page's own answer.
    const send = useMutation({
        // «Т-14»: the two shell acts name the kiosk identity the row showed, as a move does.
        mutationFn: (kind: TabletAct) =>
            SHELL_ACTS.includes(kind)
                ? devicesApi.sendTabletCommand(tablet.id, kind, tablet.kiosk_id ?? null)
                : devicesApi.sendTabletCommand(tablet.id, kind),
        onSuccess: refresh,
        onError: fail,
    });
    const forget = useMutation({
        mutationFn: () => devicesApi.forgetTablet(tablet.id),
        onSuccess: refresh,
        onError: fail,
    });

    const askCommand = async (kind: TabletAct) => {
        const yes = await confirm({
            ...commandConfirm(tablet, kind),
            confirmLabel: TABLET_COMMAND_WORD[kind],
            danger: true,
        });
        if (yes) send.mutate(kind);
    };

    const askForget = async () => {
        const yes = await confirm({
            title: `Забути планшет «${tablet.name}»?`,
            message:
                'Рядок планшета і його назва зникнуть з панелі. Якщо планшет знову відкриє сторінку столу, він з’явиться новим рядком під назвою моделі.',
            confirmLabel: 'Забути',
            danger: true,
        });
        if (yes) forget.mutate();
    };

    const online = tablet.state === 'online';
    const carrier = carrierOf(tablet);
    const waiting = tablet.command?.status === 'sent' || tablet.command?.status === 'fetched';
    const command = tablet.command ? tabletCommandLine(tablet.command, carrier) : null;
    const screen = screenLines(tablet);
    const lock = screenLockLine(tablet);
    const held = tabletOutboxLine(tablet);
    const storage = storageLine(tablet.storage_persisted);
    const charge = chargeLine(tablet);
    const pilot = pilotLines(tablet.pilot, tablet);
    const scanner = tablet.scanner_label ?? '';
    const tech = [tablet.model || 'модель невідома', tablet.app || null, tablet.address]
        .filter(Boolean)
        .join(' · ');

    return (
        <li className="flex flex-wrap items-start justify-between gap-3 py-3">
            <div className="flex min-w-0 flex-1 basis-72 flex-col gap-1">
                <span className="flex flex-wrap items-center gap-2">
                    <InlineName
                        name={tablet.name}
                        value={tablet.label_uk}
                        fieldLabel={`Назва планшета ${tablet.name}`}
                        onSave={async (label) => {
                            await devicesApi.renameTablet(tablet.id, label);
                            refresh();
                        }}
                        canEdit
                    />
                    <Badge tone={online ? 'success' : 'danger'} size="sm">
                        {tabletStateLine(tablet)}
                    </Badge>
                </span>
                <span className="text-sm text-ink-muted">
                    {tablet.workplace
                        ? `показує стіл «${tablet.workplace.label_uk}»`
                        : 'ще не закріплений за столом'}
                </span>
                {tablet.kiosk_id !== undefined && (
                    <span className="text-sm text-ink-muted">{kioskIdLine(tablet.kiosk_id)}</span>
                )}
                <InlineName
                    name={scanner ? `Сканер: ${scanner}` : 'Сканер не записано'}
                    value={scanner}
                    fieldLabel={`Сканер планшета ${tablet.name}`}
                    editLabel={scanner ? 'Змінити сканер' : 'Записати сканер'}
                    lineClassName="text-sm text-ink-muted"
                    onSave={async (label) => {
                        await devicesApi.setTabletScanner(tablet.id, label);
                        refresh();
                    }}
                    canEdit
                />
                {tablet.workplace && (
                    <RefusalLines
                        tables={[{ label: tablet.workplace.label_uk, refusals: tablet.refusals }]}
                    />
                )}
                {/* «СК-56»: the scans it still holds, and whether its browser keeps them. */}
                {held && <span className="text-sm font-semibold text-ink">{held}</span>}
                {storage && <span className="text-sm text-ink-muted">{storage}</span>}
                <span
                    className={
                        charge.alarm
                            ? 'text-sm font-semibold text-danger'
                            : 'text-sm text-ink-muted'
                    }
                >
                    {charge.text}
                </span>
                {charge.alarm && (
                    <span className="text-sm text-ink-muted">
                        Перевірте кабель живлення в боксі і зарядний блок.
                    </span>
                )}
                {tablet.touches_today && (
                    <span className="text-sm text-ink-muted">
                        {touchesLine(tablet.touches_today)}
                    </span>
                )}
                {pilot.length > 0 && (
                    <section
                        aria-label={`Замір пілоту за сьогодні: ${tablet.name}`}
                        className="mt-1 flex flex-col gap-0.5 border-t border-line pt-2"
                    >
                        <span className="text-xs font-semibold text-ink-subtle">
                            Замір пілоту - сьогодні
                        </span>
                        {pilot.map((line) => (
                            <span
                                key={line.text}
                                className={
                                    line.alarm
                                        ? 'text-sm font-semibold text-danger'
                                        : 'text-sm text-ink-muted'
                                }
                            >
                                {line.text}
                            </span>
                        ))}
                    </section>
                )}
                {!online && (
                    <span className="text-sm text-ink-muted">
                        Перевірте, чи планшет увімкнений, чи є Wi-Fi і чи відкрита на ньому сторінка
                        столу.
                    </span>
                )}
                {screen.map((line) => (
                    <span key={line} className="text-sm text-ink-muted">
                        {line}
                    </span>
                ))}
                {lock && (
                    <span
                        role={lock.alarm ? 'alert' : undefined}
                        className={
                            lock.alarm
                                ? 'text-sm font-semibold text-danger'
                                : 'text-sm text-ink-muted'
                        }
                    >
                        {lock.text}
                    </span>
                )}
                <span className="text-xs text-ink-subtle">{tech}</span>
                {command && (
                    <span role="status" className={COMMAND_TONE[command.tone]}>
                        {command.text}
                    </span>
                )}
                {online && (
                    <TabletMove
                        tablet={tablet}
                        tables={tables}
                        disabled={waiting}
                        canCreate={canCreate}
                    />
                )}
            </div>
            <div className="flex flex-wrap gap-2">
                {online && (
                    <Button
                        variant="outline"
                        size="sm"
                        disabled={waiting}
                        isLoading={send.isPending && send.variables === 'reload_page'}
                        onClick={() => void askCommand('reload_page')}
                    >
                        {TABLET_COMMAND_WORD.reload_page}
                    </Button>
                )}
                {/* P-154 D2.5: a reboot for our shell as for Fully; a bare browser cannot. */}
                {online && carrier !== 'browser' && (
                    <Button
                        variant="outline"
                        size="sm"
                        disabled={waiting}
                        isLoading={send.isPending && send.variables === 'reboot_tablet'}
                        onClick={() => void askCommand('reboot_tablet')}
                    >
                        {TABLET_COMMAND_WORD.reboot_tablet}
                    </Button>
                )}
                {online &&
                    carrier === 'shell' &&
                    SHELL_ACTS.map((kind) => (
                        <Button
                            key={kind}
                            variant={kind === 'retire_kiosk' ? 'ghost' : 'outline'}
                            size="sm"
                            disabled={waiting}
                            isLoading={send.isPending && send.variables === kind}
                            onClick={() => void askCommand(kind)}
                        >
                            {TABLET_COMMAND_WORD[kind]}
                        </Button>
                    ))}
                {!online && (
                    <Button
                        variant="ghost"
                        size="sm"
                        isLoading={forget.isPending}
                        onClick={() => void askForget()}
                    >
                        Забути
                    </Button>
                )}
            </div>
        </li>
    );
}

/**
 * «Планшети» on «Пристрої» («Т-2b»): every tablet that runs a station page,
 * as its own beat reported it — the table, the charge, the browser — with the
 * two acts a page can do for itself.
 *
 * A tablet is never added here: it appears the minute a station page opens on
 * it. The scanner on its hub is never detected — a wedge is a keyboard to the
 * page and invisible to it — so a person writes down which one hangs there
 * («СК-4», the scanner register); a table whose scans stop is the idle notice's.
 *
 * «СК-38»: the table is given here. A tablet whose kiosk cookie is bound to no
 * table reads «ще не закріплений за столом» and offers every active table.
 *
 * «Т-13»: «Екрани планшетів» sits above the list; each row says its screen.
 * «Т-14»: a tablet in our shell is also offered
 * «Відкрити планшет на 10 хвилин» and «Зняти кіоск», and the service PIN of
 * the offline door closes the card for a session with MANAGE_SYSTEM (P-154 D5).
 */
export default function TabletGroup({
    tablets,
    tables,
    canManageSystem = false,
    canManageProduction = false,
}: {
    tablets: readonly StationTablet[];
    tables: readonly TableRef[];
    canManageSystem?: boolean;
    /** «Я-21»: the picker's «Створити стіл…» needs the right to make tables. */
    canManageProduction?: boolean;
}) {
    return (
        <Card padding="md" className="min-w-0">
            <CardHeader
                title="Планшети столів"
                subtitle="Планшет з’являється тут сам, щойно на ньому відкривається сторінка столу, і повідомляє про себе щохвилини."
            />
            <TabletScreensBlock />
            {tablets.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">
                    Жоден планшет ще не відкривав сторінку столу.
                </p>
            ) : (
                <ul className="m-0 list-none divide-y divide-line p-0">
                    {tablets.map((tablet) => (
                        <TabletRow
                            key={tablet.id}
                            tablet={tablet}
                            tables={tables}
                            canCreate={canManageProduction}
                        />
                    ))}
                </ul>
            )}
            {canManageSystem && <TabletPinBlock />}
        </Card>
    );
}

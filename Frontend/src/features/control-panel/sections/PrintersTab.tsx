import { useState } from 'react';
import { Plus, Printer as PrinterIcon } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
    staffApi,
    type DiscoveredPrinter,
    type LabelKindRow,
    type PrinterCard,
    type PrinterCreatePayload,
    type PrinterProbe,
    type PrinterUpdatePayload,
    type PrintMode,
    type TestPrintMode,
} from '@/api/staff.api';
import {
    Badge,
    Button,
    Card,
    Input,
    Modal,
    Select,
    Skeleton,
    Switch,
    useConfirm,
    useToast,
} from '@/components/ui';
import { savedRollLayouts } from '@/api/labelLayouts.api';
import { staffKeys } from '@/api/queryKeys';
import { printersQuery } from '@/features/panel/queries/staff';
import LabelLayoutsCard from './printers/LabelLayoutsCard';
import LabelRunDefaultCard from './printers/LabelRunDefaultCard';
import NameFitLine from './printers/NameFitLine';
import NetworkPrinterDialog from './printers/NetworkPrinterDialog';
import StationPrintersCard from './printers/StationPrintersCard';
import TestPrintControl from './printers/TestPrintControl';
import { testPrintSent } from './printers/testPrintWords';

/**
 * «Принтери та формати» — the machines, their rolls, and what prints on each.
 *
 * Everything on this screen used to be a constant in the image: two USB serials
 * at the top of `printer_service.py`, the geometry spelled into the command
 * builders, and the choice between the two machines an `if/else`. A third
 * printer did not fit that shape, a roll change was a deploy, and the owner's
 * «выбирать принтер, на который это печатать» was not expressible at all.
 *
 * Two things are deliberately harder here than they look.
 *
 * **A printer card is not a preference.** A wrong serial does not fail — it
 * prints battery labels onto the roll of worker stickers, and the first person
 * to find out is whoever comes to collect them. So every field says what it is
 * for, and every change lands in «Журнал» with the old value beside the new.
 *
 * **A built-in card cannot be deleted.** Its numbers also ship inside the image
 * as the fallback that keeps the plant printing when the table is unreadable,
 * so deleting the row would not remove the printer — only make it uneditable.
 * Switching it off is the honest version of that intention.
 */

const emptyDraft = (): PrinterCreatePayload => ({
    code: '',
    label_uk: '',
    usb_serial: '',
    // «MOCK» is also the switch that makes printing an emulation off-hardware,
    // which is exactly what a card nobody has wired up yet should do.
    device_fallback: 'MOCK',
    width_mm: 58,
    height_mm: 40,
    gap_mm: 3,
    darkness: 12,
    speed: 4,
    is_active: true,
    graphic_invert: false,
    print_mode: 'text',
});

/**
 * «Вид наклейок» («НЛ-1a»). The printer's own font is what the plant has
 * always printed; the picture is drawn by the server, margins even to the
 * dot. The switch is the rollout and the rollback, one printer at a time.
 */
const PRINT_MODE_OPTIONS: { value: PrintMode; label: string }[] = [
    { value: 'text', label: 'Шрифт принтера' },
    { value: 'picture', label: 'Малюнок (рівні поля)' },
];

/**
 * Why one kind's «Малюнком» cannot be turned on («НЛ-1b»), or null when it can.
 * The same two sentences the server refuses with, shown before anybody presses.
 */
function drawnBlockedReason(
    kind: LabelKindRow,
    printer: Pick<PrinterCard, 'print_mode'> | undefined,
): string | null {
    if (printer?.print_mode !== 'picture')
        return 'Спершу перемкніть принтер на «Малюнок (рівні поля)».';
    if (kind.layout_active) return 'Діє збережений макет - він друкується шрифтом принтера.';
    return null;
}

const clampNumber = (raw: string, min: number, max: number): number => {
    const digits = raw.replace(/\D/g, '');
    if (!digits) return min;
    return Math.min(max, Math.max(min, parseInt(digits, 10)));
};

/**
 * What the machine would actually do if somebody pressed print now.
 *
 * On 20.08.2026 nothing came out of any of the three printers and no screen in
 * the system could say why: a card holding «MOCK» prints an emulation and
 * reports success, and a card naming a device with no udev rule behind it dies
 * inside a queue worker. Neither is visible from a print form. The card says it
 * plainly now, in the words of the thing that has to be fixed.
 */
const probeText = (probe: PrinterProbe): string => {
    switch (probe.state) {
        case 'serial':
            return `Знайдено за серійним номером: ${probe.device}`;
        case 'fallback':
            return `Пристрій: ${probe.device}`;
        case 'missing':
            return `Пристрою ${probe.device} немає - не створено правило udev`;
        case 'mock':
            return 'Емуляція: наклейка не виходить із принтера';
        // The three below are a station printer, where the answer comes from
        // the agent's own heartbeat rather than from the server's filesystem:
        // nobody has enrolled it yet, the station PC stopped calling, or it
        // calls and does not see the printer. Three different errands.
        case 'agent_pending':
            return 'Очікує реєстрації: агент на ПК столу ще не ввів код';
        case 'agent_offline':
            return 'ПК столу не на зв’язку - перевірте живлення і мережу ПК';
        case 'agent_no_device':
            return `ПК столу на зв’язку, але не бачить принтер (${probe.device || 'пристрій не названо'})`;
        // «С-2»: the 26.09 silence, now a state. A run to it is refused.
        case 'agent_mock':
            return 'Емуляція: ПК столу налаштовано на MOCK - етикетки не друкуються';
        // «Т-3»: what the poller last found at the card's address.
        case 'network':
            return `У мережі: ${probe.device}`;
        case 'unreachable':
            return `Не відповідає в мережі: ${probe.device} - перевірте кабель Ethernet і живлення`;
    }
};

/** Semantic tokens, never colour-named ones (invariant 17). */
const probeColour = (state: PrinterProbe['state']): string => {
    if (
        state === 'missing' ||
        state === 'agent_offline' ||
        state === 'agent_no_device' ||
        state === 'agent_mock' ||
        state === 'unreachable'
    ) {
        return 'text-danger';
    }
    // «Очікує реєстрації» is an install step somebody still owes, not a
    // breakage: the printer has never worked yet, so red would be a lie.
    if (state === 'mock' || state === 'agent_pending') return 'text-warning';
    return 'text-success';
};

/** Which end of the cable the machine hangs off — «М-6». */
const TRANSPORT_LABELS: Record<PrinterCard['transport'], string> = {
    usb: 'USB сервера',
    agent: 'агент столу',
    tcp: 'мережа',
};

export default function PrintersTab() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [modalOpen, setModalOpen] = useState(false);
    const [editingCode, setEditingCode] = useState<string | null>(null);
    const [draft, setDraft] = useState<PrinterCreatePayload>(emptyDraft());
    // What «Знайти новий принтер» answered: null — not asked yet, [] — nothing
    // new on the bus, several — the person picks which serial goes in the field.
    const [discovered, setDiscovered] = useState<DiscoveredPrinter[] | null>(null);
    // A network card's address («Т-3»), edited beside the draft rather than in
    // it: the create payload has no address — a network card is added through
    // its own dialog.
    const [address, setAddress] = useState('');
    const [networkOpen, setNetworkOpen] = useState(false);

    const { data, isLoading } = useQuery({
        ...printersQuery(),
        // Plugging a printer in produces no event this application can hear:
        // the kernel tells the server, and nothing tells the browser. Fifteen
        // seconds is how long a ghost card takes to appear after somebody in
        // the office connects a machine, and the request is three rows and a
        // /sys scan. Precedent: the «Звук» tab polls the radio every ten.
        refetchInterval: 15_000,
    });
    // «НЛ-3b»: its own read and no poll — it lays out every active card's name,
    // and it moves with a roll or a card, not with a cable.
    const nameFit = useQuery({
        queryKey: staffKeys.printersNameFit(),
        queryFn: staffApi.getPrintersNameFit,
        staleTime: 60_000,
    });
    const printers = data?.printers ?? [];
    const labelKinds = data?.label_kinds ?? [];
    const unbound = data?.attached_unbound ?? [];

    const refresh = () => {
        // A roll, a mode or an assignment moves which names fit («НЛ-3b»).
        void queryClient.invalidateQueries({ queryKey: staffKeys.printersNameFit() });
        return queryClient.invalidateQueries({ queryKey: staffKeys.printers() });
    };

    const saveMutation = useMutation({
        mutationFn: () => {
            if (!editingCode) return staffApi.createPrinter(draft);
            // `code` is left out on purpose: it is what the label kinds point
            // at, so renaming it would be a silent reassignment.
            // A station printer's device is chosen by the table's own PC, so its
            // two USB fields are not the server's to send back: the card stores
            // an empty serial, and sending it refused the whole save.
            // A network printer has no USB fields either; its address is what
            // finds it, and that is what goes back («Т-3»).
            const transport = printers.find((p) => p.code === editingCode)?.transport;
            const patch: PrinterUpdatePayload = {
                label_uk: draft.label_uk,
                ...(transport === 'agent'
                    ? {}
                    : transport === 'tcp'
                      ? { address: address.trim() }
                      : {
                            usb_serial: draft.usb_serial,
                            device_fallback: draft.device_fallback,
                        }),
                width_mm: draft.width_mm,
                height_mm: draft.height_mm,
                gap_mm: draft.gap_mm,
                darkness: draft.darkness,
                speed: draft.speed,
                is_active: draft.is_active,
                graphic_invert: draft.graphic_invert,
                print_mode: draft.print_mode,
            };
            return staffApi.updatePrinter(editingCode, patch);
        },
        onSuccess: (res) => {
            setModalOpen(false);
            void refresh();
            // «П-9b»: a layout made ahead for this roll prints from the card's
            // first label — said now, not discovered on a sticker. On an edit
            // only when the roll itself moved, and only for the kinds this
            // card prints: any other kind's layout would not come off it. A
            // new card has no kinds yet, so it hears about all of them.
            const before = editingCode ? printers.find((p) => p.code === editingCode) : undefined;
            const rollMoved =
                before?.width_mm !== draft.width_mm || before.height_mm !== draft.height_mm;
            const ownKinds = new Set(
                labelKinds.filter((kind) => kind.printer_code === editingCode).map((k) => k.code),
            );
            const ahead = rollMoved ? savedRollLayouts(res) : null;
            const layouts = (ahead?.layouts ?? []).filter(
                (layout) => !editingCode || ownKinds.has(layout.kind),
            );
            const lines = ahead
                ? layouts.map(
                      (layout) =>
                          `Для рулону ${ahead.roll.w} × ${ahead.roll.h} уже є збережений макет: ${layout.label_uk}, версія ${layout.version} - друкуватиметься він.`,
                  )
                : [];
            if (lines.length > 0) toast.success(['Збережено.', ...lines].join(' '), 10000);
            else toast.success('Збережено');
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося зберегти', 6000),
    });

    const assignMutation = useMutation({
        mutationFn: ({ kind, printerCode }: { kind: string; printerCode: string }) =>
            staffApi.assignLabelKind(kind, printerCode),
        onSuccess: () => void refresh(),
        onError: (error: Error) => toast.error(error.message || 'Не вдалося переназначити', 6000),
    });

    // «НЛ-1b»: one kind's «Малюнком». The toast names the kind and the way it
    // prints now; a refusal says the server's own reason.
    const drawnMutation = useMutation({
        mutationFn: ({ kind, drawn }: { kind: LabelKindRow; drawn: boolean }) =>
            staffApi.setLabelKindDrawn(kind.code, drawn),
        onSuccess: (_res, { kind, drawn }) => {
            void refresh();
            toast.success(
                `«${kind.label_uk}» тепер друкується ${drawn ? 'малюнком' : 'шрифтом принтера'}`,
            );
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося змінити спосіб друку', 6000),
    });

    // «НЛ-4» (F2): «Друкувати малюнком» under a card whose names overflow the
    // font — the printer's mode and its name stickers' «Малюнком» in one
    // request. The toast names the printer; a refusal is said under the press,
    // in the server's words, by that printer's line (`variables` says whose).
    const drawNamesMutation = useMutation({
        mutationFn: (printer: PrinterCard) => staffApi.drawNames(printer.code),
        onSuccess: (_res, printer) => {
            void refresh();
            toast.success(`«${printer.label_uk}» тепер друкує назви малюнком`);
        },
    });

    // The proof beside the switch: that kind's own sticker, drawn, on its printer.
    const testKindMutation = useMutation({
        networkMode: 'always',
        mutationFn: ({ kind }: { kind: LabelKindRow }) =>
            staffApi.testPrintKind(kind.printer_code, kind.code),
        onSuccess: (res, { kind }) => {
            toast.success(
                res.state === 'mock'
                    ? 'Емуляція: завдання пройшло, але наклейка не друкувалася'
                    : `Пробну наклейку «${kind.label_uk}» малюнком відправлено на ${res.device}`,
                6000,
            );
        },
        onError: (error: Error) => toast.error(error.message || 'Пробний друк не вдався', 8000),
    });

    // Slow by design: the backend waits for the queue worker instead of
    // reporting the queue, because «Готово» that means «queued» is exactly the
    // answer that made three dead printers look healthy.
    const testMutation = useMutation({
        networkMode: 'always',
        mutationFn: ({ code, mode }: { code: string; mode: TestPrintMode | undefined }) =>
            staffApi.testPrint(code, mode),
        onSuccess: (res, { mode }) => {
            void refresh();
            toast.success(
                res.state === 'mock'
                    ? 'Емуляція: завдання пройшло, але наклейка не друкувалася'
                    : testPrintSent(mode, res.device),
                6000,
            );
        },
        onError: (error: Error) => toast.error(error.message || 'Тестовий друк не вдався', 8000),
    });

    const deleteMutation = useMutation({
        mutationFn: (code: string) => staffApi.deletePrinter(code),
        onSuccess: () => {
            setModalOpen(false);
            void refresh();
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося видалити', 6000),
    });

    // The way a serial gets into a new card without anybody opening a shell on
    // the server (batch «Г6»). One unknown machine — the common case — goes
    // straight into the field; several stay on screen as a choice.
    const discoverMutation = useMutation({
        mutationFn: staffApi.discoverPrinters,
        onSuccess: (found) => {
            const only = found.length === 1 ? found[0] : undefined;
            if (only) {
                setDraft((prev) => ({ ...prev, usb_serial: only.serial }));
                setDiscovered(null);
                return;
            }
            setDiscovered(found);
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося опитати USB на сервері', 6000),
    });

    const openNew = (usbSerial?: string) => {
        setEditingCode(null);
        setDraft(usbSerial ? { ...emptyDraft(), usb_serial: usbSerial } : emptyDraft());
        setDiscovered(null);
        setModalOpen(true);
    };

    const openEdit = (printer: PrinterCard) => {
        setEditingCode(printer.code);
        setAddress(printer.address ?? '');
        setDraft({
            code: printer.code,
            label_uk: printer.label_uk,
            usb_serial: printer.usb_serial,
            device_fallback: printer.device_fallback,
            width_mm: printer.width_mm,
            height_mm: printer.height_mm,
            gap_mm: printer.gap_mm,
            darkness: printer.darkness,
            speed: printer.speed,
            is_active: printer.is_active,
            graphic_invert: printer.graphic_invert,
            print_mode: printer.print_mode,
        });
        setModalOpen(true);
    };

    const editing = editingCode ? printers.find((p) => p.code === editingCode) : undefined;

    const removeEditing = async () => {
        if (!editing) return;
        const yes = await confirm({
            title: `Видалити принтер «${editing.label_uk}»?`,
            message: 'Картку буде стерто. Наклейки, що друкуються на ньому, треба переназначити.',
            confirmLabel: 'Видалити',
            danger: true,
        });
        if (yes) deleteMutation.mutate(editing.code);
    };

    return (
        <div>
            <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
                <h2 className="m-0 flex items-center gap-2 text-xl font-semibold tracking-tight text-accent-text">
                    Принтери та формати
                    <span className="rounded-full bg-surface-raised px-2 py-0.5 text-sm font-semibold text-ink-muted">
                        {printers.length}
                    </span>
                </h2>
                <div className="flex flex-wrap gap-2">
                    <Button variant="outline" size="sm" onClick={() => setNetworkOpen(true)}>
                        Додати мережевий принтер
                    </Button>
                    <Button variant="success" size="sm" onClick={() => openNew()}>
                        <Plus size={16} aria-hidden="true" />
                        Новий принтер
                    </Button>
                </div>
            </div>

            {isLoading && <Skeleton lines={3} className="h-[130px]" />}

            <div className="-m-2 grid grid-cols-1 gap-3 p-2 md:gap-4 md:[grid-template-columns:repeat(auto-fill,minmax(260px,1fr))]">
                {printers.map((printer) => (
                    <div key={printer.code} className="flex min-w-0 flex-col gap-2">
                        <button
                            type="button"
                            onClick={() => openEdit(printer)}
                            className={`min-w-0 cursor-pointer rounded-lg text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${printer.is_active ? 'opacity-100' : 'opacity-50'}`}
                        >
                            <Card
                                interactive
                                surface="raised"
                                padding="sm"
                                className="flex h-full min-w-0 flex-col gap-2 overflow-hidden"
                            >
                                <span className="flex items-center gap-2">
                                    <PrinterIcon
                                        size={16}
                                        aria-hidden="true"
                                        className="shrink-0"
                                    />
                                    <span className="truncate text-base font-semibold text-ink">
                                        {printer.label_uk}
                                    </span>
                                </span>
                                <span className="text-sm text-ink-muted">
                                    Рулон{' '}
                                    <b className="text-accent-text">
                                        {printer.width_mm}×{printer.height_mm} мм
                                    </b>
                                    , зазор {printer.gap_mm} мм
                                </span>
                                <span className="truncate text-xs text-ink-subtle">
                                    {/* An agent printer has no server-side device:
                                    the station PC picks the node by its own udev
                                    rule, and the serial on this card would name
                                    a machine this server has never seen. */}
                                    {printer.transport === 'agent'
                                        ? 'Пристрій обирає ПК столу'
                                        : printer.transport === 'tcp'
                                          ? `Адреса ${printer.address ?? '-'}, порт 9100`
                                          : `Серійний ${printer.usb_serial} · ${printer.device_fallback}`}
                                </span>
                                {printer.probe && (
                                    <span
                                        className={`text-xs font-semibold ${probeColour(printer.probe.state)}`}
                                    >
                                        {probeText(printer.probe)}
                                    </span>
                                )}
                                <span className="flex flex-wrap gap-1 pt-1">
                                    <Badge
                                        tone={printer.is_active ? 'success' : 'danger'}
                                        size="sm"
                                    >
                                        {printer.is_active ? 'Увімкнений' : 'Вимкнений'}
                                    </Badge>
                                    <Badge
                                        tone={printer.transport === 'usb' ? 'neutral' : 'info'}
                                        size="sm"
                                    >
                                        {TRANSPORT_LABELS[printer.transport]}
                                    </Badge>
                                    {printer.label_kinds.map((kind) => (
                                        <Badge key={kind} tone="neutral" size="sm">
                                            {kind}
                                        </Badge>
                                    ))}
                                </span>
                            </Card>
                        </button>
                        <NameFitLine
                            names={nameFit.data?.names[printer.code] ?? []}
                            cure={nameFit.data?.cure[printer.code]}
                            onDraw={() => drawNamesMutation.mutate(printer)}
                            pending={
                                drawNamesMutation.isPending &&
                                drawNamesMutation.variables?.code === printer.code
                            }
                            error={
                                drawNamesMutation.isError &&
                                drawNamesMutation.variables?.code === printer.code
                                    ? drawNamesMutation.error.message ||
                                      'Не вдалося перевести принтер на малюнок'
                                    : null
                            }
                        />
                    </div>
                ))}

                {/* Plugged in and on no card. The owner, 29.08.2026, after the
                    office connected a new GODEX and waited for it to appear on
                    this screen: «подключены, но не привязаны»,
                    and «на них мы не можем ничего автоматически печатать».

                    A `div` and not a `button`: the card itself does nothing,
                    because there is no row to open — the one action it offers
                    is the one inside it. Dashed and dimmed so it reads as an
                    absence beside the real machines rather than a fourth one.

                    Named «Принтер без картки» and not by model: the scan reads
                    a serial out of /sys and nothing else, so any make on this
                    card would be the office's assumption, printed by us. */}
                {unbound.map((ghost) => (
                    <Card
                        key={ghost.serial}
                        surface="raised"
                        padding="sm"
                        className="flex h-full min-w-0 flex-col gap-2 overflow-hidden border-dashed"
                    >
                        <span className="flex items-center gap-2">
                            <PrinterIcon
                                size={16}
                                aria-hidden="true"
                                className="shrink-0 text-ink-subtle"
                            />
                            <span className="truncate text-base font-semibold text-ink-muted">
                                Принтер без картки
                            </span>
                        </span>
                        <span className="truncate text-xs text-ink-subtle">
                            Серійний {ghost.serial} · {ghost.dev_path}
                        </span>
                        <span className="text-sm text-ink-muted">
                            Сервер його бачить, але друкувати на нього нічого не піде, доки немає
                            картки з рулоном.
                        </span>
                        <span className="flex flex-wrap gap-1 pt-1">
                            <Badge tone="neutral" size="sm">
                                Підключений, без картки
                            </Badge>
                        </span>
                        <Button
                            variant="outline"
                            size="sm"
                            className="mt-auto self-start"
                            onClick={() => openNew(ghost.serial)}
                        >
                            Створити картку
                        </Button>
                    </Card>
                ))}
            </div>

            {/* The owner's «выбирать принтер, на который это печатать»: one
                dropdown per kind of sticker, and no deploy in sight. */}
            {labelKinds.length > 0 && (
                <Card padding="lg" className="mt-6">
                    <h3 className="mb-1 text-lg font-semibold tracking-tight text-ink">
                        Що на якому принтері друкується
                    </h3>
                    <p className="mb-4 text-sm text-ink-muted">
                        Кожен принтер має свій рулон. Наклейка, надрукована не на тому рулоні, -
                        зіпсований рулон, а не врятований друк.
                    </p>
                    <div className="flex flex-col gap-4">
                        {labelKinds.map((kind) => {
                            const home = printers.find((p) => p.code === kind.printer_code);
                            const blocked = drawnBlockedReason(kind, home);
                            return (
                                <div
                                    key={kind.code}
                                    data-kind={kind.code}
                                    className="flex flex-col gap-2 border-t border-line pt-4 first:border-t-0 first:pt-0"
                                >
                                    <Select
                                        label={kind.label_uk}
                                        value={kind.printer_code}
                                        disabled={assignMutation.isPending}
                                        onChange={(e) =>
                                            assignMutation.mutate({
                                                kind: kind.code,
                                                printerCode: e.target.value,
                                            })
                                        }
                                        options={printers.map((p) => ({
                                            value: p.code,
                                            label: `${p.label_uk} (${p.width_mm}×${p.height_mm} мм)`,
                                        }))}
                                    />
                                    {/* «НЛ-1b»: each kind goes over to the drawing
                                        engine by itself, and says why it cannot. */}
                                    <div className="flex flex-wrap items-center justify-between gap-3">
                                        <Switch
                                            className="min-w-0 flex-1"
                                            label="Малюнком"
                                            description={
                                                blocked ??
                                                (kind.drawn
                                                    ? 'Друкується малюнком: рівні поля, назва цілком'
                                                    : 'Друкується шрифтом принтера')
                                            }
                                            checked={kind.drawn}
                                            // Off is never refused: it is the way back.
                                            disabled={
                                                drawnMutation.isPending ||
                                                (!kind.drawn && blocked !== null)
                                            }
                                            onChange={(on) =>
                                                drawnMutation.mutate({ kind, drawn: on })
                                            }
                                        />
                                        <Button
                                            variant="outline"
                                            size="sm"
                                            isLoading={
                                                testKindMutation.isPending &&
                                                testKindMutation.variables.kind.code === kind.code
                                            }
                                            disabled={testKindMutation.isPending}
                                            onClick={() => testKindMutation.mutate({ kind })}
                                        >
                                            Надрукувати пробну малюнком
                                        </Button>
                                    </div>
                                </div>
                            );
                        })}
                    </div>
                </Card>
            )}

            {/* «П-9»: what stands where on the three labels the owner named, right
                under which machine prints them -- the two questions somebody
                answers in that order. */}
            <LabelLayoutsCard />

            <LabelRunDefaultCard />

            {/* Below the server's own machines, because that is the order
                somebody works in: the three printers in the server room are
                the plant's, and a table's printer is an addition to them that
                answers a different question — whether that table's PC is
                talking to us at all. The tablet password was the last card
                here until «И-1» (18.10.2026); it lives in «Система» now. */}
            <StationPrintersCard />

            <NetworkPrinterDialog
                isOpen={networkOpen}
                onClose={() => setNetworkOpen(false)}
                onAdded={(label) => {
                    setNetworkOpen(false);
                    void refresh();
                    toast.success(
                        `Принтер «${label}» додано. Стан на картці з'явиться за 20 секунд; «Тестовий друк» перевірить адресу на папері.`,
                        8000,
                    );
                }}
            />

            <Modal
                isOpen={modalOpen}
                onClose={() => setModalOpen(false)}
                title={editing ? `Принтер «${editing.label_uk}»` : 'Новий принтер'}
                size="md"
            >
                <div className="flex flex-col gap-4">
                    {!editingCode && (
                        <Input
                            label="Код"
                            value={draft.code}
                            onChange={(e) =>
                                setDraft({ ...draft, code: e.target.value.toLowerCase() })
                            }
                            placeholder="spec"
                            hint="Латиниця, малими літерами. Змінити потім не можна."
                        />
                    )}

                    <Input
                        label="Назва"
                        value={draft.label_uk}
                        onChange={(e) => setDraft({ ...draft, label_uk: e.target.value })}
                        placeholder="Великі наклейки"
                    />

                    {editing?.transport === 'agent' ? (
                        <p className="m-0 text-sm text-ink-muted">
                            Пристрій і серійний номер обирає ПК столу - тут їх не змінюють. Змінюйте
                            розмір рулону, насиченість і швидкість.
                        </p>
                    ) : editing?.transport === 'tcp' ? (
                        <Input
                            label="Адреса в мережі"
                            value={address}
                            inputMode="decimal"
                            autoComplete="off"
                            onChange={(e) => setAddress(e.target.value)}
                            placeholder="192.168.0.60"
                            hint="Нова адреса - лише якщо принтер отримав її на роутері. Друк піде на неї одразу після «Зберегти»."
                        />
                    ) : (
                        <Input
                            label="Серійний номер USB"
                            value={draft.usb_serial}
                            onChange={(e) => setDraft({ ...draft, usb_serial: e.target.value })}
                            placeholder="254607F6"
                            hint={
                                editingCode
                                    ? 'З самотесту принтера або scripts/list_printers.py на сервері'
                                    : 'Підключіть принтер до сервера і натисніть «Знайти новий принтер»'
                            }
                        />
                    )}

                    {!editingCode && (
                        <div className="flex flex-col gap-2">
                            <Button
                                variant="outline"
                                size="sm"
                                className="self-start"
                                disabled={discoverMutation.isPending}
                                onClick={() => discoverMutation.mutate()}
                            >
                                {discoverMutation.isPending
                                    ? 'Опитую USB на сервері…'
                                    : 'Знайти новий принтер'}
                            </Button>
                            {discovered?.length === 0 && (
                                <p className="m-0 text-sm text-ink-muted">
                                    Нічого нового не підключено: всі принтери на USB вже мають
                                    картки. Перевірте кабель і живлення.
                                </p>
                            )}
                            {discovered && discovered.length > 1 && (
                                <div className="flex flex-col gap-2">
                                    <p className="m-0 text-sm text-ink-muted">
                                        Знайдено кілька нових - оберіть серійник цього принтера:
                                    </p>
                                    <div className="flex flex-wrap gap-2">
                                        {discovered.map((p) => (
                                            <Button
                                                key={p.serial}
                                                variant="outline"
                                                size="sm"
                                                onClick={() => {
                                                    setDraft({ ...draft, usb_serial: p.serial });
                                                    setDiscovered(null);
                                                }}
                                            >
                                                {p.serial}
                                            </Button>
                                        ))}
                                    </div>
                                </div>
                            )}
                        </div>
                    )}

                    {editing?.transport !== 'agent' && editing?.transport !== 'tcp' && (
                        <Input
                            label="Пристрій, якщо серійник не знайдено"
                            value={draft.device_fallback}
                            onChange={(e) =>
                                setDraft({ ...draft, device_fallback: e.target.value })
                            }
                            placeholder="MOCK"
                            hint="MOCK - друк лише емулюється"
                        />
                    )}

                    <div className="flex gap-3">
                        <Input
                            label="Ширина, мм"
                            type="tel"
                            inputMode="numeric"
                            value={String(draft.width_mm)}
                            onChange={(e) =>
                                setDraft({
                                    ...draft,
                                    width_mm: clampNumber(e.target.value, 10, 200),
                                })
                            }
                        />
                        <Input
                            label="Висота, мм"
                            type="tel"
                            inputMode="numeric"
                            value={String(draft.height_mm)}
                            onChange={(e) =>
                                setDraft({
                                    ...draft,
                                    height_mm: clampNumber(e.target.value, 10, 200),
                                })
                            }
                        />
                        <Input
                            label="Зазор, мм"
                            type="tel"
                            inputMode="numeric"
                            value={String(draft.gap_mm)}
                            onChange={(e) =>
                                setDraft({ ...draft, gap_mm: clampNumber(e.target.value, 0, 20) })
                            }
                        />
                    </div>

                    <div className="flex gap-3">
                        <Input
                            label="Насиченість"
                            type="tel"
                            inputMode="numeric"
                            value={String(draft.darkness)}
                            onChange={(e) =>
                                setDraft({ ...draft, darkness: clampNumber(e.target.value, 0, 20) })
                            }
                            hint="0-20"
                        />
                        <Input
                            label="Швидкість"
                            type="tel"
                            inputMode="numeric"
                            value={String(draft.speed)}
                            onChange={(e) =>
                                setDraft({ ...draft, speed: clampNumber(e.target.value, 1, 10) })
                            }
                            hint="1-10"
                        />
                    </div>

                    <Switch
                        label="Увімкнений"
                        description="Вимкнений принтер не приймає завдань"
                        checked={draft.is_active}
                        onChange={(on) => setDraft({ ...draft, is_active: on })}
                    />

                    <Switch
                        label="Інвертувати малюнок"
                        description="Якщо тестова наклейка вийшла суцільно чорною - увімкніть"
                        checked={draft.graphic_invert}
                        onChange={(on) => setDraft({ ...draft, graphic_invert: on })}
                    />

                    <Select
                        label="Вид наклейок"
                        value={draft.print_mode}
                        options={PRINT_MODE_OPTIONS}
                        onChange={(e) =>
                            setDraft({ ...draft, print_mode: e.target.value as PrintMode })
                        }
                        hint="Малюнком друкуються лише ті наклейки, для яких це ввімкнено нижче"
                    />

                    {/* Offered before the switch is saved: a printer that has
                        never drawn a picture proves it on one sticker first. */}
                    {draft.print_mode === 'picture' && editing?.print_mode !== 'picture' && (
                        <div className="flex flex-col gap-2 rounded-lg border border-line p-3">
                            <p className="m-0 max-w-prose text-sm text-ink">
                                Спершу надрукуйте одну наклейку малюнком і подивіться: поля з усіх
                                боків однакові, літери чіткі, нічого не обрізано. Вийшла суцільно
                                чорна - увімкніть «Інвертувати малюнок». Тоді натисніть «Зберегти».
                            </p>
                            {editing ? (
                                <Button
                                    variant="outline"
                                    size="sm"
                                    className="self-start"
                                    isLoading={testMutation.isPending}
                                    onClick={() =>
                                        testMutation.mutate({ code: editing.code, mode: 'picture' })
                                    }
                                >
                                    Тестовий друк малюнком
                                </Button>
                            ) : (
                                <p className="m-0 text-xs text-ink-subtle">
                                    Тестовий друк з’явиться, щойно картку буде збережено.
                                </p>
                            )}
                        </div>
                    )}

                    {/* The state as the server sees it, not as the form does:
                        an unsaved edit changes nothing until «Зберегти». */}
                    {editing?.probe && (
                        <p
                            className={`m-0 text-sm font-semibold ${probeColour(editing.probe.state)}`}
                        >
                            {probeText(editing.probe)}
                        </p>
                    )}

                    <div className="flex flex-wrap gap-2">
                        <Button
                            onClick={() => saveMutation.mutate()}
                            isLoading={saveMutation.isPending}
                        >
                            Зберегти
                        </Button>
                        {editing && (
                            <TestPrintControl
                                variant="outline"
                                roll={editing}
                                testing={testMutation.isPending}
                                onTest={(mode) => testMutation.mutate({ code: editing.code, mode })}
                            />
                        )}
                        {editing && !editing.is_builtin && (
                            <Button
                                variant="danger"
                                onClick={() => void removeEditing()}
                                isLoading={deleteMutation.isPending}
                            >
                                Видалити
                            </Button>
                        )}
                        {editing?.is_builtin && (
                            <span className="self-center text-xs text-ink-subtle">
                                Вбудований принтер - його можна вимкнути, але не видалити.
                            </span>
                        )}
                    </div>
                </div>
            </Modal>
        </div>
    );
}

import { z } from 'zod';

import { api } from '@/api/client';
import {
    PhoneAnswerResultSchema,
    PlantPhonesSchema,
    type PhoneAnswer,
    type PhoneAnswerResult,
    type PlantPhones,
} from '@/api/phones.schema';
import { TableRefusalsSchema } from '@/api/refusals.schema';
import { EnrollmentCodeSchema, PrinterProbeSchema, type EnrollmentCode } from '@/api/staff.api';
import { validate } from '@/api/validate';

/**
 * «Пристрої» and «Принтери столів» («С-3», 27.09.2026): every station PC and
 * what hangs on it, as `services/device_admin.py` answers it.
 *
 * The PC is the row since «С-2»: a card is one printer on a PC, and a PC is
 * added before any printer is plugged into it. The device rows are what the
 * PC's own agent 1.1 reported — the server never guesses at a device it was not
 * told about, so an agent 1.0 PC lists none, and says so (`reports_devices`).
 */

const TableRefSchema = z.object({ code: z.string(), label_uk: z.string() });
export type TableRef = z.infer<typeof TableRefSchema>;

/**
 * The five kinds, as the server keeps them. `hid` is «клавіатура або сканер»:
 * the kernel cannot tell a wedge scanner from an office keyboard, so a person
 * says «Це сканер» once and the model is remembered.
 */
export const DeviceKindSchema = z.enum(['printer', 'scanner', 'hid', 'display', 'other']);
export type DeviceKind = z.infer<typeof DeviceKindSchema>;

export const StationDeviceSchema = z.object({
    id: z.number().int(),
    kind: DeviceKindSchema,
    /** The name given on the site; empty until somebody gives one. */
    label_uk: z.string(),
    /** What to call it now: the given name, else the kernel's words. */
    name: z.string(),
    /** A USB port (`1-1.3`), or a display's connector (`HDMI-A-1`). */
    bus_path: z.string().nullable(),
    vendor_id: z.string().nullable(),
    product_id: z.string().nullable(),
    manufacturer: z.string().nullable(),
    /** A display's mode (`1920x1080`) for a monitor. */
    product: z.string().nullable(),
    serial: z.string().nullable(),
    present: z.boolean(),
    first_seen_at: z.string(),
    last_seen_at: z.string(),
    absent_since: z.string().nullable(),
    /** The card this printer is attached to, and the tables that print on it. */
    printer: z
        .object({ code: z.string(), label_uk: z.string(), workplaces: z.array(TableRefSchema) })
        .nullable(),
});
export type StationDevice = z.infer<typeof StationDeviceSchema>;

/** One printer card on its PC, with the probe word the print path reads too. */
export const StationCardSchema = z.object({
    code: z.string(),
    label_uk: z.string(),
    is_active: z.boolean(),
    state: PrinterProbeSchema.shape.state,
    /** What the PC's one-printer report names; empty on a 1.1 PC that prints by serial. */
    device: z.string(),
    serial: z.string().nullable(),
    workplaces: z.array(TableRefSchema),
});
export type StationCard = z.infer<typeof StationCardSchema>;

export const PcStateSchema = z.enum(['pending', 'online', 'offline', 'revoked']);
export type PcState = z.infer<typeof PcStateSchema>;

const StationPcBaseSchema = z.object({
    agent_id: z.number().int(),
    /** The name given on the site; empty = show the hostname. */
    label_uk: z.string(),
    /** The PC's own hostname, read on every poll of agent 1.1. */
    hostname: z.string(),
    name: z.string(),
    address: z.string().nullable(),
    agent_version: z.string().nullable(),
    reports_devices: z.boolean(),
    state: PcStateSchema,
    last_seen_at: z.string().nullable(),
    registered_at: z.string(),
    registered_by_name: z.string(),
    enrolled_at: z.string().nullable(),
    revoked_at: z.string().nullable(),
    revoked_by_name: z.string().nullable(),
    /**
     * «ПГ-2»: a revoked PC's last refused poll within 25 minutes — it is on and
     * asking. Null on a silent or a live PC; absent from a server before it.
     */
    knock: z.object({ at: z.string(), ip: z.string() }).nullish(),
    uptime_seconds: z.number().int().nullable(),
    /** The kiosk units the PC runs, with the table each one shows. */
    kiosk_units: z.array(
        z.object({
            code: z.string(),
            label_uk: z.string().nullable(),
            /** The table's refused scans today («СК-2»); null from a server before it. */
            refusals: TableRefusalsSchema.nullish(),
        }),
    ),
    /** Wall screens open right now for those units — the server's memory, not the PC's. */
    screens_open: z.number().int(),
    printers: z.array(StationCardSchema),
});

/** The two acts the site may ask of a PC («С-4») — the only two the PC allows. */
export const PcCommandKindSchema = z.enum(['restart_kiosk', 'reboot']);
export type PcCommandKind = z.infer<typeof PcCommandKindSchema>;

/**
 * The PC's latest command, as the server's memory holds it: `sent` until the
 * PC's next poll takes it, `fetched` until it answers, then `done` or `failed`;
 * `expired` when no poll took it, `lost` when the answer never came. Gone after
 * a server restart, like the print queue beside it.
 */
export const PcCommandSchema = z.object({
    kind: PcCommandKindSchema,
    status: z.enum(['sent', 'fetched', 'done', 'failed', 'expired', 'lost']),
    sent_at: z.string(),
    sent_by: z.string(),
    answered_at: z.string().nullable(),
    error: z.string(),
});
export type PcCommand = z.infer<typeof PcCommandSchema>;

/**
 * The station page as its own beat described it («О-4b» door 2,
 * `services/station_pages.py`): which table it shows, from where, how long
 * ago. `move_to` is a move sent and not yet reported done by the page.
 */
export const StationPageSchema = z.object({
    device_id: z.string(),
    /** Null while the page beats from the bare `/station` and knows no table («О-4c»). */
    code: z.string().nullable(),
    /** Null when the code names no table any more. */
    label_uk: z.string().nullable(),
    /** «О-4c»: the server's sentence for a page with no table, said instead of the table line. */
    state_uk: z.string().nullish(),
    address: z.string().nullable(),
    seen_at: z.string(),
    seconds_ago: z.number().int(),
    move_to: z.string().nullable(),
    move_to_label: z.string().nullable(),
    /** «СК-26b»: somebody holds the page's table now (an open binding). */
    seated: z.boolean().optional(),
    /** When that person sat down; null while the table is free. */
    seated_since: z.string().nullish(),
    /** The latest scan at the table today, accepted or refused; null for none. */
    last_scan_at: z.string().nullish(),
    /**
     * Whole minutes since the later of that scan and the seat, on the
     * server's clock; null while the table is free.
     */
    quiet_minutes: z.number().int().nullish(),
    /** «СК-20»: scans the page still holds for the server, by its last beat. */
    outbox: z.number().int().optional(),
    /** «СК-20»: the page's clock minus the server's, in seconds. */
    clock_drift_seconds: z.number().int().optional(),
    /** «СК-56», P-236a D3: the browser keeps the page's storage; null when it has not said. */
    storage_persisted: z.boolean().nullish(),
    /**
     * «СК-28»: the table the page's kiosk cookie is bound to — the server's
     * own seat, by the lock card or a move. Null for none (a cookie minted
     * before the bond, or unlocked elsewhere).
     */
    bound_to: z.string().nullish(),
    bound_label: z.string().nullish(),
    /**
     * «СК-29»: the kiosk identity the page's last beat came under — the
     * cookie's `tid`, `legacy-<hash>` for an old cookie, null for none. A move
     * or «Закріпити» names it, and goes only to a beat under it.
     */
    kiosk_id: z.string().nullish(),
});
export type StationPage = z.infer<typeof StationPageSchema>;

/**
 * «Т-6a»: today's touches on the device's table and the phone opens of it.
 * `available: false` when Redis could not say — the row then says so
 * instead of a zero. Null on a device with no table.
 */
export const TouchesTodaySchema = z.object({
    available: z.boolean(),
    touches: z.number().int(),
    phone_opens: z.number().int(),
});
export type TouchesToday = z.infer<typeof TouchesTodaySchema>;

/**
 * «ПГ-3a»: whether the PC can be switched on from the panel — its card said
 * `armed` or `off` at power-down, `unknown` when it did not say, `old_agent`
 * below agent 1.2 (no card is ever reported).
 */
export const WakeReadySchema = z.enum(['armed', 'off', 'unknown', 'old_agent']);
export type WakeReady = z.infer<typeof WakeReadySchema>;

/**
 * The PC's last «Увімкнути ПК», read from the server's five-minute record:
 * unsettled while the PC has two and a half minutes to poll, then settled with
 * `ok` (it polled) or not. `line` is the sentence the row shows.
 */
export const PcWakeSchema = z.object({
    at: z.string(),
    via: z.array(z.string()),
    settled: z.boolean(),
    ok: z.boolean(),
    line: z.string(),
});
export type PcWake = z.infer<typeof PcWakeSchema>;

/**
 * «ПГ-6b», P-175 D12: the state behind the line under the agent's version.
 * The card turns each into its sentence; `can_update` is where «Оновити зараз»
 * is drawn at all (a PC that waits, online).
 */
export const AgentUpdateStateSchema = z.enum([
    'newest',
    'waits',
    'canary',
    'in_flight',
    'done',
    'failed',
    'deferred',
    'halted',
    'held',
    'old_agent',
    'installer',
    'unsigned',
]);
export type AgentUpdateState = z.infer<typeof AgentUpdateStateSchema>;

export const AgentUpdateSchema = z.object({
    state: AgentUpdateStateSchema,
    version: z.string(),
    target: z.string().nullable(),
    at: z.string().nullable(),
    reason: z.string().nullable(),
    canary: z.string().nullable(),
    halted_by: z.string().nullish(),
    held: z.boolean(),
    can_update: z.boolean(),
});
export type AgentUpdate = z.infer<typeof AgentUpdateSchema>;

/** The page's half: the build's release, the switch, the PC that goes first. */
export const AgentReleaseSchema = z.object({
    version: z.string().nullable(),
    signed: z.boolean(),
    auto: z.boolean(),
    canary_id: z.number().nullable(),
    canary_name: z.string().nullish(),
});
export type AgentRelease = z.infer<typeof AgentReleaseSchema>;

export const StationPcSchema = StationPcBaseSchema.extend({
    devices: z.array(StationDeviceSchema),
    /** «ПГ-6b»: null for a PC with no agent yet; absent from a server before it. */
    agent_update: AgentUpdateSchema.nullish(),
    command: PcCommandSchema.nullable(),
    /** «ПГ-3a», all three optional: a server before it sends none of them. */
    wake_ready: WakeReadySchema.nullish(),
    wake: PcWakeSchema.nullish(),
    /** Why «Увімкнути ПК» cannot work now, in the server's own sentence; null — it can. */
    wake_blocked: z.string().nullish(),
    /** The page standing at this PC's address; null when none beat in three minutes. */
    page: StationPageSchema.nullish(),
    /** Its table's touches today: the page's table, else its first kiosk screen's. */
    touches_today: TouchesTodaySchema.nullish(),
});
export type StationPc = z.infer<typeof StationPcSchema>;

/** A card that points at no PC: it prints nowhere until a Godex is attached to it. */
const LooseCardSchema = z.object({
    code: z.string(),
    label_uk: z.string(),
    workplaces: z.array(TableRefSchema),
});
export type LooseCard = z.infer<typeof LooseCardSchema>;

const ServerPrinterSchema = z.object({
    code: z.string(),
    label_uk: z.string(),
    is_active: z.boolean(),
    usb_serial: z.string(),
    state: PrinterProbeSchema.shape.state,
    device: z.string(),
});
export type ServerPrinter = z.infer<typeof ServerPrinterSchema>;

export const TabletCommandKindSchema = z.enum([
    'reload_page',
    'reboot_tablet',
    'move_table',
    'open_tablet',
    'retire_kiosk',
]);
export type TabletCommandKind = z.infer<typeof TabletCommandKindSchema>;
/** The acts a press sends by name; the move names a table too («СК-38»). */
export type TabletAct = Exclude<TabletCommandKind, 'move_table'>;
/** «Т-14», P-154 D2.2: the two acts only our shell fetches, by its own request. */
export type ShellAct = Extract<TabletAct, 'open_tablet' | 'retire_kiosk'>;
export const SHELL_ACTS: readonly TabletAct[] = ['open_tablet', 'retire_kiosk'];

/** The tablet's latest command («Т-2b»): the PC's states, taken by the page's beat. */
export const TabletCommandStatusSchema = PcCommandSchema.extend({
    kind: TabletCommandKindSchema,
    /** P-154 D2.3: the shell answers «Зняти кіоск» `declined` when the person said no. */
    status: z.enum(['sent', 'fetched', 'done', 'failed', 'declined', 'expired', 'lost']),
    /** «СК-38»: the table a move goes to; null for the two acts. */
    to_label: z.string().nullish(),
    /** P-154 D2.3: until when the tablet's own card waits for the hand; «Зняти кіоск» only. */
    deadline: z.string().nullish(),
});
export type TabletCommandStatus = z.infer<typeof TabletCommandStatusSchema>;

/**
 * The pilot's measure of one tablet today («СК-3»), read by the server off the
 * tablet's own beats (`services/pilot_meter.py`). `available: false` when Redis
 * could not say — the panel then says so instead of showing zeros.
 */
export const TabletPilotSchema = z.discriminatedUnion('available', [
    z.object({ available: z.literal(false) }),
    z.object({
        available: z.literal(true),
        /** Null when no beat came today. */
        beats: z
            .object({
                received: z.number().int(),
                missed: z.number().int(),
                first_at: z.string(),
                last_at: z.string(),
                first_battery: z.number().int().nullable(),
                first_battery_at: z.string().nullable(),
                last_battery: z.number().int().nullable(),
                last_battery_at: z.string().nullable(),
                min_battery: z.number().int().nullable(),
            })
            .nullable(),
        bursts: z.object({
            count: z.number().int(),
            good: z.number().int(),
            recent: z.number().int(),
            recent_good: z.number().int(),
            slowest_gap_ms: z.number().int().nullable(),
            not_whole: z.number().int(),
        }),
    }),
]);
export type TabletPilot = z.infer<typeof TabletPilotSchema>;

/**
 * A table tablet as its own beat reported it («Т-2b»). `battery` and `plugged`
 * are null where the page could not read them (a plain browser without the
 * battery read); `not_charging` is the server's «said by two beats».
 */
export const StationTabletSchema = z.object({
    id: z.number().int(),
    device_id: z.string(),
    name: z.string(),
    label_uk: z.string(),
    model: z.string(),
    app: z.string(),
    battery: z.number().int().nullable(),
    plugged: z.boolean().nullable(),
    not_charging: z.boolean(),
    unplugged_since: z.string().nullable(),
    address: z.string().nullable(),
    workplace: TableRefSchema.nullable(),
    state: z.enum(['online', 'offline']),
    first_seen_at: z.string(),
    last_seen_at: z.string(),
    command: TabletCommandStatusSchema.nullable(),
    pilot: TabletPilotSchema.nullable().default(null),
    /** Its table's refused scans today («СК-2»); null without a table. */
    refusals: TableRefusalsSchema.nullish(),
    /** «XB-D30 № 3» — the scanner on this tablet, typed on «Пристрої» («СК-4»). */
    scanner_label: z.string().nullish(),
    /** Today's lowest charge and missed beats, kept in the row («СК-4»); null on another day. */
    battery_min_today: z.number().int().nullish(),
    beats_missed_today: z.number().int().nullish(),
    /** «Т-6a»: its table's touches and phone opens today. */
    touches_today: TouchesTodaySchema.nullish(),
    /**
     * «СК-29»: the kiosk identity of its last beat, null for none; left out until
     * a beat since the server's start has named it. A move names what the row showed.
     */
    kiosk_id: z.string().nullish(),
    /** «Т-13a»: what the last beat said of the screen; null when its carrier cannot tell. */
    screen_on: z.boolean().nullish(),
    /** «Т-13a»: which program shows the page, from its `app`. */
    carrier: z.enum(['shell', 'fully', 'browser']).nullish(),
    /** P-143a: the last beat that came while the screen was dark; null until one did. */
    dark_beat_at: z.string().nullish(),
    /** P-154 D1.3: what our shell found of a screen lock; null when nothing. */
    screen_lock: z
        .object({ state: z.enum(['cleared', 'stuck']), cleared_at: z.string().nullable() })
        .nullish(),
    /** «СК-56»: the scans the page still holds for the server, by its last beat. */
    outbox: z.number().int().nullish(),
    /** «СК-56», P-236a D3: the browser keeps the page's storage; null when it has not said. */
    storage_persisted: z.boolean().nullish(),
});
export type StationTablet = z.infer<typeof StationTabletSchema>;

/** «Екрани планшетів» («Т-13a», `tablet_screen.read`): the plan, the state in words, the reach. */
export const TabletScreensSchema = z.object({
    by_schedule: z.boolean(),
    on_at: z.string(),
    off_at: z.string(),
    /** Bit 0 is Monday. */
    weekdays: z.number().int(),
    override: z.enum(['on', 'off']).nullable(),
    override_until: z.string().nullable(),
    want: z.enum(['on', 'off']),
    until: z.string().nullable(),
    line: z.string(),
    /** The question before «Вимкнути всі екрани» is asked only then. */
    working_now: z.boolean(),
    updated_by_name: z.string().nullable(),
    updated_at: z.string().nullable(),
    reach: z.object({
        seated: z.number().int(),
        online: z.number().int(),
        can_light: z.number().int(),
        can_darken: z.number().int(),
    }),
    /** A press's line: what it did, never more («Увімкнено 3 з 5. …»). */
    result: z.string().optional(),
});
export type TabletScreens = z.infer<typeof TabletScreensSchema>;
export type TabletScreensPlan = Pick<
    TabletScreens,
    'by_schedule' | 'on_at' | 'off_at' | 'weekdays'
>;

/** «Сервісний PIN планшетів» (P-154 D5): when and by whom — never the record. */
export const TabletPinSchema = z.object({
    set: z.boolean(),
    set_at: z.string().nullable(),
    set_by_name: z.string().nullable(),
});
export type TabletPin = z.infer<typeof TabletPinSchema>;

/**
 * «Дотики за 14 днів» («Т-6a»): per table a device stands at, newest day
 * first — what the pilot reads at two weeks.
 */
export const TableTouchesSchema = z.object({
    code: z.string(),
    label: z.string(),
    days: z.array(
        z.object({
            day: z.string(),
            touches: z.number().int(),
            phone_opens: z.number().int(),
        }),
    ),
});
export type TableTouches = z.infer<typeof TableTouchesSchema>;

export const DevicesPageSchema = z.object({
    server: z.object({
        printers: z.array(ServerPrinterSchema),
        /** A Godex on the server's own USB that no card describes. */
        attached_unbound: z.array(z.object({ serial: z.string(), dev_path: z.string() })),
    }),
    pcs: z.array(StationPcSchema),
    /** «ПГ-3a»: the server's wake service, pinged; null from a server before it. */
    waker: z.object({ ok: z.boolean(), nets: z.array(z.string()) }).nullish(),
    /** «ПГ-6b»: the strip above the PCs; absent from a server before it. */
    agent_release: AgentReleaseSchema.nullish(),
    cards_without_pc: z.array(LooseCardSchema),
    tablets: z.array(StationTabletSchema).default([]),
    /**
     * «О-4b»: whether Redis could say where the pages are, and the pages no PC
     * row matched by address («Сторінки без ПК у списку»). Null from a server
     * before it — nothing is then said about pages at all.
     */
    pages: z.object({ available: z.boolean(), without_pc: z.array(StationPageSchema) }).nullish(),
    /** The active tables a PC may be moved to. */
    tables: z.array(TableRefSchema).optional(),
});
export type DevicesPage = z.infer<typeof DevicesPageSchema>;

/** A move sent and not yet done: «Пристрої» then polls every ten seconds. */
export function hasPendingMove(page: DevicesPage | undefined): boolean {
    if (!page) return false;
    return (
        page.pcs.some((pc) => Boolean(pc.page?.move_to)) ||
        // «ПГ-3a»: a wake waiting for the PC's first poll settles the same way.
        page.pcs.some((pc) => pc.wake?.settled === false) ||
        (page.pages?.without_pc ?? []).some((p) => Boolean(p.move_to))
    );
}

/**
 * The same PCs for «Принтери → Принтери столів», cut to the printers: the
 * cards, and `new_printers` — every Godex present on the PC that no card holds.
 */
export const StationPcPrintersSchema = StationPcBaseSchema.extend({
    new_printers: z.array(StationDeviceSchema),
});
export type StationPcPrinters = z.infer<typeof StationPcPrintersSchema>;

export const StationPrintersPageSchema = z.object({
    pcs: z.array(StationPcPrintersSchema),
    cards_without_pc: z.array(LooseCardSchema),
});
export type StationPrintersPage = z.infer<typeof StationPrintersPageSchema>;

const AttachResultSchema = z.object({
    printer_code: z.string(),
    printer_label: z.string(),
    /** True when the table's own MOCK card was taken over rather than a new one made. */
    adopted: z.boolean(),
});
export type AttachResult = z.infer<typeof AttachResultSchema>;

/** «Це сканер» and back — the three changes the server accepts. */
export type DeviceKindChange = 'scanner' | 'hid' | 'other';

interface Envelope {
    status: string;
    data?: unknown;
}

/**
 * «Не з заводу» («СК-33»). `place` is the server's word: «≈ 3,2 км», «відмовлено»,
 * «немає». `far_m` is set only on the first of them. No coordinates travel.
 */
export const NotFromPlantKindSchema = z.enum(['first', 'new_device', 'login', 'seat']);
export type NotFromPlantKind = z.infer<typeof NotFromPlantKindSchema>;

export const NotFromPlantPageSchema = z.object({
    days: z.number().int(),
    /** False while the server has no plant point: no distance can be said. */
    plant_known: z.boolean(),
    truncated: z.boolean(),
    logins: z.array(
        z.object({
            session_id: z.number().int(),
            worker_id: z.number().int(),
            worker_name: z.string(),
            archived: z.boolean(),
            at: z.string(),
            far_m: z.number().int().nullable(),
            place: z.string(),
            device: z.string(),
            kind: NotFromPlantKindSchema,
            table: z.string().nullable(),
        }),
    ),
});
export type NotFromPlantPage = z.infer<typeof NotFromPlantPageSchema>;

/** «ПГ-4»: the sticker «ПК столу · {pc}» as the chosen machine would print it. */
export const PcStickerPreviewSchema = z.object({
    text: z.string(),
    /** A base64 PNG at the roll's dot size, drawn from the items the print sends. */
    png: z.string(),
});
export type PcStickerPreview = z.infer<typeof PcStickerPreviewSchema>;

export const PcStickerSentSchema = z.object({ text: z.string(), printer_label: z.string() });
export type PcStickerSent = z.infer<typeof PcStickerSentSchema>;

export const devicesApi = {
    /** «Пристрої»: the server, then every PC and what hangs on it (MANAGE_DEVICES). */
    getDevices: async (): Promise<DevicesPage> => {
        const data = await api.get<Envelope>('/api/v1/admin/devices');
        return validate(DevicesPageSchema, data.data, 'admin/devices');
    },

    /** «Телефони людей» («СК-30», MANAGE_DEVICES): the waiting and the known. */
    getPhones: async (): Promise<PlantPhones> => {
        const data = await api.get<unknown>('/api/v1/admin/devices/phones');
        return validate(PlantPhonesSchema, data, 'admin/devices/phones');
    },

    /** «Це він/вона» then replace or add, or «Відхилити». */
    answerPhoneRequest: async (
        requestId: string,
        answer: PhoneAnswer,
    ): Promise<PhoneAnswerResult> => {
        const data = await api.post<unknown>(
            `/api/v1/admin/devices/phones/requests/${encodeURIComponent(requestId)}`,
            { answer },
        );
        return validate(PhoneAnswerResultSchema, data, 'admin/devices/phones/requests');
    },

    /** «Забути пристрій» from the panel: the phone and its sessions. */
    forgetPhone: (phoneId: number) =>
        api.delete<{ status: string }>(`/api/v1/admin/devices/phones/${phoneId}`),

    /** «Дотики за 14 днів» («Т-6a», MANAGE_DEVICES). */
    getTouches: async (days: number): Promise<TableTouches[]> => {
        const data = await api.get<Envelope>('/api/v1/admin/devices/touches', {
            params: { days },
        });
        return validate(z.array(TableTouchesSchema), data.data, 'admin/devices/touches');
    },

    /** «Не з заводу» («СК-33», MANAGE_DEVICES and the person's rank and stealth). */
    getLoginsNotFromPlant: async (): Promise<NotFromPlantPage> => {
        const data = await api.get<unknown>('/api/v1/admin/devices/not-from-plant');
        return validate(NotFromPlantPageSchema, data, 'admin/devices/not-from-plant');
    },

    /** «Принтери столів»: the PCs and their printers only (MANAGE_PRINTERS). */
    getStationPrinters: async (): Promise<StationPrintersPage> => {
        const data = await api.get<Envelope>('/api/v1/admin/printers/agents');
        return validate(StationPrintersPageSchema, data.data, 'admin/printers/agents');
    },

    /** «Додати ПК»: the row and its enrolment code, shown once. */
    addPc: async (label: string): Promise<EnrollmentCode> => {
        const data = await api.post<Envelope>('/api/v1/admin/devices/agents', {
            label_uk: label,
        });
        return validate(EnrollmentCodeSchema, data.data, 'admin/devices/agents/create');
    },

    /** The PC's name on the site. The hostname stays what the PC calls itself. */
    renamePc: (agentId: number, label: string) =>
        api.put<Envelope>(`/api/v1/admin/devices/agents/${agentId}`, { label_uk: label }),

    /** «Перезапустити екран» / «Перезавантажити ПК»: taken by the PC on its next poll. */
    sendCommand: (agentId: number, kind: PcCommandKind) =>
        api.post<Envelope>(`/api/v1/admin/devices/agents/${agentId}/command`, { kind }),

    /**
     * «Перенести» («О-4b»): the PC's page goes to that table on its next beat.
     * «СК-29»: `kioskId` is the identity the row showed (null: «без кука»);
     * the server refuses the press when the page's line shows another.
     */
    movePc: (agentId: number, toCode: string, kioskId: string | null) =>
        api.post<Envelope>(`/api/v1/admin/devices/agents/${agentId}/move`, {
            to_code: toCode,
            kiosk_id: kioskId,
        }),

    /** The same move for a page no PC row matched. */
    movePage: (deviceId: string, toCode: string, kioskId: string | null) =>
        api.post<Envelope>(`/api/v1/admin/devices/pages/${encodeURIComponent(deviceId)}/move`, {
            to_code: toCode,
            kiosk_id: kioskId,
        }),

    /**
     * «Закріпити за столом» («СК-28»): the page's cookie is bound to its table on its next beat.
     * «СК-29»: the body is what the row showed — the identity and the table the button named.
     */
    bindPage: (deviceId: string, seen: { kiosk_id: string | null; code: string }) =>
        api.post<Envelope>(
            `/api/v1/admin/devices/pages/${encodeURIComponent(deviceId)}/bind`,
            seen,
        ),

    /** «Забути ПК»: revoked or never enrolled, and carrying no printer card. */
    forgetPc: (agentId: number) => api.delete<Envelope>(`/api/v1/admin/devices/agents/${agentId}`),

    /** «Увімкнути ПК» («ПГ-3a»): the magic packet from the server and a neighbour PC. */
    wakePc: (agentId: number) => api.post<Envelope>(`/api/v1/admin/devices/pcs/${agentId}/wake`),

    /** «Оновити зараз» («ПГ-6b»): offered on the PC's next poll, or the guard's sentence. */
    updateAgent: (agentId: number) =>
        api.post<Envelope>(`/api/v1/admin/devices/agents/${agentId}/update`),

    /** «Не оновлювати цей ПК» on or off. */
    setUpdateHold: (agentId: number, held: boolean) =>
        api.put<Envelope>(`/api/v1/admin/devices/agents/${agentId}/update-hold`, { held }),

    /**
     * The switch and the PC that goes first. `canary_id: null` sent on purpose
     * means «the PC with the lowest number»; a key left out changes nothing.
     */
    setAgentUpdates: (change: { auto?: boolean; canary_id?: number | null }) =>
        api.put<Envelope>('/api/v1/admin/devices/agent-updates', change),

    /** «Надрукувати наклейку на ПК» («ПГ-4»): the preview on the chosen machine. */
    getPcSticker: async (agentId: number, printerCode: string): Promise<PcStickerPreview> => {
        const data = await api.get<Envelope>(`/api/v1/admin/devices/pcs/${agentId}/sticker`, {
            params: { printer_code: printerCode },
        });
        return validate(PcStickerPreviewSchema, data.data, 'admin/devices/pcs/sticker');
    },

    /** One sticker on the chosen machine; the answer waits until the machine took it. */
    printPcSticker: async (agentId: number, printerCode: string): Promise<PcStickerSent> => {
        const data = await api.post<Envelope>(`/api/v1/admin/devices/pcs/${agentId}/sticker`, {
            printer_code: printerCode,
        });
        return validate(PcStickerSentSchema, data.data, 'admin/devices/pcs/sticker/print');
    },

    renameDevice: (deviceId: number, label: string) =>
        api.put<Envelope>(`/api/v1/admin/devices/${deviceId}`, { label_uk: label }),

    setDeviceKind: (deviceId: number, kind: DeviceKindChange) =>
        api.put<Envelope>(`/api/v1/admin/devices/${deviceId}`, { kind }),

    /** «Забути»: an absent device no card depends on. */
    forgetDevice: (deviceId: number) => api.delete<Envelope>(`/api/v1/admin/devices/${deviceId}`),

    /** The tablet's name on the site; empty shows the model («Т-2b»). */
    renameTablet: (tabletId: number, label: string) =>
        api.put<Envelope>(`/api/v1/admin/devices/tablets/${tabletId}`, { label_uk: label }),

    /** The scanner register («СК-4»): a tablet cannot see its own wedge; empty clears it. */
    setTabletScanner: (tabletId: number, scannerLabel: string) =>
        api.put<Envelope>(`/api/v1/admin/devices/tablets/${tabletId}/scanner`, {
            scanner_label: scannerLabel,
        }),

    /**
     * «Перезапустити сторінку» / «Перезавантажити планшет»: taken by the page's next beat.
     * «Відкрити планшет на 10 хвилин» / «Зняти кіоск» («Т-14») name the kiosk identity the
     * row showed, as a move does; the server refuses them when the tablet shows another.
     */
    sendTabletCommand: (tabletId: number, kind: TabletAct, kioskId: string | null = null) =>
        api.post<Envelope>(
            `/api/v1/admin/devices/tablets/${tabletId}/command`,
            SHELL_ACTS.includes(kind) ? { kind, kiosk_id: kioskId } : { kind },
        ),

    /** «Екрани планшетів» («Т-13a», MANAGE_DEVICES). */
    getTabletScreens: async (): Promise<TabletScreens> => {
        const data = await api.get<Envelope>('/api/v1/admin/devices/tablets/screens');
        return validate(TabletScreensSchema, data.data, 'admin/devices/tablets/screens');
    },

    /** «Зберегти розклад»: one journal line; every seated tablet takes it in seconds. */
    saveTabletScreens: async (plan: TabletScreensPlan): Promise<TabletScreens> => {
        const data = await api.put<Envelope>('/api/v1/admin/devices/tablets/screens', plan);
        return validate(TabletScreensSchema, data.data, 'admin/devices/tablets/screens (save)');
    },

    /** «Увімкнути всі екрани» / «Вимкнути всі екрани», with the result line. */
    pressTabletScreens: async (action: 'on' | 'off'): Promise<TabletScreens> => {
        const data = await api.post<Envelope>('/api/v1/admin/devices/tablets/screens/override', {
            action,
        });
        return validate(TabletScreensSchema, data.data, 'admin/devices/tablets/screens/override');
    },

    /** «Сервісний PIN планшетів» (P-154 D5, MANAGE_SYSTEM): the state line only. */
    getTabletPin: async (): Promise<TabletPin> => {
        const data = await api.get<Envelope>('/api/v1/admin/devices/tablets/pin');
        return validate(TabletPinSchema, data.data, 'admin/devices/tablets/pin');
    },

    /** «Зберегти PIN»: the server checks the two fields and refuses in Ukrainian. */
    saveTabletPin: async (pin: string, again: string): Promise<TabletPin> => {
        const data = await api.put<Envelope>('/api/v1/admin/devices/tablets/pin', { pin, again });
        return validate(TabletPinSchema, data.data, 'admin/devices/tablets/pin (save)');
    },

    /** «Поставити на стіл…» («СК-38»): the tablet goes on its next beat, its cookie bound there. */
    moveTablet: (tabletId: number, toCode: string, kioskId: string | null) =>
        api.post<Envelope>(`/api/v1/admin/devices/tablets/${tabletId}/move`, {
            to_code: toCode,
            kiosk_id: kioskId,
        }),

    /**
     * «Поміняти місцями з «…»» («Щ-8», card «В-138»): this device goes to
     * `to_code` and the one standing there to this device's table, in one
     * request — both moves or neither. `kiosk_id` is what this device's row showed.
     */
    swap: (body: {
        kind: 'tablet' | 'pc';
        device_id: string;
        with_id: string;
        to_code: string;
        kiosk_id: string | null;
    }) => api.post<Envelope>('/api/v1/admin/devices/swap', body),

    /** «Забути»: a tablet that has gone silent. */
    forgetTablet: (tabletId: number) =>
        api.delete<Envelope>(`/api/v1/admin/devices/tablets/${tabletId}`),

    /** «Прикріпити»: the reported Godex becomes the table's printer. */
    attach: async (deviceId: number, workplaceId: number, roll: string): Promise<AttachResult> => {
        const data = await api.post<Envelope>(`/api/v1/admin/devices/${deviceId}/attach`, {
            workplace_id: workplaceId,
            roll,
        });
        return validate(AttachResultSchema, data.data, 'admin/devices/attach');
    },
};

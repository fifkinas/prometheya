import type { ScreenPlan, TabletBeatBody } from '@/api/production.api';

/**
 * What carries the station page on a table tablet («Т-13b», «Т-14»): our own
 * shell, Fully Kiosk, or a bare browser. The beat reads the tablet through it
 * and hands it every screen plan and `shell_mark`; a reload or a reboot from
 * «Пристрої» is carried out by it.
 *
 * - **Our shell** («Прометея 1.0.0»): `window.PrometheyaKiosk`, a message
 *   listener the WebView injects for the site's origin only. The page posts
 *   `{id, call, args}` and reads one answer per request from `onmessage`
 *   (`docs/stations.md` «The bridge»). The page says `hello` on every load —
 *   the reply channel does not survive a navigation. The shell flips the
 *   screen by its own alarm; the page only hands it the plan.
 * - **Fully** («Fully 1.61»), P-143a to the letter: the page darkens the
 *   tablet with `fully.turnScreenOff`, and lights it with `turnScreenOn` only
 *   while it runs. Until it has proven that it keeps beating in the dark —
 *   three beats in a row while `getScreenOn()` was false, remembered in its
 *   own storage — it darkens only when Fully's own clock is sure to light the
 *   screen again: at the evening boundary and on «Вимкнути всі екрани». A
 *   screen Fully lit early stays lit until «Вмикати о».
 * - **A bare browser** («браузер»): reads the charge where it can and never
 *   touches the screen.
 *
 * A scan or a touch lights a dark tablet for 30 minutes (P-143 D5): the shell
 * does that natively; under Fully the page keeps its hands off the screen for
 * 30 minutes after the last key or touch.
 */

export type CarrierKind = 'shell' | 'fully' | 'browser';

/** What the beat sends about the tablet, as its carrier read it. */
export type TabletReading = Omit<TabletBeatBody, 'bursts' | 'touches'>;

/**
 * What a reboot press came to. `act` is what still has to happen after the
 * page answered «done» — Fully takes the page down with it; our shell has
 * already answered and reboots on its own.
 */
export type RebootOutcome = { ok: true; act?: () => void } | { ok: false; error: string };

export interface TabletCarrier {
    kind: CarrierKind;
    read: () => Promise<TabletReading>;
    /** The beat's answer: the plan and, for our shell, the mark of its orders. */
    follow: (screen: ScreenPlan | null | undefined, shellMark: string | null | undefined) => void;
    reload: () => void;
    reboot: () => Promise<RebootOutcome>;
}

export const DEVICE_ID_KEY = 'prometheya.tablet.device_id';
export const DARK_PROOF_KEY = 'prometheya.tablet.dark_beats';
const DEVICE_ID_RE = /^[A-Za-z0-9._:-]{8,64}$/;
/** P-143a: three beats in a row in the dark prove the page lives there. */
export const DARK_PROOF_BEATS = 3;
/** P-143 D5: a key or a touch keeps a screen lit this long. */
export const WAKE_HOLD_MS = 30 * 60_000;
/** How long the page waits for one answer from the shell. */
export const BRIDGE_TIMEOUT_MS = 5_000;

export const BROWSER_CANNOT_REBOOT =
    'Сторінка відкрита у звичайному браузері - перезавантажити планшет звідси неможливо.';
export const REBOOT_TOO_SOON =
    'Планшет перезавантажувався менше ніж 10 хвилин тому - спробуйте пізніше.';
export const NOT_DEVICE_OWNER =
    'Оболонка «Прометея» не має прав власника пристрою - перезавантажити планшет вона не може.';
/** When the page last asked our shell to reboot: the shell's own ten-minute floor (D2.5). */
export const LAST_REBOOT_KEY = 'prometheya.tablet.last_reboot';
export const REBOOT_FLOOR_MS = 10 * 60_000;

/** Every code the bridge refuses with (`Messages.kt`), as the panel's sentence. */
const SHELL_REFUSALS: Record<string, string> = {
    too_soon: REBOOT_TOO_SOON,
    not_device_owner: NOT_DEVICE_OWNER,
    unsupported: 'Ця версія оболонки «Прометея» такого не вміє - оновіть оболонку.',
    unknown_call: 'Ця версія оболонки «Прометея» такого не вміє - оновіть оболонку.',
    bad_args: 'Оболонка «Прометея» не зрозуміла команду - перезапустіть сторінку столу.',
    malformed: 'Оболонка «Прометея» не зрозуміла команду - перезапустіть сторінку столу.',
    failed: 'Оболонка «Прометея» не відповіла - спробуйте ще раз за хвилину.',
};

/** The bridge's refusal code as a sentence; a code this page does not know is never shown raw. */
export function shellRefusal(code: string): string {
    return SHELL_REFUSALS[code] ?? 'Оболонка «Прометея» відмовила - спробуйте ще раз за хвилину.';
}

/** Our shell did not answer `info` and has never named the tablet: this beat is skipped. */
export class ShellSilentError extends Error {
    constructor() {
        super('the shell has not named the tablet yet');
        this.name = 'ShellSilentError';
    }
}

// ---------------------------------------------------------------------------
// Shared reads
// ---------------------------------------------------------------------------

function call<T>(read: (() => T) | undefined): T | null {
    if (typeof read !== 'function') return null;
    try {
        return read();
    } catch {
        return null;
    }
}

/** Thirty-two hex digits: an id no other page will mint, with no colon in it. */
export function freshId(): string {
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

function keptId(): string {
    try {
        const kept = localStorage.getItem(DEVICE_ID_KEY);
        if (kept && DEVICE_ID_RE.test(kept)) return kept;
        const made = freshId();
        localStorage.setItem(DEVICE_ID_KEY, made);
        return made;
    } catch {
        return freshId();
    }
}

/** «SM-X230» from «Mozilla/5.0 (Linux; Android 14; SM-X230 Build/UP1A…) …». */
export function modelFromUserAgent(userAgent: string): string | null {
    const match = /Android [\d.]+; ([^;)]+)/.exec(userAgent);
    if (!match) return null;
    const model = (match[1] ?? '').replace(/\s+Build\/.*$/, '').trim();
    // Chrome's reduced user agent says «K» instead of the model.
    return model && model !== 'K' ? model : null;
}

interface BatteryReading {
    level: number;
    charging: boolean;
}

async function browserBattery(): Promise<BatteryReading | null> {
    const getBattery = (navigator as unknown as { getBattery?: () => Promise<BatteryReading> })
        .getBattery;
    if (typeof getBattery !== 'function') return null;
    try {
        return await getBattery.call(navigator);
    } catch {
        return null;
    }
}

/** Kyiv wall clock as minutes since midnight and the weekday, bit 0 = Monday. */
export function kyivNow(at: Date): { minutes: number; weekday: number } {
    const parts = new Intl.DateTimeFormat('en-GB', {
        timeZone: 'Europe/Kyiv',
        hour: '2-digit',
        minute: '2-digit',
        weekday: 'short',
        hourCycle: 'h23',
    }).formatToParts(at);
    const get = (type: string) => parts.find((p) => p.type === type)?.value ?? '';
    const days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
    return {
        minutes: Number(get('hour')) * 60 + Number(get('minute')),
        weekday: Math.max(0, days.indexOf(get('weekday'))),
    };
}

function minutesOf(hhmm: string): number {
    const [h, m] = hhmm.split(':');
    return Number(h) * 60 + Number(m);
}

// ---------------------------------------------------------------------------
// Activity: the last key or touch, for P-143 D5 under Fully
// ---------------------------------------------------------------------------

let lastActivity = 0;
let activityWatched = false;

function watchActivity(): void {
    if (activityWatched || typeof window === 'undefined') return;
    activityWatched = true;
    const note = () => {
        lastActivity = Date.now();
    };
    window.addEventListener('pointerdown', note, { capture: true, passive: true });
    window.addEventListener('keydown', note, { capture: true, passive: true });
}

/** For the tests: forget the last key or touch. */
export function resetActivity(at = 0): void {
    lastActivity = at;
}

// ---------------------------------------------------------------------------
// Our shell
// ---------------------------------------------------------------------------

interface KioskPort {
    postMessage: (text: string) => void;
    onmessage: ((event: { data: unknown }) => void) | null;
}

type BridgeAnswer = { ok: true; value: unknown } | { ok: false; error: string };

function kioskPort(): KioskPort | null {
    const port = (window as unknown as { PrometheyaKiosk?: unknown }).PrometheyaKiosk;
    if (port === null || typeof port !== 'object') return null;
    return typeof (port as KioskPort).postMessage === 'function' ? (port as KioskPort) : null;
}

/** The bridge: one answer per request, matched by id; a silence is `failed`. */
export function makeBridge(port: KioskPort, timeoutMs = BRIDGE_TIMEOUT_MS) {
    let next = 0;
    const waiting = new Map<string, (answer: BridgeAnswer) => void>();
    port.onmessage = (event) => {
        let message: unknown;
        try {
            message = typeof event.data === 'string' ? JSON.parse(event.data) : event.data;
        } catch {
            return;
        }
        if (message === null || typeof message !== 'object') return;
        const { id, ok, value, error } = message as {
            id?: unknown;
            ok?: unknown;
            value?: unknown;
            error?: unknown;
        };
        if (typeof id !== 'string' && typeof id !== 'number') return;
        const resolve = waiting.get(String(id));
        if (!resolve) return; // an unasked push, such as the scanner's event
        waiting.delete(String(id));
        resolve(
            ok === true
                ? { ok: true, value }
                : { ok: false, error: typeof error === 'string' ? error : 'failed' },
        );
    };
    return (name: string, args: Record<string, unknown> = {}): Promise<BridgeAnswer> => {
        next += 1;
        const id = `p${next}`;
        return new Promise((resolve) => {
            const timer = setTimeout(() => {
                waiting.delete(id);
                resolve({ ok: false, error: 'failed' });
            }, timeoutMs);
            waiting.set(id, (answer) => {
                clearTimeout(timer);
                resolve(answer);
            });
            try {
                port.postMessage(JSON.stringify({ id, call: name, args }));
            } catch {
                clearTimeout(timer);
                waiting.delete(id);
                resolve({ ok: false, error: 'failed' });
            }
        });
    };
}

interface ShellInfo {
    app?: unknown;
    device_id?: unknown;
    model?: unknown;
    charge?: unknown;
    cable?: unknown;
    screen?: { on?: unknown } | null;
    screen_lock?: unknown;
    screen_lock_cleared_at?: unknown;
    device_owner?: unknown;
    battery_status?: unknown;
    ap?: unknown;
}

/** The four words of `battery_status` (`Bridge.kt`); any other is sent as nothing. */
const BATTERY_WORDS = ['charging', 'full', 'not_charging', 'discharging'] as const;

/** The shell says the moment as ISO (`Bridge.kt`); the server reads epoch ms. Either is taken. */
export function epochMs(raw: unknown): number | null {
    if (typeof raw === 'number') return Number.isFinite(raw) ? Math.round(raw) : null;
    if (typeof raw === 'string' && raw) {
        const ms = Date.parse(raw);
        return Number.isFinite(ms) ? ms : null;
    }
    return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** The beat's body from the shell's `info`; a field it does not give is sent empty. */
export function readingFromInfo(info: ShellInfo, fallbackId: () => string): TabletReading {
    const deviceId =
        typeof info.device_id === 'string' && DEVICE_ID_RE.test(info.device_id)
            ? info.device_id
            : fallbackId();
    const lock = info.screen_lock;
    return {
        device_id: deviceId,
        model: typeof info.model === 'string' && info.model ? info.model : null,
        app: typeof info.app === 'string' && info.app ? info.app : 'Прометея',
        battery: typeof info.charge === 'number' ? Math.round(info.charge) : null,
        plugged: typeof info.cable === 'boolean' ? info.cable : null,
        screen_on: typeof info.screen?.on === 'boolean' ? info.screen.on : null,
        screen_lock: lock === 'none' || lock === 'cleared' || lock === 'stuck' ? lock : null,
        screen_lock_cleared_at: epochMs(info.screen_lock_cleared_at),
        battery_status: BATTERY_WORDS.find((word) => word === info.battery_status) ?? null,
        // «Т-17a»: the shell's own object, passed on as it is; the server reads it.
        ap: isRecord(info.ap) ? info.ap : null,
    };
}

function readStamp(key: string): number {
    try {
        const n = Number(localStorage.getItem(key) ?? '0');
        return Number.isFinite(n) ? n : 0;
    } catch {
        return 0;
    }
}

function writeStamp(key: string, value: number): void {
    try {
        localStorage.setItem(key, String(value));
    } catch {
        // Without storage the shell's own floor still holds; the page only refuses less.
    }
}

function shellCarrier(port: KioskPort): TabletCarrier {
    const ask = makeBridge(port);
    let greeted = false;
    // What the shell last said of itself: a failed `info` reuses the id rather
    // than beat under the page's own one, which would be a second, phantom row.
    let lastId: string | null = null;
    let lastApp: string | null = null;
    let owner: boolean | null = null;
    return {
        kind: 'shell',
        read: async () => {
            const answer = await ask(greeted ? 'info' : 'hello');
            // «I am alive» with every beat: five minutes without it reload the page.
            void ask('alive');
            if (!answer.ok || !answer.value || typeof answer.value !== 'object') {
                if (lastId === null) throw new ShellSilentError();
                return readingFromInfo({ device_id: lastId, app: lastApp }, () => lastId ?? '');
            }
            greeted = true;
            const info = answer.value as ShellInfo;
            const reading = readingFromInfo(info, keptId);
            lastId = reading.device_id;
            lastApp = reading.app ?? null;
            if (typeof info.device_owner === 'boolean') owner = info.device_owner;
            return reading;
        },
        follow: (screen, shellMark) => {
            const args: Record<string, unknown> = {};
            if (screen) args.screen = screen;
            if (shellMark) args.shell_mark = shellMark;
            if (Object.keys(args).length > 0) void ask('setScreenPlan', args);
        },
        reload: () => {
            void ask('reload');
        },
        // The shell reboots half a second after it answers, which may take the
        // page's own answer down with it. So the page refuses first what the
        // shell would refuse, answers «done», and only then asks the bridge.
        reboot: () => {
            if (owner === false) {
                return Promise.resolve<RebootOutcome>({
                    ok: false,
                    error: shellRefusal('not_device_owner'),
                });
            }
            if (Date.now() - readStamp(LAST_REBOOT_KEY) < REBOOT_FLOOR_MS) {
                return Promise.resolve<RebootOutcome>({
                    ok: false,
                    error: shellRefusal('too_soon'),
                });
            }
            return Promise.resolve<RebootOutcome>({
                ok: true,
                act: () => {
                    writeStamp(LAST_REBOOT_KEY, Date.now());
                    void ask('reboot');
                },
            });
        },
    };
}

// ---------------------------------------------------------------------------
// Fully Kiosk
// ---------------------------------------------------------------------------

/** The part of Fully Kiosk's `window.fully` this page uses. Every member may be missing. */
interface FullyBridge {
    getDeviceId?: () => string;
    getBatteryLevel?: () => number;
    isPlugged?: () => boolean;
    getFullyVersion?: () => string;
    loadStartUrl?: () => void;
    rebootDevice?: () => void;
    getScreenOn?: () => boolean;
    turnScreenOn?: () => void;
    turnScreenOff?: (keepAlive?: boolean) => void;
}

function fullyBridge(): FullyBridge | null {
    const candidate = (window as unknown as { fully?: unknown }).fully;
    return candidate !== null && typeof candidate === 'object' ? candidate : null;
}

function readDarkBeats(): number {
    try {
        const n = Number(localStorage.getItem(DARK_PROOF_KEY) ?? '0');
        return Number.isFinite(n) ? n : 0;
    } catch {
        return 0;
    }
}

function writeDarkBeats(n: number): void {
    try {
        localStorage.setItem(DARK_PROOF_KEY, String(n));
    } catch {
        // Storage that throws keeps the tablet unproven: the safe side.
    }
}

/** P-143a: the page has proven that it keeps beating in the dark. */
export function fullyProven(): boolean {
    return readDarkBeats() >= DARK_PROOF_BEATS;
}

/**
 * Whether the page under Fully may darken now (P-143a). Proven: whenever the
 * plan says «off». Not proven: only by a manual «off», or in the evening after
 * «Вимикати о» — when Fully's own morning wake is sure to come next.
 */
export function fullyMayDarken(plan: ScreenPlan, proven: boolean, at: Date): boolean {
    if (plan.want !== 'off') return false;
    if (at.getTime() - lastActivity < WAKE_HOLD_MS) return false;
    if (proven || plan.manual) return true;
    return kyivNow(at).minutes >= minutesOf(plan.off_at);
}

function fullyCarrier(fully: FullyBridge): TabletCarrier {
    return {
        kind: 'fully',
        read: () => {
            let battery: number | null = null;
            let plugged: boolean | null = null;
            const level = call(fully.getBatteryLevel);
            if (typeof level === 'number') {
                battery = Math.round(level);
                const cable = call(fully.isPlugged);
                plugged = typeof cable === 'boolean' ? cable : null;
            }
            const version = call(fully.getFullyVersion);
            const fullyId = call(fully.getDeviceId);
            const lit = call(fully.getScreenOn);
            const screenOn = typeof lit === 'boolean' ? lit : null;
            if (screenOn === false) writeDarkBeats(Math.min(readDarkBeats() + 1, DARK_PROOF_BEATS));
            else if (screenOn === true && !fullyProven()) writeDarkBeats(0);
            return Promise.resolve({
                device_id:
                    typeof fullyId === 'string' && DEVICE_ID_RE.test(fullyId) ? fullyId : keptId(),
                model: modelFromUserAgent(navigator.userAgent),
                app: `Fully${typeof version === 'string' && version ? ` ${version}` : ''}`,
                battery,
                plugged,
                screen_on: screenOn,
                // P-143a: the site may light this tablet only after three dark beats in a row.
                dark_proven: fullyProven(),
            });
        },
        follow: (screen) => {
            if (!screen) return;
            const lit = call(fully.getScreenOn);
            if (screen.want === 'on') {
                if (lit === false) call(fully.turnScreenOn);
                return;
            }
            if (lit !== false && fullyMayDarken(screen, fullyProven(), new Date())) {
                const off = fully.turnScreenOff;
                if (typeof off === 'function') {
                    try {
                        off.call(fully, true);
                    } catch {
                        // An older Fully without the PLUS interface: the screen stays lit.
                    }
                }
            }
        },
        reload: () => {
            if (typeof fully.loadStartUrl === 'function') fully.loadStartUrl();
            else window.location.reload();
        },
        reboot: () => {
            if (typeof fully.rebootDevice !== 'function') {
                return Promise.resolve<RebootOutcome>({
                    ok: false,
                    error: 'Fully Kiosk не дав команди перезавантаження.',
                });
            }
            // Answered first by the caller; Fully then takes the page down.
            return Promise.resolve<RebootOutcome>({ ok: true, act: () => fully.rebootDevice?.() });
        },
    };
}

// ---------------------------------------------------------------------------
// A bare browser
// ---------------------------------------------------------------------------

function browserCarrier(): TabletCarrier {
    return {
        kind: 'browser',
        read: async () => {
            const reading = await browserBattery();
            return {
                device_id: keptId(),
                model: modelFromUserAgent(navigator.userAgent),
                app: 'браузер',
                battery: reading ? Math.round(reading.level * 100) : null,
                plugged: reading ? reading.charging : null,
                screen_on: null,
            };
        },
        follow: () => undefined,
        reload: () => window.location.reload(),
        reboot: () => Promise.resolve<RebootOutcome>({ ok: false, error: BROWSER_CANNOT_REBOOT }),
    };
}

// One bridge per port: a second one would take over `onmessage` and orphan
// the first one's waiting answers.
let shellCache: { port: KioskPort; carrier: TabletCarrier } | null = null;

/** The carrier of this page, asked afresh each time: the shell may inject late. */
export function tabletCarrier(): TabletCarrier {
    watchActivity();
    const port = kioskPort();
    if (port) {
        if (shellCache?.port !== port) shellCache = { port, carrier: shellCarrier(port) };
        return shellCache.carrier;
    }
    const fully = fullyBridge();
    if (fully) return fullyCarrier(fully);
    return browserCarrier();
}

/** A tablet is a page in our shell, in Fully, or in an Android browser. */
export function runsOnTablet(): boolean {
    return kioskPort() !== null || fullyBridge() !== null || /Android/i.test(navigator.userAgent);
}

/** The id the tablet is known by, for the outbox before the first read. */
export function tabletDeviceId(): string {
    const fullyId = call(fullyBridge()?.getDeviceId);
    if (typeof fullyId === 'string' && DEVICE_ID_RE.test(fullyId)) return fullyId;
    return keptId();
}

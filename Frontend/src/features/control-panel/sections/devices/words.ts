import type {
    AgentUpdate,
    DeviceKind,
    PcCommand,
    PcCommandKind,
    PcState,
    PcWake,
    StationCard,
    StationDevice,
    StationPage,
    StationPc,
    StationTablet,
    TabletCommandKind,
    TabletCommandStatus,
    TabletPilot,
    TabletPin,
    TouchesToday,
    WakeReady,
} from '@/api/devices.api';
import type { BadgeTone, SelectOption } from '@/components/ui';
import { plural } from '@/lib/plural';

import { kyivClock, kyivDate, kyivDay, kyivDayClock } from '../production/kyivClock';

/**
 * The words «Пристрої» and «Принтери столів» both say («С-3», 27.09.2026).
 *
 * One module, because the two screens show the same PCs to two audiences and
 * must not describe one machine two ways: a PC that is «не на зв'язку з 14:32»
 * on one page and «офлайн» on the other is the disagreement the owner reads as
 * two different faults.
 */

type PcFacts = Pick<StationPc, 'state' | 'last_seen_at' | 'revoked_at' | 'revoked_by_name'> &
    Partial<Pick<StationPc, 'knock'>>;

export const PC_TONE: Record<PcState, BadgeTone> = {
    pending: 'warning',
    online: 'success',
    offline: 'danger',
    revoked: 'neutral',
};

/** The PC's state in the words of what has to be done about it. */
export function pcStateLine(pc: PcFacts): string {
    switch (pc.state) {
        case 'pending':
            return 'очікує реєстрації';
        case 'online':
            return "на зв'язку";
        case 'offline':
            return pc.last_seen_at
                ? `не на зв'язку з ${kyivDayClock(pc.last_seen_at)}`
                : "не на зв'язку - ПК жодного разу не виходив на зв'язок";
        case 'revoked':
            return pc.revoked_at
                ? `відкликано ${kyivDayClock(pc.revoked_at)}${pc.revoked_by_name ? ` · ${pc.revoked_by_name}` : ''}`
                : 'відкликано';
    }
}

/** The errand, when there is one. */
export function pcRepair(pc: PcFacts): string | null {
    switch (pc.state) {
        case 'pending':
            return 'Встановіть агент на ПК і введіть код реєстрації - кнопка «Новий код» видасть його.';
        case 'offline':
            return 'Перевірте, чи увімкнений ПК і чи є в нього мережа.';
        case 'revoked':
            return revokedLine(pc);
        case 'online':
            return null;
    }
}

/**
 * «ПГ-2», P-168 D4: a revoked PC that is on and knocking, or one that is not.
 * The knock is the server's memory of the last refused poll (25 minutes).
 */
export function revokedLine(pc: PcFacts): string {
    const day = pc.revoked_at ? ` ${kyivDay(pc.revoked_at)}` : '';
    if (pc.knock) {
        return `Прибрано з системи${day}. ПК увімкнений і просить доступ - востаннє о ${kyivClock(pc.knock.at)}, адреса ${pc.knock.ip}.`;
    }
    return `Прибрано з системи${day}. ПК не на зв'язку.`;
}

/** The button that undoes «Відкликати», the key unchanged. */
export const RESTORE_WORD = 'Повернути ПК';

/** Under the buttons of a revoked PC: when the one press is the wrong one. */
export const RESTORE_CAUTION =
    'Якщо ключ цього ПК міг потрапити до чужих рук - не повертайте, а зареєструйте знову: це видасть новий ключ.';

/** «ПГ-4», P-168 D5: the sticker that says whose box it is. */
export const STICKER_WORD = 'Надрукувати наклейку на ПК';

/** The success line, in the words «Тестовий друк» says its own («З-0»). */
export function stickerSent(text: string, printer: string): string {
    return `Наклейку «${text}» відправлено на «${printer}»`;
}

/**
 * «працює 3 дн 4 год». Null when the PC never said — an agent 1.0 does not —
 * and the line is then left out rather than drawn as zero.
 */
export function uptimeText(seconds: number | null): string | null {
    if (seconds === null) return null;
    const days = Math.floor(seconds / 86_400);
    const hours = Math.floor((seconds % 86_400) / 3_600);
    const minutes = Math.floor((seconds % 3_600) / 60);
    if (days > 0) return `працює ${days} дн ${hours} год`;
    if (hours > 0) return `працює ${hours} год ${minutes} хв`;
    return `працює ${minutes} хв`;
}

/**
 * The agent line, and the warning when it is below 1.1: a 1.0 agent reports
 * its one printer and nothing else, and a PC with no device rows must not read
 * as a PC with nothing plugged in.
 */
export function agentLine(pc: Pick<StationPc, 'agent_version' | 'reports_devices'>): {
    text: string;
    stale: boolean;
} | null {
    if (!pc.agent_version) return null;
    if (pc.reports_devices) return { text: `агент ${pc.agent_version}`, stale: false };
    return {
        text: `агент ${pc.agent_version}: звітує лише про принтер - оновіть до 1.1`,
        stale: true,
    };
}

/**
 * The tables the PC's kiosk shows, named; «не показує стіл» when it shows none.
 *
 * Since «О-4» a sticker-homed PC reports the code-less kiosk unit "": the kiosk
 * runs (the restart button rests on that), but the unit names no table, so it is
 * never drawn as one. Such a PC's table is the one its page says it stands at.
 */
export function kioskLine(
    pc: Pick<StationPc, 'kiosk_units' | 'screens_open'> & {
        page?: Pick<StationPage, 'code' | 'label_uk'> | null | undefined;
    },
): string {
    const named = pc.kiosk_units.filter((unit) => unit.code);
    if (named.length === 0) {
        return pc.page?.code ? `стіл «${pc.page.label_uk ?? pc.page.code}»` : 'не показує стіл';
    }
    const names = named.map((unit) => `«${unit.label_uk ?? unit.code}»`).join(', ');
    const tail = pc.screens_open > 0 ? ' · екран відкритий' : '';
    return `${named.length === 1 ? 'стіл' : 'столи'} ${names}${tail}`;
}

/** The buttons' own words, so the status line names the act the person pressed. */
export const COMMAND_WORD: Record<PcCommandKind, string> = {
    restart_kiosk: 'Перезапустити екран',
    reboot: 'Перезавантажити ПК',
};

/** «Увімкнути ПК» («ПГ-3a»): the button names the act, the row says its result. */
export const WAKE_WORD = 'Увімкнути ПК';

/**
 * Every PC row's readiness for a wake («ПГ-3a», P-168 D6.7): what the PC's
 * wired card said at its last report. `unknown` is a 1.2 agent whose card did
 * not say — the wake is still sent, and the row after it says so.
 */
export function wakeReadyLine(ready: WakeReady): { text: string; warn: boolean } {
    switch (ready) {
        case 'armed':
            return { text: 'Вмикання по мережі: готове', warn: false };
        case 'off':
            return { text: 'Вмикання по мережі: не налаштоване', warn: true };
        case 'unknown':
            return { text: 'Вмикання по мережі: невідомо - ПК цього не повідомив', warn: false };
        case 'old_agent':
            return { text: 'Вмикання по мережі: невідомо - це показує агент від 1.2', warn: true };
    }
}

/** The tone of the last wake's line: waiting, the PC polled, or it did not. */
export function wakeTone(wake: Pick<PcWake, 'settled' | 'ok'>): 'muted' | 'good' | 'bad' {
    if (!wake.settled) return 'muted';
    return wake.ok ? 'good' : 'bad';
}

/** «ПГ-6b», P-175 D12: the button and the two switches, by the act each performs. */
export const AGENT_UPDATE_NOW = 'Оновити зараз';
export const AGENT_UPDATE_HOLD = 'Не оновлювати цей ПК';
export const AGENT_AUTO_SWITCH = 'Оновлювати агентів самостійно, коли стіл вільний';
export const AGENT_CANARY_LABEL = 'Нову версію першим перевіряє';
export const AGENT_UNSIGNED =
    'Оновлення агентів вимкнено: у цій збірці сайту немає підпису агента.';

/** Why a version did not start, in the words of D12 (the PC's own A-codes). */
const AGENT_REASON: Record<string, string> = {
    signature: 'підпис не збігся',
    sha256: 'файл прийшов пошкодженим',
    version: 'версія не новіша за встановлену',
    compile: 'не пройшла перевірку на ПК',
    selftest: 'не пройшла перевірку на ПК',
    crash: 'впала під час запуску',
    hang: 'зависла після запуску',
    disk: 'на ПК немає місця',
    download: 'файл не завантажився',
    installer: 'потрібне ручне встановлення',
};

/**
 * The line under the agent's version (D12): state, not a toast. Null where the
 * card says nothing — a build with no signature says it once, above the PCs.
 *
 * `auto` is the switch: a PC that waits says «встане сама» only while the
 * server would really put it there, and the canary's turn is only a reason
 * while the switch is on (the button never waits for it).
 */
export function agentUpdateLine(
    update: AgentUpdate,
    auto: boolean,
): { text: string; tone: 'muted' | 'good' | 'bad' | 'warn' } | null {
    const v = update.version;
    const n = update.target ?? '';
    const at = kyivDayClock(update.at);
    switch (update.state) {
        case 'newest':
            return { text: `Агент ${v} - найновіший`, tone: 'muted' };
        case 'canary':
            if (auto && update.canary) {
                return {
                    text: `Агент ${v}. Версію ${n} спершу перевіряє ПК «${update.canary}»`,
                    tone: 'muted',
                };
            }
            return { text: `Агент ${v}. Є версія ${n}`, tone: 'muted' };
        case 'waits':
            return auto
                ? {
                      text: `Агент ${v}. Версія ${n} встане сама, коли стіл буде вільний`,
                      tone: 'muted',
                  }
                : { text: `Агент ${v}. Є версія ${n}`, tone: 'muted' };
        case 'in_flight':
            return { text: `Агент оновлюється до ${n}…`, tone: 'muted' };
        case 'done':
            return { text: `Агент оновлено до ${n} ${at}`, tone: 'good' };
        case 'failed':
            return {
                text: `Версія ${n} не запустилась ${at}: ${AGENT_REASON[update.reason ?? ''] ?? update.reason ?? '-'}. ПК працює на ${v}.`,
                tone: 'bad',
            };
        case 'deferred':
            return {
                text: `Оновлення до ${n} відкладено ${at}: не було зв'язку із сервером. Наступна спроба - сама.`,
                tone: 'warn',
            };
        case 'halted':
            return {
                text: `Версію ${n} зупинено: вона не запустилась на ПК «${update.halted_by ?? '?'}». Чекаємо наступну версію.`,
                tone: 'warn',
            };
        case 'held':
            return { text: `Агент ${v}. Оновлення для цього ПК вимкнено.`, tone: 'muted' };
        case 'old_agent':
            return {
                text: `Агент ${v} сам не оновлюється. Його ставлять один раз вручну: bootstrap.sh на цьому ПК.`,
                tone: 'warn',
            };
        case 'installer':
            return {
                text: `Версія ${n} потребує ручного встановлення: bootstrap.sh на цьому ПК.`,
                tone: 'warn',
            };
        case 'unsigned':
            return null;
    }
}

/** The yellow line at the top of the PCs, with its cause and what still works. */
export const WAKER_DOWN =
    'Служба вмикання ПК не відповідає - сервер зараз не може сам надіслати сигнал. «Увімкнути ПК» спрацює лише через інший ПК столу на зв’язку.';

/**
 * The latest command's line under the PC («С-4»). Every state says what
 * happened and, where something is owed, what to look at — a reboot's «done»
 * only means the PC accepted it, and the uptime starting again is the proof.
 */
export function commandLine(command: PcCommand): { text: string; tone: 'muted' | 'good' | 'bad' } {
    const what = `«${COMMAND_WORD[command.kind]}»`;
    const who = `${command.sent_by}, ${kyivDayClock(command.sent_at)}`;
    switch (command.status) {
        case 'sent':
            return {
                text: `${what} (${who}): надіслано, чекаємо, поки ПК забере команду`,
                tone: 'muted',
            };
        case 'fetched':
            return {
                text: `${what} (${who}): ПК забрав команду, чекаємо відповіді`,
                tone: 'muted',
            };
        case 'done':
            return {
                text:
                    command.kind === 'reboot'
                        ? `${what} (${who}): ПК прийняв команду ${kyivDayClock(command.answered_at)} - після перезавантаження лічильник «Увімкнений» почнеться з нуля`
                        : `${what} (${who}): виконано ${kyivDayClock(command.answered_at)}`,
                tone: 'good',
            };
        case 'failed':
            return {
                text: `${what} (${who}): ПК відмовив - ${command.error || 'без пояснення'}`,
                tone: 'bad',
            };
        case 'expired':
            return {
                text: `${what} (${who}): ПК не забрав команду - перевірте, чи він на зв'язку, і надішліть знову`,
                tone: 'bad',
            };
        case 'lost':
            return {
                text: `${what} (${who}): ПК забрав команду і не відповів - подивіться на екран столу`,
                tone: 'bad',
            };
    }
}

/** The tablet's acts («Т-2b») and its move («СК-38»), in the buttons' words. */
export const TABLET_COMMAND_WORD: Record<TabletCommandKind, string> = {
    reload_page: 'Перезапустити сторінку',
    reboot_tablet: 'Перезавантажити планшет',
    move_table: 'Перенести на стіл',
    // «Т-14», P-154 D2.2: only our shell fetches these two.
    open_tablet: 'Відкрити планшет на 10 хвилин',
    retire_kiosk: 'Зняти кіоск',
};

interface CommandTone {
    text: string;
    tone: 'muted' | 'good' | 'bad';
}

/**
 * «Зняти кіоск» (P-154 D2.3): the shell draws its own card for ten minutes and
 * waits for a hand held on it, so the row says what the tablet is waiting for
 * and then the answer the person on the floor gave, in D2.3's own sentences.
 */
function retireLine(command: TabletCommandStatus): CommandTone | null {
    switch (command.status) {
        case 'fetched':
            return command.deadline
                ? {
                      text: `Підтвердьте на самому планшеті до ${kyivClock(command.deadline)}: тримайте кнопку 3 секунди`,
                      tone: 'muted',
                  }
                : null;
        case 'done':
            return { text: `Кіоск знято о ${kyivClock(command.answered_at)}`, tone: 'good' };
        case 'declined':
            return { text: 'На планшеті відмовилися', tone: 'bad' };
        case 'expired':
            // Answered: the card's ten minutes ran out. Not answered: never fetched.
            return command.answered_at
                ? { text: 'Час вийшов - кіоск не знято', tone: 'bad' }
                : null;
        default:
            return null;
    }
}

/**
 * The tablet's latest command, said the way a PC's is. `carrier` names who
 * took a reboot: Fully without Device Owner ignores it, our shell refuses
 * with a reason the page sends back.
 */
export function tabletCommandLine(
    command: TabletCommandStatus,
    carrier: StationTablet['carrier'] = null,
): CommandTone {
    const what =
        command.kind === 'move_table' && command.to_label
            ? `«${TABLET_COMMAND_WORD.move_table} «${command.to_label}»»`
            : `«${TABLET_COMMAND_WORD[command.kind]}»`;
    const who = `${command.sent_by}, ${kyivDayClock(command.sent_at)}`;
    if (command.kind === 'retire_kiosk') {
        const line = retireLine(command);
        if (line) return line;
    }
    switch (command.status) {
        case 'sent':
            return {
                text: `${what} (${who}): надіслано, чекаємо, поки планшет забере команду`,
                tone: 'muted',
            };
        case 'fetched':
            return {
                text: `${what} (${who}): планшет забрав команду, чекаємо відповіді`,
                tone: 'muted',
            };
        case 'done':
            return { text: `${what} (${who}): ${doneWords(command, carrier)}`, tone: 'good' };
        case 'failed':
            return {
                text: `${what} (${who}): планшет відмовив - ${command.error || 'без пояснення'}`,
                tone: 'bad',
            };
        case 'declined':
            return { text: `${what} (${who}): на планшеті відмовилися`, tone: 'bad' };
        case 'expired':
            return {
                text: `${what} (${who}): планшет не забрав команду - перевірте, чи він на зв'язку, і надішліть знову`,
                tone: 'bad',
            };
        case 'lost':
            return {
                text: `${what} (${who}): планшет забрав команду і не відповів - подивіться на його екран`,
                tone: 'bad',
            };
    }
}

function doneWords(command: TabletCommandStatus, carrier: StationTablet['carrier']): string {
    const at = kyivDayClock(command.answered_at);
    if (command.kind === 'reboot_tablet') {
        return carrier === 'shell'
            ? `оболонка прийняла команду ${at} - планшет зникне зі зв'язку приблизно на хвилину`
            : `передано у Fully ${at} - якщо планшет не зникне зі зв'язку на хвилину, у Fully немає прав Device Owner`;
    }
    if (command.kind === 'open_tablet') {
        return `планшет відкрито ${at}, кіоск повернеться сам через 10 хвилин`;
    }
    return `виконано ${at}`;
}

/**
 * The row's screen line («Т-13»): «екран увімкнено» / «екран вимкнено», nothing
 * when unknown. A Fully tablet that has not proven it beats in the dark
 * (P-143a) is lit in the morning by its own clock, and the row says so.
 */
export function screenLines(tablet: StationTablet): string[] {
    const lines: string[] = [];
    if (tablet.screen_on === true) lines.push('екран увімкнено');
    if (tablet.screen_on === false) lines.push('екран вимкнено');
    if (tablet.carrier === 'fully' && !tablet.dark_beat_at) {
        lines.push('ранкове ввімкнення - за годинником самого планшета');
    }
    return lines;
}

/** P-154 D1.3: a screen lock somebody set, and whether our shell could clear it. */
export function screenLockLine(tablet: StationTablet): { text: string; alarm: boolean } | null {
    const lock = tablet.screen_lock;
    if (!lock) return null;
    if (lock.state === 'cleared') {
        return {
            text: `На планшеті було встановлено блокування екрана - оболонка зняла його о ${kyivClock(lock.cleared_at)}`,
            alarm: false,
        };
    }
    return {
        text: 'На планшеті встановлено блокування екрана, і оболонка не змогла його зняти: після перезавантаження планшет не відкриється. Зніміть блокування на самому планшеті.',
        alarm: true,
    };
}

/** «Встановлено 17.11.2026 14:02 — {хто}», or why the door is shut (P-154 D5). */
export function pinStateLine(pin: TabletPin): string {
    if (!pin.set) return 'Не встановлено: аварійні двері на планшетах зачинені';
    const when = `${kyivDate(pin.set_at)} ${kyivClock(pin.set_at)}`;
    return pin.set_by_name ? `Встановлено ${when} - ${pin.set_by_name}` : `Встановлено ${when}`;
}

/** «заряд 34 %, заряджається» / «… не заряджається з 14:32» / «заряд невідомий». */
export function chargeLine(tablet: StationTablet): { text: string; alarm: boolean } {
    const level = tablet.battery === null ? 'заряд невідомий' : `заряд ${tablet.battery} %`;
    if (tablet.not_charging) {
        return {
            text: `${level} · не заряджається з ${kyivDayClock(tablet.unplugged_since)}`,
            alarm: true,
        };
    }
    if (tablet.plugged === true) return { text: `${level}, заряджається`, alarm: false };
    if (tablet.plugged === false)
        return { text: `${level}, кабель щойно від'єднано`, alarm: false };
    return { text: level, alarm: false };
}

/** `pilot_meter.RECENT_BURSTS`: the pilot's acceptance reads the last ten scans. */
export const PILOT_RECENT = 10;

export interface PilotLine {
    text: string;
    alarm: boolean;
}

type PilotDay = Extract<TabletPilot, { available: true }>;

function scannerLine(bursts: PilotDay['bursts']): PilotLine {
    if (bursts.count === 0) return { text: 'Сканер: сьогодні ще жодного скану.', alarm: false };
    const tail = [
        bursts.slowest_gap_ms === null ? null : `найповільніша пауза ${bursts.slowest_gap_ms} мс`,
        bursts.not_whole > 0 ? `не впізнано кодів: ${bursts.not_whole}` : null,
    ]
        .filter(Boolean)
        .map((part) => ` · ${part}`)
        .join('');
    const alarm = bursts.recent_good < bursts.recent;
    if (bursts.recent < PILOT_RECENT) {
        return {
            text: `Сканер: ${bursts.count} ${plural(bursts.count, 'скан', 'скани', 'сканів')} сьогодні - для заміру потрібно ${PILOT_RECENT}; цілих і швидших за 120 мс: ${bursts.good}${tail}`,
            alarm,
        };
    }
    const verdict = alarm ? `ні - ${bursts.recent_good} з ${PILOT_RECENT}` : 'так';
    return {
        text: `Останні ${PILOT_RECENT} сканів цілі й швидші за 120 мс: ${verdict} · сьогодні ${bursts.good} з ${bursts.count}${tail}`,
        alarm,
    };
}

function chargeTodayLine(beats: NonNullable<PilotDay['beats']>): PilotLine {
    if (beats.first_battery === null || beats.last_battery === null) {
        return { text: 'Заряд: планшет не повідомляє рівень.', alarm: false };
    }
    const low = beats.min_battery === null ? '' : ` · найменше ${beats.min_battery} %`;
    return {
        text: `Заряд: ${beats.first_battery} % о ${kyivClock(beats.first_battery_at)} → ${beats.last_battery} % о ${kyivClock(beats.last_battery_at)}${low}`,
        alarm: false,
    };
}

function linkLine(beats: NonNullable<PilotDay['beats']>): PilotLine {
    const expected = beats.received + beats.missed;
    return {
        text: `Зв'язок: пропущено ${beats.missed} з ${expected} ${plural(expected, 'щохвилинного сигналу', 'щохвилинних сигналів', 'щохвилинних сигналів')} з ${kyivClock(beats.first_at)}`,
        alarm: false,
    };
}

/** The two numbers the tablet's own row keeps for today («СК-4»); null on another day. */
export interface KeptToday {
    battery_min_today?: number | null | undefined;
    beats_missed_today?: number | null | undefined;
}

/**
 * What the row says when the full measure cannot be read («СК-4»): the lowest
 * charge and the missed beats survive a Redis restart because the beat writes
 * them into Postgres. Nothing kept for today — nothing to say.
 */
function keptLines(kept: KeptToday): PilotLine[] {
    const low = kept.battery_min_today ?? null;
    const missed = kept.beats_missed_today ?? null;
    if (low === null && missed === null) return [];
    const lines: PilotLine[] = [
        {
            text: 'Повний замір зараз недоступний - нижче те, що сервер зберіг у рядку планшета за сьогодні.',
            alarm: false,
        },
    ];
    if (low !== null) lines.push({ text: `Заряд: найменше ${low} %`, alarm: false });
    if (missed !== null) {
        lines.push({
            text: `Зв'язок: пропущено ${missed} ${plural(missed, 'щохвилинний сигнал', 'щохвилинні сигнали', 'щохвилинних сигналів')}`,
            alarm: false,
        });
    }
    return lines;
}

/**
 * The pilot's three numbers for one tablet, today («СК-3»): the scanner
 * through Android («Т-6»'s second number), the charge under load (the first),
 * the network (the sixth). Every line says what it measured; a measure with
 * nothing behind it says that, never a zero. When the measure cannot be read,
 * the row's own two numbers stand in («СК-4»).
 */
export function pilotLines(pilot: TabletPilot | null, kept: KeptToday = {}): PilotLine[] {
    if (!pilot?.available) {
        const fallback = keptLines(kept);
        if (fallback.length > 0 || pilot === null) return fallback;
        return [
            {
                text: 'Замір пілоту недоступний - сервер не зміг його прочитати. Оновіть сторінку за хвилину; якщо не допоможе, скажіть програмісту.',
                alarm: false,
            },
        ];
    }
    const scanner = scannerLine(pilot.bursts);
    if (pilot.beats === null) {
        return [scanner, { text: 'Сигналів від планшета сьогодні ще не було.', alarm: false }];
    }
    return [scanner, chargeTodayLine(pilot.beats), linkLine(pilot.beats)];
}

/** The tablet's state, in the PC's words. */
export function tabletStateLine(tablet: StationTablet): string {
    return tablet.state === 'online'
        ? "на зв'язку"
        : `не на зв'язку з ${kyivDayClock(tablet.last_seen_at)}`;
}

/**
 * Words, not icons: a repeated set of five words is read faster by somebody at
 * arm's length than five glyphs nobody on the floor has learned.
 */
export const KIND_WORD: Record<DeviceKind, string> = {
    printer: 'принтер',
    scanner: 'сканер',
    hid: 'клавіатура або сканер',
    display: 'монітор',
    other: 'пристрій',
};

/** The technical line under a device's name — what identifies it. */
export function deviceTech(device: StationDevice): string {
    if (device.kind === 'display') {
        return [device.bus_path, device.product].filter(Boolean).join(' · ');
    }
    const ids =
        device.vendor_id && device.product_id ? `${device.vendor_id}:${device.product_id}` : '';
    const where = device.serial
        ? `серійний ${device.serial}`
        : device.bus_path
          ? `порт ${device.bus_path} - без серійного номера, упізнається за портом`
          : '';
    return [ids, where].filter(Boolean).join(' · ');
}

/** «відсутній з 26.09 о 14:32»; null for a device that is plugged in. */
export function absenceLine(device: StationDevice): string | null {
    if (device.present) return null;
    return device.absent_since ? `відсутній з ${kyivDayClock(device.absent_since)}` : 'відсутній';
}

/**
 * A missing printer or scanner stops a table; a missing keyboard or monitor is
 * a note. The colour follows that, not the kind.
 */
export const absenceMatters = (device: StationDevice): boolean =>
    device.kind === 'printer' || device.kind === 'scanner';

/**
 * The rolls a table printer is made with (printer_admin_service.STATION_ROLLS).
 *
 * Three, not a free pair of millimetres: the roll decides what fits on the
 * label, and the unit sticker was measured on these three. 30 x 20 is first
 * and the default — the roll the owner chose for the unit label on 19.09.2026.
 * Shared by «Прикріпити» and «Додати мережевий принтер» («Т-3»).
 */
export const ROLL_OPTIONS: SelectOption[] = [
    { value: '30x20', label: '30 x 20 мм - як бейджі, для етикеток виробу' },
    { value: '58x40', label: '58 x 40 мм - як «Великі наклейки»' },
    { value: '65x20', label: '65 x 20 мм - вузький рулон' },
];

/** A printer card's probe in one word, and whether it can print now. */
export function cardState(state: StationCard['state']): { text: string; tone: BadgeTone } {
    switch (state) {
        case 'serial':
            return { text: 'принтер видно', tone: 'success' };
        case 'fallback':
            return { text: 'принтер видно за шляхом', tone: 'success' };
        case 'missing':
            return { text: 'принтер не видно', tone: 'danger' };
        case 'mock':
            return { text: 'емуляція (MOCK)', tone: 'warning' };
        case 'agent_pending':
            return { text: 'ПК очікує реєстрації', tone: 'warning' };
        case 'agent_offline':
            return { text: "ПК не на зв'язку", tone: 'danger' };
        case 'agent_no_device':
            return { text: 'ПК не бачить принтер', tone: 'danger' };
        case 'agent_mock':
            return { text: 'емуляція (MOCK) - етикетки не друкуються', tone: 'danger' };
        case 'network':
            return { text: 'у мережі', tone: 'success' };
        case 'unreachable':
            return { text: 'не відповідає в мережі', tone: 'danger' };
    }
}

/** The repair a card's state asks for, when it asks for one. */
export function cardRepair(state: StationCard['state']): string | null {
    switch (state) {
        case 'agent_no_device':
        case 'missing':
            return 'Перевірте кабель USB і живлення принтера.';
        case 'agent_mock':
            return 'ПК столу налаштовано на MOCK. Підключіть Godex - він з’явиться тут із кнопкою «Прикріпити».';
        case 'unreachable':
            return 'Перевірте кабель Ethernet і живлення принтера, і чи не змінилася його адреса на роутері.';
        default:
            return null;
    }
}

/** «Друкує для: …», or the sentence for a card no table points at. */
export function tablesLine(workplaces: readonly { label_uk: string }[]): string {
    return workplaces.length > 0
        ? `друкує для: ${workplaces.map((w) => `«${w.label_uk}»`).join(', ')}`
        : 'жоден стіл на нього не вказує';
}

/** «О-4b»: the server's `station_pages.PAGES_UNAVAILABLE`, said here without a round trip. */
export const PAGES_UNAVAILABLE = 'Стіл сторінки невідомий - Redis недоступний';
/** The server's `station_pages.PAGE_NOT_SEEN`: the page's line expired after three minutes. */
export const PAGE_NOT_SEEN = 'Сторінку не бачили понад 3 хв - ПК вимкнений або на іншій адресі';
/** «О-4b»: no page at this PC's address, while pages beat that matched no PC row. */
export const PAGE_NOT_MATCHED =
    'Сторінку цього ПК не впізнано за адресою - шукайте її в картці «Сторінки без ПК у списку» нижче і переносьте звідти.';
export const MOVE_SENT = 'Перенесення надіслано - сторінка перейде за хвилину';

/** «СК-28»: a bind is a move to the table the page already shows, said as what it is. */
export const BIND_SENT = 'Закріплення надіслано - ПК закріпиться за хвилину';
/** «СК-28»: what an unbound PC loses, said where the button that repairs it stands. */
export const NOT_BOUND = 'Не закріплений за столом - час стенда після збою не зараховується';

/** «СК-28»: the table the page's kiosk cookie is bound to, when it is the one it shows. */
export function boundLine(page: StationPage): string | null {
    if (page.code === null || page.bound_to !== page.code) return null;
    return `Закріплений за столом «${page.bound_label ?? page.label_uk ?? page.code}»`;
}

/** «О-4c»: the server's `station_pages.PAGE_UNSEATED`, for an answer that did not carry it. */
export const PAGE_UNSEATED = 'ПК ще не знає свого столу';

/**
 * The table a PC's page shows now, and how long ago its last beat came — or,
 * for a page on the bare `/station` («О-4c»), that it knows no table yet.
 */
export function pageLine(page: StationPage): string {
    if (page.code === null) {
        return `${page.state_uk ?? PAGE_UNSEATED}, бачили ${page.seconds_ago} с тому`;
    }
    return `Сторінка: стіл «${page.label_uk ?? page.code}», бачили ${page.seconds_ago} с тому`;
}

/**
 * «СК-26b»: how long a seated table may say nothing before «Пристрої» names it.
 * 30.10.2026 the soldering laptop's page beat for 50 minutes while no scan
 * reached it, and the table looked healthy; a working table scans every few
 * minutes, and a lunch break frees the table, so 45 minutes is not a pause.
 */
export const QUIET_AFTER_MINUTES = 45;

/**
 * «СК-26b»: «сканів немає N хв» for a page that beats at a seated table that
 * has scanned nothing — accepted or refused — for `QUIET_AFTER_MINUTES`.
 * Null otherwise: a free table is allowed its silence, and a page that does
 * not beat has its own line (`PAGE_NOT_SEEN`), so it never reaches here.
 */
export function quietLine(page: StationPage): string | null {
    if (!page.seated || page.code === null) return null;
    const minutes = page.quiet_minutes;
    if (minutes === null || minutes === undefined || minutes < QUIET_AFTER_MINUTES) return null;
    return `сканів немає ${minutes} хв`;
}

/**
 * «СК-20»: «Стіл w1_0: 3 у черзі» while the page still holds scans the
 * server has not taken — the server was away, and the page sends them by
 * itself. Null once the queue is empty.
 */
export function outboxLine(page: StationPage): string | null {
    const waiting = page.outbox ?? 0;
    if (waiting <= 0 || page.code === null) return null;
    return `Стіл ${page.code}: ${waiting} у черзі`;
}

/**
 * «СК-56» (P-236a D3): «сховище: постійне» when the browser promised to keep
 * the page's stored scans, «сховище: звичайне» when it did not; nothing
 * before the page has said.
 */
export function storageLine(persisted: boolean | null | undefined): string | null {
    if (persisted === true) return 'сховище: постійне';
    if (persisted === false) return 'сховище: звичайне';
    return null;
}

/**
 * «СК-56»: «У черзі на планшеті: 3» while the tablet holds scans the server
 * has not taken; «Зняти кіоск» is refused while it does.
 */
export function tabletOutboxLine(tablet: StationTablet): string | null {
    const waiting = tablet.outbox ?? 0;
    return waiting > 0 ? `У черзі на планшеті: ${waiting}` : null;
}

/** «СК-20»: how far a page's clock may be off before «Пристрої» says so. */
export const DRIFT_SAID_AFTER_SECONDS = 120;

/**
 * «СК-20»: «годинник розходиться з сервером на N хв» for a page whose clock
 * is more than two minutes off. The server stores a scan at the page's own
 * time, so a wrong clock moves scans in time, and nothing else shows it.
 */
export function driftLine(page: StationPage): string | null {
    const drift = Math.abs(page.clock_drift_seconds ?? 0);
    if (drift <= DRIFT_SAID_AFTER_SECONDS) return null;
    return `годинник розходиться з сервером на ${Math.round(drift / 60)} хв`;
}

/** «Т-6a»: said instead of the two numbers when Redis cannot count them. */
export const TOUCHES_UNAVAILABLE = 'Redis недоступний';

/**
 * «Т-6a»: the device's table today — touches on its screen and opens from a
 * phone. Zeros are said: on this line a zero is the pilot's answer (nobody
 * touched the screen), not an empty state.
 */
export function touchesLine(today: TouchesToday): string {
    if (!today.available) {
        return `Дотиків за зміну: - · з телефона: - (${TOUCHES_UNAVAILABLE})`;
    }
    return `Дотиків за зміну: ${today.touches} · з телефона: ${today.phone_opens}`;
}

/** «Дотики за 14 днів»: the days the table shows. */
export const TOUCH_DAYS = 14;
const WEEKDAY = ['нд', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'] as const;

/** «2026-10-18» → «18.10, нд»: the Kyiv day the server counted, as the floor writes it. */
export function dayLabel(day: string): string {
    const [y, m, d] = day.split('-').map(Number);
    if (!y || !m || !d) return day;
    const weekday = WEEKDAY[new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
    return `${String(d).padStart(2, '0')}.${String(m).padStart(2, '0')}, ${weekday}`;
}

/** The phone-width test the bottom sheet is chosen by. */
export const isPhoneWidth = (): boolean =>
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(max-width: 767px)').matches;

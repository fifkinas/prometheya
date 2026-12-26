import type { StaffMember } from '@/api/admin.api';
import type { ActionLog, LiveAttendanceRow, ShiftLiveStatus } from '@/api/director.api';
import type { DoorDay } from '@/api/door.api';
import type { PersonnelBoard } from '@/api/personnel.api';
import type { HallItem, WorkplaceWithBinding, ZoneColor } from '@/api/production.api';
import {
    ABSENCE_REASONS,
    DEFAULT_ABSENCE_REASON,
    resolveAttendanceStatus,
} from '@/features/control-panel/sections/director.utils';
import { LETTER_WORDS, drawingOrder, zoneAt } from '@/features/hall/hallCodes';
import { orderTables } from '@/features/hall/tableOrder';
import { hasStarted } from '@/lib/date';
import { plural } from '@/lib/plural';
import { compareWorkers } from '@/lib/roles';

import { listOf } from './listOf';

/**
 * «Р-27», pass 3b: the arithmetic of «Огляд» and «Хто де сидить». No React,
 * so every rule the two screens apply is a function a test can call — and
 * the hall line on «Огляд» and the header of «Хто де сидить» are one count,
 * not two that may drift.
 */

// =============================================================== the people

export interface ReasonCount {
    id: string;
    label: string;
    count: number;
}

export interface PeopleToday {
    /** Who the roster expects a mark for — the roster's own rule. */
    listed: number;
    present: number;
    absent: number;
    unmarked: number;
    /** The four reasons, in the dictionary's order, zeros included. */
    reasons: ReasonCount[];
}

/**
 * The day in four counts, from the same roster rule `RosterPanel` applies:
 * hidden cards, the order partner, a hire who has not started and the viewer
 * (unless the switch lets them mark themselves) are nobody's to mark.
 */
export function peopleToday(
    workers: readonly StaffMember[],
    attendance: readonly LiveAttendanceRow[],
    day: string,
    viewerCode: string | null,
): PeopleToday {
    const byId = new Map(listOf(attendance).map((row) => [row.worker_id, row]));
    const roster = listOf(workers).filter(
        (w) =>
            !w.is_hidden &&
            !w.is_external &&
            hasStarted(w.starts_on, day) &&
            (Boolean(w.can_mark_self) || w.unique_code !== viewerCode),
    );
    const reasons = new Map<string, number>(ABSENCE_REASONS.map((r) => [r.id, 0]));
    let present = 0;
    let absent = 0;
    let unmarked = 0;
    for (const worker of roster) {
        const status = resolveAttendanceStatus(byId.get(worker.id));
        if (status.kind === 'present') present += 1;
        else if (status.kind === 'unmarked') unmarked += 1;
        else {
            absent += 1;
            const reason = status.mark?.absence_reason || DEFAULT_ABSENCE_REASON;
            reasons.set(reason, (reasons.get(reason) ?? 0) + 1);
        }
    }
    return {
        listed: roster.length,
        present,
        absent,
        unmarked,
        reasons: ABSENCE_REASONS.map((r) => ({
            id: r.id,
            label: r.label,
            count: reasons.get(r.id) ?? 0,
        })),
    };
}

// ============================================================== the foremen

export type Tone = 'ok' | 'warn' | 'muted';

export interface ForemanRow {
    id: number;
    name: string;
    chip: string;
    tone: Tone;
    /** «здано 12:05 · 7 людей», «збережено 12:31»; null when there is nothing to say. */
    detail: string | null;
    /**
     * The roster's `photo_version` (P-222): null without a photograph, and
     * null for a foreman the viewer's roster does not carry, who then keeps
     * the initials.
     */
    photoVersion: number | null;
    /** The viewer's roster carries this foreman, so the row may open the person. */
    inRoster: boolean;
}

const people = (n: number) => `${String(n)} ${plural(n, 'людина', 'людини', 'людей')}`;

/**
 * One row per foreman on the board. The count of people is said only for a
 * handed-in shift: the board reads submitted statements, so a draft's count
 * would be a zero the foreman has not written yet.
 */
export function foremanRows(
    shifts: readonly ShiftLiveStatus[],
    attendance: readonly LiveAttendanceRow[],
    workers: readonly StaffMember[],
): ForemanRow[] {
    const byId = new Map(listOf(workers).map((w) => [w.id, w]));
    const sortable = (shift: ShiftLiveStatus) => ({
        id: shift.foreman_id,
        full_name: shift.foreman_name,
        spec_order: byId.get(shift.foreman_id)?.spec_order,
    });
    return [...listOf(shifts)]
        .sort((a, b) => compareWorkers(sortable(a), sortable(b)))
        .map((shift) => {
            const member = byId.get(shift.foreman_id);
            const who = {
                id: shift.foreman_id,
                name: shift.foreman_name,
                photoVersion: member?.photo_version ?? null,
                inRoster: member !== undefined,
            };
            const marked = listOf(attendance).filter((row) =>
                listOf(row.marks).some((m) => m.foreman === shift.foreman_name),
            ).length;
            const handed = shift.submitted_at && shift.submitted_at !== '-';
            const crew = marked > 0 ? ` · ${people(marked)}` : '';
            switch (shift.status) {
                case 'exported':
                    return {
                        ...who,
                        chip: 'Вивантажена',
                        tone: 'ok' as const,
                        detail: handed
                            ? `здано ${shift.submitted_at}${crew}`
                            : crew.slice(3) || null,
                    };
                case 'closed':
                    return {
                        ...who,
                        chip: 'Закрита',
                        tone: 'ok' as const,
                        detail: handed
                            ? `здано ${shift.submitted_at}${crew}`
                            : crew.slice(3) || null,
                    };
                case 'draft':
                    return {
                        ...who,
                        chip: 'Чернетка',
                        tone: 'warn' as const,
                        detail:
                            shift.last_activity && shift.last_activity !== '-'
                                ? `збережено ${shift.last_activity}`
                                : 'відкрита, ще без записів',
                    };
                default:
                    return {
                        ...who,
                        chip: 'Не відкривав',
                        tone: 'muted' as const,
                        detail: null,
                    };
            }
        });
}

// ================================================================= the hall

export type SeatState = 'seated' | 'expected' | 'free' | 'off';

export interface HallSeat {
    tableId: number;
    label: string;
    kind: string | null;
    state: SeatState;
    /** The sitter, or for an expected table the person planned there; no id for a masked sitter. */
    worker: { id: number | null; name: string } | null;
}

export interface HallZone {
    key: string;
    name: string;
    color: ZoneColor;
    seats: HallSeat[];
    seated: number;
    /** Tables that are on: what «2 з 4» counts against. */
    active: number;
}

export interface ExpectedPerson {
    workerId: number;
    name: string;
    table: string;
    /** The first pass through the door today, ISO; null when none. */
    doorAt: string | null;
}

export interface HallLive {
    zones: HallZone[];
    seated: number;
    free: number;
    /** Null when the day's plan could not be read (no rank, or no answer). */
    expected: ExpectedPerson[] | null;
    /** Seated people by the table's station kind — «за столами» on the stages. */
    seatedByKind: Record<string, number>;
    /** The door told something today — a person or a stranger passed. */
    doorConnected: boolean;
}

const NO_ZONE = 'none';

/** A zone's name: its own label, else the word its letter stands for. */
export function zoneName(zone: HallItem): string {
    const label = zone.payload.label?.trim();
    if (label) return label;
    const letter = zone.payload.letter ?? '';
    return LETTER_WORDS[letter] ?? 'Зона';
}

/** The door answered with something today; an unconfigured terminal answers nothing. */
export const doorHasEvents = (door: DoorDay | null | undefined): boolean =>
    !!door &&
    (listOf(door.rows).some((row) => row.presence !== null) || listOf(door.unknown).length > 0);

/**
 * Who sits where, from three reads: the drawing (zones), the tables with
 * their open bindings, and today's plan. A planned person who sits at any
 * table is not expected, wherever the plan put him; a table is «чекаємо» only
 * while it is empty and somebody planned there has not sat down anywhere.
 */
export function computeHall(
    items: readonly HallItem[],
    workplaces: readonly WorkplaceWithBinding[],
    plan: PersonnelBoard | null,
    door: DoorDay | null,
    workers: readonly StaffMember[],
): HallLive {
    items = listOf(items);
    workplaces = listOf(workplaces);
    const names = new Map(listOf(workers).map((w) => [w.id, w.full_name]));
    // A masked sitter has no id to match («Ж-15c»). No planned person is lost by
    // it: the plan and the names of the hidden open at the same rank, so a
    // reader who gets a null here has no plan to compare with.
    const seatedIds = new Set(
        workplaces.flatMap((w) =>
            w.binding && w.binding.worker_id !== null ? [w.binding.worker_id] : [],
        ),
    );
    const doorAt = new Map(
        listOf(door?.rows).flatMap((row) =>
            row.presence ? [[row.worker_id, row.presence.first_in] as const] : [],
        ),
    );

    // The plan: who is expected at which table, first table wins.
    const expectedAt = new Map<number, number[]>();
    const expected: ExpectedPerson[] = [];
    const counted = new Set<number>();
    const tableLabel = new Map(workplaces.map((w) => [w.id, w.label_uk]));
    for (const item of listOf(plan?.items)) {
        const tableId = item.payload.workplace_id;
        if (item.kind !== 'workplace' || typeof tableId !== 'number') continue;
        for (const person of listOf(item.payload.people)) {
            if (seatedIds.has(person) || counted.has(person)) continue;
            counted.add(person);
            expectedAt.set(tableId, [...(expectedAt.get(tableId) ?? []), person]);
            expected.push({
                workerId: person,
                name: names.get(person) ?? item.payload.name_copy ?? 'Картку видалено',
                table: tableLabel.get(tableId) ?? '',
                doorAt: doorAt.get(person) ?? null,
            });
        }
    }

    const zones = drawingOrder(items).filter((item) => item.kind === 'zone');
    const placed = new Map<number, HallItem>();
    for (const item of items) {
        if (item.kind === 'workplace' && typeof item.payload.workplace_id === 'number') {
            placed.set(item.payload.workplace_id, item);
        }
    }
    const zoneOf = (tableId: number): HallItem | null => {
        const box = placed.get(tableId);
        return box ? zoneAt(zones, box.x + box.w / 2, box.y + box.h / 2) : null;
    };

    const groups = new Map<string, HallZone>();
    const order: { key: string; x: number; y: number }[] = [];
    const seatedByKind: Record<string, number> = {};
    let seated = 0;
    let free = 0;
    // «Я-19» D5: the scheme's order, the twin of the server's `core.table_order`.
    const sortedTables = orderTables(workplaces, items);
    for (const table of sortedTables) {
        const zone = zoneOf(table.id);
        const key = zone?.id ?? NO_ZONE;
        let group = groups.get(key);
        if (!group) {
            group = {
                key,
                name: zone ? zoneName(zone) : 'Поза зонами плану',
                color: zone?.payload.color ?? 'graphite',
                seats: [],
                seated: 0,
                active: 0,
            };
            groups.set(key, group);
            order.push({ key, x: zone?.x ?? Infinity, y: zone?.y ?? Infinity });
        }
        const waiting = expectedAt.get(table.id)?.[0];
        let seat: HallSeat;
        if (table.binding) {
            seat = {
                tableId: table.id,
                label: table.label_uk,
                kind: table.station_kind,
                state: 'seated',
                worker: { id: table.binding.worker_id, name: table.binding.full_name },
            };
            seated += 1;
            group.seated += 1;
            const kind = table.station_kind ?? 'none';
            seatedByKind[kind] = (seatedByKind[kind] ?? 0) + 1;
        } else if (!table.is_active) {
            seat = {
                tableId: table.id,
                label: table.label_uk,
                kind: table.station_kind,
                state: 'off',
                worker: null,
            };
        } else if (waiting !== undefined) {
            seat = {
                tableId: table.id,
                label: table.label_uk,
                kind: table.station_kind,
                state: 'expected',
                worker: { id: waiting, name: names.get(waiting) ?? '' },
            };
        } else {
            seat = {
                tableId: table.id,
                label: table.label_uk,
                kind: table.station_kind,
                state: 'free',
                worker: null,
            };
            free += 1;
        }
        if (table.is_active || table.binding) group.active += 1;
        group.seats.push(seat);
    }
    // The floor's reading order: top to bottom, then left to right.
    order.sort((a, b) => a.y - b.y || a.x - b.x);

    const byWorker = new Map(workers.map((w) => [w.id, w]));
    const sortable = (p: ExpectedPerson) => ({
        id: p.workerId,
        full_name: p.name,
        spec_order: byWorker.get(p.workerId)?.spec_order,
    });
    return {
        zones: order.flatMap(({ key }) => groups.get(key) ?? []),
        seated,
        free,
        expected: plan ? expected.sort((a, b) => compareWorkers(sortable(a), sortable(b))) : null,
        seatedByKind,
        doorConnected: doorHasEvents(door),
    };
}

/** «Савчук А.»: the name a seat has room for. */
export const seatName = (fullName: string): string => {
    const [surname, first] = fullName.trim().split(/\s+/);
    if (!surname) return '';
    return first ? `${surname} ${first.charAt(0)}.` : surname;
};

/** The two letters inside a face with no photograph. */
export const initialsOf = (fullName: string): string =>
    fullName
        .trim()
        .split(/\s+/)
        .slice(0, 2)
        .map((part) => part.charAt(0))
        .join('')
        .toUpperCase();

// =========================================================== the seat events

export interface SeatEvent {
    /** ISO, for the order and the clock. */
    at: string;
    who: string;
    text: string;
    source: 'seat' | 'journal' | 'door';
}

const SEAT_LINES = ['Посадив', 'Звільнив стіл'];

/**
 * «Останні події»: who sat down (the open bindings of today), what a foreman
 * did with a seat (the journal's own lines, never reworded), who came through
 * the door. A seat a foreman gave is said once — by the journal, which names
 * who gave it.
 */
export function seatEvents(
    workplaces: readonly WorkplaceWithBinding[],
    logs: readonly ActionLog[],
    door: DoorDay | null,
    day: string,
    limit = 5,
): SeatEvent[] {
    const today = (iso: string | null | undefined): iso is string => !!iso && iso.startsWith(day);
    const journal: SeatEvent[] = listOf(logs)
        .filter((log) => today(log.at) && SEAT_LINES.some((word) => log.desc.startsWith(word)))
        .map((log) => ({
            at: log.at ?? '',
            who: log.admin,
            text: log.desc,
            source: 'journal',
        }));
    const seats: SeatEvent[] = listOf(workplaces)
        .filter((w) => w.binding && today(w.binding.bound_at))
        .filter(
            (w) =>
                !journal.some(
                    (line) =>
                        line.text.startsWith('Посадив') &&
                        line.text.includes(`«${w.binding?.full_name ?? ''}»`) &&
                        line.text.includes(`«${w.label_uk}»`),
                ),
        )
        .map((w) => ({
            at: w.binding?.bound_at ?? '',
            who: w.binding?.full_name ?? '',
            text: `за столом «${w.label_uk}»`,
            source: 'seat',
        }));
    const passes: SeatEvent[] = listOf(door?.rows)
        .filter((row) => today(row.presence?.first_in))
        .map((row) => ({
            at: row.presence?.first_in ?? '',
            who: row.full_name,
            // Impersonal: nothing in the data says whether a name is a man's or a woman's.
            text: 'через прохідну',
            source: 'door',
        }));
    return [...journal, ...seats, ...passes]
        .sort((a, b) => Date.parse(b.at) - Date.parse(a.at))
        .slice(0, limit);
}

/** Where the hall is entered, and the words that name it on the plan. */
export interface Entrance {
    /** The door's middle, in plan units. */
    x: number;
    y: number;
    text: string;
}

/**
 * The entrance S7 labels on the plan. A door the constructor named carries
 * its own name; a hall with a single door is entered through it, so that door
 * reads «вхід · прохідна» as the approved picture writes it. Several unnamed
 * doors name no entrance: which one it is cannot be told from the drawing,
 * and a guess on the plan would be a wrong fact.
 */
export function entranceOf(items: readonly HallItem[]): Entrance | null {
    const doors = listOf(items).filter((item) => item.kind === 'door');
    const named = doors.find((door) => door.payload.label?.trim());
    const door = named ?? (doors.length === 1 ? doors[0] : undefined);
    if (!door) return null;
    return {
        x: door.x + door.w / 2,
        y: door.y + door.h / 2,
        text: named?.payload.label?.trim() ?? 'вхід · прохідна',
    };
}

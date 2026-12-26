import type { StaffMember } from '@/api/admin.api';
import type { ChangesList } from '@/api/changes.api';
import type {
    ActionLog,
    LiveAttendanceMark,
    LiveAttendanceRow,
    ShiftLiveStatus,
} from '@/api/director.api';
import type { DoorDay } from '@/api/door.api';
import type { Order } from '@/api/orders.api';
import type { PersonnelBoard } from '@/api/personnel.api';
import type {
    HallDocument,
    HallItem,
    StationKind,
    WorkplaceWithBinding,
} from '@/api/production.api';
import type { ProductionToday, QualityToday } from '@/api/overview.api';

/**
 * «Р-27», pass 3b: one plant's day, for the overview's tests and the fit spec.
 *
 * Invented people with ordinary Ukrainian surnames, none of them a person on
 * the plant. Everything is written relative to `day`, so a test can pass
 * today's date and the fit spec the day the approved picture was drawn on.
 *
 * The shape: four zones (assembly, welding, soldering, packing) of 4 + 6 + 8
 * + 4 tables; fourteen people seated; three tables planned for somebody who
 * has not sat down (two of them came through the door); one person planned at
 * a table while he sits at another, so his planned table is free and he is
 * not expected.
 */

interface Person {
    id: number;
    name: string;
    spec: string;
    order: number;
    code: string;
}

const P = (id: number, name: string, spec: string, order: number): Person => ({
    id,
    name,
    spec,
    order,
    code: String(1000 + id),
});

export const VIEWER_ID = 1;

export const PEOPLE: readonly Person[] = [
    P(1, 'Гончар Світлана Петрівна', 'director', 1),
    P(2, 'Бондар Василь Іванович', 'sub_admin', 3),
    P(3, 'Мельник Ірина Олегівна', 'sub_admin', 3),
    P(4, 'Петренко Руслан Миколайович', 'sub_admin', 3),
    P(11, 'Савчук Андрій', 'assembler', 10),
    P(12, 'Шевчук Лілія', 'assembler', 10),
    P(13, 'Ткачук Роман', 'assembler', 10),
    P(14, 'Лисенко Оксана', 'assembler', 10),
    P(21, 'Бондаренко Ігор', 'welder', 8),
    P(22, 'Олійник Дмитро', 'welder', 8),
    P(23, 'Гнатюк Ростислав', 'welder', 8),
    P(24, 'Кравець Максим', 'welder', 8),
    P(25, 'Федоренко Сергій', 'welder', 8),
    P(26, 'Руденко Віктор', 'welder', 8),
    P(31, 'Мороз Катерина', 'solderer', 7),
    P(32, 'Савченко Денис', 'solderer', 7),
    P(33, 'Ковальчук Олег', 'solderer', 7),
    P(34, 'Павленко Юлія', 'solderer', 7),
    P(35, 'Мельничук Олена', 'solderer', 7),
    P(36, 'Яковенко Денис', 'solderer', 7),
    P(37, 'Сидоренко Ганна', 'solderer', 7),
    P(38, 'Кузьменко Тарас', 'solderer', 7),
    P(41, 'Гуменюк Наталія', 'packer', 11),
    P(42, 'Литвин Артем', 'packer', 11),
    P(43, 'Бойко Тарас', 'packer', 11),
    P(44, 'Зінченко Марина', 'packer', 11),
];

const nameOf = (id: number): string => PEOPLE.find((p) => p.id === id)?.name ?? '';

/** «2026-11-06T07:58:00+02:00»: a Kyiv moment of `day` (November is +02:00). */
export const at = (day: string, clock: string): string => `${day}T${clock}:00+02:00`;

export function staff(): StaffMember[] {
    return PEOPLE.map((p) => ({
        id: p.id,
        unique_code: p.code,
        full_name: p.name,
        specialization: p.spec,
        system_role: p.order <= 3 ? 'sub_admin' : 'worker',
        is_hidden: false,
        today_total: 0,
        today_output: 0,
        spec_order: p.order,
        can_mark_self: false,
    }));
}

// ------------------------------------------------------------------ the hall

interface TableSpec {
    id: number;
    code: string;
    label: string;
    kind: StationKind | null;
}

const ZONES = [
    { letter: 'a', label: 'Збірка', color: 'amber', x: 40, y: 80, count: 4, kind: 'assembly' },
    { letter: 'w', label: 'Зварка', color: 'sky', x: 520, y: 80, count: 6, kind: 'welding' },
    { letter: 's', label: 'Пайка', color: 'coral', x: 40, y: 400, count: 8, kind: 'soldering' },
    { letter: 'p', label: 'Пакування', color: 'mint', x: 520, y: 400, count: 4, kind: 'testing' },
] as const;

export const TABLES: readonly TableSpec[] = ZONES.flatMap((zone, z) =>
    Array.from({ length: zone.count }, (_, i) => ({
        id: z * 10 + i + 1,
        code: `${zone.letter}1_${String(i)}`,
        label: `${zone.label} 1_${String(i)}`,
        kind: zone.kind,
    })),
);

const tableId = (code: string): number => TABLES.find((t) => t.code === code)?.id ?? 0;

/** Who sits where now: table code → worker id, and since when. */
const SEATS: readonly [string, number, string][] = [
    ['a1_0', 11, '07:52'],
    ['a1_2', 12, '07:55'],
    ['w1_0', 21, '07:49'],
    ['w1_1', 22, '07:51'],
    ['w1_2', 23, '07:58'],
    ['w1_4', 25, '08:03'],
    ['s1_0', 31, '12:01'],
    ['s1_2', 33, '07:50'],
    ['s1_3', 34, '07:56'],
    ['s1_4', 35, '07:57'],
    ['s1_6', 36, '11:47'],
    ['p1_0', 41, '08:05'],
    ['p1_1', 42, '08:06'],
    ['p1_2', 43, '12:36'],
];

/** The day's plan: table code → who is planned there. */
const PLAN: readonly [string, number][] = [
    ['a1_0', 11],
    ['a1_1', 13],
    ['a1_2', 12],
    ['w1_0', 21],
    ['w1_3', 24],
    ['s1_1', 32],
    // Planned at 1_5, sitting at 1_6: 1_5 is free and he is not expected.
    ['s1_5', 36],
    ['p1_2', 43],
];

export function hallItems(): HallItem[] {
    const items: HallItem[] = [
        {
            id: 'room-1',
            kind: 'room',
            x: 0,
            y: 0,
            w: 960,
            h: 760,
            z: 0,
            payload: { label: 'Зал 1', material: 'brick' },
        },
        {
            id: 'wall-glass',
            kind: 'wall',
            x: 300,
            y: 0,
            w: 400,
            h: 0,
            z: 1,
            payload: { material: 'glass', thickness: 'thick' },
        },
        {
            id: 'wall-part',
            kind: 'wall',
            x: 0,
            y: 380,
            w: 400,
            h: 0,
            z: 1,
            payload: { material: 'partition', thickness: 'thin' },
        },
        {
            id: 'door-1',
            kind: 'door',
            x: 60,
            y: 760,
            w: 80,
            h: 0,
            z: 2,
            payload: { swing: 'left' },
        },
    ];
    ZONES.forEach((zone, z) => {
        items.push({
            id: `zone-${zone.letter}`,
            kind: 'zone',
            x: zone.x,
            y: zone.y,
            w: 400,
            h: 280,
            z: 3,
            payload: { label: zone.label, letter: zone.letter, color: zone.color },
        });
        for (let i = 0; i < zone.count; i += 1) {
            const table = TABLES.find((t) => t.code === `${zone.letter}1_${String(i)}`);
            if (!table) continue;
            items.push({
                id: `wp-${table.code}`,
                kind: 'workplace',
                x: zone.x + 20 + (i % 4) * 95,
                y: zone.y + 60 + Math.floor(i / 4) * 100,
                w: 80,
                h: 40,
                z: 4 + z,
                payload: { workplace_id: table.id, label_uk: table.label },
            });
        }
    });
    return items;
}

export function hall(): HallDocument {
    return {
        key: 'hall',
        version: 7,
        items: hallItems(),
        updated_by_name: 'Гончар Світлана Петрівна',
        updated_at: '2026-10-20T10:00:00+03:00',
    };
}

export function workplaces(day: string): WorkplaceWithBinding[] {
    return TABLES.map((table) => {
        const seat = SEATS.find(([code]) => code === table.code);
        return {
            id: table.id,
            code: table.code,
            station_kind: table.kind,
            label_uk: table.label,
            is_active: true,
            first_on_at: null,
            can_delete: false,
            allowed_posts: null,
            binding: seat
                ? {
                      seat_id: 1000 + seat[1],
                      worker_id: seat[1],
                      full_name: nameOf(seat[1]),
                      post_label: null,
                      photo_version: null,
                      bound_at: at(day, seat[2]),
                  }
                : null,
            printer_id: null,
            printer_label: null,
        };
    });
}

export function board(day: string): PersonnelBoard {
    return {
        key: `personnel_${day.replaceAll('-', '_')}`,
        version: 3,
        items: PLAN.map(([code, worker], i) => ({
            id: `plan-${String(i)}`,
            kind: 'workplace' as const,
            x: 0,
            y: 0,
            w: 80,
            h: 40,
            z: i,
            payload: { workplace_id: tableId(code), people: [worker] },
        })),
        updated_by_name: 'Гончар Світлана Петрівна',
        updated_at: at(day, '07:10'),
        live: Object.fromEntries(
            SEATS.map(([code, worker, since]) => [
                String(tableId(code)),
                { full_name: nameOf(worker), since: at(day, since) },
            ]),
        ),
    };
}

/** The door: everybody seated came in before eight, two of the expected later. */
export function doorDay(day: string): DoorDay {
    const passed = new Map<number, string>([
        ...SEATS.map(([, worker]) => [worker, '07:45'] as const),
        [32, '07:58'],
        [13, '11:20'],
        [2, '07:30'],
        [3, '07:35'],
    ]);
    return {
        day,
        is_today: true,
        unknown: [],
        rows: PEOPLE.map((p) => {
            const first = passed.get(p.id);
            return {
                worker_id: p.id,
                full_name: p.name,
                specialization: p.spec,
                post: p.spec,
                spec_order: p.order,
                mark: null,
                events: first ? [{ at: at(day, first), direction: 'in', device: 'Вхід' }] : [],
                presence: first
                    ? {
                          day,
                          first_in: at(day, first),
                          last_out: null,
                          events_count: 1,
                          span_minutes: null,
                          break_minutes: null,
                          net_minutes: null,
                          status: 'at_work' as const,
                      }
                    : null,
            };
        }),
    };
}

/** The door's day as an unconfigured terminal answers it: people, no events. */
export function doorDayEmpty(day: string): DoorDay {
    const full = doorDay(day);
    return {
        ...full,
        rows: full.rows.map((row) => ({ ...row, presence: null, events: [] })),
    };
}

// --------------------------------------------------------------- the people

export function liveShifts(): ShiftLiveStatus[] {
    return [
        {
            foreman_id: 2,
            foreman_name: nameOf(2),
            shift_id: 501,
            status: 'draft',
            submitted_at: '-',
            last_activity: '12:31',
        },
        {
            foreman_id: 3,
            foreman_name: nameOf(3),
            shift_id: 502,
            status: 'closed',
            submitted_at: '12:05',
            last_activity: '12:05',
        },
        {
            foreman_id: 4,
            foreman_name: nameOf(4),
            shift_id: 503,
            status: 'exported',
            submitted_at: '06:10',
            last_activity: '06:10',
        },
    ];
}

const mark = (
    day: string,
    foreman: number,
    present: boolean,
    reason: string | null = null,
): LiveAttendanceMark => ({
    att_id: 0,
    foreman: nameOf(foreman),
    is_present: present,
    hours: present ? 9 : 0,
    minutes: 0,
    live_hours: present ? 4 : 0,
    live_minutes: present ? 40 : 0,
    absence_reason: reason,
    comment: null,
    marked_at: at(day, '08:15'),
});

export function liveAttendance(day: string): LiveAttendanceRow[] {
    const row = (worker: number, m: LiveAttendanceMark): LiveAttendanceRow => ({
        worker_id: worker,
        worker_name: nameOf(worker),
        specialization: PEOPLE.find((p) => p.id === worker)?.spec ?? '',
        marks: [m],
        has_conflict: false,
    });
    const present = [2, 3, 4, 11, 12, 13, 21, 22, 23, 25, 31, 32, 33, 34, 35, 36, 41, 42, 43];
    // Foreman 3's crew is the assembly and the packing; foreman 4's the rest.
    const foremanOf = (worker: number) => (worker < 20 || worker > 40 ? 3 : 4);
    return [
        ...present.map((w) => row(w, mark(day, foremanOf(w), true))),
        row(14, mark(day, 3, false, 'sick')),
        row(37, mark(day, 4, false, 'sick')),
        row(26, mark(day, 4, false, 'vacation')),
        row(38, mark(day, 4, false, 'truancy')),
    ];
}

// --------------------------------------------------------------- the output

export const productionToday = (): ProductionToday => ({
    assembled: 214,
    welded: 198,
    soldered: 176,
    ready: 152,
});

export const qualityToday = (): QualityToday => ({ good: 276, defect: 5, defect_rate: 1.8 });

const order = (
    id: number,
    customer: string,
    article: string,
    total: number,
    ready: number,
    due: string,
): Order => ({
    id,
    order_number: null,
    status: 'placed',
    customer,
    external_number: null,
    placed_by_name: 'Гончар Світлана Петрівна',
    placed_at: '2026-11-02T09:00:00+02:00',
    due_date: due,
    note: '',
    shipped_at: null,
    shipped_by_name: null,
    cancelled_at: null,
    cancelled_by_name: null,
    cancel_reason: null,
    stock_status: 'ok',
    shortage_note: null,
    shortage_eta: null,
    stock: null,
    items: [
        {
            battery_id: id,
            article,
            display_name: null,
            quantity: total,
            counts: {},
            made: ready,
            ready,
        },
    ],
    total,
    made: ready,
    ready,
    percent: Math.round((ready / total) * 1000) / 10,
});

export function orders(): Order[] {
    return [
        order(418, 'ФОП Гнатюк', 'PRO-8S4P-21700-50S', 200, 164, '2026-11-08'),
        order(421, 'ТОВ «Вольтмаш»', 'PRO-6S3P-21700-EVE50E', 80, 44, '2026-11-12'),
        order(423, 'ФОП Ярмоленко', 'PRO-8S4P-21700-50S', 50, 4, '2026-11-07'),
    ];
}

export function changes(): ChangesList {
    const entry = (stamp: string, section: string, text: string) => ({
        at: stamp,
        kind: 'new',
        section,
        text,
        details: null,
        by: 'Стас, програміст',
    });
    return {
        version: '1.02.20',
        built_at: '2026-11-08T10:00:00+02:00',
        // Read up to the newest: the steady state, with no strip of fresh lines above.
        seen_at: '2026-11-07T18:40:00+02:00',
        kinds: [{ id: 'new', label: 'Нове' }],
        sections: [
            { id: 'shift', label: 'Зміна', panel: true },
            { id: 'main', label: 'Огляд', panel: true },
            { id: 'quality', label: 'Якість', panel: true },
            { id: 'production', label: 'Столи', panel: true },
            { id: 'cabinet', label: 'Телефон', panel: false },
        ],
        entries: [
            entry('2026-11-07T18:40:00+02:00', 'shift', 'Явку можна змінити кільком людям одразу.'),
            entry(
                '2026-11-06T16:05:00+02:00',
                'cabinet',
                'Велика кнопка «Мій бейдж», код на весь екран.',
            ),
            entry(
                '2026-11-06T15:25:00+02:00',
                'main',
                'Зведення дня о 18:00 приходить у Telegram.',
            ),
            entry(
                '2026-11-05T14:21:00+02:00',
                'quality',
                'Сигнал, коли брак на столі вищий за звичайний.',
            ),
            entry(
                '2026-11-05T13:10:00+02:00',
                'production',
                'Стіл без сканів 30 хв - повідомлення бригадиру.',
            ),
            entry(
                '2026-11-04T11:00:00+02:00',
                'main',
                'Нововведення видно в кожному розділі панелі.',
            ),
            entry('2026-11-03T10:00:00+02:00', 'quality', 'Причини браку можна редагувати.'),
        ],
    };
}

/** The journal: two seat lines of today, one line about something else, one of yesterday. */
export function actionLogs(day: string): ActionLog[] {
    const line = (id: number, clock: string, desc: string, admin = nameOf(3)): ActionLog => ({
        id,
        admin,
        action: 'Виробництво',
        desc,
        time: `${day.slice(8, 10)}.${day.slice(5, 7)} ${clock}`,
        at: at(day, clock),
    });
    return [
        line(905, '12:36', 'Посадив «Бойко Тарас» (№1043) за стіл «Пакування 1_2»'),
        line(904, '12:02', 'Звільнив стіл «Пайка 1_1»: Мороз Катерина'),
        { ...line(903, '11:00', 'Змінив норму батареї PRO-8S4P'), action: 'Батареї' },
        {
            ...line(880, '17:10', 'Звільнив стіл «Зварка 1_0»: Бондаренко Ігор'),
            at: '2026-01-01T17:10:00+02:00',
        },
    ];
}

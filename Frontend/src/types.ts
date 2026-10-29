export type ServerMessage =
    | { type: 'ping' }
    | { type: 'new_qr'; session_id: string }
    // print_token: the print grant issued by this QR scan. Without it the server
    // refuses to print -- /ws used to accept any payroll number from anyone.
    | {
          type: 'auth_success';
          worker_id: string;
          worker_full_name: string;
          today_prints?: Record<string, number>;
          print_token?: string;
          /**
           * The sticker series this person's post suggests («Р-13»).
           *
           * Set, the tablet opens on the run length; null or absent, it asks
           * «Хто ви сьогодні?» as it always did — a packer's post says nothing
           * about a welding or a soldering label, and a guessed series is a
           * wasted sticker. Optional so a tablet running yesterday's bundle
           * against today's server keeps working, and the reverse.
           */
          print_role?: 'welder' | 'solderer' | null;
      }
    | { type: 'print_processing'; message: string }
    | { type: 'print_success'; message: string }
    | { type: 'print_error'; message: string }
    // This device is on the factory LAN but is not one of the plant's tablets:
    // it holds no kiosk cookie, so it gets no QR and prints nothing.
    | { type: 'kiosk_locked' };

// Application steps updated (AMOUNT_INPUT is used instead of AMOUNT_SELECT)
export type AppStep =
    'KIOSK_LOCKED' | 'QR_SCAN' | 'ROLE_SELECT' | 'AMOUNT_INPUT' | 'PRINTING' | 'RESULT';

// Added 'assembler' ('Збірка') for full compatibility
export type Role = 'solderer' | 'welder' | 'assembler' | null;

// MODERN PATTERN: build an array of the real values (this survives into JS)
export const TASK_TYPES = ['Паяння', 'Зварювання', 'Збірка'] as const;

// Derive the type from the array: 'Паяння' | 'Зварювання' | 'Збірка' (erased at build time)
export type TaskType = (typeof TASK_TYPES)[number];

export interface WorkerInfo {
    id: number;
    unique_code: string;
    full_name: string;
    system_role: string;
    // The server always sends the key and uses null for "none" — `| null`
    // matches the wire, optionality is kept for locally-built fixtures.
    specialization?: string | null;
    is_hidden?: boolean;
    // Roster sort rank from the director's drag-order of «Довідник посад»
    // (backend spec_order). Missing → sort last (UNORDERED_SPEC).
    // `| undefined` spelled out, like photo_version below: under
    // exactOptionalPropertyTypes a bare `?: number` refuses the
    // `number | undefined` that zod's `.optional()` produces.
    spec_order?: number | undefined;
    /**
     * Does this person's presence get ticked by somebody, or is it simply
     * known? Computed on the backend from `management_roles()` — both the
     * bundle and the post, because the two drift — never from a list kept
     * here: a management post a director invents this morning has to count
     * too, and a hardcoded array can only ever know the ones that shipped.
     */
    is_management?: boolean | undefined;
    /**
     * Which photograph is current, or null/absent for somebody without one.
     * The number only — the image is fetched separately by the `<img>` tag,
     * and this roster is refetched on every mark any foreman makes.
     */
    photo_version?: number | null | undefined;
    /**
     * Which of the two sticker series this person's post suggests, or
     * null/absent when it suggests none («Л-1»). A starting value for the
     * print picker and never a rule: whoever is printing knows which bench
     * this person stood at this morning, and the post does not.
     */
    print_role?: string | null | undefined;
    /**
     * The post's group on its dictionary card («Л-2a», 07.10.2026), and the
     * trade the post is part of: the group itself for a trade post, the trade
     * of the posts a trainee post ends in. `tradeGroupOf` reads the trade
     * before its own lists, so a post a director creates lands under its
     * heading without a deploy. Absent is an older server.
     */
    group_code?: string | null | undefined;
    trade_group?: string | null | undefined;
    /**
     * Whether whoever is reading this roster may print for this person
     * («Р-2», owner 20.09.2026). False is a row the print route would refuse:
     * the roster itself is the attendance list, which carries management so
     * that somebody can mark the director's day. Absent is an older server and
     * means nothing is known, so the row stays.
     */
    can_print_for?: boolean | null | undefined;
    /**
     * «3 з 5» beside a trainee («Э-4»): the counted days of the current stage
     * and its length, by the night's own count. Null off a trainee post,
     * absent from an older server.
     */
    trial_days?: number | null | undefined;
    trial_required?: number | null | undefined;
}

export interface OrderInfo {
    id: number;
    order_number: string;
    description?: string | null;
}

export type TimePeriod = 'MORNING' | 'AFTERNOON' | 'EVENING';

/**
 * The three halves of a shift as the foreman's tablet names them, in the
 * tablet's order. One list for every screen that shows a `time_period`, so
 * the tablet's switch and the control panel's drilldown cannot name a half
 * two ways.
 */
export const TIME_PERIODS = [
    { id: 'MORNING', label: 'Ранок' },
    { id: 'AFTERNOON', label: 'День' },
    { id: 'EVENING', label: 'Вечір' },
] as const satisfies readonly { id: TimePeriod; label: string }[];

/** The word for a `time_period` code; an unknown code comes back as itself. */
export function timePeriodLabel(code: string): string {
    return TIME_PERIODS.find((period) => period.id === code)?.label ?? code;
}

export interface WorkLogItem {
    id?: number; // May be absent until synchronisation
    worker_id: number;

    // order_id replaced with battery_name for smart entry
    battery_name: string;
    order_id?: number; // Left optional for backwards compatibility with older records

    task_type: TaskType;
    amount: number;

    // Interval output and defects
    time_period: TimePeriod;
    is_defect?: boolean;

    /**
     * What went wrong and where it was caught. Both optional by owner decision
     * (18.08.2026): the amount is the only thing a foreman must supply, and a
     * required dropdown would be answered with whatever sits at the top of it.
     * Only ever set on a defect row — the server refuses the combination
     * otherwise, and so does the database.
     */
    defect_reason?: string | null;
    defect_stage?: string | null;
}

/** One pickable scrap reason from the director's dictionary. */
export interface DefectReason {
    id: number;
    code: string;
}

/** The reasons list and the stage list, as the tablet fetches them together. */
export interface DefectOptions {
    reasons: DefectReason[];
    stages: string[];
}

/**
 * Attendance exactly as the server returns it (snake_case), unlike AttendanceRecord,
 * which is the shape the foreman panel keeps it in.
 */
export interface ServerAttendance {
    id?: number;
    worker_id: number;
    is_present: boolean;
    hours: number | string;
    minutes?: number;
    absence_reason?: string | null;
    /** The foreman's note on the mark — null when none. */
    comment?: string | null;
    /**
     * When the director locked the mark with «Перезаписати явку».
     *
     * A locked row is read-only on the tablet and wins the merge outright — it
     * is the one exception to the rule that the smallest figure always wins.
     */
    locked_at?: string | null;
}

/** Another foreman's note on a worker, shown read-only in the comment modal. */
export interface OtherForemanComment {
    worker_id: number;
    foreman_name: string;
    comment: string;
}

/**
 * What another foreman handed in about a person on the same date («Р-23»).
 *
 * Closed and exported shifts only — a draft is not a claim yet. The tablet
 * compares it with its own unsaved draft and says so on the row.
 */
export interface OtherForemanMark {
    worker_id: number;
    foreman_name: string;
    shift_status: 'closed' | 'exported';
    is_present: boolean;
    hours: number;
    minutes: number;
    absence_reason: string | null;
}

/**
 * The response of GET /foreman/shift/current.
 *
 * There are two different status fields here and they must not be confused:
 * `status` means "the request succeeded", while `shift_status` is the state of
 * the shift itself. The foreman panel read shift_status and the output tab read
 * status; while everything was `any`, nothing warned about it.
 */
export interface CurrentShift {
    status: string;
    shift_id: number | null;
    shift_status: 'draft' | 'closed' | 'exported';
    /** When the shift was handed in, so the panel can say «здана о 07:16». */
    submitted_at?: string | null;
    attendances?: ServerAttendance[];
    /** Notes other foremen left on the same date — «Усі, хто відмічає» see them. */
    others_comments?: OtherForemanComment[];
    /** What the other foremen of the date handed in («Р-23»). */
    others_marks?: OtherForemanMark[];
    work_logs?: WorkLogItem[];
}

/**
 * The body of POST /foreman/sync-shift -- and also what sits in the IndexedDB
 * queue when the tablet is working without a network.
 */
export interface SyncShiftPayload {
    shift_date: string;
    foreman_code: string;
    attendances: {
        worker_id: number;
        is_present: boolean;
        hours: number;
        minutes: number;
        absence_reason: string | null;
        /** Carried so an offline replay does not erase the foreman's own note. */
        comment?: string | null;
    }[];
    work_logs: WorkLogItem[];
}

/** A battery from the catalogue, in a shape suitable for a dropdown. */
export interface BatteryOption {
    id: string;
    name: string;
    norm: number;
    weight?: string | null;
    /**
     * The maker of the cell this card is built on, and the cell's own code.
     *
     * What the picker's brand chips are derived from: they used to be three
     * string literals in the tablet, one matching no card at all. Null is the
     * ordinary state for a card named by hand or a cell whose factory nobody
     * has written down — that group is «Інші» and nothing invents a name for it.
     *
     * Optional here and required-nullable in `BatteryOptionSchema`, the same
     * split `weight` already has: the schema states what the server sends, the
     * interface states what a caller must supply.
     */
    manufacturer?: string | null;
    cell_code?: string | null;
    /** «Ж-8»: the colour the picker draws the card in; null is neutral. */
    color?: { bg: string; fg: string } | null | undefined;
}

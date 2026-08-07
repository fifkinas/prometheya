export type ServerMessage =
    | { type: 'ping' }
    | { type: 'new_qr'; session_id: string }
    // print_token: право друку, видане цим скануванням QR. Без нього сервер
    // відхиляє друк — раніше /ws приймав будь-який табельний номер від будь-кого.
    | { type: 'auth_success'; worker_id: string; worker_full_name: string; today_prints?: Record<string, number>; print_token?: string }
    | { type: 'print_processing'; message: string }
    | { type: 'print_success'; message: string }
    | { type: 'print_error'; message: string };

// 🔥 Оновлено кроки додатку (використовується AMOUNT_INPUT замість AMOUNT_SELECT)
export type AppStep = 'QR_SCAN' | 'ROLE_SELECT' | 'AMOUNT_INPUT' | 'PRINTING' | 'RESULT';

// 🔥 Додано 'assembler' (Збірка) для повної сумісності
export type Role = 'solderer' | 'welder' | 'assembler' | null;

// СОВРЕМЕННЫЙ ПАТТЕРН: Создаем массив реальных значений (останется в JS)
export const TASK_TYPES = ['Пайка', 'Сварка', 'Збірка'] as const;

// Автоматически вытягиваем из массива тип: 'Пайка' | 'Сварка' | 'Збірка' (сотрется при сборке)
export type TaskType = typeof TASK_TYPES[number];

export interface WorkerInfo {
    id: number;
    unique_code: string;
    full_name: string;
    system_role: string;
    specialization?: string;
    is_hidden?: boolean;
}

export interface OrderInfo {
    id: number;
    order_number: string;
    description?: string | null;
}

export type TimePeriod = 'MORNING' | 'AFTERNOON' | 'EVENING';

export interface WorkLogItem {
    id?: number; // Може бути відсутнім до синхронізації
    worker_id: number;

    // 🔥 Замінили order_id на battery_name для розумного вводу
    battery_name: string;
    order_id?: number; // Залишено опціональним для зворотної сумісності старих записів

    task_type: TaskType;
    amount: number;

    // 🔥 Інтервальний виробіток та Брак
    time_period: TimePeriod;
    is_defect?: boolean;
}

/**
 * Явка так, як її віддає сервер (snake_case), на відміну від AttendanceRecord —
 * форми, у якій її тримає панель бригадира.
 */
export interface ServerAttendance {
    id?: number;
    worker_id: number;
    is_present: boolean;
    hours: number | string;
    minutes?: number;
    absence_reason?: string | null;
}

/**
 * Відповідь GET /foreman/shift/current.
 *
 * Тут два різні поля стану, і плутати їх не можна: `status` — це «запит
 * успішний», а `shift_status` — стан самої зміни. Панель бригадира читала
 * shift_status, вкладка виробітку — status; поки все було `any`, ніщо про це
 * не попереджало.
 */
export interface CurrentShift {
    status: string;
    shift_id: number | null;
    shift_status: 'draft' | 'closed' | 'exported';
    attendances?: ServerAttendance[];
    work_logs?: WorkLogItem[];
}

/**
 * Тіло POST /foreman/sync-shift — воно ж те, що лежить у черзі IndexedDB,
 * коли планшет працює без мережі.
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
    }[];
    work_logs: WorkLogItem[];
}

/** Батарея з довідника, у вигляді, придатному для випадного списку. */
export interface BatteryOption {
    id: string;
    name: string;
    norm: number;
    weight?: string | null;
}
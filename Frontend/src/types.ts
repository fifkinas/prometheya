export type ServerMessage =
    | { type: 'ping' }
    | { type: 'new_qr'; session_id: string }
    | { type: 'auth_success'; worker_id: string; worker_full_name: string; today_prints?: Record<string, number> }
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

export interface WorkLogItem {
    id?: number; // Може бути відсутнім до синхронізації
    worker_id: number;

    // 🔥 Замінили order_id на battery_name для розумного вводу
    battery_name: string;
    order_id?: number; // Залишено опціональним для зворотної сумісності старих записів

    task_type: TaskType;
    amount: number;

    // 🔥 Інтервальний виробіток та Брак
    time_period: 'MORNING' | 'AFTERNOON' | 'EVENING';
    is_defect?: boolean;
}
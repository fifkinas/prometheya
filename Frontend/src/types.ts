export type ServerMessage =
  | { type: 'ping' }
  | { type: 'new_qr'; session_id: string }
  | { type: 'auth_success'; worker_id: string; worker_full_name: string; today_prints?: Record<string, number> } // 🔥 ДОДАНО ТУТ
  | { type: 'print_processing'; message: string }
  | { type: 'print_success'; message: string }
  | { type: 'print_error'; message: string };

export type AppStep = 'QR_SCAN' | 'ROLE_SELECT' | 'AMOUNT_SELECT' | 'PRINTING' | 'RESULT';
export type Role = 'solderer' | 'welder' | null;

// СОВРЕМЕННЫЙ ПАТТЕРН: Создаем массив реальных значений (останется в JS)
export const TASK_TYPES = ['Пайка', 'Сварка', 'Збірка'] as const;

// Автоматически вытягиваем из массива тип: 'Пайка' | 'Сварка' | 'Збірка' (сотрется при сборке)
export type TaskType = typeof TASK_TYPES[number];

export interface WorkerInfo {
    id: number;
    unique_code: string; // 🔥 ДОДАНО
    full_name: string;
    system_role: string;
    specialization?: string;
}
export interface OrderInfo {
    id: number;
    order_number: string;
    description?: string | null;
}

export interface WorkLogItem {
    id?: number; // Може бути відсутнім до синхронізації
    worker_id: number;
    order_id: number;
    task_type: TaskType;
    amount: number;
    time_period: 'MORNING' | 'AFTERNOON' | 'EVENING'; // 🔥 НОВЕ ПОЛЕ
}
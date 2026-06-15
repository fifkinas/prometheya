export type ServerMessage =
  | { type: 'ping' }
  | { type: 'new_qr'; session_id: string }
  | { type: 'auth_success'; worker_id: string; worker_full_name: string } // <-- ЭТО ВАЖНО!
  | { type: 'print_processing'; message: string }
  | { type: 'print_success'; message: string }
  | { type: 'print_error'; message: string };

export type AppStep = 'QR_SCAN' | 'ROLE_SELECT' | 'AMOUNT_SELECT' | 'PRINTING' | 'RESULT';
export type Role = 'solderer' | 'welder' | null;

export enum TaskType {
    SOLDERING = 'Пайка',
    WELDING = 'Сварка',
    ASSEMBLY = 'Збірка'
}

export interface WorkerInfo {
    id: number;
    full_name: string;
    system_role: string;
}

export interface OrderInfo {
    id: number;
    order_number: string;
    description?: string | null;
}

export interface WorkLogItem {
    worker_id: number;
    order_id: number;
    task_type: TaskType;
    amount: number;
}
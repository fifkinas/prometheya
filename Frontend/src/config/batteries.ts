export interface BatteryConfig {
    id: string;
    name: string;
    norm: number; // Норма виробітку (штук)
}

// ТУТ БУДЕ ТВІЙ СПИСОК БАТАРЕЙ
export const BATTERY_TYPES: BatteryConfig[] = [
    { id: '6s3p', name: '🔋 Батарея 6s3p', norm: 10 },
    { id: '3s9p', name: '🔋 Батарея 3s9p', norm: 5 },
    { id: '7s4p', name: '🔋 Батарея 7s4p', norm: 8 },
    { id: 'custom_1', name: '⚡ Кастомна збірка', norm: 1 }
];
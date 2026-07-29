export interface BatteryConfig {
    id: string;
    name: string;
    norm: number; // Норма виробітку (штук)
    weight?: string; // Орієнтовна вага
}

// 🔋 ПОВНИЙ СПИСОК УСІХ АКТУАЛЬНИХ БАТАРЕЙ
// Формат: PRO-[S]S[P]P-21700-[БРЕНД]-01
export const BATTERY_TYPES: BatteryConfig[] = [
    // --- EVE (cipi) ---
    { id: '2s4p_eve', name: 'PRO-2S4P-21700-EVE50E-01', norm: 10, weight: '---' },
    { id: '3s9p_eve', name: 'PRO-3S9P-21700-EVE50E-01', norm: 5, weight: '1,95 кг' },
    { id: '6s3p_eve', name: 'PRO-6S3P-21700-EVE50E-01', norm: 5, weight: '1,32 кг' },

    // --- SAMSUNG 50S (зелені) ---
    { id: '5s1p_50s', name: 'PRO-5S1P-21700-50S-01', norm: 10, weight: '---' },
    { id: '6s2p_50s', name: 'PRO-6S2P-21700-50S-01', norm: 8, weight: '~ 900 г' },
    { id: '6s3p_50s', name: 'PRO-6S3P-21700-50S-01', norm: 6, weight: '~ 1400 г' },
    { id: '6s4p_50s', name: 'PRO-6S4P-21700-50S-01', norm: 4, weight: '~ 1800 г' },
    { id: '6s5p_50s', name: 'PRO-6S5P-21700-50S-01', norm: 3, weight: '~ 2300 г' },
    { id: '6s6p_50s', name: 'PRO-6S6P-21700-50S-01', norm: 2, weight: '---' },
    { id: '8s2p_50s', name: 'PRO-8S2P-21700-50S-01', norm: 6, weight: '~ 1300 г' },
    { id: '8s3p_50s', name: 'PRO-8S3P-21700-50S-01', norm: 4, weight: '~ 1800 г' },
    { id: '8s4p_50s', name: 'PRO-8S4P-21700-50S-01', norm: 3, weight: '---' },

    // --- MOLICEL ---
    { id: '6s2p_p42a', name: 'PRO-6S2P-21700-P42A-01', norm: 8, weight: '---' },

    // --- КАСТОМ ---
    { id: 'custom_1', name: '⚡ Інша (Кастомна збірка)', norm: 1, weight: '---' }
];
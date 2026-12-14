import { createContext } from 'react';

/**
 * Opens the battery's page («ЗВ-14») from any list of «Замовлення»; absent,
 * an article is plain text.
 */
export const OpenBatteryContext = createContext<((batteryId: number) => void) | null>(null);

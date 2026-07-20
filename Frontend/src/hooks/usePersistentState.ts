import { useState, useEffect } from 'react';

export function usePersistentState<T>(key: string, defaultValue: T): [T, React.Dispatch<React.SetStateAction<T>>] {
    const [state, setState] = useState<T>(() => {
        try {
            const item = window.localStorage.getItem(key);
            if (item === null) return defaultValue;

            try {
                // Пытаемся распарсить как нормальный JSON
                return JSON.parse(item);
            } catch {
                // 🔥 ЕСЛИ КЭШ ОТРАВЛЕН СЫРЫМИ СТРОКАМИ — спасаем ситуацию, не даем упасть
                return item as unknown as T;
            }
        } catch (error) {
            console.error(`Помилка читання з localStorage для ключа ${key}:`, error);
            return defaultValue;
        }
    });

    useEffect(() => {
        try {
            if (state !== undefined) {
                window.localStorage.setItem(key, JSON.stringify(state));
            }
        } catch (error) {
            console.error(`Помилка запису в localStorage для ключа ${key}:`, error);
        }
    }, [key, state]);

    return [state, setState];
}
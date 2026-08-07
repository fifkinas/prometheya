import { useCallback, useEffect, useSyncExternalStore } from 'react';

export type ThemeChoice = 'dark' | 'light' | 'system';
export type ResolvedTheme = 'dark' | 'light';

const STORAGE_KEY = 'prometheya-theme';

/**
 * Тема застосунку.
 *
 * Зберігається поза React (у localStorage + атрибут на <html>), бо її треба
 * застосувати ще ДО першого малювання — інакше на кожному завантаженні
 * блимне темний екран перед світлим. Тому підписка йде через
 * useSyncExternalStore, а не через звичайний стан.
 */

const listeners = new Set<() => void>();

function notify() {
    listeners.forEach((l) => l());
}

export function readStoredChoice(): ThemeChoice {
    try {
        const raw = localStorage.getItem(STORAGE_KEY);
        if (raw === 'dark' || raw === 'light' || raw === 'system') return raw;
    } catch {
        // Приватний режим або заборонене сховище — не привід падати.
    }
    return 'system';
}

export function systemPrefers(): ResolvedTheme {
    if (typeof window === 'undefined' || !window.matchMedia) return 'dark';
    return window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
}

export function resolveTheme(choice: ThemeChoice): ResolvedTheme {
    return choice === 'system' ? systemPrefers() : choice;
}

/**
 * Проставляє тему на <html>. Викликається і з React, і зі скрипта,
 * що виконується до гідрації (див. applyThemeEarly).
 */
export function applyTheme(choice: ThemeChoice, animate = false) {
    const resolved = resolveTheme(choice);
    const root = document.documentElement;

    if (animate) {
        // Плавний перехід вмикаємо лише на час самої зміни, інакше
        // клас висів би завжди й гальмував решту анімацій.
        root.classList.add('theme-transition');
        window.setTimeout(() => root.classList.remove('theme-transition'), 250);
    }

    root.setAttribute('data-theme', resolved);
    root.style.colorScheme = resolved;
}

export function setThemeChoice(choice: ThemeChoice) {
    try {
        localStorage.setItem(STORAGE_KEY, choice);
    } catch {
        // Не змогли зберегти — тема все одно застосується на цю сесію.
    }
    applyTheme(choice, true);
    notify();
}

/** Викликається один раз при старті, до рендеру React. */
export function applyThemeEarly() {
    applyTheme(readStoredChoice(), false);
}

function subscribe(listener: () => void) {
    listeners.add(listener);

    // Якщо вибрано «як у системі» — стежимо за системним перемикачем.
    const mq = window.matchMedia?.('(prefers-color-scheme: light)');
    const onSystemChange = () => {
        if (readStoredChoice() === 'system') {
            applyTheme('system', true);
            notify();
        }
    };
    mq?.addEventListener('change', onSystemChange);

    // Тема, змінена в іншій вкладці, має під'їхати й сюди.
    const onStorage = (e: StorageEvent) => {
        if (e.key === STORAGE_KEY) {
            applyTheme(readStoredChoice(), true);
            notify();
        }
    };
    window.addEventListener('storage', onStorage);

    return () => {
        listeners.delete(listener);
        mq?.removeEventListener('change', onSystemChange);
        window.removeEventListener('storage', onStorage);
    };
}

function getSnapshot(): ThemeChoice {
    return readStoredChoice();
}

export function useTheme() {
    const choice = useSyncExternalStore(subscribe, getSnapshot, () => 'dark' as ThemeChoice);
    const resolved = resolveTheme(choice);

    // Підстраховка: якщо атрибут загубився (наприклад, після HMR).
    useEffect(() => {
        if (document.documentElement.getAttribute('data-theme') !== resolved) {
            applyTheme(choice, false);
        }
    }, [choice, resolved]);

    const setTheme = useCallback((next: ThemeChoice) => setThemeChoice(next), []);

    const toggle = useCallback(() => {
        setThemeChoice(resolveTheme(readStoredChoice()) === 'dark' ? 'light' : 'dark');
    }, []);

    return { choice, resolved, setTheme, toggle };
}

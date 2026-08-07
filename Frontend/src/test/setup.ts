import '@testing-library/jest-dom/vitest';
import { afterEach, vi } from 'vitest';
import { cleanup } from '@testing-library/react';

afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
});

// Не всі тести живуть у jsdom: розбір index.css працює в середовищі node,
// де window немає. Підміняти там нічого не треба — і не можна.
if (typeof window !== 'undefined') {
    // jsdom не реалізує matchMedia, а тема читає його при першому заході,
    // щоб поважати системне налаштування користувача.
    Object.defineProperty(window, 'matchMedia', {
        writable: true,
        value: (query: string) => ({
            matches: false,
            media: query,
            onchange: null,
            addEventListener: () => {},
            removeEventListener: () => {},
            addListener: () => {},
            removeListener: () => {},
            dispatchEvent: () => false,
        }),
    });

    // Modal переносить фокус усередину через requestAnimationFrame; у jsdom
    // він є, але кадру не гарантує — підміняємо на негайний виклик, щоб
    // тести не залежали від таймінгу.
    window.requestAnimationFrame = ((cb: FrameRequestCallback) => {
        cb(0);
        return 0;
    }) as typeof window.requestAnimationFrame;
    window.cancelAnimationFrame = (() => {}) as typeof window.cancelAnimationFrame;
}

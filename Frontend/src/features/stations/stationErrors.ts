import { ApiError } from '@/api/client';

/**
 * What a station says when a request failed (batch «З», 11.09.2026).
 *
 * The server's own sentence whenever it sent one: the station gate, the stage
 * refusals and the printer's answers each name their cause and their repair.
 * Without one, `ApiError` falls back to «API Error: 502» — which is exactly
 * what a Chromium restarted while the backend is still booting gets from
 * nginx, the plan's own scenario for this screen — and English status text is
 * not something to put in front of a worker. A Pydantic 422 carries English
 * too (the backend has no handler that translates it), so an array `detail` is
 * treated as no sentence at all. The fallbacks are the ones useWorkerAuth
 * already shows for the same failures, word for word.
 */
export function stationErrorText(error: unknown): string {
    if (error instanceof ApiError) {
        const detail = (error.data as { detail?: unknown } | null)?.detail;
        if (typeof detail === 'string' && detail.trim() !== '') return detail;
        if (error.status === 429) return 'Забагато запитів. Зачекайте хвилину і спробуйте ще раз.';
        if (error.status >= 500) return 'Сервер тимчасово не відповідає. Спробуйте ще раз.';
        return 'Сервер відповів помилкою.';
    }
    // A network failure: client.ts already words it in Ukrainian.
    if (error instanceof Error && error.message) return error.message;
    return "Немає зв'язку із сервером.";
}

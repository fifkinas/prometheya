import { ApiError } from '@/api/client';

/**
 * What actually went wrong, in the words of the thing that broke.
 *
 * The error screen used to say «QR-код застарів» whatever happened — and
 * /auth/check is the one route that cannot fail because of a QR code: a dead
 * session id is simply not honoured and the answer is still 200. So that
 * sentence was wrong every single time it appeared. A dropped Wi-Fi, a backend
 * restarting mid-deploy, or a 429 shared with the whole plant through the NAT
 * hairpin were all reported to the worker as «go and scan the code again»,
 * which is the one thing that could not possibly help.
 *
 * The new phone's poll («СК-30») has the same trouble with a different wrong
 * sentence: a failed poll is not a refusal.
 */
export function describeSessionFailure(error: unknown): string {
    if (error instanceof ApiError) {
        if (error.status === 429) return 'Забагато запитів. Зачекайте хвилину і спробуйте ще раз.';
        if (error.status >= 500) return 'Сервер тимчасово не відповідає. Спробуйте ще раз.';
        return error.message || 'Сервер відповів помилкою.';
    }
    return "Немає зв'язку із сервером. Перевірте Wi-Fi і спробуйте ще раз.";
}

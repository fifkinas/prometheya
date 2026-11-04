import { ApiError } from './client';

/**
 * The query client's default: a refusal is said at once, anything else gets its
 * three retries (P-59, build notes).
 *
 * A 4xx is the server's answer, and asking four times over ≈ 7 s changes nothing:
 * it only held a refused read back from the screen. The 401 road goes through
 * `sessionFailure` already, whose queries set `retry: false` themselves. A network
 * failure and a 5xx while the backend boots are worth the wait.
 */
export const retryUnlessRefused = (n: number, err: unknown): boolean =>
    n < 3 && !(err instanceof ApiError && err.status < 500);

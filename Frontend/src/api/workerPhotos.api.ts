/**
 * Where a worker's photograph lives.
 *
 * A URL builder and nothing else — there is no `fetch` here, because the thing
 * that reads this route is an `<img>` tag. Components must not write the path
 * by hand: the `?v=` is load-bearing, and one screen forgetting it is a screen
 * that shows yesterday's face for a month.
 */

export type WorkerPhotoSize = 'thumb' | 'full';

/**
 * The `<img src>` for one person, or undefined when they have no photograph.
 *
 * Relative on purpose, while every JSON call goes through `VITE_API_BASE_URL`.
 * In development that variable is `http://localhost:8000`, a different origin
 * from the dev server — and a cross-origin `<img>` sends no cookie, so the
 * route would answer 401 and every face in development would be initials. A
 * relative path rides the vite proxy in development and nginx in production,
 * same-origin both times, which is also what `img-src 'self'` in the CSP
 * allows.
 *
 * `version` comes from the roster (`photo_version`). Undefined or null means
 * «no photograph», which is the ordinary state and not an error: the caller
 * hands the undefined straight to `Avatar`, which draws initials. A person
 * masked for this reader has no id («Ж-15c»), and so no address either.
 */
export function workerPhotoUrl(
    workerId: number | null,
    size: WorkerPhotoSize,
    version: number | null | undefined,
): string | undefined {
    if (workerId === null || version == null) return undefined;
    return `/api/v1/workers/${workerId}/photo?size=${size}&v=${version}`;
}

/**
 * The free table's planned person, as a station reads it («Р-27n», P-165 D3):
 * the kiosk's narrow route, which answers only for a person in today's plan
 * for THIS table or seated at it. Relative and versioned for the same reasons
 * as `workerPhotoUrl`; undefined without a photograph.
 */
export function stationPersonPhotoUrl(
    code: string,
    workerId: number,
    version: number | null | undefined,
): string | undefined {
    if (version == null) return undefined;
    return `/api/v1/production/station/${encodeURIComponent(code)}/people/${workerId}/photo?size=full&v=${version}`;
}

/**
 * The uncropped frame the crop editor draws a box on.
 *
 * Behind `/admin/`, unlike the two squares: this is the picture before anybody
 * chose what part of it to show, and only the people who may change the card
 * may see it. Relative for the same reason as above — a cross-origin `<img>`
 * sends no cookie and would get a 401 in development.
 *
 * `version` is in the URL only to defeat the browser's own cache between two
 * uploads for the same person; the route itself sends `no-store`.
 */
export function workerPhotoSourceUrl(workerId: number, version: number): string {
    return `/api/v1/admin/workers/${workerId}/photo/source?v=${version}`;
}

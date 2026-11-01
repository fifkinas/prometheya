/**
 * The phone's position, sent with a table's code («СК-25», P-11 D4).
 *
 * A recorded signal, never a gate: the server keeps what it is given on the
 * device's row and says «вхід не з заводу (≈ 3,2 км)» or
 * «геопозиція: відмовлено» on the device list and in the journal. A mock-location app
 * fakes it, indoor accuracy is 50–500 m, and a refused permission is a
 * person's right — so nothing on the phone ever waits on it for longer than
 * `POSITION_WAIT_MS`, and no answer to it is ever shown as a refusal.
 *
 * The one place that knows how the position travels: the query of
 * `/auth/check`, the body of `/auth/login` and `/production/bind`. A later
 * change of where it rides touches this file and nothing else.
 */

export type PositionState = 'denied' | 'unavailable' | 'timeout';

export type Position =
    { lat: number; lon: number; accuracy_m: number | null } | { state: PositionState };

/**
 * The longest a claim waits for the browser, the permission prompt included:
 * `getCurrentPosition`'s own timeout starts only after the person answered
 * the prompt, so a prompt left unanswered is cut here.
 */
export const POSITION_WAIT_MS = 5_000;

/** Ask the browser once. Resolves always — a failure is a state, never a throw. */
export function readPosition(): Promise<Position> {
    const geo = typeof navigator !== 'undefined' ? navigator.geolocation : undefined;
    if (!geo) return Promise.resolve({ state: 'unavailable' });

    return new Promise<Position>((resolve) => {
        let settled = false;
        const settle = (position: Position) => {
            if (settled) return;
            settled = true;
            clearTimeout(timer);
            resolve(position);
        };
        const timer = setTimeout(() => settle({ state: 'timeout' }), POSITION_WAIT_MS);
        try {
            geo.getCurrentPosition(
                (found) =>
                    settle({
                        lat: found.coords.latitude,
                        lon: found.coords.longitude,
                        accuracy_m: Number.isFinite(found.coords.accuracy)
                            ? Math.round(found.coords.accuracy)
                            : null,
                    }),
                (error) =>
                    settle({
                        state:
                            error.code === 1
                                ? 'denied'
                                : error.code === 3
                                  ? 'timeout'
                                  : 'unavailable',
                    }),
                // Coarse is enough for «on the plant or not», and it answers
                // in a second indoors where a GPS fix may never come.
                { enableHighAccuracy: false, timeout: POSITION_WAIT_MS, maximumAge: 60_000 },
            );
        } catch {
            settle({ state: 'unavailable' });
        }
    });
}

/**
 * Asked once per scanned code: the check and the login that follows it send
 * the same reading, and a phone is never prompted twice for one scan.
 */
const asked = new Map<string, Promise<Position>>();

export function positionFor(sessionId: string): Promise<Position> {
    let reading = asked.get(sessionId);
    if (!reading) {
        reading = readPosition();
        asked.set(sessionId, reading);
    }
    return reading;
}

/** For tests: forget every reading taken. */
export function forgetPositions(): void {
    asked.clear();
}

/** `/auth/check`'s query parameters for a reading, each `&name=value`. */
export function positionQuery(position: Position): string {
    const params = new URLSearchParams();
    if ('state' in position) {
        params.set('geo_state', position.state);
    } else {
        params.set('geo_lat', position.lat.toFixed(6));
        params.set('geo_lon', position.lon.toFixed(6));
        if (position.accuracy_m !== null) params.set('geo_accuracy_m', String(position.accuracy_m));
    }
    return `&${params.toString()}`;
}

/** The `geo` field of `/auth/login` and `/production/bind`. */
export function positionBody(position: Position): {
    geo: { lat: number; lon: number; accuracy_m?: number } | { state: PositionState };
} {
    if ('state' in position) return { geo: { state: position.state } };
    return {
        geo: {
            lat: position.lat,
            lon: position.lon,
            ...(position.accuracy_m === null ? {} : { accuracy_m: position.accuracy_m }),
        },
    };
}

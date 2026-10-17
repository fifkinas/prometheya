import { Navigate } from 'react-router-dom';

/** Where `/hall` now leads («Я-1»): the hall is drawn in «Розподіл», in its «Схема» mode. */
export const HALL_TARGET = '/personnel?mode=scheme';

/**
 * The old address of «Схема залу» («О-5»). A bookmark or a sticker link to
 * `/hall` lands on the board's «Схема» mode, the one place the hall is drawn
 * since «Я» (17.10.2026).
 */
export default function HallRedirect() {
    return <Navigate to={HALL_TARGET} replace />;
}

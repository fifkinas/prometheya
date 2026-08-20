/**
 * Screens with nobody standing in front of them.
 *
 * The wall tablet holds no personal session at all — its identity is the kiosk
 * cookie and the WebSocket — and the shop-floor display runs for a whole shift
 * with no keyboard in the room. Any curtain, gate or dialog that expects a
 * person to answer it is a stopped production line on these two routes, which
 * is a far worse failure than whatever it was trying to prevent.
 *
 * Shared rather than repeated: three app-wide overlays now make the same
 * decision, and a fourth that forgot one of the paths would take the kiosk off
 * the QR screen with no way back.
 */
export const UNATTENDED_ROUTES = ['/tablet', '/tv'];

export const isUnattendedRoute = (pathname: string): boolean =>
    UNATTENDED_ROUTES.some((route) => pathname.startsWith(route));

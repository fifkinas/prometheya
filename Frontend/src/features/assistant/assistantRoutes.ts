import { PANEL_SECTIONS, tabPath, type OpenSection } from '@/features/panel/sections';
import type { AssistantStatus } from '@/api/assistant.api';

/**
 * The places an answer may send a person to («ПМ-1a» D3): every tab of the
 * panel, `<section>/<tab>` → «Section › Tab», derived from `sections.ts`.
 *
 * The same map ships to the server as `Backend/data/assistant/routes.json`,
 * where it goes into the prompt and the manual's structural test reads it;
 * `assistantRoutes.test.ts` fails when the two drift and prints the file to
 * write. A button line naming anything else is drawn as plain text.
 */
export function panelRoutes(): Record<string, string> {
    return Object.fromEntries(
        PANEL_SECTIONS.flatMap((section) =>
            section.tabs.map((tab) => [
                `${section.path}/${tab.key}`,
                `${section.label} › ${tab.label}`,
            ]),
        ),
    );
}

const ROUTES = panelRoutes();

/** A target the map knows: its address and its words. Null for anything else. */
export function routeTarget(route: string): { path: string; label: string } | null {
    if (!Object.prototype.hasOwnProperty.call(ROUTES, route)) return null;
    const [section, tab] = route.split('/');
    if (!section || !tab) return null;
    return { path: tabPath(section, tab), label: ROUTES[route] ?? route };
}

/**
 * Whether the section «Асистент» is drawn (D6): for a holder of the right, when
 * a key is mounted — and without one only for whoever can set it up, who then
 * reads why it is silent. While the status is on its way the section stays,
 * so a reload of `/panel/assistant/chat` does not bounce to the landing.
 */
export function assistantShown(
    status: AssistantStatus | undefined,
    statusFailed: boolean,
): boolean {
    if (!status) return !statusFailed;
    return status.configured || status.can_manage;
}

/** The open sections with «Асистент» taken out when it is not to be drawn. */
export function withAssistant(sections: OpenSection[], shown: boolean): OpenSection[] {
    return shown ? sections : sections.filter((section) => section.path !== 'assistant');
}

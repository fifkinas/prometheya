import { useLocation } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Eye } from 'lucide-react';

import { authKeys } from '@/api/queryKeys';
import { viewAsApi } from '@/api/viewAs.api';
import { Button } from '@/components/ui';

import { isUnattendedRoute } from './unattendedRoutes';

/** «14:35» — when the thirty minutes run out. */
function endsAt(iso: string): string {
    const at = new Date(iso);
    if (Number.isNaN(at.getTime())) return '';
    return at.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' });
}

/**
 * Says whose screen is on the screen («К-N15», owner 11.09.2026, question 18a).
 *
 * Everything the person is looking at — the menu, the lists, the refusals —
 * belongs to somebody else for these thirty minutes, and nothing else on any
 * of those screens says so. Without this strip the mode is indistinguishable
 * from a plant where the rights are wrong, which is the very thing it was
 * built to diagnose.
 *
 * In normal flow and `sticky`, not `fixed`: it occupies its own height at the
 * top of the document, so it pushes every panel's header down instead of
 * covering it, and it stays visible when the page is scrolled. A curtain that
 * hid the first row of a table would be its own defect report.
 *
 * Above the modal layer (`Modal` is 999999, the password gate 1000001) because
 * it carries the only way out of the mode, and the way out must be reachable
 * from under whatever dialog happens to be open — a strip saying «you are
 * somebody else» that a modal can hide is a strip that is not there.
 *
 * An OPAQUE ground, `bg-surface-raised`, with the warning colour spent on the
 * edge and the icon. `bg-warning` as a solid fill measures about 1.8:1 under
 * `text-ink` in the default dark theme, which is the same measurement that put
 * `--p-danger-solid` in index.css; and a translucent warning tint is not an
 * option either, because this strip is sticky and the page scrolls underneath
 * it. `border-b-2 border-warning` on raised surface is 8.9:1 and reads as a
 * warning without costing the sentence its legibility.
 *
 * Skipped on the unattended routes for the reason every other app-wide
 * overlay is (`unattendedRoutes.ts`): nobody is standing in front of a wall
 * tablet to read it, and nothing there holds a personal session anyway.
 */
export function ViewAsBanner() {
    const location = useLocation();
    const unattended = isUnattendedRoute(location.pathname);

    const { data: viewingAs } = useQuery({
        queryKey: authKeys.viewingAs(),
        queryFn: () => viewAsApi.current(),
        enabled: !unattended,
        // The mode is started in this browser and ends either here or by the
        // clock, so there is nothing a poll would catch that a navigation
        // does not. A failed check draws no banner: the mode is not something
        // to announce on a guess.
        retry: false,
    });

    const leave = useMutation({
        mutationFn: () => viewAsApi.leave(),
        // A full reload rather than invalidating the cache: every screen in
        // the application was rendered from the other person's answers, and
        // half of them are behind rights the real user may not even hold. The
        // honest way back to your own site is to load it again.
        //
        // `onSettled`, so a failed request reloads too: the cookie may well be
        // gone already (it lasts thirty minutes), and staying in a mode that
        // no longer exists is the worse of the two outcomes.
        onSettled: () => window.location.reload(),
    });

    if (unattended || !viewingAs) return null;

    const until = endsAt(viewingAs.expires_at);

    return (
        <div
            role="status"
            className="sticky top-0 z-[1000002] flex flex-wrap items-center justify-center gap-x-3 gap-y-2 border-b-2 border-warning bg-surface-raised px-4 py-2"
        >
            <Eye size={16} aria-hidden="true" className="shrink-0 text-warning" />
            <span className="text-sm font-semibold text-ink">
                Ви бачите сайт очима: {viewingAs.name}. Режим лише для перегляду.
            </span>
            {until && <span className="text-sm text-ink-muted">до {until}</span>}
            <Button
                size="sm"
                variant="secondary"
                onClick={() => leave.mutate()}
                isLoading={leave.isPending}
            >
                Вийти з режиму
            </Button>
        </div>
    );
}
